"""Germany from MaStR: XML conversion (scripts/fetch_mastr.py) and the loaders (fleet_mastr.py),
on a small synthetic export."""
from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import fleet_mastr as fm
import fleet_sources as fs
import wind_fleet as wf

pytest.importorskip("pyarrow")

# Katalogwerte used by the synthetic export (the real IDs).
CATALOGUE = {
    35: ("In Betrieb", 1), 31: ("In Planung", 1), 37: ("Vorübergehend stillgelegt", 1),
    38: ("Endgültig stillgelegt", 1), 888: ("Windenergie an Land", 2), 889: ("Windenergie auf See", 2),
    852: ("Freiflächensolaranlage", 3), 853: ("Gebäudesolaranlage", 3),
    1401: ("Niedersachsen", 4), 84: ("Deutschland", 5), 99: ("Enercon GmbH", 6), 98: ("Vestas Deutschland GmbH", 6),
}
CATEGORIES = {1: "Betriebsstatus", 2: "Lage Wind", 3: "Lage Solar", 4: "Bundesland", 5: "Land", 6: "Hersteller"}

LAT, LON = 53.0, 8.0
KM_LAT = 1 / 111.2  # degrees of latitude per km


def xml(root: str, record: str, rows: list[dict]) -> bytes:
    """A MaStR-style export file: UTF-16 with BOM, one element per field."""
    parts = ['<?xml version="1.0" encoding="utf-16"?>', f"<{root} xmlns:xsi=\"http://www.w3.org/2001/XMLSchema-instance\">"]
    for r in rows:
        parts.append(f"<{record}>" + "".join(f"<{k}>{v}</{k}>" for k, v in r.items() if v is not None) + f"</{record}>")
    parts.append(f"</{root}>")
    return "\r\n".join(parts).encode("utf-16")


def wind(uid, *, lok="SEL1", park="Park A", status=35, start="2010-05-01", end=None, tmp=None, resume=None,
         kw=2000, lat=LAT, lon=LON, maker=99, typ="E-82", hub=100, rotor=82, lage=888):
    return {"EinheitMastrNummer": uid, "NameStromerzeugungseinheit": f"WEA {uid}", "NameWindpark": park,
            "LokationMaStRNummer": lok, "EinheitBetriebsstatus": status, "Inbetriebnahmedatum": start,
            "DatumEndgueltigeStilllegung": end, "DatumBeginnVoruebergehendeStilllegung": tmp,
            "DatumWiederaufnahmeBetrieb": resume, "Bruttoleistung": kw, "Nettonennleistung": kw,
            "Laengengrad": lon, "Breitengrad": lat, "Hersteller": maker, "Typenbezeichnung": typ,
            "Nabenhoehe": hub, "Rotordurchmesser": rotor, "WindAnLandOderAufSee": lage, "Bundesland": 1401,
            "Land": 84}


def solar(uid, *, lok="SEL9", status=35, start="2015-03-01", end=None, kwp=500, kwac=400, lage=852,
          lat=LAT, lon=LON, park=None):
    return {"EinheitMastrNummer": uid, "NameStromerzeugungseinheit": f"PV {uid}", "LokationMaStRNummer": lok,
            "NameDesSolarparks": park,
            "EinheitBetriebsstatus": status, "Inbetriebnahmedatum": start, "DatumEndgueltigeStilllegung": end,
            "Bruttoleistung": kwp, "Nettonennleistung": kwac, "ZugeordneteWirkleistungWechselrichter": kwac,
            "Laengengrad": lon, "Breitengrad": lat, "ArtDerSolaranlage": lage, "Bundesland": 1401, "Land": 84}


