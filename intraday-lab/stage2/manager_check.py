"""Sensitivity of the post-event inventory proxy to its fund family.

Each portfolio series counts once even if it has several share classes.
The event list, price reference and liquidity denominator stay fixed.
"""
import argparse
import gzip
import hashlib
from pathlib import Path
import time

import numpy as np
import pandas as pd

from inputs import HOME, read_url
from passive_io import DEST, KEYS, parse, read_book
from scoring import OUT, publish

FAMILIES = {"iShares": ("IVV", "IJH", "IJR"),
            "State_Street": ("SPYM", "SPMD", "SPSM"),
            "Vanguard": ("VOO", "IVOO", "VIOO")}
SERIES = {"SPYM": (1064642, "S000006983"), "SPMD": (1064642, "S000006986"),
          "SPSM": (1064642, "S000041317"), "VOO": (36405, "S000002839"),
          "IVOO": (891190, "S000030014"), "VIOO": (891190, "S000030017")}
PIN = HOME/"manager_inputs.csv"
QUARTER = pd.date_range("2020-03-31", "2026-03-31", freq="QE").strftime("%Y-%m-%d")
SHIFTED = pd.date_range("2020-02-29", "2026-05-31", freq="3ME").strftime("%Y-%m-%d")


def load(download=False):
    s = pd.read_csv(HOME/"manager_sources.csv")
    pin = pd.read_csv(PIN).set_index("accession") if PIN.exists() else None
    assert len(s) == 153 and s.accession.str.fullmatch(r"\d{10}-\d{2}-\d{6}").all()
    assert s.accession.is_unique and s.period.lt(s.filed).all() and s.form.eq("NPORT-P").all()
    for k in SERIES:
        days = SHIFTED if k in ["IVOO", "VIOO"] else QUARTER
        assert list(s.loc[s.fund.eq(k), "period"].unique()) == list(days)
    checks, blocks = [], {}
    DEST.mkdir(parents=True, exist_ok=True)
    for r in s.itertuples():
        assert SERIES[r.fund] == (r.cik, r.series)
        assert r.url == (f"https://www.sec.gov/Archives/edgar/data/{r.cik}/"+
                         r.accession.replace("-", "")+"/primary_doc.xml")
        path = DEST/(r.accession+".xml.gz")
        if not path.exists():
            if not download:
                raise FileNotFoundError(path)
            body = read_url(r.url).getvalue()
            if pin is not None and hashlib.sha256(body).hexdigest() != pin.at[r.accession, "sha256"]:
                raise ValueError(f"{r.accession} changed")
            path.write_bytes(gzip.compress(body, mtime=0))
            time.sleep(.7)
        data, mark = parse(gzip.decompress(path.read_bytes()), r, expected_cik=r.cik)
        key = (r.fund, r.period)
        mark["counted"] = int(key not in blocks)
        if key in blocks:
            assert key == ("VIOO", "2020-05-31")
            pd.testing.assert_frame_equal(data, blocks[key], check_exact=True)
        else:
            blocks[key] = data
        checks.append(mark)
    rows = pd.DataFrame(checks)
    if pin is not None:
        pd.testing.assert_frame_equal(rows, pd.read_csv(PIN))
    else:
        rows.to_csv(DEST/PIN.name, index=False)
    print("Other managers:", len(rows), "filings,", len(blocks), "unique holdings reports")
    return pd.concat(blocks.values(), ignore_index=True)


def dates(fund, day):
    periods = SHIFTED if fund in ("IVOO", "VIOO") else QUARTER
    n = periods.searchsorted(day, side="left")
    if n == 0 or n == len(periods):
        raise ValueError(f"Uncovered report period: {fund} {day}")
    return periods[n-1], periods[n]


def crosswalk(data):
    # Only use a local security identifier as a fallback if the other
    # statement had no ISIN. Never override two different populated IDs.
    def amounts(field, d):
        return d[d[field].ne("")].groupby(
            ["fund", "period", field], sort=False).shares.sum().to_dict()
    main = amounts("security", data)
    local = amounts("domestic", data[data.security.eq("")])
    def lookup(fund, date, symbol):
        if not symbol.security:
            return np.nan, 0
        base = main.get((fund, date, symbol.security))
        secondary = local.get((fund, date, symbol.domestic))
        if base is not None:
            return base, 0
        if secondary is not None:
            return secondary, 1
        return 0., 0
    return lookup


