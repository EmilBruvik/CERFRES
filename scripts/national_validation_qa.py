#!/usr/bin/env python3
"""Tables 2, 3, B1 and B2 and Fig. 3 of the paper: the uncorrected 2025 series against ENTSO-E per area.

    python scripts/national_validation_qa.py capacity OUTDIR [--series ROOT]   # OUTDIR/capacity.csv (about 5 minutes)
    python scripts/national_validation_qa.py scores OUTDIR [--series ROOT] [--entsoe DIR]   # CSVs, LaTeX rows
    python scripts/national_validation_qa.py taylor OUTDIR OUTPUT.pdf          # Fig. 3 from OUTDIR/scores.csv

Rules
- Reported generation: ENTSO-E's aggregated generation per type, hourly means of the values in the hour. An
  hour counts only if it is fully covered, for every type (onshore, offshore wind) the area reports in the year.
  A type with under MIN_TYPE_SHARE of the area's wind generation may be missing (NO2: offshore only from August).
  The files are those in ENTSOE: 2025 downloaded again on 23 December 2026 (scripts/fetch_entsoe_generation.py).
  The files of December 2025 lacked data, and ENTSO-E has revised values since (Danish offshore wind from April).
- Simulated wind is instantaneous at the label: the mean of the labels t and t+1h is compared with the hour
  starting at t. Solar is already the mean over the hour starting at the label.
- NMAE and NRMSE are divided by the modelled as-built capacity, mean of the twelve months of 2025. PV capacity is
  the DC capacity (MWac-equivalent times 1.25; utility times its multiplier, plus distributed), as in the
  benchmark; Table 3 adds solar thermal at its rated power, because ENTSO-E's "Solar" (Spain) holds it.
- Coverage: ENTSO-E's energy over Eurostat's (zones by their country): of 2025, from the mean of the valid hours and
  Eurostat's value in data/entsoe_coverage.csv, or that file's ratio of 2024 where Eurostat has no 2025 value. Below MIN_COVERAGE the area is left out; below 80 % it is marked "low".
- Also left out: areas without modelled or with zero reported generation, areas below MIN_CAPACITY_MW, and the
  United Kingdom (ENTSO-E holds only Northern Ireland since June 2021).
- Tables B1, B2: capacity at the end of 2024 (the last year end Eurostat gives) and generation in 2025.
  PV capacity is DC, the official one by the benchmark's rule (official_pv_dc_basis), but without the sources that
  may not be redistributed: Italy keeps Eurostat's AC value. PV without solar thermal, except ENTSO-E's.

Existing output files are not overwritten.
"""
from __future__ import annotations

import argparse
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import config
import entsoe_coverage as ec
from benchmark_datasets import Cerfres, code_module, fractional_bias, hourly_means, metrics, official_pv_dc_basis

YEAR = 2025
SERIES = config.DATA_ROOT / "highres-renewable-dataset/uncalibrated-v1.3-final-losses10"
ENTSOE = config.ACTUAL_GENERATION_DIR
MIN_CAPACITY_MW = 10.0
MIN_TYPE_SHARE = 0.01
DC_AC = 1.25
WITHHELD = ("Terna", "MAVIR", "SEAI", "ENTSO-E NGC")  # data/official_capacity_README.md
KINDS = {"Wind Onshore": "Wind", "Wind Offshore": "Wind", "Solar": "PV"}
MIN_COVERAGE = 0.5
EXCLUDED = {"United Kingdom (UK)": "ENTSO-E holds Northern Ireland only since June 2021"}
ZONE_NAMES = {"DK": "Denmark", "NO": "Norway", "SE": "Sweden"}


def label(area: str) -> str:
    if area[:2] in ZONE_NAMES and len(area) == 3:
        return f"{ZONE_NAMES[area[:2]]} ({area})"
    return area.replace("Bosnia and Herz.", "Bosnia and Herzegovina")


def read_reported_month(task) -> pd.DataFrame:
    folder, month = task
    f = folder / str(YEAR) / f"{YEAR}_{month:02d}_AggregatedGenerationPerType_16.1.B_C_r3.csv"
    d = pd.read_csv(f, sep="\t", low_memory=False, usecols=[
        "DateTime(UTC)", "ResolutionCode", "AreaDisplayName", "ProductionType", "ActualGenerationOutput[MW]",
        "UpdateTime(UTC)"])
    d.columns = ["time", "res", "area", "kind", "mw", "update"]
    d = d[d.kind.isin(list(KINDS))]
    d = d.sort_values("update").drop_duplicates(["area", "kind", "time"], keep="last")
    return hourly_means(d, ["area", "kind"])


