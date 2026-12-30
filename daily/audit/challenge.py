"""Falsification attempt for the pre-specified conjunction, using only artificial log gaps."""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from math import comb, fsum, log, sqrt
from statistics import NormalDist

import numpy as np

from . import inference
from .sources import CACHE, ROOT, digest, require, save_json

CHALLENGE = ROOT / "spec" / "inference_challenge.json"
REFERENCE = ROOT / "evidence" / "inference_challenge.json"


def no_loss_diagnostic(plan, law):
    """Exact marginal calculation for two independent loss components per observation.

    The common and idiosyncratic components have the same weight. Conditional
    on the total jump count J in one series, its average is normally distributed.
    The known-sigma normal test is just a reference, distinct from the joint screen.
    """
    require(
        plan["innovation_correlation"] == 0.5
        and law["ar1"] == 0
        and law["law"] == "centered_negative_jump",
        "formula requires equally weighted iid components",
    )
    p, v, n = law["probability"], law["variance_share"], plan["months"]
    require(0 < p < 1 and 0 < v < 1 and 0 < n <= 300, "invalid jump mixture")
    std = plan["target_annual_long_run_log_sd"] / sqrt(12)
    loss = std * sqrt(v / (2 * p * (1 - p)))
    no_event = 2 * p * loss
    # Conditional mean of each month's gap in the absence of both jump sources.
    conditional_se = std * sqrt((1 - v) / n)
    cutoff = NormalDist().inv_cdf(1 - plan["familywise_alpha"] / 2) * std / sqrt(n)
    size_by_count = []
    for j in range(2 * n + 1):
        mass = comb(2 * n, j) * p**j * (1 - p) ** (2 * n - j)
        mean = no_event - j * loss / n
        probability = NormalDist().cdf((mean - cutoff) / conditional_se)
        size_by_count.append(mass * probability)
    none_one, none_both = (1 - p) ** (2 * n), (1 - p) ** (3 * n)
    return {
        "expected_component_events_per_column": 2 * n * p,
        "shock_delta_log_gap": -loss,
        "conditional_annual_log_gap_no_jump": no_event * 12,
        "p_no_jump_one_named_column": none_one,
        "p_no_jump_both_columns": none_both,
        "p_at_least_one_column_without_jump": 2 * none_one - none_both,
        "marginal_known_sigma_normal_first_gate": fsum(size_by_count),
        "marginal_known_sigma_normal_first_gate_and_no_jump": size_by_count[0],
    }


def setup():
    extra = json.loads(CHALLENGE.read_bytes())
    base = json.loads(inference.PLAN.read_bytes())
    require(ROOT / extra["inherits"] == inference.PLAN, "unexpected baseline")
    require(
        set(extra["overrides"]) == {"master_seed", "initialization_months", "null_mechanisms"}
        and base["master_seed"] != extra["overrides"]["master_seed"],
        "only change seed, burn-in and synthetic mechanisms",
    )
    original = json.loads(inference.REFERENCE.read_bytes())
    require(
        digest(inference.PLAN) == original["spec_sha256"]
        and digest(ROOT / "audit" / "inference.py") == original["code_sha256"],
        "check previously calibrated design and code",
    )
    return base | extra["overrides"]


def run(workers=1):
    plan = setup()
    size = plan["independent_batches"]
    cases, theory = {}, {}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for i, law in enumerate(plan["null_mechanisms"]):
            name = law["name"]
            if law["law"] == "normal":
                calculated = {"half_life_months": log(0.5) / log(law["ar1"])}
            else:
                calculated = no_loss_diagnostic(plan, law)
            theory[name] = {k: round(v, 10) for k, v in calculated.items()}
            batches = list(
                pool.map(partial(inference.single_batch, plan=plan), [(i, j) for j in range(size)])
            )
            cases[name] = inference.pack(np.stack(batches), plan)
            print("Completed", name, flush=True)
    return {
        "challenge_sha256": digest(CHALLENGE),
        "code_sha256": digest(ROOT / "audit" / "challenge.py"),
        "original_evidence_sha256": digest(inference.REFERENCE),
        "market_data_used": False,
        "pairs_per_mechanism": size * plan["pairs_per_batch"],
        "scenarios": cases,
        "analytical": theory,
        "joint_warning_global_null_rate_over_6pct": [
            k for k, v in cases.items() if v["joint_check"]["any_false_global"]["rate"] > 0.06
        ],
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--workers", type=int, default=1)
    args = cli.parse_args()
    require(args.workers > 0, "positive worker count required")
    report = run(args.workers)
    out = CACHE / "inference_challenge.json"
    out.parent.mkdir(exist_ok=True, parents=True)
    save_json(out, report)
    print("Saved .cache/inference_challenge.json")
    if REFERENCE.is_file():
        if json.loads(REFERENCE.read_bytes()) != report:
            raise SystemExit("Synthetic challenge differs from reference. Inspect inputs and code.")
        print("Exact match to evidence/inference_challenge.json")
