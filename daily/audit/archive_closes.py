"""Check the known gap against delayed CNS records without exporting the records."""

import json
import re
from bisect import bisect_left
from calendar import monthrange
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal as D
from statistics import mean, median
from zipfile import ZipFile

from lxml import html

from . import settlement
from .filings import accepted
from .sources import MB, ROOT, URLS, digest, require
from .vintage_prices import CENT, EXAMPLES, GAP, read_factors

SYMBOLS = (b"SPY", b"QQQ", b"QQQQ", b"AAPL")
KNOWN = {"cns_2004q4", "cns_201103a", "cns_201103b"}


def members(period):
    if re.fullmatch(r"\d{4}q[1-4]", period):
        y = int(period[:4])
        return {
            f"cnsp_sec_fails_{y}{m:02d}.txt": (date(y, m, 1), date(y, m, monthrange(y, m)[1]))
            for m in range(3 * int(period[-1]) - 2, 3 * int(period[-1]) + 1)
        }
    return {f"cnsfails{period}.txt": settlement.span(period)}


def member(stream, first, last, symbols=SYMBOLS):
    require(stream.readline().strip() == settlement.HEADER, "archive header")
    dates = {}
    selected = []
    tail = []
    records = total = extra = 0
    ended = False
    for line in stream:
        raw = line.rstrip(b"\r\n")
        if raw in (b"", b"\x1a"):
            ended = True
            continue
        require(not ended, "data after end marker")
        if raw.startswith(b"Trailer "):
            tail.append(raw.strip())
            continue
        require(not tail, "data after trailer")
        cells = raw.split(b"|")
        if len(cells) != 6:
            require(len(cells) == 7 and first.year in (2004, 2005), "ambiguous archive")
            extra += 1
        stamp, ident, symbol, qty = cells[:4]
        require(len(stamp) == 8 and stamp.isdigit() and qty.isdigit(), "archive date or quantity")
        if stamp not in dates:
            d = date.fromisoformat(stamp.decode("ascii"))
            require(first <= d <= last and d.weekday() < 5, "CNS date out of range")
            dates[stamp] = d
        records += 1
        total += int(qty)
        if symbol not in symbols:
            continue
        require(len(cells) == 6 and len(ident) == 9, "ambiguous selected row")
        px = D(cells[-1].decode("ascii")) if cells[-1] != b"." else None
        require(px is None or px.is_finite() and px > 0, "invalid CNS reference")
        selected.append((dates[stamp], symbol.decode("ascii").lower(), ident.decode("ascii"), px))
    require(records > 0 and dates, "no rows")
    no_tail = date(2008, 9, 1) <= first <= date(2009, 6, 30)
    expected = [
        f"Trailer record count {records}".encode(),
        f"Trailer total quantity of shares {total}".encode(),
    ]
    require(tail == ([] if no_tail else expected), "missing, unexpected or wrong trailer")
    return (
        Counter(records=records, extra_fields=extra, members=1, without_trailer=int(no_tail)),
        set(dates.values()),
        selected,
    )


def read_archives(paths, names, symbols=SYMBOLS):
    stats = Counter(archives=len(names))
    labels = set()
    selected = []
    for name in sorted(names):
        plan = members(name.split("_", 1)[1])
        with ZipFile(paths[name]) as z:
            require(sorted(z.namelist()) == sorted(plan), "unexpected contents")
            for filename, (first, last) in plan.items():
                require(z.getinfo(filename).file_size < 24 * MB, "oversize file")
                with z.open(filename) as stream:
                    row, dates, values = member(stream, first, last, symbols)
                require(not labels.intersection(dates), "duplicate dates across inputs")
                stats.update(row)
                labels.update(dates)
                selected.extend(values)
    return dict(stats), labels, selected


def issuer_keys(paths):
    """Treat 2005 and 2011 filing codes as anchors, not as effective dates."""
    keys = []
    for year in (2005, 2011):
        content = paths[f"qqq_485_{year}"].read_bytes()
        doc = content.decode("latin-1") if year == 2005 else html.fromstring(content).text_content()
        sym, key = settlement.filing_symbol(" ".join(doc.split()))
        require(sym == "QQQQ", "unexpected prospectus label")
        keys.append(key)
    require(len(set(keys)) == 2, "no identity transition")
    return dict(zip(keys, ("2005_prospectus", "2011_prospectus"), strict=True))


