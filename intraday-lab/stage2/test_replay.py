"""An existing primary output may only seed a separate, unchanged full run."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from quick_check import fingerprint
from reproduce_stage import (compare_rebuild, execute, import_primary, primary_paths,
                             require_local_run, sha)


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.manifest = self.home/"evidence.sha256"
        self.names = ["mark_checks.csv.gz", "ticket_checks.csv", "start_checks.csv.gz",
                      "results.sha256", "local_run.sha256"]
        self.names.extend(f"item{i}.csv" for i in range(76))
        for name in self.names:
            (self.home/name).write_bytes(b"evidence")
        self.digest = sha(self.home/self.names[0])

    def check(self, files):
        self.manifest.write_text("".join(f"{self.digest}  {name}\n" for name in files))
        return fingerprint(self.home, self.manifest, inputs=True)

    def test_detect_changed_but_allow_reader_notes(self):
        (self.home/"notes.csv").write_bytes(b"analysis")
        self.assertEqual(self.check(self.names), 81)
        (self.home/"ticket_checks.csv").write_bytes(b"edited")
        with self.assertRaisesRegex(ValueError, "Changed file ticket_checks"):
            self.check(self.names)

    def test_incomplete_or_repeated(self):
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.check(self.names[:-1])
        with self.assertRaisesRegex(ValueError, "Repeated"):
            self.check(self.names[:-1]+[self.names[0]])

    def test_same_size_but_missing_key(self):
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.check(self.names[1:]+["other.csv"])

    def test_reject_outside_names(self):
        with self.assertRaisesRegex(ValueError, "Invalid evidence path"):
            self.check(self.names[:-1]+["../outside.csv"])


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
