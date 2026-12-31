"""Pure HTML fixtures. The changing source pages are not checked in."""

import json
import unittest

from audit.catalogue import EVIDENCE, SPEC, digest, lookup, parse, summarize

SAMPLE = b"""
<body>
<div>ZI-DELISTED (Version 1) Start Date:2010-01-03</div>
<p>zi (Version 2) Start Date:2020-03-08</p>
<p>ZI.A (Other class) Start Date: 2011-01-01</p>
<p>ZI.A (Other class) Start Date: 2011-01-01</p>
<span>A-DELISTED-DELISTED (X) Start Date:2012-01-01</span>
<p>BAD (Y) Start Date:2019-02-29</p>
<div>Missing Start Date:</div>
<script>EX (Don't take) Start Date:1998-02-20</script>
</body>
"""


class CatalogueTests(unittest.TestCase):
    def setUp(self):
        self.book, self.stats = parse(SAMPLE)

    def test_validation(self):
        self.assertEqual(self.stats["parsed"], 5)
        self.assertEqual(self.stats["tagged_rows"], 2)
        self.assertEqual(self.stats["unparsed"], 2)
        self.assertEqual(self.stats["distinct_base_codes"], 3)
        self.assertEqual(self.stats["base_codes_repeated"], 2)
        with self.assertRaises(ValueError):
            parse(b"<body>EMPTY</body>")

    def test_cutoff_and_tag(self):
        row = lookup(self.book, "Zi", "2010-01-03")
        self.assertEqual(row["matches"], 2)
        self.assertEqual(row["too_late"], 1)
        self.assertEqual(row["tagged_not_excluded_by_start"], 1)
        self.assertEqual(row["not_excluded_by_start"], 1)
        self.assertEqual(lookup(self.book, "ZI", "2010-01-02")["too_late"], 2)

    def test_identity(self):
        self.assertNotIn("A", self.book)
        self.assertNotIn("ZIA", self.book)
        self.assertIn("A-DELISTED", self.book)
        self.assertEqual(lookup(self.book, "ZI.A", "2010-01-05")["matches"], 2)

    def test_cases_rows_missing(self):
        result = summarize([lookup(self.book, code, "2010-01-03") for code in ("ZI", "ZI.A", "F")])
        self.assertEqual(result["cases"], 3)
        self.assertEqual(result["no_matching_row"], 1)
        self.assertEqual(result["several_matching_rows"], 2)
        self.assertEqual(result["some_start_too_late"], 2)
        self.assertEqual(result["every_start_too_late_if_present"], 1)
        self.assertEqual(result["count_of_rows"]["too_late"], 3)
        self.assertEqual(summarize([])["cases"], 0)

    def test_original_snapshot_consistency(self):
        summary = json.loads(EVIDENCE.read_text())
        config = json.loads(SPEC.read_text())
        self.assertTrue(summary["frozen_inputs"])
        self.assertEqual(summary["spec_sha256"], digest(SPEC))
        self.assertEqual(len(summary["unresolved"]), 7)
        cases = summary["prior_case_flags"]
        self.assertEqual(len(cases), 17)
        for k in ("stocks", "etfs"):
            self.assertEqual(summary["directory_sha256"][k], config["metadata"][k]["sha256"])
            self.assertEqual(summary["counts"][k]["unparsed"], 0)
            rows = [r[k] for r in cases.values()]
            self.assertEqual(summarize(rows), summary["summary"][k])
            self.assertEqual(summary["controls"][k].keys(), config["controls"][k].keys())
        self.assertEqual(summary["summary"]["stocks"]["some_tagged_not_excluded"], 17)
        self.assertEqual(summary["summary"]["stocks"]["count_of_rows"]["matches"], 18)
        self.assertEqual(summary["summary"]["etfs"]["no_matching_row"], 17)
