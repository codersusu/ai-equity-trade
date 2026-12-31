"""Reproduce the staged study in a separate directory or verify it offline.

The default mode never makes a network request. No broker, key or payment
is involved. To fetch public archives use --download explicitly. The optional
historical SEC ZIP comparison is a separate, dated evidence audit.
"""
import argparse
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HOME = Path(__file__).resolve().parent
CACHE = HOME/".cache"
OUT = HOME/"results"


@lru_cache(maxsize=1)
def portable_features():
    """Keep the original NumPy double-precision log1p/expm1 kernels.

    On AVX-512 hosts NumPy can switch to short-vector math. In validation
    this changed the last printed decimal of 34 percentage fields without
    changing the trades or daily returns. Preserve the pre-test digest.
    """
    import numpy as np
    dispatch = np.lib.introspect.opt_func_info(func_name="^(log1p|expm1)$",
                                              signature="float64")
    if any(fn["dd"]["current"].startswith("AVX512") for fn in dispatch.values()):
        features = os.getenv("NPY_DISABLE_CPU_FEATURES", "").strip()
        return (features+"," if features else "")+"AVX512F"
    return os.getenv("NPY_DISABLE_CPU_FEATURES")


@lru_cache(maxsize=1)
def portable_blas():
    """Keep vector reductions at the AVX2 width used for the frozen draw tables.

    The pinned x86-64 NumPy wheel links OpenBLAS. Limit its dispatch only
    on compatible hosts. Do not select an unsupported ISA on other CPUs.
    """
    from numpy._core._multiarray_umath import __cpu_features__ as features
    return all(features.get(name, False) for name in ("AVX2", "FMA3"))


def execute(file, *args):
    print("\n==", file, *map(str, args), flush=True)
    env = {**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
           "MKL_NUM_THREADS": "1", "PYTHONHASHSEED": "0"}
    disabled = portable_features()
    if disabled:
        env["NPY_DISABLE_CPU_FEATURES"] = disabled
    if portable_blas():
        env["OPENBLAS_CORETYPE"] = "Haswell"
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
    if full:
        # When starting empty, share a monthly raw download between the
        # standard reducer and the earlier-registered ETF eligibility list.
        execute("dynamic_io.py", "--prime", "--workers", min(workers, 2), *extra)
    execute("bars.py", "--workers", workers, *extra)
    if full:
        execute("resolution_io.py", *extra)


def compare_files(folder, reference):
    found = {p.relative_to(folder) for p in folder.rglob("*") if p.is_file()}
    if not found:
        raise ValueError(f"No results in {folder}")
    for path in sorted(found):
        if sha(folder/path) != sha(reference/path):
            raise ValueError(f"Result changed: {folder/path}")
    print("Output matches", len(found), "published files", flush=True)


# Source audits, timestamp exceptions and vetted findings from the pinned
# SEC snapshot are inputs. Full rebuilds must regenerate everything else.
EVIDENCE = {"bulk_comparison.csv", "document_sample.csv", "filing_conflicts.csv",
            "form4_cutoff.csv", "owner_coverage.csv", "owner_meta.json", "recovered.csv",
            "reverse_filing_counts.csv", "reverse_issuers.csv", "sec_meta.json"}


def compare_rebuild(root, reference):
    expected = {p.relative_to(reference).as_posix()
                for p in reference.rglob("*") if p.is_file()} - EVIDENCE
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    if expected != actual:
        raise ValueError(f"Missing files {sorted(expected-actual)}, extra files {sorted(actual-expected)}")
    compare_files(root, reference)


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


def primary_paths(reference):
    """Files produced by primary alone. No post-test supplement is eligible."""
    fixed = {"training.csv", "selection.csv", "validation.sha256", "test/continuous.csv",
             "test/continuous_daily.csv.gz", "test/years.csv", "test/summary.csv"}
    for folder in ("validate", "test/audit", "test/test"):
        fixed.update(p.relative_to(reference).as_posix()
                     for p in (reference/folder).rglob("*") if p.is_file())
    return sorted(fixed)


