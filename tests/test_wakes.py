"""Step 13: wake losses (wind_model.py) and farms (wind_farms.py).

The wake efficiency must be the one of CERFRES_CODE's functions.generate_farm_power_curve (NO-reservoir
study, NVE runs), copied below as the reference, for the reference turbine at its own specific power."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import wind_farms as wf  # noqa: E402


# ----------------------------------------------------------------- reference (CERFRES_CODE, verbatim logic)

def _reference_farm_curve(turb_name, n_turbines, spacing_D=8.6, wake_decay=None):
    """CERFRES_CODE functions.generate_farm_power_curve (December 2026), with turbine_models' curves as
    corrected in step 14 (functions.turbine_power_table: no negative power; DOE_GE_1.5MW_77 and
    VestasV47_660kW_47 held at rated power to 25 m/s). Both sides read the same corrected table, so the
    test still checks the wake arithmetic; 2017COE_Market_Average_2.3MW_113 is a curve the correction
    leaves unchanged (turbine_models' own table)."""
    import functions
    from scipy.stats import norm
    from turbine_models.parser import Turbines
    import wind_model as wm
    turbs = Turbines()
    specs = turbs.specs(turb_name)
    group = specs.get("group", "onshore").lower()
    D = specs.get("rotor_diameter_m") or specs.get("rotor_diameter")
    k = wake_decay if wake_decay is not None else (0.04 if group == "offshore" else 0.075)
    farm_ws = np.arange(0.0, 40.0 + 0.25, 0.25)
    ws_tab, p_tab = functions.turbine_power_table(turb_name, turbs)
    interp_ws = np.linspace(ws_tab.min(), ws_tab.max(), 500)
    interp_p = np.interp(interp_ws, ws_tab, p_tab)
    bin_w = interp_ws[1] - interp_ws[0]
    std = 0.6 + 0.1 * farm_ws
    probs = norm.pdf(interp_ws[None, :], loc=farm_ws[:, None], scale=std[:, None]) * bin_w
    p_smooth = probs @ interp_p
    ct = wm.ct_from_power_curve(farm_ws, np.interp(farm_ws, ws_tab, p_tab, left=0, right=0), float(D))
    n_layout = max(int(round(n_turbines)), 2)
    G, W = wm.wake_geometry_samples(n_layout, spacing_D, k)
    deficit0 = 1 - np.sqrt(1 - ct)
    u_eff = np.clip(farm_ws[:, None] * (1 - deficit0[:, None] * G[None, :]), 0, None)
    p_eff = np.interp(u_eff, farm_ws, p_smooth)
    farm_power = (p_eff * W[None, :]).sum(axis=1) * n_turbines
    with np.errstate(divide="ignore", invalid="ignore"):
        eff = np.where(p_smooth > 0, farm_power / (p_smooth * n_turbines), 1.0)
    return p_smooth, eff


@pytest.fixture(scope="module")
def wm():
    pytest.importorskip("turbine_models")
    pytest.importorskip("scipy")
    import wind_model
    return wind_model


def test_efficiency_equals_the_no_reservoir_study_code(wm):
    bank = wm.CurveBank()
    for name, n, k in (("DOE_GE_1.5MW_77", 10, 0.075), ("2017COE_Market_Average_2.3MW_113", 37, 0.075),
                       ("IEA_15MW_240_RWT", 80, 0.035)):
        try:
            sp = bank.reference_specific_power(name)
        except Exception:
            pytest.skip(f"turbine {name} not in turbine_models")
        p_ref, eff_ref = _reference_farm_curve(name, n, wake_decay=k)
        eff = bank.efficiency(name, sp, n, k)
        np.testing.assert_allclose(eff, np.minimum(eff_ref, 1.0), rtol=1e-9, atol=1e-12)
        assert (eff <= 1.0).all() and eff.min() < 0.97          # real losses below rated speed


def test_more_turbines_lose_more_and_one_turbine_none(wm):
    bank = wm.CurveBank()
    name = "DOE_GE_1.5MW_77"
    sp = 320.0
    e1, e10, e100 = (bank.efficiency(name, sp, n, 0.075) for n in (1, 10, 100))
    assert (e1 == 1.0).all()
    mid = (wm.WS_GRID > 5) & (wm.WS_GRID < 10)
    assert (e100[mid] < e10[mid]).all() and (e10[mid] < 1).all()
    high = wm.WS_GRID > 18
    assert np.allclose(e10[high & (wm.WS_GRID < 24)], 1.0, atol=0.01)   # above rated, below cut-out: no loss


def test_bins_and_decay(wm):
    assert wm.wake_n_bin([0, 0.4, 1, 2.6, 20, 21, 100, 3000]).tolist()[:5] == [1, 1, 1, 3, 20]
    nb = wm.wake_n_bin(np.arange(21, 4000))
    assert (np.abs(nb / np.arange(21, 4000) - 1) < 0.05).all()           # bins within 5 %
    k = wm.wake_decay(np.array([10, 67, 3000, 5000, 10]), np.array([True, True, True, True, False]))
    assert k.tolist() == [0.04, 0.04, 0.03, 0.03, 0.075]
    mid = wm.wake_decay_for(np.sqrt(67 * 3000), 0.04, 0.03, 67, 3000)
    assert mid == pytest.approx(0.035)


def test_power_with_wakes_none_or_single_turbine_farms_is_step_12(wm):
    rng = np.random.default_rng(0)
    ws = rng.uniform(0, 30, (50, 4))
    base = wm.farm_set([2005, 2012, 2018, 2023], ["Onshore"] * 3 + ["Offshore hard mount"], [10, 50, 80, 400],
                       wm.REGISTER, hub=np.full(4, 100.0), specific_power=np.array([400.0, 350.0, 310.0, 370.0]))
    p0 = wm.power(ws, base)
    assert np.array_equal(wm.power(ws, base.with_farm_turbines(np.full(4, 30.0), wm.WAKES_NONE)), p0)
    assert np.array_equal(wm.power(ws, base.with_farm_turbines(np.ones(4))), p0)
    pw = wm.power(ws, base.with_farm_turbines(np.array([5.0, 20.0, 40.0, 100.0])))
    assert (pw <= p0 + 1e-12).all() and pw.sum() < p0.sum()


# ----------------------------------------------------------------- farms

def _rows(spec):
    cols = ["Country/Area", "GEM phase ID", "Latitude", "Longitude", "Installation Type", "Capacity (MW)",
            "Number of turbines", "MaStR Lokation", "GEM location ID", "Source ID", "CERFRES estimate",
            "Wind scaling location", "Status", "Start year", "Retired year"]
    return pd.DataFrame([dict(zip(cols, r)) for r in spec])


def _km(dlat):
    return dlat / 111.2


def test_grouping_by_register_ids_distance_and_no_bridging():
    on = "Onshore"
    df = _rows([
        # MaStR: two phases of one Lokation 3 km apart -> one farm; another Lokation 0.3 km away -> its own
        ("Germany", "MASTR:A1", 54.0, 9.0, on, 10, 3, "SEL1", None, "A1", None, None, "operating", 2005, None),
        ("Germany", "MASTR:A2", 54.0 + _km(3), 9.0, on, 20, 5, "SEL1", None, "A2", None, None, "operating", 2016, None),
        ("Germany", "MASTR:B1", 54.0 + _km(0.3), 9.0, on, 6, 2, "SEL2", None, "B1", None, None, "operating", 2010, None),
        # MaStR without Lokation between them: joins one farm only (the nearest), never bridges two
        ("Germany", "MASTR:C1", 54.0 + _km(0.2), 9.0, on, 2, 1, None, None, "C1", None, None, "operating", 2001, None),
        # ENS: single linkage at 1.5 km among themselves; 1.4 + 1.4 km chain -> one farm; 1.7 km -> apart
        ("Denmark", "ENS:1", 56.0, 8.0, on, 2, 1, None, None, "1", None, None, "operating", 2000, None),
        ("Denmark", "ENS:2", 56.0 + _km(1.4), 8.0, on, 2, 1, None, None, "2", None, None, "operating", 2000, None),
        ("Denmark", "ENS:3", 56.0 + _km(2.8), 8.0, on, 2, 1, None, None, "3", None, None, "operating", 2000, None),
        ("Denmark", "ENS:4", 56.0 + _km(4.5), 8.0, on, 2, 1, None, None, "4", None, None, "operating", 2000, None),
        # offshore links at 3 km; not with onshore rows
        ("Denmark", "ENS:5", 56.0 + _km(4.5), 8.0 + 0.001, "Offshore hard mount", 3, 1, None, None, "5", None, None,
         "operating", 2000, None),
        # GEM: one location ID in two places 40 km apart -> two farms
        ("Spain", "G1", 40.0, -3.0, on, 50, None, None, "L1", "G1", None, None, "operating", 2005, None),
        ("Spain", "G2", 40.0 + _km(40), -3.0, on, 30, None, None, "L1", "G2", None, None, "operating", 2006, None),
        ("Spain", "G3", 40.0 + _km(0.5), -3.0, on, 30, None, None, "L3", "G3", None, None, "operating", 2006, None),
        # CERFRES estimate rows: at farm G1 (joins it, adds no turbines) and on a grid point (alone)
        ("Spain", "WSCALE:1", 40.0, -3.0, on, 12, None, None, None, None, True, "G1", "operating", 2005, None),
        ("Spain", "WSCALE:2", 41.0, -3.0, on, 99, None, None, None, None, True, "grid:41.00N3.00W", "operating", 2005, None),
    ])
    farm = wf.farm_groups(df)
    f = dict(zip(df["GEM phase ID"], farm))
    assert f["MASTR:A1"] == f["MASTR:A2"] != f["MASTR:B1"]
    assert f["MASTR:C1"] == f["MASTR:B1"]          # 0.1 km from B1, 0.2 km from A1: the nearest only
    assert f["ENS:1"] == f["ENS:2"] == f["ENS:3"] != f["ENS:4"]
    assert f["ENS:5"] not in (f["ENS:4"],)
    assert f["G1"] != f["G2"] and f["G3"] != f["G1"]
    assert f["WSCALE:1"] == f["G1"] and f["WSCALE:2"] not in set(f[k] for k in f if k != "WSCALE:2")
    # turbines: MaStR counts; GEM capacity / reference rating (2 MW here); estimate rows add none
    nt = wf.row_turbines(df, np.full(len(df), 2.0))
    assert nt.tolist()[:3] == [3, 5, 2] and nt[9] == 25.0
    counted_2015 = np.array([y <= 2015 for y in df["Start year"]])
    n15 = dict(zip(df["GEM phase ID"], wf.farm_turbines(df, farm, nt, counted_2015)))
    n25 = dict(zip(df["GEM phase ID"], wf.farm_turbines(df, farm, nt, np.ones(len(df), bool))))
    assert n15["MASTR:A1"] == 3 and n25["MASTR:A1"] == 8     # the 2016 phase counts only from 2016
    assert n25["MASTR:B1"] == n25["MASTR:C1"] == 3
    assert n25["G1"] == 25.0 and n25["WSCALE:1"] == 25.0
    # the grid-point estimate row: the capacity-weighted median real farm of Spain onshore
    # (farms of 15, 15 and 25 turbines with 30, 30 and 50 MW)
    assert n25["WSCALE:2"] == 15.0
    assert farm.name == wf.FARM_COL and (farm.index == df.index).all()
