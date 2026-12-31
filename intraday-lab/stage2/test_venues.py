"""Independent examples for cross-facility clocks, absence and weighting."""
from io import BytesIO
from types import SimpleNamespace
import unittest
from zipfile import ZipFile, ZIP_DEFLATED

import numpy as np
import pandas as pd

from finra_check import HEADER
import venue_data as source
import venue_check as study


def packet(lines, count=None):
    raw = BytesIO()
    tail = str(len(lines) if count is None else count).encode()
    records = [HEADER, *(s.encode("ascii") for s in lines), tail, b""]
    with ZipFile(raw, "w", ZIP_DEFLATED) as z:
        z.writestr("data.txt", b"\r\n".join(records))
    raw.seek(0)
    return raw


class FacilityTests(unittest.TestCase):
    def setUp(self):
        self.target = pd.DataFrame([["2026-04-01", "SPY", 61, "SPY|20260401|10:31"]],
                                   columns=study.KEYS+["key"])
        self.target["date"] = pd.to_datetime(self.target.date)

    def test_group_before_taking_median(self):
        one = ["Q|SPY|20260401|10:31:03|S|8|110||",
               "Q|SPY|20260401|10:31:00|E|11|80||",
               "Q|SPY|20260401|10:31:00|S|12|90||",
               "Q|SPY|20260401|10:31:58|S|15|99||",
               "Q|SPY|20260401|10:31:00|S|13|120||",
               "Q|SPY|20260401|10:32:00|S|33|222||",
               "Q|SPY|20260402|10:31:00|S|44|229||",
               "Q|QQQ|20260401|10:31:00|S|55|299||"]
        two = ["N|SPY|20260401|10:31:00|E|2|100||", "N|SPY|20260401|10:31:59|S|5|101||"]
        three = ["B|SPY|20260401|10:31:01|S|3.5|170||", "B|SPY|20260401|10:31:59|S|3|105||"]
        parts = []
        for center, entries, valid in (("Q", one, 5), ("N", two, 2), ("B", three, 2), ("D", [], 0)):
            t, check = source.extract(packet(entries), center, self.target)
            self.assertEqual(check["matches"], valid)
            parts.append(t.assign(center=center))
        out = study.assemble(parts)
        self.assertEqual(len(out), 1)
        mark, = out.itertuples()
        self.assertEqual((mark.first, mark.wait, mark.last, mark.age), (95., 0, 103., 0))
        self.assertEqual((mark.volume12, mark.volume, mark.venues), (49.5, 72.5, 3))

    def test_refuse_wrong_center_and_bad_count(self):
        text = ["N|SPY|20260401|10:31:01|S|3|92||"]
        with self.assertRaises(ValueError):
            source.extract(packet(text), "B", self.target)
        with self.assertRaises(ValueError):
            source.extract(packet(text, 0), "N", self.target)

    def test_incomplete_pairs_and_unavailable_reference(self):
        tag = SimpleNamespace(wait=1, first=200., volume=100, volume12=1)
        absent = study.matched(tag, None, 50, "SPY", 386)
        self.assertEqual((absent["entry"], absent["exit"]), (1, 0))
        self.assertTrue(np.isnan(absent["gross_bp"]) and np.isnan(absent["net_bp"]))
        no_ref = study.matched(tag, tag, 0, "SPY", 386)
        self.assertEqual(no_ref["gross_bp"], 0.)
        self.assertTrue(np.isnan(no_ref["net_bp"]))
        priced = study.matched(tag, tag, 2, "SPY", 386)
        self.assertLess(priced["stress_bp"], priced["net_bp"])
        self.assertLess(priced["net_bp"], 0.)
        self.assertEqual((priced["size_observed"], priced["size_12"]), (1, 0))

    def test_full_event_mean_excludes_incomplete_day(self):
        data = pd.DataFrame(dict(period="extension", signal="calendar", timing="pooled", rule="M.core",
                          date=[1]*3+[2]*3, wait_in=0., wait_out=0., size_observed=0., size_12=0.,
                          gross_bp=[100., 200., np.nan, 30., 0., -60.],
                          net_bp=[95., 195., np.nan, 25., -5., -65.],
                          stress_bp=[90., 190., np.nan, 20., -10., -70.]))
        out = study.report_alternate(data).iloc[0]
        self.assertEqual((out.seen, out.all_clocks, out.all_priced), (5, 1, 1))
        self.assertEqual((out.gross_full_bp, out.net_full_bp, out.stress_full_bp), (-10., -15., -20.))
        self.assertTrue(np.isnan(out.net_ex_best_bp))

    def test_dates_and_frozen_target_list(self):
        self.assertEqual(len(source.sources()), 77)
        target = source.targets("2026-11", None)
        self.assertNotIn(pd.Timestamp("2026-11-27"), set(target.date))
        self.assertEqual(set(target.loc[target.symbol.eq("SPY"), "minute"]), set(source.TIMES))
        self.assertEqual(set(target.loc[target.symbol.eq("AAPL"), "minute"]), {16, 385})
        self.assertTrue(target.key.is_unique)


if __name__ == "__main__":
    unittest.main()
