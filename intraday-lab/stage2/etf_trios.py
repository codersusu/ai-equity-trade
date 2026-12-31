"""Post-study ETF roster diagnostic. See PLAN §46 for the locked comparison.

Enumerate names before any pricing. Simulate accounts in parallel by trading
day, including the US settlement holidays on which markets can remain open.
The original scalar ledger is an independent check on every example path.
"""
import argparse
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd

from fund_rules import FundPanel, load_bars, make_plan
from inputs import HOME
from ledger import CAL, CAT, SEC, TAF, TIER, ETF_CLASS, due, prepare, replay_days, window_days
from pools import EQUITY, GROUPS
from scoring import OUT, publish


NAMES = sorted(EQUITY)
CORE = sorted(GROUPS["core"])
REFERENCE = "replace."+"-".join(CORE)
WINDOWS = ("develop", "validate", "test")
PROFILES = ("base", "stress", "stress_late", "cheap")
FROZEN = HOME/"trio_choice.csv"


@dataclass(frozen=True)
class Rosters:
    labels: list
    replace: np.ndarray
    expand: np.ndarray
    core: int

    @classmethod
    def create(cls):
        other = sorted(set(NAMES)-set(CORE))
        standalone = list(combinations(NAMES, 3))
        added = list(combinations(other, 3))
        labels = (["replace."+"-".join(c) for c in standalone] +
                  ["add."+"-".join(c) for c in added])
        ix = {s: i for i, s in enumerate(NAMES)}

        def codes(baskets):
            return np.array([[ix[s] for s in sorted(c)] for c in baskets], dtype=np.int16)
        assert len(standalone) == 9139 and len(added) == 7140
        return cls(labels, codes(standalone), codes([list(c)+CORE for c in added]),
                   labels.index(REFERENCE))

    def choose(self, changes):
        """Rows contain only 09:30 and 10:29 closes. -1 denotes no order."""
        orders = np.full((len(changes), len(self.labels)), -1, dtype=np.int8)
        m = len(self.replace)
        base_ids = np.arange(m)
        plus_ids = np.arange(len(self.expand))
        for d, raw in enumerate(changes):
            values = np.where(np.isfinite(raw), raw, -np.inf)
            x = values[self.replace]
            valid = np.all(x > 0., axis=1)
            winners = self.replace[base_ids, x.argmax(axis=1)]
            orders[d, :m] = np.where(valid, winners, -1)
            if valid[self.core]:
                # At least the original three are priced. Unpriced extra
                # choices are ignored, never used to cancel a core signal.
                y = values[self.expand]
                orders[d, m:] = self.expand[plus_ids, y.argmax(axis=1)]
        return orders


@dataclass(frozen=True)
class Tape:
    reference: np.ndarray
    cap: np.ndarray
    buy: np.ndarray
    sell: np.ndarray
    outage: np.ndarray


def get_quotes(which):
    start = window_days(which[0])[0]
    stop = window_days(which[-1])[-1]+1
    panel = FundPanel(stop, load_bars(stop), {}, {}, pd.DataFrame())
    days = np.arange(start, stop)
    def stack(f):
        return np.column_stack([f(panel.quotes[s]) for s in NAMES])
    with np.errstate(divide="ignore", invalid="ignore"):
        change = stack(lambda b: b.close[start:stop, 59]/b.close[start:stop, 0]-1)
    change[~CAL.full[days], :] = np.nan
    return panel, change, int(start)


def pricing(panel, start, late):
    """The clocks are locked before consulting an entry or exit print."""
    entry, exit_ = (65, 388) if late else (61, 386)
    cols = []
    for s in NAMES:
        b = panel.quotes[s]
        last = b.open[start:, exit_:390]
        seen = np.isfinite(last)
        sell = last[np.arange(len(last)), seen.argmax(axis=1)]
        gap = ~seen.any(axis=1)
        if gap.any():
            history = b.close[start:][gap]
            available = np.isfinite(history)
            index = history.shape[1]-1-available[:, ::-1].argmax(axis=1)
            sell[gap] = np.where(available.any(axis=1), history[np.arange(len(index)), index], np.nan)
        cols.append((b.close[start:, 59],
                     (.01*np.nansum(b.volume[start:, 55:60], axis=1)).astype(np.int64),
                     b.open[start:, entry], sell, gap))
    return Tape(*(np.column_stack(col) for col in zip(*cols, strict=True)))


def rounded(x):
    return np.ceil(x*100-1e-10)/100


