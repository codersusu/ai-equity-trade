"""Synthetic marks and input corruption, without redistributing any factor data."""

import json
import unittest
from io import StringIO

from audit import market_horizons as h
from audit import market_inputs as m

MARKET = """This file was created using the 202610 CRSP database.
,Mkt-RF,SMB,HML,RF
199101,0.12,0,0,-0.01
199102,-1.23,1,1,0.56
"""
CPI = """series_id\tyear\tperiod\tvalue\tfootnote_codes
CUUR0000SA0\t1990\tM12\t101.2\t
CUUR0000SA0\t1990\tM13\t100.0\t
CUSR0000SA0\t1991\tM01\t99\t
CUUR0000SA0\t1991\tM01\t101.123\t
"""


class MarketInputs(unittest.TestCase):
    def test_calendar(self):
        self.assertEqual(m.preceding(199101), 199012)
        self.assertEqual(m.preceding(199110), 199109)
        self.assertEqual(m.months(199012, 199101), [199012, 199101])

    def test_stop_before_future(self):
        def lines():
            yield from StringIO(MARKET)
            raise AssertionError("read outside the declared window")

        self.assertEqual(
            m.read_block(lines(), "202610 CRSP", 199101, 199102),
            {199101: (11, -1), 199102: (-67, 56)},
        )

    def test_bad_values_and_time(self):
        for old, new in (
            ("CRSP", "other"),
            ("Mkt-RF", "price"),
            ("0.12", "-99.99"),
            ("-1.23", "-999"),
            ("0.56", "0.567"),
            ("0.12", "-100"),
            ("199102", "199101"),
            ("199101", "199099"),
        ):
            with self.subTest(new=new), self.assertRaises(ValueError):
                m.read_block(StringIO(MARKET.replace(old, new)), "202610 CRSP", 199101, 199102)

    def test_cpi_identity(self):
        x = m.parse_cpi(StringIO(CPI), "cpi_us", 199012, 199101)
        self.assertEqual(x, {199012: 101200, 199101: 101123})
        csv = "observation_date,CPIAUCNS\n1990-12-01,101.200\n1991-01-01,101.123\n"
        self.assertEqual(x, m.parse_cpi(StringIO(csv), "cpi_fred", 199012, 199101))
        with self.assertRaises(ValueError):
            m.parse_cpi(StringIO(csv.replace("AUCNS", "AUCSL")), "cpi_fred", 199012, 199101)
        for t in (
            CPI.replace("1990", "1900"),
            CPI.replace("101.2", "0"),
            CPI.replace("101.2\t", "101.2\ts"),
            CPI + CPI.splitlines()[-1],
        ):
            with self.assertRaises(ValueError):
                m.parse_cpi(StringIO(t), "cpi_us", 199012, 199101)


def declines(gross, cpi=None, december=False):
    dates = m.months(199012, 200012)[: len(gross) + 1]
    return h.drawdowns(dates, h.products(gross), cpi or [100] * len(dates), december)


