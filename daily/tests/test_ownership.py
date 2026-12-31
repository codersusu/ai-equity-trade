import json
from collections import Counter
from datetime import date
from unittest import TestCase
from unittest.mock import patch

from audit import ownership as a
from audit import ownership_clock as c
from audit import ownership_frame as s
from audit import ownership_reports as r
from audit.sources import digest

PEOPLE = [(1, "Director,Officer")]
AC = "0000000000-19-000001"


def row(**kw):
    item = {
        s.ACC: AC,
        "TRANS_FORM_TYPE": "4",
        "TRANS_CODE": "P",
        "TRANS_ACQUIRED_DISP_CD": "A",
        "TRANS_SHARES": "2.00",
        "TRANS_PRICEPERSHARE": "2.51",
        "EQUITY_SWAP_INVOLVED": "false",
        "DIRECT_INDIRECT_OWNERSHIP": "D",
        "SECURITY_TITLE": "Common Stock",
        "TRANS_DATE": "02-OCT-2019",
    }
    item.update(kw)
    return item


class FrameTests(TestCase):
    def test_successive_filters(self):
        for i, changes in [
            (0, {"TRANS_CODE": "S"}),
            (0, {"TRANS_ACQUIRED_DISP_CD": "D"}),
            (0, {"TRANS_FORM_TYPE": "5"}),
            (1, {"TRANS_PRICEPERSHARE": ""}),
            (1, {"TRANS_SHARES": "0"}),
            (1, {"EQUITY_SWAP_INVOLVED": "1"}),
            (2, {"DIRECT_INDIRECT_OWNERSHIP": "I"}),
            (3, {"SECURITY_TITLE": "Common Stock with Warrants"}),
            (6, {"SECURITY_TITLE": "Class B  COMMON Shares"}),
        ]:
            self.assertEqual(s.stage(row(**changes), PEOPLE), i)
        self.assertEqual(s.stage(row(), PEOPLE * 2), 4)
        self.assertEqual(s.stage(row(), [(1, "TenPercentOwner")]), 5)
        self.assertEqual(s.stage(row(), [(1, "OfficerOther")]), 6)

    def test_joint_filing_is_not_a_cartesian_product(self):
        reports = {AC: {"ISSUERCIK": "20", "FILING_DATE": "03-OCT-2019"}}
        lines = [row(NONDERIV_TRANS_SK="1"), row(NONDERIV_TRANS_SK="2")]
        with patch.object(s, "rows", return_value=lines):
            got, flow = s.stages(reports, {AC: PEOPLE + [(2, "Director")]}, [None])
        self.assertEqual(got, {})
        self.assertEqual(
            flow["purchase"], {"lines": 2, "filings": 1, "issuers": 1, "issuer_filing_days": 1}
        )
        self.assertEqual(flow["title"]["filings"], 1)
        self.assertEqual(flow["single_owner"]["lines"], 0)
        with patch.object(s, "rows", return_value=lines * 2), self.assertRaises(ValueError):
            s.stages(reports, {AC: PEOPLE}, [None])

    def test_markers_do_not_establish_a_route(self):
        refs = row(TRANS_SHARES_FN="F1, F2", TRANS_PRICEPERSHARE_FN="F2, F3")
        self.assertEqual(s.ids(refs), {"F1", "F2", "F3"})
        self.assertEqual(
            s.terms(["no open market trade", "private placement"]), {"market", "private"}
        )
        with patch.object(
            s,
            "rows",
            return_value=[{s.ACC: AC, "FOOTNOTE_ID": "F1", "FOOTNOTE_TXT": "public offering"}],
        ):
            got, counts = s.markers(
                {AC: {"REMARKS": "10b5-1"}}, {AC: [row(TRANS_DATE_FN="F2")]}, [None]
            )
        self.assertEqual(got[AC], {"financing", "plan"})
        self.assertEqual(counts["missing_note_reference"], 1)
        self.assertEqual(counts["linked"]["without_any_marker"], 1)

    def test_possible_amendment_never_swaps_in_a_value(self):
        originals = {
            "one": {"FILING_DATE": "04-NOV-2019", "ISSUERCIK": "44"},
            "two": {"FILING_DATE": "04-NOV-2019", "ISSUERCIK": "44"},
        }
        edits = {
            "three": {
                "FILING_DATE": "05-NOV-2019",
                "DATE_OF_ORIG_SUB": "04-NOV-2019",
                "ISSUERCIK": "44",
            }
        }
        people = dict.fromkeys([*originals, *edits], PEOPLE)
        result = s.changes(originals, people, originals, edits)
        self.assertEqual(result["by_link_to_selected"], {"multiple": 1})
        self.assertEqual(result["selected_with_possible_amendment"], 2)
        edits["three"]["DATE_OF_ORIG_SUB"] = "06-NOV-2019"
        self.assertEqual(
            s.changes(originals, people, originals, edits)["by_link_to_selected"],
            {"original_in_future": 1},
        )

    def test_hash_selection_is_reproducible_without_replacement(self):
        reports = {
            f"0000000001-19-{i:06}": {"ISSUERCIK": "2", "FILING_DATE": "05-DEC-2019"}
            for i in range(60)
        }
        hits = {key: {"private"} for key in reports}
        out = s.sample(reports, hits)
        self.assertEqual(len(out), 56)
        self.assertEqual(len({v["order_sha256"] for v in out.values()}), 56)
        self.assertEqual(out, s.sample(reports, dict(reversed(hits.items()))))

    def test_input_scope_before_any_request(self):
        with patch.object(s, "checked") as read, self.assertRaises(ValueError):
            s.inputs({"2019q4": {"url": "https://example.org/"}}, True)
        read.assert_not_called()


