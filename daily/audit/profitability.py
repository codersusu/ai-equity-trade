"""Can two SEC filing vintages support an annual gross-profitability field?

No securities, ranks or performance data. Read the primary-statement rendering
in the SEC files, retaining each vintage separately, before inspecting examples.
"""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from typing import NamedTuple

from . import filings
from .sources import MB, ROOT, URLS, digest, require

PLAN = ROOT / "spec" / "profitability.json"
COHORT = "20181231"
FILES = {"edgar_fsd": COHORT, "edgar_fsd_next": "20191231"}
GROUPS = (
    "changed_over_100bp",
    "identity_gap_over_1bp",
    "missing_gross_only_candidate",
    "exact_overlap",
    "no_pair_despite_assets",
)
RANGES = ((1, 1999), (2000, 3999), (4000, 4999), (5000, 5999), (7000, 8999), (9000, 9999))


class Fact(NamedTuple):
    tag: str
    version: str
    value: Decimal


class Record(NamedTuple):
    meta: dict
    facts: dict

    def unique(self, field):
        found = self.facts.get(field, ())
        return found[0].value if len(found) == 1 else None

    @property
    def a(self):
        amount = self.unique("assets")
        return amount if amount is not None and amount > 0 else None

    @property
    def direct(self):
        return self.unique("gross") if self.a is not None else None

    @property
    def candidate(self):
        r, c = self.unique("revenue"), self.unique("cost")
        return r - c if self.a is not None and r is not None and c is not None else None

    @property
    def exact(self):
        return self.direct is not None and self.direct == self.candidate

    @property
    def gap(self):
        return (
            self.direct is not None
            and self.candidate is not None
            and abs(self.direct - self.candidate) * 10000 > self.a
        )


def filter_cohort(rows, period):
    """Exclusive exclusions, preserving accession-level denominators."""
    found = {}
    counts = Counter()
    seen = set()
    for r in rows:
        if r["form"] != "10-K":
            continue
        acc = r["adsh"]
        require(acc not in seen, "duplicate filing")
        seen.add(acc)
        if r["fp"] != "FY" or r["period"] != period:
            counts["other_period_or_focus"] += 1
            continue
        if int(r["nciks"]) != 1:
            counts["other_registrant_count"] += 1
            continue
        sic = int(r["sic"] or 0)
        if sic < 1 or sic > 9999:
            counts["unclassified"] += 1
        elif 6000 <= sic <= 6999:
            counts["sic_6"] += 1
        else:
            found[acc] = r
    freq = Counter(int(r["cik"]) for r in found.values())
    done = {k: r for k, r in found.items() if freq[int(r["cik"])] == 1}
    counts["repeated_cik_rows"] = len(found) - len(done)
    require(sum(counts.values()) + len(done) == len(seen), "unaccounted filings")
    return done, {"original_10k": len(seen), "excluded": dict(counts), "retained": len(done)}


def table(path, member, limit):
    rows = filings.read_member(path, member + ".txt", limit * MB)
    return csv.DictReader(rows, delimiter="\t", quoting=csv.QUOTE_NONE)


def map_statements(rows, selected, groups):
    keep = set()
    for r in rows:
        if r["adsh"] not in selected or r["tag"] not in groups or r["inpth"] != "0":
            continue
        statement = "BS" if groups[r["tag"]] == "assets" else "IS"
        if r["stmt"] == statement and r["version"].startswith("us-gaap/"):
            keep.add((r["adsh"], r["tag"], r["version"]))
    return keep


def collect(rows, filings_by_key, groups, shown):
    values = defaultdict(lambda: defaultdict(list))
    seen = set()
    for row in rows:
        key = (row["adsh"], row["tag"], row["version"])
        if key not in shown:
            continue
        kind = groups[row["tag"]]
        if (
            row["ddate"] != COHORT
            or row["uom"] != "USD"
            or row["segments"]
            or row["coreg"]
            or row["qtrs"] != ("0" if kind == "assets" else "4")
        ):
            continue
        require(key not in seen, "numeric key repeated")
        seen.add(key)
        if not row["value"]:
            continue
        value = Decimal(row["value"])
        require(value.is_finite(), "non-finite amount")
        values[row["adsh"]][kind].append(Fact(row["tag"], row["version"], value))
    return {int(r["cik"]): Record(r, dict(values[k])) for k, r in filings_by_key.items()}


def read(path, period, specification):
    filings.rounded_period_note(path)
    groups = {v: k for k, tags in specification.items() for v in tags}
    require(len(groups) == sum(map(len, specification.values())), "overlapping tags")
    selected, flow = filter_cohort(table(path, "sub", 8), period)
    require(len(selected) > 0, "empty filing frame")
    shown = map_statements(table(path, "pre", 200), selected, groups)
    # Stream past the other millions of facts. Never unpack the file or
    # search across different fiscal years or contexts to fill a gap.
    lines = filings.read_member(path, "num.txt", 660 * MB)
    first = next(lines).rstrip("\r\n").split("\t")
    require(first[:2] == ["adsh", "tag"], "unexpected NUM layout")
    rows = csv.DictReader(
        (line for line in lines if line.partition("\t")[2].partition("\t")[0] in groups),
        delimiter="\t",
        fieldnames=first,
        quoting=csv.QUOTE_NONE,
    )
    records = collect(rows, selected, groups, shown)
    facts = Counter(x.tag for r in records.values() for series in r.facts.values() for x in series)
    return records, {
        "cohort": flow,
        "tag_hits": dict(facts),
        "fields": describe_fields(records, specification),
    }


