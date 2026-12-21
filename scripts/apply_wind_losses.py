#!/usr/bin/env python3
"""Write a new run root whose wind output carries the fixed 10 % loss (step 17).

    python scripts/apply_wind_losses.py --source <finished root> --dest <new root> [--years 2015 2025] [--jobs 4]

The model run has wake losses in its power curves but no other losses. This script applies
wind_losses.WIND_OTHER_LOSSES (output x 0.90; the only place the value is set) after the run:

- country series (country-aggregated-production/{year}/{mm}_{year}_pv_wind_country_timeseries.nc):
  wind_power_mw and wind_power_mw_2025 x 0.90; step 18 adds wind_power_mw_onshore and
  wind_power_mw_offshore (as-built, with the loss): offshore = the area's offshore farms of the
  month's per-farm series (installation_type), onshore = wind_power_mw - offshore
  (wind_losses.split_wind_by_type; onshore + offshore = wind_power_mw; checked). The month needs
  its per-farm series. The 2025-fleet total (wind_power_mw_2025) is not split: the grid holds the
  2025 fleet by type, but a grid cell is not an area (it mixes areas at borders), so a split of the
  2025-fleet country series needs the model to write it (a model change, not made);
- grid (per-farm-production/{year}/{mm}_{year}_pv_wind_grid.nc): wind_power_mw_onshore and
  wind_power_mw_offshore x 0.90;
- per-farm series (per-farm-series/{year}/{mm}_{year}_wind_farms.nc): wind_power_mw x 0.90; the PV
  per-row file is copied unchanged (every byte);
- factor files ({mm}_{year}_pv_wind_country_factors.csv in correction_factors_run/, correction_factors/
  or the series folders): Wind_Factor / 0.90 where the status is a ratio of observed to modelled
  energy (observed, historical_fallback), so a corrected series (model x factor) is unchanged; the
  placeholder 1.0 of the other statuses and every PV value stay.

PV variables, coordinates, attributes, chunking and compression stay as they are (the values are
read and written in time blocks; float32 stays float32); in the per-farm files xarray writes the
coordinate variables time and farm after the data variables (readers find variables by name). Each NetCDF file gets the
attributes wind_other_losses, wind_other_losses_factor, wind_other_losses_note and
wind_other_losses_source_root; the root gets WIND_LOSSES.json (source, value, months, files).

Guards: a source file that already carries the loss is refused, and so is a source root with
WIND_LOSSES.json (never applied twice); --dest must be a new folder outside --source (or a folder
this script started for the same source and value, which is resumed: finished files are kept). The
source root is only read. Only finished months are processed: the country series, the grid and a
factor file listing the same areas as the series must exist (a month the run is still writing is
skipped and listed). Figures and logs are not copied (the diagnostic figures show the run's wind).
--parts writes only some kinds of file (e.g. series factors, for a factor test root).

Python on cyclone: CERFRES_v1.2_env; HDF5_USE_FILE_LOCKING=FALSE is set (the source may be on a
shared drive that another job writes to).
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import datetime as dt
import json
import os
import shutil
import tempfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

os.environ.setdefault("HDF5_USE_FILE_LOCKING", "FALSE")

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
import wind_losses as wl  # noqa: E402

SERIES_DIR = "country-aggregated-production"
GRID_DIR = "per-farm-production"
FARM_DIR = "per-farm-series"
FACTOR_DIRS = ("correction_factors_run", "correction_factors")
TIME_BLOCK = 24   # hours per read/write block (the grid's chunk length in time)


def month_files(root: Path, year: int, month: int) -> dict[str, Path]:
    """The month's files of a root that exist (keys series, grid, wind_farms, pv_farms, factors_*)."""
    mm, y = f"{month:02d}", str(year)
    cand = {
        "series": root / SERIES_DIR / y / f"{mm}_{y}_pv_wind_country_timeseries.nc",
        "grid": root / GRID_DIR / y / f"{mm}_{y}_pv_wind_grid.nc",
        "wind_farms": root / FARM_DIR / y / f"{mm}_{y}_wind_farms.nc",
        "pv_farms": root / FARM_DIR / y / f"{mm}_{y}_pv_farms.nc",
    }
    for d in FACTOR_DIRS:
        cand[f"factors:{d}"] = root / d / y / f"{mm}_{y}_pv_wind_country_factors.csv"
    cand["factors:series"] = root / SERIES_DIR / y / "correction_factors" / f"{mm}_{y}_pv_wind_country_factors.csv"
    return {k: p for k, p in cand.items() if p.is_file()}


