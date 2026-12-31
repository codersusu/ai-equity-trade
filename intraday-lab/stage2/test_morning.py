"""SIP message controls, including opening-print and fractional-share cases."""
import gzip
import io
import unittest

import pandas as pd
import numpy as np

from morning_io import Collector
from morning_check import intersections, sip_features
from taq_io import NS, extract
from test_taq import table


class OpenBins(unittest.TestCase):
    def test_absence_does_not_make_zero_volume(self):
        x = pd.DataFrame(dict(symbol=list("AAABB"), part=[0, 1, 2, 0, 2], first=11.,
                              high=13., last=[11., 12., 13., 11., 12.], volume=[100., 100., 199.5, 1., 102.]))
        units = sip_features(x)
        self.assertEqual(units.at["A", "cap15"], 1.)
        self.assertEqual(units.at["A", "dv15"], 1100.+1200.+13.*199.5)
        self.assertTrue(np.isnan(units.at["B", "dv15"]))
        off = pd.Series([False, False, False])
        self.assertTrue(np.isnan(intersections(off, off)["jaccard"]))
        self.assertAlmostEqual(intersections(~off, pd.Series([True, False, True]))["jaccard"], 2/3)

    def test_compare_raw_screens_and_respect_cuts(self):
        def stamp(h, r, flag, cond="00"):
            return ("A", h*NS, r, flag, cond, "C", "N")
        items = [stamp(92959, 30, "    "), stamp(93000, 1, "    "), stamp(93000, 0, " O  "),
                 stamp(93001, 7, "   Q"), stamp(93002, 12, " F I"), stamp(93000, 3, "    "),
                 stamp(93500, 8, "   F"), stamp(93500, 5, "  E "), stamp(93500, 10, "   I"),
                 stamp(94000, 3, " O F"), stamp(94459, 2, "    "), stamp(94500, 99, "    "),
                 stamp(94100, 4, "    ", "08"), stamp(94100, 5, "  LO")]
        raw = gzip.decompress(table(items, len(items)).getvalue()).replace(b"|12|112.", b"|0.5|112.")
        last = None
        for n in (70, 127, 8000):
            x = Collector()
            trades, count, _, _ = extract(io.BytesIO(gzip.compress(raw)), "20260701", n, extra=x)
            self.assertEqual((len(trades), count, x.scope), (2, 14, 12))
            t = x.finish().set_index(["variant", "part"])
            self.assertEqual(t.at[("regular", 0), "first"], 101)
            self.assertEqual(t.at[("open", 0), "first"], 100)
            self.assertEqual(t.at[("open", 0), "high"], 112)
            self.assertEqual(t.at[("open", 0), "fractional"], 1)
            self.assertEqual(t.at[("regular", 0), "volume"], 24.5)
            self.assertEqual(t.at[("open_ex_I", 0), "volume"], 36.)
            self.assertEqual(t.at[("regular", 1), "last"], 110)
            self.assertEqual(t.at[("ex_I", 1), "last"], 108)
            self.assertEqual(t.at[("open", 2), "last"], 102)
            self.assertEqual(t.at[("open", 2), "trades"], 2)
            if last is not None:
                pd.testing.assert_frame_equal(t, last)
            last = t


if __name__ == "__main__":
    unittest.main()
