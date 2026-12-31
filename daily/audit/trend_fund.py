"""PTLC's successive disclosures, not a reconstruction of its signals or returns."""

import json
import re
from datetime import date
from xml.etree import ElementTree as ET

from . import trend_positions as tp
from .filings import accepted
from .fund_benchmarks import directory
from .fund_units import content
from .sources import PTLC_FILINGS, ROOT, digest, require

PLAN = ROOT / "spec" / "trend_fund.json"
ANNUALS = ("2016", "2017", "2018", "2018a", "2019", "2020", "2021")
# Plain-language dates in shareholder reports. Check them against the local text.
# A dated exposure change is not a transaction timestamp or a forecast.
CHANGES = {
    2016: (
        ("August 27, 2015", "100% T-Bills"),
        ("October 29, 2015", "100% Equities"),
        ("January 8, 2016", "100% T-Bills"),
        ("March 18, 2016", "100% Equities"),
    ),
    2017: (),
    2018: (),
    2019: (("October 30, 2018", "100% T-Bills"), ("February 20, 2019", "100% Equities")),
    2020: (("March 12, 2020", "50% T-Bills / 50% Equities"), ("March 13, 2020", "100% T-Bills")),
    2021: (("June 2, 2020", "Equity"),),
}


def between(text, first, last):
    _, sep, rest = text.partition(first)
    block, stop, _ = rest.partition(last)
    require(sep and stop, f"missing bounds near {first}")
    return block


def disclosure(paths, key):
    path = paths[key + "_index"]
    text = content(path)
    ts = accepted(path, PTLC_FILINGS[key][0])
    require(all(x in text for x in (tp.SERIES, tp.CLASS, "PTLC")), "wrong PTLC filing")
    dt = date.fromisoformat(between(text, "Filing Date ", " Accepted "))
    require(ts.date() <= dt <= date(2021, 12, 31), "unexpected filing time")
    return {"accepted_et": ts.isoformat(), "filed": str(dt), "form": between(text, "Form ", " - ")}


def special(text):
    return (
        "Special Indicator." in text and "20% above or 20% below its 200-day moving average" in text
    )


def prospectus(text, day):
    for token in (
        "PTLC",
        "total return",
        "200-day moving average",
        "five consecutive business days",
        "five business days earlier",
        "T-Bill Indicator",
        "second business",
    ):
        require(token.lower() in text.lower(), f"missing {token} in {day}")
    old = day < "2017-11-01"
    require(("Wilshire Large-Cap" if old else "S&P 500") in text, "unexpected reference")
    if day == "2017-11-01":
        require(
            "Effective November 1, 2017, the S&P 500 replaced the Wilshire" in text,
            "review reference-index switch",
        )

    def charge(label):
        matches = re.findall(label + r"\s+(?:1 )?(\d+\.\d+)\s*%", text)
        require(len(matches) == 1, "summary expense fields")
        return matches[0]

    turns = re.findall(r"turnover rate was (\d+)\s*%", text)
    require(len(turns) == int(day > "2015-06-11"), "missing or ambiguous turnover")
    return {
        "equity_reference": "Wilshire US Large-Cap" if old else "S&P 500",
        "management_fee_pct": charge("Management Fees?"),
        "table_total_pct": charge("Total Annual Fund Operating Expenses"),
        "reports_first_business_day_close": "at the close of business on the first business day"
        in text,
        "special_indicator_in_summary": special(text),
        "trailing_turnover_pct": int(turns[0]) if turns else None,
    }


def switches(text, year):
    if year < 2019:
        marker = "750 ETF" if year < 2018 else "US Large Cap ETF"
        block = between(
            text,
            {
                2016: "There were four times since inception",
                2017: "The Trendpilot",
                2018: "the base index from Wilshire",
            }[year],
            "450 ETF" if year < 2018 else "US Mid Cap ETF",
        )
        if year != 2016:
            require(
                marker in block and "100% equities during this period." in block, "equity scope"
            )
    else:
        block = between(text, "PTLC EXPOSURE CHANGES", "US Mid Cap ETF")
    out = {}
    for stamp, target in CHANGES[year]:
        _, found, block = block.partition(stamp)
        require(found and target in block[:105], "missing exposure-change line")
        out[stamp] = target
    return out


