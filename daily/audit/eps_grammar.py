"""A conservative local grammar for a signed diluted per-share pointer.

This consumes only the same masked 8-K excerpts as the two simpler selectors,
with current year aligned to 2019. It can be wrong even when it abstains often.
"""

import re

from . import reading
from .replication_frame import TOKEN_YEAR
from .sources import require

# Amount before "per diluted [common] share" or after an explicit diluted label.
DIL = r"(?:basic\s+(?:and|&)\s+)?(?:fully\s+)?diluted"
UNIT = r"(?:common\s+|ordinary\s+)?share"
EPS = r"(?:earnings|income|loss|profit|net\s+(?:income|loss|earnings))(?:\s*\((?:income|loss|earnings)\))?"
AFTER = re.compile(rf"^\s*\)?\s*(?:cents?\b|¢)?\s*(?:per|a|/)\s+{DIL}\s+{UNIT}\b", re.IGNORECASE)
BEFORE = re.compile(
    rf"(?:\b{DIL}\s+(?:(?:{EPS}\s+)?per\s+{UNIT}|eps)\b|\b{EPS}\s+per\s+{DIL}\s+{UNIT}\b|\b{EPS}\s+per\s+{UNIT}\s*[-:–]?\s*{DIL}\b|\b{DIL}\b(?=\s*[:$]))(?:\s*\([^)]{{0,22}}\))?(?:\s+(?:of|was|were|is|at|totaled|amounted to|equals|approximately|about)){{0,3}}\s*[:=–-]?\s*[(−-]?\s*\$?\s*[(−-]?\s*$",
    re.IGNORECASE,
)
NOT_VALUE = re.compile(
    r"^\s*\)?\s*(?:%|percent|million|billion|thousand|basis points|per common share of dividends)",
    re.IGNORECASE,
)
NEGATIVE = re.compile(r"\b(?:net\s+)?loss(?:es)?\b", re.IGNORECASE)
AMBIGUOUS = re.compile(
    r"\b(?:income|profit|earnings)\s*[(\/]\s*loss|\bloss\s*[(\/]\s*(?:income|profit|earnings)",
    re.IGNORECASE,
)
BAD = re.compile(
    r"\b(?:adjusted|non[ -]?gaap|adj|normalized|core|adjustments?|excluding|exclude[sd]?|pro[ -]?forma|discontinued|continuing|prior|previous|last year|year[ -]ago|2018|2000|third quarter|first quarter|fourth quarter|six months?|first half|year to date|ytd|full[- ]year|forecast|expect(?:ed|s)?|estimate[sd]?|outlook|anticipates?|would have|guidance|target|class [a-z]|dividends?|book value|increas(?:ing|e|ed) by|decreas(?:ing|e|ed) by|down from|up from|compared (?:to|with)|versus|vs|Q[134])\b",
    re.IGNORECASE,
)
BREAK = re.compile(r"[.;|•]\s+|\n+")


def align(masked, year):
    require(year in (2016, 2018), "unknown year")

    def replace(m):
        t = m[0]
        if t[1].lower() == "q":
            return t[:2] + ("19" if int(t[2:]) == year % 100 else "00" if t[2:] == "19" else t[2:])
        return "2019" if int(t) == year else "2018" if int(t) == year - 1 else "2000"

    out = TOKEN_YEAR.sub(replace, masked)
    require(
        len(out) == len(masked) and reading.TOKEN.findall(out) == reading.TOKEN.findall(masked),
        "mask changed",
    )
    return out


def pick(masked):
    for s in masked.split("\n[...]\n"):
        for m in reading.TOKEN.finditer(s):
            before = s[max(0, m.start() - 155) : m.start()]
            tail = s[m.end() : m.end() + 112]
            before = BREAK.split(before)[-1]
            right = AFTER.search(tail)
            left = BEFORE.search(before)
            if not (left or right) or NOT_VALUE.search(tail):
                continue
            if BAD.search(before) or re.search(
                r"\b(?:operating|cash)\s+(?:income|earnings|eps)\b", before, re.IGNORECASE
            ):
                continue
            # A split decimal or split number is not reconstructed from adjacent fields.
            if re.search(r"@\s*\.\s*$", before) or re.search(r"^\s*\.\s*@\d{3,}@", tail):
                continue
            if not reading.CENTS.match(tail) and not re.search(r"\$\s*[(−-]?\s*$", before):
                continue
            if not before.strip():
                continue
            sign = reading.sign_for(s, m, False)
            if re.search(r"−\s*\$?\s*$", before):
                sign = -1
            if NEGATIVE.search(before) and not AMBIGUOUS.search(before):
                sign = -1
            return m[1], sign
    return None
