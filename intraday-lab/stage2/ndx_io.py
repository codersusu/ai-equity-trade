"""Observe the registered passive clocks for the full announcement roster.

The historical stock panel did not require a Nasdaq listing and therefore
cannot be used to screen the new roster. Recover the December clocks first,
including issuers outside that panel. Compare all common data to frozen files.
"""
import argparse
from collections import Counter
import gc
import hashlib
import io
import zipfile

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

import bars
from earlier_io import directory
from inputs import CACHE, HOME, hf, obtain, records, sha
import later_io as recent
from market import valid_ohlc
from ndx_notices import YEARS, releases
from scoring import publish
from stock_rules import notice_calendar

FOLDER = CACHE/"ndx"
PIN = HOME/"ndx_inputs.csv"
ARCHIVES = {int(r["file"][5:9]): r for r in records("earlier_minutes.csv")+hf()
            if r["file"].startswith("finn-") and r["file"][9:12] == "-12"}
DAY = ["symbol", "day"]
ENTRY = ["c3", "cap4", "o5", "v5", "o9", "v9", "c329", "cap330", "o331", "v331", "o335", "v335"]
EXIT = ["x385", "v385", "t385", "x387", "v387", "t387"]


def path(year):
    return FOLDER/f"{year}.parquet"


def sp_reference():
    t = notice_calendar()
    date = pd.to_datetime(t.flow_date.where(t.side.eq("add"), t.effective_open))
    return t[date.dt.month.eq(12)].assign(date=date, year=date.dt.year)


def normal(year, source, tickers):
    month = f"{year}-12"
    cal = bars.calendar(month)
    pf = pq.ParquetFile(source)
    chunks = []
    values = pa.array(tickers)
    for batch in pf.iter_batches(batch_size=524288, columns=["ticker", "timestamp"]+bars.FIELDS):
        sub = batch.filter(pc.is_in(batch["ticker"], value_set=values))
        if len(sub):
            chunks.append(sub)
    sample = pa.Table.from_batches(chunks).to_pandas()
    counts = Counter()
    table, names = bars.normalize(sample, cal, counts)
    out = {k: [] for k in bars.CATEGORIES}
    bars.compact(table, names, cal, set(tickers), out, counts)
    values = []
    nchecked = {}
    for kind in ["daily", "opening", "flow"]:
        fresh = pd.concat(out[kind], ignore_index=True).set_index(DAY, verify_integrity=True).sort_index()
        field = directory(month)/f"{month}-{kind}.parquet"
        old = pd.read_parquet(field, filters=[("symbol", "in", tickers)])
        known = old.set_index(DAY, verify_integrity=True).sort_index()
        if kind == "daily":
            assert known.index.equals(fresh.index)
        pd.testing.assert_frame_equal(fresh.loc[known.index], known, rtol=2e-14)
        nchecked[kind] = len(known)
        values.append(fresh[dict(daily=["minutes", "dollars"], flow=ENTRY, opening=EXIT)[kind]])
    panel = pd.concat(values, axis=1).reset_index()
    assert len(panel) == nchecked["daily"] and set(panel.symbol) <= set(tickers)
    panel["date"] = cal.dates[panel.pop("day")]
    observed = panel.symbol.nunique()
    row = ARCHIVES[year]
    meta = dict(year=year, source=row["file"], url=row["url"], offset=0, bytes=int(row["bytes"]),
                sha256=row["sha256"], requested=len(tickers), found=observed, selected_rows=len(sample),
                shared_daily=nchecked["daily"], shared_open=nchecked["opening"], shared_late=nchecked["flow"])
    return panel, pd.DataFrame([meta])


def five_minutes(x, name, grid, calendar):
    """Use only the last *complete* five-minute bar as a sizing input."""
    a = grid.get_indexer(x.Datetime)
    t = x.loc[a >= 0, recent.FIELDS].copy()
    a = a[a >= 0]
    t.columns = t.columns.str.lower()
    good = valid_ohlc(t) & ~pd.Index(a).duplicated(keep=False)
    cube = np.full((len(grid), len(recent.FIELDS)), np.nan)
    cube[a[good], :] = t.to_numpy(dtype=float)[good]
    o, _, _, c, v = cube.T.reshape(5, -1, 78)
    bars_ok = np.isfinite(o).sum(axis=1).astype("int16")
    final = 77-np.isfinite(o[:, ::-1]).argmax(1)
    last = c[np.arange(len(final)), final]
    # Keep common field names only for clocks that really coincide.
    return pd.DataFrame(dict(symbol=name, date=calendar, bars=bars_ok, dollars=np.nansum(c*v, axis=1),
          c4=c[:, 0], cap5=np.floor(v[:, 0]*.01), o10=o[:, 2], v10=v[:, 2],
          c329=c[:, 65], cap330=np.floor(v[:, 65]*.01), o335=o[:, 67], v335=v[:, 67],
          x385=np.where(np.isfinite(o[:, 77]), o[:, 77], last), v385=v[:, 77],
          t385=np.where(np.isfinite(o[:, 77]), 385, 390)))


