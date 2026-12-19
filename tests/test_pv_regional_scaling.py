"""TZ removal and regional PV scaling (pv_regional_scaling)."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import fleet_sources
import pv_regional_scaling as prs
import wind_fleet

OPERATING = ("operating",)


def gem_rows(rows: list[dict]) -> pd.DataFrame:
    """A raw GEM-like solar table, standardized as load_pv_tracker does."""
    base = {"Project Name": "p", "Phase Name": "--", "Technology Type": "PV", "Status": "operating",
            "Retired year": np.nan, "Other IDs (unit/phase)": np.nan, "Capacity Rating": "MWac"}
    raw = pd.DataFrame([{**base, **r} for r in rows])
    raw["GEM phase ID"] = [f"G{i:03d}" for i in range(len(raw))]
    return fleet_sources.standardize(raw, fleet_sources.PV, source="GEM test")


def nl_fleet() -> pd.DataFrame:
    return gem_rows([
        {"Country/Area": "Netherlands", "State/Province": "Groningen", "Capacity (MW)": 10.0, "Start year": 2015,
         "Latitude": 53.2, "Longitude": 6.6},
        {"Country/Area": "Netherlands", "State/Province": "Groningen", "Capacity (MW)": 20.0, "Start year": 2018,
         "Capacity Rating": "MWp/dc", "Latitude": 53.3, "Longitude": 6.7},
        {"Country/Area": "Netherlands", "State/Province": "Groningen", "Capacity (MW)": 30.0, "Start year": 2016,
         "Latitude": 53.25, "Longitude": 6.65, "Other IDs (unit/phase)": "TZ: 1001"},
        {"Country/Area": "Netherlands", "State/Province": "Drenthe", "Capacity (MW)": 5.0, "Start year": 2019,
         "Latitude": 52.9, "Longitude": 6.5},
        # Utrecht has only a TZ row: after the drop no row remains.
        {"Country/Area": "Netherlands", "State/Province": "Utrecht", "Capacity (MW)": 8.0, "Start year": 2017,
         "Latitude": 52.1, "Longitude": 5.1, "Other IDs (unit/phase)": "GEM: x; TZ: 1002"},
        # A row whose province name does not map takes the nearest mapped row's region (Drenthe).
        {"Country/Area": "Netherlands", "State/Province": "Unknown", "Capacity (MW)": 1.0, "Start year": 2020,
         "Latitude": 52.95, "Longitude": 6.45},
        # A country without TZ rows is untouched.
        {"Country/Area": "Germany", "State/Province": "Bayern", "Capacity (MW)": 7.0, "Start year": 2012,
         "Latitude": 48.1, "Longitude": 11.6},
    ])


def nl_targets() -> pd.DataFrame:
    rows = [("Groningen", "2014-12-31", 10.0), ("Groningen", "2020-12-31", 100.0), ("Groningen", "2025-12-31", 200.0),
            ("Drenthe", "2019-12-31", 50.0), ("Drenthe", "2025-12-31", 60.0),
            ("Utrecht", "2018-12-31", 4.0), ("Utrecht", "2025-12-31", 12.0)]
    t = pd.DataFrame(rows, columns=["Region", "Date", "MW"])
    t["Country"] = "Netherlands"
    t["Rating"] = prs.MWP
    t["Source"] = "test"
    t["Date"] = pd.to_datetime(t["Date"])
    return t[prs.TARGET_COLUMNS]


def apply_nl(**kw) -> pd.DataFrame:
    return prs.apply(nl_fleet(), nl_targets(), lambda c: OPERATING, verbose=False, **kw)


def test_held_rows_stay_out_of_the_scaling():
    """Step 14: a held row (solar thermal under the CSP model) keeps multiplier 1 and the other
    rows scale as if it were not there."""
    base = nl_fleet()
    ex = gem_rows([{"Country/Area": "Netherlands", "State/Province": "Groningen", "Capacity (MW)": 50.0,
                    "Start year": 2015, "Latitude": 53.21, "Longitude": 6.61, "Technology Type": "Solar Thermal"}])
    ex["GEM phase ID"] = "G900"
    with_row = pd.concat([base, ex], ignore_index=True)
    hold = lambda rows: rows["Technology Type"].eq("Solar Thermal").to_numpy()  # noqa: E731
    a = prs.apply(base, nl_targets(), lambda c: OPERATING, verbose=False)
    b = prs.apply(with_row, nl_targets(), lambda c: OPERATING, verbose=False, hold=hold)
    c = prs.apply(with_row, nl_targets(), lambda c: OPERATING, verbose=False)
    for y, m in ((2016, 6), (2020, 12), (2025, 12)):
        ma = pd.Series(prs.multiplier(a, y, m), index=a["GEM phase ID"])
        mb = pd.Series(prs.multiplier(b, y, m), index=b["GEM phase ID"])
        assert mb["G900"] == 1.0
        common = ma.index.intersection(mb.index)
        assert len(common) == len(ma) and np.allclose(ma[common].to_numpy(), mb[common].to_numpy())
    assert pd.Series(prs.multiplier_2025(b), index=b["GEM phase ID"])["G900"] == 1.0
    # without hold the row is scaled with the others
    assert pd.Series(prs.multiplier(c, 2020, 12), index=c["GEM phase ID"])["G900"] != 1.0


def effective(df: pd.DataFrame, country: str, region: str, year: int, month: int, rating: str) -> float:
    """Capacity x multiplier, in the target's rating, of the region's rows in operation in the month."""
    sub = df[(df["Country/Area"] == country) & (df[prs.REGION_COL] == region)]
    on = wind_fleet.in_operation(sub, year, month, OPERATING)
    m = prs.multiplier(sub, year, month, prs.get_scaling(df))
    w = prs.capacity(sub) * m * prs.rating_factor(sub["Capacity Rating"], rating)
    return float(w[on].sum())


def effective_2025(df: pd.DataFrame, country: str, region: str, rating: str) -> float:
    sub = df[(df["Country/Area"] == country) & (df[prs.REGION_COL] == region)]
    fleet = wind_fleet.in_pv_fleet_2025(sub, OPERATING)
    w = prs.capacity(sub) * prs.multiplier_2025(sub, prs.get_scaling(df)) * prs.rating_factor(sub["Capacity Rating"], rating)
    return float(w[fleet].sum())


# ------------------------------------------------------------------------------------ TZ drop

def test_tz_ids_are_recognised():
    df = pd.DataFrame({prs.TZ_COL: ["TZ: 1", "GEM: 2, TZ:3", "WRI: 4", np.nan, "OTZ: 5", "a; TZ : 6"]})
    assert prs.is_tz(df).tolist() == [True, True, False, False, False, True]
    # register rows have no such column (IDs with a source prefix): all False
    assert not prs.is_tz(pd.DataFrame({"GEM phase ID": ["MASTR:SEE1", "REPD:2"]})).any()
    assert len(prs.is_tz(pd.DataFrame({"x": []}))) == 0
    # step 8: GEM rows (or rows without IDs) and no such column: an error, not "no TZ row"
    with pytest.raises(ValueError, match="TransitionZero"):
        prs.is_tz(pd.DataFrame({"GEM phase ID": ["G1", "MASTR:SEE1"]}))
    with pytest.raises(ValueError):
        prs.is_tz(pd.DataFrame({"x": [1]}))


def test_tz_rows_are_dropped_and_reported():
    out = apply_nl()
    assert not prs.is_tz(out).any()
    s = prs.get_scaling(out)
    rec = s.countries.set_index("Country").loc["Netherlands"]
    assert rec["TZ rows"] == 2 and rec["TZ MW"] == pytest.approx(38.0)
    assert rec["Case"] == prs.REGIONAL
    assert len(s.dropped) == 2
    # The German row is untouched and has no scaling key.
    de = out[out["Country/Area"] == "Germany"]
    assert len(de) == 1 and prs.multiplier(de, 2020, 6, s).tolist() == [1.0]


def test_capacity_column_is_not_changed():
    before = nl_fleet()
    out = apply_nl()
    kept = before[~prs.is_tz(before)].set_index("GEM phase ID")["Capacity (MW)"]
    after = out[~out["GEM phase ID"].astype(str).str.startswith(prs.CARRIER_PREFIX)].set_index("GEM phase ID")
    pd.testing.assert_series_equal(after["Capacity (MW)"].sort_index(), kept.sort_index(), check_dtype=False)


# ------------------------------------------------------------------------------------ regional

@pytest.mark.parametrize("year,month", [(2016, 6), (2018, 12), (2019, 12), (2020, 12), (2023, 3), (2025, 12)])
def test_regional_scaling_hits_target_per_region_and_month(year, month):
    out = apply_nl()
    t = nl_targets()
    for region in ("Groningen", "Drenthe", "Utrecht"):
        target = prs.monthly_target(t[t["Region"] == region])[prs.month_index(pd.Period(year=year, month=month, freq="M"))]
        if np.isfinite(target):
            assert effective(out, "Netherlands", region, year, month, prs.MWP) == pytest.approx(target, rel=1e-9)


def test_target_is_linear_between_dates():
    t = nl_targets()
    g = prs.monthly_target(t[t["Region"] == "Groningen"])
    mid = g[prs.month_index(pd.Period("2017-12", "M"))]
    # 2014-12-31 -> 2020-12-31 is 2192 days; 2017-12-31 is 1096 days in.
    assert mid == pytest.approx(10.0 + 90.0 * 1096 / 2192)
    assert np.isnan(g[prs.month_index(pd.Period("2014-11", "M"))])


def test_mixed_ratings_are_converted_to_the_target_rating():
    out = apply_nl()
    s = prs.get_scaling(out)
    r = s.regions
    w = r[(r["Region"] == "Groningen") & (r["Month"] == "2019-06")]["Weights (MW)"].iloc[0]
    assert w == pytest.approx(10.0 * prs.DC_AC_RATIO + 20.0)  # MWac row converted to MWp


def test_2025_fleet_hits_december_2025_target():
    out = apply_nl()
    for region, target in (("Groningen", 200.0), ("Drenthe", 60.0), ("Utrecht", 12.0)):
        assert effective_2025(out, "Netherlands", region, prs.MWP) == pytest.approx(target)


def test_unmapped_province_takes_nearest_region():
    out = apply_nl()
    row = out[(out["State/Province"] == "Unknown")]
    assert row[prs.REGION_COL].iloc[0] == "Drenthe"


# ------------------------------------------------------------------------------------ fallbacks

def test_fallback_with_no_remaining_row_uses_region_point():
    out = apply_nl()
    s = prs.get_scaling(out)
    carriers = out[out[prs.REGION_COL].eq("Utrecht")]
    assert len(carriers) == 1
    c = carriers.iloc[0]
    assert str(c["GEM phase ID"]).startswith(prs.CARRIER_PREFIX)
    assert (c["Latitude"], c["Longitude"]) == prs.REGION_POINTS[("Netherlands", "Utrecht")]
    r = s.regions[s.regions["Region"] == "Utrecht"]
    assert set(r.loc[r["Fallback (MW)"] > 0, "Fallback"]) == {"region point"}
    assert r.loc[r["Month"] == "2025-12", "Fallback (MW)"].iloc[0] == pytest.approx(12.0)
    assert effective(out, "Netherlands", "Utrecht", 2018, 12, prs.MWP) == pytest.approx(4.0)
    assert np.isnan(r.loc[r["Month"] == "2018-11", "Target (MW)"].iloc[0])
    assert effective(out, "Netherlands", "Utrecht", 2018, 11, prs.MWP) == 0.0


def test_fallback_before_first_row_copies_the_next_rows():
    """Groningen has a target in December 2014 but its first remaining row starts in 2015 (a start
    year only: 1 July 2015 since step 15)."""
    out = apply_nl()
    s = prs.get_scaling(out)
    r = s.regions[(s.regions["Region"] == "Groningen") & (s.regions["Month"] == "2014-12")].iloc[0]
    assert r["Fallback"] == "rows of 2015-07" and r["Fallback (MW)"] == pytest.approx(10.0)
    assert effective(out, "Netherlands", "Groningen", 2014, 12, prs.MWP) == pytest.approx(10.0)
    copies = out[out["GEM phase ID"].astype(str).str.startswith(prs.CARRIER_PREFIX) & out[prs.REGION_COL].eq("Groningen")]
    assert len(copies) == 1 and copies["Status"].iloc[0] == "retired"
    assert pd.Timestamp(copies["End date"].iloc[0]) == pd.Timestamp("2015-06-30")
    # The copy is not in operation in July 2015, when the real row takes over.
    target = prs.monthly_target(nl_targets().query("Region == 'Groningen'"))
    assert effective(out, "Netherlands", "Groningen", 2015, 7, prs.MWP) == pytest.approx(
        target[prs.month_index(pd.Period("2015-07", "M"))])
    assert effective(out, "Netherlands", "Groningen", 2015, 3, prs.MWP) == pytest.approx(
        target[prs.month_index(pd.Period("2015-03", "M"))])


# ------------------------------------------------------------------------------------ national

def be_fleet() -> pd.DataFrame:
    return gem_rows([
        {"Country/Area": "Belgium", "Capacity (MW)": 10.0, "Start year": 2012, "Latitude": 50.8, "Longitude": 4.3},
        {"Country/Area": "Belgium", "Capacity (MW)": 30.0, "Start year": 2018, "Latitude": 51.0, "Longitude": 4.5,
         "Capacity Rating": "MWp/dc"},
        {"Country/Area": "Belgium", "Capacity (MW)": 60.0, "Start year": 2014, "Latitude": 50.9, "Longitude": 4.4,
         "Other IDs (unit/phase)": "TZ: 9"},
        # An undated operating row: in the 2025 fleet, never in the as-built fleet.
        {"Country/Area": "Belgium", "Capacity (MW)": 40.0, "Start year": np.nan, "Latitude": 50.7, "Longitude": 4.2},
    ])


EMPTY_TARGETS = pd.DataFrame(columns=prs.TARGET_COLUMNS)
# be_fleet in MWac-equivalent over the 2025 fleet: remaining 10 + 30 / 1.25 + 40 (undated) = 74, TZ 60.
BE_REM_AC, BE_TZ_AC = 10.0 + 30.0 / prs.DC_AC_RATIO + 40.0, 60.0
BE_M = (BE_REM_AC + BE_TZ_AC) / BE_REM_AC


def apply_be(fleet: pd.DataFrame | None = None, **kw) -> pd.DataFrame:
    return prs.apply(be_fleet() if fleet is None else fleet, EMPTY_TARGETS, lambda c: OPERATING, verbose=False, **kw)


def test_like_for_like_is_the_case_without_regional_targets():
    out = apply_be()
    rec = prs.get_scaling(out).countries.set_index("Country").loc["Belgium"]
    assert rec["Case"] == prs.LIKE_FOR_LIKE
    assert rec["m"] == pytest.approx(BE_M)
    assert rec["Remaining MWac-eq, 2025 fleet"] == pytest.approx(BE_REM_AC)
    assert rec["TZ MWac-eq, 2025 fleet"] == pytest.approx(BE_TZ_AC)


def test_like_for_like_keeps_the_2025_utility_capacity():
    """The 2025 utility capacity (MWac-eq) after equals that of the fleet with the TZ rows."""
    before = be_fleet()
    fleet = wind_fleet.in_pv_fleet_2025(before, OPERATING)
    v120 = float((prs.capacity(before) * prs.rating_factor(before["Capacity Rating"], prs.MWAC))[fleet].sum())
    out = apply_be()
    assert v120 == pytest.approx(BE_REM_AC + BE_TZ_AC)
    assert effective_2025(out, "Belgium", "Belgium", prs.MWAC) == pytest.approx(v120)
    rec = prs.get_scaling(out).countries.set_index("Country").loc["Belgium"]
    assert rec["Utility MWac-eq after"] == pytest.approx(rec["Utility MWac-eq before"])


@pytest.mark.parametrize("year,month,rows_mwac", [
    (2013, 6, 10.0),                      # only the 2012 row; the TZ row (2014) is gone
    (2015, 6, 10.0),                      # the TZ row would be in operation, but adds nothing
    (2018, 6, 10.0),                      # the 2018 MWp row (start year only) joins on 1 July (step 15)
    (2018, 7, 10.0 + 30.0 / 1.25),
    (2025, 12, 10.0 + 30.0 / 1.25),       # the undated row is in the 2025 fleet only
])
def test_like_for_like_timing_follows_the_remaining_rows(year, month, rows_mwac):
    out = apply_be()
    assert effective(out, "Belgium", "Belgium", year, month, prs.MWAC) == pytest.approx(BE_M * rows_mwac)


def test_like_for_like_factor_is_one_constant_in_every_month():
    s = prs.get_scaling(apply_be())
    i = s.keys.index("Belgium|Belgium")
    assert np.allclose(s.factors[i], BE_M) and s.factor_2025[i] == pytest.approx(BE_M)
    assert len(s.keys) == 1  # no fallback carrier rows


def test_like_for_like_counts_only_rows_with_coordinates():
    fleet = be_fleet()
    extra = gem_rows([{"Country/Area": "Belgium", "Capacity (MW)": 500.0, "Start year": 2015,
                       "Latitude": np.nan, "Longitude": np.nan, "Other IDs (unit/phase)": "TZ: 77"}])
    out = apply_be(pd.concat([fleet, extra], ignore_index=True))
    assert prs.get_scaling(out).countries.set_index("Country").loc["Belgium", "m"] == pytest.approx(BE_M)


def test_like_for_like_without_a_remaining_row_is_dropped_and_reported():
    fleet = gem_rows([
        {"Country/Area": "Slovenia", "Capacity (MW)": 20.0, "Start year": 2015, "Latitude": 46.0, "Longitude": 14.5,
         "Other IDs (unit/phase)": "TZ: 1"},
        # A remaining row that was retired before December 2025 is not in the 2025 fleet.
        {"Country/Area": "Slovenia", "Capacity (MW)": 5.0, "Start year": 2012, "Retired year": 2020,
         "Status": "retired", "Latitude": 46.1, "Longitude": 14.6},
    ])
    out = apply_be(fleet)
    s = prs.get_scaling(out)
    rec = s.countries.set_index("Country").loc["Slovenia"]
    assert rec["Case"] == prs.DROPPED and "no remaining utility row" in rec["Note"]
    assert rec["TZ MW"] == pytest.approx(20.0) and not np.isfinite(rec["m"])
    assert not s.keys and len(out) == 1
    assert (prs.multiplier(out, 2016, 1) == 1.0).all()


def test_country_with_unmodelled_pv_is_only_dropped():
    out = prs.apply(be_fleet(), EMPTY_TARGETS, lambda c: (), verbose=False)
    s = prs.get_scaling(out)
    rec = s.countries.set_index("Country").loc["Belgium"]
    assert rec["Case"] == prs.NONE and rec["TZ MW"] == pytest.approx(60.0)
    assert len(out) == 3 and not s.keys


def test_override_forces_the_case():
    out = apply_be(override={"Belgium": prs.DROPPED})
    assert prs.get_scaling(out).countries.set_index("Country").loc["Belgium", "Case"] == prs.DROPPED
    assert (prs.multiplier_2025(out) == 1.0).all()
    with pytest.raises(ValueError):
        apply_be(override={"Belgium": "national"})


# ------------------------------------------------------------------------------------ Dutch targets

def cbs_table(provinces=("Groningen", "Drenthe")) -> pd.DataFrame:
    """A small CBS table (kWp): 84783NED 2017-2019 (total, business), 85005NED 2019-2025 (total, large)."""
    import build_pv_targets as bpt
    rows = []
    large = {"Groningen": {2019: 300.0, 2022: 600.0, 2025: 900.0}, "Drenthe": {2019: 100.0, 2022: 400.0, 2025: 600.0}}
    bus = {"Groningen": {2017: 50.0, 2018: 100.0, 2019: 200.0}, "Drenthe": {2017: 100.0, 2018: 100.0, 2019: 100.0}}
    tot84 = {2017: 1000.0, 2018: 1500.0, 2019: 2000.0}
    tot85 = {2019: 2000.0, 2022: 3500.0, 2025: 5000.0}
    for y, v in tot84.items():
        rows.append(("84783NED", bpt.NL, y, bpt.CBS_TOTAL, v * 1000))
    for y, v in tot85.items():
        rows.append(("85005NED", bpt.NL, y, bpt.CBS_TOTAL, v * 1000))
    for p in provinces:
        for y, v in large[p].items():
            rows.append(("85005NED", p, y, bpt.CBS_LARGE, v * 1000))
        for y, v in bus[p].items():
            rows.append(("84783NED", p, y, bpt.CBS_BUSINESS, v * 1000))
    for y in tot85:
        rows.append(("85005NED", bpt.NL, y, bpt.CBS_LARGE, sum(large[p][y] for p in provinces) * 1000))
    t = pd.DataFrame(rows, columns=["table", "province", "year", "class", "kwp"])
    t["kw_inverter"] = np.nan
    return t


def test_dutch_target_shares_large_scale_pv_and_leaves_room_for_distributed():
    import build_pv_targets as bpt
    t, info = bpt.netherlands_targets(cbs_table(), 2000.0, pd.Series({"Groningen": 1.0, "Drenthe": 1.0}))
    t["Year"] = pd.to_datetime(t["Date"]).dt.year
    by = t.pivot_table(index="Year", columns="Region", values="MW")
    sigma = 1 - 2000.0 / 5000.0
    assert info["sigma"] == pytest.approx(sigma)
    total = {2017: 1000.0, 2018: 1500.0, 2019: 2000.0, 2022: 3500.0, 2025: 5000.0}
    for y, v in total.items():
        assert by.loc[y].sum() == pytest.approx(sigma * v)
    # Province shares from large-scale PV (field + roof) from 2019 ...
    assert by.loc[2025, "Groningen"] / by.loc[2025].sum() == pytest.approx(900 / 1500)
    # ... and before 2019 the 2019 large-scale PV moved with business PV.
    g, d = 300.0 * 100 / 200, 100.0 * 100 / 100
    assert by.loc[2018, "Groningen"] / by.loc[2018].sum() == pytest.approx(g / (g + d))
    assert set(t["Rating"]) == {prs.MWP}


def test_dutch_targets_extend_back_with_early_national_totals():
    """Step 15: national totals before CBS's first year (Eurostat 2008-2011 in the data), with the
    same sigma and CBS's first-year province shares."""
    import build_pv_targets as bpt
    early = pd.Series({2014: 300.0, 2015: 500.0, 2016: 800.0, 2017: 999.0})   # 2017 is CBS's: ignored
    t, info = bpt.netherlands_targets(cbs_table(), 2000.0, pd.Series({"Groningen": 1.0, "Drenthe": 1.0}),
                                      early=early, early_label="Eurostat x")
    base, _ = bpt.netherlands_targets(cbs_table(), 2000.0, pd.Series({"Groningen": 1.0, "Drenthe": 1.0}))
    t["Year"] = pd.to_datetime(t["Date"]).dt.year
    by = t.pivot_table(index="Year", columns="Region", values="MW")
    assert info["sigma"] == pytest.approx(0.6)
    for y, v in {2014: 300.0, 2015: 500.0, 2016: 800.0, 2017: 1000.0}.items():
        assert by.loc[y].sum() == pytest.approx(0.6 * v)
    for y in (2014, 2015, 2016):
        pd.testing.assert_series_equal(by.loc[y] / by.loc[y].sum(), by.loc[2017] / by.loc[2017].sum(), check_names=False)
    assert t[t["Year"] < 2017]["Source"].str.startswith("Eurostat x total PV x sigma 0.6000").all()
    assert t[t["Year"] >= 2017]["Source"].str.startswith("CBS").all()
    # From CBS's first year on, nothing changes.
    pd.testing.assert_frame_equal(t[t["Year"] >= 2017].drop(columns="Year").reset_index(drop=True), base)
    with pytest.raises(ValueError, match="fall"):
        bpt.netherlands_targets(cbs_table(), 2000.0, early=pd.Series({2015: 1200.0, 2016: 900.0}))


