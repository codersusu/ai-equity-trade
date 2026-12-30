"""Cross-check ONE confirmed Chapter 11 plan against all 15 issuer Form 4s for a day.

A filing can net multiple lots. A feasible common ratio is a necessary consistency
test under the stated rounding assumption, never a DTC rate or a broker allocation.
"""

import re
from decimal import Decimal
from xml.etree import ElementTree

from .sources import HERTZ_FORMS, require

SCALE = 10**8
EFFECTIVE = "2021-06-30"


def rounded(shares, ticks):
    """Fraction strictly greater than 1/2 rounds up, ties round down."""
    require(type(shares) is int and shares > 0 and type(ticks) is int and ticks >= 0, "bad lot")
    return (2 * shares * ticks + SCALE - 1) // (2 * SCALE)


def compatible(pairs):
    """Intersect half-open ranges (k - .5, k + .5] / n on the 8-decimal grid."""
    low, high = 0, None
    for n, k in pairs:
        require(type(n) is int and n > 0 and type(k) is int and k >= 0, "bad quantity")
        low = max(low, (2 * k - 1) * SCALE // (2 * n) + 1)
        end = (2 * k + 1) * SCALE // (2 * n)
        high = end if high is None else min(end, high)
    require(high is not None, "no positive share count")
    return None if low > high else (low, high)


def range_report(pairs):
    bounds = compatible(pairs)
    require(bounds, "no common rate, revisit elections, beneficial ownership and rounding")
    a, b = bounds
    require(all(rounded(n, a) == k == rounded(n, b) for n, k in pairs), "rounding error")
    return {
        "min_ticks": a,
        "max_ticks": b,
        "possible_rates": b - a + 1,
        "different_endpoints_for_n_1_through_100": [
            n for n in range(1, 101) if rounded(n, a) != rounded(n, b)
        ],
        "conditional_whole_units": {str(n): [rounded(n, a), rounded(n, b)] for n in (1, 10, 100)},
    }


def vested(quantity, notes):
    """Use only the notes linked to the cancelled holding, not earlier grants or sales."""
    require(quantity > 0, "nonpositive cancellation")
    if "consists entirely of unvested restricted stock units" in notes:
        return 0
    m = re.search(
        r"includes ([\d,]+) vested shares of old common stock and ([\d,]+) shares consisting of unvested",
        notes,
    )
    if m:
        v, u = (int(t.replace(",", "")) for t in m.groups())
        require(0 < v < quantity and v + u == quantity, "vested share reconciliation")
        return v
    require("unvested" not in notes, "unresolved vesting basis")
    return quantity


def form(path):
    doc = ElementTree.parse(path)
    require(
        doc.findtext("issuer/issuerCik") == "0001657853" and doc.findtext("documentType") == "4",
        "wrong issuer or form",
    )
    notes = {n.get("id"): " ".join(n.text.lower().split()) for n in doc.findall(".//footnote")}

    def linked(node):
        return " ".join(notes[f.get("id")] for f in node.findall(".//footnoteId"))

    rows = doc.findall(".//nonDerivativeTransaction") + doc.findall(".//derivativeTransaction")
    old = eligible = issued = paid = warrants = rights_in = rights_out = 0
    missing_underlying = False
    for t in rows:
        if t.findtext("transactionDate/value") != EFFECTIVE:
            continue
        name = t.findtext("securityTitle/value")
        code = t.findtext("transactionCoding/transactionCode")
        shares = int(t.findtext("transactionAmounts/transactionShares/value"))
        price = Decimal(t.findtext("transactionAmounts/transactionPricePerShare/value"))
        direction = t.findtext("transactionAmounts/transactionAcquiredDisposedCode/value")
        require(shares > 0 and direction in ("A", "D"), "unexpected transaction")
        if (name, code, direction) == ("Common Stock", "D", "D"):
            require(not old and price == 0 and "cancelled" in linked(t), "cancellation")
            old = shares
            eligible = vested(old, linked(t))
        elif name == "New Common Stock":
            require(code == "A" and direction == "A" and price in (0, 10), "share consideration")
            if price:
                paid += shares
            else:
                require("$1.53 per share" in linked(t), "unconfirmed cash right")
                issued += shares
        elif name == "Subscription Rights (right to buy)":
            require(Decimal(t.findtext("conversionOrExercisePrice/value")) == 10, "rights price")
            if (code, direction) == ("A", "A"):
                rights_in += shares
            else:
                require((code, direction) == ("M", "D"), "rights disposition")
                rights_out += shares
        elif name == "Warrant (right to buy)":
            require((code, direction) == ("A", "A") and not warrants, "warrant lot")
            warrants = shares
            count = Decimal(t.findtext("underlyingSecurity/underlyingSecurityShares/value"))
            require(
                t.findtext("underlyingSecurity/underlyingSecurityTitle/value") == "New Common Stock"
                and count in (0, shares)
                and Decimal(t.findtext("conversionOrExercisePrice/value")) == Decimal("13.80"),
                "unexplained warrant terms",
            )
            missing_underlying = count == 0
            expiry = t.find("expirationDate")
            require(
                expiry.findtext("value") == "2050-06-30"
                and "should be read as june 30, 2051" in linked(expiry),
                "check expiration field and attached note",
            )
        else:
            require(
                (name, code, direction)
                in {
                    ("Common Stock", "M", "A"),  # already in the cancelled balance
                    ("Phantom Stock", "M", "D"),
                    ("Employee Stock Option (Right to Buy)", "D", "D"),
                },
                "unclassified security",
            )
    require(
        old
        and bool(eligible) == bool(issued) == bool(warrants)
        and paid == rights_in == rights_out,
        "unreconciled cancellation or election",
    )
    return old, eligible, issued, warrants, paid, missing_underlying


def audit(paths):
    daily = paths["hertz_daily_index"].read_text("latin-1").splitlines()
    actual = [r.split("|")[-1] for r in daily if r.startswith("1657853|") and "|4|20210702|" in r]
    expected = [f"edgar/data/1657853/0001657853-21-0000{n}.txt" for n in HERTZ_FORMS]
    require(sorted(actual) == sorted(expected), "issuer Form 4 coverage changed")
    rows = {n: form(paths[f"hertz_form_{n}"]) for n in HERTZ_FORMS}
    stock, warrants, mixed = [], [], []
    for old, eligible, issued, count, paid, _ in rows.values():
        if eligible:
            stock.append((eligible, issued))
            (mixed if paid else warrants).append((eligible, count))
    require(len(mixed) == 1 and rows[49][4] > 0, "recheck mixed subscription")
    _, q, received, w, payment, _ = rows[49]
    lo, hi = compatible(warrants)
    return {
        "filings": len(rows),
        "only_unvested": sum(not r[1] for r in rows.values()),
        "some_unvested": sum(0 < r[1] < r[0] for r in rows.values()),
        "warrant_transactions_with_expiry_note": len(warrants) + len(mixed),
        "zero_in_underlying_quantity_field": sum(r[-1] for r in rows.values()),
        "ticks_per_unit": SCALE,
        "stock_without_purchase": range_report(stock),
        "warrants_no_subscription_reported": range_report(warrants),
        "warrants_fit_if_ignore_subscription": compatible(warrants + mixed) is not None,
        "stock_fit_if_count_all_unvested": compatible([(r[0], r[2]) for r in rows.values()])
        is not None,
        "mixed": {
            "old_shares": q,
            "issued": received,
            "subscribed": payment,
            "purchase_cents": payment * 1000,
            "warrants": w,
            "if_no_subscription_assumption": [rounded(q, lo), rounded(q, hi)],
        },
    }
