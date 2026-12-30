"""Calibration with invented monthly log differences. No prices or trading strategy.

Use OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python -m audit.inference --workers 3
for the full run. Each batch has independent seeds for data and block sampling.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from math import sqrt
from statistics import NormalDist

import numpy as np

from .sources import CACHE, ROOT, digest, require, save_json

PLAN = ROOT / "spec" / "inference_audit.json"
REFERENCE = ROOT / "evidence" / "inference.json"
NORMAL = NormalDist()
# Critical values for one-sided p <= 0.025 and p <= 0.05 respectively.
Z = np.array([NORMAL.inv_cdf(0.975), NORMAL.inv_cdf(0.95)])
T = {
    5: np.array([2.7764451051977934, 2.1318467863266495]),
    10: np.array([2.262157162798205, 1.833112932656237]),
}
MEASURES = ("any_false_global", "detect_A_partial", "false_B_partial")


def selection_error(looks, correlation, alpha, order=4096):
    """Integrate over the common normal component of equicorrelated null z statistics."""
    require(looks >= 1 and 0 <= correlation < 1 and 0 < alpha < 1, "invalid selection assumptions")
    # Midpoint quadrature. At the highest planned correlation a sparse Gaussian
    # rule was not accurate enough for the seven decimal places in the output.
    require(order > 0, "positive quadrature order required")
    z = (np.arange(order) + 0.5) * (20.0 / order) - 10.0
    w = np.exp(-z * z / 2)
    cut = NORMAL.inv_cdf(1 - alpha)
    below = np.array([NORMAL.cdf((cut - sqrt(correlation) * x) / sqrt(1 - correlation)) for x in z])
    return float(1 - (w @ (below**looks)) / w.sum())


def shocks(rng, shape, law, rho):
    """Two unit-variance innovations with Pearson correlation rho and possible common tail events."""
    require(0 <= rho < 1, "nonnegative correlation less than one required")
    base_shape = (*shape, 3)
    z = rng.standard_normal(base_shape)
    if law["law"] == "t5_common_scale":
        z *= np.sqrt(3 / rng.chisquare(5, size=(*shape, 1)))
    elif law["law"] == "centered_negative_jump":
        p, share = law["probability"], law["variance_share"]
        require(0 < p < 1 and 0 < share < 1, "invalid jump model")
        jumps = (p - (rng.random(base_shape) < p)) / sqrt(p * (1 - p))
        z = sqrt(1 - share) * z + sqrt(share) * jumps
    else:
        require(law["law"] == "normal", "unknown shock law")
    return sqrt(rho) * z[..., :1] + sqrt(1 - rho) * z[..., 1:]


def draw(rng, plan, law):
    phi = law["ar1"]
    require(-1 < phi < 1, "stationary cases only")
    m, n = plan["pairs_per_batch"], plan["months"]
    innovations = shocks(
        rng, (n + plan["initialization_months"], m), law, plan["innovation_correlation"]
    )
    innovations *= (1 - phi) * plan["target_annual_long_run_log_sd"] / sqrt(12)
    if phi:
        for i in range(1, len(innovations)):
            innovations[i] += phi * innovations[i - 1]
    return np.ascontiguousarray(innovations[-n:].transpose(1, 2, 0))


def oracle_se(n, phi, annual):
    """Exact stationary AR(1) standard error. Gaussian critical values are exact only under normality."""
    marginal = annual / sqrt(12) * sqrt((1 - phi) / (1 + phi))
    factor = 1 + 2 * sum((1 - i / n) * phi**i for i in range(1, n))
    return marginal * sqrt(factor / n)


def nw_se(x, lags):
    n = x.shape[-1]
    require(0 <= lags < n, "bad HAC lag")
    a = x - x.mean(axis=-1, keepdims=True)
    total = (a * a).sum(axis=-1)
    for k in range(1, lags + 1):
        total += 2 * (1 - k / (lags + 1)) * (a[..., k:] * a[..., :-k]).sum(axis=-1)
    require(np.all(total > 0), "nonpositive HAC variance")
    return np.sqrt(total) / n


def group_se(x, q):
    require(q in T and x.shape[-1] % q == 0, "equal groups with tabulated critical values required")
    sub = x.reshape(*x.shape[:-1], q, -1).mean(axis=-1)
    se = sub.std(axis=-1, ddof=1) / sqrt(q)
    require(np.all(se > 0), "no cross-group variation")
    return se


def block_weights(rng, n, reps, length):
    """Stationary, circular bootstrap. Counts suffice for linear statistics (here the mean).

    Uniform random increments modulo n restart the path at a fresh independent
    uniform position. Otherwise advance by one, wrapping at the right boundary.
    Subtracting one from each count centers each bootstrap sum under H0.
    """
    require(
        length >= 1 and n > 1 and reps > 0 and n * reps < 2**31, "invalid resampling dimensions"
    )
    step = rng.integers(n, size=(reps, n), dtype=np.int32)
    step[:, 1:][rng.random((reps, n - 1)) >= 1 / length] = 1
    np.cumsum(step, axis=1, dtype=np.int32, out=step)
    step %= n
    step += (n * np.arange(reps, dtype=np.int32))[:, None]
    return np.bincount(step.ravel(), minlength=n * reps).reshape(reps, n).astype(float) - 1


def tail_decisions(weights, paths, observed_means):
    """Return decisions before Holm, jointly resampling the two columns in each pair."""
    m, k, n = paths.shape
    samples = (paths.reshape(m * k, n) @ weights.T).reshape(m, k, -1)
    tests = []
    for avg in observed_means:
        counts = np.count_nonzero(samples >= avg[..., None] * n, axis=-1)
        p = (counts + 1) / (weights.shape[0] + 1)
        tests.append(p[..., None] <= np.array([0.025, 0.05]))
    return np.stack(tests)


def holm(gates):
    """Last axes are two hypotheses and two ordered thresholds."""
    require(gates.shape[-2:] == (2, 2) and gates.dtype == bool, "two boolean gates per comparison")
    strict, regular = gates[..., 0], gates[..., 1]
    require(np.all(~strict | regular), "unordered test thresholds")
    return regular & strict.any(axis=-1, keepdims=True)


def single_batch(index, plan):
    """Rates per independent simulation batch, not treating shared draws as independent data."""
    case, batch = index
    law = plan["null_mechanisms"][case]
    seed = [plan["master_seed"], case, batch]
    x = draw(np.random.default_rng(seed + [0]), plan, law)
    n = plan["months"]
    gap = np.array([plan["null_annual_log_gaps"], plan["alternative_annual_log_gaps"]]) / 12
    means = x.mean(axis=-1)[None, :, :] + gap[:, None, :]

    def decisions(se, crit=Z):
        return means[..., None] >= np.asarray(se)[..., None] * crit

    tests = {
        "oracle_gaussian": decisions(
            oracle_se(n, law["ar1"], plan["target_annual_long_run_log_sd"])
        ),
        "iid_z": decisions(x.std(axis=-1, ddof=1) / sqrt(n)),
        "nw5_z": decisions(nw_se(x, plan["newey_west_bartlett_lags"])),
    }
    for q in plan["group_t_contiguous_blocks"]:
        tests[f"group{q}_t"] = decisions(group_se(x, q), T[q])
    for length in plan["expected_block_months"]:
        weights = block_weights(
            np.random.default_rng(seed + [length]),
            n,
            plan["stationary_bootstrap_resamples"],
            length,
        )
        tests[f"sb{length}"] = tail_decisions(weights, x, means)
    tests["joint_check"] = np.logical_and.reduce(
        [value for name, value in tests.items() if name not in ("oracle_gaussian", "iid_z")]
    )
    require(set(tests) == set(plan["comparisons"]), "missing diagnostics")
    # method x mean scenario x simulated pair x hypothesis
    result = holm(np.stack([tests[key] for key in plan["comparisons"]]))
    return np.stack(
        (result[:, 0].any(axis=-1), result[:, 1, :, 0], result[:, 1, :, 1]), axis=-1
    ).sum(axis=1)


def pack(counts, plan):
    trials = plan["pairs_per_batch"] * plan["independent_batches"]
    rates = counts.sum(axis=0) / trials
    se = counts.std(axis=0, ddof=1) / plan["pairs_per_batch"] / sqrt(plan["independent_batches"])
    return {
        method: {
            term: {
                "count": int(counts[:, i, j].sum()),
                "rate": round(float(rates[i, j]), 7),
                "batch_mc_se": round(float(se[i, j]), 7),
            }
            for j, term in enumerate(MEASURES)
        }
        for i, method in enumerate(plan["comparisons"])
    }


def run(workers=1):
    plan = json.loads(PLAN.read_bytes())
    require(
        plan["familywise_alpha"] == 0.05
        and plan["adjustment"] == "Holm"
        and plan["paired_hypotheses"] == 2
        and plan["newey_west_bartlett_lags"] == 5
        and plan["null_annual_log_gaps"] == [0, 0]
        and plan["alternative_annual_log_gaps"][0] > 0
        and plan["alternative_annual_log_gaps"][1] == 0,
        "review hard-coded critical values or hypotheses",
    )
    size = plan["independent_batches"]
    scenarios = {}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for i, law in enumerate(plan["null_mechanisms"]):
            batch_counts = np.stack(
                list(pool.map(partial(single_batch, plan=plan), [(i, j) for j in range(size)]))
            )
            scenarios[law["name"]] = pack(batch_counts, plan)
            print("Completed", law["name"], flush=True)
    family = plan["normal_selection_illustration"]
    return {
        "spec_sha256": digest(PLAN),
        "code_sha256": digest(ROOT / "audit" / "inference.py"),
        "market_data_used": False,
        "pairs_per_mechanism": size * plan["pairs_per_batch"],
        "scenarios": scenarios,
        "warnings_global_null_rate_over_6pct": {
            method: [
                k for k, v in scenarios.items() if v[method]["any_false_global"]["rate"] > 0.06
            ]
            for method in plan["comparisons"]
        },
        "probability_one_or_more_unadjusted_false_positives": [
            {
                "looks": n,
                "correlation": rho,
                "rate": round(selection_error(n, rho, family["unadjusted_one_sided_cutoff"]), 7),
            }
            for n in family["looks"]
            for rho in family["equal_pair_correlation"]
        ],
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--workers", type=int, default=1)
    args = cli.parse_args()
    require(args.workers > 0, "positive worker count required")
    report = run(args.workers)
    out = CACHE / "inference.json"
    out.parent.mkdir(exist_ok=True, parents=True)
    save_json(out, report)
    print("Saved .cache/inference.json")
    if REFERENCE.is_file():
        if json.loads(REFERENCE.read_bytes()) != report:
            raise SystemExit("Synthetic report differs from reference. Inspect inputs and code.")
        print("Exact match to evidence/inference.json")
