"""wind_turbines.py (step 12): register hub heights and specific powers, the typical values per
build-year class, the pooling limits that keep single farms from being read off, and the table in
data/."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import wind_turbines as wt  # noqa: E402


def _rows(**cols) -> pd.DataFrame:
    n = len(next(iter(cols.values())))
    base = {"Country/Area": ["Germany"] * n, "Installation Type": ["Onshore"] * n, "Status": ["operating"] * n,
            "Start year": [2012.0] * n, "GEM phase ID": [f"MASTR:{i}" for i in range(n)]}
    base.update(cols)
    return pd.DataFrame(base)


def test_register_values_and_limits():
    rotor = 2 * np.sqrt(3e6 / (np.pi * 300.0))          # 3 MW turbines at 300 W/m2
    df = _rows(**{"Capacity (MW)": [6.0, 6.0, 6.0, 0.06, 6.0, 6.0],
                  "Number of turbines": [2, 2, 2, 2, np.nan, 2],
                  "Rotor diameter (m)": [rotor, rotor, rotor / 3, rotor, rotor, rotor],
                  "Hub height (m)": [120.0, 20.0, 200.0, 250.0, 15.0, 120.0],
                  "Rotor source": [None, None, None, None, None, wt.MAPPED_ROTOR_SOURCE]})
    hub, sp = wt.register_values(df)
    assert sp[0] == pytest.approx(300.0) and sp[1] == pytest.approx(300.0)
    assert np.isnan(sp[2]) and np.isnan(sp[3]) and np.isnan(sp[4])     # 2700 and 3 W/m2; no turbine count
    assert hub[0] == 120.0 and np.isnan(hub[1]) and hub[2] == 200.0 and np.isnan(hub[3]) and np.isnan(hub[4])
    assert np.isnan(hub[5]) and np.isnan(sp[5])                           # REPD: rotor from the mapping


def test_synthetic_and_estimate_rows_are_not_register_values():
    df = _rows(**{"Capacity (MW)": [6.0, 6.0], "Number of turbines": [2, 2], "Rotor diameter (m)": [80.0, 80.0],
                  "Hub height (m)": [80.0, 80.0], "GEM phase ID": ["SYNTH_DE:1", "MASTR:2"],
                  "CERFRES estimate": [False, True]})
    hub, sp = wt.register_values(df)
    assert np.isnan(hub).all() and np.isnan(sp).all()


def test_tip_height_gives_the_hub_with_the_typical_specific_power():
    df = _rows(**{"Capacity (MW)": [30.0, 30.0, 30.0], "Number of turbines": [10, 10, 10],
                  "Tip height (m)": [150.0, 400.0, np.nan], "Turbine capacity (MW)": [3.0, 3.0, 3.0]})
    hub = wt.tip_height_hub(df, np.full(3, 300.0))
    rotor = 2 * np.sqrt(3e6 / (np.pi * 300.0))
    assert hub[0] == pytest.approx(150.0 - rotor / 2) and np.isnan(hub[1:]).all()


def _pool(n_per=12, countries=("DE", "DK", "FR"), years=(1998, 2003, 2008, 2013, 2017, 2020, 2023)):
    rows = []
    for c in countries:
        for y in years:
            for i in range(n_per):
                rows.append((c, y, 10.0 + i, 300.0 + y - 2000 + i, 50.0 + (y - 1990) * 3))
    a = np.array(rows, dtype=object)
    return wt.PoolInputs(cap=a[:, 2].astype(float), hub=a[:, 4].astype(float), sp=a[:, 3].astype(float),
                         bucket=np.full(len(a), wt.ONSHORE, dtype=object), year=a[:, 1].astype(int),
                         country=a[:, 0])


def test_build_table_weighted_means_and_merging():
    p = _pool()
    off = wt.PoolInputs(cap=np.full(36, 100.0), hub=np.full(36, 100.0), sp=np.full(36, 380.0),
                        bucket=np.full(36, wt.OFFSHORE, dtype=object), year=np.repeat([2003, 2012, 2021], 12),
                        country=np.tile(["DE", "DK", "NO"], 12))
    cat = lambda f: np.concatenate([getattr(p, f), getattr(off, f)])  # noqa: E731
    t = wt.build_table(cat("cap"), cat("hub"), cat("sp"), cat("bucket"), cat("year"), cat("country"))
    on = t[t["Bucket"] == wt.ONSHORE]
    assert len(on) == len(wt.YEAR_CLASSES[wt.ONSHORE])
    first = on.iloc[0]
    m = p.year == 1998
    assert first["Specific power (W/m2)"] == round(np.average(p.sp[m], weights=p.cap[m]))
    assert first["MW (specific power)"] == round(p.cap[m].sum()) and first["Countries"] == "DE DK FR"
    assert pd.isna(first["First year"]) and first["Last year"] == 2000
    offs = t[t["Bucket"] == wt.OFFSHORE]
    # offshore rows in 2003, 2012 and 2021 only: the empty classes are merged into their neighbours
    assert 1 <= len(offs) <= 3 and offs["MW (specific power)"].sum() == 3600
    assert (t["Largest row share"] <= wt.MAX_ROW_SHARE).all()
    for col in ("Rows (specific power)", "Rows (hub height)"):
        assert (t[col] >= wt.MIN_ROWS).all()
    assert all(len(c.split()) >= wt.MIN_COUNTRIES for c in t["Countries"])


def test_a_class_with_one_dominant_farm_or_two_countries_is_merged():
    p = _pool(countries=("DE", "DK", "FR"))
    big = 1 + np.flatnonzero(p.year == 2023)[0]
    p.cap[big] = 700.0                                   # one farm would make up > half of 2022+
    y20 = p.year == 2020
    p.country[y20] = np.where(p.country[y20] == "FR", "DK", p.country[y20])   # 2019-2021: two countries
    with pytest.raises(ValueError):                      # no offshore rows at all: the bucket cannot be built
        wt.build_table(p.cap, p.hub, p.sp, p.bucket, p.year, p.country)
    off = dict(cap=np.full(36, 100.0), hub=np.full(36, 100.0), sp=np.full(36, 380.0),
               bucket=np.full(36, wt.OFFSHORE, dtype=object), year=np.repeat([2003, 2012, 2021], 12),
               country=np.tile(np.array(["DE", "DK", "NO"], dtype=object), 12))
    t = wt.build_table(*(np.concatenate([getattr(p, k), off[k]]) for k in ("cap", "hub", "sp", "bucket", "year", "country")))
    on = t[t["Bucket"] == wt.ONSHORE]
    assert on["Last year"].isna().sum() == 1
    last = on[on["Last year"].isna()].iloc[0]
    assert last["First year"] <= 2019                    # 2019-2021 (two countries) and 2022+ (one big farm) merged
    assert last["Largest row share"] <= wt.MAX_ROW_SHARE
    assert all(len(c.split()) >= wt.MIN_COUNTRIES for c in t["Countries"])


def test_lookup_and_attributes():
    table = wt.TypicalTable(pd.DataFrame([
        {"Bucket": "onshore", "First year": pd.NA, "Last year": 2010, "Specific power (W/m2)": 400, "Hub height (m)": 80.0},
        {"Bucket": "onshore", "First year": 2011, "Last year": pd.NA, "Specific power (W/m2)": 300, "Hub height (m)": 120.0},
        {"Bucket": "offshore", "First year": pd.NA, "Last year": pd.NA, "Specific power (W/m2)": 370, "Hub height (m)": 100.0},
    ]))
    rotor = 2 * np.sqrt(3e6 / (np.pi * 350.0))
    df = _rows(**{"Capacity (MW)": [6.0, 6.0, 6.0, 30.0], "Number of turbines": [2, np.nan, 2, 10],
                  "Rotor diameter (m)": [rotor, np.nan, rotor, np.nan], "Hub height (m)": [130.0, np.nan, 10.0, np.nan],
                  "Start year": [2015.0, np.nan, 2005.0, 2018.0],
                  "Installation Type": ["Onshore", "Offshore hard mount", "Onshore", "Offshore hard mount"],
                  "Tip height (m)": [np.nan, np.nan, np.nan, 180.0], "Turbine capacity (MW)": [np.nan, np.nan, np.nan, 3.0]})
    a = wt.attributes(df, 2013, table)
    assert a.specific_power[0] == pytest.approx(350.0) and a.hub_m[0] == 130.0
    assert a.specific_power[1] == 370 and a.hub_m[1] == 100.0 and a.sp_source[1] == wt.TYPICAL
    assert a.specific_power[2] == pytest.approx(350.0) and a.hub_m[2] == 80.0 and a.hub_source[2] == wt.TYPICAL
    assert a.specific_power[3] == 370 and a.hub_source[3] == wt.TIP_HEIGHT
    assert a.hub_m[3] == pytest.approx(180.0 - np.sqrt(4 * 3e6 / (np.pi * 370)) / 2)


def test_repository_table():
    """data/wind_turbine_typical.csv: both buckets, every build year covered once, the pooling
    limits met, plausible values."""
    t = wt.TypicalTable.read(config.WIND_TURBINE_TYPICAL_CSV).table
    for b in wt.BUCKETS:
        sub = t[t["Bucket"] == b].reset_index(drop=True)
        assert pd.isna(sub.loc[0, "First year"]) and pd.isna(sub.loc[len(sub) - 1, "Last year"])
        for i in range(1, len(sub)):
            assert sub.loc[i, "First year"] == sub.loc[i - 1, "Last year"] + 1
    assert t["Specific power (W/m2)"].between(wt.SP_MIN, wt.SP_MAX).all()
    assert t["Hub height (m)"].between(wt.HUB_MIN, wt.HUB_MAX).all()
    assert (t[["Rows (specific power)", "Rows (hub height)"]] >= wt.MIN_ROWS).all().all()
    assert (t[["MW (specific power)", "MW (hub height)"]] >= wt.MIN_MW).all().all()
    assert (t["Largest row share"] <= wt.MAX_ROW_SHARE).all()
    assert all(len(str(c).split()) >= wt.MIN_COUNTRIES for c in t["Countries"])
    years = np.arange(1980, 2031)
    for b in wt.BUCKETS:
        sp, hub = wt.TypicalTable(t).lookup(np.full(len(years), b, dtype=object), years)
        assert np.isfinite(sp).all() and np.isfinite(hub).all()
