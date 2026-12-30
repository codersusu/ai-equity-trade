"""Cross-check historical ticker coverage and SEC notices. Never infer delist returns."""

from __future__ import annotations

import csv
from collections import Counter, defaultdict
from datetime import date
from xml.etree import ElementTree

from lxml import html

from . import calendars, filings
from .sources import MB, require

HEADER = [
    "Date",
    "Security",
    "Ticker",
    "McapRank",
    "TurnRank",
    "VolatilityRank",
    "PriceRank",
    "LitVol('000)",
    "OrderVol('000)",
    "Hidden",
    "TradesForHidden",
    "HiddenVol('000)",
    "TradeVolForHidden('000)",
    "Cancels",
    "LitTrades",
    "OddLots",
    "TradesForOddLots",
    "OddLotVol('000)",
    "TradeVolForOddLots('000)",
]
KINDS = ("Stock", "ETF")
# Exchange registrants in this particular quarter, checked separately from issuer CIKs.
EXCHANGES = {876661: "NYSE", 1354457: "Nasdaq", 1143313: "NYSE American", 1143362: "NYSE Arca"}
NOTICES = {
    # archive name, accession, exchange, issuer
    "legacy_gci_25": ("0000876661-19-001159", 876661, 1635718),
    "celgene_25": ("0001354457-19-000613", 1354457, 816284),
    "american_25": ("0000876661-19-001026", 1143313, 1092896),
    "arca_25": ("0000876661-19-001171", 1143362, 1689873),
}


def coverage(rows, expected):
    """Report distinct keys and duplicate collisions. Do not repair a tradable panel."""
    require(next(rows, None) == HEADER, "unexpected security-quarter schema")
    require(expected and sorted(set(expected)) == expected, "expected calendar must be ordered")
    targets = set(expected)
    unique = {k: Counter() for k in KINDS}
    by_day = {k: Counter() for k in KINDS}
    start = {k: set() for k in KINDS}
    end = {k: set() for k in KINDS}
    zeros, extras = Counter(), Counter()
    seen, dupes = {}, set()
    traces = defaultdict(list)
    last = ""
    for r in rows:
        require(len(r) == len(HEADER), "incomplete security-quarter row")
        d, kind, ticker = r[:3]
        require(d in targets and d >= last, "unexpected or unordered MIDAS session")
        require(kind in KINDS and ticker.strip() == ticker and ticker, "bad security key")
        if d != last:
            seen.clear()
            last = d
        key = (kind, ticker)
        if key in seen:
            # No arbitrary first/last choice. Only count a key once if all trade fields
            # match, the second record differs solely in the presence of three ranks.
            previous = seen[key]
            changed = {i for i, v in enumerate(r) if v != previous[i]}
            require(
                (d, *key) not in dupes
                and changed == {3, 4, 6}
                and any(
                    all(not empty[i] and full[i] for i in changed)
                    for empty, full in ((r, previous), (previous, r))
                ),
                "unexplained MIDAS collision",
            )
            dupes.add((d, *key))
            extras[kind] += 1
            continue
        seen[key] = r
        unique[kind][ticker] += 1
        by_day[kind][d] += 1
        if d == expected[0]:
            start[kind].add(ticker)
        if d == expected[-1]:
            end[kind].add(ticker)
        if kind == "Stock" and ticker in {"GCI", "NEWM", "CELG"}:
            traces[ticker].append(d)
        # Different exchange coverage. Neither field represents a full trading day.
        a, b = float(r[10]), float(r[16])
        require(a.is_integer() and b.is_integer() and min(a, b) >= 0, "invalid trade counts")
        if a == b == 0:
            zeros[kind] += 1

    results = {}
    for kind in KINDS:
        a, b = start[kind], end[kind]
        counts = unique[kind]
        daily = by_day[kind]
        require(daily.keys() == targets, "missing security type or session")
        results[kind] = {
            "rows": sum(daily.values()) + extras[kind],
            "ticker_sessions": sum(daily.values()),
            "additional_rank_conflicts": extras[kind],
            "zero_in_both_trade_counts": zeros[kind],
            "daily_min": min(daily.values()),
            "daily_max": max(daily.values()),
            "distinct_tickers": len(counts),
            "present_first": len(a),
            "present_last": len(b),
            "present_at_both_ends": len(a & b),
            "first_but_not_last": len(a - b),
            "last_but_not_first": len(b - a),
            "neither_endpoint": len(counts.keys() - a - b),
            "present_all_sessions": sum(n == len(expected) for n in counts.values()),
        }
    return results, dupes, traces


