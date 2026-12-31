"""Select dated, identifiable fund disclosures from the two fixed RR archives."""

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal as D
from html import unescape
from zipfile import ZipFile

from .sources import MB, ROOT, require

PLAN = ROOT / "spec/fund_horizons.json"
SCREENS = ROOT / "spec/fund_horizons_selection.json"
RESULTS = ROOT / "evidence/fund_horizons.json"
URL = "https://www.sec.gov/files/dera/data/mutual-fund-prospectus-risk/return-summary-data-sets/"
ARCHIVES = ("2011", "2021")
MEASURE = re.compile(json.loads(SCREENS.read_bytes())["measure_regex"])
DEFAULTS = {f"AverageAnnualReturnYear{x:02}": x for x in (1, 5, 10)}
VERSIONS = {"rr/2010", "rr/2018", "rr/2021"}
HEADING = {"PerformanceTableHeading", "AverageAnnualReturnCaption"}
END = re.compile(
    r"(?<!\d)(?:dec(?:ember)?\.?[\s,./-]+31(?:st)?[\s,./-]+|12[/.-]31[/.-])((?:19|20)?\d\d)(?!\d)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Submission:
    acc: str
    cik: int
    accepted: datetime
    filed: str
    form: str
    instance: str


@dataclass(frozen=True)
class Fact:
    value: D
    precision: int
    end_label: str
    quarters: int


@dataclass(frozen=True)
class Record:
    sub: Submission
    series: str
    doc: str
    cl: str
    items: dict
    peers: dict
    comparator: dict
    bars: dict


def table(z, name, fields, *, filter_tag=None):
    """Read compressed TSV without writing, interpreting or executing filing text."""
    filename = name + ".tsv"
    limit = {"num": 300, "txt": 730, "scn": 12, "sub": 3, "tag": 30}[name] * MB
    require(
        z.namelist().count(filename) == 1 and z.getinfo(filename).file_size < limit,
        "ambiguous or oversized table",
    )
    with z.open(filename) as src:
        header = src.readline().decode("utf-8-sig").rstrip("\r\n").split("\t")
        require(len(header) == len(set(header)), "ambiguous labels")
        columns = [header.index(c) for c in fields.split()]
        key = header.index("tag") if filter_tag is not None else None
        keep = {k.encode("ascii") for k in filter_tag} if filter_tag is not None else None
        for line in src:
            row = line.rstrip(b"\r\n").split(b"\t")
            require(len(row) == len(header), "TSV shape changed")
            if keep is None or row[key] in keep:
                yield tuple(row[j].decode("utf-8") for j in columns)


def rejected(archive, form, nciks, acc, filed, ts, prospectus):
    if form not in ("485BPOS", "497"):
        return "form"
    if nciks != "1":
        return "multiple_registrants"
    if not filed.startswith(archive) or str(ts.year) != archive:
        return "filing_or_acceptance_year"
    if not prospectus.startswith(archive):
        return "prospectus_year"
    for d in (filed, prospectus):
        require(datetime.strptime(d, "%Y%m%d").strftime("%Y%m%d") == d, "malformed filing date")
    require(re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", acc), "invalid accession")
    return "eligible"


def documents(z, archive):
    reasons = Counter()
    approved = {}
    seen = set()
    fields = "adsh cik nciks pdate form filed accepted instance"
    for a, c, n, p, form, f, t, instance in table(z, "sub", fields):
        require(a not in seen, "repeated filing")
        seen.add(a)
        ts = datetime.fromisoformat(t)
        reason = rejected(archive, form, n, a, f, ts, p)
        reasons[reason] += 1
        if reason == "eligible":
            approved[a] = Submission(a, int(c), ts, f, form, instance)
    labels = Counter(table(z, "scn", "adsh seriesid classid"))
    require(all(a in seen for a, _, _ in labels), "class without filing")
    return dict(reasons), approved, labels


def index_label(label):
    return MEASURE.fullmatch(re.sub(r"[^a-z0-9]", "", label.lower())) is not None


def years_in_heading(value):
    text = unescape(re.sub("<[^>]+>", " ", value)).replace("\xa0", " ")
    return {(y if len(y) == 4 else "20" + y) for y in END.findall(text)}


def named_years(z):
    years = defaultdict(set)
    for a, s, doc, text in table(z, "txt", "adsh series document value", filter_tag=HEADING):
        hits = years_in_heading(text)
        if hits:
            years[a, s, doc].update(hits)
    return years


def axes_ok(raw, n, s, cl, doc, m):
    fields = [token.split("=", 1) for token in raw.split(";") if token]
    if len(fields) != int(n) or any(len(x) != 2 for x in fields):
        return False
    expected = {"LegalEntity": s}
    if cl:
        expected["ProspectusShareClass"] = cl
    if doc:
        expected["DocumentInformationDocument"] = doc
    if m:
        expected["PerformanceMeasure"] = m
    return len(fields) == len(expected) and dict(fields) == expected


def numeric_facts(z, approved, labels, end):
    """Keep classes, qualifiers, documents, and calendar bar tags separate."""
    facts = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    benchmarks = defaultdict(lambda: defaultdict(list))
    bars = defaultdict(lambda: defaultdict(list))
    newest = {}
    reasons = Counter()
    raw = Counter()
    bar_tags = {f"AnnualReturn{y}": y for y in range(1990, 2100)}
    fields = "adsh tag version ddate qtrs uom series class measure document otherdims iprx value dimn dcml"
    for a, tag, version, d, q, u, s, cl, m, doc, dimensions, priority, v, n, prec in table(
        z, "num", fields, filter_tag=DEFAULTS.keys() | bar_tags.keys()
    ):
        if version not in VERSIONS:
            continue
        key = (a, s, doc)
        bar = tag in bar_tags
        if bar:
            newest[key] = max(newest.get(key, 0), bar_tags[tag])
        elif not m:
            raw[tag] += 1
            if d == end + "1231":
                raw[tag + "_label_dec31"] += 1
        compare = bool(m)
        if compare and (bar or not index_label(m)):
            continue
        count = not bar and not compare
        if a not in approved:
            why = "ineligible_filing"
        elif not re.fullmatch("S[0-9]{9}", s):
            why = "series"
        elif (not compare or cl) and (not re.fullmatch("C[0-9]{9}", cl) or labels[a, s, cl] != 1):
            why = "class_or_scn"
        elif not axes_ok(dimensions, n, s, cl, doc, m):
            why = "context_axes"
        elif priority != "0":
            why = "lower_priority_fact"
        elif u != "pure":
            why = "unit"
        elif not v or prec == "-32768":
            why = "missing"
        else:
            amount = D(v)
            require(amount.is_finite(), "non-finite disclosure")
            obs = Fact(amount, int(prec), d, int(q))
            why = "candidate_row"
            if bar:
                bars[key, cl][bar_tags[tag]].append(obs)
            elif compare:
                benchmarks[key][DEFAULTS[tag]].append((cl, obs.value))
            else:
                facts[key][cl][DEFAULTS[tag]].append(obs)
        if count:
            reasons[why] += 1
    require(sum(reasons.values()) == sum(raw[k] for k in DEFAULTS), "unassigned default measures")
    return (dict(raw), dict(reasons)), facts, benchmarks, bars, newest


def choose(end, approved, years, facts, benchmarks, bars, newest, *, class_trace=None):
    """Keep the original sampling rule even when tracing eligible class alternatives."""
    reasons = Counter()
    duplicate = Counter()
    candidates = defaultdict(list)
    ready = 0
    for key, classes in facts.items():
        a, s, doc = key
        if years.get(key) != {end}:
            reasons["unconfirmed_heading"] += 1
            continue
        if newest.get(key) != int(end):
            reasons["unconfirmed_bar_end"] += 1
            continue
        eligible = {}
        for cl, figures in classes.items():
            for h, v in figures.items():
                if len(v) > 1:
                    duplicate[str(h)] += 1
            if len(figures.get(1, [])) == 1:
                eligible[cl] = {h: v[0] for h, v in figures.items() if len(v) == 1}
        if not eligible:
            reasons["no_unique_year_one"] += 1
            continue
        ready += len(eligible)
        reasons["eligible_doc"] += 1
        if class_trace is not None:
            class_trace.extend((approved[a], s, doc, c, obs) for c, obs in eligible.items())
        cl = min(eligible)
        peers = {h: [v[h].value for v in eligible.values() if h in v] for h in (1, 5, 10)}
        market = {}
        for h, rows in benchmarks.get(key, {}).items():
            values = {v for c, v in rows if not c or c == cl}
            if len(values) == 1:
                market[h] = values.pop()
        yearly = {year: v[0] for year, v in bars.get((key, cl), {}).items() if len(v) == 1}
        candidates[s].append(Record(approved[a], s, doc, cl, eligible[cl], peers, market, yearly))
    require(len(facts) == sum(reasons.values()), "unaccounted documents")
    records = []
    for s, options in candidates.items():
        if len({r.sub.cik for r in options}) != 1:
            continue
        records.append(min(options, key=lambda r: (r.sub.accepted, r.sub.acc, r.doc)))
    require(records and len({r.series for r in records}) == len(records), "series selection failed")
    return {
        "document_partition": dict(reasons),
        "eligible_document_class_pairs": ready,
        "multiple_values_in_dated_class_horizon": dict(duplicate),
        "ambiguous_issuer_series": len(candidates) - len(records),
        "selected_series": len(records),
        "selected_document_classes": sum(len(r.peers[1]) for r in records),
        "registrants": len({r.sub.cik for r in records}),
    }, records


def sample(path, archive, *, class_trace=None):
    require(archive in ARCHIVES, "out of scope")
    end = str(int(archive) - 1)
    with ZipFile(path) as z:
        defs = table(z, "tag", "tag version doc", filter_tag=DEFAULTS)
        standard = {(t, v) for t, v, d in defs if d == "Return Before Taxes." and v in VERSIONS}
        require({t for t, v in standard} == set(DEFAULTS), "check tagged return definitions")
        filings, approved, labels = documents(z, archive)
        years = named_years(z)
        (raw, counts), facts, benchmarks, bars, newest = numeric_facts(z, approved, labels, end)
    docs, records = choose(
        end, approved, years, facts, benchmarks, bars, newest, class_trace=class_trace
    )
    return {
        "year_end": int(end),
        "filing_partition": filings,
        "default_measure_tags": raw,
        "default_measure_partition": counts,
        **docs,
    }, records
