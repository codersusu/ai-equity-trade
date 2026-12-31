"""SEC input versioning: exact strings, duplicate rows and filing boundaries."""
import csv
import gzip
import json
from pathlib import Path
import tempfile
import unittest

from sec_history import HISTORY, canonical, fingerprint, summarize
from verify_sec import checksum


class SecInputTests(unittest.TestCase):
    def test_digest_invariant_to_order_but_not_to_duplicates(self):
        rows = [["1", "café", "2.02,9.01"], ["001", "two\nlines", "2.02"]]
        a, b = map(canonical, rows)
        self.assertEqual(fingerprint([a, b]), fingerprint([b, a]))
        self.assertEqual(fingerprint([a, b])[1], checksum(rows))
        self.assertNotEqual(fingerprint([a, b])[1], fingerprint([a, b, b])[1])
        self.assertNotEqual(fingerprint([a])[1], fingerprint([canonical(["01", *rows[0][1:]])])[1])

    def test_separate_the_filing_day_from_the_acceptance_timestamp(self):
        with tempfile.TemporaryDirectory() as loc:
            p = Path(loc)
            base = ["1", "example", "2026-03-31", "2026-03-31T19:00:00Z", "8-K", "2.02,9.01", "a.txt"]
            later = [*base[:2], "2026-04-01", *base[3:]]
            with gzip.open(p/"filings.csv.gz", "wt", encoding="utf-8", newline="") as stream:
                csv.writer(stream).writerows([HISTORY, base, later, base, [*base[:5], "12.02", base[-1]]])
            with gzip.open(p/"issuers.csv.gz", "wt", encoding="utf-8", newline="") as stream:
                csv.writer(stream).writerows([["cik", "sic", "name", "former", "current"]])
            for kind in ("coverage", "missing", "exceptions"):
                (p/("owner_"+kind+".csv")).write_text("columns\n")
            sec = dict(issuer_rows=0, filing_rows=4, sha256="synthetic")
            (p/"sec_meta.json").write_text(json.dumps(sec))
            own = dict(targets=0, matched=0, exceptions=0, sha256="synthetic")
            (p/"owner_meta.json").write_text(json.dumps(own))
            s = summarize(p)
            self.assertEqual(s["history_rows"], 4)
            self.assertEqual(s["eightk_times_rows"], 4)
            self.assertEqual(s["item202_rows"], 2)
            self.assertEqual(s["item202_sha256"], checksum([base, base]))
            (p/"owner_meta.json").write_text(json.dumps(dict(own, sha256="other")))
            with self.assertRaisesRegex(ValueError, "Mixed"):
                summarize(p)
