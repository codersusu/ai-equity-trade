"""Issuer recurrence and vintage alignment, independent of market data."""
import unittest

import pandas as pd
import episode_io as src
import episodes
from case_evidence import links


class TestEventRecurrence(unittest.TestCase):
    def test_connections_are_transitive_and_restart_at_split(self):
        rows = pd.DataFrame(dict(window=["a"]*5+["b"], date=pd.date_range("2024-01-02", periods=6),
                                 symbol=["A", "B", "A", "A", "A", "A"], cik=[1, 2, 1, 1, 1, 1],
                                 day=[1, 2, 6, 11, 17, 18], pnl=[2., 3., -2., 5., -4., 7.]))
        grouped = episodes.group_by_issuer(rows)
        self.assertEqual(list(grouped["first"]), [1, 1, 0, 0, 1, 1])
        self.assertEqual(list(grouped.episode), [1, 1, 1, 1, 2, 1])
        self.assertEqual(list(grouped.net_in_group), [5., 3., 5., 5., -4., 7.])
        self.assertEqual(episodes.remove_positive(grouped.iloc[:5], ["cik", "episode"], 5), -4.)

    def test_receipt_limits_and_tie_break(self):
        sample = pd.DataFrame(dict(cik=[12], date=[pd.Timestamp("2024-01-10")],
              previous=[pd.Timestamp("2024-01-09 16:00")], since=[pd.Timestamp("2024-01-03 09:15")],
              cut=[pd.Timestamp("2024-01-10 09:15")]))
        times = pd.to_datetime(["2024-01-03 09:15", "2024-01-09 15:59", "2024-01-10 09:15",
                                "2024-01-10 09:15", "2024-01-10 09:16"])
        pages = pd.DataFrame(dict(cik=[12]*5, filed=times.normalize(), accepted=times, ok=[True]*5,
                                  accession=["e", "b", "c", "a", "d"], items=["7.01"]*5))
        x = src.assign(sample, pages).iloc[0]
        self.assertEqual((x["kind"], x["matches"], x["accession"]), ("overnight", 3, "a"))
        y = src.assign(sample, pages.iloc[:2]).iloc[0]
        self.assertEqual((y["kind"], y["matches"]), ("prior", 1))
        z = src.assign(sample, pages.iloc[:1]).iloc[0]
        self.assertEqual((z["kind"], z["matches"]), ("none", 0))
        pages.loc[0, "ok"] = False
        bad = src.assign(sample, pages).iloc[0]
        self.assertEqual((bad["kind"], bad["accession"]), ("unknown", ""))

    def test_case_parser_keeps_earnings_requirement_by_default(self):
        blob = (b'<p>Item 7.01: material</p><tr><td><a href="/Archives/edgar/data/12/1234/a.htm">'
                b'a.htm</a></td><td>8-K</td></tr>')
        with self.assertRaises(AssertionError):
            links(blob, 12, "12-34")
        self.assertEqual(links(blob, 12, "12-34", earnings=False)[0], "7.01")
