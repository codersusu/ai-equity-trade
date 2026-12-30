"""Generate deterministic aggregate exhibits. Local daily ledgers stay in .cache."""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd
import daily
import metrics
import minute
import sources

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / ".cache"
OUT = ROOT / "results"
PERIODS = {"development": (2009, 2016), "validation": (2017, 2021),
           "holdout": (2022, 2025), "extension": (2026, 2026)}
CASES = ["zero", "free", "net", "stress", "small", "historic", "late", "miss", "adverse"]


def run(preview=False):
    sources.verify()
    out = CACHE / "preliminary" if preview else OUT
    out.mkdir(exist_ok=True)
    (CACHE / "ledgers").mkdir(exist_ok=True)
    periods = dict(list(PERIODS.items())[:2]) if preview else PERIODS
    panels, trials, years, costs, bands, quality, holes, breadth = ([] for _ in range(8))

    def store(name, rows):
        pd.DataFrame(rows).to_csv(out / (name + ".csv"), index=False, float_format="%.9g")

    def record(symbol, rule, phase, f):
        key = dict(ticker=symbol, rule=rule, period=phase)
        if f.empty or not f.index.is_unique or not f.index.is_monotonic_increasing:
            raise ValueError(f"{key} invalid session index")
        if f[["gross", "net", "stress", "benchmark"]].isna().any().any():
            raise ValueError(f"{key} invalid returns")
        if (f.trade & ~f.signal).any() or (f.loc[~f.trade, "net"] != 0).any():
            raise ValueError(f"{key} unrequested trade")
        f.to_csv(CACHE / "ledgers" / f"{symbol}_{rule}_{phase}.csv", index_label="date")
        common = dict(**key, **metrics.summary(f),
                      stress_pct=100*metrics.compound(f.stress),
                      zero_pct=100*metrics.compound(f.zero if "zero" in f else f.gross))
        if symbol in minute.GROUP or symbol in daily.SECTORS:
            breadth.append(dict(**common, sector=minute.GROUP.get(symbol, symbol)))
            return
        panels.append(common)
        for year, sub in f.groupby(f.index.year):
            years.append(dict(**key, year=year, **metrics.summary(sub)))
        if "qty" in f:
            for case in CASES:
                costs.append(dict(**key, scenario=case, **metrics.stats(f[case])))
            for regime in ["below_1pct", "at_least_1pct", "unknown"]:
                sub = f.loc[f.regime == regime]
                if sub.trade.any():
                    bands.append(dict(**key, regime=regime, **metrics.summary(sub)))
        if phase == "holdout":
            trial = dict(**common, **metrics.contrast(f))
            if "qty" in f:
                part = f.loc[f.trade, ["entry_share", "exit_share"]].max(axis=1)
                trial.update(late_pct=100*metrics.compound(f.late),
                             p99_bar_share_pct=100*part.quantile(.99),
                             max_bar_share_pct=100*part.max(), delayed_exits=int((f.exit_delay > 0).sum()))
            else:
                trial.update(delayed_exits=int(f.delayed_exit.sum()) if "delayed_exit" in f else 0)
            trials.append(trial)

    for args in minute.universes(CACHE):
        symbol, step = args[:2]
        if preview and step == 5:
            break
        sessions, bars, audit, misses = minute.prepare(*args)
        if step == 1:
            print(f"{symbol} prepared, {audit['missing_bars']} missing", flush=True)
        for date, count in misses.items():
            holes.append(dict(ticker=symbol, date=date.date(), missing_bars=count))
        quality.append(audit)
        audit["status"] = "included"
        if symbol == "AMGN":
            audit["status"] = "quarantined: 2023-12-08 15:55 zero volume"
            continue
        width = ((bars["high"].loc[:, :30-step].max(axis=1, skipna=False)
                  - bars["low"].loc[:, :30-step].min(axis=1, skipna=False)) / bars["open"][0])
        regime = pd.Series(np.select([width < .01, width >= .01],
                                     ["below_1pct", "at_least_1pct"], "unknown"), index=width.index)
        for rule, active in minute.signals(bars, step).items():
            win = minute.window(bars, rule, step)
            if step == 5:
                record(symbol, rule, "breadth", minute.fixed(win, active, sessions, 10))
                continue
            for phase, (first, last) in periods.items():
                dates = sessions[(sessions.year >= first) & (sessions.year <= last)]
                if dates.empty:
                    continue
                choices = win.index.intersection(dates)
                w, a = win.loc[choices], active.loc[choices]
                if symbol == "SPY":
                    later = minute.window(bars, rule, step, late=True).loc[choices]
                    f = minute.scenarios(w, later, a, dates)
                    f["regime"] = regime.reindex(dates, fill_value="unknown")
                else:
                    f = minute.fixed(w, a, dates, 4)
                record(symbol, rule, phase, f)

    daily_panels, daily_audit = daily.build_daily(CACHE)
    for (symbol, rule), frame in daily_panels.items():
        for phase, (first, last) in periods.items():
            sub = frame.loc[str(first):str(last)]
            if not sub.empty:
                record(symbol, rule, phase, sub)
    if not preview:
        hold = pd.DataFrame(trials)
        if len(hold) != 22 or hold.duplicated(["ticker", "rule"]).any():
            raise ValueError("Unexpected multiplicity family")
        hold["p_holm"] = metrics.holm(hold.p_raw)
        store("holdout", hold)
    store("periods", panels)
    store("annual", years)
    store("execution", costs)
    store("regime", bands)
    store("breadth", breadth)
    store("minute_quality", quality)
    store("missing", holes)
    store("daily_quality", daily_audit)
    print(f"Exhibits written to {out}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preliminary", action="store_true", help="development and validation only")
    run(parser.parse_args().preliminary)
