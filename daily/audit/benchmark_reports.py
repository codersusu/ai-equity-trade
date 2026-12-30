"""Audit published September NAV returns only. This module has no trading prices or strategies."""

import json
import re
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal as D
from itertools import pairwise
from math import prod

from . import distributions as dist
from .sources import QQQ_ANNUALS, ROOT, SPY_ANNUALS, digest, require

PLAN = ROOT / "spec" / "benchmark_reports.json"
YEARS = range(2001, 2012)
BP = D(10000)
HALF = D("0.5")


def once(pattern, text):
    hits = re.findall(pattern, text, re.IGNORECASE)
    require(len(hits) == 1, f"review report layout {pattern[:48]}")
    return hits[0]


def rates(text, count):
    """Integer bp. Negative amounts can put the % before or after a closing parenthesis."""
    pattern = r"(?:-\d+\.\d\d%|\(\d+\.\d\d\)%|\(\d+\.\d\d%\)|\d+\.\d\d%)"
    clean = text.replace("−", "-").replace(" ", "")
    parts = re.findall(pattern, clean)
    require("".join(parts) == clean and len(parts) == count, "sign, precision or column count")
    return [int(D(x.strip("()%-")) * 100) * (-1 if x[0] in "(-" else 1) for x in parts]


def highlights(s, year, symbol):
    if symbol == "SPY":
        dist.distribution_table(s, year)
        count = 6 if year == 2001 else 5
    else:
        count = 5
        name = "Nasdaq-100" if year < 2007 else "PowerShares QQQ"
        require(
            (name + " Trust, Series 1").lower() in s[:600].lower()
            and f"year ended september 30, {year}" in s.lower(),
            "review QQQ fund and fiscal dates",
        )
        head = once(
            r"Financial Highlights.{0,30}?Year Ended September 30, (.{1,289}?)"
            r"Net asset value, beginning of",
            s,
        )
        require(
            [int(y) for y in re.findall(r"\b\d{4}\b", head)] == list(range(year, year - 5, -1)),
            "misaligned QQQ financial highlights",
        )
        require(
            "assumes the reinvestment of dividends" in s.lower()
            and "does not have a dividend reinvestment program" in s.lower(),
            "recheck QQQ reinvestment convention",
        )
    require("split" not in s.lower(), "review unit changes before linking NAV boundaries")

    def boundary(label):
        nums = once(
            r"Net asset value, " + label + r" of (?:year|period)[. ]+((?:\$?\s*\d+\.\d\d\s*)+)", s
        )
        vals = re.findall(r"\d+\.\d\d", nums)
        require(len(vals) == count, "bad NAV column count")
        return vals

    row = once(r"Total investment return(?: ?\(\d+\))?[. ]+(.{2,110}?)ratios", s)
    obs = zip(boundary("beginning"), boundary("end"), rates(row, count), strict=True)
    return {year - i: (a, b, r) for i, (a, b, r) in enumerate(obs) if year - i in YEARS}


def comparison(s, year, symbol):
    """Only horizons fully inside the study. QQQ early supplements end in December."""
    if symbol == "QQQ":
        if year < 2006:
            require(f"12/31/{year}" in s or f"12/31/{year % 100:02d}" in s, "review dates")
            return {}
        require(f"From Inception to 09/30/{year}" in s, "review QQQ comparison date")
        header = "1 year 5 year since inception"
        sep = "Close"
        horizons = (1, 5)
    else:
        if year < 2005:
            require("return based on nav" not in s.lower(), "unexpected NAV supplement")
            return {}
        header = "one year five year ten year" if year < 2007 else "1 year 5 year 10 year"
        sep = "Bid/Ask"
        horizons = (1, 5, 10)
    require(s.lower().count(header) == 2, "wrong return comparison headers")
    left, middle, _ = s.lower().split(header)
    require(
        re.search(r"cumm?ulative total returns?", left[-150:])
        and re.search(r"(?:average annual|annualized) total returns?", middle[-150:]),
        "return order",
    )
    cells = re.findall(
        r"Return Based on NAV[. ]+(.{2,70}?)Return Based on " + sep, s, re.IGNORECASE
    )
    require(len(cells) == 2, "comparison rows")
    cumulative, annual = (rates(row, 3) for row in cells)
    require(cumulative[0] == annual[0], "two different one-year returns")
    return {h: (cumulative[i], annual[i]) for i, h in enumerate(horizons) if year - h + 1 in YEARS}


