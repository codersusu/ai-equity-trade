"""Independent stock price and adjustment cross-check, never a signal input.

The dated Yahoo/Kaggle archive does not purport to include historical
delistings. Merge only *after* generating the primary decisions. All ratios
stay within one vendor and have no dependency on the absolute split scale.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import zipfile

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from inputs import CACHE, HOME, read_url, sha
from ledger import CAL
from market import valid_ohlc

URL = "https://www.kaggle.com/api/v1/datasets/download/benjaminpo/finance-dataset?datasetVersionNumber=118"
BYTES = 616960524
STORE = CACHE/"external"
REDUCED = STORE/"quality.parquet"
META = STORE/"quality.json"
PIN = HOME/"stock_daily_input.json"
COLUMNS = ["i", "symbol", "gap_day", "gap_adj", "last", "span", "dollar"]
FIELDS = ["Datetime", "Open", "High", "Low", "Close", "Adj Close", "Volume"]


def compact(data, name):
    """No dropping a bad preceding day *before* computing price ratios."""
    date = pd.to_datetime(data.pop("Datetime").str[:10], format="%Y-%m-%d")
    data = data.rename(columns=str.lower)
    data.index = date
    data = data.sort_index().loc["2014-12-01":"2026-03-31"]
    labels = len(data)
    valid = valid_ohlc(data)
    x = data[valid & ~data.index.duplicated(keep=False)]
    times = CAL.dates.get_indexer(x.index)
    included = times >= 0
    x = x[included]
    times = times[included]
    prev = x.close.shift().where(np.diff(times, prepend=-2) == 1) if len(x) else x.close
    adj = x["adj close"].where(x["adj close"] > 0)/x.close
    gap = x.open/prev-1
    restated = (1+gap)*adj/adj.shift()-1
    return pd.DataFrame(dict(i=times.astype("int16"), symbol=name, gap_day=gap.values,
             gap_adj=restated.values, last=(x.close/x.open-1).values,
             span=np.log(x.high/x.low).to_numpy(), dollar=(x.close*x.volume).values)), labels


def reduce_source(source, size, digest):
    info = dict(url=URL, bytes=size, sha256=digest)
    if PIN.exists() and digest != json.loads(PIN.read_text())["sha256"]:
        raise ValueError("External stock archive has changed")
    frame, count, processed, skipped, names = [], 0, 0, 0, set()
    with zipfile.ZipFile(source) as arc:
        files = [k for k in sorted(arc.namelist()) if re.fullmatch(r"stocks_us/1d/[A-Z]{1,5}\.csv", k)]
        for j, p in enumerate(files):
            symbol = Path(p).stem
            if symbol in names:
                raise ValueError(f"{symbol} duplicated")
            names.add(symbol)
            with arc.open(p) as part:
                data = pd.read_csv(part, usecols=FIELDS)
            x, total = compact(data, symbol)
            count += total
            if len(x):
                # Full double precision for gap classification; size and RTH
                # ratios below are rounded only for broad accuracy diagnostics.
                for field in ("last", "span", "dollar"):
                    x[field] = x[field].astype("float32")
                frame.append(x)
            else:
                skipped += 1
            processed += len(x)
            if j % 500 == 0:
                print(j, "of", len(files), "rows", processed, flush=True)
    table = pd.concat(frame, ignore_index=True)
    table["symbol"] = table.symbol.astype("category")
    table = table.sort_values(["i", "symbol"]).reset_index(drop=True)
    assert list(table) == COLUMNS and not table.duplicated(["symbol", "i"]).any()
    table.to_parquet(REDUCED, index=False, compression="zstd", compression_level=5, row_group_size=90000)
    info.update(files=len(files), rows=count, processed=processed, no_sessions=skipped,
                reduced=sha(REDUCED), reduced_bytes=REDUCED.stat().st_size)
    META.write_text(json.dumps(info, indent=2)+"\n")
    print(info, flush=True)


def prepare(file=None, download=False):
    STORE.mkdir(exist_ok=True, parents=True)
    if file:
        reduce_source(file, file.stat().st_size, sha(file))
    elif not META.exists() and download:
        with read_url(URL, BYTES) as source:
            reduce_source(source, source.getbuffer().nbytes, hashlib.sha256(source.getbuffer()).hexdigest())
    meta = json.loads(META.read_text())
    if sha(REDUCED) != meta["reduced"] or meta["url"] != URL:
        raise ValueError("Revalidate external data")
    if PIN.exists() and meta != json.loads(PIN.read_text()):
        raise ValueError("Derived ratios differ from reference")
    return meta


def window(days):
    frame = pq.read_table(REDUCED, filters=[("i", ">=", int(days[0])),
                                            ("i", "<=", int(days[-1]))]).to_pandas()
    frame["symbol"] = frame.symbol.astype(str)
    return frame


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--file", type=Path)
    cli.add_argument("--download", action="store_true")
    print(prepare(**vars(cli.parse_args())))
