"""Step 13: rating relations (UK turbines), PV de-accumulation, the IDW longitude wrap for solar,
duplicate REPD/GEM rows, the per-farm wind series and their exclusion from the release."""
from __future__ import annotations

import sys
import types
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import wind_turbines as wt  # noqa: E402

CLASSES = pd.DataFrame({"Bucket": ["onshore", "onshore", "offshore"], "First year": [None, 2011, None],
                        "Last year": [2010, None, None]})


def _synthetic_pool(seed=0, n=400):
    rng = np.random.default_rng(seed)
    b = np.where(rng.random(n) < 0.8, "onshore", "offshore").astype(object)
    year = rng.integers(1995, 2025, n)
    rating = np.exp(rng.uniform(np.log(600), np.log(6000), n))
    icpt = np.where(b == "offshore", 0.75, np.where(year <= 2010, 0.9, 1.05))
    rotor = np.exp(icpt + 0.46 * np.log(rating))
    hub = np.exp(np.where(b == "offshore", 0.8, 1.1) + 0.77 * np.log(rotor))
    return wt.RelationInputs(cap=rng.uniform(1, 50, n), rating_kw=rating, rotor=rotor, hub=hub, bucket=b, year=year,
                             country=rng.choice(np.array(["DE", "DK", "FR", "SE"], dtype=object), n))


def test_fit_relations_recovers_the_coefficients():
    t = wt.fit_relations(_synthetic_pool(), CLASSES)
    rot = t[t["Target"] == wt.ROTOR].set_index(["Bucket", "First year"], drop=False)
    assert np.allclose(rot["Slope"], 0.46, atol=1e-6)
    assert np.allclose(t[(t["Target"] == wt.HUB)]["Slope"], 0.77, atol=1e-6)
    on = t[(t["Target"] == wt.ROTOR) & (t["Bucket"] == "onshore")]["Intercept"].tolist()
    assert on == pytest.approx([0.9, 1.05], abs=1e-6)
    rel = wt.RelationTable(t)
    r = rel.rotor(np.array(["onshore"], dtype=object), np.array([2015]), np.array([2000.0]))
    assert r[0] == pytest.approx(np.exp(1.05 + 0.46 * np.log(2000.0)), rel=1e-6)
    loo = wt.relations_leave_one_out(_synthetic_pool(), CLASSES, codes=("DE",))
    assert (loo["MAE relation (%)"] < 1e-6).all()


def _uk_rows():
    """REPD-like rows: a rotor from the mapping (not a register value), rating and tip height."""
    src = wt.MAPPED_ROTOR_SOURCE
    return pd.DataFrame({
        "Country/Area": "United Kingdom",
        "GEM phase ID": ["REPD:1", "REPD:2", "REPD:3", "REPD:4", "SYNTH_X"],
        "Installation Type": ["Onshore", "Onshore", "Onshore", "Offshore hard mount", "Onshore"],
        "Capacity (MW)": [30.0, 46.0, 20.0, 600.0, 10.0],
        "Number of turbines": [15, 20, 10, 75, np.nan],
        "Turbine capacity (MW)": [2.0, 2.3, np.nan, 8.0, np.nan],
        "Tip height (m)": [125.0, np.nan, 15.0, 196.0, np.nan],
        "Rotor diameter (m)": [77.0, 113.0, 77.0, 164.0, np.nan],
        "Rotor source": [src, src, src, src, None],
        "Hub height (m)": [np.nan] * 5,
        "Start year": [2012, 2017, 2009, 2019, 1995],
    })


