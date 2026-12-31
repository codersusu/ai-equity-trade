"""Synthetic tests of sample reading and time ordering, no quote files needed."""
import gzip
import io
import unittest

import pandas as pd

from nbbo_io import CUTS, HEADER, Reader, extract, security


def fixture(stamps):
    parts = ["|".join(HEADER)]
    for sym, stamp, seq, p in stamps:
        row = dict(Time=stamp, Symbol=sym, Sequence_Number=seq, Bid_Price=0, Offer_Price=0,
                   Best_Bid_Price=p, Best_Bid_Size=40, Best_Offer_Price=p+.1, Best_Offer_Size=80,
                   Best_Offer_Quote_Condition="R", LULD_NBBO_Indicator="A")
        row["Best Bid Quote Condition"] = "R"
        parts.append("|".join(str(row.get(k, "")) for k in HEADER))
    parts.append(f"END|20260701|{len(stamps)}"+"|"*(len(HEADER)-3))
    return ("\r\n".join(parts)+"\r\n").encode()


def split(data, n):
    blocks = (data[i:i+n] for i in range(0, len(data), n))
    return io.BufferedReader(Reader(blocks), buffer_size=16)


class ReadTAQ(unittest.TestCase):
    def test_strict_before_and_sequence(self):
        time = CUTS[0]
        events = [("A", time-2, 1, 200.), ("A", time-1, 2, 201.),
                  ("A", time-1, 4, 202.), ("A", time, 5, 203.),
                  ("AA", time-3, 10, 100.), ("NA", CUTS[-1], 11, 209.)]
        payload = fixture(events)
        for block in (1, 64, 83, 106, 170, 9000):
            with split(gzip.compress(payload), 31) as source:
                out, n, errors = extract(source, "20260701", block)
            self.assertEqual(len(events), n)
            self.assertEqual(errors, 0)
            self.assertEqual(out.symbol.to_list(), ["A", "A", "AA"])
            self.assertEqual(out.bid.to_list(), [202., 203., 100.])
            self.assertEqual(out.bs.to_list(), [40, 40, 40])
            self.assertEqual(out.slot.to_list(), [0, 1, 0])

    def test_no_assumption_of_sorted_messages(self):
        t = CUTS[0]
        rows = [("A", t-4, 1, 1.), ("A", t-1, 90, 8.), ("A", t-1, 21, 7.),
                ("A", t-4, 11, 3.), ("NA", t-2, 20, 1.)]
        whole, n, changed = extract(io.BytesIO(gzip.compress(fixture(rows))), "20260701")
        self.assertEqual(whole.seq.to_list(), [90, 20])
        self.assertEqual(whole.symbol.to_list(), ["A", "NA"])
        self.assertEqual((n, changed), (5, 2))
        partial, _, _ = extract(io.BytesIO(gzip.compress(fixture(rows))), "20260701", 75)
        pd.testing.assert_frame_equal(whole, partial)

    def test_footer_or_crc_error_is_fatal(self):
        row = fixture([("M", CUTS[0]-1, 2, 2.)])
        with self.assertRaises(ValueError):
            extract(io.BytesIO(gzip.compress(row)), "20260702")
        with self.assertRaises(EOFError):
            extract(io.BytesIO(gzip.compress(row)[:-7]), "20260701")

    def test_master(self):
        data = (b"Symbol|Security_Type|Test_Symbol_Flag|Round_Lot|Tape\n"
                b"QQQ|ETF|N|40|C\nEND|20260701|1||")
        out = security(io.BytesIO(gzip.compress(data)), "20260701")
        self.assertEqual(out.symbol.to_list(), ["QQQ"])
        self.assertEqual(out.lot.to_list(), [40])


class DirectSpread(unittest.TestCase):
    def test_change_at_clock_zero_quantity_and_crossed_do_not_disappear(self):
        from nbbo_check import build_grid, elapsed, pair
        import numpy as np
        rows = [("XYZ", CUTS[0]-40*10**9-1, 10, 99.95), ("XYZ", CUTS[0], 11, 100.05),
                ("XYZ", CUTS[1]+1, 12, 0.), ("XYZ", CUTS[2]+1, 13, 101.),
                ("XYZ", CUTS[-8]-40*10**9-100, 14, 199.95)]
        quotes, _, _ = extract(io.BytesIO(gzip.compress(fixture(rows))), "20260701", 100)
        quotes = quotes.assign(lot=40, kind="ETF", test="N", tape="B")
        quotes.loc[quotes.seq.eq(12), "bs"] = 0
        quotes.loc[quotes.seq.eq(13), "ask"] = 90.
        grid = build_grid(quotes, ["XYZ", "Q"], "20260701")
        self.assertEqual(len(grid), 2*len(CUTS))
        self.assertEqual(grid.loc[grid.symbol.eq("Q"), "reason"].unique().tolist(), ["absent"])
        self.assertEqual(grid.loc[grid.symbol.eq("XYZ"), "reason"].tolist()[:5],
                         ["usable", "usable", "one_sided", "crossed", "crossed"])
        def values(delay):
            return pair(grid, "M", ["XYZ"], 7., delay, 5000., 12.).iloc[0]
        self.assertEqual(values(0).shares, 50)
        self.assertAlmostEqual(values(0).total_bp, 7.5, places=7)
        self.assertTrue(values(0).above_base)
        self.assertTrue(values(0).buy_ok)
        self.assertFalse(values(0).both_ok)
        planned = pd.Series([30], index=pd.MultiIndex.from_tuples([("20260701", "XYZ")],
                                                                 names=["day", "symbol"]))
        smaller = pair(grid, "M", ["XYZ"], 7., 0, 5000., 12., planned=planned).iloc[0]
        self.assertEqual(smaller.shares, 30)
        self.assertTrue(smaller.both_ok)
        self.assertAlmostEqual(smaller.total_bp, values(0).total_bp)
        with self.assertRaises(ValueError):
            pair(grid, "M", ["XYZ"], 7., 0, 5000., 12., planned=planned.iloc[:0])
        self.assertAlmostEqual(values(1).total_bp, 17.5, places=7)
        self.assertTrue(values(1).above_stress)
        self.assertTrue(np.isnan(values(5).total_bp))
        self.assertTrue(np.isnan(values(15).total_bp))
        self.assertEqual(elapsed(100000000000000)-elapsed(95959999999999), 1)
        self.assertEqual(values(0).age_s, 100e-9)
