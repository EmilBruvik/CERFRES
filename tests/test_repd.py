"""United Kingdom: REPD conversion (scripts/fetch_uk_registers.py), wind phases and utility PV
(fleet_repd.py), the offshore supplement radius and the switch."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_uk_registers as fuk
import fleet_repd as fr
import fleet_sources as fs
import geodesy
import wind_fleet as wf

COLUMNS = ["Ref ID", "Site Name", "Technology Type", "Development Status (short)", "Development Status",
           "Installed Capacity (MWelec)", "Turbine Capacity (MW)", "No. of Turbines", "Height of Turbines (m)",
           "Mounting Type for Solar", "Operational", "Under Construction", "Record Last Updated (dd/mm/yyyy)",
           "X-coordinate", "Y-coordinate", "Country", "Region", "County"]


def _row(ref, site, tech, status, mw, lat, lon, op="", updated="01/01/2026", mounting="", turbines="", height="",
         country="Scotland"):
    if np.isfinite(lat):
        x, y = geodesy.wgs84_to_osgb(lat, lon)
        x, y = f"{float(x):.0f}", f"{float(y):.0f}"
    else:
        x = y = ""
    return [str(ref), site, tech, status, status, str(mw), "", str(turbines), str(height), mounting, op, "", updated,
            x, y, country, "", ""]


@pytest.fixture()
def repd():
    rows = [
        _row(1, "Alpha", "Wind Onshore", "Operational", "20", 55.0, -3.0, "01/06/2010", turbines=10, height=100),
        _row(2, "Old", "Wind Onshore", "Decommissioned", "5", 54.0, -2.5, "01/01/1995", "01/01/2015"),
        _row(3, "New", "Wind Onshore", "Operational", "9", 54.004, -2.5, "01/06/2012"),
        _row(4, "Gone", "Wind Onshore", "Decommissioned", "2", 53.0, -1.5, "24/07/2000", "04/06/2019"),
        _row(5, "Hywind Test", "Wind Offshore", "Operational", "30", 57.5, -1.4, "27/10/2017", height=176),
        _row(2541, "Dogger Bank A & B", "Wind Offshore", "Under Construction", "2400", 55.0, 1.9),
        _row(6, "Nodate", "Wind Onshore", "Operational", "23.5", 56.0, -4.0),
        _row(7, "Plan", "Wind Onshore", "Awaiting Construction", "10", 56.5, -4.0),
        _row(8, "Refused", "Wind Onshore", "Application Refused", "50", 56.6, -4.0),
        _row(9, "Belfast hill", "Wind Onshore", "Operational", "12", 54.6, -6.5, "01/01/2014", country="Northern Ireland"),
        _row(10, "Big solar", "Solar Photovoltaics", "Operational", "5", 51.5, -1.0, "01/07/2015", mounting="Ground"),
        _row(11, "Roof solar", "Solar Photovoltaics", "Operational", "2", 51.6, -1.0, "01/07/2015", mounting="Roof"),
        _row(12, "Tiny field", "Solar Photovoltaics", "Operational", "0.5", 51.7, -1.0, "01/07/2015", mounting="Ground"),
        _row(13, "Float", "Solar Photovoltaics", "Operational", "3", 51.8, -1.0, "01/07/2016", mounting="Floating"),
        _row(14, "Gone solar", "Solar Photovoltaics", "Decommissioned", "2", 51.9, -1.0, "01/07/2012", "01/03/2020",
             mounting="Ground"),
        _row(15, "Planned solar", "Solar Photovoltaics", "Awaiting Construction", "40", 52.0, -1.0, mounting="Ground"),
    ]
    raw = pd.DataFrame(rows, columns=COLUMNS)
    return fuk.parse(raw)


def _gem():
    df = pd.DataFrame({
        "Country/Area": "United Kingdom", "Project Name": ["Nodate wind farm"], "Phase Name": "--",
        "Capacity (MW)": [23.0], "Status": "operating", "Start year": [2022.0], "Retired year": np.nan,
        "Latitude": [56.003], "Longitude": [-4.0], "Installation Type": "Onshore", "GEM phase ID": ["G1"],
    })
    return fs.standardize(df, fs.WIND, numeric=True)


def test_parse_coordinates_and_dates(repd):
    a = repd.set_index("ref_id").loc["1"]
    assert a["lat"] == pytest.approx(55.0, abs=2e-5) and a["lon"] == pytest.approx(-3.0, abs=2e-5)
    assert a["operational"] == pd.Timestamp("2010-06-01") and a["mw"] == 20.0 and a["turbines"] == 10
    ni = repd.set_index("ref_id").loc["9"]
    assert ni["lat"] == pytest.approx(54.6, abs=2e-5) and ni["lon"] == pytest.approx(-6.5, abs=2e-5)


def test_parse_numbers_with_thousands_separator():
    raw = pd.DataFrame([_row(1, "x", "Solar Photovoltaics", "Operational", "1,250.25", 51.0, -1.0)], columns=COLUMNS)
    assert fuk.parse(raw)["mw"].iloc[0] == pytest.approx(1250.25)


def test_wind_phases(repd):
    phases, rep = fr.wind_phases(repd, "REPD 2026-12-05", gem=_gem())
    by = phases.set_index("Source ID")
    assert set(by.index) == {"1", "2", "3", "4", "5", "6", "7", "9"}
    assert by.loc["1", "GEM phase ID"] == "REPD:1" and by.loc["1", "Status"] == "operating"
    assert by.loc["1", "Start date"] == pd.Timestamp("2010-06-01") and by.loc["1", "Start year"] == 2010
    assert by.loc["1", "Number of turbines"] == 10 and by.loc["1", "Tip height (m)"] == 100
    assert by.loc["1", "Installation Type"] == "Onshore" and by.loc["1", "Source"] == "REPD 2026-12-05"
    # Decommissioned: the day before a later scheme within 2 km, else the record date.
    assert by.loc["2", "Status"] == "retired" and by.loc["2", "End date"] == pd.Timestamp("2012-05-31")
    assert by.loc["4", "End date"] == pd.Timestamp("2019-06-04")
    # Offshore: floating by name; the GEM-preferred row is left out.
    assert by.loc["5", "Installation Type"] == "Offshore floating"
    assert "2541" not in by.index
    assert rep.set_index("ref_id").loc["2541", "dropped"].startswith("GEM preferred")
    # Operational without a date: start year from the matching GEM row.
    assert by.loc["6", "Start year"] == 2022 and pd.isna(by.loc["6", "Start date"])
    assert rep.set_index("ref_id").loc["6", "start from GEM"] == "G1 (2022)"
    assert by.loc["7", "Status"] == "pre-construction" and pd.isna(by.loc["7", "Start date"])
    assert by.loc["9", "State/Province"] == "Northern Ireland"


def test_wind_phases_operating_periods(repd):
    phases, _ = fr.wind_phases(repd, "REPD", gem=None)
    by = phases.set_index("Source ID")
    on = lambda day: set(phases.loc[wf.operating_on(phases, day), "Source ID"])  # noqa: E731
    assert on("2011-12-31") == {"1", "2", "4"}
    assert on("2012-12-31") == {"1", "3", "4"}
    assert on("2019-12-31") == {"1", "3", "5", "9"}
    assert "6" not in on("2025-12-31") and pd.isna(by.loc["6", "Start year"])  # no GEM row: undated


def test_rotor_from_the_gem_path(repd):
    pytest.importorskip("turbine_models")
    phases, _ = fr.wind_phases(repd, "REPD", gem=None)
    by = phases.set_index("Source ID")
    # functions.map_turbine_model: onshore 2006-2010 -> DOE_GE_1.5MW_77; floating <= 2020 -> ..._175.
    assert by.loc["1", "Rotor diameter (m)"] == 77 and by.loc["1", "Hub height (m)"] == pytest.approx(100 - 38.5)
    assert by.loc["5", "Rotor diameter (m)"] == 175 and by.loc["5", "Hub height (m)"] == pytest.approx(176 - 87.5)
    assert by.loc["1", "Rotor source"].startswith("functions.map_turbine_model")
    assert fr.mapped_rotor(np.nan, "Onshore") != fr.mapped_rotor(np.nan, "Onshore")  # NaN


def test_pv_plants(repd):
    pv = fr.pv_plants(repd, "REPD 2026-12-05")
    by = pv.set_index("Source ID")
    assert set(by.index) == {"10", "13", "14"}           # roof, < 1 MW and planned left out
    assert (pv["Capacity Rating"] == "unknown").all() and by.loc["10", "GEM phase ID"] == "REPD:10"
    assert by.loc["14", "Status"] == "retired" and by.loc["14", "End date"] == pd.Timestamp("2020-03-01")
    std = fs.standardize(pv, fs.PV, numeric=True)
    assert std.loc[std["Source ID"] == "13", "Start year"].item() == 2016


def test_offshore_supplement_radius():
    gem = fs.standardize(pd.DataFrame({
        "Country/Area": "United Kingdom", "Project Name": ["Far point", "Onshore far"], "Phase Name": "--",
        "Capacity (MW)": [882.0, 10.0], "Status": "operating", "Start year": [2025.0, 2010.0], "Retired year": np.nan,
        "Latitude": [58.0, 55.1], "Longitude": [-3.0, -3.0], "Installation Type": ["Offshore hard mount", "Onshore"],
        "GEM phase ID": ["G1", "G2"],
    }), fs.WIND, numeric=True)
    reg = fs.standardize(pd.DataFrame({
        "Country/Area": "United Kingdom", "Project Name": ["Moray-like", "Onshore near"], "Capacity (MW)": [882.0, 10.0],
        "Status": "operating", "Start date": ["2025-04-01", "2010-01-01"], "Latitude": [58.14, 55.0],
        "Longitude": [-3.0, -3.0], "Installation Type": ["Offshore hard mount", "Onshore"],
        "GEM phase ID": ["REPD:1", "REPD:2"],
    }), fs.WIND, numeric=True)
    kept, _ = fs.supplement_unmatched_gem(gem, reg, fs.GemSupplement(), "REPD")
    assert set(kept["GEM phase ID"]) == {"G1", "G2"}            # 15.6 km and 11 km: both kept at 5 km
    kept, _ = fs.supplement_unmatched_gem(gem, reg, fs.GemSupplement(offshore_radius_km=25.0), "REPD")
    assert set(kept["GEM phase ID"]) == {"G2"}                  # the onshore radius stays 5 km


def test_repd_source_registered():
    src = fs.WIND_LOADERS["repd"]
    assert src.covers is None and src.id_prefix == "REPD:" and src.label == "REPD"
    assert src.supplement == fs.GemSupplement(offshore_radius_km=25.0)
    assert fs.PV_LOADERS["repd"].load_distributed is None      # GEM's distributed UK row stays
    with pytest.raises(ValueError, match="United Kingdom only"):
        fr.load_wind("Ireland")


def test_decommissioned_row_without_operational_date_takes_no_successor():
    """Step 8 (finding 12): the successor rule needs the row's own Operational date; without it any
    older neighbour would count and could end the row before its start."""
    t = pd.Timestamp
    wind = pd.DataFrame({
        "status": ["Decommissioned", "Decommissioned", "Operational", "Operational"],
        "operational": [pd.NaT, t("2000-05-01"), t("2005-03-01"), t("2012-06-01")],
        "technology": "Wind Onshore",
        "lat": [56.0, 56.0, 56.001, 56.002], "lon": [-4.0, -4.0, -4.001, -4.0],
        "record_updated": [t("2020-01-01"), t("2020-01-01"), pd.NaT, pd.NaT]})
    end = fr.decommissioning_ends(wind)
    assert end.iloc[0] == t("2020-01-01")                    # undated: Record Last Updated only
    assert end.iloc[1] == t("2005-02-28")                    # dated: the day before the first successor
    assert end.iloc[2:].isna().all()
