"""R1-EPS. Two frozen text lookups and a common masked evidence window.

This module neither reads a 10-Q nor downloads anything. The reported EPS of a
current quarter has to be cited, not computed or forecast. Only the scorer is
permitted to map selected identifiers back to their amounts.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from lxml import html

from .sources import ROOT, require

PLAN = ROOT / "spec" / "reading_trial.json"
CODE = Path(__file__)
NUMBER = re.compile(
    r"(?<![A-Za-z0-9])(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?|(?<![A-Za-z0-9])\.[0-9]+"
)
CALENDAR = re.compile(
    r"(?:\bJan(?:uary)?|\bFeb(?:ruary)?|\bMar(?:ch)?|\bApr(?:il)?|\bMay|\bJun(?:e)?|\bJul(?:y)?|\bAug(?:ust)?|\bSep(?:t(?:ember)?)?|\bOct(?:ober)?|\bNov(?:ember)?|\bDec(?:ember)?)\.?\s*$",
    re.IGNORECASE,
)
TOKEN = re.compile(r"@(\d{3,})@")
DILUTED = re.compile(r"\b(?:diluted|dilution)\b", re.IGNORECASE)
ANCHOR = re.compile(
    r"\b(?:diluted|dilution|EPS|per\s+(?:(?:common|ordinary)\s+)?share)\b", re.IGNORECASE
)
EXCLUDE = re.compile(
    r"\b(?:non[ -]?GAAP|adjusted|adjustments?|adj\.?|core|underlying|normalized|excluding|non[ -]?recurring|operating\s+(?:earnings|income|EPS)|continuing operations|pro forma|cash EPS|outlook|expects?|forecast|guidance|estimated|projected|six months?|first half|year to date|YTD|full[ -]year|2018|Q1|first quarter)\b",
    re.IGNORECASE,
)
QUARTER = re.compile(r"\b(?:second quarter|June 30,? 2019|three months?|Q2|2Q19)\b", re.IGNORECASE)
CENTS = re.compile(r"\s*(?:cents?\b|¢)", re.IGNORECASE)
DIVIDEND = re.compile(
    r"\b(?:dividends?|book value|weighted.average|shares outstanding)\b", re.IGNORECASE
)


@dataclass(frozen=True)
class Evidence:
    masked: str
    amounts: dict[str, Decimal]

    @property
    def digest(self):
        return hashlib.sha256(self.masked.encode("utf-8")).hexdigest()


def normalize(raw: bytes) -> str:
    """Visible text approximation, not an HTML renderer. No remote resources or JS."""
    try:
        s = raw.decode("utf-8")
    except UnicodeDecodeError:
        s = raw.decode("windows-1252", errors="replace")
    if re.search(r"<(?:html|div|table|p|body)\b", s, re.IGNORECASE):
        doc = html.fromstring(s, parser=html.HTMLParser(no_network=True))
        for node in doc.xpath("//script|//style|//noscript|//head|//svg|//template"):
            node.drop_tree()
        for node in doc.xpath("//*[@style]"):
            if (
                re.search(
                    r"(?:display:\s*none|visibility:\s*hidden)", node.get("style"), re.IGNORECASE
                )
                and node.getparent() is not None
            ):
                node.drop_tree()
        s = " ".join(doc.itertext())
    s = unicodedata.normalize("NFKC", s).translate(str.maketrans("−–—", "---"))
    s = " ".join(s.split())
    require(not TOKEN.search(s), "unexpected placeholder in exhibit")
    return s


def mask(s: str) -> Evidence:
    amounts = {}

    def replace(m):
        raw = m[0]
        prior = s[max(0, m.start() - 20) : m.start()]
        if not re.search(r"\$\s*$", prior) and (
            re.fullmatch(r"(?:19|20)[0-9]{2}", raw)
            or (CALENDAR.search(prior) and re.fullmatch(r"[0-3]?[0-9]", raw))
        ):
            return raw
        index = f"{len(amounts) + 1:03d}"
        unit = 100 if CENTS.match(s[m.end() : m.end() + 30]) else 1
        amounts[index] = Decimal(raw.replace(",", "")) / unit
        return f"@{index}@"

    return Evidence(NUMBER.sub(replace, s), amounts)


def excerpt(raw: bytes) -> Evidence:
    """First 16 relevant phrases, fixed context, then one 3,600 character budget."""
    e = mask(normalize(raw))
    s = e.masked
    spans = []
    for hit in list(ANCHOR.finditer(s))[:16]:
        lo, hi = max(0, hit.start() - 174), min(len(s), hit.end() + 167)
        if spans and lo <= spans[-1][1]:
            spans[-1] = (spans[-1][0], hi)
        else:
            spans.append((lo, hi))
    parts = []
    size = 0
    for lo, hi in spans:
        left = 3600 - size
        if left <= 0:
            break
        hi = min(hi, lo + left)
        # Never show loose fragments of placeholder indices at the window boundary.
        for marker in TOKEN.finditer(s, max(0, lo - 15), min(len(s), hi + 15)):
            if marker.start() < lo < marker.end():
                lo = marker.end()
            if marker.start() < hi < marker.end():
                hi = marker.start()
        t = s[lo:hi]
        parts.append(t)
        size += len(t)
    visible = "\n[...]\n".join(parts)
    return Evidence(visible, {m[1]: e.amounts[m[1]] for m in TOKEN.finditer(visible)})


def sign_for(s, m, contextual):
    prior = s[max(0, m.start() - 85) : m.start()]
    after = s[m.end() : m.end() + 6]
    if re.search(r"(?:-|\bminus|negative)\s*\$?\s*$", prior, re.IGNORECASE):
        return -1
    if re.search(r"\(\s*\$?\s*$", prior) and re.match(r"\s*\)", after):
        return -1
    if contextual and re.search(
        r"\bloss(?:es)?\s+(?:(?:per\s+)?(?:diluted\s+)?(?:common\s+)?share\s+)?(?:of\s+|was\s+|were\s+)?(?:approximately\s+)?\$?\s*$",
        prior,
        re.IGNORECASE,
    ):
        return -1
    return 1


def proximity(masked: str):
    """First diluted/EPS phrase and nearest candidate no more than 68 characters away."""
    for s in masked.split("\n[...]\n"):
        tokens = list(TOKEN.finditer(s))
        for a in re.finditer(r"\b(?:diluted|EPS|dilution)\b", s, re.IGNORECASE):
            options = []
            for m in tokens:
                dist = max(m.start() - a.end(), a.start() - m.end())
                if dist <= 68 and not s[m.end() : m.end() + 10].lstrip().startswith("%"):
                    options.append((dist, m.start(), m))
            if options:
                m = min(options)[2]
                return m[1], sign_for(s, m, False)
    return None


def contextual(masked: str):
    """Prefer current, unadjusted, explicitly diluted per-share results."""
    ranked = []
    for i, s in enumerate(masked.split("\n[...]\n")):
        for a in DILUTED.finditer(s):
            for m in TOKEN.finditer(s):
                dist = max(m.start() - a.end(), a.start() - m.end())
                if dist > 68:
                    continue
                tail = s[m.end() :]
                if re.match(
                    r"\s*(?:%|(?:thousand|million|billion|basis points)\b)", tail, re.IGNORECASE
                ):
                    continue
                left = min(a.start(), m.start())
                right = max(a.end(), m.end())
                between = s[left:right]
                if len(TOKEN.findall(between)) > 1 or ". " in between:
                    continue
                # Context stops at the previous sentence, except for decimals already hidden.
                before = s[max(0, left - 85) : left].rsplit(". ", 1)[-1]
                fragment = before + between
                if EXCLUDE.search(fragment) or DIVIDEND.search(fragment):
                    continue
                adjacent = s[max(0, left - 35) : right + 20]
                score = -dist
                if re.search(r"\b(?:share|EPS)\b", adjacent, re.IGNORECASE):
                    score += 28
                if re.search(r"\$\s*\(?\s*$", s[: m.start()]) or CENTS.match(tail):
                    score += 15
                if re.search(r"\bGAAP\b", fragment, re.IGNORECASE):
                    score += 32
                if QUARTER.search(fragment):
                    score += 15
                if re.search(r"\b(?:net income|earnings|loss)\b", fragment, re.IGNORECASE):
                    score += 8
                if score < 0:
                    continue
                ranked.append((-score, i, m.start(), m[1], sign_for(s, m, True)))
    return min(ranked)[-2:] if ranked else None
