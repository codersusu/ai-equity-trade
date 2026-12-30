"""One historical valuation cross-check. Keep identifiers and position data local."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from xml.etree import ElementTree as ET

from . import filings, holdings, markets
from .sources import NPORT, require

PERIOD = date(2019, 12, 31)
# A closed sample, declared using report identifiers and hand-reviewed instrument names.
MANAGERS = {
    "state_street": (93751, "0000093751-20-000012"),
    "blackrock": (1364742, "0001086364-20-000006"),
    "jpmorgan": (19617, "0000019617-20-000205"),
}
ANCHORS = {
    "aapl": {"APPLE INC"},
    "spy": {"SPDR S&P 500 ETF TRUST", "SPDR S&P 500 ETF TR"},
    "qqq": {"INVESCO QQQ TRUST SERIES 1", "INVESCO QQQ TR"},
}
# Pre-2023 entries, in thousands of USD. Do not apply to current filings.
UNIT = 1000


def valid_key(key):
    # Syntactic minimum for this sample, not a permanent-id check.
    return bool(key and len(key) == 9 and key.isascii() and key.isalnum() and key != "000000000")


def check_cover(root, cik):
    header = root.find("{*}headerData")
    summary = root.find("{*}formData/{*}summaryPage")
    require(header is not None and summary is not None, "missing 13F header or totals")
    require(
        header.findtext("{*}submissionType") == "13F-HR"
        and header.findtext("{*}filerInfo/{*}periodOfReport") == PERIOD.strftime("%m-%d-%Y")
        and int(header.findtext("{*}filerInfo/{*}filer/{*}credentials/{*}cik")) == cik
        and summary.findtext("{*}isConfidentialOmitted") == "false",
        "wrong manager, period, or form scope",
    )
    return int(summary.findtext("{*}tableEntryTotal")), int(summary.findtext("{*}tableValueTotal"))


def position(row):
    """Return share counts and value. Options may use the underlying security key."""
    value = int(row.findtext("{*}value"))
    qty = int(row.findtext("{*}shrsOrPrnAmt/{*}sshPrnamt"))
    units = row.findtext("{*}shrsOrPrnAmt/{*}sshPrnamtType")
    option = row.findtext("{*}putCall")
    require(option in (None, "Put", "Call") and units in ("SH", "PRN"), "unknown 13F entry")
    require(value >= 0 and qty >= 0, "negative 13F value")
    if option is not None or units != "SH":
        return value, None
    votes = row.find("{*}votingAuthority")
    require(votes is not None and sum(int(i.text) for i in votes) == qty, "check voting totals")
    if qty == 0:
        require(value == 0, "value without quantity")
        return value, None
    key = row.findtext("{*}cusip")
    require(valid_key(key), "check share-class key")
    # Keep zero dollar amounts for positive share counts: can round down to zero.
    return value, (key, qty, value * UNIT)


def read_table(path, totals):
    groups = defaultdict(list)
    found = {}
    n = amount = 0
    for _, row in ET.iterparse(path, events=("end",)):
        if row.tag.rsplit("}", 1)[-1] != "infoTable":
            continue
        n += 1
        value, item = position(row)
        amount += value
        if item is not None:
            key, qty, dollars = item
            groups[key].append((qty, dollars))
            name = row.findtext("{*}nameOfIssuer")
            for symbol, names in ANCHORS.items():
                if name in names:
                    require(found.setdefault(symbol, key) == key, "ambiguous hand-checked mapping")
        row.clear()
    require(n > 0 and (n, amount) == totals, "13F detail disagrees with cover")
    require(len(set(found.values())) == len(found), "overlapping anchors")
    return dict(groups), found


def prices(rows):
    counts = Counter(r.findtext("{*}cusip") for r in rows)
    out = {}
    for r in rows:
        key = r.findtext("{*}cusip")
        px = holdings.price(r)
        if valid_key(key) and counts[key] == 1 and px is not None:
            out[key] = px
    require(out, "no unique N-PORT share valuations")
    return out


def bounds(entries, reference):
    """A conservative aggregate interval using the sum of per-line rounding bounds."""
    shares = sum(x[0] for x in entries)
    value = sum(x[1] for x in entries)
    require(shares > 0 and reference > 0, "invalid valuation quantity or price")
    residual = Decimal(value) - reference * shares
    allowance = Decimal(UNIT // 2) * len(entries)
    per_share = max(abs(residual) - allowance, Decimal(0)) / shares
    return Decimal(value) / shares, allowance / shares, per_share


def compare(groups, reference):
    matched = sorted(groups.keys() & reference.keys())
    require(matched, "no overlapping holdings")
    details = [(reference[k], *bounds(groups[k], reference[k])) for k in matched]
    return {
        "nport_unique_valued_rows": len(reference),
        "matched": len(matched),
        "rounding_radius_above_one_cent": sum(
            width > Decimal("0.01") for _, _, width, _ in details
        ),
        "difference_beyond_rounding_over_one_cent": sum(d > Decimal("0.01") for *_, d in details),
        "of_those_13f_higher": sum(
            d > Decimal("0.01") and estimate > p for p, estimate, _, d in details
        ),
        "difference_beyond_rounding_over_one_pct": sum(d > p / 100 for p, _, _, d in details),
    }


def audit(paths):
    reference = {}
    for label, (cik, series, _, _) in NPORT.items():
        key = f"nport_{label}_{PERIOD}"
        rows = holdings.extract(paths[key], cik, series, str(PERIOD))
        reference[label] = prices(rows)
    closes = {s: markets.bars(paths["bars_" + s], PERIOD.year)[PERIOD] for s in ANCHORS}
    master = {}
    result = {}
    for label, (cik, acc) in MANAGERS.items():
        base = "form13_" + label
        accepted_at = filings.accepted(paths[base + "_index"], acc)
        require(accepted_at.date() > PERIOD, "13F availability")
        totals = check_cover(ET.parse(paths[base + "_cover"]).getroot(), cik)
        groups, found = read_table(paths[base + "_table"], totals)
        anchors = {}
        for symbol, key in found.items():
            require(master.setdefault(symbol, key) == key, "cross-filer mapping inconsistent")
            reference_close = closes[symbol]
            estimate, _, diff = bounds(groups[key], reference_close)
            anchors[symbol] = {
                "share_rows": len(groups[key]),
                "implied_price_usd": str(round(estimate, 6)),
                "aggregate_within_rounding_of_sample_close": diff == 0,
                "lines_outside_rounding_of_sample_close": sum(
                    bounds([r], reference_close)[2] > 0 for r in groups[key]
                ),
            }
        result[label] = {
            "accepted_et": accepted_at.isoformat(),
            "all_rows_including_excluded": totals[0],
            "positive_qty_non_option_share_rows": sum(map(len, groups.values())),
            "distinct_keys_after_filter": len(groups),
            "anchors": anchors,
            "versus_nport": {k: compare(groups, ref) for k, ref in reference.items()},
        }
    require(master.keys() == ANCHORS.keys(), "missing sample instruments")
    return {
        "period": str(PERIOD),
        "sample_close_usd": {k: str(v) for k, v in closes.items()},
        "filers": result,
    }