def test_uk_rows_get_rotor_from_rating_and_hub_from_tip_height():
    pool = _synthetic_pool()
    rel = wt.RelationTable(wt.fit_relations(pool, CLASSES))
    typical = wt.TypicalTable(pd.DataFrame({
        "Bucket": ["onshore", "offshore"], "First year": [None, None], "Last year": [None, None],
        "Specific power (W/m2)": [330, 370], "Hub height (m)": [110.0, 120.0],
        "MW (specific power)": 1, "MW (hub height)": 1, "Rows (specific power)": 1, "Rows (hub height)": 1,
        "Countries": "DE", "Largest row share": 0.1}))
    df = _uk_rows()
    a = wt.attributes(df, 2013, typical, rel)
    assert a.sp_source.tolist() == [wt.RELATION] * 4 + [wt.TYPICAL]
    rot = rel.rotor(wt.bucket(df["Installation Type"]), wt.model_start_year(df, 2013), np.array([2000, 2300, 2000, 8000, np.nan]))
    np.testing.assert_allclose(a.specific_power[:4], wt.specific_power_of([2000, 2300, 2000, 8000], rot[:4]))
    # row 0: tip 125 m -> hub = tip - rotor / 2; row 1: no tip -> relation; row 2: tip 15 m invalid -> relation
    assert a.hub_source.tolist() == [wt.REPD_TIP, wt.RELATION, wt.RELATION, wt.REPD_TIP, wt.TYPICAL]
    assert a.hub_m[0] == pytest.approx(125.0 - rot[0] / 2)
    assert a.hub_m[1] == pytest.approx(rel.hub(np.array(["onshore"], dtype=object), np.array([2017]), rot[1:2])[0])
    assert ((a.specific_power > wt.SP_MIN) & (a.specific_power < wt.SP_MAX)).all()
    assert (a.hub_m > wt.HUB_MIN).all() and a.hub_m[0] < 125.0 and a.hub_m[3] < 196.0
    # without relations: step 12's rule
    b = wt.attributes(df, 2013, typical)
    assert set(b.sp_source) == {wt.TYPICAL}


def test_deaccumulation_within_each_forecast():
    import weather_energy_monthly as wem
    times = pd.date_range("2023-07-01 01:00", periods=48, freq="h")
    rng = np.random.default_rng(1)
    # day and night: dark 20-04 UTC, a little light at 05-06, then 200-900 W/m2
    hourly = rng.uniform(200, 900, (48, 3, 2)).astype(np.float32)
    h = times.hour.to_numpy()
    hourly[(h >= 20) | (h <= 4)] = 0.0
    hourly[h == 5] = 20.0
    hourly[h == 6] = 60.0
    hourly *= 3600
    lead = ((times.hour - 1) % 6) + 1
    acc = np.empty_like(hourly)
    for i in range(48):
        acc[i] = hourly[i] if lead[i] == 1 else acc[i - 1] + hourly[i]
    got = wem.deaccumulate_by_init(acc, times.values)
    np.testing.assert_allclose(got, hourly, rtol=1e-5)
    # the old rule subtracted the previous forecast's 6-h total at a lead 1 unless that went negative:
    # wrong at 07 UTC, where the 05-06 dawn total (80 W h/m2) is taken off the first bright hour
    old = np.vstack([acc[:1], np.diff(acc, axis=0)])
    old[old < 0] = acc[old < 0]
    at7 = np.flatnonzero(h == 7)
    np.testing.assert_allclose(old[at7], hourly[at7] - 80.0 * 3600, rtol=1e-5)
    rest = np.flatnonzero(h != 7)
    np.testing.assert_allclose(old[rest], hourly[rest], rtol=1e-5, atol=1.0)
    # a missing step: the difference to the earlier lead is spread over the hours between
    keep = np.ones(48, bool)
    keep[9] = False      # 10:00 (lead 4 of 06 UTC) missing
    got = wem.deaccumulate_by_init(acc[keep], times.values[keep])
    j = np.flatnonzero(keep)
    k = list(j).index(10)
    np.testing.assert_allclose(got[k], (hourly[9] + hourly[10]) / 2, rtol=1e-5)
    # clamp at 0
    acc2 = acc.copy()
    acc2[1] = acc2[0] - 5.0
    assert (wem.deaccumulate_by_init(acc2, times.values) >= 0).all()


