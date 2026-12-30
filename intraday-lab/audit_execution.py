"""Recompute the SEC Rule 605 evidence using column numbers and Decimal.

Standard library only. Run after checking the six monthly inputs. Field
numbers follow the appendix to SEC release 34-103939. The review uses the
published rounded aggregates and the raw records, not execution_data.py.
"""
from collections import defaultdict
import csv
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

RAW = Path(".cache/raw")
TYPES = {b"MXXNN": "market", b"LYNNN": "marketable_limit",
         b"LNNNN": "executable_passive", b"LNYNN": "midpoint_or_better"}


def collect(infile, groups, names):
    header = next(infile).decode("utf-8-sig").strip().split("|")
    if len(header) != 55 or header[31] != "ExctdOrderMidPtAvg" or header[51] != "FilledOrderCnt":
        raise ValueError("Check Rule 605 schema")
    for line in infile:
        front = line.split(b"|", 7)
        if front[3] not in names or front[4] not in (b"ODD", b"ROUND") or front[6] not in TYPES:
            continue
        if front[5] not in {b"1000", b"5000", b"10000", b"20000"}:
            continue
        key = front[3].decode(), front[5].decode(), TYPES[front[6]]
        groups[key].append(line.strip().decode().split("|"))


def compute(rows):
    def total(n):
        return sum(Decimal(q[n-1] or "0") for q in rows)
    # 12 = receiving venue, 13 = other venues.
    done = total(12) + total(13)
    yield "orders", total(8)
    yield "shares", total(10)
    yield "executed_shares", done
    yield "executed_shares_pct", done * 100 / total(10)
    yield "cancelled_shares_pct", total(11) * 100 / total(10)
    if rows[0][6] in ("LNNNN", "LNYNN") and any(z[51] for z in rows):
        yield "any_fill_orders_pct", total(52) * 100 / total(8)
    if done:
        yield "executed_lt10ms_pct", (total(14)+total(15)+total(16)) * 100 / done
        if any(z[41] for z in rows):
            yield "outside_quote_pct", total(42) * 100 / done
    for field, column in [(33,"approx_quoted_bp"), (34,"approx_effective_bp"), (35,"effective_bp")]:
        num = den = Decimal(0)
        for z in rows:
            size = Decimal(z[11] or "0") + Decimal(z[12] or "0")
            if not z[field-1] or not size:
                continue
            den += size
            value = Decimal(z[field-1]) * 10000
            num += size * (value if field == 35 else value / Decimal(z[31]))
        if den:
            yield column, num / den


def audit():
    with open("results/execution_605.csv", encoding="utf-8") as file:
        published = {(x["Symbol"],x["OrderSize"],x["type"]):x for x in csv.DictReader(file)}
    with open("stocks.csv", encoding="utf-8") as file:
        names = {x["symbol"].encode() for x in csv.DictReader(file)} | {b"SPY",b"QQQ",b"IWM"}
    groups = defaultdict(list)
    for m in ["08","09","10"]:
        with (RAW/f"cit{m}.txt").open("rb") as f:
            collect(f, groups, names)
        with ZipFile(RAW/f"nite{m}.zip") as arch:
            with arch.open(f"NITE2026{m}.txt") as f:
                collect(f, groups, names)
    if groups.keys() != published.keys() or len(groups) != 68*4*4:
        raise ValueError("Inconsistent Rule 605 coverage")
    count = 0
    for key, rows in groups.items():
        record = published[key]
        compared = dict(compute(rows))
        for field in set(record)-{"Symbol","OrderSize","type"}:
            if not record[field] and field not in compared:
                continue
            if (not record[field] or field not in compared
                    or abs(compared[field]-Decimal(record[field])) > Decimal(".00000051")):
                raise ValueError(key, field, record[field], compared.get(field))
            count += 1
    print("Rule 605 fixed-column audit:", len(groups), "groups and", count, "values matched.")


if __name__ == "__main__":
    audit()