def identity_clock(paths, keys, records, days):
    """The sponsorship change, identifier effective date and acceptance are distinct."""
    docs = {}
    receipts = {}
    for stamp in ("20070131", "20070321", "20070323", "20070426"):
        data = paths["trust_" + stamp].read_bytes()
        docs[stamp] = " ".join(html.fromstring(data).text_content().split())
        idx = "trust_index_" + stamp
        accession = URLS[idx].split("/")[-1].removesuffix("-index.html")
        dt = accepted(paths[idx], accession)
        require(dt.date() == date.fromisoformat(stamp), "check actual acceptance")
        receipts[stamp] = dt.isoformat()
    for stamp in ("20070131", "20070323"):
        symbol, ident = settlement.filing_symbol(docs[stamp].replace("“", '"').replace("”", '"'))
        require(symbol == "QQQQ" and keys[ident] == "2005_prospectus", "check earlier key")
    require("Effective March 21, 2007, sponsorship" in docs["20070321"], "sponsor transfer")
    text = docs["20070426"]
    require("Effective April 12, 2007" in text, "identifier change")
    labels = re.findall(r"(?:number is|references to CUSIP) ((?:[A-Z0-9]\s*){9})\.", text)
    require(
        len(labels) == 2
        and len(set(labels)) == 1
        and keys["".join(labels[0].split())] == "2011_prospectus",
        "mismatched identifiers",
    )
    effective = date(2007, 4, 12)
    checks = Counter()
    for d, sym, issuer, _ in records:
        if sym not in {"qqq", "qqqq"}:
            continue

        def anchor(day):
            return "2005_prospectus" if day < effective else "2011_prospectus"

        checks["records"] += 1
        checks["mismatch_on_label"] += int(anchor(d) != keys[issuer])
        checks["mismatch_on_prior_xnys"] += int(
            anchor(days[bisect_left(days, d) - 1]) != keys[issuer]
        )
    return {
        "received_et": receipts,
        "sponsor_effective": "2007-03-21",
        "identifier_effective": str(effective),
        "acceptance_lag_calendar_days": (dt.date() - effective).days,
        "xnys_after_effective_through_receipt": sum(effective < d <= dt.date() for d in days),
        "two_early_reports_use_earlier_key": True,
        "april_supplement_matches_later_key": True,
        "archive_crosscheck": dict(checks),
    }


def screen(selected, days, labels, names, keys):
    """Previous XNYS date is an interpretation to test, not a calendar of settlement."""
    eligible = defaultdict(list)
    spans = defaultdict(list)
    counts = Counter(excluded_identity=0, unexpected_symbol=0, label_not_xnys=0)
    for d, sym, ident, px in selected:
        if sym not in names:
            continue
        i = bisect_left(days, d)
        require(0 < i < len(days), "no preceding trading day")
        prior = days[i - 1]
        if not GAP[0] <= prior <= GAP[1]:
            continue
        counts["label_rows"] += 1
        if ident not in keys:
            counts["excluded_identity"] += 1
            continue
        spans[keys[ident]].append(d)
        if d not in days:
            counts["label_not_xnys"] += 1
        if (d - prior).days > 1:
            counts["over_calendar_gap"] += 1
        if prior not in labels:
            counts["prior_without_settlement_label"] += 1
        counts["absent_price"] += int(px is None)
        counts["unexpected_symbol"] += int(sym == "qqq")
        eligible[prior].append(px)
    counts["ambiguous_prior_dates"] = sum(len(v) != 1 for v in eligible.values())
    samples = {d: v[0] for d, v in eligible.items() if len(v) == 1 and v[0] is not None}
    counts["unique_prior_dates"] = len(eligible)
    counts["dates_with_unambiguous_price"] = len(samples)
    counts["gap_trading_sessions"] = sum(GAP[0] <= d <= GAP[1] for d in days)
    counts["no_label_for_session"] = counts["gap_trading_sessions"] - len(eligible)
    return samples, {
        "counts": dict(counts),
        "first_label_with_price": str(
            min(
                d
                for d, sym, ident, p in selected
                if sym in names and ident in keys and p is not None and GAP[0] < d <= GAP[1]
            )
        ),
        "identity_spans": {
            k: {"first_label": str(min(v)), "last_label": str(max(v)), "rows": len(v)}
            for k, v in sorted(spans.items())
        },
    }


def match(px, refs):
    both = sorted(px.keys() & refs.keys())
    diffs = [abs(px[d] - refs[d]) for d in both]
    return {
        "paired": len(diffs),
        "exact": sum(x == 0 for x in diffs),
        "within_one_cent_inclusive": sum(x <= CENT for x in diffs),
        "over_one_cent": sum(x > CENT for x in diffs),
    }


