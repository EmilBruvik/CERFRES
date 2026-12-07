"""Norway: NVE API turbine groups and map points (scripts/fetch_no_registers.py), phases
(fleet_nve.py), plants out of operation, and the switch."""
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

import config
import fetch_no_registers as fno
import fleet_nve as fn
import fleet_sources as fs
import geodesy
import wind_fleet as wf


def _plants():
    """Three plants: Alpha (two groups merged, one other model, one group out of operation),
    Beta (retired as a whole, placed by its plant point), Gamma (no map points, placed by name),
    Delta (no group list, no points)."""
    group = lambda gid, n, kw, maker, model, start, end=None: {  # noqa: E731
        "TurbinID": gid, "AntallTurbiner": n, "TurbinStorrelse_kW": kw, "TurbinProdusent": maker,
        "TurbinType": model, "DatoIdriftsatt": start, "DatoUtavdrift": end}
    base = {"Fylke": "Rogaland", "Kommune": "Sokndal", "ElspotomraadeNummer": 2, "GjsnittNavhoeyde": 90,
            "GjsnittRotordiameter": 0}
    return [
        {**base, "VindkraftAnleggId": 1, "AnleggsNr": 101, "Navn": "Alpha", "InstallertEffekt_MW": 16.6,
         "Turbiner": [group(11, 2, 3600, "Siemens", "SWT-3.6", "2012-03-01T00:00:00"),
                      group(12, 2, 3600, "Siemens", "SWT-3.6", "2012-09-01T00:00:00"),
                      group(13, 1, 2300, "Enercon", "E-70", "2012-05-01T00:00:00"),
                      group(14, 1, 2300, "Enercon", "E-70", "2005-01-01T00:00:00", "2019-06-30T00:00:00")]},
        {**base, "VindkraftAnleggId": 2, "AnleggsNr": 102, "Navn": "Beta", "InstallertEffekt_MW": 0.0,
         "ElspotomraadeNummer": 3, "Turbiner": [group(21, 5, 750, "Vestas", "V47", "1998-07-01T00:00:00",
                                                       "2019-02-27T00:00:00")]},
        {**base, "VindkraftAnleggId": 3, "AnleggsNr": 103, "Navn": "Gamma testpark", "InstallertEffekt_MW": 12.6,
         "Turbiner": [group(31, 3, 4200, None, None, "2023-01-01T00:00:00")]},
        {**base, "VindkraftAnleggId": 4, "AnleggsNr": 104, "Navn": "Delta", "InstallertEffekt_MW": 1.0,
         "Turbiner": []},
    ]


def _points():
    def pts(layer, rows):
        x, y = geodesy.wgs84_to_utm(np.array([r[2] for r in rows]), np.array([r[3] for r in rows]), fno.UTM_ZONE)
        return pd.DataFrame({"layer": layer, "anleggsnr": [r[0] for r in rows], "plant": [r[1] for r in rows],
                             "status": None, "x": x, "y": y,
                             "lat": [r[2] for r in rows], "lon": [r[3] for r in rows]})
    turbines = pts(4, [(101, "Alpha", 58.40, 6.40), (101, "Alpha", 58.42, 6.42), (900, "Gamma", 63.80, 9.60)])
    plants = pts(0, [(101, "Alpha", 58.0, 6.0), (102, "Beta", 58.10, 7.00)])
    return turbines, plants


def _groups():
    g = fno.groups_table(_plants(), {1, 3})
    turbines, plants = _points()
    return fno.place(g, turbines, plants)


def test_groups_table_and_place():
    g = _groups()
    assert len(g) == 7                                           # 4 + 1 + 1 groups + Delta's empty row
    assert g["zone"].tolist()[:5] == ["NO2"] * 4 + ["NO3"]
    assert g["rotor_m"].isna().all() and (g["hub_m"] == 90).all()  # 0 = not given
    src = g.set_index("group_id")["xy_source"]
    assert src[11] == "turbine centroid" and src[21] == "plant point (layer 0)"
    assert src[31] == "name match: Gamma (turbines)"
    a = g.set_index("group_id").loc[11]
    assert (a["lat"], a["lon"]) == pytest.approx((58.41, 6.41), abs=1e-6)
    assert g.loc[g["plant"] == "Delta", "lat"].isna().all()
    assert g.loc[g["plant"] == "Alpha", "in_operation_list"].all() and not g.loc[g["plant"] == "Beta",
                                                                                  "in_operation_list"].any()


def test_utm_points_roundtrip():
    lat, lon = geodesy.utm_to_wgs84(*geodesy.wgs84_to_utm(np.array([63.8]), np.array([9.6]), 33), 33)
    assert (lat[0], lon[0]) == pytest.approx((63.8, 9.6), abs=1e-7)


