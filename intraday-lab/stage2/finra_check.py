"""Independent clock and price diagnostics. No order is added or removed.

Stream FINRA/NYSE TRF monthly short-sale reports for selected symbol-days.
All records for the same second are unordered. This is a sample of prints,
not NBBO, an order book, a fill guarantee, or a direction-of-flow signal.
"""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
from statistics import median
import time
import zipfile

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as csv

from inputs import CACHE, HOME, OLD, PARENT, read_url, sha
from ledger import costs, ETF_CLASS, PrintPair
from scoring import OUT, publish

WINDOW = [str(m) for m in pd.period_range("2023-01", "2026-03", freq="M")]
OPERATIONS = {"ahead_60": -60, "same": 0, "plus_10": 10, "plus_60": 60}
START = 34200
CLOSE = 57600
HEADER = b"MarketCenter|Symbol|Date|Time|ShortType|Size|Price|LinkIndicator|"
FIELDS = "venue symbol day clock kind shares price link blank".split()
PIN = HOME/"print_inputs.csv"
FOLDER = CACHE/"trf"


def request(month, download, manifest=PIN):
    file = f"FNYXsh{month.replace('-', '')}.zip"
    url = f"https://cdn.finra.org/equity/regsho/monthly/{file}"
    src = OLD/file
    if src.exists():
        digest = sha(src)
        size = src.stat().st_size
    elif download:
        src = read_url(url)
        size = src.getbuffer().nbytes
        digest = hashlib.sha256(src.getbuffer()).hexdigest()
    else:
        raise FileNotFoundError(file)
    for pin in (PARENT/"print_inputs.csv", manifest):
        if not pin.exists():
            continue
        x = pd.read_csv(pin).set_index("file")
        if file in x.index:
            if x.loc[file, "sha256"] != digest or x.loc[file, "url"] != url:
                raise ValueError(f"{pin} changed: {file}")
        elif pin == manifest:
            raise ValueError(file)
    return src, dict(file=file, url=url, bytes=size, sha256=digest)


def clock(t):
    return f"{t//3600:02d}:{t//60%60:02d}"


def targets(orders):
    """Select only after the orders have been frozen, including their exits."""
    keys = set()
    for r in orders.itertuples():
        token = f"{r.symbol}|{r.date:%Y%m%d}|"
        for m in [r.entry_min, r.exit_min]:
            for k in range(-1, 2):
                start = START+(m+k)*60
                if START <= start < CLOSE:
                    keys.add(token+clock(start))
    return sorted(keys)


def select_batch(batch, symbols, wanted):
    if not pc.all(pc.equal(batch["venue"], "N")).as_py():
        raise ValueError("wrong market center")
    by_name = batch.filter(pc.is_in(batch["symbol"], value_set=symbols))
    stamps = pc.binary_join_element_wise(by_name["symbol"], by_name["day"],
                                       pc.utf8_slice_codeunits(by_name["clock"], 0, 5), "|")
    use = by_name.filter(pc.is_in(stamps, value_set=wanted))
    return use.select(["symbol", "day", "clock", "kind", "shares", "price"])


def scan(source, orders):
    """Validate header, center, column counts and file footer before matching."""
    symbols = pa.array(sorted(orders.symbol.unique()))
    wanted = pa.array(targets(orders))
    footer, parts = [], []

    def final(row):
        if row.actual_columns != 1 or not row.text.strip().isdigit():
            return "error"
        footer.append(int(row.text))
        return "skip"

    opts = csv.ReadOptions(column_names=FIELDS, block_size=8*1024**2, use_threads=False)
    parse = csv.ParseOptions(delimiter="|", quote_char=False, invalid_row_handler=final)
    types = {x: pa.string() for x in FIELDS}
    options = csv.ConvertOptions(column_types=types, strings_can_be_null=False)
    count = 0
    with zipfile.ZipFile(source) as arc:
        assert len(arc.infolist()) == 1
        with arc.open(arc.infolist()[0]) as stream:
            assert stream.readline().strip() == HEADER
            reader = csv.open_csv(stream, opts, parse, options)
            for batch in reader:
                count += len(batch)
                sub = select_batch(batch, symbols, wanted)
                if len(sub):
                    parts.append(sub)
    if footer != [count]:
        raise ValueError(f"Incorrect number of prints {count} vs {footer}")
    data = defaultdict(lambda: defaultdict(list))
    n = 0
    for part in parts:
        for s, d, stamp, kind, q, p in zip(*[x.to_pylist() for x in part.columns], strict=True):
            assert kind in ("S", "E")
            h, m, sec = map(int, stamp.split(":"))
            q, p = float(q), float(p)
            t = h*3600+m*60+sec
            assert START <= t < CLOSE and 0 <= sec < 60
            if p > 0 and q > 0 and np.isfinite(p+q):
                data[(s, d)][t].append((p, q))
                n += 1
    return data, dict(rows=count, orders=len(orders), symbol_minutes=len(wanted), prints=n)


def first(tape, t):
    # Positive seconds intentionally cannot cross a day or the closing auction.
    times = [s for s in range(t, min(t+60, CLOSE)) if s in tape]
    if not times:
        return np.nan, np.nan, 0., 0.
    stamp = times[0]
    level = median(p for p, q in tape[stamp])
    q12 = sum(q for s in times if s < t+12 for p, q in tape[s])
    q60 = sum(q for s in times for p, q in tape[s])
    return level, stamp-t, q12, q60


