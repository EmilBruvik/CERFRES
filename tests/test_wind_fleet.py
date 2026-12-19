"""The fixed 2025 wind fleet: status and start-year rule, exclusion list, and Norway against NVE."""
from __future__ import annotations

import re
import sys
import unicodedata
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import config
import wind_fleet as wf


def _table(rows):
    cols = ["Country/Area", "Project Name", "Phase Name", "Capacity (MW)", "Status", "Start year",
            "Retired year", "GEM phase ID"]
    return pd.DataFrame(rows, columns=cols)


SYNTHETIC = _table([
    # country, project, phase, MW, status, start, retired, id
    ("Norway", "dated", "--", 10.0, "operating", 2020, np.nan, "G1"),
    ("Norway", "built in 2025", "--", 11.0, "operating", 2025, np.nan, "G2"),
    ("Norway", "undated", "--", 12.0, "operating", np.nan, np.nan, "G3"),
    ("Norway", "start 2026", "--", 13.0, "operating", 2026, np.nan, "G4"),
    ("Norway", "start year typo", "--", 14.0, "operating", 2925, np.nan, "G5"),
    ("Sweden", "construction", "--", 15.0, "construction", 2024, np.nan, "G6"),
    ("Germany", "shelved", "--", 16.0, "shelved", 2010, np.nan, "G7"),
    ("Germany", "retired 2025", "--", 17.0, "operating", 2004, 2025, "G8"),
    ("Germany", "retires 2028", "--", 18.0, "operating", 2008, 2028, "G9"),
    ("Austria", "announced", "--", 19.0, "announced", np.nan, np.nan, "G10"),
    ("Norway", "start year 0", "--", 20.0, "operating", 0, np.nan, "G11"),
    ("Norway", "undated and retired", "--", 21.0, "operating", np.nan, 2020, "G12"),
])


def test_fleet_2025_rule():
    reason = wf.fleet_2025_reason(SYNTHETIC).set_axis(SYNTHETIC["GEM phase ID"]).to_dict()
    assert reason == {
        "G1": None,
        "G2": None,
        "G3": wf.REASON_NO_START_YEAR,
        "G4": wf.REASON_START_AFTER,
        "G5": wf.REASON_START_AFTER,
        "G6": wf.REASON_STATUS,
        "G7": wf.REASON_STATUS,
        "G8": None,  # retired year 2025: operates through December 2025
        "G9": None,
        "G10": wf.REASON_STATUS,
        "G11": wf.REASON_NO_START_YEAR,
        "G12": wf.REASON_NO_START_YEAR,  # the first reason that applies
    }
    assert SYNTHETIC["GEM phase ID"][wf.in_fleet_2025(SYNTHETIC)].tolist() == ["G1", "G2", "G8", "G9"]


def test_status_is_exactly_operating():
    df = _table([
        ("Norway", "a", "--", 1.0, s, 2020, np.nan, f"S{k}")
        for k, s in enumerate(["operating", " operating ", "Operating", "construction", "mothballed", np.nan])
    ])
    # Exactly, as functions.estimate_wind_power compares it.
    assert wf.in_fleet_2025(df).tolist() == [True, False, False, False, False, False]


def test_operating_farms_wind_is_operating_only():
    pytest.importorskip("turbine_models")
    import functions

    for country in functions.WIND_COUNTRIES:
        assert functions.operating_farms(country, "wind") == ["operating"], country
    assert functions.operating_farms("Georgia", "wind") == []
    # PV is unchanged.
    assert functions.operating_farms("Sweden", "solar") == ["operating"]


def test_qa_table_reasons_and_scope():
    excl = pd.DataFrame(
        [["G1", "dated", "Norway", 10.0, "duplicate of G2", "test"]], columns=wf.EXCLUSION_COLUMNS
    )
    kept, excluded = wf.apply_exclusions(SYNTHETIC, excl)
    qa = wf.qa_table(kept, excluded)
    got = dict(zip(qa["GEM phase ID"], qa["Reason"]))
    assert got == {
        "G1": wf.REASON_EXCLUDED,
        "G3": wf.REASON_NO_START_YEAR,
        "G4": wf.REASON_START_AFTER,
        "G5": wf.REASON_START_AFTER,
        "G6": wf.REASON_STATUS,  # Sweden counted construction in v1.2.0
        "G7": wf.REASON_STATUS,  # Germany counted shelved in v1.2.0
        "G11": wf.REASON_NO_START_YEAR,
        "G12": wf.REASON_NO_START_YEAR,
    }  # G10 (announced) was never counted, so it is not listed.
    assert qa.loc[qa["GEM phase ID"] == "G1", "Note"].item() == "duplicate of G2"
    summary = wf.summary_by_country(qa)
    assert summary.loc["Norway", wf.REASON_NO_START_YEAR] == pytest.approx(12.0 + 20.0 + 21.0)
    assert "Wind 2025 fleet, Germany: dropped 16.0 MW status" in wf.summary_lines(qa)


def test_exclusions_are_applied(tmp_path):
    path = tmp_path / "excl.csv"
    pd.DataFrame(
        [
            ["G2", "built in 2025", "Norway", 11.0, "duplicate of G1", "test"],
            ["G99", "not in tracker", "Norway", 5.0, "test", "test"],
        ],
        columns=wf.EXCLUSION_COLUMNS,
    ).to_csv(path, index=False)
    with pytest.warns(UserWarning, match="G99"):
        kept, excluded = wf.apply_exclusions(SYNTHETIC, wf.read_exclusions(path))
    assert "G2" not in kept["GEM phase ID"].tolist()
    assert excluded["GEM phase ID"].tolist() == ["G2"]
    assert excluded["Exclusion reason"].tolist() == ["duplicate of G1"]
    assert len(kept) + len(excluded) == len(SYNTHETIC)


def test_exclusion_capacity_mismatch_warns():
    excl = pd.DataFrame([["G2", "x", "Norway", 99.0, "r", "s"]], columns=wf.EXCLUSION_COLUMNS)
    with pytest.warns(UserWarning, match="tracker says Norway 11.0 MW"):
        wf.apply_exclusions(SYNTHETIC, excl)


def _corrections(rows):
    return pd.DataFrame(
        [[gid, "p", country, field, value, "test", ""] for gid, country, field, value in rows],
        columns=wf.CORRECTION_COLUMNS,
    )


def test_corrections_fill_missing_start_year_and_fix_status(capsys):
    corr = _corrections([
        ("G3", "Norway", "Start year", "2021"),    # undated -> filled
        ("G11", "Norway", "Start year", "2019"),   # start year 0 is not valid -> filled
        ("G10", "Austria", "Status", "operating"),
        ("G10", "Austria", "Start year", "2023"),
    ])
    out, log = wf.apply_corrections(SYNTHETIC, corr)
    by_id = out.set_index("GEM phase ID")
    assert by_id.loc["G3", "Start year"] == 2021
    assert by_id.loc["G11", "Start year"] == 2019
    assert by_id.loc["G10", "Status"] == "operating" and by_id.loc["G10", "Start year"] == 2023
    assert log["Action"].tolist() == ["applied"] * 4
    # The input is not modified, and the corrected rows now pass the 2025-fleet rule.
    assert np.isnan(SYNTHETIC.set_index("GEM phase ID").loc["G3", "Start year"])
    assert set(out["GEM phase ID"][wf.in_fleet_2025(out)]) == {"G1", "G2", "G3", "G8", "G9", "G10", "G11"}
    assert capsys.readouterr().out.count("Wind tracker correction") == 4


def test_existing_start_year_is_never_overwritten():
    corr = _corrections([
        ("G1", "Norway", "Start year", "2015"),  # tracker has 2020
        ("G2", "Norway", "Start year", "2025"),  # tracker has 2025 already
        ("G4", "Norway", "Start year", "2020"),  # tracker has 2026: not missing either
    ])
    with pytest.warns(UserWarning) as record:
        out, log = wf.apply_corrections(SYNTHETIC, corr)
    pd.testing.assert_frame_equal(out, SYNTHETIC)
    assert log["Action"].tolist() == [
        "skipped: tracker has a different start year",
        "skipped: tracker already has this start year",
        "skipped: tracker has a different start year",
    ]
    assert len(record) == 3


