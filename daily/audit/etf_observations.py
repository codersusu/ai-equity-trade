"""Observation clocks for two US funds. No routing, prices inferred from returns or fills."""

import csv
import json
from bisect import bisect_left
from collections import Counter, defaultdict
from decimal import Decimal as D
from zipfile import ZipFile

from . import archive_closes, cadence, costs, filings, funding_inputs, markets, sources
from . import fund_units as units
from .reading_inputs import checked
from .sources import CACHE, MB, REFERENCE, ROOT, require

PLAN = ROOT / "spec/etf_scale.json"
REPORT = ROOT / "evidence/etf_scale.json"
CNS = funding_inputs.REPORT
NAMES = ("SPY", "SPLG")
BASE = "https://www.sec.gov/files/opa/data/market-structure/metrics-individual-security/individual_security_"
QUARTERS = ("2020_q1", "2020_q2", "2020_q3", "2020_q4", "2021_q1")
PRIMARY = (
    "cal_XNYS",
    "bars_spy",
    "spy_nav",
    "splg_nav",
    "series_2019",
    "series_2020",
    "splg_mandate",
    "splg_ticker",
)
CNS_MAIN = {"202002a": "spot_202002a", "202011a": "cns_202011a", "202102a": "cns_202102a"}
FIELDS = ("OddLots", "TradesForOddLots", "OddLotVol('000)", "TradeVolForOddLots('000)")


def inputs(extra, fetch):
    plan = json.loads(PLAN.read_bytes())
    require(
        plan["midas_prefix"] == BASE
        and tuple(plan["midas_quarters"]) == QUARTERS
        and set(extra) == set(QUARTERS)
        and tuple(plan["tickers"]) == NAMES
        and tuple(plan["balances"]) == costs.BALANCES
        and plan["percentages"] == [50, 100]
        and plan["cns_parts"] == ["202001b", "202104a"]
        and plan["start"] == units.START.isoformat()
        and plan["end"] == units.END.isoformat(),
        "unexpected ETF specification",
    )
    master = json.loads(REFERENCE.read_bytes())["sources"]
    cns = json.loads(CNS.read_bytes())
    main, other, files = {}, {}, {}
    for key in (*PRIMARY, *CNS_MAIN.values()):
        meta = master[key]
        require(meta["url"] == sources.URLS[key], "wrong common source")
        if fetch and not (CACHE / "objects" / meta["sha256"]).exists():
            require(
                sources.fetch(key, CACHE)["sha256"] == meta["sha256"], "different primary version"
            )
        files[key] = checked(meta, 32 * MB)
        main[key] = meta["sha256"]
    archives = {}
    for part, url in funding_inputs.cns_urls().items():
        if not "202001b" <= part <= "202104a":
            continue
        if part in CNS_MAIN:
            k = CNS_MAIN[part]
            require(
                master[k]["url"] == url and main[k] == cns["primary_sha256"][k], "mismatched reuse"
            )
            path = files[k]
        else:
            row = cns["sources"][part]
            require(row["url"] == url, "wrong SEC archive URL")
            path = checked(row, 32 * MB, fetch)
            other[part] = row["sha256"]
        archives["cns_" + part] = path
    require(len(archives) == 30 and len(other) == 27, "CNS coverage changed")
    quarters = {}
    for q in QUARTERS:
        meta = extra[q]
        require(meta["url"] == BASE + q + ".zip", "wrong MIDAS archive")
        quarters[q] = checked(meta, 50 * MB, fetch)
    return main, other, files, archives, quarters


def common_period(files):
    units.identity(files)
    calendar, _ = cadence.read_calendar(files["cal_XNYS"])
    days = [t for t in calendar if units.START <= t <= units.END]
    require(
        len(days) == 299
        and days == sorted(set(days))
        and days[0] == units.START
        and days[-1] == units.END,
        "calendar differs",
    )
    nav = {
        sym: {d: r[0] for d, r in units.navs(files[sym.lower() + "_nav"], sym, days).items()}
        for sym in NAMES
    }
    close = {
        d: v[1] for d, v in markets.daily_quotes(files["bars_spy"], units.START, units.END).items()
    }
    require(set(days) == set(close), "SPY close coverage")
    return calendar, days, nav, close


