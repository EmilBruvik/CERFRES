"""Steps 16 and 17: the pure functions of scripts/benchmark_datasets.py (hourly averaging, capacity
interpolation, zone weighting, label alignment, metrics; calibration with the test year excluded,
Eurostat capacity first, the wind loss) and of scripts/fetch_pecd.py (requests)."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import benchmark_datasets as bd  # noqa: E402
import fetch_pecd  # noqa: E402


def utc(s):
    return pd.Timestamp(s, tz="UTC")


# ------------------------------------------------------------------ hourly averaging

def test_hourly_means_quarter_hours_and_validity():
    t = pd.date_range("2015-01-01 00:00", periods=8, freq="15min", tz="UTC")
    df = pd.DataFrame({"code": "AT", "tech": "onshore", "time": t, "res": "PT15M",
                       "mw": [1.0, 2.0, 3.0, 4.0, 10.0, np.nan, 10.0, 10.0]})
    h = bd.hourly_means(df, ["code", "tech"]).set_index("hour")
    assert h.loc[utc("2015-01-01 00:00"), "mw"] == pytest.approx(2.5)
    assert bool(h.loc[utc("2015-01-01 00:00"), "valid"])
    # a missing quarter: the mean of the rest, but the hour is not valid
    assert not bool(h.loc[utc("2015-01-01 01:00"), "valid"])


def test_hourly_means_half_hours_and_hourly_pass_through():
    t = pd.date_range("2015-07-01 10:00", periods=2, freq="30min", tz="UTC")
    a = pd.DataFrame({"code": "GB", "tech": "pv", "time": t, "res": "PT30M", "mw": [100.0, 200.0]})
    b = pd.DataFrame({"code": "DE", "tech": "pv", "time": [utc("2015-07-01 10:00")], "res": "PT60M", "mw": [7.0]})
    h = bd.hourly_means(pd.concat([a, b]), ["code", "tech"]).set_index(["code", "hour"])
    assert h.loc[("GB", utc("2015-07-01 10:00")), "mw"] == pytest.approx(150.0)
    assert h.loc[("DE", utc("2015-07-01 10:00")), "mw"] == pytest.approx(7.0)
    assert h["valid"].all()


def test_hourly_means_unknown_resolution():
    df = pd.DataFrame({"code": "X", "tech": "pv", "time": [utc("2015-01-01")], "res": "PT5M", "mw": [1.0]})
    with pytest.raises(ValueError):
        bd.hourly_means(df, ["code", "tech"])


# ------------------------------------------------------------------ capacity interpolation

def test_interpolate_capacity_linear_between_year_ends():
    hours = pd.DatetimeIndex([utc("2015-01-01 00:00"), utc("2015-07-02 11:30"), utc("2015-12-31 23:00")])
    c = bd.interpolate_capacity({2014: 100.0, 2015: 200.0}, hours)
    assert c[0] == pytest.approx(100.0, abs=0.01)          # the middle of the first hour: just after 2014's end
    assert c[1] == pytest.approx(150.0, abs=0.2)           # half way through the year
    assert c[2] == pytest.approx(200.0, abs=0.01)


def test_interpolate_capacity_needs_both_ends():
    hours = pd.DatetimeIndex([utc("2015-06-01")])
    assert np.isnan(bd.interpolate_capacity({2015: 200.0}, hours)[0])
    assert np.isnan(bd.interpolate_capacity({}, hours)[0])


# ------------------------------------------------------------------ zone weighting

def test_zone_weights_from_capacity_and_flat_fallback():
    w, flat = bd.zone_weights(pd.Series({"DE01": 30.0, "DE02": 10.0}), ["DE01", "DE02", "DE03"])
    assert not flat
    assert list(w.round(3)) == [0.75, 0.25, 0.0]
    w2, flat2 = bd.zone_weights(pd.Series(dtype=float), ["A", "B"])
    assert flat2 and list(w2) == [0.5, 0.5]


def test_zone_weighted_mean_drops_hours_with_a_missing_weighted_zone():
    v = pd.DataFrame({"A": [0.2, np.nan, 0.4], "B": [0.6, 0.5, 0.0], "C": [np.nan, np.nan, np.nan]})
    w = pd.Series({"A": 0.25, "B": 0.75, "C": 0.0})
    m = bd.zone_weighted_mean(v, w)
    assert m.iloc[0] == pytest.approx(0.5)
    assert np.isnan(m.iloc[1])                             # A weighted but missing
    assert m.iloc[2] == pytest.approx(0.1)                 # C has no weight: its NaN does not matter


def test_pecd_wind_country_leaves_northern_ireland_out_of_gb():
    idx = pd.date_range("2020-01-01", periods=2, freq="h", tz="UTC")
    zones = pd.DataFrame({"UK01": [0.2, 0.4], "UKNI": [0.9, 0.9], "DE01": [0.1, 0.3]}, index=idx)
    cap = pd.DataFrame({"code": ["GB", "GB", "DE"], "tech": "onshore", "zone": ["UK01", "UKNI", "DE01"],
                        "mw": [100.0, 50.0, 10.0]})
    c, w = bd.pecd_wind_country(zones, cap, "onshore")
    assert list(c["GB"]) == pytest.approx([0.2, 0.4])
    assert "UKNI" not in set(w["zone"])


# ------------------------------------------------------------------ label alignment

def test_instant_to_interval_is_the_trapezoid_of_the_hour():
    idx = pd.date_range("2015-01-01 01:00", periods=4, freq="h", tz="UTC")
    s = pd.Series([0.0, 1.0, 3.0, 5.0], index=idx)
    m = bd.instant_to_interval(s)
    assert list(m.iloc[:3]) == pytest.approx([0.5, 2.0, 4.0])
    assert np.isnan(m.iloc[3])                              # x(t + 1h) missing


def test_end_to_start_moves_the_label_one_hour_back():
    idx = pd.date_range("2015-06-01 12:00", periods=2, freq="h", tz="UTC")
    s = bd.end_to_start(pd.Series([1.0, 2.0], index=idx))
    assert s.index[0] == utc("2015-06-01 11:00")


def test_best_lag_finds_a_known_shift():
    idx = pd.date_range("2015-01-01", periods=500, freq="h", tz="UTC")
    rng = np.random.default_rng(1)
    x = pd.Series(np.convolve(rng.normal(size=520), np.ones(6) / 6, "same")[:500], index=idx)
    mod = x.copy()
    mod.index = mod.index + pd.Timedelta(hours=2)          # model labels 2 h late
    lag, table = bd.best_lag([(x, mod)], lags=range(-3, 4))
    assert lag == 2
    assert table[2] == pytest.approx(1.0)


def test_daylight_noon_and_midnight():
    hours = pd.DatetimeIndex([utc("2015-06-21 11:00"), utc("2015-06-21 23:00")])
    assert list(bd.daylight(hours, 50.0, 10.0)) == [True, False]


# ------------------------------------------------------------------ metrics

def test_metrics_values():
    m = bd.metrics([0.2, 0.4, 0.6, np.nan], [0.1, 0.5, 0.3, 0.2])
    assert m["n"] == 3
    assert m["bias"] == pytest.approx((0.1 - 0.1 + 0.3) / 3)
    assert m["nbias"] == pytest.approx(m["bias"] / 0.3)
    assert m["mae"] == pytest.approx(0.5 / 3)
    assert m["rmse"] == pytest.approx(np.sqrt((0.01 + 0.01 + 0.09) / 3))
    assert m["r"] == pytest.approx(np.corrcoef([0.2, 0.4, 0.6], [0.1, 0.5, 0.3])[0, 1])


def test_fractional_bias_as_the_paper():
    assert bd.fractional_bias([2.0, 0.0], [1.0, 0.0]) == pytest.approx(2 * 1 / 3)


def test_daily_means_need_24_hours_in_every_column():
    idx = pd.date_range("2015-01-01", periods=48, freq="h", tz="UTC")
    df = pd.DataFrame({"obs": 1.0, "mod": 2.0}, index=idx)
    df.iloc[30, 1] = np.nan
    d = bd.daily_means(df)
    assert d.loc[utc("2015-01-01"), "mod"] == 2.0
    assert d.loc[utc("2015-01-02")].isna().all()


def test_pecd_pv_mix_weights():
    s = {k: pd.Series([v]) for k, v in {"60": 0.2, "61": 0.4, "62": 0.5, "63": 0.7}.items()}
    m = bd.pecd_pv_mix(s, w_dist=2.0, w_track=1.0, w_fixed=1.0)
    assert m.iloc[0] == pytest.approx((2 * 0.3 + 0.7 + 0.5) / 4)


def test_usability_reasons():
    assert bd.usability(0.95, 1000, 1100, 200, 300, 0.0) == []
    why = bd.usability(0.80, 1000, 2000, np.nan, 300, 0.05)
    assert len(why) == 4


def test_fix_code():
    assert bd.fix_code("UK") == "GB" and bd.fix_code("EL") == "GR" and bd.fix_code("DE") == "DE"


# ------------------------------------------------------------------ fetch_pecd requests

def test_fetch_pecd_requests():
    r = fetch_pecd.request_for("won", 2015)
    assert r["technology"] == ["30"] and r["energy_scenario"] == ["resource_grade_b"]
    assert r["spatial_resolution"] == ["peon"] and r["year"] == ["2015"] and r["pecd_version"] == "pecd4_2"
    assert fetch_pecd.request_for("pv", 2020)["technology"] == ["60", "61", "62", "63"]
    assert "year" not in fetch_pecd.request_for("masks", None)
    plan = fetch_pecd.plan([2015, 2020])
    assert plan[-1] == ("masks", None) and len(plan) == 7
    assert fetch_pecd.file_name("won", 2015) == "pecd42_2015_won.zip"
    with pytest.raises(ValueError):
        fetch_pecd.request_for("won", None)


# ------------------------------------------------------------------ step 17: calibration

def _hours(year, month, n):
    return pd.date_range(f"{year}-{month:02d}-01", periods=n, freq="h", tz="UTC")


def test_training_years_never_hold_the_test_year():
    assert bd.training_years(2023) == [2015, 2016, 2017, 2018, 2019, 2020, 2021, 2022, 2024, 2025]
    with pytest.raises(SystemExit):
        bd.training_years(2023, [2022, 2023], preliminary=True)
    with pytest.raises(SystemExit):           # other years only for a preliminary table
        bd.training_years(2023, [2022, 2024])
    assert bd.training_years(2023, [2024, 2022], preliminary=True) == [2022, 2024]


def test_missing_training_months():
    miss = bd.missing_training_months({2022: [1, 7], 2024: [1]}, [1, 7])
    assert miss == {2024: [7]}
    assert bd.missing_training_months({2022: [1, 2, 7]}, [1, 7]) == {}


def test_calibration_factor_is_the_ratio_of_sums_over_all_training_years():
    # two training years, January: obs 0.3 everywhere; model 0.6 in one year and 0.4 in the other
    t1, t2 = _hours(2022, 1, 10), _hours(2024, 1, 30)
    s1 = bd.calibration_sums(pd.DataFrame({"DE": 0.3}, index=t1), pd.DataFrame({"DE": 0.6}, index=t1), ["DE"])
    s2 = bd.calibration_sums(pd.DataFrame({"DE": 0.3}, index=t2), pd.DataFrame({"DE": 0.4}, index=t2), ["DE"])
    s1["year"], s2["year"] = 2022, 2024
    f = bd.calibration_factors(pd.concat([s1, s2]))
    r = f.set_index(["code", "month"]).loc[("DE", 1)]
    # (10 * 0.3 + 30 * 0.3) / (10 * 0.6 + 30 * 0.4) = 12 / 18 (pooled hours, not a mean of yearly ratios)
    assert r["factor"] == pytest.approx(12 / 18)
    assert r["n_years"] == 2 and r["years"] == "2022 2024" and r["n_hours"] == 40


def test_calibration_uses_only_hours_valid_in_both_and_only_given_countries():
    t = _hours(2022, 7, 4)
    obs = pd.DataFrame({"FR": [0.2, np.nan, 0.2, 0.2], "XX": 0.5}, index=t)
    mod = pd.DataFrame({"FR": [0.4, 0.4, np.nan, 0.4], "XX": 0.1}, index=t)
    s = bd.calibration_sums(obs, mod, ["FR"])
    assert list(s["code"]) == ["FR"] and int(s["n_hours"].iloc[0]) == 2
    assert s["sum_obs"].iloc[0] == pytest.approx(0.4) and s["sum_mod"].iloc[0] == pytest.approx(0.8)


def test_apply_calibration_by_calendar_month_without_cap():
    t = pd.DatetimeIndex([utc("2023-01-15 12:00"), utc("2023-07-15 12:00")])
    mod = pd.DataFrame({"DE": [0.5, 0.5], "PL": [0.2, 0.2]}, index=t)
    fac = pd.DataFrame({"code": ["DE", "DE"], "month": [1, 7], "factor": [3.0, 0.5]})
    out = bd.apply_calibration(mod, fac)
    assert list(out["DE"]) == [1.5, 0.25]          # no cap at 1
    assert "PL" not in out.columns                 # no factor: no calibrated value


# ------------------------------------------------------------------ step 17: Eurostat capacity first

def test_eurostat_first_and_differences():
    eu = {2022: 1000.0, 2023: 0.0}
    other = {2022: 1200.0, 2023: 1500.0, 2024: 1600.0}
    ye, src = bd.eurostat_first(eu, {2022: "Eurostat nrg_inf_epcrw"}, other, {2022: "A", 2023: "A", 2024: "B"})
    assert ye == {2022: 1000.0, 2023: 1500.0, 2024: 1600.0}   # a zero is not a value
    assert src[2022].startswith("Eurostat") and src[2023] == "A"
    d = bd.capacity_differences(eu, other, {2022: "A"})
    assert len(d) == 1 and d[0]["year_end"] == 2022
    assert d[0]["ratio_eurostat_other"] == pytest.approx(1000 / 1200) and d[0]["differs_over_15pct"]


def test_restricted_capacity_takes_eurostats_total():
    t = pd.DataFrame({"Source": ["Eurostat nrg_inf_epcrw", "Eurostat nrg_inf_epcrw", "ENTSO-E NGC"],
                      "As of": ["2014-12-31", "2015-12-31", "2014-12-31"],
                      "Onshore (MW)": [np.nan, np.nan, 700.0], "Offshore (MW)": [np.nan, np.nan, 0.0],
                      "Total (MW)": [600.0, 610.0, 700.0]})
    total = bd.eurostat_total_onshore(t)
    assert total == {2014: 600.0, 2015: 610.0}
    ye, src = bd.replace_restricted({2014: 700.0, 2015: 720.0, 2016: 730.0},
                                    {2014: "ENTSO-E NGC", 2015: "Energy-Charts", 2016: "ENTSO-E NGC"}, total)
    assert ye == {2014: 600.0, 2015: 720.0, 2016: 730.0}   # an open source stays; 2016 has no total
    assert src == {2014: "Eurostat nrg_inf_epcrw (total)", 2015: "Energy-Charts", 2016: "ENTSO-E NGC"}
    t.loc[2, "Offshore (MW)"] = 30.0
    assert bd.eurostat_total_onshore(t) == {}   # the total could hold offshore wind


def test_entsoe_folder_is_the_one_in_config():
    import config

    assert bd.DEFAULTS["entsoe_dir"] == config.ACTUAL_GENERATION_DIR


# ------------------------------------------------------------------ step 17: wind loss in the benchmark

def test_wind_loss_factor_from_file_attributes():
    import wind_losses as wl
    assert wl.WIND_OTHER_LOSSES == 0.10
    assert wl.file_wind_factor({}, want_losses=True) == pytest.approx(0.9)
    assert wl.file_wind_factor({}, want_losses=False) == 1.0
    done = wl.loss_attrs()
    assert wl.file_wind_factor(done, want_losses=True) == 1.0
    assert wl.file_wind_factor(done, want_losses=False) == pytest.approx(1 / 0.9)


# ------------------------------------------------------------------ step 18: PV DC basis

def _pv_table(rows):
    cols = ["Country", "Area", "Year", "As of", "Onshore (MW)", "Offshore (MW)", "Total (MW)", "AC/DC", "Source",
            "URL", "Retrieved", "Licence", "Redistributable", "Note"]
    out = []
    for area, src, as_of, mw, basis, note in rows:
        out.append({"Country": area, "Area": area, "Year": int(as_of[:4]), "As of": as_of, "Onshore (MW)": np.nan,
                    "Offshore (MW)": np.nan, "Total (MW)": mw, "AC/DC": basis, "Source": src, "URL": "",
                    "Retrieved": "", "Licence": "", "Redistributable": "yes", "Note": note})
    return pd.DataFrame(out, columns=cols)


ROOF = "includes rooftop PV: yes"
EU = bd.EUROSTAT_CAPACITY
EMPTY_FB = pd.DataFrame(columns=["year", "source", "mw", "basis"])


def test_pv_stated_rows_reads_energy_charts_note():
    t = _pv_table([("DE", "Energy-Charts", "2022-12-31", 62953.0, np.nan, f"Solar AC; Solar DC 67844 MW; {ROOF} (all PV)"),
                   ("DE", EU, "2022-12-31", 61188.0, "AC", f"x; {ROOF}"),
                   ("DE", EU, "2021-12-31", 0.0, "AC", ROOF),
                   ("DE", EU, "2020-12-31", 500.0, "DC", "not used in QA: printed value")])
    r = bd.pv_stated_rows(t, "DE").set_index("source")
    assert r.loc["Energy-Charts", "basis"] == "AC"      # Germany: AC because the Note also gives Solar DC
    at = _pv_table([("AT", "Energy-Charts", "2025-12-31", 9770.0, np.nan, "Solar AC; includes rooftop PV: assumed")])
    assert bd.pv_stated_rows(at, "AT")["basis"].tolist() == [""]   # elsewhere "Solar AC" is a series name
    assert r.loc["Energy-Charts (Solar DC in Note)", "mw"] == pytest.approx(67844.0)
    assert r.loc["Energy-Charts (Solar DC in Note)", "basis"] == "DC"
    assert r.loc["Energy-Charts (Solar DC in Note)", "rooftop"] == "yes"
    assert len(r) == 3  # the zero and the "not used in QA" rows are dropped


def test_pv_dc_ratios_same_source_first_and_rejections():
    t = _pv_table([("DE", "Energy-Charts", "2022-12-31", 1000.0, np.nan, f"Solar AC; Solar DC 1100 MW; {ROOF}"),
                   ("DE", EU, "2022-12-31", 1050.0, "AC", ROOF),
                   ("BG", "NAT", "2021-12-31", 800.0, "AC", "includes rooftop PV: assumed"),
                   ("BG", EU, "2021-12-31", 1000.0, "DC", ROOF),
                   ("XX", EU, "2021-12-31", 2000.0, "DC", ROOF),
                   ("XX", "NAT", "2021-12-31", 1000.0, "AC", ROOF)])
    de, rej_de = bd.pv_dc_ratios(bd.pv_stated_rows(t, "DE"))
    assert de[2022][0] == pytest.approx(1.1) and de[2022][2] == "Energy-Charts"   # the same source's pair
    assert rej_de == []
    bg, rej_bg = bd.pv_dc_ratios(bd.pv_stated_rows(t, "BG"))
    assert bg == {} and "coverage" in rej_bg[0]["reason"]
    xx, rej_xx = bd.pv_dc_ratios(bd.pv_stated_rows(t, "XX"))
    assert xx == {} and "outside" in rej_xx[0]["reason"]   # 2.0 > 1.6


def test_nearest_ratio_tie_takes_later_year():
    r = {2018: (1.1, "a", "b"), 2022: (1.2, "a", "b")}
    assert bd.nearest_ratio(r, 2020)[:2] == (1.2, 2022)
    assert bd.nearest_ratio(r, 2019)[:2] == (1.1, 2018)
    assert bd.nearest_ratio({}, 2020) is None


def test_pv_dc_by_basis_rule_order():
    t = _pv_table([("DE", EU, "2021-12-31", 60000.0, "DC", ROOF),
                   ("DE", "Energy-Charts", "2021-12-31", 55000.0, np.nan, f"Solar AC; Solar DC 59000 MW; {ROOF}"),
                   ("DE", EU, "2022-12-31", 61000.0, "AC", ROOF),
                   ("DE", "Energy-Charts", "2022-12-31", 62000.0, np.nan, f"Solar AC; Solar DC 68200 MW; {ROOF}"),
                   ("SK", EU, "2022-12-31", 600.0, "AC", ROOF),
                   ("IT", EU, "2022-12-31", 24000.0, "AC", ROOF),
                   ("IT", "Terna", "2022-12-31", 25000.0, "DC", ROOF),
                   ("IT", EU, "2019-12-31", 20000.0, "DC", ROOF)])
    rows = bd.pv_stated_rows(t, "DE")
    ratios, _ = bd.pv_dc_ratios(rows)
    ye, src, det = bd.pv_dc_by_basis(rows, EMPTY_FB, True, ratios)
    assert ye[2021] == pytest.approx(60000.0)            # rule 1: Eurostat DC before Energy-Charts DC
    assert ye[2022] == pytest.approx(68200.0)            # rule 1: Energy-Charts DC (Eurostat states AC)
    assert det[0]["rule"].startswith("1") and det[1]["rule"].startswith("1")
    rows = bd.pv_stated_rows(t, "SK")
    ye, src, det = bd.pv_dc_by_basis(rows, EMPTY_FB, False, {})
    assert ye[2022] == pytest.approx(750.0) and det[0]["rule"].startswith("3")   # x 1.25
    ye, src, det = bd.pv_dc_by_basis(rows, EMPTY_FB, False, {2020: (1.1, "d", "a")})
    assert ye[2022] == pytest.approx(660.0) and det[0]["rule"].startswith("2") and det[0]["ratio_year"] == 2020
    rows = bd.pv_stated_rows(t, "IT")
    ye, _, det = bd.pv_dc_by_basis(rows, EMPTY_FB, True, {})
    assert ye[2022] == pytest.approx(25000.0) and det[1]["source"] == "Terna"   # national DC before Eurostat AC
    assert ye[2019] == pytest.approx(20000.0)


def test_pv_dc_by_basis_rule_4_fallback():
    rows = bd.pv_stated_rows(_pv_table([]), "XX")
    fb = pd.DataFrame({"year": [2020, 2021, 2022], "source": ["ENTSO-E NGC", "Energy-Charts", "SSB"],
                       "mw": [100.0, 200.0, 300.0], "basis": ["", "AC", "DC"]})
    ye, _, det = bd.pv_dc_by_basis(rows, fb, False, {})
    assert ye == {2020: pytest.approx(125.0), 2021: pytest.approx(250.0), 2022: pytest.approx(300.0)}
    ye, _, _ = bd.pv_dc_by_basis(rows, fb, True, {2021: (1.2, "d", "a")})
    assert ye[2020] == pytest.approx(100.0) and ye[2021] == pytest.approx(240.0)


def test_pv_basis_switches_listed_with_comparison():
    t = _pv_table([("BG", EU, "2021-12-31", 1000.0, "DC", ROOF), ("BG", EU, "2022-12-31", 1000.0, "AC", ROOF),
                   ("BG", "NAT", "2021-12-31", 800.0, "AC", "includes rooftop PV: assumed"),
                   ("BG", "NAT", "2022-12-31", 1000.0, "AC", "includes rooftop PV: assumed")])
    rows = bd.pv_stated_rows(t, "BG")
    ye, _, det = bd.pv_dc_by_basis(rows, EMPTY_FB, False, {})
    sw = bd.pv_basis_switches(det, rows)
    assert len(sw) == 1 and sw[0]["growth_used"] == pytest.approx(0.25)
    assert sw[0]["comparison_source"] == "NAT (AC)" and sw[0]["growth_comparison"] == pytest.approx(0.25)
    assert sw[0]["basis_change"] and "not used" in sw[0]["handling"]
    assert "PV basis changes" in bd.pv_basis_jump(det, 2021, 2022)
    # with the country's own ratio the switch is handled, the year stays
    ye, _, det = bd.pv_dc_by_basis(rows, EMPTY_FB, False, {2021: (1.1, "d", "a")})
    assert bd.pv_basis_jump(det, 2021, 2022) == ""
    assert bd.pv_basis_jump(det, 2020, 2021) == ""   # a missing year end is the capacity rule's business


# ------------------------------------------------------------------ step 18: two tables

def test_table_blocks_main_never_has_the_calibrated_row():
    m = {bd.C_UNC: 1, bd.C_CAL: 1, "PECD": 1, "EMHIRES": None, "Ninja": 1}
    b = bd.table_blocks(m)
    assert b["main"] == [bd.C_UNC, "PECD", "Ninja"]
    assert b["calibrated"] == [bd.C_UNC, bd.C_CAL, "PECD", "Ninja"]
    assert "calibrated" not in bd.table_blocks({bd.C_UNC: 1, "PECD": 1})


def test_main_table_countries_not_reduced_by_calibration():
    idx = pd.date_range("2023-01-01", periods=48, freq="h", tz="UTC")
    rng = np.random.default_rng(0)
    obs = pd.DataFrame({c: rng.random(48) for c in ("AT", "GB")}, index=idx)
    models = {bd.C_UNC: obs * 0.9, bd.C_CAL: obs[["AT"]] * 1.0, "PECD": obs * 1.1}   # no calibration for GB
    blocks = bd.table_blocks(models)
    main = bd.per_country_common(obs, models, ["AT", "GB"], blocks["main"])
    calt = bd.per_country_common(obs, models, ["AT", "GB"], blocks["calibrated"])
    assert set(main["country"]) == {"AT", "GB"} and bd.C_CAL not in set(main["dataset"])
    assert set(calt["country"]) == {"AT"}
    cap = bd.table_caption("", "main", "pv", 2023, [1], blocks["main"], ["AT", "GB"])
    assert "Countries (2): AT GB" in cap
