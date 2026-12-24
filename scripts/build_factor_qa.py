#!/usr/bin/env python3
"""QA table of the correction factors, built from existing series and ENTSO-E files.

scan:   one row per area, technology and month with modelled energy, ENTSO-E energy and the
        factor recomputed with the same code as the simulation. No weather data are needed.
        Step 18: where the country series has wind_power_mw_onshore / wind_power_mw_offshore (a
        loss root of scripts/apply_wind_losses.py), also rows "Wind Onshore" and "Wind Offshore"
        against ENTSO-E's "Wind Onshore" / "Wind Offshore" (entsoe_series_by_type), and per row
        the hours kept by the factor calculation (factor_hours_kept). The rows feed
        scripts/regenerate_factors.py, which writes the separate factors.
annual: one row per area, technology and year, with implausible values flagged (the separate
        wind types too, where the factor files have them).
        Step 19: with the ENTSO-E coverage of 2015-2025 against Eurostat (entsoe_coverage.py):
        `coverage` (ok, low, high, no_eurostat, no_entsoe) and `coverage_ratio` (ENTSO-E over the
        reported hours, scaled to the year, / Eurostat nrg_bal_peh gross production; zones of DK, NO,
        SE: their country's sum / Eurostat; the three wind technologies: total wind, as Eurostat has
        no split), computed from the scan's monthly ENTSO-E energy and reported hours (the scan
        needs entsoe_hours_reported, step 19), and checked against data/entsoe_coverage.csv (flag
        coverage_differs_from_repository). Invalid months now carry the fallback (or 1.0) in the
        factor files; their calculated factor is in factor_calculated_median.
"""
from __future__ import annotations

import argparse
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ.setdefault("HDF5_USE_FILE_LOCKING", "FALSE")

import numpy as np
import pandas as pd
import xarray as xr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import entsoe_coverage
import factor_history
import functions
import weather_energy_monthly as wem
import wind_farms
import wind_fleet

YEARS = range(1995, 2026)

# An area-year is flagged outside these limits.
FACTOR_HIGH = 3.0
FACTOR_LOW = 0.2
FACTOR_STEP_RATIO = 3.0
MIN_ENTSOE_HOUR_SHARE = 0.5
# Lower limits for ENTSO-E generation over ENTSO-E's own installed capacity. These are below
# typical European annual capacity factors, so falling under them can point to under-reporting.
TSO_CF_LOW = {"PV": 0.07, "Wind": 0.10, factor_history.WIND_ONSHORE: 0.10, factor_history.WIND_OFFSHORE: 0.10}
# Published factor over the factor that reproduces the published series.
SERIES_RATIO_TOLERANCE = 1.05


def read_wind_valid_time(year: int, month: int) -> np.ndarray:
    name = dict(wem.MONTHS)[f"{month:02d}"]
    path = config.CERRA_MULTI_LEVEL_DIR / str(year) / f"cerra_{year}_multi_level_{name}.nc"
    with xr.open_dataset(path, engine="h5netcdf") as src:
        return src["valid_time"].values


# The start of the series' wind_time attribute since step 13: the series' time is the wind's valid time.
# (Step 18: the scan read the CERRA multi-level file's valid_time for every series, 2 h off the
# height-level valid time the run uses since step 13, so its recomputed wind factors differed from
# the run's by up to 25 %; the run's own factors were right.)
SERIES_TIME_IS_WIND_TIME = "time: label in UTC. Wind: instantaneous CERRA wind at the label time"

# step 18: the separate wind factors, from the loss root's split series (scripts/apply_wind_losses.py)
SPLIT_SCAN = (
    (factor_history.WIND_ONSHORE, "wind_power_mw_onshore", ("Wind Onshore",)),
    (factor_history.WIND_OFFSHORE, "wind_power_mw_offshore", ("Wind Offshore",)),
)


