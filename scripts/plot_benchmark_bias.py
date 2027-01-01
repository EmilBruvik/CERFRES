#!/usr/bin/env python3
"""Fig. 8 of the paper: normalized bias of each benchmark dataset per country, 2015 and 2020.

    python scripts/plot_benchmark_bias.py BENCHMARK_ROOT OUTPUT.pdf

BENCHMARK_ROOT is the output folder of benchmark_datasets.py with the subfolders 2015 and 2020; the hourly
rows of the tables "main" and "calibrated" in their metrics_per_country.csv are drawn. An existing file is
not overwritten.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

YEARS = (2015, 2020)
# Okabe-Ito colours plus distinct markers, so the series stay apart in grey scale and for colour-blind readers.
# Dataset and table in metrics_per_country.csv, label, colour, marker, filled
STYLE = [
    ("CERFRES (uncorrected)", "main", "CERFRES (uncorrected)", "#D55E00", "o", True),
    ("CERFRES (calibrated, test year excluded)", "calibrated", "CERFRES (calibrated)", "#CC79A7", "o", False),
    ("PECD", "main", "PECD 4.2", "#0072B2", "s", True),
    ("EMHIRES", "main", "EMHIRES", "#009E73", "^", True),
    ("Ninja", "main", "Renewables.ninja", "#E69F00", "D", True),
]
# Font settings of Figs. 5-7 (plot_local_validation.py); the same figure width gives the same text size in the paper
FONT = {"text.usetex": True, "font.family": "serif", "font.size": 9, "axes.titlesize": 9, "axes.labelsize": 9,
        "xtick.labelsize": 8.5, "ytick.labelsize": 8.5, "legend.fontsize": 8.5, "axes.linewidth": 0.7}
NAMES = {"onshore": "Onshore wind", "offshore": "Offshore wind", "pv": "Solar PV"}
PANELS = [[("onshore", 2015)], [("onshore", 2020)], [("pv", 2015), ("pv", 2020)],
          [("offshore", 2015), ("offshore", 2020)]]


def select(m: pd.DataFrame, dataset: str, table: str, tech: str) -> pd.DataFrame:
    return m[(m["table"] == table) & (m["tech"] == tech) & (m["dataset"] == dataset)]


def draw_panel(ax, m: pd.DataFrame, tech: str, handles: dict) -> int:
    """Draw one technology and year; returns the number of countries."""
    cc = sorted(select(m, "CERFRES (uncorrected)", "main", tech)["country"])
    present = [s for s in STYLE if not select(m, s[0], s[1], tech).empty]
    for k, (dataset, table, label, colour, marker, filled) in enumerate(present):
        sub = select(m, dataset, table, tech).set_index("country")
        if sorted(sub.index) != cc:
            raise SystemExit(f"{tech}, {dataset}: the countries differ from those of CERFRES")
        offset = (k - (len(present) - 1) / 2) * 0.14
        h = ax.scatter([i + offset for i in range(len(cc))], sub.loc[cc, "nbias"], s=13, marker=marker,
                       linewidths=0.8, zorder=3, facecolors=colour if filled else "white", edgecolors=colour)
        handles.setdefault(label, h)
    for i in range(0, len(cc), 2):
        ax.axvspan(i - 0.5, i + 0.5, color="0.94", lw=0, zorder=0)
    vals = m[(m["tech"] == tech) & m["dataset"].isin([s[0] for s in present])]["nbias"]
    lo, hi = min(vals.min(), 0), max(vals.max(), 0)
    ax.set_ylim(lo - 0.08 * (hi - lo), hi + 0.08 * (hi - lo))
    ax.axhline(0, color="0.3", lw=0.6, zorder=1)
    ax.set_xlim(-0.6, len(cc) - 0.4)
    ax.set_xticks(range(len(cc)))
    ax.set_xticklabels(cc)
    ax.tick_params(axis="x", length=0, pad=2)
    return len(cc)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", type=Path, help="output folder of benchmark_datasets.py")
    parser.add_argument("output", type=Path, help="PDF to write")
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit(f"{args.output} exists; not overwritten")

    data = {y: pd.read_csv(args.root / str(y) / "metrics_per_country.csv") for y in YEARS}
    data = {y: m[m["period"] == "hourly"] for y, m in data.items()}
    plt.rcParams.update(FONT)
    fig = plt.figure(figsize=(7.2, 7.5))
    outer = fig.add_gridspec(4, 1, hspace=0.48, left=0.085, right=0.99, top=0.925, bottom=0.03)
    letters, handles = iter("abcdef"), {}
    for row, panels in enumerate(PANELS):
        widths = [len(select(data[y], "CERFRES (uncorrected)", "main", t)) + 1.2 for t, y in panels]
        inner = outer[row].subgridspec(1, len(panels), width_ratios=widths, wspace=0.16)
        for i, (tech, year) in enumerate(panels):
            ax = fig.add_subplot(inner[0, i])
            n = draw_panel(ax, data[year], tech, handles)
            ax.set_title(f"({next(letters)}) {NAMES[tech]} {year} ({n} countries)", loc="left")
            if i == 0:
                ax.set_ylabel("Normalized bias (--)")
    order = [s[2] for s in STYLE]
    fig.legend([handles[k] for k in order], order, loc="upper center", ncol=5, frameon=False,
               bbox_to_anchor=(0.53, 0.995), handletextpad=0.2, columnspacing=1.2)
    fig.savefig(args.output)
    print("written", args.output)


if __name__ == "__main__":
    main()