def test_corrections_with_unknown_id_or_wrong_country_are_skipped():
    corr = _corrections([("G99", "Norway", "Start year", "2020"), ("G3", "Sweden", "Start year", "2020")])
    with pytest.warns(UserWarning):
        out, log = wf.apply_corrections(SYNTHETIC, corr)
    pd.testing.assert_frame_equal(out, SYNTHETIC)
    assert log["Action"].tolist() == ["skipped: not in tracker", "skipped: country differs"]


def test_correction_file_is_validated(tmp_path):
    path = tmp_path / "c.csv"
    _corrections([("G3", "Norway", "Hub height (m)", "5")]).to_csv(path, index=False)
    with pytest.raises(ValueError, match="Field must be one of"):
        wf.read_corrections(path)
    _corrections([("G3", "Norway", "Start year", "about 2020")]).to_csv(path, index=False)
    with pytest.raises(ValueError, match="must be years"):
        wf.read_corrections(path)
    _corrections([("G3", "Norway", "Start year", "2020"), ("G3", "Norway", "Start year", "2021")]).to_csv(path, index=False)
    with pytest.raises(ValueError, match="more than one correction"):
        wf.read_corrections(path)


# Expected corrections in data/wind_fleet_corrections.csv: GEM phase ID -> (start year, status).
NORWAY_CORRECTIONS = {
    "G100000913072": (2021, None),         # Gismarvik
    "G100000917027": (2021, None),         # Haram
    "G100000917445": (2021, None),         # Havøygavlen RP1 (repowering; see the note)
    "G100000918701": (2021, None),         # Lutelandet
    "G100000919287": (2021, None),         # Stokkfjellet
    "G100000915816": (2018, None),         # Svåheia
    "G100000918129": (2021, None),         # Tysvær
    "G100000919573": (2021, "operating"),  # Sørmarkfjellet, 'mothballed' in GEM
    "G100000912635": (2022, "operating"),  # Dønnesfjord, 'cancelled - inferred 4 y' in GEM
}
HORDAVIND = "G100000920161"


def test_repository_correction_list():
    corr = wf.read_corrections(config.WIND_FLEET_CORRECTIONS_CSV)
    nve = corr[corr["Source"].str.startswith("NVE ")]
    got = {}
    for gid, g in nve.groupby("GEM phase ID"):
        fields = dict(zip(g["Field"], g["Value"]))
        got[gid] = (int(fields["Start year"]), fields.get("Status"))
    assert got == NORWAY_CORRECTIONS
    assert HORDAVIND not in got  # not built: stays undated
    assert (nve["Country"] == "Norway").all()
    # Spain: start years (and ends) from MITECO Electra (scripts/es_registers_qa.py --write-corrections).
    es = corr[corr["Country"] == "Spain"]
    electra = es[es["Source"].str.startswith("MITECO Electra ")]
    assert len(electra) > 100 and set(electra["Field"]) <= {"Start year", "End date"}
    assert electra["Note"].str.contains("Electra").all() and (electra[wf.REPLACES_COL] == "").all()
    # Step 7b: Navarra (IDENA) and Castilla y León (open data), CC BY 4.0, with the attribution in
    # every note (scripts/es_regional_registers_qa.py --write); never a second correction of a field.
    reg = es[~es.index.isin(electra.index)]
    assert reg["Source"].str.startswith(("Gobierno de Navarra, IDENA", "Junta de Castilla y León, datos abiertos")).all()
    assert reg["Source"].str.contains("CC BY 4.0").all()
    nav = reg["Source"].str.startswith("Gobierno de Navarra")
    assert reg.loc[nav, "Note"].str.contains("Fuente de los datos: Gobierno de Navarra").all()
    assert reg.loc[~nav, "Note"].str.contains("Junta de Castilla y León").all()
    assert set(reg["Field"]) <= {"Start year", "Status", "Capacity (MW)", "Latitude", "Longitude"}
    assert not set(zip(reg["GEM phase ID"], reg["Field"])) & set(zip(electra["GEM phase ID"], electra["Field"]))
    # Romania (ro_review): start years from OpenStreetMap (step 4) and from ANRE's list of
    # 28.08.2013 (step 5c), most replacing GEM's year; one capacity from ANRE's 2022 list.
    ro = corr[corr["Country"] == "Romania"]
    years = ro[ro["Field"] == "Start year"]
    assert dict(zip(years["GEM phase ID"], zip(years["Value"], years[wf.REPLACES_COL]))) == ROMANIA_CORRECTIONS
    osm = years["GEM phase ID"].isin(ROMANIA_OSM)
    assert years.loc[osm, "Source"].str.contains("OpenStreetMap").all()
    assert years.loc[~osm, "Source"].str.startswith("ANRE, ").all()
    assert years.loc[~osm, "Source"].str.contains("28.08.2013").all()
    cap = ro[ro["Field"] == "Capacity (MW)"]
    assert dict(zip(cap["GEM phase ID"], zip(cap["Value"], cap[wf.REPLACES_COL]))) == ROMANIA_CAPACITY
    assert cap["Source"].str.startswith("ANRE, ").all()
    # step 14 (A7): plus coordinates of rows on GEM's placeholder point (tests/test_ro_review.py)
    assert set(ro["Field"]) == {"Start year", "Capacity (MW)", "Latitude", "Longitude"}
    # Netherlands (step 7): the IJsselmeer and Noordoostpolder farms GEM marks offshore are onshore for
    # CBS (inland waters), three of them placed in the North Sea; Borssele III & IV placed off IJmuiden;
    # Dronten (= Irene Vorrink) dismantled in 2022
    nl = corr[corr["Country"] == "Netherlands"]
    types = nl[nl["Field"] == "Installation Type"]
    assert set(types["GEM phase ID"]) == {"G100000925165", "G100000919604", "G100000925222", "G100000919945",
                                          "G100000925261"}
    assert (types["Value"] == "Onshore").all() and (types[wf.REPLACES_COL] == "Offshore hard mount").all()
    coords = nl[nl["Field"].isin(wf.COORDINATE_FIELDS)]
    # 6 farms x (lat, lon); step 14 (A7): Westermeerwind phase 2 (285 MW) had phase 1's North Sea point
    assert len(coords) == 12 and (coords[wf.REPLACES_COL] != "").all()
    assert set(coords.loc[coords["Note"].str.startswith("Step 14"), "GEM phase ID"]) == {"G100001001438"}
    assert dict(zip(nl.loc[nl["Field"] == "Retired year", "GEM phase ID"],
                    nl.loc[nl["Field"] == "Retired year", "Value"])) == {"G100000925165": "2022"}
    # step 14 (A7): Italy, rows on placeholder points moved to their region's farms (coordinates only)
    it = corr[corr["Country"] == "Italy"]
    assert set(it["Field"]) == set(wf.COORDINATE_FIELDS) and len(it) == 30 and (it[wf.REPLACES_COL] != "").all()
    assert set(corr["Country"]) == {"Norway", "Spain", "Romania", "Netherlands", "Italy"}
    assert (corr.loc[~corr["Country"].isin(["Romania", "Netherlands", "Spain", "Italy"]), wf.REPLACES_COL] == "").all()
    assert (corr["Note"].str.len() > 0).all()
    excl = wf.read_exclusions(config.WIND_FLEET_EXCLUSIONS_CSV)
    nl_ex = excl[excl["Country"] == "Netherlands"].set_index("GEM phase ID")["Reason"]
    assert set(nl_ex.index) == {"G100000925140", "G100000919565", "G100000919918"}
    assert nl_ex["G100000925140"].startswith("duplicate of G100000920060")
    assert nl_ex["G100000919918"].startswith("not built")


