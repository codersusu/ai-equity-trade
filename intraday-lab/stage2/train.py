"""Only the earliest time block can select ETF identities."""
import argparse
from pathlib import Path

import pandas as pd

from bars import MONTHS, verify
from fund_rules import fund_plans, load_panel, observe_plans
from ledger import WINDOWS
from scoring import OUT, publish, train


def run(root):
    cutoff = WINDOWS["develop"][1]
    verify([x for x in MONTHS if x <= cutoff[:7]])
    panel = load_panel(cutoff)
    _, single = fund_plans(panel)
    data = observe_plans(panel, single)
    table, selected = train(data)
    publish(table, root/"training.csv")
    publish(selected, root/"selection.csv")
    if root != OUT and (OUT/"selection.csv").exists():
        pd.testing.assert_frame_equal(pd.read_csv(OUT/"selection.csv"), pd.read_csv(root/"selection.csv"))
    print(selected.to_string(index=False), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
