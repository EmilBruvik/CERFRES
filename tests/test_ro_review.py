"""Tests of ro_review (flags on GEM's Romanian rows) and of the Romanian list rows."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import config
import ro_review as rr
import wind_fleet as wf

C = rr.CENTROIDS["Romania"]


def _rows(rows):
    cols = ["GEM phase ID", "Country/Area", "Project Name", "Phase Name", "Other Name(s)", "Capacity (MW)", "Status",
            "Start year", "Latitude", "Longitude"]
    return pd.DataFrame(rows, columns=cols)


ROWS = _rows([
    ("A1", "Romania", "Valea Nucarilor wind farm", "1", None, 70.0, "operating", 2011, 45.0451, 28.9607),
    ("A2", "Romania", "Agighiohl Valea Nucarilor wind farm", "1", None, 35.0, "operating", 2010, 45.0397, 28.9435),
    ("B1", "Romania", "Falciu wind farm", "1 & 2", None, 106.0, "operating", 2012, 46.3, 28.0),
    ("B2", "Romania", "Falciu wind farm", "1", None, 50.0, "operating", 2012, 46.3, 28.0),
    ("C1", "Romania", "Whole wind farm", "--", None, 100.0, "operating", 2013, 44.0, 28.0),
    ("C2", "Romania", "Whole wind farm", "1", None, 60.0, "operating", 2013, 44.0, 28.0),
    ("C3", "Romania", "Whole wind farm", "2", None, 41.0, "operating", 2013, 44.0, 28.0),
    ("D1", "Romania", "Centroid wind farm", "1", None, 20.0, "operating", np.nan, C[0], C[1]),
    ("E1", "Romania", "Late wind farm", "1", None, 48.0, "operating", 2024, 43.9, 28.5),
    ("F1", "Romania", "Planned wind farm", "1", None, 500.0, "announced", np.nan, 47.0, 26.0),
    ("G1", "Romania", "Other farm", "1", "Valea", 10.0, "operating", 2012, 45.0452, 28.9608),
])


def test_name_tokens_drop_diacritics_and_generic_words():
    assert rr.name_tokens("Fântânele  Cogealac wind farm") == {"fantanele", "cogealac"}
    assert rr.name_tokens("CEE Topolog-Dorobanţu") == {"topolog", "dorobantu"}
    assert rr.name_tokens(None) == set() and rr.name_tokens(np.nan) == set()
    assert rr.names_overlap("Peştera Wind Farm", "Pestera Sorgenia wind farm")
    assert not rr.names_overlap("Baia wind farm", "Babadag wind farm")


def test_near_duplicates_need_distance_and_a_shared_word():
    dup = rr.near_duplicates(ROWS, km=3.0)
    by_id = {ROWS.at[i, "GEM phase ID"]: ids for i, ids in dup.items()}
    assert set(by_id["A1"]) == {"A2", "G1"}      # 1.5 km, shares 'valea'/'nucarilor'; G1 through Other Name(s)
    assert "B2" not in by_id.get("B1", [])        # same project: left to whole_and_phases
    assert "D1" not in by_id and "E1" not in by_id


def test_whole_and_phases():
    notes = {ROWS.at[i, "GEM phase ID"]: n for i, n in rr.whole_and_phases(ROWS).items()}
    assert set(notes) == {"B1", "C1"}
    assert "overlaps B2" in notes["B1"]
    assert "sum of the other 2 rows" in notes["C1"]


def test_flag_rows():
    out = rr.flag_rows(ROWS, "Romania", top_n=3).set_index("GEM phase ID")["Flags"]
    assert rr.FLAG_DUPLICATE in out["A1"]
    assert rr.FLAG_PHASES in out["B1"] and rr.FLAG_PHASES in out["C1"]
    assert out["F1"] == rr.FLAG_STATUS            # announced: not operating, and not in the operating top 3
    assert rr.FLAG_LATE in out["E1"]
    assert rr.FLAG_UNDATED in out["D1"] and rr.FLAG_CENTROID in out["D1"]
    top = {i for i, f in out.items() if rr.FLAG_TOP in f}
    assert top == {"B1", "C1", "A1"}
    assert rr.FLAG_CENTROID not in rr.flag_rows(ROWS).set_index("GEM phase ID").at["D1", "Flags"]  # no country


def test_osm_counts():
    turbines = pd.DataFrame({"lat": [45.045, 45.046, 44.0], "lon": [28.960, 28.961, 28.0],
                             "output_mw": [2.0, np.nan, 3.0]})
    n, mw = rr.osm_counts(ROWS, turbines, 1.0)
    by_id = dict(zip(ROWS["GEM phase ID"], zip(n, mw)))
    assert by_id["A1"] == (2, 4.5)                # the untagged turbine counts as the median (2.5)
    assert by_id["C1"] == (1, 3.0)
    assert by_id["F1"] == (0, 0.0)


def test_decisions():
    excl = pd.DataFrame({"GEM phase ID": ["A1"], "Reason": ["duplicate of A2"]})
    log = pd.DataFrame({"GEM phase ID": ["E1", "D1", "C1"], "Field": ["Start year"] * 3, "Value": ["2013", "2012", "2010"],
                        "Old": [2024.0, np.nan, 2013.0], "Action": ["applied (replaced)", "applied", "skipped: x"]})
    dec = rr.decisions(ROWS, excl, log, doubtful={"B1": "check"}).tolist()
    assert dec[0] == "excluded: duplicate of A2"
    assert dec[ROWS.index[ROWS["GEM phase ID"] == "E1"][0]] == "corrected: Start year 2024 -> 2013"
    assert dec[ROWS.index[ROWS["GEM phase ID"] == "D1"][0]] == "corrected: Start year missing -> 2012"
    assert dec[ROWS.index[ROWS["GEM phase ID"] == "C1"][0]] == "kept"   # skipped correction
    assert dec[ROWS.index[ROWS["GEM phase ID"] == "B1"][0]] == "doubtful, unchanged"


def test_romanian_list_rows_load_and_apply():
    """The repository lists' Romanian rows apply to rows with their IDs, years and MW."""
    excl = wf.read_exclusions(config.WIND_FLEET_EXCLUSIONS_CSV)
    corr = wf.read_corrections(config.WIND_FLEET_CORRECTIONS_CSV)
    ro_ex, ro_co = excl[excl["Country"] == "Romania"], corr[corr["Country"] == "Romania"]
    # step 14 (A7): coordinate rows (test_coordinate_rows_only_move_placeholder_points); this test
    # checks years, MW and exclusions
    ro_co = ro_co[~ro_co["Field"].isin(["Latitude", "Longitude"])]
    years = ro_co[ro_co["Field"] == "Start year"]
    cap = ro_co[ro_co["Field"] == "Capacity (MW)"]
    gem_mw = {"G100000919261": 85.0, "G100000919832": 262.0, "G100000919317": 90.0, "G100000919058": 69.0,
              "G100000918260": 48.0, "G100000916970": 33.0, "G100000918177": 48.0, "G100000910717": 10.0,
              "G100000917985": 45.0, "G100000910896": 10.0, "G100000919388": 100.0}
    ids = list(years["GEM phase ID"]) + list(cap["GEM phase ID"])
    gem = pd.DataFrame({
        "GEM phase ID": list(ro_ex["GEM phase ID"]) + ids,
        "Country/Area": "Romania",
        "Project Name": list(ro_ex["Project"]) + list(years["Project"]) + list(cap["Project"]),
        "Capacity (MW)": list(ro_ex["Capacity (MW)"]) + [gem_mw[i] for i in ids],
        "Status": "operating",
        "Start year": [2012.0] * len(ro_ex) + [float(r) if r else np.nan for r in years[wf.REPLACES_COL]]
        + [2012.0] * len(cap),
        "Retired year": np.nan,
    })
    corrected, log = wf.apply_corrections(gem, ro_co, verbose=False)
    actions = dict(zip(log["GEM phase ID"] + " " + log["Field"], log["Action"]))
    assert actions.pop("G100000919058 Start year") == "applied"            # undated in GEM: filled
    assert set(actions.values()) == {"applied (replaced)"}
    kept, excluded = wf.apply_exclusions(corrected, ro_ex)
    assert len(excluded) == len(ro_ex) == 23 and len(kept) == 11
    assert kept.set_index("GEM phase ID")["Start year"].to_dict() == {
        "G100000919261": 2010, "G100000919832": 2010, "G100000919317": 2010, "G100000919058": 2012,
        "G100000918260": 2013, "G100000916970": 2013, "G100000918177": 2013, "G100000910717": 2013,
        "G100000917985": 2013, "G100000910896": 2013, "G100000919388": 2012}
    assert kept.set_index("GEM phase ID").at["G100000919388", "Capacity (MW)"] == 75.9
    # ANRE is now cited as the source of the step-5c rows (Emil, 2026-12-06).
    anre = ro_co[ro_co["Source"].str.startswith("ANRE, ")]
    assert len(anre) == 7 and anre["Note"].str.contains("Step 5c").all()
    # A tracker update that changes the replaced year turns the correction off.
    moved = gem.assign(**{"Start year": gem["Start year"].where(gem["GEM phase ID"] != "G100000919317", 2011.0)})
    with pytest.warns(UserWarning, match="replaces Start year 2013"):
        _, log2 = wf.apply_corrections(moved, ro_co, verbose=False)
    assert log2.set_index("GEM phase ID").at["G100000919317", "Action"].startswith("skipped")


