"""Step 6b: estimated capacity on real farms (farm_placement.py, used by wind_regional_scaling.py and
pv_regional_scaling.py): undated farms first, a cap per farm, grid points for the overflow. Synthetic
data only."""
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
import farm_placement as fp
import fleet_sources as fs
import pv_regional_scaling as prs
import regions
import wind_fleet as wf
import wind_regional_scaling as wrs

CODES = {"Italy": "IT", "Spain": "ES"}
PUGLIA, SICILIA, LIGURIA = "IT-75", "IT-82", "IT-42"
YEARS = range(2008, 2013)
ON = {"Italy": {"impute_undated": True, "max_scale": 2.0}}


# ------------------------------------------------------------------------------------ the generic parts

def test_spec_from_config_validates():
    assert fp.spec_from_config("Italy", None) is None
    s = fp.spec_from_config("Italy", {})
    assert s.impute_undated and s.max_scale == 2.0 and s.cap_ratio == 1.0
    with pytest.raises(ValueError):
        fp.spec_from_config("Italy", {"colour": "red"})
    with pytest.raises(ValueError):
        fp.spec_from_config("Italy", {"max_scale": 0.5})


def test_config_places_every_scaled_wind_and_pv_country():
    # step 7: every country with wind scaling places on real farms with the cap 2; step 11: every
    # country with PV scaling (Italy by name, the others through the "*" entry) with the cap 3
    assert set(config.WIND_PLACEMENT) == set(config.WIND_REGIONAL_SCALING)
    assert set(config.PV_PLACEMENT) == {"Italy", fp.ALL}
    assert fp.spec_from_config("Croatia", fp.entry_for(config.PV_PLACEMENT, "Croatia")).max_scale == 3.0
    assert fp.entry_for(config.PV_PLACEMENT, "Italy") is config.PV_PLACEMENT["Italy"]
    assert fp.entry_for({}, "Croatia") is None and fp.entry_for({"Italy": {}}, "Croatia") is None
    assert all(fp.spec_from_config(c, e).max_scale == 2.0 and fp.spec_from_config(c, e).impute_undated
               for c, e in config.WIND_PLACEMENT.items())
    # wind at most doubled; Italian utility PV at most tripled (step 6c: its targets are about 2.9 x
    # GEM's utility fleet in every region, so a cap of 2 sent 31 % of it to grid points)
    assert fp.spec_from_config("Italy", config.WIND_PLACEMENT["Italy"]).max_scale == 2.0
    assert fp.spec_from_config("Italy", config.PV_PLACEMENT["Italy"]).max_scale == 3.0


def test_phase_keys_and_hints():
    assert fp.phase_key("Nord 2") == ("NORD", 2, False)
    assert fp.phase_key("2") == ("", 2, False)
    assert fp.phase_key("RP1")[2] and fp.phase_key("--") == ("", None, False)
    rows = pd.DataFrame({
        "Country/Area": "Italy", "GEM location ID": ["L1", "L1", "L2", "L2", "L3", "L3", "L4"],
        "Project Name": ["a", "a", "b", "b", "c", "c", "d"],
        "Phase Name": ["1", "2", "1", "2", "1", "RP", "--"],
        "Start year": [2011, np.nan, np.nan, np.nan, 2005, np.nan, np.nan],
        "Retired year": [np.nan, np.nan, np.nan, np.nan, 2020, np.nan, np.nan],
    }, index=list("abcdefg"))
    und = rows["Start year"].isna().to_numpy()
    h = fp.start_hints(rows, und)
    assert h.at["b", "lower"] == 2011 and h.at["b", "pred"] is None          # after the dated phase 1
    assert h.at["d", "pred"] == "c" and np.isnan(h.at["d", "lower"])         # after the undated phase 1
    assert h.at["f", "lower"] == 2020                                        # repowering: after the old phase ended
    assert np.isnan(h.at["g", "lower"]) and h.at["g", "pred"] is None and h.at["g", "hint"] == ""


