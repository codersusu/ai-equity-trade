"""Selected issuer exits. Resolve legal rights separately from cash and tradability.

Markers guard a hand-read interpretation. Dates are retrospective, not signals.
No assumed settlement, sale, conversion, exercise, collection or recovery value.
"""

import csv
from datetime import date

from lxml import html

from . import cadence, filings, identity, reorganization
from .sources import EXIT_FILINGS, MB, require

EFFECTIVE = {
    "linkedin": date(2016, 12, 8),
    "legacy_gci": date(2019, 11, 19),
    "celgene": date(2019, 11, 20),
    "cvr_termination": date(2021, 1, 1),
    "penney": date(2021, 1, 30),
    "hertz": date(2021, 6, 30),
}


def check_terms(paths):
    evidence = {
        "linkedin_8k": ("december 8, 2016", "cash in an amount equal to $196.00"),
        "linkedin_contract": (
            "upon receipt of an",
            "message",
            "as promptly as practicable after the effective time",
        ),
        "celgene_contract": ("by the exchange agent", "transfer of uncertificated shares"),
        "cvr_contract": (
            "satisfaction of all (but not less than all)",
            "december 31, 2020",
            "march 31, 2021",
            "nine dollars ($9.00) per cvr",
        ),
        "cvr_2021q3": ("contingent value rights litigation", "in june 2021, an action was filed"),
        "legacy_gci_8k": ("at 12:20 p.m. eastern time", "on november 19, 2019"),
        "gci_contract": (
            "0.5427",
            "$6.25 in cash",
            "after taking into account all shares",
            "volume weighted averages",
            "five (5) consecutive trading days",
            "three (3) trading days prior",
            "rounded down to the nearest penny",
            "a day on which shares of parent common stock are traded on the nyse",
        ),
        "gci_amendment": ("exhibit c", "the merger agreement remains unchanged"),
        "penney_8k": ("on january 30, 2021", "cancelled without consideration and have no value"),
        "hertz_rights": (
            "annex d form of rights offering procedures",
            "new york city time on [june 11], 2021",
            "exercise all or any portion",
        ),
        "hertz_quarter": (
            "final expiration date for the rights offering occurred on june 15, 2021",
        ),
        "hertz_plan": (
            "$1.53 per share of existing hertz parent interests",
            "accredited investor",
            "qualified institutional buyer",
            "shareholder subscription rights auction instead of new warrants",
            "no cash shall be distributed in lieu",
            "fractions of one-half or less",
        ),
        "hertz_order": (
            "shall not extend past eight (8) decimal places",
            "rounding principle in the plan will dictate how rounding is applied by dtc",
        ),
        "hertz_8k": ("on june 30, 2021", "each warrant is initially exercisable for one share"),
        "hertz_warrants": (
            "$13.80 per share",
            "june 30, 2051 or, if such date is not a business day",
        ),
    }
    for key, phrases in evidence.items():
        doc = html.fromstring(paths[key].read_bytes())
        text = " ".join(doc.text_content().lower().split())
        for phrase in phrases:
            require(phrase in text, f"{key}: recheck {phrase}")
    return sorted(evidence)


def clocks(paths):
    result = {}
    for key, (_, acc) in EXIT_FILINGS.items():
        path = paths[f"exit_{key}_index"]
        stamp = filings.accepted(path, acc)
        period = filings.index_date(path, acc, "Period of Report")
        row = {"period_of_report": str(period), "accepted_et": stamp.isoformat()}
        if key in EFFECTIVE:
            d = EFFECTIVE[key]
            require(period <= d <= stamp.date(), "recheck termination, report and filing")
            row["effective"] = str(d)
            row["days_until_acceptance"] = (stamp.date() - d).days
        result[key] = row
    return result


def gci_lot(n):
    """Eligible shares aggregated at one holder. Leave cash in lieu unresolved."""
    require(type(n) is int and n > 0, "positive integer holding required")
    whole, frac = divmod(n * 5427, 10000)
    return {
        "fixed_cents": n * 625,
        "successor_whole": whole,
        "fraction_in_ten_thousandths": frac,
    }


def gci_reference(paths):
    # Check market labels against separate stock-day evidence. Neither source
    # supplies the contract's NYSE VWAP series or proves the final calculation.
    day = EFFECTIVE["legacy_gci"]
    dates, _ = cadence.read_calendar(paths["cal_XNYS"])
    pos = dates.index(day)
    candidates = dates[pos - 7 : pos]
    days = {d.strftime("%Y%m%d") for d in candidates}
    rows = csv.reader(filings.read_member(paths["midas_2019q4"], "q4_2019_all.csv", 64 * MB))
    require(next(rows) == identity.HEADER, "check MIDAS layout")
    lit = identity.HEADER.index("LitTrades")
    found = [
        r[0] for r in rows if r[0] in days and r[1:3] == ["Stock", "NEWM"] and float(r[lit]) > 0
    ]
    require(found == sorted(days), "revisit definition of parent trading day")
    return [str(d) for d in candidates[:5]]


def components(n):
    """Fixed USD rights before withholding. No credit to buying power."""
    require(type(n) is int and n > 0, "bad holding")
    return {
        "legacy_gci": gci_lot(n),
        "linkedin_fixed_cents": 19600 * n,
        "celgene": {
            "fixed_cents": 5000 * n,
            "bmy_shares": n,
            "cvr": n,
            "contingent_only_if_all_milestones_cents": 900 * n,
        },
        "penney_fixed_cents": 0,
        "hertz_fixed_cents": 153 * n,
    }


def audit(paths):
    return {
        "term_checks": check_terms(paths),
        "filing_clock": clocks(paths),
        "gci_candidate_price_dates": gci_reference(paths),
        "rights_for_eligible_old_shares": {str(n): components(n) for n in (1, 10, 100)},
        "hertz_forms": reorganization.audit(paths),
    }