def reported(folder: Path = ENTSOE) -> dict[str, pd.DataFrame]:
    """Technology -> hour x area, NaN where a type the area reports in the year is missing."""
    with ProcessPoolExecutor(6) as pool:
        d = pd.concat(pool.map(read_reported_month, [(folder, m) for m in range(1, 13)]))
    d = d[d.valid]
    hours = pd.date_range(f"{YEAR}-01-01", f"{YEAR + 1}-01-01", freq="h", inclusive="left")
    out = {"Wind": {}, "PV": {}}
    for area, g in d.groupby("area"):
        p = g.pivot(index="hour", columns="kind", values="mw").reindex(hours)
        for tech in out:
            types = p[[k for k in p if KINDS[k] == tech]]
            if types.shape[1]:
                main = types.loc[:, types.sum() >= MIN_TYPE_SHARE * types.sum().sum()]
                out[tech][area] = types.sum(axis=1).where(main.notna().all(axis=1))
    return {k: pd.DataFrame(v) for k, v in out.items()}


def simulated(root: Path) -> dict[str, pd.DataFrame]:
    import xarray as xr
    parts = {"Wind": [], "PV": []}
    for y, m in [(YEAR - 1, 12)] + [(YEAR, m) for m in range(1, 13)]:
        with xr.open_dataset(root / "country-aggregated-production" / str(y) /
                             f"{m:02d}_{y}_pv_wind_country_timeseries.nc") as ds:
            for tech, v in (("Wind", "wind_power_mw"), ("PV", "pv_power_mw")):
                parts[tech].append(ds[v].transpose("time", "area").to_pandas().astype(float))
    out = {k: pd.concat(v).sort_index() for k, v in parts.items()}
    out = {k: v[~v.index.duplicated()] for k, v in out.items()}
    step = out["Wind"].index.to_series().diff().dropna()
    assert (step == pd.Timedelta("1h")).all()
    out["Wind"] = (out["Wind"] + out["Wind"].shift(-1)) / 2
    return {k: v[v.index.year == YEAR] for k, v in out.items()}


def farm_month(task) -> pd.DataFrame:
    """Per area: wind and utility PV capacity, solar thermal capacity and energy of one month."""
    import xarray as xr
    root, y, m = task
    folder = root / "per-farm-series" / str(y)
    with xr.open_dataset(folder / f"{m:02d}_{y}_wind_farms.nc") as ds:
        wind = pd.Series(ds.capacity_mw.values.astype(float)).groupby(ds.area.values.astype(str)).sum()
    with xr.open_dataset(folder / f"{m:02d}_{y}_pv_farms.nc") as ds:
        area = ds.area.values.astype(str)
        ac = pd.Series(ds.capacity_mw_ac_equivalent.values.astype(float) * ds.multiplier.values.astype(float))
        csp = np.char.lower(ds.technology.values.astype(str)) == "solar thermal"
        csp_mwh = pd.Series(ds.pv_power_mw.isel(row=np.flatnonzero(csp)).values.astype(float).sum(axis=0))
    return pd.DataFrame({"Wind": wind, "utility": ac.where(~csp, 0).groupby(area).sum(),
                         "csp": ac.where(csp, 0).groupby(area).sum(),
                         "csp_mwh": csp_mwh.groupby(area[csp]).sum()}).fillna(0.0).assign(year=y, month=m)


def capacities(root: Path, areas) -> pd.DataFrame:
    tasks = [(root, YEAR - 1, 12)] + [(root, YEAR, m) for m in range(1, 13)]
    with ProcessPoolExecutor(6) as pool:
        d = pd.concat(pool.map(farm_month, tasks)).rename_axis("area").reset_index()
    full = pd.MultiIndex.from_tuples([(a, y, m) for a in areas for _, y, m in tasks], names=["area", "year", "month"])
    d = d.set_index(["area", "year", "month"]).reindex(full).fillna(0.0)
    model = Cerfres(root, YEAR, range(1, 13), ROOT)
    for _, y, m in tasks:
        for a, v in model.distributed_capacity_ac(areas, y, m).items():
            d.loc[(a, y, m), "distributed"] = v
    d["PV"] = d.utility + d.distributed
    return d.reset_index()


