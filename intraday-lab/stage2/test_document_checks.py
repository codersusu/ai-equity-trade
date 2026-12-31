"""Synthetic tests for publication dates and Tokyo range checks."""
import unittest
from unittest.mock import patch
from io import BytesIO

import numpy as np
import pandas as pd

from accepted import adjudicate, categories, compare_days, group
from accepted_io import extract_links, is_document, stratify
from availability import flags, eligible
from availability_io import page_day
from filing_exceptions import holiday
from tse_io import COLS, page_rows, pieces
from tse_prices import gap_kept, within, summarize


class DisclosureDates(unittest.TestCase):
    def test_sec_exceptions_are_observed_holidays(self):
        for day in ("2012-11-12", "2017-11-10", "2026-11-11"):
            self.assertEqual(holiday(pd.Timestamp(day)), "Veterans Day")
        self.assertEqual(holiday(pd.Timestamp("2025-10-13")), "Columbus Day")
        for day in ("2017-11-11", "2025-10-06", "2026-11-12"):
            with self.assertRaises(ValueError):
                holiday(pd.Timestamp(day))

    def test_index_filing_not_report_date(self):
        x = (b"act123 Filing Date 2025-11-12 Accepted 2025-11-10 18:05:00 "
             b"Period of Report 2025-11-03")
        self.assertEqual(page_day(x, "act123", "2025-11-10 18:05:00"), pd.Timestamp("2025-11-12"))

    def test_edgar_delays(self):
        t = pd.DataFrame(dict(date=pd.Timestamp("2025-11-11"),
            filed=pd.to_datetime(["2025-11-10", "2025-11-11", "2025-11-11", "2025-11-11",
                                  "2025-11-12", None]),
            accepted=pd.to_datetime(["2025-11-10 17:30:00", "2025-11-10 17:30:01",
                "2025-11-11 08:45:00", "2025-11-11 08:45:01", "2025-11-10 18:15:00",
                "2025-11-10 16:00:01"])))
        x = flags(t)
        self.assertEqual(eligible(x, "original").index.tolist(), list(range(6)))
        self.assertEqual(eligible(x, "filed").index.tolist(), [0, 1, 2, 3])
        self.assertEqual(eligible(x, "evening").index.tolist(), [0, 2, 3])
        self.assertEqual(eligible(x, "hour").index.tolist(), [0, 2])

    def test_sgml_document_missing_html_start(self):
        x = b"<DOCUMENT>\n<FILENAME>abc.htm\n<TEXT><body>X</body></html></TEXT></DOCUMENT>"
        self.assertTrue(is_document(x, "https://www.sec.gov/abc.htm"))
        self.assertFalse(is_document(x, "https://www.sec.gov/other.htm"))
        self.assertFalse(is_document(x[:-5], "https://www.sec.gov/abc.htm"))
        self.assertFalse(is_document(b"<html><body>partial", "https://www.sec.gov/sample.htm"))

    def test_calendar_boundaries(self):
        day = pd.Timestamp("2024-01-16")  # previous session is Jan 12
        body = ["2024-01-11", "2024-01-12", "2024-01-14", "2024-01-16", "", "2024-01-17", ""]
        exhibit = ["", "2024-01-12", "", "", "2024-01-17", "2024-01-16", ""]
        tags = ["body", "both", "body", "body", "exhibit", "conflict", "unknown"]
        x = pd.DataFrame(dict(body_date=body, exhibit_date=exhibit, evidence=tags,
                              review_id=range(143, 150), detail_et="2024-01-16 08:00:00", date=day))
        d = compare_days(adjudicate(x))
        self.assertEqual(d.day_check.tolist(), ["before_prior", "possible", "possible", "possible",
                                                "after_trade", "conflict", "unknown"])
        self.assertEqual(d.iloc[-1].stratum, "date_control")
        self.assertTrue(d.prior_date.eq("2024-01-12").all())
        self.assertTrue(pd.isna(d.iloc[-2].published_day))

    def test_other_events_and_unweighted_best_day(self):
        x = pd.DataFrame(dict(lag_days=[-1, 0, 3], items=["2.02", "2.02|9.01", "1.01|2.02|9.01"],
                              window="w", rule="r", stratum="date_control", day_check="possible",
                              date=pd.to_datetime(["2024-01-02", "2024-01-02", "2024-01-03"]),
                              symbol=["ABC", "X", "Y"], pnl=[25., -10., 14.]))
        z = categories(x)
        self.assertEqual(z.report_relation.tolist(), ["after", "same", "before"])
        self.assertEqual(z.item_scope.tolist(), ["results_only", "results_only", "other_items"])
        row = group(z).iloc[0]
        self.assertEqual((row.pnl_usd, row.largest_usd, row.ex_day_usd), (29., 15., 14.))

    def test_selection_not_driven_by_dollars(self):
        dates = pd.date_range("2015-01-01", periods=2081)
        x = pd.DataFrame(dict(detail_et=dates, accession=range(2081), lag_days=[1]*148+[0]*1933))
        y = stratify(x.sample(frac=1, random_state=8))
        self.assertEqual(y.loc[y.review_id.eq(149), "accession"].item(), 148+6)
        self.assertEqual(y.loc[y.review_id.eq(296), "accession"].item(), 2081-7)
        self.assertEqual(y.review_id.gt(0).sum(), 296)

    def test_index_joint_cik_and_exhibit_order(self):
        page = (b"CIK: 0042 CIK: 0054"
                b'<tr><td><a href="/ix?doc=/Archives/edgar/data/54/1234/f.htm">f</a></td><td>8-K</td></tr>'
                b'<tr><td><a href="/Archives/edgar/data/42/1234/e.htm">e</a></td><td>EX-99.2</td></tr>'
                b'<tr><td><a href="/Archives/edgar/data/42/1234/g.htm">g</a></td><td>EX-99.1</td></tr>')
        self.assertEqual([x[0] for x in extract_links(page, "12-34")], ["8-K", "EX-99.2", "EX-99.1"])
        with self.assertRaises(AssertionError):
            extract_links(page, "12-35")