def highlights(text, year):
    fund = "750 ETF" if year < 2018 else "US Large Cap ETF"
    start = fund + " financial highlights for a capital share"
    section = between(text.lower(), start.lower(), "the accompanying notes")
    require("impact of in-kind transactions" in section, "in-kind note")
    years = list(map(int, re.findall(r"april 30, (20\d\d)", section.split("net asset value")[0])))
    costs = between(section, "expenses to average net assets", "net investment")
    turnover = section.split("portfolio turnover rate", 1)[1]
    expenses = re.findall(r"(\d+\.\d+)\s*%", costs)
    volumes = list(map(int, re.findall(r"(\d+)\s*%", turnover)))
    require(years == list(range(year, max(2015, year - 5), -1)), "unexpected year labels")
    return {
        str(y): {"expense_pct": fee, "turnover_pct": vol}
        for y, fee, vol in zip(years, expenses, volumes, strict=True)
    }


def purchases(text, period):
    """Match the printed column names, never infer sales from holdings changes."""
    stamp = date.fromisoformat(period)
    label = ("April 30, " if stamp.month == 4 else "October 31, ") + str(stamp.year)
    start = f"ended {label}, the aggregate purchases and sales"
    _, sep, note = text.partition(start)
    require(
        sep and "excluding short-term securities and in-kind transactions" in note[:200],
        "purchase period or scope",
    )
    early = period == "2018-10-31"
    left, right = ("US Large Cap ETF", "US Mid Cap ETF") if early else ("PTLC", "PTMC")

    def dollars(section):
        cells = between(section, left, right)
        fields = re.findall(r"\$ (\(?[\d,]+(?: \))?|—)", cells)
        return [int(fs.replace(",", "").strip("() ")) if fs != "—" else 0 for fs in fields]

    regular = dollars(note)
    if period == "2021-04-30":
        require(
            len(regular) == 6 and "In-Kind Sales U.S. Government Purchases" in note[:425],
            "review joint transaction table",
        )
        government = regular[4:]
        in_kind = regular[2:4]
        regular = regular[:2]
    else:
        _, head, part = note.partition(f"ended {label}, in-kind transactions associated")
        require(head, "in-kind table period")
        in_kind = dollars(part)
        if period == "2020-04-30":
            government = dollars(
                part.split("long-term purchases and sales of U.S. Government Securities")[1]
            )
        elif period == "2020-10-31":
            separate = between(
                part,
                "long-term purchases and sales of U.S. Government Securities",
                "During the fiscal year",
            )
            require(
                "PTLC" not in separate and "PWS" in separate and "PTBD" in separate,
                "government list",
            )
            government = [None, None]  # Omitted is not a reported zero.
        else:
            require(
                "there were no long-term purchases or sales of U.S. Government Securities" in part,
                "government disclosure unknown",
            )
            government = [0, 0]
    require(len(regular) == len(in_kind) == len(government) == 2, "uncertain purchases and sales")
    # Magnitudes. Some in-kind entries are printed in parentheses.
    labels = (
        "purchases_usd",
        "sales_usd",
        "in_kind_in_usd",
        "in_kind_out_usd",
        "government_in_usd",
        "government_out_usd",
    )
    values = dict(zip(labels, regular + in_kind + government, strict=True))
    statement = text.lower().split("statements of operations for the ")[1]
    require(
        label.lower() in statement[:64]
        and statement[:295].index("us large") < statement[:295].index("us mid"),
        "wrong first column in operations",
    )
    gain = int(re.search(r"in-kind redemptions ([\d,]+)", statement[:1300])[1].replace(",", ""))
    result = {
        "paid_or_received_magnitudes": values,
        "in_kind_gain_in_operations_usd": gain,
        "gain_above_in_kind_sales_magnitude": gain > in_kind[1],
    }
    if stamp.month == 4:
        gains_note = between(text, "resulting from in-kind redemptions", "PTMC")
        result["in_kind_gain_in_tax_note_usd"] = int(
            re.search(r"PTLC \$ ([\d,]+)", gains_note)[1].replace(",", "")
        )
    return result


