"""Step 13 addendum: distributed PV with the population profile (pv_rooftop), the typical turbine
rating, and the internal per-row PV series."""
import sys
import types
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import pv_rooftop as pr  # noqa: E402
import wind_turbines as wt  # noqa: E402


def test_boxes_weighted_centroids():
    lat = np.array([50.1, 50.4, 50.2, 51.3])
    lon = np.array([4.1, 4.3, -0.2, 4.1])
    w = np.array([1.0, 3.0, 2.0, 2.0])
    box, blat, blon, bw = pr.boxes(lat, lon, w, 0.5)
    assert box[0] == box[1] and len(set(box)) == 3
    b = box[0]
    assert blat[b] == pytest.approx((50.1 + 3 * 50.4) / 4) and blon[b] == pytest.approx((4.1 + 3 * 4.3) / 4)
    assert bw.sum() == pytest.approx(8.0)
    # longitudes 0..360 are wrapped: 359.8 is -0.2
    box2, _, blon2, _ = pr.boxes(np.array([50.2]), np.array([359.8]), np.array([1.0]), 0.5)
    assert blon2[0] == pytest.approx(-0.2)


def _cells(n=6):
    y = np.arange(n)
    x = np.arange(n) + 10
    w = np.array([1.0, 2.0, 3.0, 1.0, 1.0, 2.0])[:n]
    lat = np.array([46.1, 46.2, 46.9, 47.3, 47.4, 46.15])[:n]
    lon = np.array([7.1, 7.2, 7.3, 8.6, 8.7, 7.15])[:n]
    return y, x, w, lat, lon


def test_area_rooftop_whole_country_and_zone():
    y, x, w, lat, lon = _cells()
    rt = pr.area_rooftop("Switzerland", "Switzerland (CH)", y, x, w, lat, lon, 0.5)
    assert rt.cell_w.sum() == pytest.approx(1.0) and rt.box_w.sum() == pytest.approx(1.0)
    assert rt.n_boxes == 3 and len(rt.cell_w) == 6
    # a zone keeps its own cells (zones given; bidding_zones.locate otherwise)
    zones = np.array(["DK1", "DK1", "DK2", "DK2", "DK1", "DK2"], dtype=object)
    rz = pr.area_rooftop("Denmark", "DK2", y, x, w, lat, lon, 0.5, zones=zones)
    assert sorted(rz.cell_y.tolist()) == [2, 3, 5] and rz.cell_w.sum() == pytest.approx(1.0)
    assert pr.area_rooftop("Denmark", "DK2", y, x, w, lat, lon, 0.5, zones=np.full(6, "DK1", dtype=object)) is None


def test_cell_series_sum_to_the_area_series():
    y, x, w, lat, lon = _cells()
    rt = pr.area_rooftop("Switzerland", "Switzerland (CH)", y, x, w, lat, lon, 0.5)
    T = 24
    rng = np.random.default_rng(1)
    P = rng.uniform(0, 0.8, size=(rt.n_boxes, T))
    P[:, :5] = 0.0                                      # night
    P[0, 5] = 0.3                                       # one box lit before the others
    P[1:, 5] = 0.0
    p = rt.area_profile(P)
    assert p == pytest.approx(rt.box_w @ P)
    D = 100.0 * p                                       # 100 MWac of distributed PV
    cells = rt.cell_series(D, P)
    assert cells.shape == (T, len(rt.cell_w))
    np.testing.assert_allclose(cells.sum(axis=1), D, atol=1e-12)
    # each cell has its own box's shape: at hour 5 only box 0's cells are lit
    lit = rt.cell_box == 0
    assert (cells[5, lit] > 0).all() and (cells[5, ~lit] == 0).all()
    # where p = 0 a positive series is split by population
    Dn = np.ones(T)
    np.testing.assert_allclose(rt.cell_series(Dn, P)[0], rt.cell_w)


def test_zone_shares():
    import config
    if not Path(config.BIDDING_ZONES_GEOJSON).is_file():
        pytest.skip("no bidding-zone polygons")
    # Aarhus (DK1) and Copenhagen (DK2)
    s = pr.zone_shares("Denmark", np.array([56.16, 55.68]), np.array([10.20, 12.57]), np.array([1.0, 3.0]))
    assert s == pytest.approx({"DK1": 0.25, "DK2": 0.75})
    assert pr.zone_shares("Switzerland", np.array([46.9]), np.array([7.4]), np.array([1.0])) == {}


# ------------------------------------------------------------------------------ typical rating (item 7)

def test_typical_table_rating_and_old_tables():
    rows = []
    for c in ("DE", "DK", "FR"):
        for y in (1998, 2003, 2008, 2013, 2017, 2020, 2023):
            for i in range(12):
                rows.append((c, y, 10.0 + i, 2.0 + (y - 1995) / 10.0))
    a = np.array(rows, dtype=object)
    cap = a[:, 2].astype(float)
    rating = a[:, 3].astype(float) * 1000.0
    year = a[:, 1].astype(int)
    off = 36
    t = wt.build_table(np.r_[cap, np.full(off, 100.0)], np.r_[np.full(len(a), 100.0), np.full(off, 100.0)],
                       np.r_[np.full(len(a), 350.0), np.full(off, 380.0)],
                       np.r_[np.full(len(a), wt.ONSHORE, dtype=object), np.full(off, wt.OFFSHORE, dtype=object)],
                       np.r_[year, np.repeat([2003, 2012, 2021], 12)],
                       np.r_[a[:, 0], np.tile(np.array(["DE", "DK", "NO"], dtype=object), 12)],
                       rating=np.r_[rating, np.full(off, 5000.0)])
    assert wt.RATING_COL in t.columns
    first = t[t["Bucket"] == wt.ONSHORE].iloc[0]
    m = year == 1998
    assert first[wt.RATING_COL] == round(np.average(rating[m], weights=cap[m]))
    tab = wt.TypicalTable(t)
    kw = tab.lookup_rating(np.array([wt.ONSHORE, wt.OFFSHORE], dtype=object), np.array([1998, 2015]))
    assert kw[0] == first[wt.RATING_COL] and kw[1] == 5000.0
    # a table of step 12/13 (no rating column) reads and gives None
    assert wt.TypicalTable(t.drop(columns=[wt.RATING_COL])).lookup_rating(np.array([wt.ONSHORE]), np.array([2000])) is None


