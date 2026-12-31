"""Fixed-order purchase and sale duties. No price path or security classification."""

import json
from collections import defaultdict
from decimal import ROUND_CEILING, ROUND_HALF_UP
from decimal import Decimal as D

from .costs import BALANCES
from .international import fx_scenario
from .sources import ROOT, digest, require

PLAN = ROOT / "spec" / "tax_cases.json"
CENT = D("0.01")


def duty(base, rate, rounding):
    require(base >= 0 and D(0) <= rate <= 1, "invalid base or rate")
    proportional = base * rate
    if rounding == "penny_half_up":
        return proportional.quantize(CENT, rounding=ROUND_HALF_UP)
    if rounding == "dollar_up":
        return proportional.quantize(D(1), rounding=ROUND_CEILING)
    if rounding == "pro_rata":
        return proportional
    raise ValueError(f"unknown convention {rounding}")


def french_bases(records):
    """Replicate the two published examples only. Settlement bucket is provided."""
    groups = defaultdict(list)
    for broker, client, asset, settlement, quantity, buy_price, excluded in records:
        require(
            type(excluded) is bool and type(quantity) is int and quantity != 0, "flags or units"
        )
        require(all((broker, client, asset, settlement)), "incomplete key")
        if excluded:
            continue
        if quantity > 0:
            require(buy_price is not None and D(buy_price) > 0, "buy price required")
            amount = D(buy_price) * quantity
        else:
            amount = D(0)
        groups[broker, client, asset, settlement].append((quantity, amount))

    result = {}
    for key, group in groups.items():
        net = sum(q for q, _ in group)
        if net <= 0:
            continue
        buys = sum(q for q, _ in group if q > 0)
        unit = (sum(x for _, x in group) / buys).quantize(CENT, rounding=ROUND_CEILING)
        result[key] = (net, unit, unit * net)
    return result


def examples(plan):
    def net_units(rows):
        return sum(q for q, _, _ in french_bases(rows).values())

    split = plan["fr_p133"]
    aligned = [row[:3] + ["same"] + row[4:] for row in split]
    bases = french_bases(plan["fr_p139"])
    value = sum(v for _, _, v in bases.values())
    raw = value * D(plan["levies"]["FR_from_2025_04_FTT"][1])
    whole = raw.quantize(D(1), rounding=ROUND_HALF_UP)
    require((net_units(split), net_units(aligned)) == (20, 0), "BOFiP 133")
    require((value, raw, whole) == (D("37950.50"), D("151.802"), D(152)), "BOFiP 139")
    return {
        "para133_units_different_settlements": net_units(split),
        "para133_units_same_settlement": net_units(aligned),
        "para139_principals": {
            "/".join(key): [q, str(unit), str(base)] for key, (q, unit, base) in bases.items()
        },
        "para139_base_eur": str(value),
        "para139_before_rounding_eur": str(raw),
        "para139_printed_whole_eur": int(whole),
    }


def scenarios(plan, rates):
    results = {}
    for label, (ccy, rate, convention, count) in plan["levies"].items():
        fx = D(rates[ccy]["usd_per_local_unit"])
        require(fx > 0 and count in (2, 4), "FX or charged sides")
        result = results[label] = {}
        for start in BALANCES:
            base = (D(start) * D("0.08") / fx).quantize(CENT, rounding=ROUND_HALF_UP)
            cost = duty(base, D(rate), convention)
            result[str(start)] = {
                "base_per_note_local": str(base),
                "levy_per_note_local": str(cost),
                "bp_of_start_by_events": {
                    str(n): str(round(cost * fx * count * n * 10000 / start, 4))
                    for n in plan["events"]
                },
            }
    return results


def audit(paths):
    plan = json.loads(PLAN.read_bytes())
    inputs = fx_scenario(paths["h10_20191125"])
    return {
        "plan_sha256": digest(PLAN),
        "fx_reference": inputs["reference_fx_date"],
        "fr_worked_examples": examples(plan),
        "isolated_tax": scenarios(plan, inputs["minimum_fee_only"]),
    }
