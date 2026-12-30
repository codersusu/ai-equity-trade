"""U.S. Treasury bill auctions, quotation units and calendar liquidity. No portfolio simulation."""

from __future__ import annotations

import csv
import json
from bisect import bisect_right
from collections import Counter
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from itertools import pairwise
from statistics import median

from pypdf import PdfReader

from .history import session_dates
from .sources import BILL_PDFS, require

TERMS = ("4-Week", "13-Week")
YEARS = range(2012, 2021)
iso = date.fromisoformat


def auction_price(rate_pct, days):
    """Price per $100 face, with rate quoted in annual percent and actual days over 360."""
    require(isinstance(days, int) and days > 0 and rate_pct.is_finite(), "invalid bill inputs")
    return (Decimal(100) - rate_pct * days / 360).quantize(
        Decimal("0.000001"), rounding=ROUND_HALF_UP
    )


def read_page(page, first, last):
    rows = page["data"]
    meta = page["meta"]
    require(rows and meta["total-pages"] == 1 and meta["total-count"] == len(rows), "check paging")
    require(
        all(r["security_type"] == "Bill" and first <= iso(r["auction_date"]) <= last for r in rows),
        "wrong auction period",
    )
    return rows


def check_fields(row):
    """Reopenings must be measured from current issue, never original issue."""
    notice, auction, issue, maturity = (
        iso(row[k]) for k in ("announcemt_date", "auction_date", "issue_date", "maturity_date")
    )
    require(notice <= auction < issue < maturity, "incorrect chronology")
    days = (maturity - issue).days
    require(
        row["security_term_day_month"] == f"{days}-Day"
        and row["security_term"] == row["security_term_week_year"] in TERMS,
        "review term",
    )
    require(
        row["reopening"] == "Yes" and iso(row["original_issue_date"]) < issue,
        "review original issue",
    )
    require(
        row["cash_management_bill_cmb"] == "No" and row["auction_format"] == "Single-Price",
        "check type",
    )
    require(row["min_bid_amt"] == row["multiples_to_bid"] == "100", "bid increment changed")
    require(
        auction_price(Decimal(row["high_discnt_rate"]), days)
        == Decimal(row["price_per100"])
        == Decimal(row["high_price"]),
        "bill price mismatch",
    )


def release_text(path):
    reader = PdfReader(path)
    require(len(reader.pages) == 1, "review Treasury release length")
    return " ".join(reader.pages[0].extract_text().split())


def check_releases(row, notice, result):
    def pretty(field):
        return iso(row[field]).strftime("%B %d, %Y")

    for s in (notice, result):
        require(
            f"Term and Type of Security {row['security_term_day_month']} Bill" in s
            and f"CUSIP Number {row['cusip']}" in s,
            "incorrect offering",
        )
        require(
            f"Issue Date {pretty('issue_date')} Maturity Date {pretty('maturity_date')}" in s,
            "incorrect current issue or maturity",
        )
    close = datetime.strptime(row["closing_time_noncomp"], "%I:%M %p")
    deadline = "12:00 Noon" if close.hour == 12 else close.strftime("%I:%M a.m.").lstrip("0")
    require(
        f"Noncompetitive Closing Time {deadline} ET" in notice
        and "Minimum Bid Amount and Multiples $100" in notice,
        "review bid deadline or denomination",
    )
    require(
        pretty("announcemt_date") in notice
        and f"Auction Date {pretty('auction_date')}" in notice
        and f"Security Description {row['security_term']} Bill" in notice,
        "review announcement dates or type",
    )
    require(
        pretty("auction_date") in result
        and "TREASURY AUCTION RESULTS" in result
        and f"Price {row['price_per100']}" in result
        and f"High Rate 1 {Decimal(row['high_discnt_rate']):.3f}%" in result,
        "review auction results",
    )


def crosscheck(paths, selected):
    names = set(BILL_PDFS)
    confirmed = 0
    for row in selected:
        a, b = (
            row[k].removesuffix(".pdf")
            for k in ("pdf_filenm_announcemt", "pdf_filenm_comp_results")
        )
        if a not in names and b not in names:
            continue
        require(a in names and b in names, "incomplete release pair")
        check_releases(row, release_text(paths[f"bill_{a}"]), release_text(paths[f"bill_{b}"]))
        names.remove(a)
        names.remove(b)
        confirmed += 1
    require(not names, "release not matched")
    return confirmed


def quote_series(paths):
    quotes = {term: {} for term in TERMS}
    for year in YEARS:
        path = paths["bill" if year == 2019 else f"bill_{year}"]
        with path.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                d = datetime.strptime(r["Date"], "%m/%d/%Y").date()
                for term, series in quotes.items():
                    value = Decimal(r[f"{term.split('-')[0]} WEEKS BANK DISCOUNT"])
                    require(
                        d.year == year and d not in series and value.is_finite(),
                        "missing or invalid market quote",
                    )
                    series[d] = value
    return quotes


