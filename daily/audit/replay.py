"""Replay the published Python checks offline. No original documents are distributed.

Without arguments, run the tests and data-free checks. --public also replays
the groups from audit.inventory with pinned files. --simulations adds the two
slow synthetic experiments. Neither option runs a trading system, fetches files
or reads separately licensed reports.
"""

import argparse
import json
import os
import signal
import subprocess
import sys
import time

from audit import inventory

# Each entry is an argv tuple following "python -m". Never accept a raw command.
TASKS = {
    "quick": (
        ("unittest", "discover"),
        ("audit", "--costs"),
        ("audit.design",),
        ("audit.protocols",),
        ("audit.attribution",),
        ("audit.interest",),
        ("audit.fixed_fee",),
        ("audit.cash_fixture",),
        ("audit.asof_fixture",),
        ("audit.references",),
    ),
    **{key: ((f"audit.{key}",),) for key in inventory.GROUPS},
    "main": (("audit", "--frozen", "--strict"),),
    "reading": (("audit.reading_score",), ("audit.reading_clock",), ("audit.reading_crosscheck",)),
    "reading_routes": (("audit.reading_routes",), ("audit.route_support",)),
    "basket_budget": (
        ("audit.basket_budget",),
        ("audit.basket_rounding",),
        ("audit.fractional_budget",),
    ),
    "risk_refresh": (("audit.risk_refresh",), ("audit.risk_delay",)),
    "simulations": (("audit.inference", "--workers", "2"), ("audit.challenge", "--workers", "2")),
}


def execute(command, limit):
    """Run each program in a fresh interpreter. Stop its own workers on timeout."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "SEC_USER_AGENT")}
    env.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    with subprocess.Popen(
        [sys.executable, "-m", *command],
        cwd=inventory.ROOT,
        env=env,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    ) as process:
        try:
            output, _ = process.communicate(timeout=limit)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
            if os.name == "posix":
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                process.kill()
            process.communicate()
            if isinstance(exc, KeyboardInterrupt):
                raise
            return {"status": "timeout"}
        if process.returncode:
            return {
                "status": "failed",
                "exit": process.returncode,
                "detail": output[-1200:].decode(errors="replace").strip(),
            }
    return {"status": "passed"}


def replay(names, limit, quiet=False):
    selected = {k: inventory.group(k) for k in names if k in inventory.GROUPS}
    files = inventory.inventory(selected)
    results = {}
    for key in names:
        start = time.monotonic()
        inputs = files["groups"].get(key)
        if inputs and inputs["verified"] != inputs["unique_files"]:
            result = {"status": "blocked", "completed": 0}
        else:
            result = {}
            for i, command in enumerate(TASKS[key]):
                try:
                    result = execute(command, limit)
                except OSError as exc:
                    result = {"status": "failed", "detail": str(exc)}
                if result["status"] != "passed":
                    result.update(completed=i, stopped_at=list(command))
                    break
            else:
                result["completed"] = len(TASKS[key])
        result.update(planned=len(TASKS[key]), seconds=round(time.monotonic() - start, 3))
        results[key] = result
        if not quiet:
            detail = ""
            if inputs and result["status"] == "blocked":
                detail = f"missing {inputs['missing']}, invalid {inputs['invalid']}"
            elif "stopped_at" in result:
                detail = "python -m " + " ".join(result["stopped_at"])
            print(
                f"{key:24s} {result['status']:8s} {result['completed']}/{result['planned']}"
                f" {result['seconds']:7.2f}s  {detail}".rstrip(),
                flush=True,
            )
            if "detail" in result:
                print(result["detail"], file=sys.stderr)
    return {
        "ok": all(item["status"] == "passed" for item in results.values()),
        "groups": results,
        "inputs": files["groups"],
        "unique_inputs": files["union"],
    }


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true", help="show commands only, no input checks")
    mode.add_argument("--only", action="append", choices=TASKS, help="repeat to select groups")
    mode.add_argument("--public", action="store_true", help="quick plus all inventory groups")
    cli.add_argument("--simulations", action="store_true", help="also run synthetic experiments")
    cli.add_argument("--timeout", type=int, default=1800, help="seconds per command (default 1800)")
    cli.add_argument("--json", action="store_true", help="emit one machine-readable object")
    args = cli.parse_args(argv)
    if args.timeout <= 0:
        cli.error("--timeout must be positive")
    if args.list:
        if args.json:
            print(json.dumps(TASKS, indent=2))
        else:
            for key, commands in TASKS.items():
                print(key, "  ".join(" ".join(c) for c in commands))
        return 0
    names = args.only or ["quick"]
    if args.public:
        names.extend(inventory.GROUPS)
    if args.simulations:
        names.append("simulations")
    result = replay(tuple(dict.fromkeys(names)), args.timeout, quiet=args.json)
    if args.json:
        print(json.dumps(result, indent=2))
    return int(not result["ok"])


if __name__ == "__main__":
    sys.exit(main())
