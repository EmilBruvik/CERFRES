"""Step 5b: distributed (rooftop) PV per month from official totals (pv_distributed.py)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import config
import fleet_sources
import pv_distributed as pvd
import pv_regional_scaling as prs
import wind_fleet

OPERATING = ("operating",)
N = prs.N_MONTHS


def mi(year: int, month: int) -> int:
    return prs.month_index(pd.Period(year=year, month=month, freq="M"))


def gem_rows(rows: list[dict]) -> pd.DataFrame:
    base = {"Project Name": "p", "Phase Name": "--", "Technology Type": "PV", "Status": "operating",
            "Retired year": np.nan, "Other IDs (unit/phase)": np.nan, "Capacity Rating": "MWac"}
    raw = pd.DataFrame([{**base, **r} for r in rows])
    raw["GEM phase ID"] = [f"G{i:03d}" for i in range(len(raw))]
    return fleet_sources.standardize(raw, fleet_sources.PV, source="GEM test")


def official(rows: list[tuple]) -> pd.DataFrame:
    """(area, as of, MW, source[, note]) -> an official table (wind_fleet.OFFICIAL_COLUMNS)."""
    out = []
    for r in rows:
        area, as_of, mw, source = r[:4]
        note = r[4] if len(r) > 4 else ""
        out.append({"Country": area, "Area": area, "Year": pd.Timestamp(as_of).year, "As of": pd.Timestamp(as_of),
                    "Onshore (MW)": np.nan, "Offshore (MW)": np.nan, "Total (MW)": mw, "Source": source,
                    "URL": "", "Retrieved": "", "Licence": "", "Note": note})
    return pd.DataFrame(out, columns=wind_fleet.OFFICIAL_COLUMNS)


def year_ends(points: dict[int, float]) -> pd.DataFrame:
    return pd.DataFrame({"Date": pd.to_datetime([f"{y}-12-31" for y in points]), "MW": list(points.values()),
                         "Source": "test", "Year": list(points)})


# ------------------------------------------------------------------------------ official series

def test_official_year_ends_order_zeros_and_excluded_values():
    t = official([
        ("BE", "2019-12-31", 300.0, "Energy-Charts"),
        ("BE", "2019-12-31", 310.0, "Eurostat nrg_inf_epcrw"),
        ("BE", "2021-01-01", 400.0, "ENTSO-E NGC"),                 # 1 January counts for 31 December 2020
        ("BE", "2020-12-31", 0.0, "Energy-Charts"),                  # a zero placeholder
        ("BE", "2018-12-31", 999.0, "Energy-Charts", "not used in QA: outlier"),
        ("BE", "2018-12-31", 250.0, "Eurostat nrg_inf_epcrw"),
    ])
    ye = pvd.official_year_ends(t, "BE")
    got = dict(zip(ye["Year"], zip(ye["MW"], ye["Source"])))
    assert got[2018] == (250.0, "Eurostat nrg_inf_epcrw")            # the excluded value never counts
    assert got[2019] == (300.0, "Energy-Charts")                     # default rank: Energy-Charts first
    assert got[2020] == (400.0, "ENTSO-E NGC")                       # a positive value beats a zero
    # Sources given: only those, in the order listed.
    ye = pvd.official_year_ends(t, "BE", ["Eurostat nrg_inf_epcrw", "Energy-Charts"])
    got = dict(zip(ye["Year"], ye["MW"]))
    assert got == {2018: 250.0, 2019: 310.0, 2020: 0.0}              # a zero stands where nothing else is


def test_method_for_defaults_to_constant_scale_and_rejects_unknown():
    assert pvd.method_for("Italy", {}) == pvd.CONSTANT
    assert pvd.method_for("Austria", {"Austria": pvd.RESIDUAL}) == pvd.RESIDUAL
    with pytest.raises(ValueError):
        pvd.method_for("Austria", {"Austria": "national"})


def test_every_configured_method_and_series_is_valid():
    for country, m in config.PV_DISTRIBUTED_METHOD.items():
        assert pvd.method_for(country, config.PV_DISTRIBUTED_METHOD) in pvd.METHODS
    for country, spec in config.PV_DISTRIBUTED_SERIES.items():
        assert config.PV_DISTRIBUTED_METHOD.get(country) == pvd.RESIDUAL, country
        assert spec["rating"] in (prs.MWAC, prs.MWP) and spec["sources"]
    # Italy: Terna's all-PV series in MWp/dc (step 6); Germany keeps MaStR.
    assert config.PV_DISTRIBUTED_METHOD["Italy"] == pvd.RESIDUAL
    # step 7: Italy's Eurostat fallback is read per year in its own basis (DC to 2020, AC from 2021)
    assert config.PV_DISTRIBUTED_SERIES["Italy"] == {"sources": ["Terna", "Eurostat nrg_inf_epcrw"],
                                                     "rating": prs.MWP, "per_year_basis": True}
    assert set().union(*(set(s) for s in config.PV_DISTRIBUTED_SERIES.values())) <= {"sources", "rating",
                                                                                      "per_year_basis"}
    assert config.PV_DISTRIBUTED_METHOD["Germany"] == pvd.DATED


# ------------------------------------------------------------------------------ the residual rule

def test_residual_is_official_minus_utility_interpolated_between_year_ends():
    U = np.full(N, 40.0)
    res = pvd.residual("X", year_ends({2020: 100.0, 2022: 300.0, 2025: 600.0}), prs.MWAC, U, 40.0)
    assert res.distributed[mi(2020, 12)] == pytest.approx(60.0)
    assert res.distributed[mi(2021, 12)] == pytest.approx(200.0 - 40.0, rel=1e-3)   # halfway in time
    # Monthly: linear in time between the year ends (each month's last day).
    o = res.official[mi(2021, 6)]
    assert 100.0 < o < 300.0 and res.distributed[mi(2021, 6)] == pytest.approx(o - 40.0)
    assert res.official[mi(2021, 6)] == pytest.approx(pvd.monthly_official(res.year_ends)[mi(2021, 6)])
    assert res.d25 == pytest.approx(560.0) and res.scale_2025 == pytest.approx(1.0 + 560.0 / 40.0)
    assert not res.floored.any()


def test_residual_is_floored_at_zero_and_flagged():
    U = np.full(N, 150.0)
    res = pvd.residual("X", year_ends({2019: 100.0, 2021: 400.0}), prs.MWAC, U, 150.0)
    assert res.distributed[mi(2019, 12)] == 0.0
    assert res.floored[mi(2019, 12)] and 2019 in res.floored_years()
    assert res.distributed[mi(2021, 12)] == pytest.approx(250.0)
    assert 2021 not in res.floored_years()
    assert (res.distributed >= 0).all()


def test_before_the_series_the_constant_scale_of_the_first_value_keeps_it_continuous():
    U = np.zeros(N)
    U[mi(2012, 1):] = 10.0
    U[mi(2016, 1):] = 20.0
    res = pvd.residual("X", year_ends({2016: 120.0, 2020: 200.0}), prs.MWAC, U, 20.0)
    first = mi(2016, 12)
    assert res.first == first
    scale = res.distributed[first] / U[first]                      # 100 / 20
    assert scale == pytest.approx(5.0)
    np.testing.assert_allclose(res.distributed[:first], U[:first] * scale)
    assert res.distributed[mi(2015, 6)] == pytest.approx(50.0)
    assert res.distributed[mi(2011, 6)] == 0.0                      # no utility, no distributed
    assert res.distributed[first - 1] == pytest.approx(res.distributed[first])   # no jump at the start


def test_before_the_series_without_utility_there_is_no_distributed_pv():
    U = np.zeros(N)
    U[mi(2018, 1):] = 10.0
    res = pvd.residual("X", year_ends({2015: 50.0, 2020: 100.0}), prs.MWAC, U, 10.0)
    assert (res.distributed[:res.first] == 0.0).all()


def test_after_the_series_distributed_pv_is_held_and_the_2025_value_too():
    U = np.full(N, 10.0)
    U[mi(2025, 1):] = 30.0
    res = pvd.residual("X", year_ends({2020: 50.0, 2024: 110.0}), prs.MWAC, U, 30.0)
    assert res.last == mi(2024, 12)
    assert (res.distributed[res.last:] == pytest.approx(100.0))
    assert res.d25 == pytest.approx(100.0)                          # held, not O(2024) - U25


def test_units_dc_series_are_converted_at_the_dc_ac_ratio():
    """O = 125 MWp, U = 50 MWac: D = (125 - 50 x 1.25) / 1.25 = 50 MWac-eq."""
    U = np.full(N, 50.0)
    res = pvd.residual("X", year_ends({2020: 125.0, 2025: 250.0}), prs.MWP, U, 50.0)
    assert prs.DC_AC_RATIO == 1.25
    assert res.distributed[mi(2020, 12)] == pytest.approx(125.0 / 1.25 - 50.0)
    assert res.d25 == pytest.approx(250.0 / 1.25 - 50.0)
    ac = pvd.residual("X", year_ends({2020: 125.0, 2025: 250.0}), prs.MWAC, U, 50.0)
    assert ac.distributed[mi(2020, 12)] == pytest.approx(75.0)
    assert pvd.to_ac(prs.MWP) == pytest.approx(0.8) and pvd.to_ac(prs.MWAC) == 1.0


def test_without_an_official_value_there_is_no_residual_distributed_pv():
    res = pvd.residual("X", year_ends({}), prs.MWAC, np.full(N, 5.0), 5.0)
    assert res.first is None and res.d25 == 0.0 and res.scale_2025 == 1.0


# ------------------------------------------------------------------------------ the model

def be_dated() -> pd.DataFrame:
    """Two dated Belgian farms: 10 MWac from 2012 and 30 MWp (24 MWac-eq) from 2018; no TZ row."""
    return gem_rows([
        {"Country/Area": "Belgium", "Capacity (MW)": 10.0, "Start year": 2012, "Latitude": 50.8, "Longitude": 4.3},
        {"Country/Area": "Belgium", "Capacity (MW)": 30.0, "Start year": 2018, "Latitude": 51.0, "Longitude": 4.5,
         "Capacity Rating": "MWp/dc"},
    ])


_ROOF = f"{wind_fleet.ROOFTOP_INCLUDED}: yes"
BE_OFFICIAL = official([("BE", "2015-12-31", 100.0, "Energy-Charts", _ROOF),
                        ("BE", "2020-12-31", 200.0, "Energy-Charts", _ROOF),
                        ("BE", "2025-12-31", 300.0, "Energy-Charts", _ROOF)])
BE_U25 = 10.0 + 30.0 / 1.25


def build_be(methods, main=None, dist=None, **kw):
    main = be_dated() if main is None else main
    dist = pd.DataFrame(columns=["Country/Area", "Status", "Capacity (MW)"]) if dist is None else dist
    return main, dist, pvd.build(main, dist, BE_OFFICIAL, lambda c: OPERATING, {"Belgium": "BE"}, methods, **kw)


def test_the_method_switch_chooses_residual_or_constant_scale():
    _, _, model = build_be({"Belgium": pvd.RESIDUAL})
    res = model.residuals["Belgium"]
    assert res.u25 == pytest.approx(BE_U25)
    assert res.utility[mi(2016, 6)] == pytest.approx(10.0) and res.utility[mi(2020, 6)] == pytest.approx(BE_U25)
    assert res.distributed[mi(2015, 12)] == pytest.approx(90.0)
    assert res.distributed[mi(2013, 6)] == pytest.approx(90.0)     # 10 MW x the 2015 scale of 9
    assert res.d25 == pytest.approx(300.0 - BE_U25)
    _, _, model = build_be({"Belgium": pvd.CONSTANT})
    assert not model.residuals and model.method("Belgium") == pvd.CONSTANT
    # No usable official value: an error (step 8; it was a silent fall-back to the constant scale).
    main, dist = be_dated(), pd.DataFrame(columns=["Country/Area", "Status", "Capacity (MW)"])
    with pytest.raises(ValueError, match="no usable official value"):
        pvd.build(main, dist, BE_OFFICIAL, lambda c: OPERATING, {"Belgium": "XX"}, {"Belgium": pvd.RESIDUAL})


def test_a_misspelt_source_raises_and_a_missing_area_code_warns():
    """Step 8 (finding 11): a source name with no row for the area (a typo in a national 2025 source)
    raises; a country without an area code or official table warns and uses the constant scale."""
    with pytest.raises(ValueError, match="no official PV row"):
        build_be({"Belgium": pvd.RESIDUAL}, series={"Belgium": {"sources": ["Energy-Charts", "Elia 2025"]}})
    main, dist = be_dated(), pd.DataFrame(columns=["Country/Area", "Status", "Capacity (MW)"])
    with pytest.warns(pvd.OfficialSeriesWarning, match="no official area code"):
        model = pvd.build(main, dist, BE_OFFICIAL, lambda c: OPERATING, {}, {"Belgium": pvd.RESIDUAL})
    assert model.method("Belgium") == pvd.CONSTANT and "Belgium" in model.notes
    with pytest.warns(pvd.OfficialSeriesWarning, match="no official table"):
        pvd.build(main, dist, None, lambda c: OPERATING, {"Belgium": "BE"}, {"Belgium": pvd.RESIDUAL})
    # a country without modelled PV is valid and quiet
    model = pvd.build(main, dist, BE_OFFICIAL, lambda c: (), {"Belgium": "BE"}, {"Belgium": pvd.RESIDUAL})
    assert model.method("Belgium") == pvd.CONSTANT


def test_official_values_are_put_in_the_series_rating_for_the_qa():
    """Step 8: France's Eurostat DC values (2008-2016) are compared in MWac, as the residual reads them."""
    t = official([("FR", "2016-12-31", 7702.0, "Eurostat nrg_inf_epcrw"), ("FR", "2017-12-31", 7656.0, "Eurostat nrg_inf_epcrw"),
                  ("FR", "2016-12-31", 7660.0, "Energy-Charts"), ("AT", "2016-12-31", 1096.0, "Eurostat nrg_inf_epcrw")])
    t["AC/DC"] = ["DC", "AC", "", "DC"]
    ac = pvd.official_in_rating(t, "FR", prs.MWAC)
    assert ac["Total (MW)"].tolist() == pytest.approx([7702.0 / 1.25, 7656.0, 7660.0, 1096.0])
    assert "converted" in ac["Note"].iloc[0] and ac["Note"].iloc[1] == ""
    dc = pvd.official_in_rating(t, "FR", prs.MWP)
    assert dc["Total (MW)"].tolist() == pytest.approx([7702.0, 7656.0 * 1.25, 7660.0, 1096.0])
    assert t["Total (MW)"].iloc[0] == 7702.0                                    # the input is not changed