def national_twh(obs: pd.DataFrame, areas) -> float:
    """Reported TWh of the areas together: the mean of each area's valid hours times the hours of the year."""
    return sum(obs[a].mean() for a in areas if a in obs and obs[a].notna().any()) * len(obs) / 1e6


def coverage(obs: dict[str, pd.DataFrame], groups: dict[str, list]) -> pd.Series:
    """(area, technology) -> ENTSO-E over Eurostat energy, of the latest of 2025 and 2024 that has a value."""
    c = pd.read_csv(ROOT / "data/entsoe_coverage.csv")
    old = c[(c.Year == YEAR - 1) & c.coverage_ratio.notna()].set_index(["Area", "Technology"]).coverage_ratio
    eurostat = c[c.Year == YEAR].set_index(["Area", "Technology"]).eurostat_mwh / 1e6
    out = old.to_dict()
    for tech in obs:
        for members in groups.values():
            for a in members:
                if eurostat.get((a, tech), 0) > 0:
                    out[a, tech] = national_twh(obs[tech], members) / eurostat[a, tech]
    return pd.Series(out)


def eurostat_capacity(tech: str, names: dict) -> pd.Series:
    """MW at the end of 2024 of the countries Eurostat has a value for; PV as DC. names: code -> country."""
    t = pd.read_csv(ROOT / f"data/official_{tech.lower()}_capacity.csv")
    t = t[(t.Source == "Eurostat nrg_inf_epcrw") & (t.Year == YEAR - 1) & (t["Total (MW)"] > 0)]
    mw = pd.Series(t["Total (MW)"].astype(float).values, index=t.Area)
    if tech == "PV":
        mods = code_module(ROOT)
        for code in mw.index.intersection(list(names)):
            ye, src, *_ = official_pv_dc_basis(mods, code, names[code])
            if any(x in src.get(YEAR - 1, "") for x in WITHHELD):
                print(f"PV {code}: Eurostat's value kept as published")
                continue
            print(f"PV {code}: Eurostat {mw[code]:.0f} -> DC {ye.get(YEAR - 1, np.nan):.0f} MW, {src.get(YEAR - 1)}")
            mw[code] = ye.get(YEAR - 1, np.nan)
    return mw


def write(path: Path, text: str) -> None:
    if path.exists():
        raise SystemExit(f"{path} exists")
    path.write_text(text, encoding="utf-8", newline="\n")


def capacity(args) -> None:
    args.outdir.mkdir(parents=True, exist_ok=True)
    areas = list(simulated(args.series)["Wind"].columns)
    write(args.outdir / "capacity.csv", capacities(args.series, areas).to_csv(index=False))


