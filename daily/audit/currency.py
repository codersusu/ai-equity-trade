"""Foreign-currency valuation and fee sensitivities; no quotes for live trading.

Sources: Federal Reserve H.10, Bank of Canada and European Central Bank.
Our transformations include conversion to local units per USD, cross rates, and
differences from reported fund valuations. No central bank supplies the results.
"""

import csv
import json
from datetime import date, datetime
from decimal import Decimal as D
from statistics import median

from . import calendars, holdings, international, markets
from .costs import BALANCES
from .sources import COUNTRY_FUNDS, require

FRIDAY = "2019-11-29"
DATES = {f"2019-11-{n}" for n in range(25, 30)} | {"2019-12-02", "2019-12-03"}
PER_EURO = {"USD", "GBP", "AUD", "JPY", "HKD", "CAD"}
SLOTS = international.SLOTS


def as_per_dollar(rates):
    require(set(rates) == PER_EURO and min(rates.values()) > 0, "missing or invalid euro cross")
    return {k: v / rates["USD"] for k, v in {**rates, "EUR": D(1)}.items() if k != "USD"}


def ecb(rows):
    by_day = {d: {} for d in DATES}
    for r in rows:
        day, code = r["TIME_PERIOD"], r["CURRENCY"]
        require(
            day in by_day
            and code in PER_EURO
            and code not in by_day[day]
            and r["KEY"] == f"EXR.D.{code}.EUR.SP00.A"
            and r["CURRENCY_DENOM"] == "EUR"
            and r["UNIT_MULT"] == "0"
            and r["OBS_STATUS"] == "A",
            "unexpected ECB series or duplicate",
        )
        by_day[day][code] = D(r["OBS_VALUE"])
    return {d: as_per_dollar(vals) for d, vals in by_day.items()}


def boc(doc):
    unit = doc["seriesDetail"]["FXUSDCAD"]["metadata"]["unit"]
    require(unit == "Canadian dollars per US dollar", "CAD quotation direction")
    rows = doc["observations"]
    d = {r["d"]: D(r["FXUSDCAD"]["v"]) for r in rows}
    require(len(rows) == len(d) and set(d) == DATES and min(d.values()) > 0, "BoC calendar")
    return d


def federal(path, new):
    rows = list(markets.table(path))
    end = "Nov. 29" if new else "Nov. 22"
    issue = b"December 2, 2019" if new else b"November 25, 2019"
    header = [r for r in rows if r[:2] == ["COUNTRY", "CURRENCY"]]
    require(len(header) == 1 and header[0][-1] == end and issue in path.read_bytes(), "H.10 date")
    out = {}
    for c, (name, unit, _) in international.FX.items():
        obs = [r for r in rows if r[:2] == [name, unit]]
        require(len(obs) == 1 and len(obs[0]) == len(header[0]), "duplicate or missing H.10 quote")
        if new:
            require(header[0][-2] == "Nov. 28" and obs[0][-2] == "ND", "H.10 Thanksgiving gap")
        raw = D(obs[0][-1])
        require(raw > 0, "nonpositive H.10 rate")
        out[c] = 1 / raw if name.startswith("*") else raw
    return out


def changes(usd, rate, alt):
    """Replace only the currency divisor while holding inferred local price fixed."""
    require(rate > 0 and alt > 0 and usd and min(usd) > 0, "check fund prices")
    result = {"usd_value_change_bp": str(round(10000 * (rate / alt - 1), 3))}
    for b in BALANCES:
        # Exact cross multiplication avoids a rounded comparison at 1/30.
        count = sum((x * SLOTS <= b) != (x * SLOTS * rate <= b * alt) for x in usd)
        result[str(b)] = count
    return result


def canadian(prices, currency_per_usd):
    """Value in local currency inferred from the same statement. No currency trade."""
    require(currency_per_usd > 0 and prices and min(prices) > 0, "expected positive prices")
    rows = {}
    for b in BALANCES:
        q = D(b) * currency_per_usd / SLOTS
        results = []
        for usd in prices:
            p = usd * currency_per_usd
            n = int(q // p)
            # Fee cap binds even below the minimum in this scenario.
            while n:
                fee = min(max(D(1), D("0.01") * n), D("0.005") * n * p)
                if n * p + fee <= q:
                    break
                n -= 1
            results.append((n, 10000 * fee / (n * p) if n else None))
        fees = [cost for n, cost in results if n > 0]
        rows[str(b)] = {
            "none": sum(n == 0 for n, _ in results),
            "one_to_99": sum(0 < n < 100 for n, _ in results),
            "at_least_100": sum(n >= 100 for n, _ in results),
            "positive_with_remainder_mod_100": sum(n % 100 != 0 for n, _ in results),
            "median_commission_bp_when_positive": str(round(median(fees), 2)) if fees else None,
        }
    return rows


def conversion_fees(total):
    """Compare equal *notionals* without asserting minimum tradable sizes or FX fills."""
    require(total > 0, "nonpositive notional")
    return {
        "one_manual_usd": str(round(max(D(2), D(".00002") * total), 2)),
        "thirty_separate_manual_usd": str(round(max(D(2) * SLOTS, D(".00002") * total), 2)),
        "automatic_equivalent_usd": str(round(D(".0003") * total, 2)),
    }


def audit(paths):
    with paths["ecb_eur_week"].open(encoding="utf-8-sig", newline="") as f:
        european = ecb(csv.DictReader(f))
    canada = boc(json.loads(paths["boc_cad_week"].read_bytes()))
    old, late = federal(paths["h10_20191125"], False), federal(paths["h10_20191202"], True)
    result = {}
    for ticker, (cik, series, _, _, cc) in COUNTRY_FUNDS.items():
        if cc == "USD":
            continue
        page = holdings.extract(
            paths["intl_" + ticker.lower()], cik, series, str(international.PERIOD)
        )
        prices, rates = [], set()
        for row in page:
            px = international.assess(row, cc)[1]
            if px is not None:
                prices.append(px)
                rates.add(D(row.find("{*}currencyConditional").get("exchangeRt")))
        require(len(rates) == 1 and len(prices) > 0, "multiple fund valuation rates")
        fund = rates.pop()
        require(abs(fund / late[cc] - 1) < D("0.01"), "check unit, fixing date and direction")
        item = {
            "eligible_rows": len(prices),
            "currency": cc,
            "fund_local_per_usd": str(fund),
            "h10_previous_week": changes(prices, fund, old[cc]),
            "h10_subsequent_release": changes(prices, fund, late[cc]),
            "ecb_cross": changes(prices, fund, european[FRIDAY][cc]),
        }
        if cc == "CAD":
            item["boc_daily_average"] = changes(prices, fund, canada[FRIDAY])
            item["order_scenarios"] = canadian(prices, fund)
        result[ticker] = item
    _, close = calendars.sessions(paths["cal_XNYS"])[date.fromisoformat(FRIDAY)]
    return {
        "ecb_dates": len(european),
        "boc_dates": len(canada),
        "us_equity_close_utc": close.isoformat(),
        "minutes_after_early_close_under_published_schedules": {
            key: int((datetime.fromisoformat(stamp) - close).total_seconds() / 60)
            for key, stamp in {
                "ecb_approx": "2019-11-29T16:00:00+01:00",
                "boc_by": "2019-11-29T16:30:00-05:00",
                "h10_next": "2019-12-02T16:15:00-05:00",
            }.items()
        },
        "holdings": result,
        "separate_one_way_fx_illustration": {str(b): conversion_fees(b) for b in BALANCES},
    }