def test_a_falling_official_series_warns_unless_documented(monkeypatch):
    ye = year_ends({2013: 626.0, 2014: 590.0, 2015: 720.0})
    falls = pvd.year_end_falls(ye)
    assert falls["Year"].tolist() == [2014] and falls["Change"].iloc[0] == pytest.approx(590 / 626 - 1)
    assert pvd.year_end_falls(year_ends({2013: 100.0, 2015: 90.0})).empty      # not consecutive years
    with pytest.warns(pvd.OfficialSeriesWarning, match="falls from 2013"):
        pvd.warn_falls("X", ye)
    monkeypatch.setitem(pvd.DOCUMENTED_FALLS, ("X", 2014), "test")
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("error", pvd.OfficialSeriesWarning)
        pvd.warn_falls("X", ye)


def test_a_dc_series_in_the_model_uses_its_rating():
    _, _, model = build_be({"Belgium": pvd.RESIDUAL}, series={"Belgium": {"sources": ["Energy-Charts"],
                                                                          "rating": prs.MWP}})
    assert model.residuals["Belgium"].d25 == pytest.approx(300.0 / 1.25 - BE_U25)


def test_per_year_basis_converts_each_value_from_its_own_ac_dc():
    """Step 7: a series whose basis changes (Eurostat's Italian PV: DC to 2020, AC from 2021) is put
    into the series' rating value by value; a value without a basis is read in the series' rating."""
    t = official([("BE", "2019-12-31", 125.0, "Eurostat nrg_inf_epcrw", _ROOF),
                  ("BE", "2020-12-31", 150.0, "Eurostat nrg_inf_epcrw", _ROOF),
                  ("BE", "2021-12-31", 160.0, "Eurostat nrg_inf_epcrw", _ROOF)])
    t["AC/DC"] = ["DC", "", "AC"]
    ye = pvd.official_year_ends(t, "BE")
    assert ye["Basis"].tolist() == ["DC", "", "AC"]
    dc = pvd.to_rating(ye, prs.MWP).set_index("Year")
    assert dc.loc[2019, "MW"] == 125.0 and dc.loc[2020, "MW"] == 150.0 and dc.loc[2021, "MW"] == pytest.approx(200.0)
    assert dc.loc[2021, "MW published"] == 160.0
    ac = pvd.to_rating(ye, prs.MWAC).set_index("Year")
    assert ac.loc[2019, "MW"] == pytest.approx(100.0) and ac.loc[2020, "MW"] == 150.0 and ac.loc[2021, "MW"] == 160.0
    # in the model: off by default (each value read in the rating), on with "per_year_basis"
    main, dist = be_dated(), pd.DataFrame(columns=["Country/Area", "Status", "Capacity (MW)"])
    spec = {"sources": ["Eurostat nrg_inf_epcrw"], "rating": prs.MWP}
    off = pvd.build(main, dist, t, lambda c: OPERATING, {"Belgium": "BE"}, {"Belgium": pvd.RESIDUAL},
                    series={"Belgium": spec})
    on = pvd.build(main, dist, t, lambda c: OPERATING, {"Belgium": "BE"}, {"Belgium": pvd.RESIDUAL},
                   series={"Belgium": {**spec, "per_year_basis": True}})
    o_off, o_on = off.residuals["Belgium"].official, on.residuals["Belgium"].official
    assert o_off[mi(2021, 12)] == pytest.approx(160.0) and o_on[mi(2021, 12)] == pytest.approx(200.0)
    assert o_on[mi(2019, 12)] == pytest.approx(125.0) == o_off[mi(2019, 12)]
    # an official table without the column: every value is read in the series' rating
    assert (pvd.official_year_ends(t.drop(columns="AC/DC"), "BE")["Basis"] == "").all()


