"""Causal second-moment forecast diagnostics in one development sample. No trades."""

import argparse
import csv
import io
import json
import tempfile
from bisect import bisect_left
from datetime import date
from itertools import pairwise
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from . import inventory
from .calendars import read_sessions
from .market_inputs import scaled
from .sources import CACHE, FF, MB, REFERENCE, ROOT, digest, read_public, require

PLAN = ROOT / "spec" / "risk_refresh.json"
RESULT = ROOT / "evidence" / "risk_refresh.json"
URL = FF + "/ftp/F-F_Research_Data_Factors_daily_CSV.zip"
START = date(1998, 1, 1)
FIT = date(2000, 1, 1)
GAP = date(2005, 12, 1)
TEST = date(2006, 1, 1)
STOP = date(2012, 1, 1)
DECAY = 0.94
PENALTY = 0.1
BASE = "ewma_daily"


def parse(lines, days):
    data = {}
    rows = csv.reader(lines)
    require(any(row == ["", "Mkt-RF", "SMB", "HML", "RF"] for row in rows), "missing daily header")
    for row in rows:
        if not row:
            continue
        token = row[0]
        require(len(token) == 8 and token.isascii() and token.isdigit(), "invalid date label")
        if token >= "20120101":
            break
        if token < "19980101":
            continue
        d = date.fromisoformat(token)
        require(len(row) == 5 and d not in data, "duplicate or malformed observation")
        # Percent to bp, then reconstruct the market, before squaring.
        move = scaled(row[1], 100) + scaled(row[4], 100)
        require(-10000 < move < 10000, "check reported market scale")
        data[d] = move
    require(list(data) == list(days) and data, "US dates missing, extra or unordered")
    return np.array(list(data.values()), dtype=np.float64)


def inputs(meta, fetch=False, cache=CACHE):
    cfg = json.loads(PLAN.read_bytes())["files"]
    require(
        list(inventory.rows(meta)) == [meta]
        and meta["url"] == URL == cfg["daily"]
        and meta["sha256"] == cfg["daily_sha256"],
        "wrong daily source or version",
    )
    calendar = json.loads(REFERENCE.read_bytes())["sources"]["cal_XNYS"]
    calendar_path = cache / "objects" / calendar["sha256"]
    if fetch:
        inventory.fetch_shared("risk_refresh", cache)
    require(inventory.state(calendar_path, calendar) == "verified", "check US calendar")
    days = list(read_sessions(calendar_path, START, STOP))
    history = cache / "objects" / meta["sha256"]
    if inventory.state(history, meta) == "missing" and fetch:
        with tempfile.TemporaryDirectory(dir=cache) as d:
            tmp = Path(d) / "daily"
            with tmp.open("wb") as f:
                read_public(URL, f, 2 * MB)
            require(
                inventory.state(tmp, meta) == "verified", "daily file changed, preserve original"
            )
            tmp.replace(history)
    require(inventory.state(history, meta) == "verified", "daily market file missing or changed")
    with ZipFile(history) as z:
        files = z.infolist()
        require(
            len(files) == 1
            and files[0].filename == "F-F_Research_Data_Factors_daily.csv"
            and files[0].file_size < 8 * MB,
            "unexpected daily archive",
        )
        with z.open(files[0]) as raw, io.TextIOWrapper(raw, encoding="latin-1", newline="") as f:
            moves = parse(f, days)
    return calendar["sha256"], days, moves


def features(moves):
    """Row s uses the observations through close s, never the move on target day s+1."""
    y = moves**2
    cum = np.r_[0.0, np.cumsum(y)]
    x = np.full((len(moves), 4), np.nan)
    for i, window in enumerate((1, 5, 22)):
        x[window - 1 :, i] = np.log1p((cum[window:] - cum[:-window]) / window)
    x[:, 3] = x[:, 0] * (moves < 0)
    return x


def ewma(moves):
    y = moves**2
    require(len(y) >= 63, "insufficient filter history")
    e = np.full_like(y, np.nan, dtype=float)
    e[62] = np.mean(y[:63])
    for i in range(63, len(y)):
        e[i] = DECAY * e[i - 1] + (1 - DECAY) * y[i]
    return e


