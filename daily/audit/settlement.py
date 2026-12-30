"""Compare dates in public SEC CNS and Treasury files with XNYS, then inspect two ticker changes.

Observed dates are descriptive evidence only. Omissions cannot prove an exchange
closure, a lending constraint, a clearing holiday or the availability of funds.
"""

import csv
import re
from bisect import bisect_left
from calendar import monthrange
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
from zipfile import ZipFile

from lxml import html

from . import history, markets
from .filings import accepted
from .sources import MB, require

HEADER = b"SETTLEMENT DATE|CUSIP|SYMBOL|QUANTITY (FAILS)|DESCRIPTION|PRICE"
START = date(2012, 1, 1)
END = history.END


def span(part):
    """Archive distribution boundaries, including day 15 in the *second* file."""
    if part == "2004q4":
        return date(2004, 10, 1), date(2004, 12, 31)
    require(re.fullmatch(r"\d{6}[ab]", part), "unknown SEC archive label")
    y, m = int(part[:4]), int(part[4:6])
    start, end = (1, 14) if part[-1] == "a" else (15, monthrange(y, m)[1])
    return date(y, m, start), date(y, m, end)


def cns_member(stream, first, last):
    """Read the fixed columns. Do not retain free text, identifiers or raw prices in results."""
    require(stream.readline().strip() == HEADER, "unexpected CNS header")
    counts, dates, symbols = Counter(), {}, {}
    tail = []
    for line in stream:
        if line.startswith(b"Trailer "):
            tail.append(line.strip())
            continue
        require(not tail, "unexpected data after CNS trailer")
        cells = line.rstrip(b"\r\n").split(b"|")
        if len(cells) != 6:
            # Some 2004 lines have another separator. Do not use any of their fields
            # beyond the unambiguous date and quantity, even for the issuer check.
            require(len(cells) == 7 and first.year == 2004, "ambiguous CNS layout")
            counts["extra_separator_rows"] += 1
        raw, ident, symbol, qty = cells[:4]
        require(len(raw) == 8 and raw.isdigit() and qty.isdigit(), "invalid CNS data")
        if raw not in dates:
            d = date.fromisoformat(raw.decode("ascii"))
            require(first <= d <= last and d.weekday() < 5, "unexpected settlement date")
            dates[raw] = d
        counts["rows"] += 1
        counts["total"] += int(qty)
        if symbol in (b"QQQ", b"QQQQ"):
            d = dates[raw]
            require(len(cells) == 6 and d not in symbols and len(ident) == 9, "ambiguous ticker")
            px = Decimal(cells[-1].decode("ascii")) if cells[-1] != b"." else None
            symbols[d] = (symbol.decode("ascii"), ident.decode("ascii"), px)
    expected = [
        f"Trailer record count {counts['rows']}".encode("ascii"),
        f"Trailer total quantity of shares {counts['total']}".encode("ascii"),
    ]
    require(counts["rows"] > 0 and tail == expected, "CNS trailer mismatch")
    return counts, set(dates.values()), symbols


def read_cns(path, part):
    first, last = span(part)
    dates, symbols = set(), {}
    totals = Counter()
    with ZipFile(path) as z:
        names = (
            {f"cnsp_sec_fails_2004{m}.txt" for m in (10, 11, 12)}
            if part == "2004q4"
            else {f"cnsfails{part}.txt"}
        )
        require(sorted(z.namelist()) == sorted(names), "unexpected CNS archive members")
        for info in z.infolist():
            require(info.file_size < 24 * MB, "oversize CNS file")
            low, high = first, last
            if part == "2004q4":
                m = int(info.filename[-6:-4])
                low, high = date(2004, m, 1), date(2004, m, monthrange(2004, m)[1])
            with z.open(info) as stream:
                count, observed, daily = cns_member(stream, low, high)
            require(not dates.intersection(observed), "overlapping CNS dates")
            totals.update(count)
            dates.update(observed)
            symbols.update(daily)
    return totals, dates, symbols