def test_pre_tz_scale_keeps_the_distributed_mwac_of_a_constant_scale_country():
    fleet = gem_rows([
        {"Country/Area": "Belgium", "Capacity (MW)": 10.0, "Start year": 2012, "Latitude": 50.8, "Longitude": 4.3},
        {"Country/Area": "Belgium", "Capacity (MW)": 30.0, "Start year": 2018, "Latitude": 51.0, "Longitude": 4.5,
         "Capacity Rating": "MWp/dc"},
        {"Country/Area": "Belgium", "Capacity (MW)": 60.0, "Start year": 2014, "Latitude": 50.9, "Longitude": 4.4,
         "Other IDs (unit/phase)": "TZ: 9"},
    ])
    out = prs.apply(fleet, pd.DataFrame(columns=prs.TARGET_COLUMNS), lambda c: OPERATING, verbose=False)
    rec = prs.get_scaling(out).countries.set_index("Country").loc["Belgium"]
    assert rec["Case"] == prs.LIKE_FOR_LIKE
    dist = pd.DataFrame({"Country/Area": ["Belgium"], "Status": ["operating"], "Capacity (MW)": [50.0]})
    model = pvd.build(out, dist, None, lambda c: OPERATING, {"Belgium": "BE"}, {"Belgium": pvd.CONSTANT},
                      pre_tz=True, distributed_2025=lambda c: 50.0)
    raw_before = rec["Utility raw MW before"]
    assert raw_before == pytest.approx(100.0)
    assert model.pre_tz_scale["Belgium"] == pytest.approx(1.0 + 50.0 / raw_before)
    # The distributed MWac-eq (utility MWac-eq x (scale - 1)) is that of the fleet before the drop.
    before_ac = rec["Utility MWac-eq before"]
    after_ac = rec["Utility MWac-eq after"]
    assert after_ac * (model.pre_tz_scale["Belgium"] - 1.0) == pytest.approx(before_ac * 50.0 / raw_before)
    off = pvd.build(out, dist, None, lambda c: OPERATING, {"Belgium": "BE"}, {"Belgium": pvd.CONSTANT}, pre_tz=False,
                    distributed_2025=lambda c: 50.0)
    assert not off.pre_tz_scale


