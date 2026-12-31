from datetime import date, datetime, time
from decimal import Decimal as D
from unittest import TestCase
from unittest.mock import patch

from audit import calendars, reading, reading_clock
from audit import replication as rep
from audit import replication_frame as fr


class FrameTests(TestCase):
    def test_calendar_translation_does_not_change_placeholders(self):
        raw = "In 2Q17 for June 30, 2017 vs 2016, EPS was @2017@. 2Q19, 2019 vs 2Q12."
        self.assertEqual(
            fr.align_period(raw, 2017),
            "In 2Q19 for June 30, 2019 vs 2018, EPS was @2017@. 2Q00, 2000 vs 2Q12.",
        )
        raw = "2q20 vs 2019 and @2019@. Q2 2020"
        self.assertEqual(fr.align_period(raw, 2020), "2q19 vs 2018 and @2019@. Q2 2019")
        with self.assertRaises(ValueError):
            fr.align_period(raw, 2019)

    def test_no_call_requires_agreement_on_token_and_sign(self):
        for a, b, needs in [
            (None, None, True),
            (None, ("001", 1), True),
            (("001", -1), ("001", 1), True),
            (("001", -1), ("002", -1), True),
            (("001", -1), ("001", -1), False),
        ]:
            with (
                patch.object(reading, "proximity", return_value=a),
                patch.object(reading, "contextual", return_value=b),
            ):
                z = fr.selectors("", 2017, ["004", 1])
                self.assertIs(z["conditional_call"], needs)
                self.assertEqual(z["agreed_else_assistant"], ["004", 1] if needs else ["001", -1])

    def test_exclude_repeat_ciks_and_joint_8k_filings(self):
        d = [date.fromisoformat(x) for x in fr.FRAME["dates"]]
        records = {
            2017: {"x": {(1, d[0])}, "a": {(2, d[0])}, "y": {(2, d[1])}, "b": {(3, d[1])}},
            2020: {"q": {(4, d[2]), (5, d[2])}, "z": {(2, d[3])}, "w": {(6, d[3])}},
        }
        counts, ans = fr.eligible(records, {1})
        self.assertEqual({k: v["cik"] for k, v in ans.items()}, {"A01": 2, "B01": 3, "D01": 6})
        self.assertEqual(counts[str(d[0])]["skip_pilot"], 1)
        self.assertEqual(counts[str(d[2])]["single_cik"], 0)
        self.assertEqual(counts[str(d[3])]["skip_repeat"], 1)

    def test_no_side_lookup_for_unregistered_reference(self):
        x = fr.Archive({"a": {"url": "https://www.sec.gov/a.htm", "unavailable": "404"}}, True)
        self.assertIsNone(x.locate("a", "https://www.sec.gov/a.htm", 10))
        with self.assertRaisesRegex(ValueError, "different"):
            x.locate("a", "https://www.sec.gov/b.htm", 10)
        with self.assertRaisesRegex(ValueError, "missing metadata"):
            x.locate("b", "https://www.sec.gov/a.htm", 10)


class OtherSeasonTests(TestCase):
    def test_joint_fact_and_disagreement(self):
        v = {"start": "2020-04-01", "value_usd_per_share": "-0.60"}
        x = {"segmented_context_values": 1}
        self.assertEqual(rep.match_labels(x)["status"], "segmented_only")
        self.assertEqual(rep.match_labels({"joint": v})["source_tag"], "joint")
        self.assertEqual(rep.match_labels({"joint": v, "diluted": v})["source_tag"], "both")
        for diff in ({"value_usd_per_share": "0.60"}, {"start": "2020-04-02"}):
            self.assertEqual(
                rep.match_labels({"joint": v, "diluted": v | diff})["status"], "conflicting_tags"
            )

    def test_same_magnitude_is_not_the_same_as_a_correct_sign(self):
        packet = reading.Evidence("@001@ @002@", {"001": D("1.12"), "002": D("1.12")})
        picks = dict(zip(rep.METHODS, [["001", 1], None, ["002", -1], ["002", -1]], strict=True))
        z = rep.score(packet, picks, {"value": "-1.12"})
        self.assertEqual(z["matches_in_text"], 2)
        t = rep.tally([z])["routes"]
        self.assertEqual(t["proximity"]["wrong_sign"], 1)
        self.assertEqual(t["contextual"]["abstain"], 1)
        self.assertEqual(t["assistant"]["gain_vs_proximity"], 1)
        self.assertEqual(rep.compare(D(0), D("-1.12")), "wrong_other")
        self.assertEqual(rep.tally([])["n"], 0)

    def test_late_month_end_after_delay(self):
        dates = [
            date(2020, 7, 31),
            date(2020, 8, 3),
            date(2020, 8, 4),
            date(2020, 8, 7),
            date(2020, 8, 10),
            date(2020, 8, 31),
            date(2020, 9, 1),
        ]
        seq = reading_clock.timeline(dates, time(23, 30))
        a = datetime(2020, 7, 31, 23, 10, tzinfo=calendars.NY)
        b = datetime(2020, 8, 3, 11, tzinfo=calendars.NY)
        results = rep.order(a, b, seq)
        for key in ("daily", "week_end", "month_end"):
            self.assertEqual(results["0"][key]["order"], "8k_first")
            self.assertEqual(results["60"][key]["order"], "tie")

    def test_multiple_or_missing_quarterly_filings_remain_unlabelled(self):
        for values, want in (([], "missing_10q"), ([1, 2], "multiple_10q")):
            self.assertEqual(rep.lookup({}, values, None, "x")["status"], want)