def test_early_national_totals_take_one_source_at_year_ends():
    import build_pv_targets as bpt
    off = pd.DataFrame({"Area": ["NL", "NL", "NL", "NL", "BE"], "Year": [2010, 2011, 2012, 2011, 2010],
                        "As of": ["2010-12-31", "2011-12-31", "2012-12-31", "2011-12-31", "2010-12-31"],
                        "Source": [bpt.EARLY_SOURCE, bpt.EARLY_SOURCE, bpt.EARLY_SOURCE, "ENTSO-E NGC", bpt.EARLY_SOURCE],
                        "Total (MW)": [90.0, 149.0, 287.0, 51.0, 5.0]})
    s = bpt.early_national_totals(off, 2012)
    assert s.to_dict() == {2010: 90.0, 2011: 149.0}


def test_dutch_targets_in_the_data_start_in_2008_and_rise():
    t = pd.read_csv(ROOT / "data" / "pv_regional_targets.csv")
    nl = t[t["Country"] == "Netherlands"].copy()
    nl["Year"] = pd.to_datetime(nl["Date"]).dt.year
    tot = nl.groupby("Year")["MW"].sum()
    assert int(tot.index.min()) == 2008 and (pd.to_datetime(nl["Date"]).dt.strftime("%m-%d") == "12-31").all()
    assert (np.diff(tot.to_numpy()) > 0).all()
    sigma = tot[2008] / 59.0
    np.testing.assert_allclose((tot.loc[2008:2011] / sigma).to_numpy(), [59.0, 69.0, 90.0, 149.0], rtol=1e-3)
    assert tot[2012] / sigma == pytest.approx(287.476, rel=1e-3)
    assert nl[nl["Year"] < 2012]["Source"].str.startswith("Eurostat nrg_inf_epcrw total PV x sigma").all()