# ------------------------------------------------------------------------------ in the pipeline

@pytest.fixture
def wem():
    pytest.importorskip("pvlib")
    pytest.importorskip("turbine_models")
    import weather_energy_monthly as wem

    return wem


def test_select_pv_fleet_and_asbuilt_agree_in_december_2025(wem):
    main, dist, model = build_be({"Belgium": pvd.RESIDUAL})
    wem.set_distributed_model(main, dist, model)
    _, scale = wem.select_pv_fleet(main, dist, "Belgium", "Belgium (BE)")
    res = model.residuals["Belgium"]
    assert scale == pytest.approx(1.0 + (300.0 - BE_U25) / BE_U25)
    # _2025: the 2025 utility capacity x the scale = the official December 2025 total (MWac).
    assert BE_U25 * scale == pytest.approx(300.0)
    # As-built in December 2025 (every farm dated): utility + fleet_2025 x D / U25, the same total.
    f = wem.distributed_fraction(main, dist, "Belgium", 2025, 12, scale)
    assert wem.asbuilt_pv_with_fraction(BE_U25, BE_U25, scale, f) == pytest.approx(BE_U25 * scale)
    # Another month: utility + D(t).
    f15 = wem.distributed_fraction(main, dist, "Belgium", 2015, 12, scale)
    assert wem.asbuilt_pv_with_fraction(10.0, BE_U25, scale, f15) == pytest.approx(100.0)


