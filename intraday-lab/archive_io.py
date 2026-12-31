"""Public monthly Finnhub mirror and historical S&P membership snapshots.

This is an optional, large follow-up to the original 34 tests. Upstream
Git LFS content SHA-256 values were locked before running the transfer.
There is no API key or brokerage connection. No code from these sources
is imported. Run from intraday-lab.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from pathlib import Path
import shutil

from sources import RAW, fetch


def manifest():
    with Path("archive_inputs.csv").open(encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    if len(rows) != 63 or len({r["file"] for r in rows}) != 63:
        raise ValueError("Expected 2 membership references and 61 monthly archives")
    return rows


def acquire(offline=False, workers=2, first="2014-12", last="2019-12"):
    rows = [r for r in manifest() if r["used_for"]=="membership" or
            first <= r["file"][5:12] <= last]
    RAW.mkdir(exist_ok=True, parents=True)
    missing = sum(int(r["reference_bytes"]) for r in rows if not (RAW / r["file"]).exists())
    if not offline and missing + 2_000_000_000 > shutil.disk_usage(RAW).free:
        raise OSError("Insufficient space for archive and processing")
    print("New download:", round(missing/1e9, 3), "GB. Files to check:", len(rows), flush=True)
    if workers < 1 or workers > 4:
        raise ValueError("Use 1 to 4 workers")
    errors = []
    with ThreadPoolExecutor(workers) as pool:
        futures = {pool.submit(fetch, r, offline):r["file"] for r in rows}
        for job in as_completed(futures):
            try:
                job.result()
                print("Verified", futures[job], flush=True)
            except Exception as e:
                print("Failed", futures[job], type(e).__name__, str(e)[:190], flush=True)
                errors.append(futures[job])
    if errors:
        raise RuntimeError(f"Unverified files: {errors}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--offline", action="store_true")
    cli.add_argument("--workers", type=int, default=2)
    cli.add_argument("--first", default="2014-12")
    cli.add_argument("--last", default="2019-12")
    acquire(**vars(cli.parse_args()))
