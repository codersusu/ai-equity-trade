"""Independent examples for cross-facility clocks, absence and weighting."""
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from zipfile import ZipFile, ZIP_DEFLATED

import numpy as np
import pandas as pd

from finra_check import HEADER
import venue_data as source
import venue_check as study
import holdout_tape as matched
import holdout_tape_io as periods
import season_tape as recent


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

    def test_share_one_zip_between_three_independent_reductions(self):
        body = packet(["Q|SPY|20260401|10:31:01|S|3|92||",
                       "Q|SPY|20260401|10:32:00|E|50|100||"])
        later = self.target.assign(minute=62, key="SPY|20260401|10:32")
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            ref = SimpleNamespace(file="check.zip", month="2026-04", url="example", center="Q",
                                  bytes=len(body.getbuffer()))
            locations = [path/"first", path/"second", path/"combined"]
            both = pd.concat([self.target, later], ignore_index=True)
            for grid, target in zip([self.target, later, both], locations, strict=True):
                target.mkdir()
                with redirect_stdout(StringIO()):
                    source.write_panel(ref, grid, body, "a"*64, target, path/"unused", 0)
                result = pd.read_parquet(target/"check.zip.parquet")
                self.assertEqual(list(result.minute), list(grid.minute))
            self.assertEqual(pd.read_parquet(locations[1]/"check.zip.parquet").volume.iat[0], 50.)
            self.assertEqual(pd.read_parquet(locations[2]/"check.zip.parquet").volume.tolist(), [3., 50.])

    def test_clock_comparison_does_not_impute_missing_pairs(self):
        days = pd.to_datetime(["2026-08-03", "2026-08-12"])
        orders = pd.DataFrame(dict(window="summer", rule="N.down", date=days, symbol="A",
                                   qty=30, pnl=[15., -7.]))
        data = {(d, "A", m): SimpleNamespace(wait=0, first=100.+m/100., last=102., volume=50, volume12=25)
                for d in days for m in (16, 20, 25, 385)}
        del data[(days[0], "A", 16)]
        paired = recent.compare(orders, data)
        self.assertEqual(paired.complete.to_list(), [0, 0, 0, 1, 1, 1])
        report = recent.report(paired)
        full = report[report.subset.eq("full") & report.match.eq("all_clocks")]
        self.assertEqual(full.excluded_usd.tolist(), [15., 15., 15.])
        self.assertEqual(full.enough60.tolist(), [1, 1, 1])
        self.assertTrue(full.first_usd.gt(full.stress_usd).all())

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

    def test_combine_only_when_both_sides_are_visible(self):
        date = pd.Timestamp("2024-11-08")
        book = pd.DataFrame(dict(rule="N.up", symbol=["ABC", "DEF", "GHI"], date=date,
                    entry_min=16, exit_min=[385, 385, 390], exit_plan=385, mark=385, qty=80,
                    gross_bp=40., pnl=[-20., 25., -5.], contribution=[-.002, .0025, -.0005],
                    outage=[0, 0, 1]))
        buy = SimpleNamespace(wait=1, first=40., last=42., volume=100, volume12=80, venues=1)
        sell = SimpleNamespace(wait=22, first=41., last=43., volume=80, volume12=0, venues=1)
        one = {(date, "ABC", 16): buy, (date, "DEF", 385): sell, (date, "GHI", 16): buy}
        both = {**one, (date, "ABC", 385): sell}
        t = matched.compare(book, one, both)
        row = t.iloc[0]
        self.assertEqual((row.single_pair, row.enough12, row.enough60), (0, 0, 1))
        self.assertTrue(np.isnan(row.single_usd))
        self.assertLess(row.late_entry_usd, 0.)
        self.assertLess(row.stress_usd, row.first_usd)
        self.assertLess(row.first_usd, row.late_exit_usd)
        self.assertLess(row.last_usd, row.late_exit_usd)
        self.assertTrue(t.iloc[1:].first_usd.isna().all())
        summary = matched.summarize(t).set_index("subset")
        self.assertEqual(summary.at["complete_exits", "trades"], 2)
        self.assertEqual(summary.at["complete_exits", "unmatched_usd"], 25.)
        self.assertEqual(summary.at["unconfirmed", "unmatched_usd"], -5.)
        self.assertEqual(summary.at["added", "matched_usd"], -20.)
        self.assertTrue(np.isnan(summary.at["unconfirmed", "first_usd"]))

    def test_target_keys_keep_outage_clock_and_deduplicate_across_rules(self):
        self.assertEqual(len(periods.sources()), 36*7)
        orders = pd.DataFrame(dict(symbol="ACME", entry_min=16, mark=385,
                                  date=pd.to_datetime(["2025-01-02"]*2)))
        self.assertEqual(periods.targets(orders).key.tolist(),
                         ["ACME|20250102|09:46", "ACME|20250102|15:55"])


if __name__ == "__main__":
    unittest.main()
