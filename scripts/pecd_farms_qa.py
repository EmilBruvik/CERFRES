#!/usr/bin/env python3
"""Do the farm-level series add accuracy beyond the zone level? Norwegian wind farms (paper, Sect. 4.3).

    python scripts/pecd_farms_qa.py [--years 2015 2020 2023] [--jobs 6] [--farms OUT.csv]

Three estimates of the hourly capacity factor of each onshore farm are scored against NVE's production, for
the same farms and hours as in local_validation_qa.py:

  farm        CERFRES, simulated for the farm (uncorrected, as-built fleet)
  zone mean   CERFRES, capacity-weighted mean of all its farms in the PECD zone of the farm
  PECD        PECD 4.2, onshore capacity factor of the zone (existing fleet, file of fetch_pecd.py)

farm against zone mean shows what the farm level adds, with the same weather data and model. farm against PECD
also contains the differences between the datasets (ERA5 with the Global Wind Atlas, losses and turbine
parameters set per country in PECD). A farm belongs to the zone whose mask covers its 0.25 degree cell most
(benchmark_datasets.PecdMasks). Simulated and PECD values are instantaneous and averaged over two time steps.

Per farm and year: r, NMAE, NRMSE, bias (all relative to capacity) and FB; "scaled" is the NMAE after each
series is scaled to the reported mean of the farm and year, so it shows the timing without the mean bias.
"differences" is the correlation, over the hours, between the simulated and the reported deviation of the farm
from the zone mean, which a zone series cannot have. "annual" is the correlation over the farms between the
mean capacity factors of the year. Reads only. For assessment, not for tuning.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import benchmark_datasets as bd
import config
import local_validation_qa as lv

SERIES = {"farm": "CERFRES farm", "zone": "CERFRES zone mean", "pecd": "PECD 4.2 zone"}


def longitude(root: Path, month: pd.Period) -> np.ndarray:
    """Longitude per farm, in the order of local_validation_qa.farm_month."""
    f = root / f"per-farm-series/{month.year}/{month.month:02d}_{month.year}_wind_farms.nc"
    with xr.open_dataset(f) as ds:
        k = np.flatnonzero(np.char.startswith(ds.farm.values.astype(str), "NVE:")
                           & (ds.installation_type.values.astype(str) == "onshore"))
        return ds.longitude.values[k]


def month_part(root: Path, month: pd.Period):
    power, info = lv.farm_month(root, month)
    info["lon"] = longitude(root, month)
    return power, info


def zone_means(power: pd.DataFrame, mw: pd.Series, zone: pd.Series) -> pd.DataFrame:
    """Capacity-weighted mean capacity factor per zone (time x zone). power: MW (time x farm); mw, zone: per farm."""
    return power.T.groupby(zone).sum().T / mw.groupby(zone).sum()


def farm_table(root: Path, pecd_root: Path, year: int, jobs: int) -> tuple[pd.DataFrame, dict[str, str]]:
    """A row per farm and hour with the capacity factors o, farm, zone, pecd, and mw, zone_name, plant, time."""
    d, names = lv.farm_series(root, (year, year), jobs)
    with ProcessPoolExecutor(jobs) as pool:
        parts = list(pool.map(partial(month_part, root), pd.period_range(f"{year}-01", f"{year}-12", freq="M")))
    with tempfile.TemporaryDirectory() as tmp:
        masks = bd.PecdMasks(pecd_root, Path(tmp))
        zones, means = {}, []
        for power, info in parts:
            z = pd.Series(masks.assign("PEON", info.lat.values, info.lon.values, ["NO"] * len(info)), info.plant)
            zones.update(z)
            means.append(zone_means(power, info.set_index("plant").mw, z))
    mean = pd.concat(means).sort_index()
    mean = mean[~mean.index.duplicated()].asfreq("h")
    mean = (mean + mean.shift(-1)) / 2
    pecd = bd.instant_to_interval(bd.pecd_wind_zones(pecd_root, year, "onshore"))
    pecd.index = pecd.index.tz_localize(None)
    d["zone_name"] = d.plant.map(zones)
    if d.zone_name.eq("").any():
        raise ValueError("farms without a PECD zone")
    for col, frame in (("zone", mean), ("pecd", pecd)):
        long = frame[sorted(set(d.zone_name))].rename_axis(index="time", columns="zone_name").stack().rename(col)
        d = d.merge(long.reset_index(), on=["time", "zone_name"], how="left")
    d["farm"], d["o"] = d.s / d.mw, d.o / d.mw
    n = len(d)
    d = d.drop(columns="s").dropna(subset=["o", *SERIES])
    print(f"{year}: {n - len(d)} of {n} farm hours left out (no value in one of the series)")
    return d, names


def scores(d: pd.DataFrame) -> pd.DataFrame:
    """Scores per farm (rows) and series (columns: score, series); farms as in local_validation_qa.farm_scores."""
    d = d.assign(o_zone=(d.o * d.mw).groupby([d.time, d.zone_name]).transform("sum")
                 / d.mw.groupby([d.time, d.zone_name]).transform("sum"))
    rows = {}
    for plant, g in d.groupby("plant"):
        if len(g) < lv.MIN_HOURS or not g.o.std() > 0:
            continue
        row = {("info", "zone"): g.zone_name.iloc[0], ("info", "mw"): g.mw.iloc[-1], ("info", "hours"): len(g),
               ("mean", "reported"): g.o.mean()}
        for k in SERIES:
            e = g[k] - g.o
            row |= {("r", k): g[k].corr(g.o), ("NMAE", k): e.abs().mean(), ("NRMSE", k): (e ** 2).mean() ** .5,
                    ("bias", k): e.mean(), ("FB", k): 2 * e.sum() / (g[k] + g.o).sum(), ("mean", k): g[k].mean(),
                    ("scaled", k): (g[k] * g.o.mean() / g[k].mean() - g.o).abs().mean()}
        row["differences", "farm"] = (g.farm - g.zone).corr(g.o - g.o_zone)
        rows[plant] = row
    out = pd.DataFrame.from_dict(rows, orient="index")
    out.columns = pd.MultiIndex.from_tuples(out.columns)
    return out


def report(x: pd.DataFrame, label: str) -> None:
    print(f"\n{label}: {len(x)} farms, " + ", ".join(f"{z} {n}" for z, n in x["info"].zone.value_counts().sort_index().items()))
    print(f"  {'median [range]':<18}" + "".join(f"{c:>26}" for c in ("r", "NMAE", "NRMSE", "FB", "scaled NMAE")))
    for k, name in SERIES.items():
        print(f"  {name:<18}" + "".join(
            f"{x[c, k].median():>10.3f} [{x[c, k].min():6.3f},{x[c, k].max():6.3f}]" for c in ("r", "NMAE", "NRMSE", "FB", "scaled")))
    print(f"  {'mean over farms':<18}" + "  ".join(
        f"{k}: r {x['r', k].mean():.3f} NMAE {x['NMAE', k].mean():.3f} NRMSE {x['NRMSE', k].mean():.3f} "
        f"|FB| {x['FB', k].abs().mean():.3f}" for k in SERIES))
    for k in ("zone", "pecd"):
        print(f"  farm better than {SERIES[k]}: r {(x['r', 'farm'] > x['r', k]).sum()}, "
              + ", ".join(f"{c} {(x[c, 'farm'] < x[c, k]).sum()}" for c in ("NMAE", "NRMSE", "scaled"))
              + f", |FB| {(x['FB', 'farm'].abs() < x['FB', k].abs()).sum()}")
    print("  overestimated farms: " + ", ".join(f"{k} {(x['FB', k] > 0).sum()}" for k in SERIES))
    print("  annual means over the farms, r: " + ", ".join(f"{k} {x['mean', k].corr(x['mean', 'reported']):.3f}" for k in SERIES)
          + "; standard deviation: " + ", ".join(f"{k} {x['mean', k].std():.3f}" for k in ["reported", *SERIES]))
    alone = x["info"].zone.map(x["info"].zone.value_counts()) > 1
    diff = x.loc[alone, ("differences", "farm")]
    print(f"  differences from the zone mean, r: median {diff.median():.3f} [{diff.min():.3f}, {diff.max():.3f}]")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--years", type=int, nargs="+", default=(2015, 2020, 2023))
    p.add_argument("--root", type=Path, default=lv.ROOT)
    p.add_argument("--pecd-root", type=Path, default=config.DATA_ROOT / "PECD4.2")
    p.add_argument("--jobs", type=int, default=6)
    p.add_argument("--farms", type=Path, help="write the scores per farm and year to this new CSV file")
    args = p.parse_args(argv)
    if args.farms and args.farms.exists():
        p.error(f"{args.farms} exists")
    parts = []
    for year in args.years:
        d, names = farm_table(args.root, args.pecd_root, year, args.jobs)
        x = scores(d)
        report(x, str(year))
        for z, part in x.groupby(("info", "zone")):
            print(f"    {z} ({len(part)}): " + ", ".join(
                f"{k} r {part['r', k].median():.3f} NMAE {part['NMAE', k].median():.3f} FB {part['FB', k].median():+.2f}" for k in SERIES))
        print("  PECD shifted by -1, 0, +1 h, median r: " + ", ".join(
            f"{d.groupby('plant')[['pecd', 'o']].apply(lambda g: g.pecd.shift(h).corr(g.o)).median():.3f}" for h in (-1, 0, 1)), flush=True)
        x.columns = ["_".join(c) for c in x.columns]
        x.insert(0, "name", [names[i] for i in x.index])
        parts.append(x.assign(year=year))
    if args.farms:
        pd.concat(parts).rename_axis("farm").round(4).to_csv(args.farms)
    return 0


if __name__ == "__main__":
    sys.exit(main())