# GEM phase ID -> (start year, replaced GEM year or "").
ROMANIA_CORRECTIONS = {
    "G100000919261": ("2010", "2012"),   # Fântânele phase 1 (OSM)
    "G100000919832": ("2010", "2012"),   # Fântânele phase 2 (OSM)
    "G100000919317": ("2010", "2013"),   # Peștera (OSM)
    "G100000919058": ("2012", ""),       # Ventus Nord 2, undated in GEM (OSM)
    "G100000918260": ("2013", "2017"),   # Alpha Wind Nord phase 1 (ANRE, accredited by 28.08.2013)
    "G100000916970": ("2013", "2017"),   # Alpha Wind Nord phase 2 (ANRE)
    "G100000918177": ("2013", "2024"),   # Gemenele (ANRE)
    "G100000910717": ("2013", "2018"),   # Mireasa phase 2 (ANRE)
    "G100000917985": ("2013", "2014"),   # Dorobanțu (ANRE)
    "G100000910896": ("2013", "2014"),   # Topliceni (ANRE)
}
ROMANIA_OSM = {"G100000919261", "G100000919832", "G100000919317", "G100000919058"}
# GEM phase ID -> (MW, replaced GEM MW): Casimcea Verbund phase 1 = ANRE's CAS Sud 2 I + II.
ROMANIA_CAPACITY = {"G100000919388": ("75.9", "100")}


def test_capacity_correction_needs_and_checks_replaces(tmp_path):
    corr = _corrections_replacing([
        ("G1", "Norway", "Capacity (MW)", "8", "10"),     # tracker 10 MW -> replaced
        ("G2", "Norway", "Capacity (MW)", "40", "60"),    # tracker 11 MW, not 60 -> skipped
    ])
    with pytest.warns(UserWarning, match="replaces Capacity"):
        out, log = wf.apply_corrections(SYNTHETIC, corr, verbose=False)
    by_id = out.set_index("GEM phase ID")
    assert by_id.loc["G1", "Capacity (MW)"] == 8.0
    assert by_id.loc["G2", "Capacity (MW)"] == float(SYNTHETIC.set_index("GEM phase ID").loc["G2", "Capacity (MW)"])
    assert log["Action"].tolist() == ["applied (replaced)", "skipped: tracker capacity is not the one replaced"]
    path = tmp_path / "c.csv"
    _corrections_replacing([("G1", "Norway", "Capacity (MW)", "8", "")]).to_csv(path, index=False)
    with pytest.raises(ValueError, match="required for"):
        wf.read_corrections(path)
    _corrections_replacing([("G1", "Norway", "Capacity (MW)", "-1", "10")]).to_csv(path, index=False)
    with pytest.raises(ValueError, match="positive"):
        wf.read_corrections(path)
    _corrections_replacing([("G1", "Norway", "Capacity (MW)", "8", "10")]).to_csv(path, index=False)
    assert wf.read_corrections(path)[wf.REPLACES_COL].tolist() == ["10"]


def _corrections_replacing(rows):
    return pd.DataFrame(
        [[gid, "p", country, field, value, "test", "", replaces] for gid, country, field, value, replaces in rows],
        columns=wf.CORRECTION_COLUMNS + [wf.REPLACES_COL],
    )


def test_installation_type_and_coordinates_need_and_check_replaces(tmp_path):
    # step 7: a lake farm the tracker marks offshore and places in the sea (the Dutch IJsselmeer farms)
    tab = SYNTHETIC.assign(**{"Installation Type": "Onshore", "Latitude": 60.0, "Longitude": 5.0})
    tab.loc[tab["GEM phase ID"] == "G1", ["Installation Type", "Latitude", "Longitude"]] = ["Offshore hard mount", 52.77, 4.44]
    corr = _corrections_replacing([
        ("G1", "Norway", "Installation Type", "Onshore", "Offshore hard mount"),
        ("G1", "Norway", "Latitude", "52.71", "52.77"),
        ("G1", "Norway", "Longitude", "5.62", "4.44"),
        ("G2", "Norway", "Installation Type", "Onshore", "Offshore hard mount"),   # tracker says Onshore: skipped
        ("G2", "Norway", "Longitude", "6.0", "4.0"),                               # tracker has 5.0: skipped
    ])
    with pytest.warns(UserWarning, match="replaces"):
        out, log = wf.apply_corrections(tab, corr, verbose=False)
    g1 = out.set_index("GEM phase ID").loc["G1"]
    assert g1["Installation Type"] == "Onshore" and g1["Latitude"] == 52.71 and g1["Longitude"] == 5.62
    g2 = out.set_index("GEM phase ID").loc["G2"]
    assert g2["Installation Type"] == "Onshore" and g2["Longitude"] == 5.0
    assert log["Action"].tolist() == ["applied (replaced)"] * 3 + [
        "skipped: tracker installation type is not the one replaced", "skipped: tracker longitude is not the one replaced"]
    path = tmp_path / "c.csv"
    for rows, match in (
        ([("G1", "Norway", "Installation Type", "Onshore", "")], "required for"),
        ([("G1", "Norway", "Latitude", "52.7", "")], "required for"),
        ([("G1", "Norway", "Installation Type", "on land", "Offshore hard mount")], "Installation Type values"),
        ([("G1", "Norway", "Latitude", "152.7", "52.77")], "must be degrees"),
        ([("G1", "Norway", "Longitude", "east", "4.44")], "must be degrees"),
    ):
        _corrections_replacing(rows).to_csv(path, index=False)
        with pytest.raises(ValueError, match=match):
            wf.read_corrections(path)
    _corrections_replacing([("G1", "Norway", "Installation Type", "Onshore", "Offshore hard mount")]).to_csv(path, index=False)
    assert wf.read_corrections(path)["Field"].tolist() == ["Installation Type"]


def test_replaces_overwrites_only_the_named_year(capsys):
    corr = _corrections_replacing([
        ("G1", "Norway", "Start year", "2018", "2020"),   # tracker has 2020 -> replaced
        ("G2", "Norway", "Start year", "2023", "2024"),   # tracker has 2025, not 2024 -> skipped
        ("G3", "Norway", "Start year", "2019", "2018"),   # tracker undated -> skipped (not the year replaced)
        ("G11", "Norway", "Start year", "2017", ""),      # no Replaces: ordinary fill (year 0 is invalid)
    ])
    with pytest.warns(UserWarning, match="replaces Start year"):
        out, log = wf.apply_corrections(SYNTHETIC, corr)
    by_id = out.set_index("GEM phase ID")
    assert by_id.loc["G1", "Start year"] == 2018
    assert by_id.loc["G2", "Start year"] == 2025
    assert np.isnan(by_id.loc["G3", "Start year"])
    assert by_id.loc["G11", "Start year"] == 2017
    assert log["Action"].tolist() == [
        "applied (replaced)", "skipped: tracker start year is not the one replaced",
        "skipped: tracker start year is not the one replaced", "applied"]
    assert log.loc[0, "Old"] == 2020 and log.loc[0, wf.REPLACES_COL] == "2020"
    assert "(replaced; test)" in capsys.readouterr().out


def test_replaces_column_is_optional_and_validated(tmp_path):
    path = tmp_path / "c.csv"
    _corrections([("G3", "Norway", "Start year", "2020")]).to_csv(path, index=False)
    assert wf.read_corrections(path)[wf.REPLACES_COL].tolist() == [""]
    _corrections_replacing([("G3", "Norway", "Status", "operating", "2020")]).to_csv(path, index=False)
    with pytest.raises(ValueError, match="only allowed for"):
        wf.read_corrections(path)
    _corrections_replacing([("G3", "Norway", "Start year", "2020", "around 2012")]).to_csv(path, index=False)
    with pytest.raises(ValueError, match="Replaces values must be years"):
        wf.read_corrections(path)
    _corrections_replacing([("G3", "Norway", "Start year", "2020", "2012")]).to_csv(path, index=False)
    assert wf.read_corrections(path)[wf.REPLACES_COL].tolist() == ["2012"]


