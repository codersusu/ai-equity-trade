"""Recheck one EPS pair and one eligible Form 4 per calendar quarter.

Sample before matching to prices and issuers. Use accession-filtered
CompanyConcept facts, and the XML on the original Form 4 submission.
Store neither personal data nor raw filings. Audit only.
"""
import argparse
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
import re
import time
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

import pandas as pd

from inputs import CACHE, HOME, UA
from scoring import publish
import fundamentals
import insiders

PERIODS = [q for q in fundamentals.QTRS if q >= "2015q1"]
DEST = CACHE/"evidence"


def nominate(kind, quarter):
    if kind == "buy":
        data = pd.read_csv(insiders.DEST/f"{quarter}-purchases.csv.gz", keep_default_na=False)
        data = data.rename(columns={"ACCESSION_NUMBER": "accession"})
        data = data.loc[data.usd >= 1e5].copy()
    else:
        data = pd.read_csv(fundamentals.DEST/f"{quarter}-data.csv.gz",
                           dtype={"filed": str, "period": str})
        data = data.dropna(subset=["current", "year_ago"]).copy()
    data["hash"] = data.accession.map(lambda a: hashlib.sha256(a.encode()).hexdigest())
    return data.sort_values("hash").iloc[0]


def form4(body, r, rounding=False, detail=None):
    # The bulk files are parsed by a separate pipeline from this XML check.
    posted = re.search(rb"FILED AS OF DATE:\s*(\d{8})", body)
    stamp = re.search(rb"<ACCEPTANCE-DATETIME>(\d{14})", body)
    xml = re.search(rb"<ownershipDocument\b.*?</ownershipDocument>", body, re.S)
    if detail is None:
        filed = datetime.strptime(posted[1].decode(), "%Y%m%d").date()
        accepted = datetime.strptime(stamp[1].decode(), "%Y%m%d%H%M%S")
    else:
        filed, accepted = detail
    doc = ET.fromstring(xml[0])
    role = doc.findall("reportingOwner/reportingOwnerRelationship")
    holds = len(role) == 1 and any((role[0].findtext(k) or "").lower() in ("1", "true")
                                  for k in ("isDirector", "isOfficer"))
    same = (int(doc.findtext("issuer/issuerCik")) == r.cik and holds and
            doc.findtext("issuer/issuerTradingSymbol").strip().upper() == r.ticker and
            doc.findtext("documentType").strip() == "4")
    total = rounded = Decimal(0)
    for x in doc.findall("nonDerivativeTable/nonDerivativeTransaction"):
        label = (x.findtext("securityTitle/value") or "").lower()
        if not re.search("common|ordinary", label) or re.search("preferred|warrant|option|convertible", label):
            continue
        if not (x.findtext("transactionCoding/transactionCode") == "P" and
                x.findtext("transactionAmounts/transactionAcquiredDisposedCode/value") == "A" and
                x.findtext("ownershipNature/directOrIndirectOwnership/value") == "D" and
                (x.findtext("transactionCoding/equitySwapInvolved") or "").lower() not in ("1", "true")):
            continue
        # XML Schema date permits a zone suffix. Keep the transaction's
        # local calendar date rather than reinterpreting midnight in UTC.
        field = x.findtext("transactionDate/value")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:Z|[-+]\d{2}:\d{2})?", field):
            raise ValueError(f"Unexpected transaction date {field!r}")
        t = date.fromisoformat(field[:10])
        if 0 <= (filed-t).days <= 7:
            q = Decimal(x.findtext("transactionAmounts/transactionShares/value") or "0")
            p = Decimal(x.findtext("transactionAmounts/transactionPricePerShare/value") or "0")
            if q > 0 and p > 0:
                total += q*p
                rounded += q*p.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if rounding:
        return total, rounded, same, str(filed) == r.date and accepted.date() <= filed
    return dict(date_ok=int(str(filed) == r.date and accepted.date() <= filed),
                issuer_flag_ok=int(same), value_ok=int(abs(total-Decimal(str(r.usd))) <= Decimal("0.011")),
                filed=str(filed), check=f"{total:.2f}", bulk=f"{r.usd:.2f}")


def financial(body, r):
    record = json.loads(body)
    facts = record["units"].get("USD/shares", [])
    pairs = [p for p in facts if p["accn"] == r.accession and p["form"] == "10-Q" and
             "start" in p and 75 <= (date.fromisoformat(p["end"])-date.fromisoformat(p["start"])).days <= 105]
    end = datetime.strptime(r.period, "%Y%m%d").date()
    filed = datetime.strptime(r.filed, "%Y%m%d").date()
    accepted = datetime.fromisoformat(r.accepted)
    cur = sorted({p["val"] for p in pairs if p["end"] == str(end)})
    old = sorted({p["val"] for p in pairs if 350 <= (end-date.fromisoformat(p["end"])).days <= 380})
    return dict(date_ok=int({p["filed"] for p in pairs} == {str(filed)} and accepted.date() <= filed),
                issuer_flag_ok=int(int(record["cik"]) == r.cik and record["tag"] == "EarningsPerShareDiluted"),
                value_ok=int(cur == [r.current] and old == [r.year_ago]), filed=str(filed),
                check=f"{cur}/{old}", bulk=f"[{r.current}]/[{r.year_ago}]")


def verify(kind, q, download):
    r = nominate(kind, q)
    url = (f"https://www.sec.gov/Archives/edgar/data/{r.cik}/{r.accession.replace('-', '')}/{r.accession}.txt"
           if kind == "buy" else
           f"https://data.sec.gov/api/xbrl/companyconcept/CIK{r.cik:010}/us-gaap/EarningsPerShareDiluted.json")
    path = DEST/f"{q}-{kind}.json"
    meta = dict(quarter=q, kind=kind, accession=r.accession, cik=int(r.cik), url=url)
    if not path.exists():
        if not download:
            raise FileNotFoundError(path)
        for i in range(3):
            try:
                with urlopen(Request(url, headers={"User-Agent": UA}), timeout=90) as response:
                    body = response.read()
                info = (form4 if kind == "buy" else financial)(body, r)
                info["status"] = "ok"
                break
            except OSError as err:
                info = {"status": f"http_{getattr(err, 'code', 0)}"}
                if getattr(err, "code", 0) in (403, 404):
                    break
                time.sleep(5*2**i)
        path.write_text(json.dumps({**meta, **info}))
        time.sleep(.8)
    row = json.loads(path.read_text())
    assert all(row[k] == v for k, v in meta.items())
    return row


def main(download=False, kind=None):
    DEST.mkdir(parents=True, exist_ok=True)
    records = []
    for typ in ([kind] if kind else ["buy", "eps"]):
        for q in PERIODS:
            row = verify(typ, q, download)
            records.append(row)
            ok = all(row.get(k, 0) for k in ("value_ok", "date_ok", "issuer_flag_ok"))
            print(q, typ, "match" if ok else row, flush=True)
    if kind is None:
        data = pd.DataFrame(records)
        publish(data, CACHE/"document_sample.csv")
        snapshot = HOME/"results"/"document_sample.csv"
        if snapshot.exists():
            pd.testing.assert_frame_equal(pd.read_csv(CACHE/"document_sample.csv"), pd.read_csv(snapshot))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--kind", choices=["buy", "eps"])
    main(**vars(cli.parse_args()))
