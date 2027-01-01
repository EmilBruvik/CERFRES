#!/usr/bin/env python3
"""Combine a dataset's monthly files into one zip per year, and copy the release's data files.

Each zip holds the year's country series, grid and correction factors (ARCHIVE_MEMBERS). Existing zips are skipped,
so an interrupted run can be restarted. Step 18: the country series must hold
wind_power_mw_onshore / wind_power_mw_offshore and the factor files the separate onshore and
offshore wind factors (check_wind_split; --allow-no-split builds without them). The repository files in RELEASE_DATA_FILES (the official
capacity tables and their README, from release 1.3.0; from step 19 also the ENTSO-E coverage table
and the invalid-observation list) and the root's factor QA table (qa/factor_qa_annual.csv, which must
have the coverage columns; --qa-table) are copied next to the zips, and every file is listed in
MD5SUMS.txt; scripts/publish_zenodo.py uploads them.

Step 25: the yearly grid file's variables say that they hold the fixed 2025 fleet
(FIXED_GRID_DESCRIPTIONS). With --asbuilt-grid, a second zip per year holds the as-built grid
(ASBUILT_ARCHIVE, one file ASBUILT_MEMBER; scripts/build_asbuilt_grid.py). Every month must be labelled as
built, come from one build and have passed its checks. Internal folders (INTERNAL_FOLDERS: per-farm
series, the as-built grid's fleet table) never enter a zip.

The tables are copied from data/, which holds the filtered tables (rows with Redistributable = yes
only; step 9): one path. A "no" row in data/ stops the build, and so does any value of a withheld
row of the full tables (outside git, official_tables.full_paths()) in a copied file; the full tables
are needed for that check, and data/ must equal their "yes" rows.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import sys
import tempfile
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ.setdefault("HDF5_USE_FILE_LOCKING", "FALSE")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import h5py
import netCDF4
import numpy as np
import xarray as xr

import regenerate_distributed_grid as rdg
import wind_losses
from withheld_values import check_release_texts


CHUNK_CACHE_BYTES = 512 * 1024 * 1024
REPO = Path(__file__).resolve().parents[1]
# Repository files published as they are, next to the yearly zips (Emil's decision of 2026-12-06:
# the official-totals tables are published with the release, with data/official_capacity_README.md).
RELEASE_DATA_FILES = (
    "data/official_wind_capacity.csv",
    "data/official_pv_capacity.csv",
    "data/official_capacity_README.md",
    # step 19: the ENTSO-E coverage against Eurostat and the invalid observations derived from it
    "data/entsoe_coverage.csv",
    "data/entsoe_coverage_high.csv",
    "data/entsoe_coverage.json",
    "data/invalid_observations.csv",
)
# step 19: the factor QA table of the root (build_factor_qa.py annual) is released too; it must have
# the coverage columns
QA_TABLE = Path("qa") / "factor_qa_annual.csv"
QA_REQUIRED_COLUMNS = ("Area", "Technology", "Year", "coverage", "coverage_ratio", "factor_calculated_median")
# Columns left out of the released copy of the QA table: the modelled as-built capacity follows the
# official totals, some of them withheld (Terna, ENTSO-E NGC: Redistributable = no), and the two
# capacity factors on it would give it back (energy / (cf x hours))
QA_RELEASE_DROP_COLUMNS = ("asbuilt_capacity_mw", "modelled_cf", "entsoe_cf_on_modelled_capacity")


def check_qa_table(path: Path) -> list[str]:
    """Problems (empty: none) with the factor QA table to be released."""
    if not Path(path).is_file():
        return [f"{path}: missing (build_factor_qa.py annual --out {QA_TABLE})"]
    with Path(path).open("r", newline="", encoding="utf-8") as fin:
        header = next(csv.reader(fin))
    missing = [c for c in QA_REQUIRED_COLUMNS if c not in header]
    return [f"{path}: lacks {missing} (rerun build_factor_qa.py scan and annual, step 19)"] if missing else []


def copy_without_columns(src: Path, dst: Path, drop) -> None:
    """src's CSV to dst without the columns drop (the other cells unchanged, text for text)."""
    with Path(src).open("r", newline="", encoding="utf-8") as fin:
        rows = list(csv.reader(fin))
    keep = [i for i, c in enumerate(rows[0]) if c not in set(drop)]
    with Path(dst).open("w", newline="", encoding="utf-8") as fout:
        w = csv.writer(fout, lineterminator="\n")
        for r in rows:
            w.writerow([r[i] for i in keep])