def test_dutch_distributed_counts_in_the_model_s_units():
    """The model adds D per raw utility MW: with MWac rows (raw / MWp = 0.8) D counts 1.25 x in MWp."""
    import build_pv_targets as bpt
    _, info = bpt.netherlands_targets(cbs_table(), 2000.0, pd.Series({"Groningen": 0.8, "Drenthe": 0.8}))
    assert info["distributed_mwp_eq"] == pytest.approx(2500.0)
    assert info["sigma"] == pytest.approx(0.5)
    with pytest.raises(ValueError):
        bpt.netherlands_targets(cbs_table(), 6000.0)


def test_dutch_utility_plus_distributed_equals_cbs_total_in_the_model():
    """End to end: the targets on a fleet with mixed ratings; utility (MWp-eq) x the model's
    distributed scale (raw MW) equals CBS's total at every year end."""
    import build_pv_targets as bpt
    fleet = nl_fleet()
    fleet = fleet[~fleet["State/Province"].eq("Utrecht")]
    D = 2000.0
    targets, info = bpt.netherlands_targets(cbs_table(), D, bpt.nl_fleet_ratios(fleet, OPERATING))
    targets["Date"] = pd.to_datetime(targets["Date"])
    out = prs.apply(fleet, targets, lambda c: OPERATING, verbose=False)
    nl = out[out["Country/Area"] == "Netherlands"]
    s = prs.get_scaling(out)
    in25 = wind_fleet.in_pv_fleet_2025(nl, OPERATING)
    u25_raw = float((prs.capacity(nl) * prs.multiplier_2025(nl, s))[in25].sum())
    scale = (u25_raw + D) / u25_raw
    for y, v in {2019: 2000.0, 2022: 3500.0, 2025: 5000.0}.items():
        on = wind_fleet.in_operation(nl, y, 12, OPERATING)
        u = float((prs.capacity(nl) * prs.multiplier(nl, y, 12, s) * prs.rating_factor(nl["Capacity Rating"], prs.MWP))[on].sum())
        assert u * scale == pytest.approx(v, rel=1e-6)  # targets are written to 3 decimals


