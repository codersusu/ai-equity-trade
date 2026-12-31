from types import SimpleNamespace
import unittest

import numpy as np
import pandas as pd

from depth_check import bucket, compare, status


class DepthTests(unittest.TestCase):
    def test_share_threshold_on_both_legs(self):
        full = SimpleNamespace(volume=100., volume12=90.)
        slow = SimpleNamespace(volume=91., volume12=89.)
        self.assertEqual(bucket(None, full, 1), "missing")
        self.assertEqual(bucket(full, full, 101), "small")
        self.assertEqual(bucket(full, slow, 92), "small")
        self.assertEqual(bucket(full, slow, 90), "minute")
        self.assertEqual(bucket(full, full, 90), "prompt")

    def test_joint_size_and_cost(self):
        sample = pd.DataFrame(dict(quoted=[True]*3+[False], both_ok=[True, False, True, False],
                                   total_bp=[8., 2., 20., np.nan], age_60=[False]*4))
        s = status(sample)
        self.assertEqual([s[k] for k in ("pairs", "quoted", "visible", "within8", "within20")], [4, 3, 2, 1, 2])
        self.assertEqual(s["median_cost_bp"], 8.)

    def test_matched_trade_stamps(self):
        sample = pd.DataFrame(dict(off_bp=[1., 9., 7., np.nan], sip_bp=[10., 4., np.nan, 2.],
                                   same_second=[True, True, False, False], sip_fast=[False, True, False, True]))
        all_ = compare(sample, 0)
        self.assertEqual(all_["both"], 2)
        self.assertEqual(all_["both_difference_bp"], -2.)
        fast = compare(sample, 1)
        self.assertEqual(fast["both"], 1)
        self.assertEqual(fast["both_difference_bp"], 5.)
        self.assertEqual(fast["above8"], 1)
        self.assertTrue(np.isnan(compare(sample.iloc[:0], 1)["off_bp"]))