def test_distributed_area_ac_population_share_matches_the_utility_profile(wem):
    """Step 13 addendum: for a whole country the population path (share 1) has the capacities of the
    utility path; a share scales them, and an area without utility PV keeps its share of D."""
    main, dist, model = build_be({"Belgium": pvd.RESIDUAL})
    wem.set_distributed_model(main, dist, model)
    fleet, scale = wem.select_pv_fleet(main, dist, "Belgium", "Belgium (BE)")
    res = model.residuals["Belgium"]
    for y, m in ((2015, 12), (2020, 6), (2025, 12)):
        old = wem.distributed_area_ac(main, dist, "Belgium", fleet, scale, y, m, share=None)
        new = wem.distributed_area_ac(main, dist, "Belgium", fleet, scale, y, m, share=1.0)
        assert new == pytest.approx(old)
    assert new[1] == pytest.approx(res.d25)
    half = wem.distributed_area_ac(main, dist, "Belgium", fleet.iloc[0:0], 1.0, 2025, 12, share=0.5)
    assert half == pytest.approx((0.5 * res.distributed_on("2025-12-01"), 0.5 * res.d25))


def test_constant_scale_country_is_unchanged(wem):
    """A constant_scale country without TZ scaling keeps the v1.2.0 scale (utility + GEM's row) / utility."""
    main = be_dated()
    dist = pd.DataFrame({"Country/Area": ["Belgium"], "Status": ["operating"], "Capacity (MW)": [68.0]})
    model = pvd.build(main, dist, BE_OFFICIAL, lambda c: OPERATING, {"Belgium": "BE"}, {"Belgium": pvd.CONSTANT},
                      pre_tz=True, distributed_2025=lambda c: 68.0)
    assert not model.residuals and not model.pre_tz_scale
    wem.set_distributed_model(main, dist, model)
    _, scale = wem.select_pv_fleet(main, dist, "Belgium", "Belgium (BE)")
    assert scale == pytest.approx((40.0 + 68.0) / 40.0)               # raw MW, as in v1.2.0
    assert wem.distributed_fraction(main, dist, "Belgium", 2015, 6, scale) is None
    asbuilt = np.array([4.0, 8.0])
    np.testing.assert_allclose(wem.asbuilt_pv_with_fraction(asbuilt, asbuilt, scale, None), asbuilt * scale)


