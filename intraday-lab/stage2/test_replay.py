"""An existing primary output may only seed a separate, unchanged full run."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest

from reproduce_stage import import_primary, primary_paths


class ReplayInput(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        base = Path(work.name)
        self.source, self.ref, self.dest = (base/p for p in ("earlier", "checked", "new"))
        self.dest.mkdir()
        for name in primary_paths(self.ref)+["test/test/main", "test/audit/hash", "validate/frozen"]:
            for f in (self.ref, self.source):
                path = f/name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(name.encode("ascii"))
        (self.ref/"test/later.csv").write_bytes(b"not primary")

    def test_exact_copy_of_earlier_output(self):
        with redirect_stdout(io.StringIO()):
            import_primary(self.source, self.dest, self.ref)
        self.assertFalse((self.dest/"test/later.csv").exists())
        self.assertTrue((self.dest/"validate/frozen").is_file())
        (self.dest/"training.csv").write_bytes(b"new")
        self.assertEqual((self.source/"training.csv").read_bytes(), b"training.csv")

    def test_reject_reference_or_incomplete_tree(self):
        with self.assertRaises(ValueError):
            import_primary(self.ref, self.dest, self.ref)
        (self.source/"test/audit/hash").rename(self.source/"bad")
        with self.assertRaises(ValueError):
            import_primary(self.source, self.dest, self.ref)
        self.assertFalse(any(self.dest.iterdir()))

    def test_reject_extra_or_changed_data_before_copying(self):
        (self.source/"test/later.csv").write_bytes(b"not primary")
        with self.assertRaises(ValueError):
            import_primary(self.source, self.dest, self.ref)
        (self.source/"test/later.csv").rename(self.source.parent/"moved")
        (self.source/"selection.csv").write_bytes(b"different")
        with self.assertRaises(ValueError):
            import_primary(self.source, self.dest, self.ref)
        self.assertFalse(any(self.dest.iterdir()))

    def test_never_overwrite_existing_file(self):
        path = self.dest/"training.csv"
        path.write_bytes(b"unrelated")
        with self.assertRaises(ValueError):
            import_primary(self.source, self.dest, self.ref)
        self.assertEqual(path.read_bytes(), b"unrelated")
