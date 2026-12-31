"""Reproduce the published analysis in a fresh, isolated directory.

Run from intraday-lab with the pinned Python dependencies, preferably on
Linux. No network access unless --download is passed. Only verified inputs
are shared with the source checkout. A partial US run intentionally never
computes a smaller Holm family or a promotion decision.
"""
from argparse import ArgumentParser
import csv
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
PRELIMINARY = "6ef0b85820e22c24e789dec1fcae3558a29ff1dc73fde6037c0e8a5a9def7ffe"
CYCLE = "eefd7b63f2f8d31e8f3eb9890f63088422b350be489c22a5c7c5b829733a12ab"
SPILLOVER = "d214466d7f5f80840d7a7fe599220d9f2b53cdc3e013aaf8d56fcda8d637697b"


def isolated():
    cache = ROOT/".cache"
    raw = cache/"raw"
    raw.mkdir(exist_ok=True,parents=True)
    job=Path(tempfile.mkdtemp(prefix="review-",dir=cache))
    for ext in ("*.py","*.csv","requirements*.txt"):
        for file in ROOT.glob(ext):
            shutil.copyfile(file,job/file.name)
    (job/".cache").mkdir()
    (job/".cache"/"raw").symlink_to(raw,target_is_directory=True)
    print("New working directory",job,flush=True)
    return job


def digest(path,expected):
    value=sha256(path.read_bytes()).hexdigest()
    if value!=expected:
        raise ValueError(f"{path}: wrong preliminary digest {value}")
    print("Preliminary digest verified:",value,flush=True)


def subset(file,reference,preliminary=False):
    with file.open(encoding="utf-8",newline="") as a,reference.open(encoding="utf-8",newline="") as b:
        x,y=csv.DictReader(a),csv.DictReader(b)
        if "rule" not in x.fieldnames:
            return False
        # The four omitted holdout fields require D or the entire test family.
        skipped=set(y.fieldnames)-set(x.fieldnames)
        if (set(x.fieldnames)-set(y.fieldnames) or
            not skipped.issubset({"price_only_pct","holm_p","failed","advance"})):
            return False
        want=[{k:v[k] for k in x.fieldnames} for v in y if not v["rule"].startswith("D.")
              and (not preliminary or v["period"]!="holdout")]
        return list(x)==want


def compare(job,roots,us_only=False):
    desired=set()
    for name in roots:
        desired.update(x.relative_to(ROOT) for x in (ROOT/"results"/name).glob("*.csv"))
    if us_only:
        desired.discard(Path("results/world_quality.csv"))
        desired.discard(Path("results/hourly_audit.csv"))
    actual={x.relative_to(job) for x in (job/"results").rglob("*.csv")}
    if not desired or actual!=desired:
        raise ValueError(f"CSV file set difference: {sorted(map(str,actual^desired))}")
    failed=[]
    for path in sorted(desired):
        a,b=job/path,ROOT/path
        if a.read_bytes()==b.read_bytes():
            continue
        if us_only and subset(a,b):
            continue
        failed.append(path.name)
    if failed:
        raise ValueError(f"Check versions or rounding. CSV differences: {failed}")
    print("Compared",len(actual),"CSV files.",
          "US columns and rows match." if us_only else "All match byte for byte.",flush=True)


