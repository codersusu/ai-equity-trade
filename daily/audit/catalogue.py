"""Offline stock and ETF directory check, no product data, account or network.

The anchors are public prior SEC covers. A code is a lookup hint only. The
first advertised date can rule out a row but can never certify a match.
"""

import argparse
import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path

from lxml import html

from .sources import MB, ROOT, digest, require

SPEC = ROOT / "spec" / "catalogue.json"
EVIDENCE = ROOT / "evidence" / "catalogue.json"
LABEL = "Start Date"
SUFFIX = "-DELISTED"
LINE = re.compile(r"(\S+) \(.*\) Start Date:\s*(\d{4}-\d{2}-\d{2})")


def parse(raw):
    """Treat separate visible text nodes as advertised records. Retain all duplicates."""
    tree = html.document_fromstring(
        raw.decode("utf-8-sig"), parser=html.HTMLParser(no_network=True)
    )
    for node in tree.xpath("//script|//style|//noscript|//svg"):
        node.drop_tree()
    book = defaultdict(list)
    rejected = 0
    for bit in tree.xpath("//body//text()"):
        row = " ".join(bit.split())
        if LABEL not in row:
            continue
        match = LINE.fullmatch(row)
        if not match:
            rejected += 1
            continue
        sym, first = match.groups()
        sym = sym.upper()
        try:
            when = date.fromisoformat(first)
        except ValueError:
            rejected += 1
            continue
        key = sym.removesuffix(SUFFIX)
        if not key:
            rejected += 1
            continue
        book[key].append((when, sym.endswith(SUFFIX)))
    require(book, "no visible start-date lines")
    return dict(book), {
        "parsed": sum(map(len, book.values())),
        "unparsed": rejected,
        "distinct_base_codes": len(book),
        "tagged_rows": sum(tag for rows in book.values() for _, tag in rows),
        "base_codes_repeated": sum(len(rows) > 1 for rows in book.values()),
    }


def lookup(book, code, day):
    rows = book.get(code.upper(), [])
    cutoff = date.fromisoformat(day)
    return {
        "matches": len(rows),
        "tagged": sum(tag for _, tag in rows),
        "too_late": sum(d > cutoff for d, _ in rows),
        "not_excluded_by_start": sum(d <= cutoff for d, _ in rows),
        "tagged_not_excluded_by_start": sum(tag and d <= cutoff for d, tag in rows),
    }


def summarize(rows):
    return {
        "cases": len(rows),
        "no_matching_row": sum(r["matches"] == 0 for r in rows),
        "one_matching_row": sum(r["matches"] == 1 for r in rows),
        "several_matching_rows": sum(r["matches"] > 1 for r in rows),
        "some_tagged": sum(r["tagged"] > 0 for r in rows),
        "some_start_too_late": sum(r["too_late"] > 0 for r in rows),
        "every_start_too_late_if_present": sum(
            r["matches"] > 0 and not r["not_excluded_by_start"] for r in rows
        ),
        "some_not_excluded": sum(r["not_excluded_by_start"] > 0 for r in rows),
        "some_tagged_not_excluded": sum(r["tagged_not_excluded_by_start"] > 0 for r in rows),
        "count_of_rows": {k: sum(r[k] for r in rows) for k in rows[0]} if rows else {},
    }


def check(stock_path, etf_path):
    settings = json.loads(SPEC.read_text())
    for name, sha in settings["evidence"].items():
        require(digest(ROOT / "evidence" / name) == sha, "SEC anchor changed")
    links = json.loads((ROOT / "evidence" / "removal_links.json").read_text())["linkages"]
    removal = json.loads((ROOT / "evidence" / "removal.json").read_text())
    require(removal["mapping_sha256"] == settings["evidence"]["removal_links.json"], "old mapping")
    cases = removal["cases"]
    require(cases.keys() == links.keys() and len(cases) == 24, "removal frame")
    books = {}
    counts = {}
    fingerprint = {}
    controls = {}
    for key, path in (("stocks", stock_path), ("etfs", etf_path)):
        require(path.is_file() and path.stat().st_size <= 16 * MB, "local product HTML required")
        fingerprint[key] = digest(path)
        books[key], counts[key] = parse(path.read_bytes())
        controls[key] = {
            sym: lookup(books[key], sym, day) for sym, day in settings["controls"][key].items()
        }
    flags = {}
    unresolved = []
    for case, item in cases.items():
        sym = item["symbol"]
        require(sym == links[case]["symbol"], "cover code changed")
        if not sym:
            unresolved.append(case)
            continue
        require(item["activity"]["status"] == "observed", "unobserved case")
        day = item["activity"]["last_positive"]
        flags[case] = {k: lookup(book, sym, day) for k, book in books.items()}
    require((len(flags), len(unresolved)) == (17, 7), "SEC frame changed")
    return {
        "attribution_for_original_snapshot": settings["metadata"]["attribution"],
        "spec_sha256": digest(SPEC),
        "directory_sha256": fingerprint,
        "frozen_inputs": all(fingerprint[k] == settings["metadata"][k]["sha256"] for k in books),
        "counts": counts,
        "unresolved": unresolved,
        "prior_case_flags": flags,
        "summary": {k: summarize([line[k] for line in flags.values()]) for k in books},
        "controls": controls,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stocks", type=Path)
    parser.add_argument("etfs", type=Path)
    args = parser.parse_args()
    result = check(args.stocks, args.etfs)
    if result["frozen_inputs"]:
        require(result == json.loads(EVIDENCE.read_text()), "frozen catalogue check changed")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
