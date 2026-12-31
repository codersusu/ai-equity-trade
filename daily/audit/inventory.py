"""Verify frozen research inputs locally, without running any models or tests.

Only --fetch-shared with a named sub-study can request network access. The
ordinary command uses just the Python standard library. The printed totals
exclude separately licensed local files, article copies and product pages.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache"
EXTRA = {
    "main": ("round1",),
    "replication": ("replication_sample", "replication_results"),
    "reading_routes": ("route_sample", "route_results"),
    "reading": ("reading_sample", "reading_results", "reading_clock", "reading_crosscheck"),
    "fund_marks": ("fund_marks",),
    "fund_horizons": ("fund_horizons",),
    "removal": ("removal_frame", "removal_links"),
    "market_horizons": ("market_horizons",),
    "yen_translation": ("yen_translation",),
    "japan_transition": ("japan_transition",),
    "risk_refresh": ("risk_refresh",),
    "settlement_clock": ("settlement_clock",),
    "sector_transition": ("sector_transition",),
    "ownership": ("ownership_frame", "ownership"),
    "australia": ("australia",),
    "etf_scale": ("etf_scale",),
    "asset_growth": ("asset_growth",),
    "asset_dates": ("asset_dates",),
    "eps_vintages": ("eps_vintages",),
    "eps_review": ("eps_review",),
    "holdings_frequency": ("holdings_frequency",),
    "published_styles": ("published_styles",),
    "style_discrepancies": ("style_discrepancies",),
}
# These store only digests for files that are in the main manifest.
LINKS = {
    "fund_marks": ("fund_marks", "anchor_hashes"),
    "removal": ("removal_frame", "anchor_hashes"),
    "market_horizons": ("market_horizons", "market_sha256"),
    "etf_scale": ("etf_scale", "primary_sha256"),
    "panel_coverage": ("panel_coverage", "primary_sha256"),
    "limit_clock": ("limit_clock", "primary_sha256"),
    "retrieval": ("retrieval", "primary_sha256"),
    "distribution_budget": ("distribution_budget", "primary_sha256"),
    "basket_activity": ("basket_activity", "primary_sha256"),
    "asset_growth": ("asset_growth", "primary_sha256"),
    "asset_dates": ("asset_dates", "primary_sha256"),
    "risk_refresh": ("risk_refresh", "primary_sha256"),
    "market_score": ("market_score", "primary_sha256"),
    "style_loadings": ("style_loadings", "primary_sha256"),
    "yen_translation": ("yen_translation", "primary_sha256"),
    "basket_budget": ("basket_budget", "input_sha256"),
    "reinvestment_target": ("reinvestment_checks", "hashes"),
    "continuity_register": ("continuity_register", "directory_sha256"),
    "settlement_clock": ("settlement_clock", "primary_sha256"),
    "sector_snapshot": ("sector_snapshot", "primary_sha256"),
    "source_probe": ("source_probe", "primary_sha256"),
    "ownership": ("ownership_frame", "primary_sha256"),
    "holdings_frequency": ("holdings_frequency", "primary_sha256"),
    "published_styles": ("published_styles", "primary_sha256"),
    "style_discrepancies": ("style_discrepancies", "primary_sha256"),
    "australia": ("australia", "primary_sha256"),
    "sector_transition": ("sector_transition", "primary_sha256"),
}
GROUPS = tuple(dict.fromkeys((*EXTRA, *LINKS, "fund_continuity", "reading_provenance")))


def read(name):
    return json.loads((ROOT / "evidence" / f"{name}.json").read_bytes())


def rows(tree):
    """Only material source descriptors. Exclude code, selection and report hashes."""
    if isinstance(tree, dict):
        if "sha256" in tree:
            if (
                not re.fullmatch(r"[a-f0-9]{64}", tree["sha256"])
                or type(tree.get("bytes")) is not int
                or tree["bytes"] <= 0
                or not tree.get("url", "").startswith("https://")
            ):
                raise ValueError("invalid input descriptor")
            yield tree
        else:
            for v in tree.values():
                yield from rows(v)
    elif isinstance(tree, list):
        for v in tree:
            yield from rows(v)


def shared(name):
    if name == "reading":
        hashes = {"cal_XNYS": read("reading_clock")["calendar_sha256"]}
    elif name == "replication":
        hashes = {"cal_XNYS": read("replication_results")["calendar_sha256"]}
    elif name == "reading_routes":
        hashes = {"cal_XNYS": read("route_results")["calendar_sha256"]}
    elif name in LINKS:
        source, key = LINKS[name]
        hashes = read(source)[key]
    else:
        return {}
    primary = read("round1")["sources"]
    result = {k: primary[k] for k in hashes}
    if not result or any(v["sha256"] != hashes[k] for k, v in result.items()):
        raise ValueError(f"{name} references a different main input")
    return result


def group(name):
    extra = [meta for doc in EXTRA.get(name, ()) for meta in rows(read(doc))]
    if name in ("panel_coverage", "basket_activity"):
        midas = read("etf_scale")["sources"]
        for quarter, sha in read(name)["midas_hashes"].items():
            if midas[quarter]["sha256"] != sha:
                raise ValueError("different MIDAS file")
            extra.append(midas[quarter])
    if name in ("etf_scale", "panel_coverage", "basket_activity"):
        previous = read("settlement_clock")["sources"]
        archived = read(name)["settlement_hashes"]
        for part, sha in archived.items():
            meta = previous[part]
            if meta["sha256"] != sha:
                raise ValueError("different settlement reference file")
            extra.append(meta)
    if name == "retrieval":
        weeks = read("australia")["sources"]
        for issue, sha in read(name)["weekly_sha256"].items():
            meta = weeks[issue]
            if meta["sha256"] != sha:
                raise ValueError("different H.10 weekly release")
            extra.append(meta)
    if name == "style_loadings":
        original = (ROOT / "evidence/published_styles.json").read_bytes()
        manifest = read(name)
        if hashlib.sha256(original).hexdigest() != manifest["original_report_sha256"]:
            raise ValueError("factor exposures refer to a different source report")
        items = json.loads(original)["sources"]
        for key, sha in manifest["ff5_sha256"].items():
            if items[key]["sha256"] != sha:
                raise ValueError("changed five-factor series")
            extra.append(items[key])
    if name == "style_discrepancies":
        original = (ROOT / "evidence/published_styles.json").read_bytes()
        if hashlib.sha256(original).hexdigest() != read(name)["original_report_sha256"]:
            raise ValueError("format check refers to another style report")
        extra.extend(rows(json.loads(original)))
    if name == "eps_vintages":
        reused = read("reading_results")["reference_archive"]
        if reused["sha256"] != read(name)["reading_2019_sha256"]:
            raise ValueError("EPS diagnostic references a different filing archive")
        extra.append(reused)
    if name == "reading_provenance":
        for trial in ("reading", "replication"):
            sample = read(trial + "_sample")
            for key, result in read(trial + "_results")["cases"].items():
                if result["reference"]["status"] == "labelled":
                    extra.append(
                        sample["cases"][key]["exhibit"]
                        if trial == "reading"
                        else sample["sources"][key + "_exhibit"]
                    )
    if name == "sector_snapshot":
        quarter = read("fund_marks")["sources"]["bulk"]
        if quarter["sha256"] != read(name)["quarter_sha256"]:
            raise ValueError("sector snapshot references a different filing archive")
        extra.append(quarter)
    if name in {"fund_continuity", "continuity_register"}:
        annual = read("fund_horizons")["sources"]
        extra.extend(annual[k] for k in ("2011", "2021"))
    return extra + list(rows(shared(name)))


def state(path, meta):
    if path.is_symlink():
        return "invalid"
    try:
        if path.stat().st_size != meta["bytes"] or not path.is_file():
            return "invalid"
        with path.open("rb") as f:
            return (
                "verified"
                if hashlib.file_digest(f, "sha256").hexdigest() == meta["sha256"]
                else "invalid"
            )
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "unreadable"


def inventory(groups, cache=CACHE):
    objects = {}
    urls = set()
    seen = {}
    for name, items in groups.items():
        seen[name] = set()
        for meta in items:
            key = meta["sha256"]
            urls.add(meta["url"])
            if key in objects and objects[key]["bytes"] != meta["bytes"]:
                raise ValueError("conflicting sizes for one digest")
            objects[key] = meta
            seen[name].add(key)
    states = {k: state(cache / "objects" / k, v) for k, v in objects.items()}

    def tally(keys):
        counts = Counter(states[k] for k in keys)
        return {
            "unique_files": len(keys),
            "bytes": sum(objects[k]["bytes"] for k in keys),
            "verified": counts["verified"],
            "missing": counts["missing"],
            "invalid": counts["invalid"] + counts["unreadable"],
            "unverified_bytes": sum(objects[k]["bytes"] for k in keys if states[k] != "verified"),
        }

    return {
        "distinct_urls": len(urls),
        "groups": {name: tally(keys) for name, keys in seen.items()},
        "union": tally(objects),
        "problems_by_sha256": {k: s for k, s in states.items() if s != "verified"},
    }


def fetch_shared(name, cache=CACHE):
    """Resolve named, small subsets of the primary list only. Never fetch a manifest URL."""
    from . import sources

    mapping = shared(name)
    if not mapping:
        raise ValueError("select a study with shared main files")
    for key, meta in mapping.items():
        if sources.URLS[key] != meta["url"] or len(list(rows(meta))) != 1:
            raise ValueError(f"changed primary source: {key}")
        status = state(cache / "objects" / meta["sha256"], meta)
        if status == "missing":
            result = sources.fetch(key, cache)
            if result["sha256"] != meta["sha256"]:
                raise ValueError(f"changed input: {key}. Keep the frozen record.")
        elif status != "verified":
            raise ValueError(f"inspect the local object for {key} before retrying")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", choices=GROUPS, help="check one audit including shared inputs")
    parser.add_argument("--json", action="store_true", help="include each unresolved digest")
    parser.add_argument(
        "--require", action="store_true", help="nonzero exit if any input is missing"
    )
    parser.add_argument(
        "--fetch-shared",
        action="store_true",
        help="retrieve missing main inputs of one named optional audit only",
    )
    args = parser.parse_args(argv)
    if args.fetch_shared:
        if args.only not in (*LINKS, "reading", "replication"):
            parser.error("--fetch-shared needs --only and a group with shared main inputs")
        fetch_shared(args.only)
    names = (args.only,) if args.only else GROUPS
    report = inventory({name: group(name) for name in names})
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("Frozen input files only. Rows overlap. No local-only reports or page copies.")
        print(
            f"{'Audit':24} {'Verified / files':>16} {'Missing':>9} {'Invalid':>8} {'Bytes to verify':>17}"
        )
        for name, row in [*report["groups"].items(), ("Union", report["union"])]:
            pair = f"{row['verified']} / {row['unique_files']}"
            print(
                f"{name:24} {pair:>16} {row['missing']:9} {row['invalid']:8} {row['unverified_bytes']:17,}"
            )
        print(
            f"{report['distinct_urls']:,} distinct URLs, {report['union']['bytes']:,} total unique bytes."
        )
        print("Integrity only. Run the corresponding audit to check numeric results.")
    totals = report["union"]
    return int(bool(totals["invalid"] or (args.require and totals["missing"])))


if __name__ == "__main__":
    raise SystemExit(main())