def inspect_extra(paths, days, archive, spec):
    extra = {}
    for target, (label, _) in spec["extra_sec"].items():
        d, settle = date.fromisoformat(target), date.fromisoformat(label)
        part = "spot_" + label.replace("-", "")[:6] + ("a" if settle.day < 15 else "b")
        _, all_labels, rows = read_archives(paths, [part])
        require(settle in all_labels and days[days.index(settle) - 1] == d, "unmatched example")
        extra[target] = {}
        for sym, versions in archive.items():
            px = [r[3] for r in rows if r[:2] == (settle, sym)]
            row = extra[target][sym] = {}
            for rev in (*EXAMPLES, "pinned"):
                if d not in versions[rev]:
                    verdict = "no_bar"
                elif len(px) != 1 or px[0] is None:
                    verdict = "no_unambiguous_reference"
                else:
                    diff = abs(versions[rev][d][3] - px[0])
                    verdict = (
                        "equal" if diff == 0 else "within_cent" if diff <= CENT else "outside_cent"
                    )
                row[rev] = verdict
    return extra


CLOCK = ROOT / "spec" / "vintage_price_clock.json"


def price_groups(prices, sessions, labels, cut, change):
    """The threshold is a settlement date, the fund footnote refers to the previous session."""
    groups = defaultdict(list)
    for d in sorted(prices):
        next_day = sessions[bisect_left(sessions, d) + 1]
        groups["through_quote_cut" if d <= cut else "after_quote_cut"].append(d)
        groups["before_threshold_change" if labels[d] < change else "from_threshold_change"].append(
            d
        )
        groups[f"year_{d.year}"].append(d)
        groups["month_end" if d.month != next_day.month else "other_days"].append(d)
    return groups


def clock_summary(sample, benchmark, old, baseline):
    raw = [benchmark[d] - old[d][3] for d in sample]
    bp = [D(10000) * v / baseline[d][3] for d, v in zip(sample, raw, strict=True)]
    return {
        "n": len(raw),
        "exact": sum(x == 0 for x in raw),
        "within_cent": sum(abs(x) <= CENT for x in raw),
        "ge_5bp": sum(abs(x) >= 5 for x in bp),
        "mean_signed_bp": round(float(mean(bp)), 4),
        "median_abs_bp": round(float(median(map(abs, bp))), 4),
    }


def check_clock(paths, days, records, prices, archive):
    plan = json.loads(CLOCK.read_bytes())
    for y in (2009, 2010):
        content = paths[f"spy_annual_{y}"].read_bytes()
        doc = content.decode("latin1") if y == 2009 else html.fromstring(content).text_content()
        require("From April 3, 2001 to November 28, 2008" in " ".join(doc.split()), "fund footnote")
    labels = {}
    for d, sym, _, px in records:
        if sym != "spy" or px is None:
            continue
        prev = days[bisect_left(days, d) - 1]
        if prev in prices:
            require(prev not in labels and prices[prev] == px, "ambiguous label")
            labels[prev] = d
    require(len(labels) == len(prices) == 952, "changed follow-up sample")
    groups = price_groups(
        prices,
        days,
        labels,
        date.fromisoformat(plan["primary_cut"]),
        date.fromisoformat(plan["additional_cut"]),
    )
    return {
        "plan_sha256": digest(CLOCK),
        "difference": "CNS minus sample, relative to the pinned close",
        "by_version": {
            rev: {k: clock_summary(v, prices, data, archive["pinned"]) for k, v in groups.items()}
            for rev, data in archive.items()
            if prices.keys() <= data.keys()
        },
    }


def compare_cns(paths, days, archive, refs, spec):
    names = KNOWN | {key for key in paths if key.startswith("old_")}
    require(len(names) == 61, "incomplete comparison")
    summary, labels, records = read_archives(paths, names)
    summary["unique_settlement_labels"] = len(labels)
    keys = issuer_keys(paths)
    spy_keys = {r[2] for r in records if r[1] == "spy"}
    require(len(spy_keys) == 1, "check SPY identity")
    q, qqq = screen(records, days, labels, {"qqq", "qqqq"}, keys)
    s, spy = screen(records, days, labels, {"spy"}, {k: "single_observed_id" for k in spy_keys})
    qqq["factor_reference_prices"] = {
        "pinned": match(q, refs),
        "2018": match(q, read_factors(paths["sample_factor_57affafdc"])),
    }
    for result, prices, files in ((qqq, q, archive["qqq"]), (spy, s, archive["spy"])):
        result["daily_closes"] = {
            rev: match(prices, {d: r[3] for d, r in data.items()}) for rev, data in files.items()
        }
    return {
        "files": summary,
        "change": identity_clock(paths, keys, records, days),
        "qqq": qqq,
        "spy": spy,
        "spy_clock": check_clock(paths, days, records, s, archive["spy"]),
        "extra_examples": inspect_extra(paths, days, archive, spec),
    }
