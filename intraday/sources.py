"""Verify frozen inputs and compare *prices*, never fill holes from another source."""
import csv
import hashlib
import json
import shutil
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen
from zipfile import ZipFile

import exchange_calendars as xc
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / ".cache"
RESULTS = ROOT / "results"
FIELDS = ["open", "high", "low", "close", "volume"]
DAILY = "SPY QQQ IWM XIU.TO EXS1.DE 1321.T XLB XLE XLF XLI XLK XLP XLU XLV XLY".split()
FILES = {"prsdro.csv.gz", "rockin.zip", "qqq.parquet", "deer5.parquet"}
FILES.update(s + "daily" for s in DAILY)


def _daily(path, symbol):
    result = json.loads(path.read_bytes())["chart"]["result"][0]
    meta = result["meta"]
    if meta["symbol"] != symbol:
        raise ValueError(f"{path}: symbol mismatch")
    dates = pd.to_datetime(result["timestamp"], unit="s", utc=True)
    dates = dates.tz_convert(meta["exchangeTimezoneName"]).tz_localize(None).normalize()
    quote = result["indicators"]["quote"][0]
    bars = pd.DataFrame({k: quote[k] for k in FIELDS}, index=dates, dtype="float64")
    bars = bars.sort_index().loc["2009":"2025"]
    if bars.empty or bars.index.has_duplicates:
        raise ValueError(f"{symbol}: empty or duplicate session dates")
    return bars, [symbol, meta["currency"], meta["exchangeTimezoneName"]]


def daily(symbol):
    """Local session date, unfilled Yahoo OHLCV. Run verify() first."""
    return _daily(CACHE / (symbol + "daily"), symbol)[0]


def fingerprint(path, name):
    """Ignore volatile Yahoo metadata, adjusted close and the Kaggle ZIP envelope."""
    if name.endswith("daily"):
        bars, identity = _daily(path, name.removesuffix("daily"))
        # Deterministic field order, explicit nulls, round-trip precision for binary64.
        payload = bars.to_csv(date_format="%Y-%m-%d", float_format="%.17g",
                              na_rep="null", lineterminator="\n")
        data = (json.dumps(identity) + "\n" + payload).encode("utf-8")
        return "local-OHLCV-v1", hashlib.sha256(data).hexdigest()
    if name == "rockin.zip":
        with ZipFile(path) as archive:
            if archive.namelist() != ["spy_1min_2008_2021_cleaned.csv"]:
                raise ValueError(f"Unexpected ZIP member(s) in {name}")
            with archive.open(archive.namelist()[0]) as src:
                return "inner-csv", hashlib.file_digest(src, "sha256").hexdigest()
    with path.open("rb") as src:
        return "bytes", hashlib.file_digest(src, "sha256").hexdigest()


def _check(path, item):
    name = item["file"]
    kind, digest = fingerprint(path, name)
    if kind != item["scope"] or digest != item["sha256"]:
        raise ValueError(f"{name}: expected {item['scope']} {item['sha256']}, "
                         f"got {kind} {digest}. Stop and audit the change. "
                         "Do not replace the frozen manifest.")


