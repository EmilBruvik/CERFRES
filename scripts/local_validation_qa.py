#!/usr/bin/env python3
"""Hourly scores below zone level: Norwegian wind farms and Danish PV regions (paper, Sect. 4.3).

    python scripts/local_validation_qa.py farms [--years 2015 2025] [--detail 2023-01] [--jobs 6]
    python scripts/local_validation_qa.py denmark [--year 2023] [--window 2023-06-01 2023-06-14] [--jobs 6]

farms: simulated against NVE's hourly production for each onshore farm, linked by the NVE plant number
  (register_ids in the per-farm file; kraftverknr in NVE's file, whose UTC+1 is shifted to UTC). Where the
  model joins two plants to one farm (Raggovidda 1 and 2), it is compared with the sum of both.
  Reported values are hourly means labelled at the start of the hour, so the simulated power, which is
  instantaneous at the label, is averaged over two consecutive time steps, as in the benchmark. MAE, RMSE
  and bias are divided by the capacity in operation in the month. Prints the median and range over the
  farms for the hours of each calendar month, each year and the whole period, and every farm for --detail.
denmark: modelled PV (as-built fleet, utility-scale and distributed) in Midtjylland and Sjaelland against
  Energi Data Service, for the window, each month and the year: r over all hours, over the hours with the
  sun above the horizon at mid-hour (centre of the region), over the hour-to-hour changes that end in such
  an hour (consecutive hours only), and over daily totals (days with all daylight hours reported);
  fractional bias. Utility rows lie in the region of their coordinates. The as-built distributed PV of a
  zone (DK1, DK2) is split over its regions with the shares of the 5.5 km grid in the same hour.

--root is a finished run root with the wind loss (scripts/apply_wind_losses.py). Reads only and prints to
stdout; plot_local_validation.py draws Figs. 5-7 from the same series. For assessment, not for tuning.
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr
from matplotlib.path import Path as Polygon
from scipy.spatial import cKDTree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config

ROOT = config.DATA_ROOT / "highres-renewable-dataset/uncalibrated-v1.3-final-losses10"
NVE_FILE = config.DATA_ROOT / "Wind_data/farm_production/vindprod2002-2025_kraftverk_utcplus1.csv"
DK_DIR = config.DATA_ROOT / "Actual_Generation/EnergiDataService_DK"
NUTS2_FILE = (config.DATA_ROOT / "pypsa-eur/data/eu_nuts2021/archive/2021-01-01/ref-nuts-2021-01m.geojson"
              / "NUTS_RG_01M_2021_4326_LEVL_2.geojson")
MIN_HOURS = 100
R_LIMIT = 0.78
# NUTS-2 code: name in the Danish data, latitude and longitude of the centre
DK_REGIONS = {"DK04": ("Region Midtjylland", 56.2, 9.2), "DK02": ("Region Sjælland", 55.4, 11.7)}
DK_ZONES = {"DK1": ("DK03", "DK04", "DK05"), "DK2": ("DK01", "DK02")}
DK_Y, DK_X = slice(616, 709), slice(525, 660)  # part of the CERRA grid that holds Denmark


# ---- Norwegian wind farms

def read_nve() -> tuple[pd.DataFrame, dict[str, str]]:
    """Production per plant in MWh per hour (UTC). NVE gives MWh per hour up to 2024 and per quarter in 2025."""
    with open(NVE_FILE, encoding="latin-1") as f:
        names, ids = (f.readline().strip().split(";")[1:] for _ in range(2))
    obs = pd.read_csv(NVE_FILE, sep=";", encoding="latin-1", skiprows=3, header=None, decimal=",",
                      index_col=0, parse_dates=True, names=["time"] + ids)
    hour = (obs.index - pd.Timedelta(hours=1)).floor("h")
    steps, valid = obs.groupby(hour).size(), obs.notna().groupby(hour).sum()
    if not steps.isin((1, 4)).all():
        raise ValueError(f"{NVE_FILE}: hours with neither one nor four values")
    obs = obs.groupby(hour).sum().where(valid.eq(steps, axis=0))
    return obs, {i: n.strip() for i, n in zip(ids, names)}


def farm_month(root: Path, month: pd.Period) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Hourly power of each onshore farm, and its NVE plants, capacity and latitude in the month."""
    f = root / f"per-farm-series/{month.year}/{month.month:02d}_{month.year}_wind_farms.nc"
    with xr.open_dataset(f) as ds:
        k = np.flatnonzero(np.char.startswith(ds.farm.values.astype(str), "NVE:")
                           & (ds.installation_type.values.astype(str) == "onshore"))
        plants = [sorted({i.split(":")[1].split("-")[0] for i in ids.split(";")}, key=int)
                  for ids in ds.register_ids.values[k].astype(str)]
        keys = [p[0] for p in plants]
        assert len(set(keys)) == len(keys)
        power = pd.DataFrame(ds.wind_power_mw[:, k].values, ds.time.values, keys)
        return power, pd.DataFrame({"plant": keys, "plants": plants, "mw": ds.capacity_mw.values[k],
                                    "lat": ds.latitude.values[k], "month": month})