def map_references(available, records, calendar, days):
    """Missing SEC labels, missing symbols and empty prices are separate exclusions."""
    selected = defaultdict(list)
    ids = defaultdict(set)
    dates = defaultdict(set)
    observed = set(days)
    for label in sorted(available):
        i = bisect_left(calendar, label)
        if i and calendar[i - 1] in observed:
            dates[calendar[i - 1]].add(label)
    for label, ticker, key, px in records:
        i = bisect_left(calendar, label)
        if i and calendar[i - 1] in observed:
            require(
                label in available and ticker.upper() in NAMES and len(key) == 9 and key.isalnum(),
                "bad reference identity",
            )
            ids[ticker.upper()].add(key)
            selected[ticker.upper(), calendar[i - 1]].append((label, px))
    require(
        len(set().union(*ids.values())) == 2 and all(len(ids[s]) == 1 for s in NAMES),
        "absent, changing or overlapping ETF identifiers",
    )
    coverage = {}
    prices = {}
    one_day = {}
    for sym in NAMES:
        info = Counter()
        values = {}
        consecutive = set()
        for d in days:
            hits = selected[sym, d]
            if not dates[d]:
                info["no_calendar_label"] += 1
            elif not hits:
                info["no_symbol"] += 1
            elif len(hits) > 1:
                info["multiple_records"] += 1
            elif hits[0][1] is None:
                info["no_price"] += 1
            else:
                label, px = hits[0]
                require(px.is_finite() and px > 0 and label > d, "invalid lagged field")
                info["one_price"] += 1
                values[d] = px
                if (label - d).days == 1:
                    consecutive.add(d)
        require(sum(info.values()) == len(days), "lost historical dates")
        coverage[sym] = {"status": dict(info), "one_id": True, "one_calendar_day": len(consecutive)}
        prices[sym] = values
        one_day[sym] = consecutive
    return (
        {
            "sessions": len(days),
            "multiple_settlement_labels": sum(len(ds) > 1 for ds in dates.values()),
            "funds": coverage,
        },
        prices,
        one_day,
    )


def prices(archives, calendar, days):
    totals, labels, records = archive_closes.read_archives(
        archives, archives, tuple(k.encode("ascii") for k in NAMES)
    )
    coverage, px, strict = map_references(labels, records, calendar, days)
    return {"file_checks": totals, **coverage}, px, strict


def activity_row(row):
    raw = [row[k] for k in FIELDS]
    if any(v in (None, "", ".", "NaN") for v in raw):
        return None
    values = []
    for i, cell in enumerate(raw):
        x = D(cell) * (1000 if i >= 2 else 1)
        require(
            x.is_finite() and x >= 0 and abs(x - x.to_integral_value()) < D(".0001"),
            "non-integral activity count",
        )
        values.append(int(x.to_integral_value()))
    odd, total, small, volume = values
    require(odd <= total and small <= volume, "odd count over total")
    return odd, total, small, volume


def activity(quarters, days):
    clock = {t.strftime("%Y%m%d"): t for t in days}
    result = {name: {} for name in NAMES}
    for q, path in quarters.items():
        name = q[5:] + "_" + q[:4] + "_all.csv"
        with ZipFile(path) as z:
            require(z.namelist().count(name) == 1, "missing quarterly CSV")
        raw = filings.read_member(path, name, 128 * MB)
        header = next(raw).rstrip("\r\n").split(",")
        require(
            header[:3] == ["Date", "Security", "Ticker"]
            and tuple(header[-4:]) == FIELDS
            and len(header) == len(set(header)),
            "activity table columns changed",
        )
        subset = (line for line in raw if line.split(",", 3)[2] in NAMES)
        for row in csv.DictReader(subset, fieldnames=header):
            if row["Date"] not in clock:
                continue
            d = clock[row["Date"]]
            symbol = row["Ticker"]
            require(
                row["Security"] == "ETF" and d not in result[symbol] and None not in row,
                "conflicting ETF activity row",
            )
            require(q == f"{d.year}_q{1 + (d.month - 1) // 3}", "wrong MIDAS quarter")
            result[symbol][d] = activity_row(row)
    return result
