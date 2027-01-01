#!/usr/bin/env python3
"""Benchmark CERFRES, PECD 4.2, EMHIRES and Renewables.ninja against ENTSO-E (steps 16 to 18).

    python scripts/benchmark_datasets.py --year 2015 --cerfres-root <run> --out-dir <dir> [--months 1 7]

Writes tables (CSV and LaTeX), figures and RULES.md (the rules below, with the year's inputs and the
excluded countries) to --out-dir, a new folder (an existing non-empty folder is refused). The rules
were fixed before any model score was looked at; nothing is tuned or picked by score.

Rules
-----
Observations. ENTSO-E Transparency Platform, Actual Generation per Production Type (16.1.B&C), the
monthly AggregatedGenerationPerType files, rows of the country areas (AreaTypeCode containing CTY),
"Wind Onshore", "Wind Offshore" and "Solar". Duplicate time stamps keep the latest UpdateTime. Values
at 15 and 30 min resolution become hourly means over [t, t+1h), labelled t (UTC, the period start, as
ENTSO-E labels); an hour counts only if its sub-hourly values cover it completely.

Capacity factors. Every dataset is a true capacity factor; nothing is divided by its own maximum.
Observations: hourly mean generation / official installed capacity of the same area, linear in time
between the year-end values (31 December of the year before and of the year), taken at the middle of
the hour; both year ends must exist. The official values are the tables CERFRES uses
(official_tables). Step 17: Eurostat's capacity (nrg_inf_epcrw, a positive value at 31 December of
the observation's own area) comes first, for wind onshore and offshore (PV: see PV basis), because the
usability check compares with Eurostat's generation; where Eurostat has no value, the preferred
source per year as CERFRES ranks them (wind_fleet.preference_rank with the country's target sources;
pv_distributed.official_year_ends with the country's series sources for PV). Every year end where
Eurostat and that source differ by more than 15 % is listed (official_capacity_sources.csv). Great
Britain: ENTSO-E's "United Kingdom" country area is Great Britain (Northern Ireland is in the SEM),
so its capacity is the GB series (ENTSO-E A68, as of 1 January), not the UK one (Eurostat has none
for GB). CERFRES: modelled power / modelled capacity in operation in the month (as-built fleet,
uncorrected per-farm series of the run). Wind onshore and offshore are taken separately from the
per-farm series (installation_type).

Wind losses (step 17). CERFRES wind output includes the fixed 10 % for losses other than wakes
(wind_losses.WIND_OTHER_LOSSES; output x 0.90): taken from the files when a root made by
scripts/apply_wind_losses.py says so (attribute wind_other_losses), applied here otherwise. The same
10 % for every country, onshore and offshore, and every year; not tuned by any score.

Calibrated CERFRES (step 17). A second CERFRES row, "CERFRES (calibrated, test year excluded)": per
country, technology (onshore, offshore, PV) and calendar month one factor = sum of observed / sum of
modelled capacity factor over the common valid hours of the same month of every training year, then
applied to the test year (the uncorrected series with the loss x the month's factor). Training
years: 2015-2025 without the test year; a year counts for a country and technology only where its
observations pass the usability rule below in that year (same months as evaluated). The test year
is never in the training. No cap, no smoothing, nothing chosen by score. A missing month of a
training year in the CERFRES root stops the run. The observations include curtailment (and outages
and reporting errors), so the calibrated row includes them too.

PV basis. All PV capacity factors are per DC (module, MWp) capacity. PECD 4.2 states it ("the
capacity factor time series is normalised against the module's peak (DC) capacity", PUG v1.2,
Sect. 2.9.2.3); EMHIRES and Renewables.ninja are taken as DC (their documentation was not checked
here; Ninja's PV model is specified per kWp). Official values (step 18; fixed before any result was
computed with it), per country and year end, in this order:
  1. a value whose source states DC: Eurostat rows with AC/DC "DC", a national source stating DC
     (Terna, DESNZ), Energy-Charts' "Solar DC <n> MW" in its Note (Germany); among several, Eurostat
     first, then the national source, then Energy-Charts;
  2. else Eurostat's AC value x the country's own DC/AC ratio, from the nearest year end (a tie: the
     later one) where official values of that year end state DC and AC for the same coverage (both
     Notes "includes rooftop PV: yes"); the same source first, then DC and AC each by Eurostat,
     national, Energy-Charts; a ratio is accepted only within 1.0-1.6; rejected pairs are listed
     (official_pv_ratios_rejected.csv);
  3. else Eurostat's AC value x 1.25 (the model's own DC/AC ratio);
  4. else the step 17 order (Eurostat's value, then the country's series sources,
     pv_distributed.official_year_ends), a stated DC value as it is, a stated AC value x the
     country's ratio (else 1.25), a value without a stated basis read in the rating CERFRES assumes
     for the country (config.PV_DISTRIBUTED_SERIES; DC where none; as AC: x ratio, else x 1.25).
Energy-Charts' "Solar AC" is a series name, not a stated basis (fetch_official_capacity.pv_basis),
except in Germany's rows, which give the Solar AC and Solar DC series both. A jump between two year ends from a change
of basis alone: where the country has an official DC/AC ratio, every AC value is converted with it
(nearest year end), which removes the jump; where it has none, the observation year between the two
year ends is not used for PV (usability reason "PV basis changes between year ends"). Each change of
source or basis is listed with the growth of the series used, of one source on one stated basis over
the same two year ends, and the handling (official_pv_basis_switches.csv). Per area and year end: the rule, source, ratio, the step 17 value
(every AC value x 1.25) and the change of the observed capacity factor (official_pv_basis*.csv).
Eurostat collects PV as AC and DC and its total takes the smaller of the two where both exist
(metadata nrg_inf_epc_esms, Sect. 3.1).
CERFRES: utility rows at their AC-equivalent capacity (MWp / 1.25) times the TZ-scaling multiplier,
plus the month's distributed capacity from the model's own rule (weather_energy_monthly
.distributed_area_ac, in MWac-equivalent), times 1.25. Solar-thermal (CSP) rows are left out of
CERFRES PV (power and capacity), as in Eurostat's PV, EMHIRES, Ninja and PECD.

Time labels. Everything is put on ENTSO-E's convention (mean over the hour starting at the label):
CERFRES wind is instantaneous at the label (file attribute wind_time) and PECD wind is ERA5's
instantaneous analysis at the label: both become (x(t) + x(t+1h)) / 2 labelled t. CERFRES PV is
already the mean over [t, t+1h). PECD PV: ERA5 radiation is accumulated over the hour ending at the
label (ERA5 documentation; the PECD PUG does not state the label), so its label is moved 1 h earlier.
Renewables.ninja documents "the beginning of the time period" and hourly means: unchanged. EMHIRES:
no documentation reached; taken as the hour's start (unchanged). The lag of highest correlation over
all countries is reported per dataset and technology (lags_*.csv); a lag other than 0 is reported as
a disagreement, never used to shift.

Countries and hours. A country's observations of a technology are used only if (decided from
observations and official statistics alone): at least 90 % of the evaluated hours are valid; the
annual ENTSO-E generation (full calendar year, scaled up for missing hours) is within 20 % of
Eurostat's gross electricity production (nrg_bal_peh, GEP: wind onshore + offshore against RA300,
Solar against RA420 PV); the official capacity exists at both year ends and is at least 50 MW; and at
most 1 % of the valid hours have an observed capacity factor above 1. Excluded countries are listed
with the reason (excluded_*.csv). Two tables (step 18), each with the same countries and hours for
every dataset: the main table (tables_main.tex) with uncorrected CERFRES, PECD 4.2, EMHIRES and
Renewables.ninja, over the countries and hours common to these only; the calibrated table
(tables_calibrated.tex) with the calibrated CERFRES next to all the others, over the countries and
hours common to all of them (the countries where the calibration exists). Each country uses the
hours valid in the observations and in every dataset of the table. The countries of each table are
named in its captions, figures (averages_<table>_*.png, countries_<table>_*.png) and CSV
(metrics_per_country.csv column "table"; metrics_averages.csv columns "block" and "countries"; rows
with table "available" are every country on the datasets that have it, for reference only).
Averages over countries: unweighted, and weighted by the mean official capacity over the common
hours.

PECD wind per country. PECD 4.2 gives existing wind (onshore technology 30, offshore 20,
resource_grade_b) per PEON / PEOF zone only. Country = zone code prefix (UK -> GB; Northern Ireland,
UKNI, left out of GB as in ENTSO-E). Zones are averaged with weights = the CERFRES capacity per zone in
December of PECD's fleet year (2020, PUG Sect. 2.9.1: "wind power plants that were in operation as of
December 2020"); each farm goes to the zone whose region mask covers its 0.25 degree cell most (among
its country's zones; the nearest covered cell when its own is not covered). A weighted zone without a
value at an hour leaves the hour out.

PECD PV per country. NUTS 0 series of the four types. Fixed mix: distributed capacity takes the mean
of types 60 (industrial rooftop) and 61 (residential rooftop); utility capacity takes 63 (single-axis
tracker) where the CERFRES tracker rule applies (functions.default_tracking with the run's
tracking_max_lat) and 62 (fixed) otherwise; weights = the CERFRES DC capacity of each part, averaged
over the evaluated months. The four types are also scored separately (pecd_pv_types_*.csv) as a range.

Metrics, per country and dataset: mean bias (model - observation), normalised bias (bias / mean
observation), MAE, RMSE, Pearson r; for hourly values and for daily means (UTC days with 24 common
hours); for PV also over daylight hours (sun above the horizon at the middle of the hour at the
country's geographic centre, CENTRES).

Caveats written to RULES.md: observations include curtailment and outages, CERFRES does not model
curtailment (outages only as the fixed 10 % loss); uncorrected CERFRES 1.3.0 is not adjusted to
observed generation, the calibrated row is (other years only); Renewables.ninja is bias-corrected to
national generation (its file headers); PECD 4.2 is not bias-corrected to generation but its wind
losses and turbine parameters were adjusted per country "to better fit measured data" (PUG Sect.
2.9.1.6); EMHIRES: see RULES.md.

Other modes
-----------
--paper-check: the paper's benchmark (notebooks/comparison.ipynb, the old method, with its errors)
on the same input files, compared cell by cell with Tables 4 and 5 of the manuscript.
--steps: the old method, then one correction at a time, on the evaluated months (steps.csv); the
uncorrected CERFRES without the 10 % loss is one of the steps.
--training-years, --calibration-root: the calibration's years and run root (default 2015-2025 without
the test year, and --cerfres-root); other training years only with --preliminary. --no-calibration
leaves the calibrated row out.

Inputs are only read. Python on cyclone: CERFRES_v1.2_env, PYTHONDONTWRITEBYTECODE=1.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import datetime as dt
import glob
import hashlib
import importlib
import io
import json
import os
import re
import warnings
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.append(str(REPO))  # appended: the run's code (--cerfres-code) is put first, see code_module
import wind_losses as wl  # noqa: E402  (this repository's: the value of the 10 % loss)
import entsoe_coverage as ec  # noqa: E402  (step 19: the ENTSO-E/Eurostat limit, shared with the factor QA)

NAB = Path("/Data/gfi/vindenergi/nab015")
DEFAULTS = {
    "entsoe_dir": NAB / "Actual_Generation/AggregatedGenerationPerType_2026-12-23",   # config.ACTUAL_GENERATION_DIR
    "pecd_root": NAB / "PECD4.2",
    "eurostat_root": NAB / "validation/benchmark_inputs",
    "emhires_onshore": NAB / "Wind_data/EMHIRES_WIND_ONSHORE_COUNTRY/EMHIRES_WIND_COUNTRY_June2019.csv",
    "emhires_offshore": NAB / "Wind_data/EMHIRES_WIND_OFFSHORE/TS.CF.OFFSHORE.30yr.date.txt",
    "emhires_pv": NAB / "Solar_data/EMHIRES_PV_COUNTRY/EMHIRESPV_TSh_CF_Country_19862015.csv",
    "ninja_wind_dir": NAB / "Wind_data/Renewables_ninja",
    "ninja_pv_dir": NAB / "Solar_data/Renewables_ninja",
    "old_cerfres_dir": NAB / "highres-renewable-dataset/country-aggregated-production",
    "paper_tex": NAB / "Copernicus_LaTeX_Package/GMD_submission.tex",
}

TECHS = ("onshore", "offshore", "pv")
TECH_LABEL = {"onshore": "Wind onshore", "offshore": "Wind offshore", "pv": "Solar PV"}
ENTSOE_TYPE = {"onshore": "Wind Onshore", "offshore": "Wind Offshore", "pv": "Solar"}
RES_HOURS = {"PT15M": 0.25, "PT30M": 0.5, "PT60M": 1.0}
CODE_FIX = {"UK": "GB", "EL": "GR"}
C_UNC = "CERFRES (uncorrected)"
C_CAL = "CERFRES (calibrated, test year excluded)"
DATASETS = (C_UNC, C_CAL, "PECD", "EMHIRES", "Ninja")
LONG_NAME = {C_UNC: C_UNC, C_CAL: C_CAL, "PECD": "PECD 4.2", "EMHIRES": "EMHIRES", "Ninja": "Renewables.ninja"}
SHORT = {C_UNC: "C", C_CAL: "Cc", "PECD": "P", "EMHIRES": "E", "Ninja": "N"}
EUROSTAT_CAPACITY = "Eurostat nrg_inf_epcrw"
RESTRICTED_SOURCES = ("Terna", "ENTSO-E NGC", "MAVIR", "SEAI")   # Redistributable = no
CAPACITY_DIFF_LIST = 0.15   # year ends where Eurostat and the next source differ more are listed
TRAINING_YEARS = tuple(range(2015, 2026))
PECD_FLEET_YEAR = 2020
PECD_PV_TYPES = ("60", "61", "62", "63")
MIN_COVERAGE = 0.90
MAX_EUROSTAT_DEV = ec.COVERAGE_TOLERANCE   # 0.20, the coverage limit of the released factor QA (step 19)
MIN_CAPACITY_MW = 50.0
MAX_SHARE_CF_ABOVE_1 = 0.01
LAGS = tuple(range(-3, 4))
METRICS = ("bias", "nbias", "mae", "rmse", "r")
EUROSTAT_SIEC = {"wind": "RA300", "pv": "RA420", "solar_thermal": "RA410"}
OFFICIAL_AREA = {"GB": "GB"}  # ENTSO-E's United Kingdom (UK) country area is Great Britain
# where the observation's own area has no official series of a technology: the country series, noted
# (GB PV: only DESNZ's UK series exists; Northern Ireland is about 1 to 2 % of UK PV)
OFFICIAL_AREA_FALLBACK = {"GB": "UK"}
# geographic centres (degrees N, E), rounded: the daylight mask's point, independent of any dataset
CENTRES = {"AT": (47.6, 14.1), "BE": (50.6, 4.6), "BG": (42.7, 25.5), "CH": (46.8, 8.2), "CY": (35.0, 33.2),
           "CZ": (49.8, 15.5), "DE": (51.1, 10.4), "DK": (56.0, 10.0), "EE": (58.6, 25.0), "ES": (40.2, -3.6),
           "FI": (64.0, 26.0), "FR": (46.6, 2.4), "GB": (54.0, -2.0), "GR": (39.1, 22.0), "HR": (45.1, 15.2),
           "HU": (47.2, 19.5), "IE": (53.2, -8.0), "IT": (42.8, 12.6), "LT": (55.3, 23.9), "LU": (49.8, 6.1),
           "LV": (56.9, 24.6), "ME": (42.7, 19.3), "MK": (41.6, 21.7), "NL": (52.2, 5.5), "NO": (64.5, 12.0),
           "PL": (52.0, 19.4), "PT": (39.6, -8.0), "RO": (45.9, 25.0), "RS": (44.0, 20.9), "SE": (62.0, 15.0),
           "SI": (46.1, 14.8), "SK": (48.7, 19.7), "BA": (44.2, 17.8), "AL": (41.2, 20.0), "XK": (42.6, 20.9)}


# ============================================================================ pure functions

def fix_code(code: str) -> str:
    """Country code as ENTSO-E's AreaMapCode has it (UK -> GB, EL -> GR)."""
    code = str(code).strip()
    return CODE_FIX.get(code, code)


