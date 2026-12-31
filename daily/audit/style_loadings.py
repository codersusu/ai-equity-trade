"""Descriptive factor exposures of published research cells through 2011.

The regressors are measured during the same month as the response. None
represent an ex ante signal, portfolio order or account-level performance.
"""

import argparse
import json
from math import fsum, isclose

import numpy as np

from . import factor_audit as mom
from . import styles_inputs as src
from .sources import REFERENCE, ROOT, URLS, digest, require

PLAN = ROOT / "spec/style_loadings.json"
REPORT = ROOT / "evidence/style_loadings.json"
TARGETS = ("big_winner_less_bill", "big_winner_less_neutral")
FF3 = ("mkt", "smb", "hml")
FF5 = (*FF3, "rmw", "cma")
SMALL = "small_winners_minus_losers"
MODELS = {
    "market": ("mkt",),
    "ff3": FF3,
    "ff3_mom": (*FF3, "mom"),
    "ff5": FF5,
    "ff5_mom": (*FF5, "mom"),
    "ff5_small": (*FF5, SMALL),
}
WINDOWS = {k: v for k, v in mom.SEGMENTS.items() if k != "april_2009"}


def intercept_se(influence, lag):
    """Uncorrected Bartlett HAC for a single coefficient's influence terms."""
    q = np.asarray(influence, dtype=float)
    require(
        q.ndim == 1 and np.isfinite(q).all() and type(lag) is int and 0 <= lag < len(q),
        "invalid HAC input",
    )
    cov = fsum([q @ q] + [2 * (1 - k / (lag + 1)) * (q[k:] @ q[:-k]) for k in range(1, lag + 1)])
    require(cov >= -1e-10, "negative HAC variance")
    return max(0.0, cov) ** 0.5


def fit(y, factors, funded):
    """Monthly basis points. The constant and market beta are different quantities."""
    target = np.asarray(y, dtype=float)
    names = list(factors)
    require(
        target.ndim == 1 and "mkt" in names and "constant" not in names and type(funded) is bool,
        "invalid target or factor names",
    )
    n = target.size
    require(
        n > max(len(names) + 1, 12) and all(np.shape(z) == (n,) for z in factors.values()),
        "insufficient or unaligned observations",
    )
    matrix = np.column_stack([np.ones(n), *factors.values()]).astype(float)
    require(
        np.isfinite(matrix).all() and np.isfinite(target).all(), "invalid regression observation"
    )
    require(np.linalg.matrix_rank(matrix) == matrix.shape[1], "singular controls")
    # QR on the full design. Row zero of R^-1 Q' gives the intercept's weights.
    q, r = np.linalg.qr(matrix, mode="reduced")
    projection = np.linalg.solve(r, q.T)
    beta = projection @ target
    error = target - matrix @ beta
    require(np.max(np.abs(q.T @ error)) < 1e-7, "non-orthogonal residuals")
    total = target - target.mean()
    ss = total @ total
    require(ss > 0, "constant response")
    intercept = beta[0]
    scores = projection[0] * error
    se5 = intercept_se(scores, 5)
    se12 = intercept_se(scores, 12)
    means = {k: float(np.mean(z)) for k, z in factors.items()}
    coefs = dict(zip(names, beta[1:], strict=True))
    contributions = {k: means[k] * coefs[k] for k in names}
    observed = float(target.mean())
    require(
        isclose(observed, intercept + fsum(contributions.values()), abs_tol=1e-8), "mean identity"
    )
    premium = observed - means["mkt"] * int(funded)
    relative = dict(contributions)
    relative["mkt"] = means["mkt"] * (coefs["mkt"] - int(funded))
    require(isclose(premium, intercept + fsum(relative.values()), abs_tol=1e-8), "excess identity")
    return {
        "n": n,
        "response_mean_bp": observed,
        "factor_means_bp": means,
        "coefficients": coefs,
        "contribution_to_response_bp": contributions,
        "winner_minus_comparator_bp": premium,
        "contribution_to_difference_bp": relative,
        "intercept_bp": intercept,
        "hac5_se_bp": se5,
        "hac12_se_bp": se12,
        "pointwise_hac5_lower_bp": intercept - 1.96 * se5,
        "pointwise_hac5_upper_bp": intercept + 1.96 * se5,
        "r2": 1 - error @ error / ss,
        "residual_sample_sd_bp": np.std(error, ddof=1),
    }