def check(rows, tape):
    out = []
    for r in rows.itertuples():
        assert r.outage == 0 and r.exit_min < 390
        index = (r.symbol, r.date.strftime("%Y%m%d"))
        for k, shift in OPERATIONS.items():
            a = first(tape.get(index, {}), START+r.entry_min*60+shift)
            b = first(tape.get(index, {}), START+r.exit_min*60+shift)
            move = (b[0]/a[0]-1)*1e4
            net = np.nan
            if np.isfinite(move):
                pair = PrintPair(a[0], a[3], b[0], b[3], r.exit_min)
                buy, sell, _ = costs(r.qty, pair, "base", ETF_CLASS.get(r.symbol, "stock"))
                net = sell-buy
            ref_a = r.notional/r.qty
            ref_b = (r.notional+r.gross)/r.qty
            out.append(dict(rule=r.rule, date=r.date, symbol=r.symbol, shift=k,
                    qty=r.qty, base_gross_bp=r.gross_bp, base_pnl=r.pnl,
                    gross_delta_bp=move-r.gross_bp, replaces_usd=net,
                    buy_delta_bp=(a[0]/ref_a-1)*1e4, sell_delta_bp=(b[0]/ref_b-1)*1e4,
                    entry_lag=a[1], exit_lag=b[1],
                    enough12=int(min(a[2], b[2]) >= r.qty), enough60=int(min(a[3], b[3]) >= r.qty)))
    return pd.DataFrame(out)


def link(month, sample, download, resume):
    path = FOLDER/f"{month}.parquet"
    mark = FOLDER/f"{month}.csv"
    fingerprint = hashlib.sha256(sample.to_csv(index=False, float_format="%.16g").encode()).hexdigest()
    code = sha(Path(__file__))
    if resume and mark.exists():
        row = pd.read_csv(mark).iloc[0]
        if (row.panel == fingerprint and row.code == code and path.exists()
                and sha(path) == row.cache):
            return month
    start = time.monotonic()
    source, pin = request(month, download)
    tape, counts = scan(source, sample)
    table = check(sample, tape)
    assert len(table) == len(sample)*len(OPERATIONS)
    table.to_parquet(path, compression="zstd", index=False)
    pd.DataFrame([{**pin, **counts, "panel": fingerprint, "code": code, "cache": sha(path)}]
                 ).to_csv(mark, index=False)
    print(month, counts, round(time.monotonic()-start, 1), flush=True)
    return month


def measures(x):
    found = x[x.gross_delta_bp.notna()]
    dev = found.gross_delta_bp.abs()
    return dict(orders=len(x), either=int((x.entry_lag.notna() | x.exit_lag.notna()).sum()),
        both=len(found), paired_pct=100*len(found)/len(x),
        enough12=x.enough12.sum(), enough60=x.enough60.sum(),
        median_buy_lag=x.entry_lag.median(), median_sell_lag=x.exit_lag.median(),
        p90_buy_lag=x.entry_lag.quantile(.9), p90_sell_lag=x.exit_lag.quantile(.9),
        median_abs_buy_bp=x.buy_delta_bp.abs().median(), median_abs_sell_bp=x.sell_delta_bp.abs().median(),
        median_abs_bp=dev.median(), p90_abs_bp=dev.quantile(.9), far=int((dev > 50).sum()),
        median_diff_bp=found.gross_delta_bp.median(), mean_diff_bp=found.gross_delta_bp.mean(),
        matched_base_usd=found.base_pnl.sum(min_count=1), replaced_usd=found.replaces_usd.sum(min_count=1))


def run(out=OUT, download=False, workers=1, resume=False):
    frame = pd.read_parquet(CACHE/"runs"/"test"/"test_ledger.parquet")
    usable = frame[frame.outage == 0].copy()
    FOLDER.mkdir(parents=True, exist_ok=True)
    monthly = dict(tuple(usable.groupby(usable.date.dt.strftime("%Y-%m"))))
    assert sorted(monthly) == WINDOW
    with ThreadPoolExecutor(workers) as pool:
        tasks = [pool.submit(link, m, monthly[m], download, resume) for m in WINDOW]
        assert [x.result() for x in tasks] == WINDOW
    data = pd.concat([pd.read_parquet(FOLDER/f"{m}.parquet") for m in WINDOW], ignore_index=True)
    metadata = pd.concat([pd.read_csv(FOLDER/f"{m}.csv") for m in WINDOW], ignore_index=True)
    pin = metadata[["file", "url", "bytes", "sha256", "rows"]]
    if PIN.exists():
        pd.testing.assert_frame_equal(pin, pd.read_csv(PIN))
    else:
        publish(pin, CACHE/"print_inputs.csv")
    assert len(data) == len(usable)*len(OPERATIONS)
    assert not data.duplicated(["rule", "date", "symbol", "shift"]).any()
    extra = frame.groupby("rule").outage.sum().to_dict()
    table = [dict(rule=r, shift=k, outages=extra[r], **measures(g))
             for (r, k), g in data.groupby(["rule", "shift"])]
    publish(pd.DataFrame(table), out/"test"/"trf_match.csv")
    publish(metadata.iloc[:, :8], out/"test"/"trf_files.csv")
    publish(data[data["shift"] == "same"].drop(columns="shift"), out/"test"/"trf_same.csv.gz")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    cli.add_argument("--workers", type=int, default=1, choices=[1, 2])
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--resume", action="store_true")
    run(**vars(cli.parse_args()))
