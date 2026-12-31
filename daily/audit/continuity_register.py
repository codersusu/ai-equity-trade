"""Separate annual prospectus coverage, directory identity and historical ticker linkage."""

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from . import fund_continuity as fc
from . import horizon_inputs as hx
from .continuity_inputs import archive, normalize
from .reading_inputs import checked
from .sources import MB, REFERENCE, URLS, digest, require

PLAN = fc.PLAN.with_name("continuity_register.json")
RESULTS = fc.RESULTS.with_name("continuity_register.json")
SOURCES = ("series_2019", "series_2020", "series_2021")


@dataclass
class Registry:
    full: set = field(default_factory=set)
    series: set = field(default_factory=set)
    pairs: set = field(default_factory=set)
    by_symbol: dict = field(default_factory=lambda: defaultdict(set))
    class_assignments: dict = field(default_factory=lambda: defaultdict(set))
    partition: Counter = field(default_factory=Counter)

    def add(self, r):
        g = r["CIK Number"]
        s = r["Series ID"]
        c = r["Class ID"]
        if not (
            re.fullmatch("[0-9]{1,10}", g)
            and int(g) > 0
            and re.fullmatch("S[0-9]{9}", s)
            and re.fullmatch("C[0-9]{9}", c)
        ):
            self.partition["incomplete_id"] += 1
            return
        k = (int(g), s, c)
        self.partition["repeated" if k in self.full else "valid"] += 1
        self.series.add(s)
        self.pairs.add((s, c))
        self.full.add(k)
        self.class_assignments[c].add((int(g), s))
        label = normalize(r["Class Ticker"])
        if label not in ("", "[null]"):
            self.by_symbol[label].add(k)
        else:
            self.partition["blank_ticker_among_valid_rows"] += 1

    def tally(self):
        return {
            "rows": sum(self.partition[k] for k in ("incomplete_id", "repeated", "valid")),
            "status": dict(self.partition),
            "series": len(self.series),
            "pairs": len(self.pairs),
            "class_id_conflicts": sum(len(v) > 1 for v in self.class_assignments.values()),
            "ticker_strings": len(self.by_symbol),
            "ticker_has_multiple_ids": sum(len(v) > 1 for v in self.by_symbol.values()),
        }


def roster(path):
    out = Registry()
    with path.open(newline="", encoding="latin-1") as source:
        for r in csv.DictReader(source):
            out.add(r)
    return out


def membership(r, reg):
    if r.key in reg.full:
        return "all_three"
    if (r.series, r.cl) in reg.pairs:
        return "pair_only"
    if r.series in reg.series:
        return "series_only"
    return "absent"


def track(rows, regs):
    return {
        "n": len(rows),
        "membership": {
            name: dict(Counter(membership(r, reg) for r in rows)) for name, reg in regs.items()
        },
        "exact_history": dict(
            Counter(
                "".join("1" if r.key in reg.full else "0" for reg in regs.values()) for r in rows
            )
        ),
        "ever_series": sum(any(r.series in reg.series for reg in regs.values()) for r in rows),
        "ever_pair": sum(any((r.series, r.cl) in reg.pairs for reg in regs.values()) for r in rows),
    }


def label_stage(r, reg):
    name = r.labels[2]
    choices = reg.by_symbol.get(name, ())
    if not name:
        return "blank"
    if not choices:
        return "not_in_directory"
    if len(choices) > 1:
        return "multiple_including_id" if r.key in choices else "multiple_excluding_id"
    return "one_correct" if r.key in choices else "one_wrong"


def symbols(rows, reg):
    inputs = Counter(r.labels[2] for r in rows if r.labels[2])
    return {
        "n": len(rows),
        "nonblank": inputs.total(),
        "distinct_nonblank": len(inputs),
        "unique_nonblank": sum(v == 1 for v in inputs.values()),
        "matched_links_before_resolving": sum(
            len(reg.by_symbol.get(t, ())) * n for t, n in inputs.items()
        ),
        "distinct_ids_before_resolving": len({k for t in inputs for k in reg.by_symbol.get(t, ())}),
        "linkage": dict(Counter(label_stage(r, reg) for r in rows)),
        "by_id_presence": {
            m: dict(Counter(label_stage(r, reg) for r in rows if membership(r, reg) == m))
            for m in ("all_three", "pair_only", "series_only", "absent")
        },
    }


def compare(early, late, registries):
    a = list(early.selection.values())
    b = [r for r in late.selection.values() if r.ten is not None]
    by_result = defaultdict(list)
    for r in a:
        by_result[fc.match(r, late, True)].append(r)
    return {
        "directory": {name: reg.tally() for name, reg in registries.items()},
        "earlier": track(a, registries),
        "later": track(b, registries),
        "earlier_by_rr_status": {k: track(z, registries) for k, z in by_result.items()},
        "earlier_ticker_to_last": symbols(a, registries["series_2021"]),
    }


def audit(fetch=False):
    plan = json.loads(PLAN.read_bytes())
    require(
        plan["inputs"] == list(SOURCES)
        and plan["follows"] == json.loads(fc.PLAN.read_bytes())["id"],
        "changed coverage audit",
    )
    meta = json.loads(REFERENCE.read_bytes())["sources"]
    hashes = {}
    regs = {}
    for k in SOURCES:
        require(meta[k]["url"] == URLS[k], "different register")
        regs[k] = roster(checked(meta[k], 12 * MB, fetch))
        hashes[k] = meta[k]["sha256"]
    parent = json.loads(fc.RESULTS.read_bytes())
    prior = json.loads(hx.RESULTS.read_bytes())
    require(
        parent["plan_sha256"] == digest(fc.PLAN)
        and parent["reference_sha256"] == digest(hx.RESULTS),
        "changed parent",
    )
    a, b = [archive(y, prior, fetch) for y in hx.ARCHIVES]
    require(all(v == parent[k] for k, v in fc.analyze(a, b).items()), "membership differs")
    return {
        "spec_sha256": digest(PLAN),
        "prior_sha256": digest(fc.RESULTS),
        "directory_sha256": hashes,
        "interpretation": "Different calendar snapshots and archives. Exact reporting keys are not proof of trading, economic continuity or live operation.",
        **compare(a, b, regs),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="If absent, fetch the two fixed RR annual files and three CSV directories",
    )
    ref = json.loads(RESULTS.read_bytes())
    require(
        ref["spec_sha256"] == digest(PLAN) and ref["prior_sha256"] == digest(fc.RESULTS),
        "changed inputs",
    )
    require(audit(parser.parse_args().fetch) == ref, "directory linkage changed")
    print(
        "Verified both RR cohorts, all linkage checks and three published SEC directory snapshots."
    )


if __name__ == "__main__":
    main()