WIND_UNITS = [
    # One phase: same Lokation, year, maker, type, no end. Two turbines.
    wind("SEE1", start="2010-05-01"), wind("SEE2", start="2010-09-01", kw=3000, hub=120, lat=LAT + 0.01),
    # Same Lokation, other year -> own phase.
    wind("SEE3", start="2011-01-15"),
    # Same Lokation and year, other type -> own phase.
    wind("SEE4", start="2010-06-01", typ="E-70"),
    # Same Lokation, year, type, but finally shut down with a date -> own phase, retired.
    wind("SEE5", start="2010-07-01", status=38, end="2020-03-31"),
    # Lokation missing: grouped by park name ("Park B"), case-insensitive.
    wind("SEE6", lok=None, park="Park B", start="2005-01-01", maker=98, typ="V90"),
    wind("SEE7", lok=None, park="park b", start="2005-02-01", maker=98, typ="V90"),
    # Same key but 30 km apart -> split by distance.
    wind("SEE8", lok="SEL2", park="Far", start="2012-01-01", lat=LAT + 0.5),
    wind("SEE9", lok="SEL2", park="Far", start="2012-01-01", lat=LAT + 0.5 + 30 * KM_LAT),
    # Temporarily shut down since 2023-04-01, no resumption -> ends 2023-03-31, mothballed.
    wind("SEE10", lok="SEL3", park="Temp", start="2001-01-01", status=37, tmp="2023-04-01"),
    # Planned -> left out; no coordinates -> left out; no capacity -> left out.
    wind("SEE11", lok="SEL4", status=31, start=None),
    wind("SEE12", lok="SEL5", lat=None, lon=None),
    wind("SEE13", lok="SEL6", kw=None),
    # Offshore.
    wind("SEE14", lok="SEL7", park="Nordsee", start="2015-06-01", lage=889, kw=6000, lat=54.5, lon=6.5),
]

SOLAR_UNITS = [
    # Two ground-mounted units of 600 kWp at one Lokation and year: a 1.2 MWp plant -> utility.
    solar("SEE101", lok="SEL20", kwp=600, kwac=500), solar("SEE102", lok="SEL20", kwp=600, kwac=500),
    # A ground-mounted 800 kWp plant alone -> below 1 MWp -> distributed.
    solar("SEE103", lok="SEL21", kwp=800, kwac=700),
    # Rooftop 1.5 MWp -> distributed although large.
    solar("SEE104", lok="SEL22", kwp=1500, kwac=1200, lage=853),
    # Small rooftop without coordinates -> distributed.
    solar("SEE105", lok=None, kwp=10, kwac=8, lage=853, lat=None, lon=None, start="2026-02-01"),
    # Ground-mounted 5 MWp, shut down in 2024 -> utility plant, retired.
    solar("SEE106", lok="SEL23", kwp=5000, kwac=4000, status=38, start="2012-01-01", end="2024-06-30"),
    # No Lokation: grouped by the solar park name -> 2 x 0.7 MWp = 1.4 MWp plant, utility.
    solar("SEE107", lok=None, park="Solarpark X", kwp=700, kwac=600, start="2018-05-01"),
    solar("SEE108", lok=None, park="Solarpark X", kwp=700, kwac=600, start="2018-07-01"),
]


def make_export(path: Path) -> Path:
    kat = [{"Id": k, "Wert": v, "KatalogKategorieId": c} for k, (v, c) in CATALOGUE.items()]
    cats = [{"Id": k, "Name": v} for k, v in CATEGORIES.items()]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("EinheitenWind.xml", xml("EinheitenWind", "EinheitWind", WIND_UNITS))
        z.writestr("EinheitenSolar_1.xml", xml("EinheitenSolar", "EinheitSolar", SOLAR_UNITS[:3]))
        z.writestr("EinheitenSolar_2.xml", xml("EinheitenSolar", "EinheitSolar", SOLAR_UNITS[3:]))
        z.writestr("Katalogwerte.xml", xml("Katalogwerte", "Katalogwert", kat))
        z.writestr("Katalogkategorien.xml", xml("Katalogkategorien", "Katalogkategorie", cats))
        z.writestr("EinheitenBiomasse.xml", xml("EinheitenBiomasse", "EinheitBiomasse", []))
    return path


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory):
    """<root>/2026-12-05/derived/ converted from the synthetic export, with a DERIVED.json."""
    import fetch_mastr

    root = tmp_path_factory.mktemp("mastr")
    snap = root / "2026-12-05"
    snap.mkdir()
    zip_path = make_export(snap / "Gesamtdatenexport_20261205_26.2.zip")
    fetch_mastr.convert(zip_path, snap / fm.DERIVED, workers=1)
    (snap / fm.DERIVED / fm.MARKER).write_text(json.dumps({"snapshot": "2026-12-05"}), encoding="utf-8")
    (root / "2026-11-01").mkdir()  # an older, unconverted snapshot is ignored
    return root, snap


# ------------------------------------------------------------------------------------ conversion