def auction_summary(records, quotes):
    gaps = {}
    ndays, cutoffs, lags = Counter(), Counter(), Counter()
    for r in records:
        day = iso(r["auction_date"])
        issue = iso(r["issue_date"])
        require(
            day not in gaps and day in quotes, "duplicate auction date for term or missing quote"
        )
        gaps[day] = abs(quotes[day] - Decimal(r["high_discnt_rate"])) * 100
        ndays[str((iso(r["maturity_date"]) - issue).days)] += 1
        cutoffs[r["closing_time_noncomp"]] += 1
        lags[str((issue - day).days)] += 1
    return {
        "auctions": len(records),
        "tenor_days": dict(ndays),
        "noncompetitive_close_et": dict(cutoffs),
        "auction_to_issue_days": dict(lags),
        "secondary_market_discount_quote_different": sum(g != 0 for g in gaps.values()),
        "median_abs_quote_difference_bp": str(median(gaps.values()).normalize()),
        "max_abs_quote_difference_bp": format(max(gaps.values()), "f"),
        "largest_difference_dates": sorted(
            str(d) for d, x in gaps.items() if x == max(gaps.values())
        ),
    }


def month_checks(sessions, records, years):
    """Independent snapshots. First auction strictly AFTER month end, with no sale before maturity.

    This is an ex-post ceiling on availability. Some auctions were announced after the
    review. Neither booking at the assumed time nor immediate use of cash is implied.
    """
    require(sessions and sessions == sorted(set(sessions)), "bad session order")
    offers = {iso(r["auction_date"]): r for r in records}
    dates = sorted(offers)
    require(len(offers) == len(records), "multiple auctions on a day")
    ends = [(d, e) for d, e in pairwise(sessions) if (d.year, d.month) != (e.year, e.month)]
    waits = []
    before = on = after = announced = 0
    for (d, _), (next_close, next_trade) in pairwise(ends):
        if d.year not in years:
            continue
        where = bisect_right(dates, d)
        require(where < len(dates) and dates[where] < next_close, "auction coverage")
        r = offers[dates[where]]
        mat = iso(r["maturity_date"])
        announced += int(iso(r["announcemt_date"]) <= d)
        waits.append((mat - next_close).days)
        before += int(mat < next_trade)
        on += int(mat == next_trade)
        after += int(mat > next_trade)
    require(len(waits) == len(years) * 12, "missing month end or next trading day")
    return {
        "observations": len(waits),
        "announcement_dated_by_initial_close": announced,
        "maturity_minus_next_month_end_days_min_median_max": [
            min(waits),
            median(waits),
            max(waits),
        ],
        "maturity_vs_first_session_after_next_month_end": {
            "before": before,
            "same_day": on,
            "after": after,
        },
    }


def audit(paths):
    raw = []
    for year in YEARS:
        raw.extend(
            read_page(
                json.loads(paths[f"bill_auctions_{year}"].read_bytes()),
                date(year, 1, 1),
                date(year, 12, 31),
            )
        )
    extra = read_page(
        json.loads(paths["bill_auctions_2021_jan"].read_bytes()),
        date(2021, 1, 1),
        date(2021, 1, 31),
    )
    chosen = [r for r in raw if r["security_term"] in TERMS]
    neighbors = [r for r in extra if r["security_term"] in TERMS]
    for r in chosen + neighbors:
        check_fields(r)
    require(len({(r["cusip"], r["issue_date"]) for r in chosen}) == len(chosen), "duplicate offer")
    sessions = session_dates(paths["cal_XNYS"])
    quotes = quote_series(paths)
    sample = {
        "all_bills_2012_2020": len(raw),
        "selected_4w_and_13w": len(chosen),
        "distinct_security_ids": len({r["cusip"] for r in chosen}),
        "extra_bills_jan2021_for_boundary": len(extra),
        "verified_announcement_result_pairs": crosscheck(paths, chosen),
        "same_day_notices": sorted(
            r["auction_date"] for r in chosen if r["auction_date"] == r["announcemt_date"]
        ),
    }
    for term in TERMS:
        records = [r for r in chosen if r["security_term"] == term]
        extra_term = [r for r in neighbors if r["security_term"] == term]
        sample[term] = {
            "full": auction_summary(records, quotes[term]),
            "year_2019": auction_summary(
                [r for r in records if iso(r["auction_date"]).year == 2019], quotes[term]
            ),
            "month_ends_2012_2020": month_checks(sessions, records + extra_term, YEARS),
            "month_ends_2019": month_checks(sessions, records + extra_term, [2019]),
        }
    return sample
