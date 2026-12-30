"""Verify the stress design and known-variance mixture using independent formulas."""

import json
from itertools import product
from math import comb, sqrt
from statistics import NormalDist
from unittest import TestCase

from audit import challenge, inference
from audit.sources import ROOT, digest


class ChallengeTests(TestCase):
    def setUp(self):
        self.plan = challenge.setup()
        self.laws = self.plan["null_mechanisms"]

    def test_isolated_changes(self):
        base = json.loads(inference.PLAN.read_bytes())
        self.assertEqual(
            {k for k in self.plan if self.plan[k] != base[k]},
            {"master_seed", "initialization_months", "null_mechanisms"},
        )
        self.assertEqual(self.plan["months"], 120)
        self.assertLess(
            max(law["ar1"] for law in self.laws) ** self.plan["initialization_months"], 1e-7
        )

    def test_conditional_distribution_from_two_bernoullis(self):
        d = self.plan["target_annual_long_run_log_sd"] / sqrt(12)
        for law in self.laws[2:]:
            p, v = law["probability"], law["variance_share"]
            out = challenge.no_loss_diagnostic(self.plan, law)
            states = []
            for a, b in product([0, 1], repeat=2):
                k = a + b
                prob = p**k * (1 - p) ** (2 - k)
                mean = d * sqrt(v) * (2 * p - k) / sqrt(2 * p * (1 - p))
                states.append((prob, mean))
            self.assertAlmostEqual(0, sum(m * q for q, m in states))
            self.assertAlmostEqual(d**2, sum(m**2 * q for q, m in states) + d**2 * (1 - v))
            self.assertAlmostEqual(out["conditional_annual_log_gap_no_jump"], 12 * states[0][1])
            self.assertAlmostEqual(out["shock_delta_log_gap"], states[1][1] - states[0][1])

    def test_marginal_tail_probability_by_explicit_conditioning(self):
        n = 4
        plan = dict(self.plan, months=n)
        law = dict(self.laws[2], probability=0.16)
        p, share = law["probability"], law["variance_share"]
        out = challenge.no_loss_diagnostic(plan, law)
        probability = 0.0
        for i, j in product(range(n + 1), repeat=2):
            mass = comb(n, i) * comb(n, j) * p ** (i + j) * (1 - p) ** (2 * n - i - j)
            mean = (2 * n * p - i - j) * sqrt(share / (2 * n * p * (1 - p)))
            conditional = NormalDist(mean, sqrt(1 - share))
            probability += mass * (1 - conditional.cdf(NormalDist().inv_cdf(0.975)))
        self.assertAlmostEqual(probability, out["marginal_known_sigma_normal_first_gate"], 12)
        with self.assertRaises(ValueError):
            challenge.no_loss_diagnostic(dict(plan, innovation_correlation=0.6), law)

    def test_no_loss_probability_with_shared_component(self):
        for law in self.laws[2:]:
            out = challenge.no_loss_diagnostic(self.plan, law)
            prob = (1 - law["probability"]) ** self.plan["months"]
            self.assertAlmostEqual(out["expected_component_events_per_column"], 1)
            self.assertAlmostEqual(out["p_no_jump_one_named_column"], prob**2)
            self.assertAlmostEqual(out["p_no_jump_both_columns"], prob**3)
            self.assertAlmostEqual(
                out["p_at_least_one_column_without_jump"], prob * (1 - (1 - prob) ** 2)
            )

    def test_report_and_oracle(self):
        data = json.loads(challenge.REFERENCE.read_bytes())
        self.assertEqual(data["challenge_sha256"], digest(challenge.CHALLENGE))
        self.assertEqual(data["code_sha256"], digest(ROOT / "audit" / "challenge.py"))
        self.assertEqual(data["original_evidence_sha256"], digest(inference.REFERENCE))
        self.assertFalse(data["market_data_used"])
        self.assertEqual(set(data["scenarios"]), {law["name"] for law in self.laws})
        n = self.plan["independent_batches"] * self.plan["pairs_per_batch"]
        self.assertEqual(data["pairs_per_mechanism"], n)
        warnings = set()
        for law in self.laws:
            name = law["name"]
            case = data["scenarios"][name]
            self.assertEqual(set(case), set(self.plan["comparisons"]))
            for method in case.values():
                for measure in inference.MEASURES:
                    self.assertEqual(method[measure]["count"] / n, method[measure]["rate"])
            if case["joint_check"]["any_false_global"]["rate"] > 0.06:
                warnings.add(name)
            if law["law"] == "normal":
                expected = inference.selection_error(2, 0.5, 0.025)
                result = case["oracle_gaussian"]["any_false_global"]
                self.assertLess(abs(result["rate"] - expected), 5 * result["batch_mc_se"])
            else:
                theory = challenge.no_loss_diagnostic(self.plan, law)
                self.assertEqual(
                    data["analytical"][name], {k: round(v, 10) for k, v in theory.items()}
                )
        self.assertEqual(set(data["joint_warning_global_null_rate_over_6pct"]), warnings)
