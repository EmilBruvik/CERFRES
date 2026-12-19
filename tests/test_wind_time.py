"""Step 13: wind on the output time axis (01:00 of day 1 ... 00:00 of the next month).

The height-level files run from 03:00 of day 1 to 02:00 of the next month; the first two hours of a
month come from the previous month's file, the month file's last two go to the next month. Before
step 13 the wind was written on the solar axis unshifted: every value 2 h before its valid time."""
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

import wind_model as wm  # noqa: E402

HEIGHTS = np.array([30.0, 50.0, 75.0, 100.0, 150.0, 200.0])
NY, NX = 8, 9


def _month_file(path: Path, year: int, month: int, seed: int) -> xr.Dataset:
    """A CERRA-like height-level month file: valid_time 03:00 of day 1 to 02:00 of the next month."""
    start = pd.Timestamp(year, month, 1, 3)
    end = pd.Timestamp(year, month, 1) + pd.offsets.MonthBegin(1) + pd.Timedelta(hours=2)
    t = pd.date_range(start, end, freq="h")
    rng = np.random.default_rng(seed)
    ws = rng.gamma(2.0, 3.5, size=(len(t), len(HEIGHTS), NY, NX)).astype(np.float32)
    lat = np.linspace(50, 52, NY)[:, None] * np.ones((1, NX))
    lon = (np.linspace(-2, 4, NX)[None, :] * np.ones((NY, 1))) % 360.0
    ds = xr.Dataset({"ws": (("valid_time", "heightAboveGround", "y", "x"), ws)},
                    coords={"valid_time": t, "heightAboveGround": HEIGHTS,
                            "latitude": (("y", "x"), lat), "longitude": (("y", "x"), lon)})
    ds.to_netcdf(path, engine="h5netcdf", encoding={"ws": {"chunksizes": (24, 1, NY, NX)}})
    return ds


def test_month_axis_is_the_solar_axis():
    import weather_energy_monthly as wem
    t = wem.month_axis(wem.MonthSpec("2015", "01", "jan"))
    assert len(t) == 744 and t[0] == np.datetime64("2015-01-01T01:00") and t[-1] == np.datetime64("2015-02-01T00:00")
    t = wem.month_axis(wem.MonthSpec("2016", "02", "feb"))
    assert len(t) == 29 * 24 and t[-1] == np.datetime64("2016-03-01T00:00")
    assert wem.previous_month(wem.MonthSpec("2015", "01", "jan")) == wem.MonthSpec("2014", "12", "dec")


def test_time_plan_takes_the_first_hours_from_the_previous_file_and_fills_without_one():
    cur = pd.date_range("2015-01-01 03:00", "2015-02-01 02:00", freq="h").values
    prev = pd.date_range("2014-12-01 03:00", "2015-01-01 02:00", freq="h").values
    target = pd.date_range("2015-01-01 01:00", "2015-02-01 00:00", freq="h").values
    src, step, filled = wm.time_plan(target, [cur, prev])
    assert src[:2].tolist() == [1, 1] and step[:2].tolist() == [len(prev) - 2, len(prev) - 1]
    assert (src[2:] == 0).all() and step[2:].tolist() == list(range(len(cur) - 2))
    assert not filled.any()
    # every valid time once: the month uses cur[:-2], the next month cur[-2:]
    assert len(set(target)) == len(target)
    # 1995-01: no previous file -> 01:00 and 02:00 from the nearest valid step, 03:00
    src, step, filled = wm.time_plan(target, [cur, None])
    assert filled.tolist()[:3] == [True, True, False] and not filled[2:].any()
    assert src[:2].tolist() == [0, 0] and step[:2].tolist() == [0, 0]


