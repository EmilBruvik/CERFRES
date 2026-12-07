"""The standard farm table and the per-country source switch (fleet_sources.py)."""
from __future__ import annotations

import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import config
import fleet_sources as fs
import wind_fleet as wf


def gem_table() -> pd.DataFrame:
    """A small GEM-like wind table with an extra place-name column."""
    rows = [
        # country, project, MW, status, start, type, id
        ("Germany", "on A", 10.0, "operating", 2010, "Onshore", "G1"),
        ("Germany", "on B", 20.0, "operating", 2015, "Onshore", "G2"),
        ("Germany", "off C", 300.0, "operating", 2018, "Offshore hard mount", "G3"),
        ("Germany", "unknown D", 5.0, "operating", 2012, "Unknown", "G4"),
        ("Austria", "on E", 40.0, "operating", 2014, "Onshore", "G5"),
        ("Denmark", "off F", 400.0, "operating", 2003, "Offshore floating", "G6"),
    ]
    df = pd.DataFrame(rows, columns=["Country/Area", "Project Name", "Capacity (MW)", "Status", "Start year",
                                     "Installation Type", "GEM phase ID"])
    return df.assign(**{"Phase Name": "--", "Retired year": np.nan, "Latitude": 50.0, "Longitude": 10.0,
                        "City": "x"})


def register_rows(country: str) -> pd.DataFrame:
    """A fake register: two onshore farms with dates and turbine data."""
    return pd.DataFrame({
        "Country/Area": [country, country],
        "Project Name": ["reg 1", "reg 2"],
        "Phase Name": ["--", "--"],
        "Capacity (MW)": ["12.5", 30.0],  # strings are converted for register rows
        "Status": ["operating", "retired"],
        "Start date": ["2011-05-17", "2001-02-01"],
        "End date": [None, "2019-06-30"],
        "Latitude": [51.0, 52.0], "Longitude": [9.0, 8.0],
        "Installation Type": ["Onshore", "Onshore"],
        "GEM phase ID": ["FAKE:1", "FAKE:2"],
        "Source ID": ["1", "2"],
        "Hub height (m)": [100.0, 60.0], "Rotor diameter (m)": [90.0, 44.0],
        "Turbine model": ["T1", "T2"], "Number of turbines": [5, 20],
    })


def fake_source(covers=frozenset({fs.ONSHORE}), loader=register_rows, prefix="FAKE:") -> dict:
    registry: dict = {}
    fs.register(fs.FleetSource("fake", fs.WIND, loader, prefix, "Fake 2026-12-05", covers), registry)
    return registry


def test_standardize_gem_keeps_rows_and_adds_columns():
    gem = gem_table()
    out = fs.standardize(gem, fs.WIND, source="GEM 2026-02")
    assert list(out.columns[: len(gem.columns)]) == list(gem.columns)
    pd.testing.assert_frame_equal(out[gem.columns], gem)
    assert set(fs.WIND_COLUMNS) <= set(out.columns)
    assert (out["Source"] == "GEM 2026-02").all()
    assert (out["Source ID"] == out["GEM phase ID"]).all()
    assert out["Start date"].isna().all() and str(out["Start date"].dtype).startswith("datetime64")


def test_standardize_fills_years_from_dates_and_pv_capacity():
    reg = fs.standardize(register_rows("Germany"), fs.WIND, source="Fake", numeric=True)
    assert reg["Start year"].tolist() == [2011.0, 2001.0]
    assert reg["Retired year"].isna().tolist() == [True, False] and reg["Retired year"].iloc[1] == 2019.0
    assert reg["Capacity (MW)"].tolist() == [12.5, 30.0]
    pv = fs.standardize(pd.DataFrame({
        "Country/Area": ["Germany"] * 3, "Capacity (MW)": [np.nan, np.nan, 7.0],
        "Capacity (MWac)": [4.0, np.nan, np.nan], "Capacity (MWp)": [5.0, 6.0, np.nan],
        "Capacity Rating": [np.nan, np.nan, "unknown"], "GEM phase ID": ["P:1", "P:2", "P:3"],
    }), fs.PV, numeric=True)
    assert pv["Capacity (MW)"].tolist() == [4.0, 6.0, 7.0]
    assert pv["Capacity Rating"].tolist() == ["MWac", "MWp/dc", "unknown"]
    assert "Hub height (m)" not in fs.PV_COLUMNS and "Capacity Rating" in fs.PV_COLUMNS


