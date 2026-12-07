"""Step 6: wind capacity missing from the farm list, added as CERFRES estimate rows at existing farms
(wind_regional_scaling.py), on synthetic data."""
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
import fleet_sources as fs
import regions
import wind_fleet as wf
import wind_regional_scaling as wrs

CODES = {"Italy": "IT", "Spain": "ES"}
PUGLIA, SICILIA, LIGURIA = "IT-75", "IT-82", "IT-42"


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
        {"Capacity (MW)": 10.0, "Start year": 2008, "Latitude": 41.0, "Longitude": 16.0, "State/Province": "Foggia"},
        {"Capacity (MW)": 20.0, "Start year": 2006, "Latitude": 37.6, "Longitude": 13.9, "State/Province": "Sicily"},
        # undated, operating: a real farm of unknown age (in no fleet), a candidate location
        {"Capacity (MW)": 15.0, "Start year": np.nan, "Latitude": 37.4, "Longitude": 14.2, "State/Province": "Sicilia"},
        {"Capacity (MW)": 25.0, "Start year": 2010, "Latitude": 40.0, "Longitude": -3.7, "Country/Area": "Spain",
         "State/Province": "Madrid"},
    ])


def official(rows: list[tuple]) -> pd.DataFrame:
    """(area, year, total, source[, onshore, offshore]) -> official table rows, As of 31 December."""
    out = []
    for r in rows:
        area, year, tot, src = r[:4]
        on, off = (r[4], r[5]) if len(r) > 4 else (np.nan, np.nan)
        out.append({"Country": "Italy" if area.startswith("IT") else "Spain", "Area": area, "Year": year,
                    "As of": pd.Timestamp(f"{year}-12-31"), "Onshore (MW)": on, "Offshore (MW)": off,
                    "Total (MW)": tot, "Source": src, "URL": "", "Retrieved": "", "Licence": "", "Note": ""})
    return pd.DataFrame(out, columns=wf.OFFICIAL_COLUMNS)


def italy_official(extra: list[tuple] = ()) -> pd.DataFrame:
    """National 2008-2012 (Terna), regional 2010 and 2012 (Puglia, Sicilia; the rest 0)."""
    rows = [("IT", 2008, 80.0, "Terna"), ("IT", 2009, 100.0, "Terna"), ("IT", 2010, 140.0, "Terna"),
            ("IT", 2011, 150.0, "Terna"), ("IT", 2012, 200.0, "Terna")]
    for y, p, s in ((2010, 90.0, 50.0), (2012, 120.0, 80.0)):
        for code in regions.REGIONS["Italy"]:
            rows.append((code, y, {PUGLIA: p, SICILIA: s}.get(code, 0.0), "Terna"))
    return official(rows + list(extra))


ENTRY = {"Italy": {"sources": ["Terna"], "first_year": 2008, "last_year": 2012, "quantum_mw": 5.0}}


def scaled(df=None, off=None, entry=ENTRY):
    df = italy_farms() if df is None else df
    off = italy_official() if off is None else off
    return wrs.apply(df, off, entry, CODES, verbose=False)


def year_end(df, mask, year):
    on = wf.operating_on(df, f"{year}-12-31") & mask
    return float(pd.to_numeric(df.loc[on, "Capacity (MW)"]).sum())


def region_mask(df, code):
    est = wrs.estimate_mask(df)
    reg = pd.Series(None, index=df.index, dtype=object)
    reg[~est] = regions.assign(df[~est & (df["Country/Area"] == "Italy").to_numpy()], "Italy")
    reg[est] = df.loc[est, wrs.REGION_COL]
    return (reg == code).to_numpy()


# ------------------------------------------------------------------------------------ the method

def test_regions_map_names_provinces_and_nearest():
    df = italy_farms()
    reg = regions.assign(df[df["Country/Area"] == "Italy"], "Italy").tolist()
    assert reg == [PUGLIA, PUGLIA, SICILIA, SICILIA]
    assert regions.code_for("Italy", "Valle d'Aosta") == "IT-23" and regions.code_for("Italy", "Apulia") == PUGLIA
    # A row without a mapped name takes the nearest mapped row's region.
    x = farms([{"Capacity (MW)": 1.0, "Start year": 2005, "Latitude": 41.4, "Longitude": 15.6, "State/Province": "?"},
               {"Capacity (MW)": 1.0, "Start year": 2005, "Latitude": 37.5, "Longitude": 14.0, "State/Province": "Sicilia"},
               {"Capacity (MW)": 1.0, "Start year": 2005, "Latitude": 41.5, "Longitude": 15.5, "State/Province": "Puglia"}])
    assert regions.assign(x, "Italy").tolist() == [PUGLIA, SICILIA, PUGLIA]


