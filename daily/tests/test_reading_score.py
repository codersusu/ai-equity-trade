import hashlib
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import ClassVar
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from audit import reading
from audit import reading_inputs as corpus
from audit import reading_score as score


class SourceTests(TestCase):
    acc = "0001234567-19-012345"
    folder = "/Archives/edgar/data/1234567/000123456719012345/"
    row: ClassVar[dict] = {"cik": 1234567, "accession": acc}

    def test_calendar_can_be_the_only_missing_main_input(self):
        data = b"example"
        sha = hashlib.sha256(data).hexdigest()
        meta = {"sha256": sha, "url": corpus.sources.URLS["cal_XNYS"], "bytes": len(data)}

        def fake(name, cache):
            self.assertEqual(name, "cal_XNYS")
            (cache / "objects").mkdir()
            (cache / "objects" / sha).write_bytes(data)
            return meta

        with (
            TemporaryDirectory() as root,
            patch.object(corpus.sources, "fetch", side_effect=fake) as grab,
        ):
            cache = Path(root)
            with self.assertRaisesRegex(ValueError, "missing"):
                corpus.checked(meta, 100, False, cache)
            grab.assert_not_called()
            for online in (True, False, True):
                self.assertEqual(corpus.checked(meta, 100, online, cache).read_bytes(), data)
            grab.assert_called_once_with("cal_XNYS", cache)

    def test_pinned_calendar_fetch_never_generalizes_to_other_urls(self):
        meta = {"sha256": "a" * 64, "url": corpus.sources.URLS["cal_XNYS"], "bytes": 8}
        with (
            TemporaryDirectory() as root,
            patch.object(corpus.sources, "fetch", return_value={"sha256": "b" * 64}) as grab,
        ):
            with self.assertRaisesRegex(ValueError, "only SEC"):
                corpus.checked(dict(meta, url=meta["url"] + "?x"), 100, True, Path(root))
            grab.assert_not_called()
            with self.assertRaisesRegex(ValueError, "changed input"):
                corpus.checked(meta, 100, True, Path(root))

    def test_strict_issuer_and_date_sample(self):
        def row(cik, accession, day="2019-07-25", form="8-K"):
            return (
                f"{cik}|synthetic|{form}|{day}|edgar/data/{cik}/0000001111-19-{accession:06d}.txt\n"
            )

        raw = [
            row(33, 2),
            row(44, 3),
            row(99, 4),
            row(88, 4),
            row(22, 5, form="8-K/A"),
            row(33, 6, "2019-08-08"),
            row(33, 7),
            row(55, 8, "2019-08-08"),
            row(77, 10, "2019-07-26"),
        ]
        with TemporaryDirectory() as work:
            master = Path(work) / "sample.zip"
            answers = []
            for items in (raw, raw[::-1]):
                with ZipFile(master, "w") as archive:
                    archive.writestr("master.idx", "".join(items))
                answers.append(corpus.frame(master))
        self.assertEqual(answers[0], answers[1])
        counts, rows = answers[0]
        self.assertEqual(counts["2019-07-25"], {"single_cik_original_accessions": 3, "selected": 2})
        self.assertEqual(len(rows), 3)
        self.assertEqual({r["cik"] for r in rows.values()}, {33, 44, 55})
        self.assertEqual(rows["B01"]["cik"], 55)

    def test_item_and_first_document(self):
        def row(t, file):
            return f'<tr><td>2</td><td>Notice</td><td><a href="{self.folder}{file}">{file}</a></td><td>{t}</td></tr>'

        content = (
            self.acc
            + ' Item 2.02: Results<table summary="Document Format Files">'
            + row("EX-99.2", "z.htm")
            + row("EX-99.1", "y.pdf")
            + row("EX-99.01", "first.htm")
            + row("EX-99", "second.txt")
            + "</table>"
        )
        self.assertEqual(
            corpus.attachment(content.encode(), self.row),
            ("eligible", "https://www.sec.gov" + self.folder + "first.htm"),
        )
        self.assertEqual(
            corpus.attachment(content.replace("2.02", "2.03").encode(), self.row),
            ("no_item_202", None),
        )
        self.assertEqual(
            corpus.attachment(content.replace("EX-99", "EX-88").encode(), self.row),
            ("no_eligible_exhibit", None),
        )
        with self.assertRaises(ValueError):
            corpus.attachment(content.replace(self.folder, "/outside/").encode(), self.row)

    def test_offline_digest(self):
        with TemporaryDirectory() as d:
            cache = Path(d)
            desc = {"sha256": "0" * 64, "bytes": 42}
            with self.assertRaises(ValueError):
                corpus.checked(desc, 100, False, cache)
            with self.assertRaises(ValueError):
                corpus.checked({**desc, "sha256": "../unknown"}, 100, False, cache)


