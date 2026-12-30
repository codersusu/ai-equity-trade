"""Independent algebra, seeded simulations and table checks for the design audit."""

import json
from itertools import product
from math import asin, pi, sqrt
from unittest import TestCase

import numpy as np

from audit import inference as sim
from audit.sources import ROOT, digest


class InferenceTests(TestCase):
    def setUp(self):
        self.plan = json.loads(sim.PLAN.read_bytes())

    def test_selection_integral_with_known_answers(self):
        self.assertAlmostEqual(sim.selection_error(14, 0, 0.05), 1 - 0.95**14, 13)
        for rho in [0, 0.5, 0.9]:
            # Complement of the bivariate Gaussian negative orthant probability.
            self.assertAlmostEqual(sim.selection_error(2, rho, 0.5), 0.75 - asin(rho) / (2 * pi), 8)
        self.assertAlmostEqual(sim.selection_error(2, 0.5, 0.025), 0.04538, 3)
        # Adaptive quadrature with scipy.integrate.quad, performed independently.
        self.assertAlmostEqual(sim.selection_error(14, 0.9, 0.05), 0.12579641638627448, 12)
        for k, rho in product([2, 14], [0, 0.5, 0.9]):
            self.assertAlmostEqual(
                sim.selection_error(k, rho, 0.05), sim.selection_error(k, rho, 0.05, 2048), 12
            )

    def test_two_step_thresholds_match_sorted_holm(self):
        for p, q in product([0.02, 0.025, 0.04, 0.05, 0.06], repeat=2):
            vals = np.array([p, q])
            order = np.argsort(vals)
            expected = np.zeros(2, dtype=bool)
            for i, j in enumerate(order):
                if vals[j] > 0.05 / (2 - i):
                    break
                expected[j] = True
            np.testing.assert_array_equal(sim.holm(vals[:, None] <= [0.025, 0.05]), expected)
        with self.assertRaises(ValueError):
            sim.holm(np.array([[True, False], [True, True]]))

    def test_oracle_matches_full_covariance_quadratic_form(self):
        n = 120
        times = np.arange(n)
        for phi in [-0.2, 0, 0.3, 0.6]:
            cov = float(phi) ** np.abs(times[:, None] - times)
            cov *= 0.1**2 / 12 * (1 - phi) / (1 + phi)
            self.assertAlmostEqual(sim.oracle_se(n, phi, 0.1) ** 2, cov.sum() / n**2, 16)

    def test_hac_matches_centered_bartlett_matrix(self):
        x = np.array([4.0, 3.0, 5.0, 4.0, 8.0, 1.0, -2.0, 2.0])
        a = x - x.mean()
        ix = np.arange(len(x))
        b = np.maximum(0, 1 - np.abs(ix[:, None] - ix) / 4)
        self.assertAlmostEqual(float(sim.nw_se(x, 3)), sqrt(a @ b @ a) / len(x))
        self.assertAlmostEqual(float(sim.nw_se(x + 7, 3)), float(sim.nw_se(x, 3)))

    def test_group_means_are_contiguous(self):
        a = np.repeat(np.arange(5), 24)
        self.assertAlmostEqual(sim.group_se(a, 5), sqrt(2.5 / 5))
        with self.assertRaises(ValueError):
            sim.group_se(a[:-1], 5)

    def test_increments_wrap_and_use_first_uniform_draw(self):
        n, k, length = 17, 33, 4
        rng = np.random.default_rng(814)
        raw = rng.integers(n, size=(k, n), dtype=np.int32)
        restart = rng.random((k, n - 1)) < 1 / length
        expected = np.full((k, n), -1)
        for b in range(k):
            state = 0
            for j in range(n):
                move = raw[b, j] if j == 0 or restart[b, j - 1] else 1
                state = (state + move) % n
                expected[b, state] += 1
        np.testing.assert_array_equal(
            sim.block_weights(np.random.default_rng(814), n, k, length), expected
        )

    def test_bootstrap_pseudocount_and_null_centering(self):
        x = np.array([[[1.0, 2.0, 3.0], [0.0, 0.0, 0.0]]])
        avg = x.mean(axis=-1, keepdims=False)[None, :, :]
        for k, expected in [(18, [False, False]), (19, [False, True]), (39, [True, True])]:
            # Full circular blocks without restarts give exactly the sample mean each time.
            choices = sim.tail_decisions(np.zeros((k, 3)), x, avg)
            np.testing.assert_array_equal(choices[0, 0], [expected, [False, False]])

    def test_innovation_moments_by_law(self):
        for i in (0, 4, 5):
            out = sim.shocks(
                np.random.default_rng(i), (120000,), self.plan["null_mechanisms"][i], 0.5
            )
            np.testing.assert_allclose(out.mean(axis=0), 0, atol=0.015)
            np.testing.assert_allclose(out.var(axis=0), 1, atol=0.035)
            self.assertAlmostEqual(np.corrcoef(out.T)[0, 1], 0.5, delta=0.018)
            if i == 5:
                self.assertLess(float((out**3).mean()), -0.8)

    def test_equal_seeds_and_joint_bound(self):
        plan = {**self.plan, "pairs_per_batch": 36, "stationary_bootstrap_resamples": 199}
        a = sim.single_batch((1, 2), plan)
        np.testing.assert_array_equal(a, sim.single_batch((1, 2), plan))
        self.assertTrue(np.all(a[-1] <= a[2:-1]))

    def test_reference_consistency(self):
        if not sim.REFERENCE.exists():
            self.skipTest("awaiting first calibration")
        data = json.loads(sim.REFERENCE.read_bytes())
        self.assertEqual(data["spec_sha256"], digest(sim.PLAN))
        self.assertEqual(data["code_sha256"], digest(ROOT / "audit" / "inference.py"))
        n = self.plan["independent_batches"] * self.plan["pairs_per_batch"]
        self.assertFalse(data["market_data_used"])
        self.assertEqual(data["pairs_per_mechanism"], n)
        self.assertEqual(set(data["scenarios"]), {x["name"] for x in self.plan["null_mechanisms"]})
        for case in data["scenarios"].values():
            self.assertEqual(set(case), set(self.plan["comparisons"]))
            for method in case.values():
                for measure in sim.MEASURES:
                    self.assertEqual(method[measure]["count"] / n, method[measure]["rate"])
        expected = sim.selection_error(2, 0.5, 0.025)
        for case in self.plan["null_mechanisms"]:
            if case["law"] == "normal":
                obs = data["scenarios"][case["name"]]["oracle_gaussian"]["any_false_global"]
                self.assertLess(abs(obs["rate"] - expected), 5 * obs["batch_mc_se"])
