from datetime import date
from decimal import Decimal as D
from unittest import TestCase

from audit import limit_clock as z

PRIOR, ONE, TWO = (date.fromisoformat(k) for k in ("2009-12-31", "2010-01-04", "2010-01-05"))
ROWS = [(PRIOR, ONE, TWO)]


def bar(first, last=None):
    a, b = D(first), D(last or first)
    return (a, max(a, b), min(a, b), b, 1)


class LimitClockTests(TestCase):
    def test_calendar_roll_does_not_read_after_endpoint(self):
        dates = [PRIOR, ONE, TWO]
        sched = z.schedule(dates)
        self.assertEqual(sched["daily"], [*ROWS, (ONE, TWO, None)])
        self.assertEqual(sched["week_end"], ROWS)
        self.assertEqual(sched["month_end"], ROWS)
        self.assertEqual(
            z.schedule([date(2011, 12, 29), date(2011, 12, 30), date(2012, 1, 3)])["daily"][-1][2],
            None,
        )
        with self.assertRaises(ValueError):
            z.schedule([PRIOR, PRIOR, ONE])

    def test_require_split_reconciliation(self):
        z.check_splits(ROWS, [(PRIOR, 0, 1, 0), (ONE, 0, 1, 0)])
        with self.assertRaisesRegex(ValueError, "split"):
            z.check_splits(ROWS, [(PRIOR, 0, 2, 0), (ONE, 0, 1, 0)])

    def test_equality_is_not_a_below_or_above(self):
        same = {PRIOR: bar("100.009"), ONE: bar("102")}
        self.assertEqual(z.label(ROWS, same), {ONE: "equal"})
        self.assertEqual(z.label(ROWS, {ONE: bar("102")}), {ONE: "missing"})
        with self.assertRaises(ValueError):
            z.side(D(0), D(100))

    def test_missing_is_not_a_retry(self):
        prices = {PRIOR: bar(100), ONE: bar(105)}
        result = z.summarize(ROWS, prices)
        self.assertEqual(result["first"]["above"], 1)
        self.assertEqual(result["above_no_second"], 1)
        self.assertEqual(result["above_then_second_below_new"], 0)
        self.assertEqual(result["size_under_new_cap"]["10000"]["smaller"], 0)
        missing = z.summarize(ROWS, {PRIOR: bar(100), TWO: bar(150)})
        self.assertEqual(missing["first"]["missing"], 1)
        self.assertEqual(missing["first_at_or_below_98pct_of_d0_close"], 0)

    def test_next_open_must_not_affect_size(self):
        earlier = {PRIOR: bar(100), ONE: bar(104, 110)}
        examples = [z.summarize(ROWS, {**earlier, TWO: bar(k)}) for k in (101, 107, "112.2", 130)]
        for other in examples[1:]:
            self.assertEqual(other["size_under_new_cap"], examples[0]["size_under_new_cap"])
        self.assertEqual(examples[1]["second_old_by_new"]["above"]["below"], 1)
        self.assertEqual(examples[2]["second_old_by_new"]["above"]["equal"], 1)
        self.assertEqual(examples[-1]["size_under_new_cap"]["1000"]["smaller"], 1)

    def test_decline_and_repricing(self):
        prices = {PRIOR: bar(100), ONE: bar(105, 90), TWO: bar(99)}
        result = z.summarize(ROWS, prices)
        self.assertEqual(result["above_then_low"]["below"], 1)
        self.assertEqual(result["second_old_by_new"]["below"]["above"], 1)
        self.assertEqual(result["size_under_new_cap"]["1000"]["larger"], 1)
        falling = z.summarize(ROWS, {PRIOR: bar(100), ONE: bar(98)})
        self.assertEqual(falling["first_at_or_below_98pct_of_d0_close"], 1)
        self.assertEqual(falling["above_then_second_below_new"], 0)

    def test_budget_floor_includes_fees(self):
        # Nine shares at 110 fit. At 112 the old quantity needs 1009.504 in cash.
        result = z.budget([(ONE, D(110), D(112)), (TWO, D(110), D(112))], D(1000))
        self.assertEqual(result["smaller"], 2)
        self.assertEqual(result["earliest_largest_gap_d1"], str(ONE))
        self.assertEqual(D(result["maximum_extra_reserve_usd"]), D("9.504"))

    def test_compare_disagreement_and_common_observations(self):
        a, b = {PRIOR: bar(100), ONE: bar(103)}, {PRIOR: bar(100), ONE: bar(102)}
        out = z.compare(ROWS, a, b)
        self.assertEqual(out["only_primary_above"], [str(ONE)])
        self.assertEqual(out["changed_equality"], [str(ONE)])
        self.assertEqual(z.compare(ROWS, b, a)["only_other_above"], [str(ONE)])
        self.assertEqual(z.compare(ROWS, a, {})["common"], 0)