def farm_series(root: Path, years, jobs: int) -> tuple[pd.DataFrame, dict[str, str]]:
    """Long table with a row per farm and hour (plant, time, s, o, mw, lat, month), and the farms' names."""
    months = pd.period_range(f"{years[0]}-01", f"{years[1]}-12", freq="M")
    with ProcessPoolExecutor(jobs) as pool:
        parts = list(pool.map(partial(farm_month, root), months))
    sim = pd.concat([p for p, _ in parts]).sort_index()
    sim = sim[~sim.index.duplicated()].asfreq("h")
    sim = (sim + sim.shift(-1)) / 2
    obs, plant_names = read_nve()
    obs, period, names, out = obs.reindex(sim.index), sim.index.to_period("M"), {}, []
    for _, info in parts:
        k = period == info.month.iloc[0]
        s, o = sim[k], obs[k]
        for i in info.itertuples():
            if not set(i.plants) <= set(o.columns):
                continue
            names[i.plant] = " + ".join(plant_names[p] for p in i.plants)
            out.append(pd.DataFrame({"plant": i.plant, "time": s.index, "s": s[i.plant].values, "mw": i.mw,
                                     "o": o[i.plants].sum(axis=1, min_count=len(i.plants)).values,
                                     "lat": i.lat, "month": i.month}))
    return pd.concat(out).dropna(), names


def farm_scores(d: pd.DataFrame) -> pd.DataFrame:
    def score(g):
        e = (g.s - g.o) / g.mw
        varies = len(g) >= MIN_HOURS and g.o.std() > 0
        return pd.Series({"MW": g.mw.iloc[-1], "hours": len(g), "r": g.s.corr(g.o) if varies else np.nan,
                          "bias": e.mean(), "FB": 2 * (g.s - g.o).sum() / (g.s + g.o).sum(),
                          "NMAE": e.abs().mean(), "NRMSE": (e ** 2).mean() ** .5})
    return d.groupby("plant")[["s", "o", "mw"]].apply(score).dropna(subset="r")


def farms(args) -> None:
    d, names = farm_series(args.root, args.years, args.jobs)

    def line(label, part):
        x = farm_scores(part)
        text = "  ".join(f"{c} {x[c].median():.3f} [{x[c].min():.3f}, {x[c].max():.3f}]"
                         for c in ("r", "bias", "FB", "NMAE"))
        print(f"{label}: {len(x)} farms, median [range]: {text}  "
              f"r >= {R_LIMIT}: {(x.r >= R_LIMIT).sum()}  overestimated: {(x.FB > 0).sum()}", flush=True)
        return x

    line(f"{args.years[0]}-{args.years[1]}", d)
    for y, part in d.groupby(d.time.dt.year):
        line(str(y), part)
    detail = pd.Period(args.detail, "M")
    for m, part in d[d.time.dt.year == detail.year].groupby("month"):
        line(str(m), part)
    x = line(f"detail {detail}", d[d.month == detail]).round(3)
    x.insert(0, "name", [names[i] for i in x.index])
    print(x.sort_values("r").to_string())


# ---- Danish regions

def nuts2_index():
    """Function (lat, lon) -> NUTS-2 code: the region that holds the point, else the nearest one (coast)."""
    codes, rings = [], []
    for f in json.loads(NUTS2_FILE.read_text(encoding="utf-8"))["features"]:
        g = f["geometry"]
        for part in g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]:
            ring = np.array(part[0])[:, :2]
            if ring[:, 0].max() > 6 and ring[:, 0].min() < 18 and ring[:, 1].max() > 53 and ring[:, 1].min() < 59.5:
                codes.append(f["properties"]["NUTS_ID"])
                rings.append(ring)
    scale = np.array([np.cos(np.radians(56)), 1])
    tree = cKDTree(np.concatenate(rings) * scale)
    owner = np.repeat(codes, [len(r) for r in rings])

    def find(lat, lon):
        points = np.column_stack([np.ravel(lon), np.ravel(lat)])
        out = owner[tree.query(points * scale)[1]].astype("U4")
        for code, ring in zip(codes, rings):
            out[Polygon(ring).contains_points(points)] = code
        return out
    return find