def test_wind_month_reads_both_files_and_new_series_is_old_shifted_by_two_hours(tmp_path, monkeypatch):
    """The power on the new axis equals the old series (the month file's steps on the solar labels)
    shifted 2 h later, except at 01:00 and 02:00 of day 1, which come from the previous file."""
    import weather_energy_monthly as wem
    d = tmp_path / "cerra"
    (d / "2014").mkdir(parents=True)
    (d / "2015").mkdir(parents=True)
    prev = _month_file(d / "2014" / "cerra_2014_multi_level_dec.nc", 2014, 12, 1)
    cur = _month_file(d / "2015" / "cerra_2015_multi_level_jan.nc", 2015, 1, 2)
    monkeypatch.setattr(wem.config, "CERRA_MULTI_LEVEL_DIR", d)
    ms = wem.MonthSpec("2015", "01", "jan")
    month = wem.WindCalculator.open_weather(None, ms)
    try:
        target = wem.month_axis(ms)
        assert np.array_equal(month["valid_time"].values, target) and month.sizes["valid_time"] == 744
        assert month.filled_times() == [] and "wind_filled_hours" not in month.time_attrs()
        cells = np.array([0, 5, NY * NX - 1])
        new = wm.read_cells(month["ws"], cells)
        old = wm.read_cells(cur["ws"], cells)            # what step 12 wrote on the solar labels
        assert np.array_equal(new[2:], old[:-2])
        assert np.array_equal(new[:2], wm.read_cells(prev["ws"], cells)[-2:])
        # power of farms, both ways
        farms = wm.farm_set([2012, 2018], ["Onshore", "Offshore hard mount"], [50.0, 300.0], wm.START_YEAR)
        lat2d, lon2d = cur["latitude"].values, cur["longitude"].values
        y, x = np.array([3, 4]), np.array([1, 6])
        lat, lon = lat2d[y, x] + 0.01, ((lon2d[y, x] + 180) % 360) - 180 + 0.01
        p_new = wm.farm_power_mw(month["ws"], lat2d, lon2d, HEIGHTS, y, x, lat, lon, farms)
        p_old = wm.farm_power_mw(cur["ws"], lat2d, lon2d, HEIGHTS, y, x, lat, lon, farms)
        assert np.array_equal(p_new[2:], p_old[:-2])
    finally:
        month.close()


def test_first_month_of_the_archive_is_filled_and_recorded(tmp_path, monkeypatch):
    import weather_energy_monthly as wem
    d = tmp_path / "cerra"
    (d / "1995").mkdir(parents=True)
    cur = _month_file(d / "1995" / "cerra_1995_multi_level_jan.nc", 1995, 1, 3)
    monkeypatch.setattr(wem.config, "CERRA_MULTI_LEVEL_DIR", d)
    month = wem.WindCalculator.open_weather(None, wem.MonthSpec("1995", "01", "jan"))
    try:
        filled = month.filled_times()
        assert [(pd.Timestamp(a), pd.Timestamp(b)) for a, b in filled] == [
            (pd.Timestamp("1995-01-01 01:00"), pd.Timestamp("1995-01-01 03:00")),
            (pd.Timestamp("1995-01-01 02:00"), pd.Timestamp("1995-01-01 03:00"))]
        attrs = month.time_attrs()
        assert attrs["wind_filled_hours"] == "1995-01-01T01:00 from 1995-01-01T03:00; 1995-01-01T02:00 from 1995-01-01T03:00"
        v = wm.read_cells(month["ws"], np.array([1, 2]))
        c = wm.read_cells(cur["ws"], np.array([1, 2]))
        assert np.array_equal(v[0], c[0]) and np.array_equal(v[1], c[0]) and np.array_equal(v[2:], c[:-2])
    finally:
        month.close()


def test_factor_compares_valid_time_with_the_hour_ending_there():
    """The factor aligns the wind at valid time t with ENTSO-E's hour labelled t - 1 h."""
    import weather_energy_monthly as wem
    assert wem.WIND_ENTSOE_OFFSET == pd.Timedelta(hours=1)
    t = pd.date_range("2015-01-01 01:00", periods=48, freq="h")
    model = np.arange(48, dtype=float) + 20.0
    # ENTSO-E hour-beginning labels: the hour ending at t has label t - 1 h
    actual = pd.Series(2.0 * model, index=(t - pd.Timedelta(hours=1)).tz_localize("UTC"))
    f = wem.PVCalculator._factor_from_asbuilt(model, (t - wem.WIND_ENTSOE_OFFSET).values, actual)
    assert f == pytest.approx(2.0)
