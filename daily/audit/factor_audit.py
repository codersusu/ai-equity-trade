"""Arithmetic on published French Data Library aggregates in the development window.

Do not construct a stock universe, trade, fit parameters or inspect later
portfolio results. Published factors cannot be credited to a long-only account.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from itertools import islice
from zipfile import ZipFile

from .sources import FF, MB, ROOT, URLS, digest, require

PLAN = ROOT / "spec" / "factor_audit.json"
FIRST, LAST = 200001, 201112
SEGMENTS = {
    "full": (FIRST, LAST),
    "first_half": (FIRST, 200512),
    "second_half": (200601, LAST),
    "april_2009": (200904, 200904),
}
REGIONS = ("US", "Japan", "Europe", "Asia_Pacific_ex_Japan")
KINDS = ("cells", "mom", "market")
COLUMNS = {
    "cells": (
        "",
        "SMALL LoPRIOR",
        "ME1 PRIOR2",
        "SMALL HiPRIOR",
        "BIG LoPRIOR",
        "ME2 PRIOR2",
        "BIG HiPRIOR",
    ),
    "market": ("", "Mkt-RF", "SMB", "HML", "RF"),
}


def key(region, kind):
    return f"pub_mom_{region}_{kind}"


def months():
    return [100 * y + m for y in range(FIRST // 100, LAST // 100 + 1) for m in range(1, 13)]


def read_block(lines, region, kind):
    """Stop at the final in-window row. Never parse validation or test returns."""
    require(region in REGIONS and kind in KINDS, "unexpected regional dataset")
    columns = ("", "Mom" if region == "US" else "WML") if kind == "mom" else COLUMNS[kind]
    stamp = None
    monthly = False
    for line in islice(lines, 32):
        if line.startswith("This file was created"):
            v = re.search(r"\b(\d{6}) (\w+) database", line)
            require(
                v and not stamp and v[2] == ("CRSP" if region == "US" else "Bloomberg"),
                "unknown file version",
            )
            stamp = f"{v[1]} {v[2]}"
        if line.strip() == "Average Value Weighted Returns -- Monthly":
            monthly = True
        if line.lstrip().startswith(","):
            require(
                tuple(c.strip() for c in line.split(",")) == columns, "unexpected series columns"
            )
            break
    else:
        raise ValueError("monthly columns not found")
    require(stamp and (kind != "cells" or monthly), "wrong time or weighting")
    data = {}
    for line in lines:
        if not line.strip() and not data:
            continue
        label, sep, values = line.partition(",")
        require(sep and re.fullmatch(r"\d{6}", label.strip()), "monthly block ended before cutoff")
        t = int(label)
        if t < FIRST:
            require(not data, "non-chronological data")
            continue
        require(t <= LAST and t not in data, "duplicate month or out of bounds")
        cells = tuple(Decimal(v.strip()) for v in values.split(","))
        require(len(cells) == len(columns) - 1, "wrong cell count")
        require(
            all(v.is_finite() and v not in {Decimal("-99.99"), Decimal(-999)} for v in cells),
            "missing or nonfinite observation",
        )
        # Percent points to bp. Preserve all available cell precision.
        data[t] = tuple(x * 100 for x in cells)
        if t == LAST:
            break
    require(list(data) == months(), "incomplete or unordered monthly data")
    return stamp, data


def read(path, region, kind):
    with ZipFile(path) as z:
        names = z.namelist()
        require(len(names) == 1 and names[0].lower().endswith(".csv"), "expected one CSV")
        require(0 < z.getinfo(names[0]).file_size < 12 * MB, "unexpected CSV size")
        with z.open(names[0]) as f:
            return read_block((line.decode("latin-1") for line in f), region, kind)


def difference(cells, factor, market):
    sl, sn, sw, bl, bn, bw = cells
    m = market[0] + market[3]
    w = (sw + bw) / 2
    l = (sl + bl) / 2
    return {
        "posted": factor[0],
        "W-M": w - m,
        "M-L": m - l,
        "W-L": w - l,
        "BW-M": bw - m,
        "BW-BN": bw - bn,
        "SW-SN": sw - sn,
        "BL-M": bl - m,
    }


def mean(v):
    return sum(v) / len(v)


def rounded(x):
    return float(round(x, 5))


def hac_se(v, lags=12):
    """Bartlett HAC SE of the mean. Autocovariances use the common divisor n."""
    n = len(v)
    require(0 <= lags < n, "invalid HAC lag")
    center = mean(v)
    y = [x - center for x in v]
    total = sum(x * x for x in y)
    for lag in range(1, lags + 1):
        products = sum(y[i] * y[i - lag] for i in range(lag, n))
        total += 2 * products * (lags + 1 - lag) / (lags + 1)
    require(total >= 0, "negative covariance estimate")
    return Decimal(total).sqrt() / n


def summarize(rows):
    n = len(rows)
    require(n > 0, "empty interval")
    return {
        "months": n,
        "avg_monthly_difference_bp": {k: rounded(mean([r[k] for r in rows])) for k in rows[0]},
        "posted_positive": sum(r["posted"] > 0 for r in rows),
        "posted_positive_BW_not_above_M": sum(r["posted"] > 0 and r["BW-M"] <= 0 for r in rows),
        "posted_nonpositive_BW_above_M": sum(r["posted"] <= 0 and r["BW-M"] > 0 for r in rows),
    }


def inspect(rows):
    require(list(rows) == months(), "expected 12 whole development years")
    errors = [abs(r["W-L"] - r["posted"]) for r in rows.values()]
    tol = Decimal("1.5")
    report = {
        "absolute_max_deviation_bp": rounded(max(errors)),
        "above_1_5bp": sum(x > tol for x in errors),
        "within_rounding": max(errors) <= tol,
    }
    for name, (lo, hi) in SEGMENTS.items():
        report[name] = summarize([r for t, r in rows.items() if lo <= t <= hi])
    means = [
        summarize([r for t, r in rows.items() if t // 100 != y])["avg_monthly_difference_bp"]
        for y in range(FIRST // 100, LAST // 100 + 1)
    ]
    report["delete_one_year_mean_range_bp"] = {
        k: [min(x[k] for x in means), max(x[k] for x in means)] for k in means[0]
    }
    report["mean_se_bartlett_12_bp"] = {
        k: rounded(hac_se([r[k] for r in rows.values()])) for k in ("posted", "BW-M")
    }
    return report


def audit(paths):
    plan = json.loads(PLAN.read_bytes())
    require(
        plan["period"] == [FIRST, LAST] and tuple(plan["files"]) == REGIONS,
        "window or universe changed",
    )
    result = {"spec_sha256": digest(PLAN), "window": plan["period"], "regions": {}}
    for region in REGIONS:
        tables = {}
        for kind, name in zip(KINDS, plan["files"][region], strict=True):
            label = key(region, kind)
            url = plan["library"] + name + plan["suffix"]
            require(url == URLS[label] and url.startswith(FF + "/ftp/"), "incorrect series link")
            tables[kind] = read(paths[label], region, kind)
        stamps = {pair[0] for pair in tables.values()}
        require(len(stamps) == 1, "mixed releases within region")
        rows = {t: difference(*(tables[k][1][t] for k in KINDS)) for t in months()}
        result["regions"][region] = {"file_stamp": stamps.pop(), **inspect(rows)}
    return result
