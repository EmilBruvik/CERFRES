"""Synthetic retired wind farms before a register started (synthetic_history.py), on synthetic data."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import fleet_sources as fs
import synthetic_history as sh
import wind_fleet as wf


# ------------------------------------------------------------------------------------ isotonic fit

def test_isotonic_pools_violators():
    np.testing.assert_allclose(sh.isotonic_nonincreasing([3.0, 1.0, 2.0]), [3.0, 1.5, 1.5])
    np.testing.assert_allclose(sh.isotonic_nonincreasing([1.0, 2.0, 3.0]), [2.0, 2.0, 2.0])


def test_isotonic_keeps_a_non_increasing_series_and_uses_weights():
    y = [5.0, 5.0, 4.0, 1.0]
    np.testing.assert_allclose(sh.isotonic_nonincreasing(y), y)
    np.testing.assert_allclose(sh.isotonic_nonincreasing([1.0, 4.0], [3.0, 1.0]), [1.75, 1.75])


def test_isotonic_is_non_increasing_and_least_squares():
    rng = np.random.default_rng(0)
    y = np.linspace(100, 0, 30) + rng.normal(0, 15, 30)
    f = sh.isotonic_nonincreasing(y)
    assert np.all(np.diff(f) <= 1e-9)
    assert f.mean() == pytest.approx(y.mean())          # pooled means keep the sum
    # No other non-increasing candidate nearby does better.
    for k in range(29):
        g = f.copy()
        g[k] = (g[k] + g[k + 1]) / 2
        g[k + 1] = g[k]
        assert ((f - y) ** 2).sum() <= ((g - y) ** 2).sum() + 1e-9


# ------------------------------------------------------------------------------------ schedule

GAP = pd.Series([90.0, 100.0, 95.0, 100.0, 70.0, 75.0, 40.0, 10.0, 12.0], index=range(2002, 2011))
WEIGHTS = pd.Series([10.0, 20.0, 30.0, 40.0, 100.0], index=[1996, 1998, 1999, 2001, 2005])


def test_schedule_builds_the_peak_and_removes_everything():
    s = sh.schedule(GAP, WEIGHTS, last_year=2010, peak_year=2002)
    peak = float(s.fit.iloc[0])
    assert s.build.sum() == pytest.approx(peak)
    assert s.pairs["MW"].sum() == pytest.approx(peak)
    assert s.removal.sum() == pytest.approx(peak)                 # all gone by the last year
    assert s.build.index.max() <= 2002                            # built in or before the peak
    np.testing.assert_allclose(s.build.to_numpy(), WEIGHTS[WEIGHTS.index <= 2002].to_numpy() / 100 * peak)
    assert np.all(np.diff(s.fit.to_numpy()) <= 1e-9)
    # Removal = F(y-1) - F(y), and in the last year what is left.
    f = s.fit
    for y in range(2003, 2010):
        assert s.removal[y] == pytest.approx(f[y - 1] - f[y])
    assert s.removal[2010] == pytest.approx(f[2009])
    end = sh.in_operation_year_end(s.pairs, range(1995, 2012))
    assert end[2010] == pytest.approx(0.0) and end[2011] == 0.0
    for y in range(2002, 2010):
        assert end[y] == pytest.approx(f[y])
    assert end[1997] == pytest.approx(peak * 10 / 100)


def test_removals_take_the_oldest_cohorts_first():
    s = sh.schedule(GAP, WEIGHTS, last_year=2010, peak_year=2002)
    p = s.pairs.sort_values(["removal", "build"])
    # In removal order the build year never goes back, and each cohort is removed in full: so a
    # cohort is only drawn on once every older one is gone.
    assert p["build"].is_monotonic_increasing
    np.testing.assert_allclose(p.groupby("build")["MW"].sum().to_numpy(), s.build.to_numpy())
    first = p.iloc[0]
    assert first["build"] == s.build.index.min() and first["removal"] == s.removal[s.removal > 0].index.min()


def test_peak_is_chosen_by_fit_not_by_the_largest_gap():
    """A flat gap with noise: the largest value comes late, but the best model starts early."""
    gap = pd.Series([100.0, 98.0, 99.0, 101.0, 60.0, 20.0, 0.0], index=range(2002, 2009))
    weights = pd.Series(10.0, index=range(1995, 2006))
    s = sh.schedule(gap, weights, last_year=2008)
    assert s.peak_year == 2002
    assert set(s.sse.index) == set(range(2002, 2008))
    late = sh.schedule(gap, weights, last_year=2008, peak_year=2005)
    assert late.synthetic[2002] < 0.9 * gap[2002]               # the late peak misses the early years


def test_isotonic_nondecreasing_mirrors_the_non_increasing_fit():
    np.testing.assert_allclose(sh.isotonic_nondecreasing([1.0, 3.0, 2.0]), [1.0, 2.5, 2.5])
    y = [1.0, 2.0, 2.0, 5.0]
    np.testing.assert_allclose(sh.isotonic_nondecreasing(y), y)


def test_gap_mode_follows_the_official_values_before_the_peak():
    """Step 15 (Germany): with official values before the peak, the build follows the gap there
    instead of the commissioning shape; the peak and the removals are as in weights mode."""
    gap = pd.Series([10.0, 25.0, 22.0, 60.0, 100.0, 95.0, 100.0, 70.0, 40.0, 10.0, 12.0],
                    index=range(2000, 2011))
    weights = pd.Series(10.0, index=range(1995, 2010))
    s = sh.schedule(gap, weights, last_year=2010, peak_year=2004, pre_peak="gap")
    w = sh.schedule(gap, weights, last_year=2010, peak_year=2004)
    peak = float(s.fit.iloc[0])
    assert s.build.sum() == pytest.approx(peak) and s.removal.sum() == pytest.approx(peak)
    end = sh.in_operation_year_end(s.pairs, range(1995, 2011))
    assert end[2000] == pytest.approx(10.0)
    assert end[2001] == pytest.approx(23.5) and end[2002] == pytest.approx(23.5)   # pooled, never falls
    assert end[2003] == pytest.approx(60.0) and end[2004] == pytest.approx(peak)
    assert np.all(np.diff(end.loc[2000:2004].to_numpy()) >= -1e-9)
    assert end[1997] < end[2000] and end[1995] >= 0
    pd.testing.assert_series_equal(s.fit, w.fit)
    pd.testing.assert_series_equal(s.removal, w.removal)
    assert ((end.loc[2000:2003] - gap.loc[2000:2003]) ** 2).sum() < \
        ((sh.in_operation_year_end(w.pairs, range(2000, 2004)) - gap.loc[2000:2003]) ** 2).sum()
    with pytest.raises(ValueError):
        sh.schedule(gap, weights, last_year=2010, pre_peak="other")


def test_merge_small_pairs_keeps_removal_totals():
    pairs = pd.DataFrame({"build": [1990, 1991, 1995, 1996, 1997], "removal": [2010, 2010, 2010, 2011, 2011],
                          "MW": [0.5, 1.0, 30.0, 2.0, 40.0]})
    merged = sh.merge_small_pairs(pairs, 5.0)
    assert merged["MW"].sum() == pytest.approx(pairs["MW"].sum())
    pd.testing.assert_series_equal(merged.groupby("removal")["MW"].sum(), pairs.groupby("removal")["MW"].sum())
    assert (merged["MW"] >= 5.0).all()
    assert merged.set_index(["build", "removal"])["MW"].to_dict() == pytest.approx({(1995, 2010): 31.5,
                                                                                     (1997, 2011): 42.0})


# ------------------------------------------------------------------------------------ space

CELLS = pd.DataFrame({"cell": ["a", "b", "c", "d"], "Latitude": [50.1, 51.1, 52.1, 53.1],
                      "Longitude": [8.1, 9.1, 10.1, 11.1], "weight": [0.1, 0.2, 0.3, 0.4]})


def test_allocation_keeps_every_cohort_and_follows_the_weights():
    pairs = pd.DataFrame({"build": [1995, 1996, 1999], "removal": [2010, 2012, 2015], "MW": [403.0, 1001.0, 7.0]})
    alloc = sh.allocate(pairs, CELLS, quantum_mw=10.0)
    got = alloc.groupby(["build", "removal"])["MW"].sum()
    np.testing.assert_allclose(got.to_numpy(), pairs["MW"].to_numpy())
    assert alloc["MW"].sum() == pytest.approx(pairs["MW"].sum())
    by_cell = alloc.groupby("cell")["MW"].sum() / alloc["MW"].sum()
    np.testing.assert_allclose(by_cell.reindex(CELLS["cell"]).to_numpy(), CELLS["weight"].to_numpy(), atol=0.03)
    # Each large cohort is spread over every cell; a cohort below the quantum stays in one.
    assert alloc[alloc["build"] == 1996]["cell"].nunique() == 4
    assert len(alloc[alloc["build"] == 1999]) == 1
    assert len(alloc) == alloc[["cell", "build", "removal"]].drop_duplicates().shape[0]


def test_cell_key_and_weights():
    assert list(sh.cell_key([54.3, 47.9], [9.1, 12.74], 0.25)) == ["54.25N9.00E", "47.75N12.50E"]
    rows = source_rows()
    cells = sh.cell_weights(rows, 0.25, 2003)
    assert cells["weight"].sum() == pytest.approx(1.0)
    # Only surviving rows commissioned before 2003: the retired 1996 turbines do not count.
    assert set(cells["cell"]) == {"53.00N8.00E", "51.00N12.00E"}
    assert cells.set_index("cell").loc["53.00N8.00E", "weight"] == pytest.approx(30 / 40)


# ------------------------------------------------------------------------------------ build_history

def source_rows() -> pd.DataFrame:
    """A small register: old surviving turbines in two cells, an old retired one, newer ones."""
    rows = pd.DataFrame({
        "Country/Area": "Germany",
        "Project Name": ["old N", "old S", "old gone", "mid", "new", "off"],
        "Capacity (MW)": [30.0, 10.0, 5.0, 100.0, 200.0, 50.0],
        "Status": ["operating", "operating", "retired", "operating", "operating", "operating"],
        "Latitude": [53.1, 51.1, 52.6, 52.1, 50.1, 54.5],
        "Longitude": [8.1, 12.1, 9.6, 10.1, 8.6, 6.5],
        "Installation Type": ["Onshore"] * 5 + ["Offshore hard mount"],
        "GEM phase ID": [f"REG:{k}" for k in range(6)],
        "Start date": pd.to_datetime(["1996-05-01", "1999-03-01", "1996-01-01", "2005-01-01", "2012-01-01",
                                      "2015-01-01"]),
        "End date": pd.to_datetime([None, None, "2020-01-01", None, None, None]),
        "Hub height (m)": [50.0, 60.0, 40.0, 100.0, 120.0, 90.0],
        "Rotor diameter (m)": [40.0, 50.0, 30.0, 90.0, 120.0, 120.0],
    })
    return fs.standardize(rows, fs.WIND, numeric=True)


SPEC = sh.SyntheticHistory(country="Germany", area="DE", id_prefix="SYNTH_DE:", label="Synthetic: test",
                           official_sources=("Energy-Charts", "AGEE-Stat"), last_year=2019, quantum_mw=10.0)


def official_for(rows: pd.DataFrame, gap: dict[int, float]) -> pd.DataFrame:
    fleet = sh.fleet_year_end(rows, gap)
    out = []
    for y, g in gap.items():
        src = "AGEE-Stat (UBA)" if y < 2002 else "Energy-Charts"
        out.append({"Country": "Germany", "Area": "DE", "Year": y, "As of": pd.Timestamp(f"{y}-12-31"),
                    "Onshore (MW)": fleet[y] + g, "Offshore (MW)": np.nan, "Total (MW)": np.nan,
                    "Source": src, "URL": "", "Retrieved": "", "Licence": "", "Note": ""})
    # A second source for 2002 must not win over the first in the preference order.
    out.append({**out[2], "Source": "ENTSO-E NGC", "Onshore (MW)": 1.0})
    return pd.DataFrame(out)


GAPS = {2000: 290.0, 2001: 300.0, 2002: 300.0, 2003: 305.0, 2004: 300.0, 2005: 295.0, 2006: 300.0,
        2007: 280.0, 2008: 250.0, 2009: 250.0, 2010: 200.0, 2011: 150.0, 2012: 150.0, 2013: 100.0, 2014: 80.0,
        2015: 60.0, 2016: 40.0, 2017: 20.0, 2018: 10.0, 2019: 10.0}


def test_official_series_takes_the_preferred_source():
    rows = source_rows()
    off = sh.official_series(official_for(rows, GAPS), "DE", SPEC.official_sources)
    assert off.set_index("Year").loc[2001, "Source"] == "AGEE-Stat (UBA)"
    assert off.set_index("Year").loc[2002, "Source"] == "Energy-Charts"
    assert len(off) == len(GAPS)


def test_build_history_rows_close_the_gap_and_are_never_in_the_2025_fleet():
    rows = source_rows()
    synth, rep = sh.build_history(rows, official_for(rows, GAPS), SPEC)
    assert len(synth) > 0
    assert synth["GEM phase ID"].str.startswith("SYNTH_DE:").all() and synth["GEM phase ID"].is_unique
    assert (synth["Status"] == "retired").all() and (synth["Installation Type"] == "Onshore").all()
    assert (synth["Source"] == "Synthetic: test").all()
    assert (synth["Start date"].dt.strftime("%m-%d") == "07-01").all()
    assert (synth["End date"] <= pd.Timestamp("2019-07-01")).all()
    assert not wf.in_fleet_2025(synth).any()
    assert synth["Capacity (MW)"].sum() == pytest.approx(float(rep.schedule.fit.iloc[0]))
    std = fs.standardize(synth, fs.WIND, numeric=True)
    both = pd.concat([rows, std], ignore_index=True)
    with_synth = sh.fleet_year_end(both, GAPS)
    official = pd.Series({y: sh.fleet_year_end(rows, [y])[y] + g for y, g in GAPS.items()})
    ratio = with_synth / official
    assert ((ratio[[y for y in GAPS if 2002 <= y <= 2018]] - 1).abs() < 0.05).all()
    assert with_synth[2019] == pytest.approx(sh.fleet_year_end(rows, [2019])[2019])   # all removed in 2019
    # Turbine attributes of the build year; the offshore farm has no gap.
    attrs = sh.turbine_attributes(rows, sorted(set(synth["Start year"].astype(int))))
    np.testing.assert_allclose(synth["Hub height (m)"].to_numpy(),
                               attrs.loc[synth["Start year"].astype(int), "Hub height (m)"].to_numpy())
    assert (rep.offshore_gap["Gap (MW)"].abs() < 1e-9).all()


def test_turbine_attributes_are_capacity_weighted_by_build_year():
    attrs = sh.turbine_attributes(source_rows(), [1996, 1997, 1999])
    assert attrs.loc[1996, "Hub height (m)"] == pytest.approx((50 * 30 + 40 * 5) / 35)
    assert attrs.loc[1997, "Rotor diameter (m)"] == pytest.approx((40 * 30 + 30 * 5) / 35)  # nearest: 1996
    assert attrs.loc[1999, "Hub height (m)"] == pytest.approx(60.0)


# ------------------------------------------------------------------------------------ the loader switch

def _gem() -> pd.DataFrame:
    return fs.standardize(pd.DataFrame({
        "Country/Area": ["Germany", "Austria"], "Project Name": ["g", "at"], "Phase Name": "--",
        "Capacity (MW)": [10.0, 7.0], "Status": "operating", "Start year": 2010.0, "Retired year": np.nan,
        "Latitude": [50.0, 47.5], "Longitude": [8.0, 14.0], "Installation Type": "Onshore",
        "GEM phase ID": ["G1", "G2"]}), fs.WIND)


def _registry(rows: pd.DataFrame) -> dict:
    return {"reg": fs.FleetSource("reg", fs.WIND, lambda c: rows, "REG:", "Register", history=SPEC)}


def test_switch_on_adds_synthetic_rows_off_gives_the_register_fleet():
    rows = source_rows()
    official = official_for(rows, GAPS)
    reg = _registry(rows)
    on = fs.apply_fleet_sources(_gem(), {"Germany": "reg"}, fs.WIND, reg, verbose=False,
                                history={"Germany": True}, official=official)
    off = fs.apply_fleet_sources(_gem(), {"Germany": "reg"}, fs.WIND, reg, verbose=False,
                                 history={"Germany": False}, official=official)
    plain = fs.apply_fleet_sources(_gem(), {"Germany": "reg"}, fs.WIND,
                                   {"reg": fs.FleetSource("reg", fs.WIND, lambda c: rows, "REG:", "Register")},
                                   verbose=False, history={"Germany": True}, official=official)
    synth = on["GEM phase ID"].str.startswith("SYNTH_DE:")
    assert synth.sum() > 0
    cols = ["Country/Area", "GEM phase ID", "Capacity (MW)", "Status", "Start date", "End date", "Latitude"]
    pd.testing.assert_frame_equal(on.loc[~synth, cols].reset_index(drop=True), off[cols], check_dtype=False)
    pd.testing.assert_frame_equal(off, plain)                   # a source without a history: no rows
    assert set(off["GEM phase ID"]) == {"G2"} | set(rows["GEM phase ID"])
    assert not wf.in_fleet_2025(on[synth]).any()
    assert on["GEM phase ID"].is_unique


def test_history_only_for_wind_and_with_its_own_prefix():
    with pytest.raises(ValueError, match="only a wind source"):
        fs.register(fs.FleetSource("x", fs.PV, lambda c: None, "X:", "X", history=SPEC), {})
    with pytest.raises(ValueError, match="own id_prefix"):
        fs.register(fs.FleetSource("x", fs.WIND, lambda c: None, "SYNTH_DE:", "X", history=SPEC), {})
