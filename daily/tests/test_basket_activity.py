from datetime import date, timedelta
from decimal import Decimal as D
from fractions import Fraction as F
from unittest import TestCase

from audit import basket_activity as b
from audit import basket_links as a

DAY = date(2020, 1, 1)
ID = "123456789"
OTHER = "987654321"
SYMBOL = "ZZZ"
MARK = a.Mark(ID, F(100))
DAYS = tuple(DAY + timedelta(days=i) for i in range(20))
VOL = (4, 8, 7, 100)
MATCH = a.Link("linked", SYMBOL)
ITEMS = [(DAY, ID, SYMBOL, D(100))]


def matched(rows, days=DAYS, m=MARK):
    return a.links({"a": [m]}, {"a": days}, rows)["a"][0]


class LinkTests(TestCase):
    def test_calendar_boundaries(self):
        dates = [date(2019, 9, 15) + timedelta(days=i) for i in range(60)]
        self.assertEqual(a.window(dates, date(2019, 10, 19)), ())
        self.assertEqual(a.window(dates, date(2019, 10, 20))[0], date(2019, 10, 1))
        with self.assertRaises(ValueError):
            a.window(dates, dates[-1])

    def test_exclusion_sequence(self):
        self.assertEqual(matched([], (), a.Mark(None, F(1))).reason, "outside_calendar")
        self.assertEqual(matched([], m=a.Mark("000000000", F(1))).reason, "no_form_key")
        self.assertEqual(matched([]).reason, "absent")
        self.assertEqual(matched(ITEMS + ITEMS).reason, "repeated_key_day")
        self.assertEqual(matched(ITEMS + [(DAY, ID, "X", None)]).reason, "ambiguous_symbol")
        self.assertEqual(
            matched(ITEMS + [(DAYS[1], OTHER, SYMBOL, None)]).reason, "competing_identifiers"
        )

    def test_price_confirmed_only_on_last_date(self):
        self.assertEqual(matched(ITEMS), MATCH)
        self.assertEqual(matched(ITEMS + [(DAYS[-1], ID, SYMBOL, None)]), MATCH)
        for value in (D("99.99"), D("100.01")):
            self.assertTrue(matched([(DAYS[-1], ID, SYMBOL, value)]).end_agrees)
        self.assertEqual(matched([(DAYS[-1], ID, SYMBOL, D("100.0101"))]).reason, "price_disagrees")

    def test_no_forward_fill_of_missing_days_or_bad_values(self):
        data = {(d, SYMBOL): [VOL] for d in DAYS}
        self.assertEqual(a.joined(MATCH, DAYS, data), ("complete", (80, 160, 140, 2000)))
        for replacement, reason in [
            ([], "absent_stock_day"),
            ([None], "incomplete_volume"),
            ([(0, 0, 0, 0)], "incomplete_volume"),
            ([VOL, VOL], "multiple_stock_rows"),
        ]:
            data[DAY, SYMBOL] = replacement
            self.assertEqual(a.joined(MATCH, DAYS, data), (reason, None))
        self.assertEqual(a.joined(a.Link("absent"), DAYS, data), ("absent", None))


class BudgetTests(TestCase):
    def test_observed_denominator_includes_unpriced_symbols_only_in_lot_size(self):
        unknown = b.Case(F(20), "no_form_key", False, None)
        large = b.Case(F(20), "complete", False, VOL)
        small = b.Case(F(100), "complete", True, VOL)
        cases = [unknown, large, small]
        self.assertEqual(
            b.budget(cases, 1000)["orders_by_size"], {"zero": 1, "odd": 2, "round": 0, "mixed": 0}
        )
        full = b.budget(cases, 100000)
        self.assertEqual(full["orders_by_size"]["mixed"], 2)
        self.assertEqual(full["activity"]["positive_with_data"], 2)
        self.assertEqual(full["end_price_checked_activity"]["positive_with_data"], 1)
        self.assertEqual(b.activity(cases)["odd_message_pct"], 50)
        self.assertEqual(b.activity(cases)["odd_share_pct"], 7)

    def test_exact_capacity_limit_and_nonpositive_orders(self):
        case = b.Case(F(1), "complete", True, (100, 200, 1000, 20000))
        result = b.threshold([(0, case), (1, case), (2, case)])
        self.assertEqual(result["positive_with_data"], 2)
        self.assertEqual(
            result["over_one_thousandth_at_percent_of_mean"], {"100": 1, "10": 2, "1": 2}
        )
        self.assertEqual(result["size_over_mean_pct"], {"median": F(15, 100), "max": F(20, 100)})
        self.assertIsNone(b.threshold([])["size_over_mean_pct"])

    def test_under_hundred_is_not_zero(self):
        case = b.Case(F(10), "absent", False, None)
        # 100 shares times $10.20, $1 fixed and $0.51 reserve in each of 30 slots.
        amount = b.capacity([case] * 30)
        self.assertEqual(amount, 3064530)
        self.assertEqual(b.budget([case], F(amount, 100))["orders_by_size"]["round"], 1)
        self.assertEqual(b.budget([case], F(amount - 1, 100))["orders_by_size"]["odd"], 1)
        with self.assertRaises(ValueError):
            b.capacity([case] * 29)


class OverlapTests(TestCase):
    def test_bounds_without_choosing_one_funds_quote(self):
        counts = (123, 234, 120000, 400000)
        row = (SYMBOL, DAY, MARK, counts)
        alt = (SYMBOL, DAY, a.Mark(ID, F(200)), counts)
        later = (SYMBOL, DAYS[-1], MARK, counts)
        out = b.overlap([row, alt, later])
        self.assertEqual(out["symbols"], 1)
        self.assertEqual(out["symbols_with_multiple_end_dates"], 1)
        self.assertEqual(out["groups_by_multiplicity"], {"1": 1, "2": 1})
        self.assertEqual(out["unequal_marks"], 1)
        self.assertEqual(out["unequal_sizes"], 1)
        self.assertEqual(
            out["over_one_thousandth_at_percent_of_mean"]["100"], {"minimum": 1, "maximum": 2}
        )

    def test_conflicting_release_or_key_is_not_a_duplicate(self):
        row = (SYMBOL, DAY, MARK, VOL)
        with self.assertRaisesRegex(ValueError, "keys"):
            b.overlap([row, (SYMBOL, DAY, a.Mark(OTHER, F(100)), VOL)])
        with self.assertRaisesRegex(ValueError, "totals"):
            b.overlap([row, (SYMBOL, DAY, MARK, (1, 1, 1, 1))])
