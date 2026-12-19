"""weather_energy_monthly.py --pv-from (step 12): wind recalculated, solar taken over unchanged.

The solar values in the new files must be bitwise those of the root read from; the factor file must
be complete; nothing may be written in that root; a month the root has not finished is calculated
in full (here: the PV calculator is then asked for)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

pytest.importorskip("pvlib")
pytest.importorskip("turbine_models")
xr = pytest.importorskip("xarray")

import factor_history  # noqa: E402
import weather_energy_monthly as wem  # noqa: E402

T, NY, NX = 6, 5, 7
YEAR, MM = "2015", "01"
MS = wem.MonthSpec(YEAR, MM, "jan")
TIME = pd.date_range("2015-01-01", periods=T, freq="h").values
LAT = np.linspace(50, 51, NY)[:, None] * np.ones((1, NX))
LON = np.linspace(5, 7, NX)[None, :] * np.ones((NY, 1))


def _old_root(root: Path) -> dict:
    """A finished month in an older run root, with awkward values (NaN, subnormal, -0.0)."""
    rng = np.random.default_rng(0)
    n = len(wem.countries_codes)
    pv = rng.uniform(0, 5000, (T, n))
    pv[0, 0] = np.nan
    pv[1, 1] = 5e-324
    pv[2, 2] = -0.0
    pv25 = rng.uniform(0, 5000, (T, n))
    grid_pv = rng.uniform(0, 50, (T, NY, NX)).astype(np.float32)
    grid_pv[0, 0, 0] = np.float32(1e-45)
    grid_dist = rng.uniform(0, 5, (T, NY, NX)).astype(np.float32)
    agg = xr.Dataset({"pv_power_mw": (("time", "area"), pv), "pv_power_mw_2025": (("time", "area"), pv25),
                      "wind_power_mw": (("time", "area"), np.full((T, n), 7.0)),
                      "wind_power_mw_2025": (("time", "area"), np.full((T, n), 7.0))},
                     coords={"time": TIME, "area": np.array(wem.countries_codes, dtype="U")},
                     attrs={"year": YEAR, "month_number": MM, "month_name": "jan", "note": wem.SERIES_NOTE})
    grid = xr.Dataset({"wind_power_mw_onshore": (("time", "y", "x"), np.full((T, NY, NX), 9, np.float32)),
                       "wind_power_mw_offshore": (("time", "y", "x"), np.full((T, NY, NX), 9, np.float32)),
                       "pv_power_mw": (("time", "y", "x"), grid_pv),
                       "pv_power_mw_distributed": (("time", "y", "x"), grid_dist)},
                      coords={"time": (("time",), TIME), "y": (("y",), np.arange(NY)), "x": (("x",), np.arange(NX)),
                              "latitude": (("y", "x"), LAT), "longitude": (("y", "x"), LON)})
    (root / "country-aggregated-production" / YEAR).mkdir(parents=True)
    (root / "per-farm-production" / YEAR).mkdir(parents=True)
    (root / "correction_factors_run" / YEAR).mkdir(parents=True)
    wem.MonthlyRunner._write_atomic(agg, root / "country-aggregated-production" / YEAR /
                                    f"{MM}_{YEAR}_pv_wind_country_timeseries.nc")
    wem.MonthlyRunner._write_atomic(grid, root / "per-farm-production" / YEAR / f"{MM}_{YEAR}_pv_wind_grid.nc")
    factors = pd.DataFrame({"Area": wem.countries_codes, "PV_Factor": rng.uniform(0.5, 1.5, n) / 3,
                            "Wind_Factor": 1.0, "PV_Status": "observed", "Wind_Status": "observed"})
    factors.loc[3, "PV_Status"] = "fallback"
    factors.to_csv(root / "correction_factors_run" / YEAR / f"{MM}_{YEAR}_pv_wind_country_factors.csv", index=False)
    # what an old run leaves: locks, a status file, a STOP file
    logs = root / "logs" / "pipeline"
    (logs / "locks" / f"{YEAR}_{MM}.lock").mkdir(parents=True)
    (logs / "STOP").write_text("")
    (logs / "status.tsv").write_text("year\tmonth\n")
    return {"pv": pv, "pv25": pv25, "grid_pv": grid_pv, "grid_dist": grid_dist, "factors": factors}


class StubWind:
    """Wind of every area: 1 MW per hour as built, 2 MW in the 2025 fleet, one farm at cell (1, 2)."""

    def __init__(self):
        self.prepared = []

    def open_weather(self, ms):
        return xr.Dataset(coords={"valid_time": TIME, "latitude": (("y", "x"), LAT), "longitude": (("y", "x"), LON)})

    def prepare_month(self, ms, ds, indexer):
        self.prepared.append(ms)

    def release_month(self):
        pass

    def country_timeseries(self, ms, ds, indexer, loader, actual, country, code, **kw):
        df = pd.DataFrame({wem.GRID_Y: [1], wem.GRID_X: [2], "Installation Type": ["Onshore"]})
        return np.ones(T), np.full(T, 2.0), 1.25, df, [(0, np.full(T, 2.0))]


class StubLoader:
    def load_month_file(self, year, month):
        return pd.DataFrame(columns=["AreaDisplayName", "AreaCode", "ProductionType", "ActualGenerationOutput[MW]",
                                     "DateTime(UTC)"])

    def solar_series_mw(self, *a):
        return pd.Series(dtype=float)

    def wind_series_mw(self, *a):
        return pd.Series(dtype=float)


def _listing(root: Path) -> dict:
    return {str(p.relative_to(root)): (p.stat().st_size, p.stat().st_mtime_ns) for p in sorted(root.rglob("*"))}


def _runner(tmp_path, old, monkeypatch, pv=None):
    def no_pv(*a, **k):
        raise AssertionError("the PV calculator must not be built when the solar output is taken over")
    if pv is None:
        monkeypatch.setattr(wem, "PVCalculator", no_pv)
    new = tmp_path / "new"
    r = wem.MonthlyRunner(new / "agg" / YEAR, new / "farm" / YEAR, new / "factors" / YEAR, factor_set_dir=None,
                          figures_dir=new / "figures", pv_from=old, wind=StubWind(), pv=pv)
    r.actual_loader = StubLoader()
    r.plotting_timeseries = lambda **kw: None
    return r, new


def test_solar_is_bitwise_identical_and_files_complete(tmp_path, monkeypatch):
    old = tmp_path / "old"
    ref = _old_root(old)
    before = _listing(old)
    runner, new = _runner(tmp_path, old, monkeypatch)
    runner.run_month(MS)
    assert _listing(old) == before                          # nothing written, moved or touched there

    with xr.open_dataset(new / "agg" / YEAR / f"{MM}_{YEAR}_pv_wind_country_timeseries.nc") as a:
        for var, want in (("pv_power_mw", ref["pv"]), ("pv_power_mw_2025", ref["pv25"])):
            got = a[var].values
            assert got.dtype == want.dtype and got.tobytes() == want.tobytes(), var
        assert (a["wind_power_mw"].values == 1.0).all() and (a["wind_power_mw_2025"].values == 2.0).all()
        assert [str(v) for v in a["area"].values] == wem.countries_codes
        with xr.open_dataset(old / "country-aggregated-production" / YEAR /
                             f"{MM}_{YEAR}_pv_wind_country_timeseries.nc") as o:
            assert a["time"].values.dtype == o["time"].values.dtype
            assert np.array_equal(a["time"].values, o["time"].values)
            # the old attributes are kept; step 13 adds the wind time and model ones (none for this stub)
            assert {k: v for k, v in a.attrs.items() if k in o.attrs} == o.attrs
    with xr.open_dataset(new / "farm" / YEAR / f"{MM}_{YEAR}_pv_wind_grid.nc") as g:
        for var, want in (("pv_power_mw", ref["grid_pv"]), ("pv_power_mw_distributed", ref["grid_dist"])):
            got = g[var].values
            assert got.dtype == want.dtype and got.tobytes() == want.tobytes(), var
        on = g["wind_power_mw_onshore"].values
        assert on[:, 1, 2] == pytest.approx(2.0 * len(wem.countries_codes)) and on.sum() == pytest.approx(on[:, 1, 2].sum())
        assert not g["wind_power_mw_offshore"].values.any()
        assert g["latitude"].values.tobytes() == LAT.tobytes()
    f = pd.read_csv(new / "factors" / YEAR / f"{MM}_{YEAR}_pv_wind_country_factors.csv")
    assert list(f.columns) == factor_history.FACTOR_FILE_COLUMNS and f["Area"].tolist() == wem.countries_codes
    assert f["PV_Factor"].tolist() == ref["factors"]["PV_Factor"].tolist()      # exact floats
    assert f["PV_Status"].tolist() == ref["factors"]["PV_Status"].tolist()
    assert (f["Wind_Factor"] == 1.25).all()


def test_month_not_finished_in_the_root_is_calculated_in_full(tmp_path, monkeypatch):
    old = tmp_path / "old"
    _old_root(old)
    (old / "per-farm-production" / YEAR / f"{MM}_{YEAR}_pv_wind_grid.nc").unlink()   # not finished
    built = []

    class StopHere(Exception):
        pass

    class PV:
        def open_weather(self, ms):
            built.append(ms)
            raise StopHere

    runner, _ = _runner(tmp_path, old, monkeypatch, pv=PV())
    assert not runner.pv_from.finished(MS)
    with pytest.raises(StopHere):
        runner.run_month(MS)
    assert built == [MS]


def test_incomplete_factor_file_is_not_finished(tmp_path):
    old = tmp_path / "old"
    _old_root(old)
    f = old / "correction_factors_run" / YEAR / f"{MM}_{YEAR}_pv_wind_country_factors.csv"
    pd.read_csv(f).iloc[:10].to_csv(f, index=False)
    assert not wem.PvFromRoot(old).finished(MS)


def test_output_inside_the_root_is_refused(tmp_path, monkeypatch):
    old = tmp_path / "old"
    _old_root(old)
    with pytest.raises(ValueError, match="only read"):
        wem.MonthlyRunner(old / "country-aggregated-production" / YEAR, tmp_path / "f", tmp_path / "c",
                          figures_dir=tmp_path / "fig", pv_from=old, wind=StubWind(), pv=object())
    assert not (old / "country-aggregated-production" / YEAR / ".tmp").exists()
    assert os.listdir(old / "country-aggregated-production" / YEAR) == [f"{MM}_{YEAR}_pv_wind_country_timeseries.nc"]
