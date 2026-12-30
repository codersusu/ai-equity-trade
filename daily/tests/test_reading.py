from decimal import Decimal
from unittest import TestCase

from audit.reading import TOKEN, contextual, excerpt, mask, normalize, proximity


class ReadingTests(TestCase):
    def test_masking_and_units(self):
        e = excerpt(b"Three months ended June 30, 2019. EPS of .45, loss 12 cents, $1,100.30.")
        self.assertIn("June 30, 2019", e.masked)
        self.assertEqual(
            e.amounts, {"001": Decimal(".45"), "002": Decimal(".12"), "003": Decimal("1100.30")}
        )
        self.assertNotIn(".45", e.masked)
        self.assertNotIn("12", e.masked)
        self.assertNotIn("100.30", e.masked)

    def test_windows_do_not_read_answer_values(self):
        one = excerpt(b"Adjusted diluted EPS was $1.70. GAAP diluted EPS was $0.46.")
        two = excerpt(b"Adjusted diluted EPS was $12.07. GAAP diluted EPS was $0.64.")
        self.assertNotEqual(one.amounts, two.amounts)
        self.assertEqual(one.digest, two.digest)
        self.assertEqual(proximity(one.masked), ("001", 1))
        self.assertEqual(contextual(one.masked), ("002", 1))

    def test_negative_sign_and_context(self):
        e = excerpt(b"Loss of 8 cents per diluted common share.")
        self.assertEqual(proximity(e.masked), ("001", 1))
        self.assertEqual(contextual(e.masked), ("001", -1))
        for s in [
            "Diluted EPS $ (0.25)",
            "Diluted EPS ($0.25)",
            "Diluted EPS -$0.25",
            "Diluted EPS $−0.25",
        ]:
            e = excerpt(s.encode())
            self.assertEqual(proximity(e.masked), ("001", -1))
            self.assertEqual(contextual(e.masked), ("001", -1))

    def test_missing_and_false_targets(self):
        self.assertIsNone(contextual(mask("Basic EPS for 2019 $1.24").masked))
        self.assertIsNone(contextual(mask("Non-GAAP diluted EPS for Q2 was $0.29").masked))
        self.assertIsNone(contextual(mask("2018 diluted EPS was $1.25").masked))
        self.assertIsNone(contextual(mask("Diluted EPS declined 11%").masked))
        self.assertIsNone(proximity(excerpt(b"Basic only $0.47").masked))
        self.assertEqual(excerpt(b"Income $40.00 only").amounts, {})

    def test_no_script_or_pretokenized_evidence(self):
        s = normalize(
            b"<html><script>EPS $1</script><div style='display: none'>EPS 3</div><p>Actual</p></html>"
        )
        self.assertEqual(s, "Actual")
        with self.assertRaises(ValueError):
            normalize(b"EPS @001@")

    def test_anchors_and_limits_do_not_leak_truncated_tokens(self):
        text = (b"0.18 " * 100 + b"Diluted EPS 0.21 " + b"0.25 " * 100) * 20
        e = excerpt(text)
        self.assertLessEqual(len(e.masked), 3600 + 16 * 7)
        self.assertNotIn("@", TOKEN.sub("", e.masked))
        self.assertEqual(list(e.amounts), TOKEN.findall(e.masked))
        self.assertLess(e.masked.count("EPS"), 16)
