"""Measure execution proxies from monthly SEC Rule 605(a)(1) detailed files.

Statistics describe groups of covered orders. They are never joined to the
return history as if they were quotes at decision or execution timestamps.
"""
from pathlib import Path
import zipfile

import numpy as np
import pandas as pd

RAW = Path(".cache/raw")
OUT = Path("results")
COLUMNS = """RprtEntityCd RptDate Symbol LotSizeFlag OrderSize OrderType
CvrdOrderCnt CvrdOrderQty CvrdOrderCnclQty CvrdOrderExctdQty CvrdOrderExctdAwayQty
CvrdOrderQtyto100microsec CvrdOrderQtyto1millisec CvrdOrderQtyto10millisec
ExctdOrderMidPtAvg ExctdOrderAvgQuotSprd AvgEffctvSprd AvgEffctvSprdPct
ExctdOrderOutQuotQty FilledOrderCnt""".split()
KINDS = {"MXXNN": "market", "LYNNN": "marketable_limit",
         "LNNNN": "executable_passive", "LNYNN": "midpoint_or_better"}
ETFS = ["SPY", "IWM", "QQQ"]


def read_files(symbols):
    pieces = []
    for month in ["08", "09", "10"]:
        for firm, name in [("NITE", "nite" + month + ".zip"),
                           ("CDRG", "cit" + month + ".txt")]:
            def parse(src, firm=firm, month=month):
                data = pd.read_csv(src, sep="|", usecols=COLUMNS, encoding="utf-8-sig",
                                   low_memory=False)
                assert data.RprtEntityCd.eq(firm).all()
                assert data.RptDate.eq(int("2026" + month)).all()
                keep = (data.Symbol.isin(symbols) & data.OrderType.isin(KINDS)
                        & data.OrderSize.isin([1000, 5000, 10000, 20000])
                        & data.LotSizeFlag.isin(["ODD", "ROUND"]))
                return data[keep].copy()
            if name.endswith(".zip"):
                with zipfile.ZipFile(RAW / name) as pack:
                    with pack.open(f"NITE2026{month}.txt") as src:
                        pieces.append(parse(src))
            else:
                pieces.append(parse(RAW / name))
    df = pd.concat(pieces, ignore_index=True)
    assert not df.duplicated(COLUMNS[:6]).any()
    df["type"] = df.OrderType.map(KINDS)
    df["done"] = df.CvrdOrderExctdQty + df.CvrdOrderExctdAwayQty
    df["fast"] = (df.CvrdOrderQtyto100microsec + df.CvrdOrderQtyto1millisec
                  + df.CvrdOrderQtyto10millisec)
    return df


def summarize(g):
    qty, executed = g.CvrdOrderQty.sum(), g.done.sum()
    def weighted(col):
        m = col.notna() & g.done.gt(0)
        return np.average(col[m], weights=g.done[m]) if m.any() else np.nan
    def pct(a, b):
        return 100 * a / b if b > 0 else np.nan
    passive = g.OrderType.isin(["LNNNN", "LNYNN"]).all()
    return pd.Series(dict(
        orders=g.CvrdOrderCnt.sum(), shares=qty, executed_shares=executed,
        executed_shares_pct=pct(executed, qty),
        cancelled_shares_pct=pct(g.CvrdOrderCnclQty.sum(), qty),
        executed_lt10ms_pct=pct(g.fast.sum(), executed),
        outside_quote_pct=pct(g.ExctdOrderOutQuotQty.sum(min_count=1), executed),
        any_fill_orders_pct=pct(g.FilledOrderCnt.sum(min_count=1),
                                g.CvrdOrderCnt.sum()) if passive else np.nan,
        approx_quoted_bp=1e4 * weighted(g.ExctdOrderAvgQuotSprd / g.ExctdOrderMidPtAvg),
        effective_bp=1e4 * weighted(g.AvgEffctvSprdPct),
        approx_effective_bp=1e4 * weighted(g.AvgEffctvSprd / g.ExctdOrderMidPtAvg),
    ))


def report(symbols):
    df = read_files(symbols)
    OUT.mkdir(exist_ok=True)
    for name, keys, data in [
        ("execution_605", ["Symbol", "OrderSize", "type"], df),
        ("execution_605_venues", ["Symbol", "OrderSize", "type", "RptDate",
                                  "RprtEntityCd", "LotSizeFlag"], df[df.Symbol.isin(ETFS)]),
    ]:
        out = data.groupby(keys).apply(summarize, include_groups=False)
        out.to_csv(OUT / f"{name}.csv", float_format="%.6f")


if __name__ == "__main__":
    report(ETFS + pd.read_csv("stocks.csv").symbol.tolist())