def test_convert_decodes_and_types(snapshot):
    _, snap = snapshot
    w = fm.read_wind_units(snap)
    assert len(w) == len(WIND_UNITS)
    w = w.set_index("EinheitMastrNummer")
    assert w.loc["SEE1", "EinheitBetriebsstatus"] == "In Betrieb" and w.loc["SEE1", "EinheitBetriebsstatus_Id"] == "35"
    assert w.loc["SEE14", "WindAnLandOderAufSee"] == "Windenergie auf See" and w.loc["SEE6", "Hersteller"] == "Vestas Deutschland GmbH"
    assert w.loc["SEE1", "Bruttoleistung"] == 2000.0 and pd.isna(w.loc["SEE13", "Bruttoleistung"])
    assert w.loc["SEE5", "DatumEndgueltigeStilllegung"] == pd.Timestamp("2020-03-31")
    s = fm.read_solar_units(snap)
    assert len(s) == len(SOLAR_UNITS) and set(s["ArtDerSolaranlage"]) == {"Freiflächensolaranlage", "Gebäudesolaranlage"}
    fields = json.loads((snap / fm.DERIVED / "fields.json").read_text(encoding="utf-8"))
    assert fields["solar"]["rows"] == len(SOLAR_UNITS) and "NameWindpark" in fields["wind"]["kept"]


def test_snapshot_dir_takes_latest_converted(snapshot):
    root, snap = snapshot
    assert fm.snapshot_dir(root) == snap
    assert fm.snapshot_dir(root, "2026-12-05") == snap
    with pytest.raises(FileNotFoundError):
        fm.snapshot_dir(root, "2026-11-01")


# ------------------------------------------------------------------------------------ wind

@pytest.fixture(scope="module")
def phases(snapshot):
    _, snap = snapshot
    table, report = fm.wind_phases(fm.read_wind_units(snap), "MaStR 2026-12-05")
    return table.set_index("GEM phase ID"), report.set_index("id")


def test_grouping_rules_by_year(snapshot):
    """The rule of v1.3.0 (WIND_PHASE_PERIOD "year"): one phase per commissioning year."""
    _, snap = snapshot
    table, report = fm.wind_phases(fm.read_wind_units(snap), "MaStR 2026-12-05", period="year")
    table, ph = table.set_index("GEM phase ID"), report.set_index("id")["phase_id"]
    assert ph["SEE1"] == ph["SEE2"] == "MASTR:SEE1"
    assert len({ph["SEE1"], ph["SEE3"], ph["SEE4"], ph["SEE5"]}) == 4  # year, type, decommissioning date
    assert ph["SEE6"] == ph["SEE7"] == "MASTR:SEE6"                     # Lokation fallback: park name
    assert ph["SEE8"] != ph["SEE9"]                                     # 30 km apart
    p = table.loc["MASTR:SEE1"]
    assert p["Capacity (MW)"] == 5.0 and p["Number of turbines"] == 2
    assert p["Start date"] == pd.Timestamp("2010-05-01") and pd.isna(p["End date"])
    assert p["Latitude"] == pytest.approx(LAT + 0.01 * 3 / 5) and p["Hub height (m)"] == pytest.approx(112.0)
    assert p["Turbine model"] == "Enercon GmbH E-82" and p["Installation Type"] == "Onshore"
    assert p["Status"] == "operating" and p["Source"] == "MaStR 2026-12-05" and p["Source ID"] == "SEE1"
    assert table.loc["MASTR:SEE14", "Installation Type"] == "Offshore hard mount"
    assert table.index.str.startswith("MASTR:").all() and table.index.is_unique


