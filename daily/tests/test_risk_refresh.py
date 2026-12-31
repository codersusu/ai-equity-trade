import json
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from audit import risk_refresh as r


def fixture():
    days = [r.START + timedelta(days=i) for i in range(3300)]
    days = [d for d in days if d.weekday() < 5]
    moves = np.random.default_rng(193).integers(-100, 103, size=len(days)).astype(float)
    return days, moves


class ForecastTests(TestCase):
    def test_parse_columns_and_scope_before_outcome_values(self):
        day = date(2004, 3, 1)
        title = "Preamble\n,Mkt-RF,SMB,HML,RF\n"
        row = "20040301, 0.22, -9.0, 0.65, 0.02\n"
        text = title + "19970101,past\n" + row + "20120101,future\n"
        np.testing.assert_array_equal(r.parse(StringIO(text), [day]), [24])
        for bad in [
            title + row * 2,
            title,
            title + row.replace("0.22", "-99.99"),
            title + row.replace("0.02", "0.001"),
            title + row.replace("20040301", "20040302"),
            title.replace("RF", "BAD") + row,
        ]:
            with self.assertRaises(ValueError):
                r.parse(StringIO(bad), [day])

    def test_causal_refresh_uses_previous_iso_and_month(self):
        days = [
            date.fromisoformat(d)
            for d in [
                "2004-12-29",
                "2004-12-30",
                "2004-12-31",
                "2005-01-03",
                "2005-01-04",
                "2005-01-07",
                "2005-01-10",
                "2005-01-11",
            ]
        ]
        a = r.origins(days, np.arange(3, 8))
        for key, want in [
            ("daily", [2, 3, 4, 5, 6]),
            ("delayed", [1, 2, 3, 4, 5]),
            ("weekly", [2, 2, 2, 5, 5]),
            ("monthly", [2] * 5),
        ]:
            np.testing.assert_array_equal(a[key], want)
        with self.assertRaises(ValueError):
            r.origins(days, np.array([2]))
        with self.assertRaises(ValueError):
            r.origins(days[::-1], np.array([3]))

    def test_new_calendar_year_in_same_week(self):
        days = [
            date.fromisoformat(d)
            for d in [
                "2008-12-24",
                "2008-12-26",
                "2008-12-29",
                "2008-12-30",
                "2008-12-31",
                "2009-01-02",
                "2009-01-05",
            ]
        ]
        a = r.origins(days, np.array([5, 6]))
        np.testing.assert_array_equal(a["weekly"], [1, 5])
        np.testing.assert_array_equal(a["monthly"], [4, 4])

    def test_filter_initialization_and_sign(self):
        moves = np.r_[np.ones(63), -2, 3]
        e = r.ewma(moves)
        self.assertTrue(np.all(np.isnan(e[:62])))
        np.testing.assert_allclose(e[62:], [1, 1.18, 1.6492])
        x = r.features(moves)
        np.testing.assert_allclose(x[63], np.log1p([4, (4 + 4) / 5, (21 + 4) / 22, 4]))
        self.assertEqual(x[64, 3], 0)
        self.assertTrue(np.isnan(x[20, 2]))

    def test_optimization_independent_first_order_conditions(self):
        rng = np.random.default_rng(3540)
        x = rng.normal(size=(90, 4))
        y = (x[:, 0] + 0.7 * rng.normal(size=90)) ** 2
        y[::5] = 0
        b = float(y.mean())
        w, m, s = r.fit(x, y, b)
        f = r.predict((w, m, s), x, b)
        self.assertTrue(np.all(f > 0))
        self.assertAlmostEqual(float(np.mean(y / f)), 1.0, places=8)
        for j in range(4):
            self.assertAlmostEqual(
                np.mean((1 - y / f) * (x[:, j] - m[j]) / s[j]), -0.10 * w[j + 1], places=8
            )
        with self.assertRaises(ValueError):
            r.fit(x * 0, y, b)

    def test_tampering_with_future_cannot_change_existing_forecasts(self):
        days, moves = fixture()
        tr, te, b, model, origin, f = r.predictions(days, moves)
        self.assertLess(days[tr[-1]], r.GAP)
        self.assertEqual(len(f), 9)
        self.assertGreaterEqual(days[te[0]], r.TEST)
        i = 45
        moves[te[i] :] = -860
        tr2, te2, b2, model2, _, f2 = r.predictions(days, moves)
        self.assertEqual(model, model2)
        self.assertEqual(b, b2)
        np.testing.assert_array_equal(tr, tr2)
        np.testing.assert_array_equal(te, te2)
        for k in f:
            if origin[k] is not None:
                self.assertTrue(np.all(origin[k] < te))
            np.testing.assert_array_equal(f[k][: i + 1], f2[k][: i + 1])
        self.assertNotEqual(f["ewma_daily"][i + 1], f2["ewma_daily"][i + 1])
        self.assertEqual(f["ewma_delayed"][i + 1], f2["ewma_delayed"][i + 1])

    def test_zero_and_two_rms_boundary(self):
        moves = np.array([0.0, -2.0, 2.0, 3.0, -4.0])
        m = r.metrics(moves, np.ones(5), 1.0)
        self.assertEqual(m["mean_ratio"], 6.6)
        self.assertEqual(m["over_two_rms"], 2)
        self.assertEqual(m["down_over_two_rms"], 1)
        self.assertEqual(m["qlike"], 6.6)
        with self.assertRaises(ValueError):
            r.qloss(moves**2, np.zeros(5), 1.0)

    def test_one_year_or_five_moves_can_decide(self):
        yr = np.arange(60) // 10
        big = np.arange(60) < 5
        for seq, passed in [
            ([-1] * 60, True),
            ([-1] * 5 + [0] * 55, False),
            ([-20] * 10 + [1] * 50, False),
            ([-5] * 30 + [1] * 30, False),
        ]:
            a = r.paired(np.array(seq), yr, big)
            self.assertEqual(a["robust_by_prespecified_screen"], passed)

    def test_fetch_is_opt_in_and_bound_to_declared_input(self):
        src = json.loads(r.PLAN.read_bytes())["files"]
        meta = {"url": src["daily"], "sha256": src["daily_sha256"], "bytes": 1}
        with (
            TemporaryDirectory() as d,
            patch.object(r, "read_public") as rd,
            patch.object(r.inventory, "fetch_shared") as shared,
        ):
            with self.assertRaises(ValueError):
                r.inputs(meta, False, Path(d))
            with self.assertRaises(ValueError):
                r.inputs(dict(meta, url="https://example.org"), True, Path(d))
            shared.assert_not_called()
            rd.assert_not_called()
