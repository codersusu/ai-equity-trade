"""Japan lot-size transition, one September, a static affordability check only."""

import argparse
import json
import re
import tempfile
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from io import BytesIO
from pathlib import Path
from unicodedata import normalize
from urllib.parse import urljoin

from lxml import html
from pypdf import PdfReader

from . import inventory, japan, japan_units
from .markets import table
from .sources import CACHE, JPX, MB, ROOT, digest, read_public, require

PLAN = ROOT / "spec" / "japan_transition.json"
RESULT = ROOT / "evidence" / "japan_transition.json"
DOMAIN = "https://www.jpx.co.jp/english/"
PRICE = DOMAIN + "markets/statistics-equities/price/b5b4pj000002ijta-att/"
URLS = {
    "list": DOMAIN + "equities/improvements/unit/p6b22i00000036ja-att/nlsgeu000001nx7a.xls",
    "delisted": JPX + "archives-08.html",
    **{f"september_{n}": PRICE + f"st{n}_201809.pdf" for n in range(1, 10)},
}
BUDGETS = (100_000, 300_000, 500_000)
QUOTE = re.compile(
    r"^(1|2|Mothers|JQS|JQG)\s+(?:[確特整審監]\s+)?(?:信用\s+|貸借\s+)?"
    r"([0-9,]+)\s+([0-9.,]+ +\(\d+\).*)$",
    re.MULTILINE,
)
SEPTEMBER = set(range(3, 8)) | set(range(10, 15)) | set(range(18, 22)) | set(range(25, 29))


def archive(page):
    # The archive ID moves every year. Require the exact 2018 label and a pinned body.
    options = html.fromstring(page).xpath("//option[normalize-space(.)='2018']/@value")
    require(len(options) == 1, "JPX 2018 archive moved or retired")
    url = urljoin(JPX, options[0])
    require(re.fullmatch(re.escape(JPX) + r"archives-\d+\.html", url), "unexpected archive link")
    return url


def inputs(sources, fetch, cache=CACHE):
    require(set(sources) == set(URLS), "check JPX file list")
    files = {}
    for key, url in URLS.items():
        meta = sources[key]
        require(list(inventory.rows(meta)) == [meta] and meta["url"] == url, "check JPX source")
        path = cache / "objects" / meta["sha256"]
        if inventory.state(path, meta) == "missing" and fetch:
            path.parent.mkdir(parents=True, exist_ok=True)
            if key == "delisted":
                buf = BytesIO()
                time.sleep(1.05)
                read_public(JPX + "index.html", buf, 2 * MB)
                url = archive(buf.getvalue())
            with tempfile.TemporaryDirectory(dir=cache) as d:
                tmp = Path(d) / "file"
                with tmp.open("wb") as stream:
                    time.sleep(1.05)
                    read_public(url, stream, 8 * MB)
                require(inventory.state(tmp, meta) == "verified", f"JPX source changed: {key}")
                tmp.replace(path)
        require(inventory.state(path, meta) == "verified", f"missing or changed JPX input: {key}")
        files[key] = path
    return files


@dataclass(frozen=True)
class Quote:
    unit: int
    first: int
    last: int
    close: Fraction


def prices(text):
    records = QUOTE.findall(text)
    require(
        len(records) in (1, 2) and len({r[0] for r in records}) == 1,
        "missing or ambiguous quotation",
    )
    require(("stock merge" in text) == ("株式併合" in text), "merge flag mismatch")
    actions = int("stock merge" in text) + int("ex-subscription right" in text)
    require(actions == len(records) - 1, "unexpected multi-row issue")
    rows = []
    for _, unit, row in records:
        pairs = re.findall(r"([0-9.,]+) +\((\d+)\)", row)
        require(len(pairs) == 4 and unit in {"100", "1,000"}, "check price and unit")
        op, hi, lo, cl = (Fraction(v.replace(",", "")) for v, _ in pairs)
        first, high, low, last = days = [int(d) for _, d in pairs]
        require(
            0 < lo <= min(op, cl) <= max(op, cl) <= hi
            and set(days) <= SEPTEMBER
            and first <= min(high, low) <= max(high, low) <= last
            and (not rows or rows[-1].last < first),
            "check prices or dates",
        )
        rows.append(Quote(int(unit.replace(",", "")), first, last, cl))
    return rows


