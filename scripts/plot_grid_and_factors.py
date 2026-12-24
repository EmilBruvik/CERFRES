#!/usr/bin/env python3
"""Fig. 2 (generation on the 5.5 km grid) and Fig. C1 (correction factors) of the paper.

    python scripts/plot_grid_and_factors.py map OUTPUT.pdf --merge-root DIR [--series ROOT]
    python scripts/plot_grid_and_factors.py factors OUTPUT.pdf --scan SCAN.csv

map: energy of 1-7 July 2025 (UTC) per cell of the fixed 2025 fleet, around Denmark. DIR holds
asbuilt-grid-internal/restricted_merge.json (build_asbuilt_grid.py inputs): the cells of the Danish register are
merged as in the released grid (build_release_archives.restricted_merge), and a grid that needs the merge is
refused without it. Coastlines and borders: Natural Earth 1:10m, public domain (--natural-earth).

factors: the released monthly factors of 2015-2025 of three countries, from a scan of build_factor_qa.py
(regenerate_factors.py: PV as recomputed, onshore and offshore wind by split_factor_rows). Only months with an
observation of the type itself are shown: status observed, or combined_observation for onshore wind. Spanish
offshore wind (a few MW) always has the combined factor and is left out.

Existing files are not overwritten.
"""
from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import xarray as xr
from matplotlib.collections import LineCollection
from matplotlib.colors import LinearSegmentedColormap, LogNorm

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import build_release_archives as bra
import config
import factor_history as fh
import regenerate_factors as rf

SERIES = config.DATA_ROOT / "highres-renewable-dataset/uncalibrated-v1.3-final-losses10"
NATURAL_EARTH = Path.home() / ".local/share/cartopy/shapefiles/natural_earth"
LINES = ("physical/ne_10m_coastline.shp", "cultural/ne_10m_admin_0_boundary_lines_land.shp")
STYLE = {"text.usetex": True, "font.family": "serif", "font.size": 9, "axes.titlesize": 9, "axes.labelsize": 9,
         "xtick.labelsize": 8.5, "ytick.labelsize": 8.5, "legend.fontsize": 8.5, "axes.linewidth": 0.7}
BOX = (5.5, 15.0, 53.0, 58.0)       # west, east, south, north
START, END = pd.Timestamp("2025-07-01"), pd.Timestamp("2025-07-08")
PANELS = (("wind_power_mw_onshore", "Onshore wind"), ("wind_power_mw_offshore", "Offshore wind"),
          ("pv_power_mw", "Utility-scale PV"), ("pv_power_mw_distributed", "Distributed PV"))
LIMITS = (1.0, 2e4)                 # MWh per cell in the week
AREAS = {"France (FR)": "#4477AA", "Spain (ES)": "#EE6677", "Germany (DE)": "#228833"}
TECHNOLOGIES = (("PV", "PV"), (fh.WIND_ONSHORE, "Onshore wind"), (fh.WIND_OFFSHORE, "Offshore wind"))


def polylines(path: Path) -> list[np.ndarray]:
    """The parts of an ESRI shapefile of polylines (type 3)."""
    b = path.read_bytes()
    out, at = [], 100
    while at < len(b):
        words = struct.unpack(">i", b[at + 4:at + 8])[0]
        rec = b[at + 8:at + 8 + 2 * words]
        at += 8 + 2 * words
        kind = struct.unpack("<i", rec[:4])[0]
        if kind == 0:
            continue
        if kind != 3:
            raise ValueError(f"{path}: shape type {kind}")
        parts, points = struct.unpack("<2i", rec[36:44])
        first = [*struct.unpack(f"<{parts}i", rec[44:44 + 4 * parts]), points]
        xy = np.frombuffer(rec, "<f8", 2 * points, 44 + 4 * parts).reshape(-1, 2)
        out += [xy[i:j] for i, j in zip(first[:-1], first[1:])]
    return out


def week_energy(series: Path, merge_root: Path) -> tuple[np.ndarray, np.ndarray, dict[str, np.ndarray]]:
    """Latitude, longitude and MWh per cell of the labels START <= t < END, with the release's cell merge."""
    files = [series / "per-farm-production" / "2025" / f"{m:02d}_2025_pv_wind_grid.nc" for m in (6, 7)]
    merge = bra.restricted_merge(series, files, merge_root)
    total, hours = {}, 0
    for f in files:                  # the label 00:00 of 1 July is the last one of the June file
        with xr.open_dataset(f) as d:
            d = d.sel(time=(d.time >= START) & (d.time < END))
            hours += d.sizes["time"]
            lat, lon = d.latitude.values, d.longitude.values
            for name, _ in PANELS:
                total[name] = total.get(name, 0.0) + d[name].sum("time", dtype="float64").values
    if hours != (END - START) / pd.Timedelta(hours=1):
        raise ValueError(f"{hours} hours")
    for mv in ([] if merge is None else merge["moves"]):
        v, before = total[mv["variable"]], total[mv["variable"]].sum()
        source = v.flat[mv["from"]]
        v.flat[mv["from"]] = 0.0
        v.flat[mv["to"]] += source
        assert np.isclose(v.sum(), before)
    return lat, lon, total


