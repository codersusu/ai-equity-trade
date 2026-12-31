"""Share one monthly feature read across five independent replays.

Individual scripts still work without this runner. Only filtered rows and
the corresponding prices (kept separately) survive the monthly loop. No
cache is read or written across runs by this module. The full command
compares the new bytes against the previous standalone runs.
"""
import argparse
from collections import defaultdict
from pathlib import Path

import availability
import gap_edges
import news_pools
import opening_capacity
import pool_components
from scoring import OUT

INCLUDE_COMPONENTS = (OUT/"test/component_summary.csv").is_file()


class Panels:
    def __init__(self):
        self.calendar = {}
        self.samples = defaultdict(list)

    def visit(self, old, cal, grid, marks):
        self.calendar[old] = cal
        gates = [gap_edges.envelope, opening_capacity.broad]
        if INCLUDE_COMPONENTS:
            gates.append(pool_components.disclosed)
        for gate in gates:
            sample = gap_edges.sample_month(cal, grid, marks, gate)
            self.samples[gate, old].append(sample)

    def streams(self, gate):
        result = []
        for old in (True, False):
            sample = self.samples.pop((gate, old))
            result.append(tuple(gap_edges.periods(old, self.calendar[old], sample)))
        result.append(tuple(gap_edges.short_history(gate)))
        return tuple(result)


def run(root=OUT):
    panels = Panels()
    news_pools.run(root, on_grid=panels.visit)
    gap_edges.run(root, panels.streams(gap_edges.envelope))
    streams = panels.streams(opening_capacity.broad)
    opening_capacity.run(root, streams)
    availability.run(root, streams)
    if INCLUDE_COMPONENTS:
        pool_components.run(root, panels.streams(pool_components.disclosed))
    assert not panels.samples


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
