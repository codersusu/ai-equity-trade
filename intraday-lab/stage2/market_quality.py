"""Independent transaction-cost diagnostics from historical Rule 605.

Original pipe-delimited layout, 66 FR 19814, plan section VI(a).
Venue aggregates over the whole month. They are not event-time quotes,
broker-specific routing probabilities, or actual investor executions.
"""
import argparse
import hashlib
import io
from pathlib import Path
import time
import zipfile

import pandas as pd

from inputs import CACHE, HOME, read_url

DEST = CACHE/"rule605"
WINDOW = pd.period_range("2022-11", "2026-03", freq="M")
FIELDS = "file center yyyymm symbol kind bucket orders received cancelled here away fast a b c d realized effective".split()


def parse(raw, center, month):
    if raw.startswith(b"PK"):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            parts = [z.read(f) for f in z.namelist() if f.lower().endswith((".dat", ".txt"))
                     and not f.startswith("__MACOSX")]
            raw = b"\n".join(parts)
    lines = [x for x in raw.splitlines() if x.startswith(b"T|"+center.encode()+b"|") and b"|11|" in x]
    if not lines:
        raise ValueError(f"No {center} text records in {month}")
    data = pd.read_csv(io.BytesIO(b"\n".join(lines)), sep="|", header=None, usecols=range(18),
                       keep_default_na=False, dtype=str)
    data.columns = FIELDS
    df = data[data.kind == "11"].copy()
    assert df.center.eq(center).all() and df.yyyymm.eq(month.replace("-", "")).all()
    assert set(df.bucket).issubset({"21", "22", "23", "24"})
    for c in ["orders", "received", "cancelled", "here", "away", "fast", "a", "b", "c", "d", "effective"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["exec_shares"] = df.here+df.away
    df["timed"] = df[["fast", "a", "b", "c", "d"]].sum(axis=1)
    # Share counts are rounded separately by some reporters. Diagnose
    # large gaps rather than force equality or rescale the execution fields.
    delta = (df.received-df.cancelled-df.exec_shares).abs()
    omitted = (df.timed-df.exec_shares).abs()
    assert not df.duplicated(["symbol", "bucket"]).any()
    assert df[["orders", "received"]].gt(0).all().all()
    valid = df.effective.notna() & (df.exec_shares > 0) & (omitted <= 5) & (delta <= 5)
    result = df.loc[valid, ["symbol", "bucket", "orders", "received", "cancelled", "exec_shares",
                            "fast", "effective"]].copy()
    result["bucket"] = result.bucket.astype(int)
    return result, [len(df), len(result), int((delta > 5).sum()), int((omitted > 5).sum())]


def ingest(row, local=None):
    key = f"{row.month}-{row.center}"
    if local and (local/key).exists():
        raw = (local/key).read_bytes()
    else:
        raw = read_url(row.url).getvalue()
    ident = hashlib.sha256(raw).hexdigest()
    if hasattr(row, "sha256") and row.sha256 != ident:
        raise ValueError(f"{key} input changed")
    df, counts = parse(raw, row.center, row.month)
    df.to_parquet(DEST/f"{key}.parquet", index=False, compression="zstd")
    summary = pd.DataFrame([[row.month, row.center, row.url, len(raw), ident, *counts]],
        columns="month center url bytes sha256 market_rows usable share_gaps clock_gaps".split())
    summary.to_csv(DEST/f"{key}.csv", index=False)
    print(key, len(raw), counts, flush=True)


def collect(local=None):
    source = HOME/"quality_inputs.csv"
    targets = pd.read_csv(source if source.exists() else CACHE/"605_urls.csv")
    DEST.mkdir(parents=True, exist_ok=True)
    assert set(targets.month) == set(map(str, WINDOW))
    assert set(targets.center) == {"TCDRG", "NITE"} and len(targets) == 2*len(WINDOW)
    assert not targets.duplicated(["month", "center"]).any()
    paths = []
    for row in targets.itertuples():
        path = DEST/f"{row.month}-{row.center}.csv"
        if not path.exists():
            ingest(row, local)
            time.sleep(.8)
        paths.append(path)
    audit = pd.concat([pd.read_csv(x) for x in paths], ignore_index=True)
    audit.to_csv(CACHE/"quality_inputs.csv", index=False)
    if source.exists():
        pd.testing.assert_frame_equal(audit, targets)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--local", type=Path)
    collect(cli.parse_args().local)
