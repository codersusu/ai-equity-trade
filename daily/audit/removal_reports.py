"""Reproduce the 24 issuer case lookups without using the MIDAS ticker histories."""

import argparse
import json
import re
from collections import Counter

from lxml import html

from . import filings
from . import removal_frame as rf
from . import removal_inputs as tr
from .sources import MB, ROOT, digest, filing_index, require

MAP = ROOT / "evidence/removal_links.json"


def fact_text(el):
    return " ".join(" ".join(el.itertext()).replace("\u200b", "").split())


def body(path):
    raw = path.read_bytes()
    if b"<TEXT>" in raw:
        raw = raw.split(b"<TEXT>", 1)[1].split(b"</TEXT>")[0]
    doc = html.fromstring(raw, parser=html.HTMLParser(no_network=True))
    for node in doc.xpath(
        "//*[local-name()='ix:header' or local-name()='ix:hidden' "
        "or local-name()='script' or local-name()='style']"
    ):
        node.drop_tree()
    return doc


def inspect_cover(doc):
    # Limit manual validation to the front of the primary filing. Search names
    # directly in the inline submission, not the current issuer ticker list.
    tagged = []
    for el in doc.iter("ix:nonnumeric"):
        if el.get("name", "").split(":")[-1].casefold() == "tradingsymbol":
            tagged.append(fact_text(el).upper())
    return fact_text(doc)[:6000], sorted(set(tagged))


def index_page(source, r):
    path = source.file(r.acc + "_idx", r.index, 2 * MB)
    dt = filings.accepted(path, r.acc)
    require(filings.index_date(path, r.acc, "Filing Date") == r.filed, "index date changed")
    return path, dt


def read_report(source, r):
    path, dt = index_page(source, r)
    url = tr.primary(path, r.index)
    page = html.fromstring(path.read_bytes(), parser=html.HTMLParser(no_network=True))
    sizes = []
    for row in page.xpath("//tr[td]"):
        cells = row.xpath("./td")
        if len(cells) >= 5 and cells[0].text_content().strip() == "1":
            sizes.append(cells[4].text_content().strip())
    require(len(sizes) == 1 and sizes[0].isdigit(), "check primary size")
    info = {"form": r.form, "acc": r.acc, "filed": str(r.filed), "accepted": dt.isoformat()}
    if int(sizes[0]) > 32 * MB:
        return {**info, "status": "size_limit"}, None, dt
    doc = source.file(r.acc + "_doc", url, 33 * MB)
    return {**info, "status": "retrieved"}, doc, dt


def selected(inputs, frame, source):
    rows = json.loads(rf.FRAME.read_bytes())
    indexed = [source.file(q, tr.quarters(q), 14 * MB) for q in tr.EXTRA]
    reports = tr.reports(indexed + [inputs["edgar_2019q4"]])
    pairs = {}
    for i, a in enumerate(rows["ordered_sample"], 1):
        n = frame[a]
        prior, event = tr.select(n, reports[n.issuer])
        pairs[f"{i:02}"] = (n, prior, event)
    return pairs


def check_hint(key, venue, cover, tagged, hint):
    # The registered excerpts are identifying strings, not a general extractor.
    # Require the manually reviewed identity and the exact printed context.
    context = hint["context"]
    symbol = hint["symbol"]
    require(
        context and cover.casefold().count(context.casefold()) == 1, "cover text ambiguous: " + key
    )
    if symbol is None:
        require(not tagged and hint["reason"], "explain unresolved issuer")
        return {"resolution": hint["reason"], "symbol": None, "inline": tagged}
    require(
        re.fullmatch(r"[A-Z][A-Z0-9.-]{0,9}", symbol)
        and re.search(r"(?<![A-Z0-9.])" + re.escape(symbol) + r"(?![A-Z0-9.])", context),
        "unconfirmed cover symbol: " + key,
    )
    names = {
        "NYSE": ("new york stock exchange", "nyse"),
        "Nasdaq": ("nasdaq",),
        "NYSE American": ("nyse american",),
    }
    require(any(v in context.casefold() for v in names[venue]), "venue differs: " + key)
    require(
        "common" in context.casefold() or "ordinary" in context.casefold(), "missing stock class"
    )
    require(not tagged or symbol in tagged, "inline conflict: " + key)
    return {"resolution": "prior_cover", "symbol": symbol, "inline": tagged}


def review(inputs, frame, source, manual):
    pairs = selected(inputs, frame, source)
    cases = {}
    used = set()
    event_paths = {}
    for key, (n, prior, event) in pairs.items():
        page = source.file(n.acc + "_idx", filing_index(n.issuer, n.acc), 2 * MB)
        ts = filings.accepted(page, n.acc)
        require(filings.index_date(page, n.acc, "Filing Date") == n.filed, "25 date changed")
        row = {
            "notice": n.acc,
            "accepted": ts.isoformat(),
            "cik": n.issuer,
            "resolution": "no_prior",
            "symbol": None,
            "inline": [],
        }
        if prior:
            info, doc, accepted = read_report(source, prior)
            require(accepted < ts, "filing not accepted before notice")
            row.update({"prior": info, "age_days": (n.filed - prior.filed).days})
            if doc:
                used.add(key)
                cover, tagged = inspect_cover(body(doc))
                row.update(check_hint(key, tr.EXCHANGES[n.venue], cover, tagged, manual[key]))
            else:
                row["resolution"] = "size_limit"
        if event:
            info, doc, _ = read_report(source, event)
            row["event"] = info
            if doc:
                event_paths[key] = doc
        cases[key] = row
    require(used == manual.keys(), "unmatched manual evidence")
    summary = {
        "n": len(pairs),
        "prior": sum("prior" in r for r in cases.values()),
        "nearby": sum("event" in r for r in cases.values()),
        "resolution": dict(Counter(r["resolution"] for r in cases.values())),
        "inline_with_symbol": sum(
            bool(r["inline"]) and r["symbol"] in r["inline"] for r in cases.values()
        ),
    }
    return {
        "frame_sha256": digest(rf.FRAME),
        "sources": source.meta,
        "cover_readings": manual,
        "summary": summary,
        "linkages": cases,
    }, event_paths


def replay(allow_fetch=False):
    saved = json.loads(MAP.read_bytes())
    inputs, frame = rf.replay(json.loads(rf.FRAME.read_bytes()), allow_fetch)
    source = tr.Sources(saved["sources"], allow_fetch)
    result, events = review(inputs, frame, source, saved["cover_readings"])
    require(result == saved and source.used.keys() == source.meta.keys(), "changed mapping")
    return inputs, frame, events, result["linkages"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="Fetch missing frozen SEC notices and reports"
    )
    args = parser.parse_args()
    _, _, events, links = replay(args.fetch)
    print(
        f"Verified the sealed prior-cover mapping for {len(links)} notices and {len(events)} nearby reports."
    )


if __name__ == "__main__":
    main()