# Tables published with Redistributable = yes rows only (step 6c, Emil's decision of 2026-12-06). Since
# step 9 (2026-12-07) data/ holds only those rows; the rows of sources whose terms forbid
# redistribution (Terna, ENTSO-E NGC, MAVIR, SEAI) are in the full tables outside git, which the
# pipeline reads, and are named in the README.
REDISTRIBUTABLE_COL = "Redistributable"
FILTERED_FILES = frozenset({"data/official_wind_capacity.csv", "data/official_pv_capacity.csv"})


def _read_decided(src: Path) -> tuple[list[str], list[dict]]:
    """The CSV's fields and rows; fails on a missing Redistributable column or a value other than
    yes / no, so a table without the decision is never published."""
    with src.open("r", newline="", encoding="utf-8") as fin:
        reader = csv.DictReader(fin)
        fields = reader.fieldnames or []
        if REDISTRIBUTABLE_COL not in fields:
            raise ValueError(f"{src}: no {REDISTRIBUTABLE_COL} column")
        rows = list(reader)
    bad = sorted({r[REDISTRIBUTABLE_COL] for r in rows} - {"yes", "no"})
    if bad:
        raise ValueError(f"{src}: {REDISTRIBUTABLE_COL} must be yes or no, found {bad[:5]}")
    return fields, rows


def redistributable_counts(src: Path) -> tuple[int, int]:
    """(rows with Redistributable = yes, rows with no) of the CSV src (checked as _read_decided)."""
    _, rows = _read_decided(src)
    yes = sum(r[REDISTRIBUTABLE_COL] == "yes" for r in rows)
    return yes, len(rows) - yes