def main(args):
    job=isolated()
    def call(*cmd):
        print("+ python"," ".join(cmd),flush=True)
        env=dict(os.environ,MPLCONFIGDIR=str(job/".cache"/"mpl"),
                 XDG_CACHE_HOME=str(job/".cache"/"xdg"),PYTHONUTF8="1")
        subprocess.run([sys.executable,*cmd],cwd=job,env=env,check=True)
    network=[] if args.download else ["--offline"]
    us=args.scope=="us"
    core=args.scope in ("core","all","us")
    intl=args.scope in ("international","all")
    roots=[]
    call("-m","unittest","-q")
    if core:
        roots.extend(["","precision"])
        groups=["--only","spy","screens","panel","costs"] if us else []
        call("sources.py",*network,*groups)
        call("execution_data.py")
        call("snapshot_io.py")
        call("audit.py")
        if us:
            call("-c","from run import run; run(preview=True,us_only=True); run(us_only=True)")
            if not subset(job/".cache/preliminary/periods.csv",ROOT/"results/periods.csv",True):
                raise ValueError("US preliminary records")
        else:
            call("run.py","--preliminary","--verified")
            digest(job/".cache/preliminary/periods.csv",PRELIMINARY)
            call("run.py","--verified")
            call("-I","-S","audit_hours.py")
        call("diagnostics.py")
        call("opportunity.py",*network)
        call("participation.py")
        call("precision.py")
        if not us:
            call("-I","-S","verify.py")
        if args.raw_audit:
            call("-I","-S","audit_execution.py")
            call("-S","audit_spy.py")
            call("audit_panel.py")
            if args.scope!="all":
                call("-I","-S","crossaudit.py","--all")
    if intl:
        roots.extend(["linkage","japan"])
        call("linkage.py","--preliminary",*network)
        digest(job/".cache/preliminary/linkage/periods.csv",SPILLOVER)
        call("linkage.py",*network)
        call("japan.py",*network)
    if args.scope in ("cycle","all"):
        roots.append("cycle")
        if not core:
            call("sources.py",*network,"--only","spy","screens")
            call("snapshot_io.py")
        call("cycle.py","--preliminary","--verified")
        digest(job/".cache/preliminary/cycle/periods.csv",CYCLE)
        call("cycle.py","--verified")
        call("controls.py","--verified")
        call("cycle_history.py")
        if args.raw_audit:
            call("-I","-S","crossaudit.py","--all","--cycle")
    if args.scope in ("world_cycle","all"):
        roots.append("world_cycle")
        call("world_cycle.py",*network)
    if args.scope in ("stability","all"):
        roots.append("stability")
        if not core:
            call("sources.py",*network,"--only","panel","screens")
            call("snapshot_io.py")
        call("stability.py","--verified")
    if args.scope in ("quotes","all"):
        roots.append("quotes")
        call("quotes.py",*network,*(["--verified"] if core else []))
    if args.scope in ("overlap","all"):
        roots.append("overlap")
        call("overlap.py",*network,*(["--verified"] if core else []))
    if args.scope in ("transfer","all"):
        roots.append("transfer")
        if not core:
            call("-c","import csv; from sources import fetch; "
                 f"[fetch(r,{not args.download}) for r in csv.DictReader(open('inputs.csv')) "
                 "if r['file'].endswith('_1d.json') or r['file']=='spy.csv.gz']")
        call("archive_io.py","--workers",str(args.workers),*network)
        call("transfer.py","--verified")
        if args.raw_audit:
            call("audit_archive.py")
    if args.scope in ("identity", "all"):
        roots.append("identity")
        call("identity.py",*network,*(["--verified-archive"] if args.scope=="all" else []))
    if args.scope in ("prints","all"):
        roots.append("prints")
        origin=["--source",str(ROOT/"results")] if args.scope=="prints" else []
        permission=["--download"] if args.download else []
        call("finra_prints.py","--workers",str(min(2,args.workers)),*origin,*permission)
        call("event_prints.py",*origin,*permission)
    if args.scope=="all":
        call("-I","-S","verify.py","--all")
        call("check_blocks.py","--transfer","--growth")
    if args.figures:
        call("figures.py")
    compare(job,roots,us)
    print("Isolated outputs:",job/"results",flush=True)


if __name__=="__main__":
    cli=ArgumentParser(description=__doc__)
    cli.add_argument("--scope",choices=["us","core","international","cycle","world_cycle","stability","quotes","overlap","transfer","identity","prints","all"],
                     default="core",help="core = original 34 tests, US excludes the 18 hourly tests")
    cli.add_argument("--download",action="store_true",help="retrieve missing public files")
    cli.add_argument("--raw-audit",action="store_true",help="also reconstruct the individual US trades independently with Decimal")
    cli.add_argument("--figures",action="store_true",help="also redraw PNGs, requires Noto CJK")
    cli.add_argument("--workers",type=int,choices=[1,2,3,4],default=2)
    args=cli.parse_args()
    if args.raw_audit and args.scope not in ("us","core","transfer","all"):
        cli.error("--raw-audit requires us, core, transfer or all")
    if args.figures and args.scope not in ("us","core","all"):
        cli.error("--figures requires us, core or all")
    main(args)
