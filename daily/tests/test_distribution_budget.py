from datetime import date
from decimal import Decimal as D
from unittest import TestCase

from audit import distribution_budget as b


class DistributionBudgetTests(TestCase):
    def test_strict_next_session_and_period_boundary(self):
        dates = [
            date.fromisoformat(d)
            for d in (
                "2010-12-30",
                "2010-12-31",
                "2011-01-03",
                "2011-01-07",
                "2011-01-10",
                "2011-01-31",
                "2011-02-01",
            )
        ]
        cuts = b.calendar(dates)
        expected = {"daily": dates[2], "week_end": dates[3], "month_end": dates[5]}
        for mode, ticks in cuts.items():
            self.assertEqual(
                b.review(dates[1], dates, ticks), {"scheduled": dates[1], "later": expected[mode]}
            )
            self.assertEqual(
                b.review(date(2011, 1, 1), dates, ticks),
                {"scheduled": expected[mode], "later": expected[mode]},
            )
        with self.assertRaisesRegex(ValueError, "missing review"):
            b.review(dates[-2], dates, cuts["month_end"])

    def test_credit_after_multiplying_and_no_free_share(self):
        free, credits = b.budget(302, D(100), D("0.439"))
        self.assertEqual(free["residual"], D(".85"))
        self.assertEqual(credits, {"gross": D("1.31"), "retained70": D(".92")})
        self.assertEqual(b.budget(10, D(100), D(".4"))[1]["gross"], 0)
        self.assertEqual(b.incremental(D(100), D(0), D("101.04")), 0)
        self.assertEqual(b.incremental(D(100), D(0), D("101.05")), 1)

    def test_subtract_the_original_purchasing_power(self):
        # A lower price might already make one additional share affordable.
        self.assertEqual(b.incremental(D(80), D(89), D(20)), 0)
        self.assertEqual(b.incremental(D(80), D(79), D(20)), 1)
        self.assertEqual(b.incremental(D(80), D(89), D(80)), 1)
        with self.assertRaisesRegex(ValueError, "negative"):
            b.incremental(D(50), D(10), D(-2))

    def test_close_coverage_and_no_ex_date_trade(self):
        ex = b.SPECIAL
        ds = [
            date(2004, 11, 12),
            ex,
            date(2004, 12, 2),
            date(2004, 12, 3),
            date(2004, 12, 31),
            date(2005, 1, 3),
        ]
        events = {ex: (ds[2], D("1.25"))}
        prices = {d: (0, 0, 0, D(100)) for d in ds if d != ex}
        observed = b.study(ds, prices, events)
        self.assertEqual(observed["included"], 1)
        self.assertEqual(observed["review_delay_calendar_days"]["month_end"]["moved"], 0)
        del prices[ds[3]]
        with self.assertRaisesRegex(ValueError, "missing or late"):
            b.study(ds, prices, events)