def import_primary(source, root, reference):
    """Accept an exact earlier primary run. Write only to the clean new tree."""
    names = primary_paths(reference)
    if source.resolve() == reference.resolve():
        raise ValueError("Supply the output of a separate primary build")
    if any(root.iterdir()):
        raise ValueError("Expected an empty target")
    actual = sorted(p.relative_to(source).as_posix() for p in source.rglob("*") if p.is_file())
    if actual != names or any(p.is_symlink() for p in source.rglob("*")):
        raise ValueError("Expected precisely the regular files of a completed primary run")
    if any(sha(source/name) != sha(reference/name) for name in names):
        raise ValueError("Primary run differs from the frozen files")
    for name in names:
        path = root/name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source/name, path)
    compare_files(root, reference)


def require_local_run(folder, manifest):
    """The public 55-file output deliberately omits quotes and raw fill sizes."""
    required = {f"{part}/{kind}.parquet" for part in ("validate", "test")
                for kind in ("primary", "single", "peers", "regimes")}
    required.update({"validate/develop_ledger.parquet", "validate/validate_ledger.parquet",
                     "test/test_ledger.parquet"})
    pairs = [row.split("  ", 1) for row in manifest.read_text().splitlines()]
    if len(pairs) != len(required) or {name for _, name in pairs} != required:
        raise ValueError("Invalid private primary manifest")
    for digest, name in pairs:
        f = folder/name
        if not f.is_file() or f.is_symlink() or sha(f) != digest:
            raise ValueError(f"Missing or different local decision data: {name}. "
                             "Rebuild without --from-primary.")
    print("Verified", len(required), "local decision tables for --from-primary", flush=True)