def describe(block, months, target, model):
    require(
        target in TARGETS
        and model in MODELS
        and list(months) == sorted(set(months))
        and set(months) <= set(mom.months()),
        "unregistered model or dates",
    )
    five = model.startswith("ff5")
    controls = {k: [] for k in MODELS[model]}
    response = []
    funded = target == TARGETS[0]
    for m in months:
        sl, _, sw, _, bn, bw = block["cells"][m]
        *risk, bill = block["ff5" if five else "market"][m]
        (posted,) = block["mom"][m]
        values = dict(zip(FF5 if five else FF3, risk, strict=True))
        values.update({"mom": posted, SMALL: sw - sl})
        response.append(float(bw - (bill if funded else bn)))
        for k, series in controls.items():
            series.append(float(values[k]))
    return fit(response, controls, funded)


def region(block):
    dates = mom.months()
    require(all(list(data) == dates for data in block.values()), "unmatched observation month")
    rf_gap = []
    market_gap = []
    for d in dates:
        a, b = block["ff5"][d], block["market"][d]
        rf_gap.append(float(a[-1] - b[-1]))
        market_gap.append(float(a[0] + a[-1] - b[0] - b[-1]))
    data = {}
    for target in TARGETS:
        results = {}
        for name, (first, last) in WINDOWS.items():
            months = [m for m in dates if first <= m <= last]
            results[name] = {model: describe(block, months, target, model) for model in MODELS}
        omit = {}
        for year in range(mom.FIRST // 100, mom.LAST // 100 + 1):
            months = [m for m in dates if m // 100 != year]
            omit[str(year)] = describe(block, months, target, "ff5_mom")["intercept_bp"]
        data[target] = {"windows": results, "drop_year_full_ff5_mom_intercept_bp": omit}
    return {
        "targets": data,
        "bill_mismatch": sum(v != 0 for v in rf_gap),
        "max_bill_gap_bp": max(map(abs, rf_gap)),
        "total_market_mismatch": sum(v != 0 for v in market_gap),
        "max_total_market_gap_bp": max(map(abs, market_gap)),
    }


def clean(v):
    if isinstance(v, dict):
        return {k: clean(x) for k, x in v.items()}
    if isinstance(v, (float, np.floating)):
        require(np.isfinite(v), "nonfinite result")
        return round(float(v), 6)
    return v


def audit(fetch=False):
    scheme = json.loads(PLAN.read_bytes())
    require(
        tuple(scheme["regions"]) == mom.REGIONS
        and tuple(scheme["targets"]) == TARGETS
        and {k: tuple(v) for k, v in scheme["models"].items()} == MODELS
        and {k: tuple(v) for k, v in scheme["windows"].items()} == WINDOWS,
        "attribution schedule changed",
    )
    old = json.loads(src.REPORT.read_bytes())
    primary = json.loads(REFERENCE.read_bytes())["sources"]
    urls = src.planned()
    output = {
        "plan_sha256": digest(PLAN),
        "original_report_sha256": digest(src.REPORT),
        "primary_sha256": old["primary_sha256"],
        "ff5_sha256": {},
        "regions": {},
        "standard_fits": len(MODELS) * len(TARGETS) * len(mom.REGIONS) * len(WINDOWS),
        "omitted_year_fits": len(TARGETS)
        * len(mom.REGIONS)
        * len({d // 100 for d in mom.months()}),
    }
    for reg in mom.REGIONS:
        block = {}
        stamps = old["regions"][reg]["provider_stamps"]
        for k in mom.KINDS:
            name = mom.key(reg, k)
            item = primary[name]
            require(item["sha256"] == old["primary_sha256"][name], "different main archive")
            stamp, block[k] = mom.read(src.check(item, URLS[name], fetch), reg, k)
            require(stamp == stamps[k], "different first release")
        name = src.key(reg, "ff5")
        extra = old["sources"][name]
        output["ff5_sha256"][name] = extra["sha256"]
        stamp, block["ff5"] = src.read(src.check(extra, urls[name], fetch), reg, "ff5")
        require(stamp == stamps["ff5"], "different five-factor release")
        output["regions"][reg] = region(block)
    return clean(output)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fetch", action="store_true", help="retrieve missing fixed inputs")
    args = cli.parse_args()
    require(
        audit(args.fetch) == json.loads(REPORT.read_bytes()),
        "published factor exposure results changed",
    )
    print(
        "Verified 144 descriptive fits and 96 omitted-year checks on published data through 2011."
    )


if __name__ == "__main__":
    main()
