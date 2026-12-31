from unittest import TestCase
from unittest.mock import patch

from audit import references


class ReferenceTests(TestCase):
    def test_core_docs_are_indexed(self):
        status = references.review()
        self.assertGreater(status["distinct_citations"], 0)
        self.assertGreater(status["links_to_sections"], 0)

    def test_chinese_heading_with_number_and_punctuation(self):
        counts = references.heading_ids("## 2. 数据、时间与 AI\n### 复核\n### 复核\n")
        self.assertEqual(counts["2-数据时间与-ai"], 1)
        self.assertEqual(counts["复核"], 2)

    def test_block_common_credential_patterns(self):
        for url in (
            "https://x.test/data?api_key=t",
            "https://x.test/data?%74oken=t",
            "https://x.test/data?X-Amz-Signature=test",
            "https://example:x@x.test/f",
            "file:///data",
        ):
            with self.assertRaises(ValueError):
                references.safe_location(url)

    def test_git_and_data_must_point_to_matched_revisions(self):
        row = {
            "kind": "git_revision",
            "url": "https://github.com/x/y/tree/main",
            "commit": "0" * 40,
        }
        with self.assertRaises(ValueError):
            references.record_check(row, {})
        with self.assertRaises(ValueError):
            references.record_check(
                {"kind": "audit_input", "key": "a", "url": "https://example.com/change"},
                {"a": {"url": "https://example.com/previous"}},
            )

    def test_crossref_hashes_describe_metadata_only(self):
        row = {
            "kind": "doi_metadata",
            "url": "https://doi.org/10.0000/example",
            "metadata_url": "https://api.crossref.org/works/10.0000/example",
            "bytes": 123,
            "sha256": "0" * 64,
            "retrieved_utc": "2026-01-03T00:00:00+00:00",
        }
        references.record_check(row, {})
        row["metadata_url"] += "-another"
        with self.assertRaises(ValueError):
            references.record_check(row, {})

    def test_one_wrong_hex_digit_is_a_real_missing_revision(self):
        target = "0123456789abcdef" * 2 + "01234567"
        wrong = target[:4] + "a" + target[5:]
        entries = [
            {
                "kind": "git_revision",
                "commit": target,
                "url": f"https://github.com/codersusu/ai-equity-trade/commit/{target}",
            },
            {
                "kind": "git_revision",
                "commit": wrong,
                "url": f"https://github.com/example/other/commit/{wrong}",
            },
        ]
        for row in entries:
            references.record_check(row, {})
        with self.assertRaisesRegex(ValueError, "outside"):
            references.check_ancestors(entries, {wrong})
        self.assertEqual(references.check_ancestors(entries, {target}), 1)

    def test_optional_full_history_rejects_a_shallow_checkout(self):
        with patch.object(references.subprocess, "check_output", return_value="true\n") as git:
            with self.assertRaisesRegex(ValueError, "full Git"):
                references.ancestors()
            git.assert_called_once()

    def test_default_check_does_not_invoke_git(self):
        with patch.object(references.subprocess, "check_output", side_effect=AssertionError):
            self.assertNotIn("distinct_project_commits_in_history", references.review())