class ClockTests(TestCase):
    def test_review_beyond_month_and_year(self):
        days = [
            date.fromisoformat(x)
            for x in (
                "2019-12-30",
                "2019-12-31",
                "2020-01-02",
                "2020-01-03",
                "2020-01-06",
                "2020-01-31",
                "2020-02-03",
            )
        ]
        slots = c.schedule(days)
        self.assertEqual(c.target(days, slots["week_end"], days[1], False), (days[3], days[4]))
        self.assertEqual(c.target(days, slots["month_end"], days[1], False), (days[1], days[2]))
        self.assertEqual(c.target(days, slots["month_end"], days[1], True), (days[5], days[6]))
        self.assertEqual(c.target(days, slots["daily"], days[1], True), (days[2], days[3]))
        with self.assertRaises(ValueError):
            c.target(days, slots["month_end"], days[-1], False)

    def test_count_only_sessions_after_reported_day(self):
        days = [date(2019, 12, i) for i in (6, 9, 10, 11)]
        self.assertEqual(c.after(days, date(2019, 12, 8), days[2]), 2)
        self.assertEqual(c.after(days, days[1], days[1]), 0)
        with self.assertRaises(ValueError):
            c.after(days, days[3], days[0])
        self.assertEqual(
            c.profile(list(range(1, 11))),
            {
                "count": 10,
                "one": 1,
                "at_most_five": 5,
                "at_most_ten": 10,
                "median": 5.5,
                "p90": 9,
                "maximum": 10,
            },
        )
        self.assertEqual(c.profile([]), {"count": 0})

    def test_multiple_reports_do_not_imply_multiple_people(self):
        cases = {(5, 1): [1, 1], (5, 2): [1, 2], (2, 1): [4]}
        result = c.combine(cases)
        self.assertEqual(result["with_multiple_reports"], 2)
        self.assertEqual(result["with_multiple_owners"], 1)
        self.assertEqual(result["with_one_repeated_owner_only"], 1)