# ------------------------------------------------------------------------------------ REE labels

def test_ree_dates_and_labels(tmp_path):
    import json
    import build_pv_targets as bpt
    (tmp_path / "redata_national_2015_2019.json").write_text(json.dumps(
        {"included": [{"attributes": {"last-update": "2026-12-01T19:31:42.000+01:00"}}]}), encoding="utf-8")
    (tmp_path / "MANIFEST.json").write_text(json.dumps(
        [{"file": "renovables_2025_solar_fv.html", "retrieved": "2026-12-05T15:06:14+00:00"}]), encoding="utf-8")
    d = bpt.ree_dates(tmp_path)
    assert d["redata"] == "2026-12-01" and "2026-12-05" in d["report"]
    lab = bpt.ree_labels(d)
    assert lab["unchanged"].startswith("REE ") and "unchanged" in lab["unchanged"]
    assert lab["estimate"].startswith(bpt.REE_ESTIMATE) and "2026-12-01" in lab["estimate"]


def test_target_file_labels_ree_estimates():
    """In data/pv_regional_targets.csv only REE's own values (31 December 2025) name REE as the
    source; every other Spanish value is a CERFRES estimate; both give REE's update dates."""
    t = pd.read_csv(ROOT / "data" / "pv_regional_targets.csv")
    es = t[t["Country"] == "Spain"]
    own = es["Source"].str.startswith("REE ")
    assert own.any() and (es.loc[own, "Date"] == "2025-12-31").all()
    assert set(es.loc[own, "Region"]) == set(es["Region"])  # every community has its 2025 REE value
    assert es.loc[~own, "Source"].str.startswith("CERFRES estimate from REE figures").all()
    assert es.loc[~own, "Source"].str.contains("last update 20").all()
    assert es.loc[own, "Source"].str.contains("unchanged").all()
    nl = t[t["Country"] == "Netherlands"]
    cbs = nl["Date"] >= "2012-12-31"   # step 15: Eurostat's national totals before CBS's tables
    assert len(nl) and nl.loc[cbs, "Source"].str.startswith("CBS ").all() and not nl["Source"].str.contains("REE").any()
    assert nl.loc[~cbs, "Source"].str.startswith("Eurostat nrg_inf_epcrw ").all()


