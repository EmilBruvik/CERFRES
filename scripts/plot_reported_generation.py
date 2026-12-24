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
STYLE = {"text.usetex": True, "font.family": "serif", "font.size": 18, "axes.titlesize": 18,
         "axes.labelsize": 18, "xtick.labelsize": 17, "ytick.labelsize": 17, "legend.fontsize": 17}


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
    fig = plt.figure(figsize=(18, 16))
    grid = fig.add_gridspec(len(AREAS), 2, wspace=0.17, hspace=0.25)
    for i, area in enumerate(AREAS):
        for j, label in enumerate(TECHNOLOGIES):
            s = sim[label][area]
            o = obs[label][area].reindex(s.index)
            e, v = s - o, o.notna()
            print(f"{area} {label}: {v.sum()} h, {(~v).sum()} h without complete data, "
                  f"FB {2 * e.sum() / (s[v] + o[v]).sum():+.3f}, r {s.corr(o):.3f}")
            cell = grid[i, j].subgridspec(2, 1, hspace=0.05)
            top = fig.add_subplot(cell[0])
            low = fig.add_subplot(cell[1], sharex=top)
            top.plot(s, color="#4477AA", lw=0.6, alpha=0.25)
            top.plot(o, color="#EE6677", lw=0.6, alpha=0.25)
            top.plot(s.rolling(24).mean(), color="#004488", lw=2, ls="--", label="Simulated (24h)")
            top.plot(o.rolling(24).mean(), color="#BB5566", lw=2, ls="-", label="Reported (24h)")
            top.set_title(f"({'abcdef'[2 * i + j]}) {NAMES.get(area, area)} -- {label}")
            top.set_ylabel("Generation [MW]")
            top.tick_params(labelbottom=False)
            if i == j == 0:
                top.legend(framealpha=0.9)
            low.plot(e, color="#228833", lw=0.6, alpha=0.25)
            low.plot(e.rolling(24).mean(), color="#114419", lw=2, ls="-")
            low.axhline(0, color="black", lw=1)
            low.set_ylabel("Error [MW]")
            low.xaxis.set_major_locator(mdates.MonthLocator())
            low.xaxis.set_major_formatter(mdates.DateFormatter("%b"))
    fig.align_ylabels(fig.axes)
    fig.savefig(args.output, dpi=300, bbox_inches="tight", pad_inches=0.02)
    return 0


if __name__ == "__main__":
    sys.exit(main())