def test_impute_largest_first_never_above_the_room():
    room = np.array([np.nan, 5.0, 12.0, 12.0, 30.0, 25.0, 40.0])   # not allowed at step 0; a dip at step 5
    cap = pd.Series({"x": 10.0, "y": 20.0, "z": 6.0, "w": 100.0})
    start, used = fp.impute(cap, room)
    # y (20, first after w) fits from step 4 (25 at the dip of step 5); then x (10) and z (6) only at step 6
    assert start["y"] == 4 and start["x"] == 6 and start["z"] == 6
    assert start["w"] == -1                                          # fits nowhere: left out
    assert np.all(used[np.isfinite(room)] <= room[np.isfinite(room)] + 1e-9)
    assert used[0] == 0.0
    # a predecessor is placed first and bounds its successor
    s2, _ = fp.impute(pd.Series({"p1": 4.0, "p2": 8.0}), np.full(5, 20.0), pd.Series({"p1": 3, "p2": 0}),
                      pd.Series({"p1": None, "p2": "p1"}))
    assert s2["p1"] == 3 and s2["p2"] >= 3


def test_capped_pieces_hold_the_cap_and_redistribute():
    farms = pd.DataFrame({"cell": ["big", "small"], "Latitude": [41.0, 41.1], "Longitude": [16.0, 16.1],
                          "MW": [30.0, 2.0], "until": [np.nan, np.nan]})
    grid = pd.DataFrame({"cell": ["grid:a"], "Latitude": [40.0], "Longitude": [16.5], "weight": [1.0]})
    # 31 MW into 32 MW of room: the big farm fills up to its cap and the rest must go to the small one
    pairs = pd.DataFrame({"build": [2010, 2011], "removal": [np.nan, np.nan], "MW": [20.0, 11.0]})
    out = fp.place_capped(pairs, lambda b: farms, lambda b: grid, range(2010, 2013), 5.0, 1.0, wrs.start_months)
    assert out["MW"].sum() == pytest.approx(31.0)
    held = out[out["kind"] == "farm"].groupby("cell")["MW"].sum()
    assert 1.0 - 1e-9 <= held["small"] <= 2.0 + 1e-9 and held["big"] <= 30.0 + 1e-9
    assert out.loc[out["kind"] == "grid", "MW"].sum() == pytest.approx(0.0, abs=1e-9)   # room enough: no grid
    # beyond every cap (32 MW of room): the rest on the grid
    more = pd.DataFrame({"build": [2010], "removal": [np.nan], "MW": [50.0]})
    o2 = fp.place_capped(more, lambda b: farms, lambda b: grid, range(2010, 2013), 5.0, 1.0, wrs.start_months)
    assert o2.loc[o2["kind"] == "farm", "MW"].sum() == pytest.approx(32.0)
    assert o2.loc[o2["kind"] == "grid", "MW"].sum() == pytest.approx(18.0)
    # step 8 (finding 11): beyond every cap with no grid the capacity is not dropped silently
    empty = grid.iloc[:0]
    for g in (lambda b: None, lambda b: empty):
        with pytest.raises(ValueError, match="no grid"):
            fp.place_capped(more, lambda b: farms, g, range(2010, 2013), 5.0, 1.0, wrs.start_months)
    # within the caps the grid is never asked for
    assert fp.place_capped(pairs, lambda b: farms, lambda b: None, range(2010, 2013), 5.0, 1.0,
                           wrs.start_months)["MW"].sum() == pytest.approx(31.0)


def test_cells_take_the_region_of_the_nearest_anchor():
    cells = fp.aggregate_cells([41.01, 41.02, 37.5, 44.4], [16.01, 16.02, 14.0, 8.9], [1.0, 3.0, 2.0, 5.0], 0.25)
    assert len(cells) == 3 and cells["population"].sum() == pytest.approx(11.0)
    rows = pd.DataFrame({"Latitude": [41.0, 37.6], "Longitude": [16.0, 14.0], "State/Province": ["Puglia", "Sicilia"]})
    rc = fp.region_cells(cells, rows, "Italy").set_index("cell")["Region"]
    # the Genova cell has no farm near it: its nearest anchor is Liguria's capital
    assert sorted(rc.tolist()) == sorted([PUGLIA, SICILIA, LIGURIA])


# ------------------------------------------------------------------------------------ wind

def farms(rows: list[dict]) -> pd.DataFrame:
    base = {"Country/Area": "Italy", "Phase Name": "--", "Status": "operating", "Installation Type": "Onshore",
            "Hub height (m)": 80.0, "Rotor diameter (m)": 90.0}
    raw = pd.DataFrame([{**base, **r} for r in rows])
    raw["GEM phase ID"] = [f"G{i:03d}" for i in range(len(raw))]
    raw["Project Name"] = [f"farm {i}" for i in range(len(raw))]
    return fs.standardize(raw, fs.WIND, source="GEM test", numeric=True)