def origins(days, targets):
    """Prior session and last available close before each target's week and month."""
    require(len(days) > 2 and all(a < b for a, b in pairwise(days)), "unordered sessions")
    require(
        len(targets) > 0 and min(targets) >= 2 and max(targets) < len(days), "target outside range"
    )
    out = {"daily": targets - 1, "delayed": targets - 2}
    for key, period in [
        ("weekly", lambda d: d.isocalendar()[:2]),
        ("monthly", lambda d: (d.year, d.month)),
    ]:
        prior = np.full(len(days), -1, dtype=int)
        for i in range(1, len(days)):
            prior[i] = i - 1 if period(days[i - 1]) != period(days[i]) else prior[i - 1]
        out[key] = prior[targets]
    require(all(np.all((v >= 0) & (v < targets)) for v in out.values()), "missing prior period")
    return out


def fit(x, y, b):
    """Convex log-link regression. No model selection or penalty on the intercept."""
    require(
        x.ndim == 2
        and len(x) == len(y) > x.shape[1]
        and np.all(np.isfinite(x))
        and b > 0
        and np.all(np.isfinite(y))
        and np.min(y) >= 0,
        "invalid fit sample",
    )
    mu = x.mean(axis=0)
    sd = x.std(axis=0)
    require(np.min(sd) > 0, "constant feature")
    z = np.column_stack((np.ones(len(y)), (x - mu) / sd))
    w = np.zeros(z.shape[1])
    ridge = np.full(len(w), PENALTY)
    ridge[0] = 0
    v = y / b

    def objective(t):
        h = z @ t
        return float(np.mean(h + v * np.exp(-h)) + 0.5 * ridge @ (t**2))

    for _ in range(60):
        ratio = v * np.exp(-(z @ w))
        grad = z.T @ (1 - ratio) / len(y) + ridge * w
        if np.max(np.abs(grad)) < 1e-10:
            break
        hessian = (z.T * ratio) @ z / len(y) + np.diag(ridge)
        step = np.linalg.solve(hessian, grad)
        loss = objective(w)
        frac = 1.0
        while objective(w - frac * step) > loss - 1e-4 * frac * (grad @ step) + 1e-15:
            frac /= 2
            require(frac >= 2**-26, "fit line search failed")
        w = w - frac * step
    grad = z.T @ (1 - v * np.exp(-(z @ w))) / len(y) + ridge * w
    require(np.max(np.abs(grad)) < 1e-8, "fit accuracy")
    return w, mu, sd


def predict(model, x, b):
    w, mu, sd = model
    return b * np.exp(w[0] + ((x - mu) / sd) @ w[1:])


def predictions(days, moves):
    require(
        len(days) == len(moves)
        and np.all(np.isfinite(moves))
        and START <= days[0] < FIT < GAP < TEST <= days[-1] < STOP,
        "wrong sample",
    )
    train = np.arange(bisect_left(days, FIT), bisect_left(days, GAP))
    score = np.arange(bisect_left(days, TEST), len(days))
    idx = origins(days, score)
    require(
        train[0] > 62 and all(train[-1] < s[0] for s in idx.values()),
        "training reaches test origin",
    )
    y = moves[train] ** 2
    b = float(y.mean())
    e = ewma(moves)
    x = features(moves)
    predicted = {"fixed": np.full(len(score), b)}
    clock = {"fixed": None}
    for key, index in idx.items():
        predicted["ewma_" + key] = e[index]
        clock["ewma_" + key] = index
    models = {}
    for n in (3, 4):
        model = fit(x[train - 1, :n], y, b)
        name = f"model_{n}"
        models[name] = dict(
            zip(("coefficients", "center", "sd"), [v.round(8).tolist() for v in model])
        )
        for key in ("daily", "delayed"):
            k = name + "_" + key
            predicted[k] = predict(model, x[idx[key], :n], b)
            clock[k] = idx[key]
    require(
        len(predicted) == 9
        and all(np.all(np.isfinite(v)) and np.min(v) > 0 for v in predicted.values()),
        "invalid forecasts",
    )
    return train, score, b, models, clock, predicted


