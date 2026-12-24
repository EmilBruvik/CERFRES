#!/usr/bin/env python3
"""Zone series in which no as-built minus 2025-fleet difference is one or two restricted sites (step 26).

The country series hold, per zone and hour, the wind of the as-built fleet of the month
(wind_power_mw, wind_power_mw_onshore, wind_power_mw_offshore) and of the fixed 2025 fleet
(wind_power_mw_2025; its offshore part is the fixed grid's wind_power_mw_offshore). Their
difference is the output of the farms not yet built or already retired (and the changed wakes of
farms of which only some rows run). Where, for a zone and installation type, that difference
would consist of one or two restricted sites (fleet_sources.restricted_sites: sources whose
per-farm data may not be redistributed) and no open farm, the sites count as in operation: the
as-built value of that type equals the 2025-fleet value in that month, in both directions (not yet
built, already retired). wind_power_mw is then the sum of the two types.

The cases are found here, at run time, from the fleet table of build_asbuilt_grid.py `inputs`
(asbuilt-grid-internal/, internal); nothing in the repository lists them. The internal list
(asbuilt-grid-internal/restricted_series_cases.json) holds each case with its change; the log
prints counts only. A case whose zone-month change exceeds MAX_CHANGE_PCT of the zone's as-built
wind energy is not applied ("held"); the release build refuses a root with held cases until a rule
for them is chosen.

Writes ROOT/country-aggregated-production-adjusted/{year}/{mm}_{year}_pv_wind_country_timeseries.nc
for every month (unchanged months as copies), with the attribute ATTR (the rule in general words).
The model's series (country-aggregated-production/) stay as they are; validation and the
benchmark read them. Correction factors, the factor QA table, the as-built grid and the release
read the adjusted folder. Order after a run: apply_wind_losses.py, build_asbuilt_grid.py inputs,
this script, build_factor_qa.py scan (of the adjusted folder), regenerate_factors.py,
build_factor_qa.py annual, build_asbuilt_grid.py build, verify_release.py, build_release_archives.py.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ.setdefault("HDF5_USE_FILE_LOCKING", "FALSE")
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import h5py
import netCDF4
import numpy as np

SERIES_DIR = "country-aggregated-production"
OUT_DIR = "country-aggregated-production-adjusted"
GRID_DIR = "per-farm-production"
CASES_JSON = "restricted_series_cases.json"
SUFFIX = "_pv_wind_country_timeseries.nc"
TOTAL, ONSHORE, OFFSHORE, FLEET_2025 = ("wind_power_mw", "wind_power_mw_onshore", "wind_power_mw_offshore",
                                        "wind_power_mw_2025")
BUCKETS = ("onshore", "offshore")
MAX_CHANGE_PCT = 2.0
MAX_SITES = 2
# below this (MW), a negative 2025 onshore part (2025 total - grid offshore, float32 grid) is rounding
NEGATIVE_TOLERANCE_MW = 0.5
ATTR = "restricted_series_rule"
RULE = ("Sources whose per-farm data may not be redistributed: in a month where the difference between a "
        "zone's as-built and 2025-fleet wind of one installation type would consist of one or two of their "
        "sites and no open farm, those sites count as in operation, so that the as-built value of that type "
        "equals the 2025-fleet value in that month (commissioning or retirement shifted by up to a few "
        "months; wind_power_mw is the sum of the types). The model's own series are not released.")


class AdjustError(ValueError):
    """An input is missing or inconsistent."""


def series_path(root: Path, year: int, month: int, folder: str = SERIES_DIR) -> Path:
    return root / folder / str(year) / f"{month:02d}_{year}{SUFFIX}"


def month_bounds(year: int, month: int) -> tuple[np.datetime64, np.datetime64]:
    lo = np.datetime64(f"{year:04d}-{month:02d}-01")
    return lo, (lo.astype("datetime64[M]") + np.timedelta64(1, "M")).astype("datetime64[D]") - np.timedelta64(1, "D")


def in_operation(table: dict, year: int, month: int) -> np.ndarray:
    """wind_fleet.in_operation from the table's operating periods (first, last, counted)."""
    lo, hi = month_bounds(year, month)
    first, last = table["first"], table["last"]
    starts = ~np.isnat(first) & (first <= hi)
    not_ended = np.isnat(last) | (last >= lo)
    return np.asarray(table["counted"], dtype=bool) & starts & not_ended


