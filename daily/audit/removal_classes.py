"""Classify SEC Form 25 descriptions conservatively before any historical ticker join."""

import hashlib
import json
import re
from collections import Counter
from datetime import date
from xml.etree import ElementTree as ET

from . import removal_voluntary
from .identity import EXCHANGES, NOTICES
from .removal_inputs import PLAN
from .sources import require

KNOWN = frozenset(v[0] for v in NOTICES.values())


def norm(s):
    return " ".join(s.casefold().split())


def xml_fields(file, n):
    root = ET.parse(file).getroot()
    require(root.tag == "notificationOfRemoval", "unexpected XML form")
    for field in (
        "issuer/cik",
        "exchange/cik",
        "ruleProvision",
        "descriptionClassSecurity",
        "signatureData/signatureDate",
    ):
        require(
            len(root.findall(field)) == 1 and root.findtext(field), "missing or ambiguous 25 field"
        )
    ci = int(root.findtext("issuer/cik"))
    venue = int(root.findtext("exchange/cik"))
    signed = date.fromisoformat(root.findtext("signatureData/signatureDate"))
    provision = root.findtext("ruleProvision")
    m = re.fullmatch(r"17 CFR 240\.12d2-2\((?:a\)\([1-4]|[bc])\)", provision)
    require(m and n.issuer == ci and n.venue == venue, "unknown reason or changed registrant")
    title = root.findtext("descriptionClassSecurity")
    # These are literal field checks, not attempts to deduce an event from its date.
    tags = [el.tag.casefold() for el in root.iter()]
    no_dedicated_fields = not any(
        re.search("symbol|ticker|cusip|isin|lasttrade|lasttrad|price|delistdate|consideration", t)
        for t in tags
    )
    return {
        "venue": EXCHANGES[venue],
        "provision": provision.split("12d2-2")[1].replace("(", "").replace(")", ""),
        "signed": str(signed),
        "no_dedicated_identifier_or_terms_field": no_dedicated_fields,
    }, title


def sample(rows, protocol):
    salt = protocol["salt"]
    eligible = [
        a
        for a, r in rows.items()
        if r["form"] == "25-NSE" and r["kind"] == "common" and a not in KNOWN
    ]
    scores = {a: hashlib.sha256((salt + "|" + a).encode("utf-8")).hexdigest() for a in eligible}
    selected = sorted(eligible, key=lambda a: (scores[a], a))[:24]
    return len(eligible), {a: scores[a] for a in selected}


def summary(group):
    dates = Counter(r["file_minus_sign_days"] for r in group)
    xml = [r for r in group if "no_dedicated_identifier_or_terms_field" in r]
    return {
        "n": len(group),
        "issuers": len({r["cik"] for r in group}),
        "xml": len(xml),
        "without_dedicated_fields": sum(r["no_dedicated_identifier_or_terms_field"] for r in xml),
        "class_group": dict(Counter(r["kind"] for r in group)),
        "rule": dict(Counter(r["provision"] for r in group)),
        "common_by_rule": dict(Counter(r["provision"] for r in group if r["kind"] == "common")),
        "venue": dict(Counter(r["venue"] for r in group)),
        "filing_minus_sign_days": {str(k): v for k, v in sorted(dates.items())},
    }


def classify_kind(s, pattern):
    clean = norm(s)
    if re.fullmatch(pattern, clean):
        return "common"
    if re.search(r"\b(?:common stock|(?:ordinary|common) shares?)\b", clean):
        return "other_common_reference"
    return "outside_screen"


def classify(notices, source):
    screen = json.loads(PLAN.with_name("removal_screen.json").read_bytes())
    require(set(screen["exclude_prior_exchange_examples"]) == KNOWN, "historical cases changed")
    rows = {}
    require(
        {a for a, n in notices.items() if n.venue is None} == removal_voluntary.READINGS.keys(),
        "voluntary set changed",
    )
    for a, n in sorted(notices.items()):
        path = source.notice(n)
        if n.venue is not None:
            detail, title = xml_fields(path, n)
            detail["kind"] = classify_kind(title, screen["pattern"])
        else:
            detail = removal_voluntary.read(a, path)
        rows[a] = {
            "form": n.form,
            "cik": n.issuer,
            "filed": str(n.filed),
            **detail,
            "file_minus_sign_days": (n.filed - date.fromisoformat(detail["signed"])).days,
        }
    total, scores = sample(rows, json.loads(PLAN.read_bytes()))
    counts = {
        tag: summary([r for r in rows.values() if r["form"] == tag])
        for tag in ("25-NSE", "25-NSE/A", "25", "25/A")
    }
    return {
        "by_form": counts,
        "eligible_excluding_known": total,
        "ordered_sample": list(scores),
        "hashes": scores,
        "notices": rows,
    }