class OriginalTests(TestCase):
    def test_header_has_separate_acceptance_date_and_file_date(self):
        body = f"""<SEC-HEADER>
<ACCEPTANCE-DATETIME>20191003162711
ACCESSION NUMBER: {AC}
CONFORMED SUBMISSION TYPE: 4
FILED AS OF DATE: 20191004
<DOCUMENT>
<XML><ownershipDocument><documentType>4</documentType></ownershipDocument></XML>
</DOCUMENT>""".encode()
        at, day, root = r.submitted(body, AC)
        self.assertEqual(str(day), "2019-10-04")
        self.assertEqual(at.isoformat(), "2019-10-03T16:27:11-04:00")
        self.assertEqual(root.tag, "ownershipDocument")
        for changed in [
            body.replace(b"TYPE: 4", b"TYPE: 4/A"),
            body.replace(AC.encode(), b"1"),
            body.replace(b"<XML>", b"<XML><!DOCTYPE a>"),
        ]:
            with self.assertRaises(ValueError):
                r.submitted(changed, AC)

    def test_precision_multiplicity_and_joint_projection(self):
        xml = row(TRANS_DATE="2019-10-02", TRANS_PRICEPERSHARE="2.5050", EQUITY_SWAP_INVOLVED="0")
        self.assertFalse(r.compare_rows([row()], [xml]))
        self.assertTrue(r.compare_rows([row()], [xml], True))
        self.assertFalse(r.compare_rows([row(), row()], [xml], True))
        self.assertEqual(r.projection([xml], 7), r.projection([row()], 7))
        self.assertNotEqual(r.projection([xml], 8), r.projection([row()], 8))
        self.assertFalse(r.compare_rows([row(TRANS_CODE="S")], [xml], True))

    def test_unrelated_note_or_absent_remark_cannot_support_a_route(self):
        tags = {"class": "offering", "reference": "F1", "reason": "ipo_allocation"}
        with self.assertRaises(ValueError):
            a.review(tags, {"F1": "something"}, {"F2"})
        with self.assertRaises(ValueError):
            a.review(tags, {}, {"F1"})
        self.assertEqual(a.review(tags, {"F1": "offering"}, {"F1"}), "offering")
        ambiguous = {"class": "unclear", "reference": "-", "reason": "none"}
        self.assertEqual(a.review(ambiguous, {}, set()), "unclear")
        with self.assertRaises(ValueError):
            a.review(ambiguous, {"F1": "note"}, set())

    def test_frozen_frame(self):
        plan = json.loads(s.FRAME.read_bytes())
        self.assertEqual(plan["spec_sha256"], digest(s.PLAN))
        self.assertEqual(plan["selection_sha256"], digest(s.RULES))
        self.assertEqual(plan["coverage"]["primary_documents"], 34311)
        self.assertEqual(plan["flow"]["role"]["filings"], 1615)
        self.assertEqual(
            Counter(k.split("_")[0] for k in plan["sample"]), {"month": 96, "marked": 24}
        )


class FrozenAuditTests(TestCase):
    def test_hashes_classes_and_source_controls(self):
        plan = json.loads(s.FRAME.read_bytes())
        out = json.loads(a.RESULT.read_bytes())
        self.assertEqual(out["labels_sha256"], digest(a.LABELS))
        self.assertEqual(out["review_spec_sha256"], digest(a.REVIEW))
        self.assertEqual(out["frame_sha256"], digest(s.FRAME))
        self.assertEqual(
            {k: v["url"] for k, v in out["sources"].items()},
            {k: v["filing_url"] for k, v in plan["sample"].items()},
        )
        self.assertEqual(
            out["review"]["monthly_sample"]["class_evidence"],
            {"market": 1, "unclear": 84, "offering": 6, "plan": 3, "other": 2},
        )
        self.assertEqual(out["review"]["additional_marked"]["n"], 24)
        totals = out["timing"]["decision_schedules"]["file_date"]
        self.assertEqual(
            [totals[k]["from_latest"]["median"] for k in ("daily", "week_end", "month_end")],
            [2, 4, 12],
        )
        self.assertEqual(totals["month_end"]["grouping"]["with_one_repeated_owner_only"], 91)


class CutoffTests(TestCase):
    def setUp(self):
        self.days = [
            date(2019, 12, 31),
            date(2020, 1, 2),
            date(2020, 1, 3),
            date(2020, 1, 6),
            date(2020, 1, 31),
            date(2020, 2, 3),
        ]
        self.schedule = c.schedule(self.days)
        self.at = c.time(17, 30)

    def wait(self, mode, second=0, delay=0):
        from datetime import datetime

        received = datetime(2019, 12, 31, 17, 30, second, tzinfo=c.NY)
        return c.extra_wait(self.days, self.schedule[mode], self.days[0], received, self.at, delay)

    def test_exactly_at_cutoff(self):
        self.assertEqual(self.wait("month_end"), 0)
        self.assertEqual(self.wait("daily"), 0)

    def test_cross_year_after_cutoff(self):
        self.assertEqual(self.wait("month_end", second=1), 4)
        self.assertEqual(self.wait("month_end", delay=60), 4)
        self.assertEqual(self.wait("week_end", delay=60), 0)
        self.assertEqual(self.wait("daily", delay=60), 1)

    def test_reject_negative_delay(self):
        with self.assertRaises(ValueError):
            self.wait("daily", delay=-1)