def month_cases(table: dict, year: int, month: int, max_sites: int = MAX_SITES) -> list[dict]:
    """[{area, bucket, sites, open_farms, case}] for every area with restricted rows and type whose
    as-built fleet of the month differs from the 2025 fleet (rows with capacity)."""
    cap = np.asarray(table["capacity"], dtype=float) > 0
    restricted = np.asarray(table["restricted"], dtype=bool)
    diff = (in_operation(table, year, month) ^ np.asarray(table["fleet_2025"], dtype=bool)) & cap
    area, bucket = np.asarray(table["area"]), np.asarray(table["bucket"])
    site, farm = np.asarray(table["site"]), np.asarray(table["farm"])
    out = []
    for a in sorted(set(area[restricted])):
        for b in BUCKETS:
            d = diff & (area == a) & (bucket == b)
            if not d.any():
                continue
            n_sites = len(set(site[d & restricted]))
            n_open = len(set(farm[d & ~restricted]))
            out.append({"area": str(a), "bucket": b, "sites": n_sites, "open_farms": n_open,
                        "case": 1 <= n_sites <= max_sites and n_open == 0})
    return out


def offshore_cells(table: dict, area: str, nx: int) -> np.ndarray:
    """Flat cells of the fixed (monthly) grid holding the area's 2025 offshore rows: restricted rows at
    the run's published cells (gy_run, gx_run), open rows at their own. Raises if a cell also holds
    2025 offshore rows of another area, or a row has no cell."""
    cap = np.asarray(table["capacity"], dtype=float) > 0
    m = np.asarray(table["fleet_2025"], dtype=bool) & cap & (np.asarray(table["bucket"]) == "offshore")
    r = np.asarray(table["restricted"], dtype=bool)
    cy = np.where(r, table["gy_run"], table["y"]).astype(np.int64)
    cx = np.where(r, table["gx_run"], table["x"]).astype(np.int64)
    mine = m & (np.asarray(table["area"]) == area)
    if (cy[mine] < 0).any():
        raise AdjustError(f"{area}: 2025 offshore rows without a grid cell")
    cells = np.unique(cy[mine] * nx + cx[mine])
    other = m & (np.asarray(table["area"]) != area) & (cy >= 0)
    if np.intersect1d(cells, cy[other] * nx + cx[other]).size:
        raise AdjustError(f"{area}: an offshore cell of the fixed grid also holds another area's rows")
    return cells


def grid_offshore(grid: Path, cells: np.ndarray, nx: int) -> np.ndarray:
    """(time,) the fixed grid's offshore wind summed over cells."""
    yy, xx = cells // nx, cells % nx
    with h5py.File(grid, "r", rdcc_nbytes=256 * 1024 * 1024) as g:
        v = g[OFFSHORE][:, yy.min():yy.max() + 1, xx.min():xx.max() + 1]
    return v[:, yy - yy.min(), xx - xx.min()].astype(np.float64).sum(axis=1)


def adjusted_values(series: dict, j: int, o25: np.ndarray, buckets: set) -> dict:
    """{variable: new hourly values} for area column j with the as-built of each bucket in buckets set
    to its 2025-fleet value (offshore o25; onshore the 2025 total - o25)."""
    on, off = series[ONSHORE][:, j], series[OFFSHORE][:, j]
    n25 = series[FLEET_2025][:, j] - o25
    if n25.min() < -NEGATIVE_TOLERANCE_MW:
        raise AdjustError(f"2025 onshore part negative ({n25.min():.2f} MW): offshore cells wrong")
    new_on = np.maximum(n25, 0.0) if "onshore" in buckets else on
    new_off = o25 if "offshore" in buckets else off
    return {ONSHORE: new_on, OFFSHORE: new_off, TOTAL: new_on + new_off}


