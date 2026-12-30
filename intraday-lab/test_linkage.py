"""Chronological and missing-execution tests for the foreign-market clock."""
import unittest
import pandas as pd
from market import sessions
from linkage import alignment,simulate


class Linkage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.us=sessions("2007-01-01","2026-03-31")

    def test_sunday_and_holiday(self):
        dates=alignment("XTKS",self.us,"2025-01-17","2025-01-23")
        self.assertEqual(dates.loc["2025-01-20","us_day"],pd.Timestamp("2025-01-17"))
        self.assertTrue(dates.loc["2025-01-20","allowed"])
        # Monday was MLK Day in the US. No second trade on Tuesday in Tokyo.
        self.assertFalse(dates.loc["2025-01-21","allowed"])
        self.assertTrue(dates.loc["2025-01-22","allowed"])

    def test_dst_asymmetry(self):
        grid=alignment("XLON",self.us,"2025-03-03","2025-04-04")
        self.assertEqual(grid.loc["2025-03-05","minutes_after_ny_open"],135)
        self.assertEqual(grid.loc["2025-03-19","minutes_after_ny_open"],195)
        self.assertEqual(grid.loc["2025-04-03","minutes_after_ny_open"],135)
        self.assertTrue(grid.loc[grid.allowed,"us_day"].is_unique)

    def test_australia_midnight_boundary(self):
        g=alignment("XASX",self.us,"2025-01-07","2025-01-13")
        self.assertEqual(g.loc["2025-01-07","us_day"],pd.Timestamp("2025-01-06"))
        self.assertEqual(g.loc["2025-01-07","lead_minutes"],120)
        self.assertFalse(g.loc["2025-01-10","allowed"])  # US funeral closure

    def test_order_does_not_depend_on_closing_volume(self):
        d=pd.DataFrame({"shock":[.01,-.01,.00999],"valid":[False,True,True],
                        "price_ok":[True]*3,"dayret":[.1,-.01,.02]},
                       index=pd.bdate_range("2020-01-06",periods=3))
        base=simulate("ISF.L","U",d)
        self.assertEqual(base.daily.orders.tolist(),[1,0,0])
        self.assertEqual(base.trades.outage.sum(),1)
        self.assertAlmostEqual(base.daily.ret.sum(),-.0016)
        self.assertAlmostEqual(simulate("ISF.L","U",d,"outage_5pct").daily.ret.sum(),-.0516)
        self.assertAlmostEqual(simulate("ISF.L","U",d,"price_only").daily.ret.sum(),.0984)
        self.assertAlmostEqual(simulate("ISF.L","D",d).daily.ret.sum(),-.0116)


if __name__=="__main__":
    unittest.main()
