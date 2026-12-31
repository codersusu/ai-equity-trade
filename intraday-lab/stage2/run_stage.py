"""Two-pass historical evaluation. A verified validation record precedes test."""
import argparse
from pathlib import Path
import time

import pandas as pd

from inputs import CACHE, sha
from ledger import CASES, replay, slots_for
from panels import materialize
from scoring import (OUT, admission, by_name, compare, evaluate, infer, publish,
                     risk_diagnostics, train)
from stats import holm


def hashes(root):
    return "".join(f"{sha(p)}  {p.relative_to(root).as_posix()}\n"
                   for p in sorted(root.rglob("*")) if p.is_file())


def check_validation(root):
    mark = root/"validation.sha256"
    if not mark.exists() or mark.read_text() != hashes(root/"validate"):
        raise ValueError("Missing or modified validation snapshot")
    return pd.read_csv(root/"validate"/"summary.csv")


def extend_ledger(model, which, book, regimes, catalogs):
    out = catalogs
    labels = {"window": which, "rule": model}
    out["regimes"].extend([{**labels, **z} for z in risk_diagnostics(book, regimes)])
    out["concentration"].extend([{**labels, **z} for z in by_name(book)])
    row = book.trades.copy()
    row.insert(0, "rule", model)
    row.insert(0, "window", which)
    # No tape levels or raw volumes in the released reconstruction ledger.
    out["trades"].append(row.drop(columns=["notional", "liquidity", "score"]))
    out["missed"].append(book.missed.assign(**labels))


def evaluate_window(scope, which, main, single, peers, groups):
    score, fund_score = [], []
    primary, report, controls = {}, {}, {}
    expanded = {}
    out = {k: [] for k in ("regimes", "concentration", "trades", "missed")}
    private = CACHE/"runs"/scope.name
    ledgers = []
    for name in sorted(main):
        for case in CASES:
            book = replay(main[name], slots_for(name), which, case)
            score.append(dict(window=which, rule=name, scenario=case, **evaluate(book)))
            expanded[f"{name}/{case}"] = book.daily.ret
            if case == "base":
                primary[name] = book.daily.ret
                extend_ledger(name, which, book, groups, out)
                ledgers.append(book.trades.assign(rule=name))
    folder = scope/which
    folder.mkdir(exist_ok=True, parents=True)
    full = pd.concat(ledgers, ignore_index=True)
    full.to_parquet(private/f"{which}_ledger.parquet", compression="zstd", index=False)
    for k in ["trades", "missed"]:
        # Empty per-rule miss frames need not participate in dtype inference.
        combined = pd.concat([frame for frame in out[k] if len(frame)] or out[k][:1], ignore_index=True)
        publish(combined, folder/f"{k}.csv.gz", precision="%.12g")
    for k in ["regimes", "concentration"]:
        publish(pd.DataFrame(out[k]), folder/f"{k}.csv.gz")
    publish(pd.DataFrame(expanded).reset_index(names="date"), folder/"daily.csv.gz", precision="%.16g")
    for name in sorted(single):
        book = replay(single[name], 1, which)
        fund_score.append(dict(rule=name, **evaluate(book)))
        report[name] = book.daily.ret
    for name in sorted(peers):
        book = replay(peers[name], 3, which)
        controls[name] = book.daily.ret
    publish(pd.DataFrame(controls).reset_index(names="date"), folder/"no_202.csv.gz", precision="%.16g")
    publish(pd.DataFrame(report).reset_index(names="date"), folder/"single_daily.csv.gz",
            precision="%.16g")
    singles = pd.DataFrame(fund_score)
    summary = pd.DataFrame(score)
    if which == "test":
        main_test = infer(primary, "primary")
        single_test = infer(report, "diagnostic")
        both = pd.concat([main_test, single_test], ignore_index=True)
        both["holm_all_198"] = holm(both.p.to_numpy())
        publish(both, folder/"inference.csv", precision="%.14g")
        publish(compare(primary), folder/"paired.csv", precision="%.14g")
        validation = check_validation(scope.parent)
        publish(admission(validation, summary, main_test), folder/"admission.csv")
    publish(singles, folder/"single.csv")
    return summary


def entire_range(scope, main):
    # Descriptive only: fitted identities are chosen using part of this span.
    scores, annual, calendar = [], [], {}
    for name in sorted(main):
        for case in ["base", "free", "stress", "stress_late", "historical"]:
            book = replay(main[name], slots_for(name), "full", case)
            scores.append(dict(rule=name, scenario=case, **evaluate(book)))
            calendar[f"{name}/{case}"] = book.daily.ret
            if case == "base":
                annual.extend([dict(rule=name, **z) for z in risk_diagnostics(book, {})])
    publish(pd.DataFrame(scores), scope/"continuous.csv")
    publish(pd.DataFrame(annual), scope/"years.csv")
    publish(pd.DataFrame(calendar).reset_index(names="date"), scope/"continuous_daily.csv.gz",
            precision="%.16g")


def run(phase, root, reuse):
    if phase == "test":
        check_validation(root)
    tic = time.monotonic()
    scope = root/phase
    main, single, peers, groups = materialize(phase, scope/"audit", reuse=reuse)
    print("Panels checked in", round(time.monotonic()-tic, 1), flush=True)
    # Refit on the development subset even when later dates are present.
    table, candidates = train(single)
    for name, actual in [("selection", candidates), ("training", table)]:
        expected = pd.read_csv(OUT/f"{name}.csv")
        pd.testing.assert_frame_equal(actual.reset_index(drop=True), expected, rtol=1e-8, atol=1e-8,
                                      check_dtype=False)
    scores = []
    for which in (["develop", "validate"] if phase == "validate" else ["test"]):
        scores.append(evaluate_window(scope, which, main, single, peers, groups))
        print(which, round(time.monotonic()-tic, 1), flush=True)
    publish(pd.concat(scores, ignore_index=True), scope/"summary.csv", precision="%.14g")
    if phase == "validate":
        (root/"validation.sha256").write_text(hashes(scope))
    else:
        entire_range(scope, main)
    print("Done", phase, round(time.monotonic()-tic, 1), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("phase", choices=["validate", "test"])
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    cli.add_argument("--reuse", action="store_true", help="use private, verified local decision panel")
    run(**vars(cli.parse_args()))
