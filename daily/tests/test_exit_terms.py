from decimal import ROUND_HALF_DOWN, Decimal
from unittest import TestCase

from audit import exit_terms
from audit import reorganization as reorg


class ExitTermsTests(TestCase):
    def test_one_holder_first_aggregates_then_converts(self):
        self.assertEqual(exit_terms.gci_lot(1)["successor_whole"], 0)
        self.assertEqual(
            exit_terms.gci_lot(2),
            {"fixed_cents": 1250, "successor_whole": 1, "fraction_in_ten_thousandths": 854},
        )
        self.assertEqual(exit_terms.gci_lot(100)["fraction_in_ten_thousandths"], 2700)
        self.assertEqual(exit_terms.gci_lot(10000)["fraction_in_ten_thousandths"], 0)

    def test_rejects_bad_lots(self):
        for n in (-1, 0, 3.4, True):
            with self.assertRaises(ValueError):
                exit_terms.components(n)
            with self.assertRaises(ValueError):
                reorg.rounded(n, 100000)

    def test_no_credit_or_payout_assumption(self):
        ten = exit_terms.components(10)
        self.assertEqual(ten["linkedin_fixed_cents"], 196000)
        self.assertEqual(ten["penney_fixed_cents"], 0)
        self.assertEqual(ten["hertz_fixed_cents"], 1530)
        self.assertEqual(ten["celgene"]["fixed_cents"], 50000)
        self.assertEqual(ten["celgene"]["contingent_only_if_all_milestones_cents"], 9000)
        self.assertEqual(ten["celgene"]["cvr"], 10)
        self.assertNotIn("available_cash", ten)

    def test_rounding_is_neither_floor_nor_bankers(self):
        self.assertEqual(reorg.rounded(1, 50000000), 0)
        self.assertEqual(reorg.rounded(3, 50000000), 1)
        self.assertEqual(reorg.rounded(3, 50000001), 2)
        for lot in (1, 2, 3, 17, 100000001):
            for rate in (0, 1200, 50000000, 55555555, 350000001):
                independent = (Decimal(lot * rate) / 10**8).quantize(1, rounding=ROUND_HALF_DOWN)
                self.assertEqual(independent, reorg.rounded(lot, rate))

    def test_lower_edge_open_upper_closed(self):
        self.assertEqual(reorg.compatible([(2, 0)]), (0, 25000000))
        self.assertEqual(reorg.compatible([(2, 1)]), (25000001, 75000000))
        self.assertIsNone(reorg.compatible([(2, 0), (2, 1)]))
        self.assertEqual(reorg.compatible([(10**8, 8404)]), (8404, 8404))
        with self.assertRaises(ValueError):
            reorg.compatible([])

    def test_incomplete_precision_not_a_point_estimate(self):
        x = reorg.range_report([(5, 2), (10, 4)])
        self.assertGreater(x["possible_rates"], 1)
        self.assertIn(100, x["different_endpoints_for_n_1_through_100"])
        self.assertEqual(x["conditional_whole_units"]["10"], [4, 4])
        with self.assertRaises(ValueError):
            reorg.range_report([(5, 2), (5, 4)])

    def test_vesting_note_must_reconcile(self):
        self.assertEqual(
            reorg.vested(25, "consists entirely of unvested restricted stock units"), 0
        )
        note = "includes 1,500 vested shares of old common stock and 100 shares consisting of unvested awards"
        self.assertEqual(reorg.vested(1600, note), 1500)
        with self.assertRaises(ValueError):
            reorg.vested(1601, note)
        with self.assertRaises(ValueError):
            reorg.vested(25, "some unvested award")

    def test_mixed_consideration_does_not_fit_full_allotment(self):
        info = reorg.range_report([(50000, 32264), (57585, 37158)])
        self.assertEqual(info["conditional_whole_units"]["100"], [65, 65])
        self.assertIsNone(reorg.compatible([(50000, 32264), (22105, 14147)]))
