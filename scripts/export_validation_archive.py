#!/usr/bin/env python3
"""Validation archive: the simulated Norwegian farm series and the benchmark scores.

    python scripts/export_validation_archive.py OUTDIR [--root ROOT] [--benchmark DIR] [--jobs 4]

Writes to the new folder OUTDIR (an existing one is refused; it appears only when everything is written and
checked):

- norwegian_wind_farms/: the hourly series of the Norwegian onshore wind farms in Sect. 4.3 of the paper,
  simulated (NetCDF), and the scores per farm and year (CSV). The simulated series are uncorrected and use the
  as-built fleet. Farms without production data at NVE are left out, as in the paper. These are the only per-farm
  series that are released: NVE's plant data are open (NLOD). The reported production is used for the scores and not
  written: NVE allows its use with attribution and "without changes", and here it is converted to UTC and to hours.
- benchmark/{2015,2020}/: scores per country and averages, the calibration factors, the usability check of the
  observations, and the official capacities used (benchmark_datasets.py).
- README.md: files, columns, sources and licences.

Official capacities that may not be redistributed (RESTRICTED). The ENTSO-E generation is public, so a mean
observed capacity factor gives the capacity back, and so does every score in capacity-factor units. The
normalized bias of another dataset does too, because its capacity factor is public; that of CERFRES does not,
because it is relative to CERFRES's own capacity, which is not released. Where the official capacity of a country, technology and year comes from such a
source at either year end, only r and the normalized bias of CERFRES are therefore kept. The same holds for the
averages over a set with such a country: the other countries' values are public, so an average gives the missing one
back, even rounded (a test with three decimals recovered it to about 1 %). All scores and factors are rounded to three
decimals, as in the paper, so that the Danish values do not show the output of single farms (docs/asbuilt_grid.md). At
the end, the CSV files are searched for the withheld values themselves (withheld_values.py); a hit stops the export.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import config
import local_validation_qa as lv
import official_tables
import withheld_values as wv

YEARS = (2015, 2025)
BENCHMARK_YEARS = (2015, 2020)
RESTRICTED = ("Terna", "ENTSO-E NGC", "MAVIR", "SEAI")   # Redistributable = no (data/official_capacity_README.md)
CF_COLUMNS = ["mean_obs", "mean_mod", "bias", "mae", "rmse"]
SCORES = CF_COLUMNS + ["nbias", "r"]
DECIMALS = 3
FARM_DIR, FARM_FILE = "norwegian_wind_farms", "norwegian_wind_farms_{}_{}.nc"
FARM_SCORES = "scores_per_farm_and_year.csv"
REPORTED = "reported_power_mw"      # for the scores only, not written (NVE's terms)


# ---- Norwegian wind farms

def farm_month(root: Path, month: pd.Period):
    """local_validation_qa.farm_month, with the longitude and the file's provenance."""
    power, info = lv.farm_month(root, month)
    f = root / f"per-farm-series/{month.year}/{month.month:02d}_{month.year}_wind_farms.nc"
    with xr.open_dataset(f) as ds:
        k = np.flatnonzero(np.char.startswith(ds.farm.values.astype(str), "NVE:")
                           & (ds.installation_type.values.astype(str) == "onshore"))
        info["lon"] = ds.longitude.values[k]
        attrs = {a: str(ds.attrs[a]) for a in ("cerfres_version", "cerfres_git_commit", "wind_other_losses")}
    return power, info, attrs


