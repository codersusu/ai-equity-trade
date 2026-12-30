import unittest

from audit.design import describe, other_years_cagr, planning_precision, read_draft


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

    def test_control_cannot_learn_from_validation(self):
        for field, value in (
            ("fit_on", "walk_forward"),
            ("secondary_role", "confirmatory"),
            ("reestimate_on_evaluation_data", True),
            ("unresolved_input", "drop"),
        ):
            d = read_draft()
            d["exposure_checks"][field] = value
            with self.assertRaises(ValueError):
                describe(d)

    def test_required_growth_excludes_fixed_loss_years(self):
        for target in (0.5, 1):
            required = other_years_cagr(target, [-0.3, -0.3], 10)
            self.assertAlmostEqual((1 + required) ** 8 * 0.7**2, (1 + target) ** 10)
            self.assertGreater(required, target)
            self.assertAlmostEqual(other_years_cagr(target, [], 10), target)
        for losses in ([-1], [0, 0]):
            with self.assertRaises(ValueError):
                other_years_cagr(0.5, losses, 2)

    def test_power_arithmetic(self):
        stats = planning_precision(10, 0.10, 0.03, 0.8, 0.05, 2)
        self.assertAlmostEqual(stats["minimum_detectable_annual_log_gap"], 0.08859, places=4)
        self.assertEqual(stats["minimum_whole_independent_years_at_example_gap"], 88)
        self.assertLess(stats["approx_power_at_example_gap"], 0.20)
        with self.assertRaises(ValueError):
            planning_precision(0, 0.10, 0.03, 0.8, 0.05, 2)