def test_doubtful_and_checked_rows_are_not_fixed():
    """Their year, MW and status stay GEM's and they are not excluded. Step 14 (A7): coordinates are
    not part of that review (it had no correction field for them): rows on GEM's placeholder point
    or far from their county may be moved (test_coordinate_rows_only_move_placeholder_points)."""
    excl = wf.read_exclusions(config.WIND_FLEET_EXCLUSIONS_CSV)
    corr = wf.read_corrections(config.WIND_FLEET_CORRECTIONS_CSV)
    corr = corr[~corr["Field"].isin(["Latitude", "Longitude"])]
    fixed = set(excl["GEM phase ID"]) | set(corr["GEM phase ID"])
    assert not set(rr.DOUBTFUL) & fixed
    assert not set(rr.CHECKED) & fixed
    assert not set(rr.DOUBTFUL) & set(rr.CHECKED)


def test_coordinate_rows_only_move_placeholder_points():
    """Step 14 (A7): Romania's coordinate corrections replace GEM's placeholder point, or (Stejaru) the
    point ro_review notes as far from the farm's county, and move the row into Dobrogea."""
    corr = wf.read_corrections(config.WIND_FLEET_CORRECTIONS_CSV)
    ro = corr[(corr["Country"] == "Romania") & corr["Field"].isin(["Latitude", "Longitude"])]
    assert len(ro) == 20 and ro["Note"].str.startswith(("Step 14 (A7)", "As the Latitude")).all()
    lat, lon = ro[ro["Field"] == "Latitude"], ro[ro["Field"] == "Longitude"]
    assert set(lat["GEM phase ID"]) == set(lon["GEM phase ID"])
    old = set(zip(lat[wf.REPLACES_COL].astype(float), lon.set_index("GEM phase ID").loc[lat["GEM phase ID"], wf.REPLACES_COL].astype(float)))
    assert old == {C, (44.1833, 24.8833)}
    assert (lat["Value"].astype(float).between(44.0, 45.5)).all() and (lon["Value"].astype(float).between(27.5, 29.5)).all()
