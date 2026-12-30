"""Offline tests. Generated examples deliberately contain faulty inputs."""

import json
import tempfile
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from audit import costs, filings, markets, sources
from audit.__main__ import compare, get_index


class FeeTests(unittest.TestCase):
    def test_whole_share_min_cap_and_volume(self):
        self.assertEqual(costs.commission(2, D(40)), D("0.80"))
        self.assertEqual(costs.commission(20, D(40)), D(1))
        self.assertEqual(costs.commission(300, D(40)), D("1.50"))

    def test_checks_are_not_trades(self):
        self.assertEqual(costs.friction(1000, 0)["orders"], 0)
        self.assertEqual(D(costs.friction(1000, 0)["cost_bp_of_start"]), D(0))
        c = costs.friction(1000, 12)
        self.assertEqual(c["orders"], 48)
        self.assertEqual(D(c["cost_bp_of_start"]), D("403.2"))
        self.assertEqual(D(costs.friction(100000, 12)["cost_bp_of_start"]), D(24))

    def test_fractional_or_negative(self):
        with self.assertRaises(ValueError):
            costs.commission(0.5, D(100))
        with self.assertRaises(ValueError):
            costs.friction(1234, 12)
        with self.assertRaises(ValueError):
            costs.friction(1000, -1)

    def test_fee_illustration_not_market_results(self):
        ref = json.loads(sources.REFERENCE.read_bytes())
        self.assertEqual(ref["illustrative_costs"], costs.audit())


