"""Catch inactive funds and mandate changes before defining investable comparisons.

The name filter is a data-quality exercise. It is not a classification of investment
strategies, an ETF listing, a signal or a fund-survival estimator.
"""

import csv
from collections import Counter
from decimal import Decimal as D
from xml.etree import ElementTree as ET

from .fund_units import content
from .sources import MOMENTUM_ETFS, require

PERIODS = {
    "amom": ("2020-04-30", "2021-04-30"),
    "mtum": ("2020-07-31", "2021-07-31"),
    "pmom": ("2020-06-30",),
    "qmom": ("2020-09-30",),
    "spmo": ("2020-08-31",),
}
# Ticker labels are not keys. In 2019 two different SPVM class records coexisted.
REMOVED = {
    "C000176394": ("sw_inactive", "2018-10-26"),
    "C000170442": ("dwlv_inactive", "2019-02-28"),
    "C000180526": ("spvm_inactive", "2019-03-01"),
    "C000193920": ("pmom_inactive", "2020-08-19"),
}
USAA = {
    "C000193631": "C000210927",
    "C000193632": "C000210926",
    "C000193633": "C000210930",
    "C000193634": "C000210925",
}


def select(rows):
    by_class = {}
    for r in rows:
        if not all(token in r["Series Name"].casefold() for token in ("etf", "momentum")):
            continue
        key = r["Class ID"]
        require(key.startswith("C") and key not in by_class, "duplicate share class")
        by_class[key] = r
    return by_class


def symbols(rows):
    return {
        k: v["Class Ticker"] for k, v in rows.items() if v["Class Ticker"] not in ("", "[NULL]")
    }


def counts(rows):
    listed = symbols(rows)
    tickers = Counter(listed.values())
    return {
        "class_records": len(rows),
        "with_ticker": len(listed),
        "distinct_ticker_strings": len(tickers),
        "ticker_strings_on_multiple_records": sorted(k for k, n in tickers.items() if n > 1),
    }


def classify(start, later):
    """Follow original classes in the entire later directory, including non-momentum names."""
    old = symbols(start)
    missing = old.keys() - later.keys()
    new_labels = symbols(later)
    changed = {
        old[k]: new_labels.get(k) for k in old.keys() & later.keys() if old[k] != new_labels.get(k)
    }
    return {
        "same_class": len(old) - len(missing),
        "same_class_ticker_changed": changed,
        "absent_original_classes": len(missing),
        "absent_but_label_elsewhere": sum(old[k] in set(new_labels.values()) for k in missing),
    }


def directory(paths, year):
    with paths[f"series_{year}"].open(newline="", encoding="latin-1") as source:
        rows = {}
        for r in csv.DictReader(source):
            key = r["Class ID"]
            if not key.startswith("C"):
                continue
            require(key not in rows, "duplicate class ID")
            rows[key] = r
        return rows


def evidence(paths, initial, later):
    signed = {}
    for key, (source, day) in REMOVED.items():
        doc = ET.fromstring(paths[source].read_bytes())
        row = initial[key]
        require(
            int(doc.findtext("issuer/cik")) == int(row["CIK Number"])
            and doc.findtext("signatureData/signatureDate") == day
            and row["Series Name"].casefold() in doc.findtext("descriptionClassSecurity").casefold()
            and doc.findtext("ruleProvision") == "17 CFR 240.12d2-2(a)(2)",
            "check exchange notice and class manually",
        )
        signed[row["Class Ticker"]] = day
    # Match the stated last trading date separately from the notice signature.
    for source, tokens in {
        "sw_plan": ("SWIN", "October 19, 2018", "liquidation"),
        "invesco_plan_2018": ("SPVM", "DWLV", "February 20, 2019", "liquidation"),
        "pmom_plan": ("PMOM", "August 14, 2020", "August 19, 2020"),
        "spvm_2019_other_class": ("S000032769", "C000101128", "SPVM", "0001752724-19-205373"),
        "bemo_change": (
            "November 8, 2019",
            "BEMO ADME",
            "will no longer track an underlying index",
        ),
    }.items():
        text = content(paths[source])
        require(all(token in text for token in tokens), f"review {source}")
    consent = content(paths["usaa_reorg"])
    require(
        "Effective as of July 1, 2019" in consent and "Victory Portfolios II" in consent,
        "reorganization terms",
    )
    for old, new in USAA.items():
        a, b = initial[old], later[new]
        require(
            a["Class Ticker"] == b["Class Ticker"]
            and int(a["CIK Number"]) == 1573099
            and int(b["CIK Number"]) == 1547580
            and a["Series Name"] in consent
            and b["Series Name"] in consent,
            "USAA reorganization evidence",
        )
    return {
        "exchange_notice_signature_date_not_last_trade": signed,
        "usaa_share_reorganizations": len(USAA),
        "other_spvm_class_identified": True,
        "bemo_to_adme_mandate_change": "2019-11-08",
    }