def test_scaled_fleet_follows_the_regional_and_national_targets():
    out = scaled()
    it = (out["Country/Area"] == "Italy").to_numpy()
    rep = wrs.get_reports(out)["Italy"]
    assert rep.regional
    for year, n in ((2008, 80.0), (2009, 100.0), (2010, 140.0), (2011, 150.0), (2012, 200.0)):
        assert year_end(out, it, year) == pytest.approx(n, abs=1e-6)
    # Regional years: each region reaches its official value.
    assert year_end(out, region_mask(out, PUGLIA), 2010) == pytest.approx(90.0, abs=1e-6)
    assert year_end(out, region_mask(out, SICILIA), 2012) == pytest.approx(80.0, abs=1e-6)
    # National-only years are shared by the shares of the nearest regional year (2011: 2012, the later on ties).
    t = rep.targets[rep.targets["Year"] == 2011].set_index("Region")
    assert t.loc[PUGLIA, "MW"] == pytest.approx(150.0 * 120.0 / 200.0)
    assert t.loc[PUGLIA, "Kind"] == wrs.KIND_SHARED


def test_estimate_rows_sit_at_existing_farms_of_their_region():
    out = scaled()
    est = out[wrs.estimate_mask(out)]
    assert len(est) > 0
    farms_xy = {(round(a, 6), round(b, 6)): r for a, b, r in zip(
        out.loc[~wrs.estimate_mask(out), "Latitude"], out.loc[~wrs.estimate_mask(out), "Longitude"],
        regions.assign(out[~wrs.estimate_mask(out)], "Italy"))}
    for _, r in est.iterrows():
        assert farms_xy[(round(r["Latitude"], 6), round(r["Longitude"], 6))] == r[wrs.REGION_COL]
    # The undated Sicilian farm (in no fleet) is a candidate location too.
    assert ((est["Latitude"] == 37.4) & (est["Longitude"] == 14.2)).any()


def test_estimate_rows_are_flagged_and_never_published_as_farms():
    out = scaled()
    est = wrs.estimate_mask(out)
    rows = out[est]
    assert rows[wrs.ESTIMATE_COL].all() and not out.loc[~est, wrs.ESTIMATE_COL].any()
    assert rows["GEM phase ID"].str.startswith("WSCALE_IT:").all()
    assert (rows["Source"] == "CERFRES estimate (wind regional scaling to Terna)").all()
    assert rows["Project Name"].str.startswith(wrs.PROJECT).all()
    assert out["GEM phase ID"].is_unique and isinstance(out.index, pd.RangeIndex)
    pub = fs.published_farm_table(out)
    assert not pub["GEM phase ID"].astype(str).str.startswith("WSCALE_").any()
    agg = pub[pub["Project Name"].astype(str).str.contains("CERFRES estimate")]
    assert len(agg) >= 1
    assert agg["Capacity (MW)"].sum() == pytest.approx(rows["Capacity (MW)"].sum())


def test_never_more_than_the_target_and_none_where_the_farms_exceed_it():
    # Sicilia's farms (20 MW from 2006) exceed its 2010 value of 15: nothing is added there in 2010.
    off = italy_official()
    off.loc[(off["Area"] == SICILIA) & (off["Year"] == 2010), "Total (MW)"] = 15.0
    off.loc[(off["Area"] == "IT") & (off["Year"] == 2010), "Total (MW)"] = 105.0
    out = scaled(off=off)
    rep = wrs.get_reports(out)["Italy"]
    assert rep.added.loc[2010, SICILIA] == pytest.approx(0.0)
    it = (out["Country/Area"] == "Italy").to_numpy()
    fl = rep.fleet.reindex(columns=rep.added.columns).fillna(0.0)
    tp = rep.targets.pivot_table(index="Year", columns="Region", values="MW")
    over = (fl + rep.added).reindex(tp.index) - tp
    assert float(over[rep.added.reindex(tp.index) > 1e-9].max().max()) <= 1e-6
    for y in range(2008, 2013):
        n = float(off.loc[(off["Area"] == "IT") & (off["Year"] == y), "Total (MW)"].iloc[0])
        assert year_end(out, it, y) <= max(n, rep.fleet.loc[y].sum()) + 1e-6


