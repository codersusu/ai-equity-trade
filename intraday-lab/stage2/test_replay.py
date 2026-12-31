"""An existing primary output may only seed a separate, unchanged full run."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from reproduce_stage import (compare_rebuild, execute, import_primary, primary_paths,
                             require_local_run, sha)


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

    def test_require_even_top_level_outputs_but_not_original_evidence(self):
        (self.ref/"sec_meta.json").write_text("{}")
        (self.source/"test/later.csv").write_bytes(b"not primary")
        with redirect_stdout(io.StringIO()):
            compare_rebuild(self.source, self.ref)
        (self.ref/"another.csv").write_bytes(b"derived")
        with self.assertRaisesRegex(ValueError, "another.csv"):
            compare_rebuild(self.source, self.ref)
        (self.source/"another.csv").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Result changed"):
            compare_rebuild(self.source, self.ref)

    def test_numeric_dispatch_is_local_to_the_worker(self):
        import os
        before = os.environ.copy()
        with patch("reproduce_stage.portable_features", return_value="AVX512F"), \
                patch("reproduce_stage.portable_blas", return_value=True), \
                patch("reproduce_stage.subprocess.run") as run, redirect_stdout(io.StringIO()):
            execute("run_stage.py", "validate")
        worker = run.call_args.kwargs["env"]
        self.assertEqual(worker["NPY_DISABLE_CPU_FEATURES"], "AVX512F")
        self.assertEqual(worker["OPENBLAS_CORETYPE"], "Haswell")
        self.assertEqual(worker["OPENBLAS_NUM_THREADS"], "1")
        self.assertEqual(os.environ.copy(), before)

    def test_check_decision_inputs_before_reusing_public_summary(self):
        folder = self.dest/"runs"
        pin = self.dest/"manifest"
        lines = []
        for w, ledgers in [("validate", ["develop", "validate"]), ("test", ["test"])]:
            (folder/w).mkdir(parents=True)
            for key in ["primary", "single", "peers", "regimes"]+[n+"_ledger" for n in ledgers]:
                f = folder/w/(key+".parquet")
                f.write_text(key+w)
                lines.append(sha(f)+"  "+f.relative_to(folder).as_posix())
        pin.write_text("\n".join(lines))
        with redirect_stdout(io.StringIO()):
            require_local_run(folder, pin)
        (folder/"test/test_ledger.parquet").write_text("different")
        with self.assertRaisesRegex(ValueError, "without --from-primary"):
            require_local_run(folder, pin)
        pin.write_text("\n".join(lines[:-1]))
        with self.assertRaisesRegex(ValueError, "Invalid"):
            require_local_run(folder, pin)
