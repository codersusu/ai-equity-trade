import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from audit import inventory as i
from audit import sources


def example(payload=b"demo", url="https://example.org/a"):
    return {"sha256": hashlib.sha256(payload).hexdigest(), "bytes": len(payload), "url": url}


class InventoryTests(TestCase):
    def test_duplicates_size_and_no_cache_mutation(self):
        meta = example()
        alias = dict(meta, url="https://example.org/b")
        with TemporaryDirectory() as d:
            cache = Path(d) / "absent"
            a = i.inventory({"first": [meta, alias], "second": [meta]}, cache)
            self.assertFalse(cache.exists())
            self.assertEqual(a["union"]["missing"], 1)
            self.assertEqual(a["union"]["unverified_bytes"], 4)
            self.assertEqual(a["distinct_urls"], 2)
            with self.assertRaisesRegex(ValueError, "conflicting"):
                i.inventory({"x": [meta, dict(alias, bytes=5)]}, cache)

    def test_corruption_and_links_do_not_count(self):
        m = example()
        with TemporaryDirectory() as d:
            root = Path(d)
            f = root / "objects" / m["sha256"]
            f.parent.mkdir()
            for payload, good in ((b"demo", 1), (b"Demo", 0), (b"short", 0)):
                f.write_bytes(payload)
                r = i.inventory({"x": [m]}, root)
                self.assertEqual(r["union"]["verified"], good)
                self.assertEqual(r["union"]["invalid"], 1 - good)
            m2 = example(b"short")
            alias = f.parent / m2["sha256"]
            alias.symlink_to(f)
            self.assertEqual(i.state(alias, m2), "invalid")

    def test_refuse_non_source_and_invalid_digests(self):
        self.assertEqual(list(i.rows({"hash": "code", "data": [example()]})), [example()])
        for mod in (
            {"sha256": "../secret"},
            {"bytes": True},
            {"url": "file:///local"},
            {"bytes": 0},
        ):
            with self.assertRaisesRegex(ValueError, "invalid"):
                list(i.rows(dict(example(), **mod)))

    def test_no_outgoing_requests_without_explicit_subset_and_flag(self):
        with patch.object(sources, "fetch") as request, patch("builtins.print"):
            with patch("sys.stderr"), self.assertRaises(SystemExit):
                i.main(["--fetch-shared"])
            with patch("sys.stderr"), self.assertRaises(SystemExit):
                i.main(["--only", "main", "--fetch-shared"])
            with patch.object(i, "state", return_value="missing"):
                self.assertEqual(i.main(["--only", "reading"]), 0)
                self.assertEqual(i.main(["--only", "reading", "--require"]), 1)
            with patch.object(i, "state", return_value="invalid"):
                self.assertEqual(i.main(["--only", "basket_budget"]), 1)
            request.assert_not_called()

    def test_reject_shared_mismatch_and_changed_url(self):
        m = example(url=sources.URLS["cal_XNYS"])
        with TemporaryDirectory() as d, patch.object(sources, "fetch") as request:
            with (
                patch.object(i, "shared", return_value={"cal_XNYS": example()}),
                self.assertRaisesRegex(ValueError, "changed primary"),
            ):
                i.fetch_shared("reading", Path(d))
            request.assert_not_called()
            with patch.object(i, "shared", return_value={"cal_XNYS": m}):
                request.return_value = example(b"other")
                with self.assertRaisesRegex(ValueError, "changed input"):
                    i.fetch_shared("reading", Path(d))
                request.assert_called_once_with("cal_XNYS", Path(d))
                f = Path(d) / "objects" / m["sha256"]
                f.parent.mkdir()
                f.write_bytes(b"demo")
                i.fetch_shared("reading", Path(d))
                f.write_bytes(b"Demo")
                with self.assertRaisesRegex(ValueError, "inspect"):
                    i.fetch_shared("reading", Path(d))
                self.assertEqual(request.call_count, 1)

    def test_frozen_groups_include_their_shared_dependencies(self):
        with TemporaryDirectory() as empty:
            report = i.inventory({name: i.group(name) for name in i.GROUPS}, Path(empty))
        self.assertEqual(report["union"]["unique_files"], 2548)
        self.assertEqual(report["union"]["bytes"], 3538770944)
        self.assertEqual(report["distinct_urls"], 2561)
        self.assertEqual(
            {k: v["unique_files"] for k, v in report["groups"].items()},
            {
                "main": 626,
                "reading": 179,
                "replication": 245,
                "reading_routes": 159,
                "reading_provenance": 72,
                "fund_marks": 31,
                "fund_horizons": 95,
                "removal": 407,
                "market_horizons": 10,
                "japan_transition": 11,
                "risk_refresh": 2,
                "market_score": 4,
                "yen_translation": 4,
                "settlement_clock": 324,
                "sector_snapshot": 10,
                "sector_transition": 41,
                "source_probe": 6,
                "ownership": 125,
                "australia": 149,
                "etf_scale": 43,
                "panel_coverage": 53,
                "limit_clock": 6,
                "retrieval": 146,
                "distribution_budget": 4,
                "basket_activity": 45,
                "asset_growth": 4,
                "asset_dates": 125,
                "eps_vintages": 4,
                "eps_review": 89,
                "holdings_frequency": 34,
                "published_styles": 28,
                "style_discrepancies": 45,
                "style_loadings": 16,
                "basket_budget": 22,
                "reinvestment_target": 11,
                "continuity_register": 5,
                "fund_continuity": 2,
            },
        )
        self.assertEqual(len(i.group("main")), 637)
        self.assertEqual(sum(len(i.group(k)) - len(i.shared(k)) for k in i.EXTRA), 2609)
