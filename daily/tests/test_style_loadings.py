import json
from unittest import TestCase

import numpy as np

from audit import style_loadings as a
from audit.sources import digest


class LoadingMathTests(TestCase):
    def test_bartlett_equals_dense_quadratic_form(self):
        u = np.array([0.03, 0.82, -0.4, 0.15, -0.27, 0.45])
        d = np.abs(np.arange(len(u))[:, None] - np.arange(len(u)))
        for lag in (0, 1, 3, 5):
            matrix = np.maximum(1 - d / (lag + 1), 0)
            self.assertAlmostEqual(a.intercept_se(u, lag) ** 2, u @ matrix @ u)

    def test_bad_hac_inputs(self):
        for u, k in [
            ([], 0),
            ([2], 1),
            ([5], -0.5),
            ([np.nan], 0),
            ([[2], [3]], 0),
            ([1, 2], True),
        ]:
            with self.assertRaises(ValueError):
                a.intercept_se(u, k)

    def test_measured_beta_and_spread_contribution(self):
        mkt = np.arange(24.0) + 1
        y = 4 + 1.5 * mkt
        u = a.fit(y, {"mkt": mkt}, True)
        self.assertAlmostEqual(u["intercept_bp"], 4)
        self.assertAlmostEqual(u["coefficients"]["mkt"], 1.5)
        self.assertAlmostEqual(u["r2"], 1)
        self.assertAlmostEqual(u["hac5_se_bp"], 0)
        self.assertAlmostEqual(u["contribution_to_difference_bp"]["mkt"], 6.25)
        self.assertAlmostEqual(u["winner_minus_comparator_bp"], 10.25)
        z = a.fit(y, {"mkt": mkt}, False)
        self.assertAlmostEqual(z["contribution_to_difference_bp"]["mkt"], 18.75)
        self.assertEqual(z["winner_minus_comparator_bp"], 22.75)

    def test_against_weighted_residual_variance(self):
        x = np.arange(30.0) - 10
        y = x**2
        z = np.column_stack([np.ones(30), x])
        b = np.linalg.lstsq(z, y, rcond=None)[0]
        weight = np.linalg.inv(z.T @ z)[0] @ z.T
        r = y - z @ b
        u = a.fit(y, {"mkt": x}, True)
        self.assertAlmostEqual(u["intercept_bp"], b[0])
        self.assertAlmostEqual(u["r2"], 1 - np.var(r) / np.var(y))
        self.assertAlmostEqual(u["residual_sample_sd_bp"], r.std(ddof=1))
        for k in (5, 12):
            # A Bartlett estimate equals the mean square of zero-padded moving sums.
            w = np.convolve(weight * r, np.ones(k + 1))
            ref = (w @ w / (k + 1)) ** 0.5
            self.assertAlmostEqual(u[f"hac{k}_se_bp"], ref)

    def test_no_missing_or_singular_rows(self):
        x = np.arange(25.0)
        for y, m in [
            (x, {"mkt": x, "other": 2 * x}),
            (x, {"mkt": x[1:]}),
            (x, {"mkt": np.ones(25)}),
            (x, {"alt": x}),
            (x, {"mkt": x, "constant": x}),
            (np.ones(25), {"mkt": x}),
            (x, {"mkt": np.where(x == 20, np.nan, x)}),
            (x[:, None], {"mkt": x}),
            (x[:12], {"mkt": x[:12]}),
        ]:
            with self.assertRaises(ValueError):
                a.fit(y, m, True)

    def test_preserve_size_definition_cash_and_month_alignment(self):
        dates = a.mom.months()[:25]
        rng = np.random.default_rng(16)
        block = {k: {} for k in ["market", "ff5", "mom", "cells"]}
        for m in dates:
            x, s, h, p, i, w, b, c = rng.integers(-25, 25, 8)
            block["market"][m] = (x, 3 * s, h, 5)
            block["ff5"][m] = (x, s, h, p, i, 7)
            block["mom"][m] = (w,)
            winner = 18 + x + 2 * s + 3 * h + 4 * p + 5 * i + 6 * c
            block["cells"][m] = (b, 2, b + c, 20, winner - 4 - 3 * x, winner)
        u = a.describe(block, dates, a.TARGETS[0], "ff5_small")
        self.assertAlmostEqual(u["intercept_bp"], 11)
        self.assertAlmostEqual(u["coefficients"]["smb"], 2)
        self.assertAlmostEqual(u["coefficients"][a.SMALL], 6)
        d = a.describe(block, dates, a.TARGETS[1], "ff3")
        self.assertAlmostEqual(d["intercept_bp"], 4)
        self.assertAlmostEqual(d["coefficients"]["mkt"], 3)
        for wrong in [dates[::-1], dates + dates, [*dates, 201201]]:
            with self.assertRaisesRegex(ValueError, "dates"):
                a.describe(block, wrong, a.TARGETS[0], "market")
        with self.assertRaises(ValueError):
            a.region(block)


class LoadingReportTests(TestCase):
    def test_schedule_and_accounting(self):
        z = json.loads(a.REPORT.read_bytes())
        self.assertEqual(z["plan_sha256"], digest(a.PLAN))
        self.assertEqual(z["original_report_sha256"], digest(a.src.REPORT))
        self.assertEqual(z["standard_fits"], 144)
        self.assertEqual(z["omitted_year_fits"], 96)
        self.assertEqual(len(z["ff5_sha256"]), 4)
        self.assertEqual(set(z["regions"]), set(a.mom.REGIONS))
        for r in z["regions"].values():
            self.assertEqual(set(r["targets"]), set(a.TARGETS))
            for t in r["targets"].values():
                self.assertEqual(set(t["windows"]), set(a.WINDOWS))
                self.assertEqual(len(t["drop_year_full_ff5_mom_intercept_bp"]), 12)
                for k, v in t["windows"].items():
                    self.assertEqual(set(v), set(a.MODELS))
                    for model, o in v.items():
                        self.assertEqual(o["n"], 144 if k == "full" else 72)
                        self.assertEqual(set(a.MODELS[model]), set(o["coefficients"]))
                        self.assertAlmostEqual(
                            sum(o["contribution_to_difference_bp"].values()) + o["intercept_bp"],
                            o["winner_minus_comparator_bp"],
                            places=4,
                        )
                        self.assertAlmostEqual(
                            sum(o["contribution_to_response_bp"].values()) + o["intercept_bp"],
                            o["response_mean_bp"],
                            places=4,
                        )
                        self.assertLessEqual(o["pointwise_hac5_lower_bp"], o["intercept_bp"])
                        self.assertGreaterEqual(o["pointwise_hac5_upper_bp"], o["intercept_bp"])
