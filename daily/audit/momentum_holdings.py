"""Point-in-time filing checks for selected US momentum funds.

Only cross-sectional disclosures. No fund returns, historical screens or trading signals.
"""

import re
from bisect import bisect_right
from datetime import date
from decimal import Decimal as D
from xml.etree import ElementTree as ET

from . import filings, history, markets, valuation
from .fund_units import content
from .sources import MOMENTUM_ETFS, MOMENTUM_REPORTS, require

PAIRS = (
    ("2020-04-30", "2020-04-30"),
    ("2020-07-31", "2020-07-31"),
    ("2020-10-30", "2020-10-31"),
    ("2021-01-29", "2021-01-31"),
)


def normalize(values):
    require(values and min(values.values()) > 0, "positive market values only")
    total = sum(values.values())
    return {k: x / total for k, x in values.items()}


def concentration(values):
    weights = sorted(normalize(values).values(), reverse=True)
    return {
        "effective_number_of_securities": str(round(1 / sum(x * x for x in weights), 4)),
        "top_pct_of_equity_values": {
            str(k): str(round(100 * sum(weights[:k]), 4)) for k in (1, 5, 10, 30)
        },
    }


def overlap(left, right):
    a, b = normalize(left), normalize(right)
    common = sorted(a.keys() & b.keys())
    # Compare per-class weights. Do not equate distinct securities of the same issuer.
    return {
        "shared_isins": len(common),
        "common_weight_pct": str(round(100 * sum((min(a[k], b[k]) for k in common), D(0)), 4)),
    }


def reconcile_pairs(left, right):
    """Both dicts map ISIN to (units, USD value, reported percentage of NAV)."""
    common = left.keys() & right.keys()
    require(
        common and all(left[k][1] * right[k][0] == right[k][1] * left[k][0] for k in common),
        "investigate mismatched dates, marks or units",
    )
    a, b = ({k: v[1] for k, v in x.items()} for x in [left, right])
    return {**overlap(a, b), "identical_implied_unit_prices": len(common)}


def rows_from(root, symbol):
    equity = {}
    bad_cusip = 0
    for row in root.findall(".//{*}invstOrSec"):
        if row.findtext("{*}assetCat") != "EC" or row.findtext("{*}payoffProfile") != "Long":
            continue
        require(
            row.findtext("{*}units") == "NS"
            and row.findtext("{*}curCd") == "USD"
            and row.findtext("{*}isRestrictedSec") == "N"
            and row.findtext("{*}fairValLevel") == "1",
            "review unit, currency or valuation basis",
        )
        bad_cusip += int(not valuation.valid_key(row.findtext("{*}cusip")))
        tag = row.find("{*}identifiers/{*}isin")
        if symbol == "qmom":
            other = row.find("{*}identifiers/{*}other")
            require(
                tag is None and other is not None and other.get("otherDesc") == "SEDOL",
                "check alternate key",
            )
            key = other.get("value")
            require(key and len(key) == 7, "unexpected SEDOL")
        else:
            require(tag is not None, "missing ISIN")
            key = tag.get("value")
            require(key and len(key) == 12, "unexpected ISIN")
        qty, amount, pct = [
            D(row.findtext("{*}" + field)) for field in ("balance", "valUSD", "pctVal")
        ]
        require(
            key not in equity and qty > 0 and qty == int(qty) and amount > 0 and pct > 0,
            "invalid position",
        )
        equity[key] = (int(qty), amount, pct)
    require(equity, "empty EC/Long sleeve")
    return equity, bad_cusip


def checks(equity, net):
    values = {k: v[1] for k, v in equity.items()}
    require(net > 0, "missing fund net assets")
    diffs = [abs(row[1] * 100 / net - row[2]) for row in equity.values()]
    return {
        "equity_rows": len(values),
        "reported_pct_sum": str(round(sum(v[2] for v in equity.values()), 6)),
        "pct_of_net_by_value": str(round(sum(values.values()) * 100 / net, 6)),
        "max_percentage_point_gap": str(round(max(diffs), 9)),
        "rows_over_half_a_hundredth_pp": sum(x > D("0.005") for x in diffs),
        **concentration(values),
    }


def read(paths, key, acc):
    ticker, ds = key.split("_")
    amended = ds.endswith("A")
    period = date.fromisoformat(ds.removesuffix("A"))
    cik, series, cl = MOMENTUM_ETFS[ticker]
    f = paths["momentum_" + key]
    idx = paths["momentum_" + key + "_index"]
    ts = filings.accepted(idx, acc)
    index = content(idx)
    require(
        period < ts.date() and all(x in index for x in (series, cl, ticker.upper())),
        "wrong N-PORT index",
    )
    root = ET.fromstring(f.read_bytes())
    require(
        root.findtext(".//{*}submissionType") == ("NPORT-P/A" if amended else "NPORT-P")
        and int(root.findtext(".//{*}genInfo/{*}regCik")) == cik
        and root.findtext(".//{*}genInfo/{*}seriesId") == series
        and root.findtext(".//{*}seriesClassInfo/{*}seriesId") == series
        and root.findtext(".//{*}seriesClassInfo/{*}classId") == cl
        and root.findtext(".//{*}repPdDate") == str(period),
        "wrong N-PORT reporting entity, period or amendment status",
    )
    if amended:
        require(
            root.findtext(".//{*}accessionNumber") == MOMENTUM_REPORTS[key[:-1]],
            "amended wrong accession",
        )
    total, liab, net = [
        D(root.findtext(".//{*}fundInfo/{*}" + field))
        for field in ("totAssets", "totLiabs", "netAssets")
    ]
    require(total - liab == net > 0, "fund balance sheet")
    equity, missing = rows_from(root, ticker)
    summary = {
        "accepted_et": ts.isoformat(),
        "lag_calendar_days": (ts.date() - period).days,
        "rows_without_usable_cusip": missing,
        "local_key": "SEDOL" if ticker == "qmom" else "ISIN",
        **checks(equity, net),
    }
    return summary, (equity, net, root, ts)


