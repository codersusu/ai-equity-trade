"""Synthetic negative controls for the post-selection coverage audit."""
import unittest

import numpy as np
import pandas as pd

from release_coverage import CHECKS, classify, pair_rates


class EventCoverageTests(unittest.TestCase):
    def test_orders_need_previous_price_only_for_gap_rule(self):
        frame = pd.DataFrame(dict(i=7, symbol=["Z", "C", "A", "H", "D", "E"],
                                  lag_dollars=20e6, lag_first=250000., previous=10.,
                                  minutes=390, dv15=500000., c14=11., cap15=1,
                                  o0=10.4, c4=10.6, h5=10.9))
        frame.loc[0, "previous"] = np.nan
        frame.loc[3, "dv15"] = np.nan
        frame.loc[4, "lag_dollars"] = np.nan
        frame.loc[5, "dv15"] = 600000.
        x = classify(frame)
        self.assertListEqual(x.up_rank.tolist(), [0, 3, 2, 0, 0, 1])
        self.assertListEqual(x.break_rank.tolist(), [4, 3, 2, 0, 0, 1])
        self.assertTrue(x.down_rank.eq(0).all())
        self.assertTrue(x.any_record.all())
        self.assertFalse(x.ready.iloc[0])
        self.assertFalse(x.admitted.iloc[3])

    def test_match_missing_weights_and_remove_unmatched_cells(self):
        # Lost: 2 in decile 1 and 1 in decile 2. Kept: 1 and 3.
        # Deciles -1 (unknown), 4, and 5 do not participate in comparisons.
        t = pd.DataFrame(dict(date=pd.Timestamp("2025-01-03"),
                              cap_rank=[1, 1, 2, 1, 2, 2, 2, -1, -1, 4, 5],
                              later_kind=["other", "absent", "absent"]+["stock"]*4+
                              ["absent", "stock", "stock", "absent"]))
        for field in CHECKS:
            t[field] = [1, 0, 0, 1, 0, 0, 0, 1, 0, 1, 1]
        r = pair_rates(t)
        self.assertTrue(r.cells.eq(2).all() and r.missing_matched.eq(3).all())
        self.assertTrue(r.retained_matched.eq(4).all())
        np.testing.assert_allclose(r.missing_matched_pct, 100/3)
        np.testing.assert_allclose(r.retained_matched_pct, 200/3)
        self.assertTrue(pair_rates(t[t.cap_rank.ge(4)]).missing_matched_pct.isna().all())
        self.assertTrue(pair_rates(t[t.later_kind.eq("stock")]).cells.eq(0).all())


if __name__ == "__main__":
    unittest.main()
