"""scripts/pecd_farms_qa.py: zone means and scores per farm."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import pecd_farms_qa as pf


def test_zone_mean_is_weighted_by_capacity():
    power = pd.DataFrame({"1": [10.0, 0.0], "2": [30.0, 30.0], "3": [5.0, 1.0]})
    mw = pd.Series({"1": 10.0, "2": 90.0, "3": 10.0})
    zone = pd.Series({"1": "A", "2": "A", "3": "B"})
    got = pf.zone_means(power, mw, zone)
    np.testing.assert_allclose(got["A"], [0.4, 0.3])
    np.testing.assert_allclose(got["B"], [0.5, 0.1])


def test_scores():
    n, rng = 500, np.random.default_rng(1)
    time = pd.date_range("2023-01-01", periods=n, freq="h")
    o = {p: rng.uniform(0.2, 0.6, n) for p in "12"}
    zone = (o["1"] * 10 + o["2"] * 30) / 40
    d = pd.concat([pd.DataFrame({"plant": p, "time": time, "zone_name": "A", "mw": mw, "o": o[p],
                                 "farm": o[p] * 0.5, "zone": zone, "pecd": o[p] + 0.1})
                   for p, mw in (("1", 10.0), ("2", 30.0))], ignore_index=True)
    x = pf.scores(d)
    assert list(x.index) == ["1", "2"]
    np.testing.assert_allclose(x["r"][["farm", "pecd"]], 1)
    np.testing.assert_allclose(x["NMAE", "pecd"], 0.1)
    np.testing.assert_allclose(x["FB", "farm"], -2 / 3)
    np.testing.assert_allclose(x["scaled", "farm"], 0, atol=1e-12)   # only the mean is wrong
    assert (x["r", "zone"] < 0.99).all()
    # the deviation from the zone mean is compared with the reported one
    exact = pf.scores(d.assign(farm=d.o))
    assert exact["differences", "farm"].to_numpy() == pytest.approx(1)
