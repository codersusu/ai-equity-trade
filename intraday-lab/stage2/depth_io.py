"""Archive only registered clocks to compare the July TAQ sample and FINRA coverage."""
import argparse
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from inputs import CACHE, HOME, PARENT
from nbbo_events import states
from nbbo_io import DAYS
from scoring import publish
import venue_data as tape

MONTH = "2026-07"
FOLDER = CACHE/"depth"
PIN = HOME/"depth_inputs.csv"
HEAD = ["file", "url", "month", "center", "bytes", "sha256", "rows"]


def legacy():
    names = pd.read_csv(PARENT/"stocks.csv", keep_default_na=False).symbol.tolist()
    assert len(set(names)) == len(names) == 65
    return {(pd.Timestamp(day), name, t) for day in DAYS for name in names for t in (16, 385)}


def targets():
    x = states()
    assert len(x[x.shock & x.pool.eq("original")]) == 331
    cells = legacy()
    cells.update((pd.Timestamp(d), s, m) for d, s in zip(x.day, x.symbol, strict=True) for m in (16, 385))
    table = pd.DataFrame(sorted(cells), columns=["date", "symbol", "minute"])
    table["key"] = table.symbol+"|"+table.date.dt.strftime("%Y%m%d")+"|"+table.minute.map(
        lambda m: tape.clock(tape.START+60*m))
    assert table.key.is_unique and table.date.nunique() == 2
    return table


def build(download=False, resume=False, workers=1):
    FOLDER.mkdir(exist_ok=True, parents=True)
    ref = pd.read_csv(tape.PIN)
    check = ref.loc[ref.month.eq(MONTH), HEAD].reset_index(drop=True)
    registry = tape.sources()
    selection = targets()
    print("Selected", len(selection), "stock minutes including all 65 overlap controls", flush=True)
    jobs = list(registry.loc[registry.month.eq(MONTH)].itertuples())
    with ThreadPoolExecutor(workers) as pool:
        futures = [pool.submit(tape.reduce_file, r, selection, download, resume, folder=FOLDER,
                               pin=PIN if PIN.exists() else tape.PIN) for r in jobs]
        rows = [f.result() for f in futures]
    table = pd.concat(rows, ignore_index=True).sort_values("file").reset_index(drop=True)
    assert len(table) == 7 and table.file.is_unique
    pd.testing.assert_frame_equal(table[HEAD], check)
    if PIN.exists():
        pd.testing.assert_frame_equal(table, pd.read_csv(PIN))
    else:
        publish(table, FOLDER/PIN.name)
    print("Verified", len(table), "July archives,", table.rows.sum(), "rows", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--resume", action="store_true")
    cli.add_argument("--workers", type=int, default=1, choices=[1, 2])
    build(**vars(cli.parse_args()))