# ------------------------------------------------------------------------------------ step 11: placement

ALL = {"*": {"impute_undated": True, "max_scale": 3.0}}


def totals(df: pd.DataFrame, country: str) -> pd.Series:
    """MWac-eq per month (as built, rows with coordinates, carriers included) and in the PV 2025
    fleet ("2025 fleet"): what the power model is given."""
    p = df[df["Country/Area"] == country]
    s = prs.get_scaling(df)
    xy = prs._has_xy(p)
    cap = prs.capacity(p) * prs.rating_factor(p["Capacity Rating"], prs.MWAC) * xy
    act = prs.active_matrix(p, OPERATING) & xy[None, :]
    idx = s._index(p)
    F = np.ones((prs.N_MONTHS, len(p)))
    F[:, idx >= 0] = s.factors[idx[idx >= 0]].T
    out = pd.Series((act * F) @ cap, index=prs.MONTHS.astype(str))
    out["2025 fleet"] = float((cap * s.multiplier_2025(p))[wind_fleet.in_pv_fleet_2025(p, OPERATING) & xy].sum())
    return out


def assert_same_totals(a: pd.DataFrame, b: pd.DataFrame, country: str):
    ta, tb = totals(a, country), totals(b, country)
    assert tb.max() > 0
    np.testing.assert_allclose(ta.to_numpy(), tb.to_numpy(), rtol=1e-6, atol=1e-9 * tb.max())


