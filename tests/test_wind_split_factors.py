"""Step 18: separate onshore and offshore wind correction factors (factor_history statuses,
wind_losses.split_wind_by_type, scripts/regenerate_factors.py split rows, the scan's ENTSO-E per
type, the release check)."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import factor_history as fh  # noqa: E402
import wind_losses as wl  # noqa: E402

ON, OFF = fh.WIND_ONSHORE, fh.WIND_OFFSHORE


@pytest.fixture
def one_month_history(monkeypatch):
    """These tests build histories of one calendar month; step 19's full-year rule for the fallback
    (MIN_FALLBACK_CALENDAR_MONTHS) is tested in test_factor_history.py and relaxed here."""
    monkeypatch.setattr(fh, "MIN_FALLBACK_CALENDAR_MONTHS", 1)


# ------------------------------------------------------------------ factor_history

def test_release_columns_keep_the_old_ones():
    assert set(fh.FACTOR_FILE_COLUMNS) <= set(fh.RELEASE_FACTOR_FILE_COLUMNS)
    assert fh.RELEASE_FACTOR_FILE_COLUMNS[0] == "Area"
    assert fh.FACTOR_VARIABLE["Wind_Factor"] == "wind_power_mw"
    assert fh.FACTOR_VARIABLE["Wind_Offshore_Factor"] == "wind_power_mw_offshore"
    for f, s in fh.SPLIT_TECHNOLOGY_COLUMNS.values():
        assert f in fh.RELEASE_FACTOR_FILE_COLUMNS and s in fh.RELEASE_FACTOR_FILE_COLUMNS


def test_split_observation_kind():
    assert fh.split_observation_kind(ON, 10, 5, 8, 4) == "separate"
    assert fh.split_observation_kind(OFF, 10, 5, 8, 0) == "combined"      # offshore under onshore / missing
    assert fh.split_observation_kind(ON, 10, 0, 8, 0) == "separate"       # no offshore fleet
    assert fh.split_observation_kind(ON, 10, 5, 0.5, 0.2) == "none"
    assert fh.split_observation_kind(OFF, 10, 5, np.nan, np.nan) == "none"
    with pytest.raises(ValueError):
        fh.split_observation_kind("Wind", 1, 1, 1, 1)


def test_resolve_split_status():
    a = "Belgium (BE)"
    assert fh.resolve_split_status(a, OFF, 2023, 1, 0.9, 100.0, "separate", 300) == fh.STATUS_OBSERVED
    assert fh.resolve_split_status(a, OFF, 2023, 1, 0.9, 100.0, "combined", 300) == fh.STATUS_COMBINED_OBSERVATION
    assert fh.resolve_split_status(a, OFF, 2023, 1, 0.9, 100.0, "separate", 10) == fh.STATUS_FEW_OBSERVATIONS
    assert fh.resolve_split_status(a, OFF, 2023, 1, 1.0, 100.0, "none", 0) == fh.STATUS_NO_OBSERVATION
    assert fh.resolve_split_status(a, OFF, 2023, 1, 0.0, 0.0, "separate", 0) == fh.STATUS_NO_MODELLED_FLEET
    assert fh.resolve_split_status(a, OFF, 2010, 1, 1.0, 100.0, "fallback", 0,
                                   fh.STATUS_HISTORICAL_FALLBACK) == fh.STATUS_HISTORICAL_FALLBACK
    uk = "United Kingdom (UK)"
    assert fh.resolve_split_status(uk, ON, 2021, 6, 1.0, 100.0, "fallback", 0) == fh.STATUS_NO_OBSERVATION
    assert fh.resolve_split_status(uk, ON, 2021, 6, 0.8, 100.0, "fallback", 0,
                                   fh.STATUS_HISTORICAL_FALLBACK) == fh.STATUS_HISTORICAL_FALLBACK


def test_history_uses_combined_rows_only_when_asked(one_month_history):
    t = pd.DataFrame({"Area": ["A", "A"], "Technology": [OFF, OFF], "Year": [2016, 2020], "Month": [1, 1],
                      "Factor": [0.5, 0.9], "Status": [fh.STATUS_OBSERVED, fh.STATUS_COMBINED_OBSERVATION]})
    assert fh.FactorHistory(t).fallback("A", OFF, 1).value == pytest.approx(0.5)
    both = fh.FactorHistory(t, usable_statuses=fh.SPLIT_USABLE_STATUSES).fallback("A", OFF, 1)
    assert both.status == fh.STATUS_HISTORICAL_FALLBACK and 0.5 < both.value < 0.9
    few = t.assign(Status=[fh.STATUS_FEW_OBSERVATIONS] * 2)
    assert fh.FactorHistory(few, usable_statuses=fh.SPLIT_USABLE_STATUSES).fallback("A", OFF, 1).status == \
        fh.STATUS_NO_OBSERVATION


# ------------------------------------------------------------------ the split series

def test_split_wind_by_type_exact_and_checked():
    total = np.array([[10.0, 7.0, 0.0], [12.0, 9.0, 1.0]])
    farms = np.array([[10.0, 3.0, 4.0], [12.0, 4.0, 5.0]])
    on, off, mis = wl.split_wind_by_type(total, farms, ["A", "B", "B"], ["onshore", "offshore", "onshore"], ["A", "B", "C"])
    np.testing.assert_array_equal(on + off, total)
    np.testing.assert_array_equal(off[:, 1], [3.0, 4.0])
    assert set(mis) == {"C"}                         # C has series wind but no farm
    with pytest.raises(ValueError, match="onshore below 0"):
        wl.split_wind_by_type(np.array([[1.0]]), np.array([[3.0]]), ["A"], ["offshore"], ["A"])
    with pytest.raises(ValueError, match="installation_type"):
        wl.split_wind_by_type(np.array([[1.0]]), np.array([[1.0]]), ["A"], ["floating"], ["A"])


# ------------------------------------------------------------------ regenerate_factors split rows

def _scan(rows):
    cols = ["Area", "Technology", "Year", "Month", "modelled_asbuilt_mwh", "modelled_2025_mwh", "entsoe_mwh",
            "factor_recomputed", "factor_hours_kept"]
    return pd.DataFrame(rows, columns=cols)


def test_split_factor_rows_and_fallback(tmp_path, one_month_history):
    import regenerate_factors as rf
    s = []
    for y, m in ((2014, 1), (2016, 1), (2020, 1), (2025, 1)):
        obs = (y, m) >= fh.FIRST_OBSERVED_MONTH
        e = (lambda v: v if obs else np.nan)
        # A: both types reported separately; B: offshore modelled, ENTSO-E offshore missing (combined);
        # C: onshore only
        s += [("A", ON, y, m, 100, np.nan, e(80), e(0.8), 300), ("A", OFF, y, m, 50, np.nan, e(60), e(1.2), 300),
              ("A", "Wind", y, m, 150, 150, e(140), e(0.93), 300),
              ("B", ON, y, m, 100, np.nan, e(120), e(1.2), 300), ("B", OFF, y, m, 50, np.nan, e(0), e(1.0), 0),
              ("B", "Wind", y, m, 150, 150, e(120), e(0.8), 300),
              ("C", ON, y, m, 100, np.nan, e(70), e(0.7), 5), ("C", OFF, y, m, 0, np.nan, e(0), e(1.0), 0),
              ("C", "Wind", y, m, 100, 100, e(70), e(0.7), 5)]
    scan = _scan(s)
    rows = pd.DataFrame([(a, y, m, i) for (y, m) in ((2014, 1), (2016, 1), (2020, 1), (2025, 1))
                         for i, a in enumerate("ABC")], columns=["Area", "Year", "Month", "row"])
    split = rf.split_factor_rows(scan, rows)
    g = split.set_index(["Area", "Technology", "Year"])
    assert g.loc[("A", OFF, 2016), "Factor"] == pytest.approx(1.2) and g.loc[("A", OFF, 2016), "Status"] == "observed"
    assert g.loc[("B", OFF, 2016), "Factor"] == pytest.approx(0.8)          # the combined factor
    assert g.loc[("B", ON, 2016), "Status"] == fh.STATUS_COMBINED_OBSERVATION
    assert g.loc[("C", ON, 2016), "Status"] == fh.STATUS_FEW_OBSERVATIONS
    assert g.loc[("C", OFF, 2016), "Status"] == fh.STATUS_NO_MODELLED_FLEET and g.loc[("C", OFF, 2016), "Factor"] == 1.0
    out = rf.recompute_split_fallback_rows(split, rf.split_has_fleet(scan))
    o = out.set_index(["Area", "Technology", "Year"])
    assert o.loc[("A", OFF, 2014), "Status"] == fh.STATUS_HISTORICAL_FALLBACK
    assert o.loc[("A", OFF, 2014), "Factor"] == pytest.approx(1.2)
    assert o.loc[("B", OFF, 2014), "Factor"] == pytest.approx(0.8)          # combined rows count for the fallback
    assert o.loc[("C", OFF, 2014), "Status"] == fh.STATUS_NO_MODELLED_FLEET
    assert o.loc[("C", ON, 2014), "Status"] == fh.STATUS_NO_OBSERVATION     # only few_observations rows
    # files with the release columns, the combined Wind unchanged
    comb = pd.DataFrame([(a, t, y, m, i, 1.0, "observed") for (a, y, m, i) in rows.itertuples(index=False)
                         for t in ("PV", "Wind")], columns=["Area", "Technology", "Year", "Month", "row", "Factor", "Status"])
    cols = ["Area", "Technology", "Year", "Month", "row", "Factor", "Status"]
    rf.write_factor_files(pd.concat([comb, out[cols]], ignore_index=True), tmp_path)
    f = pd.read_csv(fh.factor_file_path(tmp_path, 2016, 1))
    assert list(f.columns) == fh.RELEASE_FACTOR_FILE_COLUMNS and list(f["Area"]) == ["A", "B", "C"]
    rf.write_factor_files(comb, tmp_path / "old")
    assert list(pd.read_csv(fh.factor_file_path(tmp_path / "old", 2016, 1)).columns) == fh.FACTOR_FILE_COLUMNS


def test_regenerate_main_end_to_end(tmp_path, monkeypatch):
    """The CLI on a two-area set of every month 1995-2025: split columns written, the combined wind of
    and the PV of the observed period from the scan (PV of a month without a fleet kept), fallback rows
    recomputed; --keep-run-pv keeps the run's PV."""
    import regenerate_factors as rf
    areas = ["A", "B"]
    src, prev = tmp_path / "src", tmp_path / "prev"
    scan = []
    for y in rf.YEARS:
        for m in rf.MONTHS:
            obs = (y, m) >= fh.FIRST_OBSERVED_MONTH
            f = pd.DataFrame({"Area": areas, "PV_Factor": [0.9, 1.1], "Wind_Factor": [0.8, 1.2],
                              "PV_Status": "observed", "Wind_Status": "observed"})
            for root in (src, prev):
                p = fh.factor_file_path(root, y, m)
                p.parent.mkdir(parents=True, exist_ok=True)
                f.to_csv(p, index=False)
            for a in areas:
                pv_mwh = 0 if (a, y, m) == ("A", 2015, 1) else 10
                scan += [(a, "PV", y, m, pv_mwh, 10, 9 if obs else np.nan, 0.93 if obs else np.nan, 300),
                         (a, "Wind", y, m, 10, 10, 8 if obs else np.nan, 0.81 if obs else np.nan, 300),
                         (a, ON, y, m, 6, np.nan, 5 if obs else np.nan, 0.7 if obs else np.nan, 300),
                         (a, OFF, y, m, 4 if a == "A" else 0, np.nan, 3 if obs else np.nan, 1.0 if obs else np.nan,
                          300 if a == "A" else 0)]
    sc = tmp_path / "scan.csv"
    _scan(scan).to_csv(sc, index=False)
    Path(str(sc) + ".meta.json").write_text('{"series_adjusted": true}', encoding="utf-8")   # step 26
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["x", "--source", str(src), "--source-layout", "release", "--previous", str(prev),
                                      "--scan", str(sc), "--out", str(out), "--changes", str(tmp_path / "ch.csv")])
    rf.main()
    f16 = pd.read_csv(fh.factor_file_path(out, 2016, 3)).set_index("Area")
    assert list(f16.reset_index().columns) == fh.RELEASE_FACTOR_FILE_COLUMNS
    assert f16.loc["A", "Wind_Factor"] == pytest.approx(0.81) and f16.loc["A", "PV_Factor"] == pytest.approx(0.93)
    f15 = pd.read_csv(fh.factor_file_path(out, 2015, 1)).set_index("Area")
    assert f15.loc["A", "PV_Factor"] == pytest.approx(0.9) and f15.loc["A", "PV_Status"] == fh.STATUS_NO_MODELLED_FLEET
    assert f16.loc["A", "Wind_Offshore_Factor"] == pytest.approx(1.0)
    assert f16.loc["B", "Wind_Offshore_Status"] == fh.STATUS_NO_MODELLED_FLEET
    assert f16.loc["A", "Wind_Onshore_Factor"] == pytest.approx(0.7)
    f00 = pd.read_csv(fh.factor_file_path(out, 2000, 3)).set_index("Area")
    assert f00.loc["A", "Wind_Onshore_Status"] == fh.STATUS_HISTORICAL_FALLBACK
    assert f00.loc["A", "Wind_Onshore_Factor"] == pytest.approx(0.7)
    assert f00.loc["A", "Wind_Factor"] == pytest.approx(0.81)
    assert f00.loc["B", "Wind_Offshore_Status"] == fh.STATUS_NO_MODELLED_FLEET
    assert f00.loc["B", "PV_Factor"] == pytest.approx(0.93)
    monkeypatch.setattr(sys, "argv", sys.argv[:-4] + ["--out", str(tmp_path / "out2"), "--changes",
                                                      str(tmp_path / "ch2.csv"), "--keep-run-pv"])
    rf.main()
    kept = pd.read_csv(fh.factor_file_path(tmp_path / "out2", 2016, 3)).set_index("Area")
    assert kept.loc["A", "PV_Factor"] == pytest.approx(0.9) and kept.loc["A", "Wind_Factor"] == pytest.approx(0.81)