def unit_check(a, b):
    """Test a disclosed decimal-to-percent correction without using returns as a result."""
    require(
        len(a) == len(b) == 3 and all(x != 0 and 100 * x == y for x, y in zip(a, b, strict=True)),
        "different amendment mechanism",
    )
    return len(a)


def amendment(old, new):
    a, net, orig, t = old
    b, new_net, corr, s = new
    require(s > t and a == b and net == new_net, "holdings change or amendment order")
    note = corr.find(".//{*}explntrNote")
    require(
        note.get("noteItem") == "B.5.a"
        and "decimal rather than as a percentage" in note.get("note", ""),
        "review corrective note",
    )

    def fields(doc):
        entries = doc.findall(".//{*}monthlyTotReturn")
        require(len(entries) == 1, "class ambiguity")
        return [D(entries[0].get(f"rtn{i}")) for i in [1, 2, 3]]

    return {
        "days_after_original": (s.date() - t.date()).days,
        "equity_rows_unchanged": len(a),
        "fields_rescaled_by_100": unit_check(fields(orig), fields(corr)),
    }


def compare_printed(printed, positions):
    # Unique quantities only. This is a reconciliation, not an identifier mapping service.
    clean = {n: v for n, v in printed}
    require(
        len(printed) == len(clean) == len(positions) and clean.keys() == {n for n, _ in positions},
        "ambiguous or missing quantity",
    )
    err = [abs(clean[q] - v) for q, v in positions]
    return {
        "quantity_pairs": len(err),
        "absolute_value_gap_over_half_dollar": sum(x > D("0.5") for x in err),
        "largest_gap_usd": str(round(max(err), 2)),
    }


def annual(path, equity, net):
    """Check the 2020 US fund separately from international funds in the same N-CSR."""
    rows = [[x for x in r if x] for r in markets.table(path)]
    heading = ["Alpha Architect U.S. Quantitative Momentum ETF"]
    starts = [
        i
        for i, r in enumerate(rows)
        if r == heading
        and rows[i + 1 : i + 4]
        == [["Schedule of Investments"], ["September 30, 2020"], ["Shares", "Value"]]
    ]
    require(len(starts) == 2, "initial and continuation headers for QMOM 2020")
    start = starts[0] + 4
    require(rows[start] == ["COMMON STOCKS - 99.6%"], "reported equity percentage")
    end = next(
        i
        for i in range(start, len(rows))
        if rows[i] and rows[i][0].startswith("TOTAL COMMON STOCKS")
    )
    require(start < starts[1] < end, "continuation page should precede subtotal")

    def usd(x):
        return int(x.replace(",", ""))

    printed = [
        (usd(r[0]), usd(r[-1]))
        for r in rows[start + 1 : end]
        if len(r) >= 3 and re.fullmatch(r"[0-9,]+", r[0])
    ]
    summary = next(r for r in rows[end : end + 15] if r and r[0].startswith("TOTAL NET ASSETS"))
    positions = [(q, v) for q, v, _ in equity.values()]
    total = sum(v for _, v in positions)
    require(
        round(total) == usd(rows[end][-1])
        and round(net) == usd(summary[-1])
        and round(total * 100 / net, 1) == D("99.6"),
        "annual totals disagree",
    )
    return {
        **compare_printed(printed, positions),
        "rounded_net_assets_match": True,
        "rounded_equity_value_match": True,
        "equity_pct_matching_annual": str(round(100 * total / net, 1)),
    }


def audit(paths):
    sessions = history.session_dates(paths["cal_XNYS"])
    summaries, raw = {}, {}
    for key, acc in MOMENTUM_REPORTS.items():
        summaries[key], raw[key] = read(paths, key, acc)
    pairs = []
    for ad, md in PAIRS:
        last = [sessions[bisect_right(sessions, date.fromisoformat(day)) - 1] for day in [ad, md]]
        require(last[0] == last[1] and last[0].isoformat() == ad, "different last trading days")
        pairs.append(
            {
                "amom_date": ad,
                "mtum_date": md,
                **reconcile_pairs(raw["amom_" + ad][0], raw["mtum_" + md][0]),
            }
        )
    positions, net, _, _ = raw["qmom_2020-09-30"]
    return {
        "filings": summaries,
        "paired_original_disclosures": pairs,
        "amendments": {k: amendment(raw[k[:-1]], raw[k]) for k in raw if k.endswith("A")},
        "qmom_2020_annual": annual(paths["qmom_annual_2020"], positions, net),
    }
