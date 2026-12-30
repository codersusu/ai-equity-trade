"""Arithmetic and time-ordering checks of issuer accounting, without price history."""

import json
from datetime import date
from decimal import Decimal as D
from unittest import TestCase

from audit import nav_check as n
from audit import sources
from audit.nav_boundary import hindsight_gap, replay


class NavChecks(TestCase):
    def setUp(self):
        self.open = date(2004, 9, 30)
        self.end = date(2005, 9, 30)
        self.events = {
            date(2004, 9, 20): (date(2004, 10, 29), D(10)),
            date(2005, 3, 16): (date(2005, 4, 29), D(5)),
            date(2005, 9, 20): (date(2005, 10, 31), D(8)),
        }

    def test_calendar_changes_which_payment_counts(self):
        date_terms = [n.terms(self.open, self.end, self.events, None, m) for m in n.METHODS]
        self.assertEqual(date_terms[0], ([(date(2005, 4, 29), D(5))], D(8)))
        self.assertEqual(
            date_terms[1], ([(date(2005, 3, 16), D(5)), (date(2005, 9, 20), D(8))], D(0))
        )
        self.assertEqual(
            date_terms[2], ([(date(2004, 10, 29), D(10)), (date(2005, 4, 29), D(5))], D(0))
        )
        # A $100 opening NAV, five percent paid, $8 pending on 1.05 units.
        nav = {date(2005, 4, 29): D(100)}
        self.assertEqual(n.net_bp(D(100), D(92), nav, *date_terms[0]), D(500))
        with self.assertRaisesRegex(ValueError, "missing"):
            n.net_bp(D(100), D(92), {}, *date_terms[0])
        bounds = n.diff(D(100), D(92), nav, date_terms[0], D("500.5"))
        self.assertTrue(bounds["within_annual_display"])

    def test_overlap_does_not_compound(self):
        self.events[date(2005, 3, 16)] = (date(2005, 9, 20), D(5))
        with self.assertRaisesRegex(ValueError, "overlapping"):
            n.terms(self.open, self.end, self.events, None, n.METHODS[0])

    def test_september_on_same_day_as_payment_uses_prior_units(self):
        # $10 pending from June. September entitlement of $10 is not $11
        # when June is paid on or after the second ex date.
        sep = date(2006, 9, 20)
        nav = {n.ASSUMED: D(100), sep: D(100), date(2006, 9, 29): D(100)}
        events = {n.FLAG: (n.FLAG, D(10)), sep: (date(2006, 10, 31), D(10))}
        result = n.candidate_check(
            date(2005, 9, 30), max(nav), sorted(nav), nav, events, (D(100), D(100)), D(2000)
        )
        self.assertEqual(result["overlap_requires_separate_accounting"], 2)
        self.assertEqual(result["within_annual_display"], 2)
        self.assertFalse(result["july_31_display"])

    def test_separate_price_definitions_at_threshold(self):
        days = [1, 2, 3]
        c = {1: D("100.5"), 2: D("99.5"), 3: D("100.497")}
        result = n.premium(days, c, dict.fromkeys(days, D(100)))
        self.assertEqual(result["above_50"], 1)
        self.assertEqual(result["below_50"], 1)
        self.assertEqual(result["whole_bp"]["above_50"], 2)
        with self.assertRaisesRegex(ValueError, "missing"):
            n.premium(days, c, {1: D(100)})

    def test_cannot_infer_true_cash_from_return(self):
        report = json.loads(sources.REFERENCE.read_bytes())["checks"]["spy_nav_reconciliation"]
        self.assertEqual(report["plan_sha256"], sources.digest(n.PLAN))
        self.assertEqual(len(report["fiscal"]), 7)
        self.assertEqual(report["reported_columns"], 30)
        self.assertEqual(report["flagged_date_assumed_only"], "2006-07-31")
        self.assertEqual(
            sum(r["lean_close_vs_nav"]["days"] for r in report["fiscal"].values()), 1764
        )
        for k, r in report["fiscal"].items():
            for kind in ("highlights", "sponsor"):
                fields = r[kind]
                if k == "2006":
                    self.assertGreater(fields["alternative_dates"]["within_annual_display"], 1)
                    self.assertFalse(fields["wrong_order_diagnostic"]["within_enlarged_bounds"])
                if k in {"2008", "2009", "2011"}:
                    self.assertFalse(fields[n.METHODS[0]]["within_enlarged_bounds"])

    def test_receivable_is_not_future_reinvestment(self):
        nav = {date(2005, 4, 29): D(100)}
        pair = (D(100), D(92))
        v, opening, pending = replay(self.open, self.end, pair, nav, self.events)
        self.assertEqual(opening, D(100))
        self.assertEqual(v, D(105))
        self.assertEqual(pending, {date(2005, 9, 20): D("8.40")})
        nav[date(2005, 10, 31)] = D(200)
        self.assertEqual((v, opening, pending), replay(self.open, self.end, pair, nav, self.events))
        gap = hindsight_gap(v, opening, pending, self.events, nav, pair[-1], 500)
        self.assertNotEqual(gap, 0)

    def test_prior_receivable_enters_initial_capital(self):
        nav = {date(2005, 4, 29): D(100), date(2004, 10, 29): D(50)}
        v, c, pending = replay(self.open, self.end, (D(100), D(92)), nav, self.events, carry=True)
        self.assertEqual(c, D(110))
        self.assertEqual(pending, {date(2005, 9, 20): D("10.08")})
        self.assertEqual(v, D(126))

    def test_no_reinvestment_when_price_missing(self):
        pair = (D(100), D(92))
        with self.assertRaisesRegex(ValueError, "NAV missing"):
            replay(self.open, self.end, pair, {}, self.events)
        self.events[date(2005, 3, 16)] = (date(2005, 3, 15), D(5))
        with self.assertRaisesRegex(ValueError, "chronology"):
            replay(self.open, self.end, pair, {}, self.events)

    def test_parallel_cash_rights_on_the_same_date(self):
        self.events[date(2005, 3, 16)] = (date(2005, 9, 20), D(5))
        nav = {date(2005, 9, 20): D(50)}
        v, c, pending = replay(self.open, self.end, (D(100), D(100)), nav, self.events)
        self.assertEqual(pending, {date(2005, 9, 20): D(8)})
        self.assertEqual(v, D(118))
        self.assertEqual(c, D(100))