def real_rows(df: pd.DataFrame, country: str) -> pd.DataFrame:
    p = df[df["Country/Area"] == country]
    return p[~p["GEM phase ID"].astype(str).str.startswith(prs.CARRIER_PREFIX)]


def grid_rows(df: pd.DataFrame, country: str) -> pd.DataFrame:
    p = df[df["Country/Area"] == country]
    return p[p["GEM phase ID"].astype(str).str.startswith(prs.CARRIER_PREFIX + "grid:")]


def hr_fleet(undated: bool = False) -> pd.DataFrame:
    """A like-for-like country with m = 150: 1 MW of remaining farms against 149 MW of TZ rows."""
    rows = [
        {"Country/Area": "Croatia", "Capacity (MW)": 0.6, "Start year": 2015, "Latitude": 45.8, "Longitude": 16.0},
        {"Country/Area": "Croatia", "Capacity (MW)": 0.4 * prs.DC_AC_RATIO, "Start year": 2019,
         "Capacity Rating": "MWp/dc", "Latitude": 43.5, "Longitude": 16.4},
        {"Country/Area": "Croatia", "Capacity (MW)": 149.0, "Start year": 2016, "Latitude": 45.0, "Longitude": 15.0,
         "Other IDs (unit/phase)": "TZ: 5"},
    ]
    if undated:
        rows.append({"Country/Area": "Croatia", "Capacity (MW)": 0.5, "Start year": np.nan, "Latitude": 45.3,
                     "Longitude": 14.4})
    return gem_rows(rows)


HR_CELLS = {"Croatia": pd.DataFrame({"cell": ["zg", "st", "ri"], "Latitude": [45.81, 43.51, 45.33],
                                     "Longitude": [15.98, 16.44, 14.44], "population": [6.0, 3.0, 1.0]})}


def apply_hr(fleet=None, placement=ALL, cells=HR_CELLS, **kw) -> pd.DataFrame:
    return prs.apply(hr_fleet() if fleet is None else fleet, EMPTY_TARGETS, lambda c: OPERATING, verbose=False,
                     placement=placement, cells=cells, **kw)