def notices(master, exchanges):
    by_exchange = Counter()
    issuers, prefix_mismatches = set(), []
    roles = {}
    for accession, members in master["25-NSE"].items():
        ids = {cik for cik, _ in members}
        require(
            len(members) == len(ids) == 2 and len(ids & exchanges.keys()) == 1,
            "review ambiguous Form 25-NSE participants",
        )
        exchange = next(iter(ids & exchanges.keys()))
        issuer = next(iter(ids - exchanges.keys()))
        by_exchange[exchanges[exchange]] += 1
        issuers.add(issuer)
        if int(accession[:10]) != exchange:
            prefix_mismatches.append(accession)
        roles[accession] = (exchange, issuer)
    issuer_notices = {c for members in master["25"].values() for c, _ in members}
    report = {
        "rows_25_nse": sum(map(len, master["25-NSE"].values())),
        "accessions_25_nse": len(roles),
        "exchange_counts": dict(by_exchange),
        "issuer_ciks_25_nse": len(issuers),
        "accession_prefix_differs_from_exchange_cik": sorted(prefix_mismatches),
        "accessions_25_nse_amended": len(master["25-NSE/A"]),
        "accessions_25": len(master["25"]),
        "ciks_25": len(issuer_notices),
        "ciks_in_both": len(issuers & issuer_notices),
    }
    return report, roles


def terms(paths):
    """Check selected documents against the hand-read corporate action examples."""
    markers = {
        "newm_merger": (
            "nyse: newm",
            "nyse: gci",
            "beginning on november 20, 2019",
            "ticker symbol will be changed to",
            "$6.25 in cash and 0.5427 shares",
        ),
        "legacy_gci_8k": (
            "0.5427 of a fully paid",
            "$6.25 in cash",
            "cash in lieu of any fractional",
        ),
        "celgene_8k": ("celgz", "abraxane", "october 15, 2010", "bmyrt", "$9.00 in cash"),
        "celgene_cvr_25": ("contingent value rights", "nasdaq global market", "december 2, 2019"),
        "bmy_cvr_8k": (
            "november 20, 2019",
            "january 1, 2021",
            "terminated automatically",
            "no longer eligible for payment under the cvr agreement",
        ),
    }
    for key, phrases in markers.items():
        doc = html.fromstring(paths[key].read_bytes())
        text = " ".join(doc.text_content().lower().split())
        require(all(p in text for p in phrases), f"{key}: recheck document and terms")
    return sorted(markers)


def audit(paths):
    clock = calendars.sessions(paths["cal_XNYS"])
    calendars.verify_us(clock)
    days = sorted(d.strftime("%Y%m%d") for d in clock if d >= date(2019, 10, 1))
    rows = csv.reader(filings.read_member(paths["midas_2019q4"], "q4_2019_all.csv", 64 * MB))
    panel, dupes, traces = coverage(rows, days)
    require(
        traces["GCI"] == days
        and ("20191120", "Stock", "GCI") in dupes
        and traces["NEWM"] == [d for d in days if d <= "20191119"]
        and traces["CELG"] == [d for d in days if d <= "20191120"],
        "recheck merger boundaries",
    )
    master, _ = filings.parse_master(
        filings.read_member(paths["edgar_2019q4"], "master.idx", 32 * MB),
        forms=("25-NSE", "25-NSE/A", "25"),
    )
    report, roles = notices(master, EXCHANGES)
    require(
        set(report["accession_prefix_differs_from_exchange_cik"])
        == {NOTICES[k][0] for k in ("american_25", "arca_25")},
        "recheck accession exceptions",
    )
    for key, (acc, exchange, issuer) in NOTICES.items():
        doc = ElementTree.fromstring(paths[key].read_bytes())
        require(
            doc.tag == "notificationOfRemoval"
            and roles[acc]
            == (int(doc.findtext("exchange/cik")), int(doc.findtext("issuer/cik")))
            == (exchange, issuer)
            and doc.findtext("descriptionClassSecurity"),
            "check archived exchange / issuer roles",
        )
        if key in ("legacy_gci_25", "celgene_25"):
            require(doc.findtext("descriptionClassSecurity") == "Common Stock", "wrong security")
    return {
        "sessions": len(days),
        "panel": panel,
        "ticker_boundaries": {k: [v[0], v[-1], len(v)] for k, v in traces.items()},
        "notices": report,
        "terms_verified": terms(paths),
    }