def test_uk_after_may_2021_is_a_fallback_month(one_month_history):
    import regenerate_factors as rf
    uk = "United Kingdom (UK)"
    s = [(uk, ON, 2021, 5, 100, np.nan, 90, 0.9, 300), (uk, OFF, 2021, 5, 100, np.nan, 110, 1.1, 300),
         (uk, "Wind", 2021, 5, 200, 200, 200, 1.0, 300),
         (uk, ON, 2022, 5, 100, np.nan, 0, 1.0, 0), (uk, OFF, 2022, 5, 100, np.nan, 0, 1.0, 0),
         (uk, "Wind", 2022, 5, 200, 200, 0, 1.0, 0)]
    scan = _scan(s)
    rows = pd.DataFrame([(uk, 2021, 5, 0), (uk, 2022, 5, 0)], columns=["Area", "Year", "Month", "row"])
    out = rf.recompute_split_fallback_rows(rf.split_factor_rows(scan, rows), {(uk, ON): True, (uk, OFF): True})
    o = out.set_index(["Technology", "Year"])
    assert o.loc[(OFF, 2022), "Status"] == fh.STATUS_HISTORICAL_FALLBACK
    assert o.loc[(OFF, 2022), "Factor"] == pytest.approx(1.1)


# ------------------------------------------------------------------ the scan's ENTSO-E per type

