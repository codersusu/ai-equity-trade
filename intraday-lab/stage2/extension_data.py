"""Small independent transfer panel. No strategy and no return calculation.

Hourly files define an alternative first-hour signal. Short-sale time
buckets on one reporting facility provide an imperfect clock check.
This panel must never be treated as consolidated quotes or executable size.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import time

import numpy as np
import pandas as pd

from finra_check import START, first, scan
from inputs import CACHE, HOME, OLD, PARENT, RAW, obtain, read_url, records, sha, sources
from market import sessions
from pools import EQUITY

DEST = CACHE/"external"
FIRST, STOP = "2025-01-02", "2026-11-30"
CALENDAR = sessions(FIRST, STOP)
FULL = CALENDAR.dates[CALENDAR.full]
MONTHS = [str(x) for x in pd.period_range(FIRST, STOP, freq="M")]
MARKS = [0, 3, 5, 59, 61, 260, 269, 284, 286, 385, 386]
FILENAME = "hourly_inputs.csv"
FINRA = {r["file"]: r for r in records(PARENT/"print_inputs.csv")}


def hours(s, download=False):
    key = s+"_60m.json"
    title = HOME/FILENAME
    old = {r["file"]: r for r in records(PARENT/"inputs.csv")}
    url = old["SPY_60m.json"]["url"].replace("/SPY?", "/"+s+"?")
    path = (OLD if (OLD/key).exists() else RAW)/key
    if not path.exists():
        if not download:
            raise FileNotFoundError(path)
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(read_url(url).getbuffer())
        time.sleep(1.)
    data = sources.yahoo(path).loc[FIRST:STOP].copy()
    keep = data.index.normalize().isin(FULL) & (data.index.minute == 30) & (
        (data.index.hour >= 9) & (data.index.hour <= 15))
    table = data.loc[keep]
    counts = dict(file=key, url=url, rows=len(table), days=table.index.normalize().nunique(),
                  first_hours=int((table.index.hour == 9).sum()), splits=int(table.split.ne(1).sum()),
                  sha256=digest_hour(table))
    if title.exists():
        ref = {r["file"]: r for r in records(title)}
        if {k: str(v) for k, v in counts.items()} != ref[key]:
            raise ValueError(f"{s} hourly series changed")
    return table, counts


def digest_hour(table):
    # Include the intraday clock. Daily fingerprints use just a date.
    payload = table.to_csv(float_format="%.8f", lineterminator="\n",
                           date_format="%Y-%m-%d %H:%M")
    return hashlib.sha256(payload.encode()).hexdigest()


def acquire_hours(download):
    rows = []
    for s in EQUITY:
        _, counts = hours(s, download)
        rows.append(counts)
        print(s, counts["rows"], counts["first_hours"], flush=True)
    pd.DataFrame(rows).to_csv(CACHE/FILENAME, index=False)


def extract(month, source):
    days = FULL[FULL.to_period("M") == month]
    markers = pd.MultiIndex.from_product([days, EQUITY, MARKS],
                names=["date", "symbol", "entry_min"]).to_frame(index=False)
    markers["exit_min"] = markers.entry_min
    data, audit = scan(source, markers)
    values = []
    for r in markers.itertuples():
        t = START + 60*r.entry_min
        tape = data.get((r.symbol, r.date.strftime("%Y%m%d")), {})
        price, wait, q12, q60 = first(tape, t)
        k = next((s for s in range(t+59, t-1, -1) if s in tape), None)
        assert np.isfinite(price) == (k is not None)
        if k is None:
            continue
        last = float(np.median([p for p, q in tape[k]]))
        values.append((r.date, r.symbol, r.entry_min, price, int(wait), q12, q60, last, t+59-k))
    table = pd.DataFrame(values, columns="date symbol minute first wait volume12 volume last age".split())
    assert not table.duplicated(["date", "symbol", "minute"]).any()
    return table, dict(month=month, days=len(days), available=len(table), **audit)


def prepare_month(month, download, resume):
    DEST.mkdir(exist_ok=True, parents=True)
    dest = DEST/(month+".parquet")
    pin = DEST/(month+".json")
    file = "FNYXsh"+month.replace("-", "")+".zip"
    target = FINRA[file]
    if resume and pin.exists() and dest.exists():
        row = json.loads(pin.read_text())
        if row["sha256"] != sha(dest) or row["source"] != target["sha256"]:
            raise ValueError(f"Corrupt saved TRF evidence {month}")
        return row
    src = obtain(target, download=download, persist=False)
    try:
        table, audit = extract(month, src)
        table.to_parquet(dest, compression="zstd", index=False)
        audit.update(sha256=sha(dest), source=target["sha256"])
        pin.write_text(json.dumps(audit, indent=2))
    finally:
        if not isinstance(src, Path):
            src.close()
    print(month, audit["available"], "/", audit["orders"], flush=True)
    return audit


def prepare(download, resume, workers):
    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(lambda m: prepare_month(m, download, resume), MONTHS))
    data = pd.DataFrame(rows)
    out = "extension_inputs.csv"
    data.to_csv(CACHE/out, index=False)
    if (HOME/out).exists():
        pd.testing.assert_frame_equal(data, pd.read_csv(HOME/out))
    print("checked", len(data), "months")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("scope", choices=["hourly", "prints"])
    cli.add_argument("--resume", action="store_true")
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--workers", type=int, default=1, choices=[1, 2])
    opts = cli.parse_args()
    if opts.scope == "hourly":
        acquire_hours(opts.download)
    else:
        prepare(opts.download, opts.resume, opts.workers)
