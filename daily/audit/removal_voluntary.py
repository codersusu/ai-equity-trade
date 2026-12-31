"""Manual readings of non-XML issuer submissions in the 2019 Q4 frame.

These are audit classifications, not a tradable security master. A filing with
many funds or obligations counts once. Keep the date, venue and short class
identifiers independently checkable against the primary document.
"""

import re
from datetime import date

from lxml import html

from .sources import require

# Accession -> signature date, exchange, class group, short identifying text.
# Other classes can be present as well. Ambiguous check marks remain unverified.
READINGS = {
    "0000049728-19-000106": ("12-31", "American", "common", "common stock"),
    "0000072207-19-000097": ("12-27", "NYSE", "common", "common stock"),
    "0000088053-19-001045": ("11-07", "BZX", "fund", "xtrackers barclays international"),
    "0000088053-19-001046": ("11-07", "Arca", "fund", "xtrackers msci south korea"),
    "0000897101-19-001072": ("12-30", "Nasdaq", "common", "common stock"),
    "0000930413-19-002943": ("12-09", "Arca", "fund", "vaneck vectors fallen angel"),
    "0000943374-19-000518": ("12-20", "Nasdaq", "common", "common stock"),
    "0000950123-19-011853": ("12-13", "Nasdaq", "common", "common shares"),
    "0000950157-19-001388": ("12-06", "NYSE", "debt", "senior notes due 2022"),
    "0001037016-19-000048": ("12-30", "Nasdaq", "common", "common stock"),
    "0001104659-19-058595": ("11-01", "Nasdaq", "common", "common stock"),
    "0001104659-19-065057": ("11-18", "Nasdaq", "right", "preferred stock purchase rights"),
    "0001104659-19-072836": ("12-16", "Nasdaq", "multiple", "common voting shares"),
    "0001104659-19-076607": ("12-30", "Arca", "fund", "ark etf trust"),
    "0001104659-19-076796": ("12-30", "NYSE", "units", "common units representing"),
    "0001140361-19-021751": ("12-02", "Nasdaq", "right", "contingent value rights"),
    "0001171520-19-000347": ("12-06", "American", "common", "common stock"),
    "0001171843-19-008026": ("12-09", "Nasdaq", "depositary", "american depositary shares"),
    "0001193125-19-261591": ("10-03", "Nasdaq", "fund", "us quality large cap index fund"),
    "0001193125-19-274744": ("10-25", "Nasdaq", "common", "common stock"),
    "0001193125-19-288425": ("11-08", "NYSE", "debt", "2.125% notes due 2021"),
    "0001193125-19-306213": ("12-04", "NYSE", "multiple", "class b common stock"),
    "0001193125-19-307363": ("12-05", "NYSE", "warrant", "warrants, each whole"),
    "0001193125-19-307366": ("12-05", "NYSE", "common", "common stock"),
    "0001193125-19-320985": ("12-20", "NYSE", "common", "common stock"),
    "0001193125-19-325357": ("12-30", "Arca", "fund", "invesco bulletshares 2020"),
    "0001193125-19-326206": ("12-31", "NYSE", "preferred", "series a floating rate"),
    "0001193125-19-326209": ("12-31", "NYSE", "preferred", "series g fixed/floating"),
    "0001193125-19-326211": ("12-31", "NYSE", "preferred", "series h fixed-rate"),
    "0001193125-19-326213": ("12-31", "NYSE", "debt", "subordinated notes due"),
    "0001213900-19-025122": ("12-02", "American", "common", "class b common stock"),
    "0001272830-19-000255": ("12-30", "NYSE", "common", "common stock"),
    "0001381197-19-000072": ("10-04", "IEX", "common", "class a common stock"),
    "0001437749-19-025054": ("12-31", "NYSE", "debt", "senior notes due 2027"),
    "0001437749-19-025055": ("12-31", "NYSE", "debt", "senior notes due 2029"),
    "0001474903-19-000066": ("11-21", "American", "common", "common stock"),
    "0001486159-19-000047": ("12-23", "NYSE", "common", "common stock"),
    "0001580642-19-005685": ("12-26", "BZX", "fund", "intermediate credit etf"),
    "0001647513-19-000067": ("12-27", "NYSE", "units", "common units representing"),
    "0001652133-19-000057": ("12-23", "NYSE", "units", "common units representing"),
    "0001654954-19-013411": ("11-27", "Arca", "fund", "procure space etf"),
}

VENUES = {
    "IEX": ("investors exchange",),
    "NYSE": ("new york stock exchange", "nyse llc"),
    "Nasdaq": ("nasdaq",),
    "Arca": ("nyse arca",),
    "American": ("nyse american",),
    "BZX": ("bzx exchange",),
}


def validate(acc, body):
    day, venue, kind, fragment = READINGS[acc]
    dt = date.fromisoformat("2019-" + day)
    text = " ".join(body.casefold().replace("\u200b", "").split())
    require(
        fragment in text and any(k in text for k in VENUES[venue]), "issuer title check: " + acc
    )
    month = {10: "october", 11: "november", 12: "december"}[dt.month]
    dates = (rf"{month}\s+0?{dt.day}\s*,?\s+2019", rf"{dt.month}[-/]0?{dt.day}[-/]2019")
    require(any(re.search(p, text) for p in dates), "issuer signature check: " + acc)
    checked = bool(
        re.search(r"(?:[☒⌧✓☑]|\[?\s*x\s*\]?)\s*pursuant to 17 cfr 240\.12d2-2\(c\)", text)
    )
    return {
        "signed": str(dt),
        "venue": venue,
        "kind": kind,
        "provision": "c" if checked else "unknown_mark",
    }


def read(acc, path):
    doc = html.fromstring(path.read_bytes(), parser=html.HTMLParser(no_network=True))
    return validate(acc, " ".join(doc.itertext()))
