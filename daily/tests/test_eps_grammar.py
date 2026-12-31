from unittest import TestCase

from audit.eps_grammar import align, pick


class GrammarTests(TestCase):
    def test_calendar_remapping_preserves_pointers(self):
        for y in (2016, 2018):
            text = f"{y} vs {y - 1}, 2Q{y % 100} $@2018@ $@0005@"
            self.assertEqual(align(text, y), "2019 vs 2018, 2Q19 $@2018@ $@0005@")
        with self.assertRaises(ValueError):
            align("no", 2022)

    def test_text_amounts(self):
        for raw in [
            "The quarter's diluted EPS was $@009@ or $@003@ on a prior basis",
            "The company earned $@009@ per fully diluted common share.",
            "Basic and diluted earnings per share $@009@",
            "Our income for the quarter totaled @009@ cents per diluted share",
            "Earnings per diluted share: $@009@",
            "Adjusted profits $@003@ per diluted share. GAAP diluted EPS $@009@",
        ]:
            with self.subTest(raw=raw):
                self.assertEqual(pick(raw), ("009", 1))

    def test_loss_sign_and_accounting(self):
        for raw in [
            "Quarterly net loss of $@001@ million, or $@002@ per diluted share",
            "Diluted loss per share of @002@ cents",
            "Diluted EPS of ($@002@)",
            "diluted earnings per share $ ( @002@ )",
            "Diluted: −$@002@",
        ]:
            with self.subTest(raw=raw):
                self.assertEqual(pick(raw), ("002", -1))
        self.assertEqual(pick("Net income (loss) per diluted share $@003@"), ("003", 1))

    def test_abstain(self):
        for text in [
            "Basic EPS $@001@",
            "Net earnings per share $@001@",
            "Prior diluted earnings per share $@001@",
            "2018 diluted EPS $@001@",
            "Estimated 2019 pro forma profit of $@001@ per diluted share",
            "Six months diluted EPS of $@001@",
            "Diluted EPS $@001@ million",
            "Income $@001@ million",
            "Non-GAAP diluted EPS: $@001@",
            "Adjusted results $@001@ per diluted share",
            "Diluted net income per share $@001@. @002@",
            "Class A diluted EPS $@001@",
            "Income from continuing operations was $@001@ per diluted share.",
            "$@001@ million\n[...]\nper diluted share",
        ]:
            with self.subTest(text=text):
                self.assertIsNone(pick(text))
