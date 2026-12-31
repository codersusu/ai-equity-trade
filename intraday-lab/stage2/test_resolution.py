"""Clock controls use irregular, hand-calculated five-minute buckets."""
import unittest

import numpy as np

from resolution_io import regroup, compress, independent


class BucketTests(unittest.TestCase):
    def bars(self):
        x = np.full((5, 2, 390), np.nan)
        for t in (1, 4, 6, 12, 13, 17, 22, 385, 386):
            p = 50+t/100
            x[:, 0, t] = [p, p+2., p-1., p+1., 4000.]
        x[:, 1, 25] = [5., 8., 4., 7., 8.]
        return x

    def test_partial_bucket_first_and_last(self):
        a = self.bars()
        o, h, c, v = regroup(a)
        self.assertAlmostEqual(o[0, 0], 50.01)
        self.assertAlmostEqual(c[0, 0], 51.04)
        self.assertAlmostEqual(h[0, 0], 52.04)
        self.assertEqual(v[0, 0], 8000.)
        self.assertAlmostEqual(c[0, 2], 51.13)
        self.assertTrue(np.isnan(v[0, 5]) and np.isnan(o[1, 4]))
        self.assertEqual(o[1, 5], 5.)

    def test_crossed_clocks_and_missing_quotes(self):
        x = self.bars()
        d, keep, early = compress(x)
        for j in range(2):
            independent(x, d, early, j)
        np.testing.assert_array_equal(keep, [True, False])
        self.assertTrue(np.isnan(early["m_o16"][0]) and np.isnan(early["m_o20"][0]))
        self.assertAlmostEqual(early["o20"][0], 50.22)
        self.assertAlmostEqual(early["v385"][0], 8000.)
        self.assertEqual(early["m_t385"][0], 385)
        self.assertAlmostEqual(early["m_v385"][0], 4000.)
        self.assertEqual(early["m_t387"][0], 390)
        self.assertAlmostEqual(early["m_x387"][0], 54.86)
        self.assertTrue(np.isnan(early["x385"][1]))
        self.assertAlmostEqual(early["last"][1], 7.)
        self.assertTrue(np.isnan(d["dv15"][1]))
        self.assertAlmostEqual(d["dv15"][0], 8000*51.04+4000*51.06+8000*51.13)


if __name__ == "__main__":
    unittest.main()
