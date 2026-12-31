"""SEC report dates and document audit sample from §35, no profits.

The default mode validates the public index facts and source registry.
--download reads filing pages if absent and verifies the 296-report review
sample. Only dates, document links and digests are redistributed.
"""
import argparse
from datetime import datetime
import gzip
import hashlib
from http.client import IncompleteRead
import re
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pandas as pd

from inputs import CACHE, HOME, UA
from notices import as_text
import case_evidence
import release_check
from scoring import publish

FOLDER = CACHE/"accepted"
INDEX = HOME/"accepted_facts.csv.gz"
DOCS = HOME/"accepted_documents.csv.gz"
OTHER = HOME/"accepted_alternates.csv"
SAMPLES = ("primary", "summer", "later")


def known():
    parts = [pd.read_csv(HOME/f"release_{sample}_inputs.csv.gz").assign(batch=sample) for sample in SAMPLES]
    frame = pd.concat(parts, ignore_index=True).sort_values(["detail_et", "accession"])
    assert len(frame) == 2081 and frame.accession.is_unique
    return frame.reset_index(drop=True)


def extract_links(blob, accession):
    """For joint 8-Ks the SEC document path may use a co-filer's CIK.

    Follow only verbatim HTML links within this accession's directory,
    and only for CIKs listed on that same page.
    """
    page = blob.decode("utf-8", errors="replace")
    issuers = {int(c) for c in re.findall(r"\bCIK\s*:\s*0*(\d+)", as_text(blob), re.I)}
    links = []
    for row in re.findall(r"<tr\b.*?</tr>", page, flags=re.S | re.I):
        href = re.search(r'<a href="(?:/ix\?doc=)?(/Archives/edgar/data/(\d+)/(\d+)/[A-Za-z0-9._-]+\.html?)"', row)
        kind = re.search(r">\s*(8-K|EX-99(?:\.\d+)?)\s*</td>", row, flags=re.I)
        if href and kind:
            assert href[3] == accession.replace("-", "") and int(href[2]) in issuers
            links.append((kind[1].upper(), "https://www.sec.gov"+href[1]))
    return links


def report(blob, r):
    text = as_text(blob)
    w = re.search(r"\bPeriod of Report\s+(\d{4}-\d\d-\d\d)\b", text)
    assert w and r.detail_et in text and r.accession in text
    date = datetime.strptime(w[1], "%Y-%m-%d").date()
    lag = (datetime.fromisoformat(r.detail_et).date()-date).days
    tags = "|".join(sorted(set(re.findall(r"\bItem\s+(\d+\.\d+):", text))))
    urls = extract_links(blob, r.accession)
    assert "2.02" in tags.split("|")
    primary = next((u for k, u in urls if k == "8-K"), "")
    exhibit = next(((k, u) for k, u in urls if k.startswith("EX-99")), ("", ""))
    return dict(cik=r.cik, accession=r.accession, batch=r.batch, detail_et=r.detail_et,
                report_date=w[1], lag_days=lag, items=tags, main=primary,
                attachment=exhibit[0], exhibit=exhibit[1])


