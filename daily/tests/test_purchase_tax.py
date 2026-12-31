"""Exercise side, grouping, rounding and date-specific assumptions without network access."""

import json
import unittest
from decimal import Decimal as D

from audit.purchase_tax import PLAN, duty, examples, french_bases, scenarios
from audit.sources import REFERENCE, digest


class PurchaseTaxTests(unittest.TestCase):
    def setUp(self):
        self.plan = json.loads(PLAN.read_bytes())

    def test_rounding_is_on_the_duty(self):
        for base, expected in [(0, "0.00"), (1, "0.01"), (2, "0.01"), (3, "0.02")]:
            self.assertEqual(duty(base, D("0.005"), "penny_half_up"), D(expected))
        for base, expected in [("0", 0), ("0.01", 1), ("1000", 1), ("1000.01", 2)]:
            self.assertEqual(duty(D(base), D("0.001"), "dollar_up"), D(expected))
        self.assertEqual(duty(D("0.99"), D("0.003"), "pro_rata"), D("0.00297"))

    def test_no_negative_credit_or_default_rule(self):
        for base, rule in [(-1, "pro_rata"), (1, "unknown")]:
            with self.assertRaises(ValueError):
                duty(base, D("0.1"), rule)

    def test_no_cross_broker_client_symbol_or_settlement_netting(self):
        buy = ["P", "X", "A", "1", 10, "1.01", False]
        sale = ["P", "X", "A", "1", -10, None, False]
        self.assertEqual(french_bases([buy, sale]), {})
        for item in range(4):
            other = sale.copy()
            other[item] = "other"
            self.assertEqual(
                list(french_bases([buy, other]).values()), [(10, D("1.01"), D("10.10"))]
            )

    def test_exempt_legs_and_average_round_up(self):
        groups = french_bases(self.plan["fr_p139"])
        self.assertEqual(groups["P", "own", "A", "a"], (500, D(49), D(24500)))
        self.assertEqual(groups["P", "X", "A", "a"], (150, D("49.67"), D("7450.50")))
        self.assertEqual(len(groups), 3)
        self.assertEqual(examples(self.plan)["para139_printed_whole_eur"], 152)

    def test_missing_data_does_not_skip_duty(self):
        for index, value in [(0, ""), (4, 0), (5, None), (6, "False")]:
            buy = self.plan["fr_p133"][0].copy()
            buy[index] = value
            with self.assertRaises(ValueError):
                french_bases([buy])

    def test_side_count_and_years(self):
        fx = {key: {"usd_per_local_unit": "1"} for key in ("GBP", "EUR", "HKD")}
        demo = scenarios(self.plan, fx)
        for label, amount in zip(self.plan["levies"], ("96", "57.6", "76.8", "48"), strict=True):
            self.assertEqual(D(demo[label]["10000"]["bp_of_start_by_events"]["12"]), D(amount))

    def test_check_published_scenario_against_independent_fx_block(self):
        checks = json.loads(REFERENCE.read_bytes())["checks"]
        taxes = checks["transaction_taxes"]
        fx = checks["country_funds"]["fee_floor_scale"]["minimum_fee_only"]
        self.assertEqual(taxes["plan_sha256"], digest(PLAN))
        self.assertEqual(taxes["isolated_tax"], scenarios(self.plan, fx))
        self.assertEqual(taxes["fr_worked_examples"], examples(self.plan))