def read(paths, symbol, label, acc, filename):
    tag = symbol.lower() + "_annual_"
    index = dist.flatten(paths[f"{tag}index_{label}"].read_bytes())
    raw = paths[f"{tag}{label}"].read_bytes()
    year = int(label[:4])
    require(filename.encode() in raw[:1800], "document name mismatch")
    if symbol == "SPY":
        require("CIK : 0000884394" in index, "SPY identity")
        period, accepted = dist.index_info(index, acc, filename, label.endswith("A"))
    else:
        require(
            "CIK : 0001067839" in index
            and "Form N-30B-2 " in index
            and acc in index
            and filename in index,
            "QQQ identity",
        )
        period = date.fromisoformat(once(r"Period of Report (\d{4}-\d\d-\d\d)", index))
        accepted = datetime.fromisoformat(once(r"Accepted (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", index))
    require(period == date(year, 9, 30) and accepted.date() > period, "review filing dates")
    s = dist.flatten(raw)
    return accepted, highlights(s, year, symbol), comparison(s, year, symbol)


def gross(bps, offset=0):
    return 1 + (D(bps) + offset) / BP


def rounding(series, quotes):
    """Each printed percentage may be half a basis point off in either direction.

    Transform the printed geometric annual return back to its cumulative equivalent.
    A nonempty intersection is necessary for one common value, never sufficient for
    matching conventions. Report distances in bp of cumulative return.
    """
    total, annual = quotes
    n = len(series)
    chain = [prod(gross(r, x) for r in series) for x in (-HALF, 0, HALF)]
    bounds = [(gross(total, x), gross(annual, x) ** n) for x in (-HALF, HALF)]
    lower = max(chain[0], *bounds[0])
    upper = min(chain[2], *bounds[1])
    return {
        "reported_total_bp": total,
        "reported_annualized_bp": annual,
        "cumulative_minus_display_bp": round(float((chain[1] - gross(total)) * BP), 6),
        "cumulative_overlap": max(chain[0], bounds[0][0]) <= min(chain[2], bounds[1][0]),
        "annualized_overlap": max(chain[0], bounds[0][1]) <= min(chain[2], bounds[1][1]),
        "joint_overlap": lower <= upper,
        "gap_bp": round(float(max(D(0), lower - upper) * BP), 6),
    }


def summarize(series, first):
    """Fiscal endpoints only. No assumption of intrayear recovery."""
    require(len(series) > 0 and min(series) > -10000, "invalid annual amounts")
    peak = wealth = D(1)
    peak_fy = first - 1
    worst = D(0)
    date_pair, recovery = None, None
    curve = {}
    for year, r in enumerate(series, first):
        wealth *= gross(r)
        curve[year] = wealth
        if wealth >= peak:
            peak, peak_fy = wealth, year
        loss = wealth / peak - 1
        if loss < worst:
            worst, date_pair = loss, (peak_fy, year)
    if date_pair:
        start, bottom = date_pair
        level = curve.get(start, D(1))
        recovery = next((y for y in curve if y > bottom and curve[y] >= level), None)

    def pct(x):
        return round(float(100 * (x - 1)), 7)

    levels = [prod(gross(r, x) for r in series) for x in (-HALF, 0, HALF)]
    return {
        "total_pct_lower_mid_upper": [pct(x) for x in levels],
        "cagr_pct_lower_mid_upper": [pct(x ** (D(1) / len(series))) for x in levels],
        "negative_years": sum(r < 0 for r in series),
        "years_ge_50_pct": sum(r >= 5000 for r in series),
        "years_ge_100_pct": sum(r >= 10000 for r in series),
        "min_max_bp": [min(series), max(series)],
        "endpoint_drawdown_pct": round(float(worst * 100), 7),
        "peak_trough_recovery": [*date_pair, recovery] if date_pair else None,
    }