def farm_dataset(power: pd.DataFrame, info: pd.DataFrame, obs: pd.DataFrame, names: dict[str, str]) -> xr.Dataset:
    """Series per farm and hour. power: instantaneous MW (time x farm); info: rows of farm_month; obs: NVE's MWh
    per hour (time x plant). A farm-month without all its NVE plants in obs is left out, as in farm_series."""
    power = power[~power.index.duplicated()].sort_index().asfreq("h")
    mean = (power + power.shift(-1)) / 2
    period = power.index.to_period("M")
    info = info[[set(p) <= set(obs.columns) for p in info.plants]]
    farms = sorted(info.plant.unique(), key=int)
    obs = obs.reindex(power.index)
    empty = pd.DataFrame(np.nan, power.index, farms)
    inst, sim, rep, cap = (empty.copy() for _ in range(4))
    for i in info.itertuples():
        k = period == i.month
        inst.loc[k, i.plant], sim.loc[k, i.plant] = power.loc[k, i.plant], mean.loc[k, i.plant]
        rep.loc[k, i.plant] = obs.loc[k, i.plants].sum(axis=1, min_count=len(i.plants))
        cap.loc[k, i.plant] = i.mw
    last = info.sort_values("month").groupby("plant").last().loc[farms]

    def var(frame, text):
        return ("time", "farm"), frame.values.astype("float32"), {"long_name": text, "units": "MW"}

    return xr.Dataset(
        {"simulated_power_mw": var(inst, "simulated wind power at the time of the label, uncorrected"),
         "simulated_hourly_mean_mw": var(sim, "simulated wind power, mean of the values at t and t + 1 h, uncorrected"),
         REPORTED: var(rep, "production reported by NVE for the hour from t to t + 1 h (MWh per hour)"),
         "capacity_mw": var(cap, "capacity in operation in the month in CERFRES")},
        coords={"time": power.index.values, "farm": farms,
                "name": ("farm", ["; ".join(names[p] for p in ps) for ps in last.plants]),
                "nve_plant_numbers": ("farm", ["; ".join(ps) for ps in last.plants]),
                "latitude": ("farm", last.lat.values.astype("float32"), {"units": "degrees_north"}),
                "longitude": ("farm", last.lon.values.astype("float32"), {"units": "degrees_east"})})


def yearly_scores(ds: xr.Dataset) -> pd.DataFrame:
    """local_validation_qa.farm_scores per farm and year, from the dataset."""
    d = ds[["simulated_hourly_mean_mw", REPORTED, "capacity_mw"]].to_dataframe().reset_index()
    d = d.rename(columns={"farm": "plant", "simulated_hourly_mean_mw": "s", REPORTED: "o",
                          "capacity_mw": "mw"}).dropna(subset=["s", "o", "mw"]).astype({c: float for c in "so"})
    parts = [lv.farm_scores(g).reset_index().assign(year=y) for y, g in d.groupby(d.time.dt.year)]
    out = pd.concat(parts, ignore_index=True)
    out.insert(1, "name", out.plant.map(dict(zip(ds.farm.values, ds.name.values))))
    out = out.rename(columns={"plant": "farm", "MW": "capacity_mw", "bias": "normalized_mean_error",
                              "FB": "fractional_bias"})
    out["hours"] = out.hours.astype(int)
    out = out[["year"] + [c for c in out if c != "year"]].sort_values(["year", "farm"], key=pd.to_numeric)
    return out.round(DECIMALS)


def released(ds: xr.Dataset) -> xr.Dataset:
    """The dataset without NVE's production."""
    return ds.drop_vars(REPORTED)


def export_farms(root: Path, out: Path, years, jobs: int) -> None:
    months = pd.period_range(f"{years[0]}-01", f"{years[1]}-12", freq="M")
    with ProcessPoolExecutor(jobs) as pool:
        parts = list(pool.map(partial(farm_month, root), months))
    attrs = parts[0][2]
    if any(p[2] != attrs for p in parts):
        raise SystemExit("the monthly per-farm files come from different runs")
    obs, names = lv.read_nve()
    ds = farm_dataset(pd.concat([p[0] for p in parts]), pd.concat([p[1] for p in parts], ignore_index=True), obs, names)
    ds.attrs = {
        "title": "Simulated hourly generation of Norwegian onshore wind farms",
        "time_zone": "UTC",
        "fleet": "as-built: the capacity in operation in each month",
        "correction": "none (no monthly correction factor is applied)",
        "losses": f"wake losses of each farm, and other losses of {float(attrs['wind_other_losses']):.0%}",
        "cerfres_version": attrs["cerfres_version"], "cerfres_git_commit": attrs["cerfres_git_commit"],
        "farm": "first NVE plant number (vindkraftverk) of the farm; nve_plant_numbers lists all of them",
        "license": "simulated series: CC BY 4.0; plant names, numbers and positions: Norwegian Water Resources and "
                   "Energy Directorate (NVE), Norwegian Licence for Open Government Data (NLOD)"}
    folder = out / FARM_DIR
    folder.mkdir()
    written = released(ds)
    written.to_netcdf(folder / FARM_FILE.format(*years),
                      encoding={v: {"zlib": True, "complevel": 4, "shuffle": True} for v in written.data_vars})
    scores = yearly_scores(ds)
    scores.to_csv(folder / FARM_SCORES, index=False)
    print(f"farms: {ds.sizes['farm']} farms, {ds.sizes['time']} hours")
    for y, g in scores.groupby("year"):
        print(f"  {y}: {len(g)} farms, median r {g.r.median():.3f}, NMAE {g.NMAE.median():.3f}, "
              f"fractional bias {g.fractional_bias.median():.3f}")