def finished(files: dict[str, Path]) -> tuple[bool, str]:
    """A month is finished when its series, grid and a factor file with the series' areas exist."""
    if "series" not in files or "grid" not in files:
        return False, "series or grid missing"
    fac = [p for k, p in files.items() if k.startswith("factors:")]
    if not fac:
        return False, "no factor file"
    import xarray as xr
    try:
        with xr.open_dataset(files["series"], engine="h5netcdf") as ds:
            areas = [str(a) for a in ds["area"].values]
        got = pd.read_csv(fac[0])["Area"].astype(str).tolist()
    except (OSError, ValueError, KeyError) as e:
        return False, f"unreadable ({type(e).__name__})"
    return (got == areas), ("" if got == areas else "factor file areas differ from the series")


def months_in(root: Path, years) -> list[tuple[int, int]]:
    out = []
    for yd in sorted((root / SERIES_DIR).glob("[0-9][0-9][0-9][0-9]")):
        y = int(yd.name)
        if years and not (years[0] <= y <= years[-1]):
            continue
        for f in sorted(yd.glob("[0-1][0-9]_*_pv_wind_country_timeseries.nc")):
            out.append((y, int(f.name[:2])))
    return out


def dest_path(src: Path, source: Path, dest: Path) -> Path:
    return dest / src.relative_to(source)


def _tmp_for(out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=out.parent, prefix=f".tmp_{out.stem}_", suffix=out.suffix)
    os.close(fd)
    return Path(name)


def time_chunk(src: Path) -> int:
    """The stored chunk length in time of the file's first chunked time variable (TIME_BLOCK if none),
    so the blocks read and written match the stored chunks."""
    import h5py
    with h5py.File(src, "r") as f:
        for k, d in f.items():
            # the time-varying variables are (time, ...) with two or three dimensions
            if isinstance(d, h5py.Dataset) and d.chunks and d.ndim >= 2 and "time" in f \
                    and d.shape[0] == f["time"].shape[0]:
                return int(d.chunks[0])
    return TIME_BLOCK


SPLIT_NOTE = ("as-built wind of the area by installation type, with the fixed loss (x {f:g}): offshore = the "
              "area's offshore farms of the per-farm series (installation_type), onshore = wind_power_mw - "
              "offshore, so onshore + offshore = wind_power_mw; added by scripts/apply_wind_losses.py (step 18). "
              "The 2025-fleet series (wind_power_mw_2025) is not split.")


def wind_split_arrays(series_src: Path, farms_src: Path, factor: float) -> tuple[dict, dict]:
    """The country series' as-built wind split by type (wl.split_wind_by_type) from the source's
    per-farm series, both x factor: ({variable: (time, area) array}, mismatch {area: MW})."""
    import xarray as xr
    with xr.open_dataset(series_src, engine="h5netcdf") as s, xr.open_dataset(farms_src, engine="h5netcdf") as fm:
        if not np.array_equal(s["time"].values, fm["time"].values):
            raise ValueError(f"{farms_src}: time axis differs from {series_src}")
        dtype = s["wind_power_mw"].dtype
        total = (s["wind_power_mw"].values * dtype.type(factor)).astype(dtype)   # as scale_netcdf writes it
        farms = fm["wind_power_mw"].values.astype(np.float64) * factor
        on, off, mismatch = wl.split_wind_by_type(total, farms, fm["area"].values, fm["installation_type"].values,
                                                  s["area"].values)
    return {wl.SPLIT_VARIABLES["onshore"]: on.astype(dtype), wl.SPLIT_VARIABLES["offshore"]: off.astype(dtype)}, mismatch


