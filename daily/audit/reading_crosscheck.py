"""Post-score diagnostics only. Preserve every choice and official denominator.

Compare the SEC quarterly extract with individual original 10-Q instances,
including filings which the preregistered extraction could not label. Use a
separate sensitivity for dates and compare the practical timing of each method.
No additional firm is scored against a substitute reference.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
from datetime import date, datetime, time
from decimal import Decimal
from urllib.parse import urljoin

from lxml import etree, html

from . import calendars, filings
from . import reading_clock as clock
from . import reading_score as score
from .reading_inputs import SAMPLE, checked
from .sources import (
    CACHE,
    MB,
    REFERENCE,
    ROOT,
    URLS,
    digest,
    filing_index,
    require,
    save_json,
)

REPORT = ROOT / "evidence" / "reading_crosscheck.json"
TAGS = {"EarningsPerShareDiluted": "diluted", "EarningsPerShareBasicAndDiluted": "joint"}
X = "{http://www.xbrl.org/2003/instance}"
USD = ("http://www.xbrl.org/2003/iso4217", "USD")
SHARES = ("http://www.xbrl.org/2003/instance", "shares")
TARGET = date.fromisoformat(score.TARGET_DATE)


def instance_url(path, cik, accession):
    page = html.fromstring(path.read_bytes(), parser=html.HTMLParser(no_network=True))
    require(accession in page.text_content(), "unrelated index")
    # Combined submissions may store the XML under a named co-filer's SEC directory.
    names = page.xpath('//*[@class="companyName"]')
    issuers = {int(c) for x in names for c in re.findall(r"CIK:\s*(\d+)", x.text_content())}
    require(cik in issuers, "index for a different filer")
    rows = [r.xpath("td") for r in page.xpath('//table[@summary="Data Files"]//tr[td]')]
    fits = [
        cells
        for cells in rows
        if len(cells) >= 5 and cells[3].text_content().strip() in {"XML", "EX-101.INS"}
    ]
    require(len(fits) == 1, "no unique filing instance")
    links = fits[0][2].xpath(".//a/@href")
    require(len(links) == 1, "unexpected instance link")
    url = urljoin(filing_index(cik, accession), links[0])
    base, name = url.rsplit("/", 1)
    bases = {filing_index(c, accession).rsplit("/", 1)[0] for c in issuers}
    require(
        base in bases and re.fullmatch(r"[a-zA-Z0-9._-]+\.xml", name, re.IGNORECASE),
        "unexpected SEC location",
    )
    require(0 < int(fits[0][4].text_content()) <= 24 * MB, "unexpected instance size")
    return url


def measure(node):
    name = (node.text or "").strip()
    parts = name.split(":")
    require(len(parts) in (1, 2), "bad measure")
    return node.nsmap.get(parts[0] if len(parts) == 2 else None), parts[-1]


def verify_unit(unit):
    top = unit.findall(f"{X}divide/{X}unitNumerator/{X}measure")
    bottom = unit.findall(f"{X}divide/{X}unitDenominator/{X}measure")
    require(
        len(unit) == 1
        and len(top) == len(bottom) == 1
        and measure(top[0]) == USD
        and measure(bottom[0]) == SHARES,
        "EPS unit must be USD per share",
    )


def elements(root, name):
    items = root.findall(X + name)
    unique = {x.get("id"): x for x in items}
    require(None not in unique and len(items) == len(unique), "missing or duplicate XBRL ID")
    return unique


def separate(context):
    return (
        context.find(f"{X}entity/{X}segment") is not None
        or context.find(X + "scenario") is not None
    )


def issuer(context):
    ident = context.find(f"{X}entity/{X}identifier")
    require(
        ident is not None and ident.get("scheme") == "http://www.sec.gov/CIK", "expected SEC CIK"
    )
    return int(ident.text)


def facts(path, cik, end):
    doc = etree.parse(str(path), etree.XMLParser(no_network=True, resolve_entities=False))
    root = doc.getroot()
    require(root.tag == X + "xbrl" and not doc.docinfo.doctype, "unexpected XML type")
    cs = elements(root, "context")
    units = elements(root, "unit")

    def primary(label):
        values = {
            x.text.strip()
            for x in root.findall("{*}" + label)
            if re.fullmatch(
                r"http://xbrl.sec.gov/dei/20\d\d-\d\d-\d\d", etree.QName(x).namespace or ""
            )
            and issuer(cs[x.get("contextRef")]) == cik
            and not separate(cs[x.get("contextRef")])
        }
        require(len(values) == 1, "missing or conflicting issuer metadata")
        return values.pop()

    require(
        int(primary("EntityCentralIndexKey")) == cik and primary("DocumentType") == "10-Q",
        "unrelated instance",
    )
    require(
        date.fromisoformat(primary("DocumentPeriodEndDate")) == end, "period differs from SEC index"
    )
    fiscal = primary("DocumentFiscalPeriodFocus")
    require(fiscal in {"Q1", "Q2", "Q3"}, "unexpected fiscal period")
    found = {k: set() for k in TAGS.values()}
    segmented = set()
    counts = Counter()
    for tag, group in TAGS.items():
        for x in root.findall("{*}" + tag):
            if not re.fullmatch(
                r"http://fasb.org/us-gaap/20\d\d-\d\d-\d\d", etree.QName(x).namespace or ""
            ):
                continue
            c = cs[x.get("contextRef")]
            if issuer(c) != cik or not x.text or not x.text.strip():
                continue
            p = c.find(X + "period")
            if p.findtext(X + "endDate") != end.isoformat():
                continue
            start = date.fromisoformat(p.findtext(X + "startDate"))
            days = (end - start).days + 1
            if not 80 <= days <= 100:
                continue
            verify_unit(units[x.get("unitRef")])
            value = Decimal(x.text.strip())
            require(value.is_finite(), "non-finite EPS")
            if separate(c):
                segmented.add((group, x.get("contextRef"), value))
                continue
            counts[group] += 1
            found[group].add((start, value))
    output = {
        "fiscal_quarter": fiscal,
        "period_end": end.isoformat(),
        "segmented_context_values": len(segmented),
    }
    for group, values in found.items():
        if values:
            require(len(values) == 1, "multiple issuer-period EPS values")
            start, v = values.pop()
            output[group] = {
                "start": start.isoformat(),
                "value_usd_per_share": str(v),
                "equal_facts": counts[group],
            }
    return output


def archive_tags(path, accessions):
    def selected():
        lines = filings.read_member(path, "num.txt", 650 * MB)
        yield next(lines)
        for line in lines:
            if line[:20] in accessions and "\tEarningsPerShare" in line:
                yield line

    rows = list(csv.DictReader(selected(), delimiter="\t", quoting=csv.QUOTE_NONE))
    return {
        name: score.diluted_facts(
            [{**r, "tag": "EarningsPerShareDiluted"} for r in rows if r["tag"] == tag], accessions
        )
        for tag, name in TAGS.items()
    }


def reconcile(reference, observation, extracted):
    acc = reference["10q"]
    tags = []
    for group in TAGS.values():
        values = extracted[group].get(acc, set())
        if values:
            require(
                group in observation
                and values == {Decimal(observation[group]["value_usd_per_share"])},
                "archive and original instance disagree",
            )
            tags.append(group)
    observation["fsd_entity_tags"] = tags
    if reference["status"] == "labelled":
        require(
            "diluted" in tags
            and Decimal(reference["eps_usd"])
            == Decimal(observation["diluted"]["value_usd_per_share"]),
            "primary reference not verified",
        )
        return "primary_verified"
    require(
        reference["status"] == "missing_diluted_entity_value" and "diluted" not in tags,
        "inconsistent missing value",
    )
    if "joint" in tags:
        return "fsd_joint_only_xml_both" if "diluted" in observation else "joint_only"
    if (
        observation["segmented_context_values"]
        and "diluted" not in observation
        and "joint" not in observation
    ):
        return "segmented_only"
    raise ValueError("unexplained missing value")


def with_floor(accepted, filed):
    """Sensitivity only. Midnight on filing date is still not verified distribution."""
    return max(accepted, datetime.combine(filed, time.min, calendars.NY))


def by_mode(rows, pair_timings):
    result = {}
    require(set(pair_timings) == set(rows), "timings missing or extra")
    for mode in sorted(next(iter(pair_timings.values()))):
        if mode == "received":
            continue
        keys = sorted(k for k, t in pair_timings.items() if t[mode] == "8k_first")
        out = {"8k_first": len(keys)}
        for method in score.METHODS:
            dist = Counter(rows[k][method]["outcome"] for k in keys)
            out[method] = {v: dist[v] for v in ("correct", "incorrect", "abstain")}
        # Either rule correct is a hindsight diagnostic, never a feasible chooser.
        out["only_assistant_exact"] = [
            k
            for k in keys
            if rows[k]["assistant"]["outcome"] == "correct"
            and all(rows[k][m]["outcome"] != "correct" for m in ("contextual", "proximity"))
        ]
        for a, b in (("assistant", "proximity"), ("proximity", "assistant")):
            out[f"{a}_exact_{b}_not_exact"] = [
                k
                for k in keys
                if rows[k][a]["outcome"] == "correct" and rows[k][b]["outcome"] != "correct"
            ]
        result[mode] = out
    return result


def evaluate(extra, fetch=False, cache=CACHE):
    sample = json.loads(SAMPLE.read_bytes())["cases"]
    scores = json.loads(score.RESULTS.read_bytes())
    original = json.loads(clock.REPORT.read_bytes())
    require(
        original["reading_results_sha256"] == digest(score.RESULTS)
        and scores["sample_sha256"] == digest(SAMPLE),
        "reading revisions differ",
    )
    labels = {k: r["reference"] for k, r in scores["cases"].items()}
    cases = {k: r for k, r in scores["cases"].items() if r["reference"]["status"] == "labelled"}
    require(set(extra) == {k for k, r in labels.items() if "10q" in r}, "incomplete cross-check")
    require(set(cases) == set(original["cases"]), "clock sample differs")
    descriptor = scores["reference_archive"]
    require(descriptor["url"] == score.PLAN["scoring"]["reference"], "wrong FSD")
    archive = checked(descriptor, 140 * MB, fetch, cache)
    precision = filings.rounded_period_note(archive)
    extracted = archive_tags(archive, {labels[k]["10q"] for k in extra})
    meta = json.loads(REFERENCE.read_bytes())["sources"]["cal_XNYS"]
    require(
        meta["url"] == URLS["cal_XNYS"] and meta["sha256"] == original["calendar_sha256"],
        "calendar differs",
    )
    calendar = calendars.verify_us(calendars.sessions(checked(meta, 12 * MB, fetch, cache)))
    cuts = json.loads(clock.PLAN.read_bytes())["cuts_et"]
    series = {cut: clock.timeline(sorted(calendar), time.fromisoformat(cut)) for cut in cuts}
    observations, timings, floors = {}, {}, {}
    for k, data in extra.items():
        ref = labels[k]
        who = sample[k]["filing"]
        acc = ref["10q"]
        idx = original["indices"][k]["index"] if k in cases else data["index"]
        base = filing_index(who["cik"], acc)
        require(idx["url"] in {base, base[:-1]}, "wrong 10-Q URL")
        path = checked(idx, 2 * MB, fetch, cache)
        end = filings.index_date(path, acc, "Period of Report")
        filed = filings.index_date(path, acc, "Filing Date")
        require(filed == date.fromisoformat(ref["filed"]), "filing date conflict")
        require(
            data["instance"]["url"] == instance_url(path, who["cik"], acc), "instance URL mismatch"
        )
        rec = facts(checked(data["instance"], 24 * MB, fetch, cache), who["cik"], end)
        rec["status"] = reconcile(ref, rec, extracted)
        observations[k] = rec
        if k not in cases:
            continue
        pair = original["cases"][k]
        a, b = [datetime.fromisoformat(pair[t + "_accepted_et"]) for t in ("8k", "10q")]
        require(b == filings.accepted(path, acc), "10-Q receipt changed")
        filed8 = date.fromisoformat(who["filed"])
        guarded = (with_floor(a, filed8), with_floor(b, filed))
        rec["filing_date_floor_delays"] = [x > y for x, y in zip(guarded, (a, b), strict=True)]
        timings[k] = pair["timing"]
        floors[k] = clock.compare_pair(*guarded, series)[0]
    strict = [cases[k] for k in cases if observations[k]["period_end"] == TARGET.isoformat()]
    joint = [
        r["joint"]
        for r in observations.values()
        if r["status"] in {"fsd_joint_only_xml_both", "joint_only"}
    ]
    return {
        "diagnostic": "post-score, no additional labels",
        "original_clock_sha256": digest(clock.REPORT),
        "inputs": extra,
        "archive_time_fields": precision,
        "inspected": observations,
        "breakdown": dict(Counter(r["status"] for r in observations.values())),
        "primary_negative": sum(Decimal(labels[k]["eps_usd"]) < 0 for k in cases),
        "omitted_joint_only_negative": sum(Decimal(r["value_usd_per_share"]) < 0 for r in joint),
        "original_labels_with_exact_end": score.summary(strict),
        "timely": by_mode(cases, timings),
        "timely_with_filing_date_floor": by_mode(cases, floors),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="retrieve missing SEC inputs")
    args = parser.parse_args()
    saved = json.loads(REPORT.read_bytes())
    actual = evaluate(saved["inputs"], args.fetch)
    save_json(CACHE / "reading_crosscheck.json", actual)
    require(actual == saved, "cross-check differs from saved diagnostic")
    print(
        json.dumps(
            {
                k: actual[k]
                for k in ("breakdown", "primary_negative", "omitted_joint_only_negative")
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
