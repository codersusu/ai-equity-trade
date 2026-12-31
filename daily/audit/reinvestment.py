"""SPY trust distributions versus primary-market units. Never infer broker cash."""

import json
import re
from collections import Counter
from datetime import date
from decimal import Decimal as D
from itertools import pairwise

from . import calendars, distributions, markets, nav_check
from .sources import CACHE, REFERENCE, ROOT, digest, require

PLAN = ROOT / "spec" / "reinvestment.json"
CONTROL = ROOT / "evidence" / "reinvestment_checks.json"
LOT = 50_000
OFFSETS = range(-3, 4)
REPORTS = (*range(2006, 2012), "2011A")
KEYS = (
    "spy_nav",
    "spy_distributions",
    "cal_XNYS",
    "spy_prospectus_2006",
    *(f"spy_annual_{y}" for y in REPORTS),
)


def inputs():
    manifest = json.loads(REFERENCE.read_bytes())["sources"]
    meta = {}
    paths = {}
    for key in KEYS:
        row = manifest[key]
        sha = row["sha256"]
        require(re.fullmatch(r"[a-f0-9]{64}", sha), "invalid reference")
        path = CACHE / "objects" / sha
        require(
            path.is_file() and path.stat().st_size == row["bytes"] and digest(path) == sha,
            f"obtain the original main input for {key}",
        )
        meta[key] = sha
        paths[key] = path
    return paths, meta


def number(token):
    return 0 if token == "—" else int(token.replace(",", ""))


def labels(text, year):
    distributions.distribution_table(text, year)
    token = r"(\d{1,3}(?:,\d{3})+|—)"

    def pair(pattern):
        found = re.findall(pattern, text, flags=re.IGNORECASE)
        require(len(found) == 1, "check reinvestment labels")
        return [number(v) for v in found[0]]

    if year < 2009:
        records = pair(
            r"Dividend reinvestment SPDRs issued[. ]+" + " ".join([token] * 6) + r" SPDRs redeemed"
        )
        require("only in Creation Unit size aggregations of 50,000 SPDRs" in text, "issue size")
        return list(zip(records[::2], records[1::2]))
    if year == 2009:
        require(
            "Effective October 30, 2009" in text
            and "no longer available" in text
            and "only in Creation Unit size aggregations of 50,000 SPDRs" in text,
            "discontinuation or size",
        )
    if year == 2010:
        require(
            "Effective October 30, 2009" in text and "was discontinued" in text,
            "discontinuation confirmation",
        )
    units = pair(
        r"(?:Units|Shares) issued from reinves(?:t)?ment (?:of )?distributions[. ]+"
        + " ".join([token] * 3)
        + r" (?:Units|Shares) redeemed"
    )
    amounts = pair(
        r"Proceeds from reinvestment of distributions[. ]+" + " ".join([token] * 3) + r" Cost of"
    )
    return list(zip(units, amounts))


def trust(paths):
    doc = distributions.flatten(paths["spy_prospectus_2006"].read_bytes())
    require(
        "at the close of business on each SPDR distribution date" in doc
        and "Trustee generally uses" in doc,
        "trust distribution wording",
    )
    records = {}
    counts = Counter()
    for name in REPORTS:
        year = int(str(name)[:4])
        text = distributions.flatten(paths[f"spy_annual_{name}"].read_bytes())
        for i, rec in enumerate(labels(text, year)):
            y = str(year - i)
            if int(y) < 2006:
                continue
            require(records.setdefault(y, rec) == rec, "change in annual reinvestment")
            counts[y] += 1
    return {
        y: {"units": n, "usd": a, "repeated_in_n_reports": counts[y]}
        for y, (n, a) in records.items()
    }


def load_daily(paths, lo, hi):
    sessions = sorted(calendars.read_sessions(paths["cal_XNYS"], lo, hi))
    nav, units = {}, {}
    with markets.sheet(paths["spy_nav"]) as tab:
        for i, row in enumerate(tab.iter_rows(values_only=True)):
            if i == 3:
                require(row[:3] == ("Date", "NAV", "Shares Outstanding"), "NAV columns")
            if i < 4 or not isinstance(row[1], (int, float)):
                continue
            t = markets.parse_date(row[0], "%d-%b-%Y")
            if not lo <= t < hi:
                continue
            require(t not in nav and row[1] > 0, "duplicate or bad NAV")
            nav[t] = D(str(row[1]))
            x = row[2]
            if type(x) in (float, int) and x > 0 and int(x) == x:
                units[t] = int(x)
    require(set(sessions) == set(nav), "NAV date gap")
    return sessions, nav, units


def read_dates(paths, lo, hi):
    dates = []
    with markets.sheet(paths["spy_distributions"]) as tab:
        for row in tab.iter_rows(min_row=2, values_only=True):
            if row[1] != "SPY":
                continue
            ex, rec, pay = [markets.parse_date(row[i], "%m/%d/%Y") for i in (3, 4, 5)]
            if not lo <= pay < hi:
                continue
            if ex == nav_check.FLAG:
                require(rec == nav_check.RECORD and pay == ex, "disputed row changed")
            else:
                require(ex < rec <= pay, "check cash dates")
            dates.append((ex, rec, pay))
    require(len({t[2] for t in dates}) == len(dates), "duplicate pay date")
    return sorted(dates)


def residues(sessions, units, lo, hi):
    return {
        t: (units[t] - units[prev]) % LOT if prev in units and t in units else None
        for prev, t in pairwise(sessions)
        if lo <= t < hi
    }