def scale_netcdf(src: Path, out: Path, factor: float, attrs: dict[str, str], expect_wind: set[str] | None = None,
                 add: dict | None = None) -> dict:
    """Copy one CERFRES NetCDF file with its wind variables x factor (time blocks); everything else as
    it is. add: {name: (time, area) array} new variables with the encoding of wind_power_mw (the
    split, step 18). Refuses a file that already carries the loss. Atomic (temporary file, then
    rename)."""
    import xarray as xr
    with xr.open_dataset(src, engine="h5netcdf", chunks={"time": time_chunk(src)}) as ds:
        wl.check_not_applied(ds.attrs, str(src))
        wind = [v for v in ds.data_vars if wl.is_wind_variable(v)]
        if expect_wind is not None and set(wind) != set(expect_wind):
            raise ValueError(f"{src}: wind variables {wind}, expected {sorted(expect_wind)}")
        new = ds.copy()
        for v in wind:
            enc, at = dict(ds[v].encoding), dict(ds[v].attrs)
            dtype = ds[v].dtype
            new[v] = (ds[v] * dtype.type(factor)).astype(dtype)
            new[v].attrs = {**at, "other_losses": f"x {factor:g} ({wl.ATTR} {wl.WIND_OTHER_LOSSES:g})"}
            new[v].encoding = enc
        for name, arr in (add or {}).items():
            ref = ds["wind_power_mw"]
            new[name] = (ref.dims, arr)
            new[name].attrs = {"units": ref.attrs.get("units", "MW"), "long_name": name.replace("_", " "),
                               "note": SPLIT_NOTE.format(f=factor),
                               "other_losses": f"x {factor:g} ({wl.ATTR} {wl.WIND_OTHER_LOSSES:g})"}
            new[name].encoding = {k: v for k, v in ref.encoding.items()
                                  if k in ("zlib", "complevel", "shuffle", "chunksizes", "_FillValue", "dtype")}
        new.attrs = {**ds.attrs, **attrs}
        tmp = _tmp_for(out)
        try:
            import dask
            with dask.config.set(scheduler="synchronous"):   # one core per month (--jobs months at once)
                new.to_netcdf(tmp, engine="h5netcdf")
            os.replace(tmp, out)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    return {"file": str(out), "wind_variables": wind}