def screen(records, checks, start, end):
    bad = [
        tag
        for (y, n), (tag, ck) in checks.items()
        if start <= y - n + 1 <= y <= end and not ck["joint_overlap"]
    ]
    if bad:
        return {"withheld_due_to": sorted(bad)}
    return summarize([records[y] for y in range(start, end + 1)], start)


def fund(paths, symbol, windows):
    sources = SPY_ANNUALS if symbol == "SPY" else QQQ_ANNUALS
    finals = {}
    changes = []
    count = 0
    for name, (acc, file) in sources.items():
        name = str(name)
        fy = int(name[:4])
        if fy not in YEARS:
            continue
        accepted, lines, comps = read(paths, symbol, name, acc, file)
        count += len(lines)
        if name.endswith("A"):
            prior, old, quotes = finals[fy]
            require(
                accepted > prior and old.keys() == lines.keys() and quotes == comps,
                "recheck amendment chronology and comparison tables",
            )
            for y in old:
                require(old[y][:2] == lines[y][:2], "amended NAV values need review")
                if old[y][2] != lines[y][2]:
                    changes.append([name, y, old[y][2], lines[y][2]])
        else:
            require(fy not in finals, "duplicate filing")
        finals[fy] = accepted, lines, comps
    qty = defaultdict(int)
    records = {}
    for _, lines, _ in finals.values():
        for year, row in lines.items():
            require(records.setdefault(year, row) == row, "conflicting financial highlights")
            qty[year] += 1
    require(set(records) == set(YEARS), "incomplete fiscal coverage")
    for a, b in pairwise(YEARS):
        require(records[a][1] == records[b][0], "NAV discontinuity, review unit change")
    rates_bp = {y: records[y][2] for y in YEARS}
    checks = {}
    for year, (_, _, comparisons) in finals.items():
        for n, quotes in comparisons.items():
            seq = [rates_bp[y] for y in range(year - n + 1, year + 1)]
            checks[year, n] = (f"{year}-{n}y", rounding(seq, quotes))

    # The nine common terms cancel algebraically, even if a common factor is uncertain.
    first, last = YEARS[0], YEARS[-1]
    require(
        not any(
            n == 1 and y in (first, last) and not chk["joint_overlap"]
            for (y, n), (_, chk) in checks.items()
        ),
        "conflicting outer year",
    )
    edge = [
        float(round(gross(rates_bp[last], off) / gross(rates_bp[first], -off), 8))
        for off in (-HALF, 0, HALF)
    ]
    return {
        "columns_including_superseded": count,
        "amendments_report_year_old_new_bp": changes,
        "post_amendment_occurrences": {str(y): qty[y] for y in YEARS},
        "annual_financial_highlights_bp": {str(y): rates_bp[y] for y in YEARS},
        "comparison_tables": dict(checks.values()),
        "windows": {f"{a}-{b}": screen(rates_bp, checks, a, b) for a, b in windows},
        "replacement_ratio_lower_mid_upper": edge,
        "first_two_years_only": screen(rates_bp, checks, first, first + 1),
    }


def audit(paths):
    windows = json.loads(PLAN.read_bytes())["windows_fy"]
    require(windows == [[2001, 2011], [2001, 2010], [2002, 2011]], "check registered windows")
    return {
        "plan_sha256": digest(PLAN),
        "scope": "September fiscal-year tables only. No market prices or account returns.",
        **{symbol: fund(paths, symbol, windows) for symbol in ("SPY", "QQQ")},
    }