def _download(item, target):
    request = Request(item["url"], headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(3):
        try:
            with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
                path = Path(tmp) / item["file"]
                with urlopen(request, timeout=90) as src, path.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                _check(path, item)
                path.replace(target)
            return
        except (URLError, TimeoutError) as exc:
            code = getattr(exc, "code", None)
            if attempt == 2 or (code is not None and code < 500):
                raise
            time.sleep(2 ** attempt)


def verify():
    with (ROOT / "inputs.csv").open(newline="", encoding="utf-8") as src:
        items = list(csv.DictReader(src))
    if len(items) != len(FILES) or {i["file"] for i in items} != FILES:
        raise ValueError("Missing or repeated source in inputs.csv")
    CACHE.mkdir(exist_ok=True)
    for item in items:
        target = CACHE / item["file"]
        if not target.exists():
            print(f"Downloading {target.name}", flush=True)
            _download(item, target)
        else:
            _check(target, item)
    print(f"Verified {len(items)} sources", flush=True)


def _minutes(name, sessions):
    if name.endswith(".parquet"):
        bars = pd.read_parquet(CACHE / name).rename(columns=str.lower)
    else:
        bars = pd.read_csv(CACHE / name).rename(columns={"date": "timestamp"})
    ts = pd.to_datetime(bars.pop("timestamp"), format="%Y-%m-%d %H:%M:%S")
    if name == "rockin.zip":
        ts += pd.Timedelta(hours=2)
    bars.index = pd.DatetimeIndex(ts)
    bars = bars.between_time("09:30", "15:59")
    bars = bars.loc[bars.index.normalize().isin(sessions)]
    # Keep one copy of identical OHLCV bars. Exclude all conflicting timestamps.
    bars = bars[FIELDS].reset_index().drop_duplicates().set_index("timestamp")
    return bars.loc[~bars.index.duplicated(keep=False) & (bars.volume > 0)].sort_index()


def _endpoints(bars):
    """Fixed minutes only. The last continuous minute need not match the auction."""
    first = bars.at_time("09:30").open
    last = bars.at_time("15:59").close
    first.index = first.index.normalize()
    last.index = last.index.normalize()
    return pd.concat([first, last], axis=1)


def _stats(label, frame):
    # Denominator for errors is always the comparison source (column suffix _ref).
    for year, sub in [("all", frame), *frame.groupby(frame.index.year)]:
        row = dict(pair=label, year=year, matched=len(sub))
        for field in ("open", "close"):
            price, ref = sub[field], sub[field + "_ref"]
            error = (price - ref).abs()
            bp = error / ref * 10000
            row.update({
                field + "_median_ratio": (price / ref).median(),
                field + "_median_abs_usd": error.median(),
                field + "_within_cent": int((error <= 0.0100001).sum()),
                field + "_median_abs_bp": bp.median(),
                field + "_p95_abs_bp": bp.quantile(.95),
                field + "_max_abs_bp": bp.max(),
                field + "_worst_time": bp.idxmax(),
            })
        if "volume_ref" in sub:
            row["median_volume_ratio"] = (sub.volume / sub.volume_ref).median()
        else:
            # Price scale may differ across files, e.g. retroactive distributions.
            # Remove a common per-day multiplier solely for this diagnostic.
            err = ((sub.close / sub.close_ref) / (sub.open / sub.open_ref) - 1).abs() * 10000
            row.update(scale_free_median_abs_bp=err.median(),
                       scale_free_p95_abs_bp=err.quantile(.95),
                       scale_free_over_10bp=int((err > 10).sum()))
        yield row


def crosscheck():
    """Summary by year; no raw vendor prices or individual bars exported."""
    calendar = xc.get_calendar("XNYS", start="2009-01-01", end="2025-12-31")
    schedule = calendar.schedule
    sessions = schedule.index[schedule.close - schedule.open == pd.Timedelta("390min")]
    spy = _minutes("prsdro.csv.gz", sessions)
    rockin = _minutes("rockin.zip", sessions)
    rows = []
    # Negative clock controls. Because RTH is filtered first, no overnight matches.
    for offset in (0, -1, 1):
        ref = rockin.shift(offset, freq="min")
        overlap = spy.join(ref, how="inner", rsuffix="_ref")
        rows.extend(_stats(f"SPY_vs_Rockin_{120 + offset}min", overlap))
    del rockin, ref, overlap
    qqq = _minutes("qqq.parquet", sessions[(sessions.year >= 2014) & (sessions.year <= 2023)])
    for symbol, bars in [("SPY", spy), ("QQQ", qqq)]:
        ref = daily(symbol)[["open", "close"]]
        joint = _endpoints(bars).join(ref, how="inner", rsuffix="_ref")
        rows.extend(_stats(symbol + "_vs_Yahoo", joint.where(joint > 0).dropna()))
    RESULTS.mkdir(exist_ok=True)
    table = pd.DataFrame(rows)
    table.to_csv(RESULTS / "crosscheck.csv", index=False, float_format="%.8g")
    print(table.loc[table.year == "all"].to_string(index=False))


if __name__ == "__main__":
    verify()
    crosscheck()
