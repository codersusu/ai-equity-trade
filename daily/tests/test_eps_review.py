import hashlib
import json
import unittest

from audit import eps_originals as original
from audit import eps_package as pack
from audit import eps_review as v
from audit.sources import digest


def item(amount="101", decimals="0", start="2020-04-01", end="2020-06-30"):
    return {"value": amount, "decimals": decimals, "from": start, "through": end}


ACC = "0001234567-20-000012"
SAMPLE = (
    b"<SEC-HEADER>0001234567-20-000012.hdr.sgml : 20200826\n"
    b"<ACCEPTANCE-DATETIME>20200807183710\n"
    b"ACCESSION NUMBER:\t0001234567-20-000012\n"
    b"CONFORMED SUBMISSION TYPE:\t10-Q\n"
    b"CONFORMED PERIOD OF REPORT:\t20200630\n"
    b"FILED AS OF DATE:\t20200807\n"
    b"\t CENTRAL INDEX KEY:\t0000000123\n</SEC-HEADER>\n"
    b"<DOCUMENT>\n<TYPE>10-Q\n<SEQUENCE>1\n<FILENAME>main.htm\n<TEXT>\n"
    b"<html>Main</html>\n</TEXT>\n</DOCUMENT>\n"
    b"<DOCUMENT>\n<TYPE>EX-101.INS\n<SEQUENCE>8\n<FILENAME>obs.xml\n<TEXT>\n"
    b"<XBRL>\n<root/>\n</XBRL>\n</TEXT>\n</DOCUMENT>\n"
)
ROW = {
    "accession": ACC,
    "cik": 123,
    "filed": "20200810",
    "accepted": "2020-08-07T18:37:00",
    "eps": "0.123",
    "comparative_eps": "-0.09",
}


class Package(unittest.TestCase):
    def test_header_does_not_replace_date(self):
        r = original.cover(None, ROW, SAMPLE)
        self.assertEqual(r["filed"], "2020-08-07")
        self.assertEqual(r["fsd_minus_filed_days"], 3)
        self.assertEqual(r["fsd_minus_index_seconds"], -10)
        self.assertEqual(r["package_header_stamp"], "2020-08-26")
        self.assertFalse(r["index_available"])

    def test_identity_conflicts(self):
        for row in (dict(ROW, cik=987), dict(ROW, accession="0001000000-11-000000")):
            with self.assertRaises(ValueError):
                pack.header(SAMPLE, row)
        with self.assertRaises(ValueError):
            original.label(dict(ROW, accession="../x"))
        with self.assertRaises(ValueError):
            original.label(dict(ROW, cik=True))

    def test_package_extracts_sections(self):
        self.assertEqual(pack.extract(SAMPLE, "10-Q"), ("main.htm", b"<html>Main</html>"))
        self.assertEqual(pack.extract(SAMPLE, "EX-101.INS"), ("obs.xml", b"<root/>"))

    def test_malformed_packages(self):
        for data in (
            SAMPLE * 2,
            SAMPLE[:-18],
            SAMPLE.replace(b"</XBRL>", b""),
            SAMPLE.replace(b"obs.xml", b"../obs.xml"),
        ):
            with self.assertRaises(ValueError):
                pack.extract(data, "EX-101.INS")
        with self.assertRaises(ValueError):
            pack.extract(SAMPLE.replace(b"<SEQUENCE>1", b"<SEQUENCE>3"), "10-Q")

    def test_price_elements_not_fetched(self):
        with self.assertRaises(ValueError):
            pack.extract(SAMPLE, "GRAPHIC")


class Original(unittest.TestCase):
    def test_rounding_is_kept_distinct(self):
        for decimals in ("INF", "0"):
            exact = item("286569251", decimals)
            rounded = item("286569000", "-3")
            self.assertEqual(
                original.compare("286569251", [rounded, exact]), "multiple_rounding_compatible"
            )
            self.assertEqual(original.compare("286569251", [rounded]), "differs")
            self.assertEqual(original.compare("286569251", [rounded, exact, item()]), "ambiguous")

    def test_time_and_values_not_pooled(self):
        other = item(start="2020-03-30")
        self.assertEqual(original.compare("101", [item(), other]), "ambiguous")
        self.assertEqual(original.compare("101", [item(), item()]), "agrees")
        self.assertEqual(original.compare(None, [item()]), "only_in_original")
        self.assertEqual(original.compare("101", []), "not_located")
        self.assertEqual(original.compare(None, []), "both_absent")
        a = {"facts": {"eps": [item()]}}
        b = {"facts": {"comparative_eps": [other]}}
        self.assertEqual(v.compare_periods(a, b)["result"], "different")
        b["facts"]["comparative_eps"] = []
        self.assertEqual(v.compare_periods(a, b)["result"], "unresolved")

    def test_hidden_rows_and_nbsp(self):
        doc = b"""<html><body><script>hidden</script><div style="display: none">bad</div>
        <table><tr><td>June&nbsp;30</td><td>dates</td></tr></table></body></html>"""
        content, rows = original.page_text(doc)
        self.assertNotIn("hidden", content)
        self.assertNotIn("bad", content)
        self.assertEqual(rows, ["June 30 dates"])


class HandRead(unittest.TestCase):
    def setUp(self):
        self.rows = [
            "Three Months Ended June 30 Six Months Ended June 30",
            "2019 2020 2019 2020",
            "EPS—diluted",
            "Net income $ (0.09 ) $ 0.123 $ 7.00 $ 2.00",
        ]
        self.pos = {
            "quarter_header": 0,
            "years": 1,
            "eps": 3,
            "current": "0.123",
            "comparative": "-0.09",
        }

    def assess(self):
        self.pos["row_digest"] = hashlib.sha256(self.rows[-1].encode()).hexdigest()
        return v.statement(self.rows, self.pos, ROW)

    def test_earlier_year_first(self):
        self.assertEqual(self.assess(), {"eps": "agrees", "comparative_eps": "agrees"})

    def test_dash_is_not_a_value(self):
        self.rows[-1] = "Net income $ — $ 0.123"
        self.pos["comparative"] = None
        self.assertEqual(self.assess()["comparative_eps"], "dash")

    def test_incomplete_or_wrong_quarter(self):
        for h in (
            "Six Months Ended June 30 Three Months Ended June 30",
            "Three months ended December 31",
            "Three months June",
        ):
            self.rows[0] = h
            with self.assertRaises(ValueError):
                self.assess()

    def test_unrelated_line_and_inverted_sign(self):
        self.pos["comparative"] = "0.09"
        with self.assertRaises(ValueError):
            self.assess()
        self.pos["comparative"] = "-0.09"
        self.rows[2] = "Basic"
        with self.assertRaises(ValueError):
            self.assess()

    def test_reference_relationships(self):
        saved = json.loads(v.REPORT.read_bytes())
        self.assertEqual(saved["readings_sha256"], digest(v.READINGS))
        self.assertEqual(saved["screen_sha256"], digest(v.frame.REPORT))
        self.assertEqual(len(saved["sources"]), 89)
        self.assertEqual(saved["summary"]["eps_xml"], {"agrees": 60})
        self.assertEqual(saved["summary"]["quarter_discrepancies"], ["08a_08b"])
        self.assertEqual(saved["summary"]["filed_discrepancies"], ["10b"])
