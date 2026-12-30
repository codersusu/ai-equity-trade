"""Reconstruct the 18 hourly holdouts with Python's standard library.

Run after the primary simulation. Read the nine local JSON snapshots directly,
using the published session dates and held-fixed early closes. No import of
the data reader, exchange calendars, signal, ledger or performance engine.
The derived audit trail contains states and returns, never raw price levels.
"""
from collections import Counter, defaultdict
from csv import DictReader, DictWriter
from datetime import datetime
import json
from math import isclose, isfinite, prod
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
RAW = ROOT / ".cache" / "raw"
OUT = ROOT / "results"
US = ("America/New_York", "09:30", "11:30", "15:30", 3, "2026-11-27")
CLOCKS = {
    "SPY": US, "QQQ": US, "IWM": US,
    "XIU.TO": ("America/Toronto", "09:30", "11:30", "15:30", 10, ""),
    "ISF.L": ("Europe/London", "08:00", "10:00", "16:00", 16, ""),
    "EXS1.DE": ("Europe/Berlin", "09:00", "11:00", "17:00", 16, ""),
    "1321.T": ("Asia/Tokyo", "09:00", "11:00", "15:00", 22, ""),
    "2800.HK": ("Asia/Hong_Kong", "09:30", "11:30", "15:30", 24, "2026-02-16"),
    "STW.AX": ("Australia/Sydney", "10:00", "12:00", "15:00", 24, ""),
}


def read(stem):
    with (OUT / (stem + ".csv")).open(encoding="utf-8") as file:
        return list(DictReader(file))


def check(expected, actual, *where):
    if not isclose(float(expected), float(actual), rel_tol=2e-7, abs_tol=1e-10):
        raise ValueError(where, expected, actual)


def load(symbol, zone):
    filename = RAW / (symbol + "_60m.json")
    data = json.loads(filename.read_text(encoding="utf-8"))["chart"]["result"][0]
    if data["meta"]["symbol"] != symbol:
        raise ValueError(filename)
    bars = data["indicators"]["quote"][0]
    tz = ZoneInfo(zone)
    rows = {}
    for i, t in enumerate(data["timestamp"]):
        dt = datetime.fromtimestamp(t, tz)
        if dt.year != 2026 or dt.date().isoformat() > "2026-12-22":
            continue
        key = dt.date().isoformat(), dt.strftime("%H:%M")
        if dt.second or key in rows:
            raise ValueError(symbol, key, "duplicate or subminute")
        rows[key] = tuple(None if bars[k][i] is None else round(float(bars[k][i]), 8)
                          for k in ("open", "high", "low", "close", "volume"))
    return rows


def quality(bar):
    if bar is None:
        return "missing"
    if any(x is None or not isfinite(x) or x <= 0 for x in bar[:4]):
        return "no_price"
    o, h, low, c, volume = bar
    if not (low <= o <= h and low <= c <= h):
        return "invalid"
    return "ok" if volume and isfinite(volume) and volume > 0 else "no_volume"


def mark(entry, exit_, costs, accept_zeros=False):
    allow = {"ok", "no_volume"} if accept_zeros else {"ok"}
    if quality(entry) not in allow:
        return "unfilled", 0.
    if quality(exit_) not in allow:
        return "unresolved", -costs
    return "complete", (exit_[0] / entry[0] - 1) - costs


def run():
    path = defaultdict(dict)
    for row in read("daily"):
        if row["rule"].startswith("D."):
            path[row["rule"]][row["date"]] = row
    summary = {x["rule"]: x for x in read("holdout")}
    records = []
    for name, (zone, start, buy, sell, bp, short) in CLOCKS.items():
        seen = load(name, zone)
        up, down = ("D." + d + "." + name for d in "UD")
        if not path[up] or path[up].keys() != path[down].keys():
            raise ValueError(name, "date coverage")
        acc = defaultdict(list)
        counts = Counter()
        for day in sorted(path[up]):
            signal, entry, exit_ = (seen.get((day, time)) for time in (start, buy, sell))
            quality_sig = quality(signal)
            if day == short:
                side = "partial"
            elif quality_sig not in {"ok", "no_volume"}:
                side = "absent"
            else:
                side = up if signal[3] > signal[0] else down if signal[3] < signal[0] else "flat"
            status, ret = mark(entry, exit_, bp / 10000) if side in (up, down) else ("none", 0.)
            alt, price_only = mark(entry, exit_, bp / 10000, True) if status != "none" else ("none", 0.)
            filled = status in {"complete", "unresolved"}
            records.append(dict(symbol=name, date=day, trigger=side, signal_bar=quality_sig,
                                entry_bar=quality(entry), exit_bar=quality(exit_), status=status,
                                price_only_status=alt, price_only_ret=format(price_only, ".12g")))
            counts[side, status] += 1
            for key in (up, down):
                r = path[key][day]
                check(side == key, r["orders"], key, day)
                check(side == key and filled, r["fills"], key, day)
                check(ret if side == key else 0., r["ret"], key, day)
                acc[key].append(price_only if side == key else 0.)
        for key in (up, down):
            check(counts[key, "unresolved"], summary[key]["unresolved"], key)
            check(100 * (prod(1 + r for r in acc[key]) - 1), summary[key]["price_only_pct"], key)
    with (OUT / "hourly_audit.csv").open("w", encoding="utf-8", newline="") as fp:
        out = DictWriter(fp, list(records[0]), lineterminator="\n")
        out.writeheader()
        out.writerows(records)
    print("Independently checked", len(path), "hourly paths,", len(records), "instrument-days.",
          dict(Counter(row["status"] for row in records)))


if __name__ == "__main__":
    run()
