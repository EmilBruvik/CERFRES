"""wind_model.py (step 12): the arrays version of functions.estimate_wind_power.

In the start-year mode (v1.3.0's turbines) the result must equal estimate_wind_power's, farm by farm
and summed per country; the register mode scales the reference curve's wind axis to the row's
specific power."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

pytest.importorskip("turbine_models")
pytest.importorskip("pvlib")
xr = pytest.importorskip("xarray")

import functions  # noqa: E402
import wind_model as wm  # noqa: E402

HEIGHTS = np.array([30.0, 50.0, 75.0, 100.0, 150.0, 200.0])
T, NY, NX = 60, 14, 16
TOL = 1e-12   # relative; the requirement is 1e-5


def _weather(seed: int = 1, lon_range=(2.0, 8.0)) -> xr.Dataset:
    """A small CERRA-like month: longitudes stored 0-360 (as CERRA), east of Greenwich by default
    (where functions.interpolate_idw needs no wrap, so the old model is the reference); lon_range
    (-3, 3) straddles Greenwich. Wind rising with height, some calm hours and a storm above cut-out."""
    rng = np.random.default_rng(seed)
    lat = np.linspace(48.0, 50.6, NY)[:, None] + 0.02 * np.arange(NX)[None, :]
    lon = (np.linspace(*lon_range, NX)[None, :] + 0.03 * np.arange(NY)[:, None]) % 360.0
    base = rng.gamma(2.0, 3.5, size=(T, 1, NY, NX))
    shear = (HEIGHTS[None, :, None, None] / 100.0) ** rng.uniform(0.05, 0.35, size=(T, 1, NY, NX))
    ws = (base * shear).astype(np.float32)
    ws[:3] = 0.0
    ws[5] = 30.0
    return xr.Dataset(
        {"ws": (("valid_time", "heightAboveGround", "y", "x"), ws)},
        coords={"valid_time": pd.date_range("2015-01-01", periods=T, freq="h"), "heightAboveGround": HEIGHTS,
                "latitude": (("y", "x"), lat), "longitude": (("y", "x"), lon)},
    )


def _farms(ds: xr.Dataset, n: int = 60, seed: int = 2) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    y = rng.integers(0, NY, n)
    x = rng.integers(0, NX, n)
    y[:2], x[:2] = 0, NX - 1                      # edge cells: a smaller window
    lat = ds["latitude"].values[y, x] + rng.uniform(-0.02, 0.02, n)
    lon = ((ds["longitude"].values[y, x] + 180.0) % 360.0) - 180.0 + rng.uniform(-0.02, 0.02, n)
    types = np.array(["Onshore", "Offshore hard mount", "Offshore floating", "Offshore mount unknown", "Unknown",
                      np.nan], dtype=object)
    return pd.DataFrame({
        "lat": lat, "lon": lon, "y": y, "x": x,
        "cap": rng.uniform(0.5, 600.0, n).round(3),
        "year": rng.integers(1992, 2026, n),
        "type": types[rng.integers(0, len(types), n)],
    })


def _old(ds, f) -> np.ndarray:
    """estimate_wind_power farm by farm, with the production run's arguments."""
    out = []
    for r in f.itertuples():
        ts = functions.estimate_wind_power(
            country="Germany", lat=float(r.lat), lon=float(r.lon), capacity=r.cap, startyear=int(r.year),
            prod_year=2015, status="operating", installation_type=r.type, xrds=ds, y_idx=int(r.y), x_idx=int(r.x),
            wts_smoothing=False, power_smoothing=False, wake_loss_factor=1.0, spatial_interpolation=True,
            verbose=False, single_turb_curve=False, enforce_start_year=False, ignore_status_check=True)
        assert ts is not None
        out.append(ts)
    return np.column_stack(out)


def _new(ds, f, farms) -> np.ndarray:
    return wm.farm_power_mw(ds["ws"], ds["latitude"].values, ds["longitude"].values, HEIGHTS,
                            f["y"].to_numpy(), f["x"].to_numpy(), f["lat"].to_numpy(), f["lon"].to_numpy(), farms)


def _rel(a, b) -> float:
    return float(np.max(np.abs(a - b)) / max(np.max(np.abs(b)), 1e-300))


@pytest.fixture(scope="module")
def case():
    ds = _weather()
    f = _farms(ds)
    return ds, f, _old(ds, f)


