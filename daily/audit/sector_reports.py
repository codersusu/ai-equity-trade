"""Read the four Select Sector common-stock schedules. Keep all security rows local."""

import re
import unicodedata
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import combinations
from typing import NamedTuple

from .sources import require

FUNDS = {
    "consumer discretionary": "XLY",
    "consumer staples": "XLP",
    "energy": "XLE",
    "financial": "XLF",
    "financial services": "XLFS",
    "health care": "XLV",
    "industrial": "XLI",
    "materials": "XLB",
    "real estate": "XLRE",
    "technology": "XLK",
    "utilities": "XLU",
    "communication services": "XLC",
}
FOCAL = {2016: {"XLF", "XLFS", "XLRE"}, 2018: {"XLY", "XLC", "XLK"}}
HEADER = ["Security Description", "Shares", "Value"]
INTEGER = re.compile(r"[1-9]\d{0,2}(?:,\d{3})*")


def clean(s):
    return " ".join(unicodedata.normalize("NFKC", s).split())


def identity(s, loose=False):
    key = re.sub(r"(?:\s*\([a-z]\))+$", "", clean(s)).casefold()
    if loose:
        key = "".join(c for c in key if c.isalnum())
    require(key and any(c.isalpha() for c in key), "empty name")
    return key


def number(s):
    token = s.removeprefix("$").strip()
    require(bool(INTEGER.fullmatch(token)), "expected positive integer in report format")
    return int(token.replace(",", ""))


class Holding(NamedTuple):
    name: str
    shares: int
    value: int

    @property
    def interval(self):
        return tuple(Fraction(2 * self.value + sign, 2 * self.shares) for sign in (-1, 1))


def schedule(rows):
    """Stop once the common-stock section reconciles to the printed total."""
    lines = iter(rows)
    first = next(lines, [])
    require(
        len(first) == 1 and re.fullmatch(r"COMMON STOCKS — \d+\.\d%", first[0]), "expected section"
    )
    positions = []
    pending = ""
    for row in lines:
        label = row[0]
        if label.startswith("TOTAL COMMON STOCKS"):
            require(not pending and positions, "missing holding or incomplete wrapped line")
            if row == ["TOTAL COMMON STOCKS"]:
                row = next(lines, [])
            require(
                len(row) == 2
                and re.fullmatch(r"(?:TOTAL COMMON STOCKS\s*)?\(Cost \$[\d,]+\)", row[0]),
                "unrecognized total",
            )
            require(sum(r.value for r in positions) == number(row[1]), "common-stock total differs")
            return positions
        if len(row) == 1:
            require(not pending, "unexpected continuation")
            if INTEGER.fullmatch(label) or re.fullmatch(r".+ — [\d.]+%", label):
                continue
            require("—" not in label and not label.startswith("TOTAL"), "unknown section")
            pending = label + " "
        else:
            require(len(row) == 3, "unrecognized common-stock row")
            positions.append(Holding(pending + label, number(row[1]), number(row[2])))
            pending = ""
    raise ValueError("missing common-stock total")


def heading(table, period):
    """Title before the first column, also when the two columns are in sibling divs."""
    node = table
    context = ""
    for _ in range(32):
        sibling = node.getprevious()
        if sibling is None:
            node = node.getparent()
            if node is None:
                break
        else:
            node = sibling
            context = clean(node.text_content() + " " + context)[-250:]
            if len(context) > 165:
                break
    month = {6: "June", 9: "September"}[period.month]
    end = f" select sector spdr fund schedule of investments {month} 30, {period.year}".lower()
    funds = [fund for name, fund in FUNDS.items() if "the " + name + end in context.casefold()]
    require(len(funds) == 1 and period.day == 30, "fund heading or period missing")
    return funds[0]


def schedules(page, period):
    data = {}
    active = None
    for table in page.xpath("//table"):
        rows = []
        for row in table.xpath("./tr|./tbody/tr"):
            cells = [clean(c.text_content()) for c in row.xpath("./td|./th")]
            if line := [c for c in cells if c and c != "$"]:
                rows.append(line)
        if not rows or rows[0] != HEADER:
            continue
        if len(rows) > 1 and rows[1][0].startswith("COMMON STOCKS"):
            active = heading(table, period)
            require(active not in data, "duplicate fund")
            data[active] = []
        require(active is not None, "orphan continuation")
        data[active].extend(rows[1:])
    expected = set(FUNDS.values()) - ({"XLC"} if period.year == 2016 else {"XLFS"})
    require(data.keys() == expected, "incorrect historical portfolio set")
    return {k: schedule(v) for k, v in data.items()}


def pct(x):
    return round(float(100 * x), 6)


def pairs(portfolios, year, loose=False):
    members = defaultdict(list)
    values = {}
    totals = {}
    intervals = []
    for fund, rows in portfolios.items():
        values[fund] = {identity(r.name, loose): r.value for r in rows}
        require(len(values[fund]) == len(rows) > 0, "duplicate or empty within portfolio")
        totals[fund] = sum(values[fund].values())
        for r in rows:
            key = identity(r.name, loose)
            low, high = r.interval
            members[key].append((low, high))
            intervals.append((low, high, key, fund))
    hist = Counter(len(v) for v in members.values())
    incompatible = sum(
        max(x[0] for x in v) > min(x[1] for x in v) for v in members.values() if len(v) > 1
    )
    # Post-inspection magnitude check only. Do not forgive a failed interval test.
    worst_gap = max(
        (
            max(mids) - min(mids)
            for v in members.values()
            if len(v) > 1
            for mids in [[(l + h) / 2 for l, h in v]]
        ),
        default=Fraction(0),
    )
    # Price collisions across different keys are diagnostics, never extra matches.
    prior = []
    collisions = 0
    for low, high, key, fund in sorted(intervals):
        prior = [x for x in prior if x[0] >= low]
        collisions += sum(k != key and f != fund for _, k, f in prior)
        prior.append((high, key, fund))
    by_fund = {}
    for f, w in values.items():
        covered = [v for k, v in w.items() if len(members[k]) > 1]
        by_fund[f] = {
            "lines": len(w),
            "shared": len(covered),
            "covered_pct": pct(Fraction(sum(covered), totals[f])),
        }
    details = {}
    nonzero = total = 0
    for a, b in combinations(sorted(values), 2):
        total += 1
        both = values[a].keys() & values[b].keys()
        nonzero += bool(both)
        if both or {a, b} <= FOCAL[year]:
            weights = {f: [Fraction(values[f][k], totals[f]) for k in sorted(both)] for f in (a, b)}
            details[a + "/" + b] = {
                "matched": len(both),
                "covered_pct": {f: pct(sum(w)) for f, w in weights.items()},
                "overlap_pct": pct(sum(map(min, weights[a], weights[b]))),
            }
    return {
        "funds": by_fund,
        "lines": len(intervals),
        "distinct": len(members),
        "multiple": sum(n for v, n in hist.items() if v > 1),
        "multiplicity": {str(k): v for k, v in hist.items()},
        "incompatible_shared_price_intervals": incompatible,
        "post_max_implied_gap_micro_usd": round(worst_gap * 1_000_000)
        if any(v > 1 for v in hist)
        else None,
        "different_key_cross_fund_line_pairs_with_intersecting_prices": collisions,
        "pairs": total,
        "positive_pairs": nonzero,
        "positive_or_focal": details,
    }