def stratify(facts):
    """Fixed order, all mismatches + one control per equal-sized interval."""
    data = facts.sort_values(["detail_et", "accession"]).reset_index(drop=True)
    different = data.lag_days.ne(0)
    matched = list(data.index[~different])
    count = int(different.sum())
    assert count == 148 and len(matched) == 1933
    compare = [matched[(2*i+1)*len(matched)//(2*count)] for i in range(count)]
    picked = list(data.index[different])+compare
    assert len(set(picked)) == 2*count
    data["review_id"] = 0
    data.loc[picked, "review_id"] = range(1, len(picked)+1)
    return data


def prepare(download):
    facts = []
    for r in known().itertuples():
        name = f"{r.cik}-{r.accession}."+r.url.split(".")[-1]+".gz"
        file = release_check.FOLDER/name
        if not file.exists() and download:
            release_check.FOLDER.mkdir(exist_ok=True, parents=True)
            a = release_check.fetch(r.cik, r.accession, r.url)
            assert a["detail_et"] == r.detail_et
        data = gzip.decompress(file.read_bytes())
        facts.append(report(data, r))
        if len(facts) % 250 == 0:
            print("Checked", len(facts), "SEC page records", flush=True)
    return stratify(pd.DataFrame(facts))


def local(accession, url):
    name = accession+"-"+url.split("/")[-1]+".gz"
    existing = case_evidence.FOLDER/name
    return existing if existing.exists() else FOLDER/name


def is_document(body, url):
    """Some EDGAR HTML documents omit the opening html tag, e.g. 2016.

    Only accept that layout inside a complete named SGML document with
    a body element. Alternate index pages have no closing html tag.
    """
    lower = body.lower()
    if b"<html" in lower:
        return (url.endswith(("-index.htm", "-index.html")) or b"</html" in lower)
    if not lower.strip().endswith(b"</document>") or b"<body" not in lower:
        return False
    names = re.findall(rb"<filename>([^<\r\n]+)", lower)
    return (lower.lstrip().startswith(b"<document>") and b"</body>" in lower
            and names == [url.rsplit("/", 1)[-1].lower().encode("ascii")])


def document(url):
    """One public document at a time. Never substitute a later amendment."""
    for attempt in range(5):
        time.sleep(1.)
        try:
            with urlopen(Request(url, headers={"User-Agent": UA}), timeout=90) as r:
                body = r.read()
                if r.status != 200 or not is_document(body, url):
                    raise OSError("Invalid SEC filing")
                return body
        except HTTPError as e:
            if e.code in (404, 410):
                return None
            if (e.code < 500 and e.code != 429) or attempt == 4:
                raise
            time.sleep(max(int(e.headers.get("Retry-After", "0")), 10*2**attempt))
        except (OSError, IncompleteRead):
            if attempt == 4:
                raise
            time.sleep(8*2**attempt)


def evidence(data, download):
    out = []
    for r in data.loc[data.review_id.gt(0)].sort_values("review_id").itertuples():
        for label, kind, url in [("form", "8-K", r.main), ("attachment", r.attachment, r.exhibit)]:
            row = dict(review_id=r.review_id, accession=r.accession, label=label, kind=kind, url=url)
            raw = None
            if url:
                link = re.fullmatch(r"https://www\.sec\.gov/Archives/edgar/data/\d+/(\d+)/[a-zA-Z0-9._-]+\.html?", url)
                assert link and link[1] == r.accession.replace("-", "")
                path = local(r.accession, url)
                if path.exists():
                    raw = gzip.decompress(path.read_bytes())
                elif download:
                    raw = document(url)
                    if raw is not None:
                        path.write_bytes(gzip.compress(raw, mtime=0))
                else:
                    raise FileNotFoundError(path)
            if raw:
                assert is_document(raw, url)
                row.update(state="present", bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
            else:
                row.update(state="no_link" if not url else "absent", bytes=0, sha256="")
            out.append(row)
        if r.review_id % 10 == 0:
            print("Reviewed", r.review_id, "filing pairs", flush=True)
    return pd.DataFrame(out)


def enrich(facts, download=False, rebuild=False):
    """Some original SEC .html indexes omit a document table.

    Check .htm for *each* selected missing form or exhibit. Preserve the
    original census. Only the links to the original filing can be added.
    """
    subset = facts[facts.review_id.gt(0) & (facts.exhibit.eq("") | facts.main.eq(""))]
    source = known().set_index("accession").url
    fields = ["detail_et", "cik", "accession", "items", "report_date", "lag_days"]
    if rebuild or download:
        rows = []
        for r in subset.itertuples():
            path = FOLDER/f"{r.accession}-other-index.htm.gz"
            original = source.at[r.accession]
            alt = original[:-1] if original.endswith(".html") else original+"l"
            if not path.exists() and download:
                body = document(alt)
                if body is None:
                    raise ValueError(f"{alt} no longer available")
                path.write_bytes(gzip.compress(body, mtime=0))
            raw = gzip.decompress(path.read_bytes())
            info = report(raw, r)
            assert all(info[k] == getattr(r, k) for k in fields)
            rows.append(dict(**info, review_id=r.review_id, url=alt, bytes=len(raw),
                             sha256=hashlib.sha256(raw).hexdigest()))
        table = pd.DataFrame(rows)
        publish(table, FOLDER/OTHER.name)
        if OTHER.exists():
            pd.testing.assert_frame_equal(table, read(OTHER))
    else:
        table = read(OTHER)
    assert table.review_id.tolist() == subset.review_id.tolist()
    assert table.sha256.str.fullmatch(r"[a-f0-9]{64}").all()
    pd.testing.assert_frame_equal(table[fields], subset[fields].reset_index(drop=True))
    out = facts.copy()
    for r in table.itertuples():
        idx = out.index[out.review_id.eq(r.review_id)].item()
        assert r.url.rstrip("l") == source.at[r.accession].rstrip("l")
        for key in ["main", "exhibit", "attachment"]:
            value = getattr(r, key)
            if out.at[idx, key]:
                assert value == out.at[idx, key]
            elif value:
                out.at[idx, key] = value
    return out


def validate(d, docs):
    compare = known()
    cols = ["accession", "cik", "batch", "detail_et"]
    pd.testing.assert_frame_equal(compare[cols], d[cols])
    pd.testing.assert_frame_equal(stratify(d), d)
    assert (pd.to_datetime(d.detail_et).dt.normalize()-pd.to_datetime(d.report_date)).dt.days.eq(d.lag_days).all()
    assert d.lag_days.lt(0).sum() == 18
    assert d["items"].str.split("|").map(lambda x: "2.02" in x).all()
    assert len(docs) == 592 and docs.groupby("review_id").size().eq(2).all()
    assert docs.loc[docs.state.eq("present"), "sha256"].str.fullmatch("[a-f0-9]{64}").all()
    assert docs.state.eq("present").eq(docs.bytes.gt(0)).all()
    selected = d[d.review_id.gt(0)].sort_values("review_id")
    for group, field in (("form", "main"), ("attachment", "exhibit")):
        subset = docs[docs.label.eq(group)]
        assert subset.accession.tolist() == selected.accession.tolist()
        assert subset.url.tolist() == selected[field].tolist()


def read(file):
    return pd.read_csv(file, keep_default_na=False)


def run(download=False, rebuild=False):
    if download or rebuild:
        FOLDER.mkdir(exist_ok=True, parents=True)
        a = prepare(download)
        publish(a, FOLDER/INDEX.name)
        if INDEX.exists():
            pd.testing.assert_frame_equal(a, read(INDEX))
        print("Fixed all review IDs before reading documents", flush=True)
        a = enrich(a, download=download, rebuild=rebuild)
        b = evidence(a, download)
        publish(b, FOLDER/DOCS.name)
        if DOCS.exists():
            pd.testing.assert_frame_equal(b, read(DOCS))
    else:
        a, b = enrich(read(INDEX)), read(DOCS)
    validate(a, b)
    print("Verified", len(a), "filings", b.state.value_counts().to_dict(), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--rebuild", action="store_true")
    run(**vars(cli.parse_args()))
