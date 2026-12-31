"""Apply the sealed control test to the unresolved SPY distribution quarter."""

import json
from datetime import date
from decimal import Decimal as D

from . import nav_check
from . import reinvestment as r
from .sources import ROOT, digest, require

RESULTS = ROOT / "evidence" / "reinvestment_target.json"


def evaluate(sessions, nav, changes, tests, annual):
    observed = {d: n for d, n in changes.items() if n}
    flags = {
        str(d): {str(i): changes.get(sessions[sessions.index(d) + i]) for i in r.OFFSETS}
        for d in (nav_check.FLAG, nav_check.RECORD, nav_check.ASSUMED)
    }
    missing = [str(d) for d, n in changes.items() if n is None]
    lag = tests["unique_full_offset"]
    control_pass = tests["can_check_target_date"]
    match = (
        control_pass
        and not missing
        and len(observed) == 1
        and lag in r.OFFSETS
        and flags[str(nav_check.ASSUMED)][str(lag)] is not None
        and flags[str(nav_check.ASSUMED)][str(lag)] > 0
    )
    units = sum(observed.values())
    change_value = sum((n * nav[d] for d, n in observed.items()), D(0))
    candidate_value = units * nav[nav_check.ASSUMED]
    # The FY report is not a quarter. Passing this comparison is necessary only
    # under the tentative allocation; there is no evidence about the other lots.
    partial = 0 < units <= annual["units"] and 0 < candidate_value <= annual["usd"]
    return {
        "sessions": len(changes),
        "unknown_changes": missing,
        "nonzero_residues": {str(t): n for t, n in observed.items()},
        "residues_at_offsets": flags,
        "residual_units_in_sample": units,
        "nav_on_change_usd": format(change_value, "f"),
        "if_all_at_scheduled_nav_usd": format(candidate_value, "f"),
        "within_annual_totals": partial,
        "units_unexplained_if_related": annual["units"] - units,
        "fixed_lag_controls_pass": control_pass,
        "rule_date_supported_as_proxy": bool(match and partial),
        "reported_payment_date": str(nav_check.FLAG),
        "verified_trust_payment_date": None,
        "cash_available_at": None,
    }


def audit():
    paths, hashes = r.inputs()
    evidence = json.loads(r.CONTROL.read_bytes())
    require(r.controls(paths, hashes) == evidence, "control test changed")
    spec = json.loads(r.PLAN.read_bytes())
    require(
        spec["target"] == ["2006-06-01", "2006-09-30"]
        and spec["ex"] == str(nav_check.FLAG)
        and spec["rule_candidate"] == str(nav_check.ASSUMED),
        "target changed",
    )
    start, stop = date(2006, 6, 1), date(2006, 10, 1)
    target_dates = r.read_dates(paths, start, stop)
    require(target_dates == [(nav_check.FLAG, nav_check.RECORD, nav_check.FLAG)], "scope changed")
    sessions, nav, units = r.load_daily(paths, date(2006, 5, 20), stop)
    changes = r.residues(sessions, units, start, stop)
    require(len(changes) == sum(d >= start for d in sessions), "initial change missing")
    return {
        "controls_sha256": digest(r.CONTROL),
        "spec_sha256": digest(r.PLAN),
        "scope": "Partial FY2006 only. A trust issue date cannot certify a payment or account credit.",
        "target": evaluate(sessions, nav, changes, evidence["tests"], evidence["annual"]["2006"]),
    }


if __name__ == "__main__":
    require(audit() == json.loads(RESULTS.read_bytes()), "target changed")
    print(
        "Verified trust controls and the disputed 2006 quarter. Cash availability remains unknown."
    )