# ---- Benchmark

def is_restricted(source: pd.Series) -> pd.Series:
    return source.astype(str).str.startswith(RESTRICTED)


def restricted_keys(capacity: pd.DataFrame, year: int) -> set[tuple[str, str]]:
    """(tech, country) whose official capacity in the year uses a restricted value at either year end."""
    c = capacity[capacity.year_end.isin((year - 1, year)) & is_restricted(capacity.source)]
    return set(zip(c.tech, c.code))


def clean_scores(m: pd.DataFrame, keys: set) -> pd.DataFrame:
    """metrics_per_country (column country) or metrics_averages (column countries) without the values that give a
    restricted capacity back."""
    m = m.copy()
    sets = m["countries" if "countries" in m else "country"].str.split()
    hide = pd.Series([any((t, c) in keys for c in cc) for t, cc in zip(m.tech, sets)], m.index, dtype=bool)
    m.loc[hide, CF_COLUMNS] = np.nan
    m.loc[hide & ~m.dataset.str.startswith("CERFRES"), "nbias"] = np.nan
    m[SCORES] = m[SCORES].round(DECIMALS)
    m["held_back"] = np.where(hide, "yes", "no")
    return m


def clean_capacity(c: pd.DataFrame) -> pd.DataFrame:
    c = c.copy()
    hide = is_restricted(c.source)
    c.loc[hide, "mw"] = np.nan
    c["redistributable"] = np.where(hide, "no", "yes")
    return c


def export_benchmark(source: Path, out: Path, year: int) -> bool:
    """Write the tables of one year; True if a value is held back."""
    src, dst = source / str(year), out / "benchmark" / str(year)
    capacity = pd.read_csv(src / "official_capacity_used.csv")
    keys = restricted_keys(capacity, year)
    factors = pd.read_csv(src / "calibration_factors.csv").drop(columns=["sum_obs", "sum_mod"])
    factors["factor"] = factors.factor.round(DECIMALS)
    usability = pd.read_csv(src / "observations_usability.csv").drop(columns=["cap_start_mw", "cap_end_mw"])
    tables = {"metrics_per_country.csv": clean_scores(pd.read_csv(src / "metrics_per_country.csv"), keys),
              "metrics_averages.csv": clean_scores(pd.read_csv(src / "metrics_averages.csv"), keys),
              "calibration_factors.csv": factors,
              "observations_usability.csv": usability,
              "official_capacity_used.csv": clean_capacity(capacity)}
    dst.mkdir(parents=True)
    for name, table in tables.items():
        table.to_csv(dst / name, index=False)
    print(f"benchmark {year}: held back in part: " + (", ".join(" ".join(k) for k in sorted(keys)) or "none"))
    return any((t[c] == v).any() for t in tables.values() for c, v in (("held_back", "yes"), ("redistributable", "no")) if c in t)