class TokyoRanges(unittest.TestCase):
    def test_partial_download_identity(self):
        def part(data, span, modified="day"):
            stream = BytesIO(data)
            stream.headers = {"Content-Length": "5", "Last-Modified": modified,
                              "Content-Range": "bytes "+span+"/5"}
            stream.status = 206
            return stream
        url = "https://example.test/regular"
        def calls(segment):
            return [part(b"", ""), part(b"abc", "0-2"), segment]
        with patch("tse_io.time.sleep"), patch("tse_io.urlopen") as mock:
            mock.side_effect = calls(part(b"de", "3-4"))
            self.assertEqual(pieces(url, 5, 3), b"abcde")
            for bad in [part(b"cd", "2-3"), part(b"de", "3-4", "revised")]:
                mock.side_effect = calls(bad)
                with self.assertRaises(ValueError):
                    pieces(url, 5, 3)

    def test_regular_sessions_only(self):
        title = "Auction Trades Regular Way Final special quote morning trading session 2026年 9月 8日\n"
        # Fill the regular-way page with other names; skip the later off-exchange table.
        row = "100A 100  資産 NAME   1,101 1,105 1,096 1,102 1,103 1,110 1,100 1,104 0 1 1 1 1\n"
        body = title+row.replace("100A 100", "100A D 100")+row.replace("100A", "100A5")+"3456 100 ignore\n"*3001
        data, _ = page_rows([body, "ToSTNeT\n"+row], "20260908", ["100A.T", "2999.T"])
        self.assertEqual(data.page.tolist(), [1, 0])
        self.assertTrue(data.loc[1, COLS].isna().all())
        self.assertEqual(data.am_o.iat[0], 1101.)
        with self.assertRaises(ValueError):
            page_rows([body], "20260909", ["100A.T"])
        with self.assertRaises(ValueError):
            page_rows([body, body], "20260908", ["100A.T"])

    def test_missing_time_and_half_day(self):
        q = pd.DataFrame(dict(am_l=[90.]*5, am_h=95., pm_l=100., pm_h=106.))
        x = within(pd.Series([95., 95., 106., 100., np.nan]),
                   pd.Series(["11:25", "12:30", "15:20", np.nan, "15:15"]), q)
        self.assertEqual(x.iloc[:3].tolist(), [1., 0., 1.])
        self.assertTrue(x.iloc[3:].isna().all())

    def test_gap_inclusive_and_unobserved(self):
        rules = pd.Series(["N.up.all", "N.down.june", "N.up.june", "N.up.all", "X.turnover"])
        test = gap_kept(rules, pd.Series([.02, -.20, .01999, np.nan, .05]))
        self.assertEqual(test.iloc[:3].tolist(), [1., 1., 0.])
        self.assertTrue(test.iloc[3:].isna().all())

    def test_marked_exits_never_count_as_known(self):
        t = pd.DataFrame(dict(source="s", window="w", rule="r", scenario="base",
                              date=pd.to_datetime(["2026-09-10", "2026-09-10", "2026-09-11"]),
                              filled=100, page=1, prior_page=1, gap_kept=np.nan, open_bp=[10., 11., -10.],
                              anchor_bp=0., entry_in=1., exit_in=[1., 0., 1.],
                              unresolved=[0, 1, 0], pnl=[2., 80., -3.]))
        z = summarize(t).iloc[0]
        self.assertEqual((z.pnl, z.confirmed_yen, z.marked_yen, z.ex_day_yen), (79., -1., 80., -3.))
        self.assertEqual((z.open_10bp, z.exit_out, z.mark_out), (1, 0, 1))


if __name__ == "__main__":
    unittest.main()