def scores(args) -> None:
    obs, sim = reported(args.entsoe), simulated(args.series)
    areas = list(sim["Wind"].columns)
    groups = {}
    for a in areas:
        code = ec.area_code(a)
        groups.setdefault(ec.ZONE_COUNTRY.get(code, code), []).append(a)
    cap = pd.read_csv(args.outdir / "capacity.csv")
    cap["PV"] *= DC_AC
    mean = cap[cap.year == YEAR].groupby("area")[["Wind", "PV", "csp"]].mean()
    end24 = cap[cap.year == YEAR - 1].set_index("area")
    csp_twh = cap[cap.year == YEAR].groupby("area").csp_mwh.sum() / 1e6
    share = coverage(obs, groups)
    low = set(share.index[share < 1 - ec.COVERAGE_TOLERANCE])
    cov = pd.read_csv(ROOT / "data/entsoe_coverage.csv")
    cov = cov[cov.Year == YEAR].set_index(["Area", "Technology"])
    rows = []
    for tech in ("Wind", "PV"):
        for a in areas:
            s = sim[tech][a]
            o = obs[tech][a].reindex(s.index) if a in obs[tech] else pd.Series(np.nan, index=s.index)
            c = mean.loc[a, tech] + (mean.loc[a, "csp"] if tech == "PV" else 0.0)
            ok = s.notna() & o.notna()
            why = EXCLUDED[a] if a in EXCLUDED else "no reported generation" if o[ok].sum() <= 0 else \
                f"modelled capacity {c:.1f} MW" if c < MIN_CAPACITY_MW else \
                f"ENTSO-E/Eurostat {share[a, tech]:.2f}" if share.get((a, tech), 1.0) < MIN_COVERAGE else ""
            m = metrics(s, o)
            anomaly = (s - s[ok].mean() - o + o[ok].mean())[ok]
            rows.append({"tech": tech, "area": a, "label": label(a), "why_left_out": why, "low": (a, tech) in low,
                         "coverage": share.get((a, tech), np.nan), "hours": int(ok.sum()),
                         "capacity_mw": c, "fb": fractional_bias(s, o), "nmae": m["mae"] / c if c else np.nan,
                         "nrmse": m["rmse"] / c if c else np.nan, "r": m["r"],
                         "sd_ratio": s[ok].std() / o[ok].std() if o[ok].std() > 0 else np.nan,
                         "crmse_ratio": anomaly.pow(2).mean() ** 0.5 / o[ok].std() if o[ok].std() > 0 else np.nan,
                         "missing_hours_by_month": " ".join(map(str, (~ok).groupby(ok.index.month).sum()))})
    t = pd.DataFrame(rows)
    write(args.outdir / "scores.csv", t.to_csv(index=False))

    b = []
    from weather_energy_monthly import countries_codes, countries_tracker
    names = {}
    for name, a in zip(countries_tracker, countries_codes):
        names.setdefault(ec.ZONE_COUNTRY.get(ec.area_code(a), ec.area_code(a)), name)
    for tech in ("Wind", "PV"):
        official = eurostat_capacity(tech, names)
        for code, members in groups.items():
            twh = sum(sim[tech][a].sum() for a in members) / 1e6
            mw = sum(mean.loc[a, tech] for a in members)
            entsoe = national_twh(obs[tech], members)
            if tech == "PV":
                twh -= sum(csp_twh.get(a, 0.0) for a in members)
            c = cov.loc[(members[0], tech)] if (members[0], tech) in cov.index else None
            b.append({"tech": tech, "code": code,
                      "label": label(members[0]) if len(members) == 1 else f"{ZONE_NAMES[code]} ({code})",
                      "eurostat_mw": official.get(code, np.nan), "model_mw_2024": sum(end24.loc[a, tech] for a in members),
                      "model_mw_2025": mw, "eurostat_twh": np.nan if c is None else c.eurostat_mwh / 1e6,
                      "entsoe_twh": entsoe or np.nan, "model_twh": twh,
                      "model_cf": twh * 1e6 / (mw * len(sim[tech])) if mw else np.nan,
                      "low": any((a, tech) in low for a in members)})
    b = pd.DataFrame(b)
    write(args.outdir / "capacity_energy.csv", b.to_csv(index=False))
    pd.set_option("display.width", 250, "display.max_rows", 200, "display.max_columns", 30)
    print(t.round(3).to_string())
    print(b.round(3).to_string())

    for tech in ("Wind", "PV"):
        k = t[(t.tech == tech) & (t.why_left_out == "")].sort_values("label")
        write(args.outdir / f"table_{tech.lower()}.tex", "".join(
            f"{r.label}{'$^{*}$' if r.low else ''} & {r.fb:.3f} & {r.nmae:.3f} & {r.nrmse:.3f} & {r.r:.3f} \\\\\n"
            for r in k.itertuples()))
        k = b[(b.tech == tech) & (b.model_mw_2025 >= MIN_CAPACITY_MW) &
              (b.eurostat_mw.notna() | b.eurostat_twh.notna())].sort_values("label")
        cell = lambda v, n: "{--}" if not np.isfinite(v) else f"{v:.{n}f}" if n == 3 or v < 10 else f"{v:.1f}"
        write(args.outdir / f"table_b_{tech.lower()}.tex", "".join(
            f"{r.label} & {cell(r.eurostat_mw / 1000, 2)} & {cell(r.model_mw_2024 / 1000, 2)} & "
            f"{cell(r.eurostat_twh, 2)} & {cell(r.entsoe_twh, 2)} & {cell(r.model_twh, 2)} & {cell(r.model_cf, 3)} \\\\\n"
            for r in k.itertuples()))


