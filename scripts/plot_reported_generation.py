#!/usr/bin/env python3
"""Fig. 4 of the paper: simulated and reported generation in Germany, Portugal and SE4, 2025.

    python scripts/plot_reported_generation.py OUTPUT.pdf [--series ROOT] [--entsoe DIR]

The error is simulated minus reported generation, so overestimation is positive. Both series are read as for
Tables 2 and 3 (national_validation_qa.py): ENTSO-E's generation per type as hourly means, without the hours that
lack a wind type, and the mean of two consecutive simulated wind values. Prints the fractional bias and r of each panel.

--series and --entsoe give another root than the final run and another folder of ENTSO-E files. An existing output file is not overwritten.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parent))

from national_validation_qa import ENTSOE, SERIES, YEAR, reported, simulated

AREAS = ("Germany (DE)", "Portugal (PT)", "SE4")
NAMES = {"SE4": "Sweden (SE4)"}
TECHNOLOGIES = ("Wind", "PV")
# Font settings of Figs. 5-7 (plot_local_validation.py); the same figure width gives the same text size in the paper
STYLE = {"text.usetex": True, "font.family": "serif", "font.size": 9, "axes.titlesize": 9, "axes.labelsize": 9,
         "xtick.labelsize": 8.5, "ytick.labelsize": 8.5, "legend.fontsize": 8.5, "axes.linewidth": 0.7}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("output", type=Path)
    p.add_argument("--series", type=Path, default=SERIES)
    p.add_argument("--entsoe", type=Path, default=ENTSOE)
    args = p.parse_args(argv)
    if args.output.exists():
        p.error(f"{args.output} exists")
    sim, obs = simulated(args.series), reported(args.entsoe)

    plt.rcParams.update(STYLE)
    fig = plt.figure(figsize=(7.2, 6.9))
    grid = fig.add_gridspec(len(AREAS), 2, hspace=0.24, wspace=0.2, left=0.09, right=0.99, top=0.925, bottom=0.035)
    for i, area in enumerate(AREAS):
        for j, label in enumerate(TECHNOLOGIES):
            s = sim[label][area]
            o = obs[label][area].reindex(s.index)
            e, v = s - o, o.notna()
            print(f"{area} {label}: {v.sum()} h, {(~v).sum()} h without complete data, "
                  f"FB {2 * e.sum() / (s[v] + o[v]).sum():+.3f}, r {s.corr(o):.3f}")
            cell = grid[i, j].subgridspec(2, 1, height_ratios=(4, 3), hspace=0.06)
            top = fig.add_subplot(cell[0])
            low = fig.add_subplot(cell[1], sharex=top)
            top.plot(s, color="#4477AA", lw=0.25, alpha=0.25)
            top.plot(o, color="#EE6677", lw=0.25, alpha=0.25)
            top.plot(s.rolling(24).mean(), color="#004488", lw=0.9, ls="--", label="Simulated (24h)")
            top.plot(o.rolling(24).mean(), color="#BB5566", lw=0.9, ls="-", label="Reported (24h)")
            top.set_title(f"({'abcdef'[2 * i + j]}) {NAMES.get(area, area)} -- {label}", pad=3)
            top.tick_params(labelbottom=False)
            if j == 0:
                top.set_ylabel("Generation [MW]")
                low.set_ylabel("Error [MW]")
            if i == j == 0:
                fig.legend(*top.get_legend_handles_labels(), loc="upper center", ncols=2, frameon=False)
            low.plot(e, color="#228833", lw=0.25, alpha=0.25)
            low.plot(e.rolling(24).mean(), color="#114419", lw=0.9, ls="-")
            low.axhline(0, color="black", lw=0.5)
            low.xaxis.set_major_locator(mdates.MonthLocator(bymonth=range(1, 13, 2)))
            low.xaxis.set_minor_locator(mdates.MonthLocator())
            low.xaxis.set_major_formatter(mdates.DateFormatter("%b"))
    fig.align_ylabels(fig.axes)
    fig.savefig(args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
