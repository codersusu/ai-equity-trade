"""Capture the three pre-registered clocks on the historical ETF sample.

The published ordinal eligibility file restricts storage only. Before
any trading simulation the dated history must independently reproduce it.
--prime allows a cold full build to share each download with the main
experiment and the five-minute diagnostic without retaining the raw file.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import gc
import hashlib
import io
import time

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

import bars
from dynamic_pool import ROSTER, PERIODS
from inputs import CACHE, HOME, OLD, RAW, hf, obtain, sha
from ledger import CAL
from pools import EQUITY
from scoring import publish

PIN = HOME/"rolling_inputs.csv"
FOLDER = CACHE/"rolling"
ENTRIES = (5, 9, 61, 65)
EXITS = (260, 262, 385, 386, 387, 388)
ALL_MONTHS = bars.MONTHS


def names():
    roster = pd.read_csv(ROSTER, keep_default_na=False)
    current = {m: sorted(set(t.symbol) | set(EQUITY))
               for m, t in roster[roster.decision.eq("eligible")].groupby("month")}
    assert sorted(current) == PERIODS
    # The original decision hashes included December 2014 warm-up
    # clocks, although no account traded before January 2015.
    return {ALL_MONTHS[0]: sorted(EQUITY), **current}


def reduce_ticks(table, symbols, cal):
    """Build entry/exit marks, including failed exits. Keep no full tapes."""
    total = len(symbols)*len(cal.dates)
    data = np.full((3, total, 391), np.nan)
    slots = table.index.to_numpy()
    r, m = np.divmod(slots, 391)
    for j, field in enumerate(["open", "close", "volume"]):
        data[j, r, m] = table[field].to_numpy()
    use = np.isfinite(data[0, :, :390]).any(axis=1)
    idx = np.flatnonzero(use)
    day = cal.dates[idx % len(cal.dates)]
    assert np.all(cal.full[idx % len(cal.dates)])
    o, c, v = data[:, use, :390]
    output = dict(date=day, symbol=symbols[idx//len(cal.dates)],
                  bars=np.isfinite(o).sum(axis=1).astype("int16"), c0=c[:, 0],
                  c3=c[:, 3], c59=c[:, 59], cap4=(np.nansum(v[:, :4], axis=1)*.01).astype("int64"),
                  cap60=(np.nansum(v[:, 55:60], axis=1)*.01).astype("int64"))
    for entry in ENTRIES:
        output[f"o{entry}"], output[f"v{entry}"] = o[:, entry], v[:, entry]
    valid = np.isfinite(o)
    last = 389-np.argmax(valid[:, ::-1], axis=1)
    at = np.arange(len(o))
    for exit_ in EXITS:
        available = valid[:, exit_:].any(axis=1)
        offset = exit_+np.argmax(valid[:, exit_:], axis=1)
        output[f"t{exit_}"] = np.where(available, offset, 390).astype("int16")
        output[f"x{exit_}"] = np.where(available, o[at, offset], c[at, last])
        output[f"v{exit_}"] = np.where(available, v[at, offset], np.nan)
    return pd.DataFrame(output).sort_values(["date", "symbol"]).reset_index(drop=True)


def extract(month, source, tickers):
    if isinstance(source, io.BytesIO):
        source.seek(0)
    pf = pq.ParquetFile(source)
    assert str(pf.schema_arrow.field("timestamp").type) == "timestamp[ns, tz=UTC]"
    audit = pd.read_csv(HOME/"minute_audit.csv").set_index("month")
    assert pf.metadata.num_rows == audit.at[month, "raw"]
    values = pa.array(tickers)
    pieces = []
    for batch in pf.iter_batches(batch_size=524288, columns=["ticker", "timestamp"]+bars.FIELDS):
        sub = batch.filter(pc.is_in(batch["ticker"], value_set=values))
        if len(sub):
            pieces.append(sub)
    partial = pa.Table.from_batches(pieces).to_pandas()
    cal = bars.calendar(month)
    counts = Counter()
    table, symbols = bars.normalize(partial, cal, counts)
    marks = reduce_ticks(table, symbols, cal)
    assert set(marks.symbol) <= set(tickers) and not marks.duplicated(["date", "symbol"]).any()
    assert marks.date.dt.to_period("M").eq(pd.Period(month)).all()
    # Independently prepared earlier daily panels must agree about
    # every retained identifier, including gaps and numbers of usable bars.
    original = pd.read_parquet(bars.MONTHLY/f"{month}-daily.parquet")
    daily = original[original.symbol.isin(tickers)].copy()
    daily["date"] = cal.dates[daily.day]
    obs = daily.sort_values(["date", "symbol"]).reset_index(drop=True)
    pd.testing.assert_frame_equal(obs[["date", "symbol"]], marks[["date", "symbol"]])
    np.testing.assert_array_equal(obs.minutes, marks.bars)
    info = dict(month=month, raw=pf.metadata.num_rows, captured=len(partial), symbols=len(tickers),
                observed=marks.symbol.nunique(), days=len(marks), valid_rth=marks.bars.sum(),
                invalid=counts["invalid"], exact=counts["exact_duplicates"],
                conflict=counts["conflicting_keys"])
    return marks, info


def descriptor(tickers):
    return hashlib.sha256("\n".join(tickers).encode("ascii")).hexdigest()


def verify_month(m, basket):
    table = pd.read_csv(FOLDER/(m+".csv"))
    assert len(table) == 1 and table.at[0, "month"] == m
    assert table.at[0, "sample_sha256"] == descriptor(basket)
    assert table.at[0, "panel_sha256"] == sha(FOLDER/(m+".parquet"))
    return table


def run(download=False, workers=1, prime=False, only="all", first=ALL_MONTHS[0], last=ALL_MONTHS[-1],
        also_resolution=False):
    FOLDER.mkdir(parents=True, exist_ok=True)
    basket = names()
    assert sorted(basket) == ALL_MONTHS
    def included(r):
        m = r["file"][5:12]
        if not (r["file"].startswith("finn-") and first <= m <= last):
            return False
        local = (OLD/r["file"]).exists() or (RAW/r["file"]).exists()
        return only == "all" or ((only == "local") == local)

    entries = [r for r in hf() if included(r)]
    months = [r["file"][5:12] for r in entries]
    todo = [r for r, m in zip(entries, months, strict=True) if not (FOLDER/(m+".csv")).exists()]
    if prime:
        bars.MONTHLY.mkdir(exist_ok=True, parents=True)
    with ThreadPoolExecutor(workers) as executor:
        pending = {}
        for j, r in enumerate(todo):
            m = r["file"][5:12]
            for i in range(j, min(len(todo), j+workers)):
                if i not in pending:
                    pending[i] = executor.submit(obtain, todo[i], download, False)
            source = pending.pop(j).result()
            start = time.monotonic()
            try:
                if prime and not (bars.MONTHLY/(m+".json")).exists():
                    bars.month_job(r, source)
                if prime or also_resolution:
                    import resolution_io as res
                    if m in res.MONTHS and not res.valid(m):
                        res.extract(r, source)
                table, info = extract(m, source, basket[m])
                target = FOLDER/(m+".parquet")
                table.to_parquet(target, index=False, compression="zstd")
                info.update(sample_sha256=descriptor(basket[m]), panel_sha256=sha(target))
                publish(pd.DataFrame([info]), FOLDER/(m+".csv"))
                print(m, "requested", info["symbols"], "observed", info["observed"],
                      "seconds", round(time.monotonic()-start, 1), flush=True)
            finally:
                if isinstance(source, io.BytesIO):
                    source.close()
            del source
            gc.collect()
    if not months:
        return
    results = pd.concat([verify_month(m, basket[m]) for m in months], ignore_index=True)
    if PIN.exists():
        ref = pd.read_csv(PIN)
        pd.testing.assert_frame_equal(results, ref[ref.month.isin(months)].reset_index(drop=True))
    elif months == ALL_MONTHS:
        publish(results, FOLDER/PIN.name)
    print("Verified", len(months), "months,", results.days.sum(), "daily records", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--workers", type=int, default=1, choices=[1, 2, 3])
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--prime", action="store_true")
    cli.add_argument("--also-resolution", action="store_true")
    cli.add_argument("--only", choices=["all", "local", "remote"], default="all")
    cli.add_argument("--first", choices=ALL_MONTHS, default=ALL_MONTHS[0])
    cli.add_argument("--last", choices=ALL_MONTHS, default=ALL_MONTHS[-1])
    run(**vars(cli.parse_args()))
