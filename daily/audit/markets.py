"""Calendar, instrument, dividend, split and rate checks. Never compute portfolio P&L."""

from __future__ import annotations

import csv
import itertools
import re
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path
from zipfile import ZipFile

from lxml import html
from openpyxl import load_workbook

from . import calendars
from .sources import MB, require


def weekdays_2019():
    return {d for i in range(365) if (d := date(2019, 1, 1) + timedelta(days=i)).weekday() < 5}


def table(path):
    doc = html.fromstring(path.read_bytes())
    for row in doc.xpath("//table//tr"):
        yield [" ".join(x.text_content().split()) for x in row.xpath("./td|./th")]


def one_csv(path):
    with ZipFile(path) as z:
        infos = z.infolist()
        require(len(infos) == 1 and infos[0].filename.lower().endswith(".csv"), "expected one CSV")
        require(infos[0].file_size < 8 * MB, "oversize CSV")
        return z.read(infos[0]).decode("latin-1")


def daily_bars(path: Path, start: date, end: date):
    result = {}
    for row in csv.reader(StringIO(one_csv(path))):
        if not row:
            continue
        day = datetime.strptime(row[0], "%Y%m%d %H:%M").date()
        if not start <= day <= end:
            continue
        require(day not in result, f"duplicate daily bar {day}")
        o, high, low, c = [Decimal(x) / 10000 for x in row[1:5]]
        volume = int(row[5])
        require(
            0 < low <= min(o, c) <= max(o, c) <= high and volume > 0,
            f"inconsistent OHLC or volume {day}",
        )
        result[day] = (o, high, low, c, volume)
    require(result, f"missing {start} through {end} prices")
    return result


def daily_quotes(path: Path, start: date, end: date):
    return {d: (bar[0], bar[3]) for d, bar in daily_bars(path, start, end).items()}


def bar_window(path: Path, start: date, end: date):
    return {d: pair[1] for d, pair in daily_quotes(path, start, end).items()}


def bars(path: Path, year: int):
    return bar_window(path, date(year, 1, 1), date(year, 12, 31))


def factor_rows(path):
    with path.open(newline="", encoding="utf-8-sig") as f:
        rows = [
            (date.fromisoformat(d), Decimal(a), Decimal(s), Decimal(p))
            for d, a, s, p in csv.reader(f)
        ]
    dates = [r[0] for r in rows]
    require(dates == sorted(set(dates)), "invalid factor file ordering")
    return rows


@contextmanager
def sheet(path):
    with ZipFile(path) as z:
        require(sum(m.file_size for m in z.infolist()) < 80 * MB, "oversize workbook")
    with path.open("rb") as f:
        book = load_workbook(f, read_only=True, data_only=True)
        try:
            yield book.active
        finally:
            book.close()


def parse_date(x, fmt):
    if isinstance(x, datetime):
        return x.date()
    return datetime.strptime(x.strip(), fmt).date()


def nav_days(file):
    days = set()
    with sheet(file) as s:
        rows = s.iter_rows(min_row=4, values_only=True)
        require(next(rows)[:2] == ("Date", "NAV"), "NAV schema changed")
        for r in rows:
            if "2019" not in str(r[0]):
                continue
            d = parse_date(r[0], "%d-%b-%Y")
            require(d not in days and r[1] > 0, "missing or duplicate NAV")
            days.add(d)
    return days


def distributions(path):
    events = {}
    with sheet(path) as s:
        rows = s.iter_rows(values_only=True)
        headers = next(rows)
        require(
            headers[1] == "TICKER"
            and headers[3:7] == ("EX-DATE", "RECORD DATE", "PAYABLE DATE", "DIVIDEND ($)"),
            "dividend schema changed",
        )
        for row in rows:
            if row[1] != "SPY" or "2019" not in str(row[3]):
                continue
            ex, pay = [parse_date(row[i], "%m/%d/%Y") for i in (3, 5)]
            require(
                ex not in events and pay >= ex and not any(Decimal(str(x or 0)) for x in row[7:9]),
                "review duplicate, reversed dates or separate capital gain",
            )
            events[ex] = (pay, Decimal(str(row[6]).strip()))
    require(len(events) == 4, "unexpected SPY distribution count")
    return events


def match_distributions(sessions, prices, actions, factors):
    """LEAN factor row ends on the session BEFORE ex-date, not payment day."""
    dates = sorted(sessions)
    implied = {}
    for (last, factor, split, ref), (_, next_factor, next_split, _) in itertools.pairwise(factors):
        if last.year != 2019:
            continue
        require(last in prices and prices[last] == ref, "mismatched reference close")
        require(split == next_split and 0 < factor < next_factor, "non-cash event needs review")
        ex = dates[dates.index(last) + 1]
        implied[ex] = ref * (1 - factor / next_factor)
    require(implied.keys() == actions.keys(), "ex-date disagreement")
    errors = [abs(implied[x] - actions[x][1]) for x in actions]
    require(max(errors) < Decimal("0.0001"), "SPY implied dividend differs by >= $0.0001")
    return {
        "events": len(errors),
        "max_abs_error_usd": str(round(max(errors), 8)),
        "ex_to_pay_days": [(actions[x][0] - x).days for x in sorted(actions)],
    }