def test_grouping_rules(phases, snapshot):
    """Step 12 (WIND_PHASE_PERIOD "month", the default): turbines of one farm commissioned in
    different months are different phases, each counting from its own date."""
    assert fm.wind_phase_period() == "month"
    table, report = phases
    _, snap = snapshot
    ph = report["phase_id"]
    assert ph["SEE1"] == "MASTR:SEE1" and ph["SEE2"] == "MASTR:SEE2"   # May and September 2010
    assert ph["SEE6"] == "MASTR:SEE6" and ph["SEE7"] == "MASTR:SEE7"   # January and February 2005
    assert len({ph["SEE1"], ph["SEE3"], ph["SEE4"], ph["SEE5"]}) == 4
    assert ph["SEE8"] != ph["SEE9"]                                     # same month, 30 km apart
    p = table.loc["MASTR:SEE1"]
    assert p["Capacity (MW)"] == 2.0 and p["Number of turbines"] == 1 and p["Start date"] == pd.Timestamp("2010-05-01")
    q = table.loc["MASTR:SEE2"]
    assert q["Capacity (MW)"] == 3.0 and q["Start date"] == pd.Timestamp("2010-09-01") and q["Hub height (m)"] == 120.0
    std = fs.standardize(table.reset_index(), fs.WIND, numeric=True)
    for month, mw in ((5, 2.0), (8, 2.0), (9, 5.0)):                   # Park A's E-82s in 2010
        on = wf.in_operation(std, 2010, month) & std["GEM phase ID"].isin(["MASTR:SEE1", "MASTR:SEE2"]).to_numpy()
        assert std.loc[on, "Capacity (MW)"].sum() == mw
    # the same year-end capacity as with yearly phases
    by_year = fs.standardize(fm.wind_phases(fm.read_wind_units(snap), "x", period="year")[0], fs.WIND, numeric=True)
    for year in (2005, 2010, 2011, 2012, 2015):
        assert (std.loc[wf.operating_on(std, f"{year}-12-31"), "Capacity (MW)"].sum()
                == pytest.approx(by_year.loc[wf.operating_on(by_year, f"{year}-12-31"), "Capacity (MW)"].sum()))
    assert table.index.str.startswith("MASTR:").all() and table.index.is_unique


def test_date_handling(phases):
    table, report = phases
    retired = table.loc["MASTR:SEE5"]
    assert retired["Status"] == "retired" and retired["End date"] == pd.Timestamp("2020-03-31")
    temp = table.loc["MASTR:SEE10"]
    assert temp["Status"] == "mothballed" and temp["End date"] == pd.Timestamp("2023-03-31")
    std = fs.standardize(table.reset_index(), fs.WIND, numeric=True).set_index("GEM phase ID")
    on = lambda day: set(std.index[wf.operating_on(std, day)])  # noqa: E731
    assert "MASTR:SEE5" in on("2020-03-31") and "MASTR:SEE5" not in on("2020-04-01")
    assert "MASTR:SEE10" in on("2023-03-31") and "MASTR:SEE10" not in on("2023-04-01")
    assert "MASTR:SEE1" not in on("2010-04-30") and "MASTR:SEE1" in on("2010-05-01")
    assert std.loc["MASTR:SEE5", "Retired year"] == 2020 and std.loc["MASTR:SEE1", "Start year"] == 2010
    assert report.loc["SEE11", "reason"] == "planned"
    assert report.loc["SEE12", "reason"] == "no coordinates" and report.loc["SEE13", "reason"] == "no capacity"
    assert report["reason"].isna().sum() == len(WIND_UNITS) - 3


def test_temporary_shutdown_as_operating(snapshot):
    _, snap = snapshot
    table, _ = fm.wind_phases(fm.read_wind_units(snap), "x", temporary="operating")
    row = table.set_index("GEM phase ID").loc["MASTR:SEE10"]
    assert row["Status"] == "operating" and pd.isna(row["End date"])


def test_split_by_distance():
    lat = np.array([LAT, LAT + 1 * KM_LAT, LAT + 25 * KM_LAT, LAT + 26 * KM_LAT, LAT + 50 * KM_LAT])
    labels = fm.split_by_distance(lat, np.full(5, LON))
    assert len(set(labels)) == 3 and labels[0] == labels[1] and labels[2] == labels[3]
    assert (fm.split_by_distance(lat[:2], np.full(2, LON)) == 0).all()


def test_coordinates_swapped_and_outside(snapshot):
    raw = pd.DataFrame([wind("A", lat=8.0, lon=53.0), wind("B", lat=40.0, lon=2.0)])
    raw = raw.assign(EinheitBetriebsstatus="In Betrieb", WindAnLandOderAufSee="Windenergie an Land", Land="Deutschland")
    units, report = fm.prepare_units(raw)
    assert units["lat"].tolist() == [53.0] and bool(units["swapped"].iloc[0])
    assert report.set_index("id").loc["B", "reason"] == "coordinates outside Germany"


# ------------------------------------------------------------------------------------ PV

@pytest.fixture(scope="module")
def pv(snapshot):
    _, snap = snapshot
    units, report = fm.solar_units(fm.read_solar_units(snap))
    plant = fm.split_pv(units)
    return units.assign(plant=plant), plant