def compare_interim(first, full):
    early = first["paid_or_received_magnitudes"]
    late = full["paid_or_received_magnitudes"]
    require(early.keys() == late.keys(), "different transaction categories")
    return {
        "not_comparable": [k for k in early if early[k] is None or late[k] is None],
        "interim_above_annual_usd": {
            k: x - late[k]
            for k, x in early.items()
            if x is not None and late[k] is not None and x > late[k]
        },
    }


def interim(paths, index, annuals):
    spec = ROOT / "spec" / "trend_fund_recheck.json"
    plan = json.loads(spec.read_bytes())
    reports = {}
    for year, acc in zip(range(2018, 2021), plan["sources"], strict=True):
        key = f"pt_half{year}"
        meta = index[key]
        require(
            PTLC_FILINGS[key][0] == acc
            and meta["form"] == "N-CSRS"
            and meta["filed"] < index[f"pt_ann{year + 1}"]["filed"],
            "unexpected half-year report",
        )
        text = content(paths[key])
        summary = between(
            text.lower(), "us large cap etf financial highlights", "the accompanying notes"
        )
        require(
            f"october 31, {year}" in summary[:220]
            and "not annualized" in summary
            and "impact of in-kind transactions" in summary,
            "interim turnover scope",
        )
        row = summary.split("portfolio turnover rate")[1][:92]
        turn = int(re.search(r"(\d+) *%", row)[1])
        amounts = purchases(text, f"{year}-10-31")
        reports[str(year + 1)] = {
            "as_of": f"{year}-10-31",
            "unannualized_turnover_pct": turn,
            "transaction_note": amounts,
            **compare_interim(amounts, annuals[str(year + 1)]["transaction_note"]),
        }
    return {"spec_sha256": digest(spec), "by_fiscal_year": reports}


def annual(text, label):
    year = int(label[:4])
    result = {
        "changes_reported": switches(text, year),
        "financial_highlights": highlights(text, year),
    }
    if year in (2019, 2020, 2021):
        result["transaction_note"] = purchases(text, f"{year}-04-30")
    if year == 2020:
        require(
            "Collateral Received For Securities Loaned" in text and "748,680,000" in text,
            "missing securities loan collateral note",
        )
    return result


def sai(text, year):
    table = between(
        text,
        "Aggregate Brokerage Commissions for the Fiscal Year Ended April 30,",
        "Pacer Trendpilot US Mid Cap ETF",
    )
    head, _, row = table.partition("Pacer Trendpilot US Large Cap ETF")
    years = list(map(int, re.findall(r"20\d\d", head)))
    require(years == [year, year - 1, year - 2], "wrong SAI years")
    total = [int(x.replace(",", "")) for x in re.findall(r"\$([\d,]+)", row)]
    return dict(zip(map(str, years), total, strict=True))


def merge_columns(tables):
    out = {}
    for table in tables:
        for year, row in table.items():
            require(out.setdefault(year, row) == row, f"revised historical column {year}")
    return out


