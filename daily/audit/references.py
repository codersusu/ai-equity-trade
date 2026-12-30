"""Offline cross-check of inline citations against the round-one source index."""

import json
import re
from collections import Counter
from datetime import datetime, timedelta
from urllib.parse import parse_qsl, urlsplit

from .sources import REFERENCE, ROOT, require

REGISTRY = ROOT / "evidence" / "references.jsonl"
DOCS = ("README.md", "DATA.md", "RESEARCH.md", "RESULTS.md")


def safe_location(url):
    ref = urlsplit(url)
    require(
        ref.scheme == "https" and ref.hostname and ref.username is None and not ref.password,
        "nonpublic URL or embedded credentials",
    )
    for key, _ in parse_qsl(ref.query, keep_blank_values=True):
        require(
            not re.search(
                "token|pass(word)?|apikey|api[_-]key|auth|secret|signature|session",
                key,
                re.IGNORECASE,
            ),
            "check URL parameters before committing",
        )
    return ref


def record_check(item, inputs):
    url = item["url"]
    ref = safe_location(url)
    kind = item["kind"]
    if kind == "audit_input":
        key = item["key"]
        require(
            key in inputs and inputs[key]["url"].replace("(", "%28").replace(")", "%29") == url,
            "reference to a different audit input",
        )
    elif kind == "git_revision":
        commit = item["commit"]
        require(
            ref.hostname == "github.com"
            and re.fullmatch(r"[a-f0-9]{40}", commit)
            and re.search(r"/(?:tree|blob|commit)/" + commit + r"(?:/|$)", ref.path),
            "unversioned code reference",
        )
    else:
        if kind == "doi_metadata":
            require(
                ref.hostname == "doi.org"
                and ref.path.startswith("/10.")
                and item["metadata_url"] == "https://api.crossref.org/works" + ref.path,
                "mismatched DOI record",
            )
        else:
            require(
                kind == "public_document" and ref.hostname not in {"github.com", "doi.org"},
                "unclassified source",
            )
        require(
            item["bytes"] > 0
            and re.fullmatch("[a-f0-9]{64}", item["sha256"])
            and datetime.fromisoformat(item["retrieved_utc"]).utcoffset() == timedelta(0),
            "invalid document fingerprint or timestamp",
        )


def heading_ids(raw):
    """Local links use plain, unique ATX headings containing Chinese or ASCII text."""
    titles = re.findall(r"^#{1,6} (.+)$", raw, re.MULTILINE)
    return Counter(re.sub(r"[^\w -]", "", t.lower()).replace(" ", "-") for t in titles)


def review():
    entries = [json.loads(line) for line in REGISTRY.read_text(encoding="utf-8").splitlines()]
    source_index = json.loads(REFERENCE.read_bytes())["sources"]
    urls = set()
    for entry in entries:
        record_check(entry, source_index)
        require(entry["url"] not in urls, "duplicate reference")
        urls.add(entry["url"])
    needed = set()
    headers = {
        (ROOT / n).resolve(): heading_ids((ROOT / n).read_text(encoding="utf-8")) for n in DOCS
    }
    anchored_links = 0
    for name in DOCS:
        # Project style: explicit inline Markdown links, encode parentheses in destinations.
        raw = (ROOT / name).read_text(encoding="utf-8")
        for link in re.findall(r"\]\(([^)\n]+)\)", raw):
            if link.startswith("https://"):
                needed.add(link)
            else:
                relative, separator, fragment = link.partition("#")
                target = (ROOT / (relative or name)).resolve()
                require(
                    target.is_relative_to(ROOT) and target.is_file(), f"missing local target {link}"
                )
                if separator:
                    require(
                        target in headers and headers[target][fragment] == 1,
                        f"missing or ambiguous heading {link}",
                    )
                    anchored_links += 1
    require(needed <= urls, "missing references: " + ", ".join(sorted(needed - urls)))
    return {
        "distinct_citations": len(needed),
        "links_to_sections": anchored_links,
        "archived_not_cited": len(urls - needed),
        "registry": dict(Counter(r["kind"] for r in entries)),
    }


if __name__ == "__main__":
    print(json.dumps(review(), indent=2))
