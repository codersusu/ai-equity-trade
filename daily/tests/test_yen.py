import io
import json
from datetime import date
from fractions import Fraction as F
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from audit import yen_inputs as fx
from audit import yen_translation as y
from audit.sources import digest

HEADER = "KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE,OBS_STATUS,UNIT,UNIT_MULT,DECIMALS\n"
PAIR = "EXR.D.JPY.EUR.SP00.A,D,JPY,EUR,SP00,A,2000-01-03,150,A,JPY,0,2\nEXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2000-01-03,1.2,A,USD,0,4\n"
D = date(2000, 1, 3)
FED = "observation_date,DEXJPUS\n2000-01-03,123.45\n2000-01-04,\n"


class QuoteTests(TestCase):
    def test_dollars_and_yen_per_euro(self):
        self.assertEqual(fx.ecb(io.StringIO(HEADER + PAIR)), {D: F(125)})
        self.assertEqual(fx.ecb(io.StringIO(HEADER + PAIR.replace("1.2,A", ",H"))), {D: None})

    def test_unmatched_leg_and_mismatches(self):
        for text in [
            PAIR.splitlines()[0],
            PAIR + PAIR,
            PAIR.replace("JPY,EUR", "JPY,USD"),
            PAIR.replace("1.2,A", "1.2,H"),
            PAIR.replace("1.2,A", "1.2,B"),
            PAIR.replace("1.2,A", "0,A"),
            PAIR.replace("JPY,0,2", "JPY,1,2"),
            PAIR.replace("150,A", "150.432,A"),
            PAIR.replace("150,A", ",A"),
            PAIR.replace("A,USD,0,4", "A,USD,0,4,0"),
            PAIR.replace("1.2", "1.23e2"),
        ]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                fx.ecb(io.StringIO(HEADER + text))
        for title in [HEADER.replace("KEY", "UNIT"), HEADER.replace("FREQ,", "")]:
            with self.assertRaises(ValueError):
                fx.ecb(io.StringIO(title + PAIR))

    def test_federal_observations(self):
        self.assertEqual(fx.fed(io.StringIO(FED)), {D: F(12345, 100), date(2000, 1, 4): None})
        for content in [
            FED.replace("JPUS", "USJP"),
            FED.replace("04", "03"),
            FED.replace("04", "08"),
            FED.replace("123.45", "-0.01"),
            FED.replace("123.45", "0"),
            FED.replace("123.45", "."),
            FED.replace("123.45", "123.45,0"),
        ]:
            with self.assertRaises(ValueError):
                fx.fed(io.StringIO(content))

    def test_missing_labels_or_quotes_do_not_roll(self):
        a, b, c, d, e = ds = [date(2000, 1, i) for i in [3, 4, 5, 6, 7]]
        q = {a: 123, b: None, c: 112, d: 90, e: None}
        self.assertEqual(fx.endpoints(q, a, e), [{200001: d}, {200001: c}])
        for quotes in [
            {a: 1, b: 2, c: 1, d: 1},
            {i: None for i in ds},
            {**q, c: 0},
            {**q, c: None, d: None},
        ]:
            with self.assertRaises(ValueError):
                fx.endpoints(quotes, a, e)
        with self.assertRaisesRegex(ValueError, "missing monthly"):
            fx.endpoints(
                {date(2000, 1, 31): 1, date(2000, 2, 1): 1, date(2000, 2, 2): 2},
                date(2000, 1, 31),
                date(2000, 2, 2),
            )

    def test_source_pins(self):
        with (
            TemporaryDirectory() as d,
            patch.object(fx, "CACHE", Path(d)),
            patch.object(fx, "read_public") as get,
        ):
            f = Path(d) / "sample"
            f.write_bytes(b"rates")
            meta = {"url": fx.URLS["fed"], "sha256": digest(f), "bytes": 5}
            for m in [meta, {**meta, "sha256": "../anything"}, {**meta, "url": fx.URLS["ecb"]}]:
                with self.assertRaises(ValueError):
                    fx.local("fed", m)
            get.assert_not_called()
            get.side_effect = lambda url, target, limit: target.write(b"other")
            with self.assertRaisesRegex(ValueError, "vintage"):
                fx.local("fed", meta, True)
            get.side_effect = lambda url, target, limit: target.write(b"rates")
            self.assertEqual(fx.local("fed", meta, True).read_bytes(), b"rates")
            self.assertEqual(fx.local("fed", meta).read_bytes(), b"rates")
            self.assertEqual(get.call_count, 2)


