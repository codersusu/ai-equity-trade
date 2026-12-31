import tempfile
import unittest
from datetime import date, datetime, time
from pathlib import Path

from audit import calendars, reading_clock
from audit import removal_classes as cl
from audit import removal_clock as rc
from audit import removal_inputs as tr
from audit import removal_voluntary as v


def date_in_october(n):
    return date(2019, 10, n)


def stamp(day, hour, minute=0):
    return datetime.combine(day, time(hour, minute), calendars.NY)


class RemovalInputsTest(unittest.TestCase):
    def setUp(self):
        self.acc = "0000876661-19-001001"
        self.i = 91
        self.v = 876661
        self.d = date_in_october(10)
        self.n = tr.Notice(self.acc, "25-NSE", self.i, self.v, self.d)

    def test_two_master_rows_do_not_make_two_events(self):
        m = {k: {} for k in tr.TYPES}
        m["25-NSE"][self.acc] = {(self.i, self.d), (self.v, self.d)}
        self.assertEqual(tr.frame(m), {self.acc: self.n})
        m["25-NSE"][self.acc].add((611, self.d))
        with self.assertRaises(ValueError):
            tr.frame(m)

    def test_amendment_not_an_original(self):
        m = {k: {} for k in tr.TYPES}
        m["25-NSE/A"][self.acc] = {(self.i, self.d), (self.v, self.d)}
        self.assertEqual(tr.frame(m)[self.acc].form, "25-NSE/A")
        m["25-NSE"][self.acc] = m["25-NSE/A"][self.acc]
        with self.assertRaises(ValueError):
            tr.frame(m)

    def test_primary_must_be_unique_and_in_directory(self):
        idx = tr.filing_index(self.i, self.acc)
        prefix = idx.rsplit("/", 1)[0] + "/"
        tag = '<tr><td>1</td><td>25</td><td><a href="{}">doc</a></td><td>25</td></tr>'
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "index"
            p.write_text("<table>" + tag.format("/ix?doc=" + prefix + "file.htm") + "</table>")
            self.assertEqual(tr.primary(p, idx), prefix + "file.htm")
            for bad in ["../other.htm", "http://example.org/f.htm", "file.htm?id=1", "list.exe"]:
                p.write_text("<table>" + tag.format(bad) + "</table>")
                with self.assertRaises(ValueError):
                    tr.primary(p, idx)

    def test_one_periodic_and_nearest_event(self):
        f = tr.Filing
        rows = [
            f("d", "8-K", 91, date_in_october(11)),
            f("a", "8-K", 91, date_in_october(9)),
            f("c", "8-K", 91, date_in_october(9)),
            f("e", "10-Q", 91, self.d),
            f("b", "10-Q", 91, date_in_october(2)),
            f("m", "10-K", 91, date_in_october(6)),
            f("h", "10-Q", 27, date_in_october(9)),
            f("z", "8-K", 12, self.d),
        ]
        before, event = tr.select(self.n, rows)
        self.assertEqual((before.acc, event.acc), ("m", "a"))
        self.assertEqual(tr.select(self.n, [f("f", "8-K", 91, date_in_october(18))]), (None, None))
        self.assertIsNotNone(tr.select(self.n, [f("f", "8-K", 91, date_in_october(17))])[1])

    def test_actual_issuer_and_venue(self):
        contents = """<notificationOfRemoval><exchange><cik>876661</cik></exchange>
          <issuer><cik>91</cik></issuer><descriptionClassSecurity>Common Stock</descriptionClassSecurity>
          <ruleProvision>17 CFR 240.12d2-2(a)(3)</ruleProvision>
          <signatureData><signatureDate>2019-10-10</signatureDate></signatureData></notificationOfRemoval>"""
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "primary.xml"
            path.write_text(contents)
            info, title = cl.xml_fields(path, self.n)
            self.assertEqual(
                (info["venue"], title, info["provision"]), ("NYSE", "Common Stock", "a3")
            )
            self.assertTrue(info["no_dedicated_identifier_or_terms_field"])
            path.write_text(contents.replace("<issuer>", "<issuer><ticker>TEST</ticker>"))
            self.assertFalse(
                cl.xml_fields(path, self.n)[0]["no_dedicated_identifier_or_terms_field"]
            )
            path.write_text(contents.replace("876661", "1143313"))
            with self.assertRaises(ValueError):
                cl.xml_fields(path, self.n)

    def test_voluntary_missing_checkbox(self):
        acc = "0000049728-19-000106"
        txt = "NYSE American Common Stock December 31, 2019 "
        self.assertEqual(
            v.validate(acc, txt + "Pursuant to 17 CFR 240.12d2-2(c)")["provision"], "unknown_mark"
        )
        self.assertEqual(
            v.validate(acc, txt + "☒ Pursuant to 17 CFR 240.12d2-2(c)")["provision"], "c"
        )

    def test_sampling_without_replacements(self):
        records = {str(i): {"form": "25-NSE", "kind": "common"} for i in range(50)}
        total, baseline = cl.sample(records, {"salt": "fixed"})
        self.assertEqual((total, len(baseline)), (50, 24))
        for a in cl.KNOWN:
            records[a] = {"form": "25-NSE", "kind": "common"}
        records["vol"] = {"form": "25", "kind": "common"}
        records["am"] = {"form": "25-NSE/A", "kind": "common"}
        records["other"] = {"form": "25-NSE", "kind": "preferred"}
        self.assertEqual(
            cl.sample(dict(reversed(list(records.items()))), {"salt": "fixed"}), (total, baseline)
        )