def test_corrections_set_end_only_where_missing():
    df = SYNTHETIC.assign(**{"End date": pd.NaT})
    corr = _corrections([
        ("G1", "Norway", "End date", "2024-08-25"),     # no end -> End date and Retired year 2024
        ("G2", "Norway", "Retired year", "2024"),       # no end -> Retired year
        ("G8", "Germany", "End date", "2025-03-31"),    # Retired year 2025: same year -> End date filled
        ("G9", "Germany", "Retired year", "2026"),      # has 2028 -> skipped
        ("G12", "Norway", "End date", "2019-05-01"),    # Retired year 2020 -> skipped
    ])
    with pytest.warns(UserWarning) as record:
        out, log = wf.apply_corrections(df, corr, verbose=False)
    by_id = out.set_index("GEM phase ID")
    assert by_id.loc["G1", "End date"] == pd.Timestamp("2024-08-25") and by_id.loc["G1", "Retired year"] == 2024
    assert by_id.loc["G1", "Status"] == "operating"  # the status is not changed
    assert by_id.loc["G2", "Retired year"] == 2024 and pd.isna(by_id.loc["G2", "End date"])
    assert by_id.loc["G8", "End date"] == pd.Timestamp("2025-03-31") and by_id.loc["G8", "Retired year"] == 2025
    assert by_id.loc["G9", "Retired year"] == 2028 and by_id.loc["G12", "Retired year"] == 2020
    assert log["Action"].tolist() == ["applied"] * 3 + ["skipped: tracker has a different end"] * 2
    assert len(record) == 2
    # The farm counts up to its end date.
    assert "G1" in set(out["GEM phase ID"][wf.in_operation(out, 2024, 8)])
    assert "G1" not in set(out["GEM phase ID"][wf.in_operation(out, 2024, 9)])
    # A second correction to the same end is redundant.
    with pytest.warns(UserWarning, match="redundant"):
        _, log2 = wf.apply_corrections(out, _corrections([("G1", "Norway", "End date", "2024-08-25")]), verbose=False)
    assert log2["Action"].tolist() == ["skipped: tracker already has this end"]


def test_end_corrections_are_validated(tmp_path):
    path = tmp_path / "c.csv"
    _corrections([("G3", "Norway", "End date", "25/08/2025")]).to_csv(path, index=False)
    with pytest.raises(ValueError):
        wf.read_corrections(path)
    _corrections([("G3", "Norway", "Retired year", "soon")]).to_csv(path, index=False)
    with pytest.raises(ValueError):
        wf.read_corrections(path)
    _corrections([("G3", "Norway", "End date", "2025-08-25")]).to_csv(path, index=False)
    assert wf.read_corrections(path)["Value"].tolist() == ["2025-08-25"]


def test_repository_exclusion_list():
    excl = wf.read_exclusions(config.WIND_FLEET_EXCLUSIONS_CSV)
    no = excl[excl["Country"] == "Norway"]
    assert set(no["GEM phase ID"]) == {"G100000919409", "G100000919282"}
    assert excl.set_index("GEM phase ID").loc["G100000919409", "Reason"] == "duplicate of G100000919383"
    # Romania (ro_review): 23 rows, 2 055 MW, never built or duplicates, each with an open source.
    ro = excl[excl["Country"] == "Romania"]
    assert len(ro) == 23 and ro["Capacity (MW)"].sum() == pytest.approx(2055.0)
    assert ro["Reason"].str.match(r"^(never built|duplicate)").all()
    assert ro["Source"].str.contains("OpenStreetMap|Wikipedia|placeholder|Târgușor|GEM point").all()
    # Netherlands (step 7): two duplicates and Beaufort (never built), 1 238 MW
    nl = excl[excl["Country"] == "Netherlands"]
    assert len(nl) == 3 and nl["Capacity (MW)"].sum() == pytest.approx(1238.0)
    # United Kingdom (step 13): GEM rows that duplicate REPD rows (Black Law 1b, Lambs Hill), 23 MW
    uk = excl[excl["Country"] == "United Kingdom"]
    assert set(uk["GEM phase ID"]) == {"G100000912996", "G100000926035"} and uk["Capacity (MW)"].sum() == 23.0
    assert set(excl["Country"]) == {"Norway", "Romania", "Netherlands", "United Kingdom"}
    assert excl["Source"].str.len().min() > 0


# ---------------------------------------------------------------- tracker and NVE (cyclone1)

needs_trackers = pytest.mark.skipif(
    not (Path(config.WIND_TRACKER_CSV).is_file() and Path(config.WIND_TRACKER_BELOW_CSV).is_file()),
    reason="wind tracker CSVs not found",
)
needs_nve = pytest.mark.skipif(
    not Path(config.NVE_WIND_PLANTS_CSV).is_file(), reason=f"NVE plant list not found: {config.NVE_WIND_PLANTS_CSV}"
)

# GEM project names whose NVE name differs by more than spelling.
GEM_TO_NVE_ALIASES = {
    "bjerkreim eikeland steinsland": "bjerkreim",
    "bjerkreim gravdal": "skinansfjellet og gravdal",
    "bjerkreim skinansfjellet": "skinansfjellet og gravdal",
    "marine energy test centre": "metcentre karmoy",
}

# Norwegian 2025-fleet rows without an NVE plant, kept in the fleet pending Emil's decision
# (see the report of 2026-12-04). They are METCentre test areas; NVE lists only METCentre
# Karmøy (5.9 MW), which the two "Marine Energy Test Centre" rows match.
NOT_IN_NVE_PENDING_REVIEW = {
    "G100000910605": "Karmoy Wind Turbine Demonstration Area",
    "G100000910628": "Kvitsoy Wind Turbine Demonstration Area",
    "G100000910812": "Rennesoy Wind Turbine Demonstration Area",
}


def _norm(name: str) -> str:
    name = str(name).lower().replace("ø", "o").replace("æ", "ae").replace("å", "a")
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    name = re.sub(r"\(.*?\)", " ", name)
    # Only GEM's suffix: NVE has both "Valsneset" and "Valsneset vindkraftverk".
    name = re.sub(r"\bwind farm\b", " ", name)
    name = re.sub(r"[^a-z0-9]+", " ", name)
    return " ".join(name.split())


def read_nve(path=None) -> pd.DataFrame:
    nve = pd.read_csv(path or config.NVE_WIND_PLANTS_CSV, sep=";", encoding="latin1", decimal=",")
    nve["key"] = nve["Navn"].map(_norm)
    assert nve["key"].is_unique, nve["Navn"][nve["key"].duplicated(keep=False)].tolist()
    nve["zone"] = "NO" + nve["ElspotomraadeNummer"].astype(int).astype(str)
    return nve


def nve_key(project: str, phase: str, nve_keys: set[str]) -> str | None:
    """The NVE plant a GEM row belongs to, or None. A phase number selects e.g. "Hitra 2"."""
    base = _norm(project)
    base = GEM_TO_NVE_ALIASES.get(base, base)
    phase = _norm(phase) if isinstance(phase, str) and phase.strip() not in ("", "--") else ""
    for key in (f"{base} {phase}".strip(), base):
        if key in nve_keys:
            return key
    return None


