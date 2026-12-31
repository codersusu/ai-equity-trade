"""Independent text format checks and matched archive pairs for publisher files."""

import json
import re
from decimal import Decimal as D
from itertools import islice
from zipfile import ZipFile

from . import factor_audit as mom
from . import styles_inputs as src
from .sources import MB, REFERENCE, ROOT, URLS, require

PLAN = ROOT / "spec/style_discrepancies.json"
RESULT = ROOT / "evidence/style_discrepancies.json"
YEARS = (2020, 2021, 2024, 2025)


def twins():
    urls = src.planned()
    for r in mom.REGIONS:
        types = ["ff5", "market" if r == "US" else "profit"]
        if r == "Europe":
            types.append("invest")
        for k in types:
            u = URLS[mom.key(r, k)] if k == "market" else urls[src.key(r, k)]
            yield f"ftxt_{r}_{k}", r, k, u.replace("_CSV.zip", "_TXT.zip")


def historical(y):
    require(y in YEARS, "unexpected release")
    key = f"ff_{y}"
    original = URLS[key]
    return key, original, f"ff5v_{y}", original.replace("Data_Factors_", "Data_5_Factors_2x3_")


def txt(lines, r, k):
    require((r, k) in {(reg, col) for _, reg, col, _ in twins()}, "unknown twin")
    cells = k in ("profit", "invest")
    header = mom.COLUMNS["market"][1:] if k == "market" else src.layout("ff5")[1:]
    stamp = None
    before = []
    for line in islice(lines, 32):
        if line.startswith("This file was created"):
            v = re.search(r"\b(\d{6}) (\w+) database", line)
            require(v and not stamp, "missing publisher tag")
            stamp = f"{v[1]} {v[2]}"
        h = " ".join(line.split())
        if h:
            before.append(h)
        if cells and h == "Low 2 High Low 2 High":
            require(
                before[-3:-1] == ["Average Value Weighted Returns -- Monthly", "Small Big"],
                "expected value-weighted monthly six cells",
            )
            break
        if not cells and tuple(h.split()) == header:
            break
    else:
        raise ValueError("unrecognized text headers")
    require(stamp, "missing version stamp")
    columns = 6 if cells else len(header)
    data = {}
    expected = mom.months()
    for line in lines:
        if not line.strip() and not data:
            continue
        row = line.split()
        require(row and re.fullmatch(r"[0-9]{6}", row[0]), "unexpected date label")
        dt = int(row[0])
        if dt < mom.FIRST:
            require(not data, "nonhistorical sequence")
            continue
        require(dt == expected[len(data)] and len(row) == columns + 1, "unexpected month or column")
        vals = tuple(D(x) for x in row[1:])
        require(
            all(x.is_finite() and x not in {D("-99.99"), D(-999)} for x in vals), "bad TXT values"
        )
        data[dt] = tuple(100 * x for x in vals)
        if dt == mom.LAST:
            break
    require(list(data) == expected, "incomplete text file")
    return stamp, data


def text_archive(path, r, k):
    with ZipFile(path) as a:
        names = a.infolist()
        require(
            len(names) == 1
            and names[0].filename.lower().endswith(".txt")
            and 0 < names[0].file_size < 12 * MB,
            "invalid TXT ZIP",
        )
        with a.open(names[0]) as raw:
            return txt((x.decode("latin-1") for x in raw), r, k)


def match(left, right):
    l, a = left
    r, b = right
    require(list(a) == list(b) == mom.months(), "date mismatch")
    delta = [abs(x - y) for t in a for x, y in zip(a[t], b[t], strict=True)]
    return {
        "same_provider_stamp": l == r,
        "txt_stamp": r,
        "cells": len(delta),
        "different": sum(z > 0 for z in delta),
        "max_abs_bp": mom.rounded(max(delta)),
    }


def inputs(meta, fetch):
    require(json.loads(PLAN.read_bytes())["window"] == [mom.FIRST, mom.LAST], "unplanned period")
    ref = json.loads(src.REPORT.read_bytes())
    db, shared = src.load(ref["sources"], fetch)
    require(shared == ref["primary_sha256"], "different primary files")
    main = json.loads(REFERENCE.read_bytes())["sources"]
    compared = {}
    for label, r, k, url in twins():
        path = src.check(meta[label], url, fetch)
        compared[label] = match(db[r][k], text_archive(path, r, k))
    pairs = {}
    for y in YEARS:
        key, url, ff5, url5 = historical(y)
        shared[key] = main[key]["sha256"]
        first = mom.read(src.check(main[key], url, fetch), "US", "market")
        other = src.read(src.check(meta[ff5], url5, fetch), "US", "ff5")
        require(first[0] == other[0] == f"{y}07 CRSP", "release versus source month")
        pairs[str(y)] = {"market": first, "ff5": other}
    require(set(meta) == set(compared) | {historical(y)[2] for y in YEARS}, "file count")
    return db, shared, compared, pairs