class ClockTest(unittest.TestCase):
    def setUp(self):
        self.days = [date_in_october(i) for i in (3, 4, 7, 8, 9, 10, 11, 14, 15)]
        self.times = reading_clock.timeline(self.days, rc.CUT)
        self.clock = {d: (stamp(d, 9, 30), stamp(d, 16)) for d in self.days}

    def test_trailing_zeros_censoring_and_absent_label(self):
        self.assertEqual(rc.summarize({})["status"], "no_code_row")
        self.assertEqual(rc.summarize({self.days[1]: (0, 0)})["status"], "no_positive_row")
        sample = {self.days[1]: (0, 1), self.days[2]: (0, 0)}
        r = rc.summarize(sample)
        self.assertEqual(r["last_positive"], "2019-10-04")
        self.assertEqual(r["trailing_zero_rows"], 1)
        self.assertEqual(r["status"], "observed")
        sample[rc.LAST] = (1, 0)
        self.assertEqual(rc.summarize(sample)["status"], "right_censored")

    def test_review_and_order_are_distinct(self):
        counts = {self.days[1]: (5, 0), self.days[3]: (0, 5)}
        r = rc.potential_receipt(stamp(self.days[1], 14), self.times, counts)
        self.assertEqual(r["daily"], {"next": "2019-10-07", "coverage": "only_later_positive"})
        self.assertEqual(r["week_end"], r["daily"])
        r = rc.potential_receipt(stamp(self.days[1], 23, 31), self.times, counts)
        self.assertEqual(r["daily"]["coverage"], "positive_on_next")
        self.assertEqual(r["week_end"]["coverage"], "after_last_positive")

    def test_before_open_is_still_after_next_review(self):
        d = self.days[2]
        r = rc.comparison(stamp(d, 8), d, self.clock, {d: (7, 0)}, self.times)
        self.assertEqual(r["acceptance_relative_to_last_positive"], "before_open")
        self.assertEqual(r["opportunities"]["daily"]["coverage"], "after_last_positive")
        rr = rc.comparison(stamp(d, 16), d, self.clock, {d: (7, 0)}, self.times)
        self.assertEqual(rr["acceptance_relative_to_last_positive"], "at_or_after_close")

    def test_out_of_window(self):
        r = rc.potential_receipt(stamp(rc.LAST, 10), self.times, {self.days[1]: (1, 0)})
        self.assertEqual({v["coverage"] for v in r.values()}, {"outside_quarter"})
        with self.assertRaises(ValueError):
            rc.potential_receipt(datetime(2019, 10, 4), self.times, {})
