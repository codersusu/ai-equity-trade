"""Verify the frozen removal notice frame and restrict document retrieval to EDGAR."""

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from urllib.parse import urljoin

from lxml import html

from .filings import parse_master, read_member
from .identity import EXCHANGES
from .reading_inputs import checked
from .sources import CACHE, MB, REFERENCE, ROOT, digest, filing_index, require

PLAN = ROOT / "spec/removal.json"
RESULTS = ROOT / "evidence/removal.json"
INPUTS = ("cal_XNYS", "edgar_2019q4", "midas_2019q4")
TYPES = ("25-NSE", "25-NSE/A", "25", "25/A")
EXTRA = ("2019Q2", "2019Q3", "2020Q1")


@dataclass(frozen=True)
class Notice:
    acc: str
    form: str
    issuer: int
    venue: int | None
    filed: date


@dataclass(frozen=True)
class Filing:
    acc: str
    form: str
    issuer: int
    filed: date

    @property
    def index(self):
        return filing_index(self.issuer, self.acc)


def main_inputs(cache=CACHE):
    ref = json.loads(REFERENCE.read_bytes())["sources"]
    paths = {}
    hashes = {}
    for k in INPUTS:
        sha = ref[k]["sha256"]
        require(re.fullmatch(r"[a-f0-9]{64}", sha), "bad input hash")
        p = cache / "objects" / sha
        require(
            p.is_file() and p.stat().st_size == ref[k]["bytes"] and digest(p) == sha,
            "missing or changed primary input: " + k,
        )
        hashes[k] = sha
        paths[k] = p
    return paths, hashes


def frame(master):
    """Treat the exchange and issuer lines as joint metadata for one accession."""
    out = {}
    for form in TYPES:
        for a, pairs in master[form].items():
            require(a not in out, "form changed for a single accession")
            dates = {d for _, d in pairs}
            issuers = [i for i, d in pairs if i not in EXCHANGES]
            venues = [i for i, d in pairs if i in EXCHANGES]
            require(
                len(issuers) == len(dates) == 1 and len(venues) == int(form.startswith("25-NSE")),
                "unresolved issuer or venue",
            )
            d = dates.pop()
            require(date(2019, 10, 1) <= d <= date(2019, 12, 31), "outside quarter")
            out[a] = Notice(a, form, issuers[0], venues[0] if venues else None, d)
    return out


def read_index(path, forms):
    m, _ = parse_master(read_member(path, "master.idx", 95 * MB), forms)
    return m


def quarters(q):
    require(q in EXTRA, "unregistered quarter")
    return "https://www.sec.gov/Archives/edgar/full-index/" + q[:4] + "/QTR" + q[-1] + "/master.zip"


def primary(page, idx):
    """Only sequence 1 in the same filing directory. Do not follow viewer URLs."""
    doc = html.fromstring(page.read_bytes(), parser=html.HTMLParser(no_network=True))
    candidates = []
    for row in doc.xpath("//tr[td]"):
        cells = row.xpath("./td")
        if len(cells) >= 4 and cells[0].text_content().strip() == "1":
            candidates += cells[2].xpath("./a/@href")
    links = {urljoin(idx, x.removeprefix("/ix?doc=")) for x in candidates}
    base = idx.rsplit("/", 1)[0] + "/"
    valid = [
        u
        for u in links
        if u.startswith(base)
        and re.fullmatch(r"[a-zA-Z0-9._-]+\.(?:html?|xml|txt|pdf)", u[len(base) :], re.IGNORECASE)
    ]
    require(len(valid) == 1, "could not identify unique filing")
    return valid[0]


def xml(cik, a):
    return filing_index(cik, a).rsplit("/", 1)[0] + "/primary_doc.xml"


class Sources:
    def __init__(self, meta, fetch=False):
        self.meta = meta
        self.fetch = fetch
        self.used = {}

    def file(self, key, url, limit):
        require(key in self.meta and self.meta[key]["url"] == url, "unregistered address: " + key)
        if key not in self.used:
            self.used[key] = checked(self.meta[key], limit, self.fetch)
        return self.used[key]

    def notice(self, n):
        if n.venue is None:
            url = filing_index(n.issuer, n.acc)
            idx = self.file(n.acc + "_idx", url, 2 * MB)
            return self.file(n.acc + "_notice", primary(idx, url), 3 * MB)
        key = n.acc + "_xml"
        allowed = {xml(n.issuer, n.acc), xml(n.venue, n.acc)}
        require(self.meta[key]["url"] in allowed, "unregistered exchange directory")
        return self.file(key, self.meta[key]["url"], MB)


def reports(quarters):
    """Do not match a co-registrant by taking the first name on a filing."""
    found = defaultdict(list)
    for path in quarters:
        m = read_index(path, ("10-K", "10-Q", "8-K"))
        for form, rows in m.items():
            for a, items in rows.items():
                if len(items) != 1:
                    continue
                [(ci, d)] = items
                found[ci].append(Filing(a, form, ci, d))
    return found


def select(n, rows):
    periodic = [
        r for r in rows if r.issuer == n.issuer and r.form in {"10-K", "10-Q"} and r.filed < n.filed
    ]
    events = [
        r
        for r in rows
        if r.issuer == n.issuer and r.form == "8-K" and abs((r.filed - n.filed).days) <= 7
    ]
    before = min(periodic, key=lambda r: (-r.filed.toordinal(), r.acc), default=None)
    event = min(events, key=lambda r: (abs((r.filed - n.filed).days), r.filed, r.acc), default=None)
    return before, event