def bill_dates(path, year):
    days = set()
    with path.open(encoding="utf-8-sig", newline="") as fp:
        for row in csv.DictReader(fp):
            d = datetime.strptime(row["Date"], "%m/%d/%Y").date()
            require(d.year == year and d not in days, "unexpected bill date")
            require(Decimal(row["13 WEEKS BANK DISCOUNT"]).is_finite(), "missing bill quote")
            if d <= END:
                days.add(d)
    require(days, "no bill observations")
    return days


def interval(days, ex, record):
    return sum(ex < d <= record for d in days)


def apple_check(paths, sessions, rates, observations, coverage):
    """Compare two date counts. Neither one reconstructs an official ex-date."""
    cash, _, _ = history.extract_events(
        sessions,
        markets.bar_window(paths["bars_aapl"], history.START, END),
        markets.factor_rows(paths["factor_aapl"]),
    )
    cases = []
    mismatches = Counter()
    matched = set()
    for row in markets.table(paths["apple_actions"]):
        if len(row) != 5 or row[4] != "Regular Cash":
            continue
        rec = history.apple_date(row[1])
        if not START <= rec <= END:
            continue
        valid = [d for d in cash if 0 <= (rec - d).days <= 7]
        require(len(valid) == 1 and valid[0] not in matched, "AAPL date join failed")
        ex = valid[0]
        matched.add(ex)
        expected = 2 if ex < date(2017, 9, 5) else 1
        n = interval(sessions, ex, rec)
        b = interval(rates, ex, rec)
        mismatches["trading"] += int(n != expected)
        mismatches["treasury"] += int(b != expected)
        if rec.month == 11:
            require(
                all(ex + timedelta(days=i) in coverage for i in range((rec - ex).days + 1)),
                "incomplete SEC window",
            )
            cases.append(
                {
                    "implied_ex": str(ex),
                    "record": str(rec),
                    "xnys_count": n,
                    "bill_count": b,
                    "cns_label_count": interval(observations, ex, rec),
                    "cns_label_on_record_day": rec in observations,
                    "treasury_quote_on_record_day": rec in rates,
                }
            )
    require(matched == set(cash), "incomplete Apple cash event coverage")
    return {
        "events": len(matched),
        "date_count_exceptions": dict(mismatches),
        "november": sorted(cases, key=lambda x: x["record"]),
    }


def filing_symbol(text):
    """Extract the Market Symbol paragraph in these five editions only."""
    pattern = r'Market Symbol:.{1,110}?under the symbol "(Q{3,4})\." CUSIP: ((?:[0-9A-Z]\s*){9})'
    found = re.findall(pattern, text, re.IGNORECASE)
    require(len(found) == 1, "re-check QQQ filing label")
    symbol, ident = found[0]
    return symbol, "".join(ident.split())


