"""What can be seen in dated positions? Descriptive distances, never inferred orders."""

import itertools
from decimal import Decimal as D
from fractions import Fraction

from .sources import require


def weights(values):
    require(values and all(v > 0 for v in values.values()), "need positive positions")
    total = sum(Fraction(v) for v in values.values())
    return {i: Fraction(x) / total for i, x in values.items()}


def pct(x):
    return str(round(D(100) * x.numerator / x.denominator, 4))


def distance(old, new):
    """Input is two normalized maps of exact weights, using the same identifier convention."""
    for side in old, new:
        require(
            side and min(side.values()) > 0 and sum(side.values()) == 1,
            "positive weights summing to one",
        )
    return (
        sum((abs(old.get(k, 0) - new.get(k, 0)) for k in old.keys() | new.keys()), Fraction(0)) / 2
    )


def change(old, new):
    gone = old.keys() - new.keys()
    added = new.keys() - old.keys()
    held = old.keys() & new.keys()
    out = sum((old[k] for k in gone), Fraction(0))
    into = sum((new[k] for k in added), Fraction(0))
    overlap = sum((min(old[k], new[k]) for k in held), Fraction(0))
    bigger = sum((new[k] - old[k] for k in held if new[k] > old[k]), Fraction(0))
    smaller = sum((old[k] - new[k] for k in held if old[k] > new[k]), Fraction(0))
    tv = distance(old, new)
    require(tv == 1 - overlap == into + bigger == out + smaller and 0 <= tv <= 1, "mass identities")
    return {
        "appear": len(added),
        "disappear": len(gone),
        "common": len(held),
        "weight_appearing_pct": pct(into),
        "weight_disappearing_pct": pct(out),
        "increase_common_pp": pct(bigger),
        "decrease_common_pp": pct(smaller),
        "total_variation_pct": pct(tv),
    }


def hidden(books):
    require(len(books) >= 2, "at least two reports")
    ids = [set(b) for b in books]
    first, last = ids[0], ids[-1]
    observed = set.union(*ids)
    endpoints = first | last
    always = set.intersection(*ids)
    appearing = sum(len(b - a) for a, b in itertools.pairwise(ids))
    disappearing = sum(len(a - b) for a, b in itertools.pairwise(ids))
    difference = appearing - len(last - first)
    require(
        difference == disappearing - len(first - last) and difference >= 0, "net change mismatch"
    )
    return {
        "distinct": len(observed),
        "distinct_endpoints": len(endpoints),
        "interim_only": len(observed - endpoints),
        "observed_every_time": len(always),
        "both_endpoints_with_gap": len((first & last) - always),
        "total_appearances": appearing,
        "total_disappearances": disappearing,
        "additional_appearances_vs_endpoints": difference,
    }


def length(books):
    return sum((distance(a, b) for a, b in itertools.pairwise(books)), Fraction(0))


def year(books):
    require(len(books) == 5, "exactly five consecutive reports for an annual contrast")
    annual = books[::4]
    semi = books[::2]
    a, h, q = length(annual), length(semi), length(books)
    require(a <= h <= q, "nested paths")
    return {
        "endpoints": change(*annual),
        "semiannual": hidden(semi),
        "quarterly": hidden(books),
        "annual_distance_pct": pct(a),
        "semiannual_path_pct": pct(h),
        "quarterly_path_pct": pct(q),
        "quarterly_minus_annual_pp": pct(q - a),
    }


def possible_link(old, new):
    """Compare disappeared and appearing identifiers using name/LEI only as flags."""
    # Do not publish identifiers or make substitutions based on this check.
    counts = {}
    gone = old.keys() - new.keys()
    added = new.keys() - old.keys()
    for field in ("name", "lei"):
        hits = [
            (i, j)
            for i, j in itertools.product(gone, added)
            if old[i][field] and old[i][field] == new[j][field]
        ]
        counts[field + "_pairs"] = len(hits)
    return counts
