"""Sweden: Vindbrukskollen conversion (scripts/fetch_se_registers.py), phases (fleet_vbk.py), the
offshore overlap with GEM, and the pre-2008 GEM supplement with the presence test."""
from __future__ import annotations

import struct
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_se_registers as fse
import fleet_sources as fs
import fleet_vbk as fv
import geodesy
import wind_fleet as wf


def _raw(rows):
    cols = ["OBJECTID", "TIV_ID", "PROJNAMN", "STATUS", "NAVHOJD", "ROTDIAMETER", "FABRIKATID", "MODELL",
            "PLAN_EFFEKT_TOT", "INST_EFFEKT_TOT", "OMRID", "UPPFORT", "NEDMONTERAD", "NEDMONTERAD_AR", "LANSKOD",
            "KOMKOD", "X_KOORD", "Y_KOORD", "ParentGUID"]
    out = []
    for r in rows:
        lat, lon = r.pop("lat", np.nan), r.pop("lon", np.nan)
        if np.isfinite(lat):
            e, n = geodesy.wgs84_to_sweref99tm(lat, lon)
            r.setdefault("X_KOORD", float(e))
            r.setdefault("Y_KOORD", float(n))
        out.append({c: r.get(c) for c in cols})
    return pd.DataFrame(out, columns=cols)


def _turbines():
    base = dict(STATUS="Uppförd", FABRIKATID="Vestas", MODELL="V90", INST_EFFEKT_TOT=2.0, NAVHOJD=80, ROTDIAMETER=90,
                LANSKOD="Skåne Län", KOMKOD="Lund", ParentGUID="P1", OMRID="1281-V-001", PROJNAMN="Alpha")
    rows = [
        {**base, "OBJECTID": 1, "TIV_ID": "T1", "UPPFORT": "2010-05-01", "lat": 55.70, "lon": 13.20},
        {**base, "OBJECTID": 2, "TIV_ID": "T2", "UPPFORT": "2010-09-01", "lat": 55.71, "lon": 13.21},
        # same site and year, other model -> own phase
        {**base, "OBJECTID": 3, "TIV_ID": "T3", "UPPFORT": "2010-06-01", "MODELL": "N117", "FABRIKATID": "Nordex",
         "INST_EFFEKT_TOT": 3.0, "lat": 55.705, "lon": 13.205},
        # same key 15 km away -> split
        {**base, "OBJECTID": 4, "TIV_ID": "T4", "UPPFORT": "2010-07-01", "lat": 55.835, "lon": 13.20},
        # dismantled
        {**base, "OBJECTID": 5, "TIV_ID": "T5", "STATUS": "Nedmonterad", "NEDMONTERAD": "Ja", "UPPFORT": "1999-01-01",
         "NEDMONTERAD_AR": "2015-01-01", "INST_EFFEKT_TOT": 0.6, "MODELL": None, "FABRIKATID": "Uppgift saknas",
         "ROTDIAMETER": 44, "ParentGUID": "P2", "PROJNAMN": "Old", "lat": 56.0, "lon": 14.0},
        # planned / dropped / no status: left out
        {**base, "OBJECTID": 6, "TIV_ID": "T6", "STATUS": "Aktuell", "INST_EFFEKT_TOT": None, "PLAN_EFFEKT_TOT": 6.0,
         "ParentGUID": "P3", "lat": 57.0, "lon": 14.0},
        {**base, "OBJECTID": 7, "TIV_ID": "T7", "STATUS": "Ej aktuell", "UPPFORT": "2024-01-01", "INST_EFFEKT_TOT": None,
         "ParentGUID": "P4", "lat": 57.5, "lon": 14.0},
        # capacity from the planned value
        {**base, "OBJECTID": 8, "TIV_ID": "T8", "UPPFORT": "2020-01-01", "INST_EFFEKT_TOT": None, "PLAN_EFFEKT_TOT": 4.2,
         "ParentGUID": "P5", "PROJNAMN": "Plan MW", "lat": 63.0, "lon": 17.0},
        # lake farm that GEM lists as offshore
        {**base, "OBJECTID": 9, "TIV_ID": "T9", "UPPFORT": "2009-12-15", "INST_EFFEKT_TOT": 3.0, "ParentGUID": "P6",
         "PROJNAMN": "Lake", "lat": 59.26, "lon": 13.35},
        # no coordinates
        {**base, "OBJECTID": 10, "TIV_ID": "T10", "UPPFORT": "2012-01-01", "ParentGUID": "P7", "X_KOORD": 0.0,
         "Y_KOORD": 0.0},
    ]
    t = fse.parse(_raw(rows))
    t.insert(0, "layer", fv.PERMIT_LAYER)
    # notification layer: no ParentGUID, OMRID only; one placeholder date
    note = fse.parse(_raw([
        dict(OBJECTID=1, TIV_ID=None, STATUS="Uppförd", INST_EFFEKT_TOT=0.5, OMRID="A-1", PROJNAMN="Small",
             UPPFORT="1996-06-01", lat=58.0, lon=12.0),
        dict(OBJECTID=2, TIV_ID=None, STATUS="Uppförd", INST_EFFEKT_TOT=0.5, OMRID="A-1", PROJNAMN="Small",
             UPPFORT="1996-08-01", lat=58.001, lon=12.0),
        dict(OBJECTID=3, TIV_ID=None, STATUS="Uppförd", INST_EFFEKT_TOT=0.1, OMRID="A-2", PROJNAMN="Unknown",
             UPPFORT="1900-01-01", lat=58.5, lon=12.0),
    ]).assign(ETV_ID=["E1", "E2", "E3"]))
    note.insert(0, "layer", fv.NOTIFICATION_LAYER)
    return pd.concat([t, note], ignore_index=True)


