"""Reconcile observed drawdowns from released daily marks, offline.

    python3 -I -S verify_marks.py

This consumes no prices. It cannot certify the minute extrema or simultaneity
by itself. Use raw_tickets.py --run --risk to repeat that measurement.
"""
import argparse
from collections import defaultdict
import csv
from dataclasses import dataclass
import gzip
import io
import math
from pathlib import Path


HOME = Path(__file__).resolve().parent
RESULTS = HOME/"results"
DAYS_FILE = HOME/"mark_checks.csv.gz"
NAME = "mark_risk.csv"
WINDOWS = ("develop", "validate", "test")
TOL = 3e-10


def records(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as src:
        yield from csv.DictReader(src)


def close(x, y, tolerance=TOL):
    if not math.isclose(x, float(y), abs_tol=tolerance, rel_tol=1e-9):
        raise ValueError(f"{x} vs {y}")


@dataclass(frozen=True)
class Day:
    date: str
    scheduled: int
    observed: int
    close: float
    low: float
    high: float
    drawdown: float
    low_min: int
    high_min: int
    peak_min: int
    trough_min: int

    @classmethod
    def read(cls, t):
        x = cls(t["date"], int(t["scheduled"]), int(t["observed"]),
                *(float(t[k]) for k in ("close", "low", "high", "drawdown")),
                *(int(t[k]) for k in ("low_min", "high_min", "peak_min", "trough_min")))
        assert 0 < x.observed <= x.scheduled <= 390
        assert -1 < x.low <= min(x.close, 0.)+TOL
        assert x.high >= max(x.close, 0.)-TOL
        assert -1 <= x.low_min <= 390 and -1 <= x.high_min <= 390
        assert -1 <= x.peak_min <= x.trough_min <= 390
        floor = (1+x.low)/(1+x.high)-1
        finish = (1+x.close)/(1+x.high)-1
        assert floor-TOL <= x.drawdown <= min(0., x.low, finish)+TOL
        if x.high_min <= x.low_min:
            close(x.drawdown, floor)
        for t, value in ((x.high_min, x.high), (x.low_min, x.low)):
            if t == -1:
                close(value, 0.)
            if t == 390:
                close(value, x.close)
        return x


def book(days):
    """Combine the worst decline *within* a day and from any *earlier* peak."""
    assert days and all(a.date < b.date for a, b in zip(days, days[1:]))
    equity = peak = daily_peak = 1.
    daily_dd = observed_dd = 0.
    peak_time = start = stop = (days[0].date, -1)
    for d in days:
        from_previous_peak = equity*(1+d.low)/peak-1.
        if from_previous_peak < observed_dd:
            observed_dd, start, stop = from_previous_peak, peak_time, (d.date, d.low_min)
        if d.drawdown < observed_dd:
            observed_dd, start, stop = d.drawdown, (d.date, d.peak_min), (d.date, d.trough_min)
        if equity*(1+d.high) > peak:
            peak, peak_time = equity*(1+d.high), (d.date, d.high_min)
        equity *= 1+d.close
        daily_peak = max(daily_peak, equity)
        daily_dd = min(daily_dd, equity/daily_peak-1.)
    assert observed_dd <= daily_dd+TOL and start <= stop
    low = min(days, key=lambda x: x.low)
    totals = sum(d.scheduled for d in days), sum(d.observed for d in days)
    out = dict(active=len(days), scheduled_minutes=totals[0], observed_minutes=totals[1],
               coverage_pct=100*totals[1]/totals[0], complete_days=sum(d.observed == d.scheduled for d in days),
               total_pct=100*(equity-1), close_dd_pct=100*daily_dd, observed_dd_pct=100*observed_dd,
               depth_added_pp=100*(daily_dd-observed_dd), peak_day=start[0], peak_min=start[1],
               trough_day=stop[0], trough_min=stop[1], worst_close_pct=100*min(0., min(d.close for d in days)),
               worst_observation_pct=100*low.low, worst_date=low.date, worst_min=low.low_min,
               worst_date_close_pct=100*low.close, worst_within_day_dd_pct=100*min(d.drawdown for d in days))
    for k in (1, 2):
        hit = [d for d in days if d.low <= -k/100.]
        out[f"down_{k}pct"] = len(hit)
        out[f"close_down_{k}pct"] = sum(d.close <= -k/100. for d in days)
        out[f"positive_close_after_{k}pct"] = sum(d.close > 0. for d in hit)
        assert out[f"close_down_{k}pct"] <= len(hit)
    return out


def verify_coverage(day, group):
    # Each active minute counts once, even when several positions overlap.
    mask = 0
    for t in group:
        a, b = int(t["entry_min"]), int(t["exit_min"])
        assert 0 < a < b <= 390
        mask |= ((1 << (b-a))-1) << a
    assert mask.bit_count() == day.scheduled
    assert all(t["date"] == day.date for t in group)
    close(math.fsum(float(t["contribution"]) for t in group), day.close)


def calculate(root, evidence=DAYS_FILE):
    marks = {}
    for r in records(evidence):
        k = r["window"], r["rule"], r["date"]
        assert k not in marks
        marks[k] = (Day.read(r), int(r["fills"]))
    summaries = []
    for window in WINDOWS:
        area = root/("test" if window == "test" else "validate")
        summary = {r["rule"]: r for r in records(area/"summary.csv")
                   if r["window"] == window and r["scenario"] == "base"}
        assert len(summary) == 42
        trades = defaultdict(list)
        for trade in records(area/window/"trades.csv.gz"):
            assert trade["window"] == window
            trades[trade["rule"], trade["date"]].append(trade)
        calendar = list(records(area/window/"daily.csv.gz"))
        for name, line in sorted(summary.items()):
            days = []
            fills = 0
            for r in calendar:
                date = r["date"]
                group = trades.pop((name, date), None)
                if group:
                    day, count = marks.pop((window, name, date))
                    assert len(group) == count
                    verify_coverage(day, group)
                    fills += count
                    days.append(day)
                    close(day.close, r[name+"/base"])
                else:
                    close(0., r[name+"/base"])
            data = book(days)
            assert fills == int(line["trades"]) and len(calendar) == int(line["days"])
            assert data["active"] == int(line["active"])
            close(data["total_pct"], line["total_pct"], 1e-6)
            close(data["close_dd_pct"], line["max_dd_pct"], 1e-6)
            close(data["worst_close_pct"], line["worst_day_pct"], 1e-6)
            summaries.append(dict(window=window, rule=name, fills=fills, **data))
        assert not trades
    assert not marks and len(summaries) == 126
    return summaries


def encode(rows):
    sink = io.StringIO(newline="")
    writer = csv.DictWriter(sink, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    for r in rows:
        writer.writerow({k: format(v, ".10g") if isinstance(v, float) else v for k, v in r.items()})
    return sink.getvalue().encode("utf-8")


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=RESULTS, help="Results tree to read")
    cli.add_argument("--build", action="store_true", help="Create the new summary in that tree")
    args = cli.parse_args()
    checks = calculate(args.out)
    payload = encode(checks)
    report = args.out/"test"/NAME
    if args.build:
        with report.open("xb") as f:
            f.write(payload)
    assert report.read_bytes() == payload
    print(len(checks), "accounts and periods,", sum(t["active"] for t in checks),
          "active account-days,", sum(t["fills"] for t in checks), "trades reconciled")


if __name__ == "__main__":
    main()