def test_dutch_offshore_start_years_from_rvo_and_cbs():
    """Step 7b: Borssele III & IV and Gemini start in the year RVO lists and CBS counts them (2020,
    2016), Prinses Amalia in 2008; Borssele I & II already have 2020 in GEM and are not corrected.
    The Dutch offshore fleet at the end of 2020 is then 2 449 MW (CBS 2 460)."""
    gem = pd.DataFrame({
        "GEM phase ID": ["G100000914479", "G100000920072", "G100001001502", "G100001001503", "G100001001267",
                         "G100000920042", "G100000911928", "G100000919682", "G100000919566"],
        "Project Name": ["Borssele I & II"] * 2 + ["Borssele III & IV"] * 2 + ["Borssele V", "Gemini", "Prinses Amalia",
                                                                              "Egmond", "Luchterduinen"],
        "Country/Area": "Netherlands", "Status": "operating", "Installation Type": "Offshore hard mount",
        "Capacity (MW)": [376.0, 376.0, 360.0, 380.0, 19.0, 600.0, 120.0, 108.0, 129.0],
        "Start year": [2020.0, 2020.0, 2021.0, 2021.0, 2021.0, 2017.0, 2007.0, 2007.0, 2015.0],
        "Retired year": np.nan,
    })
    corr = wf.read_corrections(config.WIND_FLEET_CORRECTIONS_CSV)
    nl = corr[corr["GEM phase ID"].isin(gem["GEM phase ID"]) & (corr["Field"] == "Start year")]
    assert set(nl["GEM phase ID"]) == {"G100001001502", "G100001001503", "G100000920042", "G100000911928"}
    assert (nl["Replaces"] != "").all() and nl["Source"].str.contains("RVO").all() and nl["Source"].str.contains("CBS").all()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)        # the other corrections name rows not in this table
        out, log = wf.apply_corrections(gem, corr, verbose=False)
    years = out.set_index("GEM phase ID")["Start year"]
    assert years["G100001001502"] == years["G100001001503"] == 2020.0
    assert years["G100000920042"] == 2016.0 and years["G100000911928"] == 2008.0
    assert years["G100000914479"] == years["G100000920072"] == 2020.0 and years["G100001001267"] == 2021.0
    done = log[log["GEM phase ID"].isin(nl["GEM phase ID"]) & (log["Field"] == "Start year")]
    assert (done["Action"] == "applied (replaced)").all() and len(done) == 4
    mw = out["Capacity (MW)"].to_numpy()
    cbs = {2007: 108, 2008: 228, 2015: 357, 2016: 957, 2019: 957, 2020: 2460, 2021: 2460}
    got = {y: float(mw[wf.operating_on(out, f"{y}-12-31")].sum()) for y in cbs}
    assert got == {2007: 108.0, 2008: 228.0, 2015: 357.0, 2016: 957.0, 2019: 957.0, 2020: 2449.0, 2021: 2468.0}


def _addition_table(rows):
    base = {"ID": "REG:1", "Project": "register farm", "Country": "Spain", "State/Province": "Navarra",
            "Capacity (MW)": "5", "Start date": "2008-03-01", "End date": "", "Latitude": "42.5", "Longitude": "-1.6",
            "Installation Type": "Onshore", "Number of turbines": "3", "Turbine model": "", "Source": "test register",
            "Note": ""}
    return pd.DataFrame([{**base, **r} for r in rows], columns=wf.ADDITION_COLUMNS)


def test_additions_are_validated_and_take_year_only_starts(tmp_path):
    path = tmp_path / "a.csv"
    _addition_table([{}, {"ID": "REG:2", "Start date": "2005"}, {"ID": "REG:3", "End date": "2020-01-31"}]).to_csv(
        path, index=False)
    rows = wf.addition_rows(wf.read_additions(path)).set_index("GEM phase ID")
    assert rows.loc["REG:1", "Start date"] == pd.Timestamp("2008-03-01") and rows.loc["REG:1", "Start year"] == 2008
    assert pd.isna(rows.loc["REG:2", "Start date"]) and rows.loc["REG:2", "Start year"] == 2005   # starts on 1 July (step 15)
    assert rows.loc["REG:3", "Status"] == "retired" and rows.loc["REG:3", "Retired year"] == 2020
    assert (rows["Phase Name"] == "--").all() and (rows["Source ID"] == rows.index).all()
    assert "REG:2" in set(rows.index[wf.in_fleet_2025(rows.reset_index())])
    for bad in ({"Start date": "2008-13-01"}, {"Start date": "08"}, {"ID": "no prefix"}, {"Capacity (MW)": "0"},
                {"Installation Type": "onshore"}, {"Source": ""}, {"End date": "2001-01-01"}, {"Latitude": "95"}):
        _addition_table([bad]).to_csv(path, index=False)
        with pytest.raises(ValueError):
            wf.read_additions(path)
    _addition_table([{}, {}]).to_csv(path, index=False)
    with pytest.raises(ValueError, match="duplicated"):
        wf.read_additions(path)
    # step 8: a missing file is an error, unless asked for; "" (no additions) is the caller's choice
    with pytest.raises(FileNotFoundError):
        wf.read_additions(tmp_path / "missing.csv")
    assert wf.read_additions(tmp_path / "missing.csv", missing_ok=True).empty


def test_additions_file_is_not_git_ignored():
    """step 8: every repository data file the pipeline reads is committed (not matched by .gitignore's
    '*.csv'), so a fresh clone has the register additions."""
    import subprocess

    root = Path(__file__).resolve().parents[1]
    files = [config.WIND_FLEET_ADDITIONS_CSV, config.WIND_FLEET_CORRECTIONS_CSV, config.WIND_FLEET_EXCLUSIONS_CSV,
             config.OFFICIAL_WIND_CAPACITY_CSV, config.OFFICIAL_PV_CAPACITY_CSV, config.PV_REGIONAL_TARGETS_CSV]
    try:
        res = subprocess.run(["git", "check-ignore", *[str(Path(f).relative_to(root)) for f in files]],
                             cwd=root, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        pytest.skip("git not available")
    if res.returncode not in (0, 1):
        pytest.skip(f"git check-ignore failed: {res.stderr.strip()}")
    assert res.stdout.strip() == "", f"git-ignored data files: {res.stdout.split()}"


def test_load_wind_tracker_fails_without_the_default_additions(monkeypatch, tmp_path):
    import weather_energy_monthly as wem

    monkeypatch.setattr(config, "WIND_FLEET_ADDITIONS_CSV", tmp_path / "missing.csv")
    gem = pd.DataFrame([{"Country/Area": "Spain", "Project Name": "A", "Phase Name": "--", "Capacity (MW)": 10,
                         "Status": "operating", "Start year": 2010, "Retired year": np.nan, "Latitude": 40.0,
                         "Longitude": -3.0, "Installation Type": "Onshore", "GEM phase ID": "G1"}])
    corr, excl = tmp_path / "corr.csv", tmp_path / "excl.csv"   # empty lists: no warnings about real GEM IDs
    pd.DataFrame(columns=wf.CORRECTION_COLUMNS).to_csv(corr, index=False)
    pd.DataFrame(columns=wf.EXCLUSION_COLUMNS).to_csv(excl, index=False)
    kw = dict(gem=gem, sources={}, loaders={}, wind_scaling={}, verbose=False, corrections_path=corr,
              exclusions_path=excl)
    with pytest.raises(FileNotFoundError):
        wem.load_wind_tracker(**kw)
    kept, _ = wem.load_wind_tracker(additions_path="", **kw)
    assert list(kept["GEM phase ID"]) == ["G1"]


def test_repository_additions():
    """data/wind_fleet_additions.csv (step 7b): Navarra and Castilla y León farms GEM lacks, onshore,
    in service by 2025, each with its register's attribution."""
    add = wf.read_additions(config.WIND_FLEET_ADDITIONS_CSV)
    assert len(add) > 0 and (add["Country"] == "Spain").all() and (add["Installation Type"] == "Onshore").all()
    nav = add["ID"].str.startswith("NAV:")
    assert (nav | add["ID"].str.startswith("JCYL:")).all()
    assert (add.loc[nav, "State/Province"] == "Navarra").all() and add.loc[nav, "Start date"].str.fullmatch(r"\d{4}").all()
    assert (add.loc[~nav, "State/Province"] == "Castilla y León").all()
    assert add.loc[nav, "Note"].str.contains("Fuente de los datos: Gobierno de Navarra").all()
    assert add.loc[~nav, "Note"].str.contains("Junta de Castilla y León").all()
    rows = wf.addition_rows(add)
    assert (rows["Start year"] <= wf.FLEET_YEAR).all() and wf.in_fleet_2025(rows).all()


#config's sources with GEM for Norway: the corrections and the NVE checks below are about GEM's
#Norwegian rows, which are the fleet again whenever Norway is switched back to GEM.
GEM_NORWAY = {c: s for c, s in config.WIND_FLEET_SOURCES.items() if c != "Norway"}


@pytest.fixture(scope="module")
def tracker():
    pytest.importorskip("pvlib")
    pytest.importorskip("turbine_models")
    import weather_energy_monthly as wem

    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)  # a stale correction or exclusion must fail here
        kept, excluded = wem.load_wind_tracker(verbose=False, sources=GEM_NORWAY)
    return wem, kept, excluded