def describe_fields(records, specification):
    out = {}
    for kind in specification:
        count = Counter(len(r.facts.get(kind, ())) for r in records.values())
        out[kind] = {
            "absent": count[0],
            "single": count[1],
            "ambiguous": len(records) - count[1] - count[0],
        }
    out["assets"]["single_nonpositive"] = sum(
        r.unique("assets") is not None and r.a is None for r in records.values()
    )
    return out


def statistics(recs):
    rows = list(recs)
    return {
        "n": len(rows),
        "positive_assets": sum(r.a is not None for r in rows),
        "direct": sum(r.direct is not None for r in rows),
        "negative_direct": sum(r.direct is not None and r.direct < 0 for r in rows),
        "candidate": sum(r.candidate is not None for r in rows),
        "both": sum(r.direct is not None and r.candidate is not None for r in rows),
        "exact": sum(r.exact for r in rows),
        "gap_over_1bp_of_assets": sum(r.gap for r in rows),
        "candidate_only": sum(r.direct is None and r.candidate is not None for r in rows),
        "no_pair_despite_assets": sum(
            r.a is not None and r.direct is None and r.candidate is None for r in rows
        ),
    }


def differs(a, b, threshold_bp):
    """Avoid rounding either ratio before comparison."""
    change = Fraction(a.direct) / Fraction(a.a) - Fraction(b.direct) / Fraction(b.a)
    return abs(change) * 10000 > threshold_bp


def sign(x):
    return int(x > 0) - int(x < 0)


def compare(old, new):
    joined = old.keys() & new.keys()
    pairs = [
        (old[k], new[k]) for k in joined if old[k].direct is not None and new[k].direct is not None
    ]
    return {
        "original": len(old),
        "matched_cik": len(joined),
        "unmatched_cik": len(old) - len(joined),
        "first_only_direct_within_join": sum(
            old[k].direct is not None and new[k].direct is None for k in joined
        ),
        "later_only_direct_within_join": sum(
            old[k].direct is None and new[k].direct is not None for k in joined
        ),
        "direct_in_both": len(pairs),
        "assets_changed": sum(a.a != b.a for a, b in pairs),
        "gross_changed": sum(a.direct != b.direct for a, b in pairs),
        "either_changed": sum(a.direct != b.direct or a.a != b.a for a, b in pairs),
        "different_sign_or_zero": sum(sign(a.direct) != sign(b.direct) for a, b in pairs),
        "opposite_sign": sum(a.direct * b.direct < 0 for a, b in pairs),
        "abs_change_over_1bp": sum(differs(a, b, 1) for a, b in pairs),
        "abs_change_over_100bp": sum(differs(a, b, 100) for a, b in pairs),
    }


def stratum(r, later):
    if r.direct is not None and later and later.direct is not None and differs(r, later, 100):
        return GROUPS[0]
    if r.gap:
        return GROUPS[1]
    if not r.facts.get("gross") and r.candidate is not None:
        return GROUPS[2]
    if r.exact:
        return GROUPS[3]
    if r.a is not None and r.direct is None and r.candidate is None:
        return GROUPS[4]
    return None


def sample(old, new):
    chosen = {}
    counts = {}
    for group in GROUPS:
        eligible = []
        for cik, r in old.items():
            if stratum(r, new.get(cik)) == group:
                key = hashlib.sha256(("R1-gp-v1|" + r.meta["adsh"]).encode()).hexdigest()
                eligible.append((key, cik))
        counts[group] = len(eligible)
        for key, cik in sorted(eligible)[:3]:
            chosen[cik] = {"group": group, "digest": key, "accessions": [old[cik].meta["adsh"]]}
            if group == GROUPS[0]:
                chosen[cik]["accessions"].append(new[cik].meta["adsh"])
    return counts, chosen


def extract(paths):
    plan = json.loads(PLAN.read_bytes())
    require([URLS[f] for f in FILES] == plan["sources"], "review SEC inputs")
    results = {}
    population = []
    for f, period in FILES.items():
        data, info = read(paths[f], period, plan["fields"])
        results[f] = {**info, "aggregates": statistics(data.values())}
        population.append(data)
    old, new = population
    strata, chosen = sample(old, new)
    sic = {
        f"{i:04d}-{j:04d}": statistics(r for r in old.values() if i <= int(r.meta["sic"]) <= j)
        for i, j in RANGES
    }
    require(sum(g["n"] for g in sic.values()) == len(old), "group coverage")
    return {
        "scope_sha256": digest(PLAN),
        "target_label": COHORT,
        "files": results,
        "by_sic": sic,
        "comparison": compare(old, new),
        "stratum_sizes": strata,
        "sample": {str(k): v for k, v in chosen.items()},
    }, population
