"""Which exact RR series and class pairs were present in each filing vintage?"""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from html import unescape
from zipfile import ZipFile

from . import horizon_inputs as hx
from .reading_inputs import checked
from .sources import MB, require


@dataclass
class Roster:
    series: dict = field(default_factory=lambda: defaultdict(set))
    pairs: dict = field(default_factory=lambda: defaultdict(set))
    rows: int = 0
    invalid_series: int = 0
    invalid_class_given_series: int = 0

    def add(self, cik, series, cl):
        self.rows += 1
        if not re.fullmatch("S[0-9]{9}", series):
            self.invalid_series += 1
            return
        self.series[series].add(cik)
        if not re.fullmatch("C[0-9]{9}", cl):
            self.invalid_class_given_series += 1
            return
        self.pairs[series, cl].add(cik)

    def describe(self):
        return {
            "rows": self.rows,
            "invalid_series": self.invalid_series,
            "invalid_class_given_series": self.invalid_class_given_series,
            "series": len(self.series),
            "pairs": len(self.pairs),
            "series_with_several_registrants": sum(len(c) > 1 for c in self.series.values()),
            "pairs_with_several_registrants": sum(len(c) > 1 for c in self.pairs.values()),
        }


def compare(start, end):
    common_series = start.series.keys() & end.series.keys()
    common_pairs = start.pairs.keys() & end.pairs.keys()
    kept = sum(bool(start.pairs[k] & end.pairs[k]) for k in common_pairs)
    lost = sum(s in end.series and (s, c) not in end.pairs for s, c in start.pairs)
    return {
        "start": start.describe(),
        "same_series": len(common_series),
        "same_series_with_common_cik": sum(
            bool(start.series[k] & end.series[k]) for k in common_series
        ),
        "same_pair": len(common_pairs),
        "same_pair_with_common_cik": kept,
        "pair_absent_series_present": lost,
        "pair_absent_series_absent": len(start.pairs) - len(common_pairs) - lost,
    }


@dataclass(frozen=True)
class Report:
    cik: int
    series: str
    cl: str
    acc: str
    doc: str
    one: hx.Fact
    ten: hx.Fact | None
    labels: tuple[str, str, str]

    @property
    def key(self):
        return self.cik, self.series, self.cl


@dataclass(frozen=True)
class Archive:
    all_rows: Roster
    eligible: Roster
    classes: dict
    selection: dict


def first_by_class(trace, labels):
    out = {}
    for sub, s, doc, c, figures in sorted(
        trace, key=lambda row: (row[0].accepted, row[0].acc, row[2])
    ):
        k = (sub.cik, s, c)
        if k not in out:
            out[k] = Report(
                sub.cik, s, c, sub.acc, doc, figures[1], figures.get(10), labels[sub.acc, s, c]
            )
    return out


def normalize(s):
    return " ".join(unescape(s).casefold().split())


def archive(year, prior, fetch=False):
    require(year in hx.ARCHIVES, "unrequested annual file")
    meta = prior["sources"][year]
    require(meta["url"] == hx.URL + year + "_rr1.zip", "URL changed")
    path = checked(meta, 90 * MB, fetch)
    trace = []
    selections, records = hx.sample(path, year, class_trace=trace)
    original = prior["checks"]["archives_by_filing_year"][year]["selection"]
    require(
        selections == original and len(trace) == original["eligible_document_class_pairs"],
        "different class sample",
    )
    all_rows, approved_rows = Roster(), Roster()
    labels = {}
    with ZipFile(path) as z:
        _, approved, counts = hx.documents(z, year)
        issuer = {a: int(ci) for a, ci in hx.table(z, "sub", "adsh cik")}
        for a, s, c, sname, cname, ticker in hx.table(
            z, "scn", "adsh seriesid classid seriesname classname ticker"
        ):
            all_rows.add(issuer[a], s, c)
            if a in approved:
                approved_rows.add(issuer[a], s, c)
                if counts[a, s, c] == 1:
                    labels[a, s, c] = tuple(normalize(v) for v in (sname, cname, ticker))
    classes = first_by_class(trace, labels)
    selection = {}
    for r in records:
        x = classes[r.sub.cik, r.series, r.cl]
        require(
            (x.acc, x.doc, x.one, x.ten) == (r.sub.acc, r.doc, r.items[1], r.items.get(10)),
            "selection differs",
        )
        selection[r.series] = x
    require(len(selection) == len(records), "series repeated")
    return Archive(all_rows, approved_rows, classes, selection)
