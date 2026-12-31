"""Replay the scoped AUD reference materials. Keep subsequent versions distinct."""

import json
import os
import re
import tempfile
import time
from datetime import date
from pathlib import Path

from . import australia_fx as fx
from . import sources as s
from .inventory import state
from .sources import CACHE, MB, REFERENCE, ROOT, digest, require

PLAN = ROOT / "spec/australia.json"
GUARD = ROOT / "spec/australia_time.json"
REPORT = ROOT / "evidence/australia.json"
PRIMARY = ("cal_XASX", "intl_ewa", "intl_ewa_index", "h10_20191125")
SHARED = date(2019, 11, 25)
COMPARED = CACHE / "australia-compared.json"


def read_fed(meta, url, fetch, refresh, changes, cache=CACHE, observed=None):
    """url is a code-defined address constructed from the fixed calendar."""
    require(re.fullmatch(r"[a-f0-9]{64}", meta["sha256"]), "invalid document identifier")
    path = cache / "objects" / meta["sha256"]
    require(meta["url"] == url and 0 < meta["bytes"] <= 5 * MB, "wrong source")
    status = state(path, meta)
    require(status in ("missing", "verified"), "damaged cached file")
    if observed is not None:
        require(not fetch and not refresh, "comparison replay is offline")
        if url in observed:
            actual = observed[url]["observed"]
            require(
                re.fullmatch(r"[a-f0-9]{64}", actual)
                and actual != meta["sha256"]
                and observed[url]["original"] == meta["sha256"],
                "wrong comparison pair",
            )
            dest = path.parent / actual
            require(
                dest.is_file()
                and not dest.is_symlink()
                and 0 < dest.stat().st_size <= 5 * MB
                and digest(dest) == actual,
                "unverified comparison cache",
            )
            changes.append({"url": url, "original": meta["sha256"], "observed": actual})
            return dest
    if status == "verified" and not refresh:
        return path
    require(fetch or refresh, "missing release, use --fetch or --compare-latest")
    path.parent.mkdir(exist_ok=True, parents=True)
    time.sleep(1.05)
    with tempfile.TemporaryDirectory(dir=cache) as d:
        local = Path(d) / "h10"
        with local.open("wb") as w:
            s.read_public(url, w, 5 * MB)
        actual = digest(local)
        dest = path.parent / actual
        if not dest.exists():
            os.replace(local, dest)
        require(not dest.is_symlink() and digest(dest) == actual, "invalid observed object")
    if actual != meta["sha256"]:
        changes.append({"url": url, "original": meta["sha256"], "observed": actual})
        require(refresh, "changed H.10 vintage, inspect first or explicitly compare scoped fields")
    else:
        require(state(dest, meta) == "verified", "wrong size")
    return dest


def fixed(key, meta, fetch):
    require(re.fullmatch(r"[a-f0-9]{64}", meta["sha256"]), "invalid document identifier")
    path = CACHE / "objects" / meta["sha256"]
    require(meta["url"] == s.URLS[key], "unexpected primary URL")
    if not path.exists() and fetch:
        got = s.fetch(key, CACHE)
        require(got["sha256"] == meta["sha256"], "primary input changed")
    require(state(path, meta) == "verified", "missing primary or incorrect version")
    return path


def verify_fields(expected, actual):
    require(actual == expected, "scoped dates or FX values changed, investigate separately")


def save_comparison(changes, target=COMPARED):
    target.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        tmp = Path(directory) / "verified"
        tmp.write_text(json.dumps(changes, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, target)


def materials(extra, fetch=False, refresh=False, expected=None, replay=False):
    require(not replay or (not fetch and not refresh), "offline mode")
    require((not replay and not refresh) or expected, "need fixed field digests")
    pairs = json.loads(COMPARED.read_bytes()) if replay else None
    observed = {v["url"]: v for v in pairs} if replay else None
    main = json.loads(REFERENCE.read_bytes())["sources"]
    hashes = {k: main[k]["sha256"] for k in PRIMARY}
    files = {k: fixed(k, main[k], fetch or refresh) for k in PRIMARY if not k.startswith("h10_")}
    changes = []
    fed = {
        k: read_fed(extra[k], url, fetch, refresh, changes, observed=observed)
        for k, url in fx.STATIC.items()
    }
    releases = fx.directory(fed["dates"])
    history = fx.history(fed["history"])
    ids = {
        "dates": fx.stamp(list(map(str, releases))),
        "history": fx.stamp({str(k): v for k, v in history.items()}),
    }
    dates = fx.month_ends(files["cal_XASX"])
    selected = {fx.clock(releases, t): t for t in dates}
    require(len(selected) == 144 and SHARED in selected, "unexpected selection")
    require(set(extra) == set(fx.STATIC) | {str(x) for x in selected if x != SHARED}, "sample keys")
    data = {}
    for issue, t in selected.items():
        meta = main["h10_20191125"] if issue == SHARED else extra[str(issue)]
        path = read_fed(meta, fx.h10_url(issue), fetch, refresh, changes, observed=observed)
        row = fx.weekly(path, issue)
        ids[str(issue)] = fx.stamp(row)
        data[t] = issue, row
    if expected is not None:
        verify_fields(expected, ids)
    require(not replay or pairs == changes, "comparison file changed or incomplete")
    return files, hashes, changes, ids, history, data


def clock_samples(history, data):
    comparisons = {}
    quarantine = {}
    for t, (issue, row) in data.items():
        day = str(t.date())
        if row["release"] != str(issue):
            quarantine[day] = {"directory": str(issue), **row}
        else:
            comparisons[day] = fx.record(t, issue, row, history)
    return {
        "months_reviewed": len(data),
        "country_weekdays": len(history),
        "missing_daily_observations": sum(v is None for v in history.values()),
        "release_conflicts": quarantine,
        "rows": comparisons,
    }
