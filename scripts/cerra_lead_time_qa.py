#!/usr/bin/env python3
"""Lead times of the CERRA forecasts in the input files, and a check for spin-up effects.

The input files are CERRA forecasts requested with these starts and lead times (the CERRA download
scripts in the data root):

    height levels (wind model):  starts every 3 h (00, 03, ..., 21 UTC), leads 3, 4, 5 h
    single levels (PV model):    starts 00, 06, 12, 18 UTC (files time1-time4), leads 1-6 h

The files hold valid times only, so the lead follows from the UTC hour: 3 + hour % 3 for wind, the
position in each block of six steps for the single levels.

    python scripts/cerra_lead_time_qa.py axes [--years 1995 2025] [--jobs 8]
    python scripts/cerra_lead_time_qa.py wind [--months 2020-jan ...] [--jobs 4]
    python scripts/cerra_lead_time_qa.py radiation [--months 2020-jul ...] [--jobs 3]

axes: the UTC hours of every file agree with the starts and leads above (exit code 1 if not).
wind: 100 m wind speed by lead, first 241 h of each month. roughness: RMS difference of a cell from
  the mean of its four neighbours; hourly change: RMS over the cells, by lead of the two hours.
radiation: single levels, first 8 days. 10 m wind by lead, and for each daylight UTC hour the ratio
  of the hourly radiation to that at the top of the atmosphere (kt) and the roughness divided by the
  mean. Each UTC hour has one lead only, so an effect of the lead shows as a step against the hours
  before and after it, not as a difference between the averages of the leads.

Both checks use the central part of the domain (y 200-900, x 150-850). They look at the input fields,
not at the accuracy of the modelled generation. Prints to stdout; reads the CERRA files, writes nothing.
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import netCDF4
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config

MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
Y, X = slice(200, 900), slice(150, 850)
WIND_MONTHS = ("2015-apr", "2015-oct", "2020-jan", "2020-jul")
RADIATION_MONTHS = ("2015-apr", "2015-jun", "2020-jul")
WIND_HOURS, WIND_HEIGHT = 241, 100
RADIATION_DAYS, MIN_COS_ZENITH, MIN_DAYLIGHT = 8, 0.35, 0.3
SOLAR_CONSTANT = 1361.0


def wind_file(year, month) -> Path:
    return Path(config.CERRA_MULTI_LEVEL_DIR) / str(year) / f"cerra_{year}_multi_level_{month}.nc"


def single_file(year, month, part) -> Path:
    return (Path(config.CERRA_SINGLE_LEVEL_DIR) / str(year)
            / f"reanalysis-cerra-single-levels-{month}-{year}-time{part}.nc")


def hours(ds, n=None) -> np.ndarray:
    """Valid times as whole hours since 1970-01-01 UTC."""
    return np.ma.filled(ds["valid_time"][:n]).astype("int64") // 3600


def mean_square_roughness(a: np.ndarray) -> float:
    neighbours = (a[:-2, 1:-1] + a[2:, 1:-1] + a[1:-1, :-2] + a[1:-1, 2:]) / 4
    return float(np.mean((a[1:-1, 1:-1] - neighbours) ** 2))


def check_axes(year: int) -> tuple[Counter, list[str]]:
    """Counts of the files of a year that agree, and a line for each that does not."""
    good, bad = Counter(), []
    for month in MONTHS:
        checks = [("height levels", wind_file(year, month), None)]
        checks += [("single levels", single_file(year, month, p), p) for p in range(1, 5)]
        for kind, path, part in checks:
            if not path.exists():
                bad.append(f"{path}: missing")
                continue
            with netCDF4.Dataset(path) as ds:
                t = hours(ds)
            if part is None:  # contiguous from 03 UTC to 02 UTC: every start, leads 3-5
                ok = t[0] % 24 == 3 and t[-1] % 24 == 2 and bool((np.diff(t) == 1).all())
            else:  # six hours after the file's start
                ok = set((t % 24).tolist()) == {(6 * (part - 1) + lead) % 24 for lead in range(1, 7)}
            if ok:
                good[kind] += 1
            else:
                bad.append(f"{path}: UTC hours {sorted(set((t % 24).tolist()))}, {len(t)} steps")
    return good, bad


def check_wind(month: str) -> str:
    year, name = month.split("-")
    rough, mean = ({3: [], 4: [], 5: []} for _ in range(2))
    change = {"3 to 4": [], "4 to 5": [], "5 to 3 (next forecast)": []}
    into = {4: "3 to 4", 5: "4 to 5", 3: "5 to 3 (next forecast)"}
    previous = None
    with netCDF4.Dataset(wind_file(year, name)) as ds:
        level = np.ma.filled(ds["heightAboveGround"][:]).astype(int).tolist().index(WIND_HEIGHT)
        t = hours(ds, WIND_HOURS)
        for a in range(0, WIND_HOURS, 24):
            block = np.ma.filled(ds["ws"][a:min(WIND_HOURS, a + 24), level, Y, X]).astype("f4")
            for i, ws in enumerate(block):
                lead = 3 + int(t[a + i] % 3)
                rough[lead].append(mean_square_roughness(ws))
                mean[lead].append(float(ws.mean()))
                if previous is not None:
                    change[into[lead]].append(float(np.mean((ws - previous) ** 2)))
                previous = ws
    lines = [f"{month}: wind speed at {WIND_HEIGHT} m, m/s"]
    lines += [f"  lead {k} h: mean {np.mean(mean[k]):.3f}, roughness {np.mean(rough[k]) ** .5:.4f}" for k in (3, 4, 5)]
    lines += [f"  hourly change, lead {k}: {np.mean(v) ** .5:.4f}" for k, v in change.items()]
    return "\n".join(lines)


def check_radiation(month: str) -> str:
    year, name = month.split("-")
    n = RADIATION_DAYS * 6
    ws_mean, ws_rough = ({k: [] for k in range(1, 7)} for _ in range(2))
    kt, rough = {}, {}
    for part in range(1, 5):
        with netCDF4.Dataset(single_file(year, name, part)) as ds:
            lat = np.deg2rad(np.asarray(ds["latitude"][Y, X]))
            lon = np.asarray(ds["longitude"][Y, X])
            t = hours(ds, n)
            ssrd = np.ma.filled(ds["ssrd"][:n, Y, X]).astype("f8")
            ws = np.ma.filled(ds["si10"][:n, Y, X]).astype("f4")
        for i in range(n):
            lead = i % 6 + 1
            ws_mean[lead].append(float(ws[i].mean()))
            ws_rough[lead].append(mean_square_roughness(ws[i]))
            energy = ssrd[i] - (ssrd[i - 1] if lead > 1 else 0)  # J/m2 of the hour ending at t
            day = (np.datetime64(int(t[i]), "h") - np.datetime64(f"{year}-01-01", "h")).astype(int) / 24
            decl = np.deg2rad(23.44) * np.sin(2 * np.pi * (day - 81) / 365)
            angle = np.deg2rad((t[i] % 24 - 0.5 - 12) * 15 + lon)  # sun at the middle of the hour
            cosz = np.sin(lat) * np.sin(decl) + np.cos(lat) * np.cos(decl) * np.cos(angle)
            day_cells = cosz > MIN_COS_ZENITH
            if day_cells.mean() > MIN_DAYLIGHT:
                key = (int(t[i] % 24), lead)
                ratio = energy[day_cells] / (3600 * SOLAR_CONSTANT * cosz[day_cells])
                kt.setdefault(key, []).append(float(ratio.mean()))
                rough.setdefault(key, []).append(mean_square_roughness(energy) ** .5 / float(energy.mean()))
    lines = [f"{month}: single levels"]
    lines += [f"  10 m wind, lead {k} h: mean {np.mean(ws_mean[k]):.3f}, roughness {np.mean(ws_rough[k]) ** .5:.4f}"
              for k in ws_mean]
    lines += [f"  radiation, hour ending {h:02d} UTC, lead {k} h: kt {np.mean(kt[h, k]):.3f}, "
              f"relative roughness {np.mean(rough[h, k]):.4f}" for h, k in sorted(kt)]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="check", required=True)
    a = sub.add_parser("axes")
    a.add_argument("--years", type=int, nargs=2, default=(1995, 2025), metavar=("FIRST", "LAST"))
    a.add_argument("--jobs", type=int, default=8)
    for name, months, jobs in (("wind", WIND_MONTHS, 4), ("radiation", RADIATION_MONTHS, 3)):
        s = sub.add_parser(name)
        s.add_argument("--months", nargs="+", default=months, metavar="YYYY-mmm")
        s.add_argument("--jobs", type=int, default=jobs)
    args = p.parse_args(argv)
    with ProcessPoolExecutor(args.jobs) as pool:
        if args.check != "axes":
            for text in pool.map(check_wind if args.check == "wind" else check_radiation, args.months):
                print(text, flush=True)
            return 0
        good, bad = Counter(), []
        for g, b in pool.map(check_axes, range(args.years[0], args.years[1] + 1)):
            good += g
            bad += b
    for kind, n in sorted(good.items()):
        print(f"{kind}: {n} files agree")
    print(f"{len(bad)} files missing or different")
    print("\n".join(bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
