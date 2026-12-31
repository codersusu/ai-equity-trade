"""Read the specific annual highlights, transactions and share flows. No NAV returns."""

import re
from decimal import ROUND_CEILING, ROUND_FLOOR
from decimal import Decimal as D

from lxml import html

from .sources import require


def tables(path):
    doc = html.fromstring(path.read_bytes(), parser=html.HTMLParser(no_network=True))
    for node in doc.xpath("//script|//style|//noscript"):
        node.drop_tree()

    def clean(s):
        return " ".join(s.replace("\u200b", "").split())

    # One-based row locators in the immutable HTML files, including blank TRs.
    result = [""]
    for row in doc.iter("tr"):
        cells = [c.text_content() for c in row if c.tag in ("td", "th")]
        result.append(clean(" ".join(cells)))
    return result, clean(" ".join(doc.itertext()))


def amounts(row, label, n):
    require(row.startswith(label), "wrong row " + label)
    part = row[len(label) :].replace("$", "").strip()
    values = []
    for x in re.findall(r"\(\d[\d,]* *\)|\d[\d,]*|—", part):
        if x == "—":
            values.append(None)
        else:
            amount = int(x.strip("() ").replace(",", ""))
            values.append(-amount if x.startswith("(") else amount)
    require(len(values) == n, "amount count in " + label)
    return values


def amom(rows, body):
    label = "AI-Enhanced U.S. Large Cap Momentum ETF"
    name = "QRAFT " + label
    require(
        rows[874].endswith("April 30, 2021")
        and rows[875].endswith(name)
        and rows[965].endswith(name)
        and rows[966].count("For the Year Ended April 30, 2021") == 2
        and rows[1024] == name
        and "Expenses(5)" in rows[1020]
        and "Portfolio Turnover(2)(6)" in rows[1020]
        and rows[1025].startswith("For the Year Ended April 30, 2021")
        and "(6) Excludes the impact of in -kind transactions" in body,
        "QRAFT highlights or fiscal period",
    )
    require(
        "Purchases and sales of investments, excluding in -kind transactions and short -term investments, for the year or period ended April 30, 2021"
        in body
        and "realized gain/(loss) of in -kind transactions for the year or period ended April 30, 2021"
        in body
        and rows[1057] == "Fund Purchases Sales"
        and rows[1062] == "Fund Purchases Sales Gain/(Loss)",
        "QRAFT exclusions",
    )
    cost = re.findall(r" (\d+\.\d+)% \(", rows[1025])
    rate = re.findall(r" (\d+)%$", rows[1025])
    require(len(cost) == len(rate) == 1, "QRAFT rates")
    cap = amounts(
        rows[979], "Net Increase (Decrease) in Net Assets from Capital Share Transactions", 4
    )[2]
    sold = amounts(rows[977], "Proceeds from shares issued", 4)[2]
    redeemed = amounts(rows[978], "Cost of shares redeemed", 4)[2]
    issued = amounts(rows[988], "Issued", 4)[2]
    units = amounts(rows[989], "Redeemed", 4)[2]
    change = amounts(rows[990], "Net Increase (Decrease) in Share Transactions", 4)[2]
    final = amounts(
        rows[897],
        "Shares of Beneficial Interest Outstanding (unlimited number of shares authorized, no par value)",
        2,
    )[1]
    require(
        amounts(rows[896], "Net Assets", 2)[1] == amounts(rows[985], "End of period", 4)[2],
        "QRAFT closing assets",
    )
    return reconcile(
        int(rate[0]),
        cost[0],
        amounts(rows[1059], label, 2),
        amounts(rows[1064], label, 3)[:2],
        [issued, units, change, final],
        [sold, redeemed, cap],
        [897, 977, 978, 979, 988, 989, 990, 1025, 1059, 1064],
    )


def mtum(rows, body):
    label = "MSCI USA Momentum Factor"
    require(
        rows[53921].startswith("iSharesMSCI USAMomentum FactorETF")
        and rows[54123].startswith("iSharesMSCI USA Momentum Factor ETF")
        and rows[54124].startswith("Year Ended07/31/21")
        and rows[54352] == "iShares " + label + " ETF"
        and rows[54353].startswith("Year Ended07/31/21")
        and rows[54390] == "(d) Portfolio turnover rate excludes in-kind transactions."
        and rows[54741].startswith("Year Ended07/31/21")
        and rows[54767] == label,
        "MTUM columns and fiscal headings",
    )
    require(
        "7. PURCHASES AND SALES For the year ended July 31, 2021, purchases and sales of investments, excluding short-term investments and in-kind transactions, were as follows: iShares ETF Purchases Sales MSCI Intl Momentum Factor"
        in body
        and rows[54653] == "iShares ETF Purchases Sales"
        and rows[54665] == "iShares ETF In-kindPurchases In-kind Sales",
        "MTUM exclusions",
    )
    cost = re.match(r"Total expenses (\d+\.\d+) %", rows[54377])
    rate = re.match(r"Portfolio turnover rate\(d\) (\d+) %", rows[54385])
    require(cost and rate, "MTUM rates")
    sold = amounts(rows[54768], "Shares sold", 4)
    redeemed = amounts(rows[54769], "Shares redeemed", 4)
    net = amounts(rows[54771], "Net increase (decrease)", 4)
    final = amounts(rows[53959], "Shares outstanding", 4)[0]
    require(
        net[1]
        == amounts(
            rows[54140],
            "Net increase (decrease) in net assets derived from capital share transactions",
            4,
        )[0]
        and amounts(rows[53956], "NET ASSETS", 4)[0] == amounts(rows[54147], "End of year", 4)[0],
        "MTUM asset reconciliation",
    )
    return reconcile(
        int(rate[1]),
        cost[1],
        amounts(rows[54658], label, 2),
        amounts(rows[54670], label, 2),
        [sold[0], redeemed[0], net[0], final],
        [sold[1], redeemed[1], net[1]],
        [53959, 54140, 54377, 54385, 54658, 54670, 54768, 54769, 54771],
    )


def implied_range(lesser, percent):
    """Outward rounded USD envelope, conditional on nearest integer percent."""
    require(lesser > 0 and percent >= 1, "bad numerator or rate")
    return [
        int((D(lesser) * 100 / (D(percent) + D("0.5"))).to_integral_value(rounding=ROUND_FLOOR)),
        int((D(lesser) * 100 / (D(percent) - D("0.5"))).to_integral_value(rounding=ROUND_CEILING)),
    ]


def reconcile(rate, expense, long_term, in_kind, shares, money, locators):
    issued, redeemed, delta, close = shares
    inflow, outflow, net = money
    require(
        issued > 0 > redeemed
        and inflow > 0 > outflow
        and issued + redeemed == delta
        and close > 0
        and close - delta > 0
        and inflow + outflow == net,
        "inconsistent fund-share transactions",
    )
    require(
        len(long_term) == len(in_kind) == 2 and min(*long_term, *in_kind) > 0 and D(expense) > 0,
        "unexpected annual amounts",
    )
    return {
        "disclosed_turnover_pct": rate,
        "expenses_pct": expense,
        "purchases_sales_ex_in_kind_and_short_term_usd": long_term,
        "in_kind_purchases_sales_usd": in_kind,
        "conditional_average_portfolio_usd": implied_range(min(long_term), rate),
        "shares": {
            "issued": issued,
            "redeemed": redeemed,
            "net_change": delta,
            "end": close,
            "inferred_start": close - delta,
        },
        "capital_usd": {"issued": inflow, "redeemed": outflow, "net_change": net},
        "locators": locators,
    }
