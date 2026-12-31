"""Small manufactured examples only. No market data or network access."""
from hashlib import sha256
import unittest

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from raw_tickets import audit, group_marks, referenced_bars
from verify_decisions import resolve, windows


class RawRecords(unittest.TestCase):
    def test_exact_duplicates_conflicting_keys_invalid_high_and_zero_volume(self):
        time = pd.Timestamp("2022-05-04")
        rows = [(0, 10, 11, 9, 10, 1)]*2+[(1, 10, 11, 9, 10, 2), (1, 10, 11, 9, 10, 3),
                                         (2, 10, 11, 9, 12, 4), (3, 10, 11, 9, 10, 0)]
        frame = pd.DataFrame(rows, columns="minute open high low close volume".split())
        frame = frame.assign(session=time, ticker="AAA")
        marks, stats = group_marks(frame, len(rows))
        self.assertEqual(marks, {("2022-05-04", "AAA"): {0: (10, 10, 1)}})
        self.assertEqual([stats[k] for k in ("exact", "conflicts", "invalid", "retained")], [1, 1, 2, 1])

    def test_new_york_summer_winter_and_auction(self):
        times = ["2022-01-03 14:30", "2022-07-06 13:29", "2022-07-06 13:30",
                 "2022-07-06 19:59", "2022-07-06 20:00", "2022-07-06 13:31", "2022-07-07 13:31"]
        frame = pd.DataFrame(dict(timestamp=pd.to_datetime(times, utc=True), ticker=["AAA"]*5+["BBB", "AAA"],
                                  open=10., close=10., high=11., low=9., volume=1.))
        buf = pa.BufferOutputStream()
        pq.write_table(pa.Table.from_pandas(frame), buf)
        keys = {(pd.Timestamp(day), "AAA") for day in ("2022-01-03", "2022-07-06")}
        marks, counts = referenced_bars(pa.BufferReader(buf.getvalue()), keys)
        self.assertEqual((counts["raw"], counts["rows"]), (7, 3))
        self.assertEqual(list(marks["2022-01-03", "AAA"]), [0])
        self.assertEqual(list(marks["2022-07-06", "AAA"]), [0, 389])


class Ticket(unittest.TestCase):
    def setUp(self):
        self.t = dict(date="2024-06-05", rule="N.up", symbol="AAA", group="stock", entry_min=16,
                      entry_plan=16, decide=15, exit_plan=385, exit_min=385, budget=1120., requested=100,
                      qty=100, gross=100., commission=2., regulatory=.07, outage=0, outage_cost=0.,
                      spread=.42, slip=.42, gross_bp=1000., pnl=97.09, buy_pct=1., sell_pct=.5)
        self.b = {i: (10., 10., 2000) for i in range(10, 15)}
        self.b.update({16: (10., 10., 10000), 385: (11., 11., 20000)})
        self.m = {k: self.t[k] for k in ("date", "rule", "symbol", "entry_min", "budget")}

    def test_limits_and_minute_before_entry(self):
        # The decision is at 09:45, so 09:45 volume and price must have no effect.
        self.b[15] = (20., 20., 1)
        self.assertFalse(audit(self.t, self.b, sha256())["over_one"])
        self.t["budget"] = 2000.
        self.assertEqual(audit(self.t, self.b, sha256())["limited"], 1)
        self.b[10] = (10., 10., 1999)
        with self.assertRaises(AssertionError):
            audit(self.t, self.b, sha256())

    def test_entry_size_and_missing(self):
        self.b.pop(16)
        self.assertEqual(audit(dict(self.m, reason="missing_entry"), self.b, sha256())["missing_entry"], 1)
        self.m["budget"] = 2.
        self.assertEqual(audit(dict(self.m, reason="size"), self.b, sha256())["size"], 1)
        with self.assertRaises(AssertionError):
            audit(dict(self.m, reason="missing_entry"), self.b, sha256())

    def test_delayed_exit_and_liquidity(self):
        self.b.pop(385)
        self.b[387] = (11., 11., 5000)
        self.t.update(exit_min=387, sell_pct=2.)
        c = audit(self.t, self.b, sha256())
        self.assertEqual((c["delayed_exits"], c["over_one"]), (1, 1))
        self.b[386] = (11., 11., 5000)
        with self.assertRaises(AssertionError):
            audit(self.t, self.b, sha256())

    def test_unconfirmed_is_marked_not_sold_at_auction(self):
        self.b.pop(385)
        self.b[384] = (11.5, 11., 312)
        self.t.update(exit_min=390, outage=1, outage_cost=5.5, pnl=91.59, sell_pct="")
        self.assertEqual(audit(self.t, self.b, sha256())["unconfirmed"], 1)
        self.t["outage_cost"] = 0.
        with self.assertRaises((ValueError, AssertionError)):
            audit(self.t, self.b, sha256())

    def test_corrupted_gross_or_turnover(self):
        for name in ("gross", "spread", "regulatory", "pnl"):
            with self.subTest(field=name), self.assertRaises(ValueError):
                audit({**self.t, name: self.t[name]+.01}, self.b, sha256())


class FilingWindows(unittest.TestCase):
    def setUp(self):
        self.monday, self.friday = pd.Timestamp("2025-01-13"), pd.Timestamp("2025-01-10")
        self.crosswalk = pd.DataFrame({"cik": [1, 2], "sic": [4100, 0]}, index=["A", "B"])
        r = pd.to_datetime(["2025-01-10 15:59:59", "2025-01-10 16:00:00", "2025-01-13 09:15:00",
                            "2025-01-13 09:15:01"])
        results = pd.DataFrame({"cik": [1]*4, "accession": ["0", "b", "a", "1"], "score": 1.}, index=r)
        e = pd.date_range(self.friday, self.monday, freq="D")
        eps = pd.DataFrame(dict(cik=[2, 1, 1, 1], accession=["e", "f", "g", "h"], score=[1., 2., 4., 7.]), index=e)
        self.files = dict(results=results, eps=eps, buy=eps.assign(filed_symbol=["B", "A", "C", "A"]))

    def test_inclusivity_filing_day_and_ties(self):
        choices, counts = resolve(self.crosswalk, windows(self.files, self.monday, self.friday, True))
        self.assertEqual(choices["A", "results"][1], "a")
        self.assertEqual(choices["A", "buy"][1], "f")
        self.assertEqual(choices["A", "eps"][1], "g")
        self.assertEqual(counts["results_seen"], 2)
        self.assertEqual((counts["buy_seen"], counts["buy_linked"]), (3, 1))
        self.assertEqual(len(choices), 3)

    def test_short_previous_day_does_not_allow_overnight_signal(self):
        choices, counts = resolve(self.crosswalk, windows(self.files, self.monday, self.friday, False))
        self.assertNotIn(("A", "results"), choices)
        self.assertEqual(counts["eps_seen"], 3)


if __name__ == "__main__":
    unittest.main()