def test_like_for_like_m_150_no_real_farm_above_the_cap():
    before, after = apply_hr(placement={}), apply_hr()
    rec = prs.get_scaling(after).countries.set_index("Country").loc["Croatia"]
    assert rec["m"] == pytest.approx(150.0) and rec["Timing"] == prs.REMAINING
    assert rec["Largest multiplier before placement"] == pytest.approx(150.0)
    assert rec["Placement"].startswith("step 11")
    # before: the two farms carry 150 times their capacity; after: at most 3
    assert not prs.farm_check(before, "Croatia", OPERATING, 3.0)["Within cap"].all()
    chk = prs.farm_check(after, "Croatia", OPERATING, 3.0)
    assert len(chk) == 2 and chk["Within cap"].all()
    assert chk["Multiplier 2025 fleet"].max() == pytest.approx(3.0)
    # the excess on the grid points, population-weighted (6 : 3 : 1), flagged as carriers
    g = grid_rows(after, "Croatia")
    assert len(g) == 3 and g["Source"].eq(prs.GRID_SOURCE).all()
    m = prs.multiplier_2025(g, prs.get_scaling(after))
    mw = prs.capacity(g) * m
    assert mw.sum() == pytest.approx(150.0 - 3.0 * 1.0)
    assert sorted(np.round(mw / mw.sum(), 6)) == [0.1, 0.3, 0.6]
    # totals unchanged in every month and in the 2025 fleet
    assert_same_totals(after, before, "Croatia")
    # the remaining rows keep their capacity (the multiplier carries the scaling)
    pd.testing.assert_series_equal(real_rows(after, "Croatia")["Capacity (MW)"].reset_index(drop=True),
                                   real_rows(before, "Croatia")["Capacity (MW)"].reset_index(drop=True))


def test_like_for_like_undated_farm_first_flagged_totals_unchanged():
    import farm_placement as fp

    before, after = apply_hr(hr_fleet(undated=True), placement={}), apply_hr(hr_fleet(undated=True))
    assert_same_totals(after, before, "Croatia")
    imp = fp.imputed_mask(after)
    assert imp.sum() == 1 and after.loc[imp, "Source"].str.endswith(fp.IMPUTED_NOTE).all()
    s = prs.get_scaling(after)
    assert s.imputed["Imputed month"].notna().all()
    # imputed: in the as-built fleet from its imputed month, under the cap like the other farms
    assert prs.farm_check(after, "Croatia", OPERATING, 3.0)["Within cap"].all()
    assert pd.Timestamp(after.loc[imp, "Start date"].iloc[0]).year >= 2015


def test_like_for_like_undated_farm_that_fits_nowhere_stays_in_the_2025_fleet():
    """Without room (m close to 1), an undated farm keeps its place in the 2025 fleet, as like for like
    had it (step 6b's Italy gives such a farm factor 0)."""
    fleet = gem_rows([
        {"Country/Area": "Denmark", "Capacity (MW)": 100.0, "Start year": 2015, "Latitude": 55.5, "Longitude": 9.5},
        {"Country/Area": "Denmark", "Capacity (MW)": 50.0, "Start year": np.nan, "Latitude": 56.0, "Longitude": 9.0},
        {"Country/Area": "Denmark", "Capacity (MW)": 15.0, "Start year": 2016, "Latitude": 55.0, "Longitude": 10.0,
         "Other IDs (unit/phase)": "TZ: 1"},
    ])
    before, after = apply_hr(fleet, placement={}), apply_hr(fleet)
    assert_same_totals(after, before, "Denmark")
    und = after[(after["Country/Area"] == "Denmark") & (prs.capacity(after) == 50.0)]
    assert pd.isna(und["Start date"].iloc[0])                      # 15 MW of room < 50 MW: not imputed
    assert prs.multiplier_2025(und, prs.get_scaling(after))[0] == pytest.approx(165.0 / 150.0)
    assert grid_rows(after, "Denmark").empty                       # m = 1.1: within the cap, no grid point


def hr_shape() -> dict:
    # the official total from 2012: the shape timing starts before the first remaining farm (2015)
    return {"Croatia": pd.DataFrame({"Date": pd.to_datetime(["2012-12-31", "2016-12-31", "2020-12-31", "2025-12-31"]),
                                     "MW": [10.0, 40.0, 100.0, 300.0]})}


def test_official_shape_m_150_no_real_farm_above_the_cap_and_no_copies():
    before = apply_hr(placement={}, shape=hr_shape())
    after = apply_hr(shape=hr_shape())
    rec = prs.get_scaling(after).countries.set_index("Country").loc["Croatia"]
    assert rec["Timing"] == prs.SHAPE and rec["Largest multiplier before placement"] > 100
    # before: copies of the 2015 farm carry the shape from December 2012; after: grid points
    copies = real_rows(before, "Croatia").shape[0] < before[before["Country/Area"] == "Croatia"].shape[0]
    assert copies
    assert not after["GEM phase ID"].astype(str).str.match(r"^PVSCALE:G\d").any()
    assert prs.farm_check(after, "Croatia", OPERATING, 3.0)["Within cap"].all()
    assert_same_totals(after, before, "Croatia")
    t = totals(after, "Croatia")
    assert t["2012-12"] == pytest.approx(150.0 * 10.0 / 300.0) and t["2025-12"] == pytest.approx(150.0)
    g = grid_rows(after, "Croatia")
    s = prs.get_scaling(after)
    assert (prs.capacity(g) * prs.multiplier(g, 2012, 12, s)).sum() == pytest.approx(5.0)   # no farm yet: all on the grid


