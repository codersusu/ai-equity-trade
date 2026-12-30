"""Post-score diagnostics must never turn missing primary labels into successes."""

import json
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from audit import reading_crosscheck as cross
from audit import reading_score as score

XML = """<x:xbrl xmlns:x="http://www.xbrl.org/2003/instance"
 xmlns:f="http://fasb.org/us-gaap/2019-01-31"
 xmlns:d="http://xbrl.sec.gov/dei/2019-01-31"
 xmlns:c="http://www.xbrl.org/2003/iso4217">
<x:context id="q"><x:entity><x:identifier scheme="http://www.sec.gov/CIK">001</x:identifier></x:entity>
<x:period><x:startDate>2019-04-01</x:startDate><x:endDate>2019-06-30</x:endDate></x:period></x:context>
<x:unit id="u"><x:divide><x:unitNumerator><x:measure>c:USD</x:measure></x:unitNumerator>
<x:unitDenominator><x:measure>x:shares</x:measure></x:unitDenominator></x:divide></x:unit>
<d:DocumentType contextRef="q">10-Q</d:DocumentType>
<d:DocumentPeriodEndDate contextRef="q">2019-06-30</d:DocumentPeriodEndDate>
<d:DocumentFiscalPeriodFocus contextRef="q">Q2</d:DocumentFiscalPeriodFocus>
<d:EntityCentralIndexKey contextRef="q">0001</d:EntityCentralIndexKey>
<f:EarningsPerShareDiluted contextRef="q" unitRef="u">-0.42</f:EarningsPerShareDiluted>
</x:xbrl>"""


class OriginalTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "example"

    def read(self, s=XML):
        self.file.write_text(s)
        return cross.facts(self.file, 1, cross.TARGET)

    def test_signed_units_and_versions(self):
        self.assertEqual(self.read()["diluted"]["value_usd_per_share"], "-0.42")
        for a, b in (
            ("x:shares", "x:pure"),
            ("c:USD", "c:JPY"),
            ("2003/iso4217", "2001/untrusted"),
        ):
            with self.assertRaisesRegex(ValueError, "USD per share"):
                self.read(XML.replace(a, b))

    def test_reject_bad_id_end_and_context(self):
        for a, b in (
            ("2019-06-30", "2019-06-28"),
            (">0001<", ">0002<"),
            ("10-Q", "10-K"),
            ("001</x:identifier", "002</x:identifier"),
        ):
            with self.assertRaises(ValueError):
                self.read(XML.replace(a, b))
        self.assertNotIn("diluted", self.read(XML.replace("2019-04-01", "2019-01-01")))
        self.assertNotIn("diluted", self.read(XML.replace("fasb.org", "third-party")))
        with self.assertRaises(ValueError):
            self.read("<!DOCTYPE xbrl>" + XML)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.read(XML.replace("</x:xbrl>", '<x:unit id="u"/></x:xbrl>'))

    def test_share_classes_and_duplicate_values_do_not_fabricate_an_entity_total(self):
        context = XML[XML.index("<x:context") : XML.index("</x:context>") + len("</x:context>")]
        dim = context.replace('id="q"', 'id="dim"').replace(
            "</x:entity>", "<x:segment/></x:entity>"
        )
        fact = '<f:EarningsPerShareDiluted contextRef="q" unitRef="u">-0.42</f:EarningsPerShareDiluted>'
        more = XML.replace(fact, dim + fact.replace('"q"', '"dim"'))
        self.assertEqual(self.read(more)["segmented_context_values"], 1)
        self.assertNotIn("diluted", self.read(more))
        twice = XML.replace(fact, fact + fact)
        self.assertEqual(self.read(twice)["diluted"]["equal_facts"], 2)
        with self.assertRaisesRegex(ValueError, "multiple"):
            self.read(twice.replace("0.42", "0.41", 1))

    def test_joint_tag_no_extra_score(self):
        row = {"10q": "a", "status": "missing_diluted_entity_value"}
        data = self.read(XML.replace("EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"))
        extracted = {"joint": {"a": {Decimal("-0.42")}}, "diluted": {}}
        self.assertEqual(cross.reconcile(row, data, extracted), "joint_only")
        self.assertEqual(row, {"10q": "a", "status": "missing_diluted_entity_value"})
        data.update(self.read())
        self.assertEqual(cross.reconcile(row, data, extracted), "fsd_joint_only_xml_both")
        with self.assertRaisesRegex(ValueError, "disagree"):
            cross.reconcile(row, data, {"joint": {"a": {Decimal("0.42")}}, "diluted": {}})

    def test_url_requires_named_cofiler_and_same_accession(self):
        acc = "0000000001-19-000001"
        link = cross.filing_index(2, acc).rsplit("/", 1)[0] + "/instance.xml"
        header = f'<div>{acc}</div><b class="companyName">CIK: 0001</b><b class="companyName">CIK: 0002</b>'
        page = f'<table summary="Data Files"><tr><td>1</td><td>2</td><td><a href="{link}">XML</a></td><td>EX-101.INS</td><td>10</td></tr></table>'
        self.file.write_text(header + page)
        self.assertEqual(cross.instance_url(self.file, 1, acc), link)
        for bad in (
            page.replace("data/2/", "data/3/"),
            page.replace("000000000119000001", "000000000119000002"),
            page.replace("www.sec.gov", "example.org"),
            page.replace("instance.xml", "../instance.xml"),
            page + page,
        ):
            self.file.write_text(header + bad)
            with self.assertRaises(ValueError):
                cross.instance_url(self.file, 1, acc)

    def test_day_floor_never_moves_a_clock_back(self):
        a = datetime(2019, 8, 7, 21, 30, tzinfo=cross.calendars.NY)
        self.assertEqual(cross.with_floor(a, a.date() - timedelta(days=1)), a)
        self.assertEqual(cross.with_floor(a, date(2019, 8, 8)).date(), date(2019, 8, 8))

    def test_frozen_denominator_and_time_diagnostic(self):
        g = json.loads(score.RESULTS.read_bytes())
        q = json.loads(cross.REPORT.read_bytes())
        self.assertEqual(q["breakdown"]["primary_verified"], g["pooled"]["labelled"])
        self.assertEqual(q["original_labels_with_exact_end"]["labelled"], 28)
        self.assertEqual(q["omitted_joint_only_negative"], 7)
        self.assertEqual(q["primary_negative"], 6)
        self.assertEqual(q["timely"]["23:30_daily"]["assistant_exact_proximity_not_exact"], ["B05"])
        self.assertEqual(q["timely"]["23:30_daily"]["only_assistant_exact"], [])
        self.assertEqual(q["timely"]["23:30_week_end"]["assistant"]["correct"], 4)
        self.assertEqual(q["timely"]["23:30_month_end"]["proximity"]["correct"], 4)
        self.assertEqual(q["timely_with_filing_date_floor"]["23:30_daily"]["8k_first"], 15)


if __name__ == "__main__":
    unittest.main()