def test_repository_typical_table_has_ratings():
    import config
    t = wt.TypicalTable.read(config.WIND_TURBINE_TYPICAL_CSV)
    assert wt.RATING_COL in t.table.columns
    kw = t.lookup_rating(np.array([wt.ONSHORE] * 2, dtype=object), np.array([1999, 2023]))
    assert 500 < kw[0] < kw[1] < 8000


def test_fallback_rating_is_the_typical_class_rating():
    pytest.importorskip("turbine_models")
    pytest.importorskip("pvlib")
    import weather_energy_monthly as wem
    import wind_farms
    t = wt.TypicalTable(pd.DataFrame([
        {"Bucket": wt.ONSHORE, "First year": pd.NA, "Last year": 2010, "Specific power (W/m2)": 400,
         "Hub height (m)": 80.0, wt.RATING_COL: 2000},
        {"Bucket": wt.ONSHORE, "First year": 2011, "Last year": pd.NA, "Specific power (W/m2)": 300,
         "Hub height (m)": 120.0, wt.RATING_COL: 4000},
        {"Bucket": wt.OFFSHORE, "First year": pd.NA, "Last year": pd.NA, "Specific power (W/m2)": 370,
         "Hub height (m)": 110.0, wt.RATING_COL: 8000}]).astype({"First year": "Int64", "Last year": "Int64"}))
    df = pd.DataFrame({"Capacity (MW)": [100.0, 100.0, 100.0, 30.0], "Start year": [2005, 2020, 2020, 2020],
                       "Installation Type": ["Onshore", "Onshore", "Offshore", "Onshore"],
                       "Number of turbines": [np.nan, np.nan, np.nan, 10]})
    stub = types.SimpleNamespace(df=df, ref_startyear=2013, typical=t)
    mw, src = wem.WindCalculator.fallback_rated_mw(stub)
    assert src == "typical rating" and mw.tolist() == [2.0, 4.0, 8.0, 4.0]
    n = wind_farms.row_turbines(df, mw)
    assert n.tolist() == [50.0, 25.0, 12.5, 10.0]          # a register count wins


# ------------------------------------------------------------------------------ per-row PV series (item 3)

def test_pv_farm_series_written_internal(tmp_path):
    pytest.importorskip("pvlib")
    xr = pytest.importorskip("xarray")
    import weather_energy_monthly as wem
    import build_release_archives as bra
    pv = wem.PVCalculator.__new__(wem.PVCalculator)
    pv.start_month(True)
    T = 5
    df = pd.DataFrame({"GEM phase ID": ["G1", "G2"], "GEM location ID": ["L1", "L1"], "Project Name": ["A", "A"],
                       "Country/Area": "Belgium", "Capacity (MW)": [10.0, 25.0], "Capacity Rating": ["MWac", "MWp/dc"],
                       "Technology Type": ["PV", "PV"], "Start year": [2014, 2016], "Start date": [None, "2016-05-01"],
                       "Latitude": [50.8, 50.9], "Longitude": [4.3, 4.4], "Source": "GEM 2026-02", "Source ID": ""})
    power = np.arange(2 * T, dtype=np.float32).reshape(T, 2)
    pv._month_rows.append(("Belgium (BE)", df, np.array([1.0, 1.0]), power))
    pv._month_distributed["Belgium (BE)"] = np.full(T, 7.0, dtype=np.float32)
    # step 14: the month files carry the run's provenance (MonthlyRunner.provenance_attrs)
    prov = {"cerfres_version": "1.3.0", "cerfres_git_commit": "abc123", "cerfres_snapshots": "{}",
            "cerfres_settings": "{}"}
    ns = types.SimpleNamespace(pv=pv, out_dir_farm_series=tmp_path, _write_atomic=wem.MonthlyRunner._write_atomic,
                               PV_FARM_TEXT=wem.MonthlyRunner.PV_FARM_TEXT, provenance_attrs=lambda: dict(prov))
    ms = wem.MonthSpec("2015", "07", "jul")
    out = wem.MonthlyRunner.write_pv_farm_series(ns, ms, pd.date_range("2015-07-01 01:00", periods=T, freq="h").values)
    assert out.name == "07_2015_pv_farms.nc"
    with xr.open_dataset(out) as f:
        assert f["pv_power_mw"].dtype == np.float32 and f.sizes["row"] == 2
        np.testing.assert_allclose(f["pv_power_mw"].values, power)
        assert f["capacity_mw_ac_equivalent"].values.tolist() == [10.0, 20.0]
        assert f["distributed_pv_power_mw"].sel(distributed_area="Belgium (BE)").values.tolist() == [7.0] * T
        assert f["area"].values.tolist() == ["Belgium (BE)"] * 2
        assert "NOT FOR RELEASE" in f.attrs["note"] and f["location_id"].values.tolist() == ["L1", "L1"]
        assert f.attrs["cerfres_git_commit"] == "abc123" and f.attrs["cerfres_version"] == "1.3.0"
    pv.release_month()
    assert pv.month_farm_series() is None
    assert "_pv_farms" in bra.INTERNAL_NAMES
