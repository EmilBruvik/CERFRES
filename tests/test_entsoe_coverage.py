"""Step 19: ENTSO-E coverage against Eurostat, the derived invalid list, and their use."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import entsoe_coverage as ec  # noqa: E402
import factor_history as fh  # noqa: E402

YEARS = list(range(2015, 2026))


def jsonstat(values: dict, path: Path) -> Path:
    """A minimal Eurostat JSON-stat file: values {(geo, siec, year): gwh}."""
    geos = sorted({k[0] for k in values})
    siecs = sorted({k[1] for k in values})
    years = sorted({k[2] for k in values})
    ids = ["freq", "nrg_bal", "siec", "unit", "geo", "time"]
    sizes = [1, 1, len(siecs), 1, len(geos), len(years)]
    dim = {"freq": ["A"], "nrg_bal": ["GEP"], "siec": siecs, "unit": ["GWH"], "geo": geos, "time": [str(y) for y in years]}
    val = {}
    for (g, s, y), v in values.items():
        k = (siecs.index(s) * len(geos) + geos.index(g)) * len(years) + years.index(y)
        val[str(k)] = v
    j = {"version": "2.0", "updated": "2026-12-17T23:00:00+0100", "id": ids, "size": sizes, "value": val,
         "dimension": {d: {"category": {"index": {c: i for i, c in enumerate(dim[d])}}} for d in ids}}
    path.write_text(json.dumps(j))
    return path


def months_rows(area: str, tech: str, year: int, mwh_per_month: float, reported_share: float = 1.0) -> list[dict]:
    rows = []
    for m in range(1, 13):
        hours = pd.Period(f"{year}-{m:02d}").days_in_month * 24
        rep = int(round(hours * reported_share))
        rows.append({"Area": area, "Technology": tech, "Year": year, "Month": m, "hours": hours,
                     "entsoe_mwh": mwh_per_month * reported_share, "entsoe_hours_reported": rep})
    return rows


# ------------------------------------------------------------------------------------------ status

@pytest.mark.parametrize("entsoe,eurostat,status", [
    (100.0, 100.0, ec.COVERAGE_OK),
    (80.0, 100.0, ec.COVERAGE_OK),       # the limit itself is ok, as in the benchmark (|r - 1| > 0.2)
    (120.0, 100.0, ec.COVERAGE_OK),
    (79.0, 100.0, ec.COVERAGE_LOW),
    (121.0, 100.0, ec.COVERAGE_HIGH),
    (0.0, 100.0, ec.COVERAGE_LOW),
    (50.0, 0.0, ec.COVERAGE_NO_EUROSTAT),   # a Eurostat zero is missing, never real generation
    (50.0, np.nan, ec.COVERAGE_NO_EUROSTAT),
    (np.nan, 100.0, ec.COVERAGE_NO_ENTSOE),
])
def test_coverage_status(entsoe, eurostat, status):
    assert ec.coverage_status(entsoe, eurostat)[1] == status


def test_benchmark_uses_the_shared_limit():
    import benchmark_datasets as bd
    assert bd.MAX_EUROSTAT_DEV == ec.COVERAGE_TOLERANCE
    assert bd.usability(1.0, 79.0, 100.0, 100, 100, 0.0) == ["ENTSO-E/Eurostat annual generation 0.79 outside 1 +- 0.2"]
    assert bd.usability(1.0, 80.0, 100.0, 100, 100, 0.0) == []
    assert bd.usability(1.0, 80.0, 0.0, 100, 100, 0.0) == ["no Eurostat gross generation"]
    assert bd.usability(1.0, np.nan, 10.0, 100, 100, 0.0) == ["no ENTSO-E annual generation"]


@pytest.mark.parametrize("area,geo", [("Germany (DE)", "DE"), ("DK1", "DK"), ("NO4", "NO"), ("SE2", "SE"),
                                      ("Greece (GR)", "EL"), ("United Kingdom (UK)", "UK"), ("Åland Islands (ÅL)", None)])
def test_eurostat_country(area, geo):
    assert ec.eurostat_country(area) == geo


# ------------------------------------------------------------------------------------------ table

def test_zones_share_their_country_value_and_wind_types_the_total(tmp_path):
    rows = months_rows("DK1", "Wind", 2020, 600_000.0) + months_rows("DK2", "Wind", 2020, 200_000.0)
    rows += months_rows("DK1", "PV", 2020, 50_000.0) + months_rows("DK2", "PV", 2020, 50_000.0)
    e = jsonstat({("DK", "RA300", 2020): 9600.0, ("DK", "RA420", 2020): 2000.0}, tmp_path / "e.json")
    cov = ec.coverage_table(pd.DataFrame(rows), ec.read_jsonstat(e))
    w = cov[(cov["Technology"] == "Wind") & (cov["Year"] == 2020)].set_index("Area")
    # (600 + 200) GWh/month x 12 = 9600 GWh against 9600: ok, for both zones
    assert w.loc["DK1", "coverage_ratio"] == pytest.approx(1.0) and w.loc["DK2", "coverage_ratio"] == pytest.approx(1.0)
    assert set(w["coverage"]) == {ec.COVERAGE_OK}
    pv = cov[(cov["Technology"] == "PV")].set_index("Area")
    assert pv.loc["DK1", "coverage_ratio"] == pytest.approx(0.6) and pv.loc["DK2", "coverage"] == ec.COVERAGE_LOW
    for tech in ("Wind Onshore", "Wind Offshore"):
        t = cov[cov["Technology"] == tech].set_index("Area")
        assert t.loc["DK1", "coverage_ratio"] == pytest.approx(1.0)
        assert t.loc["DK2", "coverage"] == ec.COVERAGE_OK


def test_eurostat_zero_and_missing_years_are_no_eurostat(tmp_path):
    rows = months_rows("Romania (RO)", "PV", 2022, 100_000.0) + months_rows("Romania (RO)", "PV", 2023, 100_000.0) \
        + months_rows("Romania (RO)", "PV", 2024, 100_000.0)
    e = jsonstat({("RO", "RA420", 2022): 1200.0, ("RO", "RA420", 2023): 0.0}, tmp_path / "e.json")
    cov = ec.coverage_table(pd.DataFrame(rows), ec.read_jsonstat(e)).set_index(["Technology", "Year"])
    assert cov.loc[("PV", 2022), "coverage"] == ec.COVERAGE_OK
    assert cov.loc[("PV", 2023), "coverage"] == ec.COVERAGE_NO_EUROSTAT     # a zero
    assert cov.loc[("PV", 2024), "coverage"] == ec.COVERAGE_NO_EUROSTAT     # not in the file
    assert np.isnan(cov.loc[("PV", 2023), "coverage_ratio"])


def test_partial_years_are_scaled_by_the_reported_hours(tmp_path):
    rows = months_rows("Belgium (BE)", "PV", 2021, 100_000.0, reported_share=0.5)
    e = jsonstat({("BE", "RA420", 2021): 1200.0}, tmp_path / "e.json")
    cov = ec.coverage_table(pd.DataFrame(rows), ec.read_jsonstat(e))
    r = cov[cov["Technology"] == "PV"].iloc[0]
    assert r["entsoe_reported_share"] == pytest.approx(0.5, abs=1e-3)
    assert r["entsoe_mwh_scaled"] == pytest.approx(1_200_000.0, rel=1e-3)
    assert r["coverage"] == ec.COVERAGE_OK
    none = ec.coverage_table(pd.DataFrame(months_rows("Belgium (BE)", "PV", 2021, 0.0, reported_share=0.0)),
                             ec.read_jsonstat(e))
    assert none[none["Technology"] == "PV"]["coverage"].iloc[0] == ec.COVERAGE_NO_ENTSOE
    # fewer than half the hours: no annual comparison (the scaled ratio is still given)
    few = ec.coverage_table(pd.DataFrame(months_rows("Belgium (BE)", "PV", 2021, 10_000.0, reported_share=0.4)),
                            ec.read_jsonstat(e))
    r = few[few["Technology"] == "PV"].iloc[0]
    assert r["coverage"] == ec.COVERAGE_NO_ENTSOE and r["coverage_ratio"] == pytest.approx(0.1, rel=1e-2)


def test_zone_share_is_the_countrys(tmp_path):
    """A zone without ENTSO-E data lowers its country's share; below 50 % all zones are no_entsoe."""
    rows = months_rows("SE1", "PV", 2022, 1000.0) + months_rows("SE2", "PV", 2022, 0.0, reported_share=0.0) \
        + months_rows("SE3", "PV", 2022, 0.0, reported_share=0.0)
    e = jsonstat({("SE", "RA420", 2022): 12.0}, tmp_path / "e.json")
    cov = ec.coverage_table(pd.DataFrame(rows), ec.read_jsonstat(e))
    pv = cov[cov["Technology"] == "PV"].set_index("Area")
    assert pv.loc["SE1", "entsoe_country_reported_share"] == pytest.approx(1 / 3, rel=1e-3)
    assert set(pv["coverage"]) == {ec.COVERAGE_NO_ENTSOE}


