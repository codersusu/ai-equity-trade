"""Monthly minute archive -> compact, SHA-checked research inputs.

Run from intraday-lab/stage2. One month is streamed into memory at a time,
or read from the previous project's archive. No return outcomes are used to
select the data to retain. The cache holds prices and must remain private.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import argparse
import gc
import io
import json
import time

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from inputs import CACHE, HOME, PARENT, hf, obtain, sha, sp_inputs
from pools import FUNDS
from market import FIELDS, sessions, valid_ohlc

MONTHLY = CACHE/"minutes"
MONTHS = [str(x) for x in pd.period_range("2014-12", "2026-03", freq="M")]
NAMES = np.array(FUNDS, dtype=object)
CATEGORIES = ["daily", "opening", "flow", "funds"]
RTH = 390


def calendar(month):
    t = pd.Period(month, "M")
    return sessions(str(t.start_time.date()), str(t.end_time.date()))


def coverage_set(download=False):
    """Storage superset only. Trading eligibility is checked separately."""
    path, _ = sp_inputs(download)
    spans = pd.read_csv(path, keep_default_na=False)
    spans = spans[(spans.start_date <= "2026-04-15") &
                  ((spans.end_date >= "2014-12-01") | (spans.end_date == ""))]
    return set(spans.ticker) | set(pd.read_csv(PARENT/"stocks.csv").symbol) | set(FUNDS)


def pieces(pf):
    # The committed archive clusters records by ticker. Pass any tail ticker
    # to the next part, then explicitly fail on a non-contiguous recurrence.
    pending = None
    for part in pf.iter_batches(batch_size=524288, columns=["ticker", "timestamp"]+FIELDS):
        part = part.to_pandas(categories=["ticker"])
        end = part.ticker.iat[-1]
        cut = np.flatnonzero(part.ticker.to_numpy() != end)
        if not len(cut):
            raise ValueError("Unexpected one-symbol batch")
        n = cut[-1]+1
        block = part.iloc[:n]
        if pending is not None:
            block = pd.concat([pending, block], ignore_index=True)
        yield block
        pending = part.iloc[n:].copy()
    if pending is not None:
        yield pending


def normalize(part, cal, counts):
    codes, names = pd.factorize(part.ticker)
    if (codes < 0).any():
        raise ValueError("Missing symbol")
    n = len(cal.dates)
    # Use UTC integer minutes only after building an Eastern timetable,
    # including changes in daylight saving time.
    start = (cal.dates+pd.Timedelta(minutes=570)).tz_localize("America/New_York")
    starts = start.as_unit("ns").asi8//60_000_000_000
    ticks = part.timestamp.to_numpy(dtype="datetime64[ns]").view("i8")
    keys = ticks//60_000_000_000
    day = np.searchsorted(starts, keys, side="right")-1
    minute = keys-starts[day]
    inside = (day >= 0) & cal.full[day] & (minute <= RTH) & (minute >= 0)
    if (ticks[inside] % 60_000_000_000).any():
        raise ValueError("Sub-minute records")
    slot = (codes[inside]*n+day[inside])*(RTH+1)+minute[inside]
    frame = part.loc[inside, FIELDS].copy()
    frame.index = pd.Index(slot)
    counts["raw"] += len(part)
    counts["rth_and_1600"] += len(frame)
    if not frame.index.is_unique:
        dup = frame.index.duplicated(keep=False)
        risk = frame.loc[dup].reset_index(names="slot")
        fresh = risk.drop_duplicates()
        conflict = fresh.slot.duplicated(keep=False)
        counts["exact_duplicates"] += len(risk)-len(fresh)
        counts["conflicting_keys"] += fresh.loc[conflict, "slot"].nunique()
        frame = pd.concat([frame[~dup], fresh.loc[~conflict].set_index("slot")])
    good = valid_ohlc(frame)
    counts["invalid"] += int((~good).sum())
    if not good.all():
        frame = frame.loc[good]
    if not frame.index.is_monotonic_increasing:
        frame = frame.sort_index()
    return frame, np.asarray(names)


def compact(frame, names, cal, frozen, output, counts):
    # Bound peak memory even for very sparse symbols.
    n = len(cal.dates)
    keys = frame.index.to_numpy()
    daykeys, head = np.unique(keys//(RTH+1), return_index=True)
    head = np.r_[head, len(keys)]
    for j in range(0, len(daykeys), 4096):
        group = daykeys[j:j+4096]
        end = j+len(group)
        sel = slice(head[j], head[end])
        subkeys = keys[sel]
        cube = np.full((len(FIELDS), len(group), RTH+1), np.nan)
        rows = np.repeat(np.arange(len(group)), np.diff(head[j:end+1]))
        ticks = subkeys % (RTH+1)
        for k, field in enumerate(FIELDS):
            cube[k, rows, ticks] = frame[field].to_numpy()[sel]
        symbol = names[group//n]
        day = group % n
        alive = np.isfinite(cube[0, :, :RTH]).any(axis=1)
        counts["after_only"] += int((~alive).sum())
        if not alive.any():
            continue
        if not alive.all():
            cube, symbol, day = cube[:, alive], symbol[alive], day[alive]
        o, h, low, c, v = cube[:, :, :RTH]
        fund = np.isin(symbol, NAMES)
        if fund.any():
            fi, mi = np.where(np.isfinite(o) & fund[:, None])
            frame_etf = dict(symbol=symbol[fi], day=day[fi].astype("int16"), minute=mi.astype("int16"))
            for k, field in enumerate(FIELDS):
                frame_etf[field] = cube[k, fi, mi]
            output["funds"].append(pd.DataFrame(frame_etf))
        store = pd.Index(symbol).isin(frozen)
        early = np.isfinite(c[:, :15])
        ready = early[:, :5].all(1) & (early.sum(1) >= 12)
        dv15 = np.nansum(c[:, :15]*v[:, :15], axis=1)
        dv15[~ready] = np.nan
        count = np.isfinite(o).sum(axis=1)
        counts["valid_rth"] += int(count.sum())
        base = dict(symbol=symbol, day=day.astype("int16"))
        output["daily"].append(pd.DataFrame({
            **base, "minutes": count.astype("int16"), "dollars": np.nansum(c*v, axis=1),
            "close": c[:, 389], "dv15": dv15}))
        # Only the 09:45 observable turnover/price floor is applied outside
        # the storage superset. The same floor is reimposed on EVERY name
        # before expanded-stock selection. Core C.X has no such new floor.
        sel = store | ((dv15 >= 500_000) & (c[:, 14] >= 10))
        if not sel.any():
            continue
        pos = np.flatnonzero(sel)
        early_frame = {**base, "o0": o[:, 0], "c4": c[:, 4], "h5": np.max(h[:, :5], axis=1),
                       "c14": c[:, 14], "cap15": np.floor(np.nansum(v[:, 10:15], axis=1)*.01),
                       "o16": o[:, 16], "o20": o[:, 20], "v16": v[:, 16], "v20": v[:, 20],
                       "h16": h[:, 16]}
        trade = {k: a[sel] for k, a in early_frame.items()}
        for minute in [385, 387]:
            use = np.isfinite(o[sel, minute:])
            any_bar = use.any(1)
            offset = use.argmax(1)+minute
            final = 389-np.isfinite(o[sel, ::-1]).argmax(1)
            # Last seen close is an imputation, never a successful exit.
            # Mark it as an outage, even if a trade occurred earlier.
            trade[f"x{minute}"] = np.where(any_bar, o[pos, offset], c[pos, final])
            trade[f"v{minute}"] = np.where(any_bar, v[pos, offset], np.nan)
            trade[f"t{minute}"] = np.where(any_bar, offset, 390).astype("int16")
            if minute == 385:
                trade["l385"] = np.where(any_bar, low[pos, offset], c[pos, final])
        output["opening"].append(pd.DataFrame(trade))
        if store.any():
            flow = {**base, "c3": c[:, 3], "c29": c[:, 29], "c329": c[:, 329],
                    "c359": c[:, 359], "cap4": np.floor(.01*np.nansum(v[:, :4], axis=1)),
                    "cap330": np.floor(.01*np.nansum(v[:, 325:330], axis=1)),
                    "cap360": np.floor(.01*np.nansum(v[:, 355:360], axis=1)),
                    "tail10": np.nansum(c[:, 380:]*v[:, 380:], axis=1),
                    "at1600": cube[3, :, 390]*cube[4, :, 390]}
            for m in [5, 9, 331, 335, 361, 365]:
                flow[f"o{m}"], flow[f"v{m}"] = o[:, m], v[:, m]
            output["flow"].append(pd.DataFrame({k: a[store] for k, a in flow.items()}))


def audit_sample(part, cal, output, month, checked):
    """Independent, direct local-clock comparison without UTC slot arithmetic."""
    check = ["SPY", "XLF", "EEM", "QQQ", "MSFT", "AAPL", "JNJ", "JPM", "XOM"]
    sample = part[part.ticker.isin(check)].copy()
    if sample.empty:
        return
    local = sample.timestamp.dt.tz_convert("America/New_York").dt.tz_localize(None)
    sample["date"] = local.dt.normalize()
    sample["m"] = local.dt.hour*60 + local.dt.minute-570
    sample = sample[sample.date.isin(cal.dates[cal.full]) & sample.m.between(0, 390)]
    sample = sample.drop_duplicates()
    sample = sample[~sample.duplicated(["ticker", "date", "m"], keep=False)]
    sample = sample[valid_ohlc(sample)]
    for (s, day), g in sample.groupby(["ticker", "date"], observed=True):
        t = g.set_index("m").sort_index().reindex(range(391))
        r = t.iloc[:390]
        if not r.open.notna().any():
            continue
        k = (s, cal.dates.get_loc(day))
        actual = output["daily"].loc[k]
        np.testing.assert_allclose([actual.minutes, actual.dollars, actual.close],
                                   [r.open.count(), (r.close*r.volume).sum(), r.close.iat[-1]],
                                   rtol=2e-14)
        ent = output["opening"].loc[k]
        end = r.open.iloc[385:].dropna()
        target = end.iloc[0] if len(end) else r.close.dropna().iloc[-1]
        np.testing.assert_equal([ent.c14, ent.h5, ent.o16, ent.o20, ent.x385],
                                [r.close.iat[14], r.high.iloc[:5].max(skipna=False),
                                 r.open.iat[16], r.open.iat[20], target])
        flow = output["flow"].loc[k]
        np.testing.assert_equal([flow.c329, flow.o331, flow.at1600],
                                [r.close.iat[329], r.open.iat[331],
                                 t.close.iat[390]*t.volume.iat[390]])
        if s in FUNDS:
            data = output["funds"].loc[k].reindex(range(390))
            np.testing.assert_equal(data[FIELDS].values, r[FIELDS].values)
        checked.append((s, day))


def month_job(row, source, *, directory=MONTHLY, frozen=None):
    month = row["file"][5:12]
    tic = time.monotonic()
    if frozen is None:
        frozen = coverage_set()
    cal = calendar(month)
    pf = pq.ParquetFile(source)
    if str(pf.schema_arrow.field("timestamp").type) != "timestamp[ns, tz=UTC]":
        raise ValueError(f"{month} timestamp")
    symbols = set()
    counts = Counter({k: 0 for k in ["raw", "rth_and_1600", "valid_rth", "exact_duplicates",
                                      "conflicting_keys", "invalid", "after_only"]})
    output = {k: [] for k in CATEGORIES}
    audit = []
    for part in pieces(pf):
        frame, names = normalize(part, cal, counts)
        if set(names) & symbols:
            raise ValueError(f"{month} noncontiguous {set(names) & symbols}")
        symbols.update(names)
        compact(frame, names, cal, frozen, output, counts)
        subset = part[part.ticker.isin(["SPY", "XLF", "EEM", "QQQ", "MSFT", "AAPL", "JNJ", "JPM", "XOM"])]
        if len(subset):
            audit.append(subset.copy())
    if counts["raw"] != pf.metadata.num_rows:
        raise ValueError("Raw row count mismatch")
    result = dict(month=month, symbols=len(symbols), sessions=int(cal.full.sum()), **counts)
    for k in CATEGORIES:
        keys = ["symbol", "day"] + (["minute"] if k == "funds" else [])
        output[k] = pd.concat(output[k], ignore_index=True).set_index(keys, verify_integrity=True).sort_index()
    checked = []
    audit_sample(pd.concat(audit), cal, output, month, checked)
    if len(checked) < int(cal.full.sum())*4:
        raise ValueError(f"Too few independent checks in {month}")
    result["checks"] = len(checked)
    size = 0
    for k, table in output.items():
        dest = directory/f"{month}-{k}.parquet"
        table.reset_index().to_parquet(dest, compression="zstd", compression_level=5, index=False)
        size += dest.stat().st_size
        result[k] = len(table)
        result[k+"_sha256"] = sha(dest)
    (directory/f"{month}.json").write_text(json.dumps(result, indent=2))
    print(month, "rows", counts["raw"], "checks", len(checked), "MB", round(size/1e6, 2),
          "seconds", round(time.monotonic()-tic, 2), flush=True)
    return result


def verify(months, *, refresh=False):
    rows = []
    for month in months:
        data = json.loads((MONTHLY/f"{month}.json").read_text())
        if data["month"] != month:
            raise ValueError(month)
        for k in CATEGORIES:
            if sha(MONTHLY/f"{month}-{k}.parquet") != data[k+"_sha256"]:
                raise ValueError(f"Corrupt {month}-{k}")
        rows.append(data)
    df = pd.DataFrame(rows).set_index("month")
    target = HOME/"minute_audit.csv"
    if target.exists() and not refresh:
        pin = pd.read_csv(target, index_col="month")
        pd.testing.assert_frame_equal(df, pin.loc[months])
    elif months == MONTHS:
        df.to_csv(CACHE/"minute_audit.csv")
    return df


def collect(months, download=False, persist=False, workers=1, force=False):
    MONTHLY.mkdir(parents=True, exist_ok=True)
    coverage_set(download)
    specs = [r for r in hf() if r["file"].startswith("finn-") and r["file"][5:12] in months]
    assert [r["file"][5:12] for r in specs] == months
    jobs = [r for r in specs if force or not (MONTHLY/(r["file"][5:12]+".json")).exists()]
    # Only downloads overlap. Release each large in-memory buffer promptly.
    with ThreadPoolExecutor(workers) as pool:
        pending = {}
        for j, row in enumerate(jobs):
            for i in range(j, min(len(jobs), j+workers)):
                if i not in pending:
                    pending[i] = pool.submit(obtain, jobs[i], download, persist)
            source = pending.pop(j).result()
            try:
                month_job(row, source)
            finally:
                if isinstance(source, io.BytesIO):
                    source.close()
            del source
            gc.collect()
    df = verify(months)
    print("verified", len(df), "months,", df.raw.sum(), "input records", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--persist", action="store_true", help="retain new raw files (up to 43 GB)")
    cli.add_argument("--workers", type=int, choices=[1, 2, 3], default=1)
    cli.add_argument("--force", action="store_true")
    cli.add_argument("--first", default=MONTHS[0], choices=MONTHS)
    cli.add_argument("--last", default=MONTHS[-1], choices=MONTHS)
    args = cli.parse_args()
    collect([m for m in MONTHS if args.first <= m <= args.last], args.download, args.persist,
            args.workers, args.force)
