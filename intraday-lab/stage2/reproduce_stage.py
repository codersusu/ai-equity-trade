"""Reproduce the staged study in a separate directory or verify it offline.

The default mode never makes a network request. No broker, key or payment
is involved. To fetch public archives use --download explicitly. The optional
historical SEC ZIP comparison is a separate, dated evidence audit.
"""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HOME = Path(__file__).resolve().parent
CACHE = HOME/".cache"
OUT = HOME/"results"


def execute(file, *args):
    print("\n==", file, *map(str, args), flush=True)
    env = {**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
           "MKL_NUM_THREADS": "1", "PYTHONHASHSEED": "0"}
    subprocess.run([sys.executable, "-u", file, *map(str, args)], cwd=HOME, env=env, check=True)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def cache_signature(full=False):
    """Hash the downloaded-and-reduced SEC quarterly files and venue panels."""
    import pandas as pd
    import fundamentals
    import insiders
    groups = []
    for base, folder, keys, suffixes in [
            ("insider", insiders.DEST, insiders.QTRS, ("links", "purchases")),
            ("financial", fundamentals.DEST, fundamentals.QTRS, ("data",))]:
        seen = pd.concat([pd.read_csv(folder/f"{k}.csv") for k in keys], ignore_index=True)
        pd.testing.assert_frame_equal(pd.read_csv(HOME/f"{base}_inputs.csv"), seen)
        groups.extend([(base, folder/f"{k}-{s}.csv.gz") for k in keys for s in suffixes])
    if full:
        import market_quality
        ref = pd.read_csv(HOME/"quality_inputs.csv")
        keys = [f"{r.month}-{r.center}" for r in ref.itertuples()]
        seen = pd.concat([pd.read_csv(market_quality.DEST/f"{k}.csv") for k in keys],
                         ignore_index=True)
        pd.testing.assert_frame_equal(ref, seen)
        groups.extend([("quality", market_quality.DEST/f"{k}.parquet") for k in keys])
    return pd.DataFrame([dict(group=g, file=p.relative_to(CACHE).as_posix(), bytes=p.stat().st_size,
                              sha256=sha(p)) for g, p in groups])


def verify_cache(full):
    import pandas as pd
    ref = pd.read_csv(HOME/"cache_inputs.csv")
    if not full:
        ref = ref[ref.group != "quality"].reset_index(drop=True)
    actual = cache_signature(full)
    pd.testing.assert_frame_equal(ref, actual)
    print("Verified", len(actual), "compact evidence files", flush=True)


def prepare(download, workers, full):
    extra = ["--download"] if download else []
    execute("inputs.py", *extra)
    execute("pools.py", *extra)
    if download:
        execute("insiders.py")
        execute("fundamentals.py")
        if full:
            execute("market_quality.py")
    verify_cache(full)
    execute("bars.py", "--workers", workers, *extra)


def compare_files(folder, reference):
    found = {p.relative_to(folder) for p in folder.rglob("*") if p.is_file()}
    if not found:
        raise ValueError(f"No results in {folder}")
    for path in sorted(found):
        if sha(folder/path) != sha(reference/path):
            raise ValueError(f"Result changed: {folder/path}")
    print("Output matches", len(found), "published files", flush=True)


def primary(root):
    execute("train.py", "--out", root)
    compare_files(root, OUT)
    execute("run_stage.py", "validate", "--out", root)
    execute("verify_stage.py", "--out", root, "--regenerated", "--validation-only")
    # Refuse to read the test before matching the already-published record.
    if sha(root/"validation.sha256") != sha(OUT/"validation.sha256"):
        raise ValueError("Validation differs from the pre-test snapshot")
    compare_files(root, OUT)
    execute("run_stage.py", "test", "--out", root)
    execute("verify_stage.py", "--out", root, "--regenerated")
    compare_files(root, OUT)


def supplements(root, download, workers, reuse_prints):
    extra = ["--download"] if download else []
    execute("daily_check.py", *extra)
    execute("midas_io.py", *extra)
    execute("midas.py", "--out", root)
    execute("validation_tape.py", "--out", root, "--workers", min(workers, 2),
            *(["--resume"] if reuse_prints else []), *extra)
    for program in ("historical", "member_audit", "asof_funds", "asof_stocks", "pool_effect", "mechanisms",
                    "scorecard", "stock_evidence", "size_attribution", "rank_effect",
                    "selection_review", "index_boundaries", "account_attribution",
                    "adverse", "precision_check", "cost_check"):
        execute(program+".py", "--out", root)
    execute("passive.py", "--out", root, *extra)
    execute("manager_check.py", "--out", root, *extra)
    execute("retail.py", "--out", root, *extra)
    execute("bridge.py", "--out", root, *extra)
    execute("small_orders.py", "--out", root, *extra)
    execute("extension_data.py", "hourly", *extra)
    execute("extension_data.py", "prints", "--workers", min(workers, 2),
            *(["--resume"] if reuse_prints else []), *extra)
    execute("extension.py", "--out", root)
    execute("finra_check.py", "--out", root, "--workers", min(workers, 2),
            *(["--resume"] if reuse_prints else []), *extra)
    execute("exit_risk.py", "--out", root, *(["--resume"] if reuse_prints else []), *extra)
    execute("venue_data.py", "--out", root, "--workers", min(workers, 2),
            *(["--resume"] if reuse_prints else []), *extra)
    execute("venue_check.py", "--out", root)
    execute("nbbo_io.py", *(["--resume"] if reuse_prints else []), *extra)
    execute("nbbo_check.py", "--out", root)
    compare_files(root, OUT)
    # Archived evidence in the top-level results directory is excluded.
    # Require both directions of equality for staged generated outputs.
    compare_files(OUT/"test", root/"test")
    compare_files(OUT/"validate", root/"validate")
    execute("verify_extra.py", "--out", root)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("scope", nargs="?", choices=("verify", "primary", "full"), default="verify")
    cli.add_argument("--out", type=Path, help="empty output directory; default is private temporary folder")
    cli.add_argument("--download", action="store_true", help="opt into free public data downloads")
    cli.add_argument("--workers", type=int, default=1, choices=[1, 2, 3])
    cli.add_argument("--reuse-prints", action="store_true", help="allow verified reduced monthly print cache")
    args = cli.parse_args()
    if args.scope == "verify":
        if args.download or args.out:
            cli.error("Verify reads only the checked-in outputs")
        execute("verify_stage.py")
        execute("verify_extra.py")
        return
    if not __debug__:
        raise RuntimeError("Run without -O")
    CACHE.mkdir(exist_ok=True, parents=True)
    root = args.out.resolve() if args.out else Path(tempfile.mkdtemp(dir=CACHE, prefix="rebuild-"))
    root.mkdir(exist_ok=True, parents=True)
    if any(root.iterdir()) or root == OUT or OUT in root.parents:
        cli.error("--out must be an empty folder outside the published result tree")
    print("Writing fresh results to", root, flush=True)
    full = args.scope == "full"
    prepare(args.download, args.workers, full)
    execute("-m", "unittest", "-q")
    primary(root)
    if full:
        supplements(root, args.download, args.workers, args.reuse_prints)
    print("Verified:", args.scope, root, flush=True)


if __name__ == "__main__":
    main()