def supplements(root, download, workers, reuse_prints):
    extra = ["--download"] if download else []
    execute("joint_inference.py", "--out", root)
    execute("daily_check.py", *extra)
    execute("midas_io.py", *extra)
    execute("midas.py", "--out", root)
    execute("dynamic_pool.py", "--out", root, *extra)
    execute("dynamic.py", "--out", root)
    execute("historical_breadth.py", "--out", root)
    execute("validation_tape.py", "--out", root, "--workers", min(workers, 2),
            *(["--resume"] if reuse_prints else []), *extra)
    for program in ("historical", "member_audit", "asof_funds", "asof_stocks", "pool_effect", "mechanisms",
                    "scorecard", "stock_evidence", "opening_match", "same_asset", "size_attribution", "rank_effect",
                    "selection_review", "index_boundaries", "account_attribution",
                    "adverse", "precision_check", "cost_check"):
        execute(program+".py", "--out", root)
    execute("passive.py", "--out", root, *extra)
    execute("manager_check.py", "--out", root, *extra)
    execute("index_routes.py", "--out", root)
    execute("retail.py", "--out", root, *extra)
    execute("cash_hurdle.py", "--out", root, *extra)
    execute("verify_hurdle.py", "--out", root, "--source", CACHE/"raw/DGS3MO-201412-202603.csv")
    execute("bridge.py", "--out", root, *extra)
    execute("etf_trios.py", "--out", root)
    execute("small_orders.py", "--out", root, *extra)
    execute("extension_data.py", "hourly", *extra)
    execute("extension_data.py", "prints", "--workers", min(workers, 2),
            *(["--resume"] if reuse_prints else []), *extra)
    execute("extension.py", "--out", root)
    execute("finra_check.py", "--out", root, "--workers", min(workers, 2),
            *(["--resume"] if reuse_prints else []), *extra)
    execute("exit_risk.py", "--out", root, *(["--resume"] if reuse_prints else []), *extra)
    execute("nbbo_io.py", *(["--resume"] if reuse_prints else []), *extra)
    execute("taq_io.py", "--also-open", *(["--resume"] if reuse_prints else []), *extra)
    execute("morning_io.py", "--resume", *extra)
    execute("nbbo_check.py", "--out", root)
    execute("earlier_io.py", "--workers", min(workers, 2), *extra)
    execute("earlier.py", "--out", root)
    execute("release_coverage.py", "--out", root)
    execute("later_io.py", *(["--resume"] if reuse_prints else []), *extra)
    execute("later.py", "--out", root)
    execute("ndx_io.py", *extra)
    execute("ndx.py", "--out", root)
    execute("ndx_control.py", "--out", root)
    execute("summer_io.py", *(["--resume"] if reuse_prints else []), *extra)
    execute("summer.py", "--out", root)
    execute("replay_mornings.py", "--out", root)
    if (HOME/"filing_exceptions.csv").exists():
        execute("filing_exceptions.py", "--out", root)
    execute("dollar_cross.py", "--out", root)
    execute("joint_pressure.py", "--out", root)
    execute("resolution.py", "--out", root)
    if (HOME/"grid_attribution.py").is_file():
        execute("grid_attribution.py", "--out", root)
    execute("material.py", "--out", root)
    execute("episodes.py", "--out", root)
    execute("nbbo_events.py", "--out", root)
    execute("morning_check.py", "--out", root)
    execute("taq_check.py", "--out", root)
    depth = (HOME/"depth_inputs.csv").is_file()
    execute("venue_data.py", "--out", root, "--workers", min(workers, 2), "--also-season", "--also-turnover",
            *(["--also-depth"] if depth else []),
            *(["--resume"] if reuse_prints else []), *extra)
    execute("venue_check.py", "--out", root)
    execute("season_io.py", "--out", root, "--workers", min(workers, 2), "--resume", *extra)
    execute("season_tape.py", "--out", root)
    if depth:
        execute("depth_io.py", "--workers", min(workers, 2), "--resume", *extra)
        execute("depth_check.py", "--out", root)
    # Recompute comparisons from the recorded SEC details. Re-fetching all
    # EDGAR pages is a separate, optional source audit.
    for window in ("primary", "later", "summer"):
        execute("release_check.py", "--out", root, "--sample", window)
    if (HOME/"accepted_labels.csv").exists():
        execute("accepted_io.py")
        execute("accepted.py", "--out", root)
    execute("case_evidence.py", "--out", root)
    execute("item_groups.py", "--out", root)
    execute("holdout_tape_io.py", "--out", root, "--workers", min(workers, 2), "--also-turnover",
            *(["--resume"] if reuse_prints else []), *extra)
    execute("holdout_tape.py", "--out", root)
    execute("fill_bounds.py", "--out", root)
    execute("turnover_io.py", "--out", root, "--resume", *extra)
    execute("turnover_probe.py", "--out", root)
    execute("turn_cases_io.py", "--out", root, "--resume", *extra)
    execute("turn_cases.py", "--out", root)
    execute("tokyo_news.py")
    execute("pacific_io.py", *extra)
    execute("pacific.py", "--out", root)
    if (HOME/"direct_open_inputs.csv").exists():
        execute("direct_open_io.py", *extra)
        execute("direct_open.py", "--out", root)
    if (HOME/"tse_relations.csv.gz").exists():
        execute("tse_prices.py", "--out", root)
    if (HOME/"mark_checks.csv.gz").exists():
        execute("verify_marks.py", "--out", root, "--build")
    compare_rebuild(root, OUT)
    execute("fill_bounds.py", "--out", root, "--verify")
    execute("verify_sec.py")
    if (HOME/"ticket_checks.csv").exists():
        execute("raw_tickets.py")
    execute("verify_extra.py", "--out", root)
    execute("verify_windows.py", "--out", root)
    execute("verify_dynamic.py", "--out", root)
    execute("verify_breadth.py", "--out", root)
    execute("verify_joint_inference.py", "--out", root)
    execute("verify_trios.py", "--out", root)
    execute("verify_pools.py", "--out", root)
    execute("verify_edges.py", "--out", root)
    execute("verify_capacity.py", "--out", root)
    if (OUT/"test/component_summary.csv").is_file():
        execute("verify_components.py", "--out", root)
    if (HOME/"filing_days.csv.gz").exists():
        execute("verify_availability.py", "--out", root)
    if (HOME/"filing_exceptions.csv").exists():
        execute("filing_exceptions.py", "--out", root, "--verify")
    execute("verify_resolution.py", "--out", root)
    if (HOME/"grid_attribution.py").is_file():
        execute("verify_grid.py", "--out", root)
    if depth:
        execute("verify_depth.py", "--out", root)
    execute("verify_material.py", "--out", root)
    execute("verify_ndx.py", "--out", root)
    execute("verify_turnover.py", "--out", root)
    execute("verify_episodes.py", "--out", root)
    execute("verify_dollar.py", "--out", root)
    execute("verify_joint.py", "--out", root)
    execute("verify_pacific.py", "--out", root)
    for kind, marker in [("accepted", "accepted_labels.csv"), ("tse", "tse_relations.csv.gz")]:
        if (HOME/marker).exists():
            execute("verify_records.py", "--only", kind, "--out", root)


