"""Fixed tickets, partial entry, constrained exit and closed-market examples."""
from types import SimpleNamespace
import unittest

import numpy as np
import pandas as pd

from joint_pressure import Case, execute, FIELDS, one_path
from verify_joint import costs


def event(**kwargs):
    row = dict(symbol="XY", c14=100., cap15=120, o16=100., v16=20000., x385=104.,
               v385=50000., t385=385, o20=99., v20=1010., x387=103., v387=990., t387=387)
    return SimpleNamespace(**{**row, **kwargs})


class TestJointReplay(unittest.TestCase):
    def test_partial_and_exit_penalty_are_cumulative(self):
        debit, credit, values = execute(event(), 10000., Case(30000, 10, True, True))
        row = dict(zip(FIELDS, values, strict=True))
        self.assertEqual((row["requested"], row["qty"], row["over_exit"]), (90, 10, 1))
        self.assertAlmostEqual(row["surcharge"], 1.03)
        self.assertAlmostEqual(row["friction"], 2.02)
        self.assertAlmostEqual(row["pnl"], credit-debit)
        costs(pd.DataFrame([row]))

    def test_fewer_than_one_hundred_shares_has_zero_fill(self):
        _, _, values = execute(event(v20=99.), 10000., Case(30000, 15, True, True))
        self.assertEqual(values[0], "thin")
        self.assertEqual(values[3], 0)
        self.assertEqual(values[-1], 0.)

    def test_missing_exit_is_not_a_free_sale(self):
        _, _, values = execute(event(t387=390, v387=np.nan), 10000., Case(30000, 10, True, True))
        row = dict(zip(FIELDS, values, strict=True))
        self.assertEqual(row["outage"], 1)
        self.assertAlmostEqual(row["failure"], 5.15)
        costs(pd.DataFrame([row]))

    def test_cannot_reuse_proceeds_awaiting_settlement(self):
        schedule = {"1": [event(symbol=s) for s in ("X", "Y", "Z")], "2": [event()], "3": [event()]}
        _, log = one_path([("1", "3"), ("2", "3"), ("3", "4")], schedule,
                          Case(30000, 4, False, False), details=True)
        self.assertEqual(list(log.qty)[:3], [90]*3)
        self.assertLess(log.qty.iat[3], 10)
        self.assertGreater(log.qty.iat[4], 90)