def trust_check(paths, sessions, symbols):
    labels = {}
    for year in (2004, 2005, 2011, 2012, 2013):
        data = paths[f"qqq_485_{year}"].read_bytes()
        doc = data.decode("latin-1") if year < 2011 else html.fromstring(data).text_content()
        text = " ".join(doc.split())
        labels[year] = filing_symbol(text)
        if year == 2005:
            require(
                "4:15 p.m., Eastern time, on the Amex. From December 1, 2004" in text
                and "4:00 p.m., Eastern time, on Nasdaq." in text,
                "review study of NAV versus closing value",
            )
    change = html.fromstring(paths["qqq_change_2011"].read_bytes()).text_content()
    require(
        'has changed to "QQQ."' in change and 'the symbol "QQQQ"' in change, "review supplement"
    )
    stamp = accepted(paths["qqq_change_index"], "0001104659-11-015699")
    with paths["qqq_map"].open(encoding="utf-8-sig", newline="") as fp:
        code = [(date.fromisoformat(r[0]), r[1].upper()) for r in csv.reader(fp)]
    closes = markets.bar_window(paths["bars_qqq"], history.QQQ_START, END)
    findings = {}
    for year, editions in [(2004, (2004, 2005)), (2011, (2011,)), (2012, (2012, 2013))]:
        rows = {
            d: v for d, v in symbols.items() if d.year == year and (year != 2012 or d.month <= 2)
        }
        matches = {labels[y][1] for y in editions}
        require(
            len(matches) == 1 and {r[1] for r in rows.values()} == matches,
            "recheck historical identifiers",
        )
        different_day, different_prior = [], []
        counts, diffs = Counter(), []
        ranges = {}
        for d, (ticker, _, px) in sorted(rows.items()):
            counts[ticker] += 1
            if ticker not in ranges:
                ranges[ticker] = {"first": str(d)}
            ranges[ticker]["last"] = str(d)
            prior = sessions[bisect_left(sessions, d) - 1]
            if ticker != next(k for until, k in code if until >= d):
                different_day.append(str(d))
            if ticker != next(k for until, k in code if until >= prior):
                different_prior.append(str(d))
            if px is not None and prior in closes:
                diffs.append(abs(px - closes[prior]))
        findings[str(year)] = {
            "rows_by_symbol": dict(counts),
            "observed_ranges": ranges,
            "identifier_matches_editions": list(editions),
            "not_map_on_settlement_date": different_day,
            "not_map_on_previous_trading_date": different_prior,
            "comparable_prior_close": len(diffs),
            "exact_prior_close": diffs.count(Decimal(0)),
            "max_abs_price_difference_usd": str(max(diffs)) if diffs else None,
        }
    return {
        "labels_in_prospectus": {str(year): s for year, (s, _) in labels.items()},
        "different_identifiers_2004_and_2011": labels[2004][1] != labels[2011][1],
        "consistent_identifier_2011_to_2013": labels[2011][1] == labels[2012][1] == labels[2013][1],
        "change_supplement_accepted_et": stamp.isoformat(),
        "cns_cross_check": findings,
    }


def audit(paths):
    sessions = history.session_dates(paths["cal_XNYS"])
    stock = {d for d in sessions if START <= d <= END}
    rates = set()
    for year in range(START.year, END.year + 1):
        rates.update(bill_dates(paths["bill" if year == 2019 else f"bill_{year}"], year))
    summary, qqq = {}, {}
    counts = Counter()
    coverage, observations = set(), set()
    for key in sorted(k for k in paths if k.startswith("cns_")):
        part = key[4:]
        totals, seen, symbols = read_cns(paths[key], part)
        lo, hi = span(part)
        window = {lo + timedelta(days=i) for i in range((hi - lo).days + 1)}
        require(not coverage.intersection(window), "CNS windows overlap")
        summary[part] = {"rows": totals["rows"], "observed_dates": len(seen)}
        counts.update(totals)
        coverage.update(window)
        observations.update(seen)
        qqq.update(symbols)
    in_scope = {x for x in coverage if START <= x <= END}
    in_cns = observations & in_scope
    return {
        "start": str(START),
        "end": str(END),
        "stock_sessions": len(stock),
        "treasury_quotes": len(rates),
        "equity_no_bill": sorted(map(str, stock - rates)),
        "bill_no_equity": sorted(map(str, rates - stock)),
        "cns_all_periods_including_identity_samples": {
            "archives": summary,
            "rows": counts["rows"],
            "extra_separators": counts["extra_separator_rows"],
            "observed_dates": len(observations),
        },
        "cns_selected_windows_since_2012": {
            "observed_dates": len(in_cns),
            "xnys_sessions": len(stock & in_scope),
            "bill_dates": len(rates & in_scope),
            "xnys_no_cns_label": sorted(map(str, (stock & in_scope) - in_cns)),
            "cns_label_no_xnys": sorted(map(str, in_cns - stock)),
            "bill_no_cns_label": sorted(map(str, (rates & in_scope) - in_cns)),
            "cns_label_no_bill": sorted(map(str, in_cns - rates)),
        },
        "apple": apple_check(paths, sessions, rates, observations, coverage),
        "qqq": trust_check(paths, sessions, qqq),
    }
