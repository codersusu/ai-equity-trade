"""Reduce public FINRA monthly reports to the registered validation clocks.

All four facilities, including any empty ADF files, are accounted for. The
first/last second price lists are retained privately until *after* pooling.
This does not use any short-sale data to alter the original accounts.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import io
from pathlib import Path
import time
import zipfile

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as csv

from extension_data import FULL, MARKS
from finra_check import HEADER, FIELDS, START, clock
from inputs import CACHE, HOME, OLD, PARENT, read_url, sha
from pools import EQUITY
from scoring import OUT, publish

FOLDER = CACHE/"venues"
PIN = HOME/"venue_inputs.csv"
CENTER = {"FNYX": "N", "FNRA": "D", "FNQC": "B", "FNSQ": "Q"}
MONTHS = [str(x) for x in pd.period_range("2026-01", "2026-11", freq="M")]
TIMES = sorted(set(MARKS+[65, 9, 290, 388, 387, 262]))
COLS = "date symbol minute lag age volume12 volume prices_first prices_last".split()


def sources():
    table = pd.read_csv(HOME/"venue_sources.csv")
    assert len(table) == 77 and table.file.is_unique
    table["center"] = table.file.str.slice(0, 4).map(CENTER)
    table["month"] = table.file.str.slice(6, 10)+"-"+table.file.str.slice(10, 12)
    assert table.center.notna().all() and set(table.month) == set(MONTHS)
    assert table.url.eq("https://cdn.finra.org/equity/regsho/monthly/"+table.file).all()
    for month, z in table.groupby("month"):
        assert z.center.value_counts().to_dict() == {"N": 1, "Q": 4, "B": 1, "D": 1}
        tag = month.replace("-", "")
        expected = {k+"sh"+tag+suffix+".zip" for k in CENTER
                    for suffix in (["_1", "_2", "_3", "_4"] if k == "FNSQ" else [""])}
        assert set(z.file) == expected
    return table


def targets(month, root):
    full = FULL[FULL.to_period("M") == month]
    cells = {(d, s, m) for d in full for s in EQUITY for m in TIMES}
    old = pd.read_csv(PARENT/"stocks.csv", keep_default_na=False).symbol
    cells.update((d, s, m) for d in full for s in old for m in (16, 385))
    if month <= "2026-03":
        # Read only frozen, posted identifiers and decision times.
        orders = pd.read_csv(root/"test/test/trades.csv.gz", parse_dates=["date"], keep_default_na=False,
                             usecols=["date", "symbol", "entry_min", "exit_min", "exit_plan", "outage"])
        orders = orders[orders.date.isin(full)]
        for t in orders.itertuples():
            cells.add((t.date, t.symbol, t.entry_min))
            cells.add((t.date, t.symbol, t.exit_plan if t.outage else t.exit_min))
    result = pd.DataFrame(sorted(cells), columns=["date", "symbol", "minute"])
    result["key"] = result.symbol+"|"+result.date.dt.strftime("%Y%m%d")+"|"+result.minute.map(
        lambda m: clock(START+60*m))
    assert result.key.is_unique and result.minute.between(0, 389).all()
    return result


def filtered(batch, center, symbols, wanted):
    if not pc.all(pc.equal(batch["venue"], center)).as_py():
        raise ValueError(f"{center}: market center mismatch")
    shortlist = batch.filter(pc.is_in(batch["symbol"], value_set=symbols))
    stamps = pc.binary_join_element_wise(shortlist["symbol"], shortlist["day"],
                          pc.utf8_slice_codeunits(shortlist["clock"], 0, 5), "|")
    key = pc.index_in(stamps, value_set=wanted)
    yes = pc.is_valid(key)
    out = shortlist.filter(yes)
    if not len(out):
        return None
    if not pc.all(pc.is_in(out["kind"], value_set=pa.array(["S", "E"]))).as_py():
        raise ValueError(f"{center}: unexpected trade type")
    field = pc.cast(pc.utf8_slice_codeunits(out["clock"], 6, 8), pa.int8())
    raw = pd.DataFrame(dict(slot=key.filter(yes).to_numpy(), second=field.to_numpy(),
              size=pc.cast(out["shares"], pa.float64()).to_numpy(),
              price=pc.cast(out["price"], pa.float64()).to_numpy()))
    assert raw.second.between(0, 59).all()
    return raw[raw.price.gt(0) & raw["size"].gt(0) & np.isfinite(raw.price+raw["size"])]


def compact(events, selected):
    if events.empty:
        return pd.DataFrame(columns=COLS)
    g = events.groupby("slot", sort=True)
    stats = g.second.agg(["min", "max"])
    rows = selected.loc[stats.index, ["date", "symbol", "minute"]].copy()
    rows["lag"] = stats["min"]
    rows["age"] = 59-stats["max"]
    rows["volume12"] = events["size"].where(events.second.lt(12), 0.).groupby(events.slot).sum()
    rows["volume"] = g["size"].sum()
    for label, k in [("min", "prices_first"), ("max", "prices_last")]:
        seen = events.second.eq(g.second.transform(label))
        rows[k] = events[seen].groupby("slot").price.agg(list)
    assert rows.columns.tolist() == COLS and rows.notna().all().all()
    return rows.reset_index(drop=True)


def extract(raw, center, selected):
    """Match only selected symbol-day-minutes, check header / footer and ZIP CRC."""
    symbols = pa.array(sorted(set(selected.symbol)), type=pa.string())
    wanted = pa.array(selected.key.tolist(), type=pa.string())
    footer, parts = [], []

    def final(row):
        if row.actual_columns != 1 or not row.text.strip().isdigit():
            return "error"
        footer.append(int(row.text))
        return "skip"

    opt = csv.ReadOptions(column_names=FIELDS, block_size=8*1024**2, use_threads=False)
    parse = csv.ParseOptions(delimiter="|", quote_char=False, invalid_row_handler=final)
    types = {x: pa.string() for x in FIELDS}
    options = csv.ConvertOptions(column_types=types, strings_can_be_null=False)
    count = 0
    with zipfile.ZipFile(raw) as z:
        info, = z.infolist()
        with z.open(info) as reader:
            if reader.readline().strip() != HEADER:
                raise ValueError("Format changed")
            if info.file_size < 200 and center == "D":
                assert reader.read().strip() == b"0"
                footer.append(0)
            else:
                for batch in csv.open_csv(reader, opt, parse, options):
                    count += len(batch)
                    part = filtered(batch, center, symbols, wanted)
                    if part is not None and len(part):
                        parts.append(part)
    if footer != [count]:
        raise ValueError(f"{center} footer {footer} incompatible with {count} rows")
    events = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    table = compact(events, selected)
    return table, dict(rows=count, matches=len(events), minutes=len(table))


def locations(file, folder=FOLDER):
    return folder/(file+".parquet"), folder/(file+".csv")


def reduce_file(r, selected, download, resume, *, folder=FOLDER, pin=PIN,
                original_source=PARENT/"print_inputs.csv", second=None, depth=None):
    target, mark = locations(r.file, folder)
    panel = sha256("\n".join(selected.key).encode()).hexdigest()
    if resume and target.exists() and mark.exists():
        a = pd.read_csv(mark)
        b = a.iloc[0]
        if (b.file != r.file or b.url != r.url or b.bytes != r.bytes or b.center != r.center
                or b.month != r.month or b["keys"] != panel or sha(target) != b.panel_sha256):
            raise ValueError(f"{r.file}: compact archive changed")
        return a
    start = time.monotonic()
    print("reading", r.file, r.bytes, flush=True)
    here = OLD/r.file
    if here.exists():
        raw, digest = here, sha(here)
        assert here.stat().st_size == r.bytes
    elif download:
        raw = read_url(r.url, r.bytes)
        digest = sha256(raw.getbuffer()).hexdigest()
    else:
        raise FileNotFoundError(f"No public file {r.file}, use --download")
    if pin.exists() and pd.read_csv(pin).set_index("file").at[r.file, "sha256"] != digest:
        raise ValueError(f"{r.file}: raw archive changed")
    if r.center == "N":
        original = pd.read_csv(original_source).set_index("file")
        assert original.at[r.file, "sha256"] == digest
    print("verified bytes", r.file, round(time.monotonic()-start, 1), flush=True)
    try:
        for extra in (second, depth):
            if extra is None:
                continue
            more, other_folder, other_pin = extra
            write_panel(r, more, raw, digest, other_folder, other_pin, start)
        return write_panel(r, selected, raw, digest, folder, pin, start)
    finally:
        if isinstance(raw, io.BytesIO):
            raw.close()


def write_panel(r, selected, raw, digest, folder, pin, start):
    """Reduce independent key panels from the same raw ZIP on a fresh build."""
    target, mark = locations(r.file, folder)
    if pin.exists() and pd.read_csv(pin).set_index("file").at[r.file, "sha256"] != digest:
        raise ValueError(f"{r.file}: raw archive changed")
    panel = sha256("\n".join(selected.key).encode()).hexdigest()
    table, stats = extract(raw, r.center, selected)
    table.to_parquet(target, compression="zstd", index=False)
    info = pd.DataFrame([dict(file=r.file, url=r.url, center=r.center, month=r.month, bytes=r.bytes,
                              sha256=digest, keys=panel, **stats, panel_sha256=sha(target))])
    publish(info, mark)
    print("checked", r.file, stats, round(time.monotonic()-start, 1), flush=True)
    return info


def build(root=OUT, download=False, resume=False, workers=1, phase="all", also_season=False,
          also_turnover=False, also_depth=False):
    FOLDER.mkdir(parents=True, exist_ok=True)
    registry = sources()
    months = (MONTHS[3:] if phase == "extension" else
              MONTHS[:3] if phase == "reference" else MONTHS[3:]+MONTHS[:3])
    selected = {m: targets(m, root) for m in months}
    extras = {}
    if also_season:
        import season_io
        season_io.FOLDER.mkdir(parents=True, exist_ok=True)
        extras = {(m, center): (grid, season_io.FOLDER, season_io.PIN)
                  for m, grid in season_io.grids(root).items() for center in CENTER.values()}
    if also_turnover:
        import turnover_io
        earlier = turnover_io.additional(root, months)
        assert not extras.keys() & earlier.keys()
        extras.update(earlier)
    depth = {}
    if also_depth:
        import depth_io
        if depth_io.MONTH in months:
            depth_io.FOLDER.mkdir(parents=True, exist_ok=True)
            depth[depth_io.MONTH] = (depth_io.targets(), depth_io.FOLDER, depth_io.PIN)
    jobs = [r for m in months for r in registry[registry.month.eq(m)].itertuples()]
    with ThreadPoolExecutor(workers) as pool:
        futures = [pool.submit(reduce_file, r, selected[r.month], download, resume,
                               second=extras.get((r.month, r.center)), depth=depth.get(r.month)) for r in jobs]
        rows = [f.result() for f in futures]
    table = pd.concat(rows, ignore_index=True).sort_values("file").reset_index(drop=True)
    if PIN.exists():
        check = pd.read_csv(PIN)
        pd.testing.assert_frame_equal(table, check[check.month.isin(months)].reset_index(drop=True))
    else:
        publish(table, FOLDER/(phase+".csv"))
    print("Verified", len(table), "files with", table.rows.sum(), "rows", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--resume", action="store_true")
    cli.add_argument("--workers", type=int, default=1, choices=[1, 2, 3])
    cli.add_argument("--phase", choices=["all", "extension", "reference"], default="all")
    cli.add_argument("--also-season", action="store_true", help="reuse fresh reads for later filing clocks")
    cli.add_argument("--also-turnover", action="store_true", help="reuse fresh NYSE reads for stock pool checks")
    cli.add_argument("--also-depth", action="store_true", help="reuse fresh July reads for order size checks")
    build(**vars(cli.parse_args()))
