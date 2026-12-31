from unittest import TestCase

from audit import citation_location as loc
from audit import reading
from audit import reading_provenance as check
from audit.inventory import read


class TokenSource(TestCase):
    def test_mask_preserves_date_and_drops_invisible_nodes(self):
        raw = b"""<html><head><title>999</title></head><body>
        <p>June 30, 2017 EPS <span style="display: none">88</span>
        <b>$</b> 0.81 <a href="#">2016</a> $ 2016</p>
        <script>2010 5</script> end</body></html>"""
        d = loc.map_tokens(raw)
        self.assertIn("June 30, 2017", d.masked)
        self.assertNotIn("88", d.masked)
        self.assertIn("2016 $ @002@", d.masked)
        self.assertEqual(len(d.markers), 2)
        self.assertIsNone(d.markers["001"]["table"])
        self.assertEqual(d.header("002"), [])
        self.assertEqual(d.context("001", 0, 0), "@001@")

    def test_real_cell_indices_include_empty_cells_and_wrapping(self):
        x = b"""<table><tr><th>June 30, 2020</th><th>2019</th></tr>
        <tr><td>Basic</td><td>0.71</td><td>0.68</td></tr>
        <tr><td>Diluted</td><td></td><td><strong>($</strong>0.66)</td><td>0.65</td></tr>
        </table>"""
        d = loc.map_tokens(x)
        pos = d.markers["003"]
        self.assertEqual([pos[k] for k in ("table", "row", "cell")], [1, 3, 3])
        self.assertIn("@003@", d.header("003")[-1][1])
        self.assertEqual(len(d.header("003")), 3)
        self.assertEqual(d.masked, reading.mask(reading.normalize(x)).masked)

    def test_text_numbers_never_inherit_previous_row(self):
        x = b"<div>EPS 0.03<table><tr><td>1</td></tr></table>2</div>"
        d = loc.map_tokens(x)
        self.assertIsNone(d.markers["003"]["cell"])
        self.assertEqual(d.header("002"), [(1, "@002@")])
        self.assertEqual(d.header("001"), [])
        self.assertEqual(d.context("003", 0, 0), "@003@")

    def test_nested_tables(self):
        x = b"""<table><tr><td>Q2</td><td><table><tr><td>$0.98</td></tr></table>
        0.55</td></tr></table>"""
        d = loc.map_tokens(x)
        self.assertEqual(d.markers["001"]["table"], 2)
        self.assertEqual(d.markers["002"]["table"], 1)
        self.assertNotIn("@001@", d.header("002")[0][1])

    def test_unicode_spacing_normalization_and_long_values(self):
        d = loc.map_tokens("2018 EPS ０．１２ — 1,000,121.00, followed by .01".encode())
        self.assertEqual(d.masked, "2018 EPS @001@ - @002@, followed by @003@")
        for t in d.markers:
            self.assertEqual(d.context(t, 0, 0), f"@{t}@")

    def test_not_a_new_opportunity_to_answer(self):
        r = check.assess(
            {"a": ["077", 1], "b": ["077", -1], "c": None, "d": ["078", 1]},
            {"a": True, "b": False, "c": False, "d": True},
            {"077": {"status": "supported_prose"}, "078": {"status": "period"}},
        )
        self.assertEqual(
            r,
            {
                "a": "supported_exact",
                "b": "wrong_value_at_supported_location",
                "c": "abstain",
                "d": "exact_period",
            },
        )


class SourceScope(TestCase):
    def test_both_trials_have_distinct_ids_and_all_selections(self):
        cols = read("citation_judgments")
        seen = set()
        for name, k, _, picks, methods, _, timing in check.cases():
            self.assertNotIn(k, seen)
            self.assertEqual(k[0], "P" if name == "reading" else "R")
            seen.add(k)
            self.assertEqual(set(cols[k]), {picks[m][0] for m in methods if picks[m] is not None})
            self.assertEqual(set(timing), set(check.MODES))
        self.assertEqual(len(seen), 72)
        self.assertEqual(sum(map(len, cols.values())), 139)
        self.assertEqual(seen, set(cols))

    def test_exact_value_from_other_metric_stays_exact_in_primary_score(self):
        r = read("reading_provenance")
        other = r["replication"]
        self.assertEqual(other["cases"]["RA02"]["proximity"], "exact_metric")
        self.assertEqual(other["cases"]["RA02"]["assistant"], "supported_exact")
        same = other["same_automatic_pointer_and_sign"]
        self.assertEqual(same["n"], 15)
        self.assertEqual(
            (
                same["methods"]["proximity"]["exact"],
                same["methods"]["proximity"]["supported_exact"],
            ),
            (9, 8),
        )
        for name, (n, count) in check.SIZES.items():
            section = r[name]
            self.assertEqual((section["all"]["n"], section["distinct_positions"]), (n, count))
            self.assertEqual(sum(section["judgments"].values()), count)
            for tab in section["all"]["methods"].values():
                self.assertEqual(sum(tab["categories"].values()), n)
                self.assertGreaterEqual(tab["exact"], tab["supported_exact"])
