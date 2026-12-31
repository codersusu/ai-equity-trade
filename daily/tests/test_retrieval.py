from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from audit import retrieval as r


def document(label=b"example1", body=b"100"):
    return (
        b'<head><link rel="stylesheet" href="/assets/main.css" data-injected="worker-'
        + label
        + b'"><script src="/assets/main.js" data-injected="worker-'
        + label
        + b'" defer type="module"></script></head><body>'
        + body
        + b"</body>"
    )


def stamp(t):
    return sha256(t).hexdigest()


class RetrievalTests(TestCase):
    def test_only_the_two_identifiers_can_change(self):
        raw = document()
        same = document(b"sample00")
        self.assertNotEqual(stamp(raw), stamp(same))
        self.assertEqual(r.masked_digest(raw), r.masked_digest(same))
        for different in [document(body=b"101"), raw + b" ", raw.replace(b"</head>", b"</HEAD>")]:
            self.assertNotEqual(r.masked_digest(raw), r.masked_digest(different))
        for malformed in [
            raw.replace(b"example1", b"1234abcd", 1),
            document(b"longer999"),
            document(b"Upper123"),
            raw.replace(b"main.css", b"code.css"),
            raw.replace(b"module", b"async"),
            raw + raw,
            raw + b"data-injected",
            b"<head></head>",
        ]:
            with self.assertRaises(ValueError):
                r.masked_digest(malformed)

    def test_validate_receipts_before_reading_any_object(self):
        key = "h10_20191125"
        row = {"url": "primary", "bytes": 42, "sha256": "old"}
        a = {key: row, "other": {**row, "url": "other"}}
        b = {**a, key: {**row, "sha256": "new"}}
        r.checked_index(a, b)
        for changed in [
            {key: row},
            {**b, key: {**row, "url": "unknown"}},
            {**b, key: {**row, "bytes": 41}},
            {**b, "other": {**b["other"], "sha256": "new"}},
        ]:
            with self.assertRaises(ValueError):
                r.checked_index(a, changed)
        uses = r.by_use({key: row}, {})
        pair = {"url": "primary", "original": "old", "observed": "later"}
        self.assertEqual(
            r.observations(uses, b, [pair]), {"main/" + key: "new", "australia/2019-11-25": "later"}
        )
        self.assertEqual(r.observations(uses, b, [])["australia/2019-11-25"], "old")
        for bad in [
            [pair, pair],
            [{**pair, "url": "wrong"}],
            [{**pair, "original": "other"}],
            [{**pair, "observed": "old"}],
            [{**pair, "extra": 12}],
        ]:
            with self.assertRaises(ValueError):
                r.observations(uses, b, bad)

    def test_a_valid_new_digest_cannot_cover_up_a_changed_quote(self):
        raw, second, wrong = document(), document(b"sample00"), document(b"sample00", b"101")
        want = {"k": {"url": "weekly", "sha256": stamp(raw), "bytes": len(raw)}}
        masked = {stamp(raw): r.masked_digest(raw)}
        with TemporaryDirectory() as directory:
            cache = Path(directory)
            objects = cache / "objects"
            objects.mkdir()
            for data in (raw, second, wrong):
                (objects / stamp(data)).write_bytes(data)

            def run(d):
                return r.verify(cache, want, masked, {"k": d})

            self.assertEqual(r.totals(run(stamp(raw)))["identical_uses"], 1)
            self.assertEqual(r.totals(run(stamp(second)))["id_only_uses"], 1)
            with self.assertRaisesRegex(ValueError, "outside"):
                run(stamp(wrong))
            with self.assertRaisesRegex(ValueError, "invalid digest"):
                run("../unsafe")
            self.assertEqual((objects / stamp(raw)).read_bytes(), raw)
            (objects / stamp(second)).write_bytes(raw)
            with self.assertRaisesRegex(ValueError, "changed cached file"):
                run(stamp(second))
            with self.assertRaisesRegex(ValueError, "incomplete"):
                r.verify(cache, want, masked, {})
            with self.assertRaisesRegex(ValueError, "coverage"):
                r.verify(cache, want, {}, {"k": stamp(raw)})
