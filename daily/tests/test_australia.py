import json
from datetime import date, datetime
from fractions import Fraction as F
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from audit import australia as a
from audit import australia_fx as fx
from audit import australia_inputs as i
from audit.sources import digest


class TimingTests(TestCase):
    def test_sydney_cut_before_us_release_on_same_day(self):
        dates = [date(2020, 3, 23), date(2020, 3, 30)]
        local = datetime(2020, 3, 30, 23, 30, tzinfo=fx.SYD)
        self.assertEqual(fx.clock(dates, local), dates[0])
        self.assertEqual(fx.clock(dates, datetime(2020, 3, 30, 16, 15, tzinfo=fx.NY)), dates[1])

    def test_no_forward_or_stale_quote(self):
        with self.assertRaises(ValueError):
            fx.clock([date(2019, 3, 1)], datetime(2019, 2, 28, 12, tzinfo=fx.NY))
        with self.assertRaises(ValueError):
            fx.clock([date(2019, 3, 1)], datetime(2019, 3, 20, 12, tzinfo=fx.NY))
        with self.assertRaises(ValueError):
            fx.clock([date(2019, 3, 1)], datetime(2019, 3, 2))

    def test_weekday_validation(self):
        week = fx.weekday_dates(date(2011, 1, 3), ["Dec. " + str(j) for j in range(27, 32)])
        self.assertEqual(week[0], date(2010, 12, 27))
        with self.assertRaises(ValueError):
            fx.weekday_dates(date(2011, 1, 3), ["Jan. 1"] * 5)

    def test_holiday_position_in_old_text(self):
        heading = (
            "   COUNTRY     UNIT     Jan. 18      Jan. 19      Jan. 20      Jan. 21      Jan. 22"
        )
        data = " *AUSTRALIA      DOLLAR  " + "".join(
            s.rjust(13) for s in ["", "1.0001", "1.2000", "1.2001", ""]
        )
        headings, row = fx.preformat(heading + "\n" + data.rstrip())
        self.assertEqual(headings[-1], "Jan. 22")
        self.assertEqual(list(map(fx.normalize, row)), [None, "1.0001", "1.2000", "1.2001", None])

    def test_sanity(self):
        self.assertIsNone(fx.normalize("ND"))
        for bad in ["missing", "-0.1234", "1.354321", "1,3025", "0.0000"]:
            with self.assertRaises(ValueError):
                fx.normalize(bad)

    def test_review_uses_latest_available_cell_and_earlier_noon(self):
        r = datetime(2021, 3, 31, 23, 30, tzinfo=fx.SYD)
        day = date(2021, 3, 29)
        info = {
            "release": str(day),
            "update": "2021-03-31",
            "USD_per_AUD": {"2021-03-25": "0.7012", "2021-03-26": None},
        }
        observation = fx.record(
            r,
            day,
            info,
            {date(2021, 3, 25): "0.7013", date(2021, 3, 30): "0.7024", date(2021, 3, 31): "0.7018"},
        )
        self.assertEqual(observation["quoted"], "2021-03-25")
        self.assertEqual(observation["history_same_date"], "0.7013")
        self.assertEqual(observation["latest_observation"], "2021-03-30")
        self.assertFalse(observation["updated_before_review_et_date"])

    def test_conflict_cannot_enter_either_count(self):
        r = datetime(2016, 5, 31, 23, 30, tzinfo=fx.SYD)
        data = i.clock_samples({}, {r: (date(2016, 5, 24), {"release": "2016-05-23"})})
        self.assertIn("2016-05-31", data["release_conflicts"])
        self.assertFalse(data["rows"])


class CostTests(TestCase):
    def test_boundaries(self):
        self.assertEqual(a.parcel(F(125)), (4, F("519.755")))
        self.assertEqual(a.parcel(F("124.99"))[0], 5)
        self.assertEqual(a.parcel(F("510"))[0], 1)
        self.assertEqual(a.minimum_extra(F(350)), F(150))
        self.assertEqual(a.minimum_extra(F(512)), 0)
        for price in (-1, 0, 500.0):
            with self.assertRaises(ValueError):
                a.parcel(price)

    def test_floor_before_fees(self):
        with self.assertRaises(ValueError):
            a.costs(F(499))
        self.assertEqual(a.costs(F(500))["currency_stress"], F("524.95255"))

    def test_exact_rational(self):
        v = F(2, 3)
        r = a.grid([v], [v + F(1, 10**18)])["10000"]
        t = r["minimum"]["by_target"]["30"]
        self.assertEqual(
            (t["short_scheduled"], t["short_ex_post"], t["changed_direction"]), (0, 1, 1)
        )
        self.assertEqual(r["with_brokerage"]["by_target"]["30"]["short_scheduled"], 1)
        with self.assertRaises(ValueError):
            a.grid([], [])


