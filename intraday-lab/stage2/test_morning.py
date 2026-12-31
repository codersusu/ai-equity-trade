"""SIP message controls, including opening-print and fractional-share cases."""
import gzip
import io
import unittest

import pandas as pd

from morning_io import Collector
from taq_io import NS, extract
from test_taq import table


class OpenBins(unittest.TestCase):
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
