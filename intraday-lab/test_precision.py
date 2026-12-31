"""Small-sample time indices and binomial ranks for the growth diagnostic."""
from unittest import TestCase
import numpy as np
from precision import ALPHA, annual, endpoints, means, ranks


class Growth(TestCase):
    def test_constant_rate(self):
        x=np.full(53,np.log1p(.03)/252)
        self.assertAlmostEqual(annual(x[0]),3.)
        z=endpoints(x,20,1106)
        for k in ("low_pct","high_pct","cagr_pct","percentile_upper_pct","basic_upper_pct"):
            self.assertAlmostEqual(z[k],3.)

    def test_last_block_and_wrap(self):
        x=np.array([.01,-.02,.025,.002,-.04])
        rng=np.random.default_rng([20261230,5,3])
        actual=means(x,3,1115)
        ids=rng.integers(0,5,(1115,2))
        expected=[np.mean(x[[i,(i+1)%5,(i+2)%5,j,(j+1)%5]]) for i,j in ids]
        np.testing.assert_allclose(actual,expected,atol=1e-14)

    def test_tail_ranks(self):
        self.assertEqual(ranks(200000,ALPHA),(261,329))
        # P(2 <= count < 9)=.978515625 for 10 fair Bernoulli draws.
        self.assertEqual(ranks(10,.5),(2,9))
        with self.assertRaises(ValueError):
            ranks(20,ALPHA)

    def test_invalid_blocks_or_prices(self):
        for x,b in (([0.],2),([.01,float("nan")],1),([.01,.01],0)):
            with self.assertRaises(ValueError):
                means(np.asarray(x),b,5)