# ------------------------------------------------------------------------------------------ rule

def coverage_frame(area: str, tech: str, statuses: dict, ratios: dict | None = None, entsoe: dict | None = None,
                   eurostat: float = 1000.0) -> pd.DataFrame:
    rows = []
    for y, s in statuses.items():
        r = (ratios or {}).get(y, {"low": 0.5, "ok": 1.0, "high": 1.5}.get(s, np.nan))
        euro = np.nan if s == ec.COVERAGE_NO_EUROSTAT else eurostat
        ent = (entsoe or {}).get(y, r * eurostat if np.isfinite(r) else np.nan)
        rows.append({"Area": area, "Technology": tech, "Year": y, "coverage": s, "coverage_ratio": r,
                     "eurostat_mwh": euro, "entsoe_country_mwh_scaled": ent})
    return pd.DataFrame(rows)


def test_three_consecutive_low_years_are_invalid():
    cov = coverage_frame("Hungary (HU)", "PV", {2017: "ok", 2018: "ok", 2019: "low", 2020: "low", 2021: "low",
                                                2022: "ok", 2023: "low", 2024: "low"})
    d = ec.derive_invalid_periods(cov)
    assert len(d) == 1
    assert (d.iloc[0]["first_month"], d.iloc[0]["last_month"]) == ("2019-01", "2021-12")
    assert d.iloc[0]["years_low"] == "2019 2020 2021"