def italy_farms() -> pd.DataFrame:
    return farms([
        {"Capacity (MW)": 30.0, "Start year": 2005, "Latitude": 41.5, "Longitude": 15.5, "State/Province": "Puglia"},
        {"Capacity (MW)": 2.0, "Start year": 2008, "Latitude": 41.0, "Longitude": 16.0, "State/Province": "Foggia"},
        {"Capacity (MW)": 20.0, "Start year": 2006, "Latitude": 37.6, "Longitude": 13.9, "State/Province": "Sicily"},
        # undated, operating: real farms of unknown age
        {"Capacity (MW)": 15.0, "Start year": np.nan, "Latitude": 41.2, "Longitude": 15.9, "State/Province": "Puglia"},
        {"Capacity (MW)": 12.0, "Start year": np.nan, "Latitude": 37.4, "Longitude": 14.2, "State/Province": "Sicilia"},
        {"Capacity (MW)": 500.0, "Start year": np.nan, "Latitude": 37.3, "Longitude": 14.4, "State/Province": "Sicilia"},
        {"Capacity (MW)": 25.0, "Start year": 2010, "Latitude": 40.0, "Longitude": -3.7, "Country/Area": "Spain",
         "State/Province": "Madrid"},
    ])


def official(rows: list[tuple]) -> pd.DataFrame:
    out = []
    for area, year, tot, src in rows:
        out.append({"Country": "Italy", "Area": area, "Year": year, "As of": pd.Timestamp(f"{year}-12-31"),
                    "Onshore (MW)": np.nan, "Offshore (MW)": np.nan, "Total (MW)": tot, "Source": src, "URL": "",
                    "Retrieved": "", "Licence": "", "Note": ""})
    return pd.DataFrame(out, columns=wf.OFFICIAL_COLUMNS)


def italy_official(puglia=(90.0, 120.0), sicilia=(50.0, 80.0), liguria=(0.0, 0.0)) -> pd.DataFrame:
    rows = [("IT", 2008, 80.0, "Terna"), ("IT", 2009, 100.0, "Terna")]
    nat = {}
    for k, y in enumerate((2010, 2012)):
        vals = {PUGLIA: puglia[k], SICILIA: sicilia[k], LIGURIA: liguria[k]}
        nat[y] = sum(vals.values())
        for code in regions.REGIONS["Italy"]:
            rows.append((code, y, vals.get(code, 0.0), "Terna"))
    rows += [("IT", 2010, nat[2010], "Terna"), ("IT", 2011, (nat[2010] + nat[2012]) / 2, "Terna"),
             ("IT", 2012, nat[2012], "Terna")]
    return official(rows)


ENTRY = {"Italy": {"sources": ["Terna"], "first_year": 2008, "last_year": 2012, "quantum_mw": 5.0}}


def wind(placement=ON, off=None, df=None, cells=None):
    return wrs.apply(italy_farms() if df is None else df, italy_official() if off is None else off, ENTRY, CODES,
                     verbose=False, placement=placement, cells=cells)


def totals(df, years=YEARS) -> pd.Series:
    s = wrs.placement_stats(df, "Italy", years)
    return s.set_index(["Year", "Region"])["Total onshore (MW)"]


def test_wind_undated_farms_come_before_estimate_rows():
    out = wind()
    imp = fp.imputed_mask(out)
    rows = out[imp]
    assert set(rows["GEM phase ID"]) == {"G003", "G004"}          # the 500 MW farm fits nowhere
    assert rows["Source"].str.endswith(fp.IMPUTED_NOTE).all()
    assert (pd.to_datetime(rows["Start date"]).dt.strftime("%m-%d") == "07-01").all()
    rep = wrs.get_reports(out)["Italy"]
    left = rep.imputed[rep.imputed["Imputed year"].isna()]
    assert left["MW"].tolist() == [500.0]
    assert np.isnan(out.loc[out["GEM phase ID"] == "G005", "Start year"]).all()   # stays undated, in no fleet
    # each imputed farm starts in the first year from which it fits under A_r(y) for good
    a = rep.added
    for _, r in rep.imputed.dropna(subset=["Imputed year"]).iterrows():
        y = int(r["Imputed year"])
        assert a.loc[y:, r["Region"]].min() >= r["MW"] - 1e-9
        if y > a.index.min():
            assert a.loc[y - 1:, r["Region"]].min() < r["MW"] or y - 1 < a.index.min()
    # estimate rows only for what the imputed farms leave
    syn = rep.synthetic
    it = (out["Country/Area"] == "Italy").to_numpy()
    reg = np.full(len(out), None, dtype=object)
    reg[it] = wrs._country_regions(out[it], "Italy").to_numpy()
    mw = pd.to_numeric(out["Capacity (MW)"]).to_numpy()
    for y in YEARS:
        imp_on = wf.operating_on(out, f"{y}-12-31") & imp
        for code in (PUGLIA, SICILIA):
            got = float(mw[imp_on & (reg == code)].sum())
            assert got + syn.loc[y, code] == pytest.approx(a.loc[y, code], abs=1e-6)


