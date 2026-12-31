from datetime import date, datetime, timedelta
from unittest import TestCase

from audit import route_frame as f
from audit import route_support as a


class LocationTests(TestCase):
    def test_cut_is_observable_before_and_not_at_strict_boundary(self):
        now = datetime(2016, 7, 27, 23, 30, tzinfo=a.NY)
        d = date(2016, 7, 28)
        seq = [(now, d), (now + timedelta(days=1), date(2016, 7, 29))]
        self.assertEqual(
            a.strict_clock(seq, now, now + timedelta(seconds=1)),
            (["2016-07-28", "2016-07-29"], "8k_first", "tie", 1),
        )
        self.assertEqual(
            a.strict_clock(seq, now - timedelta(seconds=1), now),
            (["2016-07-28", "2016-07-28"], "tie", "8k_first", 1),
        )
        self.assertEqual(a.strict_clock(seq, now, now)[-1], 2)
        self.assertEqual(a.strict_clock(seq, now, now + timedelta(days=2))[1], "unknown")

    def test_only_unique_nonempty_citations(self):
        self.assertEqual(
            a.markers(f.policy(("002", 1), ("001", -1), ("002", -1), None)), ["001", "002"]
        )
        self.assertEqual(a.markers(f.policy(None, None, None, None)), [])
        with self.assertRaises(ValueError):
            a.markers({"x": None})

    def test_magnitude_at_another_location_does_not_count(self):
        default = {k: "abstain" for k in f.ROUTES}
        data = [
            default | {"assistant": "supported_exact", "proximity": "exact_metric"},
            default | {"assistant": "wrong_value", "grammar": "supported_exact"},
            default | {"assistant": "supported_exact", "contextual": "supported_exact"},
        ]
        results = a.supported(data)
        self.assertEqual(results["cases"], 3)
        self.assertEqual(results["assistant_only"], 1)
        self.assertEqual(results["fixed_only"], 1)
        self.assertEqual(results["any_fixed"], 2)
        self.assertEqual(results["supported_exact"]["proximity"], 0)
        self.assertEqual(results["supported_exact"]["assistant"], 2)
        self.assertEqual(a.supported([])["any_fixed"], 0)