def test_pv_threshold_split(pv):
    units, plant = pv
    by_id = units.set_index("id")["plant"]
    assert by_id["SEE101"] == by_id["SEE102"] == "MASTR:SEE101"   # 2 x 0.6 MWp = 1.2 MWp plant
    assert by_id[["SEE103", "SEE104", "SEE105"]].isna().all()      # small ground, rooftop, no coordinates
    assert by_id["SEE106"] == "MASTR:SEE106"
    assert by_id["SEE107"] == by_id["SEE108"] == "MASTR:SEE107"   # Lokation fallback: park name
    plants = fm.pv_plants(units, plant, "MaStR x").set_index("GEM phase ID")
    p = plants.loc["MASTR:SEE101"]
    assert p["Capacity (MW)"] == pytest.approx(1.2) and p["Capacity Rating"] == "MWp/dc"
    assert p["Capacity (MWp)"] == pytest.approx(1.2) and p["Capacity (MWac)"] == pytest.approx(1.0)
    assert plants.loc["MASTR:SEE106", "Status"] == "retired"
    assert plants.loc["MASTR:SEE106", "End date"] == pd.Timestamp("2024-06-30")


def test_pv_distributed_rows_and_scale(pv):
    units, plant = pv
    dist = fm.pv_distributed_rows(units, plant, "MaStR x")
    assert dist["Capacity (MW)"].sum() == pytest.approx(0.8 + 1.5 + 0.01)
    assert (dist["Country/Area"] == "Germany").all()
    # The 2025 fleet's part: SEE105 starts in 2026 and is left out.
    in25 = wf.in_pv_fleet_2025(dist, ("operating",))
    assert dist.loc[in25, "Capacity (MW)"].sum() == pytest.approx(2.3)
    pytest.importorskip("pvlib")
    import weather_energy_monthly as wem
    plants = fs.standardize(fm.pv_plants(units, plant, "MaStR x"), fs.PV, numeric=True)
    gem_dist = pd.DataFrame({"Country/Area": ["Germany", "Austria"], "Status": ["operating"] * 2,
                             "Capacity (MW)": [999.0, 50.0]})
    reg = {"mastr": fs.FleetSource("mastr", fs.PV, lambda c: plants, "MASTR:", "MaStR", None,
                                   load_distributed=lambda c: dist)}
    table = fs.apply_distributed_sources(gem_dist, {"Germany": "mastr"}, reg, verbose=False)
    assert table.loc[table["Country/Area"] == "Austria", "Capacity (MW)"].tolist() == [50.0]
    assert 999.0 not in table["Capacity (MW)"].tolist()
    _, scale = wem.select_pv_fleet(plants, table, "Germany", "Germany (DE)")
    # Utility in the 2025 fleet: the 1.2 and 1.4 MWp plants (SEE106 retired in 2024).
    assert scale == pytest.approx((2.6 + 2.3) / 2.6)
    assert fs.apply_distributed_sources(gem_dist, {}, reg) is gem_dist


# ------------------------------------------------------------------------------------ switch

def test_switch_replaces_germany_only(phases):
    table, _ = phases
    gem = pd.DataFrame({
        "Country/Area": ["Germany", "Germany", "Luxembourg", "Austria"],
        "Project Name": ["g1", "g2 off", "lu", "at"], "Phase Name": "--", "Capacity (MW)": [10.0, 300.0, 5.0, 7.0],
        "Status": "operating", "Start year": 2010.0, "Retired year": np.nan, "Latitude": 50.0, "Longitude": 8.0,
        "Installation Type": ["Onshore", "Offshore hard mount", "Onshore", "Onshore"],
        "GEM phase ID": ["G1", "G2", "G3", "G4"],
    })
    reg = {"mastr": fs.FleetSource("mastr", fs.WIND, lambda c: table.reset_index(), "MASTR:", "MaStR")}
    out = fs.apply_fleet_sources(fs.standardize(gem, fs.WIND), {"Germany": "mastr"}, fs.WIND, reg, verbose=False)
    de = out[out["Country/Area"] == "Germany"]
    assert de["GEM phase ID"].str.startswith("MASTR:").all()          # onshore and offshore replaced
    assert set(out.loc[out["Country/Area"] != "Germany", "GEM phase ID"]) == {"G3", "G4"}
    assert len(de) == len(table)
    with pytest.raises(ValueError, match="Germany only"):
        fm.load_wind("Luxembourg")