def test_gem_source_label():
    assert fs.gem_source_label(config.WIND_TRACKER_CSV) == "GEM 2026-02"
    assert fs.gem_source_label("Global-Solar-Power-Tracker-February-2026-Distributed.csv") == "GEM 2026-02"
    assert fs.gem_source_label("something.csv") == "GEM"


def test_replacement_keeps_uncovered_types():
    gem = fs.standardize(gem_table(), fs.WIND, source="GEM 2026-02")
    out = fs.apply_fleet_sources(gem, {"Germany": "fake"}, fs.WIND, fake_source(), verbose=False)
    de = out[out["Country/Area"] == "Germany"]
    # Onshore GEM rows (including "Unknown", which counts as onshore) are replaced; offshore stays.
    assert set(de["GEM phase ID"]) == {"G3", "FAKE:1", "FAKE:2"}
    assert set(out.loc[out["Country/Area"] != "Germany", "GEM phase ID"]) == {"G5", "G6"}
    assert out["GEM phase ID"].is_unique and out.index.equals(pd.RangeIndex(len(out)))
    reg = out.set_index("GEM phase ID").loc["FAKE:2"]
    assert reg["Source"] == "Fake 2026-12-05" and reg["Source ID"] == "2" and reg["Turbine model"] == "T2"
    # The register's retired farm counts before its end date.
    assert "FAKE:2" in set(out["GEM phase ID"][wf.in_operation(out, 2019, 6)])
    assert "FAKE:2" not in set(out["GEM phase ID"][wf.in_operation(out, 2019, 7)])


def test_replacement_of_all_types():
    gem = fs.standardize(gem_table(), fs.WIND)
    out = fs.apply_fleet_sources(gem, {"Germany": "fake"}, fs.WIND, fake_source(covers=None), verbose=False)
    assert set(out.loc[out["Country/Area"] == "Germany", "GEM phase ID"]) == {"FAKE:1", "FAKE:2"}


def test_gem_or_empty_sources_change_nothing():
    gem = fs.standardize(gem_table(), fs.WIND)
    assert fs.apply_fleet_sources(gem, {}, fs.WIND, fake_source()) is gem
    assert fs.apply_fleet_sources(gem, {"Germany": "GEM"}, fs.WIND, fake_source()) is gem
    assert fs.apply_fleet_sources(gem, None, fs.WIND, {}) is gem


def test_source_errors():
    gem = fs.standardize(gem_table(), fs.WIND)
    with pytest.raises(ValueError, match="not registered"):
        fs.apply_fleet_sources(gem, {"Germany": "nope"}, fs.WIND, fake_source())
    # Duplicated IDs across sources.
    dup = fake_source(loader=lambda c: register_rows(c).assign(**{"GEM phase ID": ["FAKE:1", "FAKE:1"]}))
    with pytest.raises(ValueError, match="duplicated"):
        fs.apply_fleet_sources(gem, {"Germany": "fake"}, fs.WIND, dup, verbose=False)
    # IDs must carry the prefix, so they cannot clash with GEM IDs.
    clash = fake_source(loader=lambda c: register_rows(c).assign(**{"GEM phase ID": ["G1", "G9"]}))
    with pytest.raises(ValueError, match="prefix"):
        fs.apply_fleet_sources(gem, {"Germany": "fake"}, fs.WIND, clash, verbose=False)
    # Rows of a type the source does not cover, or of another country.
    offshore = fake_source(loader=lambda c: register_rows(c).assign(**{"Installation Type": "Offshore"}))
    with pytest.raises(ValueError, match="outside the covered types"):
        fs.apply_fleet_sources(gem, {"Germany": "fake"}, fs.WIND, offshore, verbose=False)
    other = fake_source(loader=lambda c: register_rows("Austria"))
    with pytest.raises(ValueError, match="other countries"):
        fs.apply_fleet_sources(gem, {"Germany": "fake"}, fs.WIND, other, verbose=False)
    with pytest.raises(ValueError, match="id_prefix"):
        fs.register(fs.FleetSource("bad", fs.WIND, register_rows, "FAKE", "x"), {})
    with pytest.raises(ValueError, match="PV source"):
        fs.register(fs.FleetSource("bad", fs.PV, register_rows, "P:", "x", frozenset({fs.ONSHORE})), {})