def manager_inventory(own, other, source):
    links = pd.read_csv(HOME/"fund_links.csv", keep_default_na=False).set_index(KEYS)
    book = own[own.form.eq("NPORT-P")]
    lines = book.set_index(["fund", "period", "line"], verify_integrity=True)
    lookup = crosswalk(pd.concat([book, other], ignore_index=True))
    output = []
    for r in source.itertuples():
        link = links.loc[(r.source_row, r.side, r.symbol)]
        instrument = lines.loc[(link.link_fund, link.link_period, link.position)]
        assert instrument.title == link.title and instrument.security
        side = 1 if r.side == "add" else -1
        left, right = dates("IVV", r.date)
        assert left == r.prior and right == r.end
        item = dict(date=r.date, source_row=r.source_row, symbol=r.symbol, side=r.side,
                    window=r.window, first=left, last=right, priced=r.priced)
        item["vanguard_first"], item["vanguard_last"] = dates("IVOO", r.date)
        px = instrument.usd/instrument.shares if r.priced else np.nan
        keys = []
        for label, funds in FAMILIES.items():
            value, support, fallback = 0., 0, 0
            for fund in funds:
                before, after = dates(fund, r.date)
                a, ca = lookup(fund, before, instrument)
                b, cb = lookup(fund, after, instrument)
                support += int(a > 0 or b > 0)
                fallback += ca+cb
                value += side*(b-a)
            item[label+"_funds"] = support
            item[label+"_fallback"] = fallback
            item[label+"_usd"] = value*px if support else np.nan
            keys.append(item[label+"_usd"])
        np.testing.assert_allclose(keys[0], r.net_usd, rtol=2e-10, atol=.0001, equal_nan=True)
        item["aligned_usd"] = sum(keys[:2])
        item["nine_usd"] = sum(keys)
        item["nine_L"] = item["nine_usd"]/r.liquidity
        output.append(item)
    return pd.DataFrame(output)


def diagnostics(data, source):
    keys = KEYS+["date", "window"]
    t = data.merge(source[keys+["tail10_ratio", "at1600_ratio", "signed_bp"]],
                   on=keys, validate="1:1")
    rows, association = [], []
    for name in ["validate", "test", "all"]:
        for side in ["add", "drop"]:
            z = t[t.side.eq(side)]
            if name != "all":
                z = z[z.window.eq(name)]
            for label in [*FAMILIES, "aligned", "nine"]:
                a = z.loc[z[label+"_usd"].notna()]
                sign, own = np.sign(a[label+"_usd"]), np.sign(a.iShares_usd)
                rows.append(dict(window=name, side=side, group=label, events=len(z), priced=int(z.priced.sum()),
                                 supported=len(a), expected=int(sign.gt(0).sum()),
                                 opposite=int(sign.lt(0).sum()), flat=int(sign.eq(0).sum()),
                                 same_direction=int((own*sign > 0).sum()), switched=int((own*sign < 0).sum())))
            for key in ["tail10_ratio", "at1600_ratio", "signed_bp"]:
                same = z[["nine_L", key]].dropna()
                rho = (same.nine_L.rank().corr(same[key].rank())
                       if len(same) >= 10 and same.nunique().min() > 1 else np.nan)
                association.append(dict(window=name, side=side, field=key, matches=len(same),
                                        median_L=same.nine_L.quantile(.5), rho=rho))
    return pd.DataFrame(rows), pd.DataFrame(association)


def run(root=OUT, download=False):
    folder = root/"test"
    source = pd.read_csv(folder/"passive_inventory.csv", keep_default_na=False, na_values=[""])
    source = source[source.check.eq("primary") & source.date.gt("2020-03-31")].copy()
    out = manager_inventory(read_book(download), load(download), source)
    stats, correlations = diagnostics(out, source)
    publish(out, folder/"manager_inventory.csv", precision="%.14g")
    publish(stats, folder/"manager_summary.csv")
    publish(correlations, folder/"manager_association.csv")
    print("Reviewed", len(out), "index changes")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    cli.add_argument("--download", action="store_true")
    args = cli.parse_args()
    run(args.out, args.download)
