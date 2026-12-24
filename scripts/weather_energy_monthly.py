#!/usr/bin/env python3
# coding: utf-8

#-----------Run commands----------------#
# python -u scripts/weather_energy_monthly.py --year 2014 --month 02 --n-jobs-pv 2
# for m in $(seq -w 1 12); do python -u scripts/weather_energy_monthly.py --year 2025 --month "$m" --n-jobs-pv 2; done

# nohup bash -lc 'for m in $(seq -w 1 12); do python -u scripts/weather_energy_monthly.py --year 2024 --month "$m" --n-jobs-pv 2; done' > run_2024.log 2>&1 &
# disown
# set -e; for m in $(seq -w 1 12); do python -u scripts/weather_energy_monthly.py --year 2024 --month "$m" --n-jobs-pv 2; done

# Multiple years (descending):
# for y in $(seq 2024 -1 1995); do for m in $(seq -w 1 12); do python -u scripts/weather_energy_monthly.py --year "$y" --month "$m" --n-jobs-pv 2; done; done
# nohup bash -lc 'set -e; for y in $(seq 2024 -1 1995); do for m in $(seq -w 1 12); do python -u scripts/weather_energy_monthly.py --year "$y" --month "$m" --n-jobs-pv 2; done; done' > run_2025_2014.log 2>&1 &
#---------------------------------------#

from __future__ import annotations

import os
os.environ["HDF5_USE_FILE_LOCKING"] = "FALSE"

import gc
import tempfile
from dataclasses import dataclass
from tqdm import tqdm
from pathlib import Path
from typing import Tuple
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import xarray as xr
import rasterio
from joblib import Parallel, delayed
from scipy.spatial import cKDTree
import sys  

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
if "functions" in sys.modules:
    del sys.modules["functions"]

import functions
import config
import factor_history
import bidding_zones
import fleet_sources
import official_tables
import provenance
import pv_distributed
import pv_regional_scaling
import pv_rooftop
import wind_farms
import wind_fleet
import wind_model
import wind_regional_scaling
import wind_turbines

MONTHS = [
    ("01", "jan"), ("02", "feb"), ("03", "mar"), ("04", "apr"),
    ("05", "may"), ("06", "jun"), ("07", "jul"), ("08", "aug"),
    ("09", "sep"), ("10", "oct"), ("11", "nov"), ("12", "dec"),
]

countries_tracker = [
    "Austria", "Albania", "Bosnia and Herzegovina", "Belgium", "Bulgaria",
    "Switzerland", "Cyprus", "Czech Republic", "Germany",
    "Denmark", "Denmark", "Estonia", "Spain",
    "Finland", "France", "United Kingdom", "Georgia", "Greece", "Croatia", "Hungary",
    "Ireland", "Italy",
    "Lithuania", "Luxembourg", "Latvia", "Moldova",
    "Montenegro", "North Macedonia", "Netherlands",
    "Norway", "Norway", "Norway", "Norway", "Norway", "Poland", "Portugal",
    "Romania", "Serbia", "Sweden", "Sweden", "Sweden", "Sweden",
    "Slovenia", "Slovakia", "Kosovo", "Ukraine", "Åland Islands"
]

countries_codes = [
    "Austria (AT)", "Albania (AL)", "Bosnia and Herz. (BA)", "Belgium (BE)", "Bulgaria (BG)",
    "Switzerland (CH)", "Cyprus (CY)", "Czech Republic (CZ)", "Germany (DE)",
    "DK1", "DK2", "Estonia (EE)", "Spain (ES)",
    "Finland (FI)", "France (FR)", "United Kingdom (UK)", "Georgia (GE)", "Greece (GR)", "Croatia (HR)", "Hungary (HU)",
    "Ireland (IE)", "Italy (IT)",
    "Lithuania (LT)", "Luxembourg (LU)", "Latvia (LV)", "Moldova (MD)",
    "Montenegro (ME)", "North Macedonia (MK)", "Netherlands (NL)",
    "NO1", "NO2", "NO3", "NO4", "NO5", "Poland (PL)", "Portugal (PT)",
    "Romania (RO)", "Serbia (RS)", "SE1", "SE2", "SE3", "SE4",
    "Slovenia (SI)", "Slovakia (SK)", "Kosovo (XK)", "Ukraine (UA)", "Åland Islands (ÅL)",
]

ZONES = ["NO1", "NO2", "NO3", "NO4", "NO5", "DK1", "DK2", "SE1", "SE2", "SE3", "SE4"]
LOCATION_COLS_PV = ["City", "State/Province", "Local area (taluk, county)", "Subregion", "Region", "Project Name"]
LOCATION_COLS_WIND = ["City", "State/Province", "Local area (taluk, county)", "Subregion", "Region"]

POP_COUNTRY_TO_ISO3 = {
    "Austria": "aut",
    "Switzerland": "che",
    "Czech Republic": "cze",
    "Germany": "deu",
    "Denmark": "dnk",
    "Spain": "esp",
    "Finland": "fin",
    "France": "fra",
    "United Kingdom": "gbr",
    "Greece": "grc",
    "Hungary": "hun",
    "Italy": "ita",
    "Lithuania": "ltu",
    "Luxembourg": "lux",
    "Netherlands": "nld",
    "Poland": "pol",
    "Portugal": "prt",
    "Sweden": "swe",
    # step 5b: every other modelled PV country (WorldPop R2025A, scripts/fetch_worldpop.py), so a
    # country whose distributed PV now comes from its official total (Belgium, Bulgaria, ...) is
    # spread by population like the others, not over its farms
    "Albania": "alb",
    "Bosnia and Herzegovina": "bih",
    "Belgium": "bel",
    "Bulgaria": "bgr",
    "Cyprus": "cyp",
    "Estonia": "est",
    "Croatia": "hrv",
    "Ireland": "irl",
    "Latvia": "lva",
    "Moldova": "mda",
    "Montenegro": "mne",
    "North Macedonia": "mkd",
    "Norway": "nor",
    "Romania": "rou",
    "Serbia": "srb",
    "Slovenia": "svn",
    "Slovakia": "svk",
    "Kosovo": "xkx",
    "Ukraine": "ukr",
    # Åland Islands left out: WorldPop's ala raster has the global extent (17280 x 43200 cells, about 6 GB
    # read whole), and Åland has no distributed PV (constant_scale, no GEM distributed row).
}


def _read_tracker_csv(path: str) -> pd.DataFrame:
    for enc in ("utf-8", "latin1", "cp1252"):
        try:
            return pd.read_csv(path, sep=";", decimal=",", encoding=enc, low_memory=False)
        except UnicodeDecodeError:
            continue
    return pd.read_csv(
        path,
        sep=";",
        decimal=",",
        encoding="latin1",
        encoding_errors="replace",
        low_memory=False,
    )


def _installation_bucket(value: object) -> str:
    txt = str(value).strip().lower()
    if "offshore" in txt:
        return "offshore"
    return "onshore"


SERIES_NOTE = (
    "Uncalibrated series: correction factors are not applied to any variable in this file. "
    "Factors are published separately, are calibrated on the as-built fleet and do not transfer "
    "to the _2025 fleet."
)
DISTRIBUTED_PV_DESCRIPTION = (
    "Distributed PV power of the fixed 2025 fleet (non-geolocated component). "
    "pv_power_mw + pv_power_mw_distributed sums to the country-series pv_power_mw_2025."
)


BIDDING_ZONE_COL = "Bidding zone"
#grid cell a farm's power is written to in the published gridded output: its own cell (y_idx,
#x_idx), except rows of sources that may not be redistributed (fleet_sources.published_cells: the
#cell at the centre of their 0.25 degree box, where a box with fewer than
#config.PUBLISH_MIN_RESTRICTED_SITES of them in the published fleet is merged into the nearest box of
#the same country, zone and bucket that has enough; step 8; step 26: counted in sites,
#config.PUBLISH_RESTRICTED_UNIT). The power itself is modelled at the own cell. load_wind_tracker /
#load_pv_tracker set the published coordinates once for the whole table.
GRID_Y, GRID_X = "grid_y_idx", "grid_x_idx"


def add_grid_cells(df_country: pd.DataFrame, indexer, fleet_mask: np.ndarray | None = None) -> pd.DataFrame:
    """Set GRID_Y / GRID_X (in place; see above) after y_idx / x_idx, and return df_country.

    fleet_mask: the rows of the published (2025) fleet. Where the table has no published coordinates
    (fleet_sources.PUBLISH_LAT), they are computed here for these rows with that one state. Raises
    ValueError if a published cell would then hold 1 to k-1 restricted units (sites or rows,
    config.PUBLISH_RESTRICTED_UNIT) of the fleet."""
    restricted = fleet_sources.restricted_mask(df_country)
    df_country[GRID_Y] = df_country["y_idx"]
    df_country[GRID_X] = df_country["x_idx"]
    if restricted.any():
        if fleet_sources.PUBLISH_LAT not in df_country.columns:
            states = None if fleet_mask is None else [np.asarray(fleet_mask, dtype=bool)]
            fleet_sources.add_publish_coordinates(df_country, states=states, zone_col=BIDDING_ZONE_COL, verbose=False)
        unit = fleet_sources.publish_unit()
        if unit == "sites" and fleet_sources.PUBLISH_SITE not in df_country.columns:
            df_country[fleet_sources.PUBLISH_SITE] = fleet_sources.restricted_sites(df_country)
        lat, lon = fleet_sources.published_coordinates(df_country)
        gy, gx = indexer.map_points(lat[restricted], lon[restricted])
        df_country.loc[restricted, GRID_Y] = gy
        df_country.loc[restricted, GRID_X] = gx
        k = fleet_sources.publish_min_rows()
        counts = fleet_sources.restricted_cell_counts(df_country, GRID_Y, GRID_X, fleet_mask)
        thin = counts[(counts > 0) & (counts < k)]
        if len(thin):
            raise ValueError(f"{len(thin)} published grid cells would hold fewer than {k} restricted {unit} "
                             f"(e.g. cell {thin.index[0]}: {int(thin.iloc[0])})")
    return df_country


def _zones_from_place_names(df_country: pd.DataFrame, country: str, location_cols: list[str]) -> pd.Series:
    """Fallback zone from place names; the first zone whose names match wins."""
    zone = pd.Series(None, index=df_country.index, dtype=object)
    for code in bidding_zones.COUNTRY_ZONES[country]:
        names = functions.get_bidding_zone_mapping(code)
        match = pd.Series(False, index=df_country.index)
        for col in location_cols:
            if col in df_country.columns:
                match |= df_country[col].isin(names)
        zone[match & zone.isna()] = code
    return zone


def add_bidding_zones(df: pd.DataFrame, location_cols: list[str]) -> pd.DataFrame:
    """Add BIDDING_ZONE_COL to a tracker table, in place, and return it.

    Norwegian and Swedish rows get their zone from Latitude and Longitude (bidding_zones).
    Rows without valid coordinates fall back to place names in location_cols. Rows of other
    countries get None. Compute this once per tracker table; _filter_to_area reads it.
    """
    zone = pd.Series(None, index=df.index, dtype=object)
    for country in bidding_zones.COUNTRY_ZONES:
        rows = df["Country/Area"] == country
        if not rows.any():
            continue
        sub = df[rows]
        lat = pd.to_numeric(sub["Latitude"], errors="coerce").to_numpy(dtype=float)
        lon = pd.to_numeric(sub["Longitude"], errors="coerce").to_numpy(dtype=float)
        labels = sub["Project Name"].astype(str).to_numpy() if "Project Name" in sub.columns else None
        coord_zone = pd.Series(bidding_zones.assign_zones(lat, lon, country, labels=labels), index=sub.index)
        no_coords = coord_zone.isna()
        if no_coords.any():
            by_name = _zones_from_place_names(sub[no_coords], country, location_cols)
            coord_zone[no_coords] = by_name
            mw = pd.to_numeric(sub.loc[no_coords, "Capacity (MW)"], errors="coerce").fillna(0.0).sum()
            print(
                f"Warning: {int(no_coords.sum())} {country} rows ({mw:.1f} MW) have no valid coordinates; "
                f"bidding zone taken from place names, {int(by_name.isna().sum())} of them match no zone.",
                flush=True,
            )
        zone[rows] = coord_zone
    df[BIDDING_ZONE_COL] = zone
    return df


def _filter_to_area(df_country: pd.DataFrame, area_code: str, location_cols: list[str]) -> pd.DataFrame:
    """Reduce a country's tracker rows to one bidding zone. Other areas pass through.

    NO, SE and DK zones use BIDDING_ZONE_COL (from the polygons; step 8 for DK, which was split at
    longitude 10.9 E before). If the table does not have it (add_bidding_zones was not called), it
    is computed here for these rows.
    """
    if area_code not in ZONES:
        return df_country
    if BIDDING_ZONE_COL not in df_country.columns:
        df_country = add_bidding_zones(df_country.copy(), location_cols)
    return df_country[df_country[BIDDING_ZONE_COL] == area_code].copy()