def test_config_switches():
    assert config.WIND_FLEET_SOURCES == {"Germany": "mastr", "France": "georisques", "United Kingdom": "repd",
                                         "Sweden": "vbk", "Denmark": "ens", "Norway": "nve"}
    # REPD PV is registered but off: GEM scaled to DESNZ is closer (docs/fleet_sources.md).
    assert config.PV_FLEET_SOURCES == {"Germany": "mastr"}
    assert set(fs.WIND_LOADERS) == {"mastr", "georisques", "repd", "vbk", "ens", "nve"}
    assert set(fs.PV_LOADERS) == {"mastr", "repd"}
    assert fs.WIND_LOADERS["mastr"].covers is None and fs.WIND_LOADERS["mastr"].id_prefix == "MASTR:"
    assert fs.WIND_LOADERS["mastr"].supplement is None
    geo = fs.WIND_LOADERS["georisques"]
    assert geo.covers == frozenset({fs.ONSHORE}) and geo.id_prefix == "GEORISQUES:" and geo.label == "Géorisques"
    assert geo.supplement == fs.GemSupplement(radius_km=5.0, capacity_tolerance=0.30)
    assert fs.PV_LOADERS["mastr"].load_distributed is not None
    assert fs.WIND_LOADERS["mastr"].load_distributed is None
    repd = fs.WIND_LOADERS["repd"]
    assert repd.covers is None and repd.id_prefix == "REPD:" and repd.supplement.offshore_radius_km > 5.0
    vbk = fs.WIND_LOADERS["vbk"]
    assert vbk.covers == frozenset({fs.ONSHORE}) and vbk.id_prefix == "VBK:"
    assert (vbk.supplement.before_year, vbk.supplement.presence_km) == (2008, 2.0) and vbk.supplement.points
    ens = fs.WIND_LOADERS["ens"]
    assert ens.covers is None and ens.id_prefix == "ENS:" and ens.supplement is None
    assert ens.label == "ENS Stamdataregister (not redistributed)"
    nve = fs.WIND_LOADERS["nve"]
    assert nve.covers is None and nve.id_prefix == "NVE:" and nve.supplement is None
    # Only ENS is restricted.
    assert [s.name for s in fs.WIND_LOADERS.values() if not s.redistributable] == ["ens"]
    assert all(s.redistributable for s in fs.PV_LOADERS.values())
    assert fs.restricted_prefixes() == ("ENS:",)


# ------------------------------------------------------------------------- replace + supplement

def _gem_fr(rows):
    """rows: (project, MW, start year, status, lat, lon, id[, type])."""
    df = pd.DataFrame([r if len(r) == 8 else (*r, "Onshore") for r in rows],
                      columns=["Project Name", "Capacity (MW)", "Start year", "Status", "Latitude", "Longitude",
                               "GEM phase ID", "Installation Type"])
    return fs.standardize(df.assign(**{"Country/Area": "France", "Phase Name": "--", "Retired year": np.nan}),
                          fs.WIND, source="GEM 2026-02")


def _register_fr(country="France"):
    """Three parks around (47.0, 5.0), one at (45.0, 3.0), and a dismantled park without a start
    (it never counts) at (46.0, 4.0)."""
    return pd.DataFrame({
        "Country/Area": country, "Project Name": ["p1", "p2", "p3", "old", "p5"], "Phase Name": "--",
        "Capacity (MW)": [12.0, 10.0, 30.0, 50.0, 60.0],
        "Status": ["operating", "operating", "operating", "retired", "operating"],
        "Start date": ["2010-01-01", "2012-01-01", "2016-01-01", None, "2016-01-01"],
        "End date": [None, None, None, "2020-01-01", None],
        "Latitude": [47.0, 47.02, 47.0, 46.0, 45.0], "Longitude": [5.0, 5.0, 5.03, 4.0, 3.0],
        "Installation Type": "Onshore", "GEM phase ID": ["GEO:1", "GEO:2", "GEO:3", "GEO:4", "GEO:5"],
    })


