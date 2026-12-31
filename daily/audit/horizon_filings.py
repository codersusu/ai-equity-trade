"""Trace selected archive rows to filing directories and the corresponding prospectus."""

import re
from datetime import date
from urllib.parse import urljoin

from lxml import html

from .filings import accepted, read_member
from .reading_inputs import checked
from .sources import MB, filing_index, require

# These submissions contain separate interactive-data exhibits. Pair with the same
# registrant, EDGAR series and class in the contemporaneous prospectus. The links
# are case-specific provenance, not a way to date an investable signal.
LINKS = {
    "0000894189-11-000653": ("2011Q1", "0000894189-11-000310"),
    "0000894189-11-001063": ("2011Q1", "0000894189-11-000735"),
    "0000910472-11-001272": ("2011Q2", "0000910472-11-001056"),
    "0000930413-11-003911": ("2011Q2", "0000930413-11-002727"),
    "0000930413-11-004079": ("2011Q2", "0000930413-11-002752"),
    "0001193125-11-069816": ("2011Q1", "0001104659-11-008880"),
    "0001193125-11-254023": ("2011Q3", "0001193125-11-234182"),
    "0001193125-11-313897": ("2011Q4", "0001193125-11-286064"),
    "0001193125-11-345568": ("2011Q4", "0001193125-11-323185"),
    "0001464413-11-000051": ("2011Q1", "0001464413-11-000035"),
    "0001829126-21-000516": ("2021Q1", "0001829126-21-000103"),
}


def master_url(q):
    require(q in {v[0] for v in LINKS.values()}, "unrequested quarter")
    return "https://www.sec.gov/Archives/edgar/full-index/" + q[:4] + "/QTR" + q[-1] + "/master.zip"


def primary_link(idx, tree):
    candidates = []
    for row in tree.xpath("//tr[td]"):
        cells = row.xpath("./td")
        if len(cells) >= 4 and cells[0].text_content().strip() == "1":
            candidates.extend(cells[2].xpath("./a/@href"))
    require(len(candidates) == 1, "ambiguous primary filing")
    url = urljoin(idx, candidates[0].removeprefix("/ix?doc="))
    parent, filename = url.rsplit("/", 1)
    require(
        parent == idx.rsplit("/", 1)[0] and re.fullmatch(r"[a-zA-Z0-9._-]+\.html?", filename),
        "invalid primary file",
    )
    return url


def xml_link(idx, tree, filename):
    require(re.fullmatch(r"[a-zA-Z0-9._-]+\.xml", filename), "invalid instance name")
    url = idx.rsplit("/", 1)[0] + "/" + filename
    require(
        sum(urljoin(idx, target) == url for target in tree.xpath("//a/@href")) == 1,
        "ambiguous or missing instance",
    )
    return url


def master(path, expected):
    found = {}
    for line in read_member(path, "master.idx", 95 * MB):
        if not line[:1].isdigit():
            continue
        cik, _, form, dt, f = line.strip().split("|")
        a = f.rsplit("/", 1)[1].removesuffix(".txt")
        if a not in expected:
            continue
        require(int(cik) == expected[a] and a not in found, "invalid prospectus registrant")
        require(form in {"485BPOS", "N-1A/A", "497"}, "unrecognized prospectus form")
        found[a] = (form, date.fromisoformat(dt))
    require(found.keys() == expected.keys(), "prospectus missing from index")
    return found


def case_inputs(cases, get):
    """Validate identifiers and date links before retrieving any case source."""
    selected = {}
    for r, h in cases.values():
        selected.setdefault(r.sub.acc, []).append(r)
    require(LINKS.keys() <= selected.keys(), "associated case missing")
    refs = {}
    for q in sorted({v[0] for v in LINKS.values()}):
        orig = {b: selected[a][0].sub.cik for a, (qr, b) in LINKS.items() if q == qr}
        refs.update(master(get(q, master_url(q), 10 * MB), orig))

    paths = {}
    rows = {}
    for a, items in sorted(selected.items()):
        s = items[0].sub
        require(all(r.sub == s for r in items), "inconsistent filing")
        idx = filing_index(s.cik, a)
        p = get(a + "_idx", idx, 2 * MB)
        actual = accepted(p, a)
        seconds = int((s.accepted - actual.replace(tzinfo=None)).total_seconds())
        require(abs(seconds) <= 30, "check EDGAR index time against minute-level extract")
        page = html.fromstring(p.read_bytes())
        check_keys(page, items)
        xml = get(a + "_xml", xml_link(idx, page, s.instance), 48 * MB)
        filing = get(a + "_primary", primary_link(idx, page), 68 * MB)
        source = a
        record = {
            "cik": s.cik,
            "extract_form": s.form,
            "extract_filed": s.filed,
            "accepted_et_index": actual.isoformat(),
            "extract_minus_index_seconds": seconds,
        }
        if a in LINKS:
            _, source = LINKS[a]
            form, dt = refs[source]
            base = filing_index(s.cik, source)
            p = get(source + "_idx", base, 2 * MB)
            published = accepted(p, source)
            require(published < actual and dt <= actual.date(), "incorrect chronology")
            page = html.fromstring(p.read_bytes())
            check_keys(page, items)
            filing = get(source + "_orig", primary_link(base, page), 30 * MB)
            record.update(
                {
                    "corresponding_form": form,
                    "corresponding_filed": str(dt),
                    "corresponding_accepted_et": published.isoformat(),
                }
            )
        record["prospectus"] = source
        paths[a] = (xml, filing)
        rows[a] = record
    return rows, paths


def check_keys(page, items):
    s = page.text_content()
    require(
        all(r.series in s and r.cl in s for r in items), "series or class absent from source index"
    )


def getter(sources, fetch):
    """Enforce allowed URLs, including on an offline replay."""
    used = set()

    def get(key, url, limit):
        require(
            key not in used and key in sources and sources[key]["url"] == url, "unexpected source"
        )
        used.add(key)
        return checked(sources[key], limit, fetch)

    return get, used