def test_interpolate_idw_wraps_longitude_for_solar():
    xr = pytest.importorskip("xarray")
    pytest.importorskip("pvlib")
    pytest.importorskip("turbine_models")
    import functions
    ny, nx = 5, 7
    lat = np.linspace(50, 51, ny)[:, None] * np.ones((1, nx))
    lon = (np.linspace(-3, 3, nx)[None, :] * np.ones((ny, 1))) % 360.0
    val = np.arange(ny * nx, dtype=float).reshape(1, ny, nx) * np.ones((4, 1, 1))
    ds = xr.Dataset({"irradiance": (("time", "y", "x"), val)},
                    coords={"latitude": (("y", "x"), lat), "longitude": (("y", "x"), lon)})
    y, x = 2, 1                                     # cell at about -2 degrees
    target_lon = float(((lon[y, x] + 180) % 360) - 180) + 0.05
    out = functions.interpolate_idw(ds, float(lat[y, x]) + 0.01, target_lon, "irradiance", y, x, None).values
    # the nearest cell dominates (before step 13 the four westernmost cells had almost equal weights)
    assert abs(out[0] - val[0, y, x]) < 1.0
    # east of Greenwich unchanged: same as the unwrapped distance
    y, x = 2, 5
    out_e = functions.interpolate_idw(ds, float(lat[y, x]) + 0.01, float(lon[y, x]) + 0.05, "irradiance", y, x, None)
    assert abs(float(out_e.values[0]) - val[0, y, x]) < 1.0


def test_black_law_and_lambs_hill_duplicates_are_excluded():
    import wind_fleet
    ex = wind_fleet.read_exclusions(ROOT / "data" / "wind_fleet_exclusions.csv")
    rows = ex.set_index("GEM phase ID")
    assert rows.loc["G100000912996", "Country"] == "United Kingdom" and rows.loc["G100000912996", "Capacity (MW)"] == 15.0
    assert "REPD 4580" in rows.loc["G100000912996", "Reason"]
    assert rows.loc["G100000926035", "Capacity (MW)"] == 8.0 and "REPD 4390" in rows.loc["G100000926035", "Reason"]
    gem = pd.DataFrame({"GEM phase ID": ["G100000912996", "G100000926035", "G1"], "Country/Area": "United Kingdom",
                        "Capacity (MW)": [15.0, 8.0, 5.0]})
    kept, excluded = wind_fleet.apply_exclusions(gem, ex[ex["Country"] == "United Kingdom"])
    assert kept["GEM phase ID"].tolist() == ["G1"] and len(excluded) == 2


def test_release_refuses_internal_per_farm_series(tmp_path):
    import build_release_archives as bra
    root = tmp_path / "root"
    for d, suffix in ((bra.RELEASED_FOLDERS[0], "_pv_wind_country_timeseries.nc"),   # step 26: adjusted
                      ("per-farm-production", "_pv_wind_grid.nc"),
                      ("correction_factors", "_pv_wind_country_factors.csv")):
        (root / d / "2015").mkdir(parents=True)
        for m in range(1, 13):
            (root / d / "2015" / f"{m:02d}_2015{suffix}").write_text("x")
    (root / "per-farm-series" / "2015").mkdir(parents=True)
    (root / "per-farm-series" / "2015" / "01_2015_wind_farms.nc").write_text("x")
    series, grids, factors = bra.release_inputs(root, 2015)
    assert not any("per-farm-series" in str(p) or "wind_farms" in p.name for p in (*series, *grids, *factors))
    assert "per-farm-series" in bra.INTERNAL_FOLDERS
    # a per-farm file put among the grids (by hand, a link, ...) stops the build
    g = root / "per-farm-production" / "2015" / "01_2015_pv_wind_grid.nc"
    g.unlink()
    g.symlink_to(root / "per-farm-series" / "2015" / "01_2015_wind_farms.nc")
    with pytest.raises(ValueError, match="internal"):
        bra.release_inputs(root, 2015)