def cash_legs(q, buy, sell, rate, gap):
    """Replicate the cent ceilings and two commissions with vector arithmetic."""
    price_in = buy*(1+rate)
    price_out = sell*(1-rate-.005*gap)
    minimum = np.maximum(1., .005*q)
    cat = rounded(CAT*q)
    debit = q*price_in+rounded(np.minimum(.01*q*price_in, minimum))+cat
    credit = q*price_out-rounded(np.minimum(.01*q*price_out, minimum)) - (
        cat+rounded(SEC*q*price_out)+rounded(np.minimum(TAF*q, 9.79)))
    return debit, credit


def batch(orders, tape, dates, start, case):
    """At most one position per day in each account, no overnight borrowing."""
    if case not in PROFILES:
        raise ValueError(case)
    charge = slice(2, 4) if case in {"stress", "stress_late"} else slice(0, 2)
    levels = ["core" if case == "cheap" else ETF_CLASS[s] for s in NAMES]
    rates = np.array([sum(TIER[level][charge]) for level in levels])*1e-4
    n = orders.shape[1]
    cash = np.full(n, 30_000.)
    nav = cash.copy()
    pending = {}
    settlement = due(False)
    high = nav.copy()
    worst = np.zeros(n)
    gross = np.zeros(n)
    r = np.zeros((len(dates), n))
    targets = np.zeros(n, dtype=int)
    filled = targets.copy()
    outages = targets.copy()
    for t, d in enumerate(dates):
        cash += pending.pop(d, 0.)
        j = d-start
        x = orders[j]
        loc = np.flatnonzero(x >= 0)
        if not len(loc):
            continue
        targets[loc] += 1
        sym = x[loc]
        ref = tape.reference[j, sym]
        if not np.all(np.isfinite(ref) & (ref > 0)):
            raise ValueError("Missing signal price")
        requested = np.minimum((.90*cash[loc]/ref).astype(np.int64), tape.cap[j, sym])
        enter = tape.buy[j, sym]
        ok = (requested > 0) & np.isfinite(enter)
        ix, code, q = loc[ok], sym[ok], requested[ok]
        a, b = enter[ok], tape.sell[j, code]
        if not np.all((a > 0) & (b > 0) & np.isfinite(b)):
            raise ValueError("Missing exit and last available mark")
        gap = tape.outage[j, code]
        debit, credit = cash_legs(q, a, b, rates[code], gap)
        ok = debit <= cash[ix]
        i, debit, credit = ix[ok], debit[ok], credit[ok]
        change = credit-debit
        filled[i] += 1
        outages[i] += gap[ok]
        gross[i] += (q*(b-a))[ok]
        r[t, i] = change/nav[i]
        cash[i] -= debit
        pending.setdefault(settlement[d], np.zeros(n))[i] += credit
        nav[i] += change
        high[i] = np.maximum(high[i], nav[i])
        worst[i] = np.minimum(worst[i], nav[i]/high[i]-1)
        assert cash.min() >= -1e-6 and nav.min() > 0
    np.testing.assert_allclose(nav, cash+sum(pending.values()), rtol=0., atol=1e-6)
    np.testing.assert_allclose(nav, 30_000.*np.prod(1+r, axis=0), rtol=0., atol=1e-6)
    drop = min(len(dates), 5)
    top = np.partition(r, -drop, axis=0)[-drop:]
    means = r.mean(axis=0)
    sd = r.std(axis=0, ddof=1)
    stats = pd.DataFrame(dict(signals=targets, trades=filled, missed=targets-filled,
        unresolved=outages, total_pct=(nav/30_000.-1)*100, max_dd_pct=worst*100,
        gross_usd=gross, fees_usd=gross-(nav-30_000.), daily_bp=means*1e4,
        sharpe=np.divide(np.sqrt(252)*means, sd, out=np.full(n, np.nan), where=sd > 0),
        ex_five_pct=(nav/30_000./np.prod(1+top, axis=0)-1)*100))
    return stats, r


def champion(labels, table):
    qualified = table[table.trades.ge(20) & table.sharpe.notna()].copy()
    qualified["basket"] = np.asarray(labels)[qualified.index]
    qualified["family"] = qualified.basket.str.split(".", regex=False).str[0]
    rank = qualified.sort_values(["family", "sharpe", "basket"], ascending=[True, False, True])
    chosen = rank.drop_duplicates("family")
    assert set(chosen.family) == {"add", "replace"}
    return chosen[["family", "basket", "signals", "trades", "total_pct", "sharpe"]].reset_index(drop=True)