def test_a_gap_breaks_the_run():
    cov = coverage_frame("Hungary (HU)", "PV", {2019: "low", 2020: "low", 2021: "no_eurostat", 2022: "low"},
                         entsoe={2021: 900.0})
    assert ec.derive_invalid_periods(cov).empty


def test_extension_to_years_without_eurostat():
    # low 2021-2024, 2025 without Eurostat: ENTSO-E 2025 / Eurostat 2024 = 0.6 < 0.8 -> extended
    cov = coverage_frame("Slovenia (SI)", "PV", {2021: "low", 2022: "low", 2023: "low", 2024: "low",
                                                 2025: "no_eurostat"}, entsoe={2025: 600.0})
    d = ec.derive_invalid_periods(cov).iloc[0]
    assert d["last_month"] == "2025-12" and d["years_extended"] == "2025"
    # ENTSO-E jumps to 0.9 of the last Eurostat value: a sign that the reporting changed -> not extended
    cov = coverage_frame("Slovenia (SI)", "PV", {2021: "low", 2022: "low", 2023: "low", 2024: "low",
                                                 2025: "no_eurostat"}, entsoe={2025: 900.0})
    d = ec.derive_invalid_periods(cov).iloc[0]
    assert d["last_month"] == "2024-12" and d["years_extended"] == ""


def test_high_is_listed_not_marked():
    cov = coverage_frame("Poland (PL)", "PV", {2019: "high", 2020: "high", 2021: "high", 2022: "ok"})
    assert ec.derive_invalid_periods(cov).empty
    assert list(ec.high_cases(cov)["Year"]) == [2019, 2020, 2021]


def test_wind_rule_and_zones_follow_the_same_rule():
    cov = pd.concat([coverage_frame(z, "Wind", {2015: "low", 2016: "low", 2017: "low"}) for z in ("SE1", "SE2")])
    d = ec.derive_invalid_periods(cov)
    assert sorted(d["Area"]) == ["SE1", "SE2"] and set(d["Technology"]) == {"Wind"}


def test_manual_entries_are_merged():
    manual = pd.DataFrame([{"Area": "Austria (AT)", "Technology": "PV", "first_month": "2019-01",
                            "last_month": "2023-12", "source": "manual", "years_low": "", "years_extended": "",
                            "ratio_min": np.nan, "ratio_max": np.nan, "reason": "hand"}])
    derived = ec.derive_invalid_periods(coverage_frame("Austria (AT)", "PV", {y: "low" for y in range(2019, 2026)}))
    merged = ec.merge_periods(manual, derived)
    assert len(merged) == 1
    r = merged.iloc[0]
    assert (r["first_month"], r["last_month"]) == ("2019-01", "2025-12")
    assert r["source"] == "entsoe_coverage+manual" and "hand" in r["reason"]
    # a separate later period stays separate
    other = ec.merge_periods(manual, ec.derive_invalid_periods(
        coverage_frame("Austria (AT)", "PV", {2015: "ok", 2016: "ok", 2025: "low"})))
    assert len(other) == 1 and other.iloc[0]["source"] == "manual"