def entsoe_series_by_type(loader, actual_file: pd.DataFrame, area: str, production_types) -> pd.Series:
    """ENTSO-E generation of the given production types of an area: the same selection, local time
    and hourly mean as ActualGenerationLoader._get_data_for_area (which serves "Wind" as the two
    wind types together and "Solar")."""
    tz = loader.tzmap.get(area, "Europe/Copenhagen")
    codes = loader.acmap.get(area, [])
    if codes:
        mask = actual_file["AreaCode"].isin(codes)
    elif area.startswith("10Y"):
        mask = actual_file["AreaCode"].isin([area])
    else:
        mask = actual_file["AreaDisplayName"] == area
    subset = actual_file[mask].copy()
    if subset.empty:
        return pd.Series(dtype=float)
    subset = loader._index_to_local_tz(subset, tz)
    subset = subset[subset["ProductionType"].isin(list(production_types))]
    values = pd.to_numeric(subset["ActualGenerationOutput[MW]"], errors="coerce").fillna(0)
    return values.groupby(level=0).sum().resample("h").mean()


def entsoe_energy(actual_mw: pd.Series) -> tuple[float, int]:
    """(MWh, reported hours) of an hourly ENTSO-E series of the loader: the sum of the hourly means,
    and the hours that have a value (an hour without any ENTSO-E row is NaN after the resampling)."""
    if len(actual_mw) == 0:
        return 0.0, 0
    return float(actual_mw.sum()), int(actual_mw.notna().sum())


# step 19: the ENTSO-E reading of the coverage check, per technology (the loader's PV and total wind)
COVERAGE_SCAN = (("PV", "solar_series_mw"), ("Wind", "wind_series_mw"))


def entsoe_month_rows(year: int, month: int, areas=None) -> pd.DataFrame:
    """ENTSO-E only (no series, no weather): per area and technology (PV, Wind) of the run's area list
    the month's ENTSO-E energy and reported hours, read as the factors read them (the run's loader),
    and the hours of the month (UTC). The input of scripts/build_entsoe_coverage.py; the scan writes
    the same columns."""
    loader = wem.ActualGenerationLoader(functions.get_timezone_mapping(), functions.get_area_code_mapping())
    actual_file = loader.load_month_file(str(year), f"{month:02d}")
    start = pd.Timestamp(year=year, month=month, day=1)
    hours = int((start + pd.offsets.MonthBegin(1) - start) / pd.Timedelta(hours=1))
    rows = []
    for area in (areas or wem.countries_codes):
        for technology, load in COVERAGE_SCAN:
            mwh, reported = entsoe_energy(getattr(loader, load)(actual_file, area))
            rows.append({"Area": area, "Technology": technology, "Year": year, "Month": month, "hours": hours,
                         "entsoe_mwh": mwh, "entsoe_hours_reported": reported})
    return pd.DataFrame(rows)


def factor_hours(model_mw: np.ndarray, time_vals, actual_mw: pd.Series) -> tuple[int, int]:
    """(valid, kept) hours of the factor calculation, aligned as PVCalculator._factor_from_asbuilt
    and counted as functions.get_correction_factor: valid = both above 1 MW, kept = valid with the
    ratio within 20 % of the median ratio (the robust factor needs more than 10 kept hours)."""
    if float(np.nansum(model_mw)) <= 0 or len(actual_mw) == 0:
        return 0, 0
    calc = pd.Series(model_mw, index=pd.to_datetime(time_vals).tz_localize("UTC"))
    if actual_mw.index.tz is not None:
        calc.index = calc.index.tz_convert(actual_mw.index.tz)
    common = actual_mw.index.intersection(calc.index)
    if len(common) == 0:
        return 0, 0
    c, a = calc.loc[common], actual_mw.loc[common]
    valid = (c > 1) & (a > 1)
    ratios = a[valid] / c[valid]
    if len(ratios) == 0:
        return 0, 0
    med = ratios.median()
    kept = (ratios > med * 0.8) & (ratios < med * 1.2)
    return int(valid.sum()), int(kept.sum())