def load_wind_tracker(
    exclusions_path: str | Path | None = None,
    corrections_path: str | Path | None = None,
    verbose: bool = True,
    sources: dict[str, str] | None = None,
    loaders: dict | None = None,
    gem: pd.DataFrame | None = None,
    history: dict[str, bool] | None = None,
    official: pd.DataFrame | None = None,
    wind_scaling: dict[str, dict] | None = None,
    wind_placement: dict[str, dict] | None = None,
    cells: dict[str, pd.DataFrame] | None = None,
    additions_path: str | Path | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The wind farm table (fleet_sources standard table) with bidding zones, as (kept, excluded).

    GEM's two wind tracker tables are concatenated and standardized. The correction list
    (config.WIND_FLEET_CORRECTIONS_CSV by default) fills missing start years and fixes statuses,
    and the rows in the exclusion list (config.WIND_FLEET_EXCLUSIONS_CSV by default) are split
    off; they belong to no fleet. Both lists name GEM rows, so they apply to GEM before any
    source replaces it (a GEM supplement then sees the corrected rows, and never an excluded
    one). Then, for each country in sources (config.WIND_FLEET_SOURCES by default) with a source
    other than GEM, its GEM rows of the installation types that source covers are replaced by the
    source's rows (fleet_sources.apply_fleet_sources; loaders defaults to
    fleet_sources.WIND_LOADERS), and bidding zones are added to the kept and the excluded rows.
    With GEM for every country, indices are those of the concatenated tables. verbose prints one
    line per applied correction and per replaced country. gem: the raw GEM table (for tests).
    history: country -> synthetic retired farms on/off (default config.WIND_SYNTHETIC_HISTORY;
    {} gives the register fleets alone); official: the official table they are fitted to.
    wind_scaling: country -> regional wind scaling entry (default config.WIND_REGIONAL_SCALING;
    {} gives the farm list alone): the onshore capacity missing from the farm list is appended
    as CERFRES estimate rows at existing farms (wind_regional_scaling.apply), after the source
    replacement and before the bidding zones.
    wind_placement: country -> placement entry (default config.WIND_PLACEMENT; {} gives step 6's
    placement): undated real farms get imputed starts first, the estimate rows go to real farms with
    a cap per farm and the rest to grid points (farm_placement.py); cells: country -> grid cells
    (default population_cells).
    additions_path: the register additions (default config.WIND_FLEET_ADDITIONS_CSV; "" for none):
    farms an openly licensed register lists and GEM lacks, appended after the source replacement and
    before the regional scaling (append_additions; step 7b).
    """
    if gem is None:
        gem = pd.concat(
            [_read_tracker_csv(config.WIND_TRACKER_CSV), _read_tracker_csv(config.WIND_TRACKER_BELOW_CSV)],
            ignore_index=True,
        )
    df = fleet_sources.standardize(gem, fleet_sources.WIND, source=fleet_sources.gem_source_label(config.WIND_TRACKER_CSV))
    corr_path = config.WIND_FLEET_CORRECTIONS_CSV if corrections_path is None else corrections_path
    df, _ = wind_fleet.apply_corrections(df, wind_fleet.read_corrections(corr_path), verbose=verbose)
    excl_path = config.WIND_FLEET_EXCLUSIONS_CSV if exclusions_path is None else exclusions_path
    gem_kept, excluded = wind_fleet.apply_exclusions(df, wind_fleet.read_exclusions(excl_path))
    sources = config.WIND_FLEET_SOURCES if sources is None else sources
    df = fleet_sources.apply_fleet_sources(
        gem_kept, sources, fleet_sources.WIND, loaders,
        verbose=verbose, history=history, official=official,
    )
    add_path = getattr(config, "WIND_FLEET_ADDITIONS_CSV", None) if additions_path is None else additions_path
    if add_path:
        df = append_additions(df, wind_fleet.read_additions(add_path), sources, verbose=verbose)
    scaling = official_tables.config_entries(config.WIND_REGIONAL_SCALING) if wind_scaling is None else wind_scaling
    if scaling:
        if official is None:
            official = official_tables.read_wind()
        placement = config.WIND_PLACEMENT if wind_placement is None else wind_placement
        placement = {c: e for c, e in placement.items() if c in scaling}
        if cells is None:
            cells = placement_cells(placement)
        df = wind_regional_scaling.apply(df, official, scaling, country_area_codes(), verbose=verbose,
                                         placement=placement, cells=cells)
    if df is not gem_kept:  # a fresh RangeIndex: keep the excluded rows' labels apart from it (wind_fleet_qa)
        excluded = excluded.set_axis(pd.RangeIndex(len(df), len(df) + len(excluded)))
    df = add_bidding_zones(df, LOCATION_COLS_WIND)
    if fleet_sources.restricted_mask(df).any():  # the published grid holds the fixed 2025 fleet
        fleet_sources.add_publish_coordinates(df, states=[wind_fleet.in_fleet_2025(df)], zone_col=BIDDING_ZONE_COL,
                                              verbose=verbose)
    return df, add_bidding_zones(excluded, LOCATION_COLS_WIND)


def append_additions(df: pd.DataFrame, additions: pd.DataFrame, sources: dict[str, str] | None,
                     verbose: bool = True) -> pd.DataFrame:
    """df with the register additions (wind_fleet.read_additions) appended as standard rows and a
    fresh RangeIndex; df unchanged (same object) without additions. A country whose farm list is a
    national source (sources) takes none: its register is the farm list (ValueError)."""
    if additions is None or additions.empty:
        return df
    replaced = sorted(set(additions["Country"]) & {c for c, s in (sources or {}).items() if s != fleet_sources.GEM})
    if replaced:
        raise ValueError(f"register additions for countries whose farm list is a national source: {replaced}")
    rows = fleet_sources.standardize(wind_fleet.addition_rows(additions), fleet_sources.WIND, numeric=True)
    out = pd.concat([df, rows], ignore_index=True)
    fleet_sources.check_unique_ids(out, "wind fleet with register additions")
    if verbose:
        for (country, src), g in rows.groupby(["Country/Area", "Source"]):
            print(f"Wind register additions {country}: {len(g)} farms, {g['Capacity (MW)'].sum():.1f} MW ({src})",
                  flush=True)
    return out


def area_labels(df: pd.DataFrame, location_cols: list[str]) -> pd.Series:
    """Area code (countries_codes) of each tracker row, as _filter_to_area assigns it; None if none."""
    area = pd.Series(None, index=df.index, dtype=object)
    for country, code in zip(countries_tracker, countries_codes):
        rows = df[df["Country/Area"] == country]
        if len(rows):
            area[_filter_to_area(rows, code, location_cols).index] = code
    return area


def wind_fleet_qa(kept: pd.DataFrame, excluded: pd.DataFrame) -> pd.DataFrame:
    """Wind rows of the modelled countries that the pipeline drops from the 2025 fleet, with reasons.

    See wind_fleet.qa_table. Only countries that have wind modelled (functions.WIND_COUNTRIES)
    are listed.
    """
    countries = {c for c in countries_tracker if functions.operating_farms(c, "wind")}
    both = pd.concat([kept, excluded.drop(columns="Exclusion reason")])
    return wind_fleet.qa_table(kept, excluded, area=area_labels(both, LOCATION_COLS_WIND), countries=countries)


_CELLS_CACHE: dict[tuple, pd.DataFrame | None] = {}


def population_cells(country: str, deg: float = 0.25, pop_dir: str | Path | None = None) -> pd.DataFrame | None:
    """The country's populated cells of deg degrees (farm_placement.CELL_COLUMNS: cell, the
    population-weighted centroid, population) from its WorldPop 2026 raster, the raster the
    distributed-PV grid uses (config.SOLAR_POPULATION_DIR, PV_POPULATION_DISTRIBUTION_DIR); None
    where the country has none. Read once per country and cell size."""
    import farm_placement

    pop_dir = Path(pop_dir or os.environ.get("PV_POPULATION_DISTRIBUTION_DIR", str(config.SOLAR_POPULATION_DIR)))
    key = (country, float(deg), str(pop_dir))
    if key in _CELLS_CACHE:
        return _CELLS_CACHE[key]
    iso3 = POP_COUNTRY_TO_ISO3.get(country)
    files = sorted(pop_dir.glob(f"{iso3}_pop_2026_*_v1.tif")) if iso3 and pop_dir.is_dir() else []
    out = None
    if files:
        with rasterio.open(files[0]) as src:
            data = np.asarray(src.read(1, masked=True).filled(0.0), dtype=np.float64)
            r, c = np.where(np.isfinite(data) & (data > 0.0))
            lon, lat = rasterio.transform.xy(src.transform, r, c, offset="center")
            out = farm_placement.aggregate_cells(np.asarray(lat), np.asarray(lon), data[r, c], deg)
        del data
    else:
        print(f"population_cells: no WorldPop raster for {country} in {pop_dir}; grid points from the farms",
              flush=True)
    _CELLS_CACHE[key] = out
    return out


def placement_cells(placement: dict[str, dict]) -> dict[str, pd.DataFrame]:
    """Country -> population_cells for the countries of a placement config (WIND_PLACEMENT,
    PV_PLACEMENT), at their grid_deg."""
    import farm_placement

    out = {}
    for country, entry in placement.items():
        spec = farm_placement.spec_from_config(country, entry)
        cells = population_cells(country, spec.grid_deg)
        if cells is not None:
            out[country] = cells
    return out


def country_area_codes() -> dict[str, str]:
    """Tracker country -> code in the official tables ("Germany (DE)" -> DE; DK, NO, SE added)."""
    import re
    codes = {}
    for country, label in zip(countries_tracker, countries_codes):
        m = re.search(r"\(([^)]+)\)$", label)
        if m:
            codes[country] = m.group(1)
    codes.update({"Denmark": "DK", "Norway": "NO", "Sweden": "SE"})  # zones only in the pipeline
    return codes


def load_pv_tracker(
    sources: dict[str, str] | None = None, loaders: dict | None = None, verbose: bool = True,
    gem: pd.DataFrame | None = None, drop_tz: bool | None = None, targets: pd.DataFrame | None = None,
    tz_scaling: dict[str, str] | None = None, official_shape: bool | None = None,
    official: pd.DataFrame | None = None, pv_placement: dict[str, dict] | None = None,
    cells: dict[str, pd.DataFrame] | None = None,
) -> pd.DataFrame:
    """The utility PV farm table (fleet_sources standard PV table) with bidding zones.

    GEM's solar tracker, standardized; each country in sources (config.PV_FLEET_SOURCES by
    default) with a source other than GEM gets that source's rows instead of GEM's. gem: the raw
    GEM table (for tests).

    drop_tz (default config.PV_DROP_TZ): drop GEM's rows with a TransitionZero ID and scale the
    remaining rows of each country that lost some (pv_regional_scaling.apply): to the regional
    targets (targets, default config.PV_REGIONAL_TARGETS_CSV) where a country has them, else
    like for like (one factor per country that restores the 2025 utility capacity of the TZ
    rows). The factors are in df.attrs["pv_scaling"] (pv_regional_scaling.get_scaling); Capacity
    (MW) is unchanged. tz_scaling overrides config.PV_TZ_SCALING. With drop_tz False the table is
    as before.

    official_shape (default config.PV_TZ_OFFICIAL_SHAPE): like-for-like countries with m above
    config.PV_TZ_SHAPE_MIN_M and an "official_residual" distributed method take their timing from
    the official total (pv_regional_scaling.apply, shape); official: the official PV table
    (default official_tables.pv_csv(): the full table, else the filtered one with a warning).

    pv_placement (default config.PV_PLACEMENT; {} gives step 6's placement): the scaled countries
    it covers (by name, or the "*" entry, step 11) bring in their undated farms first (imputed
    starts), cap the multiplier per farm and put the rest on grid points weighted by population
    (pv_regional_scaling.scale_country_placed); cells: country -> grid cells, or a callable
    (country, grid_deg) (default population_cells, read on first use).
    """
    if gem is None:
        gem = _read_tracker_csv(config.SOLAR_TRACKER_CSV)
    df = fleet_sources.standardize(gem, fleet_sources.PV, source=fleet_sources.gem_source_label(config.SOLAR_TRACKER_CSV))
    df = fleet_sources.apply_fleet_sources(
        df, config.PV_FLEET_SOURCES if sources is None else sources, fleet_sources.PV, loaders, verbose=verbose
    )
    if (config.PV_DROP_TZ if drop_tz is None else drop_tz) and pv_regional_scaling.is_tz(df).any():
        if targets is None:
            targets = pv_regional_scaling.read_targets(config.PV_REGIONAL_TARGETS_CSV)
        scaling_override = config.PV_TZ_SCALING if tz_scaling is None else tz_scaling
        shape = None
        if config.PV_TZ_OFFICIAL_SHAPE if official_shape is None else official_shape:
            shape = official_shape_series(official)
        placement = config.PV_PLACEMENT if pv_placement is None else pv_placement
        if cells is None:   # read on first use: the "*" entry covers countries only apply knows
            cells = population_cells
        # step 14: under the CSP model the solar-thermal rows stay out of the scaling (multiplier 1)
        df = pv_regional_scaling.apply(df, targets, pv_statuses, override=scaling_override, verbose=verbose,
                                       shape=shape, shape_min_m=config.PV_TZ_SHAPE_MIN_M,
                                       timing=config.PV_TZ_TIMING, placement=placement, cells=cells,
                                       hold=pv_distributed.csp_mask)
    scaling = pv_regional_scaling.get_scaling(df)
    df = add_bidding_zones(df, LOCATION_COLS_PV)
    if fleet_sources.restricted_mask(df).any():  # the published grid holds the PV 2025 fleet
        in25 = np.zeros(len(df), dtype=bool)
        for c in df["Country/Area"].dropna().unique():
            rows = (df["Country/Area"] == c).to_numpy()
            in25[rows] = wind_fleet.in_pv_fleet_2025(df[rows], pv_statuses(c))
        fleet_sources.add_publish_coordinates(df, states=[in25], zone_col=BIDDING_ZONE_COL, verbose=verbose)
    if scaling is not None:
        df.attrs[pv_regional_scaling.ATTR] = scaling
    return df


def load_distributed_pv_tracker(
    sources: dict[str, str] | None = None, loaders: dict | None = None, verbose: bool = True,
    gem: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """GEM's distributed-PV tracker; a country whose PV source (config.PV_FLEET_SOURCES by
    default) gives distributed rows gets those instead (fleet_sources.apply_distributed_sources:
    MaStR for Germany, with commissioning and end dates). gem: the raw table (for tests)."""
    if gem is None:
        gem = _read_tracker_csv(config.SOLAR_TRACKER_DISTRIBUTED_CSV)
    return fleet_sources.apply_distributed_sources(
        gem, config.PV_FLEET_SOURCES if sources is None else sources, loaders, verbose=verbose
    )


_OFFICIAL_PV_CACHE: dict[str, pd.DataFrame] = {}


def official_pv_table(path: str | Path | None = None) -> pd.DataFrame:
    """The official PV table (official_tables.pv_csv(): the full table outside git, else the
    filtered one in data/ with a warning), read once per path."""
    key = str(official_tables.pv_csv() if path is None else path)
    if key not in _OFFICIAL_PV_CACHE:
        _OFFICIAL_PV_CACHE[key] = wind_fleet.read_official(key)
    return _OFFICIAL_PV_CACHE[key]


def official_shape_series(official: pd.DataFrame | None = None, methods: dict | None = None,
                          series: dict | None = None, timing: dict | None = None) -> dict[str, pd.DataFrame]:
    """Country -> official year-end PV totals (pv_distributed.official_year_ends) for the countries
    whose official series is usable (method "official_residual", or forced by config.PV_TZ_TIMING):
    the shape of the like-for-like timing option (pv_regional_scaling.apply)."""
    official = official_pv_table() if official is None else official
    methods = config.PV_DISTRIBUTED_METHOD if methods is None else methods
    series = official_tables.config_entries(config.PV_DISTRIBUTED_SERIES) if series is None else series
    timing = config.PV_TZ_TIMING if timing is None else timing
    codes = country_area_codes()
    out = {}
    for country in set(methods) | set(timing):
        usable = methods.get(country) == pv_distributed.RESIDUAL or timing.get(country) == pv_regional_scaling.SHAPE
        if not usable or country not in codes:
            continue
        spec = series.get(country) or {}
        ye = pv_distributed.official_year_ends(official, codes[country], spec.get("sources"))
        if spec.get("per_year_basis"):   # step 8: each value in its own AC/DC basis, as the residual reads it
            ye = pv_distributed.to_rating(ye, spec.get("rating", pv_distributed.MWAC))
        if len(ye):
            out[country] = ye
    return out


# Distributed-PV model (pv_distributed) per pair of farm tables, built on first use with config's
# methods and the official PV table; set_distributed_model replaces it (tests, QA before/after).
_DIST_MODELS: list = []


def set_distributed_model(df_main: pd.DataFrame, df_distributed: pd.DataFrame, model) -> None:
    import weakref

    _DIST_MODELS[:] = [e for e in _DIST_MODELS if e[0]() is not None and e[1]() is not None
                       and not (e[0]() is df_main and e[1]() is df_distributed)]
    _DIST_MODELS.append((weakref.ref(df_main), weakref.ref(df_distributed), model))


def build_distributed_model(df_main: pd.DataFrame, df_distributed: pd.DataFrame, methods: dict | None = None,
                            official: pd.DataFrame | None = None, series: dict | None = None,
                            pre_tz: bool | None = None, verbose: bool = False):
    """pv_distributed.build with config's defaults (PV_DISTRIBUTED_METHOD, PV_DISTRIBUTED_SERIES,
    PV_CONSTANT_SCALE_PRE_TZ; the official PV table and the series' sources from official_tables)."""
    return pv_distributed.build(
        df_main, df_distributed,
        official_pv_table() if official is None else official,
        pv_statuses, country_area_codes(),
        config.PV_DISTRIBUTED_METHOD if methods is None else methods,
        official_tables.config_entries(config.PV_DISTRIBUTED_SERIES) if series is None else series,
        pre_tz=config.PV_CONSTANT_SCALE_PRE_TZ if pre_tz is None else pre_tz,
        distributed_2025=lambda c: distributed_2025_mw(df_distributed, c),
        verbose=verbose,
    )


def distributed_model(df_main: pd.DataFrame, df_distributed: pd.DataFrame):
    """The pv_distributed.DistributedModel of these two tables (built once, then cached)."""
    for ref_main, ref_dist, model in _DIST_MODELS:
        if ref_main() is df_main and ref_dist() is df_distributed:
            return model
    model = build_distributed_model(df_main, df_distributed)
    set_distributed_model(df_main, df_distributed, model)
    return model


def distributed_fraction(df_main: pd.DataFrame, df_distributed: pd.DataFrame, country: str, year: int,
                         month: int, capacity_scale: float) -> float | None:
    """f such that the as-built series = utility as-built + the 2025 utility series x f, or None
    for a country whose distributed PV grows with the utility fleet (utility x capacity_scale).
    official_residual: D(t) / U25 (pv_distributed). dated_register: (scale - 1) x the month's
    distributed MW over December 2025's (distributed_ratio)."""
    model = distributed_model(df_main, df_distributed)
    res = model.residuals.get(country)
    if res is not None:
        return res.fraction(year, month)
    ratio = distributed_ratio(df_distributed, country, year, month)
    if ratio is None:
        return None
    return (capacity_scale - 1.0) * ratio


def asbuilt_pv_with_fraction(asbuilt, fleet_2025, capacity_scale: float, fraction: float | None):
    """As-built PV including distributed PV (power or capacity): asbuilt x capacity_scale where
    fraction is None (distributed grows with the utility fleet), else asbuilt + fleet_2025 x
    fraction (distributed_fraction)."""
    if fraction is None:
        return asbuilt * capacity_scale
    return asbuilt + fleet_2025 * fraction


def pv_statuses(country: str) -> tuple[str, ...]:
    """PV statuses that count without an end for a country (empty: PV not modelled)."""
    return tuple(functions.operating_farms(country, "solar"))


def pv_fleet_2025_mask(df: pd.DataFrame, country: str) -> np.ndarray:
    """Rows of the fixed 2025 PV fleet (wind_fleet.in_pv_fleet_2025)."""
    return wind_fleet.in_pv_fleet_2025(df, pv_statuses(country))


def select_pv_fleet(
    df_main: pd.DataFrame,
    df_distributed: pd.DataFrame,
    country: str,
    area_code: str,
) -> tuple[pd.DataFrame, float]:
    """Return an area's geo-located PV farms and its distributed capacity scale.

    The farms are every row that is in operation at some time (wind_fleet.ever_in_operation:
    a counted status and a start), plus the undated operating rows of the 2025 fleet; callers
    pick a fleet with pv_fleet_2025_mask or wind_fleet.in_operation. The scale is computed from
    the 2025 fleet only: the _2025 country series equal the farm sum times this scale, and the
    scale depends only on the trackers. The as-built series use it through
    asbuilt_pv_with_distributed (with the month's distributed capacity where the distributed
    table is dated). A country without a row in the distributed tracker gets a scale of 1.
    Rows scaled for the TZ removal (pv_regional_scaling) count with their 2025 multiplier.

    Step 5b (distributed_model, config.PV_DISTRIBUTED_METHOD): an "official_residual" country's
    scale is 1 + D25 / U25 in MWac-equivalent (pv_distributed; the same in each of its zones, so
    zones share D by their 2025 utility); a "constant_scale" country scaled like for like after the
    TZ drop takes its scale from the utility before the drop (config.PV_CONSTANT_SCALE_PRE_TZ).
    """
    df_country_all = df_main[df_main["Country/Area"] == country].copy()
    df_country = _filter_to_area(df_country_all.copy(), area_code, LOCATION_COLS_PV)
    if len(df_country) == 0:
        return df_country, 1.0

    statuses = pv_statuses(country)

    def candidates(df: pd.DataFrame) -> pd.DataFrame:
        keep = wind_fleet.ever_in_operation(df, statuses) | wind_fleet.in_pv_fleet_2025(df, statuses)
        return df[keep].copy()

    df_country_all = candidates(df_country_all)
    df_country = candidates(df_country)

    distributed_capacity = distributed_2025_mw(df_distributed, country)

    df_country_all["Latitude"] = pd.to_numeric(df_country_all["Latitude"], errors="coerce")
    df_country_all["Longitude"] = pd.to_numeric(df_country_all["Longitude"], errors="coerce")
    df_country_all = df_country_all.dropna(subset=["Latitude", "Longitude"])

    df_country["Latitude"] = pd.to_numeric(df_country["Latitude"], errors="coerce")
    df_country["Longitude"] = pd.to_numeric(df_country["Longitude"], errors="coerce")
    df_country = df_country.dropna(subset=["Latitude", "Longitude"])

    if len(df_country) == 0:
        return df_country, 1.0

    capacity_scale = 1.0
    fleet_area = df_country[pv_fleet_2025_mask(df_country, country)]
    fleet_country = df_country_all[pv_fleet_2025_mask(df_country_all, country)]
    # Effective 2025 capacity: rows scaled for the TZ removal count with their 2025 multiplier.
    scaling = pv_regional_scaling.get_scaling(df_main)
    total_capacity = float((pd.to_numeric(fleet_area["Capacity (MW)"], errors="coerce").fillna(0.0)
                            * pv_regional_scaling.multiplier_2025(fleet_area, scaling)).sum())
    total_capacity_country = float((pd.to_numeric(fleet_country["Capacity (MW)"], errors="coerce").fillna(0.0)
                                    * pv_regional_scaling.multiplier_2025(fleet_country, scaling)).sum())

    distributed_capacity_effective = float(distributed_capacity)
    if area_code in ZONES and total_capacity_country > 0 and distributed_capacity > 0:
        distributed_capacity_effective = float(distributed_capacity * (total_capacity / total_capacity_country))

    model = distributed_model(df_main, df_distributed)
    res = model.residuals.get(country)
    if res is not None:
        return df_country, (res.scale_2025 if total_capacity > 0 else 1.0)
    if country in model.pre_tz_scale and total_capacity > 0:
        return df_country, float(model.pre_tz_scale[country])

    if total_capacity > 0 and distributed_capacity_effective > 0:
        capacity_scale = float((total_capacity + distributed_capacity_effective) / total_capacity)
    elif total_capacity <= 0 and distributed_capacity > 0:
        print(
            f"No geo-located PV farms found for {country}, but distributed capacity exists. "
            "Skipping capacity scaling.",
            flush=True,
        )
    return df_country, capacity_scale


