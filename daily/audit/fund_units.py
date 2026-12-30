"""Same-index period, independent NAV budgets only. No ETF exchange prices inferred."""

import csv
from datetime import date
from decimal import Decimal as D
from itertools import pairwise
from xml.etree import ElementTree

from lxml import html

from . import affordability as sizing
from . import costs, history, markets
from .sources import require

SERIES = "S000006983"
CLASS = "C000019036"
CIK = 1064642
START = date(2020, 1, 24)
END = date(2021, 3, 31)
QUARTERS = ("2020-03-31", "2020-06-30", "2020-09-30", "2020-12-31", "2021-03-31")


def check_series(rows, name):
    hits = [r for r in rows if r["Class ID"] == CLASS or r["Class Ticker"] == "SPLG"]
    require(len(hits) == 1, "ambiguous or missing SPLG listing")
    row = hits[0]
    require(
        int(row["CIK Number"]) == CIK
        and row["Series ID"] == SERIES
        and row["Class ID"] == CLASS
        and row["Class Ticker"] == "SPLG"
        and row["Series Name"] == name,
        "unexpected fund, ticker or series description",
    )


def content(path):
    return " ".join(" ".join(html.fromstring(path.read_bytes()).itertext()).split())


def identity(paths):
    for year, name in [(2019, "Large Cap"), (2020, "S&P 500")]:
        with paths[f"series_{year}"].open(encoding="latin-1", newline="") as src:
            check_series(csv.DictReader(src), f"SPDR(R) Portfolio {name} ETF")
    text = content(paths["splg_mandate"])
    terms = (
        "SPDR Portfolio Large Cap ETF SSGA Large Cap Index SPDR Portfolio S&P 500 ETF S&P 500 Index"
    )
    require("Effective January 24, 2020" in text and terms in text, "unexpected mandate")
    rename = content(paths["splg_ticker"])
    require(
        "Effective October 31, 2025" in rename
        and "the SPDR Portfolio S&P 500 ETF" in rename
        and "Current Ticker Symbol New Ticker Symbol SPLG SPYM" in rename,
        "unexpected rename",
    )
    return {
        "series": SERIES,
        "class_id": CLASS,
        "primary_ticker_in_window": "SPLG",
        "sp500_effective": START.isoformat(),
        "spym_ticker_effective": "2025-10-31",
    }


def validate_nav(rows, sessions):
    data = {}
    for r in rows:
        if not isinstance(r[1], (int, float)):
            continue
        day = markets.parse_date(r[0], "%d-%b-%Y")
        if not sessions[0] <= day <= sessions[-1]:
            continue
        require(day not in data, "duplicate NAV date")
        nav, shares, assets = [D(str(v)) for v in r[1:4]]
        require(
            nav > 0 and shares > 0 and shares == int(shares) and assets > 0,
            "invalid fund units or assets",
        )
        # Six decimal places per share and cents in aggregate assets.
        require(
            abs(nav * shares - assets) <= D("0.0000005") * shares + D("0.005"),
            "unit or precision break in fund values",
        )
        data[day] = (nav, int(shares), assets)
    require(set(sessions) == data.keys(), "unexpected fund trading calendar")
    return data


def navs(path, label, sessions):
    with markets.sheet(path) as tab:
        rows = tab.iter_rows(min_row=2, values_only=True)
        require(next(rows)[:2] == ("Ticker Symbol:", label), "ticker mismatch")
        next(rows)
        require(
            next(rows)[:4] == ("Date", "NAV", "Shares Outstanding", "Total Net Assets"),
            "unexpected header",
        )
        return validate_nav(rows, sessions)


def reported_assets(path, period):
    root = ElementTree.fromstring(path.read_bytes())
    require(
        root.findtext(".//{*}submissionType") == "NPORT-P"
        and root.findtext(".//{*}seriesClassInfo/{*}classId") == CLASS
        and root.findtext(".//{*}seriesClassInfo/{*}seriesId") == SERIES
        and root.findtext(".//{*}genInfo/{*}seriesId") == SERIES
        and int(root.findtext(".//{*}genInfo/{*}regCik")) == CIK
        and root.findtext(".//{*}genInfo/{*}repPdDate") == period,
        "wrong N-PORT period or series",
    )
    assets, liabilities, net = [
        D(root.findtext(".//{*}fundInfo/{*}" + field))
        for field in ("totAssets", "totLiabs", "netAssets")
    ]
    require(assets - liabilities == net > 0, "fund balance sheet")
    return net


def budget(values, balance, target):
    result = sizing.grid(values, balance, target)
    cash = D(balance) * target / 100
    fees = []
    for nav in values:
        qty = sizing.quantity(nav, cash)
        fees.append(costs.commission(qty, sizing.limit(nav)) if qty else D(0))
    result["commission_at_cap_usd_min_median_max"] = sizing.stats(fees)
    return result


def compare(spy, splg, closes, balance, target):
    require(len(spy) == len(splg) == len(closes) > 0, "pairing")
    cash = D(balance) * target / 100

    def qty(px):
        return sizing.quantity(px, cash)

    # A better fit to a static upper budget is not evidence of superior returns.
    return {
        "spy_nav": budget(spy, balance, target),
        "splg_nav": budget(splg, balance, target),
        "splg_higher_notional_in_pairs": sum(
            qty(a) * a < qty(b) * b for a, b in zip(spy, splg, strict=True)
        ),
        "spy_qty_differs_nav_vs_close": sum(
            qty(a) != qty(c) for a, c in zip(spy, closes, strict=True)
        ),
    }


def audit(paths):
    ids = identity(paths)
    sessions = [d for d in history.session_dates(paths["cal_XNYS"]) if START <= d <= END]
    require(sessions[0] == START and sessions[-1] == END, "same-index period")
    spy = navs(paths["spy_nav"], "SPY", sessions)
    splg = navs(paths["splg_nav"], "SPLG", sessions)
    renamed = navs(paths["spym_nav"], "SPYM", sessions)
    require(splg == renamed, "data revision across ticker labels")
    for d in QUARTERS:
        net = reported_assets(paths[f"nport_splg_{d}"], d)
        require(net == splg[date.fromisoformat(d)][2], "net assets do not match")
    quotes = markets.daily_quotes(paths["bars_spy"], START, END)
    require(quotes.keys() == spy.keys(), "unaligned daily SPY prices")
    ends = [d for d, e in pairwise(sessions) if d.month != e.month] + [END]
    require(len(ends) == 15, "monthly window")
    prices = [[v[d][0] for d in ends] for v in (spy, splg)]
    closes = [quotes[d][1] for d in ends]
    return {
        "identity": ids,
        "last_day": END.isoformat(),
        "sessions_matched": len(sessions),
        "splg_nport_net_assets_matched": list(QUARTERS),
        "independent_month_ends": len(ends),
        "one_share_nav_as_pct_of_1000_min_median_max": {
            symbol: sizing.stats([px / 10 for px in row])
            for symbol, row in zip(("SPY", "SPLG"), prices, strict=True)
        },
        "whole_share_grids": {
            str(b): {str(t): compare(*prices, closes, b, t) for t in (50, 100)}
            for b in costs.BALANCES
        },
    }
