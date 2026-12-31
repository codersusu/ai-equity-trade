"""Supplementary four-facility clocks for selected July–November stock fills."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

from inputs import CACHE, HOME
from scoring import OUT, publish
import venue_data as tape

FOLDER = CACHE/"season_tape"
PIN = HOME/"season_inputs.csv"
MONTHS = ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11"]
MARKS = [16, 20, 25, 385]


def orders(root=OUT):
    windows = []
    for label in ("summer", "later"):
        t = pd.read_csv(root/f"test/{label}_trades.csv.gz", parse_dates=["date"], keep_default_na=False)
        windows.append(t[t.scenario.eq("base")].assign(window=label))
    b = pd.concat(windows, ignore_index=True)
    b["month"] = b.date.dt.strftime("%Y-%m")
    b = b[b.month.isin(MONTHS)].copy()
    assert set(b.rule) == {"N.up", "N.down", "N.break", "X.65", "X.sec"}
    assert not b.duplicated(["rule", "date", "symbol"]).any()
    assert b.entry.eq(20).all() and b.qty.gt(0).all() and b.outage.eq(0).all()
    return b


def grids(root=OUT):
    data = orders(root)
    result = {}
    for month in MONTHS:
        frame = data[data.month.eq(month)][["date", "symbol"]].drop_duplicates()
        records = frame.merge(pd.DataFrame(dict(minute=MARKS)), how="cross")
        t = records.sort_values(["date", "symbol", "minute"]).reset_index(drop=True)
        t["key"] = t.symbol+"|"+t.date.dt.strftime("%Y%m%d")+"|"+t.minute.map(
            lambda m: tape.clock(tape.START+60*m))
        assert len(t) and t.key.is_unique
        result[month] = t
    return result


def build(root=OUT, download=False, resume=False, workers=1):
    FOLDER.mkdir(exist_ok=True, parents=True)
    registry = tape.sources()
    selected = grids(root)
    jobs = [r for m in MONTHS for r in registry[registry.month.eq(m)].itertuples()]
    with ThreadPoolExecutor(workers) as pool:
        futures = [pool.submit(tape.reduce_file, r, selected[r.month], download, resume,
                               folder=FOLDER, pin=PIN) for r in jobs]
        rows = [f.result() for f in futures]
    table = pd.concat(rows, ignore_index=True).sort_values("file").reset_index(drop=True)
    assert len(table) == 35 and table.file.is_unique
    if tape.PIN.exists():
        refs = pd.read_csv(tape.PIN)
        cols = ["file", "bytes", "rows", "month", "sha256", "center", "url"]
        expected = refs[refs.month.isin(MONTHS)][cols].reset_index(drop=True)
        pd.testing.assert_frame_equal(table[cols], expected)
    if PIN.exists():
        pd.testing.assert_frame_equal(table, pd.read_csv(PIN))
    else:
        publish(table, FOLDER/PIN.name)
    print("Verified", len(table), "files with", table.rows.sum(), "rows", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--resume", action="store_true")
    cli.add_argument("--workers", type=int, default=1, choices=[1, 2, 3])
    build(**vars(cli.parse_args()))