def test_start_year_mode_equals_estimate_wind_power(case):
    ds, f, old = case
    farms = wm.farm_set(f["year"], f["type"], f["cap"], wm.START_YEAR)
    new = _new(ds, f, farms)
    assert new.shape == old.shape
    assert np.isfinite(new).all() and (new.max(axis=0) > 0).all()
    per_farm = np.max(np.abs(new - old), axis=0) / np.maximum(np.max(np.abs(old), axis=0), 1e-300)
    assert per_farm.max() < TOL, per_farm.max()
    assert _rel(new.sum(axis=1), old.sum(axis=1)) < TOL


def _window(lat2d, lon2d, y, x):
    """The 3 x 3 window's cells (flat index) and wrapped squared distances, brute force."""
    ny, nx = lat2d.shape
    cells, d = [], []
    for yy in range(max(0, y - 1), min(ny, y + 2)):
        for xx in range(max(0, x - 1), min(nx, x + 2)):
            cells.append(yy * nx + xx)
            d.append((yy, xx))
    return np.array(cells), d


def _nearest_wrapped(lat2d, lon2d, y, x, lat, lon, k=4):
    cells, yx = _window(lat2d, lon2d, y, x)
    dlon = np.array([((lon2d[a, b] - lon + 180.0) % 360.0) - 180.0 for a, b in yx])
    dlat = np.array([lat2d[a, b] - lat for a, b in yx])
    d = dlat ** 2 + dlon ** 2
    return cells[np.argsort(d)[:k]], np.sort(d)[:k]


def _nearest_unwrapped(lat2d, lon2d, y, x, lat, lon, k=4):
    """functions.interpolate_idw's choice (no wrap)."""
    cells, yx = _window(lat2d, lon2d, y, x)
    d = np.array([(lat2d[a, b] - lat) ** 2 + (lon2d[a, b] - lon) ** 2 for a, b in yx])
    return cells[np.argsort(d)[:k]]


def test_wrap_lon():
    d = np.array([0.0, 0.3, -0.3, 359.7, -359.7, 180.0, 190.0, -190.0, 720.25])
    np.testing.assert_allclose(wm.wrap_lon(d), [0.0, 0.3, -0.3, -0.3, 0.3, 180.0, -170.0, 170.0, 0.25], atol=1e-12)
    small = np.array([0.123456789, -179.9, 179.9, 1e-12])
    assert np.array_equal(wm.wrap_lon(small), small)      # exactly unchanged where no wrap is needed


def test_neighbours_are_the_four_nearest_west_and_east_of_greenwich():
    """A farm at about -5 degrees and one at about +5 degrees on a grid stored in 0-360 longitudes
    (step 12b): both get the four nearest cells of their window, wrapped. West of Greenwich the old
    choice (no wrap) differs, east of it the old choice is kept, weights included."""
    ny, nx = 9, 17
    lat2d = np.linspace(50.0, 52.0, ny)[:, None] + 0.01 * np.arange(nx)[None, :]
    lon2d = (np.linspace(-8.0, 8.0, nx)[None, :] + 0.02 * np.arange(ny)[:, None]) % 360.0
    indexer = __import__("weather_energy_monthly").GridIndexer(lat2d, lon2d)
    lat = np.array([51.03, 51.07])
    lon = np.array([-5.04, 5.06])
    y, x = indexer.map_points(lat, lon)
    assert (lon2d[y, x] > 180).tolist() == [True, False]  # the -5 farm's cell is stored as about 355
    cells, w = wm.idw_neighbours(lat2d, lon2d, y, x, lat, lon)
    for i in range(2):
        near, dn = _nearest_wrapped(lat2d, lon2d, y[i], x[i], lat[i], lon[i])
        assert sorted(cells[i].tolist()) == sorted(near.tolist())
        expected_w = 1 / (dn + 1e-8)
        np.testing.assert_allclose(np.sort(w[i]), np.sort(expected_w / expected_w.sum()), rtol=1e-12)
        assert cells[i][0] == near[0] == y[i] * nx + x[i]       # the nearest cell (the indexer's) first
    west_old = _nearest_unwrapped(lat2d, lon2d, y[0], x[0], lat[0], lon[0])
    assert sorted(west_old.tolist()) != sorted(cells[0].tolist())    # the bug the wrap fixes
    east_old = _nearest_unwrapped(lat2d, lon2d, y[1], x[1], lat[1], lon[1])
    assert east_old.tolist() == cells[1].tolist()
    # west of Greenwich the weights are no longer nearly equal
    assert w[0].max() / w[0].min() > 2