def test_totals_qa_compares_a_residual_country_in_its_rating(wem):
    """fleet_totals_qa.pv_comparison: utility + D equals the official total (not floored)."""
    import fleet_totals_qa as ftq

    main, dist, model = build_be({"Belgium": pvd.RESIDUAL})
    wem.set_distributed_model(main, dist, model)
    comp, scale, dated = ftq.pv_comparison(BE_OFFICIAL, pv=main, distributed=dist)
    assert "BE" in dated and scale["BE"] == pytest.approx(300.0 / BE_U25)
    be = comp[(comp["Area"] == "BE") & (comp["Year"].isin([2015, 2020, 2025]))]
    assert len(be) == 3
    np.testing.assert_allclose(be["Ratio"].to_numpy(dtype=float), 1.0, rtol=1e-6)


def test_every_residual_country_has_population_weights_for_the_grid(wem):
    """Countries without a GEM distributed row before step 5b (Belgium, Norway, ...) are spread by
    population in the grid: each needs a WorldPop code (scripts/fetch_worldpop.py)."""
    residual = [c for c, m in config.PV_DISTRIBUTED_METHOD.items() if m == pvd.RESIDUAL]
    missing = [c for c in residual if c not in wem.POP_COUNTRY_TO_ISO3]
    assert not missing
    for c in ["Belgium", "Norway", "Bulgaria", "Ireland", "Serbia", "North Macedonia"]:
        assert len(wem.POP_COUNTRY_TO_ISO3[c]) == 3


def test_grid_uses_population_weights_for_a_new_country():
    import regenerate_distributed_grid as rdg

    y, x = np.array([0, 0]), np.array([0, 1])
    geometry = {"BE": rdg.AreaGeometry("BE", 1.0 + 266.0 / 34.0, y, x, y, x, np.array([0.25, 0.75]), "population")}
    fleet_total = np.array([[34.0 * (1.0 + 266.0 / 34.0)]])
    grid, _ = rdg.build_distributed_grid(["BE"], fleet_total, geometry, (1, 1, 2))
    np.testing.assert_allclose(grid[0, 0], [266.0 * 0.25, 266.0 * 0.75], rtol=1e-6)


# ------------------------------------------------------------------------------ official-shape timing