def _nve_snapshot():
    import fleet_nve
    try:
        return fleet_nve.snapshot_dir()
    except FileNotFoundError as err:
        pytest.skip(str(err))


@needs_trackers
@needs_nve
def test_configured_tracker_norway_from_nve(tracker):
    """With config's sources (Norway: NVE) the corrections and exclusions still apply to GEM,
    without warnings; the Norwegian rows are NVE's, and match NVE's list and zones."""
    wem = tracker[0]
    _nve_snapshot()
    assert config.WIND_FLEET_SOURCES.get("Norway") == "nve"
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        kept, excluded = wem.load_wind_tracker(verbose=False)
    no = kept[kept["Country/Area"] == "Norway"]
    assert no["GEM phase ID"].astype(str).str.startswith("NVE:").all()
    # The exclusions (Pohjoinen duplicate, Hywind Tampen off-grid) are applied to GEM first.
    assert {"G100000919409", "G100000919282"} <= set(excluded["GEM phase ID"])
    assert not kept.index.isin(excluded.index).any()
    qa = wem.wind_fleet_qa(kept, excluded)
    assert {"G100000919409", "G100000919282"} <= set(qa.loc[qa["Reason"] == wf.REASON_EXCLUDED, "GEM phase ID"])
    fleet = no[wf.in_fleet_2025(no)]
    nve = read_nve()
    assert fleet["Capacity (MW)"].sum() == pytest.approx(nve["InstallertEffekt_MW"].sum(), abs=1.0)
    by_zone = fleet.groupby(wem.BIDDING_ZONE_COL)["Capacity (MW)"].sum()
    assert by_zone.to_dict() == pytest.approx(nve.groupby("zone")["InstallertEffekt_MW"].sum().to_dict(), abs=1.0)
    assert (fleet[wem.BIDDING_ZONE_COL] == fleet["NVE zone"]).all()


@needs_trackers
def test_tracker_corrections_applied(tracker):
    _, kept, _ = tracker
    rows = kept.set_index("GEM phase ID")
    for gid, (year, status) in NORWAY_CORRECTIONS.items():
        assert rows.loc[gid, "Start year"] == year, gid
        assert rows.loc[gid, "Status"] == "operating", gid
    fleet = set(kept["GEM phase ID"][wf.in_fleet_2025(kept)])
    assert set(NORWAY_CORRECTIONS) <= fleet
    assert np.isnan(rows.loc[HORDAVIND, "Start year"]) and HORDAVIND not in fleet


@needs_trackers
def test_tracker_corrections_never_overwrite(tracker):
    """Loading again without corrections: every corrected start year was missing in the tracker."""
    wem, kept, _ = tracker
    with pytest.warns(UserWarning, match="correction list not found"):
        raw, _ = wem.load_wind_tracker(corrections_path=Path("/nonexistent/no_corrections.csv"), verbose=False,
                                       sources=GEM_NORWAY)
    raw = raw.set_index("GEM phase ID")
    for gid in NORWAY_CORRECTIONS:
        assert np.isnan(raw.loc[gid, "Start year"]), gid
    # Romania: a replaced year (or MW) is the tracker's own value; the others were missing.
    for gid, (_, replaces) in ROMANIA_CORRECTIONS.items():
        if replaces:
            assert raw.loc[gid, "Start year"] == int(replaces), gid
        else:
            assert np.isnan(raw.loc[gid, "Start year"]), gid
    for gid, (_, replaces) in ROMANIA_CAPACITY.items():
        assert float(raw.loc[gid, "Capacity (MW)"]) == float(replaces), gid


@needs_trackers
def test_tracker_exclusions_removed(tracker):
    wem, kept, excluded = tracker
    listed = wf.read_exclusions(config.WIND_FLEET_EXCLUSIONS_CSV)
    assert set(excluded["GEM phase ID"]) == set(listed["GEM phase ID"])
    assert {"G100000919409", "G100000919282"} <= set(excluded["GEM phase ID"])
    # Every listed row matches the tracker's country and capacity (no warning-only mismatch).
    got = excluded.set_index("GEM phase ID")
    for _, r in listed.iterrows():
        assert got.at[r["GEM phase ID"], "Country/Area"] == r["Country"]
        assert float(got.at[r["GEM phase ID"], "Capacity (MW)"]) == pytest.approx(float(r["Capacity (MW)"]))
    assert not kept["GEM phase ID"].isin(excluded["GEM phase ID"]).any()
    # Romania: the start-year and capacity corrections apply to the tracker.
    years = kept.set_index("GEM phase ID")["Start year"]
    assert {gid: int(years[gid]) for gid in ROMANIA_CORRECTIONS} == {
        gid: int(v) for gid, (v, _) in ROMANIA_CORRECTIONS.items()}
    mw = kept.set_index("GEM phase ID")["Capacity (MW)"]
    assert {gid: float(mw[gid]) for gid in ROMANIA_CAPACITY} == {
        gid: float(v) for gid, (v, _) in ROMANIA_CAPACITY.items()}
    # Sørfjord, the row NVE matches, stays.
    assert "G100000919383" in set(kept["GEM phase ID"])
    qa = wem.wind_fleet_qa(kept, excluded)
    assert set(qa.loc[qa["Reason"] == wf.REASON_EXCLUDED, "GEM phase ID"]) == set(excluded["GEM phase ID"])


@needs_trackers
def test_tracker_fleet_is_operating_and_dated(tracker):
    _, kept, _ = tracker
    fleet = kept[wf.in_fleet_2025(kept)]
    status = fleet["Status"]
    assert status.isin(("operating",) + wf.ENDED_STATUSES).all()
    start = pd.to_numeric(fleet["Start year"], errors="coerce")
    assert start.between(wf.MIN_VALID_START_YEAR, wf.FLEET_YEAR).all()
    retired = pd.to_numeric(fleet["Retired year"], errors="coerce")
    # A retired year counts through its end, so 2025 is the earliest left in the fleet.
    assert not (retired < wf.FLEET_YEAR).any()
    # Ended rows end in or after December 2025: GEM rows (years only) in 2025; register rows with
    # dates (MaStR) may end later, e.g. units shut down in 2026.
    ended = status != "operating"
    assert (retired[ended] >= wf.FLEET_YEAR).all()
    end = pd.to_datetime(fleet["End date"], errors="coerce")
    assert not (end < pd.Timestamp(wf.FLEET_YEAR, wf.FLEET_MONTH, 1)).any()
    gem_rows = ~fleet["GEM phase ID"].astype(str).str.contains(":", regex=False)
    assert (retired[ended & gem_rows] == wf.FLEET_YEAR).all()
    # Hordavind (682 MW, undated) is not in the fleet, and is in the QA list.
    assert "G100000920161" not in set(fleet["GEM phase ID"])


@needs_trackers
@needs_nve
def test_norway_fleet_rows_are_in_nve(tracker):
    """Every Norwegian 2025-fleet row matches an NVE plant, except the reviewed test areas.

    Norwegian GEM rows that v1.2.0 counted and that match no NVE plant are all either in the QA
    list (dropped) or in NOT_IN_NVE_PENDING_REVIEW.
    """
    wem, kept, excluded = tracker
    nve = read_nve()
    keys = set(nve["key"])
    no = kept[kept["Country/Area"] == "Norway"]
    fleet = no[wf.in_fleet_2025(no)]
    unmatched = {
        gid: name
        for gid, name, phase in zip(fleet["GEM phase ID"], fleet["Project Name"], fleet["Phase Name"])
        if nve_key(name, phase, keys) is None
    }
    assert unmatched == NOT_IN_NVE_PENDING_REVIEW

    qa = wem.wind_fleet_qa(kept, excluded)
    qa_ids = set(qa.loc[qa["Country"] == "Norway", "GEM phase ID"])
    all_no = pd.concat([no, excluded[excluded["Country/Area"] == "Norway"]])
    counted = all_no[all_no["Status"].str.strip() == "operating"]
    for gid, name, phase in zip(counted["GEM phase ID"], counted["Project Name"], counted["Phase Name"]):
        if nve_key(name, phase, keys) is None:
            assert gid in qa_ids or gid in NOT_IN_NVE_PENDING_REVIEW, (gid, name)


