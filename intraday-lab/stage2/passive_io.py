"""Verify original Form N-PORT filings for three US index funds.

Discovery is by series ID. Filing versions, titles and portfolio line
numbers can be checked against the public XML. No raw filings, security
identification numbers or fund portfolios are republished.
"""
import argparse
import gzip
import hashlib
import re
import time
from xml.etree import ElementTree as XML

import pandas as pd

from inputs import CACHE, HOME, read_url, sp_inputs

SERIES = {"IVV": "S000004310", "IJH": "S000004307", "IJR": "S000004313"}
DEST = CACHE/"nport"
PIN = HOME/"fund_inputs.csv"
STAMP = pd.date_range("2019-09-30", "2026-03-31", freq="QE").strftime("%Y-%m-%d")
KEYS = ["source_row", "side", "symbol"]


def source():
    s = pd.read_csv(HOME/"fund_sources.csv", dtype=str, keep_default_na=False)
    assert s.accession.is_unique and s.accession.str.fullmatch(r"\d{10}-\d{2}-\d{6}").all()
    assert s.url.eq("https://www.sec.gov/Archives/edgar/data/1100663/"+
                    s.accession.str.replace("-", "")+"/primary_doc.xml").all()
    assert s.fund.map(SERIES).eq(s.series).all() and s.period.lt(s.filed).all()
    first = s[s.form.eq("NPORT-P")]
    extra = s[s.form.eq("NPORT-P/A")]
    assert len(first) == 81 and len(extra) == 1 and len(s) == 82
    assert extra[["fund", "period"]].values.tolist() == [["IVV", "2025-09-30"]]
    for k in SERIES:
        actual = first.loc[first.fund.eq(k), "period"].to_list()
        # Two funds used the last trading day (Fri Dec 30) rather than Sat Dec 31.
        assert actual == [d if k == "IVV" or d != "2022-12-31" else "2022-12-30" for d in STAMP]
    return s


def parse(blob, r, *, expected_cik=1100663):
    # Fixed EDGAR tree and filing type. repPdEnd denotes the fiscal year
    # end; the dated holdings in this form apply to repPdDate instead.
    if b"<!DOCTYPE" in blob or b"<!ENTITY" in blob:
        raise ValueError("Unexpected XML declaration")
    root = XML.fromstring(blob)
    for elem in root.iter():
        elem.tag = elem.tag.rsplit("}", 1)[-1]
    meta = root.find("./formData/genInfo")
    assert root.findtext("./headerData/submissionType") == r.form
    assert meta.findtext("seriesId") == r.series
    assert int(meta.findtext("regCik")) == expected_cik
    assert meta.findtext("repPdDate") == r.period
    assets = float(root.findtext("./formData/fundInfo/netAssets"))
    rows = []
    issues = root.findall("./formData/invstOrSecs/invstOrSec")
    for line, x in enumerate(issues, 1):
        if x.findtext("assetCat") != "EC":
            continue
        if x.findtext("payoffProfile") != "Long" or x.findtext("units") != "NS" or x.findtext("curCd") != "USD":
            raise ValueError(f"{r.accession} position {line} not long USD shares")
        shares, usd = float(x.findtext("balance")), float(x.findtext("valUSD"))
        tag = x.find("identifiers/isin")
        code = tag.attrib.get("value", "") if tag is not None else ""
        if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", code):
            code = ""
        local_code = (x.findtext("cusip") or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{9}", local_code) or len(set(local_code)) <= 1:
            local_code = ""
        rows.append(dict(fund=r.fund, period=r.period, form=r.form, line=line, name=x.findtext("name"),
                         title=x.findtext("title"), security=code, domestic=local_code, shares=shares, usd=usd))
    df = pd.DataFrame(rows)
    assert assets > 0 and len(df) >= 300 and df.shares.ge(0).all()
    meta_row = dict(fund=r.fund, period=r.period, form=r.form, accession=r.accession,
               sha256=hashlib.sha256(blob).hexdigest(), bytes=len(blob), rows=len(issues),
               equity=len(df), no_id=int(df.security.eq("").sum()),
               delta_nav_pct=100*(df.usd.sum()/assets-1))
    df["period"] = df.period.replace("2022-12-30", "2022-12-31")
    return df, meta_row


def read_book(download=False, partial=False):
    pin = pd.read_csv(PIN) if PIN.exists() else None
    DEST.mkdir(parents=True, exist_ok=True)
    records, checks = [], []
    for r in source().itertuples():
        p = DEST/(r.accession+".xml.gz")
        if not p.exists():
            if partial:
                continue
            if not download:
                raise FileNotFoundError(p)
            data = read_url(r.url).getvalue()
            if pin is not None:
                h = pin.set_index("accession").at[r.accession, "sha256"]
                if hashlib.sha256(data).hexdigest() != h:
                    raise ValueError(r.accession+" changed")
            p.write_bytes(gzip.compress(data, mtime=0))
            time.sleep(.7)
        frame, row = parse(gzip.decompress(p.read_bytes()), r)
        checks.append(row)
        records.append(frame)
    df = pd.DataFrame(checks)
    if not partial:
        if pin is not None:
            pd.testing.assert_frame_equal(df, pin)
        else:
            df.to_csv(DEST/PIN.name, index=False)
        print(len(df), "index fund files,", df.equity.sum(), "equity positions")
    return pd.concat(records, ignore_index=True)


def event_spans():
    x = pd.read_csv(HOME/"index_inputs.csv", keep_default_na=False)
    selected = x[x.flow_date.gt(STAMP[0]) & x.flow_date.le(STAMP[-1])].copy()
    assert len(selected) == 170 and not selected.duplicated(KEYS).any()
    path = sp_inputs()[0]
    members = pd.read_csv(path, keep_default_na=False).rename(columns={"ticker": "symbol"})
    joined = selected.merge(members, how="left", on="symbol")
    f = joined[joined.start_date.le(joined.effective_open)
            & (joined.end_date.eq("") | joined.end_date.ge(joined.flow_date))].copy()
    assert len(f) == len(selected) and not f.duplicated(KEYS).any()
    pos = STAMP.searchsorted(f.flow_date, side="left")
    f["before"], f["after"] = STAMP[pos-1], STAMP[pos]
    assert f.before.lt(f.flow_date).all() and f.after.ge(f.flow_date).all()
    return f[KEYS+["flow_date", "company", "before", "after"]].reset_index(drop=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--download", action="store_true")
    read_book(cli.parse_args().download)