def read_series(path: Path) -> dict:
    with h5py.File(path, "r") as f:
        out = {v: f[v][()].astype(np.float64) for v in (TOTAL, ONSHORE, OFFSHORE, FLEET_2025) if v in f}
        out["area"] = [a.decode() if isinstance(a, bytes) else str(a) for a in f["area"][()]]
        out["attrs"] = {k: (v.decode() if isinstance(v, bytes) else str(v)) for k, v in f.attrs.items()}
    missing = [v for v in (TOTAL, ONSHORE, OFFSHORE, FLEET_2025) if v not in out]
    if missing:
        raise AdjustError(f"{path}: lacks {missing} (a loss root of apply_wind_losses.py is needed)")
    return out


def adjust_month(task: tuple) -> dict:
    """Write the adjusted series of one month (atomic; existing files kept) and return its cases."""
    year, month, root, internal, out_root, max_pct = task
    import build_asbuilt_grid as bag
    src = series_path(root, year, month)
    dst = series_path(out_root, year, month, OUT_DIR)
    rec = {"year": year, "month": month, "cases": [], "status": "exists" if dst.exists() else "written"}
    inputs = bag.load_inputs(internal)
    table, meta = inputs["table"], inputs["meta"]
    nx = int(meta["grid_shape"][1])
    s = read_series(src)
    import wind_losses as wl
    if not wl.applied(s["attrs"]):
        raise AdjustError(f"{src}: no fixed wind loss (attribute {wl.ATTR_FACTOR})")
    snaps = json.loads(s["attrs"].get("cerfres_snapshots", "{}"))
    a = {k: v for k, v in snaps.items() if k not in bag.SNAPSHOT_KEYS_IGNORED}
    b = {k: v for k, v in meta["snapshots"].items() if k not in bag.SNAPSHOT_KEYS_IGNORED}
    if a != b:
        raise AdjustError(f"{src}: other register snapshots than the fleet table")
    cases = [c for c in month_cases(table, year, month) if c["case"]]
    new = {}
    for area in sorted({c["area"] for c in cases}):
        j = s["area"].index(area)
        mine = [c for c in cases if c["area"] == area]
        o25 = grid_offshore(bag.month_paths(root, year, month)["grid"], offshore_cells(table, area, nx), nx)
        vals = adjusted_values(s, j, o25, {c["bucket"] for c in mine})
        e = s[TOTAL][:, j].sum()
        pct = float(100 * (vals[TOTAL].sum() - e) / e) if e else 0.0
        status = "held" if abs(pct) > max_pct else "applied"
        for c in mine:
            var = ONSHORE if c["bucket"] == "onshore" else OFFSHORE
            ch = vals[var] - s[var][:, j]
            c.update({"status": status, "zone_change_pct": pct, "change_mean_mw": float(ch.mean()),
                      "change_max_abs_mw": float(np.abs(ch).max()), "asbuilt_mean_mw": float(s[TOTAL][:, j].mean())})
        rec["cases"] += mine
        if status == "applied":
            new[j] = vals
    if dst.exists():
        return rec
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".tmp_{dst.name}_{os.getpid()}")
    try:
        shutil.copyfile(src, tmp)
        with netCDF4.Dataset(tmp, "r+") as ds:
            for j, vals in new.items():
                for var, v in vals.items():
                    ds.variables[var][:, j] = v
            ds.setncattr(ATTR, RULE)
            ds.setncattr("restricted_series_source", f"{SERIES_DIR}/{year}/{src.name}")
        os.replace(tmp, dst)
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise
    return rec