# ------------------------------------------------------------------------------------------ repository

def test_repository_list_is_derived_from_the_repository_coverage():
    """data/invalid_observations.csv must be what the rule gives on data/entsoe_coverage.csv, merged
    with the hand-written entries (no hand edits that go out of date)."""
    import build_entsoe_coverage as bec
    cov = pd.read_csv(REPO / "data" / "entsoe_coverage.csv")
    expect = ec.merge_periods(bec.manual_table(), ec.derive_invalid_periods(cov))
    have = ec.read_invalid_csv(REPO / "data" / "invalid_observations.csv")
    key = ["Area", "Technology", "first_month", "last_month", "source"]
    assert have[key].reset_index(drop=True).equals(expect[key].astype(str).reset_index(drop=True))
    for c in ("ratio_min", "ratio_max"):
        assert np.allclose(have[c].astype(float), expect[c].astype(float), equal_nan=True, atol=1e-4)


def test_repository_coverage_is_complete():
    cov = pd.read_csv(REPO / "data" / "entsoe_coverage.csv")
    import weather_energy_monthly as wem
    assert set(cov["Year"]) == set(YEARS)
    assert set(cov["Technology"]) == {"PV", "Wind", "Wind Onshore", "Wind Offshore"}
    assert set(cov["Area"]) == set(wem.countries_codes)
    assert set(cov["coverage"]) <= set(ec.COVERAGE_STATUSES)
    for tech in ("Wind Onshore", "Wind Offshore"):
        a = cov[cov["Technology"] == "Wind"].set_index(["Area", "Year"])["coverage"]
        b = cov[cov["Technology"] == tech].set_index(["Area", "Year"])["coverage"]
        assert a.equals(b.loc[a.index])


# ------------------------------------------------------------------------------------------ use

def test_invalid_month_carries_the_fallback(monkeypatch):
    """regenerate_factors: an invalid month gets its calendar month's fallback, or 1.0 without one."""
    import regenerate_factors as rf
    entry = fh.InvalidObservation("Austria (AT)", "PV", (2016, 1), (2016, 12), "test")
    monkeypatch.setattr(fh, "invalid_observations", lambda: (entry,))
    rows = []
    for y in (2015, 2016):
        for m in range(1, 13):
            for area in ("Austria (AT)", "Hungary (HU)"):
                rows.append({"Area": area, "Technology": "PV", "Year": y, "Month": m, "row": 0,
                             "Factor": 0.3 if (y == 2016) else 0.9, "modelled_asbuilt_mwh": 10.0,
                             "modelled_2025_mwh": 10.0})
    table = pd.DataFrame(rows)
    out = rf.recompute_fallback_rows(rf.classify_observed_period(table))
    at16 = out[(out["Area"] == "Austria (AT)") & (out["Year"] == 2016)]
    assert set(at16["Status"]) == {fh.STATUS_INVALID_OBSERVATION}
    assert np.allclose(at16["Factor"], 0.9)          # the fallback from 2015, never the 0.3
    assert bool(at16["Is_Invalid"].all())
    hu16 = out[(out["Area"] == "Hungary (HU)") & (out["Year"] == 2016)]
    assert set(hu16["Status"]) == {fh.STATUS_OBSERVED} and np.allclose(hu16["Factor"], 0.3)
    # no usable month at all: 1.0, still invalid_observation
    only = table[table["Year"] == 2016]
    out = rf.recompute_fallback_rows(rf.classify_observed_period(only))
    at = out[out["Area"] == "Austria (AT)"]
    assert np.allclose(at["Factor"], fh.NO_HISTORY_FACTOR) and set(at["Status"]) == {fh.STATUS_INVALID_OBSERVATION}


