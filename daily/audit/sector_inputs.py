"""Read existing filings for one sector-fund snapshot. Do not export portfolios."""

from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal as D
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from . import fund_marks, holdings
from . import mark_extract as marks
from . import mark_inputs as mi
from . import valuation as v
from .reading_inputs import checked
from .sources import MB, NPORT, REFERENCE, ROOT, URLS, digest, require

PLAN = ROOT / "spec/sector_snapshot.json"
IDENTIFIERS = ROOT / "spec/sector_identifiers.json"
RESULTS = ROOT / "evidence/sector_snapshot.json"
DIRECTORY = "series_2019"
SPY = "nport_spy_2019-12-31"
FAMILY = 1064641
PARENT = "SELECT SECTOR SPDR TRUST"
PRIMARY = (DIRECTORY, SPY, SPY + "_index") + tuple(
    f"form13_{k}_{suffix}" for k in v.MANAGERS for suffix in ("cover", "table")
)


def inputs(fetch=False):
    data = json.loads(REFERENCE.read_bytes())["sources"]
    paths, hashes = {}, {}
    for key in PRIMARY:
        meta = data[key]
        require(meta["url"] == URLS[key], "different primary URL")
        # Never pass a non-SEC address to this reader.
        paths[key] = checked(meta, 32 * MB, fetch)
        hashes[key] = digest(paths[key])
    meta = json.loads(mi.RESULTS.read_bytes())["sources"]["bulk"]
    require(meta["url"] == fund_marks.ARCHIVE, "different quarterly extract")
    bulk = checked(meta, 350 * MB, fetch)
    return paths, hashes, bulk


def registry(path):
    out = {}
    seen = set()
    with path.open(newline="", encoding="latin-1") as source:
        for r in csv.DictReader(source):
            if r["CIK Number"] != f"{FAMILY:010d}":
                continue
            s, c, t = r["Series ID"], r["Class ID"], r["Class Ticker"]
            require(
                r["Entity Name"] == PARENT
                and re.fullmatch(r"S[0-9]{9}", s)
                and re.fullmatch(r"C[0-9]{9}", c)
                and s not in out
                and c not in seen
                and t not in out.values(),
                "ambiguous trust directory",
            )
            out[s] = t
            seen.add(c)
    require(len(out) == 11, "changed directory")
    return out


def mapping(labels, manager):
    require(manager in v.MANAGERS, "manager not in frozen study")
    rows = labels["other_managers_class_and_jpmorgan_issuer"]
    if manager == "jpmorgan":
        lookup = {(r[1], labels["jpmorgan_class"]): k for k, r in rows.items()}
    else:
        lookup = {(labels["other_managers_issuer"], r[0]): k for k, r in rows.items()}
    require(len(lookup) == len(rows), "nonunique sector descriptions")
    return lookup


def manager_records(paths, manager, labels):
    prefix = "form13_" + manager
    cover = v.check_cover(ET.parse(paths[prefix + "_cover"]).getroot(), v.MANAGERS[manager][0])
    lookup = mapping(labels, manager)
    count = total = 0
    values = defaultdict(list)
    named = defaultdict(set)
    for _, r in ET.iterparse(paths[prefix + "_table"], events=("end",)):
        if r.tag.rsplit("}", 1)[-1] != "infoTable":
            continue
        count += 1
        amount, item = v.position(r)
        total += amount
        if item:
            key, q, usd = item
            values[key].append((q, usd))
            name = r.findtext("{*}nameOfIssuer")
            symbol = lookup.get((name, r.findtext("{*}titleOfClass")))
            if name in v.ANCHORS["spy"]:
                symbol = "SPY"
            if symbol:
                named[symbol].add(key)
        r.clear()
    require((count, total) == cover, "inconsistent 13F detail")
    return dict(named), dict(values)


def agree(names, tickers):
    chosen = {}
    counts = {}
    for t in tickers:
        votes = [m[t] for m in names if m.get(t)]
        all_keys = set().union(*votes)
        counts[t] = {"managers": len(votes), "distinct_keys": len(all_keys)}
        if len(votes) >= 2 and len(all_keys) == 1:
            key = next(iter(all_keys))
            require(v.valid_key(key) and key not in chosen, "ambiguous cross-fund mapping")
            chosen[key] = t
    return chosen, counts


def institutional(paths, tickers):
    labels = json.loads(IDENTIFIERS.read_bytes())
    require(
        set(labels["other_managers_class_and_jpmorgan_issuer"]) == tickers - {"SPY"},
        "fund universe",
    )
    raw = [manager_records(paths, k, labels) for k in v.MANAGERS]
    keys, counts = agree([x[0] for x in raw], tickers)
    return keys, counts, [x[1] for x in raw]


@dataclass(frozen=True)
class Holding:
    isin: str | None
    local: str | None
    units: D
    value: D
    pct: D


@dataclass(frozen=True)
class Investor:
    report: str
    cik: int
    local: str | None
    symbols: frozenset
    units: D
    value: D