def event_match(sessions, changes, dates):
    """Report all offsets and preserve unavailable ex/record comparisons."""
    result = {}
    for ex, record, pay in dates:
        j = sessions.index(pay)
        require(j >= 3 and j + 3 < len(sessions), "offset range")
        result[str(pay)] = {
            "ex": str(ex),
            "record": str(record),
            "ex_residual": changes.get(ex),
            "record_residual": changes.get(record),
            "offsets_with_residual": [i for i in OFFSETS if changes.get(sessions[j + i])],
            "offsets_unavailable": [i for i in OFFSETS if changes.get(sessions[j + i]) is None],
        }
    return result


def dollars(pairs, expected):
    """A rounding diagnostic at decimal precision carried by the downloaded values."""
    mark = sum((n * price for n, price in pairs), D(0))
    band = D("0.5") + sum(n * D(1).scaleb(price.as_tuple().exponent) / 2 for n, price in pairs)
    return {
        "marked_usd": format(mark, "f"),
        "minus_report_usd": format(mark - expected, "f"),
        "illustrative_half_unit_band_usd": format(band, "f"),
        "inside_band": abs(mark - expected) <= band,
    }


def section(sessions, nav, units, dates, year, reported):
    lo, hi = date(year - 1, 10, 1), date(year, 10, 1)
    changes = residues(sessions, units, lo, hi)
    payments = [e for e in dates if lo <= e[2] < hi]
    require(len(payments) == 4, "expected four payment rows")
    events = event_match(sessions, residues(sessions, units, sessions[0], hi), payments)
    hits = {t: v for t, v in changes.items() if v}
    counts = {
        str(j): sum(j in e["offsets_with_residual"] for e in events.values()) for j in OFFSETS
    }
    marks = [(n, nav[t]) for t, n in hits.items()]
    checks = {}
    for offset in OFFSETS:
        matches = [(sessions[sessions.index(p) + offset], p) for _, _, p in payments]
        if {t for t, _ in matches if t in hits} == set(hits) and hits:
            checks[str(offset)] = dollars(
                [(hits[t], nav[p]) for t, p in matches if t in hits], reported["usd"]
            )
    # Diagnostic only. Multiple residual dates may map to the same payment.
    # This never enters the single-offset criterion in verdict().
    grouped = []
    outside = []
    for t, n in hits.items():
        possible = [p for _, _, p in payments if sessions.index(t) - sessions.index(p) in OFFSETS]
        if len(possible) != 1:
            outside.append(str(t))
        else:
            grouped.append((n, nav[possible[0]]))
    return {
        "sessions": len(changes),
        "unknown_parent_residues": outside,
        "payment_nav_within_three_sessions_diagnostic": dollars(grouped, reported["usd"])
        if not outside
        else None,
        "unknown_changes": [str(t) for t, n in changes.items() if n is None],
        "events": events,
        "counts": counts,
        "nonzero_residues": {str(t): n for t, n in hits.items()},
        "residual_units": sum(hits.values()),
        "minus_report_units": sum(hits.values()) - reported["units"],
        "nav_on_change": dollars(marks, reported["usd"]),
        "nav_on_payment_if_all_residues_mapped": checks,
    }


def verdict(rows):
    controls = [rows[str(y)] for y in (2007, 2008, 2009)]
    matches = {str(i): sum(s["counts"][str(i)] for s in controls) for i in OFFSETS}
    offsets = [int(k) for k, n in matches.items() if n == 12]
    complete = all(
        not s["unknown_changes"] and all(not e["offsets_unavailable"] for e in s["events"].values())
        for s in controls
    )
    aligned = (
        len(offsets) == 1
        and complete
        and all(
            len(s["nonzero_residues"]) == 4
            and str(offsets[0]) in s["nav_on_payment_if_all_residues_mapped"]
            for s in controls
        )
    )
    exact = all(s["minus_report_units"] == 0 for s in controls)
    negative = rows["2011"]
    clean = not (
        negative["unknown_changes"]
        or negative["nonzero_residues"]
        or negative["minus_report_units"]
    )
    return {
        "control_counts": matches,
        "complete": complete,
        "unique_full_offset": offsets[0] if aligned else None,
        "all_control_unit_totals_exact": exact,
        "negative_clean": clean,
        "can_check_target_date": aligned and exact and clean,
    }


def controls(paths, hashes):
    spec = json.loads(PLAN.read_bytes())
    require(
        spec["unit"] == LOT
        and spec["control"] == ["2006-10-01", "2009-09-30"]
        and spec["transition"] == ["2009-10-01", "2010-09-30"]
        and spec["negative_control"] == ["2010-10-01", "2011-09-30"],
        "plan changed",
    )
    reported = trust(paths)
    daily = load_daily(paths, date(2006, 9, 29), date(2011, 10, 1))
    dates = read_dates(paths, date(2006, 10, 1), date(2011, 10, 1))
    sections = {str(y): section(*daily, dates, y, reported[str(y)]) for y in range(2007, 2012)}
    return {
        "spec_sha256": digest(PLAN),
        "hashes": hashes,
        "annual": reported,
        "sections": sections,
        "tests": verdict(sections),
    }


def main():
    result = controls(*inputs())
    require(result == json.loads(CONTROL.read_bytes()), "control comparisons changed")
    print("Verified fund distribution controls, transition and post-plan checks.")


if __name__ == "__main__":
    main()