class SourceTests(TestCase):
    def test_wrong_version_or_url(self):
        with self.assertRaises(ValueError):
            i.verify_fields({"a": "123"}, {"a": "124"})
        with self.assertRaises(ValueError):
            i.read_fed(
                {"url": "invalid", "bytes": 2, "sha256": "9" * 64},
                fx.STATIC["dates"],
                True,
                True,
                [],
            )
        with self.assertRaises(ValueError):
            i.read_fed(
                {"url": "invalid", "bytes": 2, "sha256": "../unknown"},
                fx.STATIC["history"],
                True,
                True,
                [],
            )

    def test_strict_and_projected_versions_are_separate(self):
        url = fx.STATIC["history"]
        with TemporaryDirectory() as d:
            old = Path(d) / "old"
            old.write_bytes(b"old")
            m = {"url": url, "sha256": digest(old), "bytes": 3}
            changes = []
            with (
                patch.object(i.time, "sleep"),
                patch.object(i.s, "read_public", side_effect=lambda u, f, n: f.write(b"new")),
            ):
                with self.assertRaisesRegex(ValueError, "changed H.10 vintage"):
                    i.read_fed(m, url, True, False, [], Path(d))
                copy = i.read_fed(m, url, False, True, changes, Path(d))
            self.assertNotEqual(digest(copy), m["sha256"])
            self.assertEqual(changes[0]["observed"], digest(copy))
            self.assertFalse((copy.parent / m["sha256"]).exists())

    def test_receipt_and_scenarios(self):
        saved = json.loads(i.REPORT.read_bytes())
        self.assertEqual(digest(i.PLAN), saved["spec_sha256"])
        self.assertEqual(digest(i.GUARD), saved["time_spec_sha256"])
        self.assertEqual(len(saved["normalized_sha256"]), 146)
        self.assertEqual(len(saved["clocks"]["release_conflicts"]), 9)
        self.assertEqual(saved["matched_schedule"]["months"], 135)
        stable = [t for t in saved["clocks"]["rows"].values() if t["updated_before_review_et_date"]]
        self.assertEqual(len(stable), 134)
        self.assertEqual(saved["earlier_update_only"], a.summarize(stable))
        self.assertEqual(saved["ewa_example"]["used"], 62)
        self.assertEqual(
            saved["matched_schedule"]["release_not_matched_in_history"], ["2010-10-25"]
        )


class ComparisonTests(TestCase):
    def test_scoped_replay_never_calls_the_network(self):
        with TemporaryDirectory() as d:
            url = fx.STATIC["dates"]
            p = Path(d) / "objects"
            p.mkdir()
            trial = p / "b"
            trial.write_bytes(b"later")
            actual = digest(trial)
            trial.rename(p / actual)
            m = {"url": url, "sha256": "9" * 64, "bytes": 3}
            pair = {"url": url, "original": m["sha256"], "observed": actual}
            report = p.parent / "test.json"
            i.save_comparison([pair], report)
            self.assertEqual(json.loads(report.read_bytes()), [pair])
            changes = []
            with patch.object(i.s, "read_public", side_effect=AssertionError):
                self.assertEqual(
                    i.read_fed(m, url, False, False, changes, Path(d), {url: pair}), p / actual
                )
                self.assertEqual(changes, [pair])
                (p / actual).write_bytes(b"altered")
                with self.assertRaisesRegex(ValueError, "unverified comparison cache"):
                    i.read_fed(m, url, False, False, [], Path(d), {url: pair})
                with self.assertRaisesRegex(ValueError, "wrong comparison pair"):
                    i.read_fed(
                        m, url, False, False, [], Path(d), {url: {**pair, "original": "1" * 64}}
                    )

    def test_modes_and_fixed_digests(self):
        with self.assertRaisesRegex(ValueError, "offline mode"):
            i.materials({}, refresh=True, replay=True)
        with self.assertRaisesRegex(ValueError, "need fixed field"):
            i.materials({}, refresh=True)