def short(tickers):
    """Re-open only the selected ZIP members, checking directory and CRC."""
    index = recent.span(recent.DIRECTORY, recent.TOTAL)
    info = recent.metadata("directory", recent.SOURCE, recent.DIRECTORY, index)
    with zipfile.ZipFile(index) as part:
        entries = sorted(part.infolist(), key=lambda p: p.header_offset)
    selected = {"stocks_us/5m/"+s+".csv": s for s in tickers}
    match = {p.filename: j for j, p in enumerate(entries) if p.filename in selected}
    reference = recent.DEST/"intraday.parquet"
    data = pd.read_csv(recent.MANIFEST).set_index("group")
    assert sha(reference) == data.at["five", "reduced"]
    known = pd.read_parquet(reference, filters=[("symbol", "in", tickers)])
    assert set(known.symbol) == {selected[k] for k in match}
    grid = recent.stamps()
    dates = recent.CAL.dates[recent.CAL.full]
    frames, checks = [], []
    for name in sorted(match):
        i = match[name]
        entry = entries[i]
        start = entry.header_offset+recent.DIRECTORY
        end = entries[i+1].header_offset+recent.DIRECTORY
        assert recent.BEGIN <= start < end <= recent.END
        segment = recent.span(start, end)
        raw_name, raw = next(recent.decode([entry], segment, recent.DIRECTORY-start))
        assert raw_name == name
        x = pd.read_csv(io.BytesIO(raw), usecols=["Datetime", *recent.FIELDS], dtype={"Datetime": str})
        symbol = selected[name]
        sample = five_minutes(x, symbol, grid, dates)
        k = known[known.symbol.eq(symbol)].copy().reset_index(drop=True)
        k["date"] = recent.CAL.dates[k.day]
        cols = ["date", "bars", "dollars", "c4", "x385", "v385"]
        k["x385"] = k.x385.fillna(k["last"])
        pd.testing.assert_frame_equal(k[cols], sample[cols], rtol=2e-14)
        frames.append(sample)
        checks.append(dict(year=2026, source=name, url=recent.SOURCE, offset=start, bytes=end-start,
            sha256=hashlib.sha256(segment.getbuffer()).hexdigest(), requested=1, found=1, selected_rows=len(x),
            shared_daily=len(k), shared_open=len(k), shared_late=0))
    header = dict(year=2026, source="directory", url=recent.SOURCE, offset=info["offset"], bytes=info["bytes"],
                  sha256=info["sha256"], requested=len(tickers), found=len(match), selected_rows=0,
                  shared_daily=0, shared_open=0, shared_late=0)
    return pd.concat(frames, ignore_index=True), pd.DataFrame([header]+checks)


def run(download=False, only="all"):
    choices = {"all": YEARS, "short": YEARS[-1:], "normal": YEARS[:-1]}
    years = choices[only]
    roster = releases()
    controls = sp_reference()
    FOLDER.mkdir(exist_ok=True, parents=True)
    records_ = []
    for yr in years:
        target = FOLDER/f"{yr}.csv"
        select = roster.loc[roster.year.eq(yr)]
        compare = set(controls.loc[controls.year.eq(yr), "symbol"]) | {"QQQ", "SPY"}
        symbols = sorted(set(select.symbol) | compare) if yr != 2026 else sorted(select.symbol)
        if not target.exists():
            if yr != 2026:
                src = obtain(ARCHIVES[yr], download, False)
                try:
                    panel, meta = normal(yr, src, symbols)
                finally:
                    if isinstance(src, io.BytesIO):
                        src.close()
                del src
                gc.collect()
            elif download:
                panel, meta = short(symbols)
            else:
                raise FileNotFoundError(target)
            panel.to_parquet(path(yr), compression="zstd", index=False)
            meta["panel_sha256"] = sha(path(yr))
            meta["roster_sha256"] = hashlib.sha256("|".join(symbols).encode()).hexdigest()
            publish(meta, target)
            print("Extracted", yr, len(panel), "security-days", flush=True)
        rows = pd.read_csv(target)
        assert rows.year.eq(yr).all() and rows.panel_sha256.eq(sha(path(yr))).all()
        assert rows.roster_sha256.eq(hashlib.sha256("|".join(symbols).encode()).hexdigest()).all()
        records_.append(rows)
    tall = pd.concat(records_, ignore_index=True)
    if PIN.exists():
        known = pd.read_csv(PIN)
        pd.testing.assert_frame_equal(tall, known[known.year.isin(years)].reset_index(drop=True))
    elif only == "all":
        publish(tall, FOLDER/PIN.name)
    print("Verified", len(years), "annual panels", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--only", choices=["all", "normal", "short"], default="all")
    run(**vars(cli.parse_args()))
