"""Guard the two short, supplemental local-currency experiments."""
from collections import Counter
from types import SimpleNamespace
import unittest

import numpy as np
import pandas as pd

from pacific_io import grid, TORONTO, TOKYO, SHORT, FIELDS, cubes, reduce_cube
from pacific_signals import news_by_window, past, turn_dates, canada_selection, US3
from pacific import order, cashbook, commission, friction
from tokyo_news import disclosure


def sale(**changes):
    defaults = dict(symbol="9999.T", rank=1, reference=2000., known_volume=100000., entry_id=4, exit_id=63,
                    buy=2000., buy_v=100000., late=2000., late_v=100000., sell=2010., sell_v=100000.,
                    end=2005., end_v=100000., last=2010., last_id=64)
    return SimpleNamespace(**{**defaults, **changes})


class TokyoIntegrity(unittest.TestCase):
    def test_grid(self):
        self.assertEqual(len(TOKYO), 113)
        self.assertEqual(len(TORONTO), 69)
        sy = grid("jp")
        self.assertIn("T02:25:00", sy[29])
        self.assertIn("T03:30:00", sy[30])
        self.assertIn("T06:20:00", sy[64])
        self.assertIn("T13:30:00", grid("ca")[0])
        self.assertIn("T14:30:00", grid("ca")[-78])

    def test_zero_and_repeated_slots(self):
        x = grid("jp")
        f = pd.DataFrame([[2., 3., 1., 2., k] for k in (0, 100, 100, 100, 100)], columns=FIELDS)
        f["Datetime"] = x[[0, 1, 1, 2, 4]]
        a = Counter()
        p = reduce_cube("test", cubes(f, "jp", x, a), "jp")
        self.assertEqual(a["duplicates"], 2)
        self.assertEqual(a["zero_volume"], 1)
        self.assertEqual(a["kept"], 2)
        self.assertTrue(np.isnan(p.at[0, "dv0"]))
        self.assertEqual(p.at[0, "v2"], 100)
        self.assertEqual(p.at[0, "o4"], 2)

    def test_short_session_cutoff(self):
        x = grid("ca")
        j = TORONTO.get_loc(SHORT)
        q = pd.DataFrame([[2., 3., 1., 2., 100]]*3, columns=FIELDS)
        q["Datetime"] = x[j*78+np.array([41, 42, 77])]
        p = cubes(q, "ca", x, Counter())
        self.assertEqual(np.isfinite(p[0, j, :]).sum(), 1)

    def test_twenty_prior_only(self):
        prices = pd.Series([1.]*20+[800.]*5+[100.]*20)
        symbols = pd.Series(["a"]*25+["b"]*20)
        y = past(prices, symbols)
        self.assertEqual(y.iloc[20], 1)
        self.assertTrue(y.iloc[25:41].isna().all())
        self.assertEqual(y.iloc[41], 100)

    def test_notice_titles(self):
        self.assertTrue(disclosure("2026年３月期 第1四半期 決算　短信〔日本基準〕（連結）"))
        self.assertFalse(disclosure("(訂正) 2026年３月期　決算短信"))
        self.assertFalse(disclosure("2026年　決算短信　補足"))
        self.assertFalse(disclosure("配当予想について"))

    def test_lunch_excludes_morning_and_after_cutoff(self):
        labels = ["2026-09-18", "2026-09-21", "2026-09-24"]
        dates = pd.to_datetime(labels)
        r = pd.DataFrame(dict(date=[labels[0], labels[1]]+[labels[2]]*5,
                              symbol=list("abcdefg"), at=["15:30", "08:40", "08:45", "08:46",
                                                           "11:30", "12:15", "12:16"],
                              file_id=np.arange(7)))
        day = dates[-1]
        a, flags = news_by_window(r, [day], set(dates), TOKYO)
        self.assertEqual("".join(a["am", day].symbol), "abc")
        self.assertEqual("".join(a["pm", day].symbol), "ef")
        b, flags = news_by_window(r, [day], {day}, TOKYO)
        self.assertTrue(b["am", day].empty)
        self.assertEqual(flags.covered.tolist(), [0, 1])

    def test_real_month_end(self):
        days = turn_dates()
        self.assertIn(pd.Timestamp("2026-12-31"), days)
        self.assertNotIn(TORONTO[-1], days)
        self.assertIn(pd.Timestamp("2026-09-30"), days)
        self.assertNotIn(TORONTO[0], days)

    def test_all_three_required(self):
        x = pd.DataFrame(dict(move=[.01, .01, .01], reference=[20, 200, 30]), index=US3)
        self.assertEqual(canada_selection(x, "B.3", False), sorted(US3))
        x.loc["XSU.TO", "move"] = np.nan
        self.assertFalse(canada_selection(x, "B.3", False))
        self.assertEqual(canada_selection(x, "M.XQQ", True), ["XQQ.TO"])


class CashTests(unittest.TestCase):
    def test_two_sessions_to_settle(self):
        dates = TOKYO[TOKYO >= "2026-08-18"]
        o, a = cashbook("jp", {"scenario": "base"}, {dates[0]: [sale()]})
        self.assertEqual(o[0]["filled"], 600)
        self.assertAlmostEqual(a[1]["settled"], a[0]["settled"]-o[0]["debit"])
        self.assertAlmostEqual(a[2]["settled"], a[0]["settled"]+o[0]["pnl"])

    def test_exit_is_never_an_entry_requirement(self):
        z = order(sale(sell=np.nan, sell_v=np.nan), "jp", "base", 1500000)
        self.assertEqual(z["postponed"], 1)
        self.assertEqual(z["exit_mark"], "15:20")
        z = order(sale(sell=np.nan, sell_v=np.nan, end=np.nan, end_v=np.nan, last_id=61),
                  "jp", "joint", 1500000)
        self.assertEqual(z["unresolved"], 1)
        self.assertLess(z["pnl"], -.05*z["entry_price"]*z["filled"])

    def test_qty_from_past_bar(self):
        self.assertEqual(order(sale(known_volume=np.nan), "ca", "base", 40000)["status"], "size")
        self.assertEqual(order(sale(known_volume=9999), "jp", "base", 1500000)["status"], "size")
        self.assertEqual(order(sale(late_v=9999), "jp", "joint", 1500000)["status"], "capacity")
        z = order(sale(late_v=20000, end_v=9999), "jp", "joint", 1500000)
        self.assertEqual((z["planned"], z["filled"], z["exit_over"]), (600, 200, 1))
        self.assertGreater(z["extra"], 0)

    def test_gap_cannot_resize_upward(self):
        order1 = order(sale(buy=3000.), "jp", "base", 1500000)
        self.assertEqual(order1["status"], "budget")
        self.assertEqual(order1["filled"], 0)
        self.assertEqual(order(sale(buy=np.nan), "jp", "base", 1500000)["status"], "missing_entry")

    def test_local_costs(self):
        self.assertEqual(commission(2000, 100, "jp", "base"), 176.)
        self.assertEqual(commission(200, 100, "jp", "base"), 88.)
        self.assertEqual(commission(50, 5, "ca", "base"), 1.)
        self.assertEqual(commission(50, 157, "ca", "base"), 1.57)
        self.assertEqual(commission(50, 1, "ca", "base"), .25)
        self.assertEqual(friction(5000, "jp", "tick"), 5.)
        self.assertEqual(friction(5001, "jp", "tick"), 10.)


if __name__ == "__main__":
    unittest.main()