def verify_netcdf(src: Path, out: Path, factor: float, full: bool, added: set[str] | None = None) -> list[str]:
    """Problems found (empty: none): same variables (plus the added ones), dims, dtypes, chunks and
    compression; wind = source x factor and everything else equal, on every value (full) or on the
    first, middle and last time block; added split variables: onshore + offshore = wind_power_mw and
    onshore, offshore >= 0 (within float rounding)."""
    import h5py
    import xarray as xr
    probs = []
    added = set(added or ())
    with h5py.File(src, "r") as a, h5py.File(out, "r") as b:
        # the same variables (xarray may write coordinates last; readers find variables by name)
        if set(a.keys()) | added != set(b.keys()):
            probs.append(f"variables {sorted(a.keys())} (+ {sorted(added)}) -> {sorted(b.keys())}")
        for k in a.keys():
            if k not in b or not isinstance(a[k], h5py.Dataset):
                continue
            da, db = a[k], b[k]
            for prop in ("shape", "dtype", "chunks", "compression", "compression_opts", "shuffle"):
                if getattr(da, prop) != getattr(db, prop):
                    probs.append(f"{k}: {prop} {getattr(da, prop)} -> {getattr(db, prop)}")
    with xr.open_dataset(src, engine="h5netcdf") as a, xr.open_dataset(out, engine="h5netcdf") as b:
        n = a.sizes.get("time", 0)
        blocks = [slice(0, n)] if full or n <= 3 * TIME_BLOCK else \
            [slice(0, TIME_BLOCK), slice(n // 2, n // 2 + TIME_BLOCK), slice(n - TIME_BLOCK, n)]
        for v in a.variables:
            if v not in b.variables:
                probs.append(f"{v} missing")
                continue
            for s in blocks:
                sel = {"time": s} if "time" in a[v].dims else {}
                x, y = a[v].isel(sel).values, b[v].isel(sel).values
                if wl.is_wind_variable(v):
                    want = x * x.dtype.type(factor)
                    if not np.array_equal(want, y, equal_nan=True):
                        probs.append(f"{v}: not source x {factor:g} (max diff {np.nanmax(np.abs(want - y)):.3g})")
                        break
                elif x.dtype.kind in "fc":
                    if not np.array_equal(x, y, equal_nan=True):
                        probs.append(f"{v}: changed")
                        break
                elif not np.array_equal(x, y):
                    probs.append(f"{v}: changed")
                    break
        if added:
            on, off = (b[wl.SPLIT_VARIABLES[t]].values.astype(np.float64) for t in ("onshore", "offshore"))
            tot = b["wind_power_mw"].values.astype(np.float64)
            tol = 1e-6 * max(1.0, float(np.nanmax(np.abs(tot))))
            if np.nanmax(np.abs(on + off - tot)) > tol:
                probs.append(f"onshore + offshore != wind_power_mw (max diff {np.nanmax(np.abs(on + off - tot)):.3g})")
            if min(np.nanmin(on), np.nanmin(off)) < -wl.SPLIT_NEGATIVE_TOLERANCE_MW:
                probs.append("negative onshore or offshore wind")
        for k, val in a.attrs.items():
            if k not in b.attrs or str(b.attrs[k]) != str(val):
                probs.append(f"attribute {k} changed")
        if not wl.applied(b.attrs):
            probs.append("loss attributes missing")
    return probs


PARTS = ("series", "grid", "wind_farms", "pv_farms", "factors")


def process_month(source: str, dest: str, year: int, month: int, losses: float, parts=PARTS) -> dict:
    """All files of one finished month (worker); parts: the kinds of file written (default all)."""
    source, dest = Path(source), Path(dest)
    f = wl.output_factor(losses)
    attrs = wl.loss_attrs(losses, str(source))
    files = month_files(source, year, month)
    rec = {"year": year, "month": month, "files": [], "warnings": [], "problems": []}
    for key, src in files.items():
        if key.split(":")[0] not in parts:
            continue
        out = dest_path(src, source, dest)
        if out.exists():
            rec["files"].append({"file": str(out), "kept": True})
            continue
        if key == "pv_farms":
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = _tmp_for(out)
            shutil.copyfile(src, tmp)
            os.replace(tmp, out)
            rec["files"].append({"file": str(out), "copied": True})
        elif key.startswith("factors:"):
            frame = pd.read_csv(src)
            scaled, warn = wl.scale_factor_table(frame, losses)
            rec["warnings"] += [f"{src.name}: {w}" for w in warn]
            tmp = _tmp_for(out)
            scaled.to_csv(tmp, index=False)
            os.replace(tmp, out)
            rec["files"].append({"file": str(out), "factors_scaled": int(frame["Wind_Status"].isin(wl.RATIO_STATUSES).sum())})
        else:
            expect = {"series": {"wind_power_mw", "wind_power_mw_2025"},
                      "grid": {"wind_power_mw_onshore", "wind_power_mw_offshore"},
                      "wind_farms": {"wind_power_mw"}}[key]
            add = None
            if key == "series":
                # step 18: the as-built wind by installation type, from the per-farm series
                if "wind_farms" not in files:
                    rec["problems"].append(f"{src}: no per-farm series for the month, onshore/offshore not added")
                    continue
                add, mismatch = wind_split_arrays(src, files["wind_farms"], f)
                rec["warnings"] += [f"{src.name}: {a}: per-farm sum differs from the series' total by up to "
                                    f"{d:.1f} MW (the split uses the series' total)" for a, d in mismatch.items()]
            rec["files"].append(scale_netcdf(src, out, f, attrs, expect, add=add))
            probs = verify_netcdf(src, out, f, full=(key != "grid"), added=set(add or ()))
            if probs:
                bad = out.with_name(out.name + ".FAILED")
                os.replace(out, bad)
                rec["problems"] += [f"{out}: {p}" for p in probs]
    return rec


def check_roots(source: Path, dest: Path, losses: float) -> None:
    s, d = source.resolve(), dest.resolve()
    if s == d or s in d.parents or d in s.parents:
        raise SystemExit(f"refused: --dest {d} must be outside --source {s} (the run's root is never changed)")
    if (s / wl.MANIFEST).exists():
        raise SystemExit(f"refused: {s} has {wl.MANIFEST}: its wind already carries the loss (never applied twice)")
    if d.exists() and any(d.iterdir()):
        m = d / wl.MANIFEST
        if not m.exists():
            raise SystemExit(f"refused: {d} exists, is not empty and was not started by this script")
        info = json.loads(m.read_text())
        if Path(info.get("source_root", "")).resolve() != s or float(info.get(wl.ATTR, -1)) != float(losses):
            raise SystemExit(f"refused: {d} was started for another source or loss ({m})")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Apply the fixed wind loss to a finished run root (new root)")
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--dest", type=Path, required=True)
    ap.add_argument("--years", type=int, nargs=2, default=None, metavar=("FIRST", "LAST"))
    ap.add_argument("--jobs", type=int, default=4, help="months processed at once (default 4)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--parts", nargs="+", choices=PARTS, default=list(PARTS),
                    help="kinds of file to write (default all; e.g. series factors for a factor test)")
    a = ap.parse_args(argv)
    a.losses = wl.WIND_OTHER_LOSSES   # set in wind_losses.py only
    check_roots(a.source, a.dest, a.losses)
    months = months_in(a.source, a.years)
    todo, skipped = [], []
    for y, m in months:
        ok, why = finished(month_files(a.source, y, m))
        (todo if ok else skipped).append((y, m) if ok else (y, m, why))
    print(f"{len(todo)} finished months, {len(skipped)} skipped: "
          + ", ".join(f"{y}-{m:02d} ({w})" for y, m, w in skipped), flush=True)
    if a.dry_run:
        return 0
    a.dest.mkdir(parents=True, exist_ok=True)
    manifest = a.dest / wl.MANIFEST
    info = json.loads(manifest.read_text()) if manifest.exists() else {
        "source_root": str(a.source.resolve()), wl.ATTR: a.losses, wl.ATTR_FACTOR: wl.output_factor(a.losses),
        "note": wl.note(a.losses), "script": "scripts/apply_wind_losses.py", "months": {}}
    info.setdefault("parts", [])
    info["parts"] = sorted(set(info["parts"]) | set(a.parts))
    info["wind_split"] = "country series: wind_power_mw_onshore, wind_power_mw_offshore (as-built, step 18)"
    info["updated"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    manifest.write_text(json.dumps(info, indent=1))
    problems = []
    import multiprocessing
    with ProcessPoolExecutor(max_workers=max(1, a.jobs), mp_context=multiprocessing.get_context("spawn")) as ex:
        futs = {ex.submit(process_month, str(a.source), str(a.dest), y, m, a.losses, tuple(a.parts)): (y, m)
                for y, m in todo}
        for fu in as_completed(futs):
            y, m = futs[fu]
            rec = fu.result()
            info["months"][f"{y}-{m:02d}"] = {"files": rec["files"], "warnings": rec["warnings"],
                                              "problems": rec["problems"]}
            problems += rec["problems"]
            print(f"{y}-{m:02d}: {len(rec['files'])} files"
                  + (f"; warnings: {rec['warnings']}" if rec["warnings"] else "")
                  + (f"; PROBLEMS: {rec['problems']}" if rec["problems"] else ""), flush=True)
            manifest.write_text(json.dumps(info, indent=1))
    if problems:
        print(f"FAILED: {len(problems)} problems (files renamed *.FAILED)", flush=True)
        return 1
    print("done", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