def test_official_shape_timing_follows_the_official_total():
    fleet = gem_rows([
        {"Country/Area": "Belgium", "Capacity (MW)": 10.0, "Start year": 2012, "Latitude": 50.8, "Longitude": 4.3},
        {"Country/Area": "Belgium", "Capacity (MW)": 30.0, "Start year": 2018, "Latitude": 51.0, "Longitude": 4.5,
         "Capacity Rating": "MWp/dc"},
        {"Country/Area": "Belgium", "Capacity (MW)": 60.0, "Start year": 2014, "Latitude": 50.9, "Longitude": 4.4,
         "Other IDs (unit/phase)": "TZ: 9"},
    ])
    shape = {"Belgium": year_ends({2012: 50.0, 2018: 100.0, 2025: 200.0})}
    empty = pd.DataFrame(columns=prs.TARGET_COLUMNS)
    out = prs.apply(fleet, empty, lambda c: OPERATING, verbose=False, shape=shape, shape_min_m=1.0)
    s = prs.get_scaling(out)
    rec = s.countries.set_index("Country").loc["Belgium"]
    assert rec["Timing"] == prs.SHAPE
    level = rec["Utility MWac-eq before"]
    O = prs.monthly_target(shape["Belgium"][["Date", "MW"]])
    sub = out[out["Country/Area"] == "Belgium"]
    for y, m in [(2013, 6), (2016, 6), (2020, 6), (2025, 12)]:
        on = wind_fleet.in_operation(sub, y, m, OPERATING)
        w = prs.capacity(sub) * prs.multiplier(sub, y, m, s) * prs.rating_factor(sub["Capacity Rating"], prs.MWAC)
        assert float(w[on].sum()) == pytest.approx(level * O[mi(y, m)] / 200.0, rel=1e-6)
    # m below the threshold, or forced: the remaining rows' timing.
    out = prs.apply(fleet, empty, lambda c: OPERATING, verbose=False, shape=shape, shape_min_m=10.0)
    assert prs.get_scaling(out).countries.set_index("Country").loc["Belgium", "Timing"] == prs.REMAINING
    out = prs.apply(fleet, empty, lambda c: OPERATING, verbose=False, shape=shape, shape_min_m=1.0,
                    timing={"Belgium": prs.REMAINING})
    assert prs.get_scaling(out).countries.set_index("Country").loc["Belgium", "Timing"] == prs.REMAINING
    with pytest.raises(ValueError):
        prs.timing_for("Belgium", 3.0, None, 2.0, {"Belgium": prs.SHAPE})


def test_shape_targets_end_at_the_2025_level():
    t = prs.shape_targets("X", 80.0, year_ends({2020: 50.0, 2024: 100.0}))
    assert t["MW"].iloc[-1] == pytest.approx(80.0) and pd.Timestamp(t["Date"].iloc[-1]).year == 2025
    assert t["MW"].iloc[0] == pytest.approx(40.0)                   # 80 x 50 / 100 (last value stands for 2025)


def test_shape_targets_of_a_series_ending_in_2024_leave_room_for_the_2025_builds():
    """Step 8 (finding 12): Croatia, Cyprus, Serbia and Slovakia end in 2024. December 2024 stands for
    the share of the 2025 utility level then in operation, so 2025 builds come on their own dates."""
    t = prs.shape_targets("X", 80.0, year_ends({2020: 50.0, 2024: 100.0}), last_share=0.75)
    got = dict(zip(pd.to_datetime(t["Date"]).dt.year, t["MW"]))
    assert got == pytest.approx({2020: 30.0, 2024: 60.0, 2025: 80.0})
    # a series that reaches December 2025 ignores the share
    t = prs.shape_targets("X", 80.0, year_ends({2020: 50.0, 2025: 100.0}), last_share=0.5)
    assert dict(zip(pd.to_datetime(t["Date"]).dt.year, t["MW"])) == pytest.approx({2020: 40.0, 2025: 80.0})
    rows = gem_rows([
        {"Country/Area": "Croatia", "Capacity (MW)": 30.0, "Start year": 2015, "Latitude": 45.0, "Longitude": 16.0},
        {"Country/Area": "Croatia", "Capacity (MW)": 10.0, "Start date": "2025-06-01", "Start year": 2025,
         "Latitude": 45.1, "Longitude": 16.1},
    ])
    assert prs.active_share(rows, OPERATING, "2024-12-31") == pytest.approx(0.75)
    assert prs.active_share(rows, OPERATING, "2025-12-31") == pytest.approx(1.0)
    assert prs.active_share(rows.iloc[:0], OPERATING, "2024-12-31") == 1.0


def test_shape_timing_of_a_series_ending_in_2024_in_apply():
    fleet = gem_rows([
        {"Country/Area": "Belgium", "Capacity (MW)": 30.0, "Start year": 2012, "Latitude": 50.8, "Longitude": 4.3},
        {"Country/Area": "Belgium", "Capacity (MW)": 10.0, "Start date": "2025-06-01", "Start year": 2025,
         "Latitude": 51.0, "Longitude": 4.5},
        {"Country/Area": "Belgium", "Capacity (MW)": 60.0, "Start year": 2014, "Latitude": 50.9, "Longitude": 4.4,
         "Other IDs (unit/phase)": "TZ: 9"},
    ])
    shape = {"Belgium": year_ends({2012: 50.0, 2018: 100.0, 2024: 200.0})}
    out = prs.apply(fleet, pd.DataFrame(columns=prs.TARGET_COLUMNS), lambda c: OPERATING, verbose=False,
                    shape=shape, shape_min_m=1.0)
    s = prs.get_scaling(out)
    rec = s.countries.set_index("Country").loc["Belgium"]
    # the share counts the remaining and the TZ rows together: (30 + 60) / 100 MW in operation in 2024
    assert rec["Timing"] == prs.SHAPE and rec["Share of 2025 level at last official date"] == pytest.approx(0.9)
    level = rec["Utility MWac-eq before"]
    sub = out[out["Country/Area"] == "Belgium"]

    def at(y, m):
        on = wind_fleet.in_operation(sub, y, m, OPERATING)
        w = prs.capacity(sub) * prs.multiplier(sub, y, m, s) * prs.rating_factor(sub["Capacity Rating"], prs.MWAC)
        return float(w[on].sum())

    assert at(2024, 12) == pytest.approx(0.9 * level, rel=1e-6)           # not yet the 2025 level
    assert at(2025, 12) == pytest.approx(level, rel=1e-6)