README = """# CERFRES validation archive: Norwegian wind farms and benchmark scores

Made with `scripts/export_validation_archive.py` of the CERFRES code (version {version}).

## norwegian_wind_farms

`{farm_file}`: simulated hourly series of the Norwegian onshore wind farms compared in Sect. 4.3 of the paper (time in UTC).
The series are uncorrected and use the capacity in operation in each month. Values are missing in months in
which a farm is not in operation.

| Variable | Content |
|---|---|
| `simulated_power_mw` | Simulated power at the time of the label |
| `simulated_hourly_mean_mw` | Mean of the simulated values at t and t + 1 h, compared with the reported production of the hour |
| `capacity_mw` | Capacity in operation in the month in CERFRES |

The reported production is not in this file. It is in `NVE/` of the validation data, as published by NVE: in UTC+1,
hourly up to 2024 and quarter-hourly in 2025. For the comparison it was converted to UTC, the quarter-hours were summed
to hours, and the plants in `nve_plant_numbers` were added up for each farm.

`{farm_scores}`: scores per farm and year from the hourly values: Pearson correlation (`r`), mean error, mean
absolute error (`NMAE`) and root-mean-square error (`NRMSE`) divided by the capacity, and fractional bias.

## benchmark/2015 and benchmark/2020

| File | Content |
|---|---|
| `metrics_per_country.csv` | Scores of each dataset per country (Sect. 4.4 of the paper) |
| `metrics_averages.csv` | Averages over the countries, unweighted and weighted by capacity |
| `calibration_factors.csv` | Monthly factors of calibrated CERFRES, from the training years only |
| `observations_usability.csv` | Which countries' observations are used, and why others are not |
| `official_capacity_used.csv` | Official installed capacity at the year ends, with its source |

Scores and factors are rounded to three decimals. `table` and `block` are `main`, `calibrated` or `available` (each
dataset over its own hours). `mean_obs`, `mean_mod`, `bias`, `mae` and `rmse` are in units of the capacity factor;
`nbias` is the bias divided by `mean_obs`.

{restricted}

## Sources and licences

- Simulated series and scores: CERFRES, CC BY 4.0.
- Plant data of the Norwegian farms (names, numbers, positions): Norwegian Water Resources and Energy Directorate (NVE),
  Norwegian Licence for Open Government Data (NLOD).
- Reported production used for the scores: NVE. No standard open licence. NVE allows the use of the data if NVE is named
  as the source and the content is presented without changes (https://www.nve.no/energi/energisystem/vindkraft-paa-land/data-for-utbygde-vindkraftverk-i-norge/).
- Official capacities: the source named in each row. `data/official_capacity_README.md` in the code repository gives the
  terms of each source.
"""


HELD_BACK = """Some official capacities may not be redistributed. In `official_capacity_used.csv` they are empty (`redistributable` =
no). The scores from which such a capacity could be calculated are empty as well, both for the country and for averages
over a set with this country (`held_back` = yes)."""
NOTHING_HELD_BACK = """The benchmark uses no official capacity that may not be redistributed, so no value is left out (`redistributable` = yes
and `held_back` = no in all rows)."""


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("out", type=Path, help="new folder")
    p.add_argument("--root", type=Path, default=lv.ROOT, help="loss root with per-farm-series/")
    p.add_argument("--benchmark", type=Path, default=config.DATA_ROOT / "validation/benchmark_1.3.0_2026-12-25")
    p.add_argument("--years", type=int, nargs=2, default=YEARS, metavar=("FIRST", "LAST"))
    p.add_argument("--jobs", type=int, default=4)
    a = p.parse_args(argv)
    part = a.out.with_name(a.out.name + ".part")
    for folder in (a.out, part):
        if folder.exists():
            raise SystemExit(f"{folder} exists; not overwritten")
    full = official_tables.full_paths()
    if full is None:
        raise SystemExit("the full official tables are needed to check that no withheld value is written")
    part.mkdir(parents=True)
    try:
        held_back = [export_benchmark(a.benchmark, part, year) for year in BENCHMARK_YEARS]
        export_farms(a.root, part, a.years, a.jobs)
        (part / "README.md").write_text(
            README.format(version=config.CERFRES_VERSION, farm_file=FARM_FILE.format(*a.years), farm_scores=FARM_SCORES,
                          restricted=HELD_BACK if any(held_back) else NOTHING_HELD_BACK),
            encoding="utf-8")
        leaks = wv.check_release_texts(sorted(part.rglob("*.csv")), list(full.values()))
        if leaks:   # the values are not printed
            raise SystemExit(f"{len(leaks)} withheld values in " + ", ".join(sorted({x.split(':')[0] for x in leaks})))
        part.rename(a.out)
    finally:
        shutil.rmtree(part, ignore_errors=True)   # only this run's own unfinished folder
    print("no withheld value found; written:", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
