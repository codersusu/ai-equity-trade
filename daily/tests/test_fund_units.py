from datetime import date
from decimal import Decimal as D
from unittest import TestCase
from unittest.mock import Mock

from audit import fund_units as units


class MandateTests(TestCase):
    def test_ticker_identity_and_mandate_must_both_match(self):
        row = {
            "Class Ticker": "SPLG",
            "Class ID": units.CLASS,
            "Series ID": units.SERIES,
            "CIK Number": str(units.CIK),
            "Series Name": "before",
        }
        units.check_series([row], "before")
        for rows, name in [
            ([row], "after"),
            ([row, row], "before"),
            ([{**row, "Class Ticker": "SPYM"}], "before"),
            ([{**row, "Class ID": "wrong"}], "before"),
        ]:
            with self.assertRaises(ValueError):
                units.check_series(rows, name)

    def test_calendar_and_precision(self):
        d = date(2020, 2, 28)
        a = ["28-Feb-2020", 10.012345, 100000, 1001234.55]
        good = units.validate_nav([a], [d])
        self.assertEqual(good[d][1], 100000)
        for fail in (
            [],
            [a, a],
            [[a[0], a[1], a[2], 1001234.56]],
            [[a[0], a[1], 50.5, 505.62]],
            [[a[0], a[1], 1, 1001234.55]],
        ):
            with self.assertRaises(ValueError):
                units.validate_nav(fail, [d])

    def test_nport_uses_actual_period_and_class(self):
        report = f"""<data><submissionType>NPORT-P</submissionType>
            <seriesClassInfo><classId>{units.CLASS}</classId><seriesId>{units.SERIES}</seriesId></seriesClassInfo>
            <genInfo><seriesId>{units.SERIES}</seriesId><regCik>{units.CIK}</regCik>
            <repPdEnd>2021-06-30</repPdEnd><repPdDate>2020-12-31</repPdDate></genInfo>
            <fundInfo><totAssets>21</totAssets><totLiabs>1</totLiabs><netAssets>20</netAssets></fundInfo>
            </data>"""
        path = Mock()
        path.read_bytes.return_value = report.encode()
        self.assertEqual(units.reported_assets(path, "2020-12-31"), D(20))
        with self.assertRaises(ValueError):
            units.reported_assets(path, "2021-06-30")
        for old, new in ((units.CLASS, "wrong"), ("<totAssets>21", "<totAssets>20")):
            path.read_bytes.return_value = report.replace(old, new).encode()
            with self.assertRaises(ValueError):
                units.reported_assets(path, "2020-12-31")

    def test_small_units_can_also_cost_more(self):
        a, b, c = [D(350)], [D(40)], [D(500)]
        small = units.compare(a, b, c, 1000, 50)
        self.assertEqual(small["spy_qty_differs_nav_vs_close"], 1)
        self.assertEqual(small["splg_higher_notional_in_pairs"], 1)
        large = units.compare(a, b, c, 100000, 100)
        key = "commission_at_cap_usd_min_median_max"
        self.assertGreater(D(large["splg_nav"][key][1]), D(large["spy_nav"][key][1]))

    def test_smaller_units_do_not_always_track_closer(self):
        result = units.compare([D(480)], [D(45)], [D(480)], 1000, 50)
        self.assertEqual(result["splg_higher_notional_in_pairs"], 0)
        with self.assertRaises(ValueError):
            units.compare([D(480)], [], [D(480)], 1000, 50)
