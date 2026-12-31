"""Local-only US market data sample. Certify neither a vendor nor an auction fill."""

import csv
import re
from collections import Counter
from datetime import date, datetime, time
from decimal import Decimal
from itertools import accumulate, pairwise

from .cadence import time_keys
from .calendars import NY
from .sources import require

HEADER = (
    "asset",
    "date",
    "symbol",
    "basis",
    "currency",
    "open",
    "high",
    "low",
    "close",
    "shares",
    "available_utc",
    "primary_mic",
    "auction_mic",
    "auction_utc",
    "auction_price",
    "auction_shares",
    "condition",
)
STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)")
MIC = re.compile(r"[A-Z0-9]{4}")
PRICE = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,12})?")
COUNT = re.compile(r"[1-9][0-9]{0,17}")
BANDS = {"development": (2000, 2011), "walk_forward": (2012, 2021)}


def moment(s):
    if s and STAMP.fullmatch(s):
        try:
            return datetime.fromisoformat(s)
        except ValueError:
            pass
    return None


def price(s):
    if PRICE.fullmatch(s) and (d := Decimal(s)) > 0:
        return d
    return None


def parse(stream, universe):
    reader = csv.reader(stream, strict=True)
    require(tuple(next(reader, ())) == HEADER, "expected the exact bar template")
    by_asset = {a: {} for a in universe}
    for i, row in enumerate(reader, 2):
        require(len(row) == len(HEADER), f"wrong column count in record {i}")
        record = dict(zip(HEADER, row, strict=True))
        asset = record["asset"]
        try:
            d = date.fromisoformat(record["date"])
        except ValueError:
            raise ValueError(f"invalid date in record {i}") from None
        require(
            str(d) == record["date"] and asset in universe and d in universe[asset],
            f"unrecognized case, date or non-session in record {i}",
        )
        require(d not in by_asset[asset], f"duplicate case and date in record {i}")
        by_asset[asset][d] = record
    return by_asset


def valid_bar(r):
    if r["basis"] != "REGULAR_RAW" or r["currency"] != "USD" or not COUNT.fullmatch(r["shares"]):
        return False
    o, h, l, c = [price(r[k]) for k in ("open", "high", "low", "close")]
    return bool(o and h and l and c and l <= min(o, c) <= max(o, c) <= h)


def availability(r, d, close):
    if not r["available_utc"]:
        return "unknown"
    at = moment(r["available_utc"])
    if at is None:
        return "invalid"
    if at < close:
        return "before_scheduled_close"
    if at > datetime.combine(d, time(23, 30), NY):
        return "after_cutoff"
    return "in_range"


def auction(r, start, close):
    """Field plausibility only. Historical condition eligibility remains a manual check."""
    fields = HEADER[11:]
    if not any(r[k] for k in fields):
        return "absent"
    if not all(r[k].strip() for k in fields):
        return "incomplete"
    t = moment(r["auction_utc"])
    if not (
        t
        and start <= t <= close
        and price(r["auction_price"])
        and COUNT.fullmatch(r["auction_shares"])
        and MIC.fullmatch(r["primary_mic"])
        and MIC.fullmatch(r["auction_mic"])
    ):
        return "invalid"
    if r["primary_mic"] != r["auction_mic"]:
        return "venue_mismatch"
    return "fields_present"


def reach(days, present, bands=BANDS):
    """Calendar presence only, never decide an order. A hole invalidates the whole window."""
    require(
        days == sorted(set(days)) and set(present) <= set(days), "dates outside scope or unordered"
    )
    prefix = list(accumulate((int(d not in present) for d in days), initial=0))
    months = []
    result = {name: {} for name in bands}
    measures = ("reviews", "pair_present", "full_253_and_next", "not_listed_for_253")
    for i, (d, nxt) in enumerate(pairwise(days)):
        modes = time_keys(d, nxt)
        if modes["month_end"]:
            months.append(i)
        for label, (first, last) in bands.items():
            if not first <= d.year <= last:
                continue
            for key, selected in modes.items():
                if not selected:
                    continue
                target = result[label].setdefault(key, dict.fromkeys(measures, 0))
                target["reviews"] += 1
                target["pair_present"] += prefix[i + 2] == prefix[i]
                target["not_listed_for_253"] += i < 252
                target["full_253_and_next"] += i >= 252 and prefix[i + 2] == prefix[i - 252]
                if key == "month_end":
                    marks = months[-10:]
                    target["not_listed_for_ten_ends"] = target.get("not_listed_for_ten_ends", 0) + (
                        len(marks) < 10
                    )
                    target["ten_ends_and_next"] = target.get("ten_ends_and_next", 0) + (
                        len(marks) == 10
                        and nxt in present
                        and all(days[j] in present for j in marks)
                    )
                    target["through_ten_ends_and_next"] = target.get(
                        "through_ten_ends_and_next", 0
                    ) + (len(marks) == 10 and prefix[i + 2] == prefix[marks[0]])
    return result


def holes(days, present):
    """Contiguous in the expected sessions, including any gap at the end of the file."""
    gaps = []
    for i, d in enumerate(days):
        if d in present:
            continue
        if not i or days[i - 1] in present:
            gaps.append({"first": str(d), "sessions": 0})
        gaps[-1]["last"] = str(d)
        gaps[-1]["sessions"] += 1
    return gaps


def screen(records, calendar, symbols):
    days = list(symbols)
    require(set(records) <= symbols.keys() <= calendar.keys(), "date not expected for this asset")
    valid = set()
    times = Counter()
    auctions = Counter()
    symbols_bad = 0
    complete = 0
    unequal_open = 0
    for d, r in records.items():
        start, close = calendar[d]
        ok = valid_bar(r)
        if ok:
            valid.add(d)
        label = availability(r, d, close)
        times[label] += 1
        status = auction(r, start, close)
        auctions[status] += 1
        if ok and status == "fields_present":
            unequal_open += price(r["auction_price"]) != price(r["open"])
        symbols_bad += r["symbol"] != symbols[d]
        complete += (
            ok and r["symbol"] == symbols[d] and label == "in_range" and status == "fields_present"
        )
    gaps = holes(days, valid)
    return {
        "expected": len(days),
        "records": len(records),
        "valid_shape_and_units": len(valid),
        "missing_rows": len(days) - len(records),
        "invalid_bars": len(records) - len(valid),
        "holes_in_valid_bars": len(gaps),
        "first_ten_holes": gaps[:10],
        "symbol_mismatch_or_missing": symbols_bad,
        "close_clock": dict(times),
        "auction": dict(auctions),
        "auction_and_bar_open_differ": unequal_open,
        "all_structural_checks_present": complete,
        "full_sample_fields": complete == len(days) > 0,
        "last_review_outside_followup": str(days[-1]),
        "calendar_only": reach(days, valid),
    }
