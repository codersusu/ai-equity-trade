import unittest

from audit.design import describe, planning_precision, read_draft


class DesignTests(unittest.TestCase):
    def test_cells_are_proposals(self):
        plan = describe(read_draft())
        self.assertEqual(plan["status"], "proposal_only")
        self.assertEqual(plan["proposed_signal_variants"], 14)
        self.assertEqual(plan["proposed_variant_capital_cost_cells"], 210)
        self.assertEqual(plan["primary_cells"], [["A0", 10000, "C0"], ["B0", 100000, "C0"]])
        self.assertEqual(plan["gain_needed_to_recover"]["0.8"], 4)
        self.assertEqual(plan["ten_year_multiple_if_constant_cagr"]["1.0"], 1024)

    def test_overlapping_holdout_and_relabelled_trials(self):
        d = read_draft()
        d["calendar_years"]["restricted"][0] = 2021
        with self.assertRaises(ValueError):
            describe(d)
        d = read_draft()
        a = d["families"]["A"]["variants"]
        a["A7"] = a["A0"].copy()
        with self.assertRaises(ValueError):
            describe(d)

    def test_power_arithmetic(self):
        stats = planning_precision(10, 0.10, 0.03, 0.8, 0.05, 2)
        self.assertAlmostEqual(stats["minimum_detectable_annual_log_gap"], 0.08859, places=4)
        self.assertEqual(stats["minimum_whole_independent_years_at_example_gap"], 88)
        self.assertLess(stats["approx_power_at_example_gap"], 0.20)
        with self.assertRaises(ValueError):
            planning_precision(0, 0.10, 0.03, 0.8, 0.05, 2)
