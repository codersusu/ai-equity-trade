"""Verify the declared Fama-French files. Stop at the last development month."""

import csv
import json
import re
import tempfile
import time
from decimal import Decimal as D
from itertools import islice
from pathlib import Path
from zipfile import ZipFile

from . import factor_audit as mom
from . import inventory
from .sources import CACHE, FF, MB, REFERENCE, ROOT, URLS, read_public, require

PLAN = ROOT / "spec/published_styles.json"
REPORT = ROOT / "evidence/published_styles.json"
FIELDS = {"value": "BM", "profit": "OP", "invest": "INV"}
NEW = (*FIELDS, "ff5")
BASE = FF + "/ftp/"
US = (
    "6_Portfolios_2x3",
    "6_Portfolios_ME_OP_2x3",
    "6_Portfolios_ME_INV_2x3",
    "F-F_Research_Data_5_Factors_2x3",
)
SUFFIX = ("6_Portfolios_ME_BE-ME", "6_Portfolios_ME_OP", "6_Portfolios_ME_INV", "5_Factors")


def key(r, k):
    return f"styles_{r}_{k}"


def planned():
    spec = json.loads(PLAN.read_bytes())
    require(
        spec["library"] == BASE
        and spec["suffix"] == "_CSV.zip"
        and spec["window"] == [mom.FIRST, mom.LAST] == [200001, 201112]
        and tuple(spec["files"]) == mom.REGIONS,
        "invalid styles schedule",
    )
    urls = {}
    for r in mom.REGIONS:
        names = US if r == "US" else tuple(r + "_" + v for v in SUFFIX)
        require(tuple(spec["files"][r]) == names, "unexpected library request")
        for k, name in zip(NEW, names, strict=True):
            urls[key(r, k)] = BASE + name + spec["suffix"]
    return urls


def check(meta, url, fetch=False, cache=CACHE):
    require(
        list(inventory.rows(meta)) == [meta]
        and meta["url"] == url
        and 0 < meta["bytes"] <= 12 * MB
        and (
            url.startswith(BASE)
            or re.fullmatch(
                re.escape(FF + "/Data_Library/Historical_Archives/08%20")
                + r"(2020|2021|2024|2025)%20Update/ftp/F-F_Research_Data_(5_Factors_2x3|Factors)_CSV\.zip",
                url,
            )
        ),
        "unregistered archive",
    )
    p = cache / "objects" / meta["sha256"]
    if fetch and inventory.state(p, meta) == "missing":
        p.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as d:
            part = Path(d) / "input"
            time.sleep(1.25)
            with part.open("wb") as f:
                read_public(url, f, 12 * MB)
            require(
                inventory.state(part, meta) == "verified",
                "archive changed. Preserve the frozen version",
            )
            part.replace(p)
    require(inventory.state(p, meta) == "verified", "missing or changed archive")
    return p


def layout(k):
    if k == "ff5":
        return ("", "Mkt-RF", "SMB", "HML", "RMW", "CMA", "RF")
    code = FIELDS[k]
    return (
        "",
        f"SMALL Lo{code}",
        f"ME1 {code}2",
        f"SMALL Hi{code}",
        f"BIG Lo{code}",
        f"ME2 {code}2",
        f"BIG Hi{code}",
    )


def parse(lines, r, k):
    require(r in mom.REGIONS and k in NEW, "unknown study")
    version = None
    monthly = False
    for line in islice(lines, 32):
        if line.startswith("This file was created"):
            v = re.search(r"\b(\d{6}) (\w+) database", line)
            require(
                v and not version and v[2] == ("CRSP" if r == "US" else "Bloomberg"),
                "provider stamp",
            )
            version = v[1] + " " + v[2]
        if line.strip() == "Average Value Weighted Returns -- Monthly":
            monthly = True
        if line.lstrip().startswith(","):
            require(tuple(x.strip() for x in line.split(",")) == layout(k), "column order")
            break
    else:
        raise ValueError("monthly headers missing")
    require(version and (k == "ff5" or monthly), "wrong time or weighting")
    result = {}
    expected = mom.months()
    for line in lines:
        if not line.strip() and not result:
            continue
        label, sep, values = line.partition(",")
        require(sep and re.fullmatch(r"\d{6}", label.strip()), "monthly observation not found")
        t = int(label)
        if t < mom.FIRST:
            require(not result, "earlier out-of-order month")
            continue
        require(t == expected[len(result)], "missing, duplicate or wrong month")
        data = tuple(D(x.strip()) for x in next(csv.reader([values])))
        require(
            len(data) == 6 and all(v.is_finite() and v not in {D("-99.99"), D(-999)} for v in data),
            "bad library cells",
        )
        result[t] = tuple(x * 100 for x in data)
        if t == mom.LAST:
            break
    require(list(result) == expected, "incomplete calendar")
    return version, result


def read(path, r, k):
    with ZipFile(path) as a:
        names = a.infolist()
        require(
            len(names) == 1
            and names[0].filename.lower().endswith(".csv")
            and 0 < names[0].file_size < 12 * MB,
            "invalid ZIP members",
        )
        with a.open(names[0]) as raw:
            return parse((x.decode("latin-1") for x in raw), r, k)


def load(extra, fetch):
    main = json.loads(REFERENCE.read_bytes())["sources"]
    urls = planned()
    require(extra.keys() == urls.keys(), "unexpected archive keys")
    hashes = {}
    all_regions = {}
    for r in mom.REGIONS:
        block = {}
        for k in mom.KINDS:
            name = mom.key(r, k)
            item = main[name]
            path = check(item, URLS[name], fetch)
            hashes[name] = item["sha256"]
            block[k] = mom.read(path, r, k)
        for k in NEW:
            name = key(r, k)
            block[k] = read(check(extra[name], urls[name], fetch), r, k)
        all_regions[r] = block
    return all_regions, hashes
