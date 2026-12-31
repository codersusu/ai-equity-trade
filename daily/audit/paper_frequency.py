"""Pair displayed estimates from the accepted version of Clare et al. (2013).

See RESEARCH.md for attribution, reuse, version and caveats. This offline reader
never constructs a return path or copies the paper into project outputs.
"""

import argparse
import json
import re
from decimal import Decimal as D
from pathlib import Path
from statistics import median

from pypdf import PdfReader

from .sources import ROOT, digest, require

DOI = "10.1057/jam.2013.11"
SHA = "3cbf8b83ba4956599ffdead775b5ff11366f00acc78270dcf08f814ccf29c502"
SUMMARY = ROOT / "evidence" / "paper_frequency.json"
METRICS = ("annual_return_pp", "annual_volatility_pp", "sharpe")
LABELS = ("Annualized Return(%)", "Annualized Volatility(%)", "Sharpe Ratio")
DAYS = ("25", "50", "100", "150", "200", "250", "300", "350", "400", "450")
MONTHS = tuple(str(i) for i in range(4, 21, 2))


def extract(lines, names):
    require(len(names) == len(set(names)) and names and len(lines) == 3, "labels")
    numbers = []
    for label, row in zip(LABELS, lines):
        require(row.startswith(label + " "), "metric order")
        values = row.removeprefix(label).split()
        require(
            len(values) == len(names) and all(re.fullmatch(r"-?\d+\.\d\d", s) for s in values),
            "number of displayed values or precision",
        )
        numbers.append(tuple(D(x) for x in values))
    return dict(zip(names, zip(*numbers)))


def page(reader, i):
    lines = [
        " ".join(t.split()) for t in reader.pages[i + 13].extract_text().splitlines() if t.strip()
    ]
    require(
        lines[:2] == [str(i + 13), f"Table {i}"] and len(lines) == (17 if i == 3 else 22),
        "table layout",
    )
    period = "January 1952" if i == 3 else "July 1988"
    require(
        "S&P 500" in lines[2]
        and lines[2].endswith(period + " to June 2011")
        and ("End-of-Month" in lines[2]) == (i != 1),
        "table dates or interval",
    )
    require(lines[3] == "A. Buy-and-Hold", "passive context")
    data = {"passive": extract(lines[4:7], ["passive"])["passive"]}
    for j in range(7, len(lines), 5):
        panel, axis = lines[j : j + 2]
        require(panel.endswith("(0.2% Transactions Cost)"), "cost assumption")
        letter = panel[0]
        if i == 3:
            label = "daily_input" if letter == "B" else "monthly_input"
            unit = "days" if letter == "B" else "months"
            require("Moving Average Calculated" in panel, "method")
        else:
            label = {"B": "moving_average", "C": "crossover", "D": "breakout"}[letter]
            unit = "days/days" if letter == "C" else "days"
            require(label.replace("_", " ") in panel.lower(), "method")
        header, sep, names = axis.partition(f"Length ({unit}) ")
        fields = tuple(names.split())
        require(sep and header and label not in data, "length header")
        if label == "crossover":
            require(len(fields) == 11 and all(re.fullmatch(r"\d+/\d+", w) for w in fields), "pairs")
        else:
            require(
                fields == (MONTHS if unit == "months" else ("10", *DAYS) if i == 1 else DAYS),
                "window units or order",
            )
        data[label] = extract(lines[j + 2 : j + 5], fields)
    return data


def comparison(daily, monthly):
    """Match parameter labels. Preserve ties at printed precision."""
    require(monthly and monthly.keys() <= daily.keys(), "unmatched end-of-month label")
    out = {"n": len(monthly), "only_daily": sorted(daily.keys() - monthly.keys())}
    for i, metric in enumerate(METRICS):
        values = [row[i] - daily[length][i] for length, row in monthly.items()]
        out[metric] = {
            "monthly_above": sum(x > 0 for x in values),
            "equal": values.count(0),
            "monthly_below": sum(x < 0 for x in values),
            "delta_min_median_max": [float(x) for x in (min(values), median(values), max(values))],
        }
    return out


def contrast(x, y):
    return {k: float(a - b) for k, a, b in zip(METRICS, x, y, strict=True)}


def audit(path):
    require(digest(path) == SHA, "provide the original accepted version from City Research Online")
    reader = PdfReader(path)
    require(len(reader.pages) == 20 and DOI in reader.pages[0].extract_text(), "paper changed")
    day, month, long = (page(reader, i) for i in [1, 2, 3])
    require(day["passive"] == month["passive"], "passive row differs")
    methods = {k: comparison(day[k], month[k]) for k in ("moving_average", "crossover", "breakout")}
    return {
        "doi": DOI,
        "file_sha256": SHA,
        "scope": "After reading the paper. Descriptive paired differences at printed precision. No raw data replication, sampling tests, trading or selection.",
        "same_input_length_monthly_minus_daily_tables_2_1": methods,
        "moving_average_200_days_monthly_minus_daily": contrast(
            month["moving_average"]["200"], day["moving_average"]["200"]
        ),
        "table_2_450_minus_200_days": contrast(
            month["moving_average"]["450"], month["moving_average"]["200"]
        ),
        "table_3_10_months_minus_passive": contrast(long["monthly_input"]["10"], long["passive"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("accepted_version", type=Path)
    result = audit(parser.parse_args().accepted_version)
    require(result == json.loads(SUMMARY.read_bytes()), "literature comparison changed")
    print("Verified 31 same-length pairs in Tables 1–2 and the 10-month comparison in Table 3.")


if __name__ == "__main__":
    main()