def region_pv(root: Path, year: int, month: int) -> pd.DataFrame:
    find, name = nuts2_index(), f"{month:02d}_{year}"
    with xr.open_dataset(root / f"per-farm-series/{year}/{name}_pv_farms.nc") as ds:
        rows = np.flatnonzero(np.isin(ds.area.values.astype(str), list(DK_ZONES)))
        utility = ds.pv_power_mw[:, rows].to_pandas()
        utility.columns = find(ds.latitude.values[rows], ds.longitude.values[rows])
        utility = utility.T.groupby(level=0).sum().T
        distributed = ds.distributed_pv_power_mw.sel(distributed_area=list(DK_ZONES)).to_pandas()
    with xr.open_dataset(root / f"per-farm-production/{year}/{name}_pv_wind_grid.nc") as ds:
        ds = ds.isel(y=DK_Y, x=DK_X)
        cells = find(ds.latitude.values, ds.longitude.values)
        grid = ds.pv_power_mw_distributed.values.reshape(ds.sizes["time"], -1)
    out = {}
    for zone, codes in DK_ZONES.items():
        parts = {c: grid[:, cells == c].sum(axis=1) for c in codes}
        total = sum(parts.values())
        for c in codes:
            share = np.divide(parts[c], total, out=np.zeros_like(total), where=total > 0)
            out[c] = utility.get(c, 0) + share * distributed[zone]
    out = pd.DataFrame(out)
    with xr.open_dataset(root / f"country-aggregated-production/{year}/{name}_pv_wind_country_timeseries.nc") as ds:
        zones = ds.pv_power_mw.sel(area=list(DK_ZONES)).to_pandas().sum()
    print(f"  {year}-{month:02d}: sum of the regions / zone series "
          + ", ".join(f"{z} {out[list(c)].sum().sum() / zones[z]:.4f}" for z, c in DK_ZONES.items()), flush=True)
    return out


def region_series(root: Path, year: int, jobs: int, months=range(1, 13)) -> dict[str, pd.DataFrame]:
    """Per region: simulated (s), reported (o) and whether the sun is up, for every hour of the months."""
    with ProcessPoolExecutor(jobs) as pool:
        sim = pd.concat(pool.map(partial(region_pv, root, year), months)).sort_index()
    sim = sim[~sim.index.duplicated()].asfreq("h")
    obs = pd.read_csv(DK_DIR / f"{year}_dk_regions.csv")
    obs["time"] = pd.to_datetime(obs.TimeUTC, utc=True).dt.tz_localize(None)
    out = {}
    for code, (name, lat, lon) in DK_REGIONS.items():
        reported = obs[obs.RegionName == name].set_index("time").solar_mw
        out[name] = pd.DataFrame({"s": sim[code], "o": reported.reindex(sim.index)})
        out[name]["up"] = sun_is_up(sim.index, lat, lon)
    return out


def sun_is_up(t: pd.DatetimeIndex, lat: float, lon: float) -> np.ndarray:
    """Sun above the horizon at the middle of the hour that starts at t (UTC)."""
    decl = np.radians(23.45 * np.sin(2 * np.pi * (284 + t.day_of_year.to_numpy()) / 365))
    angle, lat = np.radians(15 * (t.hour.to_numpy() + 0.5 - 12) + lon), np.radians(lat)
    return np.sin(lat) * np.sin(decl) + np.cos(lat) * np.cos(decl) * np.cos(angle) > 0


def pv_scores(d: pd.DataFrame) -> str:
    gaps = d.o.isna() & d.up
    complete = ~gaps.groupby(d.index.date).transform("any")
    ramps = d[["s", "o"]].diff()[d.up]  # empty next to a missing hour
    daily = d.loc[complete, ["s", "o"]].groupby(d.index[complete].date).sum()
    v = d.dropna()
    return (f"{len(v)} h, {len(daily)} complete days, r: all hours {d.s.corr(d.o):.3f}, "
            f"daylight {d.s[d.up].corr(d.o[d.up]):.3f}, daylight changes {ramps.s.corr(ramps.o):.3f}, "
            f"daily totals {daily.s.corr(daily.o):.3f}; FB {2 * (v.s - v.o).sum() / (v.s + v.o).sum():+.2f}")


def denmark(args) -> None:
    for name, d in region_series(args.root, args.year, args.jobs).items():
        print(f"{name}\n  {args.window[0]} to {args.window[1]}: {pv_scores(d.loc[args.window[0]:args.window[1]])}")
        for m, part in d.groupby(d.index.month):
            print(f"  month {m:2d}: {pv_scores(part)}")
        print(f"  {args.year}: {pv_scores(d)}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="check", required=True)
    f, k = sub.add_parser("farms"), sub.add_parser("denmark")
    for s in (f, k):
        s.add_argument("--root", type=Path, default=ROOT)
        s.add_argument("--jobs", type=int, default=6)
    f.add_argument("--years", type=int, nargs=2, default=(2015, 2025), metavar=("FIRST", "LAST"))
    f.add_argument("--detail", default="2023-01", metavar="YYYY-MM")
    k.add_argument("--year", type=int, default=2023)
    k.add_argument("--window", nargs=2, default=("2023-06-01", "2023-06-14"), metavar=("FIRST", "LAST"))
    args = p.parse_args(argv)
    (farms if args.check == "farms" else denmark)(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
