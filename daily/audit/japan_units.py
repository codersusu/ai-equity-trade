"""Read the JPX trading-unit change workbook as a historical list, not a universe."""

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from unicodedata import normalize

import xlrd

from .sources import require

FINAL = date(2018, 10, 1)
FIELDS = ["", "銘柄名", "コード", "効力発生日", "売買単位の変更日", "変更内容", "備考"]
ACTION = re.compile(r"同時に、株式(併合|分割)\((\d+(?:\.\d+)?)株→(\d+(?:\.\d+)?)株\)を実施")


@dataclass(frozen=True)
class Change:
    name: str
    effective: date
    trading: date
    old: int
    new: int
    old_for_one_new: Fraction

    @property
    def lot_ratio(self):
        return self.old_for_one_new * self.new / self.old

    @property
    def target(self):
        return (self.old, self.new) == (1000, 100)


def factor(remarks):
    # A dash has no simultaneous action recorded. Never fill a blank, unsupported
    # description or an absent issuer as a 1:1 split.
    text = normalize("NFKC", remarks).strip()
    if text == "-":
        return Fraction(1)
    m = ACTION.fullmatch(text)
    require(m, "unknown simultaneous action")
    old, new = Fraction(m[2]), Fraction(m[3])
    require(old > 0 and new > 0, "bad split quantities")
    require(old > new if m[1] == "併合" else old < new, "wrong split direction")
    return old / new


def parse(row, epoch=0):
    name, code, legal, trading, arrow, note = row
    require(name.strip() and int(code) == code and 1000 <= code <= 9999, "check identity")
    require(int(legal) == legal and int(trading) == trading, "fractional date")
    effective = xlrd.xldate_as_datetime(legal, epoch).date()
    market = xlrd.xldate_as_datetime(trading, epoch).date()
    m = re.fullmatch(r"([1-9]\d*)→([1-9]\d*)", normalize("NFKC", arrow).strip())
    require(m and m[1] != m[2], "check trading units")
    r = factor(note)
    require(market <= effective <= FINAL, "unexpected effective date")
    require((market == effective) == (r == 1), "inspect timing vs corporate action")
    return str(int(code)), Change(name, effective, market, int(m[1]), int(m[2]), r)


def changes(path):
    book = xlrd.open_workbook(filename=str(path))
    require(book.sheet_names() == ["一覧"] and book.datemode == 0, "wrong change list")
    sheet = book.sheet_by_index(0)
    require("2018年10月1日現在" in sheet.cell_value(1, 6), "wrong report version")
    require([x.strip() for x in sheet.row_values(3)] == FIELDS, "check workbook headings")
    events = {}
    for i in range(5, sheet.nrows):
        require(list(sheet.row_types(i)) == [0, 1, 2, 3, 3, 1, 1], "recheck XLS row")
        code, event = parse(sheet.row_values(i)[1:], book.datemode)
        require(code not in events, "duplicate code in trading unit list")
        events[code] = event
    require(events, "no unit changes")
    return events


def distribution(entries):
    require(entries and all(e.target for e in entries), "expect 1000 to 100 changes")
    ratios = [e.lot_ratio for e in entries]
    return {
        "cases": len(entries),
        "unknown": 0,
        "new_to_old_lot_notional_ratio": dict(Counter(map(str, ratios))),
        "unchanged": ratios.count(1),
        "lower": sum(r < 1 for r in ratios),
        "higher": sum(r > 1 for r in ratios),
        "exactly_one_tenth": ratios.count(Fraction(1, 10)),
        "legal_year": dict(Counter(str(e.effective.year) for e in entries)),
        "market_date_precedes_legal": sum(e.trading < e.effective for e in entries),
    }


def coverage(events):
    entries = list(events.values())
    dates = [e.effective for e in entries]
    target = [e for e in entries if e.target]
    return {
        "rows_and_unique_codes": len(entries),
        "effective_first_last": [min(dates).isoformat(), max(dates).isoformat()],
        "distinct_effective_dates": len(set(dates)),
        "distinct_trading_unit_dates": len({e.trading for e in entries}),
        "units": dict(Counter(f"{e.old}->{e.new}" for e in entries)),
        "legal_year": dict(Counter(str(d.year) for d in dates)),
        "market_date_precedes_legal": sum(e.trading < e.effective for e in entries),
        "1000_to_100": distribution(target),
        "all_effective_october_1": distribution([e for e in entries if e.effective == FINAL]),
    }
