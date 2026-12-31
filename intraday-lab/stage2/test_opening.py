"""Common support, tie ordering and timing for post-hoc controls."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import numpy as np
import pandas as pd

import opening_match as control
import release_check as original


class PairTests(unittest.TestCase):
    def item(self, ticker, **kwargs):
        return SimpleNamespace(**(dict(i=60, symbol=ticker, known=1 if ticker == "AAA" else 2,
                   sp=False, sic=2011, gap=.05, early=.02, rv=4., liquidity=100e6) | kwargs))

    def test_strictly_pretrade_constraints(self):
        x = self.item("AAA")
        peers = [self.item("BB", sp=True), self.item("CC", known=1), self.item("DD", i=59),
                 self.item("EE", gap=-.05), self.item("FF", gap=np.nan), self.item("AAA", known=9)]
        for label, count, y, d in control.compare(x, peers):
            self.assertEqual(count, 0)
            self.assertIsNone(y)
            self.assertTrue(np.isnan(d["radius"]))
        for _, count, _, _ in control.compare(self.item("AAA", gap=np.nan), [self.item("XX")]):
            self.assertEqual(count, 0)

    def test_ties_calipers_and_industry_are_nested(self):
        x = self.item("AAA")
        peers = [self.item("EE", gap=.05, sic=6700), self.item("CC", gap=.07, sic=2411),
                 self.item("BB", gap=.07, sic=2300), self.item("FF", rv=8., liquidity=200e6)]
        t = list(control.compare(x, peers))
        self.assertEqual([y.symbol for _, _, y, _ in t], ["EE", "EE", "BB"])
        self.assertEqual([n for _, n, _, _ in t], [4, 4, 3])
        self.assertAlmostEqual(t[2][3]["radius"], 1.)
        self.assertAlmostEqual(t[2][3]["gap_pp"], -2.)
        for field, outside in [("early", .031), ("gap", .071), ("rv", 8.01), ("liquidity", 49.9e6)]:
            candidates = [self.item("BB", **{field: outside})]
            counts = [n for _, n, _, _ in control.compare(x, candidates)]
            self.assertEqual(counts, [1, 0, 0])

    def test_missing_entry_does_not_change_peer(self):
        x, y = self.item("AAA", cap15=100, c14=100), self.item("BB", cap15=100, c14=100)
        frame = pd.DataFrame(dict(i=[60, 60], symbol=["AAA", "BB"], t385=385, o16=[100, np.nan],
                       v16=4000, x385=[130, 110], v385=5000)).set_index(["i", "symbol"])
        panel = SimpleNamespace(prints=frame)
        pre = [(x, y, dict(peer="BB", symbol="AAA"))]
        with patch.object(control, "premarket", return_value=pre):
            rows = control.observe(panel)
        self.assertEqual(rows[0]["peer"], "BB")
        self.assertAlmostEqual(rows[0]["event_gross_bp"], 3000)
        self.assertTrue(np.isnan(rows[0]["peer_net_bp"]))


class SourceTests(unittest.TestCase):
    def test_record_actual_edgar_index_after_transient_error(self):
        code = "0000000001-20-000001"
        body = (f"<html>Accepted 2020-03-02 07:04:02 CIK: 1 Item 2.02 {code} EX-99"
                "</html>").encode()
        base = original.address(1, code)
        failure = HTTPError(base, 502, "Gateway", {}, None)
        with TemporaryDirectory() as tmp, patch.object(original, "FOLDER", Path(tmp)), \
                patch.object(original.time, "sleep"), patch("builtins.print"), \
                patch.object(original, "urlopen", side_effect=[failure, failure, BytesIO(body)]) as opener:
            item = original.fetch(1, code)
            self.assertEqual(item["url"], base[:-1])
            self.assertEqual(item["detail_et"], "2020-03-02 07:04:02")
            self.assertEqual(original.fetch(1, code, base[:-1]), item)
            self.assertEqual(opener.call_count, 3)
            self.assertEqual(opener.call_args.args[0].full_url, base[:-1])
            with self.assertRaises(KeyError):
                original.fetch(1, code, "https://example.com")


if __name__ == "__main__":
    unittest.main()