def test_per_farm_series_sum_to_the_country_series(tmp_path):
    pytest.importorskip("turbine_models")
    pytest.importorskip("pvlib")
    xr = pytest.importorskip("xarray")
    import weather_energy_monthly as wem
    import wind_model as wm
    T, NY, NX = 30, 10, 12
    rng = np.random.default_rng(3)
    heights = np.array([30.0, 50.0, 75.0, 100.0, 150.0, 200.0])
    lat2 = np.linspace(53, 55, NY)[:, None] * np.ones((1, NX))
    lon2 = np.linspace(8, 11, NX)[None, :] * np.ones((NY, 1))
    ws = rng.gamma(2.0, 3.5, size=(T, 6, NY, NX)).astype(np.float32)
    time = pd.date_range("2015-01-01 01:00", periods=T, freq="h")
    ds = xr.Dataset({"ws": (("valid_time", "heightAboveGround", "y", "x"), ws)},
                    coords={"valid_time": time, "heightAboveGround": heights,
                            "latitude": (("y", "x"), lat2), "longitude": (("y", "x"), lon2)})
    n = 12
    df = pd.DataFrame({
        "Country/Area": "Germany", "Project Name": [f"P{i // 3}" for i in range(n)], "Phase Name": "--",
        "Capacity (MW)": rng.uniform(2, 40, n).round(2), "Status": "operating",
        "Start year": [2001, 2005, 2016] * 4, "Retired year": np.nan,
        "Latitude": np.repeat(rng.uniform(53.3, 54.7, n // 3), 3), "Longitude": np.repeat(rng.uniform(8.3, 10.7, n // 3), 3),
        "Installation Type": "Onshore", "GEM phase ID": [f"G{i}" for i in range(n)],
        "GEM location ID": [f"L{i // 3}" for i in range(n)], "Source": "GEM 2026-02", "Number of turbines": np.nan,
    })
    calc = wem.WindCalculator(turbines=wm.START_YEAR, df=df, verbose=False, wakes=wm.WAKES_JENSEN)
    indexer = wem.GridIndexer(lat2, lon2)
    ms = wem.MonthSpec("2015", "01", "jan")
    calc.prepare_month(ms, ds, indexer)

    class Loader:
        def wind_series_mw(self, actual_file, area):
            return pd.Series(dtype=float)

    mw_as, mw_25, _, _, _ = calc.country_timeseries(ms, ds, indexer, Loader(), None, "Germany", "Germany (DE)",
                                                    fallback_factor=1.0, force_factor=True)
    table, power = calc.month_farm_series(ms)
    assert len(table) == 4 and table["rows"].tolist() == [2] * 4        # the 2016 phases are not built yet
    np.testing.assert_allclose(power.sum(axis=1), mw_as, rtol=1e-5)
    # the 2016 phase makes the 2025 farms bigger: more wake loss per MW than as built in 2015
    ix = calc._month_cols.loc[df.index[df["Start year"] < 2016]].to_numpy()
    assert (calc._month_power_2025[:, ix].sum() < calc._month_power[:, ix].sum())
    # written, float32, compressed, with the internal note
    ns = types.SimpleNamespace(wind=calc, out_dir_farm_series=tmp_path, _write_atomic=wem.MonthlyRunner._write_atomic)
    out = wem.MonthlyRunner.write_farm_series(ns, ms, time.values, {"wind_wakes": "jensen"})
    with xr.open_dataset(out) as f:
        assert f["wind_power_mw"].dtype == np.float32 and f.sizes["farm"] == 4
        assert "NOT FOR RELEASE" in f.attrs["note"] and f.attrs["wind_wakes"] == "jensen"
        assert set(f["country"].values) == {"Germany"} and f["register_ids"].values[0].count("G") == 2
    waked = calc._month_power[:, ix].sum()
    calc.release_month()
    # no wakes: the as-built and 2025 power are the same array
    calc0 = wem.WindCalculator(turbines=wm.START_YEAR, df=df, verbose=False, wakes=wm.WAKES_NONE)
    calc0.prepare_month(ms, ds, indexer)
    assert calc0._month_power is calc0._month_power_2025
    assert calc0._month_power[:, ix].sum() > waked