def test_across_greenwich_old_where_no_wrap_nearest_where_wrapped():
    """Grid straddling Greenwich: farms whose window needs no longitude wrap give
    estimate_wind_power's result exactly; the others use the four nearest cells (wrapped)."""
    ds = _weather(seed=3, lon_range=(-3.0, 3.0))
    f = _farms(ds, n=40, seed=4)
    lat2d, lon2d = ds["latitude"].values, ds["longitude"].values
    wrap = np.zeros(len(f), dtype=bool)
    for i, r in enumerate(f.itertuples()):
        _, yx = _window(lat2d, lon2d, r.y, r.x)
        wrap[i] = any(abs(lon2d[a, b] - r.lon) > 180 for a, b in yx)
    assert wrap.any() and (~wrap).any()
    farms = wm.farm_set(f["year"], f["type"], f["cap"], wm.START_YEAR)
    new = _new(ds, f, farms)
    old = _old(ds, f[~wrap])
    per_farm = np.max(np.abs(new[:, ~wrap] - old), axis=0) / np.maximum(np.max(np.abs(old), axis=0), 1e-300)
    assert per_farm.max() < TOL
    cells, _ = wm.idw_neighbours(lat2d, lon2d, f["y"], f["x"], f["lat"], f["lon"])
    for i in np.flatnonzero(wrap):
        near, _ = _nearest_wrapped(lat2d, lon2d, f["y"][i], f["x"][i], f["lat"][i], f["lon"][i])
        assert sorted(cells[i].tolist()) == sorted(near.tolist())


def test_register_mode_at_reference_values_equals_start_year_mode(case):
    """Hub height of the mapping and the reference turbine's own specific power: ratio 1, the same
    curve (smooth_curve reproduces generate_farm_power_curve)."""
    ds, f, old = case
    bank = wm.CurveBank()
    names, hubs = zip(*[functions.map_turbine_model(int(y), t) for y, t in zip(f["year"], f["type"])])
    sp = [bank.reference_specific_power(n) for n in names]
    # rounded to SP_STEP in the cache: take the reference values that are whole numbers
    farms = wm.farm_set(f["year"], f["type"], f["cap"], wm.REGISTER, hub=np.array(hubs), specific_power=np.array(sp))
    exact = np.isclose(np.round(farms.specific_power / wm.SP_STEP) * wm.SP_STEP, farms.specific_power, rtol=0, atol=1e-9)
    new = _new(ds, f, farms)
    # ratios differ from 1 only by the rounding of the specific power
    tol = np.where(exact, 1e-9, 2e-3)
    per_farm = np.max(np.abs(new - old), axis=0) / np.max(np.abs(old), axis=0)
    assert (per_farm < tol).all(), per_farm.max()


def test_smooth_curve_equals_generate_farm_power_curve():
    bank = wm.CurveBank()
    for name in ("VestasV47_660kW_47", "DOE_GE_1.5MW_77", "2020ATB_NREL_Reference_5.5MW_175"):
        grid, kw = bank.legacy_kw(name)
        assert np.array_equal(grid, wm.WS_GRID)
        v, p = bank.table(name)
        np.testing.assert_allclose(wm.smooth_curve(v, p), kw, rtol=1e-12, atol=1e-9)


def test_scaled_curve_moves_rated_wind_speed():
    bank = wm.CurveBank()
    name = "2017COE_Market_Average_2.3MW_113"
    ref = bank.reference_specific_power(name)
    low, same, high = (bank.scaled_per_unit(name, round(ref * k)) for k in (0.8, 1.0, 1.3))
    mid = (wm.WS_GRID > 4) & (wm.WS_GRID < 11)
    assert (low[mid] > same[mid]).all() and (same[mid] > high[mid]).all()   # more W/m2: less power below rated
    assert same.max() == pytest.approx(1.0, abs=0.02)                       # per unit of rated power
    v, p = bank.table(name)
    cut = v[p > 0].max()
    far = wm.WS_GRID >= cut + 3
    for c in (low, high):                                                    # cut-out unchanged
        np.testing.assert_allclose(c[far], same[far], atol=0.01)
    # the speed where 90 % of rated is reached moves by about (sp ratio)^(1/3)
    at = lambda c: wm.WS_GRID[np.argmax(c >= 0.9 * c.max())]  # noqa: E731
    assert at(high) / at(same) == pytest.approx(1.3 ** (1 / 3), rel=0.05)


