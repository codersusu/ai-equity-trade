"""PTLC N-PORT and N-CEN. Disclosed positions and brokerage, never performance."""

from collections import Counter
from decimal import Decimal as D
from xml.etree import ElementTree as ET

from .sources import require

CIK = "0001616668"
SERIES = "S000048689"
CLASS = "C000153418"


def amount(v):
    return str(v.quantize(D(".01")))


def ratio(num, denom, scale=100):
    require(denom > 0, "missing denominator")
    return str(round(D(scale) * num / denom, 6))


def get(row, tag):
    nodes = row.findall("{*}" + tag)
    require(len(nodes) == 1 and nodes[0].text, f"missing or duplicate {tag}")
    return nodes[0].text


def category(row, value):
    """Distinguish collateral investments and warrants from free cash and ordinary stock."""
    name = get(row, "assetCat")
    cash = row.find("{*}securityLending/{*}cashCollateralCondition")
    derivative = row.find("{*}derivativeInfo")
    require((derivative is not None) == (name == "DE"), "review derivative classification")
    if cash is not None:
        require(
            name == "STIV"
            and cash.get("isCashCollateral") == "Y"
            and D(cash.get("cashCollateralVal")) == value,
            "ambiguous collateral position",
        )
        return "reinvested_cash_collateral"
    if name == "DBT":
        require(
            get(row, "issuerCat") == "UST" and get(row, "title") == "United States Treasury Bill",
            "other debt needs a separate category",
        )
        return "treasury_bill"
    if name == "DE":
        option = derivative.find("{*}optionSwaptionWarrantDeriv")
        require(
            option is not None
            and option.get("derivCat") == "WAR"
            and get(option, "writtenOrPur") == "Purchased",
            "review unrecognized derivative",
        )
        return "purchased_warrant"
    require(name in {"EC", "STIV"}, "review unrecognized instrument")
    return {"EC": "common_equity", "STIV": "other_short_term"}[name]


def quarter(path, period):
    root = ET.fromstring(path.read_bytes())
    gen = root.find(".//{*}genInfo")
    info = root.find(".//{*}fundInfo")
    cl = root.find(".//{*}seriesClassInfo")
    require(
        root.findtext(".//{*}submissionType") == "NPORT-P"
        and get(gen, "regCik") == CIK
        and get(gen, "seriesId") == SERIES
        and get(cl, "seriesId") == SERIES
        and get(cl, "classId") == CLASS
        and get(gen, "repPdDate") == period,
        "unexpected filing, class, amendment, or report date",
    )
    assets, liabilities, nav = [D(get(info, k)) for k in ("totAssets", "totLiabs", "netAssets")]
    require(nav > 0 and assets - liabilities == nav, "fund balance sheet")
    payables = [D(x.text) for x in info if x.tag.split("}")[-1].startswith("amtPay")]
    require(len(payables) == 8 and all(x == 0 for x in payables), "review borrowing")
    tally = Counter()
    values = Counter()
    lent = D(0)
    for row in root.findall(".//{*}invstOrSec"):
        v = D(get(row, "valUSD"))
        require(get(row, "curCd") == "USD" and v >= 0, "review currency, shorts and valuation")
        require(
            abs(D(get(row, "pctVal")) - v * 100 / nav) <= D("0.00000000005"),
            "reported weight does not reconcile",
        )
        key = category(row, v)
        tally[key] += 1
        values[key] += v
        loan = row.find("{*}securityLending/{*}loanByFundCondition")
        if loan is not None:
            require(loan.get("isLoanByFund") == "Y" and D(loan.get("loanVal")) >= 0, "loan flag")
            lent += D(loan.get("loanVal"))
    reported = sum(D(x.get("aggrVal")) for x in info.findall(".//{*}borrower"))
    require(reported == lent and lent > 0, "borrowers do not reconcile to positions")
    total = sum(values.values())
    collateral = values["reinvested_cash_collateral"]
    require(total <= assets and 0 < collateral <= liabilities, "review collateral accounting")
    return {
        "rows": sum(tally.values()),
        "values": {
            k: {"rows": n, "usd": amount(values[k]), "pct_nav": ratio(values[k], nav)}
            for k, n in tally.items()
        },
        "net_assets_usd": amount(nav),
        "other_assets_usd": amount(assets - total),
        "liabilities_usd": amount(liabilities),
        "positions_pct_nav": ratio(total, nav),
        "net_other_assets_pct_nav": ratio(nav - total, nav),
        "positions_ex_collateral_pct_nav": ratio(total - collateral, nav),
        "on_loan_usd": amount(lent),
        "sum_of_eight_amtPay_fields_usd": amount(sum(payables)),
    }


def brokerage(total, gross, assets, other):
    """Preserve conflicting cross-form figures even when economically immaterial."""
    require(
        len(gross) in range(1, 11) and min(gross) >= 0 and min(total, other) >= 0, "broker amounts"
    )
    return {
        "net_assets_monthly_average_usd": amount(assets),
        "reported_usd": amount(total),
        "brokers": len(gross),
        "sum_named_usd": amount(sum(gross)),
        "reported_minus_named_usd": amount(total - sum(gross)),
        "sai_usd": amount(other),
        "reported_minus_sai_usd": amount(total - other),
        "agrees_with_named_to_half_dollar": abs(total - sum(gross)) <= D("0.50"),
        "agrees_with_sai_to_half_dollar": abs(total - other) <= D("0.50"),
        "reported_bp_assets": ratio(total, assets, 10000),
    }


def ncen(path, label, comparison):
    root = ET.fromstring(path.read_bytes())
    require(
        root.findtext(".//{*}submissionType") == ("N-CEN/A" if label.endswith("a") else "N-CEN")
        and root.findtext(".//{*}issuerCredentials/{*}cik") == CIK
        and root.find(".//{*}generalInfo").get("reportEndingPeriod") == f"{label[:4]}-04-30",
        "wrong N-CEN form, period or sponsor",
    )
    rows = [
        r
        for r in root.findall(".//{*}managementInvestmentQuestion")
        if r.findtext("{*}mgmtInvSeriesId") == SERIES
    ]
    require(len(rows) == 1, "missing or duplicate PTLC")
    rec = rows[0]
    return brokerage(
        D(get(rec, "aggregateCommission")),
        [D(r.text) for r in rec.findall(".//{*}grossCommission")],
        D(get(rec, "mnthlyAvgNetAssets")),
        D(comparison),
    )
