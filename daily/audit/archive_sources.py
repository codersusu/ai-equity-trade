"""Frozen path revisions and SEC windows used solely for close-price diagnostics."""

import json
import re
from pathlib import Path

PLAN = Path(__file__).resolve().parents[1] / "spec" / "vintage_prices.json"
HISTORY = json.loads(PLAN.read_bytes())["path_histories"]
VINTAGES = {
    "daily/qqq.zip": "qqq",
    "daily/spy.zip": "spy",
    "daily/aapl.zip": "aapl",
    "factor_files/qqq.csv": "factor",
    "map_files/qqq.csv": "map",
}
GITHUB = "https://raw.githubusercontent.com/QuantConnect/Lean"
BASE = "https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data"


def snapshots():
    records = {}
    for path, tag in VINTAGES.items():
        for sha in HISTORY[path]["revisions_descending"]:
            if not re.fullmatch("[a-f0-9]{40}", sha):
                raise ValueError("invalid version")
            key = f"sample_{tag}_{sha[:9]}"
            if key in records:
                raise ValueError("ambiguous sample version")
            records[key] = f"{GITHUB}/{sha}/Data/equity/usa/{path}"
    return records


def extra_cns():
    return {
        **{
            f"old_{y}q{q}": f"{BASE}/cnsp_sec_fails_{y}q{q}.zip"
            for y in range(2005, 2010)
            for q in range(1, 5)
            if (y, q) <= (2009, 2)
        },
        **{
            f"old_{y}{m:02d}{part}": f"{BASE}/cnsfails{y}{m:02d}{part}.zip"
            for y in range(2009, 2012)
            for m in range(1, 13)
            for part in "ab"
            if (2009, 7) <= (y, m) <= (2011, 2)
        },
    }
