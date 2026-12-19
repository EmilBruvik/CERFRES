"""Step 14: power curves held at rated power to 25 m/s and clipped at 0, the rooftop tilt, the solar
time label, the low-irradiance rule, the solar-thermal and tracker options, and provenance."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import config  # noqa: E402
import provenance  # noqa: E402

MAPPED = ("VestasV47_660kW_47", "DOE_GE_1.5MW_77", "2017COE_Market_Average_2.3MW_113", "IEA_Reference_3.4MW_130",
          "2020ATB_NREL_Reference_4MW_150", "2023NREL_Bespoke_6MW_170", "2020ATB_NREL_Reference_5.5MW_175",
          "2023NREL_Bespoke_8.3MW_196")


@pytest.fixture(scope="module")
def fn():
    pytest.importorskip("turbine_models")
    pytest.importorskip("pvlib")
    import functions
    return functions


# ----------------------------------------------------------------- A1, A2: curves

def test_every_mapped_curve_is_listed():
    import functions
    names = set()
    for t in ("Onshore", "Offshore hard mount", "Offshore floating"):
        for y in range(1980, 2031):
            names.add(functions.map_turbine_model(y, t)[0])
    assert names == set(MAPPED)


def test_tables_that_stop_at_rated_power_are_held_to_25(fn):
    from turbine_models.parser import Turbines
    t = Turbines()
    for name in MAPPED:
        specs = t.specs(name)
        raw = t.table(name, group=specs.get("group", "onshore").lower())
        v0, p0 = np.asarray(raw["wind_speed_ms"], float), np.asarray(raw["power_kw"], float)
        v, p = fn.turbine_power_table(name, t)
        assert (p >= 0).all()
        assert v.max() >= 25.0 - 1e-9
        if name in ("VestasV47_660kW_47", "DOE_GE_1.5MW_77"):
            assert v0.max() < 22 and len(v) == len(v0) + 1
            assert v[-1] == 25.0 and p[-1] == float(specs["rated_power"])
        else:   # the other curves are turbine_models' own (no negative values, ending at 25 m/s or later)
            np.testing.assert_array_equal(v, v0)
            np.testing.assert_array_equal(p, np.clip(p0, 0, None))
    v, p = fn.turbine_power_table("DOE_GE_1.5MW_77", t)
    assert p[:4].tolist() == [0.0, 0.0, 0.0, 0.0]          # -5 kW below cut-in, now 0


def test_smoothed_old_turbines_hold_rated_power_above_17_ms(fn):
    import wind_model as wm
    bank = wm.CurveBank()
    for name in ("VestasV47_660kW_47", "DOE_GE_1.5MW_77"):
        grid, kw = bank.legacy_kw(name)
        unit = kw / bank.rated_kw(name)
        at = lambda v: float(np.interp(v, grid, unit))  # noqa: E731
        # before: V47 0.49 at 18 and 0.21 at 20 m/s, GE 0.72 at 20; the fall towards the 25 m/s cut-out
        # (smoothed with a standard deviation of 0.6 + 0.1 v) is that of the other reference curves
        assert at(18) > 0.97 and at(20) > 0.95 and at(22) > 0.8
        ref = bank.legacy_kw("IEA_Reference_3.4MW_130")[1] / bank.rated_kw("IEA_Reference_3.4MW_130")
        assert abs(at(23) - float(np.interp(23, grid, ref))) < 0.05
        assert unit.min() >= 0.0
        # the register mode at the reference specific power and the wake Ct read the same table
        sp = bank.reference_specific_power(name)
        v, p = bank.raw_per_unit(name, sp)
        assert v.max() == 25.0 and (p >= 0).all()
        scaled = bank.scaled_per_unit(name, sp)
        np.testing.assert_allclose(scaled, unit, atol=1e-9)
    # start-year mode and the farm curve of functions agree (one table)
    c = fn.generate_farm_power_curve("VestasV47_660kW_47", 1)
    v, p = bank.table("VestasV47_660kW_47")
    np.testing.assert_allclose(wm.smooth_curve(v, p), c["power_kw"], rtol=1e-12, atol=1e-9)


# ----------------------------------------------------------------- A3, A4, A5, B9: PV

def _weather(lat=50.0, lon=10.0, days=3, ghi_scale=800.0):
    import xarray as xr
    t = pd.date_range("2015-06-01 01:00", periods=24 * days, freq="h")
    hour = (t.hour.to_numpy() + 0.5 - 1) % 24          # the accumulation hour ending at t
    ghi = np.clip(np.sin(np.pi * (hour - 4) / 16), 0, None) * ghi_scale
    ghi[(ghi > 0) & (ghi < 30)] = 5.0                   # low values at dawn and dusk
    ghi[[11, 35]] = 5.0                                 # and two overcast hours around noon
    shape = (len(t), 3, 3)
    lat2, lon2 = np.meshgrid(lat + np.array([-0.05, 0, 0.05]), lon + np.array([-0.05, 0, 0.05]), indexing="ij")
    return xr.Dataset(
        {"irradiance": (("time", "y", "x"), np.broadcast_to(ghi[:, None, None], shape).copy()),
         "wind_speed": (("time", "y", "x"), np.full(shape, 3.0)),
         "temperature": (("time", "y", "x"), np.full(shape, 293.15)),
         "albedo": (("time", "y", "x"), np.full(shape, 0.2))},
        coords={"time": t.values, "latitude": (("y", "x"), lat2), "longitude": (("y", "x"), lon2)})


def _pv(fn, ds, **kw):
    args = dict(country="Germany", lat=50.0, lon=10.0, capacity_mw=0.1, capacity_rating="MWac", status=None,
                tech_type="rooftop", xrds=ds, y_idx=1, x_idx=1, Spatial_interpolation=True, min_irr=10,
                twilight_zenith_limit=80, smoothing_window_hours=3, performance_ratio=0.9, start_year=None,
                prod_year=2015, mounting_type="fixed", ignore_status_check=True)
    args.update(kw)
    return fn.estimate_power_final(**args)


def test_surface_tilt_none_is_lat_minus_5_and_35_differs(fn):
    ds = _weather()
    base = _pv(fn, ds)
    same = _pv(fn, ds, surface_tilt=45.0)                  # |50| - 5
    np.testing.assert_allclose(base.to_numpy(), same.to_numpy(), rtol=0, atol=1e-6)
    t35 = _pv(fn, ds, surface_tilt=35.0)
    assert not np.allclose(t35.to_numpy(), base.to_numpy())
    assert t35.sum() > base.sum()                          # June at 50 N: a flatter roof gets more


def test_low_irradiance_is_set_to_zero(fn):
    ds = _weather()
    zero = _pv(fn, ds)
    old = _pv(fn, ds, min_irr_rule="raise")
    assert zero.sum() < old.sum()
    assert (zero.to_numpy() <= old.to_numpy() + 1e-9).all()
    assert abs(zero.sum() / old.sum() - 1) < 0.05
    assert _pv(fn, ds, min_irr_rule="bogus") is None      # a ValueError, caught: estimate_power_final returns None


def _changed_labels(run, ds, k):
    """Labels whose value changes when the GHI of valid time index k is halved."""
    ds2 = ds.copy(deep=True)
    ds2["irradiance"].values[k] *= 0.5
    a, b = run(ds).to_numpy(), run(ds2).to_numpy()
    return np.flatnonzero(np.abs(a - b) > 1e-6).tolist()


def test_solar_label_is_the_start_of_the_hour(fn):
    """The value labelled t is the mean over [t, t + 1 h): it comes from the GHI of valid time t + 1 h
    (the mean over (t, t + 1 h]); the last label has no next hour and is 0."""
    ds = _weather()
    run = lambda d: _pv(fn, d, smoothing_window_hours=None)  # noqa: E731
    assert _changed_labels(run, ds, 13) == [12]
    assert run(ds).to_numpy()[-1] == 0.0
    import weather_energy_monthly as wem
    assert "[t, t+1h)" in wem.WIND_TIME_NOTE and "valid time of the hourly accumulation" not in wem.WIND_TIME_NOTE


def test_csp_has_the_pv_time_label(fn):
    ds = _weather(lat=37.5, lon=-4.0)
    run = lambda d: fn.estimate_csp_power_final(37.5, -4.0, 1.0, d, 1, 1, True, 10, 80, smoothing_window_hours=None)  # noqa: E731
    assert _changed_labels(run, ds, 13) == [12]
    csp = run(ds)
    assert csp.max() <= 1e6 + 1e-6 and csp.min() >= 0 and csp.to_numpy()[-1] == 0.0 and csp.max() > 0


def test_csp_incidence_factor_of_a_north_south_trough(fn):
    """Step 15: cos(theta) = sqrt(1 - (sin z cos A)^2): 1 with the sun due east or west, cos z at
    solar noon (sun due south or north), never above 1."""
    f = fn.csp_incidence_factor
    np.testing.assert_allclose(f([60.0, 60.0, 0.0], [90.0, 270.0, 123.0]), [1.0, 1.0, 1.0], atol=1e-12)
    np.testing.assert_allclose(f([30.0, 60.0], [180.0, 0.0]), np.cos(np.radians([30.0, 60.0])), atol=1e-12)
    z, a = np.meshgrid(np.linspace(0, 90, 19), np.linspace(0, 360, 37))
    v = f(z, a)
    assert np.all(v <= 1.0) and np.all(v >= np.cos(np.radians(z)) - 1e-12)


def test_csp_trough_takes_the_aperture_dni_and_towers_none(fn):
    ds = _weather(lat=37.5, lon=-4.0)
    run = lambda c: fn.estimate_csp_power_final(37.5, -4.0, 1.0, ds, 1, 1, True, 10, 80,   # noqa: E731
                                                smoothing_window_hours=None, collector=c)
    trough, tower = run(fn.CSP_TROUGH_NS), run(fn.CSP_TOWER)
    assert np.all(trough.to_numpy() <= tower.to_numpy() + 1e-6)
    assert trough.sum() < tower.sum() and trough.sum() > 0
    np.testing.assert_allclose(fn.estimate_csp_power_final(37.5, -4.0, 1.0, ds, 1, 1, True, 10, 80,
                                                           smoothing_window_hours=None).to_numpy(), trough.to_numpy())
    with pytest.raises(ValueError):
        run("dish")


def test_csp_towers_are_named_in_config():
    import weather_energy_monthly as wem
    import functions as f
    assert set(config.CSP_TOWER_IDS) == {"G100000828037", "G100000828038", "G100000827735"}
    assert wem.csp_collector("G100000827735") == f.CSP_TOWER
    assert wem.csp_collector(" G100000828037 ") == f.CSP_TOWER
    assert wem.csp_collector("G100000827459") == f.CSP_TROUGH_NS     # Andasol 1
    assert wem.csp_collector(None) == f.CSP_TROUGH_NS
    assert "north-south" in wem.solar_thermal_note()


def test_tracking_limited_to_the_south_only_as_an_option(fn):
    t = fn.default_tracking
    assert t(60, 2020, "PV", 54.0) and t(60, 2020, "PV", 54.0, None)
    assert not t(60, 2020, "PV", 54.0, 50.0) and t(60, 2020, "PV", 45.0, 50.0)
    assert t(10, 2010, "single-axis tracking", 54.0, 47.0)      # the register says tracking
    assert not t(50, 2020, "PV", 40.0) and not t(60, 2018, "PV", 40.0)
    assert config.PV_TRACKING_MAX_LAT == 47.0                    # Emil's decision (addendum)
    assert t(60, 2020, "PV", 46.9, 47.0) and not t(60, 2020, "PV", 47.0, 47.0)


def test_rooftop_tilt_config_and_label():
    import pv_rooftop
    assert config.PV_ROOFTOP_TILT_DEG == 35.0
    assert pv_rooftop.tilt() == 35.0 and "35 degrees" in pv_rooftop.tilt_label()


def test_solar_thermal_rows_leave_the_residual_only_with_csp(monkeypatch):
    import pv_distributed as pd_
    rows = pd.DataFrame({"Technology Type": ["PV", "Solar Thermal", "solar thermal ", "Assumed PV"]})
    assert pd_.is_solar_thermal(rows["Technology Type"]).tolist() == [False, True, True, False]
    assert config.PV_SOLAR_THERMAL_MODEL == "csp"                # Emil's decision (addendum)
    assert pd_.pv_rows(rows)["Technology Type"].tolist() == ["PV", "Assumed PV"]
    monkeypatch.setattr(config, "PV_SOLAR_THERMAL_MODEL", "pv")
    assert len(pd_.pv_rows(rows)) == 4


def test_solar_attributes_name_solar_thermal_and_tracking(monkeypatch):
    import weather_energy_monthly as wem
    assert "no thermal storage" in wem.solar_thermal_note() and "47 N" in wem.tracking_note()
    monkeypatch.setattr(config, "PV_SOLAR_THERMAL_MODEL", "pv")
    monkeypatch.setattr(config, "PV_TRACKING_MAX_LAT", None)
    assert "PV model" in wem.solar_thermal_note() and "everywhere" in wem.tracking_note()
    s = provenance.settings(None, None, None)
    assert s["pv_solar_thermal_model"] == "pv" and s["pv_tracking_max_lat"] is None
    fa = provenance.file_attrs(provenance.fingerprint(None, None, None))
    assert fa["pv_solar_thermal_model"] == "pv" and fa["pv_tracking_max_lat"] == "None"


def test_resume_check_sees_the_solar_settings(monkeypatch):
    before = provenance.fingerprint(None, None, None)
    monkeypatch.setattr(config, "PV_TRACKING_MAX_LAT", 50.0)
    monkeypatch.setattr(config, "PV_SOLAR_THERMAL_MODEL", "pv")
    m = provenance.mismatches(before, provenance.fingerprint(None, None, None))
    assert any("pv_tracking_max_lat" in x for x in m) and any("pv_solar_thermal_model" in x for x in m)


# ----------------------------------------------------------------- A6: provenance

def test_git_commit_without_repository_or_git(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))   # tmp may lie inside another repository
    assert provenance.git_commit(tmp_path).startswith("unknown")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert provenance.git_commit(ROOT) == "unknown (no git)"


def test_git_commit_marks_changes(tmp_path):
    if subprocess.run(["git", "--version"], capture_output=True).returncode != 0:
        pytest.skip("no git")
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}
    run = lambda *a: subprocess.run(["git", "-C", str(tmp_path), *a], check=True, capture_output=True, env=env)  # noqa: E731
    run("init", "-q")
    (tmp_path / "a.py").write_text("x = 1\n")
    run("add", "a.py")
    run("commit", "-q", "-m", "c")
    clean = provenance.git_commit(tmp_path)
    assert "+" not in clean and len(clean) >= 7
    (tmp_path / "a.py").write_text("x = 2\n")
    one = provenance.git_commit(tmp_path)
    assert one.startswith(clean + "+changes.")
    (tmp_path / "a.py").write_text("x = 3\n")
    assert provenance.git_commit(tmp_path) not in (one, clean)
    (tmp_path / "a.py").write_text("x = 1\n")
    (tmp_path / "b.py").write_text("y = 1\n")              # an untracked file counts
    assert provenance.git_commit(tmp_path).startswith(clean + "+changes.")


def test_snapshots_are_pinned():
    for name in ("MASTR", "GEORISQUES", "ODRE", "REPD", "VBK", "ENS", "NVE"):
        assert getattr(config, f"{name}_SNAPSHOT"), name
    assert config.OFFICIAL_CAPACITY_FULL_DATE
    s = provenance.settings()
    for key in ("wind_turbines", "wind_wakes", "pv_distributed_profile", "pv_rooftop_tilt_deg"):
        assert key in s
    assert provenance.settings("start-year", "none")["wind_turbines"] == "start-year"


def test_mismatches():
    cur = {"cerfres_version": "1.3.0", "cerfres_git_commit": "abc", "cerfres_snapshots": json.dumps({"ens": "1"}),
           "cerfres_settings": json.dumps({"wind_wakes": "jensen"})}
    assert provenance.mismatches(dict(cur), cur) == []
    assert provenance.mismatches({}, cur)[0].endswith("not recorded")
    assert provenance.mismatches(None, cur) == ["file unreadable"]
    other = {**cur, "cerfres_settings": json.dumps({"wind_wakes": "none"})}
    assert provenance.mismatches(other, cur) == ["cerfres_settings: wind_wakes='none'->'jensen'"]


def _grid(path: Path, attrs: dict | None):
    import xarray as xr
    path.parent.mkdir(parents=True, exist_ok=True)
    xr.Dataset({"v": ("t", np.zeros(2))}, attrs=attrs or {}).to_netcdf(path, engine="h5netcdf")


def test_pipeline_refuses_a_root_written_otherwise(tmp_path, capsys):
    import run_pipeline as rp
    root = tmp_path / "root"
    args = ["--output-root", str(root), "--years", "2015", "--months", "1-2", "--factor-set", str(tmp_path),
            "--dry-run"]
    assert rp.main(args) == 0                                  # an empty root
    cur = provenance.fingerprint()
    _grid(root / "per-farm-production" / "2015" / "01_2015_pv_wind_grid.nc", cur)
    assert rp.main(args) == 0                                  # written with this commit and these settings
    _grid(root / "per-farm-production" / "2015" / "02_2015_pv_wind_grid.nc", None)
    assert rp.main(args) == 3                                  # a month without provenance
    assert "02_2015_pv_wind_grid.nc" in capsys.readouterr().err
    assert rp.main(args + ["--allow-mixed"]) == 0
    other = {**cur, "cerfres_settings": json.dumps({**json.loads(cur["cerfres_settings"]), "wind_wakes": "none"})}
    _grid(root / "per-farm-production" / "2015" / "02_2015_pv_wind_grid.nc", other)
    assert rp.main(args) == 3
    assert "wind_wakes='none'->'jensen'" in capsys.readouterr().err
    assert rp.main(args[:-1] + ["--wind-wakes", "none", "--dry-run"]) == 3   # now month 1 differs
