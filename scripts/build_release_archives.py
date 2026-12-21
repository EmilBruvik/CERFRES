#!/usr/bin/env python3
"""Combine a dataset's monthly files into one zip per year, and copy the release's data files.

Each zip holds the year's country series, grid and correction factors. Existing zips are skipped,
so an interrupted run can be restarted. Step 18: the country series must hold
wind_power_mw_onshore / wind_power_mw_offshore and the factor files the separate onshore and
offshore wind factors (check_wind_split; --allow-no-split builds without them). The repository files in RELEASE_DATA_FILES (the official
capacity tables and their README, from release 1.3.0; from step 19 also the ENTSO-E coverage table
and the invalid-observation list) and the root's factor QA table (qa/factor_qa_annual.csv, which must
have the coverage columns; --qa-table) are copied next to the zips, and every file is listed in
MD5SUMS.txt; scripts/publish_zenodo.py uploads the whole folder.

The tables are copied from data/, which holds the filtered tables (rows with Redistributable = yes
only; step 9): one path. A "no" row in data/ stops the build, and so does any value of a withheld
row of the full tables (outside git, official_tables.full_paths()) in a copied file; the full tables
are needed for that check, and data/ must equal their "yes" rows.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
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


def combine_grids(files: list[Path], output: Path) -> None:
    """Join monthly grids into one file with a uniform chunk layout.

    Time chunks differ between months of different length, so values are read and recompressed
    in 24-hour slabs. Every month has a whole number of days, so slabs match the output chunks.
    """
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
    variables = (*rdg.COPIED_VARIABLES, rdg.DISTRIBUTED_VARIABLE)
    with h5py.File(output, "r+") as dst:
        offset = 0
        for path, part in zip(files, time_parts):
            with h5py.File(path, "r", rdcc_nbytes=CHUNK_CACHE_BYTES) as src:
                for name in variables:
                    for start in range(0, len(part), rdg.SLAB_HOURS):
                        stop = start + rdg.SLAB_HOURS
                        dst[name][offset + start : offset + stop] = src[name][start:stop]
            offset += len(part)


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
# register-derived per-farm values, ENS (Denmark) among them, that may not be redistributed.
INTERNAL_FOLDERS = ("per-farm-series",)
# file names of the internal series: per-farm wind and (step 13 addendum) per-row utility PV
INTERNAL_NAMES = ("_wind_farms", "_pv_farms")
RELEASED_FOLDERS = ("country-aggregated-production", "per-farm-production", "correction_factors")


def release_inputs(root: Path, year: int) -> tuple[list[Path], list[Path], list[Path]]:
    """The year's monthly series, grids and factor files; raises ValueError if one of them lies in an
    internal folder (INTERNAL_FOLDERS), however it got there."""
    series = monthly_files(root / RELEASED_FOLDERS[0] / str(year), "_pv_wind_country_timeseries.nc")
    grids = monthly_files(root / RELEASED_FOLDERS[1] / str(year), "_pv_wind_grid.nc")
    factors = monthly_files(root / RELEASED_FOLDERS[2] / str(year), "_pv_wind_country_factors.csv")
    internal = [Path(os.path.realpath(root / d)) for d in INTERNAL_FOLDERS]
    for f in (*series, *grids, *factors):
        real = Path(os.path.realpath(f))
        if any(d == real or d in real.parents for d in internal) or any(s in f.name for s in INTERNAL_NAMES):
            raise ValueError(f"{f} is internal (per-farm series) and must not be released")
    return series, grids, factors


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


def build_year(task: tuple) -> tuple[int, str, int]:
    year, root, out_dir, version, tmp_root, *rest = task
    require_split = rest[0] if rest else True
    archive = out_dir / f"CERFRES_Europe_hourly_{year}_v{version}.zip"
    if not archive.exists():
        series, grids, factors = release_inputs(root, year)
        if require_split:
            probs = check_wind_split(series, factors)
            if probs:
                raise ValueError(f"{year}: no separate onshore/offshore wind (--allow-no-split to build "
                                 f"without): {probs[:3]} ({len(probs)} files)")

        with tempfile.TemporaryDirectory(prefix=f"cerfres_{year}_", dir=tmp_root) as tmp:
            tmp_dir = Path(tmp)
            series_out = tmp_dir / f"{year}_country_aggregated_uncalibrated.nc"
            grid_out = tmp_dir / f"{year}_per_farm_uncalibrated.nc"
            factors_out = tmp_dir / f"{year}_correction_factors_uncalibrated.csv"
            combine_netcdf(series, series_out)
            combine_grids(grids, grid_out)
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
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(build_year, tasks))

    data = copy_release_data(args.out, full_tables=full_tables, extra=[qa_table])
    with (args.out / "MD5SUMS.txt").open("w", encoding="utf-8") as fout:
        for year, md5, _ in sorted(results):
            fout.write(f"{md5}  CERFRES_Europe_hourly_{year}_v{args.version}.zip\n")
        for name, md5, _ in data:
            fout.write(f"{md5}  {name}\n")
    print(f"Total: {sum(size for _, _, size in results) / 1e9:.1f} GB in {len(results)} zips; "
          f"data files: {', '.join(name for name, _, _ in data)}", flush=True)


if __name__ == "__main__":
    main()