def test_off_when_not_configured_and_other_countries_untouched():
    df = italy_farms()
    assert wrs.apply(df, italy_official(), {}, CODES) is df
    assert wrs.apply(df, italy_official(), None, CODES) is df
    out = scaled(df)
    sp_before = df[df["Country/Area"] == "Spain"].reset_index(drop=True)
    sp_after = out[out["Country/Area"] == "Spain"].reset_index(drop=True)
    pd.testing.assert_frame_equal(sp_after[sp_before.columns], sp_before, check_dtype=False)


def test_country_without_a_target_gets_nothing():
    out = wrs.apply(italy_farms(), italy_official(), {"Spain": {"sources": ["REE"]}}, CODES, verbose=False)
    assert not wrs.estimate_mask(out).any()
    assert "no official value" in wrs.get_reports(out)["Spain"].note
    assert isinstance(out.index, pd.RangeIndex)


def test_national_only_country_is_one_region():
    entry = {"Italy": {**ENTRY["Italy"], "regional": False}}
    out = scaled(entry=entry)
    rep = wrs.get_reports(out)["Italy"]
    assert not rep.regional and set(rep.targets["Region"]) == {"IT"}
    it = (out["Country/Area"] == "Italy").to_numpy()
    assert year_end(out, it, 2012) == pytest.approx(200.0, abs=1e-6)


def test_listed_offshore_is_taken_off_a_total_without_split():
    df = pd.concat([italy_farms(), farms([{"Capacity (MW)": 30.0, "Start year": 2009, "Latitude": 40.4,
                                           "Longitude": 17.2, "State/Province": "Taranto",
                                           "Installation Type": "Offshore hard mount"}]).assign(**{"GEM phase ID": "OFF1"})],
                   ignore_index=True)
    out = scaled(df)
    it = (out["Country/Area"] == "Italy").to_numpy()
    # Totals (on + offshore) still match: the offshore farm is not added again as onshore.
    for year, n in ((2010, 140.0), (2012, 200.0)):
        assert year_end(out, it, year) == pytest.approx(n, abs=1e-6)
    rep = wrs.get_reports(out)["Italy"]
    t = rep.targets[(rep.targets["Year"] == 2010)].set_index("Region")
    assert t.loc[PUGLIA, "MW"] == pytest.approx(90.0 - 30.0)
    # A source with an on/offshore split is taken as it is.
    off = italy_official([("IT", 2013, 230.0, "Terna", 200.0, 30.0)])
    s = wrs.series(off, "IT", ["Terna"], 2000, 2025).set_index("Year")
    assert s.loc[2013, "MW"] == 200.0 and s.loc[2013, "Split"] and not s.loc[2012, "Split"]


def test_unpublished_region_gets_what_the_national_value_leaves():
    off = italy_official()
    drop = (off["Area"] == LIGURIA) & (off["Year"] == 2012)
    off = off[~drop]
    off.loc[(off["Area"] == "IT") & (off["Year"] == 2012), "Total (MW)"] = 210.0
    rep = wrs.get_reports(scaled(off=off))["Italy"]
    t = rep.targets[rep.targets["Year"] == 2012].set_index("Region")
    assert t.loc[LIGURIA, "MW"] == pytest.approx(10.0) and t.loc[LIGURIA, "Kind"] == wrs.KIND_RESIDUAL
    # Too many regions missing: the year is national only.
    many = italy_official()
    many = many[~(many["Area"].isin(["IT-21", "IT-23", "IT-25", "IT-32"]) & (many["Year"] == 2012))]
    rep = wrs.get_reports(scaled(off=many))["Italy"]
    assert (rep.targets.loc[rep.targets["Year"] == 2012, "Kind"] == wrs.KIND_SHARED).all()


def test_region_without_farms_uses_its_capital():
    off = italy_official()
    off.loc[(off["Area"] == LIGURIA) & (off["Year"] == 2012), "Total (MW)"] = 10.0
    off.loc[(off["Area"] == "IT") & (off["Year"] == 2012), "Total (MW)"] = 210.0
    out = scaled(off=off)
    lig = out[wrs.estimate_mask(out) & (out[wrs.REGION_COL] == LIGURIA).to_numpy()]
    assert len(lig) and (lig["Wind scaling location"] == f"{wrs.CAPITAL_CELL}:{LIGURIA}").all()
    assert (lig["Latitude"] == regions.CAPITALS[LIGURIA][0]).all()


