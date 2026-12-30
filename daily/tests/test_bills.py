from datetime import date, timedelta
from decimal import Decimal
from itertools import pairwise
from unittest import TestCase

from audit import bills


class AuctionTests(TestCase):
    def setUp(self):
        self.offer = {
            "security_type": "Bill",
            "auction_format": "Single-Price",
            "security_term": "13-Week",
            "security_term_week_year": "13-Week",
            "security_term_day_month": "91-Day",
            "cash_management_bill_cmb": "No",
            "announcemt_date": "2019-01-10",
            "auction_date": "2019-01-14",
            "original_issue_date": "2018-10-18",
            "issue_date": "2019-01-17",
            "maturity_date": "2019-04-18",
            "reopening": "Yes",
            "high_discnt_rate": "2.405000",
            "price_per100": "99.392069",
            "high_price": "99.392069",
            "min_bid_amt": "100",
            "multiples_to_bid": "100",
            "closing_time_noncomp": "11:00 AM",
            "cusip": "EXAMPLE",
        }

    def test_bill_price_units_and_increment(self):
        self.assertEqual(bills.auction_price(Decimal("2.405"), 91), Decimal("99.392069"))
        self.assertEqual(bills.auction_price(Decimal(0), 28), Decimal(100))
        self.assertEqual(bills.auction_price(Decimal("0.145"), 182) * 10, Decimal("999.266940"))
        bills.check_fields(self.offer)
        for k, v in [
            ("price_per100", "99.392068"),
            ("min_bid_amt", "1000"),
            ("security_term_day_month", "90-Day"),
            ("issue_date", "2018-10-18"),
            ("announcemt_date", "2019-01-15"),
        ]:
            with self.assertRaises(ValueError):
                bills.check_fields({**self.offer, k: v})

    def test_page_and_bounds(self):
        first, last = date(2019, 1, 1), date(2019, 12, 31)
        page = {"meta": {"total-pages": 1, "total-count": 1}, "data": [self.offer]}
        self.assertEqual(bills.read_page(page, first, last), [self.offer])
        with self.assertRaises(ValueError):
            bills.read_page(page, first, date(2019, 1, 13))
        for key in ["total-pages", "total-count"]:
            with self.assertRaises(ValueError):
                bills.read_page({**page, "meta": {**page["meta"], key: 2}}, first, last)

    def test_secondary_market_is_a_separate_quote(self):
        rates = {date(2019, 1, 14): Decimal("2.41")}
        a = bills.auction_summary([self.offer], rates)
        self.assertEqual(a["median_abs_quote_difference_bp"], "0.5")
        self.assertEqual(a["auction_to_issue_days"], {"3": 1})
        with self.assertRaises(ValueError):
            bills.auction_summary([self.offer, self.offer], rates)
        with self.assertRaises(ValueError):
            bills.auction_summary([self.offer], {})

    def test_release_checks(self):
        common = "Term and Type of Security 91-Day Bill CUSIP Number EXAMPLE Issue Date January 17, 2019 Maturity Date April 18, 2019 "
        ann = (
            common
            + "January 10, 2019 Auction Date January 14, 2019 Security Description 13-Week Bill Minimum Bid Amount and Multiples $100 Noncompetitive Closing Time 11:00 a.m. ET"
        )
        result = (
            common + "January 14, 2019 TREASURY AUCTION RESULTS Price 99.392069 High Rate 1 2.405%"
        )
        bills.check_releases(self.offer, ann, result)
        with self.assertRaises(ValueError):
            bills.check_releases(self.offer, ann.replace("11:00 a.m.", "12:00 Noon"), result)
        with self.assertRaises(ValueError):
            bills.check_releases(self.offer, ann, result.replace("99.392069", "99.392068"))

    def test_month_ends_ignore_expired_auction_and_distinguish_maturity_day(self):
        start = date(2018, 12, 24)
        days = [d for i in range(410) if (d := start + timedelta(days=i)).weekday() < 5]
        pairs = [(d, e) for d, e in pairwise(days) if d.month != e.month]
        rows = []
        for i, ((d, first), (end, deadline)) in enumerate(pairwise(pairs)):
            if d.year != 2019:
                continue
            due = deadline + timedelta(days=(i % 3) - 1)
            rows.extend(
                [
                    {"announcemt_date": str(d), "auction_date": str(d), "maturity_date": str(end)},
                    {
                        "announcemt_date": str(first),
                        "auction_date": str(first),
                        "maturity_date": str(due),
                    },
                ]
            )
        r = bills.month_checks(days, rows, [2019])
        self.assertEqual(r["observations"], 12)
        self.assertEqual(r["announcement_dated_by_initial_close"], 0)
        self.assertEqual(
            r["maturity_vs_first_session_after_next_month_end"],
            {"before": 4, "same_day": 4, "after": 4},
        )
        with self.assertRaises(ValueError):
            bills.month_checks(days, rows[:-1], [2019])
        with self.assertRaises(ValueError):
            bills.month_checks(days, rows + rows[:1], [2019])
