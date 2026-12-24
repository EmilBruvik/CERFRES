#!/usr/bin/env python3
"""As-built 5.5 km grid (step 25): one file per month holding the fleet in operation that month.

The released grid (per-farm-production/{y}/{mm}_{y}_pv_wind_grid.nc) holds the fixed 2025 fleet in
every month. This script writes OUT_ROOT/asbuilt-grid/{y}/{mm}_{y}_asbuilt_grid.nc with the same grid,
time axis, variables, chunking and compression, for the as-built fleet of the month
(wind_fleet.in_operation: in operation on any day of the month). It reads the run's internal per-farm
files (per-farm-series/, never released) of a root holding the fixed wind loss
(scripts/apply_wind_losses.py). Every input must say it holds the loss: a root or file without it is
refused, and the loss is never applied here, so it cannot be applied twice.

- Wind (wind_power_mw_onshore / _offshore): each farm's as-built series from the per-farm wind file.
  With --wind-placement rows (the default; step 25 comparison in the README), the series is split over
  its rows' own cells by row capacity. The rows come from the fleet table of `inputs`, which must give
  every farm's register_ids with the farm's capacity. With centroid, the whole series goes to the
  farm's capacity-weighted centroid cell. The installation type and area are the farm's, as in the
  country series' onshore/offshore split.
- Utility solar (pv_power_mw): each row of the per-row PV file at its own cell. The file's power
  already includes the row's TZ-scaling multiplier and is used as it is.
- Distributed PV (pv_power_mw_distributed): the fixed grid's distributed PV of each cell, times the
  area's as-built / 2025 distributed PV in each hour (distributed_spread). The cells and population
  weights are those the run used (WorldPop rasters, pv_rooftop.area_rooftop). Cells of two areas
  are split between them. In hours where an area's 2025 distributed PV is zero, its as-built
  distributed PV is spread by population weight, so the area sums stay exact.
- Restricted sources (fleet_sources.restricted_mask, ENS Denmark): their rows are never placed at
  their own cells. A farm with any restricted row goes whole into the pool of its area and
  installation type. Each pool's hourly output is spread over the published cells where the fixed
  grid places the area's restricted rows of the 2025 fleet, with weights fixed in time: the cell's
  share of the pool's restricted 2025 capacity. If an area and type have no restricted 2025
  capacity, the weights are the cell shares of the area's whole 2025 capacity of that type (at the
  rows' published cells). The leakage argument is in docs/asbuilt_grid.md.
- Step 26: the published cells count restricted sites (fleet_sources.restricted_sites), at least k
  per cell and type. `inputs` takes the run's cells (which counted rows, before step 26) and merges
  each thinner cell whole into the nearest one of its zone and type; the pools use the merged cells,
  and the map (asbuilt-grid-internal/restricted_merge.json) lets build_release_archives.py merge the
  fixed grid the same way. The grid sums to the adjusted series
  (country-aggregated-production-adjusted/, adjust_restricted_series.py); where they differ from the
  model's, the difference is added to the zone's restricted pool with the pool's weights.

Subcommands:
  inputs   the fleet table and area cells -> OUT_ROOT/asbuilt-grid-internal/ (internal, never released)
  build    the monthly files (resumable: existing files are kept; atomic; parallel by month)
  verify   per-hour closure against the country series, NaN and negative values
  compare  an as-built file against the fixed grid (December 2025: the same fleet)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import types
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ.setdefault("HDF5_USE_FILE_LOCKING", "FALSE")
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import h5py
import netCDF4
import numpy as np
import pandas as pd
from scipy import sparse

import regenerate_distributed_grid as rdg
import wind_losses as wl

SERIES_DIR = "country-aggregated-production"
ADJUSTED_SERIES_DIR = "country-aggregated-production-adjusted"   # adjust_restricted_series.OUT_DIR
SERIES_RULE_ATTR = "restricted_series_rule"                      # adjust_restricted_series.ATTR
GRID_DIR = "per-farm-production"
FARM_DIR = "per-farm-series"
OUT_DIR = "asbuilt-grid"
INTERNAL_DIR = "asbuilt-grid-internal"      # fleet table, area cells and checks: never released
CHECKS_DIR = "checks"
INPUTS_NPZ = "inputs.npz"
INPUTS_JSON = "inputs.json"
OUT_SUFFIX = "_asbuilt_grid.nc"

ONSHORE, OFFSHORE = wl.SPLIT_VARIABLES["onshore"], wl.SPLIT_VARIABLES["offshore"]
PV, DIST = "pv_power_mw", rdg.DISTRIBUTED_VARIABLE
GRID_VARIABLES = (ONSHORE, OFFSHORE, PV, DIST)
BUCKET_VARIABLE = {"onshore": ONSHORE, "offshore": OFFSHORE}
WIND_PLACEMENTS = ("rows", "centroid")
DEFAULT_WIND_PLACEMENT = "rows"
FLEET_LABEL = "as-built fleet of the month"

# Closure of the grid sums against the country series: float32 cells and series.
TOLERANCE_MW = 5.0
TOLERANCE_RELATIVE = 1e-4
# An area's 2025 distributed PV below this in an hour (MW) counts as zero (population spreading).
DIST_ZERO_MW = 1e-3
# Snapshot entries that the fleet table does not read.
SNAPSHOT_KEYS_IGNORED = ("official_capacity_full",)

TABLE_KEYS = ("id", "capacity", "y", "x", "gy", "gx", "restricted", "fleet_2025", "area", "bucket", "farm",
              "site", "gy_run", "gx_run", "first", "last", "counted")
TEXT_KEYS = ("id", "area", "bucket", "farm", "site")
# Step 26: the run's published cells counted register rows; the release merges each published cell with
# fewer than k restricted sites into the nearest one of its zone and type with at least k (fleet_sources
# .published_cells with units=sites, start=the run's cells). The map (internal) is written by `inputs`
# and applied by build_release_archives.py; gy / gx of the table are the merged cells, gy_run / gx_run
# the run's.
MERGE_JSON = "restricted_merge.json"
PUBLISH_UNIT = "sites"
MERGE_RULE = ("Published cells of restricted sources hold at least {k} restricted sites (farms or register "
              "sites, each counted once) of the 2025 fleet per installation type; a cell with fewer is merged "
              "into the nearest published cell of the same zone and type (docs/asbuilt_grid.md)")

DESCRIPTIONS = {
    ONSHORE: "Onshore wind power of the as-built fleet of the month (farms in operation in the month), "
             "uncalibrated",
    OFFSHORE: "Offshore wind power of the as-built fleet of the month (farms in operation in the month), "
              "uncalibrated",
    PV: "Utility solar power (PV and solar thermal) of the geolocated farms of the as-built fleet of the "
        "month (rows in operation in the month), uncalibrated",
    DIST: "Distributed PV power of the as-built fleet of the month (non-geolocated component), "
          "uncalibrated. pv_power_mw + pv_power_mw_distributed sums to the country-series pv_power_mw.",
}
DIST_METHOD = ("the fixed grid's pv_power_mw_distributed of each cell x (the area's as-built distributed PV / "
               "its 2025 distributed PV) in each hour, the 2025 distributed PV as the run defines it "
               "(pv_power_mw_2025 - the 2025 utility solar of the area, at least 0); cells and WorldPop 2026 "
               "weights as in the fixed grid; a cell of two areas is split between them by population weight "
               "x the area's output per weight in its other cells, fitted to both areas' 2025 totals; hours "
               "with no 2025 distributed PV in the area: spread by population weight")
RESTRICTED_RULE = (
    "Rows of sources whose per-farm data may not be redistributed (ENS, Denmark; fleet_sources.restricted_mask) "
    "are never placed at their own cells. A farm with any such row goes whole into the pool of its zone and "
    "installation type. Each pool's hourly output is spread over the cells where the fixed grid places that "
    "zone's restricted rows of the 2025 fleet (published cells, each with at least {k} such sites per type), with weights "
    "fixed in time: the cell's share of the zone's restricted 2025 capacity of that type. Where a zone and type "
    "have no restricted 2025 capacity, the weights are the cell shares of all of the zone's 2025 capacity of "
    "that type. The grid holds no information on a restricted farm beyond the zone's hourly total of "
    "restricted output (docs/asbuilt_grid.md).")
APPROXIMATIONS = (
    "Wind ({placement}): {wind_text}. Restricted farms: spread with fixed weights (asbuilt_grid_restricted_rule), "
    "not at their own cells. Distributed PV: each cell keeps the hourly profile of its area's 2025 distributed PV "
    "(0.5 degree box profiles); only the area's hourly total follows the as-built fleet. Utility solar: rows at "
    "their own cells, as in the fixed grid.")
WIND_TEXT = {
    "rows": "each farm's output is split over its rows' cells by row capacity, so differences in weather and "
            "wakes between the rows of one farm are averaged",
    "centroid": "each farm's output is placed at its capacity-weighted centroid cell",
}


class InputError(ValueError):
    """An input is missing, inconsistent, or lacks the wind loss."""


# ----------------------------------------------------------------------------- paths

def month_paths(root: Path, year: int, month: int, series_root: Path | None = None) -> dict[str, Path]:
    """The month's inputs. series: the adjusted series (step 26, adjust_restricted_series.py --out-root,
    under series_root: the as-built grid's root, which is the loss root in production), which the grid
    sums to; series_model: the model's, from which the restricted pools' change is taken."""
    mm, y = f"{month:02d}", str(year)
    return {"wind": root / FARM_DIR / y / f"{mm}_{y}_wind_farms.nc",
            "pv": root / FARM_DIR / y / f"{mm}_{y}_pv_farms.nc",
            "grid": root / GRID_DIR / y / f"{mm}_{y}_pv_wind_grid.nc",
            "series": (series_root or root) / ADJUSTED_SERIES_DIR / y / f"{mm}_{y}_pv_wind_country_timeseries.nc",
            "series_model": root / SERIES_DIR / y / f"{mm}_{y}_pv_wind_country_timeseries.nc"}


def output_path(out_root: Path, year: int, month: int) -> Path:
    return out_root / OUT_DIR / str(year) / f"{month:02d}_{year}{OUT_SUFFIX}"


def checks_path(out_root: Path, year: int, month: int) -> Path:
    return out_root / INTERNAL_DIR / CHECKS_DIR / str(year) / f"{month:02d}_{year}_checks.json"


def _text(values) -> np.ndarray:
    return np.array([v.decode("utf-8") if isinstance(v, bytes) else str(v) for v in np.asarray(values).ravel()],
                    dtype=object)


def _attrs(obj) -> dict[str, str]:
    out = {}
    for k, v in obj.attrs.items():
        if k.startswith(("DIMENSION", "REFERENCE", "_Netcdf4", "_NCProperties", "CLASS", "NAME", "_FillValue")):
            continue
        out[k] = v.decode("utf-8") if isinstance(v, bytes) else (v if isinstance(v, str) else str(v))
    return out


def grid_digest(lat: np.ndarray, lon: np.ndarray) -> str:
    h = hashlib.md5()
    h.update(np.ascontiguousarray(lat, dtype=np.float64).tobytes())
    h.update(np.ascontiguousarray(lon, dtype=np.float64).tobytes())
    return h.hexdigest()


# ----------------------------------------------------------------------------- loss

def check_root(root: Path) -> None:
    """A root made by scripts/apply_wind_losses.py has its manifest; any other root is refused."""
    if not (root / wl.MANIFEST).is_file():
        raise InputError(f"{root} has no {wl.MANIFEST}: the as-built grid is built from a root with the wind "
                         "loss (scripts/apply_wind_losses.py) and never applies the loss itself")


def check_losses(paths: dict[str, Path]) -> str:
    """The loss factor (text) that every input of the month holds; raises InputError if one input lacks
    the loss (file attributes and the wind variables' other_losses) or the inputs differ."""
    want = {"wind": ("wind_power_mw",), "grid": (ONSHORE, OFFSHORE), "series": ("wind_power_mw", ONSHORE, OFFSHORE)}
    factors = {}
    for key, variables in want.items():
        with h5py.File(paths[key], "r") as f:
            g = _attrs(f)
            if not wl.applied(g) or wl.ATTR_FACTOR not in g:
                raise InputError(f"{paths[key]}: no wind loss in the file attributes ({wl.ATTR_FACTOR}); refused, the "
                                 "loss is never applied here")
            for v in variables:
                if v not in f or "other_losses" not in f[v].attrs:
                    raise InputError(f"{paths[key]}: {v} does not carry other_losses; refused")
            factors[key] = g[wl.ATTR_FACTOR]
    if len(set(factors.values())) != 1:
        raise InputError(f"wind loss differs between the inputs: {factors}")
    return next(iter(factors.values()))


# ----------------------------------------------------------------------------- inputs (fleet table)

def save_inputs(internal_dir: Path, table: dict, area_cells: dict[str, tuple], meta: dict,
                utility_cells: dict[str, tuple]) -> None:
    """Write the fleet table (TABLE_KEYS arrays, one entry per row), the distributed-PV cells
    {area: (flat cell, population weight)} and the 2025 utility-PV cells {area: (flat cell, capacity)}
    to internal_dir, atomically."""
    internal_dir.mkdir(parents=True, exist_ok=True)
    arrays = {f"t_{k}": np.asarray(table[k]) for k in TABLE_KEYS}
    for k in TEXT_KEYS:
        arrays[f"t_{k}"] = np.asarray(["" if v is None else v for v in table[k]], dtype=str)
    names = sorted(area_cells)
    for i, a in enumerate(names):
        c, w = area_cells[a]
        arrays[f"a{i}_cell"] = np.asarray(c, dtype=np.int64)
        arrays[f"a{i}_w"] = np.asarray(w, dtype=np.float64)
    unames = sorted(utility_cells)
    for i, a in enumerate(unames):
        c, w = utility_cells[a]
        arrays[f"u{i}_cell"] = np.asarray(c, dtype=np.int64)
        arrays[f"u{i}_w"] = np.asarray(w, dtype=np.float64)
    meta = dict(meta, areas=names, utility_areas=unames)
    tmp = internal_dir / f".tmp_{INPUTS_NPZ}"
    with open(tmp, "wb") as fout:
        np.savez_compressed(fout, **arrays)
    os.replace(tmp, internal_dir / INPUTS_NPZ)
    tmp = internal_dir / f".tmp_{INPUTS_JSON}"
    tmp.write_text(json.dumps(meta, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, internal_dir / INPUTS_JSON)


_INPUTS_CACHE: dict[str, dict] = {}


def load_inputs(internal_dir: Path) -> dict:
    key = str(internal_dir)
    if key not in _INPUTS_CACHE:
        meta = json.loads((internal_dir / INPUTS_JSON).read_text(encoding="utf-8"))
        with np.load(internal_dir / INPUTS_NPZ, allow_pickle=False) as z:
            if meta.get("publish_unit") != PUBLISH_UNIT or "t_site" not in z.files:
                raise InputError(f"{internal_dir}: inputs without restricted sites (before step 26); rerun `inputs`")
            table = {k: z[f"t_{k}"] for k in TABLE_KEYS}
            for k in TEXT_KEYS:
                table[k] = table[k].astype(object)
            cells = {a: (z[f"a{i}_cell"], z[f"a{i}_w"]) for i, a in enumerate(meta["areas"])}
            if "utility_areas" not in meta:
                raise InputError(f"{internal_dir}: inputs without the 2025 utility cells; rerun `inputs`")
            ucells = {a: (z[f"u{i}_cell"], z[f"u{i}_w"]) for i, a in enumerate(meta["utility_areas"])}
        table["restricted"] = table["restricted"].astype(bool)
        table["fleet_2025"] = table["fleet_2025"].astype(bool)
        table["counted"] = table["counted"].astype(bool)
        table["site"] = np.where(table["site"] == "", None, table["site"]).astype(object)
        table["index"] = pd.Index(table["id"])
        if not table["index"].is_unique:
            raise InputError("the fleet table has duplicate row ids")
        _INPUTS_CACHE[key] = {"meta": meta, "table": table, "area_cells": cells, "utility_cells": ucells}
    return _INPUTS_CACHE[key]


def cell_sites(table: dict, nx: int, gy: str = "gy", gx: str = "gx") -> pd.Series:
    """Restricted sites of the 2025 fleet per published cell and installation type."""
    m = table["restricted"] & table["fleet_2025"] & (np.asarray(table["capacity"]) > 0)
    if not m.any():
        return pd.Series(dtype=int)
    cells = np.asarray(table[gy])[m].astype(np.int64) * nx + np.asarray(table[gx])[m].astype(np.int64)
    return pd.Series(np.asarray(table["site"])[m]).groupby([cells, np.asarray(table["bucket"])[m]]).nunique()


def thin_published_cells(table: dict, nx: int, k: int) -> int:
    """Published cells and types holding 1 to k-1 restricted sites of the 2025 fleet (step 26 rule)."""
    n = cell_sites(table, nx)
    return int(((n > 0) & (n < k)).sum())


def merge_map(table: dict, nx: int, open_cells: dict[str, set]) -> list[tuple[str, int, int]]:
    """[(bucket, run cell, merged cell)] of the published cells whose restricted rows the site rule
    moves (table gy_run / gx_run -> gy / gx). Raises InputError unless every such cell moves whole:
    all restricted rows of the cell and type in the 2025 fleet (what the fixed grid holds; the pools
    use only these too) go to one cell, and no open row of the 2025 fleet of that type lies in it
    (open_cells: {bucket: flat cells})."""
    r = (np.asarray(table["restricted"]) & np.asarray(table["fleet_2025"])
         & (np.asarray(table["capacity"], dtype=float) > 0))
    run = np.asarray(table["gy_run"]).astype(np.int64) * nx + np.asarray(table["gx_run"]).astype(np.int64)
    new = np.asarray(table["gy"]).astype(np.int64) * nx + np.asarray(table["gx"]).astype(np.int64)
    frame = pd.DataFrame({"bucket": np.asarray(table["bucket"])[r], "run": run[r], "new": new[r]})
    targets = frame.groupby(["bucket", "run"])["new"].unique()
    out = []
    for (b, c), t in targets.items():
        if len(t) > 1 and c in set(t):
            raise InputError(f"a published {b} cell is split by the merge")
        if len(t) > 1:
            raise InputError(f"a published {b} cell is merged into {len(t)} cells")
        if int(t[0]) != int(c):
            if int(c) in open_cells.get(b, set()):
                raise InputError(f"a merged {b} cell also holds open rows of the 2025 fleet")
            out.append((str(b), int(c), int(t[0])))
    return sorted(out)


def save_merge(internal_dir: Path, moves: list, meta: dict) -> None:
    """The merge map (internal; build_release_archives.restricted_merge reads it)."""
    doc = {"rule": MERGE_RULE.format(k=meta["publish_min_rows"]), "unit": PUBLISH_UNIT,
           "unit_run": meta["publish_unit_run"], "k": meta["publish_min_rows"], "snapshots": meta["snapshots"],
           "grid_digest": meta["grid_digest"], "grid_shape": meta["grid_shape"],
           "moves": [{"bucket": b, "variable": BUCKET_VARIABLE[b], "from": f, "to": t} for b, f, t in moves]}
    internal_dir.mkdir(parents=True, exist_ok=True)
    tmp = internal_dir / f".tmp_{MERGE_JSON}"
    tmp.write_text(json.dumps(doc, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, internal_dir / MERGE_JSON)


def published_farm_counts(table: dict, nx: int, gy: str = "gy", gx: str = "gx") -> dict[str, int]:
    """How many published cells and types hold restricted 2025 rows of 1, 2 or >= 3 sites (counts)."""
    n = cell_sites(table, nx, gy, gx)
    return {"cells": int(len(n)), "cells_1_site": int((n == 1).sum()), "cells_2_sites": int((n == 2).sum()),
            "cells_3plus_sites": int((n >= 3).sum())}


def population_area_cells(lat2d: np.ndarray, lon2d: np.ndarray, indexer) -> tuple[dict, list[str]]:
    """{area: (flat cell, population weight)} as the run computed them (MonthlyRunner's
    _country_population_cell_weights and _area_rooftop, without a runner), and the areas without."""
    import xarray as xr
    import weather_energy_monthly as wem

    R = wem.MonthlyRunner
    stub = types.SimpleNamespace()
    stub.population_distribution_dir = R._get_population_distribution_dir(stub)
    stub.population_raster_files = R._index_population_raster_files(stub)
    stub._population_weights_cache = {}
    stub._country_population_cell_weights = lambda country, ind: R._country_population_cell_weights(stub, country, ind)
    pv_ds = {"latitude": xr.DataArray(lat2d), "longitude": xr.DataArray(lon2d)}
    nx = lat2d.shape[1]
    out, missing = {}, []
    for country, code in zip(wem.countries_tracker, wem.countries_codes):
        rt = R._area_rooftop(stub, country, code, pv_ds, indexer)
        if rt is None:
            missing.append(code)
            continue
        cell = rt.cell_y.astype(np.int64) * nx + rt.cell_x.astype(np.int64)
        frame = pd.DataFrame({"c": cell, "w": rt.cell_w}).groupby("c", sort=True)["w"].sum()
        out[code] = (frame.index.to_numpy(np.int64), frame.to_numpy(np.float64))
    return out, missing


def utility_area_cells(indexer, nx: int) -> dict[str, tuple]:
    """{area: (flat cell, 2025 capacity x 2025 multiplier)} of the 2025 utility PV fleet as the run
    selects and places it (PVCalculator: load_pv_tracker, select_pv_fleet, in_pv_fleet_2025, own cell)."""
    import pv_regional_scaling as prs
    import weather_energy_monthly as wem
    import wind_fleet

    main = wem.load_pv_tracker(verbose=False)
    dist = wem.load_distributed_pv_tracker(verbose=False)
    scaling = prs.get_scaling(main)
    out = {}
    for country, code in zip(wem.countries_tracker, wem.countries_codes):
        df, _ = wem.select_pv_fleet(main, dist, country, code)
        if not len(df):
            continue
        m = np.asarray(wind_fleet.in_pv_fleet_2025(df, wem.pv_statuses(country)), dtype=bool)
        if not m.any():
            continue
        cap = pd.to_numeric(df["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy(float)
        w = np.maximum(cap * prs.multiplier_2025(df, scaling), 1e-9)[m]
        lat = pd.to_numeric(df["Latitude"], errors="coerce").to_numpy(float)[m]
        lon = pd.to_numeric(df["Longitude"], errors="coerce").to_numpy(float)[m]
        y, x = indexer.map_points(lat, lon)
        s = pd.Series(w).groupby(y.astype(np.int64) * nx + x.astype(np.int64)).sum()
        out[code] = (s.index.to_numpy(np.int64), s.to_numpy(np.float64))
    return out


def make_inputs(source_root: Path, out_root: Path, grid_file: Path | None = None) -> dict:
    """The fleet table of the run (load_wind_tracker, as WindCalculator loads it) with each row's own
    and published cell, and the distributed-PV cells of every area, to OUT_ROOT/asbuilt-grid-internal."""
    import bidding_zones
    import config
    import fleet_sources
    import provenance
    import weather_energy_monthly as wem
    import wind_farms
    import wind_fleet

    t0 = time.time()
    check_root(source_root)
    if grid_file is None:
        grids = sorted((source_root / GRID_DIR).glob("*/*_pv_wind_grid.nc"))
        if not grids:
            raise InputError(f"no fixed grid file under {source_root / GRID_DIR}")
        grid_file = grids[-1]
    with h5py.File(grid_file, "r") as g:
        lat, lon = g["latitude"][()], g["longitude"][()]
    ny, nx = lat.shape
    indexer = wem.GridIndexer(lat, lon)

    df, _ = wem.load_wind_tracker(verbose=False)
    ids = df[wind_fleet.ID_COL].astype(str).to_numpy()
    cap = pd.to_numeric(df["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy(float)
    rlat = pd.to_numeric(df["Latitude"], errors="coerce").to_numpy(float)
    rlon = pd.to_numeric(df["Longitude"], errors="coerce").to_numpy(float)
    ok = np.isfinite(rlat) & np.isfinite(rlon)
    y = np.full(len(df), -1, dtype=np.int64)
    x = np.full(len(df), -1, dtype=np.int64)
    y[ok], x[ok] = indexer.map_points(rlat[ok], rlon[ok])
    restricted = fleet_sources.restricted_mask(df)
    fleet_2025 = np.asarray(wind_fleet.in_fleet_2025(df), dtype=bool)
    farm = wind_farms.farm_groups(df).to_numpy().astype(str)
    site = fleet_sources.restricted_sites(df, farm=farm)
    unit_run = run_publish_unit(grid_file)
    gy, gx = y.copy(), x.copy()
    gy_run, gx_run = y.copy(), x.copy()
    if restricted.any():
        # the run's published cells (its unit), then merged whole to the site rule
        fleet_sources.add_publish_coordinates(df, states=[fleet_2025], zone_col=wem.BIDDING_ZONE_COL,
                                              verbose=False, unit=unit_run)
        rlat_run, rlon_run = fleet_sources.published_coordinates(df)
        gy_run[restricted], gx_run[restricted] = indexer.map_points(rlat_run[restricted], rlon_run[restricted])
        pc = fleet_sources.published_cells(df, states=[fleet_2025], zone_col=wem.BIDDING_ZONE_COL, units=site,
                                           start=(rlat_run, rlon_run))
        gy[restricted], gx[restricted] = indexer.map_points(pc.lat[restricted], pc.lon[restricted])
    codes = dict(zip(wem.countries_tracker, wem.countries_codes))
    zone = (df[wem.BIDDING_ZONE_COL] if wem.BIDDING_ZONE_COL in df.columns
            else pd.Series(None, index=df.index)).astype(object)
    area = np.where(df["Country/Area"].isin(bidding_zones.COUNTRY_ZONES).to_numpy(), zone.to_numpy(),
                    df["Country/Area"].map(codes).to_numpy())
    area = np.array(["" if not isinstance(a, str) else a for a in area], dtype=object)
    table = {"id": ids, "capacity": cap, "y": y, "x": x, "gy": gy, "gx": gx, "restricted": restricted,
             "fleet_2025": fleet_2025, "area": area,
             "bucket": np.asarray(wind_farms.bucket(df["Installation Type"]), dtype=object),
             "farm": farm, "site": site, "gy_run": gy_run, "gx_run": gx_run}
    # operating periods (wind_fleet.in_operation), for adjust_restricted_series.py
    first, last, counted = wind_fleet.operating_period(df)
    table.update(first=np.asarray(first, dtype="datetime64[D]"), last=np.asarray(last, dtype="datetime64[D]"),
                 counted=np.asarray(counted, dtype=bool))
    if len(set(ids)) != len(ids):
        raise InputError("the fleet table has duplicate row ids")
    k = fleet_sources.publish_min_rows()
    thin = thin_published_cells(table, nx, k)
    if thin:
        raise InputError(f"{thin} published cells hold fewer than {k} restricted 2025 sites")
    open25 = ~restricted & fleet_2025 & (cap > 0) & (y >= 0)
    open_cells = {b: set((y[open25 & (table["bucket"] == b)] * nx + x[open25 & (table["bucket"] == b)]).tolist())
                  for b in BUCKET_VARIABLE}
    moves = merge_map(table, nx, open_cells)

    farm_r = pd.Series(restricted).groupby(table["farm"]).agg(["any", "all"])
    cells, missing = population_area_cells(lat, lon, indexer)
    ucells = utility_area_cells(indexer, nx)
    meta = {
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "builder_commit": provenance.git_commit(),
        "snapshots": provenance.snapshot_dates(),
        "grid_file": str(grid_file.relative_to(source_root)),
        "grid_digest": grid_digest(lat, lon), "grid_shape": [int(ny), int(nx)],
        "publish_min_rows": int(k), "publish_unit": PUBLISH_UNIT, "publish_unit_run": unit_run,
        "merged_cells": len(moves), "published_cells_run": published_farm_counts(table, nx, "gy_run", "gx_run"),
        "rows": int(len(ids)), "rows_restricted": int(restricted.sum()),
        "sites_restricted": int(len(set(site[restricted]))),
        "rows_without_coordinates": int((~ok).sum()),
        "farms": int(farm_r.shape[0]), "farms_restricted": int(farm_r["any"].sum()),
        "farms_mixed": int((farm_r["any"] & ~farm_r["all"]).sum()),
        "published_cells": published_farm_counts(table, nx),
        "areas_without_population_cells": missing,
        "population_dir": str(getattr(config, "SOLAR_POPULATION_DIR", "")),
        "seconds": round(time.time() - t0, 1),
    }
    meta["utility_cells"] = int(sum(len(c) for c, _ in ucells.values()))
    save_inputs(out_root / INTERNAL_DIR, table, cells, meta, ucells)
    save_merge(out_root / INTERNAL_DIR, moves, meta)
    return meta


def run_publish_unit(grid_file: Path) -> str:
    """The unit the run's published cells counted: its settings attribute (provenance.settings,
    step 26), "rows" for files written before."""
    import fleet_sources
    with h5py.File(grid_file, "r") as g:
        raw = g.attrs.get("cerfres_settings")
    if raw is None:
        return "rows"
    s = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else str(raw))
    return fleet_sources.publish_unit(s.get("publish_restricted_unit", "rows"))


# ----------------------------------------------------------------------------- reading

def read_wind_farms(path: Path) -> dict:
    import xarray as xr
    with xr.open_dataset(path) as ds:
        out = {"time": ds["time"].values, "power": np.asarray(ds["wind_power_mw"].values, dtype=np.float32),
               "capacity": np.asarray(ds["capacity_mw"].values, dtype=np.float64),
               "latitude": np.asarray(ds["latitude"].values, dtype=np.float64),
               "longitude": np.asarray(ds["longitude"].values, dtype=np.float64),
               "area": _text(ds["area"].values), "installation_type": _text(ds["installation_type"].values),
               "register_ids": _text(ds["register_ids"].values), "attrs": dict(ds.attrs)}
    return out


def read_pv_rows(path: Path) -> dict:
    import xarray as xr
    with xr.open_dataset(path) as ds:
        out = {"time": ds["time"].values, "power": np.asarray(ds["pv_power_mw"].values, dtype=np.float32),
               "latitude": np.asarray(ds["latitude"].values, dtype=np.float64),
               "longitude": np.asarray(ds["longitude"].values, dtype=np.float64),
               "id": _text(ds["id"].values), "area": _text(ds["area"].values),
               "distributed": np.asarray(ds["distributed_pv_power_mw"].values, dtype=np.float64),
               "distributed_area": list(_text(ds["distributed_area"].values)), "attrs": dict(ds.attrs)}
    return out


def read_series(path: Path) -> dict:
    import xarray as xr
    with xr.open_dataset(path) as ds:
        return {"time": ds["time"].values, "area": list(_text(ds["area"].values)),
                **{v: np.asarray(ds[v].values, dtype=np.float64) for v in (ONSHORE, OFFSHORE, PV, PV + "_2025")}}


def grid_time(path: Path) -> np.ndarray:
    import xarray as xr
    with xr.open_dataset(path) as ds:
        return ds["time"].values


# ----------------------------------------------------------------------------- wind placement

def pool_weights(table: dict, area: str, bucket: str, nx: int, k: int) -> tuple[np.ndarray, np.ndarray, str]:
    """(flat cells, weights summing to 1, rule) for the restricted pool of an area and installation
    type: the published cells of the pool's restricted 2025 rows by capacity ("restricted_2025"); else
    all of the area's 2025 rows of that type at their published cells ("fleet_2025"). Raises if neither
    exists or a published cell holds fewer than k restricted 2025 sites (the merged cells, step 26)."""
    base = (table["area"] == area) & (table["bucket"] == bucket) & table["fleet_2025"] & (table["capacity"] > 0)
    m, rule = base & table["restricted"], "restricted_2025"
    if m.any():
        cells = table["gy"][m].astype(np.int64) * nx + table["gx"][m].astype(np.int64)
        n = pd.Series(np.asarray(table["site"])[m]).groupby(cells).nunique()
        if ((n > 0) & (n < k)).any():
            raise InputError(f"restricted pool {area}/{bucket}: a published cell holds fewer than {k} restricted sites")
    else:
        m, rule = base, "fleet_2025"
        if not m.any():
            raise InputError(f"restricted pool {area}/{bucket}: no 2025 capacity to spread it over")
    cells = table["gy"][m].astype(np.int64) * nx + table["gx"][m].astype(np.int64)
    s = pd.Series(table["capacity"][m]).groupby(cells).sum()
    return s.index.to_numpy(np.int64), (s / s.sum()).to_numpy(np.float64), rule


def wind_entries(farms: dict, inputs: dict, placement: str, nx: int, centroid_cells=None) -> tuple[dict, dict]:
    """Per bucket ("onshore", "offshore"): (farm index, flat cell, weight) arrays, each farm's
    weights summing to 1; and counts. Raises InputError if a farm's register ids are not in the fleet
    table or their capacity is not the farm's."""
    if placement not in WIND_PLACEMENTS:
        raise ValueError(f"wind placement {placement!r}: one of {WIND_PLACEMENTS}")
    table, k = inputs["table"], int(inputs["meta"]["publish_min_rows"])
    F = len(farms["capacity"])
    buckets = np.asarray(farms["installation_type"], dtype=object)
    bad = sorted(set(buckets) - set(BUCKET_VARIABLE))
    if bad:
        raise InputError(f"unknown installation types {bad}")
    lists = [str(s).split(";") if str(s) else [] for s in farms["register_ids"]]
    lens = np.array([len(v) for v in lists], dtype=np.int64)
    if F and (lens == 0).any():
        raise InputError(f"{int((lens == 0).sum())} farms without register ids")
    flat = np.concatenate(lists) if F else np.array([], dtype=object)
    pos = table["index"].get_indexer(flat)
    if (pos < 0).any():
        raise InputError(f"{int((pos < 0).sum())} register ids of the per-farm file are not in the fleet table "
                         "(a different fleet table than the run's)")
    farm_of = np.repeat(np.arange(F), lens)
    cap_rows = table["capacity"][pos]
    cap_sum = np.bincount(farm_of, cap_rows, minlength=F)
    off = ~np.isclose(cap_sum, farms["capacity"], rtol=1e-4, atol=1e-3)
    if off.any():
        raise InputError(f"{int(off.sum())} farms whose rows' capacity is not the farm's capacity "
                         "(a different fleet table than the run's)")
    rest = table["restricted"][pos]
    n_rest = np.bincount(farm_of, rest.astype(float), minlength=F)
    farm_restricted = n_rest > 0
    stats = {"farms": int(F), "farms_restricted": int(farm_restricted.sum()),
             "farms_mixed": int((farm_restricted & (n_rest < lens)).sum()), "pools": {}}

    fi, ci, wi = [], [], []
    open_rows = ~farm_restricted[farm_of]
    if placement == "rows":
        if (table["y"][pos][open_rows] < 0).any():
            raise InputError("rows without coordinates in farms of the month")
        f_ = farm_of[open_rows]
        w = np.where(cap_sum[f_] > 0, cap_rows[open_rows] / np.where(cap_sum[f_] > 0, cap_sum[f_], 1.0),
                     1.0 / lens[f_])
        fi.append(f_)
        ci.append(table["y"][pos][open_rows].astype(np.int64) * nx + table["x"][pos][open_rows].astype(np.int64))
        wi.append(w)
    else:
        f_ = np.flatnonzero(~farm_restricted)
        fi.append(f_)
        ci.append(np.asarray(centroid_cells, dtype=np.int64)[f_])
        wi.append(np.ones(len(f_)))
    for key in sorted(set(zip(farms["area"][farm_restricted], buckets[farm_restricted]))):
        members = np.flatnonzero(farm_restricted & (farms["area"] == key[0]) & (buckets == key[1]))
        cells, w, rule = pool_weights(table, key[0], key[1], nx, k)
        stats["pools"][f"{key[0]}/{key[1]}"] = {"farms": int(len(members)), "cells": int(len(cells)), "rule": rule}
        fi.append(np.repeat(members, len(cells)))
        ci.append(np.tile(cells, len(members)))
        wi.append(np.tile(w, len(members)))
    fi, ci, wi = (np.concatenate(v) if v else np.array([]) for v in (fi, ci, wi))
    out = {}
    for b in BUCKET_VARIABLE:
        sel = buckets[fi.astype(np.int64)] == b if len(fi) else np.zeros(0, dtype=bool)
        out[b] = (fi[sel].astype(np.int64), ci[sel].astype(np.int64), wi[sel].astype(np.float64))
    return out, stats


def cell_series(power: np.ndarray, farm: np.ndarray, cell: np.ndarray, weight: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(flat cells, (time, cells) MW): sum over farms f of power[:, f] x weight at the farm's cells."""
    if not len(cell):
        return np.zeros(0, dtype=np.int64), np.zeros((power.shape[0], 0))
    cells, col = np.unique(cell, return_inverse=True)
    M = sparse.csr_matrix((weight, (farm, col)), shape=(power.shape[1], len(cells)))
    return cells, np.asarray((M.T @ np.asarray(power, dtype=np.float64).T).T)


# ----------------------------------------------------------------------------- distributed PV

IPF_ITERATIONS = 30


def area_utility(slabs, utility_cells: dict[str, tuple], areas: list[str], nyx: int) -> tuple[np.ndarray, float]:
    """The areas' 2025 utility solar (T, areas) from the fixed grid's pv_power_mw: each cell split
    between the areas whose 2025 rows it holds, by their capacity there (utility_cells: {area: (flat
    cell, capacity)}); and the fixed utility energy outside these cells (MWh, 0 expected)."""
    entries = [(c, w, i) for i, a in enumerate(areas) if a in utility_cells for c, w in [utility_cells[a]]]
    cells = np.concatenate([c for c, _, _ in entries]) if entries else np.zeros(0, np.int64)
    w = np.concatenate([w for _, w, _ in entries]) if entries else np.zeros(0)
    a = np.concatenate([np.full(len(c), i) for c, _, i in entries]) if entries else np.zeros(0, np.int64)
    uc, col = np.unique(cells, return_inverse=True)
    share = w / np.bincount(col, w, minlength=len(uc))[col]
    M = sparse.csr_matrix((share, (col, a)), shape=(len(uc), len(areas)))
    member = np.zeros(nyx, dtype=bool)
    member[uc] = True
    parts, outside = [], 0.0
    for _, slab in slabs:
        slab = np.asarray(slab, dtype=np.float64)
        parts.append(np.asarray((M.T @ slab[:, uc].T).T))
        outside += float(slab[:, ~member].sum())
    return np.concatenate(parts), outside


class DistributedSpread:
    """As-built distributed PV per cell from the fixed grid's (fixed_c(t)):

    as-built_c(t) = sum_a r_a(t) F_ac(t) (+ population spreading where D_a(t) = 0). F_ac is the area's
    part of the fixed cell value: fixed_c for a cell of one area. A cell of several areas starts from
    fixed_c x w_ac g_a(t) / sum_a' w_a'c g_a'(t), where g_a is the area's fixed output per population
    weight in its cells of one area. With d2025 (the areas' 2025 distributed PV, pv_power_mw_2025 -
    2025 utility, as the run defines it) these parts are then fitted (IPF) so that each area's parts
    add up to d2025 and each cell's to fixed_c. D_a(t) = sum_c F_ac(t) and r_a = as-built_a / D_a, so
    each area's cells sum to its as-built distributed PV."""

    def __init__(self, area_cells: dict[str, tuple], areas: list[str], asbuilt: np.ndarray, nyx: int,
                 d2025: np.ndarray | None = None):
        self.d2025 = None if d2025 is None else np.asarray(d2025, dtype=np.float64)
        self.areas = list(areas)
        A = len(self.areas)
        missing = [a for i, a in enumerate(self.areas) if a not in area_cells and np.any(asbuilt[:, i] > 0)]
        if missing:
            raise InputError(f"areas with as-built distributed PV but no cells: {missing}")
        self.cells = {i: area_cells[a] for i, a in enumerate(self.areas) if a in area_cells}
        c_all = np.concatenate([c for c, _ in self.cells.values()]) if self.cells else np.zeros(0, np.int64)
        a_all = np.concatenate([np.full(len(c), i) for i, (c, _) in self.cells.items()]) if self.cells else c_all
        w_all = np.concatenate([w for _, w in self.cells.values()]) if self.cells else np.zeros(0)
        count = np.bincount(c_all, minlength=nyx)
        one = count[c_all] == 1
        self.ex_cell, self.ex_area = c_all[one], a_all[one].astype(np.int64)
        self.ex_w = np.bincount(self.ex_area, w_all[one], minlength=A)
        self.sh_cells, self.sh_col = np.unique(c_all[~one], return_inverse=True)
        self.sh_area, self.sh_w = a_all[~one].astype(np.int64), w_all[~one]
        self.member = np.zeros(nyx, dtype=bool)
        self.member[c_all] = True
        self.asbuilt = np.asarray(asbuilt, dtype=np.float64)
        self.A = A

    def first_pass(self, slabs) -> None:
        """slabs: iterable of (start, (hours, nyx) fixed distributed PV)."""
        T = self.asbuilt.shape[0]
        E = np.zeros((T, self.A))
        S = np.zeros((T, len(self.sh_cells)))
        fixed_total = outside = 0.0
        Oex = sparse.csr_matrix((np.ones(len(self.ex_cell)), (np.arange(len(self.ex_cell)), self.ex_area)),
                                shape=(len(self.ex_cell), self.A))
        for start, slab in slabs:
            slab = np.asarray(slab, dtype=np.float64)
            h = slab.shape[0]
            E[start:start + h] = np.asarray((Oex.T @ slab[:, self.ex_cell].T).T)
            S[start:start + h] = slab[:, self.sh_cells]
            fixed_total += float(slab.sum())
            outside += float(slab[:, ~self.member].sum())
        g = np.divide(E, self.ex_w[None, :], out=np.zeros_like(E), where=self.ex_w[None, :] > 0)
        num = self.sh_w[None, :] * g[:, self.sh_area]                      # (T, entries)
        Osh = sparse.csr_matrix((np.ones(len(self.sh_col)), (np.arange(len(self.sh_col)), self.sh_col)),
                                shape=(len(self.sh_col), len(self.sh_cells)))
        den = np.asarray((Osh.T @ num.T).T)                                  # (T, shared cells)
        static = self.sh_w / np.bincount(self.sh_col, self.sh_w, minlength=len(self.sh_cells))[self.sh_col]
        pi = np.where(den[:, self.sh_col] > 0, num / np.where(den[:, self.sh_col] > 0, den[:, self.sh_col], 1.0),
                      static[None, :])
        F = S[:, self.sh_col] * pi                                            # (T, entries)
        Oa = sparse.csr_matrix((np.ones(len(self.sh_area)), (np.arange(len(self.sh_area)), self.sh_area)),
                               shape=(len(self.sh_area), self.A))
        by_area = lambda F_: np.asarray((Oa.T @ F_.T).T)                      # noqa: E731
        by_cell = lambda F_: np.asarray((Osh.T @ F_.T).T)                     # noqa: E731
        if self.d2025 is not None and len(self.sh_cells):
            H = np.maximum(self.d2025 - E, 0.0)       # each area's 2025 output in its shared cells
            for it in range(IPF_ITERATIONS + 1):
                cs = by_area(F)
                F = F * np.divide(H, cs, out=np.ones_like(cs), where=cs > 0)[:, self.sh_area]
                if it == IPF_ITERATIONS:
                    break                              # ends on the areas: their sums are exact
                rs = by_cell(F)
                F = F * np.divide(S, rs, out=np.ones_like(rs), where=rs > 0)[:, self.sh_col]
        self.F_sh = F
        self.D = E + by_area(F)
        ok = self.D > DIST_ZERO_MW
        self.r = np.divide(self.asbuilt, self.D, out=np.zeros_like(self.D), where=ok)
        self.fallback = np.where(ok, 0.0, self.asbuilt)
        self.Osh = Osh
        self.stats = {
            "fixed_mwh": fixed_total, "fixed_outside_area_cells_mwh": outside,
            "fixed_shared_cells_mwh": float(S.sum()), "shared_cells": int(len(self.sh_cells)),
            "asbuilt_mwh": float(self.asbuilt.sum()), "fallback_mwh": float(self.fallback.sum()),
            "fallback_area_hours": int((self.fallback > 0).sum()), "ratio": self.ratio_stats(),
            "method": "exact 2025 area totals (IPF in shared cells)" if self.d2025 is not None else
                      "2025 area totals estimated from the grid",
            "shared_cells_unassigned_mwh": float(S.sum() - self.F_sh.sum()),
        }
        if self.d2025 is not None:
            dev = np.abs(self.D - self.d2025).sum(axis=0) / np.maximum(self.d2025.sum(axis=0), 1e-9)
            self.stats["d2025_mwh"] = float(self.d2025.sum())
            self.stats["area_total_max_relative_deviation"] = float(dev[self.d2025.sum(axis=0) > 1.0].max(initial=0.0))

    def ratio_stats(self) -> dict:
        """Per area: how much r_a varies over the hours with a 2025 distributed output above 1 % of the
        area's peak (relative range (max - min) / mean)."""
        out = {}
        for i, a in enumerate(self.areas):
            d = self.D[:, i]
            if d.max() <= DIST_ZERO_MW or self.asbuilt[:, i].max() <= 0:
                continue
            keep = d > 0.01 * d.max()
            r = self.r[keep, i]
            out[a] = {"mean": float(r.mean()), "relative_range": float((r.max() - r.min()) / r.mean()) if r.mean() > 0 else 0.0}
        return out

    def slab(self, start: int, fixed: np.ndarray) -> np.ndarray:
        """(hours, nyx) as-built distributed PV for the hours from start; fixed: the same hours of the
        fixed grid."""
        fixed = np.asarray(fixed, dtype=np.float64)
        h = fixed.shape[0]
        t = slice(start, start + h)
        out = np.zeros_like(fixed)
        out[:, self.ex_cell] = fixed[:, self.ex_cell] * self.r[t][:, self.ex_area]
        if len(self.sh_cells):
            contrib = self.F_sh[t] * self.r[t][:, self.sh_area]
            out[:, self.sh_cells] = np.asarray((self.Osh.T @ contrib.T).T)
        for i in np.flatnonzero(self.fallback[t].any(axis=0)):
            c, w = self.cells[i]
            out[:, c] += self.fallback[t, i][:, None] * w[None, :]
        return out


# ----------------------------------------------------------------------------- build

_INDEXER: dict[str, object] = {}


def _indexer(lat: np.ndarray, lon: np.ndarray, digest: str):
    if digest not in _INDEXER:
        import weather_energy_monthly as wem
        _INDEXER.clear()
        _INDEXER[digest] = wem.GridIndexer(lat, lon)
    return _INDEXER[digest]


def check_provenance(wind: dict, pv: dict, grid_attrs: dict, meta: dict) -> None:
    commits = {wind["attrs"].get("cerfres_git_commit"), pv["attrs"].get("cerfres_git_commit"),
               grid_attrs.get("cerfres_git_commit")}
    if len(commits) != 1 or None in commits:
        raise InputError(f"the per-farm files and the fixed grid come from different runs: {commits}")
    for name, attrs in (("wind", wind["attrs"]), ("pv", pv["attrs"])):
        snaps = json.loads(attrs.get("cerfres_snapshots", "{}"))
        a = {k: v for k, v in snaps.items() if k not in SNAPSHOT_KEYS_IGNORED}
        b = {k: v for k, v in meta["snapshots"].items() if k not in SNAPSHOT_KEYS_IGNORED}
        if a != b:
            diff = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
            raise InputError(f"per-farm {name} file read other register snapshots than the fleet table: {diff}")
    if str(pv["attrs"].get("pv_distributed_profile")) != "population":
        raise InputError("distributed PV of the run is not on the population profile: area cells unknown")


def build_month(task: tuple) -> dict:
    year, month, source_root, out_root, placement = task[:5]
    internal = Path(task[5]) if len(task) > 5 and task[5] else out_root / INTERNAL_DIR
    out = output_path(out_root, year, month)
    rec = {"year": year, "month": month, "file": str(out)}
    if out.exists():
        rec["status"] = "exists"
        return rec
    t0 = time.time()
    check_root(source_root)
    paths = month_paths(source_root, year, month, series_root=out_root)
    missing = [str(p) for p in paths.values() if not p.is_file()]
    if missing:
        raise InputError(f"{year}-{month:02d}: missing inputs {missing}")
    factor = check_losses(paths)
    inputs = load_inputs(internal)
    meta = inputs["meta"]

    with h5py.File(paths["grid"], "r") as g:
        lat, lon = g["latitude"][()], g["longitude"][()]
        grid_attrs = _attrs(g)
        T, ny, nx = g[DIST].shape
    if grid_digest(lat, lon) != meta["grid_digest"]:
        raise InputError(f"{paths['grid']}: another grid than the fleet table's")
    gtime = grid_time(paths["grid"])
    wind, pv, series = read_wind_farms(paths["wind"]), read_pv_rows(paths["pv"]), read_series(paths["series"])
    for name, t in (("wind", wind["time"]), ("pv", pv["time"]), ("series", series["time"])):
        if not np.array_equal(np.asarray(t, dtype="datetime64[ns]"), np.asarray(gtime, dtype="datetime64[ns]")):
            raise InputError(f"{year}-{month:02d}: the {name} file's time axis differs from the grid's")
    check_provenance(wind, pv, grid_attrs, meta)
    import fleet_sources
    if fleet_sources.restricted_mask(pd.DataFrame({fleet_sources.ID_COL: pv["id"]})).any():
        raise InputError("restricted solar rows: not handled (none expected)")
    for name, arr in (("wind", wind["power"]), ("pv", pv["power"]), ("distributed", pv["distributed"])):
        if arr.size and (not np.all(np.isfinite(arr)) or arr.min() < 0):
            raise InputError(f"{year}-{month:02d}: NaN or negative values in the per-farm {name} power")

    nyx = ny * nx
    centroid = None
    if placement == "centroid" and len(wind["capacity"]):
        yy, xx = _indexer(lat, lon, meta["grid_digest"]).map_points(wind["latitude"], wind["longitude"])
        centroid = yy.astype(np.int64) * nx + xx.astype(np.int64)
    entries, wstats = wind_entries(wind, inputs, placement, nx, centroid)
    wind_cells = {b: cell_series(wind["power"], *entries[b]) for b in BUCKET_VARIABLE}
    del wind
    deltas = series_deltas(paths)
    wind_cells, wstats["pools_adjusted"] = add_pool_deltas(wind_cells, deltas, inputs["table"], nx,
                                                           int(meta["publish_min_rows"]))
    if len(pv["id"]):
        if not (np.all(np.isfinite(pv["latitude"])) and np.all(np.isfinite(pv["longitude"]))):
            raise InputError("solar rows without coordinates")
        yy, xx = _indexer(lat, lon, meta["grid_digest"]).map_points(pv["latitude"], pv["longitude"])
        pv_cells = cell_series(pv["power"], np.arange(len(pv["id"])), yy.astype(np.int64) * nx + xx, np.ones(len(pv["id"])))
    else:
        pv_cells = (np.zeros(0, dtype=np.int64), np.zeros((T, 0)))
    n_pv_rows = int(len(pv["id"]))
    # the areas' 2025 distributed PV as the run defines it: pv_power_mw_2025 - 2025 utility, >= 0
    # (distributed_pv_residual), the utility from the fixed grid's cells of each area
    dist_areas = pv["distributed_area"]
    with h5py.File(paths["grid"], "r", rdcc_nbytes=512 * 1024 * 1024) as g:
        u25, util_outside = area_utility(((s, g[PV][s:s + rdg.SLAB_HOURS].reshape(-1, nyx))
                                          for s in range(0, T, rdg.SLAB_HOURS)),
                                         inputs["utility_cells"], dist_areas, nyx)
    missing_areas = [a for a in dist_areas if a not in series["area"]]
    if missing_areas:
        raise InputError(f"distributed areas not in the country series: {missing_areas}")
    pv25 = series[PV + "_2025"][:, [series["area"].index(a) for a in dist_areas]]
    d2025 = np.maximum(pv25 - u25, 0.0)
    spread = DistributedSpread(inputs["area_cells"], dist_areas, pv["distributed"], nyx, d2025=d2025)
    del pv

    with h5py.File(paths["grid"], "r", rdcc_nbytes=512 * 1024 * 1024) as g:
        spread.first_pass((s, g[DIST][s:s + rdg.SLAB_HOURS].reshape(-1, nyx)) for s in range(0, T, rdg.SLAB_HOURS))

    out.parent.mkdir(parents=True, exist_ok=True)
    for stale in out.parent.glob(f".tmp_{out.stem}_*.nc"):
        stale.unlink()          # an earlier attempt of this month, by this script
    tmp = out.parent / f".tmp_{out.stem}_{os.getpid()}.nc"
    try:
        with h5py.File(paths["grid"], "r") as src:
            rdg.create_skeleton(src, tmp, shuffle=bool(src[DIST].shuffle), complevel=src[DIST].compression_opts)
        with netCDF4.Dataset(tmp, "r+") as ds:
            for name, text in DESCRIPTIONS.items():
                var = ds.variables[name]
                var.setncattr("description", text)
                var.setncattr("fleet", FLEET_LABEL)
                if "units" not in var.ncattrs():
                    var.setncattr("units", "MW")
            ds.variables[DIST].setncattr("distribution_method", DIST_METHOD)
            ds.setncatts(global_attrs(grid_attrs, meta, placement, factor, year, month, paths, source_root))
        with h5py.File(tmp, "r+") as dst, h5py.File(paths["grid"], "r", rdcc_nbytes=512 * 1024 * 1024) as g:
            for s in range(0, T, rdg.SLAB_HOURS):
                h = min(rdg.SLAB_HOURS, T - s)
                for b, (cells, values) in wind_cells.items():
                    dst[BUCKET_VARIABLE[b]][s:s + h] = _scatter(values[s:s + h], cells, h, nyx).reshape(h, ny, nx)
                dst[PV][s:s + h] = _scatter(pv_cells[1][s:s + h], pv_cells[0], h, nyx).reshape(h, ny, nx)
                fixed = g[DIST][s:s + h].reshape(h, nyx)
                dst[DIST][s:s + h] = spread.slab(s, fixed).astype(np.float32).reshape(h, ny, nx)
        os.replace(tmp, out)
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise
    rec.update({"status": "built", "seconds": round(time.time() - t0, 1), "wind": wstats,
                "wind_cells": {b: int(len(v[0])) for b, v in wind_cells.items()}, "pv_rows": n_pv_rows,
                "pv_cells": int(len(pv_cells[0])), "distributed": dict(spread.stats, fixed_utility_outside_area_cells_mwh=util_outside),
                "placement": placement})
    rec["checks"] = verify_month((year, month, source_root, out_root))
    write_checks(out_root, year, month, rec)
    return rec


def series_deltas(paths: dict) -> dict[tuple[str, str], np.ndarray]:
    """{(area, bucket): adjusted - model series} where the adjusted series (step 26) differ. Raises
    InputError if the adjusted series are missing or lack the rule attribute."""
    if not paths["series"].is_file():
        raise InputError(f"{paths['series']}: no adjusted series (adjust_restricted_series.py)")
    with h5py.File(paths["series"], "r") as f:
        if SERIES_RULE_ATTR not in f.attrs:
            raise InputError(f"{paths['series']}: not adjusted ({SERIES_RULE_ATTR} missing)")
    adj, mod = read_series(paths["series"]), read_series(paths["series_model"])
    if adj["area"] != mod["area"]:
        raise InputError("adjusted and model series list other areas")
    out = {}
    for b, v in BUCKET_VARIABLE.items():
        d = adj[v] - mod[v]
        for j in np.flatnonzero(np.abs(d).max(axis=0) > 0):
            out[(adj["area"][j], b)] = d[:, j]
    return out


def add_pool_deltas(wind_cells: dict, deltas: dict, table: dict, nx: int, k: int) -> tuple[dict, int]:
    """wind_cells with each delta (an area's adjusted - model series of one type, the output of its
    restricted sites counted as in operation) spread over the area's restricted pool cells by the pool
    weights (pool_weights), as the restricted farms are; values that round below 0 are set to 0."""
    for (area, b), d in sorted(deltas.items()):
        if not ((table["area"] == area) & (table["bucket"] == b) & table["restricted"]).any():
            raise InputError(f"adjusted series of an area and type without restricted rows")
        pc, pw, _ = pool_weights(table, area, b, nx, k)
        cells, values = wind_cells[b]
        allc = np.union1d(cells, pc)
        new = np.zeros((values.shape[0], len(allc)))
        new[:, np.searchsorted(allc, cells)] = values
        new[:, np.searchsorted(allc, pc)] += d[:, None] * pw[None, :]
        if new.min() < -1e-3:
            raise InputError(f"adjusted restricted pool below 0 ({new.min():.4f} MW)")
        wind_cells[b] = (allc, np.maximum(new, 0.0))
    return wind_cells, len(deltas)


def _scatter(values: np.ndarray, cells: np.ndarray, h: int, nyx: int) -> np.ndarray:
    out = np.zeros((h, nyx), dtype=np.float32)
    if len(cells):
        out[:, cells] = values
    return out


def global_attrs(grid_attrs: dict, meta: dict, placement: str, factor: str, year: int, month: int,
                 paths: dict, source_root: Path) -> dict:
    """The fixed grid's attributes (run provenance, wind loss), and the as-built grid's method."""
    import provenance
    with h5py.File(paths["series"], "r") as f:
        series_attrs = _attrs(f)
    out = {k: v for k, v in grid_attrs.items()}
    def _rel(p: Path) -> str:   # the adjusted series lie in the as-built root, the rest in the source root
        try:
            return str(p.relative_to(source_root))
        except ValueError:
            return f"{p.parent.parent.name}/{p.parent.name}/{p.name}"
    rel = {k: _rel(p) for k, p in paths.items()}
    out.update({
        "title": "CERFRES 5.5 km grid of the as-built fleet of the month, uncalibrated",
        "fleet": FLEET_LABEL,
        "year": str(year), "month_number": f"{month:02d}",
        "note": ("Uncalibrated: correction factors are not applied. The as-built grid sums in each hour to the "
                 "areas' as-built country series (wind_power_mw_onshore, wind_power_mw_offshore, pv_power_mw)."),
        "asbuilt_grid_method": (
            "Wind: the run's as-built series of each farm (wind_farms.farm_groups; farms in operation in the "
            "month, wind_fleet.in_operation), already with the fixed wind loss (x " + factor + "; never applied "
            "here), at its cells (asbuilt_grid_wind_placement). Utility solar: each register row in operation "
            "in the month at its own cell, times its TZ-scaling multiplier as in the run. Distributed PV: "
            + DIST_METHOD + "."),
        "asbuilt_grid_wind_placement": placement + ": " + WIND_TEXT[placement],
        "asbuilt_grid_restricted_rule": RESTRICTED_RULE.format(k=meta["publish_min_rows"]),
        "asbuilt_grid_publish_unit": meta["publish_unit"],
        "restricted_cells_rule": MERGE_RULE.format(k=meta["publish_min_rows"]),
        SERIES_RULE_ATTR: series_attrs.get(SERIES_RULE_ATTR, ""),
        "asbuilt_grid_approximations": APPROXIMATIONS.format(placement=placement, wind_text=WIND_TEXT[placement]),
        "asbuilt_grid_builder": "scripts/build_asbuilt_grid.py",
        "asbuilt_grid_builder_commit": provenance.git_commit(),
        "asbuilt_grid_fleet_table": (f"load_wind_tracker() of commit {meta['builder_commit']}, snapshots as "
                                     "cerfres_snapshots (checked); every farm's rows found with its capacity"),
        "asbuilt_grid_inputs": "; ".join(f"{k}: {v}" for k, v in rel.items()) + " (per-farm files: internal, not released)",
    })
    return out


def write_checks(out_root: Path, year: int, month: int, rec: dict) -> None:
    path = checks_path(out_root, year, month)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".tmp_{path.name}")
    tmp.write_text(json.dumps(rec, indent=1, sort_keys=True, default=str), encoding="utf-8")
    os.replace(tmp, path)


# ----------------------------------------------------------------------------- verify / compare

def verify_month(task: tuple) -> dict:
    """Per hour and variable, the grid sum against the country series (sum over areas): onshore and
    offshore wind, and pv_power_mw + pv_power_mw_distributed against pv_power_mw; also each solar
    variable against the per-farm file; NaN and negative values. Tolerance per hour: max(TOLERANCE_MW,
    TOLERANCE_RELATIVE x the expected value)."""
    year, month, source_root, out_root = task[:4]
    out = output_path(out_root, year, month)
    if not out.is_file():
        return {"pass": False, "missing": True, "nan": 0, "negative": 0}
    paths = month_paths(source_root, year, month, series_root=out_root)
    series = read_series(paths["series"])
    pv = read_pv_rows(paths["pv"])
    expected = {ONSHORE: series[ONSHORE].sum(axis=1), OFFSHORE: series[OFFSHORE].sum(axis=1),
                "solar": series[PV].sum(axis=1), PV: pv["power"].astype(np.float64).sum(axis=1),
                DIST: pv["distributed"].sum(axis=1)}
    got = {v: [] for v in GRID_VARIABLES}
    nan = neg = 0
    with h5py.File(out, "r", rdcc_nbytes=512 * 1024 * 1024) as f:
        T = f[DIST].shape[0]
        for s in range(0, T, rdg.SLAB_HOURS):
            for v in GRID_VARIABLES:
                a = f[v][s:s + rdg.SLAB_HOURS]
                nan += int(np.isnan(a).sum())
                neg += int((a < 0).sum())
                got[v].append(a.astype(np.float64).sum(axis=(1, 2)))
        attrs = _attrs(f)
    got = {v: np.concatenate(x) for v, x in got.items()}
    got["solar"] = got[PV] + got[DIST]
    rec = {"nan": nan, "negative": neg, "fleet_attr": attrs.get("fleet") == FLEET_LABEL}
    ok = nan == 0 and neg == 0 and rec["fleet_attr"]
    for v, e in expected.items():
        err = np.abs(got[v] - e)
        limit = np.maximum(TOLERANCE_MW, TOLERANCE_RELATIVE * np.abs(e))
        rec[v] = {"max_error_mw": float(err.max()), "max_relative_error": float(np.max(err / np.maximum(np.abs(e), 1.0))),
                  "energy_mwh": float(e.sum()), "pass": bool(np.all(err <= limit))}
        ok &= rec[v]["pass"]
    rec["pass"] = bool(ok)
    return rec


def compare(asbuilt: Path, fixed: Path, exclude_cells: np.ndarray | None = None) -> dict:
    """Per variable: sum over hours and cells of |as-built - fixed| / sum of fixed, and the same for
    the cells' monthly energy; with exclude_cells (flat) also without those cells."""
    res = {}
    with h5py.File(asbuilt, "r") as a, h5py.File(fixed, "r") as b:
        T, ny, nx = b[DIST].shape
        mask = np.ones(ny * nx, dtype=bool)
        if exclude_cells is not None and len(exclude_cells):
            mask[np.asarray(exclude_cells, dtype=np.int64)] = False
        for v in GRID_VARIABLES:
            absdiff = absdiff_kept = tot = tot_kept = 0.0
            ea = np.zeros(ny * nx)
            eb = np.zeros(ny * nx)
            for s in range(0, T, rdg.SLAB_HOURS):
                x = a[v][s:s + rdg.SLAB_HOURS].reshape(-1, ny * nx).astype(np.float64)
                y = b[v][s:s + rdg.SLAB_HOURS].reshape(-1, ny * nx).astype(np.float64)
                d = np.abs(x - y)
                absdiff += d.sum()
                absdiff_kept += d[:, mask].sum()
                tot += y.sum()
                tot_kept += y[:, mask].sum()
                ea += x.sum(axis=0)
                eb += y.sum(axis=0)
            res[v] = {"hourly_abs_diff_rel": absdiff / tot if tot else 0.0,
                      "hourly_abs_diff_rel_open_cells": absdiff_kept / tot_kept if tot_kept else 0.0,
                      "monthly_energy_abs_diff_rel": float(np.abs(ea - eb).sum() / eb.sum()) if eb.sum() else 0.0,
                      "energy_ratio": float(ea.sum() / eb.sum()) if eb.sum() else 0.0,
                      "fixed_mwh": float(eb.sum())}
    return res


def restricted_cells(inputs: dict, nx: int) -> np.ndarray:
    t = inputs["table"]
    m = t["restricted"] & t["fleet_2025"]
    return np.unique(t["gy"][m].astype(np.int64) * nx + t["gx"][m].astype(np.int64))


# ----------------------------------------------------------------------------- CLI

def _months(args) -> list[tuple[int, int]]:
    return [(y, m) for y in args.years for m in args.months]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("inputs", "build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--source-root", type=Path, required=True, help="root with the wind loss (apply_wind_losses.py)")
        s.add_argument("--out-root", type=Path, required=True, help="writes OUT_ROOT/asbuilt-grid and asbuilt-grid-internal")
        if name == "inputs":
            s.add_argument("--grid-file", type=Path, default=None)
        else:
            s.add_argument("--years", nargs="+", type=int, default=list(range(1995, 2026)))
            s.add_argument("--months", nargs="+", type=int, default=list(range(1, 13)))
            s.add_argument("--workers", type=int, default=2)
        if name == "build":
            s.add_argument("--wind-placement", choices=WIND_PLACEMENTS, default=DEFAULT_WIND_PLACEMENT)
    c = sub.add_parser("compare")
    c.add_argument("--asbuilt", type=Path, required=True)
    c.add_argument("--fixed", type=Path, required=True)
    c.add_argument("--internal", type=Path, default=None, help="asbuilt-grid-internal: excludes the published restricted cells too")
    args = p.parse_args(argv)

    if args.cmd == "inputs":
        meta = make_inputs(args.source_root, args.out_root, args.grid_file)
        print(json.dumps({k: v for k, v in meta.items() if k != "snapshots"}, indent=1))
        return 0
    if args.cmd == "compare":
        excl = None
        if args.internal is not None:
            with h5py.File(args.fixed, "r") as f:
                nx = f["x"].shape[0]
            excl = restricted_cells(load_inputs(args.internal), nx)
        print(json.dumps(compare(args.asbuilt, args.fixed, excl), indent=1))
        return 0
    if args.workers > 4:
        raise SystemExit("at most 4 workers")
    check_root(args.source_root)
    if args.cmd == "build":
        tasks = [(y, m, args.source_root, args.out_root, args.wind_placement) for y, m in _months(args)]
        fn = build_month
    else:
        tasks = [(y, m, args.source_root, args.out_root) for y, m in _months(args)]
        fn = verify_month
    failed = 0
    with ProcessPoolExecutor(max_workers=max(1, args.workers)) as pool:
        for (y, m, *_), rec in zip(tasks, pool.map(fn, tasks)):
            ok = rec.get("pass", rec.get("checks", {}).get("pass", rec.get("status") == "exists"))
            failed += not ok
            status = rec.get("status", "missing" if rec.get("missing") else "verified")
            print(f"{y}-{m:02d} {status} pass={ok} {rec.get('seconds', '')}", flush=True)
    print(f"{len(tasks)} months, {failed} failed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
