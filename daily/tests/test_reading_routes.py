from datetime import date
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

from audit import reading
from audit import reading_routes as r
from audit import route_frame as f


def case(status, order="8k_first"):
    return {
        "answers": dict(zip(f.ROUTES, status, strict=True)),
        "same_citation": False,
        "clock": {"0": {"daily": {"order": order}}},
    }


class SelectionTests(TestCase):
    def test_named_frame_excludes_prior_repeats_and_joint(self):
        day = date(2016, 7, 27)
        following = date(2016, 8, 3)
        t = {
            "a": {(1, day)},
            "b": {(2, day)},
            "c": {(2, day)},
            "d": {(2, day), (4, day)},
            "e": {(1, following)},
            "f": {(3, following)},
            "g": {(1, following)},
            "h": {(10, day)},
        }
        spec = {"dates": ["2016-07-27", "2016-08-03"], "salt": "test", "n_each": 5}
        totals, z = f.choose({2016: t}, spec, {10})
        self.assertEqual(
            totals["2016-07-27"], {"single_cik": 4, "earlier_studies": 1, "repeat": 1, "chosen": 2}
        )
        self.assertEqual({row["cik"] for row in z.values()}, {1, 2, 3})
        self.assertEqual(z["B01"]["cik"], 3)
        self.assertEqual(f.choose({2016: dict(reversed(list(t.items())))}, spec, {10}), (totals, z))

    def test_only_exact_pointer_confirmation(self):
        p = ("011", -1)
        for a in [("011", 1), ("010", -1), None]:
            d = f.policy(None, p, p, a)
            self.assertIsNone(d["confirmed"])
            self.assertEqual(d["fallback"], list(p))
        self.assertEqual(f.policy(None, None, p, p)["confirmed"], list(p))
        self.assertEqual(f.policy(None, None, None, p)["fallback"], list(p))
        self.assertEqual(list(f.policy(None, None, None, None).values()), [None] * 6)

    def test_missing_and_invalid_answers(self):
        packets = {"a": reading.Evidence("Diluted EPS $@001@", {"001": Decimal(3)})}
        study = {"cases": {"a": {"filed": "2016-07-27"}}}
        for answers in [
            {},
            {"a": (["102", 1], "test")},
            {"a": (["001", False], "test")},
            {"a": (["001", 0], "test")},
            {"a": (None, "?")},
        ]:
            with self.assertRaises(ValueError):
                f.seal(study, packets, answers)
        with patch.object(f, "digest", return_value="test"):
            data = f.seal(study, packets, {"a": (["001", 1], "reported")})
        self.assertEqual(data["selections"]["a"]["citations"]["confirmed"], ["001", 1])

    def test_preserve_old_frames(self):
        self.assertEqual(len(f.excluded()), 160)


class RouteScoreTests(TestCase):
    def test_repeated_values_and_wrong_sign(self):
        p = reading.Evidence("x @001@, @002@", {"001": Decimal(".52"), "002": Decimal(".52")})
        methods = f.policy(None, ("002", 1), ("001", -1), ("002", -1))
        out = r.outcomes(p, methods, {"value": "-.52"})
        self.assertEqual(out["matches_in_text"], 2)
        self.assertEqual(
            list(out["answers"].values()),
            ["abstain", "wrong_sign", "correct", "correct", "correct", "abstain"],
        )

    def test_incomplete_references_still_charge_request(self):
        cases = {
            i: {
                "reference": {"status": "missing_10q"},
                "grammar_answer": i == 1,
                "characters": 20 + i,
            }
            for i in range(3)
        }
        z = r.summarize(cases)
        self.assertEqual(z["eligible"], 3)
        self.assertEqual(z["all"]["n"], 0)
        cost = z["costs_including_unlabelled"]
        self.assertEqual(cost["assistant"]["logical_calls"], 3)
        self.assertEqual(cost["fallback"], {"logical_calls": 2, "masked_characters": 42})
        self.assertEqual(cost["confirmed"], {"logical_calls": 1, "masked_characters": 21})

    def test_complementary_coverage_and_no_canceling_errors(self):
        good, bad, none = "correct", "wrong_other", "abstain"
        x = case([none, none, bad, good, bad, none])
        y = case([none, good, good, bad, good, none])
        z = case([good, bad, bad, good, bad, none], "tie")
        metrics = r.paired([x, y])
        self.assertEqual(
            [metrics[k] for k in ("right_gained", "right_lost", "new_error", "error_avoided")],
            [1, 1, 1, 1],
        )
        counts = r.timing([x, y, z], "0", "daily")
        self.assertEqual(counts["order"], {"tie": 1, "8k_first": 2, "10q_first": 0, "unknown": 0})
        self.assertEqual(
            [counts[k] for k in ("assistant_only", "fixed_only", "correct_by_any_fixed")], [1, 1, 1]
        )
        self.assertEqual(counts["eligible_early"]["n"], 2)
        self.assertEqual(counts["eligible_early"]["methods"]["confirmed"]["abstain"], 2)

    def test_invalid_states_raise(self):
        with self.assertRaises(ValueError):
            r.tally([case(["rubbish"] * 6)])
        with self.assertRaises(ValueError):
            r.timing([case(["correct"] * 6, "invalid")], "0", "daily")