def hourly_means(df: pd.DataFrame, keys: list[str], time_col: str = "time", value_col: str = "mw",
                 res_col: str = "res") -> pd.DataFrame:
    """Hourly means of (sub-)hourly values: the duration-weighted mean over [h, h+1h), labelled h.

    df: one row per value with its period start (time_col), value and ENTSO-E resolution code
    (PT15M, PT30M, PT60M). Returns keys + hour, mw, cover (hours covered by non-missing values) and
    valid (cover is exactly one hour)."""
    d = df[keys + [time_col, value_col, res_col]].copy()
    d["dur"] = d[res_col].map(RES_HOURS)
    if d["dur"].isna().any():
        bad = sorted(set(d.loc[d["dur"].isna(), res_col].astype(str)))
        raise ValueError(f"unknown resolution codes {bad}")
    d = d[np.isfinite(pd.to_numeric(d[value_col], errors="coerce"))]
    d["hour"] = pd.to_datetime(d[time_col]).dt.floor("h")
    d["e"] = d[value_col].astype(float) * d["dur"]
    g = d.groupby(keys + ["hour"], sort=True).agg(e=("e", "sum"), cover=("dur", "sum")).reset_index()
    g["mw"] = g["e"] / g["cover"]
    g["valid"] = np.isclose(g["cover"], 1.0)
    return g.drop(columns="e")


def year_end_stamp(year: int) -> pd.Timestamp:
    """The instant a 31 December value stands for: the end of that day."""
    return pd.Timestamp(year=int(year) + 1, month=1, day=1, tz="UTC")


def interpolate_capacity(year_ends: dict, hours: pd.DatetimeIndex) -> np.ndarray:
    """Capacity at the middle of each hour, linear in time between year-end values {year: MW}
    (31 December); NaN outside the first and last year end."""
    if not year_ends:
        return np.full(len(hours), np.nan)
    ys = sorted(int(y) for y in year_ends)
    xp = np.array([year_end_stamp(y).as_unit("ns").value for y in ys], dtype=float)
    fp = np.array([float(year_ends[y]) for y in ys], dtype=float)
    mid = pd.DatetimeIndex(hours + pd.Timedelta(minutes=30)).as_unit("ns").asi8.astype(float)
    out = np.interp(mid, xp, fp)
    out[(mid < xp[0]) | (mid > xp[-1])] = np.nan
    return out


def instant_to_interval(df):
    """Instantaneous hourly values (label = valid time) to means over [t, t+1h) labelled t, by the
    trapezoid (x(t) + x(t+1h)) / 2; NaN where x(t+1h) is missing. Series or DataFrame."""
    nxt = df.copy()
    nxt.index = nxt.index - pd.Timedelta(hours=1)
    return (df + nxt.reindex(df.index)) / 2.0


def end_to_start(df):
    """Values labelled at the end of their hour to the ENTSO-E label (the hour's start)."""
    out = df.copy()
    out.index = out.index - pd.Timedelta(hours=1)
    return out


def zone_weights(zone_capacity: pd.Series, zones) -> tuple[pd.Series, bool]:
    """Weights (sum 1) over zones from capacity per zone; zones without capacity get 0. If no zone
    has capacity: equal weights, and the flag is True."""
    zones = list(zones)
    cap = pd.Series(zone_capacity, dtype=float).reindex(zones).fillna(0.0).clip(lower=0.0)
    if cap.sum() <= 0:
        return pd.Series(1.0 / len(zones), index=zones), True
    return cap / cap.sum(), False


def zone_weighted_mean(values: pd.DataFrame, weights: pd.Series) -> pd.Series:
    """Weighted mean over zone columns; NaN at an hour where a zone with weight > 0 has no value."""
    w = weights[weights > 0]
    if w.empty:
        return pd.Series(np.nan, index=values.index)
    v = values.reindex(columns=w.index)
    out = (v * w.values).sum(axis=1, min_count=len(w)) / w.sum()
    out[v.isna().any(axis=1)] = np.nan
    return out


def metrics(mod, obs) -> dict:
    """n, mean obs, mean model, bias (model - obs), normalised bias (bias / mean obs), MAE, RMSE,
    Pearson r, over the pairs where both are finite."""
    m = np.asarray(mod, dtype=float)
    o = np.asarray(obs, dtype=float)
    ok = np.isfinite(m) & np.isfinite(o)
    m, o = m[ok], o[ok]
    n = int(ok.sum())
    if n < 2:
        return {"n": n, "mean_obs": np.nan, "mean_mod": np.nan, **{k: np.nan for k in METRICS}}
    e = m - o
    mo = float(o.mean())
    r = float(np.corrcoef(m, o)[0, 1]) if m.std() > 0 and o.std() > 0 else np.nan
    return {"n": n, "mean_obs": mo, "mean_mod": float(m.mean()), "bias": float(e.mean()),
            "nbias": float(e.mean() / mo) if mo != 0 else np.nan, "mae": float(np.abs(e).mean()),
            "rmse": float(np.sqrt((e ** 2).mean())), "r": r}


def fractional_bias(mod, obs) -> float:
    """The paper's FB: 2 sum(mod - obs) / sum(mod + obs) over pairs with mod + obs > 0."""
    m = np.asarray(mod, dtype=float)
    o = np.asarray(obs, dtype=float)
    k = (m + o) > 0
    return float(2 * np.sum(m[k] - o[k]) / np.sum(m[k] + o[k])) if k.any() else np.nan


def daily_means(df, min_hours: int = 24):
    """Means per UTC day of hourly values; days with fewer than min_hours finite values are NaN.
    A DataFrame is taken row-wise: a day counts only where every column has the hour."""
    if isinstance(df, pd.Series):
        df = df.to_frame()
        single = True
    else:
        single = False
    ok = df.notna().all(axis=1)
    d = df[ok]
    day = d.index.floor("D")
    mean = d.groupby(day).mean()
    count = d.groupby(day).size()
    mean[count < min_hours] = np.nan
    return mean.iloc[:, 0] if single else mean


def lagged_r(obs: pd.Series, mod: pd.Series, lag: int) -> float:
    """Pearson r of obs(t) and mod(t + lag h)."""
    shifted = mod.copy()
    shifted.index = shifted.index - pd.Timedelta(hours=lag)
    o, m = obs.align(shifted, join="inner")
    return metrics(m, o)["r"]


def best_lag(pairs, lags=LAGS) -> tuple[int, pd.Series]:
    """The lag with the highest mean r over (obs, mod) pairs (countries), and the mean r per lag."""
    table = pd.Series({lag: np.nanmean([lagged_r(o, m, lag) for o, m in pairs]) if pairs else np.nan
                       for lag in lags})
    if table.isna().all():
        return 0, table
    return int(table.idxmax()), table


def solar_elevation(times: pd.DatetimeIndex, lat: float, lon: float) -> np.ndarray:
    """Solar elevation in degrees (NOAA's approximation, good to a fraction of a degree)."""
    t = pd.DatetimeIndex(times)
    if t.tz is not None:
        t = t.tz_convert("UTC").tz_localize(None)
    doy = t.day_of_year.to_numpy()
    hour = t.hour.to_numpy() + t.minute.to_numpy() / 60.0
    g = 2 * np.pi / 365.0 * (doy - 1 + (hour - 12) / 24)
    eqt = 229.18 * (0.000075 + 0.001868 * np.cos(g) - 0.032077 * np.sin(g) - 0.014615 * np.cos(2 * g)
                    - 0.040849 * np.sin(2 * g))
    decl = (0.006918 - 0.399912 * np.cos(g) + 0.070257 * np.sin(g) - 0.006758 * np.cos(2 * g)
            + 0.000907 * np.sin(2 * g) - 0.002697 * np.cos(3 * g) + 0.00148 * np.sin(3 * g))
    tst = hour * 60 + eqt + 4 * lon
    ha = np.radians(tst / 4 - 180)
    la = np.radians(lat)
    cosz = np.sin(la) * np.sin(decl) + np.cos(la) * np.cos(decl) * np.cos(ha)
    return 90 - np.degrees(np.arccos(np.clip(cosz, -1, 1)))


def daylight(hours: pd.DatetimeIndex, lat: float, lon: float) -> np.ndarray:
    """Hours (labelled at their start) whose middle has the sun above the horizon."""
    return solar_elevation(hours + pd.Timedelta(minutes=30), lat, lon) > 0


def pecd_pv_mix(types: dict, w_dist: float, w_track: float, w_fixed: float) -> pd.Series:
    """The fixed PECD PV mix of one country: w_dist (60 + 61) / 2 + w_track 63 + w_fixed 62 (weights
    are normalised to sum 1)."""
    s = w_dist + w_track + w_fixed
    if s <= 0:
        raise ValueError("PV mix weights sum to zero")
    return (w_dist * (types["60"] + types["61"]) / 2.0 + w_track * types["63"] + w_fixed * types["62"]) / s


def usability(cover: float, entsoe_gwh: float, eurostat_gwh: float, cap_start: float, cap_end: float,
              share_cf_above_1: float) -> list[str]:
    """Reasons a country's observations are not used (empty: usable)."""
    why = []
    if not (cover >= MIN_COVERAGE):
        why.append(f"valid hours {cover:.0%} < {MIN_COVERAGE:.0%}")
    ratio, coverage = ec.coverage_status(entsoe_gwh, eurostat_gwh, MAX_EUROSTAT_DEV)
    if coverage == ec.COVERAGE_NO_EUROSTAT:
        why.append("no Eurostat gross generation")
    elif coverage == ec.COVERAGE_NO_ENTSOE:
        why.append("no ENTSO-E annual generation")
    elif coverage in (ec.COVERAGE_LOW, ec.COVERAGE_HIGH):
        why.append(f"ENTSO-E/Eurostat annual generation {ratio:.2f} outside 1 +- {MAX_EUROSTAT_DEV:g}")
    if not (np.isfinite(cap_start) and np.isfinite(cap_end)):
        why.append("official capacity missing at a year end")
    elif min(cap_start, cap_end) < MIN_CAPACITY_MW:
        why.append(f"official capacity below {MIN_CAPACITY_MW:g} MW")
    if np.isfinite(share_cf_above_1) and share_cf_above_1 > MAX_SHARE_CF_ABOVE_1:
        why.append(f"observed CF > 1 in {share_cf_above_1:.1%} of hours")
    return why


# ============================================================================ calibration (step 17)

def training_years(test_year: int, given=None, preliminary: bool = False) -> list[int]:
    """2015-2025 without the test year; other years only for a preliminary run. The test year is
    never a training year."""
    default = [y for y in TRAINING_YEARS if y != test_year]
    if given is None:
        return default
    years = sorted(set(int(y) for y in given))
    if test_year in years:
        raise SystemExit(f"--training-years contains the test year {test_year}: it is never in the calibration")
    if years != default and not preliminary:
        raise SystemExit(f"--training-years {years} differ from 2015-2025 without {test_year}: only with --preliminary")
    return years


def missing_training_months(available: dict[int, list[int]], months) -> dict[int, list[int]]:
    """Training year -> evaluated months the CERFRES root does not have (empty: complete)."""
    return {y: sorted(set(months) - set(have)) for y, have in available.items() if set(months) - set(have)}


def calibration_sums(obs: pd.DataFrame, mod: pd.DataFrame, codes) -> pd.DataFrame:
    """One training year of one technology: per country and calendar month, the sums of observed and
    modelled capacity factor over the hours valid in both, and their number."""
    rows = []
    for c in codes:
        if c not in obs.columns or c not in mod.columns:
            continue
        f = pd.concat({"o": obs[c], "m": mod[c]}, axis=1, join="inner").dropna()
        if f.empty:
            continue
        for mo, g in f.groupby(f.index.month):
            rows.append({"code": c, "month": int(mo), "sum_obs": float(g["o"].sum()),
                         "sum_mod": float(g["m"].sum()), "n_hours": int(len(g))})
    return pd.DataFrame(rows, columns=["code", "month", "sum_obs", "sum_mod", "n_hours"])


def calibration_factors(sums: pd.DataFrame) -> pd.DataFrame:
    """Rows of calibration_sums with a year column, all training years: per country and month the
    factor sum(observed) / sum(modelled) over all training years together; no cap, no smoothing."""
    if sums.empty:
        return pd.DataFrame(columns=["code", "month", "factor", "n_years", "years", "n_hours", "sum_obs", "sum_mod"])
    g = sums.groupby(["code", "month"])
    out = g.agg(sum_obs=("sum_obs", "sum"), sum_mod=("sum_mod", "sum"), n_hours=("n_hours", "sum"),
                n_years=("year", "nunique"),
                years=("year", lambda s: " ".join(str(int(v)) for v in sorted(set(s))))).reset_index()
    out["factor"] = np.where(out["sum_mod"] > 0, out["sum_obs"] / out["sum_mod"].where(out["sum_mod"] > 0), np.nan)
    return out[["code", "month", "factor", "n_years", "years", "n_hours", "sum_obs", "sum_mod"]]


def apply_calibration(mod: pd.DataFrame, factors: pd.DataFrame) -> pd.DataFrame:
    """The model times its country's factor for the hour's calendar month (NaN where none)."""
    out = {}
    months = mod.index.month
    for c in mod.columns:
        f = factors[factors["code"] == c].set_index("month")["factor"]
        if f.empty:
            continue
        out[c] = mod[c] * pd.Series(months, index=mod.index).map(f).astype(float)
    return pd.DataFrame(out, index=mod.index)


# ============================================================================ observations

def entsoe_files(entsoe_dir: Path, year: int) -> list[Path]:
    fs = sorted((Path(entsoe_dir) / str(year)).glob(f"{year}_??_AggregatedGenerationPerType_16.1.B_C_r3.csv"))
    if not fs:
        raise FileNotFoundError(f"no ENTSO-E files for {year} in {entsoe_dir}")
    return fs


def read_entsoe(entsoe_dir: Path, year: int) -> pd.DataFrame:
    """Rows of the country areas for the three production types, deduplicated: code, tech, time
    (UTC, period start), res, mw."""
    cols = ["DateTime(UTC)", "ResolutionCode", "AreaTypeCode", "AreaMapCode", "ProductionType",
            "ActualGenerationOutput[MW]", "UpdateTime(UTC)"]
    tech_of = {v: k for k, v in ENTSOE_TYPE.items()}
    parts = []
    for f in entsoe_files(entsoe_dir, year):
        d = pd.read_csv(f, sep="\t", usecols=cols, low_memory=False)
        d = d[d["AreaTypeCode"].astype(str).str.contains("CTY") & d["ProductionType"].isin(tech_of)]
        parts.append(d)
    d = pd.concat(parts, ignore_index=True)
    d = d.sort_values("UpdateTime(UTC)").drop_duplicates(["AreaMapCode", "ProductionType", "DateTime(UTC)"],
                                                         keep="last")
    out = pd.DataFrame({"code": d["AreaMapCode"].map(fix_code), "tech": d["ProductionType"].map(tech_of),
                        "time": pd.to_datetime(d["DateTime(UTC)"], utc=True), "res": d["ResolutionCode"],
                        "mw": pd.to_numeric(d["ActualGenerationOutput[MW]"], errors="coerce")})
    return out.sort_values(["code", "tech", "time"]).reset_index(drop=True)


