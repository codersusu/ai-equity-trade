"""The six months identified in PLAN §31, using four reported trade sources.

Each month's original archive is consumed once in a fresh full build.
Use separate summaries because the additional tickers did not appear in
the primary evidence plan. The selected sample is outcome-dependent.
"""
import argparse
from pathlib import Path

import pandas as pd

import holdout_tape_io as main
from inputs import CACHE, HOME
from scoring import OUT, publish
import turnover_io as alt
import venue_data as tape

MONTHS = ("2023-05", "2023-06", "2023-07", "2023-08", "2024-04", "2025-12")
FOLDER = CACHE/"turn_cases"
PIN = HOME/"turn_cases_inputs.csv"


def targets_by_month(root):
    book = alt.orders(root)
    sample = book[book.rule.eq("X.sec") & book.pool.eq("thin")]
    tail = pd.concat([sample.nlargest(5, "pnl"), sample.nsmallest(5, "pnl")])
    assert len(tail) == 10 and set(tail.month) == set(MONTHS)
    return {m: main.targets(book[book.month.eq(m)]) for m in MONTHS}


def additional(root, months):
    """Provide one alternate set of target minutes to the full-build loader."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    by_month = targets_by_month(root)
    return {(m, c): (by_month[m], FOLDER, PIN)
            for m in MONTHS if m in months for c in ("Q", "B", "D")}


def check_same_archive(r, data, original):
    # The targets differ. Counts and bytes in the original ZIP must match.
    fields = ["file", "url", "month", "center", "bytes", "sha256", "rows"]
    ref = original.loc[original.file.eq(r.file), fields].reset_index(drop=True)
    assert len(ref) == 1
    pd.testing.assert_frame_equal(data[fields].reset_index(drop=True), ref)


def build(root=OUT, download=False, resume=False):
    FOLDER.mkdir(parents=True, exist_ok=True)
    by_month = targets_by_month(root)
    source = main.sources()
    source = source.loc[source.month.isin(MONTHS) & source.center.ne("N")].sort_values(["month", "file"])
    assert len(source) == 36
    results = []
    baseline = pd.read_csv(main.PIN) if main.PIN.exists() else None
    for r in source.itertuples():
        primary = baseline if baseline is not None else pd.read_csv(tape.locations(r.file, main.FOLDER)[1])
        data = tape.reduce_file(r, by_month[r.month], download, resume, folder=FOLDER, pin=PIN)
        check_same_archive(r, data, primary)
        results.append(data)
    combined = pd.concat(results, ignore_index=True).sort_values("file").reset_index(drop=True)
    if PIN.exists():
        pd.testing.assert_frame_equal(combined, pd.read_csv(PIN))
    else:
        publish(combined, FOLDER/PIN.name)
    print("Verified", len(combined), "additional archives covering", combined.rows.sum(), "reports")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--resume", action="store_true")
    build(**vars(cli.parse_args()))