# NVE plants in operation without a row in GEM's Norwegian 2025 fleet, after the corrections.
# None of them has a matching GEM row (GEM's Utsira rows are a cancelled offshore project and a
# cancelled 36 MW farm, not NVE's 1.2 MW Utsira; GEM's Sandøy is a 75 MW pre-construction
# project, not NVE's 4.25 MW Nye Sandøy). Together 35.9 MW.
NVE_NOT_IN_GEM = {
    "Lindesnes": 7.2, "Nye Sandøy": 4.25, "Rye Vind": 0.225, "Røyrmyra": 2.4, "Storøy": 6.4,
    "Utsira": 1.2, "Valsneset vindkraftverk": 12.6, "Åsen II": 1.6,
}


@needs_trackers
@needs_nve
def test_nve_plants_in_norway_fleet(tracker):
    """Every NVE plant in operation is in GEM's 2025 fleet, except small plants GEM lacks."""
    _, kept, _ = tracker
    nve = read_nve()
    keys = set(nve["key"])
    no = kept[kept["Country/Area"] == "Norway"]
    fleet = no[wf.in_fleet_2025(no)]
    matched = {nve_key(n, p, keys) for n, p in zip(fleet["Project Name"], fleet["Phase Name"])} - {None}
    missing = nve[~nve["key"].isin(matched)]
    assert dict(zip(missing["Navn"], missing["InstallertEffekt_MW"])) == pytest.approx(NVE_NOT_IN_GEM)


@needs_trackers
@needs_nve
def test_norway_fleet_zones_agree_with_nve(tracker):
    wem, kept, _ = tracker
    nve = read_nve().set_index("key")
    no = kept[kept["Country/Area"] == "Norway"]
    fleet = no[wf.in_fleet_2025(no)]
    keys = set(nve.index)
    wrong = []
    for gid, name, phase, zone in zip(fleet["GEM phase ID"], fleet["Project Name"], fleet["Phase Name"],
                                      fleet[wem.BIDDING_ZONE_COL]):
        key = nve_key(name, phase, keys)
        if key is not None and nve.loc[key, "zone"] != zone:
            wrong.append((gid, name, zone, nve.loc[key, "zone"]))
    assert not wrong, wrong


# ------------------------------------------------------------- WindCalculator with stubbed weather

def test_country_timeseries_uses_fleet_rule(monkeypatch):
    pytest.importorskip("pvlib")
    pytest.importorskip("turbine_models")
    import xarray as xr
    import functions
    import weather_energy_monthly as wem

    germany = SYNTHETIC[SYNTHETIC["Country/Area"] == "Germany"]
    retired = _table([
        ("Germany", "retired 2012", "--", 30.0, "retired", 2000, 2012, "G20"),
        ("Germany", "retired, no year", "--", 40.0, "retired", 2000, np.nan, "G21"),
    ])
    df = pd.concat([germany, retired], ignore_index=True).assign(
        **{"Latitude": 50.0, "Longitude": 10.0, "Installation Type": "Onshore"}
    )
    calc = wem.WindCalculator.__new__(wem.WindCalculator)
    calc.df = df
    calc.ref_startyear = 2015
    seen = []

    def fake_power(df_rows, xrds, indexer, **_):
        # wind_model per row: here each row's capacity in every hour. The status does not enter.
        seen.extend(df_rows["Status"])
        cap = pd.to_numeric(df_rows["Capacity (MW)"]).to_numpy(float)
        return np.tile(cap, (T, 1))

    class Indexer:
        def map_points(self, lat, lon):
            return np.zeros(len(lat), dtype=int), np.zeros(len(lat), dtype=int)

    class Loader:
        def wind_series_mw(self, actual_file, area):
            return pd.Series(dtype=float)

    T = 4
    monkeypatch.setattr(calc, "farm_power", fake_power)
    xrds = xr.Dataset(coords={"valid_time": pd.date_range("2005-01-01", periods=T, freq="h")})

    # As-built: G20 (retired status, 30 MW) counts 2000-2012; G8 (start 2004, retired year 2025)
    # 2004-2025; G9 from 2008. Shelved (G7) and retired without a year (G21) never count.
    for year, asbuilt_mw in (("2005", 30.0 + 17.0), ("2012", 30.0 + 17.0 + 18.0), ("2013", 17.0 + 18.0),
                             ("2025", 17.0 + 18.0), ("2026", 18.0)):
        ms = wem.MonthSpec(year, "01", "jan")
        mw_as, mw_25, _, _, farms = calc.country_timeseries(
            ms, xrds, Indexer(), Loader(), None, "Germany", "Germany (DE)",
            return_farm_data=True, fallback_factor=1.0, force_factor=True,
        )
        # 2025 fleet (in operation in December 2025): G8 and G9.
        assert mw_25 == pytest.approx(np.full(T, 17.0 + 18.0)), year
        assert mw_as == pytest.approx(np.full(T, asbuilt_mw)), year
        assert [df.iloc[i]["GEM phase ID"] for i, _ in farms] == ["G8", "G9"]
    assert "retired" in seen   # a retired row is modelled before its end, whatever its status

    # A country without modelled wind gets nothing, as before.
    calc.df = df.assign(**{"Country/Area": "Georgia"})
    mw_as, mw_25, _, _, farms = calc.country_timeseries(
        wem.MonthSpec("2010", "06", "jun"), xrds, Indexer(), Loader(), None, "Georgia", "Georgia (GE)",
        return_farm_data=True, fallback_factor=1.0, force_factor=True,
    )
    assert not mw_as.any() and not mw_25.any() and farms == []

    # Step 10: a 0 MW row without coordinates (Géorisques' "PYLONE TELECOM") is left out and changes
    # nothing; one with capacity stops the run.
    nowhere = _table([("Germany", "pylon", "--", 0.0, "operating", 2020, np.nan, "G30")]).assign(
        **{"Latitude": np.nan, "Longitude": np.nan, "Installation Type": "Onshore"})
    calc.df = pd.concat([df, nowhere], ignore_index=True)
    ms = wem.MonthSpec("2025", "01", "jan")
    mw_as, mw_25, _, kept, farms = calc.country_timeseries(
        ms, xrds, Indexer(), Loader(), None, "Germany", "Germany (DE)",
        return_farm_data=True, fallback_factor=1.0, force_factor=True,
    )
    assert mw_25 == pytest.approx(np.full(T, 17.0 + 18.0)) and mw_as == pytest.approx(np.full(T, 17.0 + 18.0))
    assert "G30" not in set(kept["GEM phase ID"])
    calc.df = pd.concat([df, nowhere.assign(**{"Capacity (MW)": 5.0})], ignore_index=True)
    with pytest.raises(ValueError, match="without coordinates hold 5.0 MW"):
        calc.country_timeseries(ms, xrds, Indexer(), Loader(), None, "Germany", "Germany (DE)",
                                return_farm_data=True, fallback_factor=1.0, force_factor=True)


# ------------------------------------------------------------------- operating period (in_operation)

def _dated(rows):
    """rows: (id, status, start year, retired year, start date, end date)."""
    df = pd.DataFrame(rows, columns=["GEM phase ID", "Status", "Start year", "Retired year", "Start date", "End date"])
    df["Start date"] = pd.to_datetime(df["Start date"])
    df["End date"] = pd.to_datetime(df["End date"])
    return df


DATED = _dated([
    ("year only", "operating", 2010, np.nan, None, None),
    ("mid-month start", "operating", 2010, np.nan, "2010-06-15", None),
    ("mid-month end", "operating", 2001, np.nan, "2001-03-01", "2015-09-10"),
    ("end on 1st", "operating", 2001, np.nan, None, "2015-10-01"),
    ("retired with year", "retired", 2000, 2012, None, None),
    ("retired without year", "retired", 2000, np.nan, None, None),
    ("mothballed with end date", "mothballed", 2005, np.nan, None, "2019-02-28"),
    ("operating, retired year", "operating", 2004, 2020, None, None),
    ("date beats year", "operating", 2009, 2030, "2011-01-31", "2024-12-01"),
    ("construction", "construction", 2010, np.nan, None, None),
    ("shelved with end", "shelved", 2000, 2010, None, None),
    ("undated", "operating", np.nan, np.nan, None, None),
    ("start year 0", "operating", 0, np.nan, None, None),
    ("date, no year", "operating", np.nan, np.nan, "2018-07-01", None),
])