def draw_map(args) -> None:
    lat, lon, total = week_energy(args.series, args.merge_root)
    w, e, s, n = BOX
    inside = (lon > w - 0.3) & (lon < e + 0.3) & (lat > s - 0.3) & (lat < n + 0.3)
    ys, xs = np.where(inside)
    cut = np.s_[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    maps = [LinearSegmentedColormap.from_list(c, plt.get_cmap(c)(np.linspace(0.2, 1, 256))) for c in ("Blues", "YlOrBr")]
    lines = [p for f in LINES for p in polylines(args.natural_earth / f)
             if (p[:, 0].max() > w and p[:, 0].min() < e and p[:, 1].max() > s and p[:, 1].min() < n)]
    fig, axes = plt.subplots(2, 2, figsize=(7.2, 5.7), sharex=True, sharey=True, layout="constrained")
    for i, (ax, (name, label)) in enumerate(zip(axes.flat, PANELS)):
        z = total[name][cut]
        im = ax.pcolormesh(lon[cut], lat[cut], np.ma.masked_less(z, LIMITS[0]), cmap=maps[i // 2],
                           norm=LogNorm(*LIMITS), shading="nearest", rasterized=True)
        ax.add_collection(LineCollection(lines, colors="0.25", linewidths=0.45))
        ax.set(xlim=(w, e), ylim=(s, n), aspect=1 / np.cos(np.deg2rad((s + n) / 2)))
        ax.set_title(f"({'abcd'[i]}) {label}", loc="left", pad=3)
        shown = total[name][(lon > w) & (lon < e) & (lat > s) & (lat < n)]
        print(f"{label}: {shown.sum() / 1e3:.0f} GWh in the box, highest cell {shown.max():.0f} MWh, "
              f"{int((shown >= LIMITS[0]).sum())} cells")
        if i % 2:
            fig.colorbar(im, ax=axes[i // 2], shrink=0.9, pad=0.01, label="Energy (MWh per cell)", extend="max")
    axes[0, 0].set_xticks(range(6, 15, 2), [rf"{x}$^\circ$E" for x in range(6, 15, 2)])
    axes[0, 0].set_yticks(range(53, 59), [rf"{y}$^\circ$N" for y in range(53, 59)])
    fig.savefig(args.output, dpi=400)


def released_factors(scan: pd.DataFrame) -> pd.DataFrame:
    """Area, Technology, Year, Month, Factor, Status of 2015-2025 for AREAS, as regenerate_factors.py makes them."""
    pv = scan[scan.Technology == "PV"].copy()
    pv["row"] = pv.groupby(["Year", "Month"]).cumcount()
    split = rf.split_factor_rows(scan, pv[["Area", "Year", "Month", "row"]])
    pv = rf.classify_observed_period(pv.rename(columns={"factor_recomputed": "Factor"}))
    cols = ["Area", "Technology", "Year", "Month", "Factor", "Status"]
    d = pd.concat([pv[cols], split[cols]], ignore_index=True)
    return d[d.Area.isin(list(AREAS))]


def draw_factors(args) -> None:
    d = released_factors(pd.read_csv(args.scan))
    ok = (d.Status == fh.STATUS_OBSERVED) | ((d.Status == "combined_observation") & (d.Technology == fh.WIND_ONSHORE))
    d = d[ok].assign(time=lambda x: pd.to_datetime(dict(year=x.Year, month=x.Month, day=15)))
    fig, axes = plt.subplots(3, 1, figsize=(7.2, 6.4), sharex=True, layout="constrained")
    for i, (ax, (tech, label)) in enumerate(zip(axes, TECHNOLOGIES)):
        ax.axhline(1, color="0.4", lw=0.7)
        for area, color in AREAS.items():
            x = d[(d.Technology == tech) & (d.Area == area)].set_index("time").Factor.sort_index()
            if x.empty:
                continue
            x.index = x.index.to_period("M")
            x = x.reindex(pd.period_range(x.index[0], x.index[-1], freq="M"))
            x.index = x.index.to_timestamp() + pd.Timedelta(days=14)
            ax.plot(x, ls="", marker="o", ms=2.6, mec="none", color=color, alpha=0.55)
            ax.plot(x.rolling(3, center=True, min_periods=2).mean(), color=color, lw=1.3, label=area.split(" (")[0])
            y = x.groupby(x.index.year).mean()
            print(f"{label}, {area}: {x.notna().sum()} months, {x.min():.2f}-{x.max():.2f}, year means "
                  f"{y.iloc[0]:.2f} ({y.index[0]}) to {y.iloc[-1]:.2f} ({y.index[-1]})")
        ax.set_title(f"({'abc'[i]}) {label}", loc="left", pad=3)
        ax.set_ylabel("Correction factor")
        ax.grid(axis="y", color="0.9", lw=0.6)
        ax.set_axisbelow(True)
        ax.spines[["top", "right"]].set_visible(False)
    axes[0].legend(ncols=3, frameon=False, loc="lower right", bbox_to_anchor=(1, 0.98), borderaxespad=0)
    axes[-1].set_xlim(pd.Timestamp("2015-01-01"), pd.Timestamp("2026-01-01"))
    axes[-1].set_xticks(pd.date_range("2015-01-01", "2025-01-01", freq="YS"), range(2015, 2026))
    fig.savefig(args.output)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(required=True)
    m = sub.add_parser("map")
    m.add_argument("--series", type=Path, default=SERIES)
    m.add_argument("--merge-root", type=Path, default=None, help="folder with asbuilt-grid-internal/ (default: ROOT)")
    m.add_argument("--natural-earth", type=Path, default=NATURAL_EARTH)
    m.set_defaults(run=draw_map)
    f = sub.add_parser("factors")
    f.add_argument("--scan", type=Path, required=True)
    f.set_defaults(run=draw_factors)
    for q in (m, f):
        q.add_argument("output", type=Path)
    args = p.parse_args()
    if args.output.exists():
        raise SystemExit(f"{args.output} exists")
    plt.rcParams.update(STYLE)
    args.run(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