def _gem_offshore():
    return fs.standardize(pd.DataFrame({
        "Country/Area": "Sweden", "Project Name": ["Lake wind farm"], "Phase Name": "--", "Capacity (MW)": [3.0],
        "Status": "operating", "Start year": [2009.0], "Retired year": np.nan, "Latitude": [59.2575],
        "Longitude": [13.3482], "Installation Type": "Offshore hard mount", "GEM phase ID": ["G-LAKE"],
    }), fs.WIND, numeric=True)


def test_parse_coordinates_and_text():
    t = _turbines()
    a = t[(t["layer"] == fv.PERMIT_LAYER) & (t["turbine_id"] == "T1")].iloc[0]
    assert a["lat"] == pytest.approx(55.70, abs=1e-6) and a["lon"] == pytest.approx(13.20, abs=1e-6)
    assert a["built"] == pd.Timestamp("2010-05-01") and a["installed_mw"] == 2.0
    t5 = t[t["turbine_id"] == "T5"].iloc[0]
    assert t5["maker"] is None and t5["dismantled_date"] == pd.Timestamp("2015-01-01")
    t10 = t[t["turbine_id"] == "T10"].iloc[0]
    assert np.isnan(t10["e"]) and np.isnan(t10["lat"])                 # 0/0 = no coordinates
    assert set(t.loc[t["layer"] == fv.NOTIFICATION_LAYER, "turbine_id"]) == {"E1", "E2", "E3"}  # ETV_ID


def test_gpkg_point():
    wkb = struct.pack("<BIIBIdd", 1, 4, 1, 1, 1, 670702.0, 7123581.0)        # multipoint, one point
    blob = b"GP" + bytes([0, 0b011]) + struct.pack("<i", 3006) + struct.pack("<4d", 0, 1, 0, 1) + wkb
    assert fse.gpkg_point(blob) == (670702.0, 7123581.0)
    point = b"GP" + bytes([0, 0b001]) + struct.pack("<i", 3006) + struct.pack("<BIdd", 1, 1, 1.0, 2.0)
    assert fse.gpkg_point(point) == (1.0, 2.0)
    assert np.isnan(fse.gpkg_point(None)[0])