class LabelTests(TestCase):
    acc = "0001234567-19-012345"

    def test_entity_quarter_only(self):
        row = {
            "adsh": self.acc,
            "tag": "EarningsPerShareDiluted",
            "version": "us-gaap/2019",
            "ddate": "20190630",
            "qtrs": "1",
            "uom": "USD",
            "segments": "",
            "coreg": "",
            "value": "-0.1500",
        }
        for k, bad in {
            "adsh": "other",
            "tag": "EarningsPerShareBasic",
            "version": "custom/2019",
            "ddate": "20180630",
            "qtrs": "2",
            "uom": "EUR",
            "segments": "s1",
            "coreg": "c1",
            "value": "",
        }.items():
            self.assertEqual(score.diluted_facts([{**row, k: bad}], {self.acc}), {})
        two = {**row, "value": "-0.15"}
        actual = score.diluted_facts([row, two], {self.acc})
        self.assertEqual(actual, {self.acc: {Decimal("-0.15")}})
        for ex, status in (
            ({}, "missing_diluted_entity_value"),
            (actual, "labelled"),
            ({self.acc: {Decimal(1), Decimal(2)}}, "conflicting_diluted_entity_values"),
        ):
            self.assertEqual(
                score.labels({1}, {1: [(self.acc, "20190730")]}, ex)[1]["status"], status
            )

    def test_synthetic_archive(self):
        with TemporaryDirectory() as work:
            path = Path(work) / "fake.zip"
            with ZipFile(path, "w") as z:
                z.writestr(
                    "sub.txt",
                    "adsh\tcik\tform\tfiled\tperiod\n"
                    + f"{self.acc}\t23\t10-Q\t20190821\t20190630\n"
                    + f"{self.acc}\t23\t10-Q/A\t20190822\t20190630\n"
                    + f"{self.acc}\t24\t10-Q\t20190821\t20190630\n" * 2,
                )
                z.writestr(
                    "num.txt",
                    "adsh\ttag\tversion\tddate\tqtrs\tuom\tsegments\tcoreg\tvalue\tfootnote\n"
                    + f"{self.acc}\tEarningsPerShareDiluted\tus-gaap/2019\t20190630\t1\tUSD\t\t\t0.4100\t\n",
                )
            targets = score.from_fsd(path, {22, 23, 24})
        self.assertEqual(targets[22]["status"], "no_matching_10q")
        self.assertEqual(targets[24]["status"], "multiple_10q")
        self.assertEqual(targets[23]["eps_usd"], "0.4100")

    def test_no_invented_answer_or_silent_rewrite(self):
        e = {"C": reading.excerpt(b"Diluted EPS was $1.00.")}
        for x in (["002", 1], ["001", 0], ["001", True]):
            with self.assertRaises(ValueError):
                score.build_picks(e, {"C": (x, "example")}, reading.PLAN)
        with self.assertRaises(ValueError):
            score.build_picks(e, {}, reading.PLAN)
        p = score.build_picks(e, {"C": (["001", 1], "example")}, reading.PLAN)
        score.check_picks(e, p, reading.PLAN)
        p["choices"]["C"]["contextual"] = ["001", -1]
        with self.assertRaises(ValueError):
            score.check_picks(e, p, reading.PLAN)

    def test_conditional_and_paired_counts(self):
        e = reading.excerpt(b"Loss of 8 cents per diluted common share. Cost $0.08.")
        row = score.compare_case(
            e,
            {"status": "labelled", "eps_usd": "-0.08"},
            {"proximity": ["001", 1], "contextual": ["001", -1], "assistant": None},
        )
        self.assertEqual(row["mentions_matching_magnitude"], 2)
        out = score.summary([row, {"reference": {"status": "no_matching_10q"}}])
        self.assertEqual(out["eligible"], 2)
        self.assertEqual(out["labelled"], 1)
        self.assertEqual(out["assistant"]["exact_over_labelled"], 0)
        self.assertIsNone(out["assistant"]["precision_given_answer"])
        self.assertEqual(out["proximity"]["same_magnitude_wrong_sign"], 1)
        self.assertEqual(out["contextual_vs_assistant"]["first_only"], 1)
        self.assertIsNone(score.summary([])["assistant"]["exact_over_labelled"])