def scan_month(task: tuple[Path, int, int]) -> pd.DataFrame:
    series_root, year, month = task
    path = series_root / str(year) / f"{month:02d}_{year}_pv_wind_country_timeseries.nc"
    with xr.open_dataset(path, engine="h5netcdf") as src:
        src.load()
    has_split = all(var in src.data_vars for _, var, _ in SPLIT_SCAN)

    actual_file = None
    loader = None
    if year >= factor_history.FIRST_OBSERVED_MONTH[0]:
        loader = wem.ActualGenerationLoader(functions.get_timezone_mapping(), functions.get_area_code_mapping())
        actual_file = loader.load_month_file(str(year), f"{month:02d}")

    time_vals = src["time"].values
    wind_time = time_vals
    wind_offset_hours = np.nan
    if actual_file is not None:
        # WindCalculator compares wind with ENTSO-E one hour before the wind's valid time
        # (wem.WIND_ENTSOE_OFFSET). Since step 13 the series' own time is that valid time (attribute
        # wind_time, wem.WIND_TIME_NOTE); before, it came from the CERRA multi-level file.
        if str(src.attrs.get("wind_time", "")).startswith(SERIES_TIME_IS_WIND_TIME):
            wind_time = pd.to_datetime(time_vals) - wem.WIND_ENTSOE_OFFSET
            wind_offset_hours = 0.0
        else:
            wind_valid_time = read_wind_valid_time(year, month)
            wind_time = pd.to_datetime(wind_valid_time) - wem.WIND_ENTSOE_OFFSET
            wind_offset_hours = float((wind_valid_time[0] - time_vals[0]) / np.timedelta64(1, "h"))
    rows = []
    for area_index, area in enumerate(src["area"].values):
        area = str(area)
        for technology, as_built_var, fleet_var, model_time, load in (
            ("PV", "pv_power_mw", "pv_power_mw_2025", time_vals, "solar_series_mw"),
            ("Wind", "wind_power_mw", "wind_power_mw_2025", wind_time, "wind_series_mw"),
        ):
            model = src[as_built_var].values[:, area_index]
            row = {
                "Area": area,
                "Technology": technology,
                "Year": year,
                "Month": month,
                "hours": len(model),
                "modelled_asbuilt_mwh": float(np.nansum(model)),
                "modelled_2025_mwh": float(np.nansum(src[fleet_var].values[:, area_index])),
                "entsoe_mwh": np.nan,
                "entsoe_hours_above_1mw": 0,
                "factor_recomputed": np.nan,
                "wind_valid_time_offset_hours": wind_offset_hours if technology == "Wind" else np.nan,
            }
            row["factor_hours_kept"] = 0
            row["entsoe_hours_reported"] = 0
            if actual_file is not None:
                actual = getattr(loader, load)(actual_file, area)
                row["entsoe_mwh"], row["entsoe_hours_reported"] = entsoe_energy(actual)
                row["entsoe_hours_above_1mw"] = int((actual > 1.0).sum()) if len(actual) else 0
                if float(row["entsoe_mwh"]) <= 1.0:
                    row["factor_recomputed"] = 1.0
                else:
                    row["factor_recomputed"] = float(wem.PVCalculator._factor_from_asbuilt(model, model_time, actual))
                    row["factor_hours_kept"] = factor_hours(model, model_time, actual)[1]
            rows.append(row)
        if not has_split:
            continue
        for technology, var, types in SPLIT_SCAN:
            # as-built only: the 2025-fleet series is not split (modelled_2025_mwh stays empty)
            model = src[var].values[:, area_index]
            row = {"Area": area, "Technology": technology, "Year": year, "Month": month, "hours": len(model),
                   "modelled_asbuilt_mwh": float(np.nansum(model)), "modelled_2025_mwh": np.nan,
                   "entsoe_mwh": np.nan, "entsoe_hours_above_1mw": 0, "factor_recomputed": np.nan,
                   "wind_valid_time_offset_hours": wind_offset_hours, "factor_hours_kept": 0,
                   "entsoe_hours_reported": 0}
            if actual_file is not None:
                actual = entsoe_series_by_type(loader, actual_file, area, types)
                row["entsoe_mwh"], row["entsoe_hours_reported"] = entsoe_energy(actual)
                row["entsoe_hours_above_1mw"] = int((actual > 1.0).sum()) if len(actual) else 0
                if float(row["entsoe_mwh"]) <= 1.0:
                    row["factor_recomputed"] = 1.0
                else:
                    row["factor_recomputed"] = float(wem.PVCalculator._factor_from_asbuilt(model, wind_time, actual))
                    row["factor_hours_kept"] = factor_hours(model, wind_time, actual)[1]
            rows.append(row)
    return pd.DataFrame(rows)