class ConversionTests(TestCase):
    def test_gross_identity_and_year_boundary(self):
        rates = {199912: F(125), 200001: F(100), 200002: F(125)}
        result = y.translate([200001, 200002], rates, {200001: 2500, 200002: -2000})
        self.assertEqual(result[200001], (F(5, 4), F(1), F(5, 4)))
        self.assertEqual(result[200002], (F(4, 5), F(1), F(4, 5)))
        self.assertEqual(y.translate([200001], rates, {200001: 0})[200001][1], F(4, 5))
        with self.assertRaises(ValueError):
            y.translate([200001], rates, {200001: -10_000})

    def test_before_and_after_signs(self):
        c = y.compare([1, 1.1, 0.9, 0.8, 1, 1.15], [1, 0.99, 1.05, 0.9, 1.15, 1])
        self.assertEqual(
            (
                c["positive_to_negative"],
                c["negative_to_positive"],
                c["zero_in_one_only"],
                c["sign_changed"],
            ),
            (1, 1, 2, 4),
        )
        with self.assertRaises(ValueError):
            y.compare([1], [])

    def test_drawdown_from_initial_wealth_and_stress_subset(self):
        out = y.describe([F(1, 2), F(7, 4), F(3, 2)], [1, 2, 3], [0, 2])
        self.assertEqual(out["max_month_end_loss_pct"], 50)
        self.assertEqual(out["on_us_stress"]["up_down_flat"], "-+")
        self.assertEqual(out["on_us_stress"]["median_pct"], 0)
        self.assertAlmostEqual(out["cagr_pct"], 100 * ((0.5 * 1.75 * 1.5) ** 4 - 1))

    def test_alternate_dates_keep_comparisons_separate(self):
        dates = {"fed": {1: 1, 2: 2}, "ecb": {1: 1, 2: 3}}
        rates = {"fed": {1: 100, 2: 100}, "ecb": {1: 99, 2: 103}}
        result = y.endpoint_gap([1, 2], dates, rates)
        self.assertAlmostEqual(result["all"]["median_abs_bp"], 200)
        self.assertAlmostEqual(result["same_date"]["median_abs_bp"], 100)
        self.assertAlmostEqual(result["different_dates"]["median_abs_bp"], 300)
        self.assertIsNone(y.absolute_gap([])["median_abs_bp"])

    def test_currency_cannot_move_us_stress_sample(self):
        z = json.loads(y.REPORT.read_bytes())
        original = json.loads(y.score.REPORT.read_bytes())
        self.assertEqual(z["plan_sha256"], digest(y.PLAN))
        self.assertEqual(z["market_score_sha256"], digest(y.score.REPORT))
        self.assertEqual(set(z["clocks"]), {"fed", "ecb", "fed_previous"})
        periods = original["us_lowest_13"]["negative_markets_per_month"]
        for row in z["clocks"].values():
            for name, w in row["windows"].items():
                anchor = original["windows"][name]["Japan"]
                self.assertEqual(w["published_usd"]["cagr_pct"], anchor["compound_annual_pct"])
                self.assertEqual(
                    w["published_usd"]["max_month_end_loss_pct"],
                    anchor["monthly_peak_to_trough"]["loss_pct"],
                )
                self.assertEqual(
                    w["stress_yyyymm"].split(),
                    [k for k in sorted(periods) if y.SPAN[name][0] <= int(k) <= y.SPAN[name][1]],
                )
                self.assertAlmostEqual(
                    w["translated_jpy"]["cagr_pct"]
                    + w["currency_usd_per_yen"]["cagr_pct"]
                    + w["interaction_pp"],
                    w["published_usd"]["cagr_pct"],
                    places=4,
                )
