"""Offline byte-level comparison of dated H.10 observations. No data replacement."""

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import date

from . import inventory
from .sources import CACHE, MB, ROOT, digest, require, save_json

PLAN = ROOT / "spec/retrieval.json"
REPORT = ROOT / "evidence/retrieval.json"
SHARED = "2019-11-25"
MAIN = {"h10_20191125", "h10_20191202", "h10_20191223"}
PAIR = re.compile(
    rb'<link rel="stylesheet" href="/assets/main\.css" data-injected="worker-([a-z0-9]{8})">'
    rb'<script src="/assets/main\.js" data-injected="worker-([a-z0-9]{8})" '
    rb'defer type="module"></script>(?=</(?:head|HEAD)>)'
)


def masked_digest(raw):
    """Keep every other byte, including tag contents, capitalisation and whitespace."""
    hits = list(PAIR.finditer(raw))
    require(len(hits) == 1 and raw.count(b"data-injected") == 2, "inspect H.10 page structure")
    match = hits[0]
    require(match[1] == match[2], "inconsistent asset identifiers")
    changed = bytearray(raw)
    for k in (1, 2):
        changed[match.start(k) : match.end(k)] = b"________"
    return hashlib.sha256(changed).hexdigest()


def sources():
    primary = inventory.read("round1")["sources"]
    aux = inventory.read("australia")["sources"]
    require({k for k in primary if k.startswith("h10_")} == MAIN, "different primary sample")
    extra = {k: v for k, v in aux.items() if k not in ("dates", "history")}
    require(len(extra) == 143 and SHARED not in extra, "different weekly sample")
    first = {k: primary[k] for k in sorted(MAIN)}
    for key, row in {**first, **extra}.items():
        issue = date.fromisoformat(key.removeprefix("h10_"))
        require(
            row["url"] == f"https://www.federalreserve.gov/releases/h10/{issue:%Y%m%d}/",
            "mismatched issue date",
        )
    return first, extra


def by_use(primary, extra):
    """The November 25 page was retrieved independently for two different audits."""
    return {
        **{f"main/{k}": v for k, v in primary.items()},
        **{f"australia/{k}": v for k, v in extra.items()},
        "australia/" + SHARED: primary["h10_20191125"],
    }


def file_hash(cache, original, observed):
    require(isinstance(observed, str) and re.fullmatch("[0-9a-f]{64}", observed), "invalid digest")
    path = cache / "objects" / observed
    require(
        not path.is_symlink()
        and path.is_file()
        and 0 < path.stat().st_size == original["bytes"] <= 5 * MB,
        "missing deposit or different size",
    )
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == observed, "changed cached file")
    return masked_digest(raw)


def checked_index(expected, actual):
    """Check receipt identities, not the contents of non-weekly files."""
    require(isinstance(actual, dict) and set(expected) == set(actual), "changed main receipt keys")
    for k, v in expected.items():
        w = actual[k]
        require(w["url"] == v["url"] and w["bytes"] == v["bytes"], "changed URL or byte count")
        require(k in MAIN or w["sha256"] == v["sha256"], "other source change in main receipt")


def observations(expected, index, changes):
    """The Australian file records only changed pages, so omitted ones must be exact."""
    allowed = {v["url"]: v for k, v in expected.items() if k.startswith("australia/")}
    require(isinstance(changes, list), "expected a list of changes")
    observed = {}
    for pair in changes:
        require(set(pair) == {"url", "original", "observed"}, "unexpected comparison receipt")
        url = pair["url"]
        require(url in allowed and url not in observed, "unrelated or duplicate change")
        require(
            pair["original"] == allowed[url]["sha256"] and pair["original"] != pair["observed"],
            "wrong original in comparison",
        )
        observed[url] = pair["observed"]
    return {
        k: index[k.split("/")[1]]["sha256"]
        if k.startswith("main/")
        else observed.get(v["url"], v["sha256"])
        for k, v in expected.items()
    }


def totals(rows):
    states = Counter(item["status"] for item in rows.values())
    return {
        "uses": len(rows),
        "distinct_originals": len({v["original"] for v in rows.values()}),
        "distinct_observed": len({v["observed"] for v in rows.values()}),
        "distinct_urls": len({v["url"] for v in rows.values()}),
        "identical_uses": states["identical"],
        "id_only_uses": states["asset_identifier_only"],
        "distinct_originals_with_change": len(
            {v["original"] for v in rows.values() if v["original"] != v["observed"]}
        ),
    }


def verify(cache, wanted, fingerprints, observed):
    require(set(wanted) == set(observed), "incomplete comparisons")
    require(
        set(fingerprints) == {v["sha256"] for v in wanted.values()}, "different original coverage"
    )
    out = {}
    for k, meta in wanted.items():
        original, actual = meta["sha256"], observed[k]
        masked = file_hash(cache, meta, actual)
        require(masked == fingerprints[original], f"{k}: change outside the two asset identifiers")
        out[k] = {
            "url": meta["url"],
            "original": original,
            "observed": actual,
            "masked": masked,
            "status": "identical" if actual == original else "asset_identifier_only",
        }
    return out


def receipts(cache, wanted):
    idx = json.loads((cache / "index.json").read_bytes())
    checked_index(inventory.read("round1")["sources"], idx)
    return observations(wanted, idx, json.loads((cache / "australia-compared.json").read_bytes()))


def header(primary, extra):
    return {
        "scope": "Weekly HTML only. Identifiers are observed in the retrieval path. No inference about origin, release timing, data accuracy or the rest of the cache.",
        "spec_sha256": digest(PLAN),
        "primary_sha256": {k: x["sha256"] for k, x in primary.items()},
        "weekly_sha256": {k: x["sha256"] for k, x in extra.items()},
    }


def audit(compare=False, first=False, cache=CACHE):
    require(compare or not first, "first refetch requires receipt mode")
    manifest = json.loads(REPORT.read_bytes())
    primary, extra = sources()
    for k, v in header(primary, extra).items():
        require(manifest[k] == v, "different retrieval frame")
    wanted = by_use(primary, extra)
    exact = {k: v["sha256"] for k, v in wanted.items()}
    observed = receipts(cache, wanted) if compare else exact
    rows = verify(cache, wanted, manifest["masked_sha256"], observed)
    if first:
        require(manifest["first_refetch"] == observed, "different first refetch")
        require(manifest["first_refetch_totals"] == totals(rows), "different first totals")
    return {
        "mode": "receipt_comparison" if compare else "frozen",
        "summary": totals(rows),
        "uses": rows,
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument(
        "--compare-cached", action="store_true", help="read both local retrieval receipts"
    )
    cli.add_argument(
        "--require-first", action="store_true", help="also require the recorded first refetch"
    )
    opts = cli.parse_args()
    if opts.require_first and not opts.compare_cached:
        cli.error("--require-first requires --compare-cached")
    report = audit(opts.compare_cached, opts.require_first)
    if opts.compare_cached:
        save_json(CACHE / "retrieval-comparison.json", report)
    print(report["mode"], json.dumps(report["summary"], sort_keys=True))
    print("H.10 pages only. Revised files do not count as originals or certify the numeric checks.")


if __name__ == "__main__":
    main()