def entsoe_hourly(raw: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """tech -> hour x code of hourly mean MW (NaN where the hour is not valid)."""
    h = hourly_means(raw, ["code", "tech"])
    h.loc[~h["valid"], "mw"] = np.nan
    out = {}
    for tech in TECHS:
        t = h[h["tech"] == tech]
        out[tech] = t.pivot(index="hour", columns="code", values="mw").sort_index()
    return out


def entsoe_at_hour_start(raw: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """The old benchmark's reading: the value of the sub-hourly period starting on the hour (the
    other periods dropped by the index intersection), and the maximum over all periods per area."""
    out, mx = {}, {}
    for tech in TECHS:
        t = raw[raw["tech"] == tech]
        p = t.pivot_table(index="time", columns="code", values="mw", aggfunc="sum")
        mx[tech] = p.max(axis=0)
        out[tech] = p[p.index.minute == 0]
    return out, mx


def annual_energy_gwh(hourly: dict[str, pd.DataFrame], year: int) -> pd.DataFrame:
    """Per code and tech: GWh of the valid hours scaled to the whole year, and the valid share."""
    n_year = len(pd.date_range(f"{year}-01-01", f"{year + 1}-01-01", freq="h", inclusive="left"))
    rows = []
    for tech, df in hourly.items():
        df = df[df.index.year == year]
        for code in df.columns:
            s = df[code]
            nv = int(s.notna().sum())
            rows.append({"code": code, "tech": tech, "valid_share_year": nv / n_year,
                         "gwh_scaled": float(s.sum() / 1000 * n_year / nv) if nv else np.nan})
    return pd.DataFrame(rows)


# ============================================================================ official statistics

def code_module(code_dir: Path):
    """Import the CERFRES modules from code_dir (the code the run used); bytecode is not written."""
    code_dir = Path(code_dir).resolve()
    for p in (str(code_dir / "scripts"), str(code_dir)):
        while p in sys.path:
            sys.path.remove(p)
        sys.path.insert(0, p)
    mods = {}
    for name in ("config", "official_tables", "wind_fleet", "pv_distributed", "pv_regional_scaling", "functions"):
        mods[name] = importlib.import_module(name)
        f = Path(getattr(mods[name], "__file__", "")).resolve()
        if code_dir not in f.parents:
            raise ImportError(f"{name} was imported from {f}, not from {code_dir} (PYTHONPATH?)")
    return mods


def eurostat_first(eu: dict, eu_src: dict, other: dict, other_src: dict) -> tuple[dict, dict]:
    """Per year end: Eurostat's value where it is positive, else the other rule's (step 17)."""
    ye, src = {}, {}
    for y in sorted(set(eu) | set(other)):
        v = eu.get(y, np.nan)
        if np.isfinite(v) and v > 0:
            ye[y], src[y] = float(v), eu_src.get(y, EUROSTAT_CAPACITY)
        elif y in other:
            ye[y], src[y] = other[y], other_src.get(y, "")
    return ye, src


def capacity_differences(eu: dict, other: dict, other_src: dict, limit: float = CAPACITY_DIFF_LIST) -> list[dict]:
    """Year ends where Eurostat (positive) and the best other source both exist: ratio and flag."""
    rows = []
    for y in sorted(set(eu) & set(other)):
        a, b = eu[y], other[y]
        if np.isfinite(a) and a > 0 and np.isfinite(b) and b > 0:
            rows.append({"year_end": y, "eurostat_mw": a, "other_mw": b, "other_source": other_src.get(y, ""),
                         "ratio_eurostat_other": a / b, "differs_over_15pct": abs(a / b - 1) > limit})
    return rows


def official_wind(mods, area: str, country: str, tech: str, eurostat: bool = True,
                  with_details: bool = False):
    """{year: MW} at 31 December for wind onshore or offshore: Eurostat's positive value first (step
    17; eurostat=False: the step 16 rule alone), else the preferred source per year as CERFRES ranks
    them. Also {year: source}; with_details also the comparison rows (capacity_differences against
    the best non-Eurostat source)."""
    present, psrc = _official_wind_ranked(mods, area, country, tech)
    if not eurostat:
        return (present, psrc, []) if with_details else (present, psrc)
    eu, esrc = _official_wind_ranked(mods, area, country, tech, only=EUROSTAT_CAPACITY)
    ye, src = eurostat_first(eu, esrc, present, psrc)
    if tech == "onshore":
        t = mods["wind_fleet"].read_official(mods["official_tables"].wind_csv())
        ye, src = replace_restricted(ye, src, eurostat_total_onshore(t[t["Area"] == area]))
    if not with_details:
        return ye, src
    other, osrc = _official_wind_ranked(mods, area, country, tech, drop=EUROSTAT_CAPACITY)
    return ye, src, capacity_differences(eu, other, osrc)


def eurostat_total_onshore(t: pd.DataFrame) -> dict:
    """{year: MW} at 31 December from Eurostat's rows of one area without a split into onshore and offshore: the
    total is the onshore capacity if no source gives the area any offshore wind."""
    if (t["Offshore (MW)"].astype(float) > 0).any():
        return {}
    t = t[(t["Source"] == EUROSTAT_CAPACITY) & t["Onshore (MW)"].isna() & t["Offshore (MW)"].isna()
          & (t["Total (MW)"].astype(float) > 0) & t["As of"].astype(str).str.endswith("-12-31")]
    return {int(str(d)[:4]): float(v) for d, v in zip(t["As of"], t["Total (MW)"])}


def replace_restricted(ye: dict, src: dict, total: dict) -> tuple[dict, dict]:
    """Year ends from a source that may not be redistributed (RESTRICTED_SOURCES) take Eurostat's total where there
    is one, so that the published scores do not give a restricted value back (Bulgaria, onshore, end of 2014)."""
    swap = {y for y in ye if str(src[y]).startswith(RESTRICTED_SOURCES) and y in total}
    return ({y: total[y] if y in swap else v for y, v in ye.items()},
            {y: f"{EUROSTAT_CAPACITY} (total)" if y in swap else s for y, s in src.items()})


def _official_wind_ranked(mods, area: str, country: str, tech: str, only: str | None = None,
                          drop: str | None = None) -> tuple[dict, dict]:
    """The step 16 rule: the preferred source per year as CERFRES ranks them
    (wind_fleet.preference_rank, the country's target sources first), positive values before zeros,
    then the later As of; values as of 1 January count for 31 December before; Notes starting "not
    used in QA" are skipped. only / drop: one source only, or all but one."""
    wf, cfg, ot = mods["wind_fleet"], mods["config"], mods["official_tables"]
    t = wf.read_official(ot.wind_csv())
    col = "Onshore (MW)" if tech == "onshore" else "Offshore (MW)"
    t = t[(t["Area"] == area) & t[col].notna()]
    if only is not None:
        t = t[t["Source"] == only]
    if drop is not None:
        t = t[t["Source"] != drop]
    t = t[~t["Note"].astype(str).str.startswith(wf.NOT_FOR_QA)]
    if t.empty:
        return {}, {}
    pref = (getattr(cfg, "WIND_REGIONAL_SCALING", {}).get(country, {}) or {}).get("sources") \
        or getattr(cfg, "WIND_SOURCE_PREFERENCE", {}).get(country)
    t = t.assign(date=t["As of"].map(wf.fleet_date))
    t = t[(t["date"].dt.month == 12) & (t["date"].dt.day == 31)]
    t = t.assign(year=t["date"].dt.year, mw=t[col].astype(float),
                 rank=t["Source"].map(lambda s: wf.preference_rank(s, pref, wf.SOURCE_RANK)))
    t = t.assign(zero=t["mw"] <= 0).sort_values(["year", "zero", "rank", "As of"],
                                                 ascending=[True, True, True, False])
    t = t.groupby("year").head(1)
    return dict(zip(t["year"], t["mw"])), dict(zip(t["year"], t["Source"]))


def official_pv_dc(mods, area: str, country: str, eurostat: bool = True, with_details: bool = False):
    """{year: MWp} at 31 December for PV: Eurostat's positive value first (step 17; eurostat=False:
    the step 16 rule alone), else pv_distributed.official_year_ends with the country's series
    sources; each value from its stated basis to DC at the DC/AC ratio, a value without a stated
    basis (Eurostat's included) read in the rating CERFRES assumes for the country (DC where none).
    Also {year: source}; with_details also the comparison rows."""
    present, psrc = _official_pv_dc_ranked(mods, area, country)
    if not eurostat:
        return (present, psrc, []) if with_details else (present, psrc)
    eu, esrc = _official_pv_dc_ranked(mods, area, country, only=EUROSTAT_CAPACITY)
    ye, src = eurostat_first(eu, esrc, present, psrc)
    if not with_details:
        return ye, src
    other, osrc = _official_pv_dc_ranked(mods, area, country, drop=EUROSTAT_CAPACITY)
    return ye, src, capacity_differences(eu, other, osrc)


def _official_pv_dc_ranked(mods, area: str, country: str, only: str | None = None,
                           drop: str | None = None) -> tuple[dict, dict]:
    pd_, cfg, ot, prs = mods["pv_distributed"], mods["config"], mods["official_tables"], mods["pv_regional_scaling"]
    t = mods["wind_fleet"].read_official(ot.pv_csv())
    series = getattr(cfg, "PV_DISTRIBUTED_SERIES", {}).get(country, {}) or {}
    sources = series.get("sources")
    if only is not None:
        t, sources = t[t["Source"] == only], [only]
    if drop is not None:
        t = t[t["Source"] != drop]
        sources = [s for s in sources if s != drop] or None if sources is not None else None
    ye = pd_.official_year_ends(t, area, sources)
    if ye.empty:
        return {}, {}
    ye = ye[(ye["Date"].dt.month == 12) & (ye["Date"].dt.day == 31)]
    rating = series.get("rating", prs.MWP)
    basis = ye[pd_.BASIS].fillna("").astype(str)
    stated_ac = (basis == pd_.AC) | ((basis == "") & (rating == prs.MWAC))
    mw = ye["MW"].astype(float) * np.where(stated_ac, prs.DC_AC_RATIO, 1.0)
    return dict(zip(ye["Year"].astype(int), mw)), dict(zip(ye["Year"].astype(int), ye["Source"] + np.where(
        stated_ac, " (AC x DC/AC)", "")))


# ---------------------------------------------------------------------------- PV DC basis (step 18)
# Fixed on 20 December 2026 from the official table's vocabulary (sources, AC/DC column, Note), before
# any capacity factor was computed with it; see "PV basis" in the module docstring.
PV_RATIO_RANGE = (1.0, 1.6)          # an official DC/AC ratio outside is rejected (listed)
PV_DEFAULT_RATIO = 1.25              # = pv_regional_scaling.DC_AC_RATIO, the model's own ratio
ENERGY_CHARTS = "Energy-Charts"
_EC_DC_NOTE = re.compile(r"Solar DC\s+([0-9][0-9.]*)\s*MW")
_ROOFTOP = re.compile(r"includes rooftop PV:\s*(\w+)")
# rank of the kind of source in rules 1 and 2: Eurostat, then national sources, then Energy-Charts
PV_KIND_RANK = {"eurostat": 0, "national": 1, "energy-charts": 2, "entsoe": 3}


def pv_source_kind(source: str) -> str:
    if source == EUROSTAT_CAPACITY:
        return "eurostat"
    if source.startswith(ENERGY_CHARTS):
        return "energy-charts"
    if source.startswith("ENTSO-E"):
        return "entsoe"
    return "national"


def _year_end_dates(as_of: pd.Series) -> pd.Series:
    """As pv_distributed.official_year_ends: a value as of 1 January counts for 31 December before."""
    d = pd.to_datetime(as_of).dt.normalize()
    jan1 = (d.dt.month == 1) & (d.dt.day == 1)
    return d.where(~jan1, d - pd.Timedelta(days=1))


def pv_stated_rows(t: pd.DataFrame, area: str, not_for_qa: str = "not used in QA") -> pd.DataFrame:
    """The year-end PV values of one area (positive, Notes starting "not used in QA" dropped) with
    their stated basis: year, source, kind, mw, basis ("AC", "DC" or ""), rooftop (the Note's
    "includes rooftop PV: ..." word, "" if absent), as_of. Energy-Charts: "Solar AC" is its series
    name and states no basis (scripts/fetch_official_capacity.pv_basis; Austria's values match
    Eurostat's DC), except where the same Note also gives "Solar DC <n> MW" (Germany, both series):
    then the value is AC and a DC row is added (source "Energy-Charts (Solar DC in Note)") with the
    same coverage."""
    t = t[(t["Area"] == area) & ~t["Note"].astype(str).str.startswith(not_for_qa)].copy()
    t["mw"] = pd.to_numeric(t["Total (MW)"], errors="coerce")
    t = t[t["mw"] > 0]
    if t.empty:
        return pd.DataFrame(columns=["year", "source", "kind", "mw", "basis", "rooftop", "as_of"])
    date = _year_end_dates(t["As of"])
    t = t[(date.dt.month == 12) & (date.dt.day == 31)].assign(year=date.dt.year)
    note = t["Note"].fillna("").astype(str)
    basis = t["AC/DC"].fillna("").astype(str).str.strip() if "AC/DC" in t.columns else pd.Series("", index=t.index)
    ec = t["Source"].astype(str).str.startswith(ENERGY_CHARTS)
    has_dc = note.str.contains(_EC_DC_NOTE)
    basis = basis.where(~(ec & (basis == "") & note.str.match(r"\s*Solar AC") & has_dc), "AC")
    rows = pd.DataFrame({"year": t["year"].astype(int), "source": t["Source"].astype(str),
                         "mw": t["mw"].astype(float), "basis": basis,
                         "rooftop": note.str.extract(_ROOFTOP, expand=False).fillna(""), "as_of": t["As of"].astype(str)})
    dc = note.str.extract(_EC_DC_NOTE, expand=False)
    extra = rows[ec & dc.notna()].assign(source=ENERGY_CHARTS + " (Solar DC in Note)", basis="DC",
                                         mw=dc[ec & dc.notna()].astype(float))
    rows = pd.concat([rows, extra], ignore_index=True)
    rows["kind"] = rows["source"].map(pv_source_kind)
    return rows.reset_index(drop=True)


def pv_dc_ratios(rows: pd.DataFrame, lo: float = PV_RATIO_RANGE[0], hi: float = PV_RATIO_RANGE[1]):
    """Official DC/AC ratios per year end from values with a stated basis of the same year end, both
    stating that they include rooftop PV ("includes rooftop PV: yes"). Pairs in order: the same
    source first, then DC by kind (Eurostat, national, Energy-Charts), then AC by kind; the first pair
    with a ratio in [lo, hi] is the year's. Returns ({year: (ratio, dc_source, ac_source)}, rejected
    rows: every pair of a year that failed, with the reason)."""
    ratios, rejected = {}, []
    for y, g in rows.groupby("year"):
        dcs = g[g["basis"] == "DC"]
        acs = g[g["basis"] == "AC"]
        pairs = []
        for _, d in dcs.iterrows():
            for _, a in acs.iterrows():
                same = d["source"].split(" (")[0] == a["source"].split(" (")[0]
                pairs.append((0 if same else 1, PV_KIND_RANK[d["kind"]], PV_KIND_RANK[a["kind"]], d, a))
        for _, _, _, d, a in sorted(pairs, key=lambda p: p[:3]):
            r = d["mw"] / a["mw"]
            why = []
            if d["rooftop"] != "yes" or a["rooftop"] != "yes":
                why.append(f"coverage not both 'includes rooftop PV: yes' (DC {d['rooftop'] or 'not stated'}, "
                           f"AC {a['rooftop'] or 'not stated'})")
            if not lo <= r <= hi:
                why.append(f"ratio {r:.3f} outside {lo}-{hi}")
            if why:
                rejected.append({"year_end": int(y), "dc_source": d["source"], "dc_mw": d["mw"], "ac_source": a["source"],
                                 "ac_mw": a["mw"], "ratio": r, "reason": "; ".join(why)})
            elif int(y) not in ratios:
                ratios[int(y)] = (float(r), d["source"], a["source"])
    return ratios, rejected


def nearest_ratio(ratios: dict, year: int):
    """(ratio, ratio_year, dc_source, ac_source) of the nearest year end with a ratio (a tie: the
    later year), or None."""
    if not ratios:
        return None
    ry = min(ratios, key=lambda y: (abs(y - year), -y))
    r, ds, as_ = ratios[ry]
    return r, ry, ds, as_


def pv_dc_by_basis(rows: pd.DataFrame, fallback: pd.DataFrame, rating_dc: bool, ratios: dict):
    """The step 18 rule per year end (module docstring, "PV basis"):
    1. a value stating DC: Eurostat first, then a national source, then Energy-Charts' Solar DC;
    2. else Eurostat's AC value x the country's own DC/AC ratio (nearest year end, pv_dc_ratios);
    3. else Eurostat's AC value x 1.25;
    4. else the step 17 order (fallback: columns year, source, mw, basis; Eurostat's value, then the
       country's series sources), a DC value as it is, an AC value x the country's ratio (else 1.25),
       a value without a stated basis read in the rating CERFRES assumes (rating_dc: DC, as it is;
       else as AC).
    Returns ({year: MW DC}, {year: source label}, detail rows)."""
    ye, src, det = {}, {}, []
    years = sorted(set(rows["year"]) | set(fallback["year"] if len(fallback) else []))
    for y in years:
        g = rows[rows["year"] == y]
        dc = g[g["basis"] == "DC"].assign(_k=lambda d: d["kind"].map(PV_KIND_RANK)).sort_values(
            ["_k", "as_of"], ascending=[True, False])
        eu_ac = g[(g["kind"] == "eurostat") & (g["basis"] == "AC")]
        nr = nearest_ratio(ratios, y)
        rec = {"year_end": int(y), "ratio": np.nan, "ratio_year": np.nan, "ratio_sources": ""}
        if len(dc):
            r0 = dc.iloc[0]
            rule, mw, pub, basis, label = "1 stated DC", r0["mw"], r0["mw"], "DC", f"{r0['source']} (DC)"
            source = r0["source"]
        elif len(eu_ac):
            r0 = eu_ac.iloc[0]
            pub, source, basis = r0["mw"], r0["source"], "AC"
            if nr is not None:
                rule, f = "2 Eurostat AC x country ratio", nr[0]
            else:
                rule, f = "3 Eurostat AC x 1.25", PV_DEFAULT_RATIO
            mw, label = pub * f, f"{source} (AC x {f:.3f})"
        else:
            fb = fallback[fallback["year"] == y] if len(fallback) else fallback
            if fb is None or not len(fb):
                continue
            r0 = fb.iloc[0]
            pub, source = float(r0["mw"]), str(r0["source"])
            basis = str(r0["basis"]) or ("DC (CERFRES rating)" if rating_dc else "AC (CERFRES rating)")
            if basis.startswith("DC"):
                rule, f = "4 other source, DC", 1.0
            elif nr is not None:
                rule, f = "4 other source, AC x country ratio", nr[0]
            else:
                rule, f = "4 other source, AC x 1.25", PV_DEFAULT_RATIO
            mw = pub * f
            label = f"{source} ({basis}" + (f" x {f:.3f})" if f != 1.0 else ")")
        if rule.startswith(("2", "4 other source, AC x country")) and nr is not None:
            rec.update(ratio=nr[0], ratio_year=nr[1], ratio_sources=f"{nr[2]} / {nr[3]}")
        ye[int(y)], src[int(y)] = float(mw), label
        det.append({**rec, "rule": rule, "source": source, "basis_read": basis, "published_mw": float(pub),
                    "dc_mw": float(mw)})
    return ye, src, det


def _pv_kind(r: dict) -> str:
    """DC: a value stating DC or read as DC; AC: an AC value converted to DC."""
    return "DC" if r["rule"].startswith("1") or str(r["basis_read"]).startswith("DC") else "AC"


def pv_basis_jump(det: list[dict], y0: int, y1: int) -> str:
    """The reason the observation year between year ends y0 and y1 is not used for PV, or "": the two
    values have different bases (one DC, one converted from AC) and the converted one had no
    official DC/AC ratio of the country (x 1.25). A switch with the country's ratio is handled by
    the ratio (no jump from the basis alone)."""
    by = {r["year_end"]: r for r in det}
    if y0 not in by or y1 not in by or _pv_kind(by[y0]) == _pv_kind(by[y1]):
        return ""
    conv = by[y0] if _pv_kind(by[y0]) == "AC" else by[y1]
    if "country ratio" in conv["rule"]:
        return ""
    return (f"PV basis changes between year ends {y0} and {y1} ({_pv_kind(by[y0])} to {_pv_kind(by[y1])}) "
            "without an official DC/AC ratio of the country")


def pv_basis_switches(det: list[dict], rows: pd.DataFrame) -> list[dict]:
    """Consecutive year ends whose value comes from a different source or basis (stated DC against
    converted AC or a value read in CERFRES' rating): the growth of the DC series used, for
    comparison the growth of one source on one stated basis over the same two year ends where one
    exists, and the handling (pv_basis_jump)."""
    out = []
    d = sorted(det, key=lambda r: r["year_end"])
    for a, b in zip(d, d[1:]):
        if b["year_end"] != a["year_end"] + 1:
            continue
        ka, kb = _pv_kind(a), _pv_kind(b)
        if ka == kb and a["source"] == b["source"]:
            continue
        ref, ref_g = "", np.nan
        g = rows[rows["year"].isin([a["year_end"], b["year_end"]]) & (rows["basis"] != "")]
        for (s, bs), gg in sorted(g.groupby(["source", "basis"]), key=lambda kv: PV_KIND_RANK[pv_source_kind(kv[0][0])]):
            if set(gg["year"]) == {a["year_end"], b["year_end"]}:
                v = gg.set_index("year")["mw"]
                ref, ref_g = f"{s} ({bs})", float(v[b["year_end"]] / v[a["year_end"]] - 1)
                break
        out.append({"from_year_end": a["year_end"], "to_year_end": b["year_end"], "from_rule": a["rule"],
                    "to_rule": b["rule"], "from_source": a["source"], "to_source": b["source"],
                    "growth_used": b["dc_mw"] / a["dc_mw"] - 1, "comparison_source": ref, "growth_comparison": ref_g,
                    "basis_change": ka != kb,
                    "handling": ("source change only, same basis" if ka == kb else
                                 (f"observation year {b['year_end']} not used for PV (no official ratio)"
                                  if pv_basis_jump(det, a["year_end"], b["year_end"]) else
                                  "converted with the country's official DC/AC ratio"))})
    return out


def official_pv_dc_basis(mods, area: str, country: str):
    """The step 18 PV capacity (pv_dc_by_basis) of one area from the official PV table CERFRES uses:
    ({year: MW DC}, {year: source}, detail rows, ratio rows, rejected ratio rows, switch rows)."""
    pd_, cfg, ot, prs = mods["pv_distributed"], mods["config"], mods["official_tables"], mods["pv_regional_scaling"]
    assert abs(prs.DC_AC_RATIO - PV_DEFAULT_RATIO) < 1e-12, "the model's DC/AC ratio is no longer 1.25"
    t = mods["wind_fleet"].read_official(ot.pv_csv())
    rows = pv_stated_rows(t, area, pd_.NOT_FOR_QA)
    ratios, rejected = pv_dc_ratios(rows)
    series = getattr(cfg, "PV_DISTRIBUTED_SERIES", {}).get(country, {}) or {}
    # rule 4: the step 17 order, Eurostat's value first, then the country's series sources
    fb = []
    for only in (EUROSTAT_CAPACITY, None):
        tt = t[t["Source"] == only] if only else t
        ye = pd_.official_year_ends(tt, area, [only] if only else series.get("sources"))
        if ye.empty:
            continue
        ye = ye[(ye["Date"].dt.month == 12) & (ye["Date"].dt.day == 31) & (ye["MW"] > 0)]
        fb.append(ye)
    fb = pd.concat(fb, ignore_index=True).drop_duplicates("Year", keep="first") if fb else pd.DataFrame(
        columns=["Year", "Source", "MW", pd_.BASIS])
    fallback = pd.DataFrame({"year": fb["Year"].astype(int), "source": fb["Source"].astype(str),
                             "mw": fb["MW"].astype(float), "basis": fb[pd_.BASIS].fillna("").astype(str)})
    # Energy-Charts' basis from its Note (as pv_stated_rows)
    ec_ac = set(rows[(rows["kind"] == "energy-charts") & (rows["basis"] == "AC")]["year"])
    fallback.loc[(fallback["source"] == ENERGY_CHARTS) & fallback["year"].isin(ec_ac) & (fallback["basis"] == ""),
                 "basis"] = "AC"
    rating_dc = series.get("rating", prs.MWP) == prs.MWP
    ye, src, det = pv_dc_by_basis(rows, fallback, rating_dc, ratios)
    ratio_rows = [{"year_end": y, "ratio": r, "dc_source": d, "ac_source": a} for y, (r, d, a) in sorted(ratios.items())]
    return ye, src, det, ratio_rows, rejected, pv_basis_switches(det, rows)


def eurostat_snapshot(root: Path, mods_fetch=None) -> Path:
    """Eurostat nrg_bal_peh (gross electricity production, GWh, RA300 wind, RA410 solar thermal, RA420
    PV, 2010-2025, all countries): the newest snapshot under root/eurostat/nrg_bal_peh/<date>/, fetched
    into a new dated folder when none exists (scripts/fetch_util.fetch, MANIFEST.json)."""
    have = ec.latest_snapshot(root)
    if have is not None:
        return have
    sys.path.insert(0, str(REPO / "scripts"))
    import fetch_util
    Path(root).mkdir(parents=True, exist_ok=True)
    folder = fetch_util.snapshot_dir("eurostat", "nrg_bal_peh", root=root)
    url = ("https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/nrg_bal_peh?format=JSON&lang=EN"
           "&nrg_bal=GEP&unit=GWH&siec=RA300&siec=RA410&siec=RA420"
           + "".join(f"&time={y}" for y in range(2010, 2026)))
    path, _, _ = fetch_util.fetch(url, folder, "nrg_bal_peh_GEP.json", licence="CC BY 4.0",
                                  licence_url="https://ec.europa.eu/eurostat/about-us/policies/copyright",
                                  note="step 16 benchmark: annual check of ENTSO-E generation")
    return Path(path)


def read_eurostat(path: Path) -> pd.DataFrame:
    """JSON-stat to rows code, siec, year, gwh (entsoe_coverage.read_jsonstat, codes as ENTSO-E's)."""
    rows = ec.read_jsonstat(path)
    return pd.DataFrame({"code": rows["geo"].map(fix_code), "siec": rows["siec"], "year": rows["year"],
                         "gwh": rows["gwh"]})


# ============================================================================ CERFRES

class Cerfres:
    """The uncorrected per-farm series of a run, as capacity factors per country (see the rules)."""

    _pvc_cache: dict = {}

    def __init__(self, root: Path, year: int, months, code_dir: Path, ni_test=None):
        self.root, self.year, self.months, self.code_dir = Path(root), int(year), list(months), Path(code_dir)
        self.ni_test = ni_test
        self.wem = None

    def _wem(self):
        if self.wem is None:
            code_module(self.code_dir)
            self.wem = importlib.import_module("weather_energy_monthly")
        return self.wem

    def name_to_code(self) -> dict:
        w = self._wem()
        out = {}
        for name, label in zip(w.countries_tracker, w.countries_codes):
            m = re.search(r"\(([A-ZÅ]{2})\)", label)
            if m:
                out[name] = fix_code(m.group(1))
            elif name not in out:
                out[name] = fix_code(label[:2])
        return out

    def label_to_code(self) -> dict:
        w = self._wem()
        n2c = self.name_to_code()
        return {label: n2c[name] for name, label in zip(w.countries_tracker, w.countries_codes)}

    def months_available(self) -> list[int]:
        return [m for m in self.months if (self.root / "per-farm-series" / str(self.year) /
                                           f"{m:02d}_{self.year}_wind_farms.nc").exists()]

    def factors(self, month: int) -> pd.DataFrame | None:
        f = self.root / "correction_factors_run" / str(self.year) / f"{month:02d}_{self.year}_pv_wind_country_factors.csv"
        return pd.read_csv(f).set_index("Area") if f.exists() else None

    def wind(self, corrected: bool = False, losses: bool = True):
        """{tech: hour x code CF} for onshore, offshore and total wind (instantaneous labels), and
        {tech: month x code capacity MW}. Uncorrected: with the fixed 10 % loss (losses=True, step
        17; taken from the files when they carry it, applied here otherwise) or without it.
        corrected: the files' values times the run's factors as they are (the published product)."""
        import xarray as xr
        n2c, l2c = self.name_to_code(), self.label_to_code()
        code_to_label = {}
        for label, code in l2c.items():
            code_to_label.setdefault(code, label)
        cf, cap = {k: [] for k in ("onshore", "offshore", "total")}, {k: {} for k in ("onshore", "offshore", "total")}
        for m in self.months_available():
            ds = xr.open_dataset(self.root / "per-farm-series" / str(self.year) / f"{m:02d}_{self.year}_wind_farms.nc")
            p = ds["wind_power_mw"].values.astype(np.float64)
            c = ds["capacity_mw"].values.astype(np.float64)
            code = np.array([n2c.get(x, "") for x in ds["country"].values])
            itype = ds["installation_type"].values.astype(str)
            if self.ni_test is not None:
                ni = (code == "GB") & self.ni_test(ds["latitude"].values, ds["longitude"].values)
                code = np.where(ni, "GB-NI", code)
            if corrected:
                fac = self.factors(m)
                area = ds["area"].values.astype(str)
                lab = np.array([a if a in fac.index else code_to_label.get(fix_code(a), "") for a in area])
                f = np.array([float(fac.loc[x, "Wind_Factor"]) if x in fac.index else 1.0 for x in lab])
                p = p * f[None, :]
            else:
                p = p * wl.file_wind_factor(ds.attrs, want_losses=losses)
            t = pd.DatetimeIndex(ds["time"].values).tz_localize("UTC")
            for tech in ("onshore", "offshore", "total"):
                sel = np.ones(len(c), bool) if tech == "total" else (itype == tech)
                cols, pw, cp = [], [], []
                for k in sorted(set(code[sel]) - {"", "GB-NI"}):
                    s = sel & (code == k)
                    if c[s].sum() <= 0:
                        continue
                    cols.append(k)
                    pw.append(p[:, s].sum(axis=1))
                    cp.append(c[s].sum())
                if cols:
                    cf[tech].append(pd.DataFrame(np.stack(pw, axis=1) / np.array(cp)[None, :], index=t, columns=cols))
                    cap[tech][m] = pd.Series(cp, index=cols)
            ds.close()
        out = {k: pd.concat(v).sort_index() if v else pd.DataFrame() for k, v in cf.items()}
        return out, {k: pd.DataFrame(v).T for k, v in cap.items()}

    def wind_zone_capacity(self, path: Path, assign) -> pd.DataFrame:
        """Capacity per (code, tech, zone) of a per-farm wind file; assign(lat, lon, code, tech) ->
        zone per farm."""
        import xarray as xr
        n2c = self.name_to_code()
        ds = xr.open_dataset(path)
        code = np.array([n2c.get(x, "") for x in ds["country"].values])
        df = pd.DataFrame({"code": code, "tech": ds["installation_type"].values.astype(str),
                           "lat": ds["latitude"].values, "lon": ds["longitude"].values,
                           "mw": ds["capacity_mw"].values.astype(float)})
        ds.close()
        df = df[df["code"] != ""]
        df["zone"] = assign(df)
        return df.groupby(["code", "tech", "zone"])["mw"].sum().reset_index()

    def distributed_capacity_ac(self, labels, year: int, month: int) -> dict:
        """Area label -> distributed PV in MWac-equivalent as the model sets it in the month
        (weather_energy_monthly.distributed_area_ac with select_pv_fleet's area fleet)."""
        w = self._wem()
        key = str(self.code_dir.resolve())
        if key not in Cerfres._pvc_cache:   # one per code folder (training years share it)
            Cerfres._pvc_cache[key] = w.PVCalculator(n_jobs=1)
        pvc = Cerfres._pvc_cache[key]
        name_of = dict(zip(w.countries_codes, w.countries_tracker))
        out = {}
        for label in labels:
            country = name_of[label]
            df_area, scale = w.select_pv_fleet(pvc.df_main, pvc.df_distributed, country, label)
            d_as, _ = w.distributed_area_ac(pvc.df_main, pvc.df_distributed, country, df_area, scale, year, month,
                                            share=w.distributed_zone_share(country, label),
                                            scaling=getattr(pvc, "pv_scaling", None))
            out[label] = float(d_as)
        return out

    def pv(self, corrected: bool = False, functions_mod=None):
        """{"cf": hour x code CF (DC basis), "cap_dc": month x code, "parts": per code the mean DC
        capacity of distributed / tracker / fixed utility, "centroid": code -> (lat, lon)}."""
        import xarray as xr
        n2c, l2c = self.name_to_code(), self.label_to_code()
        code_to_label = {}
        for label, code in l2c.items():
            code_to_label.setdefault(code, label)
        dc_ac = 1.25
        cfs, caps, parts, cent = [], {}, [], {}
        for m in self.months_available():
            f = self.root / "per-farm-series" / str(self.year) / f"{m:02d}_{self.year}_pv_farms.nc"
            ds = xr.open_dataset(f)
            tmax = float(ds.attrs.get("pv_tracking_max_lat", "nan"))
            tech = ds["technology"].values.astype(str)
            pv_row = ~np.char.equal(np.char.lower(np.char.strip(tech)), "solar thermal")
            code = np.array([n2c.get(x, "") for x in ds["country"].values])
            ac = ds["capacity_mw_ac_equivalent"].values.astype(float) * ds["multiplier"].values.astype(float)
            p = ds["pv_power_mw"].values.astype(np.float64)
            area_lab = np.array([a if a in l2c else code_to_label.get(fix_code(a), a) for a in ds["area"].values.astype(str)])
            fac = self.factors(m) if corrected else None
            if fac is not None:
                fr = np.array([float(fac.loc[a, "PV_Factor"]) if a in fac.index else 1.0 for a in area_lab])
                p = p * fr[None, :]
            track = np.array([bool(functions_mod.default_tracking(float(cmw), None if not np.isfinite(sy) else float(sy),
                                                                  tt, float(la), tmax if np.isfinite(tmax) else None))
                              for cmw, sy, tt, la in zip(ds["capacity_mw"].values, ds["start_year"].values, tech,
                                                         ds["latitude"].values)])
            dlab = [str(x) for x in ds["distributed_area"].values]
            dpow = ds["distributed_pv_power_mw"].values.astype(np.float64)
            if fac is not None:
                dpow = dpow * np.array([float(fac.loc[a, "PV_Factor"]) if a in fac.index else 1.0 for a in dlab])[None, :]
            dcap = self.distributed_capacity_ac(dlab, self.year, m)
            t = pd.DatetimeIndex(ds["time"].values).tz_localize("UTC")
            codes = sorted((set(code[pv_row]) | {l2c[a] for a in dlab if a in l2c}) - {""})
            pw, cp, cols = [], [], []
            for k in codes:
                s = pv_row & (code == k)
                dk = [i for i, a in enumerate(dlab) if l2c.get(a) == k]
                power = p[:, s].sum(axis=1) + (dpow[:, dk].sum(axis=1) if dk else 0.0)
                u_tr, u_fx = ac[s & track].sum(), ac[s & ~track].sum()
                d_ac = sum(dcap[dlab[i]] for i in dk)
                c_dc = (u_tr + u_fx + d_ac) * dc_ac
                if c_dc <= 0:
                    continue
                cols.append(k)
                pw.append(power / c_dc)
                cp.append(c_dc)
                parts.append({"code": k, "month": m, "dist_dc": d_ac * dc_ac, "track_dc": u_tr * dc_ac,
                              "fixed_dc": u_fx * dc_ac})
                if k not in cent and ac[s].sum() > 0:
                    w_ = ac[s]
                    cent[k] = (float(np.average(ds["latitude"].values[s], weights=w_)),
                               float(np.average(ds["longitude"].values[s], weights=w_)))
            cfs.append(pd.DataFrame(np.stack(pw, axis=1), index=t, columns=cols))
            caps[m] = pd.Series(cp, index=cols)
            ds.close()
        parts = pd.DataFrame(parts)
        mean_parts = parts.groupby("code")[["dist_dc", "track_dc", "fixed_dc"]].mean() if len(parts) else parts
        return {"cf": pd.concat(cfs).sort_index() if cfs else pd.DataFrame(), "cap_dc": pd.DataFrame(caps).T,
                "parts": mean_parts, "centroid": cent}


def old_cerfres(old_dir: Path, year: int, months) -> dict[str, pd.DataFrame]:
    """The paper's CERFRES input (v1.1, bias-corrected country files): wind (total) and PV MW per
    area label, at the file's labels."""
    import xarray as xr
    out = {"wind": [], "pv": []}
    for m in months:
        f = Path(old_dir) / str(year) / f"{m:02d}_{year}_pv_wind_country_timeseries.nc"
        ds = xr.open_dataset(f)
        t = pd.DatetimeIndex(ds["time"].values).tz_localize("UTC")
        areas = [str(a) for a in ds["area"].values]
        out["wind"].append(pd.DataFrame(ds["wind_power_mw"].values, index=t, columns=areas))
        out["pv"].append(pd.DataFrame(ds["pv_power_mw"].values, index=t, columns=areas))
        ds.close()
    return {k: pd.concat(v).sort_index() for k, v in out.items()}


def area_labels_to_codes(df: pd.DataFrame, zones_to_country: bool = True) -> pd.DataFrame:
    """Columns 'Name (XX)' to XX (fixed), zones (DK1, NO2, SE3) summed into their country."""
    cols = {}
    for c in df.columns:
        m = re.search(r"\(([A-ZÅ]{2})\)", c)
        if m:
            cols.setdefault(fix_code(m.group(1)), []).append(c)
        elif zones_to_country and re.match(r"^(DK|NO|SE)\d$", c):
            cols.setdefault(c[:2], []).append(c)
    return pd.DataFrame({k: df[v].sum(axis=1, min_count=1) for k, v in cols.items()}, index=df.index)


# ============================================================================ PECD

def pecd_file(root: Path, name: str) -> Path:
    """The newest dated folder's copy of a PECD file (scripts/fetch_pecd.py layout)."""
    got = sorted(Path(root).glob(f"*/{name}"))
    if not got:
        raise FileNotFoundError(f"{name} not under {root}: run scripts/fetch_pecd.py")
    return got[-1]


def read_pecd_csv(text: str) -> pd.DataFrame:
    """A PECD CSV (comment lines before the 'Date' header) to an hourly UTC-indexed frame."""
    lines = text.splitlines()
    k = next(i for i, l in enumerate(lines) if l.startswith("Date,"))
    df = pd.read_csv(io.StringIO("\n".join(lines[k:])))
    df.index = pd.to_datetime(df.pop("Date")).dt.tz_localize("UTC")
    return df.astype(float)


def read_pecd_zip(path: Path) -> dict[str, pd.DataFrame]:
    """Member CSV name -> frame."""
    out = {}
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            if n.endswith(".csv"):
                out[n] = read_pecd_csv(z.read(n).decode("utf-8", "replace"))
    return out


def pecd_zone_country(zone: str) -> str:
    return fix_code(zone[:2])


def pecd_pv_types(root: Path, year: int) -> dict[str, pd.DataFrame]:
    """Type ('60'..'63') -> hour x code CF (NUTS 0), at PECD's labels."""
    got = read_pecd_zip(pecd_file(root, f"pecd42_{year}_pv.zip"))
    out = {}
    for n, df in got.items():
        m = re.search(r"_org_(6[0-3])_", n)
        if m:
            df = df.copy()
            df.columns = [fix_code(c) for c in df.columns]
            out[m.group(1)] = df
    missing = set(PECD_PV_TYPES) - set(out)
    if missing:
        raise ValueError(f"PECD PV types missing: {sorted(missing)}")
    return out


def pecd_wind_zones(root: Path, year: int, tech: str) -> pd.DataFrame:
    key = "won" if tech == "onshore" else "wof"
    got = read_pecd_zip(pecd_file(root, f"pecd42_{year}_{key}.zip"))
    if len(got) != 1:
        raise ValueError(f"expected one CSV in the PECD {key} file, got {list(got)}")
    return next(iter(got.values()))


class PecdMasks:
    """Zone masks of PECD 4.2 (the 'masks' file of fetch_pecd.py): per zone the fraction of each
    0.25 degree cell; assign() puts points into zones."""

    def __init__(self, root: Path, workdir: Path):
        import xarray as xr
        self.grids = {}
        path = pecd_file(root, "pecd42_masks.zip")
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                if not n.endswith(".nc"):
                    continue
                key = None
                for k in ("PEON", "PEOF"):
                    if k in n.upper():
                        key = k
                if key is None:
                    continue
                tmp = workdir / ("mask_" + Path(n).name)
                if not tmp.exists():
                    tmp.write_bytes(z.read(n))
                self.grids[key] = self._read(xr.open_dataset(tmp))
        if not {"PEON", "PEOF"} <= set(self.grids):
            raise ValueError(f"PEON/PEOF masks not found in {path}: {list(self.grids)}")

    @staticmethod
    def _read(ds):
        """(lat, lon, zones, frac[zone, lat, lon]) from a mask file: one variable per zone, or one
        variable with a region dimension."""
        lat_name = next(n for n in ds.coords if n.lower().startswith("lat"))
        lon_name = next(n for n in ds.coords if n.lower().startswith("lon"))
        lat, lon = ds[lat_name].values, ds[lon_name].values
        vars2d = [v for v in ds.data_vars if set(ds[v].dims) == {lat_name, lon_name}]
        vars3d = [v for v in ds.data_vars if len(ds[v].dims) == 3 and lat_name in ds[v].dims]
        if vars3d:
            v = ds[vars3d[0]]
            rdim = next(d for d in v.dims if d not in (lat_name, lon_name))
            names = [str(x) for x in (ds[rdim].values if rdim in ds.coords else range(v.sizes[rdim]))]
            frac = v.transpose(rdim, lat_name, lon_name).values.astype(float)
            return lat, lon, names, np.nan_to_num(frac)
        frac = np.stack([np.nan_to_num(ds[v].transpose(lat_name, lon_name).values.astype(float)) for v in vars2d])
        return lat, lon, [str(v) for v in vars2d], frac

    def assign(self, kind: str, lat, lon, country_codes) -> np.ndarray:
        """Zone per point: the zone of the point's country that covers its cell most; the nearest
        covered cell of the country's zones when the cell is not covered; '' if the country has no
        zone."""
        glat, glon, names, frac = self.grids[kind]
        names_c = np.array([pecd_zone_country(re.sub(r"_OFF$", "", n)) for n in names])
        out = np.full(len(lat), "", dtype=object)
        for code in set(country_codes):
            zi = np.flatnonzero(names_c == code)
            if not len(zi):
                continue
            sub = frac[zi]
            cover = sub.max(axis=0)
            best = sub.argmax(axis=0)
            yy, xx = np.nonzero(cover > 0)
            idx = np.flatnonzero(np.asarray(country_codes) == code)
            for i in idx:
                iy = int(np.abs(glat - lat[i]).argmin())
                ix = int(np.abs(glon - lon[i]).argmin())
                if cover[iy, ix] <= 0 and len(yy):
                    d = (glat[yy] - lat[i]) ** 2 + ((glon[xx] - lon[i]) * np.cos(np.radians(lat[i]))) ** 2
                    j = int(d.argmin())
                    iy, ix = yy[j], xx[j]
                out[i] = names[zi[best[iy, ix]]] if cover[iy, ix] > 0 else ""
        return out

    def ni_test(self):
        """lat, lon -> True where the PEON mask puts the point in Northern Ireland (UKNI)."""
        glat, glon, names, frac = self.grids["PEON"]
        if "UKNI" not in names:
            raise ValueError("UKNI not in the PEON mask")
        k = names.index("UKNI")
        uk = [i for i, n in enumerate(names) if n.startswith("UK")]

        def test(lat, lon):
            lat, lon = np.asarray(lat, float), np.asarray(lon, float)
            iy = np.abs(glat[None, :] - lat[:, None]).argmin(axis=1)
            ix = np.abs(glon[None, :] - lon[:, None]).argmin(axis=1)
            f = frac[:, iy, ix]
            return (f[k] > 0) & (f[k] >= f[uk].max(axis=0))
        return test


def pecd_wind_country(zones: pd.DataFrame, zone_cap: pd.DataFrame, tech: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Country CF from zones with CERFRES capacity weights; and the weights table."""
    base = {z: re.sub(r"_OFF$", "", z) for z in zones.columns}
    out, rows = {}, []
    for code in sorted({pecd_zone_country(b) for b in base.values()}):
        zs = [z for z, b in base.items() if pecd_zone_country(b) == code and not (code == "GB" and b == "UKNI")]
        zs = [z for z in zs if zones[z].notna().any()]
        if not zs:
            continue
        caps = zone_cap[(zone_cap["code"] == code) & (zone_cap["tech"] == tech)].set_index("zone")["mw"]
        w, flat = zone_weights(caps, zs)
        out[code] = zone_weighted_mean(zones[zs], w)
        for z in zs:
            rows.append({"code": code, "zone": z, "cerfres_mw": float(caps.get(z, 0.0)), "weight": float(w[z]),
                         "equal_weights": flat,
                         "cerfres_mw_outside_pecd_zones": float(caps[~caps.index.isin(zs)].sum())})
    return pd.DataFrame(out), pd.DataFrame(rows)


# ============================================================================ EMHIRES and Ninja

def read_emhires(path: Path, year: int, sep=";") -> pd.DataFrame:
    """EMHIRES country CF (decimal commas), UTC, label = hour start (assumed)."""
    df = pd.read_csv(path, sep=sep, low_memory=False)
    meta = {"Time_step", "Time step", "Date", "Year", "Month", "Day", "Hour"}
    df = df[df["Year"] == year]
    t = pd.to_datetime(dict(year=df["Year"], month=df["Month"], day=df["Day"], hour=df["Hour"]), utc=True)
    vals = {}
    for c in df.columns:
        if c in meta:
            continue
        v = df[c]
        if not pd.api.types.is_numeric_dtype(v):
            v = v.astype(str).str.replace(",", ".", regex=False)
        vals[fix_code(c)] = pd.to_numeric(v, errors="coerce").to_numpy(dtype=float)
    return pd.DataFrame(vals, index=pd.DatetimeIndex(t))


def read_ninja(directory: Path, pattern: str, year: int) -> pd.DataFrame:
    """Renewables.ninja national CF (NATIONAL column), UTC, label = hour start (documented)."""
    out = {}
    for f in sorted(glob.glob(str(Path(directory) / pattern))):
        code = fix_code(Path(f).name.split("-")[3])
        df = pd.read_csv(f, comment=None, skiprows=3, usecols=["time", "NATIONAL"])
        t = pd.to_datetime(df["time"], utc=True)
        s = pd.Series(df["NATIONAL"].to_numpy(float), index=t)
        out[code] = s[s.index.year == year]
    return pd.DataFrame(out)


# ============================================================================ evaluation

def restrict(df: pd.DataFrame, year: int, months) -> pd.DataFrame:
    if df is None or df.empty:
        return df
    k = (df.index.year == year) & np.isin(df.index.month, list(months))
    return df[k]


def evaluate(obs: pd.DataFrame, models: dict[str, pd.DataFrame], countries, weights: dict,
             daylight_masks: dict | None = None):
    """Per-country metrics on each country's common hours (observation and every dataset that has
    the country), and averages over the countries every dataset covers. Returns (per_country,
    averages, hours_used)."""
    rows, used = [], {}
    for code in countries:
        have = [k for k, m in models.items() if m is not None and code in m.columns and m[code].notna().any()]
        if not have:
            continue
        frame = pd.concat({"obs": obs[code], **{k: models[k][code] for k in have}}, axis=1, join="inner").dropna()
        used[code] = (have, frame.index)
        periods = {"hourly": frame, "daily": daily_means(frame)}
        if daylight_masks is not None and code in daylight_masks:
            periods["daylight"] = frame[daylight_masks[code](frame.index)]
        for per, f in periods.items():
            f = f.dropna()
            for k in have:
                rows.append({"country": code, "period": per, "dataset": k, "datasets_in_row": "+".join(have),
                             **metrics(f[k], f["obs"])})
    per_country = pd.DataFrame(rows)
    return per_country, used


def averages(per_country: pd.DataFrame, datasets, weights: dict) -> pd.DataFrame:
    """Unweighted and capacity-weighted means over the countries that every dataset covers (rows of
    per_country computed on those countries' common hours of all these datasets)."""
    if per_country.empty:
        return pd.DataFrame()
    out = []
    for per, g in per_country.groupby("period"):
        cover = g.groupby("country")["dataset"].apply(set)
        common = sorted(c for c, s in cover.items() if set(datasets) <= s)
        if not common:
            continue
        sub = g[g["country"].isin(common) & g["dataset"].isin(datasets)]
        for k, gk in sub.groupby("dataset"):
            gk = gk.set_index("country").loc[common]
            w = np.array([weights.get(c, np.nan) for c in common], float)
            for wt in ("unweighted", "capacity"):
                rec = {"period": per, "dataset": k, "weighting": wt, "n_countries": len(common),
                       "countries": " ".join(common)}
                for mname in METRICS + ("mean_obs", "mean_mod"):
                    v = gk[mname].to_numpy(float)
                    if wt == "unweighted":
                        rec[mname] = float(np.nanmean(v))
                    else:
                        ok = np.isfinite(v) & np.isfinite(w)
                        rec[mname] = float(np.sum(v[ok] * w[ok]) / np.sum(w[ok])) if ok.any() else np.nan
                out.append(rec)
    return pd.DataFrame(out)


def per_country_common(obs, models, countries, datasets, daylight_masks=None):
    """Per-country metrics on the hours common to the observation and ALL given datasets (for the
    averaged rows: same hours for every dataset)."""
    sub = {k: models[k] for k in datasets}
    keep = [c for c in countries if all(sub[k] is not None and c in sub[k].columns and sub[k][c].notna().any()
                                        for k in datasets)]
    pc, _ = evaluate(obs, sub, keep, {}, daylight_masks)
    return pc


# step 18: two tables. main: the uncorrected CERFRES and the other datasets, on the countries and hours
# common to these only (the calibrated row never reduces them); calibrated: the calibrated CERFRES next
# to all the others, on the countries and hours common to all of them (where the calibration exists)
TABLES = ("main", "calibrated")
TABLE_TITLE = {"main": "Main table (uncorrected CERFRES, PECD 4.2, EMHIRES, Renewables.ninja)",
               "calibrated": "Calibrated table (all datasets, with calibrated CERFRES)"}


def table_blocks(models_t: dict) -> dict[str, list]:
    """The datasets of each table among those present for a technology: {"main": all but the
    calibrated CERFRES, "calibrated": all (only if the calibrated CERFRES is present)}."""
    have = [k for k in DATASETS if models_t.get(k) is not None]
    out = {"main": [k for k in have if k != C_CAL]}
    if C_CAL in have:
        out["calibrated"] = have
    return out


def table_caption(tag: str, table: str, tech: str, year: int, months, datasets, countries) -> str:
    key = ", ".join(f"{SHORT[d]} = {LONG_NAME[d]}" for d in datasets)
    return (f"{tag}{TABLE_TITLE[table]}: {TECH_LABEL[tech]}, {year} (months {','.join(map(str, months))}), "
            f"hourly capacity factors against ENTSO-E, on the hours common to all datasets of the table. "
            f"{key}. Bias = model - observation. Countries ({len(countries)}): {' '.join(countries)}.")


def averages_caption(tag: str, table: str, year: int, avg: pd.DataFrame) -> str:
    parts = []
    for tech, g in avg.groupby("tech", sort=False):
        c = g[(g["period"] == "hourly")]["countries"]
        if len(c):
            parts.append(f"{TECH_LABEL[tech]}: {c.iloc[0]}")
    return (f"{tag}{TABLE_TITLE[table]}: country averages, {year}; each dataset on the same countries and "
            f"hours. Countries (hourly rows): " + "; ".join(parts) + ".")


# ============================================================================ outputs

def latex_table(df: pd.DataFrame, datasets, caption: str, label: str, cols=("bias", "mae", "rmse", "r")) -> str:
    """Countries x (metric x dataset), booktabs."""
    head = " & ".join(f"\\multicolumn{{{len(datasets)}}}{{c}}{{{c.upper() if c != 'r' else '$r$'}}}" for c in cols)
    sub = " & ".join(" & ".join(SHORT.get(d, d[0]) for d in datasets) for _ in cols)
    lines = [f"\\begin{{table}}[t]", f"\\caption{{{caption}}}", f"\\label{{{label}}}", "\\footnotesize",
             f"\\begin{{tabular}}{{l{'r' * len(datasets) * len(cols)}}}", "\\toprule",
             f" & {head} \\\\", f"Country & {sub} \\\\", "\\midrule"]
    for code, g in df.groupby("country"):
        g = g.set_index("dataset")
        cells = []
        for c in cols:
            for d in datasets:
                cells.append(f"{g.loc[d, c]:.3f}" if d in g.index and np.isfinite(g.loc[d, c]) else "--")
        lines.append(f"{code} & " + " & ".join(cells) + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}", "\\end{table}"]
    return "\n".join(lines) + "\n"


def latex_averages(df: pd.DataFrame, caption: str, label: str) -> str:
    lines = ["\\begin{table}[t]", f"\\caption{{{caption}}}", f"\\label{{{label}}}", "\\footnotesize",
             "\\begin{tabular}{llllrrrrrr}", "\\toprule",
             "Technology & Period & Weighting & Dataset & $n$ & Bias & NBias & MAE & RMSE & $r$ \\\\", "\\midrule"]
    for _, r in df.iterrows():
        lines.append(f"{r['tech']} & {r['period']} & {r['weighting']} & {r['dataset']} & {int(r['n_countries'])} & "
                     f"{r['bias']:.3f} & {r['nbias']:.3f} & {r['mae']:.3f} & {r['rmse']:.3f} & {r['r']:.3f} \\\\")
    lines += ["\\bottomrule", "\\end{tabular}", "\\end{table}"]
    return "\n".join(lines) + "\n"


def figure_averages(avg: pd.DataFrame, out: Path, title: str, block: str = "main") -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    if avg is None or avg.empty:
        return
    a = avg[(avg["period"] == "hourly") & (avg["weighting"] == "unweighted")]
    techs = [t for t in TECHS if t in set(a["tech"])]
    if not techs:
        return
    fig, axes = plt.subplots(1, len(techs), figsize=(5.2 * len(techs), 4), squeeze=False)
    for ax, tech in zip(axes[0], techs):
        g = a[a["tech"] == tech]
        gb = g[g["block"] == block]
        if gb.empty:
            ax.set_visible(False)
            continue
        ds = list(gb["dataset"])
        x = np.arange(4)
        w = 0.8 / max(len(ds), 1)
        for i, d in enumerate(ds):
            r = gb[gb["dataset"] == d].iloc[0]
            ax.bar(x + (i - len(ds) / 2 + 0.5) * w, [r["bias"], r["mae"], r["rmse"], r["r"]], w, label=d)
        ax.set_xticks(x, ["bias", "MAE", "RMSE", "r"])
        ax.axhline(0, color="k", lw=0.6)
        ax.set_title(f"{TECH_LABEL[tech]} ({int(gb['n_countries'].iloc[0])} countries)\n{gb['countries'].iloc[0]}",
                     fontsize=8)
        ax.legend(fontsize=7)
    fig.suptitle(title, fontsize=10)
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    plt.close(fig)


def figure_countries(pc: pd.DataFrame, tech: str, out: Path, title: str) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    g = pc[(pc["period"] == "hourly")]
    if g.empty:
        return
    fig, axes = plt.subplots(1, 2, figsize=(11, max(3, 0.28 * g["country"].nunique() + 1)))
    for ax, m in zip(axes, ("nbias", "r")):
        p = g.pivot(index="country", columns="dataset", values=m)
        p = p[[d for d in DATASETS if d in p.columns]]
        im = ax.imshow(p.values, aspect="auto", cmap="RdBu_r" if m == "nbias" else "viridis",
                       vmin=-1 if m == "nbias" else 0.5, vmax=1)
        ax.set_xticks(range(p.shape[1]), [SHORT.get(c, c) for c in p.columns])
        ax.set_yticks(range(p.shape[0]), p.index)
        for i in range(p.shape[0]):
            for j in range(p.shape[1]):
                if np.isfinite(p.values[i, j]):
                    ax.text(j, i, f"{p.values[i, j]:.2f}", ha="center", va="center", fontsize=6)
        ax.set_title({"nbias": "normalised bias", "r": "Pearson r"}[m])
        fig.colorbar(im, ax=ax, shrink=0.7)
    key = ", ".join(f"{SHORT[d]} = {LONG_NAME[d]}" for d in DATASETS if d in set(g["dataset"]))
    fig.suptitle(f"{TECH_LABEL[tech]}: {title}\n{key}", fontsize=9)
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    plt.close(fig)


# ============================================================================ paper check (old method)

def old_method(raw_entsoe: pd.DataFrame, emh: dict, nin: dict, old: dict, year: int, months) -> pd.DataFrame:
    """notebooks/comparison.ipynb as it ran: ENTSO-E and CERFRES divided by their own maximum,
    CERFRES total wind against ENTSO-E onshore, bias-corrected CERFRES (v1.1), sub-hourly ENTSO-E
    periods kept as they are (the index intersection keeps the one starting on the hour); EMHIRES
    and Ninja as capacity factors; countries as the notebook matched them (Ninja's GB not matched
    to UK)."""
    rows = []
    sel = raw_entsoe[(raw_entsoe["time"].dt.year == year) & raw_entsoe["time"].dt.month.isin(months)]
    for tech, ent_type, var in (("onshore", "onshore", "wind"), ("pv", "pv", "pv")):
        t = sel[sel["tech"] == ent_type]
        piv = t.pivot_table(index="time", columns="code", values="mw", aggfunc="sum")
        obs = piv / piv.max(axis=0)
        c_mw = old[var]
        c_mw = c_mw[(c_mw.index.year == year) & c_mw.index.month.isin(months)]
        c = c_mw / c_mw.max(axis=0)
        cer = {}
        for col in c.columns:
            m = re.search(r"\(([A-Z]{2})\)", col)
            if m:
                cer[m.group(1)] = c[col]
        e = restrict(emh[tech], year, months)
        n = restrict(nin[tech], year, months)
        # the notebook's codes: EMHIRES and ENTSO-E 'UK', Ninja 'GB' (unmatched), Greece 'EL'/'GR' unmatched
        obs_nb = obs.rename(columns={"GB": "UK"})
        e_nb = e.rename(columns={"GB": "UK", "GR": "EL"})
        n_nb = n.copy()
        common = sorted(set(cer) & set(obs_nb.columns) & set(e_nb.columns))
        for code in common:
            o = obs_nb[code].dropna()
            for name, s in (("EMHIRES", e_nb.get(code)), ("Ninja", n_nb.get(code)), ("CERFRES", cer.get(code))):
                if s is None:
                    continue
                s = s.dropna()
                idx = s.index.intersection(o.index)
                if len(idx) < 10:
                    continue
                mo, oo = s.loc[idx].to_numpy(float), o.loc[idx].to_numpy(float)
                k = np.isfinite(mo) & np.isfinite(oo)
                if k.sum() < 10:
                    continue
                mo, oo = mo[k], oo[k]
                rows.append({"tech": tech, "country": code, "dataset": name, "FB": fractional_bias(mo, oo),
                             "MAE": float(np.mean(np.abs(oo - mo))), "RMSE": float(np.sqrt(np.mean((oo - mo) ** 2))),
                             "r": float(np.corrcoef(oo, mo)[0, 1]), "n": int(k.sum())})
    return pd.DataFrame(rows)


def parse_paper_tables(tex: Path) -> pd.DataFrame:
    """Tables tab:wind_comparison and tab:pv_comparison of the manuscript: tech, country, dataset,
    metric, value."""
    text = Path(tex).read_text(encoding="utf-8", errors="replace")
    rows = []
    for label, tech in (("tab:wind_comparison", "onshore"), ("tab:pv_comparison", "pv")):
        i = text.index("\\label{" + label + "}")
        body = text[i:text.index("\\bottomhline", i)]
        for line in body.splitlines():
            m = re.match(r"^\s*([A-Z]{2})\s*&(.*)\\\\", line)
            if not m:
                continue
            cells = [re.sub(r"\\textbf\{([^}]*)\}", r"\1", c).replace("$-$", "-").replace("$", "").strip()
                     for c in m.group(2).split("&")]
            if len(cells) != 12:
                continue
            for j, metric in enumerate(("FB", "MAE", "RMSE", "r")):
                for k, ds in enumerate(("EMHIRES", "Ninja", "CERFRES")):
                    v = cells[3 * j + k]
                    rows.append({"tech": tech, "country": m.group(1), "dataset": ds, "metric": metric,
                                 "paper": float(v) if v not in ("--", "") else np.nan})
    return pd.DataFrame(rows)


# ============================================================================ main

def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def observations(raw: pd.DataFrame, year: int, months, euro: pd.DataFrame, mods, name_by_code: dict,
                 eurostat: bool = True, pv_rule: str = "step18") -> dict:
    """Observed capacity factors of one year's evaluated months and the usability check (rules:
    Observations, Capacity factors, Countries and hours, PV basis). raw: read_entsoe of the year.
    pv_rule "step18" (default, with eurostat): official_pv_dc_basis; "step17": official_pv_dc."""
    hourly_full = entsoe_hourly(raw)
    energy = annual_energy_gwh(hourly_full, year)
    hourly = {t: restrict(df, year, months) for t, df in hourly_full.items()}
    hours_eval = pd.date_range(f"{year}-01-01", f"{year + 1}-01-01", freq="h", inclusive="left", tz="UTC")
    hours_eval = hours_eval[np.isin(hours_eval.month, months)]
    obs_cf, cap_obs, excl, capinfo, cap_diff = {}, {}, [], [], []
    pvb = {"basis": [], "ratios": [], "rejected": [], "switches": [], "effect": []}
    pv_step18 = eurostat and pv_rule == "step18"

    def get_pv(ar, country):
        ye17, src17, diff = official_pv_dc(mods, ar, country, eurostat, True)
        if not pv_step18:
            return ye17, src17, diff, None
        ye, src, det, rat, rej, sw = official_pv_dc_basis(mods, ar, country)
        return ye, src, diff, {"ye17": ye17, "src17": src17, "det": det, "rat": rat, "rej": rej, "sw": sw}

    for tech in TECHS:
        h = hourly[tech].reindex(hours_eval)
        cf = {}
        for code in h.columns:
            country = name_by_code.get(code, code)
            area = OFFICIAL_AREA.get(code, code)
            get = (lambda ar: get_pv(ar, country)) if tech == "pv" else \
                (lambda ar, t_=tech: (*official_wind(mods, ar, country, t_, eurostat, True), None))
            ye, src, diff, extra = get(area)
            if not ye and code in OFFICIAL_AREA_FALLBACK:
                area = OFFICIAL_AREA_FALLBACK[code]
                ye, src, diff, extra = get(area)
                src = {y: f"{v} (country series {area}, used for {code})" for y, v in src.items()}
            for r in diff:
                if r["year_end"] in (year - 1, year):
                    cap_diff.append({"tech": tech, "code": code, "area": area, **r})
            c = interpolate_capacity(ye, h.index)
            cap_obs[(tech, code)] = pd.Series(c, index=h.index)
            s = h[code] / c
            cf[code] = s
            if extra is not None:
                key = {"code": code, "area": area}
                for r in extra["det"]:
                    pvb["basis"].append({**key, **r, "step17_mw": extra["ye17"].get(r["year_end"], np.nan),
                                         "step17_source": extra["src17"].get(r["year_end"], "")})
                pvb["ratios"].extend({**key, **r} for r in extra["rat"])
                pvb["rejected"].extend({**key, **r} for r in extra["rej"])
                pvb["switches"].extend({**key, **r} for r in extra["sw"])
                c17 = interpolate_capacity(extra["ye17"], h.index)
                s17 = h[code] / c17
                ok = s.notna() & s17.notna()
                m_new, m_17 = float(s[ok].mean()) if ok.any() else np.nan, float(s17[ok].mean()) if ok.any() else np.nan
                pvb["effect"].append({**key, "year": year, "cap_start_mw": ye.get(year - 1, np.nan),
                                      "cap_end_mw": ye.get(year, np.nan),
                                      "rule_start": next((r["rule"] for r in extra["det"] if r["year_end"] == year - 1), ""),
                                      "rule_end": next((r["rule"] for r in extra["det"] if r["year_end"] == year), ""),
                                      "step17_cap_start_mw": extra["ye17"].get(year - 1, np.nan),
                                      "step17_cap_end_mw": extra["ye17"].get(year, np.nan),
                                      "obs_cf_mean": m_new, "obs_cf_mean_step17": m_17,
                                      "obs_cf_change": m_new / m_17 - 1 if m_17 else np.nan})
            for y in (year - 1, year):
                capinfo.append({"tech": tech, "code": code, "area": area, "year_end": y,
                                "mw": ye.get(y, np.nan), "source": src.get(y, "")})
            en = energy[(energy["code"] == code) & (energy["tech"] == tech)]
            if tech == "pv":
                ent_gwh = float(en["gwh_scaled"].sum()) if len(en) else np.nan
                eu = euro[(euro["code"] == code) & (euro["siec"] == EUROSTAT_SIEC["pv"]) & (euro["year"] == year)]
            else:
                both = energy[(energy["code"] == code) & energy["tech"].isin(["onshore", "offshore"])]
                ent_gwh = float(both["gwh_scaled"].sum()) if len(both) else np.nan
                eu = euro[(euro["code"] == code) & (euro["siec"] == EUROSTAT_SIEC["wind"]) & (euro["year"] == year)]
            eu_gwh = float(eu["gwh"].iloc[0]) if len(eu) else np.nan
            valid = s.notna()
            share_hi = float((s[valid] > 1.0).mean()) if valid.any() else np.nan
            why = usability(float(h[code].notna().mean()), ent_gwh, eu_gwh, ye.get(year - 1, np.nan),
                            ye.get(year, np.nan), share_hi)
            if extra is not None:
                jump = pv_basis_jump(extra["det"], year - 1, year)
                if jump:
                    why = list(why) + [jump]
            excl.append({"year": year, "tech": tech, "code": code, "official_area": area,
                         "valid_share": float(h[code].notna().mean()), "entsoe_gwh_year": ent_gwh,
                         "eurostat_gwh": eu_gwh, "cap_start_mw": ye.get(year - 1, np.nan),
                         "cap_end_mw": ye.get(year, np.nan), "share_cf_above_1": share_hi,
                         "usable": not why, "reasons": "; ".join(why)})
        obs_cf[tech] = pd.DataFrame(cf, index=h.index)
    excl = pd.DataFrame(excl)
    usable = {t: sorted(excl[(excl["tech"] == t) & excl["usable"]]["code"]) for t in TECHS}
    return {"obs_cf": obs_cf, "cap_obs": cap_obs, "excl": excl, "capinfo": capinfo, "cap_diff": cap_diff,
            "usable": usable, "hours_eval": hours_eval, "pv_basis": pvb}


def cerfres_models(cer: "Cerfres", functions_mod, losses: bool = True) -> tuple[dict, dict, dict]:
    """CERFRES capacity factors on ENTSO-E's convention (wind: (x(t) + x(t+1h)) / 2 labelled t; PV as
    is): {tech: hour x code}, the wind capacities and the PV details (Cerfres.pv)."""
    wind_cf, wind_cap = cer.wind(losses=losses)
    pvd = cer.pv(functions_mod=functions_mod)
    out = {"onshore": instant_to_interval(wind_cf["onshore"]), "offshore": instant_to_interval(wind_cf["offshore"]),
           "pv": pvd["cf"]}
    return out, wind_cap, pvd


def calibrate(a, say, mods, euro, name_by_code, ni_test, year: int, months):
    """The calibration factors (per tech, country and calendar month; calibration_factors.csv) from
    the training years only, and the training years' usability table (rules: Calibrated CERFRES)."""
    years = training_years(year, a.training_years, a.preliminary)
    root = a.calibration_root or a.cerfres_root
    avail = {y: Cerfres(root, y, months, a.cerfres_code).months_available() for y in years}
    missing = missing_training_months(avail, months)
    if missing:
        raise SystemExit("calibration: training year(s) incomplete in " + str(root) + ": "
                         + "; ".join(f"{y} lacks months {m}" for y, m in missing.items())
                         + ". Wait until the run has finished them (or, for a preliminary table only, give "
                           "--training-years with the finished years and --preliminary).")
    say(f"calibration: test year {year}, training years {years} from {root}")
    sums = {t: [] for t in TECHS}
    usab, capd = [], []
    for y in years:
        raw_y = read_entsoe(a.entsoe_dir, y)
        ob = observations(raw_y, y, months, euro, mods, name_by_code, eurostat=not a.capacity_step16,
                          pv_rule=a.pv_rule)
        usab.append(ob["excl"])
        capd.extend(ob["cap_diff"])
        cer_y = Cerfres(root, y, months, a.cerfres_code, ni_test=ni_test)
        mod_y, _, _ = cerfres_models(cer_y, mods["functions"])
        for tech in TECHS:
            hrs = ob["hours_eval"]
            s = calibration_sums(ob["obs_cf"][tech].reindex(hrs), mod_y[tech].reindex(hrs), ob["usable"][tech])
            s["year"] = y
            sums[tech].append(s)
        say(f"  training year {y}: usable " + "; ".join(f"{t} {len(ob['usable'][t])}" for t in TECHS))
        del raw_y, ob, mod_y
    tables = []
    for tech in TECHS:
        f = calibration_factors(pd.concat(sums[tech], ignore_index=True))
        f.insert(0, "tech", tech)
        tables.append(f)
    fac = pd.concat(tables, ignore_index=True)
    assert year not in {int(v) for s in fac["years"] for v in str(s).split()}, "test year in the training"
    return fac, pd.concat(usab, ignore_index=True), capd


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Benchmark CERFRES, PECD 4.2, EMHIRES and Ninja against ENTSO-E")
    ap.add_argument("--year", type=int, required=True)
    ap.add_argument("--cerfres-root", type=Path, required=True, help="a run folder (per-farm-series/<year>/...)")
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--months", type=int, nargs="+", default=list(range(1, 13)))
    ap.add_argument("--cerfres-code", type=Path, default=REPO, help="the CERFRES code the run used (read only)")
    ap.add_argument("--zone-weights-file", type=Path, default=None,
                    help=f"per-farm wind file for the PECD zone weights (default: the run's 12_{PECD_FLEET_YEAR})")
    ap.add_argument("--preliminary", action="store_true", help="mark every output as preliminary")
    ap.add_argument("--paper-check", action="store_true", help="also reproduce the paper's tables (old method)")
    ap.add_argument("--paper-months", type=int, nargs="+", default=list(range(1, 13)))
    ap.add_argument("--steps", action="store_true", help="also the old method and one correction at a time")
    ap.add_argument("--training-years", type=int, nargs="+", default=None,
                    help="calibration years (default 2015-2025 without --year; others only with --preliminary)")
    ap.add_argument("--calibration-root", type=Path, default=None,
                    help="run root of the training years (default: --cerfres-root)")
    ap.add_argument("--no-calibration", action="store_true", help="leave the calibrated CERFRES row out")
    ap.add_argument("--capacity-step16", action="store_true",
                    help="official capacity by the step 16 rule (Eurostat not first): only to show the change")
    ap.add_argument("--pv-rule", choices=("step18", "step17"), default="step18",
                    help="official PV capacity basis: step18 (stated DC, else AC x the country's own DC/AC "
                         "ratio, else x 1.25) or step17 (every AC value x 1.25): step17 only to show the change")
    for k, v in DEFAULTS.items():
        ap.add_argument("--" + k.replace("_", "-"), type=Path, default=v)
    a = ap.parse_args(argv)

    out = a.out_dir
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} exists and is not empty: give a new folder")
    if not a.no_calibration:   # stop before anything is written if a training year is incomplete
        yrs = training_years(a.year, a.training_years, a.preliminary)
        root = a.calibration_root or a.cerfres_root
        miss = missing_training_months(
            {y: Cerfres(root, y, a.months, a.cerfres_code).months_available() for y in yrs}, a.months)
        if miss:
            raise SystemExit("calibration: training year(s) incomplete in " + str(root) + ": "
                             + "; ".join(f"{y} lacks months {m}" for y, m in miss.items())
                             + ". Wait until the run has finished them (or, for a preliminary table only, give "
                               "--training-years with the finished years and --preliminary).")
    out.mkdir(parents=True, exist_ok=True)
    work = out / "_work"
    work.mkdir()
    tag = "PRELIMINARY: " if a.preliminary else ""
    year, months = a.year, sorted(set(a.months))
    log = open(out / "run.log", "a", encoding="utf-8")

    def say(*x):
        msg = " ".join(str(v) for v in x)
        print(msg, flush=True)
        log.write(msg + "\n")
        log.flush()

    say(f"{tag}benchmark {year}, months {months}, CERFRES {a.cerfres_root}, code {a.cerfres_code}")
    mods = code_module(a.cerfres_code)
    tabs = mods["official_tables"].resolve()
    say(f"official tables: {getattr(tabs, 'mode', '?')} {mods['official_tables'].wind_csv()} {mods['official_tables'].pv_csv()}")

    # ---------------- observations
    raw = read_entsoe(a.entsoe_dir, year)
    euro = read_eurostat(eurostat_snapshot(a.eurostat_root))
    say(f"ENTSO-E rows {len(raw)}; Eurostat rows {len(euro)}")
    cer = Cerfres(a.cerfres_root, year, months, a.cerfres_code)
    name_by_code = {}
    for name, code in cer.name_to_code().items():
        name_by_code.setdefault(code, name)
    ob = observations(raw, year, months, euro, mods, name_by_code, eurostat=not a.capacity_step16,
                      pv_rule=a.pv_rule)
    obs_cf, cap_obs, excl, hours_eval = ob["obs_cf"], ob["cap_obs"], ob["excl"], ob["hours_eval"]
    excl.to_csv(out / "observations_usability.csv", index=False)
    pvb = ob["pv_basis"]
    if pvb["basis"]:
        for name, rows in (("official_pv_basis", pvb["basis"]), ("official_pv_dc_ac_ratios", pvb["ratios"]),
                           ("official_pv_ratios_rejected", pvb["rejected"]),
                           ("official_pv_basis_switches", pvb["switches"]), ("official_pv_basis_effect", pvb["effect"])):
            pd.DataFrame(rows).to_csv(out / f"{name}.csv", index=False)
        eff = pd.DataFrame(pvb["effect"])
        say("PV capacity basis (step 18): observed CF change against the step 17 rule (x 1.25): "
            + ", ".join(f"{r.code} {r.obs_cf_change:+.1%}" for r in eff.itertuples()
                        if np.isfinite(r.obs_cf_change) and abs(r.obs_cf_change) > 0.005))
    else:
        say(f"PV capacity basis: {a.pv_rule if not a.capacity_step16 else 'step 16'} rule")
    pd.DataFrame(ob["capinfo"]).to_csv(out / "official_capacity_used.csv", index=False)
    cdiff = pd.DataFrame(ob["cap_diff"])
    cdiff.to_csv(out / "official_capacity_sources.csv", index=False)
    if len(cdiff):
        big = cdiff[cdiff["differs_over_15pct"]]
        say(f"official capacity: Eurostat first ({'off, step 16 rule' if a.capacity_step16 else 'on'}); "
            f"Eurostat and the best other source differ by > 15 % at {len(big)} of {len(cdiff)} year ends: "
            + ", ".join(sorted({f'{r.tech} {r.code}' for r in big.itertuples()})))
    usable = ob["usable"]
    say("usable observations:", {t: " ".join(v) for t, v in usable.items()})

    # ---------------- PECD
    masks = None
    try:
        masks = PecdMasks(a.pecd_root, work)
    except Exception as e:
        say(f"WARNING: PECD masks not read ({type(e).__name__}: {e}); PECD wind zones get equal weights, "
            "and CERFRES GB wind keeps Northern Ireland")
    if masks is not None:
        cer.ni_test = masks.ni_test()
    zw_file = a.zone_weights_file or (a.cerfres_root / "per-farm-series" / str(PECD_FLEET_YEAR) /
                                      f"12_{PECD_FLEET_YEAR}_wind_farms.nc")
    pecd = {}
    zone_tables = []
    if masks is not None and zw_file.exists():
        def assign(df):
            z = np.full(len(df), "", dtype=object)
            for tech, kind in (("onshore", "PEON"), ("offshore", "PEOF")):
                k = (df["tech"] == tech).to_numpy()
                z[k] = masks.assign(kind, df["lat"].to_numpy()[k], df["lon"].to_numpy()[k], df["code"].to_numpy()[k])
            return z
        zone_cap = cer.wind_zone_capacity(zw_file, assign)
        say(f"PECD zone weights from {zw_file}")
    else:
        zone_cap = pd.DataFrame(columns=["code", "tech", "zone", "mw"])
        say(f"WARNING: no zone weights ({zw_file} missing or no masks): equal weights over PECD zones")
    for tech in ("onshore", "offshore"):
        zones = pecd_wind_zones(a.pecd_root, year, tech)
        country, wt = pecd_wind_country(zones, zone_cap, tech)
        wt["tech"] = tech
        zone_tables.append(wt)
        pecd[tech] = restrict(instant_to_interval(country), year, months)
    pd.concat(zone_tables).to_csv(out / "pecd_zone_weights.csv", index=False)
    pv_types = {k: restrict(end_to_start(v), year, months) for k, v in pecd_pv_types(a.pecd_root, year).items()}

    # ---------------- CERFRES
    have_months = cer.months_available()
    if not have_months:
        raise SystemExit(f"no CERFRES per-farm series for {year} months {months} in {a.cerfres_root}")
    say(f"CERFRES months used: {have_months}")
    cerfres, wind_cap, pvd = cerfres_models(cer, mods["functions"])
    # the evaluated months are those CERFRES has (the same hours for every dataset)
    months_used = have_months
    hours_used = hours_eval[np.isin(hours_eval.month, months_used)]
    cerfres = {k: v.reindex(hours_used) for k, v in cerfres.items()}
    calibrated = {}
    if not a.no_calibration:
        fac, usab_train, capd_train = calibrate(a, say, mods, euro, name_by_code, cer.ni_test, year, months_used)
        fac.to_csv(out / "calibration_factors.csv", index=False)
        usab_train.to_csv(out / "calibration_training_usability.csv", index=False)
        if capd_train:
            cdiff = pd.concat([cdiff, pd.DataFrame(capd_train)], ignore_index=True)
            cdiff = cdiff.drop_duplicates(["tech", "code", "year_end"]).sort_values(["tech", "code", "year_end"])
            cdiff.to_csv(out / "official_capacity_sources.csv", index=False)
        for tech in TECHS:
            calibrated[tech] = apply_calibration(cerfres[tech], fac[fac["tech"] == tech])
        ny = fac.groupby(["tech", "code"])["n_years"].min()
        say("calibration training years per country (fewest over the months): "
            + "; ".join(f"{t} " + " ".join(f"{c}:{int(n)}" for c, n in g.droplevel(0).items())
                        for t, g in ny.groupby(level=0)))
    cap_cerfres = pd.concat({"onshore": wind_cap["onshore"], "offshore": wind_cap["offshore"], "pv_dc": pvd["cap_dc"]})
    cap_cerfres.to_csv(out / "cerfres_capacity_mw.csv")
    pvd["parts"].to_csv(out / "cerfres_pv_parts_dc_mw.csv")

    # PECD PV mix
    mix = {}
    for code in pv_types["60"].columns:
        if code in pvd["parts"].index:
            p = pvd["parts"].loc[code]
            if p.sum() > 0:
                mix[code] = pecd_pv_mix({k: v[code] for k, v in pv_types.items()}, p["dist_dc"], p["track_dc"], p["fixed_dc"])
    pecd["pv"] = pd.DataFrame(mix)

    emh = {"onshore": read_emhires(a.emhires_onshore, year) if year <= 2015 else None,
           "offshore": read_emhires(a.emhires_offshore, year, sep="\t") if year <= 2015 else None,
           "pv": read_emhires(a.emhires_pv, year) if year <= 2015 else None}
    nin = {"onshore": read_ninja(a.ninja_wind_dir, "ninja-wind-country-*-current_onshore-merra2.csv", year),
           "offshore": read_ninja(a.ninja_wind_dir, "ninja-wind-country-*-current_offshore-merra2.csv", year),
           "pv": read_ninja(a.ninja_pv_dir, "ninja-pv-country-*-national-merra2.csv", year)}

    models = {}
    for tech in TECHS:
        models[tech] = {C_UNC: cerfres[tech],
                        C_CAL: calibrated[tech].reindex(hours_used) if tech in calibrated else None,
                        "PECD": pecd[tech].reindex(hours_used) if tech in pecd else None,
                        "EMHIRES": emh[tech].reindex(hours_used) if emh[tech] is not None else None,
                        "Ninja": nin[tech].reindex(hours_used) if nin[tech] is not None and not nin[tech].empty else None}
        models[tech] = {k: v for k, v in models[tech].items() if v is not None}
    obs_cf = {t: v.reindex(hours_used) for t, v in obs_cf.items()}

    # ---------------- lag check (all countries with usable observations)
    lag_rows = []
    for tech in TECHS:
        for k, m in models[tech].items():
            pairs = [(obs_cf[tech][c].dropna(), m[c].dropna()) for c in usable[tech] if c in m.columns]
            lag, table = best_lag(pairs)
            lag_rows.append({"tech": tech, "dataset": k, "n_countries": len(pairs), "best_lag_h": lag,
                             "documented_lag_h": 0, "agree": lag == 0,
                             **{f"r_lag_{l:+d}": v for l, v in table.items()}})
    lags = pd.DataFrame(lag_rows)
    lags.to_csv(out / "lags.csv", index=False)
    for _, r in lags[~lags["agree"]].iterrows():
        say(f"LAG DISAGREEMENT: {r['dataset']} {r['tech']}: best lag {r['best_lag_h']:+d} h (not used to shift)")

    # ---------------- metrics
    dl = {}
    for code, (la, lo) in CENTRES.items():
        dl[code] = (lambda la_, lo_: (lambda idx: daylight(idx, la_, lo_)))(la, lo)
    per_rows, avg_rows, range_rows = [], [], []
    for tech in TECHS:
        mods_t = models[tech]
        w = {c: float(cap_obs[(tech, c)].reindex(hours_used).mean()) for c in usable[tech] if (tech, c) in cap_obs}
        dlt = dl if tech == "pv" else None
        # every country on the datasets that have it (reference only, not a table)
        pc, used = evaluate(obs_cf[tech], mods_t, usable[tech], w, dlt)
        pc["tech"], pc["table"] = tech, "available"
        per_rows.append(pc)
        for b, dsets in table_blocks(mods_t).items():
            pcc = per_country_common(obs_cf[tech], mods_t, usable[tech], dsets, dlt)
            if pcc.empty:
                continue
            pcc["tech"], pcc["table"] = tech, b
            per_rows.append(pcc)
            av = averages(pcc, dsets, w)
            if len(av):
                av["tech"], av["block"] = tech, b
                avg_rows.append(av)
        if tech == "pv":
            types = {f"PECD-{k}": v.reindex(hours_used) for k, v in pv_types.items()}
            pr, _ = evaluate(obs_cf[tech], {**types, "PECD": mods_t.get("PECD"), C_UNC: mods_t[C_UNC]},
                             usable[tech], w, dl)
            pr["tech"] = tech
            range_rows.append(pr)
    per_country = pd.concat(per_rows, ignore_index=True)
    avg = pd.concat(avg_rows, ignore_index=True) if avg_rows else pd.DataFrame()
    per_country.to_csv(out / "metrics_per_country.csv", index=False)
    avg.to_csv(out / "metrics_averages.csv", index=False)
    if range_rows:
        pd.concat(range_rows).to_csv(out / "pecd_pv_types.csv", index=False)
    excluded = excl[~excl["usable"] & excl["tech"].isin(TECHS)]
    excluded.to_csv(out / "excluded_countries.csv", index=False)

    for b in TABLES:
        pcb = per_country[per_country["table"] == b]
        tex = out / f"tables_{b}.tex"
        with open(tex, "w", encoding="utf-8") as f:
            for tech in TECHS:
                g = pcb[(pcb["tech"] == tech) & (pcb["period"] == "hourly")]
                if g.empty:
                    continue
                ds = [d for d in DATASETS if d in set(g["dataset"])]
                f.write(latex_table(g, ds, table_caption(tag, b, tech, year, months_used, ds, sorted(set(g["country"]))),
                                    f"tab:bench_{b}_{tech}_{year}"))
            ab = avg[avg["block"] == b] if len(avg) else avg
            if len(ab):
                f.write(latex_averages(ab, averages_caption(tag, b, year, ab), f"tab:bench_{b}_avg_{year}"))
            figure_averages(ab, out / f"averages_{b}_{year}.png",
                            f"{tag}{TABLE_TITLE[b]}, {year}, months {months_used}: unweighted country means", b)
        for tech in TECHS:
            g = pcb[pcb["tech"] == tech]
            if len(g):
                figure_countries(g, tech, out / f"countries_{b}_{tech}_{year}.png",
                                 f"{tag}{TABLE_TITLE[b]}, {year}, months {months_used}; countries: "
                                 + " ".join(sorted(set(g["country"]))))

    # ---------------- paper check and steps
    if a.paper_check or a.steps:
        old = old_cerfres(a.old_cerfres_dir, 2015, a.paper_months if a.paper_check else months_used)
        raw15 = raw if year == 2015 else read_entsoe(a.entsoe_dir, 2015)
        emh15 = {"onshore": read_emhires(a.emhires_onshore, 2015), "pv": read_emhires(a.emhires_pv, 2015)}
        nin15 = {"onshore": read_ninja(a.ninja_wind_dir, "ninja-wind-country-*-current_onshore-merra2.csv", 2015),
                 "pv": read_ninja(a.ninja_pv_dir, "ninja-pv-country-*-national-merra2.csv", 2015)}
    if a.paper_check:
        rep = old_method(raw15, emh15, nin15, old, 2015, a.paper_months)
        paper = parse_paper_tables(a.paper_tex)
        long = rep.melt(id_vars=["tech", "country", "dataset", "n"], value_vars=["FB", "MAE", "RMSE", "r"],
                        var_name="metric", value_name="reproduced")
        cmp_ = paper.merge(long, on=["tech", "country", "dataset", "metric"], how="outer")
        cmp_["abs_diff"] = (cmp_["reproduced"] - cmp_["paper"]).abs()
        cmp_.to_csv(out / "paper_check.csv", index=False)
        both = cmp_.dropna(subset=["paper", "reproduced"])
        for tech, g in both.groupby("tech"):
            say(f"paper check {tech}: {len(g)} cells in both, max |diff| {g['abs_diff'].max():.4f}, "
                f"cells off by > 0.0015: {int((g['abs_diff'] > 0.0015).sum())}; "
                f"paper only: {int((cmp_['tech'].eq(tech) & cmp_['reproduced'].isna() & cmp_['paper'].notna()).sum())}, "
                f"reproduced only: {int((cmp_['tech'].eq(tech) & cmp_['paper'].isna() & cmp_['reproduced'].notna()).sum())}")
    if a.steps:
        run_steps(out, say, raw15, emh15, nin15, old, cer, a, mods, obs_cf, cap_obs, usable, models, hours_used,
                  months_used, pecd, year)

    write_rules(out, a, tag, year, months_used, excl, lags, zw_file, masks is not None, have_months)
    for p in work.iterdir():
        p.unlink()
    work.rmdir()
    say("done")
    return 0


def run_steps(out, say, raw15, emh15, nin15, old, cer, a, mods, obs_cf, cap_obs, usable, models, hours_used,
              months_used, pecd, year):
    """The old method on the evaluated months, then one correction at a time (steps.csv): each row
    the unweighted country means of the hourly metrics per dataset (FB kept for comparison)."""
    if year != 2015:
        say("steps: only for 2015 (the paper's year)")
        return
    rows = []

    def summarise(step, tech, models_, obs_, countries, common):
        for k, m in models_.items():
            recs = []
            for c in countries:
                if m is None or c not in m.columns or c not in obs_.columns:
                    continue
                if common:
                    fr = pd.concat({"obs": obs_[c], **{kk: mm[c] for kk, mm in models_.items()
                                                       if mm is not None and c in mm.columns}}, axis=1,
                                   sort=True).dropna()
                    if fr.empty or len(fr.columns) - 1 < len(models_):
                        continue
                    mo, oo = fr[k], fr["obs"]
                else:
                    oo_, mo_ = obs_[c].dropna().align(m[c].dropna(), join="inner")
                    mo, oo = mo_, oo_
                if len(oo) < 10:
                    continue
                r = metrics(mo, oo)
                r["FB"] = fractional_bias(mo, oo)
                recs.append(r)
            if recs:
                d = pd.DataFrame(recs)
                rows.append({"step": step, "tech": tech, "dataset": k, "n_countries": len(d),
                             **{x: float(d[x].mean()) for x in ("FB", "bias", "mae", "rmse", "r")}})

    mo_ = months_used
    rep = old_method(raw15, emh15, nin15, old, 2015, mo_)
    for (tech, k), g in rep.groupby(["tech", "dataset"]):
        rows.append({"step": "0 old method (paper)", "tech": tech, "dataset": k, "n_countries": len(g),
                     "FB": g["FB"].mean(), "mae": g["MAE"].mean(), "rmse": g["RMSE"].mean(), "r": g["r"].mean()})
    sub = raw15[raw15["time"].dt.month.isin(mo_)]
    start_obs, mx = entsoe_at_hour_start(sub)
    hourly_obs = entsoe_hourly(sub)
    old_codes = {"wind": area_labels_to_codes(old["wind"]), "pv": area_labels_to_codes(old["pv"])}
    old_codes = {k: v[v.index.month.isin(mo_)] for k, v in old_codes.items()}
    wind_corr, _ = cer.wind(corrected=True)
    wind_unc, _ = cer.wind(corrected=False, losses=False)
    wind_loss, _ = cer.wind(corrected=False, losses=True)
    pv_corr = cer.pv(corrected=True, functions_mod=mods["functions"])["cf"]
    pv_unc = models["pv"][C_UNC]
    techs = ("onshore", "pv")
    for tech in techs:
        var = "wind" if tech != "pv" else "pv"
        e = restrict(emh15[tech], 2015, mo_)
        n = restrict(nin15[tech], 2015, mo_)
        p = pecd.get(tech)
        allc = sorted(set(start_obs[tech].columns))
        # 1: codes fixed (Ninja GB, Greece), all else as the paper
        o1 = start_obs[tech] / mx[tech]
        c1 = old_codes[var] / old_codes[var].max()
        summarise("1 codes fixed (Ninja GB, Greece EL/GR, zones summed)", tech,
                  {"CERFRES": c1, "EMHIRES": e, "Ninja": n}, o1, allc, False)
        # 2: ENTSO-E hourly means (still divided by maxima)
        h = hourly_obs[tech]
        o2 = h / h.max()
        summarise("2 + ENTSO-E hourly means", tech, {"CERFRES": c1, "EMHIRES": e, "Ninja": n}, o2, allc, False)
        # 3: CERFRES 1.3.0 with its run's correction factors (max-normalised)
        c3 = (wind_corr["total"] if tech != "pv" else pv_corr)
        c3 = c3 / c3.max()
        summarise("3 + CERFRES 1.3.0 (corrected), max-normalised", tech, {"CERFRES": c3, "EMHIRES": e, "Ninja": n},
                  o2, allc, False)
        # 4: CERFRES onshore only
        if tech != "pv":
            c4 = wind_corr["onshore"] / wind_corr["onshore"].max()
            summarise("4 + CERFRES onshore only", tech, {"CERFRES": c4, "EMHIRES": e, "Ninja": n}, o2, allc, False)
        # 5: true capacity factors for all
        o5 = restrict(obs_cf[tech], 2015, mo_)
        c5 = wind_corr["onshore"] if tech != "pv" else pv_corr
        summarise("5 + true capacity factors", tech, {"CERFRES": c5, "EMHIRES": e, "Ninja": n}, o5, allc, False)
        # 6: uncorrected CERFRES, without the fixed loss (the run's own output)
        c6 = wind_unc["onshore"] if tech != "pv" else pv_unc
        summarise("6 + uncorrected CERFRES, without the 10 % loss", tech, {"CERFRES": c6, "EMHIRES": e, "Ninja": n},
                  o5, allc, False)
        # 6b: the fixed 10 % loss on wind (step 17; PV unchanged)
        c6b = wind_loss["onshore"] if tech != "pv" else pv_unc
        summarise("6b + 10 % other losses (wind)", tech, {"CERFRES": c6b, "EMHIRES": e, "Ninja": n}, o5, allc, False)
        # 7: documented time alignment
        c7 = instant_to_interval(wind_loss["onshore"]) if tech != "pv" else pv_unc
        summarise("7 + documented time labels", tech, {"CERFRES": c7, "EMHIRES": e, "Ninja": n}, o5, allc, False)
        # 8: usable countries and common hours (with and without PECD)
        summarise("8 + usable countries, common hours", tech, {"CERFRES": c7, "EMHIRES": e, "Ninja": n}, o5,
                  usable[tech], True)
        if p is not None:
            summarise("9 + PECD 4.2 (all four datasets, common hours)", tech,
                      {"CERFRES": c7, "PECD": p, "EMHIRES": e, "Ninja": n}, o5, usable[tech], True)
        cal = models[tech].get(C_CAL)
        if cal is not None:
            summarise("10 + calibrated CERFRES (test year excluded), common hours", tech,
                      {"CERFRES": c7, C_CAL: cal, **({"PECD": p} if p is not None else {}), "EMHIRES": e, "Ninja": n},
                      o5, usable[tech], True)
    pd.DataFrame(rows).to_csv(out / "steps.csv", index=False)
    say("steps written")


def write_rules(out, a, tag, year, months_used, excl, lags, zw_file, masks_ok, have_months):
    doc = __doc__.split("Other modes")[0]
    ex = excl[~excl["usable"]]
    lines = [f"# {tag}Benchmark {year}", "",
             f"Written {dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')} by scripts/benchmark_datasets.py.",
             f"CERFRES run: {a.cerfres_root} (months {have_months}); code: {a.cerfres_code}.",
             f"Evaluated months: {months_used}.",
             f"PECD zone weights: {zw_file if masks_ok and Path(zw_file).exists() else 'EQUAL WEIGHTS (no masks or no file)'}.",
             "", "## Rules", "", doc.split("Rules\n-----\n", 1)[-1].strip(), "",
             "## Adjustment to observed generation", "",
             "- CERFRES (uncorrected): the per-farm series of the run, no factor applied (file note); wind with "
             f"the fixed {wl.WIND_OTHER_LOSSES:.0%} loss for losses other than wakes (the same everywhere, not "
             "fitted to observations; wind_losses.py).",
             "- CERFRES (calibrated, test year excluded): the uncorrected series times one factor per country, "
             "technology and calendar month from the observations of the training years (calibration_factors.csv, "
             "with the number of training years); never from the test year. The observations include curtailment, "
             "so the calibrated row does too.",
             "- Renewables.ninja: bias-corrected using national generation data (file headers, v1.4); wind and PV "
             "use a fixed 'current' fleet for every year (onshore file headers give its size).",
             "- PECD 4.2: not bias-corrected to generation; existing-wind losses (15 % DE FI FR GR IT NO, 5 % DK HU PT SE "
             "onshore; 7 % BE, 5 % DK offshore; 10 % otherwise) and turbine parameters (DE ES FR IT PT) set per country "
             "'to better fit measured data' (PUG v1.2, Sect. 2.9.1.6); fleet of December 2020 for every year "
             "(Sect. 2.9.1, Table 2.6); PV efficiency coefficients from German and French PV data (Sect. 2.9.2).",
             "- EMHIRES: documentation not reached from cyclone (data.jrc.ec.europa.eu refused the request); "
             "to be checked in the JRC reports EUR 28171 (wind) and EUR 28629 (PV).",
             "- Observations include curtailment, outages and reporting errors; CERFRES does not model curtailment, "
             "and availability only through the fixed loss.", "",
             "## Calibration", "",
             ("(none: --no-calibration)" if a.no_calibration else
              f"Training years {training_years(year, a.training_years, a.preliminary)} from "
              f"{a.calibration_root or a.cerfres_root}"
              + (" (PRELIMINARY: not the full 2015-2025 set)" if a.training_years is not None else "") + "."),
             f"Official capacity: {'step 16 rule (Eurostat not first)' if a.capacity_step16 else 'Eurostat first'}.",
             "", "## Excluded observations", ""]
    for _, r in ex.iterrows():
        lines.append(f"- {TECH_LABEL[r['tech']]} {r['code']}: {r['reasons']}")
    lines += ["", "## Lag check (best lag of mean r over countries; documented lag 0 after alignment)", ""]
    for _, r in lags.iterrows():
        lines.append(f"- {r['dataset']} {r['tech']}: best {int(r['best_lag_h']):+d} h"
                     f"{'' if r['agree'] else '  <-- DISAGREES with the documented convention'}")
    (out / "RULES.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
