"""NYSE Arca Rule 605 reports. The legacy and current files use separate definitions.

A descriptive comparison for continuous, regular-hours market orders. The 2019
definition excludes orders to be executed at a market opening or closing price.
"""

import argparse
import csv
import json
from decimal import Decimal
from pathlib import Path
from statistics import median
from zipfile import ZipFile

from pypdf import PdfReader

from .sources import MB, ROOT, digest, require

MONTHS = ("201912", "202003")
EXAMPLES = ("SPY", "QQQ", "AAPL")
MIN_ORDERS = 30  # Descriptive reporting cut only, never a strategy filter.


def read_records(lines, month):
    """Field numbers in the SEC plan are one-based. Keep signed spreads."""
    result = {}
    for line in lines:
        r = line.decode("latin-1").rstrip("\r\n").split("|")
        require(len(r) == 26 and r[:3] == ["P", "PARCAX", month], "old 605 layout or venue")
        # Market orders (field 5) and 100-499 shares (field 6).
        if r[4:6] != ["11", "21"]:
            continue
        symbol = r[3]
        require(symbol and symbol not in result, "blank or duplicate symbol")
        orders, submitted, cancelled, here, away = map(int, r[6:11])
        done = here + away
        require(
            orders > 0
            and min(cancelled, here, away) >= 0
            and 100 * orders <= submitted <= 499 * orders
            and submitted == done + cancelled
            and done == sum(map(int, r[11:16]))
            and done == sum(int(r[j] or 0) for j in (18, 21, 23)),
            f"605 order/share reconciliation failed for {symbol}",
        )
        # Field 17 is realized spread. Field 18 is the full effective spread in USD.
        spread = Decimal(r[17]) if done else None
        require(spread is None or spread.is_finite(), "invalid effective spread")
        result[symbol] = (orders, spread)
    require(result, "no market orders in the expected size bucket")
    return result


def read_month(path, month):
    with ZipFile(path) as z:
        require(z.namelist() == [f"PARCAX{month}.txt"], "unexpected Arca file")
        info = z.infolist()[0]
        require(info.file_size < 24 * MB, "oversize Rule 605 file")
        with z.open(info) as lines:
            return read_records(lines, month)


def audit(paths):
    data = {m: read_month(paths[f"arca_{m}"], m) for m in MONTHS}
    shown = {
        m: {s: p for s, (n, p) in d.items() if n >= MIN_ORDERS and p is not None}
        for m, d in data.items()
    }
    a, b = MONTHS
    common = shown[a].keys() & shown[b].keys()
    require(common.issuperset(EXAMPLES), "missing Arca comparison")
    return {
        "venue": "PARCAX",
        "order_type": "11",
        "size_bucket": "21",
        "min_orders_per_month": MIN_ORDERS,
        "matched_symbols_not_issuer_ids": len(common),
        "wider_second_month": sum(shown[b][s] > shown[a][s] for s in common),
        "by_month": {
            m: {
                "symbols": len(data[m]),
                "above_or_at_cut_with_executions": len(shown[m]),
                "matched_median_full_effective_spread_usd": str(
                    median(shown[m][s] for s in common)
                ),
                "examples": {
                    s: {
                        "covered_orders": data[m][s][0],
                        "full_effective_spread_usd": str(shown[m][s]),
                        "half_effective_spread_usd": str(shown[m][s] / 2),
                    }
                    for s in EXAMPLES
                },
            }
            for m in MONTHS
        },
    }


MODERN = ("202608", "202609", "202610", "202611")
TIERS = {"0": "Under $250", "250": "$250 - $1K", "1000": "$1K - $5K"}