def test_wind_phases():
    phases, rep = fv.wind_phases(_turbines(), "Vindbrukskollen 2026-12-05", gem_off=_gem_offshore())
    by_first = phases.set_index("Source ID")
    # T1+T2 one phase (same site, year, model); T3 other model; T4 split off (15 km)
    assert by_first.loc["T1", "Number of turbines"] == 2 and by_first.loc["T1", "Capacity (MW)"] == 4.0
    assert by_first.loc["T1", "GEM phase ID"] == "VBK:T1" and by_first.loc["T1", "Start date"] == pd.Timestamp("2010-05-01")
    assert by_first.loc["T3", "Number of turbines"] == 1 and by_first.loc["T3", "Turbine model"] == "Nordex N117"
    assert by_first.loc["T4", "Number of turbines"] == 1
    assert by_first.loc["T1", "Installation Type"] == "Onshore" and by_first.loc["T1", "State/Province"] == "Skåne Län"
    # dismantled: retired with its date
    assert by_first.loc["T5", "Status"] == "retired" and by_first.loc["T5", "End date"] == pd.Timestamp("2015-01-01")
    assert pd.isna(by_first.loc["T5", "Turbine model"])
    # planned capacity used where the installed one is missing
    assert by_first.loc["T8", "Capacity (MW)"] == 4.2 and by_first.loc["T8", "Capacity from planned MW"] == 1
    # notification layer grouped by OMRID; the placeholder date left out
    assert by_first.loc["E1", "Number of turbines"] == 2 and by_first.loc["E1", "VBK layer"] == fv.NOTIFICATION_LAYER
    reasons = rep.set_index("id")["reason"]
    assert reasons["T6"] == reasons["T7"] == "status not built or dismantled"
    assert reasons["T10"] == "no coordinates" and reasons["E3"].startswith("date erected is the placeholder")
    assert reasons["T9"].startswith("GEM offshore farm: G-LAKE")
    assert set(phases["Source ID"]) == {"T1", "T3", "T4", "T5", "T8", "E1"}
    fs.check_unique_ids(phases)


def test_operating_periods():
    phases, _ = fv.wind_phases(_turbines(), "VBK")
    on = lambda day: set(phases.loc[wf.operating_on(phases, day), "Source ID"])  # noqa: E731
    assert on("2009-12-31") == {"T5", "E1", "T9"}
    assert on("2015-12-31") == {"T1", "T3", "T4", "E1", "T9"}          # T5 dismantled 2015-01-01


def test_supplement_presence_rule():
    gem = fs.standardize(pd.DataFrame({
        "Country/Area": "Sweden", "Project Name": ["Near old", "Far old", "New farm", "Undated"], "Phase Name": "--",
        "Capacity (MW)": [10.0, 11.0, 50.0, 20.0], "Status": ["operating", "retired", "operating", "operating"],
        "Start year": [1995.0, 2000.0, 2012.0, np.nan], "Retired year": [np.nan, 2014.0, np.nan, np.nan],
        "Latitude": [58.0, 60.0, 61.0, 62.0], "Longitude": [12.01, 15.0, 15.0, 15.0],
        "Installation Type": "Onshore", "GEM phase ID": ["G1", "G2", "G3", "G4"],
    }), fs.WIND, numeric=True)
    points = pd.DataFrame({"Latitude": [58.0, 60.05], "Longitude": [12.0, 15.0]})   # 0.6 km and 5.6 km away
    rule = fs.GemSupplement(before_year=2008, presence_km=2.0)
    kept, rep = fs.supplement_unmatched_gem(gem, gem.iloc[0:0], rule, "VBK", points)
    assert set(kept["GEM phase ID"]) == {"G2"}
    assert (kept["Source"].str.endswith("(not in VBK)")).all()
    assert set(rep["GEM phase ID"]) == {"G1", "G2"}                 # 2012 and undated are no candidates
    assert rep.set_index("GEM phase ID").loc["G1", "matched"] == "presence"
    assert rep.set_index("GEM phase ID").loc["G2", "nearest km"] == pytest.approx(5.56, abs=0.05)


def test_vbk_source_registered():
    src = fs.WIND_LOADERS["vbk"]
    assert src.covers == frozenset({fs.ONSHORE}) and src.id_prefix == "VBK:" and src.label == "Vindbrukskollen"
    assert src.supplement.before_year == 2008 and src.supplement.presence_km == 2.0
    assert src.supplement.points is fv.load_points and src.redistributable
    with pytest.raises(ValueError, match="Sweden only"):
        fv.load_wind("Norway")
