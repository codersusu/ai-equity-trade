"""Synthetic CIK/time and release-ranking controls for PLAN §23."""
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import pandas as pd
import release_check as detail

from material_io import decision, possible, relevant
from material import choose


class DisclosureTests(unittest.TestCase):
    def test_gateway_failure_retries_official_index_and_pins_url(self):
        accession = "0000000000-23-000001"
        url = detail.address(3, accession)
        err = HTTPError(url, 503, "Unavailable", {}, None)
        body = f"Accepted 2023-08-03 08:03:00 CIK: 3 {accession} Item 8.01:".encode()
        with (TemporaryDirectory() as folder, patch.object(detail, "FOLDER", Path(folder)),
              patch.object(detail, "urlopen", side_effect=[err, err, io.BytesIO(body)]) as sites,
              patch.object(detail.time, "sleep"), patch("builtins.print")):
            row = detail.fetch(3, accession)
            self.assertEqual(row["detail_et"], "2023-08-03 08:03:00")
            self.assertEqual(row["url"], url[:-1])
            self.assertEqual(row, detail.fetch(3, accession, row["url"]))
            self.assertEqual([x.args[0].full_url for x in sites.call_args_list], [url, url, url[:-1]])
            self.assertEqual(sites.call_count, 3)

    def events(self):
        day = pd.Timestamp("2024-01-08")
        start = pd.Timestamp("2024-01-05")
        t = pd.DataFrame(dict(date=day, previous=start, previous_full=[True]*7+[False],
                  cik=range(1, 9), results=[None]*5+["legacy", None, None],
                  symbol=list("ABCDEFGH"), band=["regular", "low"]*4, position=range(1, 9)))
        rows = [(1, "7.01", "2024-01-05 16:00:00"), (2, "8.01", "2024-01-08 09:15:00"),
                (3, "7.01", "2024-01-05 15:59:59"), (4, "8.01", "2024-01-08 09:15:01"),
                (5, "7.01", "2024-01-08 08:00:03"), (5, "2.02|8.01", "2024-01-08 08:00:17"),
                (6, "8.01", "2024-01-08 07:55:03"), (7, "8.01", "2024-01-08 08:45:00"),
                (8, "8.01", "2024-01-08 08:44:00")]
        doc = pd.DataFrame(rows, columns=["cik", "items", "detail_et"])
        doc["filed"] = pd.to_datetime(doc.detail_et).dt.normalize()
        doc = doc.assign(accession=[str(k) for k in doc.index], index_items=doc["items"],
                          exact_id=1, issuer_present=1)
        return t, doc

    def test_inclusive_clocks_and_both_vetoes(self):
        t, d = self.events()
        d.loc[d.cik.eq(7), "issuer_present"] = 0
        out, q = decision(possible(t, d), t)
        self.assertListEqual(out.status.tolist(), ["qualifies", "qualifies", "outside_clock",
            "outside_clock", "earnings", "earnings", "unverified", "short_prior"])
        self.assertEqual(len(q), 8)
        self.assertListEqual(choose(out, "C.public", "union").symbol.tolist(), ["A", "B"])
        self.assertListEqual(choose(out, "C.public", "thin").symbol.tolist(), ["B"])
        self.assertListEqual(choose(out, "N.break", "union").symbol.tolist(), ["F"])
        self.assertListEqual(choose(out, "X.sec", "original").symbol.tolist(), ["A", "C", "E"])

    def test_item_conflict_is_never_permission(self):
        t, d = self.events()
        d.loc[d.cik.eq(1), "index_items"] = "2.02|7.01"
        out, _ = decision(possible(t, d), t)
        self.assertEqual(out.iloc[0].status, "unverified")
        self.assertTrue(pd.isna(out.iloc[0].accession))

    def test_exact_history_copy_and_conflicting_items(self):
        x = pd.DataFrame(dict(form=["8-K"]*2, cik=3, filingDate="2023-08-03",
                         items="7.01,9.01", acceptanceDateTime="2023-08-03T08:03:00Z",
                         accessionNumber="0000000000-23-000001"))
        self.assertEqual(len(relevant(x)), 1)
        x.at[1, "items"] = "2.02"
        with self.assertRaises(ValueError):
            relevant(x)


if __name__ == "__main__":
    unittest.main()
