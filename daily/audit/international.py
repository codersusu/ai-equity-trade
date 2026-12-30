"""One historical holdings date, nine funds. No survivorship claims or trade decisions."""

from __future__ import annotations

import csv
from collections import Counter
from datetime import date
from decimal import Decimal
from statistics import median

from . import filings, holdings, markets
from .costs import BALANCES
from .sources import COUNTRY_FUNDS, require

PERIOD = date(2019, 11, 30)
SLOTS = 30
# One common amount and a separate FX illustration. No historical fee schedule is implied.
NOTIONAL_USD = Decimal(10_000) / SLOTS
FX = {
    # Country tag, unit label in H.10, example fixed minimum in local currency.
    "AUD": ("*AUSTRALIA", "DOLLAR", 6),
    "CAD": ("CANADA", "DOLLAR", 1),
    "EUR": ("*EMU MEMBERS", "EURO", 3),
    "GBP": ("*UNITED KINGDOM", "POUND", 3),
    "HKD": ("HONG KONG", "DOLLAR", 18),
    "JPY": ("JAPAN", "YEN", 80),
}


def fx_scenario(path):
    rows = list(markets.table(path))
    header = [r for r in rows if r[:2] == ["COUNTRY", "CURRENCY"]]
    require(
        len(header) == 1
        and header[0][-1] == "Nov. 22"
        and b"November 25, 2019" in path.read_bytes(),
        "H.10 date",
    )
    per_unit = {"USD": Decimal(1)}
    fees = {"USD": 1}
    for currency, (name, unit, minimum) in FX.items():
        found = [r for r in rows if r[:2] == [name, unit]]
        require(len(found) == 1 and len(found[0]) == len(header[0]), "H.10 row")
        rate = Decimal(found[0][-1])
        require(rate > 0, "invalid exchange rate")
        per_unit[currency] = rate if name.startswith("*") else 1 / rate
        fees[currency] = minimum
    return {
        "reference_fx_date": "2019-11-22",
        "published": "2019-11-25",
        "aud_500_usd": str(round(500 * per_unit["AUD"], 2)),
        "reference_notional_usd": str(round(NOTIONAL_USD, 4)),
        "minimum_fee_only": {
            cc: {
                "local_amount": amount,
                "usd_per_local_unit": str(round(per_unit[cc], 8)),
                "bp_at_reference_notional": str(
                    round(amount * per_unit[cc] * 10000 / NOTIONAL_USD, 2)
                ),
            }
            for cc, amount in fees.items()
        },
    }


def series_lookup(rows):
    by_symbol = {}
    for row in rows:
        symbol = row["Class Ticker"]
        if symbol not in COUNTRY_FUNDS:
            continue
        cik, series, _, _, _ = COUNTRY_FUNDS[symbol]
        require(
            symbol not in by_symbol
            and int(row["CIK Number"]) == cik
            and row["Series ID"] == series
            and row["Class ID"]
            and row["Series Name"],
            "ambiguous historical class",
        )
        by_symbol[symbol] = (row["Class ID"], row["Series Name"])
    require(by_symbol.keys() == COUNTRY_FUNDS.keys(), "missing target in 2019 series file")
    return by_symbol


def denomination(row):
    # Non-USD currencies on these forms are attributes, not a child named curCd.
    usd = row.findtext("{*}curCd")
    node = row.find("{*}currencyConditional")
    if node is None:
        require(usd == "USD", "unknown reporting currency")
        return usd
    currency = node.get("curCd")
    require(
        usd is None and currency in FX and Decimal(node.get("exchangeRt", "0")) > 0,
        "ambiguous denomination",
    )
    return currency


def assess(row, local):
    """Report one mutually exclusive reason for each excluded EC/Long entry."""
    cc = denomination(row)
    if cc != local:
        return "other_currency", None
    if row.findtext("{*}issuerCat") != "CORP":
        return "other_issuer_code", None
    if row.findtext("{*}fairValLevel") != "1" or row.findtext("{*}isRestrictedSec") != "N":
        return "valuation_or_restriction", None
    n = Decimal(row.findtext("{*}balance"))
    v = Decimal(row.findtext("{*}valUSD"))
    if row.findtext("{*}units") != "NS" or n <= 0 or v <= 0:
        return "units_or_amount", None
    return "used", v / n  # USD already. Applying exchangeRt a second time would be incorrect.


def budget_gaps(prices, units):
    require(prices and min(prices) > 0 and isinstance(units, int) and units > 0, "unit size")
    return {str(b): sum(x * units * SLOTS > b for x in prices) for b in BALANCES}


def coverage(rows, domicile, currency):
    prices = []
    foreign = 0
    reasons = Counter()
    for row in rows:
        reason, px = assess(row, currency)
        reasons[reason] += 1
        if px is not None:
            prices.append(px)
            issuer = row.findtext("{*}invCountry")
            require(issuer and len(issuer) == 2, "missing issuer country")
            foreign += int(issuer != domicile)
    require(prices, "no observations for common screen")
    return {
        "ec_long_rows": len(rows),
        "row_partition": dict(reasons),
        "different_issuer_country_on_used_rows": foreign,
        "denomination": currency,
        "median_value_usd_per_share": str(round(median(prices), 4)),
        "above_one_thirtieth_by_assumed_unit": {str(n): budget_gaps(prices, n) for n in (1, 100)},
    }


def audit(paths):
    with paths["series_2019"].open(newline="", encoding="latin-1") as f:
        ids = series_lookup(csv.DictReader(f))
    checks = {}
    for symbol, (cik, series, acc, country, currency) in COUNTRY_FUNDS.items():
        key = "intl_" + symbol.lower()
        idx = paths[key + "_index"]
        stamp = filings.accepted(idx, acc)
        tag, name = ids[symbol]
        page_rows = list(markets.table(idx))
        require(
            ["Series " + series, "", name] in page_rows
            and ["Class/Contract " + tag, "", name, symbol] in page_rows,
            "fund class does not match historical index",
        )
        lag = (stamp.date() - PERIOD).days
        require(lag > 0, "fund disclosure lag")
        rows = holdings.extract(paths[key], cik, series, str(PERIOD))
        checks[symbol] = {
            "accepted_et": stamp.isoformat(),
            "acceptance_lag_days": lag,
            "series_id": series,
            "class_id": tag,
            "reference_country": country,
            **coverage(rows, country, currency),
        }
    return {
        "period": str(PERIOD),
        "funds": checks,
        "slots": SLOTS,
        "fee_floor_scale": fx_scenario(paths["h10_20191125"]),
    }