def selected_ledger(panel, roster, changes, orders, start, window, title, profile, metrics, daily):
    """Rank the original and selected examples a second time without vector lookup."""
    idx = roster.labels.index(title)
    members = title.split(".")[1].split("-")
    trigger = [NAMES.index(s) for s in (CORE if title.startswith("add.") else members)]
    available = sorted(set(trigger) | {NAMES.index(s) for s in members})
    d = window_days(window)
    plans = []
    for day in d:
        row = changes[day-start]
        if not all(np.isfinite(row[i]) and row[i] > 0 for i in trigger):
            assert orders[day-start, idx] == -1
            continue
        best = min((i for i in available if np.isfinite(row[i])), key=lambda i: (-row[i], i))
        assert orders[day-start, idx] == best
        p = make_plan(panel, day, NAMES[best], 60, 386, row[best])
        assert p is not None
        plans.append(p)
    raw = prepare(plans, panel.observe)
    case = "base" if profile == "cheap" else profile
    book = replay_days(raw, 1, case, CAL.dates, d, due(False),
                       uniform_tier="core" if profile == "cheap" else None)
    a = metrics.loc[idx]
    t = book.trades.set_index("date")
    assert len(t) == a.trades and len(book.missed) == a.missed and t.outage.sum() == a.unresolved
    np.testing.assert_allclose(daily[:, idx], book.daily.ret, atol=1e-13, rtol=0.)
    np.testing.assert_allclose([t.gross.sum(), t.gross.sum()-t.pnl.sum()], [a.gross_usd, a.fees_usd],
                               atol=1e-6, rtol=0.)
    out = book.daily[["orders", "fills", "ret", "pnl"]].copy()
    out["symbol"] = pd.Series({CAL.dates[p.day]: p.symbol for p in plans}, dtype=str)
    for k in ("qty", "outage", "gross"):
        out[k] = t[k]
    out["fees"] = out.gross-out.pnl
    return out.reset_index().assign(window=window, basket=title, profile=profile)


def run(root=OUT, train=False):
    if not __debug__:
        raise RuntimeError("Run without -O")
    roster = Rosters.create()
    panel, changes, start = get_quotes(WINDOWS[:1] if train else WINDOWS)
    orders = roster.choose(changes)
    deltas, examples, tested = [], None, None
    marks = {False: pricing(panel, start, False)}
    if not train:
        marks[True] = pricing(panel, start, True)
    paths = []
    for window in (WINDOWS[:1] if train else WINDOWS):
        combined = pd.DataFrame({"window": window, "basket": roster.labels})
        for case in (PROFILES[:1] if train else PROFILES):
            table, r = batch(orders, marks[case == "stress_late"], window_days(window), start, case)
            if window == "develop" and case == "base":
                fixed = champion(roster.labels, table)
                if train:
                    if FROZEN.exists():
                        raise ValueError("Refusing to overwrite the fixed selection")
                    publish(fixed, FROZEN, precision="%.14g")
                    print(fixed.to_string(index=False), flush=True)
                    return
                recorded = pd.read_csv(FROZEN, float_precision="round_trip")
                pd.testing.assert_frame_equal(fixed, recorded, check_exact=False, rtol=1e-12, atol=1e-13)
                examples = [REFERENCE]+list(fixed.basket)
            for title in dict.fromkeys(examples):
                deltas.append(selected_ledger(panel, roster, changes, orders, start,
                    window, title, case, table, r))
            if case == "base":
                combined = pd.concat([combined, table], axis=1)
                if window == "test":
                    tested = r
            else:
                extra = table[["trades", "missed", "unresolved", "total_pct", "ex_five_pct"]]
                combined = pd.concat([combined, extra.add_prefix(case+"_")], axis=1)
            print("Verified", window, case, len(table), "accounts", flush=True)
            del r
        paths.append(combined)
    directory = root/"test"
    publish(pd.concat(paths, ignore_index=True), directory/"trio_paths.csv.gz", precision="%.12g")
    publish(pd.concat(deltas, ignore_index=True), directory/"trio_examples.csv.gz", precision="%.14g")
    del panel, orders, marks
    from trio_inference import calibrate
    calibrate(tested, roster, root)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    cli.add_argument("--train", action="store_true", help="Developer mode, only before first freeze")
    args = cli.parse_args()
    run(args.out, args.train)