def _ids(mask):
    return set(DATED["GEM phase ID"][mask])


def test_in_operation_year_precision():
    # Step 15: a start year alone starts on 1 July (config.FLEET_YEAR_ONLY_START); no end: still operating.
    assert "year only" in _ids(wf.in_operation(DATED, 2010, 7))
    assert "year only" not in _ids(wf.in_operation(DATED, 2010, 6))
    assert "year only" not in _ids(wf.in_operation(DATED, 2010, 1))
    assert "year only" not in _ids(wf.operating_on(DATED, "2010-06-30"))
    assert "year only" in _ids(wf.operating_on(DATED, "2010-07-01"))
    assert "year only" in _ids(wf.operating_on(DATED, "2010-12-31"))   # the year-end fleet is unchanged
    assert "year only" in _ids(wf.in_operation(DATED, 2010))           # so is "some day of the year"
    assert "year only" in _ids(wf.in_operation(DATED, 2050, 6))
    # Retired year counts through 31 December.
    assert "retired with year" in _ids(wf.in_operation(DATED, 2012, 12))
    assert "retired with year" not in _ids(wf.in_operation(DATED, 2013, 1))
    assert "operating, retired year" in _ids(wf.in_operation(DATED, 2020, 12))
    assert "operating, retired year" not in _ids(wf.in_operation(DATED, 2021, 1))


def test_in_operation_dates_and_months():
    # A start on the 15th counts for June (some day of the month), not for May.
    assert "mid-month start" in _ids(wf.in_operation(DATED, 2010, 6))
    assert "mid-month start" not in _ids(wf.in_operation(DATED, 2010, 5))
    # The date beats the start year: 2010 January does not count.
    assert "mid-month start" not in _ids(wf.in_operation(DATED, 2010, 1))
    # An end on the 10th counts for that month, not the next.
    assert "mid-month end" in _ids(wf.in_operation(DATED, 2015, 9))
    assert "mid-month end" not in _ids(wf.in_operation(DATED, 2015, 10))
    # The end date is the last day in operation.
    assert "end on 1st" in _ids(wf.in_operation(DATED, 2015, 10))
    assert "end on 1st" not in _ids(wf.in_operation(DATED, 2015, 11))
    # Dates beat years at both ends.
    assert "date beats year" in _ids(wf.in_operation(DATED, 2011, 1))  # starts 31 January
    assert "date beats year" not in _ids(wf.in_operation(DATED, 2010, 12))
    assert "date beats year" in _ids(wf.in_operation(DATED, 2024, 12))
    assert "date beats year" not in _ids(wf.in_operation(DATED, 2025, 1))
    # A date without a start year still counts.
    assert "date, no year" in _ids(wf.in_operation(DATED, 2018, 7))
    assert "date, no year" not in _ids(wf.in_operation(DATED, 2018, 6))
    # Single days.
    assert "mid-month start" not in _ids(wf.operating_on(DATED, "2010-06-14"))
    assert "mid-month start" in _ids(wf.operating_on(DATED, "2010-06-15"))
    assert "mothballed with end date" in _ids(wf.operating_on(DATED, "2019-02-28"))
    assert "mothballed with end date" not in _ids(wf.operating_on(DATED, "2019-03-01"))
    # Without a month, the whole year.
    assert "mid-month start" in _ids(wf.in_operation(DATED, 2010))


def test_year_only_days_follow_config(monkeypatch):
    import config
    assert (config.FLEET_YEAR_ONLY_START, config.FLEET_YEAR_ONLY_END) == ("07-01", "12-31")
    assert wf.year_only_days() == ("07-01", "12-31")
    np.testing.assert_array_equal(wf._year_day(np.array([2010.0, np.nan, 1999.0]), "07-01")[[0, 2]],
                                  np.array(["2010-07-01", "1999-07-01"], dtype="datetime64[D]"))
    assert np.isnat(wf._year_day(np.array([np.nan]), "07-01")[0])
    np.testing.assert_array_equal(wf._year_day(np.array([2012.0]), "12-31"),
                                  wf._year_bound(np.array([2012.0]), last_day=True))
    for bad in ("02-29", "7-1x", "13-01", "0701"):
        with pytest.raises(ValueError):
            wf._year_day(np.array([2010.0]), bad)
    # The old rule (to step 14) and the measured retired-year option.
    monkeypatch.setattr(config, "FLEET_YEAR_ONLY_START", "01-01")
    assert "year only" in _ids(wf.in_operation(DATED, 2010, 1))
    monkeypatch.setattr(config, "FLEET_YEAR_ONLY_END", "06-30")
    assert "retired with year" in _ids(wf.in_operation(DATED, 2012, 6))
    assert "retired with year" not in _ids(wf.in_operation(DATED, 2012, 7))


def test_year_only_start_keeps_year_end_fleets():
    """Only the months of the start year move: the fleet on 31 December and in December is the
    same under the old and the new rule (also for a row that starts and retires in one year)."""
    import config
    rows = DATED.copy()
    same = _dated([("same year", "retired", 2012, 2012, None, None)])
    rows = pd.concat([rows, same], ignore_index=True)
    ids = lambda mask: set(rows["GEM phase ID"][mask])  # noqa: E731
    assert "same year" in ids(wf.in_operation(rows, 2012, 12))
    assert "same year" not in ids(wf.in_operation(rows, 2012, 6))
    new = {y: ids(wf.operating_on(rows, f"{y}-12-31")) for y in range(1999, 2031)}
    old_start = config.FLEET_YEAR_ONLY_START
    try:
        config.FLEET_YEAR_ONLY_START = "01-01"
        old = {y: ids(wf.operating_on(rows, f"{y}-12-31")) for y in range(1999, 2031)}
        assert "same year" in ids(wf.in_operation(rows, 2012, 6))
    finally:
        config.FLEET_YEAR_ONLY_START = old_start
    assert new == old


def test_in_operation_statuses():
    ever = _ids(wf.ever_in_operation(DATED))
    assert {"retired with year", "mothballed with end date"} <= ever
    # Retired without a year, other statuses, undated rows and start year 0 never count.
    never = {"retired without year", "construction", "shelved with end", "undated", "start year 0"}
    assert not never & ever
    for year in range(1995, 2031):
        for month in (1, 6, 12):
            assert not never & _ids(wf.in_operation(DATED, year, month))
    # An empty status list (PV in a country that is not modelled): nothing counts.
    assert not wf.in_operation(DATED, 2015, 6, operating=()).any()
    with pytest.raises(ValueError):
        wf.in_operation(DATED, 2015, 13)


def test_fleet_2025_reason_matches_in_operation():
    reason = wf.fleet_2025_reason(DATED).set_axis(DATED["GEM phase ID"])
    assert (reason.isna().to_numpy() == wf.in_fleet_2025(DATED)).all()
    assert reason["date beats year"] == wf.REASON_RETIRED   # ended 1 December 2024
    assert reason["retired without year"] == wf.REASON_STATUS
    assert reason["undated"] == wf.REASON_NO_START_YEAR
    assert _ids(wf.in_fleet_2025(DATED)) == {"year only", "mid-month start", "date, no year"}


def test_pv_fleet_2025_keeps_undated_operating_rows():
    assert _ids(wf.in_pv_fleet_2025(DATED)) == {"year only", "mid-month start", "date, no year", "undated", "start year 0"}
    assert not wf.in_pv_fleet_2025(DATED, operating=()).any()


def test_legacy_asbuilt_rule():
    # v1.2.0: status operating and start year <= year, ends ignored.
    assert _ids(wf.legacy_asbuilt_mask(DATED, 2016)) == {
        "year only", "mid-month start", "mid-month end", "end on 1st", "operating, retired year", "date beats year",
    }
