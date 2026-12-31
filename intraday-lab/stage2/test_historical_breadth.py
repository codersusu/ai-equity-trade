"""Small enumerated lotteries, deterministic ties, and missing fills."""
from itertools import combinations
from types import SimpleNamespace
import unittest

import numpy as np

from historical_breadth import CORE, GROUPS, outcomes, weights
from ledger import PrintPair


class Breadth(unittest.TestCase):
    def test_exact(self):
        names = [f"NEW{n:02}" for n in range(12)]
        # Two pre-drawn choices have no price when the signal is observed.
        hour = dict.fromkeys(CORE, .01)
        hour.update({s: .02 if j < 3 else .01 for j, s in enumerate(names[:10])})
        order, matrix = weights(hour, names)
        counts = np.zeros(len(order))
        seen = 0
        for draw in combinations(names, 9):
            chosen = next(s for s in order if s in CORE or s in draw)
            counts[order.index(chosen)] += 1
            seen += 1
        np.testing.assert_allclose(matrix[GROUPS.index("draw9")], counts/seen)
        np.testing.assert_array_equal(matrix[GROUPS.index("draw27")], matrix[GROUPS.index("B.all")])
        self.assertEqual(order[matrix[0].argmax()], min(CORE))
        self.assertEqual(order[matrix[3].argmax()], names[0])
        self.assertEqual(np.count_nonzero(matrix[GROUPS.index("B.all.random")]), 13)

    def test_first_hour(self):
        h = {s: .1 for s in CORE}
        del h["QQQ"]
        self.assertIsNone(weights(h, [])[1])
        h["QQQ"] = 0.
        self.assertIsNone(weights(h, [])[1])
        h["QQQ"] = .1
        _, m = weights(h, [])
        np.testing.assert_array_equal(m[0], m[-1])

    def test_failed_ticket(self):
        p = SimpleNamespace(symbol="SPY", reference=100., cap=1000)
        obs = SimpleNamespace(plan=p, base=PrintPair(np.nan, 0., 105., 1., 386))
        np.testing.assert_array_equal(outcomes(obs)[:, 1], 1.)
        obs.base = PrintPair(105., 5., 100., np.nan, 390)
        x = outcomes(obs)
        np.testing.assert_array_equal(x[:, [0, 4]], 1.)
        self.assertTrue((np.diff(x[:, 7]) < 0.).all())
        p.reference = 50.
        np.testing.assert_array_equal(outcomes(obs)[:, 3], 1.)
        p.cap = 0
        np.testing.assert_array_equal(outcomes(obs)[:, 2], 1.)