def months_of(root: Path, years) -> list[tuple[int, int]]:
    out = []
    for y in years:
        for m in range(1, 13):
            if series_path(root, y, m).is_file():
                out.append((y, m))
    return out


def write_cases(internal: Path, recs: list[dict], max_pct: float) -> dict:
    """The internal case list; months of earlier calls that this one did not redo are kept."""
    path = internal / CASES_JSON
    old = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"processed": [], "cases": []}
    done = {(r["year"], r["month"]) for r in recs}
    cases = [c for c in old["cases"] if (c["year"], c["month"]) not in done]
    cases += [dict(c, year=r["year"], month=r["month"]) for r in recs for c in r["cases"]]
    cases.sort(key=lambda c: (c["year"], c["month"], c["area"], c["bucket"]))
    processed = sorted({tuple(v) for v in old["processed"]} | done)
    doc = {"rule": RULE, "max_change_pct": max_pct, "processed": [list(v) for v in processed],
           "applied": sum(c["status"] == "applied" for c in cases),
           "held": sum(c["status"] == "held" for c in cases), "cases": cases}
    tmp = path.with_name(f".tmp_{path.name}")
    tmp.write_text(json.dumps(doc, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)
    return doc


def check_adjusted(root: Path, files: list[Path]) -> list[str]:
    """Problems (empty: none) with series files for a release: each must carry ATTR, lie in OUT_DIR,
    and the root's case list must hold no held case."""
    probs = []
    for f in files:
        if f.parent.parent.name != OUT_DIR:
            probs.append(f"{f}: not an adjusted series ({OUT_DIR})")
            continue
        with h5py.File(f, "r") as h:
            if ATTR not in h.attrs:
                probs.append(f"{f}: no {ATTR}")
    import build_asbuilt_grid as bag
    cases = root / bag.INTERNAL_DIR / CASES_JSON
    if not cases.is_file():
        probs.append(f"{cases}: missing (adjust_restricted_series.py)")
    elif json.loads(cases.read_text(encoding="utf-8")).get("held"):
        probs.append(f"{cases}: cases above {MAX_CHANGE_PCT} % are held; a rule for them must be chosen")
    return probs


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", type=Path, required=True, help="loss root (apply_wind_losses.py)")
    p.add_argument("--inputs-root", type=Path, default=None,
                   help="root holding asbuilt-grid-internal/ (build_asbuilt_grid.py inputs; default --root)")
    p.add_argument("--out-root", type=Path, default=None, help=f"root to write {OUT_DIR}/ to (default --root)")
    p.add_argument("--years", type=int, nargs=2, default=(1995, 2025), metavar=("FIRST", "LAST"))
    p.add_argument("--months", type=int, nargs="*", default=None, help="only these months (trials)")
    p.add_argument("--workers", type=int, default=2)
    p.add_argument("--max-change-pct", type=float, default=MAX_CHANGE_PCT)
    args = p.parse_args()
    if args.workers > 4:
        raise SystemExit("at most 4 workers")
    import build_asbuilt_grid as bag
    internal = (args.inputs_root or args.root) / bag.INTERNAL_DIR
    out_root = args.out_root or args.root
    bag.check_root(args.root)
    months = [(y, m) for y, m in months_of(args.root, range(args.years[0], args.years[1] + 1))
              if args.months is None or m in args.months]
    t0 = time.time()
    tasks = [(y, m, args.root, internal, out_root, args.max_change_pct) for y, m in months]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        recs = list(pool.map(adjust_month, tasks))
    doc = write_cases(internal, recs, args.max_change_pct)
    n_month = sum(1 for r in recs if r["cases"])
    print(f"{len(recs)} months ({sum(r['status'] == 'written' for r in recs)} written); zone-type cases: "
          f"{doc['applied']} applied, {doc['held']} held, in {n_month} months; {time.time() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    main()
