"""Six public N-PORTs. Count rows at the reporting date, never trade on them."""

from datetime import date
from decimal import Decimal
from statistics import median
from xml.etree import ElementTree

from .costs import BALANCES
from .filings import accepted
from .markets import bars
from .sources import NPORT, NPORT_PERIODS, require

# Issuer's closing announcement, not inferred from the last row of any price file.
CELGENE_LAST = date(2019, 11, 20)
SLOTS = 30


def price(row):
    """Implied USD per share. This is a valuation, not an executable quote."""
    if row.findtext("{*}units") != "NS" or row.findtext("{*}curCd") != "USD":
        return None
    shares = Decimal(row.findtext("{*}balance"))
    value = Decimal(row.findtext("{*}valUSD"))
    if value <= 0 or shares <= 0:
        return None
    return value / shares


def lot_screen(prices):
    # A generous lower bound on indivisibility problems: no cash buffer or fees.
    require(prices and min(prices) > 0, "positive share values required")

    # Per-security diagnostic only. Unspent amount under a strict per-slot cap.
    def unused_pct(budget, px):
        n = budget // (SLOTS * px)
        return 100 * (1 - n * SLOTS * px / budget)

    return {
        "median_unused_slot_pct": {
            str(b): str(round(median(unused_pct(b, z) for z in prices), 4)) for b in BALANCES
        },
        "positive_usd_share_rows": len(prices),
        "slots": SLOTS,
        "over_one_equal_slot": {str(b): sum(px * SLOTS > b for px in prices) for b in BALANCES},
    }


def id_map(rows):
    by_id = {}
    for row in rows:
        node = row.find("{*}identifiers/{*}isin")
        if node is None or node.get("value") in {None, "", "N/A"}:
            continue
        key = node.get("value")
        require(len(key) == 12 and key not in by_id, "missing or ambiguous ISIN")
        by_id[key] = Decimal(row.findtext("{*}pctVal"))
    return by_id


def extract(path, cik, series, period):
    # repPdEnd denotes fiscal year end. This check needs the actual repPdDate.
    root = ElementTree.fromstring(path.read_bytes())
    require(root.findtext(".//{*}submissionType") == "NPORT-P", "wrong form")
    info = root.find(".//{*}genInfo")
    require(info is not None, "no fund header")
    require(
        int(info.findtext("{*}regCik")) == cik and info.findtext("{*}seriesId", "N/A") == series,
        "wrong fund or share series",
    )
    require(info.findtext("{*}repPdDate") == period, "wrong holdings date")
    all_rows = root.findall(".//{*}invstOrSec")
    equities = [
        x
        for x in all_rows
        if x.findtext("{*}assetCat") == "EC" and x.findtext("{*}payoffProfile") == "Long"
    ]
    require(equities, "no long common-equity rows")
    return equities


def summary(paths, label, cik, series, accession, period, apple_close):
    key = f"nport_{label}_{period}"
    ts = accepted(paths[key + "_index"], accession)
    lag = (ts.date() - date.fromisoformat(period)).days
    require(lag >= 0, "negative N-PORT reporting lag")
    rows = extract(paths[key], cik, series, period)
    weights = id_map(rows)
    valuations = {
        node.get("value"): price(r)
        for r in rows
        if (node := r.find("{*}identifiers/{*}isin")) is not None
        and node.get("value") in weights
        and price(r) is not None
    }
    names = [i.findtext("{*}name").strip().upper().rstrip(".") for i in rows]
    require(names.count("APPLE INC") == 1, "check Apple issuer mapping")
    apple = price(rows[names.index("APPLE INC")])
    require(
        apple is not None and abs(apple - apple_close) < Decimal("0.005"),
        "AAPL filing value / quantity differs from sample close",
    )
    celgene = "CELGENE CORP" in names
    return (
        {
            "accession": accession,
            "accepted_et": ts.isoformat(),
            "acceptance_lag_days": lag,
            "common_long_rows": len(rows),
            "unique_isin": len(weights),
            "zero_cusip_rows": sum(x.findtext("{*}cusip") == "000000000" for x in rows),
            "no_ticker_element": sum(x.find("{*}identifiers/{*}ticker") is None for x in rows),
            "apple_close_agrees_to_cent": True,
            "contains_celgene": celgene,
            "acceptance_minus_celgene_final_session_days": (ts.date() - CELGENE_LAST).days
            if celgene
            else None,
            "whole_share_screen": lot_screen([v for x in rows if (v := price(x)) is not None]),
        },
        weights,
        valuations,
    )


def audit(paths):
    apple = bars(paths["bars_aapl"], 2019)
    results, weights, valuations = {}, {}, {}
    for label, (cik, series, q3, q4) in NPORT.items():
        results[label] = {}
        for period, accession in zip(NPORT_PERIODS, (q3, q4), strict=True):
            info, by_id, px = summary(
                paths, label, cik, series, accession, period, apple[date.fromisoformat(period)]
            )
            results[label][period] = info
            weights[label, period] = by_id
            valuations[label, period] = px
    matched = {}
    for p in NPORT_PERIODS:
        left, right = weights["spy", p], weights["voo", p]
        require(
            len(left) == results["spy"][p]["common_long_rows"]
            and len(right) == results["voo"][p]["common_long_rows"],
            "incomplete ISIN match set",
        )
        extra = sorted(right.keys() - left.keys())
        a, b = valuations["spy", p], valuations["voo", p]
        common = a.keys() & b.keys()
        matched[p] = {
            "comparable_positive_usd_share_rows": len(common),
            "implied_price_differences_at_least_half_cent": sum(
                abs(a[k] - b[k]) >= Decimal("0.005") for k in common
            ),
            "common_isin": len(left.keys() & right.keys()),
            "spy_only_isin": len(left.keys() - right.keys()),
            "voo_only_isin": len(extra),
            "voo_only_aggregate_reported_weight_bp": str(
                round(sum((right[i] for i in extra), start=Decimal(0)) * 100, 4)
            ),
        }
    first, last = (weights["spy", p] for p in NPORT_PERIODS)
    return {
        "by_fund": results,
        "spy_vs_voo": matched,
        "spy_isin_between_quarters": {
            "first_only": len(first.keys() - last.keys()),
            "last_only": len(last.keys() - first.keys()),
        },
    }