def taylor(args) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    if args.output.exists():
        raise SystemExit(f"{args.output} exists")
    t = pd.read_csv(args.outdir / "scores.csv")
    t = t[t.why_left_out.isna()]
    # Font settings of Figs. 5-7 (plot_local_validation.py); the same figure width gives the same text size in the paper
    plt.rcParams.update({"text.usetex": True, "font.family": "serif", "font.size": 9, "axes.titlesize": 9,
                         "axes.labelsize": 9, "xtick.labelsize": 8.5, "ytick.labelsize": 8.5, "legend.fontsize": 8.5,
                         "axes.linewidth": 0.7})
    colours = ["#4477AA", "#EE6677", "#228833", "#CCBB44", "#66CCEE", "#AA3377", "#222222"]
    markers = ["o", "s", "^", "D", "v", "P", "X"]
    names = sorted(t.label.unique())
    style = {n: (colours[i % 7], markers[(i + i // 7) % 7]) for i, n in enumerate(names)}
    limit = args.limit
    width, height, side = 7.2, 5.5, 3.02      # inches; side of one diagram
    fig = plt.figure(figsize=(width, height))
    axes = [fig.add_axes((x / width, 1.92 / height, side / width, side / height), projection="polar")
            for x in (0.1, 3.68)]
    for ax, tech, title in zip(axes, ("Wind", "PV"), ("(a) Wind", "(b) PV")):
        ax.set(thetamin=0, thetamax=90, rlim=(0, limit))
        ax.grid(False)
        ticks = [0, .2, .4, .6, .7, .8, .9, .95, .99, 1]
        ax.set_xticks(np.arccos(ticks), [f"{x:g}" for x in ticks], color="0.35")
        for x in ticks[1:-1]:
            ax.plot([np.arccos(x)] * 2, [0, limit], color="0.75", lw=0.5, ls=":")
        radii = np.arange(0, limit + 1e-9, 0.5)
        ax.set_yticks(radii, [f"{x:g}" for x in radii])
        a = np.linspace(0, np.pi / 2, 200)
        for x in radii[1:]:
            ax.plot(a, np.full_like(a, x), color="#BB5566" if x == 1 else "0.85", lw=1.3 if x == 1 else 0.6, zorder=1)
        g_th, g_r = np.meshgrid(a, np.linspace(0, limit, 200))
        cs = ax.contour(g_th, g_r, np.sqrt(1 + g_r ** 2 - 2 * g_r * np.cos(g_th)), levels=np.arange(0.25, 2.1, 0.25),
                        colors="#228833", linewidths=0.6, linestyles="--", alpha=0.6)
        # Label positions (distance from the star, direction) inside the quarter circle and away from the symbols
        at = [1 + d * np.exp(1j * np.radians(w)) for d, w in zip(cs.levels, (150, 160, 150, 135, 125, 120, 115, 110))]
        ax.clabel(cs, fontsize=7, fmt="%g", manual=[(np.angle(z), abs(z)) for z in at if abs(z) < limit])
        ax.plot(0, 1, marker="*", ms=10, color="#BB5566", clip_on=False, zorder=6)
        for r in t[t.tech == tech].itertuples():
            if r.sd_ratio > limit:
                print(f"outside the diagram: {tech} {r.label} sd ratio {r.sd_ratio:.2f} r {r.r:.3f}")
                continue
            c, m = style[r.label]
            ax.plot(np.arccos(r.r), r.sd_ratio, marker=m, ms=4.8, mec=c, mew=0.9, mfc="white" if r.low else c,
                    ls="", zorder=5 if r.low else 4, clip_on=False)
        ax.text(np.pi / 4, limit * 1.13, "Correlation", rotation=-45, ha="center", va="center", color="0.35")
        ax.set_xlabel("Standard deviation relative to reported", labelpad=14)
        ax.set_title(title, loc="left")
    handles = [plt.Line2D([], [], marker="*", ms=9, color="#BB5566", ls="", label="Reported")]
    handles += [plt.Line2D([], [], marker=m, ms=4.8, color=c, ls="", label=n) for n, (c, m) in style.items()]
    fig.legend(handles=handles, loc="lower center", bbox_to_anchor=(0.5, 0), ncol=5, frameon=False, handletextpad=0.1,
               columnspacing=0.9, labelspacing=0.35)
    fig.savefig(args.output)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(required=True)
    for name, run in (("capacity", capacity), ("scores", scores)):
        q = sub.add_parser(name)
        q.add_argument("outdir", type=Path)
        q.add_argument("--series", type=Path, default=SERIES)
        if run is scores:
            q.add_argument("--entsoe", type=Path, default=ENTSOE)
        q.set_defaults(run=run)
    q = sub.add_parser("taylor")
    q.add_argument("outdir", type=Path)
    q.add_argument("output", type=Path)
    q.add_argument("--limit", type=float, default=2.0)
    q.set_defaults(run=taylor)
    args = p.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
