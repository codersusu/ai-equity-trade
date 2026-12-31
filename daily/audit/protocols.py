"""Verify the round-one protocol log or print unexecuted design cells.

The number of files, Git revisions and design cells are different quantities.
None counts as a portfolio return test. Publication dates cannot certify that
the author had no prior knowledge. Read each protocol for what was already known.
"""

import argparse
import json
import re
import subprocess
from collections import Counter
from functools import cache

from . import design, replay
from .sources import ROOT, digest, require

REGISTRY = ROOT / "evidence" / "protocols.jsonl"
KINDS = {"check", "extend", "simulation", "fixture", "proposal"}


def records():
    return [json.loads(line) for line in REGISTRY.read_text(encoding="utf-8").splitlines()]


def history():
    """Compare with the complete repository locally. Never contact a remote."""

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True)

    require(
        git("rev-parse", "--is-shallow-repository").strip() == "false", "full Git history required"
    )
    text = git("log", "--relative", "--format=%H", "--reverse", "--name-only", "--", "spec")
    revisions = {}
    commit = None
    for line in text.splitlines():
        if not line:
            continue
        if re.fullmatch(r"[a-f0-9]{40}", line):
            commit = line
        elif re.fullmatch(r"spec/[a-z0-9_]+\.json", line):
            require(commit is not None, "missing revision")
            revisions.setdefault(line[5:-5], []).append(commit)
    require(not git("status", "--porcelain", "--", "spec"), "uncommitted protocol changes")
    return revisions


def audit(rows, expected=None):
    @cache
    def evidence(name):
        return json.loads((ROOT / "evidence" / f"{name}.json").read_bytes())

    names = {path.stem for path in (ROOT / "spec").glob("*.json")}
    require(
        {r["spec"] for r in rows} == names and len(rows) == len(names),
        "protocol inventory mismatch",
    )
    revisions = {}
    for row in rows:
        key = row["spec"]
        source = ROOT / "spec" / f"{key}.json"
        require(row["sha256"] == digest(source), f"changed spec {key}")
        require(row["subject"].strip() and row["kind"] in KINDS, f"bad topic {key}")
        versions = row["revisions"]
        require(
            versions
            and all(re.fullmatch(r"[a-f0-9]{40}", v) for v in versions)
            and len(versions) == len(set(versions)),
            f"bad revisions {key}",
        )
        revisions[key] = versions
        group = row["replay"]
        require(
            group in replay.TASKS or (group == "local" and key == "catalogue"),
            f"unknown replay {key}",
        )
        if key == "round2":
            require(row["evidence"] is None and row["kind"] == "proposal", "keep proposal separate")
            continue
        target = row["evidence"]
        require(
            row["kind"] != "proposal"
            and isinstance(target, str)
            and re.fullmatch(r"[a-z0-9_]+(:[a-z0-9_]+)?", target),
            f"missing check target {key}",
        )
        name, _, field = target.partition(":")
        data = evidence(name)
        if name == "round1":
            require(field in data["checks"] and group == "main", f"unknown section for {key}")
        else:
            require(data and not field, f"empty evidence or invalid section for {key}")
    if expected is not None:
        require(revisions == expected, "Git history differs from the published protocol log")
    cells = list(design.candidate_cells(design.read_draft()))
    return {
        "spec_files": len(rows),
        "revisions_across_files": sum(len(r) for r in revisions.values()),
        "git_history_checked": expected is not None,
        "document_types": dict(Counter(row["kind"] for row in rows)),
        "round_1_declared_strategy_return_tests": 0,
        "round_2_status": "proposal_only",
        "proposed_variants": len({c[0] for c in cells}),
        "unexecuted_cells": len(cells),
        "proposed_primary_cells": [list(row[:3]) for row in cells if row[-1]],
    }


def proposed():
    plan = design.read_draft()
    return [
        {
            "variant": signal,
            "capital_usd": capital,
            "cost": cost,
            "primary": primary,
            "status": plan["status"],
        }
        for signal, capital, cost, primary in design.candidate_cells(plan)
    ]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--history", action="store_true", help="also check full local Git history")
    cli.add_argument("--pending", action="store_true", help="include proposed, unexecuted cells")
    args = cli.parse_args()
    result = audit(records(), history() if args.history else None)
    if args.pending:
        result["proposals"] = proposed()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