# step 26: the scan says whether it read the adjusted series (adjust_restricted_series.py); the
# released factors must come from them (regenerate_factors.py reads this sidecar)
SCAN_META_SUFFIX = ".meta.json"


def series_adjusted(series_root: Path, tasks) -> bool:
    """True if every series file of the scan carries the adjustment attribute."""
    import h5py
    import adjust_restricted_series as ars
    for root, year, month in tasks:
        path = root / str(year) / f"{month:02d}_{year}_pv_wind_country_timeseries.nc"
        with h5py.File(path, "r") as f:
            if ars.ATTR not in f.attrs:
                return False
    return True


def run_scan(args: argparse.Namespace) -> None:
    import json
    tasks = [(args.series_root, year, month) for year in range(args.years[0], args.years[1] + 1)
             for month in range(1, 13)]
    adjusted = series_adjusted(args.series_root, tasks)
    if not adjusted and not args.allow_unadjusted:
        raise SystemExit(f"{args.series_root}: not the adjusted series (adjust_restricted_series.py); "
                         "--allow-unadjusted to scan the model's series (validation only, not for a release)")
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        frames = list(pool.map(scan_month, tasks))
    table = pd.concat(frames, ignore_index=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(args.out, index=False)
    meta = {"series_root": str(args.series_root), "series_adjusted": adjusted,
            "years": [int(args.years[0]), int(args.years[1])]}
    Path(str(args.out) + SCAN_META_SUFFIX).write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print(f"Wrote {len(table)} rows to {args.out}", flush=True)


def pv_area_capacity(pv_main: pd.DataFrame, pv_distributed: pd.DataFrame, country: str, area: str,
                     years=YEARS, months=(12,), ac_equivalent: bool = False) -> pd.DataFrame:
    """Modelled as-built PV capacity of one area per year and month (as the simulation): utility in
    operation (wind_fleet.in_operation) times its TZ-scaling multiplier, and the distributed part
    as the as-built series models it (wem.distributed_fraction: the month's distributed MW where
    the country has a dated table or the official residual, else utility x (scale - 1)).
    ac_equivalent: MWp/dc rows at MWp / 1.25 (the measure the power model produces energy from);
    the official residual's distributed MW are MWac-equivalent in either case, a dated table's
    distributed MW follow the utility's convention (raw MWp for MaStR)."""
    fleet, scale = wem.select_pv_fleet(pv_main, pv_distributed, country, area)
    out = []
    # population profile (step 13 addendum): an official-residual country's D times the area's share
    # (zones by population), also where the area has no utility PV (Kosovo, Moldova, NO3-NO5)
    share = wem.distributed_zone_share(country, area)
    residual_share = share is not None and wem.distributed_model(pv_main, pv_distributed).residuals.get(country) is not None
    if residual_share:
        for year in years:
            for month in months:
                dist, _ = wem.distributed_area_ac(pv_main, pv_distributed, country, fleet, scale, year, month, share=share)
                util = 0.0
                if len(fleet):
                    cap = pd.to_numeric(fleet["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
                    if ac_equivalent:
                        cap = cap * wem.pv_regional_scaling.rating_factor(fleet["Capacity Rating"],
                                                                        wem.pv_regional_scaling.MWAC)
                    on = wind_fleet.in_operation(fleet, year, month, wem.pv_statuses(country))
                    mult = wem.pv_regional_scaling.multiplier(fleet, year, month, wem.pv_regional_scaling.get_scaling(pv_main))
                    util = float((cap * mult)[on].sum())
                out.append({"Year": year, "Month": month, "utility_mw": util, "distributed_mw": dist,
                            "total_mw": util + dist})
        return pd.DataFrame(out)
    if not len(fleet):
        return pd.DataFrame([{"Year": y, "Month": m, "utility_mw": 0.0, "distributed_mw": 0.0, "total_mw": 0.0}
                             for y in years for m in months])
    scaling = wem.pv_regional_scaling.get_scaling(pv_main)
    cap = pd.to_numeric(fleet["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    cap_ac = cap * wem.pv_regional_scaling.rating_factor(fleet["Capacity Rating"], wem.pv_regional_scaling.MWAC)
    in25 = wem.pv_fleet_2025_mask(fleet, country)
    m25 = wem.pv_regional_scaling.multiplier_2025(fleet, scaling)
    u25 = float(((cap_ac if ac_equivalent else cap) * m25)[in25].sum())
    u25_ac = float((cap_ac * m25)[in25].sum())
    residual = wem.distributed_model(pv_main, pv_distributed).residuals.get(country) is not None
    statuses = wem.pv_statuses(country)
    for year in years:
        for month in months:
            on = wind_fleet.in_operation(fleet, year, month, statuses)
            mult = wem.pv_regional_scaling.multiplier(fleet, year, month, scaling)
            util = float(((cap_ac if ac_equivalent else cap) * mult)[on].sum())
            frac = wem.distributed_fraction(pv_main, pv_distributed, country, year, month, scale)
            if frac is None:
                dist = util * (scale - 1.0)
            else:
                dist = (u25_ac if residual else u25) * frac
            out.append({"Year": year, "Month": month, "utility_mw": util, "distributed_mw": dist,
                        "total_mw": util + dist})
    return pd.DataFrame(out)


def asbuilt_capacity_table() -> pd.DataFrame:
    """Modelled as-built capacity per area, technology and year, including distributed PV."""
    pv_main = wem.load_pv_tracker(verbose=False)
    pv_distributed = wem.load_distributed_pv_tracker(verbose=False)
    wind_all, _ = wem.load_wind_tracker(verbose=False)
    rows = []
    for country, area in zip(wem.countries_tracker, wem.countries_codes):
        # As-built fleet of December of each year (wind_fleet.in_operation), as the simulation;
        # utility + distributed as the as-built series models it (pv_area_capacity).
        pv_year = pv_area_capacity(pv_main, pv_distributed, country, area).set_index("Year")["total_mw"]

        wind = wem._filter_to_area(wind_all[wind_all["Country/Area"] == country].copy(), area, wem.LOCATION_COLS_WIND)
        wind_cap = pd.to_numeric(wind["Capacity (MW)"], errors="coerce").fillna(0.0)
        wind_modelled = bool(functions.operating_farms(country, "wind"))

        for year in YEARS:
            rows.append(
                {
                    "Area": area,
                    "Technology": "PV",
                    "Year": year,
                    "asbuilt_capacity_mw": float(pv_year.get(year, 0.0)),
                }
            )
            wind_on = wind_fleet.in_operation(wind, year, 12) & wind_modelled
            rows.append(
                {
                    "Area": area,
                    "Technology": "Wind",
                    "Year": year,
                    "asbuilt_capacity_mw": float(wind_cap[wind_on].sum()),
                }
            )
            # step 18: by installation type (the per-farm series' installation_type, wind_farms.bucket)
            bucket = wind_farms.bucket(wind["Installation Type"]) if "Installation Type" in wind.columns else \
                np.full(len(wind), "onshore", dtype=object)
            for technology, kind in ((factor_history.WIND_ONSHORE, "onshore"), (factor_history.WIND_OFFSHORE, "offshore")):
                k = np.asarray(wind_on, dtype=bool) & (np.asarray(bucket) == kind)
                rows.append({"Area": area, "Technology": technology, "Year": year,
                             "asbuilt_capacity_mw": float(wind_cap[k].sum())})
    return pd.DataFrame(rows)


def tso_capacity_table(path: Path | None) -> pd.DataFrame:
    columns = ["Area", "Technology", "Year", "entsoe_installed_mw"]
    if path is None or not path.is_file():
        return pd.DataFrame(columns=columns)
    table = pd.read_csv(path, sep="\t")
    name_by_area = functions.get_area_code_mapping()
    rows = []
    for technology, kinds in (("PV", ["Solar"]), ("Wind", ["Wind Onshore", "Wind Offshore"]),
                              (factor_history.WIND_ONSHORE, ["Wind Onshore"]),
                              (factor_history.WIND_OFFSHORE, ["Wind Offshore"])):
        subset = table[table["ProductionType"].isin(kinds)]
        for area in wem.countries_codes:
            codes = name_by_area.get(area, [])
            match = subset[subset["AreaCode"].isin(codes)]
            if match.empty:
                continue
            totals = match.groupby(["Year", "AreaCode", "ProductionType"])["AggregatedInstalledCapacity[MW]"].max()
            for year, value in totals.groupby(level="Year").sum().items():
                rows.append({"Area": area, "Technology": technology, "Year": int(year), "entsoe_installed_mw": float(value)})
    return pd.DataFrame(rows, columns=columns)


def read_factor_set(root: Path, years=YEARS) -> pd.DataFrame:
    """All factor rows in long form: PV and Wind, and the separate onshore and offshore wind where
    the files have them (step 18)."""
    frames = []
    for year in years:
        for month in range(1, 13):
            frame = pd.read_csv(factor_history.factor_file_path(root, year, month))
            for technology, (factor_col, status_col) in factor_history.RELEASE_TECHNOLOGY_COLUMNS.items():
                if factor_col not in frame.columns:
                    continue
                frames.append(
                    pd.DataFrame(
                        {
                            "Area": frame["Area"],
                            "Technology": technology,
                            "Year": year,
                            "Month": month,
                            "factor": frame[factor_col],
                            "status": frame[status_col],
                        }
                    )
                )
    return pd.concat(frames, ignore_index=True)


def flag_row(row: pd.Series) -> str:
    flags = []
    if row["months_observed"] + row["months_invalid_observation"] == 0:
        return ""
    factor = row["factor_annual"]
    if np.isfinite(factor) and factor > FACTOR_HIGH:
        flags.append("factor_above_3")
    if np.isfinite(factor) and factor < FACTOR_LOW:
        flags.append("factor_below_0.2")
    if row["entsoe_hour_share"] < MIN_ENTSOE_HOUR_SHARE and str(row["Technology"]).startswith("Wind"):
        flags.append("entsoe_mostly_missing")
    if np.isfinite(row["entsoe_cf_tso"]) and row["entsoe_cf_tso"] < TSO_CF_LOW[row["Technology"]]:
        flags.append("low_generation_on_tso_capacity")
    if np.isfinite(row["factor_step"]) and row["factor_step"] > FACTOR_STEP_RATIO:
        flags.append("factor_step_from_previous_year")
    ratio = row["published_over_series_factor"]
    if np.isfinite(ratio) and not 1.0 / SERIES_RATIO_TOLERANCE < ratio < SERIES_RATIO_TOLERANCE:
        flags.append("factor_differs_from_series")
    coverage = row.get("coverage", "")
    if coverage in (entsoe_coverage.COVERAGE_LOW, entsoe_coverage.COVERAGE_HIGH):
        flags.append(f"entsoe_coverage_{coverage}")
    repo = row.get("coverage_repository", "")
    if isinstance(repo, str) and repo and isinstance(coverage, str) and coverage and repo != coverage:
        flags.append("coverage_differs_from_repository")
    return ";".join(flags)


# step 19: where the Eurostat snapshot is looked for (as scripts/benchmark_datasets.py), and the
# repository's coverage table that the invalid list was derived from
DEFAULT_EUROSTAT_ROOT = Path("/Data/gfi/vindenergi/nab015/validation/benchmark_inputs")
REPO_COVERAGE = Path(__file__).resolve().parents[1] / "data" / "entsoe_coverage.csv"
COVERAGE_OUT_COLUMNS = ["coverage", "coverage_ratio", "entsoe_reported_share", "entsoe_country_reported_share",
                        "eurostat_country", "eurostat_mwh", "entsoe_country_mwh_scaled"]


def coverage_columns(scan: pd.DataFrame, eurostat_path: Path, repo_coverage: Path | None) -> pd.DataFrame:
    """Area, Technology, Year with the coverage columns (2015-2025), from the scan's monthly ENTSO-E
    energy and reported hours and the Eurostat snapshot; coverage_repository: the status in the
    repository's table (empty where it has none)."""
    if "entsoe_hours_reported" not in scan.columns:
        raise ValueError("the scan lacks entsoe_hours_reported: rerun build_factor_qa.py scan (step 19)")
    cov = entsoe_coverage.coverage_table(scan, entsoe_coverage.read_jsonstat(eurostat_path))
    out = cov[["Area", "Technology", "Year"] + COVERAGE_OUT_COLUMNS].copy()
    out["eurostat_version"] = f"{entsoe_coverage.EUROSTAT_DATASET} GEP, updated {entsoe_coverage.jsonstat_version(eurostat_path)}"
    if repo_coverage is not None and Path(repo_coverage).is_file():
        repo = pd.read_csv(repo_coverage)[["Area", "Technology", "Year", "coverage"]].rename(
            columns={"coverage": "coverage_repository"})
        out = out.merge(repo, on=["Area", "Technology", "Year"], how="left")
    else:
        out["coverage_repository"] = ""
    out["coverage_repository"] = out["coverage_repository"].fillna("")
    return out


def run_annual(args: argparse.Namespace) -> None:
    scan = pd.read_csv(args.scan)
    factors = read_factor_set(args.factor_set, range(args.years[0], args.years[1] + 1))
    merged = scan.merge(factors, on=["Area", "Technology", "Year", "Month"], validate="one_to_one")
    # step 19: an invalid month carries the fallback (or 1.0) in the files, not the calculated factor,
    # so it is compared with the series only through factor_calculated_median
    is_measured = merged["status"].isin([factor_history.STATUS_OBSERVED, factor_history.STATUS_FEW_OBSERVATIONS,
                                         factor_history.STATUS_COMBINED_OBSERVATION])
    merged["published_over_series"] = (merged["factor"] / merged["factor_recomputed"]).where(is_measured)
    merged["factor_calculated"] = merged["factor_recomputed"].where(
        is_measured | (merged["status"] == factor_history.STATUS_INVALID_OBSERVATION))

    keys = ["Area", "Technology", "Year"]
    annual = merged.groupby(keys, sort=False).agg(
        modelled_asbuilt_mwh=("modelled_asbuilt_mwh", "sum"),
        modelled_2025_mwh=("modelled_2025_mwh", "sum"),
        entsoe_mwh=("entsoe_mwh", "sum"),
        hours=("hours", "sum"),
        entsoe_hours=("entsoe_hours_above_1mw", "sum"),
        factor_month_median=("factor", "median"),
        factor_month_min=("factor", "min"),
        factor_month_max=("factor", "max"),
        published_over_series_factor=("published_over_series", "median"),
        factor_calculated_median=("factor_calculated", "median"),
    ).reset_index()
    for status in factor_history.ALL_STATUSES:
        counts = merged[merged["status"] == status].groupby(keys).size().rename(f"months_{status}")
        annual = annual.merge(counts, on=keys, how="left")
        annual[f"months_{status}"] = annual[f"months_{status}"].fillna(0).astype(int)

    annual = annual.merge(asbuilt_capacity_table(), on=keys, how="left")
    annual = annual.merge(tso_capacity_table(args.tso_capacity), on=keys, how="left")
    eurostat = args.eurostat or entsoe_coverage.latest_snapshot(DEFAULT_EUROSTAT_ROOT)
    if eurostat is None:
        raise FileNotFoundError(f"no Eurostat nrg_bal_peh snapshot under {DEFAULT_EUROSTAT_ROOT} (--eurostat)")
    annual = annual.merge(coverage_columns(scan, Path(eurostat), args.coverage_repository), on=keys, how="left")
    for c in ("coverage", "coverage_repository", "eurostat_country", "eurostat_version"):
        annual[c] = annual[c].fillna("")

    annual["entsoe_mwh"] = annual["entsoe_mwh"].where(annual["Year"] >= 2015)
    annual["factor_annual"] = annual["entsoe_mwh"] / annual["modelled_asbuilt_mwh"].where(annual["modelled_asbuilt_mwh"] > 0)
    capacity_hours = (annual["asbuilt_capacity_mw"] * annual["hours"]).where(annual["asbuilt_capacity_mw"] > 0)
    annual["modelled_cf"] = annual["modelled_asbuilt_mwh"] / capacity_hours
    annual["entsoe_cf_on_modelled_capacity"] = annual["entsoe_mwh"] / capacity_hours
    annual["entsoe_cf_tso"] = annual["entsoe_mwh"] / (annual["entsoe_installed_mw"] * annual["hours"]).where(
        annual["entsoe_installed_mw"] > 0
    )
    annual["entsoe_hour_share"] = annual["entsoe_hours"] / annual["hours"]

    annual = annual.sort_values(keys).reset_index(drop=True)
    previous = annual.groupby(["Area", "Technology"])["factor_annual"].shift(1)
    ratio = annual["factor_annual"] / previous
    annual["factor_step"] = np.maximum(ratio, 1.0 / ratio.where(ratio > 0))
    annual["flags"] = annual.apply(flag_row, axis=1)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    annual.to_csv(args.out, index=False)
    print(f"Wrote {len(annual)} rows to {args.out}; flagged: {(annual['flags'] != '').sum()}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    scan = sub.add_parser("scan")
    scan.add_argument("--series-root", type=Path, required=True)
    scan.add_argument("--out", type=Path, required=True)
    scan.add_argument("--workers", type=int, default=4)
    scan.add_argument("--years", type=int, nargs=2, default=(YEARS[0], YEARS[-1]), metavar=("FIRST", "LAST"))
    scan.add_argument("--allow-unadjusted", action="store_true",
                      help="scan series without the step-26 adjustment (validation; not for a release)")
    scan.set_defaults(func=run_scan)

    annual = sub.add_parser("annual")
    annual.add_argument("--scan", type=Path, required=True)
    annual.add_argument("--factor-set", type=Path, required=True)
    annual.add_argument("--tso-capacity", type=Path, default=None)
    annual.add_argument("--out", type=Path, required=True)
    annual.add_argument("--years", type=int, nargs=2, default=(YEARS[0], YEARS[-1]), metavar=("FIRST", "LAST"))
    annual.add_argument("--eurostat", type=Path, default=None,
                        help="Eurostat nrg_bal_peh GEP snapshot (default: the newest under "
                             f"{DEFAULT_EUROSTAT_ROOT}/eurostat/nrg_bal_peh)")
    annual.add_argument("--coverage-repository", type=Path, default=REPO_COVERAGE,
                        help="the repository's coverage table, compared row by row (flag "
                             "coverage_differs_from_repository)")
    annual.set_defaults(func=run_annual)

    capacity = sub.add_parser("capacity", help="as-built capacity per area, technology and year only (no weather, "
                                               "no ENTSO-E): asbuilt_capacity_table")
    capacity.add_argument("--out", type=Path, required=True)
    capacity.set_defaults(func=run_capacity)

    args = parser.parse_args()
    args.func(args)


def run_capacity(args: argparse.Namespace) -> None:
    table = asbuilt_capacity_table()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(args.out, index=False, lineterminator="\n")
    print(f"Wrote {len(table)} rows to {args.out}", flush=True)


if __name__ == "__main__":
    main()
