"""Step 17: the fixed wind loss (wind_losses.py) and scripts/apply_wind_losses.py on a small fake root."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import apply_wind_losses as awl  # noqa: E402
import wind_losses as wl  # noqa: E402

xr = pytest.importorskip("xarray")
pytest.importorskip("h5netcdf")
pytest.importorskip("dask")

COMP = {"zlib": True, "complevel": 4}
AREAS = ["Austria (AT)", "Belgium (BE)", "Croatia (HR)"]


def _write(ds, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    ds.to_netcdf(path, engine="h5netcdf", encoding={v: COMP for v in ds.data_vars if ds[v].dtype.kind == "f"})


def fake_root(root: Path, year=2015, month=1, nt=50) -> Path:
    rng = np.random.default_rng(1)
    t = pd.date_range(f"{year}-{month:02d}-01 01:00", periods=nt, freq="h")
    mm, y = f"{month:02d}", str(year)
    attrs = {"year": y, "month_number": mm, "note": "Uncalibrated series", "cerfres_version": "1.3.0"}
    ser = xr.Dataset({k: (("time", "area"), rng.random((nt, 3)) * 100)
                      for k in ("pv_power_mw", "pv_power_mw_2025", "wind_power_mw", "wind_power_mw_2025")},
                     coords={"time": t, "area": AREAS}, attrs=attrs)
    ser["pv_power_mw"].attrs["units"] = "MW"
    # per-farm wind (step 18: area and installation_type): AT one onshore farm, BE one offshore and
    # one onshore farm, HR none; the series' as-built total is the farms' sum (Croatia: 0)
    farm_mw = (rng.random((nt, 3)) * 5).astype("float32")
    tot = np.zeros((nt, 3))
    tot[:, 0] = farm_mw[:, 0]
    tot[:, 1] = farm_mw[:, 1].astype(float) + farm_mw[:, 2]
    ser["wind_power_mw"] = (("time", "area"), tot)
    _write(ser, root / "country-aggregated-production" / y / f"{mm}_{y}_pv_wind_country_timeseries.nc")
    grid = xr.Dataset({k: (("time", "y", "x"), (rng.random((nt, 4, 5)) * 10).astype("float32"))
                       for k in ("wind_power_mw_onshore", "wind_power_mw_offshore", "pv_power_mw",
                                 "pv_power_mw_distributed")},
                      coords={"time": t, "y": np.arange(4), "x": np.arange(5),
                              "latitude": (("y", "x"), np.ones((4, 5))), "longitude": (("y", "x"), np.ones((4, 5)))},
                      attrs=attrs)
    _write(grid, root / "per-farm-production" / y / f"{mm}_{y}_pv_wind_grid.nc")
    farms = xr.Dataset({"wind_power_mw": (("time", "farm"), farm_mw),
                        "capacity_mw": ("farm", np.array([5.0, 6.0, 7.0], "float32")),
                        "country": ("farm", np.array(["Austria", "Belgium", "Belgium"])),
                        "area": ("farm", np.array(AREAS[:2] + AREAS[1:2])),
                        "installation_type": ("farm", np.array(["onshore", "offshore", "onshore"]))},
                       coords={"time": t, "farm": ["a", "b", "c"]}, attrs=attrs)
    _write(farms, root / "per-farm-series" / y / f"{mm}_{y}_wind_farms.nc")
    pv = xr.Dataset({"pv_power_mw": (("time", "row"), rng.random((nt, 2)).astype("float32"))},
                    coords={"time": t, "row": [0, 1]}, attrs=attrs)
    _write(pv, root / "per-farm-series" / y / f"{mm}_{y}_pv_farms.nc")
    fac = pd.DataFrame({"Area": AREAS, "PV_Factor": [0.8, 1.0, 1.1], "Wind_Factor": [0.9, 1.0, 0.72],
                        "PV_Status": ["observed", "no_observation", "observed"],
                        "Wind_Status": ["observed", "no_observation", "historical_fallback"]})
    p = root / "correction_factors_run" / y / f"{mm}_{y}_pv_wind_country_factors.csv"
    p.parent.mkdir(parents=True, exist_ok=True)
    fac.to_csv(p, index=False)
    return root


def test_output_factor_and_guard():
    assert wl.output_factor() == pytest.approx(0.9)
    with pytest.raises(ValueError):
        wl.output_factor(1.0)
    with pytest.raises(wl.AlreadyApplied):
        wl.check_not_applied(wl.loss_attrs(), "x")
    wl.check_not_applied({"note": "x"}, "x")
    a = np.array([1.0, 2.0], "float32")
    assert wl.scale(a, 0.9).dtype == np.float32


def test_scale_factor_table_only_ratio_statuses():
    f = pd.DataFrame({"Area": ["A", "B", "C", "D"], "PV_Factor": [0.5, 1, 1, 1], "Wind_Factor": [0.9, 0.81, 1.0, 1.2],
                      "PV_Status": ["observed"] * 4,
                      "Wind_Status": ["observed", "historical_fallback", "no_observation", "invalid_observation"]})
    out, warn = wl.scale_factor_table(f)
    assert list(out["Wind_Factor"]) == pytest.approx([1.0, 0.9, 1.0, 1.2])
    assert list(out["PV_Factor"]) == list(f["PV_Factor"])
    assert len(warn) == 1 and warn[0].startswith("D:")      # a non-ratio status with a factor other than 1


def test_apply_wind_losses_on_a_fake_root(tmp_path):
    src = fake_root(tmp_path / "run")
    dest = tmp_path / "run_losses"
    assert awl.main(["--source", str(src), "--dest", str(dest), "--jobs", "1"]) == 0
    s_ser = xr.open_dataset(src / "country-aggregated-production/2015/01_2015_pv_wind_country_timeseries.nc")
    d_ser = xr.open_dataset(dest / "country-aggregated-production/2015/01_2015_pv_wind_country_timeseries.nc")
    np.testing.assert_allclose(d_ser["wind_power_mw"].values, s_ser["wind_power_mw"].values * 0.9, rtol=1e-15)
    np.testing.assert_allclose(d_ser["wind_power_mw_2025"].values, s_ser["wind_power_mw_2025"].values * 0.9, rtol=1e-15)
    np.testing.assert_array_equal(d_ser["pv_power_mw"].values, s_ser["pv_power_mw"].values)
    assert d_ser.attrs[wl.ATTR] == "0.1" and d_ser.attrs["note"] == s_ser.attrs["note"]
    assert d_ser["pv_power_mw"].attrs["units"] == "MW"
    # step 18: the as-built split, with the loss; onshore + offshore = the total
    on, off = d_ser["wind_power_mw_onshore"].values, d_ser["wind_power_mw_offshore"].values
    np.testing.assert_allclose(on + off, d_ser["wind_power_mw"].values, rtol=0, atol=1e-9)
    s_far = xr.open_dataset(src / "per-farm-series/2015/01_2015_wind_farms.nc")
    np.testing.assert_allclose(off[:, 1], s_far["wind_power_mw"].values[:, 1].astype(float) * 0.9, rtol=1e-12)
    assert (off[:, 0] == 0).all() and (off[:, 2] == 0).all() and (on[:, 2] == 0).all()
    s_far.close()
    s_g = xr.open_dataset(src / "per-farm-production/2015/01_2015_pv_wind_grid.nc")
    d_g = xr.open_dataset(dest / "per-farm-production/2015/01_2015_pv_wind_grid.nc")
    assert list(d_g.data_vars) == list(s_g.data_vars)
    assert d_g["wind_power_mw_offshore"].dtype == np.float32
    np.testing.assert_array_equal(d_g["wind_power_mw_onshore"].values,
                                  s_g["wind_power_mw_onshore"].values * np.float32(0.9))
    np.testing.assert_array_equal(d_g["pv_power_mw_distributed"].values, s_g["pv_power_mw_distributed"].values)
    assert d_g["pv_power_mw"].encoding.get("compression") == s_g["pv_power_mw"].encoding.get("compression")
    s_f = xr.open_dataset(src / "per-farm-series/2015/01_2015_wind_farms.nc")
    d_f = xr.open_dataset(dest / "per-farm-series/2015/01_2015_wind_farms.nc")
    np.testing.assert_array_equal(d_f["wind_power_mw"].values, s_f["wind_power_mw"].values * np.float32(0.9))
    np.testing.assert_array_equal(d_f["capacity_mw"].values, s_f["capacity_mw"].values)
    assert list(d_f["country"].values) == list(s_f["country"].values)
    assert (dest / "per-farm-series/2015/01_2015_pv_farms.nc").read_bytes() == \
        (src / "per-farm-series/2015/01_2015_pv_farms.nc").read_bytes()
    fac = pd.read_csv(dest / "correction_factors_run/2015/01_2015_pv_wind_country_factors.csv")
    # observed 0.9 / 0.9, no_observation kept at 1.0, historical_fallback 0.72 / 0.9: the corrected series
    # (model x factor) is unchanged where the factor is a ratio of energies
    assert list(fac["Wind_Factor"]) == pytest.approx([1.0, 1.0, 0.8])
    info = json.loads((dest / wl.MANIFEST).read_text())
    assert info[wl.ATTR] == 0.1 and "2015-01" in info["months"] and not info["months"]["2015-01"]["problems"]
    for d in (s_ser, d_ser, s_g, d_g, s_f, d_f):
        d.close()

    # never twice: the new root as a source, or a file that carries the loss
    with pytest.raises(SystemExit):
        awl.main(["--source", str(dest), "--dest", str(tmp_path / "again")])
    with pytest.raises(wl.AlreadyApplied):
        awl.scale_netcdf(dest / "per-farm-series/2015/01_2015_wind_farms.nc", tmp_path / "x.nc", 0.9, wl.loss_attrs())
    # resumed: finished files are kept
    assert awl.main(["--source", str(src), "--dest", str(dest), "--jobs", "1"]) == 0


def test_dest_must_be_outside_the_source_and_new(tmp_path):
    src = fake_root(tmp_path / "run")
    with pytest.raises(SystemExit):
        awl.main(["--source", str(src), "--dest", str(src / "inside")])
    other = tmp_path / "other"
    other.mkdir()
    (other / "file.txt").write_text("x")
    with pytest.raises(SystemExit):
        awl.main(["--source", str(src), "--dest", str(other)])


def test_unfinished_month_is_skipped(tmp_path):
    src = fake_root(tmp_path / "run")
    (src / "per-farm-production/2015/01_2015_pv_wind_grid.nc").unlink()
    ok, why = awl.finished(awl.month_files(src, 2015, 1))
    assert not ok and "grid" in why