def test_entsoe_series_by_type_matches_the_run_loader():
    qa = pytest.importorskip("build_factor_qa")
    wem = qa.wem
    t = pd.date_range("2023-01-01 00:00", periods=8, freq="15min")
    rows = []
    for typ, base in (("Wind Onshore", 100.0), ("Wind Offshore", 40.0), ("Solar", 5.0)):
        for i, ts in enumerate(t):
            rows.append({"DateTime(UTC)": ts.strftime("%Y-%m-%d %H:%M:%S"), "AreaCode": "10YAA", "AreaDisplayName": "AA",
                         "ProductionType": typ, "ActualGenerationOutput[MW]": base + i})
    actual = pd.DataFrame(rows)
    loader = wem.ActualGenerationLoader({"AA (AA)": "Europe/Berlin"}, {"AA (AA)": ["10YAA"]})
    both = qa.entsoe_series_by_type(loader, actual, "AA (AA)", ("Wind Onshore", "Wind Offshore"))
    pd.testing.assert_series_equal(both, loader.wind_series_mw(actual, "AA (AA)"))
    on = qa.entsoe_series_by_type(loader, actual, "AA (AA)", ("Wind Onshore",))
    off = qa.entsoe_series_by_type(loader, actual, "AA (AA)", ("Wind Offshore",))
    pd.testing.assert_series_equal(on + off, both)
    assert qa.entsoe_series_by_type(loader, actual, "BB (BB)", ("Wind Onshore",)).empty


