from itertools import product
import unittest

import numpy as np

from joint_inference import draws, family_test


class MaximumStatistic(unittest.TestCase):
    def test_exact_conditional_block_error(self):
        # A partial final block, independently enumerate all circular samples.
        x = np.array([[1., 3.], [2., 4.], [8., 1.], [2., 7.], [4., 1.]])
        for length in (2, 3):
            values, error = draws(x, length, reps=200)
            starts = product(range(len(x)), repeat=(len(x)-1)//length+1)
            exact = []
            for s in starts:
                indices = [(j+i) % len(x) for j in s for i in range(length)][:len(x)]
                exact.append(x[indices].mean(axis=0))
            np.testing.assert_allclose(error, np.std(exact, axis=0))
            self.assertEqual(values.shape, (200, 2))

    def test_tied_claims_and_zero_variance(self):
        x = np.array([4., 2., 1., 0.])
        scale = np.array([2., 1., 2., 0.])
        noise = np.array([[5., 1., 0., 0.], [0., 3., 1., 0.], [0., 0., 5., 0.], [0., 0., 0., 0.]])
        z = family_test(x, x+noise, scale)
        np.testing.assert_allclose(z["step_down"], [.8, .8, .8, 1.])
        np.testing.assert_allclose(z["unadjusted"], [.4, .4, .6, 1.])
        self.assertTrue(np.isnan(z["statistic"][-1]))
        self.assertEqual(z["lower_bp"][-1], 0.)

    def test_perfectly_dependent_copies(self):
        path = np.repeat(np.array([1., 3., 0., 1., -4.])[:, None], 3, axis=1)
        means, se = draws(path, 3, reps=1000)
        out = family_test(path.mean(0), means, se)
        np.testing.assert_array_equal(out["step_down"], out["unadjusted"])
        np.testing.assert_array_equal(out["maximum"], out["unadjusted"])
