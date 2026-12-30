"""TSE domestic share lots in one monthly report. No inference about tradability at the quoted close."""

import re
from collections import Counter
from decimal import Decimal
from statistics import median

from pypdf import PdfReader

from . import odd_lots
from .costs import BALANCES
from .holdings import SLOTS
from .markets import table
from .sources import require

# Historical market names in the December 2019 publications, not today's segments.
SECTIONS = {
    "1": "1st Section",
    "2": "2nd Section",
    "Mothers": "Mothers",
    "JQS": "JASDAQ Standard",
    "JQG": "JASDAQ Growth",
    "TPM": "TOKYO PRO Market",
}
HEADER = re.compile(r"^(\d{4,5})[ \u3000]", re.MULTILINE)
# Securities under supervision / alert can have a printed flag on a separate line.
QUOTE = re.compile(
    r"^(1|2|Mothers|JQS|JQG)\s+(?:[確特整審監]\s+)?(?:信用\s+|貸借\s+)?"
    r"(\d+)\s+([0-9.,]+ +\(\d+\).*)$",
    re.MULTILINE,
)


def parse_jpy(path):
    rows = list(table(path))
    hdr = [r for r in rows if r[:2] == ["COUNTRY", "CURRENCY"]]
    rates = [r for r in rows if r[:2] == ["JAPAN", "YEN"]]
    require(len(hdr) == len(rates) == 1 and len(hdr[0]) == len(rates[0]), "H.10 format")
    require(hdr[0][-1] == "Dec. 20" and b"December 23, 2019" in path.read_bytes(), "H.10 issue")
    value = Decimal(rates[0][-1])
    require(value > 0, "missing JPY conversion")
    return value


def totals(path):
    """Check price-list coverage against a different JPX table, not a row count target."""
    pages = PdfReader(path).pages
    top = pages[0].extract_text()
    require("Key Statistics for Domestic Stocks (Total" in top, "wrong TSE summary")
    year = re.findall(r"^2019 (\d{3}) ([\d,]+) ", top, re.MULTILINE)
    require(len(year) == 1, "TSE annual sessions missing")
    sessions, n = year[0]
    sections = {}
    for i, (name, title) in enumerate(SECTIONS.items(), start=1):
        content = pages[i].extract_text()
        require(f"Domestic Stocks ({title})" in content, "TSE section mismatch")
        dec = re.findall(r"^12 ([\d,]+) ", content, re.MULTILINE)
        require(len(dec) >= 1, "TSE December missing")
        sections[name] = int(dec[-1].replace(",", ""))
    require(sum(sections.values()) == int(n.replace(",", "")), "TSE totals disagree")
    return int(sessions), sections


def blocks(content, prefix):
    marks = list(HEADER.finditer(content))
    require(marks, "no issues in TSE PDF")
    for pos, entry in enumerate(marks):
        code = entry[1]
        require(code.startswith(str(prefix)), "wrong TSE quotation file")
        end = marks[pos + 1].start() if pos + 1 < len(marks) else len(content)
        yield code, content[entry.start() : end]


def domestic_quote(text):
    """Where the month has two price regimes, take only the final quoted regime."""
    records = QUOTE.findall(text)
    require(len(records) in (1, 2), "missing or ambiguous domestic quote")
    if len(records) == 2:
        require("ex-subscription right" in text, "review multiple TSE price rows")
    require(len({x[:2] for x in records}) == 1, "section or unit changed")
    prev = 0
    for section, unit, prices in records:
        pairs = re.findall(r"([0-9.,]+) +\((\d+)\)", prices)
        require(len(pairs) == 4 and unit == "100", "check OHLC and lot")
        op, hi, lo, cl = (Decimal(x.replace(",", "")) for x, _ in pairs)
        first, high, low, last = (int(t) for _, t in pairs)
        require(
            0 < lo <= min(op, cl) <= max(op, cl) <= hi
            and prev < first <= min(high, low) <= max(high, low) <= last <= 30,
            "TSE prices or dates out of order",
        )
        prev = last
    return section, last, cl * int(unit), len(records)


def extract(paths):
    seen = set()
    excluded = Counter()
    sections = Counter()
    removals = {}
    prices = []
    split = stale = 0
    for n in range(1, 10):
        pages = PdfReader(paths[f"tse_dec_{n}"]).pages
        for page in pages:
            text = page.extract_text()
            require("2019/12" in text and "(Trading Days):21" in text, "wrong TSE month")
            for code, data in blocks(text, n):
                require(code not in seen, "duplicate TSE issue")
                seen.add(code)
                if len(code) == 5:
                    require("Preferred Stock" in data, "inspect extra class")
                    excluded["preferred"] += 1
                elif "出資証券" in data.splitlines()[0]:
                    excluded["equity_contribution"] += 1
                elif re.search(r"^(1|2|JQS|M)外", data, re.MULTILINE):
                    excluded["foreign"] += 1
                elif removed := re.search(r"上場廃止\(2019/12/(\d+)\)", data):
                    removals[code] = int(removed[1])
                elif re.search(r"^TPM ", data, re.MULTILINE):
                    sections["TPM"] += 1
                else:
                    section, day, value, count = domestic_quote(data)
                    sections[section] += 1
                    split += int(count == 2)
                    if day == 30:
                        prices.append(value)
                    else:
                        stale += 1
    official = {
        row[2]: int(row[0].split()[1].rstrip(","))
        for row in table(paths["jp_delist"])
        if row and re.fullmatch(r"Dec\. \d+, 2019", row[0])
    }
    require(removals and removals == official, "December delistings disagree")
    sessions, published = totals(paths["tse_stats"])
    require(sections == published, "JPX price sheets and domestic listing counts differ")
    require(
        len(prices) + stale + sections["TPM"] == sum(sections.values()), "incomplete TSE cohort"
    )
    return {
        "sessions_in_2019": sessions,
        "distinct_issue_codes": len(seen),
        "excluded_non_domestic_or_special": dict(excluded),
        "december_removals_reconciled": len(removals),
        "domestic_by_section_including_pro": dict(sections),
        "domestic_total_including_pro": sum(sections.values()),
        "two_rows_per_issue_ex_pro": split,
        "no_dec_30_close_ex_pro": stale,
    }, prices


def affordability(prices, rate):
    """Use yen directly in inequalities, avoiding rounding a per-slot USD budget."""
    require(prices and min(prices) > 0 and rate > 0, "positive lot values and rate required")
    return {
        "ex_pro_with_dec_30_close": len(prices),
        "shares_per_lot": 100,
        "median_lot_jpy": str(median(prices)),
        "reference_h10_jpy_per_usd_20191220": str(rate),
        "slots": SLOTS,
        "by_usd": {
            str(b): {
                "lot_over_equal_slot": sum(p * SLOTS > b * rate for p in prices),
                "lot_over_entire_account": sum(p > b * rate for p in prices),
                "lot_over_slot_if_one_share_allowed": sum(
                    p * SLOTS > 100 * b * rate for p in prices
                ),
            }
            for b in BALANCES
        },
    }


def audit(paths):
    details, prices = extract(paths)
    rate = parse_jpy(paths["h10_20191223"])
    return {
        **details,
        **affordability(prices, rate),
        "current_odd_lot_sensitivity": odd_lots.audit(prices, rate, paths),
    }
