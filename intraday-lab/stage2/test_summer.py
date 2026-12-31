"""Boundary and overlap tests independent of archived prices."""
from collections import Counter
import io
import unittest
import zipfile

import numpy as np
import pandas as pd

from later_io import reduce_bars, stamps
from later import overnight
from summer import CLOCK, FIELDS, USE, compare, window
from summer_io import Tail


class SummerSchedules(unittest.TestCase):
    def test_seek_tail(self):
        target = io.BytesIO()
        with zipfile.ZipFile(target, "w") as archive:
            archive.writestr("a", b"sample")
            archive.writestr("b", b"another")
        data = target.getvalue()
        with zipfile.ZipFile(Tail(len(data), data[data.index(b"PK\x01\x02"):])) as view:
            self.assertEqual(view.namelist(), ["a", "b"])
            self.assertEqual(view.infolist()[0].header_offset, 0)
            self.assertEqual(view.infolist()[1].header_offset, 37)

    def test_prewarm(self):
        expected = ["2026-07-01", "2026-07-15", "2026-08-03", "2026-08-18"]
        combined = []
        for v, date in zip([*USE, 89], expected):
            cal, days = window(v)
            self.assertEqual(cal.dates[days[0]], pd.Timestamp(date))
            self.assertEqual(sum(cal.full[:days[0]]), 20)
            if v in USE:
                combined.extend(cal.dates[days][cal.dates[days] >= USE[v][0]])
        self.assertEqual(list(CLOCK.dates), combined)
        self.assertEqual(len(combined), 43)
        self.assertNotIn(pd.Timestamp("2026-07-03"), combined)

    def test_cutoff_and_partial_date(self):
        cal, days = window(7)
        times = pd.to_datetime(["2026-06-30 15:59:59", "2026-06-30 16:00:00", "2026-07-01 09:15:00",
                                "2026-07-01 09:15:01", "2026-07-30 16:00:00", "2026-07-31 09:14:00"])
        kept = overnight(pd.DataFrame({"reported_et": times}), cal, days[0])
        self.assertEqual(kept.index.to_list(), [1, 2])
        self.assertTrue(kept.i.eq(days[0]).all())
        slots = stamps(cal)
        data = pd.DataFrame(dict(Datetime=[slots[-1], "2026-07-31T13:30:00+0000"],
                                 Open=20., High=30., Low=20., Close=21., Volume=500.))
        observed = reduce_bars(data, "SYM", slots, Counter(), cal)
        self.assertEqual(observed.bars.sum(), 1)
        self.assertEqual(observed.iloc[-1].x385, 20.)

    def test_common_and_missing(self):
        date = pd.Timestamp("2026-07-16")
        def example(symbols, prices):
            grid = pd.MultiIndex.from_product([[date], list(symbols)], names=["date", "symbol"])
            raw = pd.DataFrame(1., index=grid, columns=FIELDS)
            raw["o20"] = prices
            df = raw.reset_index().assign(rule="N.up", event="sample", cik=12)
            return raw, pd.DataFrame({"date": [date]}), df
        x = example("ABCD", [100., 100., np.nan, 101.])
        y = example("ABCE", [100.01, 100.02, 98., 101.])
        fields, orders = compare(7, 17, x, y)
        row = pd.DataFrame(fields).set_index("field").loc["o20"]
        self.assertEqual((row.both, row.above_bp, row.right_gain), (2, 1, 1))
        selected = pd.DataFrame(orders).set_index("rule").loc["N.up"]
        self.assertEqual((selected.common, selected.older_only, selected.newer_only), (3, 1, 1))
        self.assertEqual((selected.base_price_change, selected.volume_change), (3, 0))


if __name__ == "__main__":
    unittest.main()
