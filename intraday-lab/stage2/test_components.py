import itertools
from types import SimpleNamespace
import unittest

import numpy as np
import pandas as pd

from pool_components import decisions, ticket, weights
from verify_components import decompose


class Components(unittest.TestCase):
    def test_exact_choice_and_subset_marginals(self):
        # Four candidates pass all rules. Slots permit only the first three.
        flags = np.asarray([[1, 0, 1], [1, 1, 1], [1, 1, 1], [0, 0, 1], [1, 1, 1],
                            [1, 0, 0], [1, 1, 1], [1, 1, 0]], dtype=bool)
        amounts = np.array([3., 10., 0., -29., 48., 5., 7., -18.])
        k, m, w = weights(flags)
        self.assertEqual((k, m), (3, 4))
        direct = np.mean([sum(values) for values in itertools.combinations(amounts, 3)])
        draw, ranked, *effects = w @ amounts
        self.assertAlmostEqual(direct, draw)
        self.assertAlmostEqual(ranked, 58.)
        filters = {j: set(np.flatnonzero(flags[:, j])) for j in range(3)}
        alt = decompose(amounts, filters, k)
        np.testing.assert_allclose(effects[:-1], list(alt.values()), atol=1e-14)
        self.assertAlmostEqual(effects[-1], 58.-3*65./4)
        self.assertAlmostEqual(sum(effects), ranked-draw)

    def test_two_choices_no_alternative(self):
        k, m, w = weights(np.ones((2, 2), dtype=bool))
        self.assertEqual((k, m), (2, 2))
        np.testing.assert_array_equal(w[0], w[1])
        self.assertFalse(w[2:].any())

    def test_missing_gap_ties_and_unavailable_quotes(self):
        data = pd.DataFrame(dict(date=["D"]*4, symbol=list("BADC"), cik=[1, 2, 3, 4],
            accession=["file"]*4, gap=[.02, .02, np.nan, -.05], early=[.01]*4,
            rv=[3., 3., 6., 2.], breakout=[False, True, True, False]))
        ref = pd.DataFrame(dict(date=["D"]*5, symbol=list("ABCDA"),
            rule=["N.up"]*2+["N.down"]+["N.break"]*2, position=[1, 2, 1, 1, 2], band="regular"))
        plans = decisions(data, ref)
        self.assertEqual([len(q[2]) for q in plans], [3, 3, 4])
        self.assertEqual(list(plans[0][2]), [1, 0, 3])
        # Do not backfill a missing entry. Preserve the reported fallback.
        x = SimpleNamespace(c14=18., cap15=300, o20=np.nan, o25=18., v20=0., v25=45_000.,
                            x385=np.nan, v385=0., last=19.)
        self.assertEqual(ticket(x, True, "base")[:3], ("missing_entry", 0, 0))
        sale = ticket(x, True, "stress_late")
        self.assertEqual(sale[:3], ("filled", 300, 1))
        self.assertAlmostEqual(sale[3]-sale[4], sale[5])
        x.o25 = 40.
        self.assertEqual(ticket(x, True, "stress_late")[0], "budget")


if __name__ == "__main__":
    unittest.main()
