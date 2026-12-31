"""Post hoc paired loss attribution. Reuses two existing risk estimates only."""

import json
from collections import defaultdict

import numpy as np

from . import risk_refresh as rr
from .sources import ROOT, digest, require

PLAN = ROOT / "spec" / "risk_delay.json"
RESULT = ROOT / "evidence" / "risk_delay.json"


def components(prev, move, fresh, late):
    require(np.all(fresh > 0) and np.all(late > 0), "nonpositive risk forecast")
    a = rr.DECAY + (1 - rr.DECAY) * prev**2 / late
    require(np.allclose(late * a, fresh, atol=1e-10, rtol=1e-12), "filter origins mismatch")
    level = np.log(a)
    surprise = (move**2 / late) * (1 / a - 1)
    direct = rr.qloss(move**2, fresh, 1.0) - rr.qloss(move**2, late, 1.0)
    require(np.allclose(direct, level + surprise, atol=1e-12, rtol=1e-12), "score identity")
    return level, surprise


def partition(keys, level, surprise):
    n = len(level)
    require(len(keys) == n == len(surprise) and n, "partition size")
    groups = defaultdict(list)
    for i, k in enumerate(keys):
        groups[str(k)].append(i)
    delta = level + surprise
    records = {}
    for k, index in groups.items():
        d = delta[index]
        records[k] = {
            "n": len(index),
            "fresh_better": int(sum(d < 0)),
            "ties": int(sum(d == 0)),
            "mean": round(float(d.mean()), 9),
            "contribution": round(float(d.sum() / n), 9),
            "level_contribution": round(float(level[index].sum() / n), 9),
            "surprise_contribution": round(float(surprise[index].sum() / n), 9),
        }
    require(
        sum(v["n"] for v in records.values()) == n
        and abs(sum(v["contribution"] for v in records.values()) - delta.mean())
        < len(records) * 1e-9,
        "attribution missing observations",
    )
    return records


def previous_group(p, g):
    sign = "up" if p > 0 else "down" if p < 0 else "zero"
    size = "small" if p * p <= g else "medium" if p * p <= 4 * g else "large"
    return f"{sign}_{size}"


def top(scores, n=5):
    group = np.full(len(scores), "other", dtype=object)
    group[np.argsort(-scores, kind="stable")[:n]] = "top"
    return group


def analyze(days, all_moves, targets, forecasts):
    prev = all_moves[targets - 1]
    move = all_moves[targets]
    require(sum(move > 0) >= 5 and sum(move < 0) >= 5, "need positive and negative extremes")
    fresh = forecasts["ewma_daily"]
    late = forecasts["ewma_delayed"]
    level, surprise = components(prev, move, fresh, late)
    delta = level + surprise
    keys = {
        "all": ["pooled"] * len(move),
        "previous": [previous_group(p, g) for p, g in zip(prev, late, strict=True)],
        "update": np.where(fresh > late, "higher", np.where(fresh < late, "lower", "unchanged")),
        "gap": ["one_day" if (days[t] - days[t - 1]).days == 1 else "longer" for t in targets],
        "weekday_mon_is_1": [days[t].isoweekday() for t in targets],
        "absolute_move": top(abs(move)),
        "decline": top(-move),
        "advance": top(move),
        "absolute_score_gap": top(abs(delta)),
    }
    attributed = {k: partition(labels, level, surprise) for k, labels in keys.items()}
    y = np.array([days[t].year for t in targets])
    omit = {}
    for year in sorted(set(y)):
        mask = y == year
        omit[str(year)] = partition(top(abs(delta[mask]), 1), level[mask], surprise[mask])
    return {"groups": attributed, "within_year_largest_absolute_gap": omit}


def audit():
    parent = json.loads(rr.RESULT.read_bytes())
    require(digest(rr.PLAN) == parent["spec_sha256"], "parent plan changed")
    _, days, r = rr.inputs(parent["sources"]["daily"])
    _, targets, _, _, _, forecasts = rr.predictions(days, r)
    diagnostic = analyze(days, r, targets, forecasts)
    earlier = parent["qlike_first_minus_second"]["ewma_delayed__ewma_daily"]
    gap = diagnostic["groups"]["all"]["pooled"]["mean"]
    require(abs(earlier["overall"] + gap) < 1e-8, "does not match published contrast")
    return {
        "scope": "Post hoc. Positive means the updated estimate had HIGHER loss. No new forecasts, no timing choice.",
        "plan_sha256": digest(PLAN),
        "original_sha256": digest(rr.RESULT),
        **diagnostic,
    }


if __name__ == "__main__":
    require(audit() == json.loads(RESULT.read_bytes()), "risk delay diagnosis changed")
    print("Verified the decomposition of existing losses. No new model.")