def test_supplement_keeps_only_unmatched_dated_gem_rows():
    gem = _gem_fr([
        ("single", 11.0, 2010, "operating", 47.001, 5.001, "G1"),     # p1 alone (12 within ±30 %)
        ("sum", 70.0, 2012, "operating", 47.01, 5.01, "G2"),          # p1+p2+p3 = 52 (no pair within ±30 %)
        ("split", 25.0, 2016, "operating", 45.0, 3.0, "G3a"),         # project 25+30 = 55 ~ p5 (60);
        ("split", 30.0, 2016, "operating", 45.001, 3.0, "G3b"),       # neither row alone
        ("far", 12.0, 2010, "operating", 48.0, 5.0, "G4"),            # nothing within 5 km
        ("undated", 12.0, np.nan, "operating", 48.0, 5.0, "G5"),       # not a candidate
        ("too big", 200.0, 2015, "operating", 47.0, 5.0, "G6"),       # nearby parks sum to 52 only
        ("old farm", 50.0, 2003, "operating", 46.0, 4.0, "G7"),       # only a never-counting park nearby
    ])
    reg = fs.standardize(_register_fr(), fs.WIND, numeric=True)
    kept, rep = fs.supplement_unmatched_gem(gem, reg, fs.GemSupplement(), "Géorisques")
    assert set(kept["GEM phase ID"]) == {"G4", "G6", "G7"}
    assert (kept["Source"] == "GEM 2026-02 (not in Géorisques)").all()
    how = dict(zip(rep["GEM phase ID"], rep["matched"]))
    assert how["G1"] == "row" and how["G2"] == "row" and how["G3a"] == "project" and how["G3b"] == "project"
    assert "G5" not in how
    assert set(rep.loc[rep["GEM phase ID"] == "G2", "source IDs"].item().split(";")) == {"GEO:1", "GEO:2", "GEO:3"}


def test_unbuilt_parks_suppress_only_recent_gem_rows():
    """Step 8 (finding 4): a park that never operated (authorised, no start) does not cancel a dated
    GEM farm next to it (La Voie Sacrée, 54 MW, 2007); it still matches a GEM row from 2023 on,
    which GEM may list before the register shows it in operation."""
    reg = pd.DataFrame({
        "Country/Area": "France", "Project Name": ["planned", "planned2"], "Phase Name": "--",
        "Capacity (MW)": [54.0, 30.0], "Status": ["construction", "construction"], "Start date": [None, None],
        "End date": [None, None], "Latitude": [49.0, 46.5], "Longitude": [5.3, 2.0], "Installation Type": "Onshore",
        "GEM phase ID": ["GEO:a", "GEO:b"]})
    reg = fs.standardize(reg, fs.WIND, numeric=True)
    assert not wf.ever_in_operation(reg).any()
    gem = _gem_fr([("voie sacree", 54.0, 2007, "operating", 49.001, 5.301, "G1"),     # old: kept
                   ("new park", 30.0, 2024, "operating", 46.501, 2.001, "G2")])       # recent: matched
    kept, rep = fs.supplement_unmatched_gem(gem, reg, fs.GemSupplement(), "Géorisques")
    assert set(kept["GEM phase ID"]) == {"G1"}
    how = dict(zip(rep["GEM phase ID"], rep["matched"]))
    assert how["G2"] == "row" and pd.isna(how["G1"])
    # unbuilt_from_year None: unbuilt parks never take part
    kept, _ = fs.supplement_unmatched_gem(gem, reg, fs.GemSupplement(unbuilt_from_year=None), "Géorisques")
    assert set(kept["GEM phase ID"]) == {"G1", "G2"}


def test_apply_fleet_sources_with_supplement():
    gem = _gem_fr([
        ("single", 11.0, 2010, "operating", 47.001, 5.001, "G1"),
        ("far", 12.0, 2010, "operating", 48.0, 5.0, "G4"),
        ("offshore", 500.0, 2022, "operating", 47.3, -2.5, "G8", "Offshore hard mount"),
    ])
    registry: dict = {}
    fs.register(fs.FleetSource("geo", fs.WIND, lambda c: _register_fr(), "GEO:", "Géorisques",
                               frozenset({fs.ONSHORE}), supplement=fs.GemSupplement()), registry)
    out = fs.apply_fleet_sources(gem, {"France": "geo"}, fs.WIND, registry, verbose=False)
    assert set(out["GEM phase ID"]) == {"GEO:1", "GEO:2", "GEO:3", "GEO:4", "GEO:5", "G4", "G8"}
    src = out.set_index("GEM phase ID")["Source"]
    assert src["G4"] == "GEM 2026-02 (not in Géorisques)" and src["G8"] == "GEM 2026-02"
    # Without a supplement rule the unmatched GEM row goes too.
    registry = {}
    fs.register(fs.FleetSource("geo", fs.WIND, lambda c: _register_fr(), "GEO:", "Géorisques", frozenset({fs.ONSHORE})), registry)
    out = fs.apply_fleet_sources(gem, {"France": "geo"}, fs.WIND, registry, verbose=False)
    assert "G4" not in set(out["GEM phase ID"])


def test_haversine_km():
    assert fs.haversine_km(47.0, 5.0, 47.0, 5.0) == pytest.approx(0.0)
    assert fs.haversine_km(0.0, 0.0, 1.0, 0.0) == pytest.approx(111.19, abs=0.01)
    assert fs.haversine_km(47.0, 5.0, np.array([47.0, 48.0]), np.array([5.0, 5.0])).shape == (2,)