def test_wind_imputed_starts_never_exceed_the_target():
    out = wind()
    s = wrs.placement_stats(out, "Italy", YEARS).set_index(["Year", "Region"])
    tgt = wrs.get_reports(out)["Italy"].targets.set_index(["Year", "Region"])["MW"]
    real = s["Real dated (MW)"] + s["Real imputed (MW)"]
    for key, v in real.items():
        dated = s.loc[key, "Real dated (MW)"]
        assert v <= max(tgt.get(key, np.inf), dated) + 1e-6


def test_wind_totals_unchanged_and_cap_holds():
    step6 = wind(placement={})
    out = wind()
    pd.testing.assert_series_equal(totals(step6), totals(out), check_exact=False, atol=1e-6)
    chk = wrs.farm_check(out, "Italy", YEARS, 2.0)
    assert len(chk) and chk["Within cap"].all()
    # 6b brings the undated farms into the fleet: step 6 counted none of them
    s6 = wrs.placement_stats(step6, "Italy", YEARS)
    assert s6["Real imputed (MW)"].sum() == 0.0
    assert wrs.placement_stats(out, "Italy", YEARS)["Real imputed (MW)"].sum() > 0.0


def test_wind_overflow_goes_to_other_farms_then_to_grid_points():
    # Puglia needs 90 / 120 MW: farms 30 + 2 + 15 (imputed) hold 47 MW of room at most
    out = wind()
    est = out[wrs.estimate_mask(out)]
    pug = est[est[wrs.REGION_COL] == PUGLIA]
    on_farm = ~pug[wrs.LOCATION_COL].str.startswith(fp.GRID_PREFIX)
    held = pug[on_farm & pug["Retired year"].isna()].groupby(wrs.LOCATION_COL)["Capacity (MW)"].sum()
    own = out.set_index("GEM phase ID")["Capacity (MW)"]
    assert (held <= own.reindex(held.index) + 1e-6).all()
    assert pug.loc[~on_farm, "Capacity (MW)"].sum() > 0               # the rest on grid points
    s = wrs.placement_stats(out, "Italy", YEARS).set_index(["Year", "Region"])
    assert s.loc[(2012, PUGLIA), "Synthetic on grid (MW)"] > 0
    assert s.loc[(2012, PUGLIA), "Largest multiplier"] <= 2.0 + 1e-9


def test_wind_grid_points_lie_in_the_region():
    cells = pd.DataFrame({"cell": ["a", "b", "c"], "Latitude": [41.3, 37.5, 44.4], "Longitude": [15.8, 14.1, 8.9],
                          "population": [1.0, 1.0, 1.0]})
    out = wind(off=italy_official(liguria=(10.0, 10.0)), cells={"Italy": cells})
    est = out[wrs.estimate_mask(out)]
    grid = est[est[wrs.LOCATION_COL].str.startswith(fp.GRID_PREFIX)]
    where = dict(zip(grid[wrs.LOCATION_COL], grid[wrs.REGION_COL]))
    assert where.get("grid:a", PUGLIA) == PUGLIA and where.get("grid:c") == LIGURIA
    lig = est[est[wrs.REGION_COL] == LIGURIA]                              # no farm: all on its cell
    assert len(lig) and (lig[wrs.LOCATION_COL] == "grid:c").all()


