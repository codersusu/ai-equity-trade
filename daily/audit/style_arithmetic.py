"""Arithmetic of already published research cells in monthly basis points."""

from decimal import Decimal as D

from . import factor_audit as mom
from .sources import require

VIEWS = ("posted", "large_minus_market", "large_minus_mid", "small_minus_mid")
STYLES = ("momentum", "value", "profit", "invest")
TOLERANCE = D("1.5")


def views(values, posted, market, style):
    require(style in STYLES, "unknown characteristic")
    small_lo, small_mid, small_hi, big_lo, big_mid, big_hi = values
    if style == "invest":  # CMA is conservative minus aggressive
        small_hi, small_lo = small_lo, small_hi
        big_hi, big_lo = big_lo, big_hi
    return {
        "posted": posted,
        "error": posted - ((small_hi - small_lo) + (big_hi - big_lo)) / 2,
        "large_favorable": big_hi,
        "large_minus_market": big_hi - market,
        "large_minus_mid": big_hi - big_mid,
        "small_minus_mid": small_hi - small_mid,
    }


def centered(left, right):
    """n times the centered cross-product. Avoid rounding recurring sample means."""
    require(len(left) == len(right) > 1, "incompatible arrays")
    n = len(left)
    return n * sum(x * y for x, y in zip(left, right, strict=True)) - sum(left) * sum(right)


def corr(x, y):
    cross = centered(x, y)
    denom = (centered(x, x) * centered(y, y)).sqrt()
    return None if denom == 0 else mom.rounded(cross / denom)


def covariance_identity(a, b, market):
    """Cov(A-M,B-M) = Cov(A,B) - Cov(A,M) - Cov(B,M) + Var(M), divisor n."""
    x = [aa - mm for aa, mm in zip(a, market, strict=True)]
    y = [bb - mm for bb, mm in zip(b, market, strict=True)]
    ab = centered(a, b)
    am = centered(a, market)
    bm = centered(b, market)
    var = centered(market, market)
    total = centered(x, y)
    require(total == ab - am - bm + var, "check market subtraction")
    terms = {
        "cov_raw": ab,
        "cov_momentum_market": am,
        "cov_other_market": bm,
        "market_variance": var,
        "cov_minus_market": total,
    }
    return {k: mom.rounded(v / (len(market) ** 2)) for k, v in terms.items()}


def co_movement(a, b, market):
    require(len(a) == len(b) == len(market) > 1, "mismatched months")
    x = [v["large_favorable"] for v in a]
    y = [v["large_favorable"] for v in b]
    below = [
        r["large_minus_market"] for r, z in zip(b, a, strict=True) if z["large_minus_market"] < 0
    ]
    joint = [(x1, y1) for x1, y1, m in zip(x, y, market, strict=True) if m < 0]
    return {
        "correlations": {
            k: corr([v[k] for v in a], [v[k] for v in b])
            for k in ("posted", "large_favorable", "large_minus_market", "large_minus_mid")
        },
        "covariances_bp_squared": covariance_identity(x, y, market),
        "momentum_below_market": {
            "months": len(below),
            "other_above_market": sum(v > 0 for v in below),
            "mean_other_minus_market_bp": mom.rounded(mom.mean(below)) if below else None,
        },
        "negative_market": {
            "months": len(joint),
            "both_large_negative": sum(x1 < 0 and y1 < 0 for x1, y1 in joint),
        },
    }


def gaps(v):
    require(v, "empty series")
    return {
        "nonzero": sum(z != 0 for z in v),
        "over_1_5bp": sum(abs(z) > TOLERANCE for z in v),
        "max_abs_bp": mom.rounded(max(abs(z) for z in v)),
    }


def summarize(v):
    require(len(v) == 144, "need 144 months in order")
    without = [mom.mean(v[:i] + v[i + 12 :]) for i in range(0, len(v), 12)]
    return {
        "monthly_mean_bp": mom.rounded(mom.mean(v)),
        "se12_bp": mom.rounded(mom.hac_se(v, 12)),
        "early_bp": mom.rounded(mom.mean(v[:72])),
        "late_bp": mom.rounded(mom.mean(v[72:])),
        "omit_year_bp": [mom.rounded(min(without)), mom.rounded(max(without))],
    }


def describe(series):
    pos = [r for r in series if r["posted"] > 0]
    return {
        "reconstruction_gap": gaps([r["error"] for r in series]),
        "positive_posted": len(pos),
        "large_trails_market_despite_positive_posted": sum(
            r["large_minus_market"] < 0 for r in pos
        ),
        "views": {k: summarize([r[k] for r in series]) for k in VIEWS},
    }