# ------------------------------------------------------------------------- load_wind_tracker

def _load(wem, gem, **kw):
    empty = Path("/nonexistent/none.csv")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)  # missing correction / exclusion lists
        kw.setdefault("wind_scaling", {})
        kw.setdefault("additions_path", "")
        return wem.load_wind_tracker(empty, empty, verbose=False, gem=gem, **kw)


def test_load_wind_tracker_with_fake_source():
    pytest.importorskip("pvlib")
    pytest.importorskip("turbine_models")
    import weather_energy_monthly as wem

    gem = gem_table()
    kept, _ = _load(wem, gem, sources={}, loaders={})
    pd.testing.assert_frame_equal(kept[gem.columns], gem)  # same rows, same index
    kept, _ = _load(wem, gem, sources={"Germany": "fake"}, loaders=fake_source())
    assert set(kept.loc[kept["Country/Area"] == "Germany", "GEM phase ID"]) == {"G3", "FAKE:1", "FAKE:2"}
    assert kept["GEM phase ID"].is_unique and wem.BIDDING_ZONE_COL in kept.columns


def test_load_wind_tracker_appends_register_additions(tmp_path):
    """Step 7b: additions join a GEM country's fleet as standard rows; not a register country's."""
    pytest.importorskip("pvlib")
    pytest.importorskip("turbine_models")
    import weather_energy_monthly as wem

    add = pd.DataFrame([{"ID": "REG:1", "Project": "register farm", "Country": "Austria", "State/Province": "",
                         "Capacity (MW)": "6", "Start date": "2016", "End date": "", "Latitude": "48.0",
                         "Longitude": "16.5", "Installation Type": "Onshore", "Number of turbines": "2",
                         "Turbine model": "", "Source": "test register (CC BY 4.0)", "Note": "n"}],
                       columns=wf.ADDITION_COLUMNS)
    path = tmp_path / "additions.csv"
    add.to_csv(path, index=False)
    gem = gem_table()
    kept, _ = _load(wem, gem, sources={}, loaders={}, additions_path=path)
    assert len(kept) == len(gem) + 1 and kept["GEM phase ID"].is_unique
    r = kept.set_index("GEM phase ID").loc["REG:1"]
    assert r["Country/Area"] == "Austria" and r["Capacity (MW)"] == 6.0 and r["Start year"] == 2016
    assert r["Source"] == "test register (CC BY 4.0)" and wem.BIDDING_ZONE_COL in kept.columns
    without, _ = _load(wem, gem, sources={}, loaders={})
    assert len(without) == len(gem)
    add.assign(Country="Germany").to_csv(path, index=False)
    with pytest.raises(ValueError, match="national source"):
        _load(wem, gem, sources={"Germany": "fake"}, loaders=fake_source(), additions_path=path)


needs_trackers = pytest.mark.skipif(
    not (Path(config.WIND_TRACKER_CSV).is_file() and Path(config.WIND_TRACKER_BELOW_CSV).is_file()),
    reason="wind tracker CSVs not found",
)


@needs_trackers
def test_load_wind_tracker_unchanged_without_sources():
    """With no national source, the same rows as the loader before the switch."""
    pytest.importorskip("pvlib")
    pytest.importorskip("turbine_models")
    import weather_energy_monthly as wem

    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        kept, excluded = wem.load_wind_tracker(verbose=False, sources={}, wind_scaling={}, additions_path="")
        # The loader as it was: concatenate, zones, corrections, exclusions.
        raw = pd.concat([wem._read_tracker_csv(config.WIND_TRACKER_CSV),
                         wem._read_tracker_csv(config.WIND_TRACKER_BELOW_CSV)], ignore_index=True)
        raw = wem.add_bidding_zones(raw, wem.LOCATION_COLS_WIND)
        raw, _ = wf.apply_corrections(raw, wf.read_corrections(config.WIND_FLEET_CORRECTIONS_CSV), verbose=False)
        old_kept, old_excluded = wf.apply_exclusions(raw, wf.read_exclusions(config.WIND_FLEET_EXCLUSIONS_CSV))
    pd.testing.assert_frame_equal(kept[old_kept.columns], old_kept)
    pd.testing.assert_frame_equal(excluded[old_excluded.columns], old_excluded)
    assert (kept["Source"] == "GEM 2026-02").all() and kept["Start date"].isna().all()
