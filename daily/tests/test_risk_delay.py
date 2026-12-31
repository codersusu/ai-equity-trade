import json
from unittest import TestCase

import numpy as np

from audit import risk_delay as d


class DelayTest(TestCase):
    def test_loss_pieces_and_zero(self):
        old = np.array([1.0, 2.0, 3.0, 1.0])
        prev = np.array([0.0, -3.0, 5.0, 1.0])
        fresh = 0.94 * old + 0.06 * prev**2
        y = np.array([-5.0, 0.8, 0.0, 0.0])
        a, b = d.components(prev, y, fresh, old)
        self.assertEqual(a[-1] + b[-1], 0)
        np.testing.assert_allclose(a + b, np.log(fresh / old) + y**2 * (1 / fresh - 1 / old))
        with self.assertRaises(ValueError):
            d.components(prev, y, old, fresh)
        with self.assertRaises(ValueError):
            d.components(prev, y, fresh, -old)

    def test_equality_and_tie_breaks(self):
        self.assertEqual(d.previous_group(-1, 1), "down_small")
        self.assertEqual(d.previous_group(2, 1), "up_medium")
        self.assertEqual(d.previous_group(0, 1), "zero_small")
        self.assertEqual(d.previous_group(5, 4), "up_large")
        x = d.top(np.array([2, 4, 0, 4]), 1)
        self.assertEqual(list(x), ["other", "top", "other", "other"])

    def test_contributions_have_a_common_denominator(self):
        a = d.partition(["x", "x", "y"], np.array([3, 5, 8]), np.array([-2, -5, -11]))
        self.assertEqual(a["x"]["ties"], 1)
        self.assertEqual(a["x"]["mean"], 0.5)
        self.assertEqual(a["x"]["contribution"], 0.333333333)
        self.assertEqual(a["y"]["contribution"], -1)
        with self.assertRaises(ValueError):
            d.partition([], np.ones(1), np.ones(1))

    def test_published_loss_orientation(self):
        result = json.loads(d.RESULT.read_bytes())
        self.assertEqual(d.digest(d.PLAN), result["plan_sha256"])
        self.assertEqual(d.digest(d.rr.RESULT), result["original_sha256"])
        groups = result["groups"]
        parent = json.loads(d.rr.RESULT.read_bytes())
        self.assertEqual(groups["all"]["pooled"]["n"], parent["evaluation"]["n"])
        diff = parent["qlike_first_minus_second"]["ewma_delayed__ewma_daily"]["overall"]
        self.assertAlmostEqual(groups["all"]["pooled"]["mean"], -diff, places=7)
        self.assertTrue(all(sum(row["n"] for row in v.values()) == 1511 for v in groups.values()))