def test_france_and_austria_rooftop_series_do_not_fall(wem):
    """Step 8 (findings 6-7): Eurostat first, each value in its own basis; every fall of a configured
    series is documented."""
    off = wem.official_pv_table()
    codes = wem.country_area_codes()
    for country, method in config.PV_DISTRIBUTED_METHOD.items():
        if method != pvd.RESIDUAL:
            continue
        spec = config.PV_DISTRIBUTED_SERIES.get(country, {})
        pvd.check_sources(off, codes[country], country, spec.get("sources"))
        ye = pvd.official_year_ends(off, codes[country], spec.get("sources"))
        if spec.get("per_year_basis"):
            ye = pvd.to_rating(ye, spec.get("rating", prs.MWAC))
        falls = pvd.year_end_falls(ye)
        if country in ("France", "Austria"):
            assert falls.empty, (country, falls)
            assert spec["sources"][0] == "Eurostat nrg_inf_epcrw" and spec["per_year_basis"]
        undocumented = [y for y in falls["Year"] if (country, int(y)) not in pvd.DOCUMENTED_FALLS]
        assert not undocumented, (country, undocumented)


# ------------------------------------------------------------------------------ official table

def test_eurostat_pv_rows_basis_zeros_and_rooftop(tmp_path, monkeypatch):
    import fetch_official_capacity as foc

    d = {"id": ["plant_tec", "unit", "time"], "size": [3, 1, 3],
         "dimension": {"plant_tec": {"category": {"index": {"CAP_NET_ELC": 0, "CAP_NET_ELC_AC": 1, "CAP_NET_ELC_DC": 2}}},
                       "unit": {"category": {"index": {"MW": 0}}},
                       "time": {"category": {"index": {"2019": 0, "2020": 1, "2021": 2}}}},
         # CAP_NET_ELC: 0 (missing), 120, 150; AC part 120 in 2020; DC part 150 in 2021
         "value": {"0": 0.0, "1": 120.0, "2": 150.0, "4": 120.0, "8": 150.0}}
    (tmp_path / "nrg_inf_epcrw_pv_SE.json").write_text(json.dumps(d), encoding="utf-8")
    monkeypatch.setattr(foc, "EUROSTAT_PV_COUNTRIES", {"Sweden": "SE"})
    rows = {r["Year"]: r for r in foc.eurostat_pv_rows(tmp_path)}
    assert set(rows) == {2019, 2020, 2021}
    assert rows[2019]["Note"].startswith(wind_fleet.NOT_FOR_QA)
    assert "basis AC" in rows[2020]["Note"] and "basis DC" in rows[2021]["Note"]
    assert rows[2020]["Area"] == "SE" and rows[2020]["Source"] == foc.EUROSTAT_SOURCE
    assert f"{wind_fleet.ROOFTOP_INCLUDED}: yes" in rows[2020]["Note"]
    # Ranked last among the country sources; only ENTSO-E's zone table (A68, step 5c) comes after it.
    others = {s: r for s, r in pvd.SOURCE_RANK.items() if s != wind_fleet.SOURCE_ENTSOE_A68}
    assert pvd.SOURCE_RANK[foc.EUROSTAT_SOURCE] == max(others.values())
    assert pvd.SOURCE_RANK[wind_fleet.SOURCE_ENTSOE_A68] > pvd.SOURCE_RANK[foc.EUROSTAT_SOURCE]


def test_pv_outliers_are_kept_out():
    import fetch_official_capacity as foc

    rows = [foc._row("Bulgaria", 2014, "2014-12-31", None, None, 280.0, "Energy-Charts", "", "", "", "x"),
            foc._row("Bulgaria", 2015, "2015-12-31", None, None, 1040.0, "Energy-Charts", "", "", "", "x")]
    out = foc._mark_pv_outliers(rows)
    assert out[0]["Note"].startswith(wind_fleet.NOT_FOR_QA) and not out[1]["Note"].startswith(wind_fleet.NOT_FOR_QA)