def histories(targets, index):
    if index is None:
        return {"distinct_estimate_origins": 1}
    excess = targets - index - 1
    return {
        "distinct_estimate_origins": len(set(index)),
        "additional_stale_sessions_max": int(excess.max()),
        "additional_stale_sessions_mean": round(float(excess.mean()), 6),
    }


def qloss(y, f, b):
    require(b > 0 and np.all(f > 0) and np.all(y >= 0), "check loss inputs")
    return np.log(f / b) + y / f


def metrics(moves, f, b):
    y = moves**2
    return {
        "qlike": round(float(np.mean(qloss(y, f, b))), 8),
        "relative_mse": round(float(np.mean(((y - f) / b) ** 2)), 8),
        "mean_ratio": round(float(np.mean(y / f)), 8),
        "over_two_rms": int(np.count_nonzero(y > 4 * f)),
        "down_over_two_rms": int(np.count_nonzero((y > 4 * f) & (moves < 0))),
    }


def paired(delta, year, big):
    def avg(a):
        return round(float(a.mean()), 8)

    means = {str(k): delta[year == k].mean() for k in sorted(set(year))}
    omit = {str(k): delta[year != k].mean() for k in sorted(set(year))}
    a = delta.mean()
    without_big = delta[~big].mean()
    return {
        "overall": avg(delta),
        "by_year": {k: avg(v) for k, v in means.items()},
        "omit_year": {k: avg(v) for k, v in omit.items()},
        "omit_five_largest": avg(delta[~big]),
        "lower_score_years": int(sum(v < 0 for v in means.values())),
        "robust_by_prespecified_screen": bool(
            a < 0
            and sum(v < 0 for v in means.values()) > len(means) / 2
            and max(omit.values()) < 0
            and without_big < 0
        ),
    }


def audit(meta, fetch=False):
    sha, days, r = inputs(meta, fetch)
    train, score, b, models, clock, forecasts = predictions(days, r)
    test = r[score]
    yr = np.array([days[i].year for i in score])
    require(set(yr) == set(range(2006, 2012)), "missing evaluation year")
    y = test**2
    big = np.zeros(len(y), dtype=bool)
    big[np.argsort(-y, kind="stable")[:5]] = True
    losses = {k: qloss(y, f, b) for k, f in forecasts.items()}
    comparisons = [(k, BASE) for k in forecasts if k != BASE]
    comparisons += [(f"model_{n}_delayed", "ewma_delayed") for n in (3, 4)]
    comparisons += [(f"model_4_{o}", f"model_3_{o}") for o in ("daily", "delayed")]
    return {
        "scope": "Reported USD market, squared move forecasts only. No trades, allocation or P&L. Source is a later vintage.",
        "spec_sha256": digest(PLAN),
        "sources": {"daily": meta},
        "primary_sha256": {"cal_XNYS": sha},
        "observations": len(r),
        "training": {
            "n": len(train),
            "first": str(days[train[0]]),
            "last": str(days[train[-1]]),
            "mean_squared_bp": round(b, 8),
            "models": models,
        },
        "evaluation": {
            "n": len(score),
            "first": str(days[score[0]]),
            "last": str(days[score[-1]]),
            "by_year": {str(k): int(sum(yr == k)) for k in sorted(set(yr))},
            "zero_moves": int(sum(test == 0)),
        },
        "streams": {
            k: {**histories(score, clock[k]), **metrics(test, f, b)} for k, f in forecasts.items()
        },
        "qlike_first_minus_second": {
            f"{a}__{c}": paired(losses[a] - losses[c], yr, big) for a, c in comparisons
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="Fetch missing daily and calendar inputs only"
    )
    ref = json.loads(RESULT.read_bytes())
    require(digest(PLAN) == ref["spec_sha256"], "plan changed")
    result = audit(ref["sources"]["daily"], parser.parse_args().fetch)
    require(result == ref, "check forecast diagnostics")
    print("Verified the daily risk forecast diagnostic, nine streams, no positions or performance.")


if __name__ == "__main__":
    main()
