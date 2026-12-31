"""Read the three target rows in JPX's published historical monthly files.

Only values in the source workbook are read. No Excel engine, macros,
workbook editing or external links are used. Month-level reference statistics
are deliberately kept separate from historical opening and closing orders.
"""
import csv
from datetime import datetime, timedelta
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np
import pandas as pd
from sources import RAW, fetch

TICKERS = ["1321","1330","1306"]
FEATURES = {
    "G": ("Average Daily Trading Value (JPY)","turnover_jpy"),
    "L": ("Average Spread (bps)","quoted_bp"),
    "S": ("Average value on Best Offer (JPY)","offer_jpy"),
    "T": ("Average value on Best Bid (JPY)","bid_jpy"),
    "V": ("Average 10mil. JPY Buying execution cost (bps)","buy_10m_bp"),
    "W": ("Average 10mil. JPY selling execution cost (bps)","sell_10m_bp")
}


def inputs():
    with Path("japan_inputs.csv").open() as f:
        return list(csv.DictReader(f))


def cells(sheet,strings):
    for row in sheet.findall(".//{*}row"):
        result = {}
        for cell in row.findall("{*}c"):
            raw=cell.findtext("{*}v")
            if raw is None:
                continue
            key=re.match("^[A-Z]+",cell.attrib["r"]).group()
            result[key] = strings[int(raw)] if cell.get("t")=="s" else raw
        yield int(row.attrib["r"]),result


def read_month(path):
    month = path.stem.split("_")[1]
    with ZipFile(path) as book:
        ss = ET.fromstring(book.read("xl/sharedStrings.xml"))
        strings = ["".join(el.itertext()) for el in ss]
        sheet = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
    rows = dict(cells(sheet,strings))
    stamp = datetime(1899,12,30)+timedelta(days=int(rows[4]["C"]))
    if stamp.strftime("%Y%m")!=month or rows[6]["B"]!="Code":
        raise ValueError(f"{path}: date or code field")
    for key,(title,_) in FEATURES.items():
        clean = lambda v: "".join(v.lower().split())
        if not clean(rows[7][key]).startswith(clean(title)):
            raise ValueError(f"{path}: incorrect column {key}: {rows[7][key]}")
    records = []
    for row,fields in rows.items():
        if fields.get("B") in TICKERS:
            z = {name:float(fields[k]) for k,(_,name) in FEATURES.items()}
            if not np.isfinite(list(z.values())).all():
                raise ValueError(f"{path}: invalid data in row {row}")
            records.append(dict(month=month,ticker=fields["B"]+".T",source_row=row,
                                roundtrip_10m_bp=z["buy_10m_bp"]+z["sell_10m_bp"],**z))
    if sorted(x["ticker"] for x in records)!=sorted(s+".T" for s in TICKERS):
        raise ValueError(f"{path}: missing or repeated ETF rows")
    return records


def reference(offline=True):
    rows = []
    for field in inputs():
        fetch(field,offline)
        if field["used_for"]=="quotes":
            rows.extend(read_month(RAW/field["file"]))
    values = pd.DataFrame(rows).sort_values(["month","ticker"])
    expected = [d.strftime("%Y%m") for d in pd.period_range("2023-09","2026-03",freq="M")]
    if sorted(values.month.unique())!=expected or len(values)!=3*len(expected):
        raise ValueError("Missing or repeated JPX months")
    return values


def summarize(offers):
    rows = []
    for ticker,d in offers.groupby("ticker"):
        rows.append(dict(symbol=ticker,months=len(d),
                         median_quoted_bp=d.quoted_bp.median(),
                         median_bid_mn_jpy=d.bid_jpy.median()/1e6,
                         median_offer_mn_jpy=d.offer_jpy.median()/1e6,
                         median_turnover_mn_jpy=d.turnover_jpy.median()/1e6,
                         median_roundtrip_10m_bp=d.roundtrip_10m_bp.median(),
                         lowest_month_bp=d.roundtrip_10m_bp.min(),
                         highest_month_bp=d.roundtrip_10m_bp.max(),
                         worst_month=d.loc[d.roundtrip_10m_bp.idxmax(),"month"]))
    return pd.DataFrame(rows)


if __name__=="__main__":
    print(summarize(reference()).round(3).to_string(index=False))