def test_annual_coverage_columns(tmp_path):
    import build_factor_qa as bfq
    scan = pd.DataFrame(months_rows("Netherlands (NL)", "Wind", 2023, 100_000.0)
                        + months_rows("Netherlands (NL)", "PV", 2023, 10_000.0))
    e = jsonstat({("NL", "RA300", 2023): 1800.0, ("NL", "RA420", 2023): 120.0}, tmp_path / "e.json")
    cols = bfq.coverage_columns(scan, e, None)
    w = cols[cols["Technology"] == "Wind"].iloc[0]
    assert w["coverage"] == ec.COVERAGE_LOW and w["coverage_ratio"] == pytest.approx(1200 / 1800)
    assert cols[cols["Technology"] == "PV"].iloc[0]["coverage"] == ec.COVERAGE_OK
    assert set(cols["Technology"]) == {"PV", "Wind", "Wind Onshore", "Wind Offshore"}
    assert "updated 2026-12-17" in w["eurostat_version"]
    with pytest.raises(ValueError):
        bfq.coverage_columns(scan.drop(columns="entsoe_hours_reported"), e, None)


def test_release_needs_the_qa_table_with_coverage(tmp_path):
    import build_release_archives as bra
    assert bra.check_qa_table(tmp_path / "absent.csv")
    p = tmp_path / "factor_qa_annual.csv"
    p.write_text("Area,Technology,Year,factor_annual\n")
    assert bra.check_qa_table(p)
    p.write_text("Area,Technology,Year,coverage,coverage_ratio,factor_calculated_median\n")
    assert bra.check_qa_table(p) == []
    for rel in ("data/entsoe_coverage.csv", "data/invalid_observations.csv"):
        assert rel in bra.RELEASE_DATA_FILES


def test_released_qa_table_leaves_out_the_capacity(tmp_path):
    """The as-built capacity follows official totals, some withheld; the released copy leaves it and
    the capacity factors on it out, the other cells unchanged."""
    import build_release_archives as bra
    src = tmp_path / "qa" / "factor_qa_annual.csv"
    src.parent.mkdir()
    src.write_text("Area,Technology,Year,asbuilt_capacity_mw,modelled_cf,entsoe_cf_on_modelled_capacity,"
                   "coverage,coverage_ratio,factor_calculated_median\n"
                   "Italy (IT),PV,2021,11289.8,0.15,0.13,ok,0.95123,0.91\n", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    names = bra.copy_release_data(out, repo=tmp_path, files=(), filtered=frozenset(), full_tables=[], extra=[src])
    assert [n for n, _, _ in names] == ["factor_qa_annual.csv"]
    assert (out / "factor_qa_annual.csv").read_text(encoding="utf-8") == (
        "Area,Technology,Year,coverage,coverage_ratio,factor_calculated_median\n"
        "Italy (IT),PV,2021,ok,0.95123,0.91\n")
    assert not set(bra.QA_RELEASE_DROP_COLUMNS) & set(bra.QA_REQUIRED_COLUMNS)


KOSOVO_ROW = "Kosovo (XK)\nPV\n2016\n0\n0\n8784\n0\n\nXK\n\n0\n127\n\nno_entsoe"


def test_kosovo_exception_is_one_value_in_one_row_of_one_file():
    import withheld_values as wv
    w = wv.Withheld(context={127.0: ("Hidden", "Hidden X 2021")})   # cue: the source's own name
    text = "Hidden\nPV\n2016\n" + KOSOVO_ROW
    assert wv.find_leaks(text, w, "entsoe_coverage.csv") == []
    assert len(wv.find_leaks(text, w, "other.csv")) == 1             # another file: refused
    assert len(wv.find_leaks(text, w)) == 1                           # no file name: refused
    other_row = KOSOVO_ROW.replace("2016", "2017")                    # the same value in another row
    assert len(wv.find_leaks("Hidden\n" + other_row, w, "entsoe_coverage.csv")) == 1
    w128 = wv.Withheld(context={128.0: ("Hidden", "x")})              # another value in the same row
    assert len(wv.find_leaks("Hidden\n" + KOSOVO_ROW.replace("127", "128"), w128, "entsoe_coverage.csv")) == 1
    assert len(wv.ALLOWED_IN_FILE) == 1
    assert not any("XK" in p for p in wv.ALLOWED_CONTEXTS)             # not in the file-blind list


def test_repository_coverage_file_has_only_the_kosovo_exception():
    import official_tables
    import withheld_values as wv
    full = official_tables.full_paths()
    if full is None:
        pytest.skip("full official tables not available")
    w = wv.find_withheld(list(full.values()))
    text = wv.read_text(REPO / "data" / "entsoe_coverage.csv")
    assert wv.find_leaks(text, w, "entsoe_coverage.csv") == []
    hits = wv.find_leaks(text, w)                                     # without the exception
    assert [v for _, v, _ in hits] == [127.0]
    assert KOSOVO_ROW in text and text.count(KOSOVO_ROW) == 1