def test_grid_rows_without_2025_capacity_end_after_their_last_month():
    """m = 3 (within the cap in 2025), but the shape asks for more than 3 x the 10 MW farm in 2019."""
    fleet = gem_rows([
        {"Country/Area": "Croatia", "Capacity (MW)": 10.0, "Start year": 2012, "Latitude": 45.8, "Longitude": 16.0},
        {"Country/Area": "Croatia", "Capacity (MW)": 40.0, "Start year": 2020, "Latitude": 43.5, "Longitude": 16.4},
        {"Country/Area": "Croatia", "Capacity (MW)": 100.0, "Start year": 2016, "Latitude": 45.0, "Longitude": 15.0,
         "Other IDs (unit/phase)": "TZ: 5"},
    ])
    before, after = apply_hr(fleet, placement={}, shape=hr_shape()), apply_hr(fleet, shape=hr_shape())
    assert_same_totals(after, before, "Croatia")
    assert prs.farm_check(after, "Croatia", OPERATING, 3.0)["Within cap"].all()
    g = grid_rows(after, "Croatia")
    assert len(g) == 3 and g["Status"].eq("retired").all()
    assert pd.Timestamp(g["End date"].iloc[0]) == pd.Timestamp("2020-06-30")   # the 2020 farm joins on 1 July
    assert not wind_fleet.in_pv_fleet_2025(g, OPERATING).any()


def test_regional_path_is_placed_with_totals_per_region_unchanged():
    nl_cells = {"Netherlands": pd.DataFrame({"cell": ["gr", "dr", "ut"], "Latitude": [53.22, 52.99, 52.09],
                                             "Longitude": [6.57, 6.56, 5.12], "population": [2.0, 1.0, 5.0]})}
    before = apply_nl(placement={})
    after = apply_nl(placement=ALL, cells=nl_cells)
    assert not prs.farm_check(before, "Netherlands", OPERATING, 3.0)["Within cap"].all()
    assert prs.farm_check(after, "Netherlands", OPERATING, 3.0)["Within cap"].all()
    assert_same_totals(after, before, "Netherlands")
    for region in ("Groningen", "Drenthe", "Utrecht"):
        for y, mo in ((2014, 12), (2016, 6), (2020, 12), (2025, 12)):
            assert effective(after, "Netherlands", region, y, mo, prs.MWP) == pytest.approx(
                effective(before, "Netherlands", region, y, mo, prs.MWP), rel=1e-9, abs=1e-9)
        assert effective_2025(after, "Netherlands", region, prs.MWP) == pytest.approx(
            effective_2025(before, "Netherlands", region, prs.MWP))
    # Utrecht has no remaining row: its capacity on its own cell (nearest anchor: its region point)
    g = grid_rows(after, "Netherlands")
    assert set(g.loc[g[prs.REGION_COL] == "Utrecht", "Latitude"]) == {52.09}
    # the German row (no TZ rows) is untouched
    assert prs.multiplier(after[after["Country/Area"] == "Germany"], 2020, 6).tolist() == [1.0]


def test_country_without_cells_uses_its_farms_boxes():
    after = apply_hr(cells=None)
    g = grid_rows(after, "Croatia")
    assert len(g) and g["GEM phase ID"].str.contains(":box:").all()
    assert prs.farm_check(after, "Croatia", OPERATING, 3.0)["Within cap"].all()
    assert_same_totals(after, apply_hr(placement={}), "Croatia")


def test_cells_can_be_read_on_first_use():
    seen = []

    def cells(country, deg):
        seen.append((country, deg))
        return HR_CELLS.get(country)

    a = prs.apply(hr_fleet(), EMPTY_TARGETS, lambda c: OPERATING, verbose=False, placement=ALL, cells=cells)
    assert seen == [("Croatia", 0.25)]
    assert set(grid_rows(a, "Croatia")["Latitude"]) == set(HR_CELLS["Croatia"]["Latitude"])


# ------------------------------------------------------------------------------------ the switch

def test_switch_off_gives_the_old_fleet():
    pytest.importorskip("pvlib")
    pytest.importorskip("turbine_models")
    import weather_energy_monthly as wem

    raw = nl_fleet().drop(columns=fleet_sources.PV_CAPACITY_COLUMNS + fleet_sources.DATE_COLUMNS
                          + fleet_sources.SOURCE_COLUMNS)
    off = wem.load_pv_tracker(sources={}, gem=raw, drop_tz=False, verbose=False)
    old = fleet_sources.standardize(raw, fleet_sources.PV,
                                    source=fleet_sources.gem_source_label(wem.config.SOLAR_TRACKER_CSV))
    old = wem.add_bidding_zones(old, wem.LOCATION_COLS_PV)
    pd.testing.assert_frame_equal(off, old)
    assert prs.get_scaling(off) is None
    assert (prs.multiplier(off, 2020, 1) == 1.0).all() and (prs.multiplier_2025(off) == 1.0).all()


def test_switch_on_drops_and_scales_in_load_pv_tracker():
    pytest.importorskip("pvlib")
    pytest.importorskip("turbine_models")
    import weather_energy_monthly as wem

    raw = nl_fleet().drop(columns=fleet_sources.PV_CAPACITY_COLUMNS + fleet_sources.DATE_COLUMNS
                          + fleet_sources.SOURCE_COLUMNS)
    dist = pd.DataFrame({"Country/Area": ["Netherlands"], "Status": ["operating"], "Capacity (MW)": [100.0]})
    on = wem.load_pv_tracker(sources={}, gem=raw, drop_tz=True, targets=nl_targets(), tz_scaling={}, verbose=False)
    assert not prs.is_tz(on).any()
    s = prs.get_scaling(on)
    assert s is not None and "Netherlands|Groningen" in s.keys
    # The distributed scale uses the effective 2025 capacity.
    fleet, scale = wem.select_pv_fleet(on, dist, "Netherlands", "Netherlands (NL)")
    u25 = float((prs.capacity(fleet) * prs.multiplier_2025(fleet, s))[wem.pv_fleet_2025_mask(fleet, "Netherlands")].sum())
    assert scale == pytest.approx((u25 + 100.0) / u25)
