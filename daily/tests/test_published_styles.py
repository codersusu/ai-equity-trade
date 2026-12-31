from decimal import Decimal as D
from unittest import TestCase

from audit import factor_audit as mom
from audit import published_styles as s
from audit import style_arithmetic as a
from audit import styles_inputs as src


def sample(region="US", kind="value"):
    db = "CRSP" if region == "US" else "Bloomberg"
    yield f"This file was created using the 202610 {db} database.\n"
    if kind != "ff5":
        yield "   Average Value Weighted Returns -- Monthly\n"
    yield ",".join(src.layout(kind)) + "\n"
    yield "199912,999,999,999,999,999,999\n"
    for m in mom.months():
        yield str(m) + ",1.01,2.1,3.55,4,0.12,6\n"
    raise AssertionError("reading past the development block")


def vec(*v):
    return [D(str(x)) for x in v]


class DeclaredWindow(TestCase):
    def test_schedule(self):
        names = src.planned()
        self.assertEqual(len(names), 16)
        self.assertEqual(
            names["styles_Europe_profit"], src.BASE + "Europe_6_Portfolios_ME_OP_CSV.zip"
        )
        self.assertEqual(
            names["styles_US_ff5"], src.BASE + "F-F_Research_Data_5_Factors_2x3_CSV.zip"
        )

    def test_cutoff_and_units(self):
        for r in mom.REGIONS:
            for k in src.NEW:
                _, v = src.parse(sample(r, k), r, k)
                self.assertEqual(list(v), mom.months())
                self.assertEqual(v[200001], (101, 210, 355, 400, 12, 600))

    def test_forbidden_values(self):
        for old, new in (
            ("2.1", "NaN"),
            ("1.01", "-99.99"),
            ("3.55", "-999"),
            ("200203", "200204"),
            ("200203", "200202"),
            ("BIG HiBM", "BIG LoBM"),
            ("Value Weighted", "Equal Weighted"),
            ("CRSP", "Bloomberg"),
        ):
            with self.assertRaises(ValueError):
                src.parse((x.replace(old, new) for x in sample()), "US", "value")

    def test_wrong_header(self):
        with self.assertRaises(ValueError):
            src.parse(sample("US", "invest"), "US", "profit")

    def test_empty_and_mismatched(self):
        with self.assertRaises(ValueError):
            src.parse(iter([]), "US", "value")
        with self.assertRaises(ValueError):
            s.region({"a": ("stamp", {1: 2})})


class Spreads(TestCase):
    def test_investment_goes_in_other_direction(self):
        c = vec(21, 3, 7, 10, 6, 2)
        v = a.views(c, D(11), D(9), "invest")
        self.assertEqual(
            (v["error"], v["large_minus_market"], v["large_minus_mid"], v["small_minus_mid"]),
            (0, 1, 4, 18),
        )
        v = a.views(c, D(-11), D(9), "value")
        self.assertEqual(
            (v["error"], v["large_minus_market"], v["large_minus_mid"], v["small_minus_mid"]),
            (0, -7, -4, 4),
        )

    def test_threshold_is_strict(self):
        self.assertEqual(
            a.gaps(vec(1.5, -1.5, 0, -1.6)), {"nonzero": 3, "over_1_5bp": 1, "max_abs_bp": 1.6}
        )

    def test_zero_variance_is_undefined(self):
        self.assertIsNone(a.corr(vec(1, 1, 1), vec(1, -2, 3)))
        self.assertEqual(a.corr(vec(1, 2), vec(2, 1)), -1)
        self.assertEqual(a.corr(vec(1, 2), vec(2, 3)), 1)

    def test_covariance_can_flip_when_subtracting_market(self):
        x = vec(1, 4, 5, 8)
        m = vec(2, 3, 6, 7)
        y = vec(3, 2, 7, 6)
        c = a.covariance_identity(x, y, m)
        self.assertGreater(c["cov_raw"], 0)
        self.assertEqual(c["cov_minus_market"], -1)

    def test_zero_and_negative_are_separate(self):
        x = vec(-3, -1, 0, 1)
        y = vec(-1, 0, 0, 1)
        m = vec(-2, -1, 0, 2)

        def rows(series):
            return [a.views([b] * 6, D(0), v, "profit") for b, v in zip(series, m, strict=True)]

        d = a.co_movement(rows(x), rows(y), m)
        self.assertEqual(
            d["momentum_below_market"],
            {"months": 2, "other_above_market": 1, "mean_other_minus_market_bp": 0},
        )
        self.assertEqual(d["negative_market"], {"months": 2, "both_large_negative": 1})
        self.assertIsNone(d["correlations"]["posted"])

    def test_calendar_year_omissions(self):
        r = a.summarize([D(1)] * 12 + [D(0)] * 132)
        self.assertEqual(r["omit_year_bp"], [0, round(1 / 11, 5)])
        self.assertEqual(r["early_bp"], round(1 / 6, 5))
        self.assertEqual(r["late_bp"], 0)
        with self.assertRaises(ValueError):
            a.summarize([D(0)] * 145)