def test_scale_wind_axis_keeps_order_and_cut_out():
    v = np.array([0.0, 3.0, 6.0, 9.0, 12.0, 25.0, 25.01, 40.0])
    p = np.array([0.0, 0.0, 0.3, 0.8, 1.0, 1.0, 0.0, 0.0])
    for ratio in (0.7, 1.0, 1.5, 3.0):
        s = wm.scale_wind_axis(v, p, ratio)
        assert (np.diff(s) > 0).all()
        assert s[-3:].tolist() == v[-3:].tolist()
    assert wm.scale_wind_axis(v, p, 1.0).tolist() == v.tolist()


def test_hub_at_the_top_level_is_extrapolated_not_dropped():
    ds = _weather()
    f = _farms(ds, n=3)
    farms = wm.farm_set(f["year"], f["type"], f["cap"], wm.REGISTER, hub=np.array([200.0, 210.0, 25.0]),
                        specific_power=np.full(3, 320.0))
    out = _new(ds, f, farms)
    assert np.isfinite(out).all() and (out.max(axis=0) > 0).all()


def test_country_timeseries_start_year_mode_equals_the_old_loop():
    """weather_energy_monthly's country series and farm list in the start-year mode equal the loop
    over estimate_wind_power that v1.3.0 ran."""
    import weather_energy_monthly as wem
    ds = _weather(seed=5)
    f = _farms(ds, n=40, seed=6)
    df = pd.DataFrame({
        "Country/Area": "Germany", "Project Name": [f"F{i}" for i in range(len(f))], "Phase Name": "--",
        "Capacity (MW)": f["cap"], "Status": "operating", "Start year": f["year"].astype(float),
        "Retired year": np.nan, "Latitude": f["lat"], "Longitude": f["lon"], "Installation Type": f["type"],
        "GEM phase ID": [f"G{i}" for i in range(len(f))],
    })
    df.loc[3, "Start year"] = np.nan             # the fleet's median year is used
    df.loc[4, "Start year"] = 2030               # not in operation, not in the 2025 fleet
    df.loc[5, ["Status", "Retired year"]] = ["retired", 2020]   # as-built only
    calc = wem.WindCalculator(turbines=wm.START_YEAR, df=df, verbose=False, wakes=wm.WAKES_NONE)   # the old loop had no wakes

    class Loader:
        def wind_series_mw(self, actual_file, area):
            return pd.Series(dtype=float)

    indexer = wem.GridIndexer(ds["latitude"].values, ds["longitude"].values)
    ms = wem.MonthSpec("2015", "01", "jan")
    for prepared in (False, True):
        if prepared:
            calc.prepare_month(ms, ds, indexer)
        mw_as, mw_25, _, dfc, farms = calc.country_timeseries(ms, ds, indexer, Loader(), None, "Germany",
                                                               "Germany (DE)", fallback_factor=1.0, force_factor=True)
        # the v1.3.0 loop
        y_idx, x_idx = indexer.map_points(dfc["Latitude"].to_numpy(), dfc["Longitude"].to_numpy())
        sy = pd.to_numeric(dfc["Start year"], errors="coerce").to_numpy(float)
        sy = np.where(np.isfinite(sy), np.floor(sy), calc.ref_startyear).astype(int)
        import wind_fleet as wf
        asb = wf.in_operation(dfc, 2015, 1)
        f25 = wf.in_fleet_2025(dfc)
        old_as, old_25, old_farms = np.zeros(T), np.zeros(T), []
        for i in range(len(dfc)):
            if not (asb[i] or f25[i]):
                continue
            r = dfc.iloc[i]
            ts = functions.estimate_wind_power(
                country="Germany", lat=float(r["Latitude"]), lon=float(r["Longitude"]), capacity=r["Capacity (MW)"],
                startyear=int(sy[i]), prod_year=2015, status=r["Status"], installation_type=r["Installation Type"],
                xrds=ds, y_idx=int(y_idx[i]), x_idx=int(x_idx[i]), wts_smoothing=False, power_smoothing=False,
                wake_loss_factor=1.0, spatial_interpolation=True, verbose=False, single_turb_curve=False,
                enforce_start_year=False, ignore_status_check=True)
            if asb[i]:
                old_as += ts
            if f25[i]:
                old_25 += ts
                old_farms.append((i, ts))
        assert [i for i, _ in farms] == [i for i, _ in old_farms]
        assert _rel(mw_as, old_as) < TOL and _rel(mw_25, old_25) < TOL
        for (_, a), (_, b) in zip(farms, old_farms):
            assert _rel(a, b) < TOL
    calc.release_month()