def distributed_2025_mw(df_distributed: pd.DataFrame, country: str) -> float:
    """The country's distributed PV in the PV 2025 fleet (wind_fleet.in_pv_fleet_2025): GEM's
    undated rows by status, as before; dated rows (a register's, e.g. MaStR) where in operation
    in December 2025, including rows retired later. This total sets the capacity scale."""
    rows = df_distributed[df_distributed["Country/Area"] == country]
    if "Status" in rows.columns:
        rows = rows[wind_fleet.in_pv_fleet_2025(rows, pv_statuses(country))]
    return float(pd.to_numeric(rows.get("Capacity (MW)", pd.Series(dtype=float)), errors="coerce").fillna(0.0).sum())


def dated_distributed_rows(df_distributed: pd.DataFrame, country: str) -> pd.DataFrame | None:
    """The country's distributed rows if they form a dated table (every row has a Start date,
    e.g. MaStR's rows per commissioning month), else None (GEM's single undated value)."""
    rows = df_distributed[df_distributed["Country/Area"] == country]
    if rows.empty or "Start date" not in rows.columns:
        return None
    if pd.to_datetime(rows["Start date"], errors="coerce").isna().any():
        return None
    return rows


def distributed_mw(df_distributed: pd.DataFrame, country: str, year: int, month: int | None = None,
                   day=None) -> float | None:
    """Distributed PV in operation (wind_fleet.in_operation in the month, or operating_on the day)
    from a dated distributed table; None for a country without one."""
    rows = dated_distributed_rows(df_distributed, country)
    if rows is None:
        return None
    statuses = pv_statuses(country)
    active = (wind_fleet.operating_on(rows, day, statuses) if day is not None
              else wind_fleet.in_operation(rows, year, month, statuses))
    return float(pd.to_numeric(rows["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy()[active].sum())


def distributed_ratio(df_distributed: pd.DataFrame, country: str, year: int, month: int | None = None,
                      day=None) -> float | None:
    """Distributed PV in operation in the month (or on the day) over the 2025 fleet's distributed
    PV (distributed_2025_mw), from a dated distributed table; None for a country without one (or
    with no distributed PV in 2025)."""
    now = distributed_mw(df_distributed, country, year, month, day)
    if now is None:
        return None
    ref = distributed_2025_mw(df_distributed, country)
    return now / ref if ref > 0 else None


def asbuilt_pv_with_distributed(asbuilt, fleet_2025, capacity_scale: float, ratio: float | None):
    """As-built PV including distributed PV, as power (MW series) or capacity (MW).

    Without a dated distributed table (ratio None), distributed PV grows with the as-built
    utility fleet: asbuilt x capacity_scale (the method of v1.2.0). With one, the distributed
    part is that of the fixed 2025 fleet, fleet_2025 x (capacity_scale - 1), times the month's
    distributed capacity over 2025's (ratio): the capacity is the register's for the month, and
    the profile per MW is the 2025 distributed series' (the one the grid spreads by population).
    In capacity terms (asbuilt and fleet_2025 the utility MW) this is utility + the month's
    distributed MW (times the area's share in a zone).
    """
    if ratio is None:
        return asbuilt * capacity_scale
    return asbuilt + fleet_2025 * (capacity_scale - 1.0) * ratio


def population_profile() -> bool:
    """True where distributed PV takes the population profile (config.PV_DISTRIBUTED_PROFILE,
    pv_rooftop); False for the utility fleet's profile of v1.2.0 to step 13."""
    profile = getattr(config, "PV_DISTRIBUTED_PROFILE", pv_rooftop.UTILITY)
    if profile not in pv_rooftop.PROFILES:
        raise ValueError(f"config.PV_DISTRIBUTED_PROFILE = {profile!r}: use one of {pv_rooftop.PROFILES}")
    return profile == pv_rooftop.POPULATION


ZONE_SHARE_DEG = 0.05
_ZONE_SHARES: dict[str, dict[str, float] | None] = {}


def distributed_zone_share(country: str, area_code: str) -> float | None:
    """The area's share of its country's distributed PV under the population profile: 1 for an
    area that is a whole country; for a zone (DK, NO, SE) its share of the country's population
    (WorldPop 2026 at ZONE_SHARE_DEG degrees, pv_rooftop.zone_shares). None under the utility
    profile, or where the country has no population raster (the zones then share by utility PV)."""
    if not population_profile():
        return None
    if area_code not in ZONES:
        return 1.0
    if country not in _ZONE_SHARES:
        cells = population_cells(country, ZONE_SHARE_DEG)
        _ZONE_SHARES[country] = None if cells is None or not len(cells) else pv_rooftop.zone_shares(
            country, cells["Latitude"].to_numpy(), cells["Longitude"].to_numpy(), cells["population"].to_numpy())
    shares = _ZONE_SHARES[country]
    return None if shares is None else float(shares.get(area_code, 0.0))


def distributed_area_ac(df_main: pd.DataFrame, df_distributed: pd.DataFrame, country: str,
                        df_area: pd.DataFrame, capacity_scale: float, year: int, month: int,
                        share: float | None = None, scaling=None) -> tuple[float, float]:
    """The area's distributed PV in MWac-equivalent, (as built in the month, December 2025 fleet).

    df_area, capacity_scale: select_pv_fleet's output. An official-residual country with a share
    (distributed_zone_share: the population profile): the country's D(t) and D25 times the share,
    so an area without utility PV (Kosovo, Moldova, NO3-NO5) gets its distributed PV too. Otherwise
    as the utility profile has it (asbuilt_pv_with_fraction): D25 = U25 x (scale - 1), and D(t) =
    U25 x distributed_fraction, or the month's utility x (scale - 1) where that is None; U in
    MWac-eq with the TZ-scaling multipliers, as the power model's farm sum."""
    model = distributed_model(df_main, df_distributed)
    res = model.residuals.get(country)
    if res is not None and share is not None:
        return float(res.distributed_on(pd.Timestamp(year=int(year), month=int(month), day=1))) * share, res.d25 * share
    if df_area is None or not len(df_area):
        return 0.0, 0.0
    if scaling is None:
        scaling = pv_regional_scaling.get_scaling(df_main)
    cap = pd.to_numeric(df_area["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    cap_ac = cap * pv_regional_scaling.rating_factor(df_area["Capacity Rating"], pv_regional_scaling.MWAC)
    statuses = pv_statuses(country)
    in25 = wind_fleet.in_pv_fleet_2025(df_area, statuses)
    u25 = float((cap_ac * pv_regional_scaling.multiplier_2025(df_area, scaling))[in25].sum())
    d25 = u25 * (capacity_scale - 1.0)
    frac = distributed_fraction(df_main, df_distributed, country, year, month, capacity_scale)
    if frac is not None:
        return u25 * frac, d25
    on = wind_fleet.in_operation(df_area, int(year), int(month), statuses)
    u = float((cap_ac * pv_regional_scaling.multiplier(df_area, int(year), int(month), scaling))[on].sum())
    return u * (capacity_scale - 1.0), d25


def distributed_pv_residual(fleet_total_mw: np.ndarray, farm_total_mw: np.ndarray) -> np.ndarray:
    """Distributed PV of the fixed 2025 fleet: fleet total minus the geo-located farms.

    Both inputs must describe the same fleet. Using the as-built total here would subtract the
    2025 farms from an earlier, smaller fleet.
    """
    return np.maximum(fleet_total_mw - farm_total_mw, 0.0)


@dataclass(frozen=True)
class MonthSpec:
    year: str
    month_number: str   # "01"
    month_name: str     # "jan"

    @property
    def prod_year(self) -> int:
        return int(self.year)


class GridIndexer:
    """
    Robust KDTree indexer handling longitude wrapping (0-360 vs -180-180).
    Builds a tree with 3 copies of the grid (L-360, L, L+360) to ensure
    Euclidean nearest neighbor works correctly across the dateline/seam.
    """
    def __init__(self, lat2d: np.ndarray, lon2d: np.ndarray):
        self.shape = lat2d.shape
        self.n_points = lat2d.size
        
        lon_norm = lon2d.ravel() % 360.0
        lat_flat = lat2d.ravel()
        
        p_main = np.column_stack((lat_flat, lon_norm))
        p_left = np.column_stack((lat_flat, lon_norm - 360.0))
        p_right = np.column_stack((lat_flat, lon_norm + 360.0))
        
        self.tree = cKDTree(np.vstack((p_main, p_left, p_right)))

    def map_points(self, lat: np.ndarray, lon: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        #normalize query longitude to 0-360
        lon_q = lon % 360.0
        pts = np.column_stack((lat, lon_q))
        
        _, idx = self.tree.query(pts, k=1)
        
        idx_orig = idx % self.n_points
        y, x = np.unravel_index(idx_orig, self.shape)
        return y.astype(int), x.astype(int)


class ActualGenerationLoader:
    def __init__(self, timezone_mapping: dict, area_code_map: dict):
        self.tzmap = timezone_mapping
        self.acmap = area_code_map

    def load_month_file(self, year: str, month_number: str) -> pd.DataFrame:
        return pd.read_csv(
            config.ACTUAL_GENERATION_DIR / year /
            f"{year}_{month_number}_AggregatedGenerationPerType_16.1.B_C_r3.csv",
            sep="\t",
        )

    def _index_to_local_tz(self, df_area: pd.DataFrame, tz: str) -> pd.DataFrame:
        if "DateTime(UTC)" in df_area.columns:
            ts = pd.to_datetime(df_area["DateTime(UTC)"]).dt.tz_localize("UTC").dt.tz_convert(tz)
            df_area = df_area.copy()
            df_area.index = ts
            return df_area

        if "MTU" in df_area.columns:
            naive = pd.to_datetime(df_area["MTU"].str.split(" - ").str[0], format="%d.%m.%Y %H:%M")
            df_area = df_area.copy()
            df_area.index = naive.dt.tz_localize(tz, nonexistent="shift_forward", ambiguous="NaT")
            return df_area[df_area.index.notna()]

        raise ValueError("Actual generation file format not recognized (missing DateTime(UTC) and MTU).")

    def _get_data_for_area(self, actual_file: pd.DataFrame, area_code_in: str, col_name: str) -> pd.Series:
        tz = self.tzmap.get(area_code_in, "Europe/Copenhagen")
        
        target_eic_codes = self.acmap.get(area_code_in, [])
        
        if not target_eic_codes:
            if area_code_in.startswith("10Y"):
                target_eic_codes = [area_code_in]
            else:
                mask = actual_file["AreaDisplayName"] == area_code_in
        else:
            mask = actual_file["AreaCode"].isin(target_eic_codes)

        df_subset = actual_file[mask].copy()
        
        if df_subset.empty:
            return pd.Series(dtype=float)

        df_subset = self._index_to_local_tz(df_subset, tz)
        
        if col_name == "Solar":
            prod_mask = df_subset["ProductionType"] == "Solar"  
        elif col_name == "Wind":
            prod_mask = df_subset["ProductionType"].isin(["Wind Onshore", "Wind Offshore"])
        else:
            return pd.Series(dtype=float)

        final_subset = df_subset[prod_mask].copy()
        
        s = pd.to_numeric(final_subset["ActualGenerationOutput[MW]"], errors="coerce").fillna(0)
        return s.groupby(level=0).sum().resample("h").mean()

    def solar_series_mw(self, actual_file: pd.DataFrame, area_code: str) -> pd.Series:
        return self._get_data_for_area(actual_file, area_code, "Solar")

    def wind_series_mw(self, actual_file: pd.DataFrame, area_code: str) -> pd.Series:
        return self._get_data_for_area(actual_file, area_code, "Wind")

#CERRA single-level forecasts start every SOLAR_INIT_HOURS hours (00, 06, 12, 18 UTC) and are
#accumulated from the start; leads 1-6 h give the valid hours 01-06, 07-12, 13-18, 19-00.
SOLAR_INIT_HOURS = 6


def deaccumulate_by_init(acc: np.ndarray, times, init_hours: int = SOLAR_INIT_HOURS) -> np.ndarray:
    """Hourly amounts (time first) from accumulations since the forecast start (step 13).

    The lead of a valid time is ((hour - 1) mod init_hours) + 1, its start valid time - lead. Within
    one forecast: lead 1 is the raw value (accumulated over its first hour), each later lead the
    difference to the previous lead. Until step 13 the difference to the previous valid time was taken
    everywhere, so at lead 1 (07, 13, 19 UTC, and 01 of every day but the first) the previous
    forecast's lead 6 was subtracted, and the raw value was kept only where that difference was
    negative. Missing steps: where the previous lead of the same forecast is missing, the difference
    to the latest earlier lead present is spread evenly over the hours between (the raw value over
    its lead when no earlier lead is present). Negative values are set to 0. The input's float type is
    kept (a month of the domain in float32 is 3.4 GB)."""
    acc = np.asarray(acc)
    if not np.issubdtype(acc.dtype, np.floating):
        acc = acc.astype(np.float64)
    t = pd.to_datetime(np.asarray(times))
    hours = np.asarray(t.hour, dtype=np.int64)
    lead = ((hours - 1) % init_hours) + 1
    init = (t - pd.to_timedelta(lead, unit="h")).asi8
    out = np.empty_like(acc)
    pos = {}
    for i in range(len(t)):
        key = init[i]
        prev = pos.get(key)
        if prev is None:
            out[i] = acc[i] / lead[i]
        else:
            out[i] = (acc[i] - acc[prev]) / (lead[i] - lead[prev])
        pos[key] = i if prev is None or lead[i] > lead[prev] else prev
    np.maximum(out, 0.0, out=out)
    return out


class PVCalculator:
    def __init__(self, n_jobs: int = 8):
        self.n_jobs = n_jobs
        self.df_main = load_pv_tracker()
        self.df_distributed = load_distributed_pv_tracker()
        # Per-row, per-month multipliers for the countries scaled after the TZ removal (None if none).
        self.pv_scaling = pv_regional_scaling.get_scaling(self.df_main)

    @staticmethod
    def _deaccumulate_robust(da: xr.DataArray, times=None) -> np.ndarray:
        """Hourly amounts from CERRA's accumulations (step 13; deaccumulate_by_init)."""
        if times is None:
            times = da[da.dims[0]].values
        return deaccumulate_by_init(np.asarray(da.values), times)

    def open_weather(self, ms: MonthSpec) -> xr.Dataset:
        fn1 = config.CERRA_SINGLE_LEVEL_DIR / ms.year / f"reanalysis-cerra-single-levels-{ms.month_name}-{ms.year}-time1.nc"
        fn2 = config.CERRA_SINGLE_LEVEL_DIR / ms.year / f"reanalysis-cerra-single-levels-{ms.month_name}-{ms.year}-time2.nc"
        fn3 = config.CERRA_SINGLE_LEVEL_DIR / ms.year / f"reanalysis-cerra-single-levels-{ms.month_name}-{ms.year}-time3.nc"
        fn4 = config.CERRA_SINGLE_LEVEL_DIR / ms.year / f"reanalysis-cerra-single-levels-{ms.month_name}-{ms.year}-time4.nc"

        ds_list = [xr.open_dataset(f, engine="h5netcdf") for f in (fn1, fn2, fn3, fn4)]
        raw = xr.concat(ds_list, dim="valid_time").sortby("valid_time")
        raw = raw.sel(valid_time=~raw.get_index("valid_time").duplicated()).rename({"valid_time": "time"})
        for d in ds_list:
            d.close()

        combined = xr.Dataset(
            data_vars={
                "irradiance": (("time", "y", "x"), self._deaccumulate_robust(raw["ssrd"], raw["time"].values) / 3600),
                "wind_speed": raw["si10"],
                "temperature": raw["t2m"],
                "albedo": raw["al"],
            }
        ).assign_coords(
            latitude=(("y", "x"), raw["latitude"].values),
            longitude=(("y", "x"), raw["longitude"].values),
        ).sortby("time")

        combined.load()
        raw.close()
        return combined

    def country_timeseries(
        self,
        ms: MonthSpec,
        xrds: xr.Dataset,
        indexer: GridIndexer,
        actual_loader: ActualGenerationLoader,
        actual_file: pd.DataFrame,
        country: str,
        area_code: str,
        return_farm_data: bool = True,
        fallback_factor: float | None = None,
        force_factor: bool = False,
        rooftop: "tuple[pv_rooftop.AreaRooftop, np.ndarray] | None" = None,
    ):
        """rooftop: (the area's pv_rooftop.AreaRooftop, its box profiles from rooftop_profiles) for
        the population profile (config.PV_DISTRIBUTED_PROFILE); None: the utility fleet's profile."""
        df_country, capacity_scale = select_pv_fleet(self.df_main, self.df_distributed, country, area_code)

        T = xrds.sizes["time"]
        empty_ret = (np.zeros(T, dtype=np.float64), np.zeros(T, dtype=np.float64), 0.0)

        if len(df_country) == 0 and rooftop is None:
            return (*empty_ret, pd.DataFrame(), []) if return_farm_data else empty_ret

        solar_actual = actual_loader.solar_series_mw(actual_file, area_code)
        use_fallback = force_factor or solar_actual.sum() <= 1.0

        if use_fallback and fallback_factor is None:
            print(f"No actual production data for {country} (PV). Using correction factor = 1.0.", flush=True)
            fallback_factor = 1.0

        if len(df_country) == 0:
            # population profile: an area without utility PV can still have distributed PV
            mw_2025 = np.zeros(T, dtype=np.float64)
            return self._with_distributed(ms, xrds, country, area_code, df_country, capacity_scale, mw_2025,
                                          mw_2025.copy(), rooftop, use_fallback, fallback_factor,
                                          solar_actual, return_farm_data, [])

        lat = df_country["Latitude"].to_numpy()
        lon = df_country["Longitude"].to_numpy()
        y_idx, x_idx = indexer.map_points(lat, lon)

        df_country['y_idx'] = y_idx
        df_country['x_idx'] = x_idx
        add_grid_cells(df_country, indexer, wind_fleet.in_pv_fleet_2025(df_country, pv_statuses(country)))

        # As-built: in operation in this month (wind_fleet.in_operation). The fixed 2025 fleet:
        # in operation in December 2025, plus undated operating farms. estimate_power_final's
        # status check is skipped: these masks decide which rows count (a retired farm counts
        # before its end), and the status does not enter the power model.
        statuses = pv_statuses(country)
        asbuilt_mask = wind_fleet.in_operation(df_country, ms.prod_year, int(ms.month_number), statuses)
        fleet_2025_mask = wind_fleet.in_pv_fleet_2025(df_country, statuses)
        rows_to_model = np.flatnonzero(asbuilt_mask | fleet_2025_mask)
        # Countries whose TZ rows were dropped: the remaining rows' output is scaled to the
        # regional (or national) target of the month, or of December 2025 for the 2025 fleet
        # (pv_regional_scaling). 1 elsewhere. The power model gets the GEM capacity.
        scaling = getattr(self, "pv_scaling", None)
        mult_asbuilt = pv_regional_scaling.multiplier(df_country, ms.prod_year, int(ms.month_number), scaling)
        mult_2025 = pv_regional_scaling.multiplier_2025(df_country, scaling)

        solar_thermal_csp = solar_thermal_model() == SOLAR_THERMAL_CSP
        tracking_max_lat = getattr(config, "PV_TRACKING_MAX_LAT", None)

        def compute_farm(i: int):
            row = df_country.iloc[i]
            if solar_thermal_csp and is_solar_thermal(row["Technology Type"]):
                # step 14 option: GEM's solar-thermal rows with the CSP model (same time axis and label)
                ts = functions.estimate_csp_power_final(
                    lat=float(row["Latitude"]), lon=float(row["Longitude"]),
                    capacity_mw=float(row["Capacity (MW)"]) * float(pv_regional_scaling.rating_factor(
                        pd.Series([row["Capacity Rating"]]), pv_regional_scaling.MWAC)[0]),
                    xrds=xrds, y_idx=int(y_idx[i]), x_idx=int(x_idx[i]), Spatial_interpolation=True,
                    min_irr=10, twilight_zenith_limit=80, smoothing_window_hours=3,
                    min_irr_rule=min_irr_rule(), collector=csp_collector(row.get("GEM phase ID")))
                return None if ts is None else (i, np.asarray(ts.values, dtype=np.float64))
            ts = functions.estimate_power_final(
                country=country,
                lat=float(row["Latitude"]),
                lon=float(row["Longitude"]),
                status=row["Status"],
                capacity_mw=row["Capacity (MW)"],
                capacity_rating=row["Capacity Rating"],
                tech_type=row["Technology Type"],
                xrds=xrds,
                y_idx=int(y_idx[i]),
                x_idx=int(x_idx[i]),
                Spatial_interpolation=True,
                min_irr=10,
                twilight_zenith_limit=80,
                smoothing_window_hours=3,
                performance_ratio=0.9,
                start_year=row["Start year"],
                prod_year=ms.prod_year,
                enforce_start_year=False,
                mounting_type="default",
                ignore_status_check=True,
                min_irr_rule=min_irr_rule(),
                tracking_max_lat=tracking_max_lat,
            )
            if ts is None:
                return None
            return (i, np.asarray(ts.values, dtype=np.float64))

        farms = Parallel(n_jobs=self.n_jobs, backend="threading", verbose=0)(
            delayed(compute_farm)(int(i)) for i in tqdm(rows_to_model, desc=f"Estimating solar power for {country}", unit="farm")
        )

        watts_2025 = np.zeros(T, dtype=np.float64)
        watts_asbuilt = np.zeros(T, dtype=np.float64)
        farm_results = []

        for r in farms:
            if r is None:
                continue
            i, ts_w = r

            if asbuilt_mask[i]:
                watts_asbuilt += ts_w * mult_asbuilt[i]
            # The grid files hold the 2025 fleet, so only its rows go to farm_results.
            if fleet_2025_mask[i]:
                ts_2025 = ts_w * mult_2025[i] if mult_2025[i] != 1.0 else ts_w
                watts_2025 += ts_2025
                if return_farm_data:
                    farm_results.append((i, ts_2025))

        mw_2025 = watts_2025 / 1_000_000.0
        mw_asbuilt = watts_asbuilt / 1_000_000.0

        # per-row as-built power for the internal per-farm series (step 13 addendum)
        if getattr(self, "_month_rows", None) is not None:
            got = {i: ts_w for i, ts_w in (r for r in farms if r is not None)}
            idx = [int(i) for i in np.flatnonzero(asbuilt_mask) if int(i) in got]
            if idx:
                power = np.stack([got[i] * mult_asbuilt[i] / 1_000_000.0 for i in idx], axis=1)
                self._month_rows.append((area_code, df_country.iloc[idx], np.asarray(mult_asbuilt)[idx],
                                         power.astype(np.float32)))

        return self._with_distributed(ms, xrds, country, area_code, df_country, capacity_scale, mw_2025,
                                      mw_asbuilt, rooftop, use_fallback, fallback_factor,
                                      solar_actual, return_farm_data, farm_results)

    def _with_distributed(self, ms, xrds, country, area_code, df_country, capacity_scale, mw_2025,
                          mw_asbuilt, rooftop, use_fallback, fallback_factor, solar_actual,
                          return_farm_data, farm_results):
        """The area's series with distributed PV added, and its factor (country_timeseries)."""
        # Distributed PV: the 2025 series uses the December 2025 total (capacity_scale). The
        # as-built series uses the month's distributed capacity where the country has one (a
        # dated register table, Germany; or the official residual, pv_distributed), else grows
        # with the utility fleet (distributed_fraction, asbuilt_pv_with_fraction). The factor
        # below is computed from this as-built series. With the population profile (rooftop) the
        # same capacities (distributed_area_ac; zones by population) carry the population profile.
        if rooftop is not None:
            rt, P = rooftop
            p = rt.area_profile(P)
            d_as, d25 = distributed_area_ac(self.df_main, self.df_distributed, country, df_country, capacity_scale,
                                            ms.prod_year, int(ms.month_number),
                                            share=distributed_zone_share(country, area_code),
                                            scaling=getattr(self, "pv_scaling", None))
            mw_asbuilt_agg = mw_asbuilt + d_as * p
            mw_2025_agg = mw_2025 + d25 * p
        else:
            fraction = distributed_fraction(self.df_main, self.df_distributed, country, ms.prod_year,
                                            int(ms.month_number), capacity_scale)
            mw_asbuilt_agg = asbuilt_pv_with_fraction(mw_asbuilt, mw_2025, capacity_scale, fraction)
            mw_2025_agg = mw_2025 * capacity_scale
        if getattr(self, "_month_distributed", None) is not None:
            self._month_distributed[area_code] = np.asarray(mw_asbuilt_agg - mw_asbuilt, dtype=np.float32)

        if use_fallback:
            factor = float(fallback_factor)
        else:
            factor = self._factor_from_asbuilt(mw_asbuilt_agg, xrds["time"].values, solar_actual)

        shifted_index = pd.to_datetime(xrds["time"].values) - pd.Timedelta(hours=1)

        mw_asbuilt_series = pd.Series(mw_asbuilt_agg, index=shifted_index).astype(np.float64)
        mw_2025_series = pd.Series(mw_2025_agg, index=shifted_index).astype(np.float64)

        res = (
            mw_asbuilt_series.values,
            mw_2025_series.values,
            float(factor)
        )
        
        if return_farm_data:
            return (*res, df_country, farm_results)
        return res

    def start_month(self, farm_series: bool) -> None:
        """Collect the month's per-row as-built power (farm_series) and the areas' as-built
        distributed series (month_farm_series); released by release_month."""
        self._month_rows = [] if farm_series else None
        self._month_distributed = {} if farm_series else None

    def release_month(self) -> None:
        self._month_rows = self._month_distributed = None

    def month_farm_series(self) -> tuple[pd.DataFrame, np.ndarray, dict[str, np.ndarray]] | None:
        """The month's as-built utility PV per tracker row (rows in operation in the month, power x
        the TZ-scaling multiplier, MW, (time, row)), the rows' table, and area -> as-built
        distributed series; None if not collected (start_month)."""
        rows = getattr(self, "_month_rows", None)
        if rows is None:
            return None
        metas, powers = [], []
        for area, df, mult, power in rows:
            cap = pd.to_numeric(df["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy(float)
            def text(name):
                return (df[name].astype(str).where(df[name].notna(), "").to_numpy()
                        if name in df.columns else np.full(len(df), "", dtype=object))
            metas.append(pd.DataFrame({
                "id": text("GEM phase ID"), "location_id": text("GEM location ID"), "name": text("Project Name"),
                "country": df["Country/Area"].astype(str).to_numpy(), "area": area,
                "capacity_mw": cap, "capacity_rating": text("Capacity Rating"),
                "capacity_mw_ac_equivalent": cap * pv_regional_scaling.rating_factor(df["Capacity Rating"],
                                                                                     pv_regional_scaling.MWAC),
                "multiplier": np.asarray(mult, dtype=float),
                "technology": text("Technology Type"), "start_year": pd.to_numeric(df["Start year"], errors="coerce").to_numpy(float),
                "start_date": text("Start date"), "latitude": pd.to_numeric(df["Latitude"], errors="coerce").to_numpy(float),
                "longitude": pd.to_numeric(df["Longitude"], errors="coerce").to_numpy(float),
                "source": text("Source"), "source_id": text("Source ID")}))
            powers.append(power)
        dist = dict(getattr(self, "_month_distributed", None) or {})
        if not metas:
            return pd.DataFrame(), np.zeros((0, 0), dtype=np.float32), dist
        return pd.concat(metas, ignore_index=True), np.concatenate(powers, axis=1), dist

    def rooftop_profiles(self, ms: MonthSpec, xrds: xr.Dataset, indexer: "GridIndexer",
                         rt: pv_rooftop.AreaRooftop, country: str) -> np.ndarray:
        """(boxes, time): output in MW per MWac of the distributed-PV system (pv_rooftop: fixed, tilt
        config.PV_ROOFTOP_TILT_DEG (35 degrees, step 14; None: |lat| - 5), facing the equator,
        close-mount cell temperature; the farms' settings otherwise) at each box centroid."""
        T = xrds.sizes["time"]
        yb, xb = indexer.map_points(rt.box_lat, rt.box_lon)
        tilt = pv_rooftop.tilt()

        def one(b: int):
            ts = functions.estimate_power_final(
                country=country, lat=float(rt.box_lat[b]), lon=float(rt.box_lon[b]), status=None,
                capacity_mw=pv_rooftop.UNIT_MW, capacity_rating="MWac", tech_type=pv_rooftop.TECH_TYPE, xrds=xrds,
                y_idx=int(yb[b]), x_idx=int(xb[b]), Spatial_interpolation=True, min_irr=10,
                twilight_zenith_limit=80, smoothing_window_hours=3, performance_ratio=0.9,
                start_year=None, prod_year=ms.prod_year, enforce_start_year=False,
                mounting_type=pv_rooftop.MOUNTING, ignore_status_check=True, surface_tilt=tilt,
                min_irr_rule=min_irr_rule())
            return None if ts is None else np.asarray(ts.values, dtype=np.float64) / (1_000_000.0 * pv_rooftop.UNIT_MW)

        got = Parallel(n_jobs=self.n_jobs, backend="threading", verbose=0)(delayed(one)(b) for b in range(rt.n_boxes))
        P = np.zeros((rt.n_boxes, T), dtype=np.float64)
        failed = 0
        for b, r in enumerate(got):
            if r is None:
                failed += 1
            else:
                P[b] = r
        if failed:
            print(f"Warning: distributed-PV profile {rt.area}: {failed} of {rt.n_boxes} boxes failed (zero)", flush=True)
        return P

    @staticmethod
    def _factor_from_asbuilt(model_mw: np.ndarray, time_vals: np.ndarray, actual_mw: pd.Series) -> float:
        if float(np.nansum(model_mw)) <= 0:
            return 0.0
        calc = pd.Series(model_mw, index=pd.to_datetime(time_vals).tz_localize("UTC"))
        if actual_mw.index.tz is not None:
            calc.index = calc.index.tz_convert(actual_mw.index.tz)
        common = actual_mw.index.intersection(calc.index)
        if len(common) == 0:
            return 1.0
        return functions.get_correction_factor(calc.loc[common], actual_mw.loc[common])


def drop_zero_rows_without_coordinates(df_country: pd.DataFrame, area_code: str) -> pd.DataFrame:
    """The area's wind rows without rows of 0 MW that have no finite coordinates (they add no power,
    and the grid indexer cannot place them; step 10: Géorisques' "PYLONE TELECOM", 0 MW, France).
    Raises ValueError if a row without coordinates has capacity: that is a fleet error to fix."""
    lat = pd.to_numeric(df_country["Latitude"], errors="coerce").to_numpy(dtype=float)
    lon = pd.to_numeric(df_country["Longitude"], errors="coerce").to_numpy(dtype=float)
    missing = ~(np.isfinite(lat) & np.isfinite(lon))
    if not missing.any():
        return df_country
    cap = pd.to_numeric(df_country["Capacity (MW)"], errors="coerce").to_numpy(dtype=float)[missing]
    names = df_country.loc[missing, "Project Name"].astype(str).tolist() if "Project Name" in df_country else []
    if not np.all(cap == 0.0):
        raise ValueError(f"Wind {area_code}: {int(missing.sum())} rows without coordinates hold "
                         f"{np.nansum(cap):.1f} MW (or an unreadable capacity): {names[:5]}")
    print(f"Wind {area_code}: {int(missing.sum())} rows of 0 MW without coordinates left out: {names[:5]}", flush=True)
    return df_country[~missing].copy()


#data variables of the CERRA multi-level files that the wind model reads (wind_model.py: ws at the
#heightAboveGround levels); the coordinates come with them
WIND_WEATHER_VARIABLES = ("ws",)

#What the time coordinate of the output means (step 13; solar corrected in step 14). Every series
#and grid of a month file has the labels 01:00 of day 1 ... 00:00 of day 1 of the next month (UTC),
#the valid times of the CERRA single-level (solar) files. Solar: the value labelled t is the mean over
#the hour [t, t + 1 h). CERRA's radiation at valid time t is the mean over (t - 1 h, t], and
#functions.estimate_power_final shifts its result by one step (shift(-1)), so a label is the start of
#its hour, as ENTSO-E's; the hourly correlation with ENTSO-E is highest with no further shift (step
#14). Until step 14 this note said "valid time of the hourly accumulation", which was wrong; the data
#did not change. Wind: the instantaneous CERRA wind (and the power from it) at that
#valid time. The height-level files are forecasts from inits every 3 h at leads 3-5, so a month
#file runs from 03:00 of day 1 to 02:00 of the next month: hours 01:00 and 02:00 of day 1 are the
#last two steps of the previous month's file, and the month file's own last two steps belong to the
#next month (no hour is used twice or dropped). Until step 13 the wind values were written on the
#solar axis without this shift, so each one carried a label 2 h before its valid time.
#ENTSO-E's hourly values are labelled by the hour's beginning (16.1.B/C, resampled to "h"): the
#instantaneous wind at valid time t is compared with ENTSO-E's hour labelled t - 1 h (the hour
#ending at t), for the factors and the comparison plots (WIND_ENTSOE_OFFSET), as before step 13.
WIND_ENTSOE_OFFSET = pd.Timedelta(hours=1)
WIND_TIME_NOTE = (
    "time: label in UTC. Wind: instantaneous CERRA wind at the label time (height-level forecasts, leads 3-5 h); "
    "hours 01:00 and 02:00 of day 1 come from the previous month's height-level file (its last two steps). "
    "Solar: mean over the hour starting at the label, [t, t+1h) (CERRA's hourly radiation of the hour ending at "
    "t+1h, single-level forecasts, leads 1-6 h; the label is the hour's start, as ENTSO-E's)."
)
#step 14: the provenance note of the month files (provenance.py)
PROVENANCE_NOTE = ("cerfres_git_commit: the repository commit the code ran from (+changes: the working tree "
                   "differed from it); cerfres_snapshots: the register snapshots read; cerfres_settings: the main "
                   "model settings")

#step 14 options of the PV model (config.py)
SOLAR_THERMAL_PV, SOLAR_THERMAL_CSP = "pv", "csp"
SOLAR_THERMAL_MODELS = (SOLAR_THERMAL_PV, SOLAR_THERMAL_CSP)


def solar_thermal_model() -> str:
    """config.PV_SOLAR_THERMAL_MODEL: "csp" (step 14 default) or "pv" (the PV model, to step 13)."""
    m = getattr(config, "PV_SOLAR_THERMAL_MODEL", SOLAR_THERMAL_PV)
    if m not in SOLAR_THERMAL_MODELS:
        raise ValueError(f"config.PV_SOLAR_THERMAL_MODEL = {m!r}: use one of {SOLAR_THERMAL_MODELS}")
    return m


def solar_thermal_note() -> str:
    """What the solar variables hold of GEM's "Solar Thermal" rows (step 14), for the attributes."""
    if solar_thermal_model() == SOLAR_THERMAL_CSP:
        return ("Includes solar-thermal (CSP) plants, GEM's 'Solar Thermal' rows (almost all in Spain), modelled as "
                "DNI x cos(theta) / 900 W/m2 x capacity, capped at the capacity, with theta the angle of "
                "incidence on a parabolic trough with a horizontal north-south axis (no factor for the "
                "three power towers PS10, PS20 and Gemasolar); no thermal storage, so no output after "
                "sunset. They are not part of the official PV totals and are left out of the distributed "
                "residual.")
    return ("Includes solar-thermal (CSP) plants, GEM's 'Solar Thermal' rows (almost all in Spain), modelled with the PV "
            "model (config.PV_SOLAR_THERMAL_MODEL = 'pv').")


def tracking_note() -> str:
    """The mounting rule of the utility PV rows (step 14), for the attributes."""
    lim = getattr(config, "PV_TRACKING_MAX_LAT", None)
    where = "everywhere" if lim is None else f"only south of {float(lim):g} N (an assumption)"
    return ("Utility rows: single-axis trackers where the register says tracking, and farms of more than "
            f"{functions.TRACKING_MIN_MW:g} MW started from {functions.TRACKING_FROM_YEAR} {where}; "
            "the rest fixed-tilt.")


def csp_collector(gem_id) -> str:
    """The CSP collector of a solar-thermal row (step 15): a tower if config.CSP_TOWER_IDS names its
    GEM phase ID, else a north-south trough."""
    towers = {str(v) for v in getattr(config, "CSP_TOWER_IDS", ())}
    return functions.CSP_TOWER if str(gem_id).strip() in towers else functions.CSP_TROUGH_NS


def is_solar_thermal(technology) -> bool:
    """GEM's "Solar Thermal" technology (pv_distributed.is_solar_thermal)."""
    return bool(pv_distributed.is_solar_thermal(technology))


def min_irr_rule() -> str:
    """config.PV_MIN_IRR_RULE (functions.MIN_IRR_RULES; step 14 default "zero")."""
    rule = getattr(config, "PV_MIN_IRR_RULE", functions.MIN_IRR_ZERO)
    if rule not in functions.MIN_IRR_RULES:
        raise ValueError(f"config.PV_MIN_IRR_RULE = {rule!r}: use one of {functions.MIN_IRR_RULES}")
    return rule


def month_axis(ms: "MonthSpec") -> np.ndarray:
    """The output time axis of a month: hourly from 01:00 of day 1 to 00:00 of day 1 of the next month
    (the valid times of the CERRA single-level files)."""
    start = pd.Timestamp(int(ms.year), int(ms.month_number), 1, 1)
    end = (pd.Timestamp(int(ms.year), int(ms.month_number), 1) + pd.offsets.MonthBegin(1))
    return pd.date_range(start, end, freq="h").values.astype("datetime64[ns]")


def previous_month(ms: "MonthSpec") -> "MonthSpec":
    y, m = int(ms.year), int(ms.month_number)
    y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    mm = f"{m:02d}"
    return MonthSpec(str(y), mm, dict(MONTHS)[mm])


def wind_file(ms: "MonthSpec") -> Path:
    return config.CERRA_MULTI_LEVEL_DIR / ms.year / f"cerra_{ms.year}_multi_level_{ms.month_name}.nc"


class WindMonth:
    """A month of height-level wind on the output time axis (month_axis; WIND_TIME_NOTE): the month's
    file and the previous month's, opened lazily. Indexed like the xarray Dataset the wind model reads:
    "ws" is a wind_model.StitchedWind; "valid_time" (the output axis), "heightAboveGround",
    "latitude" and "longitude" come from the month's file. An hour that no file has (01:00 and 02:00
    of the first month of the archive, 1995-01) is filled from the nearest valid step (filled_times,
    time_attrs). Close it when done."""

    def __init__(self, path: Path, previous: Path | None, target: np.ndarray):
        self.files = [path, previous]
        own = xr.open_dataset(path, engine="h5netcdf")
        prev = xr.open_dataset(previous, engine="h5netcdf") if previous is not None and Path(previous).is_file() else None
        self._datasets = [d for d in (own, prev) if d is not None]
        if prev is not None and prev["ws"].shape[1:] != own["ws"].shape[1:]:
            raise ValueError(f"{previous}: grid {prev['ws'].shape[1:]} differs from {path}'s {own['ws'].shape[1:]}")
        self.ws = wind_model.StitchedWind([own[list(WIND_WEATHER_VARIABLES)]["ws"],
                                           None if prev is None else prev["ws"]], target)
        self.coords = xr.Dataset(coords={
            "valid_time": ("valid_time", np.asarray(target, dtype="datetime64[ns]")),
            "heightAboveGround": own["heightAboveGround"].values,
            "latitude": (("y", "x"), own["latitude"].values),
            "longitude": (("y", "x"), own["longitude"].values),
        })

    def __getitem__(self, key):
        return self.ws if key == "ws" else self.coords[key]

    @property
    def sizes(self):
        return self.coords.sizes

    def filled_times(self) -> list[tuple]:
        return self.ws.filled_times()

    def time_attrs(self) -> dict:
        filled = self.filled_times()
        out = {"wind_time": WIND_TIME_NOTE}
        if filled:
            out["wind_filled_hours"] = "; ".join(
                f"{pd.Timestamp(t):%Y-%m-%dT%H:%M} from {pd.Timestamp(s):%Y-%m-%dT%H:%M}" for t, s in filled)
            out["wind_filled_reason"] = ("no height-level file of the previous month: the hours before the first "
                                         "valid step are filled with the nearest valid step")
        return out

    def close(self):
        for d in self._datasets:
            d.close()


class WindCalculator:
    """The wind fleet and its power (wind_model.py).

    turbines: wind_model.REGISTER (each row's hub height and specific power, wind_turbines.py) or
    wind_model.START_YEAR (v1.3.0: turbine and hub height from the start year); default
    config.WIND_TURBINES. df / df_excluded: the fleet (default load_wind_tracker(); for tests).
    typical: the typical-value table (default config.WIND_TURBINE_TYPICAL_CSV). relations: the
    rating relations (default config.WIND_TURBINE_RELATIONS_CSV if the file exists; False for none,
    step 12's rule). wakes: wind_model.WAKES_JENSEN or WAKES_NONE (default config.WIND_WAKES); the
    farms are wind_farms.farm_groups of the whole fleet table, their turbine counts per fleet state
    (as built in the month; the fixed 2025 fleet) from wind_farms.farm_turbines."""

    def __init__(self, turbines: str | None = None, df: pd.DataFrame | None = None,
                 df_excluded: pd.DataFrame | None = None, typical: wind_turbines.TypicalTable | None = None,
                 verbose: bool = True, wakes: str | None = None, relations=None):
        if df is None:
            self.df, self.df_excluded = load_wind_tracker()
        else:
            self.df = df
            self.df_excluded = df.iloc[0:0] if df_excluded is None else df_excluded
        self.ref_startyear = int(pd.to_numeric(self.df["Start year"], errors="coerce").median())
        if verbose:
            self.fleet_qa = wind_fleet_qa(self.df, self.df_excluded)
            for line in wind_fleet.summary_lines(self.fleet_qa):
                print(line, flush=True)
        self.turbines = getattr(config, "WIND_TURBINES", wind_model.REGISTER) if turbines is None else turbines
        if self.turbines not in wind_model.TURBINE_MODES:
            raise ValueError(f"turbines must be one of {wind_model.TURBINE_MODES}, got {self.turbines!r}")
        self.curves = wind_model.CurveBank()
        self.wakes = getattr(config, "WIND_WAKES", wind_model.WAKES_NONE) if wakes is None else wakes
        if self.wakes not in wind_model.WAKE_MODES:
            raise ValueError(f"wakes must be one of {wind_model.WAKE_MODES}, got {self.wakes!r}")
        self.turbine_attrs: pd.DataFrame | None = None
        self.relations = None
        self.typical = None
        if self.turbines == wind_model.REGISTER:
            if typical is None:
                typical = wind_turbines.TypicalTable.read(config.WIND_TURBINE_TYPICAL_CSV)
            self.typical = typical
            if relations is None:
                path = getattr(config, "WIND_TURBINE_RELATIONS_CSV", None)
                relations = wind_turbines.RelationTable.read(path) if path and Path(path).is_file() else False
            self.relations = relations or None
            a = wind_turbines.attributes(self.df, self.ref_startyear, typical, self.relations)
            # kept apart from self.df: these values must not reach a published per-farm table
            self.turbine_attrs = pd.DataFrame({"hub": a.hub_m, "sp": a.specific_power, "hub_source": a.hub_source,
                                               "sp_source": a.sp_source}, index=self.df.index)
            if verbose:
                self._print_attribute_sources()
        self._month_key: tuple | None = None
        self._month_cols: pd.Series | None = None
        self._month_power: np.ndarray | None = None
        self._month_power_2025: np.ndarray | None = None
        self.farm: pd.Series | None = None
        self._row_turbines: np.ndarray | None = None
        self._n_2025: pd.Series | None = None
        if self.wakes == wind_model.WAKES_JENSEN:
            self.farm = wind_farms.farm_groups(self.df)
        if verbose:
            print(f"Wind turbines: {self.turbines}; wakes: {self.wakes}", flush=True)
            if self.farm is not None:
                print(f"Wind farms (wind_farms.farm_groups): {self.farm.nunique()} farms of {len(self.df)} rows",
                      flush=True)

    # ---- farms and their turbine counts (wakes)

    def farm_labels(self) -> pd.Series:
        """Farm label per row of self.df (wind_farms.farm_groups), built on first use."""
        if getattr(self, "farm", None) is None:
            self.farm = wind_farms.farm_groups(self.df)
        return self.farm

    def fallback_rated_mw(self) -> tuple[np.ndarray, str]:
        """The rating (MW) per row of self.df for rows whose register gives neither count nor rating,
        and where it comes from: the typical rating of the row's build-year class (the typical table's
        RATING_COL; step 13 addendum, turbine mode "register"), else the reference turbine's."""
        start = wind_turbines.model_start_year(self.df, self.ref_startyear)
        typical = getattr(self, "typical", None)
        if typical is not None:
            kw = typical.lookup_rating(wind_turbines.bucket(self.df["Installation Type"]), start)
            if kw is not None:
                return kw / 1000.0, "typical rating"
        names = wind_model.farm_set(start, self.df["Installation Type"].to_numpy(dtype=object),
                                    np.zeros(len(self.df)), wind_model.START_YEAR).turbine
        rated = {n: self.curves.rated_kw(n) / 1000.0 for n in set(names.tolist())}
        return np.array([rated[n] for n in names.tolist()]), "reference turbine"

    def row_turbines(self) -> np.ndarray:
        """Turbines per row of self.df (wind_farms.row_turbines; fallback_rated_mw where the register
        gives neither count nor rating)."""
        if getattr(self, "_row_turbines", None) is None:
            rated, _ = self.fallback_rated_mw()
            self._row_turbines = wind_farms.row_turbines(self.df, rated)
        return self._row_turbines

    def farm_turbines(self, ms: MonthSpec | None) -> pd.Series:
        """Turbines of each row's farm (labels of self.df): as built in the month ms, or in the fixed
        2025 fleet (ms None)."""
        if ms is None and getattr(self, "_n_2025", None) is not None:
            return self._n_2025
        counted = (wind_fleet.in_fleet_2025(self.df) if ms is None
                   else wind_fleet.in_operation(self.df, ms.prod_year, int(ms.month_number)))
        n = pd.Series(wind_farms.farm_turbines(self.df, self.farm_labels(), self.row_turbines(), counted),
                      index=self.df.index)
        if ms is None:
            self._n_2025 = n
        return n

    def _print_attribute_sources(self) -> None:
        modelled = self.df["Country/Area"].isin(set(countries_tracker)).to_numpy()
        cap = pd.to_numeric(self.df["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy()
        for col in ("hub_source", "sp_source"):
            s = pd.Series(cap[modelled]).groupby(self.turbine_attrs[col].to_numpy()[modelled]).sum()
            parts = ", ".join(f"{k} {v / 1000:.1f} GW" for k, v in s.items())
            print(f"Wind turbines ({'hub height' if col == 'hub_source' else 'specific power'}), "
                  f"modelled countries, rows of every status (announced projects included): {parts}", flush=True)

    def open_weather(self, ms: MonthSpec) -> WindMonth:
        """The month's multi-level wind on the output time axis (WindMonth: the month's file and the
        previous month's, opened lazily, step 13). The values are read once per month, at the farms'
        grid cells only (prepare_month; step 12). Close it when done."""
        prev = wind_file(previous_month(ms))
        return WindMonth(wind_file(ms), prev if prev.is_file() else None, month_axis(ms))

    # ---- the model

    def model_rows(self, ms: MonthSpec, df_rows: pd.DataFrame | None = None) -> pd.DataFrame:
        """The rows the month needs: of a modelled country (countries_tracker, functions.operating_farms),
        with coordinates, in operation in the month or in the fixed 2025 fleet."""
        df = self.df if df_rows is None else df_rows
        countries = [c for c in dict.fromkeys(countries_tracker) if functions.operating_farms(c, "wind")]
        sub = df[df["Country/Area"].isin(countries)]
        lat = pd.to_numeric(sub["Latitude"], errors="coerce").to_numpy(dtype=float)
        lon = pd.to_numeric(sub["Longitude"], errors="coerce").to_numpy(dtype=float)
        need = (wind_fleet.in_operation(sub, ms.prod_year, int(ms.month_number)) | wind_fleet.in_fleet_2025(sub))
        return sub[need & np.isfinite(lat) & np.isfinite(lon)]

    def farm_set(self, df_rows: pd.DataFrame) -> wind_model.FarmSet:
        """The wind model's description of the rows of df_rows (labels of self.df), without farms."""
        start = wind_turbines.model_start_year(df_rows, self.ref_startyear)
        cap = pd.to_numeric(df_rows["Capacity (MW)"], errors="coerce").to_numpy(dtype=float)
        itype = df_rows["Installation Type"].to_numpy(dtype=object)
        if self.turbines == wind_model.REGISTER:
            attrs = self.turbine_attrs.loc[df_rows.index]
            return wind_model.farm_set(start, itype, cap, wind_model.REGISTER, hub=attrs["hub"].to_numpy(float),
                                       specific_power=attrs["sp"].to_numpy(float))
        return wind_model.farm_set(start, itype, cap, wind_model.START_YEAR)

    def hub_speed(self, df_rows: pd.DataFrame, xrds, indexer: GridIndexer, farms=None) -> np.ndarray:
        """Hub-height wind (time, row) of the rows of df_rows in this month's weather."""
        lat = pd.to_numeric(df_rows["Latitude"], errors="coerce").to_numpy(dtype=float)
        lon = pd.to_numeric(df_rows["Longitude"], errors="coerce").to_numpy(dtype=float)
        y_idx, x_idx = indexer.map_points(lat, lon)
        farms = self.farm_set(df_rows) if farms is None else farms
        return wind_model.hub_speed(xrds["ws"], xrds["latitude"].values, xrds["longitude"].values,
                                    xrds["heightAboveGround"].values, y_idx, x_idx, lat, lon, farms)

    def farm_power(self, df_rows: pd.DataFrame, xrds, indexer: GridIndexer, n_farm: np.ndarray | None = None,
                   ws_hub: np.ndarray | None = None) -> np.ndarray:
        """Power (time, row) MW of the rows of df_rows (labels of self.df) in this month's weather.
        n_farm: the turbines of each row's farm (wakes; None or wakes "none": no wakes)."""
        farms = self.farm_set(df_rows)
        if ws_hub is None:
            ws_hub = self.hub_speed(df_rows, xrds, indexer, farms)
        if n_farm is not None and getattr(self, "wakes", wind_model.WAKES_NONE) == wind_model.WAKES_JENSEN:
            farms = farms.with_farm_turbines(n_farm, self.wakes)
        return wind_model.power(ws_hub, farms, self.curves)

    def prepare_month(self, ms: MonthSpec, xrds, indexer: GridIndexer) -> None:
        """Compute the power of every row the month needs (model_rows) at once: the weather is read
        once, at the farms' grid cells. country_timeseries then takes its rows from here. With wakes,
        the as-built power uses the farms' turbines in operation in the month, the 2025-fleet power
        those of the 2025 fleet."""
        rows = self.model_rows(ms)
        print(f"Wind: {len(rows)} rows for {ms.year}-{ms.month_number}, turbines {self.turbines}, "
              f"wakes {getattr(self, 'wakes', wind_model.WAKES_NONE)}", flush=True)
        T = xrds.sizes["valid_time"]
        if not len(rows):
            self._month_power = self._month_power_2025 = np.zeros((T, 0))
        elif getattr(self, "wakes", wind_model.WAKES_NONE) == wind_model.WAKES_JENSEN:
            ws_hub = self.hub_speed(rows, xrds, indexer)
            n_as = self.farm_turbines(ms).loc[rows.index].to_numpy()
            n_25 = self.farm_turbines(None).loc[rows.index].to_numpy()
            self._month_power = self.farm_power(rows, xrds, indexer, n_farm=n_as, ws_hub=ws_hub)
            self._month_power_2025 = (self._month_power if np.array_equal(n_as, n_25)
                                      else self.farm_power(rows, xrds, indexer, n_farm=n_25, ws_hub=ws_hub))
            del ws_hub
        else:
            self._month_power = self._month_power_2025 = self.farm_power(rows, xrds, indexer)
        self._month_cols = pd.Series(np.arange(len(rows)), index=rows.index)
        self._month_key = (ms.year, ms.month_number, id(xrds))

    def release_month(self) -> None:
        self._month_key = self._month_cols = self._month_power = self._month_power_2025 = None

    def _rows_power(self, ms: MonthSpec, xrds, indexer: GridIndexer, df_rows: pd.DataFrame,
                    fleet_2025: bool = False) -> np.ndarray:
        """Power (time, row) of df_rows: as built in the month, or (fleet_2025) with the farms of the
        fixed 2025 fleet (differs only with wakes)."""
        if (getattr(self, "_month_key", None) == (ms.year, ms.month_number, id(xrds))
                and df_rows.index.isin(self._month_cols.index).all()):
            m = self._month_power_2025 if fleet_2025 else self._month_power
            return m[:, self._month_cols.loc[df_rows.index].to_numpy()]
        if getattr(self, "wakes", wind_model.WAKES_NONE) != wind_model.WAKES_JENSEN:
            return self.farm_power(df_rows, xrds, indexer)
        n = self.farm_turbines(None if fleet_2025 else ms).loc[df_rows.index].to_numpy()
        return self.farm_power(df_rows, xrds, indexer, n_farm=n)

    def month_farm_series(self, ms: MonthSpec) -> tuple[pd.DataFrame, np.ndarray] | None:
        """The as-built power of the month per farm (wind_farms.farm_groups; task of step 13): a table
        with one row per farm with rows in operation in the month (farm, country, area, installation
        type, capacity, coordinates, sources and register ids) and the power (time, farm) MW. From
        prepare_month's values; None if the month is not prepared."""
        if getattr(self, "_month_cols", None) is None:
            return None
        rows = self.df.loc[self._month_cols.index]
        asb = np.asarray(wind_fleet.in_operation(rows, ms.prod_year, int(ms.month_number)), dtype=bool)
        if not asb.any():
            return pd.DataFrame(), np.zeros((self._month_power.shape[0], 0), dtype=np.float32)
        rows = rows[asb]
        cols = self._month_cols.loc[rows.index].to_numpy()
        farm = self.farm_labels().loc[rows.index].to_numpy()
        codes = dict(zip(countries_tracker, countries_codes))
        zone = rows[BIDDING_ZONE_COL] if BIDDING_ZONE_COL in rows.columns else pd.Series(None, index=rows.index)
        area = np.where(rows["Country/Area"].isin(bidding_zones.COUNTRY_ZONES).to_numpy(),
                        zone.astype(object).to_numpy(), rows["Country/Area"].map(codes).to_numpy())
        cap = pd.to_numeric(rows["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy()
        lat = pd.to_numeric(rows["Latitude"], errors="coerce").to_numpy(float)
        lon = pd.to_numeric(rows["Longitude"], errors="coerce").to_numpy(float)
        meta = pd.DataFrame({"farm": farm, "country": rows["Country/Area"].to_numpy(), "area": area,
                             "bucket": wind_farms.bucket(rows["Installation Type"]), "cap": cap, "lat": lat,
                             "lon": lon, "source": rows["Source"].astype(str).to_numpy(),
                             "id": rows["GEM phase ID"].astype(str).to_numpy(), "col": cols})
        order = pd.unique(meta["farm"])
        pos = pd.Series(np.arange(len(order)), index=order)
        k = pos.loc[meta["farm"]].to_numpy()
        power = np.zeros((self._month_power.shape[0], len(order)), dtype=np.float64)
        np.add.at(power.T, k, self._month_power[:, cols].T)
        def per_farm(g):
            w = g["cap"].to_numpy()
            big = g.iloc[int(np.argmax(w))]
            return pd.Series({
                "country": big["country"], "area": big["area"] if isinstance(big["area"], str) else "",
                "installation_type": big["bucket"], "capacity_mw": float(w.sum()),
                "latitude": float(np.average(g["lat"], weights=w)) if w.sum() > 0 else float(g["lat"].mean()),
                "longitude": float(np.average(g["lon"], weights=w)) if w.sum() > 0 else float(g["lon"].mean()),
                "sources": "; ".join(dict.fromkeys(g["source"])), "register_ids": ";".join(g["id"]),
                "rows": len(g)})
        table = meta.groupby("farm", sort=False).apply(per_farm, include_groups=False).reindex(order)
        table.index.name = "farm"
        return table.reset_index(), power.astype(np.float32)

    def country_timeseries(
        self,
        ms: MonthSpec,
        xrds: xr.Dataset,
        indexer: GridIndexer,
        actual_loader: ActualGenerationLoader,
        actual_file: pd.DataFrame,
        country: str,
        area_code: str,
        return_farm_data: bool = True,
        fallback_factor: float | None = None,
        force_factor: bool = False,
    ):
        T = xrds.sizes["valid_time"]
        empty_ret = (np.zeros(T, dtype=np.float64), np.zeros(T, dtype=np.float64), 0.0)

        df_country = self.df[self.df["Country/Area"] == country].copy()
        if len(df_country) == 0:
             return (*empty_ret, pd.DataFrame(), []) if return_farm_data else empty_ret

        df_country = _filter_to_area(df_country, area_code, LOCATION_COLS_WIND)
        df_country = drop_zero_rows_without_coordinates(df_country, area_code)

        if len(df_country) == 0:
             return (*empty_ret, pd.DataFrame(), []) if return_farm_data else empty_ret

        wind_actual = actual_loader.wind_series_mw(actual_file, area_code)
        use_fallback = force_factor or wind_actual.sum() <= 1.0

        if use_fallback and fallback_factor is None:
            print(f"No actual production data for {country} (Wind). Using correction factor = 1.0.", flush=True)
            fallback_factor = 1.0

        lat = df_country["Latitude"].to_numpy()
        lon = df_country["Longitude"].to_numpy()
        y_idx, x_idx = indexer.map_points(lat, lon)

        df_country['y_idx'] = y_idx
        df_country['x_idx'] = x_idx
        add_grid_cells(df_country, indexer, wind_fleet.in_fleet_2025(df_country))

        # As-built: in operation in this month; the fixed 2025 fleet: in operation in December
        # 2025 (wind_fleet). These masks decide which rows count: a retired farm counts before its
        # end. Countries without modelled wind (functions.WIND_COUNTRIES; Georgia) still get nothing.
        modelled = bool(functions.operating_farms(country, "wind"))
        asbuilt_mask = wind_fleet.in_operation(df_country, ms.prod_year, int(ms.month_number)) & modelled
        fleet_2025_mask = wind_fleet.in_fleet_2025(df_country) & modelled

        mw_2025 = np.zeros(T, dtype=np.float64)
        mw_asbuilt = np.zeros(T, dtype=np.float64)
        farm_results = []

        # Power of the rows that count, from prepare_month (or computed here for these rows):
        # wind_model.py, the arrays version of functions.estimate_wind_power (step 12). Summed in
        # row order, as before.
        # With wakes the two fleets can differ for a row: its farm has other turbines as built in the
        # month than in the 2025 fleet (wind_farms.farm_turbines).
        needed = np.flatnonzero(fleet_2025_mask | asbuilt_mask)
        power = self._rows_power(ms, xrds, indexer, df_country.iloc[needed]) if len(needed) else None
        power_25 = power
        if len(needed) and getattr(self, "wakes", wind_model.WAKES_NONE) == wind_model.WAKES_JENSEN:
            power_25 = self._rows_power(ms, xrds, indexer, df_country.iloc[needed], fleet_2025=True)
        for col, i in enumerate(needed):
            if asbuilt_mask[i]:
                mw_asbuilt += power[:, col]
            # The grid files hold the 2025 fleet, so only its rows go to farm_results.
            if fleet_2025_mask[i]:
                ts_mw = power_25[:, col]
                mw_2025 += ts_mw
                if return_farm_data:
                    farm_results.append((i, ts_mw))

        # the wind at valid time t against ENTSO-E's hour labelled t - 1 h (WIND_ENTSOE_OFFSET)
        shifted_index_wind = pd.to_datetime(xrds["valid_time"].values) - WIND_ENTSOE_OFFSET
        
        if use_fallback:
            factor = float(fallback_factor)
        else:
            factor = PVCalculator._factor_from_asbuilt(
                mw_asbuilt,
                shifted_index_wind,
                wind_actual,
            )

        res = (
            mw_asbuilt.astype(np.float64),
            mw_2025.astype(np.float64),
            float(factor)
        )
        
        if return_farm_data:
             return (*res, df_country, farm_results)
        return res


#where a run root (scripts/run_pipeline.py's layout) keeps a month's files
ROOT_AGG, ROOT_FARM = "country-aggregated-production", "per-farm-production"
ROOT_FACTORS = ("correction_factors_run", "correction_factors")


def _inside(path: Path, root: Path) -> bool:
    """path is root or inside it (resolved)."""
    p, r = Path(os.path.realpath(path)), Path(os.path.realpath(root))
    return p == r or r in p.parents


class PvFromRoot:
    """Solar output of a finished month of another run root (--pv-from; step 12). Only read.

    A month is finished in the root when its country series, gridded file and factor file exist and
    the factor file has a row for every area. Its solar values (country series pv_power_mw and
    pv_power_mw_2025, gridded pv_power_mw and pv_power_mw_distributed, PV_Factor and PV_Status) are
    taken over unchanged; the coordinates come from the same files."""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        if not self.root.is_dir():
            raise FileNotFoundError(f"--pv-from root {self.root} is not a folder")

    def paths(self, ms: MonthSpec) -> tuple[Path, Path, Path | None]:
        agg = self.root / ROOT_AGG / ms.year / f"{ms.month_number}_{ms.year}_pv_wind_country_timeseries.nc"
        grid = self.root / ROOT_FARM / ms.year / f"{ms.month_number}_{ms.year}_pv_wind_grid.nc"
        factors = None
        for d in ROOT_FACTORS:
            f = self.root / d / ms.year / f"{ms.month_number}_{ms.year}_pv_wind_country_factors.csv"
            if f.is_file():
                factors = f
                break
        return agg, grid, factors

    def finished(self, ms: MonthSpec) -> bool:
        agg, grid, factors = self.paths(ms)
        if not (agg.is_file() and grid.is_file() and factors is not None):
            return False
        try:
            areas = pd.read_csv(factors)["Area"].astype(str).tolist()
        except (OSError, ValueError, KeyError):
            return False
        return areas == list(countries_codes)

    def load(self, ms: MonthSpec) -> dict:
        """The month's solar values and coordinates (numpy arrays as stored). The two gridded solar
        variables stay in the file (out["grid"], opened without caching, read only): they are read
        when the new gridded file is written, one at a time, so they never sit in memory together.
        Close out["grid"] when done."""
        agg, grid, factors = self.paths(ms)
        with xr.open_dataset(agg, engine="h5netcdf") as a:
            areas = [str(v) for v in a["area"].values]
            if areas != list(countries_codes):
                raise ValueError(f"{agg}: areas {areas} differ from this version's {countries_codes}")
            out = {
                "areas": areas, "time": a["time"].values,
                "pv_power_mw": a["pv_power_mw"].values, "pv_power_mw_2025": a["pv_power_mw_2025"].values,
            }
        g = xr.open_dataset(grid, engine="h5netcdf", cache=False)
        out.update({
            "grid": g, "grid_time": g["time"].values, "y": g["y"].values, "x": g["x"].values,
            "latitude": g["latitude"].values, "longitude": g["longitude"].values,
            "grid_shape": tuple(g["pv_power_mw"].shape),
        })
        f = pd.read_csv(factors)
        out["factors"] = f.set_index("Area")[["PV_Factor", "PV_Status"]]
        out["files"] = (agg, grid, factors)
        return out

    @staticmethod
    def lazy_variable(g: xr.Dataset, name: str) -> xr.Variable:
        """A gridded solar variable of the old file, not yet read, without its stored encoding (the
        new file is written with _write_atomic's, as the old one was)."""
        v = g[name].variable.copy(deep=False)
        v.encoding = {}
        return v


class MonthlyRunner:
    def __init__(
        self,
        out_dir_aggregated: Path,
        out_dir_farms: Path,
        out_dir_factors: Path,
        n_jobs_pv: int = 8,
        factor_set_dir: Path | None = None,
        figures_dir: Path | None = None,
        pv_from: str | Path | None = None,
        wind_turbines: str | None = None,
        wind: "WindCalculator | None" = None,
        pv: "PVCalculator | None" = None,
        wind_wakes: str | None = None,
        out_dir_farm_series: Path | None = None,
    ):
        """pv_from: a run root to take the solar output from (PvFromRoot); months it has not
        finished are calculated in full. None writes from nothing, as before. No output folder may
        be inside it. wind_turbines / wind_wakes: WindCalculator's turbine and wake modes. wind / pv:
        prebuilt calculators (tests); otherwise built here, PV only when a month needs it.
        out_dir_farm_series: where the month's per-farm wind series go ({mm}_{year}_wind_farms.nc;
        internal, never released; None: not written)."""
        self.out_dir_aggregated = out_dir_aggregated
        self.out_dir_farms = out_dir_farms
        self.out_dir_factors = out_dir_factors
        self.out_dir_farm_series = None if out_dir_farm_series is None else Path(out_dir_farm_series)
        self.factor_set_dir = factor_set_dir
        #comparison plots: {figures_dir}/{pv,wind}_power_comparison/new_data/{year}/{mm}/
        self.figures_dir = Path(config.FIGURES_DIR if figures_dir is None else figures_dir)
        self._factor_history: factor_history.FactorHistory | None = None
        self.pv_from = None if pv_from is None else PvFromRoot(pv_from)
        if self.pv_from is not None:
            for d in (out_dir_aggregated, out_dir_farms, out_dir_factors, self.figures_dir,
                      *([self.out_dir_farm_series] if self.out_dir_farm_series is not None else [])):
                if _inside(d, self.pv_from.root):
                    raise ValueError(f"output folder {d} is in the --pv-from root {self.pv_from.root}, "
                                     "which is only read")

        self.out_dir_aggregated.mkdir(parents=True, exist_ok=True)
        self.out_dir_farms.mkdir(parents=True, exist_ok=True)
        self.out_dir_factors.mkdir(parents=True, exist_ok=True)

        self.tzmap = functions.get_timezone_mapping()
        self.acmap = functions.get_area_code_mapping()
        self.actual_loader = ActualGenerationLoader(self.tzmap, self.acmap)

        self.n_jobs_pv = n_jobs_pv
        self._pv = pv
        self.wind = WindCalculator(turbines=wind_turbines, wakes=wind_wakes) if wind is None else wind
        if self.out_dir_farm_series is not None:
            self.out_dir_farm_series.mkdir(parents=True, exist_ok=True)

        self.population_distribution_dir = self._get_population_distribution_dir()
        self.population_raster_files = self._index_population_raster_files()
        self._population_weights_cache: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray] | None] = {}
        self._population_warned_countries: set[str] = set()

    def provenance_attrs(self) -> dict:
        """Step 14: the code, snapshots and settings of this run (provenance.fingerprint), for every
        month file; computed once per runner."""
        if getattr(self, "_provenance", None) is None:
            w = self.wind
            fp = provenance.fingerprint(getattr(w, "turbines", None), getattr(w, "wakes", None),
                                        None if self.pv_from is None else self.pv_from.root)
            self._provenance = {**provenance.file_attrs(fp), "provenance_note": PROVENANCE_NOTE}
        return dict(self._provenance)

    def _wind_model_attrs(self) -> dict:
        """File attributes that say which wind model made the values (step 13)."""
        w = self.wind
        out = {}
        if getattr(w, "turbines", None) is not None:
            out["wind_turbines"] = str(w.turbines)
        wakes = getattr(w, "wakes", None)
        if wakes is not None:
            out["wind_wakes"] = str(wakes)
            out["wind_wakes_model"] = (
                f"Jensen/Katic top-hat wakes per farm (wind_farms.py): n turbines of the farm on a near-square grid, "
                f"{wind_model.WAKE_SPACING_D} rotor diameters apart, uniform wind rose (5 degree bins), Ct from the "
                f"power curve, sum of squares; k = {wind_model.WAKE_K_ONSHORE} onshore, offshore "
                f"{wind_model.OFFSHORE_WAKE_DECAY['k_small']} (n <= {wind_model.OFFSHORE_WAKE_DECAY['n_small']}) to "
                f"{wind_model.OFFSHORE_WAKE_DECAY['k_large']} (n >= {wind_model.OFFSHORE_WAKE_DECAY['n_large']}); "
                "efficiency capped at 1; no availability or electrical losses"
                if wakes == wind_model.WAKES_JENSEN else "no wake losses")
        if getattr(w, "turbines", None) == wind_model.REGISTER:
            out["wind_turbine_relations"] = "yes" if getattr(w, "relations", None) is not None else "no"
        return out

    def write_farm_series(self, ms: MonthSpec, time: np.ndarray, attrs: dict) -> Path | None:
        """The month's as-built wind power per farm (WindCalculator.month_farm_series) to
        {out_dir_farm_series}/{mm}_{year}_wind_farms.nc, float32, compressed. Internal: it holds
        register-derived per-farm values (ENS among them) that must not be redistributed."""
        got = self.wind.month_farm_series(ms)
        if got is None:
            return None
        table, power = got
        n = len(table)
        def col(name, dtype=object):
            return table[name].to_numpy(dtype=dtype) if n else np.array([], dtype=dtype)
        ds = xr.Dataset(
            {
                "wind_power_mw": (("time", "farm"), power, {
                    "units": "MW", "description": "As-built wind power of the farm (rows in operation in the month), "
                                                  "uncalibrated, at the valid time"}),
                "capacity_mw": (("farm",), col("capacity_mw", np.float32), {"units": "MW"}),
                "latitude": (("farm",), col("latitude", np.float32)),
                "longitude": (("farm",), col("longitude", np.float32)),
                "n_rows": (("farm",), col("rows", np.int32)),
            },
            coords={"time": np.asarray(time, dtype="datetime64[ns]"),
                    "farm": np.array(col("farm"), dtype=str)},
            attrs={"year": ms.year, "month_number": ms.month_number,
                   "note": ("INTERNAL, NOT FOR RELEASE: per-farm wind series built from register rows, including "
                            "sources whose per-farm data may not be redistributed (ENS, Denmark). Farms: "
                            "wind_farms.farm_groups. " + SERIES_NOTE),
                   **attrs},
        )
        for name in ("country", "area", "installation_type", "sources", "register_ids"):
            ds[name] = (("farm",), np.array(col(name), dtype=str))
        out = self.out_dir_farm_series / f"{ms.month_number}_{ms.year}_wind_farms.nc"
        if out.exists():
            out.unlink()
        self._write_atomic(ds, out, uncompressed=("country", "area", "installation_type", "sources", "register_ids"))
        print(f"Wrote per-farm wind series (internal): {out} ({n} farms)", flush=True)
        return out

    PV_FARM_TEXT = ("id", "location_id", "name", "country", "area", "capacity_rating", "technology",
                    "start_date", "source", "source_id")

    def write_pv_farm_series(self, ms: MonthSpec, time: np.ndarray) -> Path | None:
        """The month's as-built utility PV per tracker row (PVCalculator.month_farm_series) and each
        area's as-built distributed PV to {out_dir_farm_series}/{mm}_{year}_pv_farms.nc, float32,
        compressed. Internal, like the wind file: never released (build_release_archives)."""
        got = self.pv.month_farm_series()
        if got is None:
            return None
        table, power, dist = got
        n = len(table)
        T = len(time)
        if not n:
            power = np.zeros((T, 0), dtype=np.float32)
        def col(name, dtype=object):
            return table[name].to_numpy(dtype=dtype) if n else np.array([], dtype=dtype)
        areas = [a for a in countries_codes if a in dist]
        dist_arr = (np.stack([dist[a] for a in areas], axis=1).astype(np.float32) if areas
                    else np.zeros((T, 0), dtype=np.float32))
        ds = xr.Dataset(
            {
                "pv_power_mw": (("time", "row"), power, {
                    "units": "MW", "description": "As-built utility PV power of the tracker row (in operation in the "
                                                  "month), uncalibrated, times its TZ-scaling multiplier",
                    "solar_thermal": solar_thermal_note(), "mounting": tracking_note()}),
                "capacity_mw": (("row",), col("capacity_mw", np.float32), {"units": "MW", "description": "as listed"}),
                "capacity_mw_ac_equivalent": (("row",), col("capacity_mw_ac_equivalent", np.float32), {
                    "units": "MW", "description": "MWp/dc rows at MWp / 1.25, the capacity the power model uses"}),
                "multiplier": (("row",), col("multiplier", np.float32), {
                    "description": "TZ-scaling multiplier of the month (pv_regional_scaling; 1 for most rows): the "
                                   "row stands for this many times its capacity"}),
                "start_year": (("row",), col("start_year", np.float32)),
                "latitude": (("row",), col("latitude", np.float32)),
                "longitude": (("row",), col("longitude", np.float32)),
                "distributed_pv_power_mw": (("time", "distributed_area"), dist_arr, {
                    "units": "MW", "description": "As-built distributed (rooftop) PV of the area, uncalibrated: "
                                                  "pv_power_mw of the country series minus its utility rows"}),
            },
            coords={"time": np.asarray(time, dtype="datetime64[ns]"), "row": np.arange(n, dtype=np.int32),
                    "distributed_area": np.array(areas, dtype=str)},
            attrs={"year": ms.year, "month_number": ms.month_number,
                   "note": ("INTERNAL, NOT FOR RELEASE: per-row utility PV series from the farm tables, including "
                            "sources whose per-farm data may not be redistributed. Rows of one project share "
                            "location_id. " + SERIES_NOTE),
                   **self.provenance_attrs(),
                   "pv_distributed_profile": str(getattr(config, "PV_DISTRIBUTED_PROFILE", pv_rooftop.UTILITY))},
        )
        for name in self.PV_FARM_TEXT:
            ds[name] = (("row",), np.array(col(name), dtype=str))
        out = self.out_dir_farm_series / f"{ms.month_number}_{ms.year}_pv_farms.nc"
        if out.exists():
            out.unlink()
        self._write_atomic(ds, out, uncompressed=self.PV_FARM_TEXT)
        print(f"Wrote per-row PV series (internal): {out} ({n} rows, {len(areas)} areas)", flush=True)
        return out

    @property
    def pv(self) -> "PVCalculator":
        """The PV fleet and model, built when first needed (not for months whose solar output is
        taken from --pv-from)."""
        if self._pv is None:
            self._pv = PVCalculator(n_jobs=self.n_jobs_pv)
        return self._pv

    def _get_population_distribution_dir(self) -> Path | None:
        pop_dir = Path(
            os.environ.get(
                "PV_POPULATION_DISTRIBUTION_DIR",
                str(config.SOLAR_POPULATION_DIR),
            )
        )
        if not pop_dir.exists():
            print(
                f"Population distribution directory not found: {pop_dir}. "
                "Distributed PV grid will use farm-capacity fallback weights.",
                flush=True,
            )
            return None
        return pop_dir

    def _index_population_raster_files(self) -> dict[str, Path]:
        if self.population_distribution_dir is None:
            return {}

        files: dict[str, Path] = {}
        for tif in sorted(self.population_distribution_dir.glob("*_pop_2026_*_v1.tif")):
            iso3 = tif.name.split("_", 1)[0].lower()
            files[iso3] = tif

        if not files:
            print(
                f"No population raster files found in {self.population_distribution_dir}. "
                "Distributed PV grid will use farm-capacity fallback weights.",
                flush=True,
            )
        return files

    def _country_population_cell_weights(
        self,
        country: str,
        indexer: GridIndexer,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        if country in self._population_weights_cache:
            return self._population_weights_cache[country]

        iso3 = POP_COUNTRY_TO_ISO3.get(country)
        if iso3 is None:
            print(f"No ISO3 code found for {country}", flush=True)
            self._population_weights_cache[country] = None
            return None

        raster_path = self.population_raster_files.get(iso3)
        if raster_path is None:
            print(f"No population raster file path resolved for country '{country}' (iso3='{iso3}')", flush=True)
            self._population_weights_cache[country] = None
            return None

        try:
            with rasterio.open(raster_path) as src:
                arr = src.read(1, masked=True)
                data = np.asarray(arr.filled(0.0), dtype=np.float64)
                valid = np.isfinite(data) & (data > 0.0)
                if not np.any(valid):
                    print(f"No valid population weights (all <= 0) found in raster for {country}: {raster_path}", flush=True)
                    self._population_weights_cache[country] = None
                    return None

                row_idx, col_idx = np.where(valid)
                weights_raw = data[row_idx, col_idx]
                lon_vals, lat_vals = rasterio.transform.xy(src.transform, row_idx, col_idx, offset="center")
                lat = np.asarray(lat_vals, dtype=np.float64)
                lon = np.asarray(lon_vals, dtype=np.float64)
        except Exception as e:
            print(f"Error loading population raster for {country}: {e}", flush=True)
            self._population_weights_cache[country] = None
            return None

        y_idx, x_idx = indexer.map_points(lat, lon)
        rows = pd.DataFrame({"y_idx": y_idx, "x_idx": x_idx, "w": weights_raw})
        grouped = rows.groupby(["y_idx", "x_idx"], as_index=False)["w"].sum()
        y = grouped["y_idx"].to_numpy(dtype=int)
        x = grouped["x_idx"].to_numpy(dtype=int)
        w = grouped["w"].to_numpy(dtype=np.float64)

        w_sum = float(w.sum())
        if w_sum <= 0:
            self._population_weights_cache[country] = None
            return None

        w = w / w_sum
        out = (y, x, w)
        self._population_weights_cache[country] = out
        return out

    @staticmethod
    def _farm_capacity_cell_weights(df_country: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        if df_country is None or df_country.empty:
            return None
        if not {"y_idx", "x_idx", "Capacity (MW)"}.issubset(df_country.columns):
            return None

        tmp = df_country[["y_idx", "x_idx", "Capacity (MW)"]].copy()
        tmp["y_idx"] = pd.to_numeric(tmp["y_idx"], errors="coerce")
        tmp["x_idx"] = pd.to_numeric(tmp["x_idx"], errors="coerce")
        tmp["w"] = pd.to_numeric(tmp["Capacity (MW)"], errors="coerce")
        tmp = tmp.dropna(subset=["y_idx", "x_idx", "w"])
        tmp = tmp[tmp["w"] > 0]
        if tmp.empty:
            return None

        grouped = tmp.groupby(["y_idx", "x_idx"], as_index=False)["w"].sum()
        y = grouped["y_idx"].to_numpy(dtype=int)
        x = grouped["x_idx"].to_numpy(dtype=int)
        w = grouped["w"].to_numpy(dtype=np.float64)
        w_sum = float(w.sum())
        if w_sum <= 0:
            return None
        return y, x, (w / w_sum)

    @staticmethod
    def _write_atomic(ds: xr.Dataset, out_path: Path, then=(), uncompressed=()):
        """Write NetCDF with atomic write and COMPRESSION.

        The temporary file is .tmp_{out_path's stem}_*.nc ("{mm}_{year}_..."), so a restart can
        remove the temporaries of one month (scripts/run_pipeline.py) without touching another's.

        then: functions returning further Datasets (data variables on ds's dimensions, no
        coordinates), appended one at a time after ds, in order, with the same compression. Each is
        read only when its turn comes, so large variables never sit in memory together."""

        comp = dict(zlib=True, complevel=4)
        encoding = {var: comp for var in ds.data_vars if var not in uncompressed}

        with tempfile.NamedTemporaryFile(
            mode="wb",
            delete=False,
            dir=out_path.parent,
            prefix=f".tmp_{out_path.stem}_",
            suffix=".nc",
        ) as tmp:
            tmp_path = Path(tmp.name)
        try:
            ds.to_netcdf(tmp_path, engine="h5netcdf", encoding=encoding)
            for more in then:
                extra = more()
                extra.to_netcdf(tmp_path, mode="a", engine="h5netcdf",
                                encoding={var: comp for var in extra.data_vars})
                del extra
                gc.collect()
            os.replace(tmp_path, out_path)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink()
            raise

    def _align_series(self, model_vals: np.ndarray, time_vals: np.ndarray, actual: pd.Series) -> tuple[pd.Series, pd.Series]:
        model = pd.Series(model_vals, index=pd.to_datetime(time_vals).tz_localize("UTC"))
        if len(actual) == 0:
            return model, actual
        if actual.index.tz is None:
            actual = actual.copy()
            actual.index = actual.index.tz_localize("UTC")
        else:
            model.index = model.index.tz_convert(actual.index.tz)
        common = actual.index.intersection(model.index)
        return model.loc[common], actual.loc[common]
    
    def _historical_fallback(self, area_code: str, technology: str, ms: MonthSpec) -> factor_history.FallbackFactor:
        """Fallback factor from the fixed factor set. Raises if that set is not complete."""
        if self._factor_history is None:
            if self.factor_set_dir is None:
                raise factor_history.IncompleteFactorSetError(
                    f"{ms.year}-{ms.month_number} needs fallback factors, but no factor set is configured."
                )
            self._factor_history = factor_history.FactorHistory.from_directory(self.factor_set_dir, countries_codes)
        return self._factor_history.fallback(area_code, technology, int(ms.month_number))

    def _area_rooftop(self, country: str, area_code: str, pv_ds: xr.Dataset,
                      indexer: GridIndexer) -> pv_rooftop.AreaRooftop | None:
        """The area's populated cells and profile boxes (pv_rooftop) under the population profile;
        None under the utility profile or without a population raster (then the utility profile and
        the farm-capacity weights are used, as before). The grid is the same every month: cached."""
        if not population_profile():
            return None
        cache = self.__dict__.setdefault("_rooftop_cache", {})
        if area_code in cache:
            return cache[area_code]
        pw = self._country_population_cell_weights(country, indexer)
        rt = None
        if pw is not None:
            y, x, w = pw
            lat = np.asarray(pv_ds["latitude"].values)[y, x]
            lon = np.asarray(pv_ds["longitude"].values)[y, x]
            rt = pv_rooftop.area_rooftop(country, area_code, y, x, w, lat, lon,
                                         float(getattr(config, "PV_DISTRIBUTED_PROFILE_DEG", 0.5)))
        cache[area_code] = rt
        return rt

    def _distributed_cell_weights(
        self,
        country: str,
        df_country: pd.DataFrame,
        indexer: GridIndexer,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        """Population weights for the whole country, or the area's farm capacity if unavailable."""
        pop_weights = self._country_population_cell_weights(country, indexer)
        if pop_weights is not None:
            return pop_weights
        if country not in self._population_warned_countries:
            print(
                f"No population weights found for {country}; "
                "using farm-capacity fallback for distributed PV grid.",
                flush=True,
            )
            self._population_warned_countries.add(country)
        if df_country is not None and len(df_country):
            df_country = df_country[pv_fleet_2025_mask(df_country, country)].copy()  # the fleet the residual belongs to
            # effective 2025 capacity where the country was scaled after the TZ removal
            mult = pv_regional_scaling.multiplier_2025(df_country, getattr(getattr(self, "pv", None), "pv_scaling", None))
            df_country["Capacity (MW)"] = pd.to_numeric(df_country["Capacity (MW)"], errors="coerce") * mult
        return self._farm_capacity_cell_weights(df_country)

    def plotting_timeseries(
        self,
        ms: MonthSpec,
        area_code: str,
        country: str,
        pv_model: np.ndarray,
        pv_time: np.ndarray,
        wind_model: np.ndarray,
        wind_time: np.ndarray,
        pv_factor: float,
        wind_factor: float,
        actual_file: pd.DataFrame,
    ) -> None:
        label = area_code if area_code in ZONES else country

        #PV plot
        solar_actual = self.actual_loader.solar_series_mw(actual_file, area_code)
        pv_model_series, solar_actual_series = self._align_series(pv_model, pv_time, solar_actual)

        pv_dir = self.figures_dir / "pv_power_comparison" / "new_data" / ms.year / ms.month_number
        pv_dir.mkdir(parents=True, exist_ok=True)

        fig, ax = plt.subplots(figsize=(12, 5))
        ax.plot(pv_model_series.index, pv_model_series.values, "x-", color="red", label="Estimated PV (MW)")
        if len(solar_actual_series) > 0:
            ax.plot(solar_actual_series.index, solar_actual_series.values, "--", color="black", label="Actual PV (MW)")
        ax.text(0.02, 0.95, f"α={pv_factor:.4f}", transform=ax.transAxes, va="top")
        if len(solar_actual_series) > 1:
            corr = solar_actual_series.corr(pv_model_series)
            if pd.notna(corr):
                ax.text(0.02, 0.88, f"R²={corr**2:.4f}", transform=ax.transAxes, va="top")
        ax.set_title(f"PV power {label} {ms.month_number}-{ms.year}")
        ax.set_xlabel("Time")
        ax.set_ylabel("Power (MW)")
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
        ax.legend(loc="upper right")
        ax.grid(True)
        pv_out = pv_dir / f"pv_power_comparison_{ms.month_number}_{ms.year}_{label}.svg"
        fig.savefig(pv_out, bbox_inches="tight")
        plt.close(fig)

        #Wind plot
        wind_actual = self.actual_loader.wind_series_mw(actual_file, area_code)
        wind_model_series, wind_actual_series = self._align_series(wind_model, wind_time, wind_actual)

        wind_dir = self.figures_dir / "wind_power_comparison" / "new_data" / ms.year / ms.month_number
        wind_dir.mkdir(parents=True, exist_ok=True)

        fig, ax = plt.subplots(figsize=(16, 7))
        ax.plot(wind_model_series.index, wind_model_series.values, "x-", color="red", label="Estimated Wind (MW)")
        if len(wind_actual_series) > 0:
            ax.plot(wind_actual_series.index, wind_actual_series.values, "--", color="black", label="Actual Wind (MW)")
        ax.text(0.02, 0.95, f"α={wind_factor:.4f}", transform=ax.transAxes, va="top")
        if len(wind_actual_series) > 1:
            corr = wind_actual_series.corr(wind_model_series)
            if pd.notna(corr):
                ax.text(0.02, 0.88, f"R²={corr**2:.4f}", transform=ax.transAxes, va="top")
        ax.set_title(f"Wind power {label} {ms.month_number}-{ms.year}")
        ax.set_xlabel("Time")
        ax.set_ylabel("Power (MW)")
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
        ax.legend(loc="upper right")
        ax.grid(True)
        wind_out = wind_dir / f"wind_power_comparison_{ms.month_number}_{ms.year}_{label}.svg"
        fig.savefig(wind_out, bbox_inches="tight")
        plt.close(fig)

    def run_month(self, ms: MonthSpec) -> Path:
        print(f"\n=== Running {ms.year}-{ms.month_number} ({ms.month_name}) ===", flush=True)

        if int(ms.year) < 2015:
            actual_file = pd.DataFrame(columns=["AreaDisplayName", "AreaCode", "ProductionType", "ActualGenerationOutput[MW]", "DateTime(UTC)", "MTU"])
        else:
            actual_file = self.actual_loader.load_month_file(ms.year, ms.month_number)
        
        # --pv-from: the solar output of a month the root has finished is taken over unchanged;
        # other months are calculated in full
        pv_taken = None
        if self.pv_from is not None:
            if self.pv_from.finished(ms):
                pv_taken = self.pv_from.load(ms)
                print(f"Solar output taken from {self.pv_from.root} ({', '.join(str(p) for p in pv_taken['files'])})",
                      flush=True)
            else:
                print(f"{self.pv_from.root} has no finished files for {ms.year}-{ms.month_number}: "
                      "calculating the month in full", flush=True)

        if pv_taken is None:
            pv_ds = self.pv.open_weather(ms)
            pv_indexer = GridIndexer(pv_ds["latitude"].values, pv_ds["longitude"].values)
            pv_time = pv_ds["time"].values
            grid_coords = {
                'time': (("time",), pv_ds['time'].values),
                'y': (("y",), pv_ds['y'].values),
                'x': (("x",), pv_ds['x'].values),
                'latitude': (("y", 'x'), pv_ds['latitude'].values),
                'longitude': (("y", 'x'), pv_ds['longitude'].values),
            }
            T_pv, Y_dim, X_dim = pv_ds.sizes["time"], pv_ds.sizes["y"], pv_ds.sizes["x"]
        else:
            pv_ds = pv_indexer = None
            pv_time = pv_taken["time"]
            grid_coords = {
                'time': (("time",), pv_taken['grid_time']),
                'y': (("y",), pv_taken['y']),
                'x': (("x",), pv_taken['x']),
                'latitude': (("y", 'x'), pv_taken['latitude']),
                'longitude': (("y", 'x'), pv_taken['longitude']),
            }
            T_pv, Y_dim, X_dim = pv_taken["grid_shape"]

        wind_ds = self.wind.open_weather(ms)
        wind_indexer = GridIndexer(wind_ds["latitude"].values, wind_ds["longitude"].values)
        if wind_ds.sizes["valid_time"] != T_pv:
            raise ValueError(f"{ms.year}-{ms.month_number}: {wind_ds.sizes['valid_time']} wind time steps, "
                             f"{T_pv} solar time steps")
        # step 13: wind and solar on one time axis (WIND_TIME_NOTE)
        wind_time = np.asarray(wind_ds["valid_time"].values, dtype="datetime64[ns]")
        for label, t in (("solar series", pv_time), ("solar grid", grid_coords["time"][1])):
            if not np.array_equal(np.asarray(t, dtype="datetime64[ns]"), wind_time):
                raise ValueError(f"{ms.year}-{ms.month_number}: the wind time axis ({wind_time[0]} .. {wind_time[-1]}) "
                                 f"differs from the {label}'s")
        wind_attrs = wind_ds.time_attrs() if hasattr(wind_ds, "time_attrs") else {}
        for t, s in (wind_ds.filled_times() if hasattr(wind_ds, "filled_times") else []):
            print(f"Wind {pd.Timestamp(t)} filled from {pd.Timestamp(s)} (no previous height-level file)", flush=True)
        wind_attrs.update(self._wind_model_attrs())
        wind_attrs.update(self.provenance_attrs())
        print(f"Provenance: commit {wind_attrs['cerfres_git_commit']}, snapshots {wind_attrs['cerfres_snapshots']}",
              flush=True)
        self.wind.prepare_month(ms, wind_ds, wind_indexer)
        print("Initializing global grids...", flush=True)

        if pv_taken is None:
            global_pv_grid = np.zeros((T_pv, Y_dim, X_dim), dtype=np.float32)
            global_pv_distributed_grid = np.zeros((T_pv, Y_dim, X_dim), dtype=np.float32)
            if hasattr(self.pv, "start_month"):
                self.pv.start_month(self.out_dir_farm_series is not None)
        else:   # read from the old file while the new one is written
            global_pv_grid = global_pv_distributed_grid = None
        global_wind_onshore_grid = np.zeros((T_pv, Y_dim, X_dim), dtype=np.float32)
        global_wind_offshore_grid = np.zeros((T_pv, Y_dim, X_dim), dtype=np.float32)

        pv_asbuilt_all = []
        pv_2025_all = []
        wind_asbuilt_all = []
        wind_2025_all = []
        areas = []
        
        factor_records = [] 

        for country, code in zip(countries_tracker, countries_codes):
            force_historical_factor = factor_history.requires_fallback(code, int(ms.year), int(ms.month_number))

            pv_fallback = None
            wind_fallback = None
            pv_fallback_status = None
            wind_fallback_status = None
            if force_historical_factor:
                wind_history = self._historical_fallback(code, "Wind", ms)
                wind_fallback, wind_fallback_status = wind_history.value, wind_history.status
                if pv_taken is None:
                    pv_history = self._historical_fallback(code, "PV", ms)
                    pv_fallback, pv_fallback_status = pv_history.value, pv_history.status

            if pv_taken is not None:
                # --- PV taken over from --pv-from (series, grids and factor unchanged) ---
                k = pv_taken["areas"].index(code)
                pv_as = pv_taken["pv_power_mw"][:, k]
                pv_25 = pv_taken["pv_power_mw_2025"][:, k]
                pv_factor = pv_taken["factors"].loc[code, "PV_Factor"]
                pv_status_taken = pv_taken["factors"].loc[code, "PV_Status"]
                pv_asbuilt_all.append(pv_as)
                pv_2025_all.append(pv_25)
            else:
                # --- PV Calculation ---
                rt = self._area_rooftop(country, code, pv_ds, pv_indexer)
                rooftop = None
                if rt is not None:
                    rooftop = (rt, self.pv.rooftop_profiles(ms, pv_ds, pv_indexer, rt, country))
                pv_ret = self.pv.country_timeseries(
                    ms,
                    pv_ds,
                    pv_indexer,
                    self.actual_loader,
                    actual_file,
                    country,
                    code,
                    return_farm_data=True,
                    fallback_factor=pv_fallback,
                    force_factor=force_historical_factor and pv_fallback is not None,
                    **({"rooftop": rooftop} if rooftop is not None else {}),
                )
                pv_as, pv_25, pv_factor, pv_df_country, pv_farms = pv_ret

                pv_asbuilt_all.append(pv_as)
                pv_2025_all.append(pv_25)

                pv_farm_only_area = np.zeros(T_pv, dtype=np.float64)
                if pv_farms:
                    for i, ts_watts in pv_farms:
                        y = pv_df_country.iloc[i][GRID_Y]
                        x = pv_df_country.iloc[i][GRID_X]

                        ts_mw = ts_watts / 1_000_000.0
                        pv_farm_only_area += ts_mw
                        global_pv_grid[:, int(y), int(x)] += ts_mw

                pv_distributed_area = distributed_pv_residual(pv_25, pv_farm_only_area)
                if rooftop is not None and np.any(pv_distributed_area > 0):
                    # population profile: each populated cell with its own box's profile
                    rt, P = rooftop
                    global_pv_distributed_grid[:, rt.cell_y, rt.cell_x] += rt.cell_series(
                        pv_distributed_area, P).astype(np.float32)
                elif np.any(pv_distributed_area > 0):
                    pop_weights = self._distributed_cell_weights(country, pv_df_country, pv_indexer)

                    if pop_weights is not None:
                        y_w, x_w, w = pop_weights
                        global_pv_distributed_grid[:, y_w, x_w] += (
                            pv_distributed_area[:, None] * w[None, :]
                        ).astype(np.float32)

            wind_ret = self.wind.country_timeseries(
                ms,
                wind_ds,
                wind_indexer,
                self.actual_loader,
                actual_file,
                country,
                code,
                return_farm_data=True,
                fallback_factor=wind_fallback,
                force_factor=force_historical_factor and wind_fallback is not None,
            )
            w_as, w_25, w_factor, w_df_country, w_farms = wind_ret

            wind_asbuilt_all.append(w_as)
            wind_2025_all.append(w_25)

            if w_farms:
                for i, ts_mw_unc in w_farms:
                    y = w_df_country.iloc[i][GRID_Y]
                    x = w_df_country.iloc[i][GRID_X]
                    
                    ts_mw = ts_mw_unc
                    bucket = _installation_bucket(w_df_country.iloc[i].get("Installation Type", ""))
                    if bucket == "offshore":
                        global_wind_offshore_grid[:, int(y), int(x)] += ts_mw
                    else:
                        global_wind_onshore_grid[:, int(y), int(x)] += ts_mw

            areas.append(code)

            factor_records.append({
                "Area": code,
                "PV_Factor": pv_factor,
                "Wind_Factor": w_factor,
                "PV_Status": pv_status_taken if pv_taken is not None else factor_history.resolve_status(
                    code, "PV", int(ms.year), int(ms.month_number), pv_factor,
                    float(np.nansum(pv_as)), pv_fallback_status,
                ),
                "Wind_Status": factor_history.resolve_status(
                    code, "Wind", int(ms.year), int(ms.month_number), w_factor,
                    float(np.nansum(w_as)), wind_fallback_status,
                ),
            })

            alpha_out = self.out_dir_factors / f"{ms.month_number}_{ms.year}_pv_wind_country_factors.csv"
            alpha_dataframe = pd.DataFrame(factor_records, columns=factor_history.FACTOR_FILE_COLUMNS)
            alpha_dataframe.to_csv(alpha_out, index=False)

            self.plotting_timeseries(
                ms=ms,
                area_code=code,
                country=country,
                pv_model=pv_as,
                pv_time=pv_time,
                wind_model=w_as,
                wind_time=wind_ds["valid_time"].values - WIND_ENTSOE_OFFSET.to_timedelta64(),
                pv_factor=pv_factor,
                wind_factor=w_factor,
                actual_file=actual_file,
            )

        pv_asbuilt = np.stack(pv_asbuilt_all, axis=1)
        pv_2025 = np.stack(pv_2025_all, axis=1)
        wind_asbuilt = np.stack(wind_asbuilt_all, axis=1)
        wind_2025 = np.stack(wind_2025_all, axis=1)

        solar_attrs = {"units": "MW", "solar_thermal": solar_thermal_note(), "mounting": tracking_note()}
        out_agg = xr.Dataset(
            data_vars={
                "pv_power_mw": (("time", "area"), pv_asbuilt, {
                    **solar_attrs, "description": "As-built solar power (utility PV, solar thermal and "
                                                  "distributed PV) of the area, uncalibrated"}),
                "pv_power_mw_2025": (("time", "area"), pv_2025, {
                    **solar_attrs, "description": "Solar power of the 2025 fleet (utility PV, solar thermal "
                                                  "and distributed PV) of the area, uncalibrated"}),
                "wind_power_mw": (("time", "area"), wind_asbuilt),
                "wind_power_mw_2025": (("time", "area"), wind_2025),
            },
            coords={
                "time": pv_time,
                "area": np.array(areas, dtype="U"),
            },
            attrs={
                "year": ms.year,
                "month_number": ms.month_number,
                "month_name": ms.month_name,
                "note": SERIES_NOTE,
                **wind_attrs,
            },
        )

        out_file_agg = self.out_dir_aggregated / f"{ms.month_number}_{ms.year}_pv_wind_country_timeseries.nc"
        if out_file_agg.exists():
            out_file_agg.unlink()
        self._write_atomic(out_agg, out_file_agg)
        print(f"Wrote aggregated file: {out_file_agg}", flush=True)

        if self.out_dir_farm_series is not None and hasattr(self.wind, "month_farm_series"):
            self.write_farm_series(ms, wind_time, wind_attrs)
        if self.out_dir_farm_series is not None and pv_taken is None and hasattr(self.pv, "month_farm_series"):
            self.write_pv_farm_series(ms, pv_time)
        if pv_taken is None and hasattr(self.pv, "release_month"):
            self.pv.release_month()

        print("Saving gridded per-farm output...", flush=True)
        dims3 = ("time", "y", "x")
        pv_attrs = {
            'pv_power_mw': {
                'description': 'As-built utility solar power of the geolocated farms (PV and solar thermal)',
                'solar_thermal': solar_thermal_note(),
                'mounting': tracking_note(),
            },
            'pv_power_mw_distributed': {
                'description': DISTRIBUTED_PV_DESCRIPTION,
                'distribution_method': (
                    'WorldPop 2026 country GeoTIFF weighting; fallback to farm-capacity weighting if raster missing'
                ),
                # step 14: the rooftop system (pv_rooftop; an assumption, see docs/fleet_sources.md)
                'rooftop_profile': str(getattr(config, "PV_DISTRIBUTED_PROFILE", pv_rooftop.UTILITY)),
                'rooftop_tilt_deg': pv_rooftop.tilt_label(),
            },
        }
        grid_vars = {
            'wind_power_mw_onshore': (dims3, global_wind_onshore_grid),
            'wind_power_mw_offshore': (dims3, global_wind_offshore_grid),
        }
        then = []
        if pv_taken is None:
            grid_vars['pv_power_mw'] = (dims3, global_pv_grid)
            grid_vars['pv_power_mw_distributed'] = (dims3, global_pv_distributed_grid)
        else:
            # Taken-over solar grids are appended after the wind grids, read from the old file one at
            # a time (same variable order, attributes and compression as a full run).
            def taken(name):
                def read():
                    v = PvFromRoot.lazy_variable(pv_taken["grid"], name)
                    return xr.Dataset({name: xr.Variable(dims3, v.values, attrs=pv_attrs[name])})
                return read
            then = [taken('pv_power_mw'), taken('pv_power_mw_distributed')]
        grid_out = xr.Dataset(grid_vars, coords=grid_coords, attrs=wind_attrs)
        grid_out['wind_power_mw_onshore'].attrs['description'] = 'Onshore wind power only'
        grid_out['wind_power_mw_offshore'].attrs['description'] = 'Offshore wind power only'
        for name, attrs in pv_attrs.items():
            if name in grid_out:
                grid_out[name].attrs.update(attrs)

        del global_wind_onshore_grid, global_wind_offshore_grid, global_pv_grid, global_pv_distributed_grid

        out_file_grid = self.out_dir_farms / f"{ms.month_number}_{ms.year}_pv_wind_grid.nc"
        if out_file_grid.exists():
            out_file_grid.unlink()
        self._write_atomic(grid_out, out_file_grid, then=then)
        if pv_taken is not None:
            pv_taken["grid"].close()
        print(f"Wrote gridded file: {out_file_grid}", flush=True)

        if pv_ds is not None:
            pv_ds.close()
        wind_ds.close()
        self.wind.release_month()
        del pv_ds, wind_ds, pv_indexer, wind_indexer, out_agg, grid_out
        gc.collect()

        return out_file_agg


def main():
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--year", required=True)
    p.add_argument("--month", required=True, help="Month number: 01..12")
    p.add_argument("--n-jobs-pv", type=int, default=8)
    
    p.add_argument("--out-dir", default=str(config.OUTPUT_DIR))
    p.add_argument("--out-dir-farm", default=str(config.OUTPUT_DIR_FARM))
    p.add_argument("--out-dir-factors", default=str(config.FACTOR_OUTPUT_DIR))
    p.add_argument(
        "--factor-set",
        default=str(config.FACTOR_SET_DIR),
        help="Complete factor set read for fallback months: {factor-set}/{year}/{mm}_{year}_pv_wind_country_factors.csv",
    )
    p.add_argument(
        "--figures-dir",
        default=str(config.FIGURES_DIR),
        help="Root of the comparison plots: {figures-dir}/{pv,wind}_power_comparison/new_data/{year}/{mm}/",
    )
    p.add_argument(
        "--wind-turbines",
        choices=wind_model.TURBINE_MODES,
        default=None,
        help="register: each farm's hub height and specific power (step 12); start-year: turbine and hub "
             "height from the start year alone, as v1.3.0 (default: config.WIND_TURBINES)",
    )
    p.add_argument(
        "--pv-from",
        default=None,
        help="Run root (scripts/run_pipeline.py layout) to take the solar output from, unchanged; only wind is "
             "calculated. A month the root has not finished is calculated in full. Nothing is written there.",
    )
    p.add_argument(
        "--wind-wakes",
        choices=wind_model.WAKE_MODES,
        default=None,
        help="jensen: Jensen/Katic wake losses per farm (step 13); none: no wakes, as step 12 "
             "(default: config.WIND_WAKES)",
    )
    p.add_argument(
        "--out-dir-farm-series",
        default=None,
        help="Folder of the per-farm wind series ({dir}/{year}/{mm}_{year}_wind_farms.nc; internal, never "
             "released). Default: per-farm-series next to --out-dir",
    )
    p.add_argument("--no-farm-series", action="store_true",
                   help="Do not write the per-farm wind series (default: config.WIND_FARM_SERIES)")

    args = p.parse_args()

    month_number = args.month.zfill(2)
    month_name = dict(MONTHS).get(month_number)
    if month_name is None:
        raise ValueError(f"Invalid month {args.month}; expected 01..12")

    series_on = getattr(config, "WIND_FARM_SERIES", True) and not args.no_farm_series
    series_dir = (Path(args.out_dir_farm_series) if args.out_dir_farm_series
                  else Path(args.out_dir).parent / "per-farm-series")
    runner = MonthlyRunner(
        out_dir_aggregated=Path(args.out_dir) / args.year,
        out_dir_farms=Path(args.out_dir_farm) / args.year,
        out_dir_factors=Path(args.out_dir_factors) / args.year,
        n_jobs_pv=args.n_jobs_pv,
        factor_set_dir=Path(args.factor_set),
        figures_dir=Path(args.figures_dir),
        pv_from=args.pv_from,
        wind_turbines=args.wind_turbines,
        wind_wakes=args.wind_wakes,
        out_dir_farm_series=series_dir / args.year if series_on else None,
    )
    runner.run_month(MonthSpec(year=args.year, month_number=month_number, month_name=month_name))


if __name__ == "__main__":
    main()
