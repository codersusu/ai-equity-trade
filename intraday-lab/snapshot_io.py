"""Parse retail-screen snapshots without using terminal or trading APIs."""
import zipfile
from pathlib import Path
import numpy as np
import pandas as pd

RAW = Path(".cache/raw")
BASKET = ["SPY", "QQQ", "IWM"]


def read_week(pack, info):
    with pack.open(info) as f:
        line = f.readline().decode("utf-8-sig").strip()
    sep = "\t" if "\t" in line else ","
    header = line.split(sep)
    has_header = header[0] == "ID"
    if has_header and header[5:8] != BASKET:
        raise ValueError(f"{info.filename}: {header[:10]}")
    if not has_header and (not header[0].isdigit() or len(header) not in (22, 27)):
        raise ValueError(f"unrecognized format {info.filename}")
    with pack.open(info) as f:
        a = pd.read_csv(f, sep=sep, usecols=[1, 5, 6, 7], header=None,
                        skiprows=int(has_header), encoding="utf-8-sig")
    a.columns = ["t"] + BASKET
    stamps = a.pop("t")
    fmt = "%m/%d/%Y %H:%M:%S" if "/" in stamps.iloc[0] else "ISO8601"
    t = pd.DatetimeIndex(pd.to_datetime(stamps, format=fmt))
    keep = (t.hour * 60 + t.minute >= 570) & (t.hour < 16)
    a = a.loc[keep].apply(pd.to_numeric, errors="coerce")
    a.index = t[keep]
    return a


def build():
    weeks, seen, n_same = [], set(), 0
    with zipfile.ZipFile(RAW / "tos.zip") as pack:
        for i in pack.infolist():
            if "week ending" not in i.filename:
                continue
            if i.filename.endswith(("2020 08 14.csv", "2020 08 21.csv")):
                # The screen log was rounded to minutes. Sequence alone cannot date a fill.
                continue
            fingerprint = (i.file_size, i.CRC)
            if fingerprint in seen:
                n_same += 1
                continue
            seen.add(fingerprint)
            try:
                weeks.append(read_week(pack, i))
            except Exception:
                print("Error parsing", i.filename)
                raise
    d = pd.concat(weeks).sort_index()
    del weeks
    dup = d.index.duplicated(keep=False)
    conflict = d[dup].groupby(level=0).nunique(dropna=False).gt(1).any(axis=1)
    bad = conflict[conflict].index
    data = d[~d.index.duplicated() & ~d.index.isin(bad)]
    data = data.where(np.isfinite(data) & data.gt(0))
    print("weekly files", len(seen), "identical files", n_same, "RTH rows", len(d),
          "conflicting times", len(bad), "unique usable timestamps", len(data))
    return data


if __name__ == "__main__":
    df = build()
    print(df.describe(), df.index.min(), df.index.max())
    print(df.groupby(df.index.year).size())
    df.to_parquet(".cache/screens.parquet")