def report_set(z, directory):
    reports, _ = mi.group_reports(z)
    valid, _ = mi.unique_reports(reports)
    valid = {a: r for a, r in valid.items() if r.date == v.PERIOD}
    trust = {a: directory[r.series] for a, r in valid.items() if r.cik == FAMILY}
    require(
        len(trust) == len(directory) and set(trust.values()) == set(directory.values()),
        "one original per sector required",
    )
    net = mi.projection(z, "FUND_REPORTED_INFO", ["NET_ASSETS"])
    meta = {
        t: {
            "source": a,
            "filed": str(valid[a].filed),
            "filing_lag_days": (valid[a].filed - valid[a].date).days,
        }
        for a, t in trust.items()
    }
    return valid, trust, meta, {t: D(net[a][0]) for a, t in trust.items()}


def relevant_tickers(z, symbols):
    labels = {s.encode("ascii") for s in symbols}
    table = mi.extract(z, "IDENTIFIERS")
    header = next(table)
    i, j = map(header.index, ("HOLDING_ID", "IDENTIFIER_TICKER"))
    hits = defaultdict(set)
    for row in table:
        if row[j] in labels:
            hits[row[i]].add(row[j].decode("ascii"))
    return dict(hits)


def all_labels(z, ids):
    table = mi.extract(z, "IDENTIFIERS")
    header = next(table)
    i, j, k = map(header.index, ("HOLDING_ID", "IDENTIFIER_ISIN", "IDENTIFIER_TICKER"))
    labels = defaultdict(set)
    codes = defaultdict(set)
    for row in table:
        if row[i] in ids:
            if row[k] not in {b"", b"N/A"}:
                labels[row[i]].add(row[k].decode("utf-8"))
            if row[j] not in {b"", b"N/A"}:
                codes[row[i]].add(row[j].decode("ascii"))
    return labels, codes


def relevant_rows(z, trust, other_keys, hits):
    raw = mi.extract(z, "FUND_REPORTED_HOLDING")
    head = next(raw)
    a, h, c = map(head.index, ("ACCESSION_NUMBER", "HOLDING_ID", "ISSUER_CUSIP"))
    funds = {x.encode("ascii") for x in trust}
    keys = {x.encode("ascii") for x in other_keys}
    rows = {}
    total = 0
    for line in raw:
        total += 1
        if line[a] in funds or line[h] in hits or line[c] in keys:
            k = line[h]
            require(k.isdigit() and k not in rows, "repeated holding ID")
            rows[k] = {name: b.decode("utf-8") for name, b in zip(head, line, strict=True)}
    require(hits.keys() <= rows.keys(), "orphan ticker")
    return rows, total


def sectors(bulk, directory, other_keys):
    with ZipFile(bulk) as z:
        valid, trust, meta, net = report_set(z, directory)
        hits = relevant_tickers(z, set(directory.values()) | {"SPY"})
        rows, total = relevant_rows(z, trust, other_keys, hits)
        labels, codes = all_labels(z, rows)
    books = defaultdict(list)
    positions = []
    status = Counter()
    for k, row in rows.items():
        a = row["ACCESSION_NUMBER"]
        if a in trust:
            owner = trust[a]
            if row["ASSET_CAT"] != "EC" or row["PAYOFF_PROFILE"] != "Long":
                status["other_family_assets"] += 1
                continue
            reason, mark = marks.eligible(row, False)
            require(mark is not None, "sector holding failed: " + reason)
            isin = next(iter(codes[k])) if len(codes[k]) == 1 else None
            books[owner].append(
                Holding(
                    isin, mi.cusip(row["ISSUER_CUSIP"]), mark.units, mark.usd, D(row["PERCENTAGE"])
                )
            )
            status["family_ec_long"] += 1
            continue
        if a not in valid:
            status["outside_report_scope"] += 1
            continue
        reason, mark = marks.eligible(row, False)
        if mark is None:
            status[reason] += 1
            continue
        status["investor_lines"] += 1
        positions.append(
            Investor(
                a,
                valid[a].cik,
                mi.cusip(row["ISSUER_CUSIP"]),
                frozenset(labels[k]),
                mark.units,
                mark.usd,
            )
        )
    require(len(rows) == sum(status.values()), "unaccounted portfolio line")
    stats = {
        "archive_rows": total,
        "ticker_holding_ids_any_report": len(hits),
        "eligible_original_reports": len(valid),
        "possible_rows": len(rows),
        "dispositions": dict(status),
        "family_reports": meta,
    }
    return stats, net, dict(books), positions


def spy(paths):
    cik, series, _, acc = NPORT["spy"]
    rows = holdings.extract(paths[SPY], cik, series, str(v.PERIOD))
    net = D(ET.parse(paths[SPY]).findtext(".//{*}fundInfo/{*}netAssets"))
    lag = (v.filings.accepted(paths[SPY + "_index"], acc).date() - v.PERIOD).days
    require(lag > 0 and net > 0, "SPY period or net value")
    out = []
    for r in rows:
        require(holdings.price(r) is not None, "invalid long common leg")
        nodes = r.findall("{*}identifiers/{*}isin")
        isin = nodes[0].get("value") if len(nodes) == 1 else None
        out.append(
            Holding(
                isin,
                mi.cusip(r.findtext("{*}cusip")),
                *[D(r.findtext("{*}" + k)) for k in ("balance", "valUSD", "pctVal")],
            )
        )
    return out, net, lag
