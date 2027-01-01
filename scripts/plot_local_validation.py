#!/usr/bin/env python3
"""Figs. 5-7 of the paper: Norwegian wind farms (hourly and monthly) and PV in two Danish regions.

    python scripts/plot_local_validation.py OUTDIR [--root ROOT] [--jobs 6] [--only hourly monthly denmark]

Writes fig_farms_hourly.pdf (four farms, January 2023), fig_farms_monthly.pdf (six farms, monthly capacity
factors 2015-2025) and fig_dk_regions.pdf (1-14 June 2023), and prints the scores shown in them. Existing
files are not overwritten. The hourly figure has the style of Fig. 4 (plot_reported_generation.py): thin hourly lines,
thick running means over HOURLY_MEAN hours, and the error as simulated minus reported. The series come from local_validation_qa.py. In the Danish figure, hours without
reported data are left as gaps, and the grey area is the CERRA radiation averaged over the cells of the region.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import xarray as xr

sys.path.insert(0, str(Path(__file__).resolve().parent))

import local_validation_qa as lv

HOURLY_FARMS, HOURLY_MONTH = ("Storheia", "Storøy", "Stigafjellet", "Lista"), "2023-01"
MONTHLY_FARMS = ("Kjøllefjord", "Fakken", "Ytre Vikna", "Hitra", "Åsen II", "Lista")
YEARS = (2015, 2025)
DK_YEAR, DK_MONTH, DK_DAYS = 2023, 6, 14
REPORTED, SIMULATED, RADIATION = "#EE6677", "#4477AA", "#AAAAAA"
HOURLY_MEAN = 6
REPORTED_MEAN, SIMULATED_MEAN, ERROR, ERROR_MEAN = "#BB5566", "#004488", "#228833", "#114419"   # as in Fig. 4
STYLE = {"text.usetex": True, "font.family": "serif", "font.size": 9, "axes.titlesize": 9, "axes.labelsize": 9,
         "xtick.labelsize": 8.5, "ytick.labelsize": 8.5, "legend.fontsize": 8.5, "axes.linewidth": 0.7}
FIGURES = ("hourly", "monthly", "denmark")
OUTPUTS = ("fig_farms_hourly.pdf", "fig_farms_monthly.pdf", "fig_dk_regions.pdf")


def title(ax, i, name, d) -> None:
    ax.set_title(rf"({'abcdef'[i]}) {name} ({d.lat.iloc[-1]:.1f}$^\circ$N, {d.mw.iloc[-1]:.0f} MW)", loc="left", pad=3)


def note(ax, text) -> None:
    ax.text(0.985, 0.97, text, transform=ax.transAxes, va="top", ha="right", fontsize=8.5,
            bbox={"boxstyle": "round,pad=0.15", "fc": "white", "ec": "none", "alpha": 0.8})


def hourly(d, ids, out) -> None:
    fig = plt.figure(figsize=(7.2, 5.6), layout="constrained")
    grid = fig.add_gridspec(2, 2, hspace=0.04)
    first = pd.Period(HOURLY_MONTH, "M").start_time
    for i, name in enumerate(HOURLY_FARMS):
        x = d[(d.plant == ids[name]) & (d.month == pd.Period(HOURLY_MONTH, "M"))].set_index("time").asfreq("h")
        score = lv.farm_scores(x.dropna()).iloc[0]
        print(f"{name} {HOURLY_MONTH}: {score.round(3).to_dict()}, highest simulated {x.s.max() / x.mw.max():.2f}, "
              f"reported {x.o.max() / x.mw.max():.2f} of capacity")
        cell = grid[i // 2, i % 2].subgridspec(2, 1, height_ratios=(2, 1), hspace=0.03)
        top = fig.add_subplot(cell[0])
        low = fig.add_subplot(cell[1], sharex=top)
        error = x.s - x.o
        for ax, y, thin, thick, ls, label in (
                (top, x.o, REPORTED, REPORTED_MEAN, "-", f"Reported ({HOURLY_MEAN}h)"),
                (top, x.s, SIMULATED, SIMULATED_MEAN, "--", f"Simulated ({HOURLY_MEAN}h)"),
                (low, error, ERROR, ERROR_MEAN, "-", None)):
            ax.plot(y, color=thin, lw=0.6, alpha=0.5)
            ax.plot(y.rolling(HOURLY_MEAN, center=True).mean(), color=thick, lw=1.5, ls=ls, label=label)
        top.axhline(x.mw.max(), color="0.4", lw=0.8, ls=":", label="Installed capacity")
        low.axhline(0, color="black", lw=0.7)
        top.set_ylim(0, 1.3 * x.mw.max())
        low.set_ylim(-1.1 * error.abs().max(), 1.1 * error.abs().max())
        top.tick_params(labelbottom=False)
        title(top, i, name, x.dropna())
        note(top, f"$r={score.r:.2f}$, NMAE $={score.NMAE:.2f}$")
        low.set_xlim(first, first + pd.offsets.MonthBegin(1))
        low.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.SU))
        low.xaxis.set_major_formatter(mdates.DateFormatter("%-d %b"))
        if i % 2 == 0:
            top.set_ylabel("Generation (MW)")
            low.set_ylabel("Error (MW)")
        if i == 0:
            legend(fig, [top])
    fig.align_ylabels(fig.axes)
    fig.savefig(out)


def monthly(d, ids, out) -> None:
    fig, axes = plt.subplots(3, 2, figsize=(7.2, 5.6), sharex=True, layout="constrained")
    for i, (ax, name) in enumerate(zip(axes.flat, MONTHLY_FARMS)):
        x = d[d.plant == ids[name]]
        cf = (100 * x[["s", "o"]].div(x.mw, axis=0)).groupby(x.month).agg(["mean", "size"])
        cf = cf[cf[("o", "size")] >= 600].xs("mean", axis=1, level=1)
        climate = cf.groupby(cf.index.month).mean()
        anomaly = cf - climate.reindex(cf.index.month).to_numpy()
        winter = anomaly[cf.index.month.isin((12, 1, 2))].o.abs().max()
        r, mae = cf.s.corr(cf.o), (cf.s - cf.o).abs().mean()
        print(f"{name}: {len(cf)} months, r {r:.3f}, MAE {mae:.1f}, bias {(cf.s - cf.o).mean():+.1f} points, r of the "
              f"anomalies {anomaly.s.corr(anomaly.o):.3f}, largest reported winter anomaly {winter:.0f} points; "
              f"mean CF Jan {climate.o[1]:.0f}/{climate.s[1]:.0f}, Jul {climate.o[7]:.0f}/{climate.s[7]:.0f} (reported/simulated)")
        for column, color, label in (("o", REPORTED, "Reported (NVE)"), ("s", SIMULATED, "Simulated (CERFRES)")):
            for _, year in cf.groupby(cf.index.year):
                ax.plot(year.index.month, year[column], color=color, lw=0.6, alpha=0.3)
            ax.plot(climate[column], color=color, lw=2, label=label)
        ax.set_ylim(0, 1.18 * cf.to_numpy().max())
        ax.set_xticks(range(1, 13), list("JFMAMJJASOND"))
        title(ax, i, name, x)
        note(ax, f"$r={r:.2f}$, MAE $={mae:.1f}$")
    finish(fig, axes, r"Capacity factor (\%)", out)


def finish(fig, axes, ylabel, out) -> None:
    for ax in axes[:, 0]:
        ax.set_ylabel(ylabel)
    legend(fig, axes.flat)
    fig.savefig(out)


def legend(fig, axes) -> None:
    handles = {l: h for h, l in zip(*axes[0].get_legend_handles_labels())}
    order = sorted(handles, key=lambda l: ("Rep", "Sim", "Ins").index(l[:3]))
    fig.legend([handles[l] for l in order], order, loc="outside upper center", ncols=3, frameon=False)


def radiation() -> pd.DataFrame:
    """CERRA hourly mean radiation (W/m2) per region, labelled at the start of the hour."""
    find, parts = lv.nuts2_index(), []
    for part in range(1, 5):
        f = lv.config.CERRA_SINGLE_LEVEL_DIR / str(DK_YEAR) / f"reanalysis-cerra-single-levels-jun-{DK_YEAR}-time{part}.nc"
        with xr.open_dataset(f) as ds:
            ds = ds.isel(y=lv.DK_Y, x=lv.DK_X, valid_time=slice(0, 6 * (DK_DAYS + 1)))
            cells, total = find(ds.latitude.values, ds.longitude.values), ds.ssrd.values
            hour = total.reshape(-1, 6, total[0].size)  # accumulated over the leads 1-6 h of each forecast
            hour = np.diff(hour, axis=1, prepend=0).reshape(len(total), -1) / 3600
            time = pd.DatetimeIndex(ds.valid_time.values) - pd.Timedelta(hours=1)
            parts.append(pd.DataFrame({c: hour[:, cells == c].mean(axis=1) for c in lv.DK_REGIONS}, time))
    return pd.concat(parts).sort_index()


def denmark(root, out) -> None:
    series = lv.region_series(root, DK_YEAR, 1, [DK_MONTH])
    light = radiation()
    first = pd.Timestamp(DK_YEAR, DK_MONTH, 1)
    last = first + pd.Timedelta(days=DK_DAYS)
    fig, axes = plt.subplots(2, 1, figsize=(7.2, 3.9), sharex=True, layout="constrained")
    for i, (ax, code) in enumerate(zip(axes, lv.DK_REGIONS)):
        name = lv.DK_REGIONS[code][0]
        d = series[name].loc[first:last - pd.Timedelta(hours=1)]
        g = light[code].loc[d.index[0]:d.index[-1]]
        print(f"{name}: {lv.pv_scores(d)}; simulated with radiation r {d.s.corr(g):.3f}")
        back = ax.twinx()
        ax.set_zorder(back.get_zorder() + 1)
        ax.patch.set_visible(False)
        back.fill_between(g.index, g, color=RADIATION, alpha=0.3, lw=0, label="Radiation (CERRA)")
        back.set_ylim(0, 1000)
        back.set_ylabel("Radiation (W m$^{-2}$)", color="0.4")
        back.tick_params(axis="y", colors="0.4")
        ax.plot(d.o, color=REPORTED, lw=1.3, label="Reported")
        ax.plot(d.s, color=SIMULATED, lw=1.1, ls="--", label="Simulated (CERFRES)")
        ax.set_ylim(0, 1.2 * d[["s", "o"]].max().max())
        ax.set_ylabel("PV generation (MW)")
        ax.set_title(f"({'ab'[i]}) {name.removeprefix('Region ')}", loc="left", pad=3)
        note(ax, f"$r={d.s.corr(d.o):.2f}$, daylight only ${d.s[d.up].corr(d.o[d.up]):.2f}$")
    axes[1].set_xlim(first, last)
    axes[1].xaxis.set_major_locator(mdates.DayLocator(bymonthday=range(1, 16, 2)))
    axes[1].xaxis.set_minor_locator(mdates.DayLocator())
    axes[1].xaxis.set_major_formatter(mdates.DateFormatter("%-d %b"))
    h, l = axes[0].get_legend_handles_labels()
    h2, l2 = back.get_legend_handles_labels()
    fig.legend(h + h2, l + l2, loc="outside upper center", ncols=3, frameon=False)
    fig.savefig(out)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("outdir", type=Path)
    p.add_argument("--root", type=Path, default=lv.ROOT)
    p.add_argument("--jobs", type=int, default=6)
    p.add_argument("--only", nargs="+", choices=FIGURES, default=FIGURES, help="figures to draw (default: all)")
    args = p.parse_args(argv)
    paths = dict(zip(FIGURES, (args.outdir / n for n in OUTPUTS)))
    for path in (paths[f] for f in args.only):
        if path.exists():
            p.error(f"{path} exists")
    plt.rcParams.update(STYLE)
    if {"hourly", "monthly"} & set(args.only):
        years = YEARS if "monthly" in args.only else (int(HOURLY_MONTH[:4]),) * 2
        d, names = lv.farm_series(args.root, years, args.jobs)
        ids = {n: i for i, n in names.items()}
    if "hourly" in args.only:
        hourly(d, ids, paths["hourly"])
    if "monthly" in args.only:
        monthly(d, ids, paths["monthly"])
    if "denmark" in args.only:
        denmark(args.root, paths["denmark"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