def test_cohorts_build_increases_and_remove_the_oldest_first():
    a = pd.Series([10.0, 25.0, 20.0, 5.0, 5.0], index=range(2010, 2015))
    c = wrs.cohorts(a)
    built = c.groupby("build")["MW"].sum()
    assert built[2010] == pytest.approx(10.0) and built[2011] == pytest.approx(15.0)
    removed = c.dropna(subset=["removal"])
    assert removed["MW"].sum() == pytest.approx(20.0)
    # 2012 removes 5 MW of the 2010 cohort, 2013 the other 5 and 10 of 2011's.
    r = removed.set_index(["build", "removal"])["MW"]
    assert r[(2010, 2012)] == pytest.approx(5.0) and r[(2010, 2013)] == pytest.approx(5.0)
    assert r[(2011, 2013)] == pytest.approx(10.0)


def test_spec_from_config_validates():
    with pytest.raises(ValueError):
        wrs.spec_from_config("Italy", {}, CODES)
    with pytest.raises(ValueError):
        wrs.spec_from_config("Italy", {"sources": ["Terna"], "colour": "red"}, CODES)
    spec = wrs.spec_from_config("Italy", {"sources": ["Terna"]}, CODES)
    assert spec.area == "IT" and spec.id_prefix == "WSCALE_IT:" and spec.max_missing == 3


def test_config_step7_countries():
    scaled = set(config.WIND_REGIONAL_SCALING)
    codes = {c: c[:2].upper() for c in scaled}                     # any code: the spec needs one
    assert {"Italy", "Spain", "Poland", "Belgium", "Lithuania", "Austria", "Ireland", "Netherlands"} <= scaled
    # countries with an open per-plant register patch or replace GEM instead; Ukraine is left out
    assert not scaled & {"Germany", "France", "United Kingdom", "Sweden", "Denmark", "Norway", "Romania", "Ukraine"}
    spec = wrs.spec_from_config("Italy", config.WIND_REGIONAL_SCALING["Italy"], codes)
    assert spec.sources[0] == "Terna" and spec.regional
    es = wrs.spec_from_config("Spain", config.WIND_REGIONAL_SCALING["Spain"], CODES)
    assert es.regional and es.sources[0] == "REE REData" and es.area == "ES"
    for c, e in config.WIND_REGIONAL_SCALING.items():
        s = wrs.spec_from_config(c, e, codes)
        assert "ENTSO-E NGC" not in s.sources                    # not redistributable: never a target
        assert s.regional == (c in ("Italy", "Spain"))


def test_spain_regions_are_the_communities_of_ree():
    assert len(regions.REGIONS["Spain"]) == 19 and set(regions.REGIONS["Spain"]) <= set(regions.CAPITALS)
    assert regions.code_for("Spain", "Castilla y León") == "ES-CL"
    assert regions.code_for("Spain", "Castile and Leon") == "ES-CL"
    assert regions.code_for("Spain", None, "Zaragoza") == "ES-AR"        # a province in Major area
    assert regions.code_for("Spain", "Madrid") == "ES-MD" and regions.code_for("Spain", "A Coruña") == "ES-GA"
    import fleet_es

    for name in set(fleet_es.COMMUNITIES.values()):
        assert regions.code_for("Spain", name) in regions.REGIONS["Spain"]
    x = farms([{"Capacity (MW)": 1.0, "Start year": 2005, "Latitude": 42.0, "Longitude": -1.0, "State/Province": "Aragón",
                "Country/Area": "Spain"},
               {"Capacity (MW)": 1.0, "Start year": 2005, "Latitude": 42.1, "Longitude": -1.1, "State/Province": "?",
                "Country/Area": "Spain"}])
    assert regions.assign(x, "Spain").tolist() == ["ES-AR", "ES-AR"]
    # Spain's regional wind targets: REE's community rows (Area ES-xx) in the official table
    off = pd.DataFrame([{"Country": "Spain", "Area": a, "Year": 2025, "As of": pd.Timestamp("2025-12-31"),
                         "Onshore (MW)": np.nan, "Offshore (MW)": np.nan, "Total (MW)": v, "Source": "REE REData",
                         "URL": "", "Retrieved": "", "Licence": "", "Note": ""}
                        for a, v in [("ES", 100.0)] + [(c, 100.0 / 19) for c in regions.REGIONS["Spain"]]],
                       columns=wf.OFFICIAL_COLUMNS)
    spec = wrs.spec_from_config("Spain", {"sources": ["REE REData"], "regional": True}, CODES)
    tgt, nat = wrs.targets(off, spec)
    assert set(tgt["Region"]) == set(regions.REGIONS["Spain"]) and nat["MW"].tolist() == [100.0]


def test_national_series_ignores_regional_rows():
    off = italy_official()
    s = wrs.series(off, "IT", ["Terna"], 2000, 2025)
    assert s.set_index("Year").loc[2012, "MW"] == 200.0
    import pv_distributed as pvd

    pv = italy_official()
    ye = pvd.official_year_ends(pv, "IT", ["Terna"])
    assert dict(zip(ye["Year"], ye["MW"]))[2010] == 140.0