def blocks(files):
    for n in range(1, 10):
        for page in PdfReader(files[f"september_{n}"]).pages:
            text = page.extract_text()
            require("2018/09" in text and "(Trading Days):18" in text, "unexpected TSE month")
            yield from japan.blocks(text, n)


def domestic(records):
    seen = set()
    excluded = Counter()
    active = {}
    for code, text in records:
        require(code not in seen and text.startswith(code), "duplicate or wrong TSE code")
        seen.add(code)
        if len(code) == 5:
            require("Preferred Stock" in text, "check other class")
            excluded["preferred"] += 1
        elif "出資証券" in text.splitlines()[0]:
            excluded["equity_contribution"] += 1
        elif re.search(r"^(1|2|JQS|M)外", text, re.MULTILINE):
            excluded["foreign"] += 1
        elif re.search(r"^TPM\s", text, re.MULTILINE):
            excluded["professional_market"] += 1
        else:
            active[code] = (text, prices(text))
    return active, {
        "issue_codes": len(seen),
        "excluded": dict(excluded),
        "domestic_including_removals": len(active),
        "merge_flag": sum("stock merge" in v for v, _ in active.values()),
        "two_price_rows": sum(len(r) == 2 for _, r in active.values()),
    }


def name_match(official, header):
    # A truncated header is distinguished from a complete name, even on a unique code.
    def simple(text):
        return re.sub(r"株式会社|\(株\)|・|\s", "", normalize("NFKC", text))

    name = simple(official)
    printed = simple(header)
    if name == printed or name + "普通株式" == printed:
        return "matches"
    if printed in (name + "普通株", name + "普通"):
        return "truncated_class"
    require(
        len(printed) >= 10 and name.startswith(printed) and len(name) - len(printed) == 1,
        "name conflict",
    )
    return "truncated_name"


def matched(event, text, rows):
    require(event.target and event.effective == japan_units.FINAL, "wrong change cohort")
    merge = event.old_for_one_new > 1
    require(
        event.old_for_one_new >= 1 and merge == ("stock merge" in text), "check merge indication"
    )
    require(len(rows) == 1 + merge, "wrong number of price regimes")
    day = event.trading
    if merge:
        require(
            (day.year, day.month) == (2018, 9) and rows[0].last < day.day <= rows[1].first,
            "price dates conflict with unit change",
        )
        require(rows[1].unit == event.new, "post-change unit conflict")
    else:
        require(day == event.effective and rows[0].unit == event.old, "single row timing or unit")
    require(rows[0].unit in (event.old, event.new), "stray unit")
    status = name_match(event.name, text.splitlines()[0][5:])
    return status, rows[0].close


def budgets(pairs):
    out = {}
    for limit in BUDGETS:
        values = [(p * e.old, p * e.new * e.old_for_one_new, p * e.new) for e, p in pairs]
        require(
            values and all(p > 0 and q > 0 and r > 0 for p, q, r in values), "missing lot reference"
        )
        out[str(limit)] = {
            "old_lot_within": sum(p <= limit for p, q, r in values),
            "rescaled_new_lot_within": sum(q <= limit for p, q, r in values),
            "ignoring_splits_within": sum(r <= limit for p, q, r in values),
            "newly_within": sum(q <= limit < p for p, q, r in values),
            "false_affordable": sum(r <= limit < q for p, q, r in values),
            "false_unaffordable": sum(q <= limit < r for p, q, r in values),
        }
    return out


