"""Denmark: ENS Stamdataregister conversion (scripts/fetch_dk_registers.py), phases (fleet_ens.py)
and the non-redistribution handling (fleet_sources.published_*, weather_energy_monthly.add_grid_cells,
fleet_qa's aggregate rows). Synthetic register rows only."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_dk_registers as fdk
import fleet_ens as fe
import fleet_sources as fs
import geodesy
import wind_fleet as wf

HEADER = ["Møllenummer (GSRN)", "Parknummer (relation)", "Dato for oprindelig nettilslutning", "Dato for afmeldning",
          "Kapacitet (kW)", "Rotor-diameter (m)", "Navhøjde (m)", "Fabrikat", "Typebetegnelse", "Kommune",
          "Type af placering", "UTM x-koordinat", "UTM y-koordinat", "Produktion jan (kWh)"]


def _xy(lat, lon, zone=32):
    x, y = geodesy.wgs84_to_utm(np.array([lat]), np.array([lon]), zone)
    return float(x[0]), float(y[0])


def _current_rows():
    """The "Vinddata" layout: headers Kommune / Type af placering swapped, text numbers with
    decimal commas, ISO dates."""
    hx, hy = _xy(55.486, 7.841)
    lx, ly = _xy(56.05, 9.05)
    bx, by = _xy(55.10, 14.90, 33)          # Bornholm in zone 33 (easting < 700 000)
    bx32, by32 = _xy(55.12, 14.92, 32)      # Bornholm in zone 32 (easting ~ 870 000)
    rows = [["Stamdataregister for vindkraftanlæg"], [],
            HEADER,
            # offshore park: two turbines, same model and year -> one phase
            ["570714700000000001", "P-HR1", "2002-07-01", None, "2000,0", "80", "70", "Vestas", "V80", "HAV",
             "575 - Vejen", f"{hx:.1f}".replace(".", ","), f"{hy:.1f}".replace(".", ","), 1],
            ["570714700000000002", "P-HR1", "2002-08-01", None, "2000,0", "80", "70", "Vestas", "V80", "HAV",
             "575 - Vejen", f"{hx + 500:.1f}".replace(".", ","), f"{hy:.1f}".replace(".", ","), 1],
            # onshore single turbine without park; unknown maker; rotor 0,1 = unknown
            ["570714700000000003", None, "2015-03-01", None, "3.600,0", "0,1", "0,1", "Ukendt", "Ukendt", "LAND",
             "730 - Randers", f"{lx:.1f}".replace(".", ","), f"{ly:.1f}".replace(".", ","), 1],
            # placeholder coordinates: no coordinates
            ["570714700000000004", None, "2010-01-01", None, "11,0", "8", "12", "Gaia", "133", "LAND",
             "Ukendt", "500000", "6250000", 1],
            # Bornholm, both zones
            ["570714700000000005", None, "2000-01-01", None, "600", "44", "40", "Bonus", "B44", "LAND",
             "400 - Bornholm", f"{bx:.1f}", f"{by:.1f}", 1],
            ["570714700000000006", None, "2000-01-01", None, "600", "44", "40", "Bonus", "B44", "LAND",
             "400 - Bornholm", f"{bx32:.1f}", f"{by32:.1f}", 1],
            ]
    return rows


def _historical_rows():
    """The "Historiske vinddata" layout: headers in order, numbers, Excel serial dates."""
    lx, ly = _xy(56.05, 9.05)
    header =[h for h in HEADER if h != "Parknummer (relation)"]
    return [header,
            # deregistered turbine (serial dates: 1995-01-01 = 34700, 2012-06-30 = 41090)
            ["570714700000000010", 34700, 41090, 225.0, 29.0, 31.0, "Vestas", "V29", "730 - Randers", "LAND",
             lx + 100, ly, 1],
            # also in the current file: the current file wins
            ["570714700000000003", 40000, None, 3600.0, 117.0, 91.0, "Vestas", "V117", "730 - Randers", "LAND",
             lx, ly, 1]]


def _turbines():
    cur = fdk.parse(fdk.read_sheet(_current_rows()), "current")
    hist = fdk.parse(fdk.read_sheet(_historical_rows()), "historical")
    t, dropped = fdk.combine(cur, hist)
    assert dropped == 1
    return t, cur, hist


def test_parse_current_file():
    _, cur, hist = _turbines()
    assert cur.attrs["swapped_headers"] and not hist.attrs["swapped_headers"]
    c = cur.set_index("gsrn")
    a = c.loc["570714700000000001"]
    assert a["placement"] == "HAV" and a["kommune"] == "575 - Vejen" and a["kw"] == 2000.0
    assert (a["lat"], a["lon"]) == pytest.approx((55.486, 7.841), abs=1e-4)
    assert a["connected"] == pd.Timestamp("2002-07-01") and a["park"] == "P-HR1"
    b = c.loc["570714700000000003"]
    assert b["kw"] == 3600.0 and np.isnan(b["rotor_m"]) and np.isnan(b["hub_m"])    # "3.600,0"; 0,1 = unknown
    assert pd.isna(b["maker"]) and pd.isna(b["model"])
    assert np.isnan(c.loc["570714700000000004", "lat"])                              # placeholder point
    z = c.loc[["570714700000000005", "570714700000000006"]]
    assert z["zone"].tolist() == [33, 32]
    assert z["lat"].tolist() == pytest.approx([55.10, 55.12], abs=1e-4)
    assert z["lon"].tolist() == pytest.approx([14.90, 14.92], abs=1e-4)


def test_parse_historical_file():
    _, _, hist = _turbines()
    h = hist.set_index("gsrn").loc["570714700000000010"]
    assert h["connected"] == pd.Timestamp("1995-01-01") and h["deregistered"] == pd.Timestamp("2012-06-30")
    assert h["placement"] == "LAND" and h["kommune"] == "730 - Randers" and h["park"] is None


def test_combine_current_wins():
    t, _, _ = _turbines()
    assert t["gsrn"].is_unique
    assert t.set_index("gsrn").loc["570714700000000003", "file"] == "current"


def test_wind_phases_by_connection_month():
    """Step 12: the two Horns Rev turbines connected in July and August 2002 are two phases."""
    t, _, _ = _turbines()
    phases, _ = fe.wind_phases(t)
    p = phases.set_index("GEM phase ID")
    assert p.loc["ENS:570714700000000001", "Number of turbines"] == 1
    assert p.loc["ENS:570714700000000002", "Start date"] == pd.Timestamp("2002-08-01")
    assert p.loc["ENS:570714700000000005", "Number of turbines"] == 2       # Bornholm: same month
    assert wf.operating_on(phases, "2005-12-31").sum() == 4
    assert phases.loc[wf.operating_on(phases, "2002-12-31"), "Capacity (MW)"].sum() == pytest.approx(
        fe.wind_phases(t, period="year")[0].pipe(lambda d: d.loc[wf.operating_on(d, "2002-12-31"), "Capacity (MW)"].sum()))
    fs.check_unique_ids(phases)


def test_wind_phases():
    t, _, _ = _turbines()
    phases, rep = fe.wind_phases(t, period="year")
    p = phases.set_index("GEM phase ID")
    hr = p.loc["ENS:570714700000000001"]
    assert hr["Number of turbines"] == 2 and hr["Capacity (MW)"] == 4.0
    assert hr["Installation Type"] == "Offshore hard mount" and hr["Turbine model"] == "Vestas V80"
    assert hr["Source"] == fe.LABEL and hr["Project Name"] == "ENS 575 - Vejen"
    on = p.loc["ENS:570714700000000003"]
    assert on["Installation Type"] == "Onshore" and pd.isna(on["Turbine model"]) and on["Capacity (MW)"] == 3.6
    old = p.loc["ENS:570714700000000010"]
    assert old["Status"] == "retired" and old["End date"] == pd.Timestamp("2012-06-30")
    assert rep.set_index("id").loc["570714700000000004", "reason"] == "no coordinates"
    # Bornholm: one site (municipality), same year and model, 2 km apart -> one phase
    assert p.loc["ENS:570714700000000005", "Number of turbines"] == 2
    assert wf.operating_on(phases, "2005-12-31").sum() == 3
    fs.check_unique_ids(phases)


def test_isolated_turbine_far_from_its_municipality_is_moved():
    """Step 14 (A7): a made-up turbine of municipality A at sea, far from A's other turbines and
    from every other turbine, is moved to A's median; one far from A but next to other turbines
    (a test field) is kept."""
    lat = [55.60, 55.61, 55.62, 55.63, 55.70, 55.70, 57.05, 57.051, 57.052]
    lon = [12.00, 12.01, 12.02, 12.03, 6.74, 6.74, 8.88, 8.881, 8.882]
    kom = ["A", "A", "A", "A", "A", "A", "A", "B", "B"]
    u = pd.DataFrame({"lat": lat, "lon": lon, "mw": 1.0, "kommune": kom, "offshore": False},
                     index=[f"t{i}" for i in range(9)])
    fix = fe.fix_coordinates(u)
    assert list(fix.index) == ["t4", "t5"]                     # two at one wrong point; t6 has neighbours
    # the weighted median of all of A (7 turbines, 3 of them far off) lies among its 4 turbines on land
    assert 55.60 <= fix.loc["t4", "lat"] <= 55.63 and 12.00 <= fix.loc["t4", "lon"] <= 12.03
    off = u.assign(offshore=[False] * 4 + [True, True] + [False] * 3)
    assert fe.fix_coordinates(off).empty                       # offshore turbines are not checked


def test_ens_source_registered_not_redistributable():
    src = fs.WIND_LOADERS["ens"]
    assert not src.redistributable and src.label == "ENS Stamdataregister (not redistributed)"
    assert src.covers is None and src.supplement is None
    assert fs.restricted_prefixes() == ("ENS:",)
    with pytest.raises(ValueError, match="Denmark only"):
        fe.load_wind("Sweden")


# ---------------------------------------------------------------- publication helpers

def _mixed_table():
    t, _, _ = _turbines()
    phases, _ = fe.wind_phases(t)
    other = fs.standardize(pd.DataFrame({
        "Country/Area": "Sweden", "Project Name": ["Alpha"], "Phase Name": "--", "Capacity (MW)": [10.0],
        "Status": "operating", "Start year": [2010.0], "Latitude": [58.123], "Longitude": [13.456],
        "Installation Type": "Onshore", "GEM phase ID": ["VBK:T1"], "Source": "Vindbrukskollen"}), fs.WIND, numeric=True)
    return pd.concat([fs.standardize(phases, fs.WIND, numeric=True), other], ignore_index=True)


def test_published_coordinates_snap_only_restricted_rows():
    df = _mixed_table()
    lat, lon = fs.published_coordinates(df)
    m = fs.restricted_mask(df)
    assert m.sum() == len(df) - 1 and not m[-1]
    assert (lat[-1], lon[-1]) == (58.123, 13.456)
    cell = fs.PUBLISH_CELL_DEG
    assert np.allclose(lat[m], (np.floor(df.loc[m, "Latitude"] / cell) + 0.5) * cell)
    assert np.allclose(lon[m], (np.floor(df.loc[m, "Longitude"] / cell) + 0.5) * cell)
    assert (np.abs(lat[m] - df.loc[m, "Latitude"]) <= cell / 2).all()
    assert len(np.unique(np.c_[lat[m], lon[m]], axis=0)) < m.sum()          # several phases share a box
    assert fs.published_rows(df).tolist() == (~m).tolist()


def test_published_farm_table_aggregates_restricted_rows():
    df = _mixed_table()
    pub = fs.published_farm_table(df)
    ens = pub[pub["Source"] == fe.LABEL]
    assert not ens["GEM phase ID"].notna().any() and not ens["Latitude"].notna().any()
    assert set(ens["Project Name"]) == {"(not redistributed: aggregate)"}
    assert set(ens["Installation Type"]) == {"Onshore (aggregate)", "Offshore (aggregate)"}
    assert ens["Capacity (MW)"].sum() == pytest.approx(df.loc[fs.restricted_mask(df), "Capacity (MW)"].sum())
    assert ens["Rows aggregated"].sum() == fs.restricted_mask(df).sum()
    assert "VBK:T1" in set(pub["GEM phase ID"])                             # other rows unchanged
    # the qa_table layout (Country, Project, Reason)
    qa = pd.DataFrame({"Country": "Denmark", "Project": ["a", "b", "c"], "GEM phase ID": ["ENS:1", "ENS:2", "G3"],
                       "Capacity (MW)": [1.0, 2.0, 3.0], "Installation Type": "Onshore",
                       "Reason": ["no start year", "no start year", "x"], "Source": [fe.LABEL, fe.LABEL, "GEM"]})
    out = fs.published_farm_table(qa)
    assert len(out) == 2 and set(out["Project"]) == {"c", "(not redistributed: aggregate)"}
    agg = out[out["Project"] != "c"].iloc[0]
    assert agg["Capacity (MW)"] == 3.0 and agg["Rows aggregated"] == 2 and agg["Reason"] == "no start year"


def test_add_grid_cells_places_restricted_rows_at_box_centres(monkeypatch):
    pytest.importorskip("pvlib")
    pytest.importorskip("turbine_models")
    import config
    import weather_energy_monthly as wem

    # k = 1: the synthetic table has fewer than 3 offshore phases (merging: tests/test_publish_cells.py)
    monkeypatch.setattr(config, "PUBLISH_MIN_RESTRICTED_SITES", 1)

    class Indexer:
        def map_points(self, lat, lon):
            return np.round(np.asarray(lat) * 100).astype(int), np.round(np.asarray(lon) * 100).astype(int)

    df = _mixed_table()
    df["y_idx"], df["x_idx"] = Indexer().map_points(df["Latitude"], df["Longitude"])
    out = wem.add_grid_cells(df.copy(), Indexer())
    m = fs.restricted_mask(df)
    lat, lon = fs.published_coordinates(out)       # box centres, cells of fewer than k merged (step 8)
    assert fs.restricted_cell_counts(out, wem.GRID_Y, wem.GRID_X).min() >= fs.publish_min_rows()
    assert (out.loc[m, wem.GRID_Y].to_numpy() == np.round(lat[m] * 100)).all()
    assert (out.loc[m, wem.GRID_X].to_numpy() == np.round(lon[m] * 100)).all()
    assert (out.loc[~m, wem.GRID_Y] == df.loc[~m, "y_idx"]).all()           # others at their own cell
    assert (out["y_idx"] == df["y_idx"]).all()                              # the modelled cell is unchanged