def apple_split(paths):
    rows = [
        r
        for r in table(paths["apple_actions"])
        if len(r) == 5 and r[4] == "4-for-1 Stock Split" and "2020" in r[2]
    ]
    require(len(rows) == 1, "Apple split not found")
    first = datetime.strptime(rows[0][2], "%B %d, %Y*").date()
    prices = bars(paths["bars_aapl"], 2020)
    prior = max(d for d in prices if d < first)
    require(first in prices and prior == date(2020, 8, 28), "AAPL date mismatch")
    factors = factor_rows(paths["factor_aapl"])
    i = [r[0] for r in factors].index(prior)
    ratio = factors[i + 1][2] / factors[i][2]
    require(ratio == 4 and factors[i][3] == prices[prior], "split mismatch")
    return {
        "first_split_adjusted_session": first.isoformat(),
        "shares_after_per_before": int(ratio),
    }


def ticker_history(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        values = [(date.fromisoformat(row[0]), row[1]) for row in csv.reader(f)]

    def at(day):
        return next(t for d, t in values if d >= day).upper()

    return {str(y): at(date(y, 6, 1)) for y in (2003, 2007, 2012)}


def rates(paths, calendar_days):
    def series(path, key, field, fmt):
        result = {}
        with path.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if r[field].strip() in {"", ".", "N/A"}:
                    continue
                d = parse_date(r[key], fmt)
                require(d.year == 2019 and d not in result, "unexpected or repeated rate date")
                result[d] = Decimal(r[field])
        require(result, "no bill observations")
        return result

    treas = series(paths["bill"], "Date", "13 WEEKS BANK DISCOUNT", "%m/%d/%Y")
    fred = series(paths["fred_bill"], "observation_date", "DTB3", "%Y-%m-%d")
    joint = treas.keys() & fred.keys()
    return {
        "treasury": len(treas),
        "fred": len(fred),
        "common": len(joint),
        "unequal": sum(treas[d] != fred[d] for d in joint),
        "stock_sessions_without_treasury": sorted(map(str, calendar_days - treas.keys())),
        "treasury_only_vs_stocks": sorted(map(str, treas.keys() - calendar_days)),
    }


def japan(paths):
    with paths["jp_holidays"].open(encoding="cp932") as f:
        holidays = {
            datetime.strptime(r[0], "%Y/%m/%d").date()
            for r in csv.reader(f)
            if r and r[0].startswith("2019/")
        } & weekdays_2019()
    # Read only date labels. A factor panel is not an exchange trading calendar.
    dates = [
        date.fromisoformat(r[0].strip())
        for r in csv.reader(StringIO(one_csv(paths["jp_mom"])))
        if r and re.fullmatch("2019[0-9]{4}", r[0].strip())
    ]
    require(dates and holidays and len(dates) == len(set(dates)), "check Japanese calendar inputs")
    rows = [r for r in table(paths["jp_delist"]) if len(r) == 5 and r[0].endswith("2019")]
    require(rows and all(r[2] and r[4] for r in rows), "check JPX archive year/format")
    return {
        "delisting_rows": len(rows),
        "unique_issue_codes": len({r[2] for r in rows}),
        "factor_date_rows": len(dates),
        "weekday_national_holidays": len(holidays),
        "factor_dates_on_national_holidays": len(holidays.intersection(dates)),
    }


def monthly_vintage(path, year):
    src = one_csv(path)
    require(f"{year}07" in src.splitlines()[0], "wrong factor vintage")
    data = {}
    based = False
    for row in csv.reader(StringIO(src)):
        if [x.strip() for x in row] == ["", "Mkt-RF", "SMB", "HML", "RF"]:
            based = True
        if not row or not re.fullmatch(r"20[01]\d[01]\d", row[0].strip()):
            continue
        period = row[0].strip()
        require(based and len(row) == 5 and period not in data, "factor header or duplicate")
        data[period] = [Decimal(x.strip()) for x in row[1:]]
        require(
            not set(data[period]).intersection({Decimal("-99.99"), Decimal(-999)}), "missing factor"
        )
    require(
        set(data) == {f"{y}{m:02}" for y in range(2000, 2020) for m in range(1, 13)},
        "incomplete month grid",
    )
    return data


def revisions(first, second):
    require(first and first.keys() == second.keys(), "factor month mismatch")
    stats = {}
    for i, label in enumerate(["Mkt-RF", "SMB", "HML", "RF"]):
        delta_bp = [abs(first[t][i] - second[t][i]) * 100 for t in first]
        stats[label] = {
            "changed_months": sum(x > 0 for x in delta_bp),
            "max_abs_bp": str(max(delta_bp)),
        }
    return {"months": len(first), "components": stats}


def audit(paths):
    sessions = calendars.verify_us(calendars.sessions(paths["cal_XNYS"]))
    price = {k: bars(paths["bars_" + k], 2019) for k in ("spy", "qqq", "aapl")}
    require(all(b.keys() == sessions for b in price.values()), "2019 bar/calendar mismatch")
    nav = nav_days(paths["spy_nav"])
    require(nav == sessions, "NAV calendar mismatch")
    compare = match_distributions(
        sessions,
        price["spy"],
        distributions(paths["spy_distributions"]),
        factor_rows(paths["factor_spy"]),
    )
    ff = {y: monthly_vintage(paths[f"ff_{y}"], y) for y in (2020, 2021, 2024, 2025)}
    return {
        "us_2019": {
            "nyse_sessions": len(sessions),
            "spy_nav_days": len(nav),
            "bars": {k: len(v) for k, v in price.items()},
            "spy_dividends": compare,
            "bill_quotes": rates(paths, sessions),
        },
        "apple_split": apple_split(paths),
        "ticker_map_qqq": ticker_history(paths["qqq_map"]),
        "japan_2019": japan(paths),
        "ff_revision_2000_2019": {
            f"{a}_to_{b}": revisions(ff[a], ff[b]) for a, b in [(2020, 2021), (2024, 2025)]
        },
    }