def test_wind_national_targets_spread_the_overflow_over_the_country_cells():
    # step 7: a country scaled to national targets puts its overflow on the country's cells (Region =
    # the national area), weighted by farm density, not into the farms' own boxes
    entry = {"Italy": {**ENTRY["Italy"], "regional": False}}
    cells = pd.DataFrame({"cell": ["a", "b", "c"], "Latitude": [41.3, 37.5, 44.4], "Longitude": [15.8, 14.1, 8.9],
                          "population": [1.0, 1.0, 1.0]})
    df = italy_farms()
    out = wrs.apply(df, italy_official(), entry, CODES, verbose=False, placement=ON, cells={"Italy": cells})
    est = out[wrs.estimate_mask(out)]
    grid = est[est[wrs.LOCATION_COL].str.startswith(fp.GRID_PREFIX)]
    assert len(grid) and set(grid[wrs.LOCATION_COL]) <= {"grid:a", "grid:b", "grid:c"}
    assert (est[wrs.REGION_COL] == "IT").all()
    it = (out["Country/Area"] == "Italy").to_numpy()
    for y, n in ((2010, 140.0), (2012, 200.0)):
        on = wf.operating_on(out, f"{y}-12-31") & it
        assert float(pd.to_numeric(out.loc[on, "Capacity (MW)"]).sum()) == pytest.approx(n, abs=1e-6)
    # the cells helper: national -> every cell with the area; regional -> by region; none -> empty
    spec = wrs.spec_from_config("Italy", entry["Italy"], CODES)
    nat = wrs.national_or_region_cells(cells, df, spec, regional=False)
    assert (nat["Region"] == "IT").all() and len(nat) == 3
    reg = wrs.national_or_region_cells(cells, df[df["Country/Area"] == "Italy"], spec, regional=True)
    assert set(reg["Region"]) <= set(regions.REGIONS["Italy"])
    assert wrs.national_or_region_cells(None, df, spec, regional=False).empty


def test_wind_other_countries_and_unconfigured_placement_untouched():
    df = italy_farms()
    out = wind(df=df)
    sp_b = df[df["Country/Area"] == "Spain"].reset_index(drop=True)
    sp_a = out[out["Country/Area"] == "Spain"].reset_index(drop=True)
    pd.testing.assert_frame_equal(sp_a[sp_b.columns], sp_b, check_dtype=False)
    assert not fp.imputed_mask(out[out["Country/Area"] == "Spain"]).any()
    # without a placement entry the step-6 rows are produced (undated farms as locations, none imputed)
    step6 = wind(placement={})
    assert fp.IMPUTED_COL not in step6.columns
    with pytest.raises(ValueError):
        wrs.apply(df, italy_official(), ENTRY, CODES, verbose=False, placement={"Spain": {}})


# ------------------------------------------------------------------------------------ PV

def pv_rows(rows):
    base = {"Project Name": "p", "Phase Name": "--", "Technology Type": "PV", "Status": "operating",
            "Retired year": np.nan, "Capacity Rating": "MWac", "Country/Area": "Italy", "Other IDs (unit/phase)": np.nan}
    raw = pd.DataFrame([{**base, **r} for r in rows])
    raw["GEM phase ID"] = [f"G{i:03d}" for i in range(len(raw))]
    return fs.standardize(raw, fs.PV, source="GEM test")


def pv_fleet():
    return pv_rows([
        {"Capacity (MW)": 10.0, "Start year": 2012, "Latitude": 41.0, "Longitude": 16.0, "State/Province": "Puglia"},
        {"Capacity (MW)": 40.0, "Start year": np.nan, "Latitude": 41.2, "Longitude": 16.2, "State/Province": "Puglia"},
        {"Capacity (MW)": 30.0, "Start year": 2012, "Latitude": 37.5, "Longitude": 14.0, "State/Province": "Sicilia"},
        {"Capacity (MW)": 5.0, "Start year": np.nan, "Latitude": 37.6, "Longitude": 14.1, "State/Province": "Sicilia"},
        {"Capacity (MW)": 40.0, "Start year": 2013, "Latitude": 40.0, "Longitude": 17.0, "State/Province": "Puglia",
         "Other IDs (unit/phase)": "TZ: 77"},
        # a like-for-like country (not placed)
        {"Capacity (MW)": 10.0, "Start year": 2015, "Latitude": 38.0, "Longitude": 23.7, "Country/Area": "Greece"},
        {"Capacity (MW)": 5.0, "Start year": 2016, "Latitude": 38.1, "Longitude": 23.8, "Country/Area": "Greece",
         "Other IDs (unit/phase)": "TZ: 9"},
    ])


PV_TARGETS = pd.DataFrame({"Country": "Italy", "Region": "Italy", "Date": pd.to_datetime(["2014-12-31", "2025-12-31"]),
                           "MW": [150.0, 340.0], "Rating": "MWac", "Source": "test"})
