from datetime import date
from decimal import Decimal as D
from itertools import product
from unittest import TestCase

from audit import distributions as dist


class FiscalTests(TestCase):
    def setUp(self):
        self.body = (
            "SPDR Annual Report September 30, 2015 Financial highlights "
            "Selected data for a Unit outstanding throughout each year "
            "9/30/15 9/30/14 9/30/13 9/30/12 9/30/11 Net asset value, beginning of year 50 "
            "Less distributions from: Net investment income (4.01 ) (4.02) (4.03) (4.04) (4.05) "
            "Net asset value, end of year"
        )

    def test_income_vs_total(self):
        self.assertEqual(dist.distribution_table(self.body, 2015)[2015], D("4.01"))
        early = (
            "SPDR Annual Report September 30, 2000 "
            "Selected data for a SPDR outstanding during the period "
            "9/30/00 9/30/99 9/30/98 9/30/97 12/31/96 12/31/95 "
            "Net asset value, beginning of year 50 "
            "Less distributions from: Net investment income (1.11) (1.11) (1.11) (1.11) (1.11) (1.11) "
            "In excess of income (0.01) (0.02) -- -- -- -- Total distributions "
            "(1.12) (1.13) (1.11) (1.11) (1.11) (1.11) "
            "Net asset value, end of period"
        )
        self.assertEqual(dist.distribution_table(early, 2000), {1999: D("1.13"), 2000: D("1.12")})
        with self.assertRaises(ValueError):
            dist.distribution_table(early.replace("Total distributions", ""), 2000)

    def test_date_column_validation(self):
        for text in [
            self.body.replace("9/30/14", "9/30/15"),
            self.body.replace("4.02", "4.0"),
            self.body + self.body,
        ]:
            with self.assertRaises(ValueError):
                dist.distribution_table(text, 2015)
        with self.assertRaises(ValueError):
            dist.distribution_table(self.body, 2014)
        dated = self.body
        for i in range(11, 16):
            dated = dated.replace(f"9/30/{i}", f"September 30, 20{i}")
        self.assertEqual(
            dist.distribution_table(dated, 2015), dist.distribution_table(self.body, 2015)
        )
        with self.assertRaises(ValueError):
            dist.distribution_table(dated.replace("September 30, 2014", "June 30, 2014"), 2015)

    def test_index_form_type_and_dates(self):
        text = "Form N-30D/A n123 main.htm Period of Report 2012-09-30 Accepted 2013-11-15 12:03:00"
        p, a = dist.index_info(text, "n123", "main.htm", True)
        self.assertEqual(p, date(2012, 9, 30))
        self.assertEqual(a.date(), date(2013, 11, 15))
        with self.assertRaises(ValueError):
            dist.index_info(text, "n123", "main.htm", False)
        with self.assertRaises(ValueError):
            dist.index_info(text, "n124", "main.htm", True)
        with self.assertRaises(ValueError):
            dist.index_info(text + " Period of Report 2013-09-30", "n123", "main.htm", True)

    def test_fiscal_boundary(self):
        self.assertEqual(dist.fiscal_year(date(2014, 9, 30)), 2014)
        self.assertEqual(dist.fiscal_year(date(2014, 10, 1)), 2015)
        self.assertEqual(dist.fiscal_year(date(2014, 12, 31)), 2015)

    def test_extreme_factor_combinations(self):
        p, a, b = D(130), D("0.96"), D("0.98")
        low, high = dist.interval(p, a, b)
        corners = [
            p * (1 - (a + i * dist.UNIT) / (b + j * dist.UNIT))
            for i, j in product([-1, 1], repeat=2)
        ]
        self.assertEqual((low, high), (min(corners), max(corners)))
        with self.assertRaises(ValueError):
            dist.interval(p, b, a)

    def test_display_band_inclusive(self):
        center = D("1.23")
        self.assertTrue(dist.overlaps((D("1.21"), D("1.225")), center, dist.HALF_CENT))
        self.assertTrue(dist.overlaps((D("1.235"), D("1.25")), center, dist.HALF_CENT))
        self.assertFalse(dist.overlaps((D("1.21"), D("1.224999")), center, dist.HALF_CENT))
        with self.assertRaises(ValueError):
            dist.overlaps((D("1.22"), D("1.21")), center, dist.HALF_CENT)


class CalendarChecks(TestCase):
    def setUp(self):
        self.days = [
            date(2019, 12, 26),
            date(2019, 12, 27),
            date(2019, 12, 30),
            date(2019, 12, 31),
            date(2020, 1, 2),
            date(2020, 1, 3),
            date(2020, 1, 6),
        ]
        self.start, self.stop = self.days[1], self.days[-2]

    def test_calendar_boundaries_and_pending(self):
        _, fr, mo, tu, th, fr2, _ = self.days
        r = dist.pending_at_checks(self.days, {fr: tu, tu: fr2}, self.start, self.stop)
        self.assertEqual(r["daily"]["checks"], 5)
        self.assertEqual(r["daily"]["at_least_one_pending"], 4)
        self.assertEqual(r["daily"]["check_on_payment_date"], 2)
        self.assertEqual(r["daily"]["next_session_on_payment"], 2)
        self.assertEqual(r["last_session_of_iso_week"]["checks"], 2)
        self.assertEqual(r["last_session_of_iso_week"]["at_least_one_pending"], 1)
        self.assertEqual(r["last_session_of_month"]["checks"], 1)
        self.assertEqual(r["last_session_of_month"]["check_on_payment_date"], 1)
        self.assertEqual(r["last_session_of_month"]["next_session_still_before_payment"], 1)
        self.assertEqual(r["daily"]["more_than_one_pending"], 0)
        overlap = dist.pending_at_checks(self.days, {fr: th, mo: fr2}, self.start, self.stop)
        self.assertEqual(overlap["daily"]["more_than_one_pending"], 2)
        self.assertEqual(overlap["daily"]["at_least_one_pending"], 4)

    def test_no_conclusions_from_quarantined_or_truncated_inputs(self):
        bad = {self.stop: self.start}
        with self.assertRaises(ValueError):
            dist.pending_at_checks(self.days, bad, self.start, self.stop)
        with self.assertRaises(ValueError):
            dist.pending_at_checks(self.days[:-1], {self.start: self.stop}, self.start, self.stop)
