"""Verify interrupted public price downloads without making any requests."""
from contextlib import redirect_stdout
import io
import unittest
from unittest.mock import patch

from inputs import read_url


class Stream(io.BytesIO):
    def __init__(self, value, status=200, etag='"1234"', target=None):
        super().__init__(value)
        self.status = status
        self.headers = {"ETag": etag, "Content-Range": target}


class TransferTests(unittest.TestCase):
    def request(self, *mocked):
        with patch("inputs.urlopen", side_effect=mocked) as src, patch("inputs.time.sleep"), redirect_stdout(io.StringIO()):
            received = read_url("https://example.org/a", 6)
        requests = [item.args[0] for item in src.call_args_list]
        return received.read(), [r.get_header("Range") for r in requests], requests

    def test_exact_etag_range(self):
        val, spans, r = self.request(Stream(b"abc"), Stream(b"def", 206, target="bytes 3-5/6"))
        self.assertEqual(val, b"abcdef")
        self.assertEqual(spans, [None, "bytes=3-5"])
        self.assertEqual(r[1].get_header("If-range"), '"1234"')

    def test_weak_etag_restarts(self):
        val, spans, _ = self.request(Stream(b"old", etag='W/"a"'), Stream(b"fresh!"))
        self.assertEqual(val, b"fresh!")
        self.assertEqual(spans, [None, None])

    def test_full_response_is_not_appended(self):
        val, spans, _ = self.request(Stream(b"old"), Stream(b"fresh!", etag='"abcd"'))
        self.assertEqual(val, b"fresh!")
        self.assertEqual(spans, [None, "bytes=3-5"])

    def test_reject_mixed_prefix(self):
        for tag, header in [('"abcd"', "bytes 3-5/6"), ('"1234"', "bytes 2-4/6")]:
            val, spans, _ = self.request(Stream(b"old"), Stream(b"xyz", 206, tag, header), Stream(b"fresh!"))
            self.assertEqual(val, b"fresh!")
            self.assertEqual(spans, [None, "bytes=3-5", None])

    def test_refuse_new_length(self):
        with self.assertRaises(OSError):
            self.request(*[Stream(b"too long") for _ in range(5)])


if __name__ == "__main__":
    unittest.main()
