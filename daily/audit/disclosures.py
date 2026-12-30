"""A bounded vintage and timing probe for one issuer, period and USD concept.

This is not a general XBRL parser. Historical acceptance timestamps prove the
content of a filing at receipt by EDGAR, not when an investor received it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from lxml import etree, html

from .filings import accepted, ms_versions
from .sources import require

INSTANCE = "{http://www.xbrl.org/2003/instance}"
DIM = "{http://xbrl.org/2006/xbrldi}"
SCENARIO = ("us-gaap:StatementScenarioAxis", "us-gaap:ScenarioPlanMember")
EQUITY = ("us-gaap:StatementEquityComponentsAxis", "us-gaap:RetainedEarningsMember")
OLD = ("srt:RestatementAxis", "srt:ScenarioPreviouslyReportedMember")
UPDATE = ("srt:RestatementAxis", "srt:RestatementAdjustmentMember")
ACCOUNTING = "us-gaap:AdjustmentsForNewAccountingPronouncementsAxis"
REVENUE = (ACCOUNTING, "us-gaap:AccountingStandardsUpdate201409Member")
LEASE = (ACCOUNTING, "us-gaap:AccountingStandardsUpdate201602Member")
MILLION = 1_000_000


def instant(ts: datetime) -> datetime:
    require(ts is not None and ts.utcoffset() is not None, "missing or naive clock")
    return ts.astimezone(UTC)


@dataclass(frozen=True)
class Observation:
    """One fact for a fixed semantic key, including accounting basis and scope."""

    key: str
    accession: str
    value_usd: int
    accepted: datetime
    public: datetime | None = None
    received: datetime | None = None
    ready: datetime | None = None

    def available(self) -> datetime | None:
        clocks = (self.accepted, self.public, self.received, self.ready)
        if any(c is None for c in clocks):
            return None
        return max(instant(c) for c in clocks)


def as_of(observations, key: str, cutoff: datetime) -> Observation | None:
    """Require evidence for all four clocks, then use latest source version.

    A late delivery of an earlier filing must not undo a subsequent revision.
    Conflicting versions at the same effective time require manual resolution.
    """
    when = instant(cutoff)
    eligible = {}
    for row in observations:
        if row.key != key or instant(row.accepted) > when:
            continue
        ready = row.available()
        if ready is None or ready > when:
            continue
        stamp = instant(row.accepted)
        require(stamp not in eligible, "ambiguous version")
        eligible[stamp] = row
    return eligible[max(eligible)] if eligible else None


def indexed(root, tag):
    nodes = root.findall(INSTANCE + tag)
    result = {n.attrib["id"]: n for n in nodes}
    require(len(nodes) == len(result), f"duplicate {tag} in XBRL")
    return result


def annual_facts(path: Path, year: int):
    """Match exact issuer, period, accounting taxonomy, concept, unit and dimensions."""
    parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
    root = etree.parse(str(path), parser).getroot()
    require(root.tag == INSTANCE + "xbrl", "unexpected root")
    gaap = f"http://fasb.org/us-gaap/{year}-01-31"
    require(root.nsmap["us-gaap"] == gaap, "unexpected taxonomy")
    if year == 2018:
        require(root.nsmap["srt"] == "http://fasb.org/srt/2018-01-31", "wrong SRT")
    for tag, expected in {
        "EntityCentralIndexKey": "0000789019",
        "DocumentPeriodEndDate": f"{year}-06-30",
        "DocumentType": "10-K",
    }.items():
        require([node.text for node in root.findall("{*}" + tag)] == [expected], tag)
    contexts = indexed(root, "context")
    units = indexed(root, "unit")
    result = {}
    for item in root.findall("{" + gaap + "}NetIncomeLoss"):
        ctx = contexts[item.attrib["contextRef"]]
        period = ctx.find(INSTANCE + "period")
        dates = [period.findtext(INSTANCE + name) for name in ("startDate", "endDate")]
        if dates != ["2015-07-01", "2016-06-30"]:
            continue
        entity = ctx.find(INSTANCE + "entity")
        issuer = entity.find(INSTANCE + "identifier")
        require(
            issuer.text == "0000789019" and issuer.get("scheme") == "http://www.sec.gov/CIK",
            "wrong CIK",
        )
        unit = units[item.attrib["unitRef"]]
        measure = unit.find(INSTANCE + "measure")
        require(
            len(unit) == 1
            and measure is not None
            and measure.text == "iso4217:USD"
            and measure.nsmap["iso4217"] == "http://www.xbrl.org/2003/iso4217"
            and item.get("decimals") == "-6",
            "wrong unit or precision",
        )
        require(ctx.find(INSTANCE + "scenario") is None, "unexpected XBRL scenario")
        segment = entity.find(INSTANCE + "segment")
        members = [] if segment is None else list(segment)
        require(all(m.tag == DIM + "explicitMember" for m in members), "unknown dimension")
        for m in members:
            for name in (m.attrib["dimension"], m.text):
                prefix = name.split(":")[0]
                require(m.nsmap[prefix] == root.nsmap[prefix], "redefined namespace")
        dims = frozenset((m.attrib["dimension"], m.text) for m in members)
        require(len(dims) == len(members) and dims not in result, "duplicate dimension key")
        result[dims] = int(item.text)
    return result


def row_amounts(path, header, label, positions):
    """Constrained extraction from three hand-inspected HTML tables, in USD."""
    root = html.fromstring(path.read_bytes())
    matches = []
    for table in root.xpath("//table"):
        if not " ".join(table.text_content().split()).startswith(header):
            continue
        for tr in table.xpath(".//tr"):
            cells = [" ".join(cell.text_content().split()) for cell in tr.xpath("./td|./th")]
            cells = [x for x in cells if x]
            if cells and cells[0] == label:
                matches.append(
                    [int(cells[i].lstrip("$").replace(",", "")) * MILLION for i in positions]
                )
    require(len(matches) == 1, "expected exactly one matching statement row")
    return matches[0]


def reconcile(annual, html_2017, release, recast):
    """The same amount can have different accounting meanings, even in one filing."""
    a, b, c = annual
    base = frozenset()
    reserve = frozenset([EQUITY])
    plan = frozenset([SCENARIO])
    rev = frozenset([SCENARIO, REVENUE])
    lease = frozenset([SCENARIO, LEASE])
    prior = frozenset([OLD])
    increment = frozenset([UPDATE, REVENUE])
    require(set(a) == {base, reserve}, "FY2016 dimensions changed")
    require(set(b) == {base, reserve, plan, rev, lease}, "FY2017 dimensions changed")
    require(set(c) == {base, reserve, prior, increment}, "FY2018 dimensions changed")
    require(all(x[base] == x[reserve] for x in annual), "retained earnings mismatch")
    require(a[base] == b[base] == c[prior] == release, "prior number mismatch")
    require(b[base] + b[rev] + b[lease] == b[plan] == c[base], "restatement mismatch")
    require(b[rev] == c[increment] and b[lease] == 0, "transition impact mismatch")
    require(html_2017 == [b[base], b[rev], b[lease], b[plan]], "FY2017 note mismatch")
    require(recast == [c[base], c[prior], c[increment]], "8-K recast mismatch")
    return {
        "original_usd": a[base],
        "revenue_standard_change_usd": b[rev],
        "lease_standard_change_usd": b[lease],
        "fy2017_expected_adjusted_usd": b[plan],
        "fy2018_undimensioned_usd": c[base],
    }


def audit(files):
    annual = [annual_facts(files[f"ms_{yr}_xml"], yr) for yr in (2016, 2017, 2018)]
    versions = ms_versions(files)
    require(
        [x[frozenset()] for x in annual] == [v["net_income_usd"] for v in versions],
        "SEC company concept does not match the undimensioned XBRL facts",
    )
    (release,) = row_amounts(
        files["ms_2016_8k_ex99"],
        "Twelve Months Ended June 30, ($ in millions, except per share amounts) Revenue Operating Income Net Income",
        "2016 As Reported (GAAP)",
        [3],
    )
    note = row_amounts(
        files["ms_2017_10k_html"],
        "(In millions, except earnings per share) Year Ended June 30, 2016 As Reported New Revenue Standard Adjustment New Lease Standard Adjustment As Adjusted",
        "Net income",
        [1, 2, 3, 4],
    )
    recast = row_amounts(
        files["ms_2017_8k_ex99"],
        "Restated for NewStandards Previously Reported Change Year Ended June 30, 2017 2016 2017 2016 2017 2016",
        "Net income",
        [2, 4, 6],
    )
    checks = reconcile(annual, note, release, recast)
    start, plan, end = [datetime.fromisoformat(v["accepted_et"]) for v in versions]
    press = accepted(files["ms_2016_8k_index"], "0001193125-16-651176")
    new_basis = accepted(files["ms_2017_8k_index"], "0001193125-17-247395")
    require(press < start < plan < new_basis < end, "unexpected ordering")
    return {
        "fy2016_period_matches_by_filing": [len(a) for a in annual],
        "undimensioned_matches_by_filing": [1 for _ in annual],
        "accepted_et_earnings_8k": press.isoformat(),
        "accepted_et_restatement_8k": new_basis.isoformat(),
        "calendar_days_from_release_8k_to_original_10k": (start.date() - press.date()).days,
        "calendar_days_from_note_to_restatement_8k": (new_basis.date() - plan.date()).days,
        "calendar_days_from_restatement_8k_to_next_10k": (end.date() - new_basis.date()).days,
        "investor_receipt_times_known": False,
        **checks,
    }