def test_register_additions_shrink_the_estimate_rows():
    """Step 7b: a register farm GEM lacks (wind_fleet additions) replaces estimate capacity of its
    region one for one; the totals stay on the targets."""
    add = pd.DataFrame([{"ID": "REG:1", "Project": "register farm", "Country": "Italy", "State/Province": "Puglia",
                         "Capacity (MW)": "20", "Start date": "2009", "End date": "", "Latitude": "41.3",
                         "Longitude": "15.8", "Installation Type": "Onshore", "Number of turbines": "",
                         "Turbine model": "", "Source": "test register", "Note": ""}], columns=wf.ADDITION_COLUMNS)
    rows = fs.standardize(wf.addition_rows(add), fs.WIND, numeric=True)
    base = italy_farms()
    before, after = scaled(base), scaled(pd.concat([base, rows], ignore_index=True))
    it_b, it_a = (before["Country/Area"] == "Italy").to_numpy(), (after["Country/Area"] == "Italy").to_numpy()

    def est(df, code, year):
        return year_end(df, region_mask(df, code) & wrs.estimate_mask(df), year)

    for year in (2010, 2012):
        assert est(after, PUGLIA, year) == pytest.approx(est(before, PUGLIA, year) - 20.0, abs=1e-6)
        assert est(after, SICILIA, year) == pytest.approx(est(before, SICILIA, year), abs=1e-6)
        assert year_end(after, it_a, year) == pytest.approx(year_end(before, it_b, year), abs=1e-6)
    assert est(before, PUGLIA, 2010) == pytest.approx(50.0) and est(after, PUGLIA, 2010) == pytest.approx(30.0)
    stats = wrs.placement_stats(after, "Italy", [2010]).set_index("Region")
    assert stats.loc[PUGLIA, "Real dated (MW)"] == pytest.approx(60.0)       # 30 + 10 + the register's 20


# ------------------------------------------------------------------ step 8: a target that falls at a source change

def test_target_that_falls_at_a_source_change_warns():
    """Croatia, before step 8: Eurostat 2024 1 303 MW, then HOPS 2025 normal operation only, 1 237 MW."""
    spec = wrs.WindScalingSpec(country="Spain", area="ES", sources=("HOPS", "Eurostat"), regional=False,
                               first_year=2023, last_year=2025)
    off = official([("ES", 2023, 1200.0, "Eurostat"), ("ES", 2024, 1303.2, "Eurostat"),
                    ("ES", 2025, 1237.15, "HOPS")])
    falls = wrs.source_change_falls(off, "ES", spec.sources, 2023, 2025)
    assert falls["Year"].tolist() == [2025] and falls["Change"].iloc[0] == pytest.approx(1237.15 / 1303.2 - 1)
    with pytest.warns(wrs.TargetFallWarning, match="falls -5.1%"):
        wrs.targets(off, spec)
    # normal plus trial operation (1 314.15 MW): no warning; nor a fall within one source, or within 2 %
    ok = official([("ES", 2023, 1200.0, "Eurostat"), ("ES", 2024, 1303.2, "Eurostat"), ("ES", 2025, 1314.15, "HOPS")])
    small = official([("ES", 2023, 1200.0, "Eurostat"), ("ES", 2024, 1303.2, "Eurostat"), ("ES", 2025, 1290.0, "HOPS")])
    same = official([("ES", 2023, 1200.0, "Eurostat"), ("ES", 2024, 1303.2, "Eurostat"),
                     ("ES", 2025, 1100.0, "Eurostat")])
    for o in (ok, small, same):
        assert wrs.source_change_falls(o, "ES", spec.sources, 2023, 2025).empty
    # the total is compared, so a split source followed by a total-only source is not a fall
    split = official([("ES", 2024, 1300.0, "Eurostat", 1300.0, 0.0), ("ES", 2025, np.nan, "HOPS", 1310.0, np.nan)])
    assert wrs.source_change_falls(split, "ES", spec.sources, 2024, 2025).empty


def test_configured_wind_targets_do_not_fall_at_a_source_change():
    off = wf.read_official(config.OFFICIAL_WIND_CAPACITY_CSV)
    codes = {"Croatia": "HR", "Latvia": "LV"}
    for country, code in codes.items():
        spec = wrs.spec_from_config(country, config.WIND_REGIONAL_SCALING[country], codes)
        assert wrs.source_change_falls(off, code, spec.sources, spec.first_year, spec.last_year).empty, country
