"""Earlier frozen stock and fund diagnostics. Dated public inputs.

Storage coverage, the calendar and ticker histories are separate here.
Use an expanded storage superset for all old index constituents. The
published primary panel remains unchanged in a separate directory.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gc
import hashlib
import io
import json
import time
import zipfile

import pandas as pd

from bars import CATEGORIES, MONTHLY, coverage_set, month_job
import fundamentals
from inputs import CACHE, HOME, obtain, read_url, records, sha, sp_inputs
import insiders
from scoring import publish

OLD = CACHE/"earlier"
YEARS = [2012, 2013, 2014]
FORMS = [str(x).lower() for x in pd.period_range("2011Q1", "2013Q3", freq="Q")]
REPORTS = ["2011q2", "2011q3", "2011q4"]
ARCHIVES = [str(x) for x in pd.period_range("2011-12", "2014-11", freq="M")]


def compare(x, name):
    ref = HOME/name
    if ref.exists():
        pd.testing.assert_frame_equal(x, pd.read_csv(ref))
    else:
        publish(x, OLD/name)


def statements(download):
    results = []
    for months, tag, base, postfix in [
            (FORMS, "links", insiders.BASE, "_form345.zip"), (REPORTS, "data", fundamentals.BASE, ".zip")]:
        for q in months:
            file = OLD/f"{q}-{tag}.csv.gz"
            manifest = OLD/f"{q}-{tag}.csv"
            url = base+q+postfix
            if download and not (file.exists() and manifest.exists()):
                src = read_url(url)
                digest = hashlib.sha256(src.getbuffer()).hexdigest()
                with zipfile.ZipFile(src) as arc:
                    if tag == "links":
                        data, _, _ = insiders.extract(arc)
                    else:
                        data = fundamentals.extract(arc)
                insiders.write_csv(data, file)
                info = dict(quarter=q, part=tag, file=file.name, url=url, bytes=len(src.getbuffer()),
                            sha256=digest, records=len(data), reduced=sha(file))
                publish(pd.DataFrame([info]), manifest)
                print(q, tag, len(data), flush=True)
                src.close()
                time.sleep(.65)
            check = pd.read_csv(manifest)
            if check.url.iat[0] != url or check.reduced.iat[0] != sha(file):
                raise ValueError(f"{manifest} metadata mismatch")
            results.append(check)
    compare(pd.concat(results, ignore_index=True), "earlier_sec.csv")
    print("Verified", len(results), "SEC files", flush=True)


def directory(month):
    return OLD if month in ARCHIVES else MONTHLY


def price_data(download, workers):
    specs = records("earlier_minutes.csv")
    assert [r["file"][5:12] for r in specs] == ARCHIVES
    if download:
        spans, _ = sp_inputs(download)
        captured = set(pd.read_csv(spans, keep_default_na=False).ticker) | coverage_set(download)
        jobs = [r for r in specs if not (OLD/(r["file"][5:12]+".json")).exists()]
        with ThreadPoolExecutor(workers) as pool:
            pending = {}
            for j, r in enumerate(jobs):
                for i in range(j, min(len(jobs), j+workers)):
                    if i not in pending:
                        pending[i] = pool.submit(obtain, jobs[i], True, False)
                source = pending.pop(j).result()
                try:
                    month_job(r, source, directory=OLD, frozen=captured)
                finally:
                    if isinstance(source, io.BytesIO):
                        source.close()
                del source
                gc.collect()
    rows = []
    for m in ARCHIVES:
        doc = json.loads((OLD/(m+".json")).read_text())
        if doc["month"] != m:
            raise ValueError(m)
        for tag in CATEGORIES:
            if doc[tag+"_sha256"] != sha(OLD/f"{m}-{tag}.parquet"):
                raise ValueError(f"{m} {tag} audit failed")
        rows.append(doc)
    compare(pd.DataFrame(rows), "earlier_audit.csv")
    print("Verified", len(rows), "early archives", flush=True)


def run(only=None, download=False, workers=1):
    OLD.mkdir(exist_ok=True, parents=True)
    if only != "prices":
        statements(download)
    if only != "sec":
        price_data(download, workers)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--workers", type=int, default=1, choices=[1, 2, 3])
    cli.add_argument("--only", choices=["prices", "sec"])
    cli.add_argument("--download", action="store_true")
    run(**vars(cli.parse_args()))