def cohort(paths):
    files = {y: directory(paths, y) for y in range(2019, 2022)}
    initial = select(files[2019].values())
    for name, (cik, series, cl) in MOMENTUM_ETFS.items():
        r = initial[cl]
        require(
            r["Series ID"] == series
            and int(r["CIK Number"]) == cik
            and r["Class Ticker"] == name.upper(),
            "2019 ETF identity",
        )
    missing = symbols(initial).keys() - files[2021].keys()
    require(missing == REMOVED.keys() | USAA.keys(), "investigate other missing ETF classes")
    return {
        "name_screen": {str(y): counts(select(rows.values())) for y, rows in files.items()},
        "follow_coded_2019_records": {str(y): classify(initial, files[y]) for y in [2020, 2021]},
        "review_of_exceptions": evidence(paths, initial, files[2021]),
    }


def broker_stats(total, assets, brokers):
    # N-CEN names the ten largest brokers. A partial sum can be below the aggregate.
    require(
        assets > 0 and total >= 0 and 1 <= len(brokers) <= 10 and min(brokers) >= 0,
        "unexpected broker fields",
    )
    missing = total - sum(brokers)
    require(
        missing >= D("-0.50") and (len(brokers) == 10 or missing <= D("0.50")),
        "commission total outside rounding allowance",
    )
    return {
        "monthly_average_net_assets_usd": str(round(assets, 2)),
        "reported_commission_usd": str(round(total, 2)),
        "named_brokers": len(brokers),
        "reported_minus_named_usd": str(round(missing, 2)),
        "commission_bp_of_average_net_assets": str(round(total * 10000 / assets, 4)),
    }


def commission(path, name, period):
    root = ET.fromstring(path.read_bytes())
    cik, series, _ = MOMENTUM_ETFS[name]
    require(
        root.findtext(".//{*}submissionType") == "N-CEN"
        and int(root.findtext(".//{*}issuerCredentials/{*}cik")) == cik
        and root.find(".//{*}generalInfo").get("reportEndingPeriod") == period,
        "wrong N-CEN form, period or registrant",
    )
    entries = [
        q
        for q in root.findall(".//{*}managementInvestmentQuestion")
        if q.findtext("{*}mgmtInvSeriesId") == series
    ]
    require(len(entries) == 1, "missing or duplicate N-CEN series")
    rec = entries[0]
    return broker_stats(
        D(rec.findtext("{*}aggregateCommission")),
        D(rec.findtext("{*}mnthlyAvgNetAssets")),
        [D(r.text) for r in rec.findall(".//{*}grossCommission")],
    )


def audit(paths):
    return {
        **cohort(paths),
        "ncen_costs_by_reporting_end": {
            f"{sym}_{d}": commission(paths[f"ncen_{sym}_{d[:4]}"], sym, d)
            for sym, periods in PERIODS.items()
            for d in periods
        },
    }