def match(events, quotes):
    cohort = {k: v for k, v in events.items() if v.effective == japan_units.FINAL}
    require(cohort and cohort.keys() <= quotes.keys(), "missing target in September quotes")
    regimes, old_last, unmerged_last, new_first, names, dates = (Counter() for _ in range(6))
    all_rows = []
    full_name = []
    for code, e in cohort.items():
        text, rows = quotes[code]
        status, p = matched(e, text, rows)
        names[status] += 1
        dates[e.trading.isoformat()] += 1
        regimes[",".join(str(r.unit) for r in rows)] += 1
        if len(rows) == 2:
            old_last[str(rows[0].last)] += 1
            new_first[str(rows[1].first)] += 1
        else:
            unmerged_last[str(rows[0].last)] += 1
        all_rows.append((e, p))
        if status != "truncated_name":
            full_name.append((e, p))
    return {
        "matched_codes": len(all_rows),
        "missing_codes": 0,
        "names": dict(names),
        "printed_units_by_price_row": dict(regimes),
        "market_dates": dict(dates),
        "pre_merge_last_september_day": dict(old_last),
        "post_merge_first_september_day": dict(new_first),
        "without_merge_last_september_day": dict(unmerged_last),
        "unverified_first_date_after_september": sum(unmerged_last.values()),
        "numeric_factors_independently_printed_in_quotes": 0,
        "budget_jpy": budgets(all_rows),
        "exclude_truncated_name_budget_jpy": budgets(full_name),
    }


def exits(rows, quotes, events):
    september = {}
    october = {}
    for row in rows:
        if not row:
            continue
        if m := re.fullmatch(r"Sep\. (\d+), 2018", row[0]):
            require(row[2] not in september, "repeated delisting")
            september[row[2]] = int(m[1])
        if row[0] == "Oct. 12, 2018":
            require(row[2] not in october, "duplicate October delisting")
            october[row[2]] = row
    old = set()
    marked = {}
    for code, (text, record) in quotes.items():
        if any(q.unit == 1000 for q in record):
            old.add(code)
        if m := re.search(r"上場廃止\(2018/09/(\d+)\)", text):
            marked[code] = int(m[1])
            require(record[-1].last < marked[code], "check last priced date vs delisting")
    present = {k: d for k, d in september.items() if k in quotes}
    require(marked and marked == present, "September removal flags disagree")
    changing = {k for k, e in events.items() if e.trading == japan_units.FINAL}
    require(changing <= old and not changing & marked.keys(), "review changes at month end")
    residual = old - changing - marked.keys()
    require(
        len(residual) == 1 and residual <= october.keys() and october.keys() <= quotes.keys(),
        "cannot identify scheduled exception",
    )
    require(not residual & events.keys(), "unexpected unit event for exception")
    for code, row in october.items():
        text, price = quotes[code]
        require(
            text.splitlines()[1].strip() == row[1] and "整" in text and "cash-out" in row[4],
            "check October issuer and removal terms",
        )
        if code not in residual:
            require(
                price[-1].unit == 100 and events[code].trading < date(2018, 9, 1),
                "unresolved second delisting",
            )
    return {
        "september_removed": len(september),
        "also_in_quotes_and_date_agrees": len(present),
        "september_missing_from_quotes_by_delisting_day": dict(
            Counter(str(d) for k, d in september.items() if k not in present)
        ),
        "domestic_with_1000_printed": len(old),
        "unit_change_october_1": len(changing),
        "of_1000_removed_september": len(old & marked.keys()),
        "residual_1000": len(residual),
        "october_12_cash_out_cases": len(october),
        "of_these_matches_residual": len(october.keys() & residual),
    }


def audit(sources, fetch=False):
    files = inputs(sources, fetch)
    events = japan_units.changes(files["list"])
    quotes, counts = domestic(blocks(files))
    return {
        "scope": "Unit changes as reported by JPX. Static JPY per slot, no trade, return, calendar reconstruction or October price.",
        "spec_sha256": digest(PLAN),
        "sources": sources,
        "workbook": japan_units.coverage(events),
        "september": counts,
        "effective_october_1": match(events, quotes),
        "delistings": exits(table(files["delisted"]), quotes, events),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="Fetch missing JPX files for this check only"
    )
    ref = json.loads(RESULT.read_bytes())
    require(digest(PLAN) == ref["spec_sha256"], "plan changed")
    result = audit(ref["sources"], parser.parse_args().fetch)
    require(result == ref, "JPX lot transition results changed")
    print("Verified JPX change list, nine quotation files and delisting dates.")


if __name__ == "__main__":
    main()