PV_CELLS = {"Italy": pd.DataFrame({"cell": ["pa", "pb", "si"], "Latitude": [41.1, 40.6, 37.55],
                                   "Longitude": [16.1, 17.2, 14.05], "population": [3.0, 1.0, 2.0]})}


def pv(placement=ON, cells=PV_CELLS):
    return prs.apply(pv_fleet(), PV_TARGETS, lambda c: ("operating",), verbose=False, placement=placement, cells=cells)


def pv_totals(df, years=range(2012, 2026)):
    s = prs.placement_stats(df, "Italy", ("operating",), years)
    return s.set_index(["Year", "Region"])["Total (MWac-eq)"]


def test_pv_undated_rows_are_imputed_under_the_target():
    out = pv()
    sc = prs.get_scaling(out)
    imp = fp.imputed_mask(out)
    assert set(out.loc[imp, "GEM phase ID"]) == {"G001", "G003"}
    assert sc.imputed["Imputed month"].notna().all()
    assert out.loc[imp, "Source"].str.endswith(fp.IMPUTED_NOTE).all()
    t = sc.regions
    # real rows (dated + imputed) never above the target in any month with a target
    ok = t["Target (MW)"].notna()
    assert (t.loc[ok, "Weights (MW)"] <= t.loc[ok, "Target (MW)"] + 1e-6).all()
    # the imputed row starts in the first month from which it fits for good
    pug = t[t["Region"] == PUGLIA].reset_index(drop=True)
    m0 = pug.index[pug["Imputed (MW)"] > 0][0]
    room = pug["Target (MW)"] - (pug["Weights (MW)"] - pug["Imputed (MW)"])
    assert room.iloc[m0:].min() >= 40.0 - 1e-9 and not room.iloc[m0 - 1] >= 40.0   # NaN: no target yet


def test_pv_totals_unchanged_cap_holds_and_overflow_on_the_grid():
    step6 = pv(placement={})
    out = pv()
    pd.testing.assert_series_equal(pv_totals(step6), pv_totals(out), check_exact=False, atol=1e-6)
    for d in (step6, out):
        p = d[d["Country/Area"] == "Italy"]
        in25 = wf.in_pv_fleet_2025(p, ("operating",))
        assert float((prs.capacity(p) * prs.multiplier_2025(p))[in25].sum()) == pytest.approx(340.0)
    chk = prs.farm_check(out, "Italy", ("operating",), 2.0)
    assert len(chk) == 4 and chk["Within cap"].all()
    assert not prs.farm_check(step6, "Italy", ("operating",), 2.0)["Within cap"].all()
    # 2025: Puglia's target 340 x 50 / 85 = 200 MW against 50 MW of farms: 100 at them, 100 on the grid
    s = prs.placement_stats(out, "Italy", ("operating",), [2025]).set_index("Region")
    assert s.loc[PUGLIA, "Largest multiplier"] == pytest.approx(2.0)
    assert s.loc[PUGLIA, "Carriers (MWac-eq)"] == pytest.approx(200.0 - 100.0)
    grid = out[out["GEM phase ID"].astype(str).str.startswith(prs.CARRIER_PREFIX + "grid:")]
    assert set(grid[prs.REGION_COL]) == {PUGLIA, SICILIA}
    # Puglia's grid points are its own cells, weighted by population (3 : 1)
    pg = grid[grid[prs.REGION_COL] == PUGLIA]
    m = prs.multiplier(pg, 2025, 12)
    share = (prs.capacity(pg) * m) / (prs.capacity(pg) * m).sum()
    assert sorted(np.round(share, 6)) == [0.25, 0.75]


def test_pv_unconfigured_countries_untouched():
    a, b = pv(placement={}), pv()
    for d in (a, b):
        assert prs.get_scaling(d).countries.set_index("Country").loc["Greece", "Case"] == prs.LIKE_FOR_LIKE
    ga, gb = a[a["Country/Area"] == "Greece"], b[b["Country/Area"] == "Greece"]
    cols = ga.columns.drop(fp.IMPUTED_COL, errors="ignore")
    pd.testing.assert_frame_equal(ga.reset_index(drop=True)[cols], gb.reset_index(drop=True)[cols], check_dtype=False)
    for y in (2016, 2025):
        assert prs.multiplier(ga, y, 12, prs.get_scaling(a)) == pytest.approx(prs.multiplier(gb, y, 12, prs.get_scaling(b)))
    assert not fp.imputed_mask(gb).any()