class FilingTests(unittest.TestCase):
    def setUp(self):
        self.acc = "0000000001-19-000001"
        self.first = f"1|A|10-K|2019-03-11|edgar/data/1/{self.acc}.txt"
        self.other = f"2|B|10-K|2019-03-11|edgar/data/2/{self.acc}.txt"
        self.sub = {
            "adsh": self.acc,
            "form": "10-K",
            "filed": "20190311",
            "period": "20181231",
            "accepted": "2019-03-08 19:24:00.0",
            "cik": "1",
        }

    def test_joint_filing_and_date_disagreement(self):
        master, n = filings.parse_master(["header", self.first, self.other])
        self.assertEqual(n, 2)
        r = filings.coverage(master, [self.sub])["10-K"]
        self.assertEqual(r["master_rows"], 2)
        self.assertEqual(r["master_filings"], 1)
        self.assertEqual(r["matched"], 1)
        self.assertEqual(r["filed_date_not_acceptance_day"], 1)
        self.assertEqual(r["rounded_period_to_filed_median_days"], 70)
        self.assertEqual(r["accepted_at_or_after_1600"], 1)

    def test_fsd_rounding_disclosure(self):
        view = json.loads(sources.REFERENCE.read_bytes())["checks"]["edgar_2019q1"]
        self.assertEqual(view["archive_time_fields"]["period"], "nearest_month_end")
        self.assertEqual(view["time_probes"]["apple"]["actual_days_to_filed"], 32)
        self.assertEqual(view["time_probes"]["apple"]["rounded_period_to_filed_days"], 30)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "example.zip"
            with ZipFile(p, "w") as z:
                z.writestr("readme.htm", "<div>period has changed</div>")
            with self.assertRaisesRegex(ValueError, "precision"):
                filings.rounded_period_note(p)

    def test_index_date_rejects_multiple_dates(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "index"
            block = "<b>Period of Report</b><div>2018-12-29</div>"
            p.write_text(f"<div>{self.acc}</div>" + block)
            self.assertEqual(
                filings.index_date(p, self.acc, "Period of Report"), date(2018, 12, 29)
            )
            p.write_text(f"<div>{self.acc}</div>" + block * 2)
            with self.assertRaisesRegex(ValueError, "ambiguous"):
                filings.index_date(p, self.acc, "Period of Report")

    def test_same_cik_or_different_dates_fail(self):
        for row in (self.first, self.other.replace("03-11", "03-12")):
            with self.assertRaises(ValueError):
                filings.parse_master([self.first, row])

    def test_unmatched_and_amended_do_not_merge(self):
        master, _ = filings.parse_master([self.first])
        result = filings.coverage(master, [{**self.sub, "form": "10-K/A"}])
        self.assertEqual(result["10-K"]["master_only"], 1)
        self.assertEqual(result["10-K/A"]["fsd_only"], 1)

    def test_wrong_cik_or_duplicate_sub_fails(self):
        master, _ = filings.parse_master([self.first])
        for rows in ([{**self.sub, "cik": "9"}], [self.sub, self.sub]):
            with self.assertRaises(ValueError):
                filings.coverage(master, rows)

    def test_acceptance_preserves_dst_and_checks_identity(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "index"
            for month, offset in (("01", "-05:00"), ("07", "-04:00")):
                p.write_text(
                    f"<b>{self.acc}</b><div>Accepted</div><div>2019-{month}-01 16:00:02</div>"
                )
                self.assertTrue(filings.accepted(p, self.acc).isoformat().endswith(offset))
                with self.assertRaises(ValueError):
                    filings.accepted(p, "bad-accession")


class QuoteTests(unittest.TestCase):
    def test_prices_are_scaled(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "tiny"
            with ZipFile(p, "w") as z:
                z.writestr("a.csv", "20190102 00:00,80000,90000,70000,81000,100\n")
            self.assertEqual(markets.bars(p, 2019)[date(2019, 1, 2)], D("8.1"))

    def test_duplicate_zero_volume_or_bad_ohlc_rejected(self):
        good = "20190102 00:00,80000,90000,70000,81000,100\n"
        for content in (
            good + good,
            good.replace(",100\n", ",0\n"),
            good.replace("81000", "99000"),
        ):
            with tempfile.TemporaryDirectory() as d:
                p = Path(d) / "bad"
                with ZipFile(p, "w") as z:
                    z.writestr("a.csv", content)
                with self.assertRaises(ValueError):
                    markets.bars(p, 2019)

    def test_weekend_ex_day_and_pay_day_are_different(self):
        prev, ex, pay = date(2019, 1, 4), date(2019, 1, 7), date(2019, 2, 1)
        factors = [(prev, D("0.99"), 1, D(100)), (date(2050, 12, 31), D(1), 1, 0)]
        prices = {prev: D(100), ex: D(99)}
        result = markets.match_distributions(prices.keys(), prices, {ex: (pay, D(1))}, factors)
        self.assertEqual(result["ex_to_pay_days"], [25])
        for actions in ({pay: (pay, D(1))}, {ex: (pay, D(2))}):
            with self.assertRaises(ValueError):
                markets.match_distributions(prices.keys(), prices, actions, factors)

    def test_vintages_use_percentage_points_and_align_months(self):
        a = {"201901": [D(0)] * 4}
        b = {"201901": [D("0.01")] * 4}
        r = markets.revisions(a, b)["components"]["SMB"]
        self.assertEqual(D(r["max_abs_bp"]), D(1))
        with self.assertRaises(ValueError):
            markets.revisions(a, {"201902": b["201901"]})

    def test_year_bound_for_jpx(self):
        with self.assertRaises(ValueError):
            sources.resolve_jpx(b'<select><option value="2020.html">2020</option></select>')
        html = b'<select><option value="archives-08.html">2019</option></select>'
        self.assertEqual(sources.resolve_jpx(html), sources.JPX + "archives-08.html")
        with self.assertRaises(ValueError):
            sources.resolve_jpx(html.replace(b"archives-08", b"https://example.org/a"))


class ReproductionTests(unittest.TestCase):
    def test_published_manifest(self):
        index = json.loads(sources.REFERENCE.read_bytes())["sources"]
        self.assertEqual(set(index), set(sources.URLS))
        for name, row in index.items():
            self.assertEqual(sources.URLS[name], row["url"])
            self.assertRegex(row["sha256"], r"^[a-f0-9]{64}$")
            self.assertGreater(row["bytes"], 0)

    def test_hash_and_result_changes_are_distinct(self):
        ref = {"schema": 1, "sources": {"a": {"sha256": "old"}}, "checks": {"a": 1}}
        self.assertEqual(compare({**ref, "sources": {"a": {"sha256": "new"}}}, ref), (["a"], []))
        self.assertEqual(compare({**ref, "checks": {"a": 0}}, ref), ([], ["checks"]))

    @patch("audit.__main__.sys.stderr")
    def test_partial_run_resumes_without_network(self, _stderr):
        with tempfile.TemporaryDirectory() as d, patch("audit.__main__.fetch") as f:
            p = Path(d)
            f.side_effect = [{"key": 1}, OSError("interrupted")]
            with self.assertRaises(OSError):
                get_index(p)
            remaining = len(sources.URLS) - 1
            f.side_effect = [{"key": 2}] * remaining
            self.assertEqual(len(get_index(p)), remaining + 1)
            self.assertEqual(f.call_count, remaining + 2)

    def test_cache_tamper_fails_closed(self):
        with tempfile.TemporaryDirectory() as d, patch.object(sources, "URLS", {"x": "x"}):
            cache = Path(d)
            folder = cache / "objects"
            folder.mkdir()
            p = folder / "tmp"
            p.write_bytes(b"abc")
            sha = sources.digest(p)
            q = p.rename(folder / sha)
            index = {"x": {"sha256": sha, "bytes": 3}}
            self.assertEqual(sources.inputs(index, cache)["x"], q)
            q.write_bytes(b"def")
            with self.assertRaises(ValueError):
                sources.inputs(index, cache)