def test_scan_reads_the_series_time_as_the_wind_time():
    qa = pytest.importorskip("build_factor_qa")
    assert qa.wem.WIND_TIME_NOTE.startswith(qa.SERIES_TIME_IS_WIND_TIME)


def test_factor_hours_counts_like_get_correction_factor():
    qa = pytest.importorskip("build_factor_qa")
    idx = pd.date_range("2023-01-01", periods=30, freq="h", tz="UTC")
    model = np.full(30, 100.0)
    act = pd.Series(np.r_[np.full(20, 90.0), np.full(5, 300.0), np.zeros(5)], index=idx)
    valid, kept = qa.factor_hours(model, idx.tz_localize(None), act)
    assert valid == 25 and kept == 20
    assert qa.factor_hours(np.zeros(30), idx.tz_localize(None), act) == (0, 0)


# ------------------------------------------------------------------ the release check

def test_check_wind_split(tmp_path):
    h5py = pytest.importorskip("h5py")
    bra = pytest.importorskip("build_release_archives")
    s = tmp_path / "s.nc"
    with h5py.File(s, "w") as f:
        f["wind_power_mw"] = np.zeros(3)
    fac = tmp_path / "f.csv"
    pd.DataFrame(columns=fh.FACTOR_FILE_COLUMNS).to_csv(fac, index=False)
    probs = bra.check_wind_split([s], [fac])
    assert len(probs) == 2
    with h5py.File(s, "a") as f:
        f["wind_power_mw_onshore"] = np.zeros(3)
        f["wind_power_mw_offshore"] = np.zeros(3)
    pd.DataFrame(columns=fh.RELEASE_FACTOR_FILE_COLUMNS).to_csv(fac, index=False)
    assert bra.check_wind_split([s], [fac]) == []