class LossEpisodes(unittest.TestCase):
    def test_equality_resets_peak(self):
        s, t = declines([10000, 8000, 10000, 12500])
        self.assertEqual(t, [False, True, True, False])
        self.assertEqual(
            s["deepest"],
            {
                "peak": 199101,
                "trough": 199102,
                "recovered": 199104,
                "elapsed_months_to_trough": 1,
                "elapsed_months_to_recovery_or_end": 3,
                "loss_pct": 20.0,
            },
        )
        self.assertFalse(s["unrecovered_at_end"])

    def test_censoring_and_ties(self):
        a, _ = declines([5000, 20000, 9000, 9000, 10000])
        self.assertEqual(a["deepest"]["peak"], 199012)
        self.assertEqual(a["longest_observed"]["peak"], 199102)
        self.assertEqual(a["longest_observed"]["elapsed_months_to_recovery_or_end"], 3)
        self.assertIsNone(a["longest_observed"]["recovered"])
        self.assertTrue(a["unrecovered_at_end"])
        b, _ = declines([5000, 20000, 5000, 10000])
        self.assertEqual(b["deepest"]["peak"], 199012)
        self.assertEqual(b["longest_observed"]["recovered"], 199102)

    def test_december_sampling(self):
        a = [5000, 20000] + [10000] * 10
        self.assertIsNone(declines(a, december=True)[0]["deepest"])
        self.assertEqual(declines(a)[0]["deepest"]["loss_pct"], 50)
        with self.assertRaises(ValueError):
            declines(a[:-1], december=True)

    def test_purchasing_power(self):
        s, _ = declines([12500, 8000], [100, 125, 125])
        self.assertEqual(s["deepest"]["peak"], 199101)
        self.assertEqual(s["deepest"]["loss_pct"], 20)
        self.assertIsNone(s["deepest"]["recovered"])

    def test_joint(self):
        x = {"real": [True, True, True, False], "nominal": [True, False, True, True]}
        y = {"real": [False, True, True, True], "nominal": [True, True, False, True]}
        j = h.joint([x, x, y, y])
        self.assertEqual(j["real"]["months_by_number_down_at_least_20pct"], [0, 0, 2, 0, 2])
        self.assertEqual(
            [j[k]["longest_consecutive_all_four"] for k in ("nominal", "real")], [1, 2]
        )


class MarketWindows(unittest.TestCase):
    def example(self, n, year_gross):
        nominal = [year_gross if i % 12 == 0 else 10000 for i in range(n)]
        paths = [
            h.products(p)
            for p in (nominal, [10000] * n, [v - 1 for v in nominal], [v + 1 for v in nominal])
        ]
        return list(range(n + 1)), paths, [100 + i for i in range(n + 1)]

    def test_annual_and_ten_year_thresholds(self):
        for value in (15000, 20000):
            dates, paths, cpi = self.example(120, value)
            for months in (12, 120):
                z, _ = h.rolling(dates, paths, cpi, months)
                self.assertEqual(z["nominal_annualized_ge_50"], 121 - months)
                self.assertEqual(z["nominal_annualized_ge_100"], (121 - months) * (value == 20000))
                self.assertEqual(z["nominal_annual_pct_min_median_max"], [value / 100 - 100] * 3)

    def test_real_sign_and_rounding(self):
        dates, paths, cpi = self.example(120, 10001)
        z, _ = h.rolling(dates, paths, cpi, 120)
        self.assertEqual(z["nominal_gain_real_loss"], 1)
        self.assertEqual(z["one_bp_stress_boundary_counts"]["nominal_zero"], 1)
        self.assertEqual(z["one_bp_stress_boundary_counts"]["real_zero"], 0)
        self.assertEqual(z["one_bp_stress_boundary_counts"]["nominal_annualized_50"], 0)

    def test_disjoint_and_flat(self):
        dates, paths, cpi = self.example(252, 10000)
        full, _ = h.rolling(dates, paths, cpi, 120)
        separate, _ = h.rolling(dates, paths, cpi, 120, 120)
        self.assertEqual(full["n"], 133)
        self.assertEqual(separate["n"], 2)
        self.assertEqual(separate["nominal_flat"], 2)
        self.assertEqual(separate["equal_bill_product"], 2)
        self.assertEqual(separate["real_loss"], 2)

    def test_evidence_matches_plan(self):
        result = json.loads(m.RESULTS.read_bytes())
        self.assertEqual(result["spec_sha256"], h.digest(m.PLAN))
        self.assertEqual(len(result["market_sha256"]), 8)
        self.assertEqual(result["cpi_equal_months"], 1027)
        self.assertEqual(result["us_long"]["months_120"]["n"], 907)
        for kind in result["simultaneous"].values():
            self.assertEqual(sum(kind["months_by_number_down_at_least_20pct"]), 252)
        self.assertEqual(set(result["us_vintage"]), set(m.ARCHIVES))
