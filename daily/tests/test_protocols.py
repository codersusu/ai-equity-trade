from unittest import TestCase
from unittest.mock import patch

from audit import protocols as p


class ProtocolTests(TestCase):
    def test_log_covers_all_specs_and_links_to_results(self):
        rows = p.records()
        with patch.object(p.subprocess, "check_output", side_effect=AssertionError):
            summary = p.audit(rows)
        self.assertFalse(summary["git_history_checked"])
        self.assertEqual(summary["round_1_declared_strategy_return_tests"], 0)
        self.assertEqual(summary["document_types"]["proposal"], 1)
        self.assertEqual(summary["spec_files"], len(rows))
        self.assertEqual(
            summary["revisions_across_files"], sum(len(row["revisions"]) for row in rows)
        )
        self.assertEqual(
            p.audit(rows, {item["spec"]: item["revisions"] for item in rows})[
                "git_history_checked"
            ],
            True,
        )
        with self.assertRaisesRegex(ValueError, "Git history"):
            p.audit(rows, {})

    def test_proposed_cells_are_not_results(self):
        cells = p.proposed()
        self.assertEqual({row["status"] for row in cells}, {"proposal_only"})
        self.assertEqual(len(cells), 210)
        keys = [(r["variant"], r["capital_usd"], r["cost"]) for r in cells]
        self.assertEqual(len(set(keys)), len(cells))
        self.assertEqual(
            {k for k, row in zip(keys, cells, strict=True) if row["primary"]},
            {("A0", 10000, "C0"), ("B0", 100000, "C0")},
        )
        self.assertTrue(
            all(set(r) == {"status", "variant", "capital_usd", "cost", "primary"} for r in cells)
        )

    def test_refuse_gaps_duplicates_and_modified_protocols(self):
        rows = p.records()
        invalid = [
            rows[:-1],
            rows + rows[:1],
            [{**rows[0], "sha256": "0" * 64}, *rows[1:]],
            [{**rows[0], "revisions": rows[0]["revisions"] * 2}, *rows[1:]],
            [{**rows[0], "revisions": ["x" * 40]}, *rows[1:]],
            [{**rows[0], "replay": "any"}, *rows[1:]],
        ]
        for data in invalid:
            with self.assertRaises(ValueError):
                p.audit(data)

    def test_proposal_has_no_evidence_and_checks_require_a_valid_reference(self):
        for name, value in (
            ("round2", "fund_marks"),
            ("inference_audit", None),
            ("europe", "round1:unknown"),
            ("europe", "../../bad"),
            ("factor_audit", "round1"),
        ):
            rows = p.records()
            next(r for r in rows if r["spec"] == name)["evidence"] = value
            with self.assertRaises(ValueError):
                p.audit(rows)

    def test_reject_shallow_and_uncommitted_log(self):
        fake = "1" * 40 + "\n\nspec/test.json\n" + "2" * 40 + "\nspec/test.json\n"
        with (
            patch.object(p.subprocess, "check_output", return_value="true"),
            self.assertRaisesRegex(ValueError, "full Git"),
        ):
            p.history()
        with (
            patch.object(
                p.subprocess, "check_output", side_effect=["false", fake, " M spec/test.json"]
            ),
            self.assertRaisesRegex(ValueError, "uncommitted"),
        ):
            p.history()
        with patch.object(p.subprocess, "check_output", side_effect=["false\n", fake, ""]):
            self.assertEqual(p.history(), {"test": ["1" * 40, "2" * 40]})