def modern_summary(directory, month):
    """Check the three smallest US-dollar buckets against the PDF summary."""
    path = directory / f"ARCX{month}"
    text = PdfReader(path.with_suffix(".pdf")).pages[0].extract_text().splitlines()
    require("Reporting Entity: ARCX" in text and f"Month: {month[4:]}/2026" in text, "wrong PDF")
    output = {}
    seen = set()
    with path.with_suffix(".csv").open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            require(
                (r["DsgntParticipant"], r["RprtEntityCd"], r["RptDate"]) == ("P", "ARCX", month),
                "bad 605 month or center",
            )
            flag, bucket, kind = r["Sp500"], r["OrderSize"], r["OrderType"]
            key = (flag, bucket, kind)
            require(key not in seen and flag in {"Y", "N"}, "summary flags or duplicate")
            seen.add(key)
            if bucket not in TIERS or kind != "M":
                continue
            prefix = f"{flag} {TIERS[bucket]} M "
            block = [s[len(prefix) :].split() for s in text if s.startswith(prefix)]
            # In the revised schema a fraction of 0.0001 means one basis point.
            full_bp = Decimal(r["AvgEffctvSprdPct"]) * 10000
            require(
                len(block) == 1
                and block[0][6].endswith("%")
                and Decimal(block[0][6][:-1]) * 100 == full_bp,
                "PDF/CSV average percentage effective spread mismatch",
            )
            output[f"{flag}_{bucket}"] = {
                "effective_full_bp": str(full_bp),
                "midpoint_usd": r["ExctdOrderMidPtAvg"],
            }
    require(len(output) == 6, "missing small market-order cells")
    return output


def examples_odd(lines):
    header = next(lines).decode("ascii").rstrip("\r\n").split("|")
    require(len(set(header)) == len(header), "duplicate header")
    orders = {}
    for line in lines:
        # Only the three fixed examples from the legacy report. Do not retain other rows.
        if not line.startswith(
            (b"P|ARCX|202611|SPY|", b"P|ARCX|202611|QQQ|", b"P|ARCX|202611|AAPL|")
        ):
            continue
        r = dict(zip(header, line.decode("ascii").rstrip("\r\n").split("|"), strict=True))
        if (r["OrderType"], r["OrderSize"], r["LotSizeFlag"]) != ("MXXNN", "250", "ODD"):
            continue
        s = r["Symbol"]
        n, shares, here, away, cancelled = [
            Decimal(r[k])
            for k in (
                "CvrdOrderCnt",
                "CvrdOrderQty",
                "CvrdOrderExctdQty",
                "CvrdOrderExctdAwayQty",
                "CvrdOrderCnclQty",
            )
        ]
        require(
            s not in orders
            and n > 0
            and shares >= n
            and shares == here + away + cancelled
            and here + away > 0,
            "odd lots",
        )
        orders[s] = {
            "covered_orders": str(n),
            "shares_per_order": str(round(shares / n, 3)),
            "full_bp": str(Decimal(r["AvgEffctvSprdPct"]) * 10000),
        }
    require(set(orders) == set(EXAMPLES), "odd-lot examples incomplete")
    return orders


def authorized_local(directory):
    """Local only. No raw filings or generated numeric extracts are redistributed."""
    manifest = json.loads((ROOT / "evidence" / "execution_sources.json").read_bytes())
    for name, item in manifest.items():
        path = directory / name
        require(
            Path(name).name == name
            and path.is_file()
            and path.stat().st_size == item["bytes"]
            and digest(path) == item["sha256"],
            f"{name} missing or changed. Check for restatements.",
        )
    legacy = audit({f"arca_{m}": directory / f"PARCAX{m}.zip" for m in MONTHS})
    current = {m: modern_summary(directory, m) for m in MODERN}
    with ZipFile(directory / "ARCX202611.zip") as z:
        require(
            z.namelist() == ["ARCX202611.txt"] and z.infolist()[0].file_size < 160 * MB,
            "unexpected 605 file",
        )
        with z.open(z.infolist()[0]) as lines:
            odd = examples_odd(lines)
    return {"legacy": legacy, "current_small_orders": current, "nov_2026_odd_lot_examples": odd}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Local checks on authorized Rule 605 downloads. No network."
    )
    parser.add_argument("directory", type=Path)
    try:
        print(json.dumps(authorized_local(parser.parse_args().directory), indent=2))
    except (OSError, ValueError, KeyError) as err:
        parser.exit(1, f"Check stopped. {err}\n")
