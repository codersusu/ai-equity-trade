import unittest
from decimal import Decimal as D
from fractions import Fraction as F
from itertools import combinations
from statistics import mean

from audit import basket_budget as b
from audit import costs


class TicketTest(unittest.TestCase):
    def test_exact_cents_and_caps(self):
        self.assertEqual(b.limit(F("19.99")), F("20.38"))
        self.assertEqual(b.limit(F("10.50")), F("10.71"))
        self.assertEqual(b.limit(F(1, 2)), F("0.51"))
        with self.assertRaises(ValueError):
            b.limit(F("0.191"))

    def test_fee_matches_independent_existing_fee_examples(self):
        for price in ("0.99", "40.35", "333.33", "3333.34"):
            for count in (1, 2, 199, 200, 201, 1000):
                p = F(price)
                actual = b.fee(count, p, "protect_fixed") - b.fee(
                    count, p, "protect_zero_commission"
                )
                self.assertEqual(actual, F(costs.commission(count, D(price))))
        self.assertEqual(b.fee(0, F(100), "protect_fixed"), 0)

    def test_limit_is_an_upfront_bound(self):
        p = F("100")
        r = F(102)
        cap = r + 1 + r / 2000
        self.assertEqual(b.quantity(p, cap, "protect_fixed"), 1)
        self.assertEqual(b.quantity(p, cap - F("0.00001"), "protect_fixed"), 0)
        self.assertEqual(b.quantity(p, cap - F("0.05"), "protect_zero_commission"), 1)
        self.assertEqual(b.quantity(p, p, "unit_only"), 1)

    def test_exact_threshold_extreme(self):
        prices = [F("100.01"), F("20.14"), F("35.87")]
        for m in b.MODES:
            cents = b.minimum(prices, m)
            for value, all_ok in [(cents, True), (cents - 1, False)]:
                self.assertEqual(all(b.quantity(p, F(value, 300), m) >= 1 for p in prices), all_ok)

    def test_integer_solution_against_bounded_search(self):
        for price in ["0.97", "9.60", "101.19", "1000.0001"]:
            for slots in (30, 50):
                cap = F(10_000, slots)
                for mode in b.MODES:
                    p = F(price)
                    guess = b.quantity(p, cap, mode)
                    valid = [q for q in range(360) if b.need(q, p, mode) <= cap]
                    self.assertEqual(guess, max(valid))


class BudgetTest(unittest.TestCase):
    def test_largest_disclosed_value_not_unit_price(self):
        rows = {"z": (2, D(400), 3), "a": (20, D(400), 13), "k": (1, D(350), 99)}
        self.assertEqual(b.priced(rows), [20, 200, 350])

    def test_no_spillover_or_substitution(self):
        no, shares = b.account([F(101), F(110), F(1)], 200, 2, "unit_only")
        self.assertEqual(shares, [0, 0, 100])
        self.assertEqual(no["notional_pct"], 0)
        self.assertEqual(no["remaining_after_marked_cost_pct"], 100)
        self.assertIsNone(no["cost_bp_marked_units"])
        self.assertIsNone(no["effective_names"])
        self.assertEqual(no["uniform_expected_slots"], F(2, 3))
        self.assertEqual(no["uniform_expected_notional_pct"], F(100, 3))

    def test_reserve_is_not_a_fee(self):
        prices = [F(60), F(50)]
        stats, qty = b.account(prices, 200, 2, "protect_fixed", [1, 2])
        self.assertEqual(qty, [1, 1])
        self.assertEqual(stats["notional_pct"], 55)
        self.assertEqual(stats["fewer_units_than_preceding_mode"], 1)
        self.assertGreater(stats["reserved_pct"], 55)
        self.assertEqual(stats["cost_bp_marked_units"], 105)
        self.assertEqual(stats["remaining_after_marked_cost_pct"], F("44.4225"))

    def test_uniform_expectation_against_all_subsets(self):
        prices = [F(400), F(207), F(50), F(70), F(109)]
        all_rows, _ = b.account(prices, 300, 3, "unit_only")
        simple = [
            b.account(list(group), 300, 3, "unit_only")[0] for group in combinations(prices, 3)
        ]
        self.assertEqual(
            all_rows["uniform_expected_slots"], mean(F(x["slots_with_units"]) for x in simple)
        )
        self.assertEqual(
            all_rows["uniform_expected_notional_pct"], mean(x["notional_pct"] for x in simple)
        )

    def test_zero_exposure_included_but_cost_per_unit_not_defined(self):
        out = b.show(
            b.evaluate(
                {"none": [F(999999)] * 30, "few": [F(40)] * 29, "mix": [F(4), *[F(9999)] * 29]}, 30
            )
        )
        self.assertEqual(out["fewer_rows_than_slots"], {"few": 29})
        z = out["summary"]["1000"]["protect_fixed"]
        self.assertEqual(z["notional_pct"]["n"], 2)
        self.assertEqual(z["cost_bp_marked_units"]["n"], 1)
        self.assertEqual(z["slots_with_units"]["median"], "0.500000")
        self.assertEqual(z["cost_bp_marked_units"]["max"], "105.000000")