def budget():
    """Approximate network transfers for an empty cache. Does not fetch anything."""
    import csv
    import gzip
    import json
    def rows(name):
        p = HOME/name
        with (gzip.open if p.suffix == ".gz" else open)(p, "rt", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    def amount(name, field="bytes"):
        return sum(int(z[field]) for z in rows(name))

    # Actual JSON response sizes at collection. Metadata can change even
    # when the semantic series hashes remain equal.
    primary = {
        "minute data & event files": amount("hf_inputs.csv"),
        "historical constituents": sum(int(z["reference_bytes"]) for z in rows("../archive_inputs.csv")
                                       if z["used_for"] == "membership"),
        "fund daily JSON (estimate)": 14193709,
        "insider & financial ZIPs": amount("insider_inputs.csv")+amount("financial_inputs.csv"),
    }
    test = rows("print_inputs.csv")
    exits = {r["date"][:7].replace("-", "") for r in rows("results/test/test/trades.csv.gz")
             if int(r["outage"])}
    extension = {r["month"].replace("-", "") for r in rows("extension_inputs.csv")}
    earlier = rows("../print_inputs.csv")
    full = {
        "stock daily archive": json.loads((HOME/"stock_daily_input.json").read_text())["bytes"],
        "MIDAS & old Rule 605": amount("midas_inputs.csv")+amount("quality_inputs.csv"),
        "fund reports and annual registers": (amount("fund_inputs.csv")+amount("manager_inputs.csv")
                                             +amount("class_inputs.csv")),
        "phase 1 price & execution checks": sum(int(r["reference_bytes"]) for r in rows("../inputs.csv")
                                               if r["used_for"] != "world"),
        "hourly JSON (estimate) & rates": 13603899+13776+46840,
        "validation & development prints": amount("validation_print_inputs.csv"),
        "final period prints": sum(int(r["bytes"]) for r in test),
        "re-read missing-exit months": sum(int(r["bytes"]) for r in test if r["file"][6:12] in exits),
        "alternative hourly clocks": sum(int(r["reference_bytes"]) for r in earlier
                                        if r["file"][6:12] in extension),
        "four facilities in 2026": amount("venue_sources.csv"),
        "two Daily TAQ samples": 435781+9576765664+436154+12744648538,
        "consolidated prints & symbology": 435781+436154+4447875673+4499722373,
        "earlier minute and SEC archives": amount("earlier_minutes.csv")+amount("earlier_sec.csv"),
        "later five-minute and SEC archives": amount("later_inputs.csv"),
        "three earlier five-minute vintages": amount("summer_inputs.csv"),
        "four facilities in 2023-25": amount("holdout_sources.csv"),
        "Nasdaq annual transfer clocks": amount("ndx_inputs.csv"),
        "Tokyo and Toronto bar samples": amount("pacific_inputs.csv"),
    }
    if (HOME/"direct_open_inputs.csv").exists():
        full["Direct 15 minute clocks"] = amount("direct_open_inputs.csv")
    print("Estimated cold transfers (decimal GB). Repeated reads included. No downloads.")
    print("Verification: 0 GB once installed.")
    for label, totals in [("primary", primary), ("supplements", full)]:
        for component, size in totals.items():
            print(f"{label:13} {component:37} {size/1e9:8.3f} GB")
    print(f"Primary only: {sum(primary.values())/1e9:.2f} GB")
    print(f"Full including primary: {(sum(primary.values())+sum(full.values()))/1e9:.2f} GB")
    print("Before retries, dependencies and optional source audits. Disk needs differ.")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("scope", nargs="?", choices=("verify", "primary", "full", "budget"), default="verify")
    cli.add_argument("--out", type=Path, help="empty output directory; default is private temporary folder")
    cli.add_argument("--from-primary", type=Path,
                     help="full only: extend an exact earlier primary build with its local decision cache")
    cli.add_argument("--download", action="store_true", help="opt into free public data downloads")
    cli.add_argument("--workers", type=int, default=1, choices=[1, 2, 3])
    cli.add_argument("--reuse-prints", action="store_true", help="allow verified reduced monthly print cache")
    args = cli.parse_args()
    if args.from_primary and args.scope != "full":
        cli.error("--from-primary requires full")
    if args.scope == "budget":
        if args.download or args.out:
            cli.error("Budget does not fetch files")
        budget()
        return
    from quick_check import verify_evidence
    verify_evidence()
    if args.scope == "verify":
        if args.download or args.out:
            cli.error("Verify reads only the checked-in outputs")
        execute("verify_stage.py")
        execute("pool_accounting.py")
        execute("fill_bounds.py", "--verify")
        execute("verify_sec.py")
        if (HOME/"ticket_checks.csv").exists():
            execute("raw_tickets.py")
        if (HOME/"mark_checks.csv.gz").exists():
            execute("verify_marks.py")
        execute("verify_extra.py")
        execute("verify_hurdle.py")
        execute("verify_windows.py")
        execute("verify_dynamic.py")
        execute("verify_breadth.py")
        execute("verify_joint_inference.py")
        execute("verify_trios.py")
        execute("verify_pools.py")
        execute("verify_edges.py")
        execute("verify_capacity.py")
        if (OUT/"test/component_summary.csv").is_file():
            execute("verify_components.py")
        if (HOME/"filing_days.csv.gz").exists():
            execute("verify_availability.py")
        if (HOME/"filing_exceptions.csv").exists():
            execute("filing_exceptions.py", "--verify")
        execute("verify_resolution.py")
        if (HOME/"grid_attribution.py").is_file():
            execute("verify_grid.py")
        if (HOME/"depth_inputs.csv").is_file():
            execute("verify_depth.py")
        execute("verify_material.py")
        execute("verify_ndx.py")
        execute("verify_turnover.py")
        execute("verify_episodes.py")
        execute("verify_dollar.py")
        execute("verify_joint.py")
        execute("verify_pacific.py")
        for kind, marker in [("accepted", "accepted_labels.csv"), ("tse", "tse_relations.csv.gz")]:
            if (HOME/marker).exists():
                execute("verify_records.py", "--only", kind)
        return
    if not __debug__:
        raise RuntimeError("Run without -O")
    CACHE.mkdir(exist_ok=True, parents=True)
    root = args.out.resolve() if args.out else Path(tempfile.mkdtemp(dir=CACHE, prefix="rebuild-"))
    root.mkdir(exist_ok=True, parents=True)
    if any(root.iterdir()) or root == OUT or OUT in root.parents:
        cli.error("--out must be an empty folder outside the published result tree")
    if args.from_primary:
        prior = args.from_primary.resolve()
        if prior in root.parents:
            cli.error("Use a new folder outside the primary build")
        require_local_run(CACHE/"runs", HOME/"local_run.sha256")
        import_primary(prior, root, OUT)
    print("Writing fresh results to", root, flush=True)
    full = args.scope == "full"
    prepare(args.download, args.workers, full)
    execute("-m", "unittest", "-q")
    if args.from_primary:
        execute("verify_stage.py", "--out", root, "--regenerated")
    else:
        primary(root)
    if full:
        supplements(root, args.download, args.workers, args.reuse_prints)
    print("Verified:", args.scope, root, flush=True)


if __name__ == "__main__":
    main()
