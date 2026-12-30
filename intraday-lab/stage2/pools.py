"""Fixed ETF roster. No P&L filters, substitutions, or leveraged funds."""
import argparse
import hashlib
import time
import pandas as pd

from inputs import CACHE, HOME, OLD, RAW, PARENT, read_url, records, sources

GROUPS = {
    "core": "SPY QQQ IWM".split(),
    "sector": "XLB XLE XLF XLI XLK XLP XLU XLV XLY".split(),
    "style": "DIA MDY RSP IWF IWD IWO IWN VTI USMV".split(),
    "industry": "SMH XBI KRE XRT ITB XOP IYR XME IYT".split(),
    "overseas": "EFA EEM EWJ FXI EWG EWZ EWA EWC EWU".split(),
    "reference": ["TLT", "GLD"],
}
EQUITY = [s for group, names in GROUPS.items() if group != "reference" for s in names]
FUNDS = EQUITY + GROUPS["reference"]
assert len(set(FUNDS)) == len(FUNDS) == 41


def daily(symbol):
    name = symbol+"_1d.json"
    path = (OLD if (OLD/name).exists() else RAW)/name
    return sources.yahoo(path).loc["2014-11-01":"2026-03-31"]


def digest(frame):
    payload = frame.to_csv(float_format="%.8f", lineterminator="\n",
                           date_format="%Y-%m-%d")
    return hashlib.sha256(payload.encode()).hexdigest()


def all_daily(download=False):
    data = {}
    manifest = HOME/"etf_inputs.csv"
    pinned = {r["symbol"]: r for r in records(manifest)} if manifest.exists() else {}
    parent = {r["file"]: r for r in records(PARENT/"inputs.csv")}
    rows = []
    for group, symbols in GROUPS.items():
        for symbol in symbols:
            file = symbol+"_1d.json"
            url = parent[file]["url"] if file in parent else (
                f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
                "?period1=1414800000&period2=1775088000&interval=1d&events=div%2Csplits")
            if not (OLD/file).exists() and not (RAW/file).exists():
                if not download:
                    raise FileNotFoundError(file)
                RAW.mkdir(exist_ok=True, parents=True)
                (RAW/file).write_bytes(read_url(url).getbuffer())
                time.sleep(.65)
            frame = daily(symbol)
            row = dict(symbol=symbol, group=group, start=str(frame.index[0].date()),
                       end=str(frame.index[-1].date()), days=len(frame),
                       distributions=int(frame.dividend.ne(0).sum()),
                       splits=int(frame.split.ne(1).sum()), sha256=digest(frame), url=url)
            if pinned and (symbol not in pinned or row["sha256"] != pinned[symbol]["sha256"]
                           or group != pinned[symbol]["group"] or url != pinned[symbol]["url"]):
                raise ValueError(f"{symbol} daily series or metadata changed")
            data[symbol] = frame
            rows.append(row)
            if download:
                print(symbol, len(frame), int(frame.split.ne(1).sum()), flush=True)
    if not pinned:
        pd.DataFrame(rows).to_csv(CACHE/"etf_inputs.csv", index=False)
    return data


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--download", action="store_true")
    all_daily(cli.parse_args().download)
