"""Independent observations can restore a timestamp without fabricating a breakout."""
from collections import Counter
import unittest

import numpy as np
import pandas as pd

from direct_open import formation
from direct_open_io import sample
from pacific_io import TOKYO, grid
from pacific_signals import JP_DAYS


class DirectAudit(unittest.TestCase):
    def test_skip_missing_earlier_bar(self):
        day = TOKYO.get_loc(JP_DAYS[0])
        x = pd.DataFrame(dict(symbol="1000.T", day=np.arange(len(TOKYO)), open0=1730., close0=1800.,
                              volume0=50000., prior_end=1650., liquidity=4.e9, v2=12000.,
                              o0=np.nan, c0=np.nan, h0=np.nan))
        x.loc[day:, "volume0"] = 150000.
        x.loc[day+1, "v2"] = np.nan
        f = formation(x, 0)
        self.assertAlmostEqual(f.at[day, "rv"], 3.)
        self.assertTrue(f.at[day, "permitted"])
        self.assertFalse(f.at[day, "breakout"])
        self.assertAlmostEqual(f.at[day, "gap"], 1730./1650.-1)
        self.assertFalse(f.at[day+1, "permitted"])

    def test_alignment_and_duplicate_rejection(self):
        stamps = pd.Index(grid("jp").to_numpy().reshape(len(TOKYO), -1)[:, [0, 30]].ravel())
        d = pd.DataFrame(dict(Datetime=stamps[[0, 1, 1, 2]], Open=5., High=7., Low=4.,
                              Close=[6., 6., 4., 5.], Volume=[7., 8., 4., 0.]))
        stats = Counter()
        z = sample(d, "jp", stamps, [0, 30], "1234.T", stats)
        self.assertEqual(z.at[0, "open0"], 5.)
        self.assertEqual(z.at[0, "close0"], 6.)
        self.assertTrue(np.isnan(z.at[0, "open30"]))
        self.assertTrue(np.isnan(z.at[1, "open0"]))
        self.assertEqual(stats["duplicates"], 2)
        self.assertEqual(stats["kept"], 1)


if __name__ == "__main__":
    unittest.main()