def trnd(paths):
    for name, tokens in {
        "pt_rbs2010": (
            "TRND",
            "US Large Cap",
            "Royal Bank of Scotland N.V.",
            "unsecured and unsubordinated",
        ),
        "pt_rbs2012b": (
            "TRND",
            "December 10, 2012",
            "assumed the obligations",
            "became the issuer",
        ),
        "pt_trnd_6k": ("elected to redeem", "TRND", "on or about July 7, 2015"),
        "pt_trnd2019": ("Trading Symbol: TRND", "Fund of Funds ETF", "May 1, 2019"),
    }.items():
        text = content(paths[name])
        require(all(s in text for s in tokens), "review TRND identity " + name)
    doc = ET.fromstring(paths["pt_rbs162"].read_bytes())
    require(
        doc.findtext("issuer/cik") == "897878"
        and "RBS US Large Cap Trendpilot" in doc.findtext("descriptionClassSecurity")
        and doc.findtext("ruleProvision") == "17 CFR 240.12d2-2(a)(1)"
        and doc.findtext("signatureData/signatureDate") == "2015-07-09",
        "RBS Form 25",
    )
    rows = directory(paths, 2019)
    found = rows["C000209866"]
    require(
        found["Class Ticker"] == "TRND"
        and found["Series ID"] == "S000064824"
        and rows[tp.CLASS]["Class Ticker"] == "PTLC"
        and found["CIK Number"] == tp.CIK,
        "later fund identity",
    )
    return {
        "original_note_issuer_cik": "0000897878",
        "obligations_assumed_by_cik": "0000729153",
        "redeem_announcement": "2015-06-23",
        "payment_confirmed": False,
        "form25_issuer_cik": "0000897878",
        "later_etf_series": found["Series ID"],
    }


def audit(paths):
    spec = json.loads(PLAN.read_bytes())
    require(
        (spec["sec_registrant"], spec["series"], spec["class"]) == (tp.CIK, tp.SERIES, tp.CLASS),
        "different product",
    )
    index = {k: disclosure(paths, k) for k in PTLC_FILINGS}
    years = {y: annual(content(paths["pt_ann" + y]), y) for y in ANNUALS}
    require(years["2018"] == years["2018a"], "check amended financial highlights")
    reported = merge_columns(r["financial_highlights"] for r in years.values())
    summaries = {}
    quarters = {}
    for key, meta in index.items():
        filed = meta["filed"]
        if key.startswith("pt_k"):
            require(
                meta["form"] == "497K" and date.fromisoformat(key[4:]).isoformat() == filed, "497K"
            )
            row = prospectus(content(paths[key]), filed)
            if filed[:4] != "2015":
                require(
                    row["trailing_turnover_pct"] == reported[filed[:4]]["turnover_pct"],
                    "summary vs annual turnover",
                )
            summaries[filed] = row
        elif key.startswith("pt_q"):
            period = date.fromisoformat(key[4:])
            lag = (date.fromisoformat(filed) - period).days
            require(lag > 0 and meta["form"] == "NPORT-P", "quarter filing date")
            quarters[str(period)] = {"filed_lag_days": lag, **tp.quarter(paths[key], str(period))}
    require(len(summaries) == 8 and len(quarters) == 9, "incomplete series")
    require(
        special(content(paths["pt_s20201015"]))
        and not summaries["2020-08-31"]["special_indicator_in_summary"]
        and summaries["2021-08-31"]["special_indicator_in_summary"],
        "check October 2020 supplement",
    )
    commissions = merge_columns(sai(content(paths[f"pt_sai{y}"]), y) for y in range(2019, 2022))
    ncen = {
        key: tp.ncen(paths["pt_nc" + key], key, commissions[key[:4]])
        for key in ("2019", "2020", "2020a", "2021")
    }
    require(
        index["pt_nc2019"]["form"] == "NT N-CEN" and ncen["2020"] == ncen["2020a"],
        "review N-CEN filing type or correction",
    )
    return {
        "spec_sha256": digest(PLAN),
        "disclosures": index,
        "summaries": summaries,
        "annual_reports": years,
        "interim_recheck": interim(paths, index, years),
        "nport": quarters,
        "brokerage": ncen,
        "sai_aggregate_usd": commissions,
        "separate_trnd_check": trnd(paths),
    }
