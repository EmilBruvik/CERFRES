"""France: Géorisques parks (fleet_georisques.py) and the France switch."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import fleet_georisques as fg
import fleet_sources as fs
import wind_fleet as wf


def _turbines(rows):
    """rows: (id_parc, MW, maker, model, lat, lon)."""
    t = pd.DataFrame(rows, columns=["id_parc", "puissance_mw", "constructeur", "reference_modele", "lat", "lon"])
    return t.assign(id_aerogenerateur=[f"T{k}" for k in range(len(t))], hauteur_mat_nacelle=100.0, diametre_rotor=110.0)


def _parks(rows):
    """rows: (id_parc, name, MW, etat, start, dismantling, renouvellement, codes_insee)."""
    p = pd.DataFrame(rows, columns=["id_parc", "nom_usuel", "puissance_parc_mw", "etat_parc", "date_mise_en_service",
                                    "date_debut_demantelement", "renouvellement", "codes_insee"])
    for c in ("date_mise_en_service", "date_debut_demantelement"):
        p[c] = pd.to_datetime(p[c])
    return p.assign(nombre_aerogenerateur=np.nan, code_reg="44", communes="X")


V = ("VESTAS", "V150-4.2MW")
E = ("ENERCON", "E-82")


@pytest.fixture()
def built():
    turbines = _turbines(
        [("P1", 4.2, *V, 48.0, 4.0)] * 3 + [("P1", 4.2, *V, 48.02, 4.0)]                  # 16.8 MW, centroid 48.005
        + [("P2", 2.3, *E, 46.0, 0.0)] * 3                                                 # park MW wrong (86.6)
        + [("P3", 2.3, *E, 46.5, 0.5), ("P3", 23.0, *E, 46.5, 0.5)]                        # one turbine in kW/10 error
        + [("P4", 2.0, "NORDEX", "N90", 47.0, 1.0)] * 2                                     # dismantled
        + [("P5", 2.0, "NORDEX", "N90", 47.0, 1.01)]                                        # start after dismantling
        + [("P6", 3.0, *V, 45.0, 2.0)]                                                      # no etat_parc
        + [("P8", 2.3, *E, 44.0, 3.0)] * 4                                                  # ODRÉ decides
    )
    parks = _parks([
        ("P1", "Village", 16.8, "En exploitation", "2022-05-01", None, "Aucun", "10365"),
        ("P2", "Raffauds 2", 86.6, "En exploitation", "2020-09-30", None, "Aucun", "79174"),
        ("P3", "Typo", 4.6, "En construction", None, None, "Aucun", "1"),
        ("P4", "Old", 4.0, "En démantèlement", "2005-01-01", "2024-06-27", "Notable", "2"),
        ("P5", "Overwritten", 2.0, "En démantèlement", "2024-12-01", "2024-06-27", "Substantiel", "3"),
        ("P6", "Application", 3.0, None, None, None, "Aucun", "4"),
        ("P7", "No turbines", 5.0, "En exploitation", "2010-01-01", None, "Aucun", "5"),
        ("P8", "Sud", 12.0, "En exploitation", "2019-01-01", None, "Aucun", "6"),
    ])
    odre = pd.DataFrame({"codeinseecommune": ["6", "6", "79174"], "codeinseecommuneimplantation": ["6", "6", "79174"],
                         "puismaxinstallee": [6000.0, 6000.0, 6900.0],
                         "datemiseenservice": pd.to_datetime(["2019-02-01", "2019-03-01", "2020-09-30"]),
                         "dateraccordement": pd.NaT})
    return fg.park_phases(turbines, parks, "Géorisques 2026-12-05", odre)


def test_park_build(built):
    phases, rep = built
    by = phases.set_index("Source ID")
    assert set(by.index) == {"P1", "P2", "P3", "P4", "P5", "P8"}
    assert dict(zip(rep["id_parc"], rep["dropped"]))["P6"].startswith("no etat_parc")
    assert dict(zip(rep["id_parc"], rep["dropped"]))["P7"] == "no turbines"
    p1 = by.loc["P1"]
    assert p1["GEM phase ID"] == "GEORISQUES:P1" and p1["Capacity (MW)"] == pytest.approx(16.8)
    assert p1["Latitude"] == pytest.approx(48.005) and p1["Number of turbines"] == 4
    assert p1["Turbine model"] == "VESTAS V150-4.2MW" and p1["Start date"] == pd.Timestamp("2022-05-01")
    assert p1["Status"] == "operating" and p1["Installation Type"] == "Onshore" and p1["Source"] == "Géorisques 2026-12-05"
    assert by.loc["P3", "Status"] == "construction" and pd.isna(by.loc["P3", "Start date"])
    # Dismantled parks end on the dismantling date; a start after it is dropped.
    assert by.loc["P4", "Status"] == "retired" and by.loc["P4", "End date"] == pd.Timestamp("2024-06-27")
    assert pd.isna(by.loc["P5", "Start date"]) and rep.set_index("id_parc").loc["P5", "start after dismantling"]
    std = fs.standardize(phases, fs.WIND, numeric=True)
    on = set(std["Source ID"][wf.operating_on(std, "2024-06-01")])
    assert {"P4", "P8"} <= on and "P5" not in on
    assert "P4" not in set(std["Source ID"][wf.operating_on(std, "2024-07-01")])


def test_capacity_rule(built):
    phases, rep = built
    by = phases.set_index("Source ID")
    rep = rep.set_index("id_parc")
    # Les Raffauds 2: 86.6 MW for 3 × 2.3 MW: the turbines (and ODRÉ) win.
    assert by.loc["P2", "Capacity (MW)"] == pytest.approx(6.9) and rep.loc["P2", "rule"] == fg.RULE_TURB_ODRE
    # A 23 MW turbine of a 2.3 MW model takes the model rating.
    assert by.loc["P3", "Capacity (MW)"] == pytest.approx(4.6) and rep.loc["P3", "turbines fixed"] == 1
    assert rep.loc["P1", "rule"] == fg.RULE_TURBINES
    # Park MW 12 vs turbines 9.2 (more than 20 % apart): ODRÉ's 12 MW in the commune decides.
    assert by.loc["P8", "Capacity (MW)"] == pytest.approx(12.0) and rep.loc["P8", "rule"] == fg.RULE_PARK_ODRE


def test_capacity_rule_function():
    assert fg.capacity_rule(10.0, 10.5, np.nan, np.nan) == (10.5, fg.RULE_TURBINES)
    assert fg.capacity_rule(np.nan, 10.5, np.nan, np.nan) == (10.5, fg.RULE_TURBINES)
    assert fg.capacity_rule(86.6, 6.9, 6.9, np.nan) == (6.9, fg.RULE_TURB_MODEL)
    assert fg.capacity_rule(163.8, 126.0, 126.0, 167.1) == (163.8, fg.RULE_PARK_ODRE)
    assert fg.capacity_rule(50.0, 20.0, np.nan, np.nan) == (20.0, fg.RULE_TURB_DEFAULT)
    assert fg.capacity_rule(50.0, 20.0, 48.0, np.nan) == (50.0, fg.RULE_PARK_MODEL)


def test_repowering_report(built):
    phases, rep = built
    rp = fg.repowering_report(rep, phases).set_index("id_parc")
    assert set(rp.index) == {"P4", "P5"}
    assert rp.loc["P4", "handling"].startswith("being dismantled")
    assert "never counts" in rp.loc["P5", "handling"]


def test_snapshot_dir(tmp_path):
    for d in ("2026-01-01", "2026-12-05", "2027-01-01"):
        (tmp_path / d / "derived").mkdir(parents=True)
    for d in ("2026-01-01", "2026-12-05"):
        (tmp_path / d / "derived" / "DERIVED.json").write_text("{}")
    assert fg.snapshot_dir(tmp_path, "").name == "2026-12-05"
    assert fg.snapshot_dir(tmp_path, "2026-01-01").name == "2026-01-01"
    with pytest.raises(FileNotFoundError):
        fg.snapshot_dir(tmp_path, "2027-01-01")
    assert fg.odre_dir(tmp_path, "").name == "2026-12-05" and fg.odre_dir(tmp_path, "2027-01-01") is None


def test_france_switch_keeps_offshore(built, monkeypatch):
    phases, _ = built
    gem = pd.DataFrame({
        "Country/Area": ["France", "France", "France", "Spain"], "Project Name": ["on", "off", "gone", "es"],
        "Phase Name": "--", "Capacity (MW)": [16.0, 480.0, 30.0, 50.0], "Status": "operating",
        "Start year": [2022.0, 2022.0, 2008.0, 2010.0], "Retired year": np.nan,
        "Latitude": [48.0, 47.2, 43.0, 40.0], "Longitude": [4.0, -2.6, 1.0, -3.0],
        "Installation Type": ["Onshore", "Offshore hard mount", "Onshore", "Onshore"],
        "GEM phase ID": ["G1", "G2", "G3", "G4"],
    })
    monkeypatch.setattr(fg, "build", lambda path=None: (phases, None))
    out = fs.apply_fleet_sources(fs.standardize(gem, fs.WIND, source="GEM 2026-02"), {"France": "georisques"}, fs.WIND,
                                 verbose=False)
    fr = out[out["Country/Area"] == "France"].set_index("GEM phase ID")
    # G1 matches P1 (16.8 MW, 0.5 km); G3 has no park nearby and is kept as supplement; offshore stays.
    assert "G1" not in fr.index and fr.loc["G2", "Source"] == "GEM 2026-02"
    assert fr.loc["G3", "Source"] == "GEM 2026-02 (not in Géorisques)"
    assert {f"GEORISQUES:{p}" for p in ("P1", "P2", "P3", "P4", "P5", "P8")} <= set(fr.index)
    assert "G4" in set(out["GEM phase ID"])
    with pytest.raises(ValueError, match="France only"):
        fg.load_wind("Spain")