def test_wind_phases():
    phases, rep = fn.wind_phases(_groups(), "NVE 2026-12-05")
    p = phases.set_index("GEM phase ID")
    assert set(p.index) == {"NVE:1-11", "NVE:1-13", "NVE:1-14", "NVE:2-21", "NVE:3-31"}
    # 11 + 12: same year, model and kW -> one phase from the first date
    assert p.loc["NVE:1-11", "Capacity (MW)"] == pytest.approx(14.4) and p.loc["NVE:1-11", "Number of turbines"] == 4
    assert p.loc["NVE:1-11", "Start date"] == pd.Timestamp("2012-03-01") and p.loc["NVE:1-11", "Status"] == "operating"
    assert p.loc["NVE:1-11", "Turbine model"] == "Siemens SWT-3.6" and p.loc["NVE:1-11", "NVE zone"] == "NO2"
    # a group out of operation ends; the plant out of operation (Beta) is a retired phase
    assert p.loc["NVE:1-14", "Status"] == "retired" and p.loc["NVE:1-14", "End date"] == pd.Timestamp("2019-06-30")
    assert p.loc["NVE:2-21", "Capacity (MW)"] == pytest.approx(3.75) and p.loc["NVE:2-21", "Status"] == "retired"
    assert pd.isna(p.loc["NVE:3-31", "Turbine model"]) and p.loc["NVE:3-31", "Phase Name"] == "2023"
    assert (phases["Installation Type"] == "Onshore").all() and (phases["Country/Area"] == "Norway").all()
    reasons = rep.set_index("plant")["reason"]
    assert reasons["Delta"] == "no turbine group"
    assert rep.loc[rep["group_id"] == 12, "phase_id"].item() == "NVE:1-11"
    fs.check_unique_ids(phases)


def test_operating_periods():
    phases, _ = fn.wind_phases(_groups(), "NVE")
    on = lambda day: set(phases.loc[wf.operating_on(phases, day), "GEM phase ID"])  # noqa: E731
    assert on("2004-12-31") == {"NVE:2-21"}
    assert on("2015-12-31") == {"NVE:1-11", "NVE:1-13", "NVE:1-14", "NVE:2-21"}
    assert on("2025-12-31") == {"NVE:1-11", "NVE:1-13", "NVE:3-31"}


def test_offshore_plants():
    plants = _plants()[:1]
    plants[0]["Navn"] = "Zephyros"
    g = fno.place(fno.groups_table(plants, set()), *_points())
    g["lat"], g["lon"] = 59.14, 5.03
    phases, _ = fn.wind_phases(g, "NVE")
    assert (phases["Installation Type"] == "Offshore floating").all()
    assert (fs.installation_bucket(phases["Installation Type"]) == fs.OFFSHORE).all()


def test_snapshot_dir(tmp_path):
    with pytest.raises(FileNotFoundError):
        fn.snapshot_dir(tmp_path, "")
    for d in ("2026-01-01", "2026-12-05"):
        (tmp_path / d / "derived").mkdir(parents=True)
        (tmp_path / d / "derived" / "DERIVED.json").write_text(json.dumps({}))
    (tmp_path / "2027-01-01").mkdir()                            # not derived
    assert fn.snapshot_dir(tmp_path, "").name == "2026-12-05"
    assert fn.snapshot_dir(tmp_path, "2026-01-01").name == "2026-01-01"


def test_nve_source_registered_and_switched():
    src = fs.WIND_LOADERS["nve"]
    assert src.covers is None and src.id_prefix == "NVE:" and src.label == "NVE"
    assert src.supplement is None and src.redistributable
    assert config.WIND_FLEET_SOURCES["Norway"] == "nve"
    with pytest.raises(ValueError, match="Norway only"):
        fn.load_wind("Sweden")


def test_nve_replaces_all_norwegian_gem_rows():
    gem = fs.standardize(pd.DataFrame({
        "Country/Area": ["Norway", "Norway", "Sweden"], "Project Name": ["A", "Test area", "S"], "Phase Name": "--",
        "Capacity (MW)": [10.0, 10.0, 5.0], "Status": "operating", "Start year": [2012.0, 2010.0, 2012.0],
        "Retired year": np.nan, "Latitude": [58.4, 59.0, 60.0], "Longitude": [6.4, 5.0, 15.0],
        "Installation Type": ["Onshore", "Offshore hard mount", "Onshore"], "GEM phase ID": ["G1", "G2", "G3"],
    }), fs.WIND, numeric=True)
    phases, _ = fn.wind_phases(_groups(), "NVE")
    src = fs.FleetSource("nve", fs.WIND, lambda c: phases, "NVE:", "NVE", None)
    out = fs.apply_fleet_sources(gem, {"Norway": "nve"}, fs.WIND, {"nve": src}, verbose=False)
    no = out[out["Country/Area"] == "Norway"]
    assert no["GEM phase ID"].str.startswith("NVE:").all() and len(no) == len(phases)
    assert "G3" in set(out["GEM phase ID"])
