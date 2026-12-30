from datetime import date
from decimal import Decimal as D
from unittest import TestCase

from audit import history


class CoverageTests(TestCase):
    def setUp(self):
        self.days = [date(2019, 1, n) for n in (2, 3, 4, 7, 8)]
        self.rows = [
            (self.days[0], D("0.99"), D(1), D(1)),
            (self.days[2], D("0.99"), D(1), D(100)),
            (date(2050, 12, 31), D(1), D(1), D(0)),
        ]

    def test_map_through_date(self):
        old, current = self.days[2], self.days[-1]
        audit = history.map_gaps(
            self.days, {self.days[0], current}, [(self.days[0], "X"), (old, "Z"), (current, "X")]
        )
        self.assertEqual(audit["by_mapped_symbol"]["Z"], {"expected": 2, "missing": 2})
        self.assertEqual(audit["by_mapped_symbol"]["X"], {"expected": 3, "missing": 1})
        with self.assertRaises(ValueError):
            history.map_gaps(self.days, {current}, [(self.days[0], "X"), (old, "Z")])

    def test_calendar_not_observed_rows(self):
        announced, _, unpriced = history.extract_events(self.days, {}, self.rows)
        self.assertEqual(announced, {self.days[3]: D(1)})
        self.assertEqual(unpriced, 1)

    def test_unmatched_and_compound_events(self):
        with self.assertRaises(ValueError):
            history.extract_events(self.days, {self.days[2]: D(99)}, self.rows)
        self.rows[-1] = (date(2050, 12, 31), D(1), D(2), D(0))
        with self.assertRaises(ValueError):
            history.extract_events(self.days, {}, self.rows)

    def test_thresholds_are_inclusive(self):
        k = self.days[2]
        diag = history.differences({k: D("1.005")}, {k: D(1)})
        self.assertEqual(diag["at_least_threshold_usd"]["0.005"], 1)
        with self.assertRaises(ValueError):
            history.differences({k: D(1)}, {self.days[3]: D(1)})

    def test_payment_sequence_flag_never_invents_credit(self):
        a, b, c = self.days[:3]
        self.assertIsNone(history.payment_check(a, b, c))
        for args in [(a, b, a), (c, b, c)]:
            check = history.payment_check(*args)
            self.assertEqual(check["status"], "quarantined")
            self.assertIsNone(check["cash_available_at"])

    def test_apple_different_date_formats(self):
        self.assertEqual(history.apple_date("Oct 7, 2019*"), history.apple_date("October 7, 2019"))