def md5_of(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as fin:
        for block in iter(lambda: fin.read(1 << 24), b""):
            digest.update(block)
    return digest.hexdigest()


def default_full_tables() -> list[Path]:
    """The full official tables (official_tables.full_paths()); a release cannot be checked without them."""
    import official_tables

    paths = official_tables.full_paths()
    if paths is None:
        raise FileNotFoundError(
            "the full official capacity tables (outside git) are needed to check the release for withheld "
            f"values: none found under {official_tables.full_root()}; build them with "
            "scripts/fetch_official_capacity.py or set " + official_tables.config.OFFICIAL_CAPACITY_FULL_ENV)
    return [paths[official_tables.WIND], paths[official_tables.PV]]


def _yes_rows_text(path: Path) -> list[list[str]]:
    with path.open("r", newline="", encoding="utf-8") as fin:
        rows = list(csv.reader(fin))
    i = rows[0].index(REDISTRIBUTABLE_COL)
    return [rows[0]] + [r for r in rows[1:] if r[i] == "yes"]


def copy_release_data(out_dir: Path, repo: Path = REPO, files=RELEASE_DATA_FILES,
                      filtered=FILTERED_FILES, full_tables=None, extra=(),
                      drop_columns=None) -> list[tuple[str, str, int]]:
    """Copy each of files (paths relative to repo) to out_dir under its file name; returns
    (name, md5, bytes) per file. A missing file is an error: the release must not go without it.
    The files in filtered (data/'s official tables) must hold Redistributable = yes rows only, and
    must equal the "yes" rows of the full table of the same name + "_full" in full_tables, where one
    is given. full_tables (default: default_full_tables(), the full tables outside git) are the tables
    whose withheld rows the copies are checked against (check_release_texts). Raises ValueError (and
    removes the copies) on a "no" row, a filtered table that differs from its full table, or a
    withheld value in any copied file. extra: absolute paths copied the same way (the root's factor QA
    table, step 19); drop_columns {file name: columns} (default: the QA table without
    QA_RELEASE_DROP_COLUMNS) are left out of an extra file's copy."""
    if drop_columns is None:
        drop_columns = {QA_TABLE.name: QA_RELEASE_DROP_COLUMNS}
    full_tables = default_full_tables() if full_tables is None else [Path(p) for p in full_tables]
    full_by_name = {p.name: p for p in full_tables}
    out = []

    def fail(msg):
        for name, _, _ in out:
            (out_dir / name).unlink(missing_ok=True)
        raise ValueError(msg)

    for rel in files:
        src = repo / rel
        if not src.is_file():
            raise FileNotFoundError(f"release data file missing: {src}")
        dst = out_dir / src.name
        shutil.copyfile(src, dst)
        out.append((dst.name, md5_of(dst), dst.stat().st_size))
        if rel in filtered:
            kept, withheld = redistributable_counts(src)
            if withheld:
                fail(f"{src}: {withheld} rows with {REDISTRIBUTABLE_COL} = no; the repository's tables must be "
                     "the filtered ones (step 9: the full tables live outside git)")
            full = full_by_name.get(f"{src.stem}_full{src.suffix}")
            if full is not None and _yes_rows_text(src) != _yes_rows_text(full):
                fail(f"{src} differs from the Redistributable = yes rows of {full}; rebuild both with "
                     "scripts/fetch_official_capacity.py")
            print(f"{dst.name}: {kept} rows published (Redistributable = yes)", flush=True)
    for src in extra:
        src = Path(src)
        if not src.is_file():
            fail(f"release data file missing: {src}")
        dst = out_dir / src.name
        if src.name in drop_columns:
            copy_without_columns(src, dst, drop_columns[src.name])
        else:
            shutil.copyfile(src, dst)
        out.append((dst.name, md5_of(dst), dst.stat().st_size))
    leaks = check_release_texts([out_dir / name for name, _, _ in out], full_tables)
    if leaks:
        fail(f"{len(leaks)} withheld values in the release files: " + "; ".join(leaks[:10]))
    return out


def monthly_files(folder: Path, suffix: str) -> list[Path]:
    files = sorted(folder.glob(f"[0-9][0-9]_*{suffix}"))
    if len(files) != 12:
        raise ValueError(f"Expected 12 monthly files in {folder}, found {len(files)}")
    return files


# Global attributes of the monthly files that a yearly file does not carry: those that name one month or
# its input files, and the path of the source root on the server.
MONTH_ATTRS = ("month_number", "month_name", "restricted_series_source", "asbuilt_grid_inputs")
SERVER_PATH_ATTRS = (wind_losses.ATTR_SOURCE,)


def yearly_attrs(attrs: dict) -> dict:
    """The global attributes attrs of a monthly file without MONTH_ATTRS and SERVER_PATH_ATTRS."""
    return {k: v for k, v in attrs.items() if k not in (*MONTH_ATTRS, *SERVER_PATH_ATTRS)}


def combine_netcdf(files: list[Path], output: Path) -> None:
    combined = xr.open_mfdataset(
        [str(path) for path in files],
        combine="nested",
        concat_dim="time",
        data_vars="minimal",
        coords="minimal",
        compat="override",
        combine_attrs="override",
        chunks={"time": 24},
        engine="h5netcdf",
    )
    try:
        combined = combined.sortby("time")
        combined.attrs = yearly_attrs(combined.attrs)
        combined.to_netcdf(output, engine="h5netcdf")
    finally:
        combined.close()


def read_time_in_common_units(files: list[Path]) -> list[np.ndarray]:
    """Each monthly file counts time from its own start, so convert to the first file's units."""
    parts = []
    target_units = None
    target_calendar = None
    for path in files:
        with netCDF4.Dataset(path, "r") as src:
            var = src.variables["time"]
            if target_units is None:
                target_units, target_calendar = var.units, var.calendar
            dates = netCDF4.num2date(
                var[:].data, var.units, var.calendar, only_use_cftime_datetimes=False, only_use_python_datetimes=True
            )
            converted = netCDF4.date2num(dates, target_units, target_calendar)
            parts.append(np.rint(converted).astype(var.dtype))
    return parts


FIXED_GRID_DESCRIPTIONS = {
    # step 25: the run's monthly files (weather_energy_monthly.py, unchanged while the run goes on) call
    # pv_power_mw "As-built utility solar power ..." and the wind "Onshore/Offshore wind power only";
    # every variable of this grid holds the fixed 2025 fleet, so the yearly file says so.
    "pv_power_mw": "Utility solar power (PV and solar thermal) of the geolocated farms of the fixed 2025 fleet, "
                   "uncalibrated",
    "wind_power_mw_onshore": "Onshore wind power of the fixed 2025 fleet, uncalibrated",
    "wind_power_mw_offshore": "Offshore wind power of the fixed 2025 fleet, uncalibrated",
}


def _move_cells(arr: np.ndarray, moves: list[tuple[int, int, int, int]]) -> np.ndarray:
    """arr (time, y, x) with each (from y, from x, to y, to x) cell's values added to the target cell
    and the source set to 0. Sources are distinct and never targets (build_asbuilt_grid.merge_map)."""
    if not moves:
        return arr
    arr = np.array(arr, copy=True)
    fy, fx, ty, tx = (np.array(v, dtype=np.int64) for v in zip(*moves))
    vals = arr[:, fy, fx].copy()
    arr[:, fy, fx] = 0
    for j in range(len(fy)):
        arr[:, ty[j], tx[j]] += vals[:, j]
    return arr


def combine_grids(files: list[Path], output: Path, descriptions: dict[str, str] | None = None,
                  global_attrs: dict[str, str] | None = None, moves: list[dict] | None = None) -> None:
    """Join monthly grids into one file with a uniform chunk layout.

    Time chunks differ between months of different length, so values are read and recompressed
    in 24-hour slabs. Every month has a whole number of days, so slabs match the output chunks.
    The variables keep the first month's attributes. descriptions ({variable: text}) replaces their
    description, and global_attrs are set on the file (monthly global attributes are not copied).
    moves (step 26, restricted_merge): [{"variable", "from", "to"}] flat cells; each source cell's
    value moves whole to its target in that wind variable, so every zone, type and hour keeps its sum.
    """
    by_var: dict[str, list] = {}
    if moves:
        with h5py.File(files[0], "r") as first:
            nx = first[rdg.DISTRIBUTED_VARIABLE].shape[2]
        for mv in moves:
            if mv["variable"] not in MERGE_VARIABLES:
                raise ValueError(f"restricted merge of {mv['variable']}: only {MERGE_VARIABLES}")
            by_var.setdefault(mv["variable"], []).append(
                (mv["from"] // nx, mv["from"] % nx, mv["to"] // nx, mv["to"] % nx))
    time_parts = read_time_in_common_units(files)
    time_values = np.concatenate(time_parts)
    if not np.all(np.diff(time_values) > 0):
        raise ValueError(f"Time axis is not increasing across {files[0].parent}")

    with h5py.File(files[0], "r") as first:
        rdg.create_skeleton(
            first,
            output,
            shuffle=bool(first[rdg.DISTRIBUTED_VARIABLE].shuffle),
            complevel=first[rdg.DISTRIBUTED_VARIABLE].compression_opts,
            time_values=time_values,
        )
    if descriptions or global_attrs:
        with netCDF4.Dataset(output, "r+") as ds:
            for name, text in (descriptions or {}).items():
                ds.variables[name].setncattr("description", text)
            if global_attrs:
                ds.setncatts(dict(global_attrs))
    variables = (*rdg.COPIED_VARIABLES, rdg.DISTRIBUTED_VARIABLE)
    with h5py.File(output, "r+") as dst:
        offset = 0
        for path, part in zip(files, time_parts):
            with h5py.File(path, "r", rdcc_nbytes=CHUNK_CACHE_BYTES) as src:
                for name in variables:
                    for start in range(0, len(part), rdg.SLAB_HOURS):
                        stop = start + rdg.SLAB_HOURS
                        slab = src[name][start:stop]
                        if name in by_var:
                            slab = _move_cells(slab, by_var[name])
                        dst[name][offset + start : offset + stop] = slab
            offset += len(part)


# Step 26: the runs up to the 1.3.0 production run built the published cells of restricted sources from
# register rows; a cell must hold at least k restricted sites. build_asbuilt_grid.py `inputs` writes the
# map (internal) that merges each thinner cell whole into the nearest one of its zone and type;
# build_year applies it to the wind variables of the yearly grid and refuses a year without it.
MERGE_FILE = Path("asbuilt-grid-internal") / "restricted_merge.json"
MERGE_VARIABLES = ("wind_power_mw_onshore", "wind_power_mw_offshore")
MERGE_ATTR = "restricted_cells_rule"


def _settings_unit(attrs: dict) -> str:
    raw = attrs.get("cerfres_settings")
    if not raw:
        return "rows"
    return json.loads(raw).get("publish_restricted_unit", "rows")


def restricted_merge(root: Path, grids: list[Path], merge_root: Path | None = None) -> dict | None:
    """The merge map for the year's fixed grids (MERGE_FILE under merge_root, default root): None if
    the run counted sites already. Raises ValueError if the map is missing, or was made from another
    fleet table (register snapshots), grid or unit, or if the months disagree."""
    import build_asbuilt_grid as bag

    units = set()
    snaps = set()
    for g in grids:
        a = _file_attrs(g)
        units.add(_settings_unit(a))
        snaps.add(a.get("cerfres_snapshots", ""))
    if len(units) != 1 or len(snaps) != 1:
        raise ValueError(f"{grids[0].parent}: months of different runs (publish unit {sorted(units)})")
    unit = units.pop()
    if unit == "sites":
        return None
    path = (merge_root or root) / MERGE_FILE
    if not path.is_file():
        raise ValueError(f"{grids[0].parent}: the published cells count register rows ({unit}) and the "
                         f"restricted merge is missing ({path}; build_asbuilt_grid.py inputs)")
    doc = json.loads(path.read_text(encoding="utf-8"))
    probs = []
    if doc.get("unit_run") != unit or doc.get("unit") != "sites":
        probs.append(f"unit {doc.get('unit_run')} -> {doc.get('unit')}, the grids count {unit}")
    found = json.loads(snaps.pop() or "{}")
    a = {k: v for k, v in doc.get("snapshots", {}).items() if k not in bag.SNAPSHOT_KEYS_IGNORED}
    b = {k: v for k, v in found.items() if k not in bag.SNAPSHOT_KEYS_IGNORED}
    if a != b:
        probs.append("register snapshots differ from the grids'")
    with h5py.File(grids[0], "r") as f:
        if bag.grid_digest(f["latitude"][()], f["longitude"][()]) != doc.get("grid_digest"):
            probs.append("grid coordinates differ")
    if probs:
        raise ValueError(f"{path}: not the merge of these grids: " + "; ".join(probs))
    return doc


def combine_csv(files: list[Path], output: Path) -> None:
    writer = None
    fieldnames = None
    with output.open("w", newline="", encoding="utf-8") as fout:
        for path in files:
            with path.open("r", newline="", encoding="utf-8") as fin:
                reader = csv.DictReader(fin)
                if writer is None:
                    fieldnames = reader.fieldnames
                    writer = csv.DictWriter(fout, fieldnames=fieldnames)
                    writer.writeheader()
                elif reader.fieldnames != fieldnames:
                    raise ValueError(f"CSV columns differ in {path}")
                writer.writerows(reader)


# Folders of a run root that are never released (step 13): the per-farm wind series hold
# register-derived per-farm values, ENS (Denmark) among them, that may not be redistributed. Step 25:
# also the as-built grid's fleet table, area cells and checks (scripts/build_asbuilt_grid.py).
INTERNAL_FOLDERS = ("per-farm-series", "asbuilt-grid-internal")
# file names of the internal series: per-farm wind and (step 13 addendum) per-row utility PV
INTERNAL_NAMES = ("_wind_farms", "_pv_farms")
# step 26: the released country series are the adjusted ones (scripts/adjust_restricted_series.py); the
# model's series in country-aggregated-production/ are not released
RELEASED_FOLDERS = ("country-aggregated-production-adjusted", "per-farm-production", "correction_factors")
# written by regenerate_factors.py into the factor folder: the factors come from the adjusted series
FACTORS_MANIFEST = "FACTORS_SOURCE.json"
# Names of the files in each yearly zip: country series, grid, factors. Step 24: the grid (the 5.5 km
# grid of the fixed 2025 fleet, built from per-farm-production/) was {year}_per_farm_uncalibrated.nc up
# to 1.2.0; it never held series of individual farms, so it is now {year}_grid_uncalibrated.nc.
ARCHIVE_MEMBERS = (
    "{year}_country_aggregated_uncalibrated.nc",
    "{year}_grid_uncalibrated.nc",
    "{year}_correction_factors_uncalibrated.csv",
)


def release_inputs(root: Path, year: int) -> tuple[list[Path], list[Path], list[Path]]:
    """The year's monthly series, grids and factor files; raises ValueError if one of them lies in an
    internal folder (INTERNAL_FOLDERS), however it got there."""
    series = monthly_files(root / RELEASED_FOLDERS[0] / str(year), "_pv_wind_country_timeseries.nc")
    grids = monthly_files(root / RELEASED_FOLDERS[1] / str(year), "_pv_wind_grid.nc")
    factors = monthly_files(root / RELEASED_FOLDERS[2] / str(year), "_pv_wind_country_factors.csv")
    refuse_internal(root, (*series, *grids, *factors))
    return series, grids, factors


def check_restricted_series(root: Path, series: list[Path]) -> list[str]:
    """Problems (empty: none) with the series and factors of a release (step 26): the series must be
    the adjusted ones with no held case, and the factor folder must say it was computed from them."""
    import adjust_restricted_series as ars
    probs = ars.check_adjusted(root, series)
    manifest = root / RELEASED_FOLDERS[2] / FACTORS_MANIFEST
    if not manifest.is_file():
        probs.append(f"{manifest}: missing (regenerate_factors.py from a scan of the adjusted series)")
    elif not json.loads(manifest.read_text(encoding="utf-8")).get("series_adjusted"):
        probs.append(f"{manifest}: factors not computed from the adjusted series")
    return probs


def refuse_internal(root: Path, files) -> None:
    """Raises ValueError if one of files lies in an internal folder of root (INTERNAL_FOLDERS) or has
    an internal name (INTERNAL_NAMES), however it got there."""
    internal = [Path(os.path.realpath(root / d)) for d in INTERNAL_FOLDERS]
    for f in files:
        real = Path(os.path.realpath(f))
        if any(d == real or d in real.parents for d in internal) or any(s in Path(f).name for s in INTERNAL_NAMES):
            raise ValueError(f"{f} is internal (per-farm series) and must not be released")


# Step 25: the as-built grid (scripts/build_asbuilt_grid.py), one zip per year with one file, built on
# request (--asbuilt-grid) from ASBUILT_ROOT/asbuilt-grid/{year}/{mm}_{year}_asbuilt_grid.nc. Every month
# must have passed its checks (asbuilt-grid-internal/checks, read only) and come from the same build.
ASBUILT_FOLDER = "asbuilt-grid"
ASBUILT_SUFFIX = "_asbuilt_grid.nc"
ASBUILT_ARCHIVE = "CERFRES_Europe_hourly_asbuilt_grid_{year}_v{version}.zip"
ASBUILT_MEMBER = "{year}_asbuilt_grid_uncalibrated.nc"
ASBUILT_FLEET = "as-built fleet of the month"
ASBUILT_SAME_ATTRS = ("fleet", "asbuilt_grid_method", "asbuilt_grid_wind_placement", "asbuilt_grid_restricted_rule",
                      "asbuilt_grid_builder_commit", "cerfres_git_commit", "wind_other_losses_factor")


def _file_attrs(path: Path) -> dict[str, str]:
    with h5py.File(path, "r") as f:
        return {k: (v.decode("utf-8") if isinstance(v, bytes) else str(v)) for k, v in f.attrs.items()
                if not k.startswith("_")}


def asbuilt_inputs(root: Path, year: int) -> list[Path]:
    """The year's 12 monthly as-built grids; raises ValueError if one is internal, lacks the as-built
    label, differs from the others in its build, or did not pass its checks."""
    import build_asbuilt_grid as bag

    files = monthly_files(root / ASBUILT_FOLDER / str(year), ASBUILT_SUFFIX)
    refuse_internal(root, files)
    probs = []
    first = None
    for f in files:
        attrs = _file_attrs(f)
        if attrs.get("fleet") != ASBUILT_FLEET:
            probs.append(f"{f.name}: not an as-built grid (fleet = {attrs.get('fleet')!r})")
        same = {k: attrs.get(k) for k in ASBUILT_SAME_ATTRS}
        if first is None:
            first = same
        elif same != first:
            probs.append(f"{f.name}: built otherwise than {files[0].name}: "
                         f"{sorted(k for k in same if same[k] != first[k])}")
        month = int(f.name[:2])
        check = bag.checks_path(root, year, month)
        if not check.is_file() or not json.loads(check.read_text(encoding="utf-8")).get("checks", {}).get("pass"):
            probs.append(f"{f.name}: no passed check ({check.name})")
    if probs:
        raise ValueError(f"{year}: as-built grid not releasable: " + "; ".join(probs[:5]))
    return files


def build_asbuilt_year(task: tuple) -> tuple[int, str, int]:
    year, root, out_dir, version, tmp_root = task
    archive = out_dir / ASBUILT_ARCHIVE.format(year=year, version=version)
    if not archive.exists():
        files = asbuilt_inputs(root, year)
        attrs = yearly_attrs(_file_attrs(files[0]))
        attrs["year"] = str(year)
        with tempfile.TemporaryDirectory(prefix=f"cerfres_asbuilt_{year}_", dir=tmp_root) as tmp:
            grid_out = Path(tmp) / ASBUILT_MEMBER.format(year=year)
            combine_grids(files, grid_out, global_attrs=attrs)
            tmp_archive = Path(tmp) / archive.name
            with zipfile.ZipFile(tmp_archive, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
                zf.write(grid_out, arcname=grid_out.name)
            shutil.move(str(tmp_archive), archive)
    print(f"{archive.name} {archive.stat().st_size / 1e9:.2f} GB", flush=True)
    return year, md5_of(archive), archive.stat().st_size


SPLIT_SERIES_VARIABLES = ("wind_power_mw_onshore", "wind_power_mw_offshore")


def check_wind_split(series: list[Path], factors: list[Path]) -> list[str]:
    """Problems (empty: none) with the separate onshore and offshore wind of a release (step 18):
    every country series must hold wind_power_mw_onshore / wind_power_mw_offshore (a loss root of
    scripts/apply_wind_losses.py) and every factor file the columns of
    factor_history.RELEASE_FACTOR_FILE_COLUMNS (scripts/regenerate_factors.py)."""
    import factor_history as fh
    probs = []
    for path in series:
        with h5py.File(path, "r") as f:
            missing = [v for v in SPLIT_SERIES_VARIABLES if v not in f]
        if missing:
            probs.append(f"{path}: lacks {missing}")
    for path in factors:
        with path.open("r", newline="", encoding="utf-8") as fin:
            header = next(csv.reader(fin))
        if header != fh.RELEASE_FACTOR_FILE_COLUMNS:
            probs.append(f"{path}: columns {header}, expected {fh.RELEASE_FACTOR_FILE_COLUMNS}")
    return probs


def grid_attrs_for(merge: dict | None) -> dict[str, str]:
    """Global attributes of the yearly fixed grid: the published-cell rule of restricted sources."""
    import build_asbuilt_grid as bag
    import fleet_sources
    if merge is None:
        return {MERGE_ATTR: bag.MERGE_RULE.format(k=fleet_sources.publish_min_rows()) + "; applied in the run"}
    return {MERGE_ATTR: merge["rule"] + "; the run's cells were merged to it when this yearly file was made"}


def build_year(task: tuple) -> tuple[int, str, int]:
    year, root, out_dir, version, tmp_root, *rest = task
    require_split = rest[0] if rest else True
    merge_root = rest[1] if len(rest) > 1 else None
    archive = out_dir / f"CERFRES_Europe_hourly_{year}_v{version}.zip"
    if not archive.exists():
        series, grids, factors = release_inputs(root, year)
        if require_split:
            probs = check_wind_split(series, factors)
            if probs:
                raise ValueError(f"{year}: no separate onshore/offshore wind (--allow-no-split to build "
                                 f"without): {probs[:3]} ({len(probs)} files)")
        merge = restricted_merge(root, grids, merge_root)
        probs = check_restricted_series(root, series)
        if probs:
            raise ValueError(f"{year}: series not releasable: " + "; ".join(probs[:3]))

        with tempfile.TemporaryDirectory(prefix=f"cerfres_{year}_", dir=tmp_root) as tmp:
            tmp_dir = Path(tmp)
            series_out, grid_out, factors_out = (tmp_dir / name.format(year=year) for name in ARCHIVE_MEMBERS)
            combine_netcdf(series, series_out)
            combine_grids(grids, grid_out, descriptions=FIXED_GRID_DESCRIPTIONS, global_attrs=grid_attrs_for(merge),
                          moves=None if merge is None else merge["moves"])
            combine_csv(factors, factors_out)

            tmp_archive = tmp_dir / archive.name
            with zipfile.ZipFile(tmp_archive, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
                for path in (series_out, grid_out, factors_out):
                    zf.write(path, arcname=path.name)
            shutil.move(str(tmp_archive), archive)

    print(f"{archive.name} {archive.stat().st_size / 1e9:.2f} GB", flush=True)
    return year, md5_of(archive), archive.stat().st_size


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Dataset folder with the monthly files")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--years", nargs="+", type=int, default=list(range(1995, 2026)))
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--tmp", type=Path, default=None, help="Scratch folder for intermediate files")
    parser.add_argument("--allow-no-split", action="store_true",
                        help="build without the separate onshore/offshore wind (series and factors before step 18)")
    parser.add_argument("--qa-table", type=Path, default=None,
                        help=f"the factor QA table to release (default: ROOT/{QA_TABLE}; step 19)")
    parser.add_argument("--asbuilt-grid", action="store_true",
                        help="also build the as-built grid zips (step 25; scripts/build_asbuilt_grid.py)")
    parser.add_argument("--asbuilt-root", type=Path, default=None,
                        help=f"root holding {ASBUILT_FOLDER}/ (default: --root)")
    args = parser.parse_args()

    full_tables = default_full_tables()   # before the zips: the release check needs them
    qa_table = args.qa_table or args.root / QA_TABLE
    probs = check_qa_table(qa_table)
    if probs:
        raise SystemExit("; ".join(probs))
    args.out.mkdir(parents=True, exist_ok=True)
    tmp_root = args.tmp or args.out
    tmp_root.mkdir(parents=True, exist_ok=True)
    tasks = [(year, args.root, args.out, args.version, tmp_root, not args.allow_no_split) for year in args.years]
    asbuilt = []
    if args.asbuilt_grid:   # refused before any zip is built if a month is missing or not checked
        for year in args.years:
            if not (args.out / ASBUILT_ARCHIVE.format(year=year, version=args.version)).exists():
                asbuilt_inputs(args.asbuilt_root or args.root, year)
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(build_year, tasks))
        if args.asbuilt_grid:
            asbuilt = list(pool.map(build_asbuilt_year, [(year, args.asbuilt_root or args.root, args.out,
                                                          args.version, tmp_root) for year in args.years]))

    data = copy_release_data(args.out, full_tables=full_tables, extra=[qa_table])
    with (args.out / "MD5SUMS.txt").open("w", encoding="utf-8") as fout:
        for year, md5, _ in sorted(results):
            fout.write(f"{md5}  CERFRES_Europe_hourly_{year}_v{args.version}.zip\n")
        for year, md5, _ in sorted(asbuilt):
            fout.write(f"{md5}  {ASBUILT_ARCHIVE.format(year=year, version=args.version)}\n")
        for name, md5, _ in data:
            fout.write(f"{md5}  {name}\n")
    results = results + asbuilt
    print(f"Total: {sum(size for _, _, size in results) / 1e9:.1f} GB in {len(results)} zips; "
          f"data files: {', '.join(name for name, _, _ in data)}", flush=True)


if __name__ == "__main__":
    main()
