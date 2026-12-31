import hashlib
import io
import json
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from audit import inventory
from audit import replay as r


class ReplayTests(unittest.TestCase):
    def test_offline_commands_only(self):
        self.assertEqual(set(r.TASKS), {"quick", "simulations", *inventory.GROUPS})
        self.assertEqual(r.TASKS["main"], (("audit", "--frozen", "--strict"),))
        self.assertEqual(
            [len(r.TASKS[k]) for k in ("basket_budget", "reading", "risk_refresh")], [3, 3, 2]
        )
        for commands in r.TASKS.values():
            self.assertTrue(commands)
            for cmd in commands:
                self.assertFalse(any("fetch" in x or "restart" in x for x in cmd))
                self.assertNotIn(
                    cmd[0], ("audit.spreads", "audit.catalogue", "audit.paper_frequency")
                )

    def test_list_does_not_read_inputs(self):
        out = io.StringIO()
        with patch.object(inventory, "inventory") as check, patch.object(r, "execute") as run:
            with redirect_stdout(out):
                self.assertEqual(r.main(["--list", "--json"]), 0)
            run.assert_not_called()
            check.assert_not_called()
        self.assertEqual(set(json.loads(out.getvalue())), set(r.TASKS))

    def test_commands_not_supplied_by_caller(self):
        with patch.object(r, "execute") as run, redirect_stderr(io.StringIO()):
            for bad in (
                ["--only", "audit"],
                ["--only", "main", "--public"],
                ["--timeout", "0"],
                ["--fetch"],
            ):
                with self.assertRaises(SystemExit):
                    r.main(bad)
            run.assert_not_called()

    def test_default_and_dupes(self):
        for args in ([], ["--only", "quick", "--only", "quick"]):
            with patch.object(r, "execute", side_effect=lambda *a: {"status": "passed"}) as run:
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(r.main(args + ["--json"]), 0)
                data = json.loads(out.getvalue())
                self.assertEqual(list(data["groups"]), ["quick"])
                self.assertTrue(data["ok"])
                self.assertEqual(run.call_count, len(r.TASKS["quick"]))

    def test_block_incomplete_inputs_continue_other_work(self):
        record = {
            "url": "https://example.org/a",
            "sha256": hashlib.sha256(b"a").hexdigest(),
            "bytes": 1,
        }
        for issue in ("missing", "invalid", "unreadable"):
            with (
                patch.object(inventory, "group", return_value=[record]),
                patch.object(inventory, "state", return_value=issue),
                patch.object(r, "execute", side_effect=lambda *a: {"status": "passed"}) as run,
            ):
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(
                        r.main(
                            ["--only", "reading", "--only", "main", "--only", "quick", "--json"]
                        ),
                        1,
                    )
                data = json.loads(out.getvalue())
                self.assertFalse(data["ok"])
                self.assertEqual(data["groups"]["reading"]["status"], "blocked")
                self.assertEqual(data["groups"]["main"]["completed"], 0)
                self.assertEqual(data["groups"]["quick"]["status"], "passed")
                self.assertEqual(data["unique_inputs"]["unique_files"], 1)
                self.assertEqual(run.call_count, len(r.TASKS["quick"]))

    def test_abort_group_after_first_error(self):
        for error, expected in (
            ({"status": "failed", "exit": 3}, "failed"),
            ({"status": "timeout"}, "timeout"),
            (OSError("cannot start"), "failed"),
        ):
            with patch.object(r, "execute", side_effect=[{"status": "passed"}, error]) as run:
                result = r.replay(["quick"], 1, quiet=True)
            self.assertFalse(result["ok"])
            self.assertEqual(run.call_count, 2)
            self.assertEqual(result["groups"]["quick"]["status"], expected)
            self.assertEqual(result["groups"]["quick"]["completed"], 1)
            self.assertEqual(result["groups"]["quick"]["stopped_at"], list(r.TASKS["quick"][1]))

    def test_command_exit(self):
        with patch.object(subprocess, "Popen") as start:
            p = start.return_value.__enter__.return_value
            p.communicate.return_value = (b"a" * 4000 + b"bad\n", None)
            p.returncode = 2
            res = r.execute(r.TASKS["main"][0], 60)
            self.assertEqual(res["status"], "failed")
            self.assertLessEqual(len(res["detail"]), 1200)
            self.assertTrue(res["detail"].endswith("bad"))
            self.assertEqual(start.call_args.kwargs["cwd"], inventory.ROOT)
            self.assertTrue(start.call_args.kwargs["start_new_session"])
            self.assertNotIn("SEC_USER_AGENT", start.call_args.kwargs["env"])
            p.returncode = 0
            self.assertEqual(r.execute(r.TASKS["main"][0], 60), {"status": "passed"})

    @unittest.skipUnless(r.os.name == "posix", "POSIX process groups")
    def test_timeout_worker_cleanup(self):
        with patch.object(subprocess, "Popen") as start, patch.object(r.os, "killpg") as kill:
            p = start.return_value.__enter__.return_value
            p.pid = 12345
            p.communicate.side_effect = [subprocess.TimeoutExpired("test", 10), (b"", None)]
            self.assertEqual(r.execute(r.TASKS["simulations"][0], 10), {"status": "timeout"})
            kill.assert_called_once_with(p.pid, r.signal.SIGKILL)
            self.assertEqual(p.communicate.call_count, 2)
