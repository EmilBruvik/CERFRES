"""The validation archive holds no score from which a restricted official capacity could be calculated, and the
Norwegian farm series are those compared in the paper. Every number below is made up."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import export_validation_archive as ex

CAPACITY = pd.DataFrame({
    "tech": ["onshore"] * 4 + ["pv"], "code": ["AA", "AA", "BB", "BB", "AA"], "area": "x",
    "year_end": [2014, 2015, 2014, 2015, 2025], "mw": [100.0, 110.0, 200.0, 210.0, 50.0],
    "source": ["ENTSO-E NGC", "Energy-Charts", "Eurostat nrg_inf_epcrw", "ENTSO-E Transparency, A68", "Terna (DC)"]})


def _scores():
    rows = [(c, d, t) for c in ("AA", "BB") for d in ("CERFRES (uncorrected)", "PECD") for t in ("onshore", "pv")]
    m = pd.DataFrame(rows, columns=["country", "dataset", "tech"])
    return m.assign(mean_obs=0.21234, mean_mod=0.25678, bias=0.04444, mae=0.05555, rmse=0.06666, nbias=0.20987, r=0.91234)


def test_restricted_sources_match_the_official_tables():
    text = (ROOT / "data/official_capacity_README.md").read_text(encoding="utf-8")
    line = next(x for x in text.splitlines() if x.startswith("| Redistributable |"))
    assert all(s in line for s in ex.RESTRICTED)


def test_a_restricted_value_at_either_year_end_counts():
    assert ex.restricted_keys(CAPACITY, 2015) == {("onshore", "AA")}
    assert ex.restricted_keys(CAPACITY, 2020) == set()
    assert ex.restricted_keys(CAPACITY, 2025) == {("pv", "AA")}


def test_scores_that_give_the_capacity_back_are_empty():
    m = ex.clean_scores(_scores(), {("onshore", "AA")})
    hidden = (m.country == "AA") & (m.tech == "onshore")
    assert m.loc[hidden, ex.CF_COLUMNS].isna().all().all()
    assert m.loc[hidden & (m.dataset == "PECD"), "nbias"].isna().all()
    assert (m.loc[hidden & (m.dataset != "PECD"), "nbias"] == 0.21).all()
    assert (m.loc[hidden, "r"] == 0.912).all() and (m.loc[hidden, "held_back"] == "yes").all()
    assert m.loc[~hidden, ex.SCORES].notna().all().all() and (m.loc[~hidden, "mean_obs"] == 0.212).all()


def test_averages_and_capacities():
    a = _scores().iloc[:2].assign(countries=["AA BB", "BB CC"], tech="onshore")
    a = ex.clean_scores(a.drop(columns="country"), {("onshore", "AA")})
    assert a.held_back.tolist() == ["yes", "no"]
    assert a.iloc[0][ex.CF_COLUMNS].isna().all() and a.iloc[1][ex.SCORES].notna().all()
    c = ex.clean_capacity(CAPACITY)
    assert c.mw.isna().tolist() == [True, False, False, False, True]
    assert c.redistributable.tolist() == ["no", "yes", "yes", "yes", "no"]


def test_farm_series():
    t = pd.date_range("2023-01-31 22:00", periods=4, freq="h")   # two hours in January, two in February
    power = pd.DataFrame({"7": [1.0, 3.0, 5.0, 7.0], "20": 2.0, "99": 9.0}, t)
    jan, feb = pd.Period("2023-01", "M"), pd.Period("2023-02", "M")
    info = pd.DataFrame({"plant": ["7", "20", "7", "99"], "plants": [["7", "8"], ["20"], ["7", "8"], ["99"]],
                         "mw": [10.0, 5.0, 12.0, 9.0], "lat": 60.0, "lon": 5.0, "month": [jan, jan, feb, feb]})
    obs = pd.DataFrame({"7": [1.0, 1.0, np.nan, 1.0], "8": 2.0, "20": 4.0}, t)
    ds = ex.farm_dataset(power, info, obs, {"7": "Alpha", "8": "Beta", "20": "Gamma"})
    assert ds.farm.values.tolist() == ["7", "20"]   # 99 has no production data
    a, b = ds.sel(farm="7"), ds.sel(farm="20")
    assert a.simulated_power_mw.values.tolist() == [1, 3, 5, 7]
    np.testing.assert_array_equal(a.simulated_hourly_mean_mw, [2, 4, 6, np.nan])
    np.testing.assert_array_equal(a.reported_power_mw, [3, 3, np.nan, 3])
    assert a.capacity_mw.values.tolist() == [10, 10, 12, 12]
    assert str(a.name.values) == "Alpha; Beta" and str(a.nve_plant_numbers.values) == "7; 8"
    np.testing.assert_array_equal(b.simulated_power_mw, [2, 2, np.nan, np.nan])   # only in operation in January
    np.testing.assert_array_equal(b.reported_power_mw, [4, 4, np.nan, np.nan])
    assert set(ex.released(ds).data_vars) == {"simulated_power_mw", "simulated_hourly_mean_mw", "capacity_mw"}


def test_an_existing_folder_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="not overwritten"):
        ex.main([str(tmp_path)])


@pytest.mark.parametrize("sources, held_back", [(["Eurostat nrg_inf_epcrw"] * 5, False), (list(CAPACITY.source), True)])
def test_export_reports_whether_a_value_is_held_back(tmp_path, sources, held_back):
    src = tmp_path / "in/2015"
    src.mkdir(parents=True)
    CAPACITY.assign(source=sources).to_csv(src / "official_capacity_used.csv", index=False)
    _scores().to_csv(src / "metrics_per_country.csv", index=False)
    _scores().iloc[:1].assign(countries="AA BB").drop(columns="country").to_csv(src / "metrics_averages.csv", index=False)
    pd.DataFrame({"factor": [1.0], "sum_obs": [1.0], "sum_mod": [1.0]}).to_csv(src / "calibration_factors.csv", index=False)
    pd.DataFrame({"code": ["AA"], "cap_start_mw": [1.0], "cap_end_mw": [1.0]}).to_csv(
        src / "observations_usability.csv", index=False)
    assert ex.export_benchmark(tmp_path / "in", tmp_path / "out", 2015) is held_back
