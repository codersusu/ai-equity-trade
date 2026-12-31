"""Test a locally normalized sample without uploading data or computing performance."""

import argparse
import csv
import json
import sys
from datetime import date
from pathlib import Path

from . import inventory, probe_events, probe_prices
from .cadence import read_calendar
from .calendars import read_sessions
from .markets import daily_bars
from .sources import CACHE, REFERENCE, ROOT, digest, require

PLAN = ROOT / "spec" / "source_probe.json"
RESULT = ROOT / "evidence" / "source_probe.json"
SECTORS = ROOT / "evidence" / "sector_transition.json"
ROLES = json.loads(PLAN.read_bytes())["price_input"]
NAMES = ROLES["names"]
DISCLAIMER = "Sample checks only. Verify historical identity, clocks, rights, license and execution separately."


def inputs(fetch=False, cache=CACHE):
    primary = json.loads(REFERENCE.read_bytes())["sources"]
    hashes = {k: primary[k]["sha256"] for k in ROLES["source_keys"]}
    if fetch:
        inventory.fetch_shared("source_probe", cache)
    paths = {k: cache / "objects" / h for k, h in hashes.items()}
    for k, f in paths.items():
        require(inventory.state(f, primary[k]) == "verified", f"verify primary input {k}")
    return paths, hashes


def grid(paths):
    days, _ = read_calendar(paths["cal_XNYS"])
    clock = read_sessions(paths["cal_XNYS"], days[0], date(2022, 1, 1))
    require(days == list(clock) and str(days[-1]) == ROLES["last_session"], "calendar differs")
    symbols = {}
    with paths["qqq_map"].open("r", encoding="utf-8-sig", newline="") as f:
        entries = [(date.fromisoformat(d), code.upper()) for d, code, *_ in csv.reader(f)]
    for asset in NAMES:
        first = date.fromisoformat(ROLES["first_session"][asset])
        symbols[asset] = {}
        for d in days:
            if d < first:
                continue
            label = asset
            if asset == "QQQ":
                label = next(code for last, code in entries if last >= d)
            symbols[asset][d] = label
    return clock, symbols


def baseline(paths, symbols, clock):
    """Treat the pinned examples as if regular, raw USD. No timestamp or auction inferred."""
    sample = {}
    for asset in NAMES:
        mapping = symbols[asset]
        observed = daily_bars(paths["bars_" + asset.lower()], min(mapping), max(mapping))
        rows = {}
        for d, values in observed.items():
            row = dict.fromkeys(probe_prices.HEADER, "")
            row.update(
                asset=asset, date=str(d), symbol=mapping[d], basis="REGULAR_RAW", currency="USD"
            )
            row.update(zip(probe_prices.HEADER[5:10], map(str, values), strict=True))
            rows[d] = row
        sample[asset] = probe_prices.screen(rows, clock, mapping)
    return sample


def facts(paths):
    return probe_events.controls(
        json.loads(REFERENCE.read_bytes())["checks"],
        json.loads(SECTORS.read_bytes()),
        paths["spy_distributions"],
    )


def audit(paths, hashes):
    clock, symbols = grid(paths)
    return {
        "spec_sha256": digest(PLAN),
        "primary_sha256": hashes,
        "public_audit_digests": {"round1": digest(REFERENCE), "sector_transition": digest(SECTORS)},
        "negative_control": "Calendar and bar shape assuming regular raw USD for the LEAN example only. Ticker labels from its map. Not a verification of venue, receipt or trading hours.",
        "sample_prices": baseline(paths, symbols, clock),
        "synthetic_event_checks": probe_events.exercises(facts(paths)),
        "limit": DISCLAIMER,
    }


def local(path, scope, paths):
    require(
        path.is_file() and path.stat().st_size <= 16 * 1024 * 1024,
        "supply a local sample up to 16 MiB",
    )
    if scope == "bars":
        clock, symbols = grid(paths)
        with path.open(encoding="utf-8-sig", newline="") as f:
            data = probe_prices.parse(f, symbols)
        result = {a: probe_prices.screen(data[a], clock, symbols[a]) for a in NAMES}
        ok = all(z["full_sample_fields"] for z in result.values())
    else:
        expected = facts(paths)
        data = probe_events.parse(path.read_text(encoding="utf-8-sig"))
        result = probe_events.compare(expected, data)
        ok = result["all_sample_fields_match"]
    return {
        "check": scope,
        "summary": result,
        "all_structural_fields_match": ok,
        "approval": False,
        "limit": DISCLAIMER,
    }


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    opt = cli.add_mutually_exclusive_group()
    opt.add_argument("--template", choices=("bars", "events"), help="only print an empty schema")
    opt.add_argument("--bars", type=Path, help="local normalized CSV, US sample only")
    opt.add_argument("--events", type=Path, help="local normalized JSON, named controls only")
    opt.add_argument("--fetch", action="store_true", help="retrieve missing pinned controls only")
    cli.add_argument(
        "--require", action="store_true", help="exit 1 for incomplete or conflicting local samples"
    )
    args = cli.parse_args(argv)
    if args.require and not (args.bars or args.events):
        cli.error("--require needs --bars or --events")
    saved = json.loads(RESULT.read_bytes())
    if args.template:
        if args.template == "bars":
            csv.writer(sys.stdout).writerow(probe_prices.HEADER)
        else:
            rows = saved["synthetic_event_checks"]["all_supplied"]["cases"]
            print(json.dumps({k: dict.fromkeys(v["fields"]) for k, v in rows.items()}, indent=2))
        return
    paths, hashes = inputs(args.fetch)
    if not (args.bars or args.events):
        require(saved == audit(paths, hashes), "source probe differs")
        print(
            "Verified calendar negative control and artificial event cases. No provider approved."
        )
        return
    require(
        saved["primary_sha256"] == hashes
        and saved["spec_sha256"] == digest(PLAN)
        and saved["public_audit_digests"]
        == {"round1": digest(REFERENCE), "sector_transition": digest(SECTORS)},
        "recheck control versions",
    )
    try:
        result = local(args.bars or args.events, "bars" if args.bars else "events", paths)
    except (ValueError, OSError, csv.Error, RecursionError) as e:
        # Only known schema errors carry field positions, never echo record contents.
        if type(e) is ValueError and not isinstance(e, json.JSONDecodeError):
            cli.error(str(e))
        cli.error("local file unavailable or invalid format")
    print(json.dumps(result, indent=2))
    if args.require and not result["all_structural_fields_match"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
