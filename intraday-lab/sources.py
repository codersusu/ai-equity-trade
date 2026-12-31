"""Fetch the frozen, public research inputs. No account or API keys.

Raw inputs always stay local. The manifest is read-only. Identical semantic
history is accepted if a web service changes just its quote-page metadata.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import shutil
import time
import urllib.error
import urllib.request
import zipfile

import pandas as pd

RAW = Path(".cache/raw")
FIELDS = ["open", "high", "low", "close", "volume"]
LAST = "2026-12-22"
FUNDS = ("SPY", "QQQ", "IWM")


def yahoo(path):
    payload = json.loads(path.read_bytes())["chart"]["result"][0]
    meta = payload["meta"]
    name, interval = path.name.split(".json")[0].split("_")
    if meta["symbol"] != name or meta["dataGranularity"] not in (
            ["60m", "1h"] if interval == "60m" else ["1d"]):
        raise ValueError(f"{name}: wrong series or interval")
    def local(seconds):
        return pd.to_datetime(seconds, utc=True, unit="s").tz_convert(
            meta["exchangeTimezoneName"]).tz_localize(None)
    t = local(payload["timestamp"])
    if interval == "1d":
        t = t.normalize()
    frame = pd.DataFrame(payload["indicators"]["quote"][0], index=t)[FIELDS].astype(float)
    start = "2025-01-02" if interval == "60m" else "1999-12-01"
    frame = frame.sort_index().loc[start:LAST].copy()
    if frame.empty or frame.index.has_duplicates:
        raise ValueError(f"{name}: missing or duplicated time keys")
    frame["dividend"], frame["split"] = 0., 1.
    for category in ["dividends", "splits"]:
        for ev in payload.get("events", {}).get(category, {}).values():
            day = local(ev["date"]).normalize()
            loc = frame.index.searchsorted(day)
            if loc < len(frame) and frame.index[loc].normalize() == day:
                if category == "dividends":
                    frame.loc[frame.index[loc], "dividend"] += ev["amount"]
                else:
                    frame.loc[frame.index[loc], "split"] *= ev["numerator"] / ev["denominator"]
    # Fix rounding for hashes AND input to the experiments.
    return frame.round(8)


def fingerprint(path, mode):
    if mode == "local_ohlcv_events":
        payload = yahoo(path).to_csv(float_format="%.8f", lineterminator="\n",
                                     date_format="%Y-%m-%dT%H:%M:%S")
        return hashlib.sha256(payload.encode()).hexdigest()
    if mode == "zip_members":
        h = hashlib.sha256()
        with zipfile.ZipFile(path) as pack:
            for info in sorted(pack.infolist(), key=lambda i: i.filename):
                with pack.open(info) as member:
                    x = hashlib.file_digest(member, "sha256").hexdigest()
                h.update(f"{info.filename}\t{x}\n".encode())
        return h.hexdigest()
    if mode != "bytes":
        raise ValueError(mode)
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch(row, offline):
    path = RAW / row["file"]
    mode = row["scope"]
    if not path.exists():
        if offline:
            raise FileNotFoundError(path)
        # Keep the original filename for format-sensitive parsers.
        temp = RAW / "partial" / path.name
        temp.parent.mkdir(exist_ok=True)
        for j in range(3):
            try:
                req = urllib.request.Request(row["url"],
                                             headers={"User-Agent": "Independent financial research (public data for statistical review)"})
                with urllib.request.urlopen(req, timeout=180) as r, temp.open("wb") as target:
                    shutil.copyfileobj(r, target, 1024 * 1024)
                break
            except urllib.error.HTTPError as error:
                if (error.code < 500 and error.code != 429) or j == 2:
                    raise
                time.sleep(max(int(error.headers.get("Retry-After", "0")), 5 * (j + 1)))
            except (TimeoutError, urllib.error.URLError):
                if j == 2:
                    raise
                time.sleep(5 * (j + 1))
        actual = fingerprint(temp, mode)
        if actual == row["sha256"]:
            temp.replace(path)
    else:
        actual = fingerprint(path, mode)
    if actual != row["sha256"]:
        raise ValueError(f"{path}: version mismatch, got {actual}. Do not replace the reference digest.")


def verify(offline, groups=None):
    RAW.mkdir(exist_ok=True, parents=True)
    with open("inputs.csv", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            if groups and not set(row["used_for"].split("+")).intersection(groups):
                continue
            print("checking", row["file"], flush=True)
            fetch(row, offline)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--offline", action="store_true")
    cli.add_argument("--only", choices=["spy", "screens", "panel", "world", "costs"], nargs="+")
    args = cli.parse_args()
    verify(args.offline, args.only)
