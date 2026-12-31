"""Reading the released PDF requires only a core dependency, not its authoring tools."""

import json
from itertools import combinations
from unittest import TestCase

from pypdf import PdfReader

from audit.sources import ROOT

REVISION = "2fcb6417692f106f58215602858baeaace3a1883"
PREFIX = f"https://github.com/codersusu/ai-equity-trade/blob/{REVISION}/daily/"


class BriefTests(TestCase):
    def test_printed_pages_directory_and_footnotes(self):
        cited = {
            json.loads(line)["url"]
            for line in (ROOT / "evidence/references.jsonl").read_bytes().splitlines()
        }
        published = json.loads((ROOT / "evidence/round1.json").read_bytes())["sources"]
        cited.update(item["url"] for item in published.values())
        doc = PdfReader(ROOT / "BRIEF.pdf", strict=True)
        self.assertEqual(len(doc.pages), 50)
        self.assertEqual(len(doc.outline), 50)
        pages = {p.indirect_reference.idnum: i for i, p in enumerate(doc.pages, 1)}
        internal, repository, sources = 0, 0, 0
        for num, (p, item) in enumerate(zip(doc.pages, doc.outline, strict=True), 1):
            self.assertEqual(doc.get_destination_page_number(item), num - 1)
            text = p.extract_text()
            self.assertIn(item.title, text)
            self.assertIn(f"{num:02d}   /   50", text)
            self.assertIn(REVISION[:8], text)
            self.assertNotIn("\ufffd", text)
            go, boxes = [], []
            for ref in p["/Annots"]:
                link = ref.get_object()
                self.assertEqual(link["/Subtype"], "/Link")
                x, y, r, t = map(float, link["/Rect"])
                self.assertTrue(0 <= x < r <= float(p.mediabox.width))
                self.assertTrue(0 <= y < t <= float(p.mediabox.height))
                boxes.append((x, y, r, t))
                if "/Dest" in link:
                    target, zoom = link["/Dest"]
                    self.assertEqual(zoom, "/Fit")
                    go.append(pages[target.idnum])
                    internal += 1
                else:
                    self.assertEqual(link["/A"]["/S"], "/URI")
                    url = str(link["/A"]["/URI"])
                    if url.startswith(PREFIX):
                        path = (ROOT / url.removeprefix(PREFIX).split("#")[0]).resolve()
                        self.assertTrue(path.is_relative_to(ROOT) and path.is_file())
                        repository += 1
                    else:
                        self.assertTrue(
                            url in cited or url.replace("(", "%28").replace(")", "%29") in cited
                        )
                        sources += 1
            if num == 2:
                self.assertEqual(go, [9, 13, 23, 50, 1, *range(3, 51)])
            else:
                self.assertEqual(go, [2])
            for (x, y, r, t), (a, b, c, d) in combinations(boxes, 2):
                self.assertTrue(
                    min(c, r) <= max(a, x) or min(d, t) <= max(b, y), f"overlapping links on {num}"
                )
        self.assertEqual((internal, repository, sources), (102, 133, 122))
