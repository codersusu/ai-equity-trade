"""Synthetic tests of the SIP symbology and first-trade clock screens."""
import gzip
import io
import unittest

import pandas as pd

from taq_io import HEADER, NS, codes, extract, trade_trailer
from taq_check import KEY, mark, summary


def table(rows, count):
    lines = ["|".join(HEADER)]
    for sym, stamp, sequence, conditions, correction, source, stop in rows:
        rec = [stamp, "X", sym, conditions, 12, 100.+sequence, stop, correction, sequence,
               "a", source, "", stamp-200, "", 0]
        lines.append("|".join(map(str, rec)))
    lines.append(f"END|20260701|{count}"+"|"*(len(HEADER)-3))
    return io.BytesIO(gzip.compress(("\r\n".join(lines)+"\r\n").encode()))


class PublicTrades(unittest.TestCase):
    def test_padded_trade_footer(self):
        x = b"END|20260701|154938670|||||||||||||"
        for raw in (x, x[:-1]+b"\r\n"):
            self.assertEqual(trade_trailer(raw, "20260701"), 154938670)
        for raw in (x+b"|", x+b"1", x[:-2], x.replace(b"701", b"702")):
            with self.assertRaises(ValueError):
                trade_trailer(raw, "20260701")

    def test_sip_symbols_not_guessed(self):
        def master(second):
            lines = ["Symbol|SIP_Symbol|Tape|Security_Type|Test_Symbol_Flag",
                     "ABC|ABC|C|A|N", f"ABC D|{second}|C|A|N", "END|20260701|2||"]
            return io.BytesIO(gzip.compress("\r\n".join(lines).encode()))
        x = codes(master("ABCD"), "20260701")
        self.assertEqual(list(x.sip), ["ABC", "ABCD"])
        with self.assertRaises(ValueError):
            codes(master("ABC"), "20260701")

    def test_sequence_and_conditions(self):
        k = 94600*NS
        data = [("ABC", k-1, 1, "    ", "00", "C", "N"),
                ("ABC", k, 2, "   L", "00", "C", "N"),
                ("ABC", k, 3, "    ", "01", "C", "N"),
                ("ABC", k+100, 8, "   F", "00", "C", "N"),
                ("ABC", k+100, 4, "   I", "00", "C", "N"),
                ("ABC", k+100, 6, "   E", "00", "C", "N"),
                ("ABC", k+100, 9, "   E", "00", "N", " "),
                ("XYZ", k, 1, "    ", "00", "C", "Y"),
                ("XYZ", k+1, 2, "@ FI", "00", "N", " "),
                ("XYZ", k+2, 4, "   O", "00", "N", " "),
                ("XYZ", k+3, 5, "  @ ", "00", "N", " ")]
        for block in (1, 149, 10000):
            trades, count, scope, keep = extract(table(data, len(data)), "20260701", block)
            self.assertEqual((count, scope, keep), (11, 10, 5))
            self.assertEqual(trades.seq.tolist(), [6, 4, 5, 2])
            self.assertEqual(trades.wait_s.tolist(), [100./NS, 100./NS, 3./NS, 1./NS])
            self.assertTrue(trades.hhmm.eq(946).all())
            self.assertTrue(trades.loc[trades["sample"].eq("regular"), "odd"].all())
        with self.assertRaises(AssertionError):
            extract(table(data, 7), "20260701")

    def test_share_constraint_and_two_legs(self):
        names = pd.DataFrame(dict(day="20260701", symbol=["ABC", "DEF"],
                                  dollars=9000., plan=[30, 40]))
        grid = pd.DataFrame(dict(day="20260701", symbol=["ABC", "ABC", "DEF", "DEF"],
                            hhmm=[946, 1555]*2, mid=100., ask=100.10, bid=99.90, bs=35, az=45)).set_index(KEY)
        tape = pd.DataFrame(dict(price=[100.10, 99.90, 100., 100.], wait_s=[.1, .2, .5, 1.],
                                odd=[False, True, False, False]), index=grid.index)
        rows = mark("original", "X", names, (2., 2., 4., 6.), grid, tape)
        self.assertAlmostEqual(rows.delta.iat[0], 0.)
        self.assertAlmostEqual(rows.delta.iat[1], 20.)
        both = summary(rows, False)
        self.assertEqual((both["matched"], both["enough"],
                          both["above_base"]), (2, 1, 1))
        quick = summary(rows, True)
        self.assertEqual((quick["matched"], quick["touches_odd"]), (1, 1))
        missing = mark("fixed", "X", names, (2., 2., 4., 6.), grid, tape.iloc[:1])
        self.assertFalse(missing.observed.any())
        self.assertFalse(missing.sized.any())
        empty = mark("thin", "X", names.iloc[:0], (2., 2., 4., 6.), grid, tape)
        self.assertEqual(summary(empty, False)["matched"], 0)


if __name__ == "__main__":
    unittest.main()
