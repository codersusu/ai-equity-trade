"""Recheck every base holdout trip on all FINRA reporting facilities.

One calendar month, four reporting facilities, seven archives. For Q1 2026
re-use the larger, pre-specified four-facility panel. Do not select any
orders based on the availability or the price of external prints.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

from inputs import CACHE, HOME
from scoring import OUT, publish
import venue_data as tape

MONTHS = [str(x) for x in pd.period_range("2023-01", "2025-12", freq="M")]
PIN = HOME/"holdout_inputs.csv"
FOLDER = CACHE/"holdout_tape"


def sources():
    frame = pd.read_csv(HOME/"holdout_sources.csv")
    assert len(frame) == 36*7 and frame.file.is_unique
    frame["month"] = frame.file.str[6:10]+"-"+frame.file.str[10:12]
    frame["center"] = frame.file.str[:4].map(tape.CENTER)
    assert set(frame.month) == set(MONTHS)
    assert frame.url.eq("https://cdn.finra.org/equity/regsho/monthly/"+frame.file).all()
    for month, q in frame.groupby("month"):
        assert q.center.value_counts().to_dict() == {"Q": 4, "D": 1, "B": 1, "N": 1}
        fragment = "sh"+month.replace("-", "")
        files = {c+fragment+s+".zip" for c in tape.CENTER
                 for s in (["_1", "_2", "_3", "_4"] if c == "FNSQ" else [""])}
        assert files == set(q.file)
    return frame


def orders(root=OUT):
    book = pd.read_csv(root/"test/test/trades.csv.gz", keep_default_na=False, na_values=[""],
                       low_memory=False, parse_dates=["date"], dtype={"event": str})
    assert len(book) == 25597 and book.rule.nunique() == 42
    book["mark"] = book.exit_min.where(book.outage == 0, book.exit_plan)
    book["month"] = book.date.dt.strftime("%Y-%m")
    return book


def targets(data):
    ids = ["date", "symbol"]
    both = [data[ids+[col]].rename(columns={col: "minute"}) for col in ("entry_min", "mark")]
    rows = pd.concat(both, ignore_index=True).drop_duplicates()
    t = rows.sort_values(ids+["minute"]).reset_index(drop=True)
    t["key"] = t.symbol+"|"+t.date.dt.strftime("%Y%m%d")+"|"+t.minute.map(
        lambda m: tape.clock(tape.START+60*m))
    assert t.key.is_unique and t.minute.between(0, 389).all()
    return t


def build(root=OUT, download=False, resume=False, workers=1, year=None, also_turnover=False):
    FOLDER.mkdir(exist_ok=True, parents=True)
    inputs = sources()
    months = ["2024-11"]+[m for m in MONTHS if m != "2024-11"]
    if year:
        months = [m for m in months if m.startswith(year)]
    b = orders(root)
    grid = {m: targets(b[b.month == m]) for m in months}
    files = [r for m in months for r in inputs[inputs.month.eq(m)].itertuples()]
    extras = {}
    if also_turnover:
        import turnover_io
        import turn_cases_io
        extras = turnover_io.additional(root, months)
        extra_cases = turn_cases_io.additional(root, months)
        assert not extras.keys() & extra_cases.keys()
        extras.update(extra_cases)
    with ThreadPoolExecutor(workers) as pool:
        tasks = [pool.submit(tape.reduce_file, r, grid[r.month], download, resume,
                             folder=FOLDER, pin=PIN, original_source=HOME/"print_inputs.csv",
                             second=extras.get((r.month, r.center))) for r in files]
        result = pd.concat([job.result() for job in tasks], ignore_index=True)
    result = result.sort_values("file").reset_index(drop=True)
    assert len(result) == len(files)
    if PIN.exists():
        verified = pd.read_csv(PIN)
        pd.testing.assert_frame_equal(result, verified[verified.month.isin(months)].reset_index(drop=True))
    else:
        publish(result, FOLDER/((year or "all")+".csv"))
    print("Verified", len(result), "archives", result.rows.sum(), "rows", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--resume", action="store_true")
    cli.add_argument("--workers", type=int, default=1, choices=[1, 2, 3])
    cli.add_argument("--year", choices=["2023", "2024", "2025"])
    cli.add_argument("--also-turnover", action="store_true", help="reuse fresh NYSE reads for stock pool checks")
    build(**vars(cli.parse_args()))
