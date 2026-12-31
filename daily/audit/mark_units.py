"""Match two original N-PORT tables to the same-date printed schedules of investments."""

import re
from decimal import Decimal as D

from lxml import html

from .filings import accepted
from .sources import require

ACCN = "0001193125-20-027782"
FUNDS = {
    "0001145549-20-011320": (52, "Parnassus Core Equity Fund", "S000000856", 866256),
    "0001145549-20-011324": (58, "Parnassus Endeavor Fund", "S000000855", 747546),
}

# Details of these schedules only. Never match new positions on name similarity or value.
NAMES = {
    "Cadence Design Inc.": "Cadence Design Systems Inc. q",
    "Digital Realty Trust": "Digital Realty Trust Inc.",
    "Mondelez Int'l Inc.": "Mondelez International Inc., Class A",
    "Motorola Solutions": "Motorola Solutions Inc.",
    "The Procter and Gamble Co.": "The Procter & Gamble Co.",
    "Verizon Inc.": "Verizon Communications Inc.",
    "Applied Materials": "Applied Materials Inc.",
    "Capital One Fin Corp": "Capital One Financial Corp.",
    "Expeditors Intl Inc.": "Expeditors International of Washington Inc.",
    "IBM Corp.": "International Business Machine Corp.",
    "Micron Technology": "Micron Technology Inc. q",
    "Regeneron Pharm": "Regeneron Pharmaceuticals Inc. q",
}


def name(text):
    # Printed schedule footnotes, a share class abbreviation and punctuation.
    label = re.sub(" [qa]$", "", text).lower().replace("class ", "cl ")
    key = re.sub("[^a-z0-9]", "", label)
    require(key, "empty security label")
    return key


def text(node):
    return " ".join(node.text_content().split())


def number(value):
    require(re.fullmatch(r"[0-9]{1,3}(?:,[0-9]{3})*", value), "unexpected dollar or share amount")
    return int(value.replace(",", ""))


def schedule(tables, ix, title):
    headings = [text(x) for x in tables[ix].xpath("preceding::p[position()<=4]") if text(x)]
    require(
        headings[-2:] == [title, "Portfolio of Investments as of December 31, 2019"], "fund or date"
    )
    out = {}
    totals = []
    headers = 0
    for table in tables[ix : ix + 2]:
        for row in table.xpath(".//tr"):
            fields = [text(x) for x in row.xpath("./td") if text(x)]
            if fields == ["Equities", "Shares", "MarketValue ($)"]:
                headers += 1
            elif len(fields) == 3:
                label, shares, usd = fields
                key = name(label)
                require(key not in out and headers and not totals, "ambiguous printed schedule")
                out[key] = (number(shares), number(usd))
            elif fields and fields[0].startswith("Total investment in equities"):
                match = re.fullmatch(
                    r"Total investment in equities \([0-9.]+%\)\(cost \$([0-9,]+)\)", fields[0]
                )
                require(match and len(fields) == 2, "unclear costs")
                totals.append((number(match[1]), number(fields[1])))
            else:
                require(len(fields) < 3, "unexpected schedule row")
    require(headers == 2 and len(totals) == 1, "missing header or total")
    cost, value = totals[0]
    require(sum(v for _, v in out.values()) == value, "printed rows do not foot")
    return out, cost, value


def weight_agrees(value, net, weight):
    require(value > 0 and net > 0 and weight > 0, "positive USD and weight")
    unit = D(1).scaleb(weight.as_tuple().exponent)
    return abs(value * 100 / net - weight) <= unit / 2


def match_schedule(root, printed, cost, value, close):
    net = D(root.findtext(".//{*}netAssets"))
    rows = [r for r in root.findall(".//{*}invstOrSec") if r.findtext("{*}assetCat") == "EC"]
    matched = set()
    shares_match = 0
    diff = []
    agreements = 0
    aliases = 0
    balance_sum = D(0)
    market = D(0)
    apple = None
    for row in rows:
        issuer = row.findtext("{*}name")
        aliases += int(issuer in NAMES)
        key = name(NAMES.get(issuer, issuer))
        require(key in printed and key not in matched, "unmatched or repeated equity")
        matched.add(key)
        require(
            row.findtext("{*}curCd") == "USD"
            and row.findtext("{*}units") == "NS"
            and row.findtext("{*}payoffProfile") == "Long",
            "unexpected equity row",
        )
        shares, usd = printed[key]
        units = D(row.findtext("{*}balance"))
        amount = D(row.findtext("{*}valUSD"))
        pct = D(row.findtext("{*}pctVal"))
        require(units > 0 and shares > 0 and usd > 0, "invalid units")
        agrees = weight_agrees(amount, net, pct)
        agreements += agrees
        shares_match += int(units == shares)
        balance_sum += units
        market += amount
        diff.append(abs(amount - usd))
        if key == name("Apple Inc."):
            apple = {
                "filed_balance_ns": str(units),
                "schedule_shares": shares,
                "filed_usd": str(amount),
                "schedule_usd": usd,
                "filed_weight_pct": str(pct),
                "weight_within_precision": agrees,
                "filed_usd_per_schedule_share_minus_close": str(amount / shares - close),
                "schedule_usd_per_share_minus_close": str(round(D(usd) / shares - close, 8)),
            }
    require(matched == printed.keys() and apple, "incomplete comparison")
    return {
        "equities_paired": len(matched),
        "explicit_name_aliases": aliases,
        "balance_equals_printed_shares": shares_match,
        "weights_within_print_precision": agreements,
        "market_value_equal": sum(d == 0 for d in diff),
        "market_value_within_half_dollar": sum(d <= D("0.5") for d in diff),
        "market_value_max_abs_difference_usd": str(max(diff)),
        "sum_balance": str(balance_sum),
        "equity_cost_printed_usd": cost,
        "sum_balance_minus_printed_cost": str(balance_sum - cost),
        "sum_filed_value_minus_printed_equities_usd": str(market - value),
        "apple": apple,
    }


def annual(paths, originals, reports, close):
    page = html.fromstring(paths["parn_idx"].read_bytes())
    require(any(x.endswith("/d732372dncsr.htm") for x in page.xpath("//a/@href")), "wrong schedule")
    tables = html.fromstring(paths["parn_combined"].read_bytes()).xpath("//table")
    report = {
        "annual_accession": ACCN,
        "accepted_et": accepted(paths["parn_idx"], ACCN).isoformat(),
        "schedule_date": "2019-12-31",
        "pinned_close_usd": str(close),
        "funds": {},
    }
    for acc, (ix, title, series, cik) in FUNDS.items():
        rec = reports[acc]
        require(
            (rec.series, rec.cik, str(rec.date)) == (series, cik, report["schedule_date"]),
            "fund or date",
        )
        require(
            any(text(t) == f"Series {series} {title}" for t in page.xpath("//tr")), "annual series"
        )
        doc = originals[acc]
        require(doc.findtext(".//{*}genInfo/{*}seriesName") == title, "wrong XML fund")
        rows, cost, value = schedule(tables, ix, title)
        report["funds"][acc] = {"name": title, **match_schedule(doc, rows, cost, value, close)}
    return report
