"""Error check for the TZ removal (internal): do the remaining PV farms yield like the TZ farms?

The scaling (pv_regional_scaling) gives the TZ farms' capacity to the remaining farms of the same
region, so the substitution is right if the two groups have the same capacity-weighted specific
yield. There are no per-farm PV outputs, so the farm yield is that of its grid cell in the
v1.2.0 gridded per-farm production (pv_power_mw, which holds the PV 2025 fleet; no CERRA is read):

    y(cell) = energy of the cell in the year / MWp-equivalent capacity of the 2025 fleet in the cell

The fleet is GEM's with the TZ rows kept (sources={}, drop_tz=False): the fleet the grids were
made from. Capacity is in MWp-equivalent (MWac x 1.25), because the model's output is close to
proportional to DC capacity; the target rating differs from it by one factor per region, which
cancels in the ratios. Per region (the scaling's regions; the country for the like-for-like case):

    Y_tz  = sum(c_i y_i) / sum(c_i) over the TZ farms of the 2025 fleet
    Y_rem = the same over the remaining farms (as the scaling weights them: capacity in the 2025 fleet)
    error = Y_rem / Y_tz - 1

and nationally: sum_r C_tz,r Y_rem,r / sum_r C_tz,r Y_tz,r - 1 (the regional scaling), next to
the plain national Y_rem / Y_tz - 1 (as a national scaling would do it). Most cells hold one
farm, so a cell's yield includes its farms' mounting (single-axis tracking above 50 MW from 2019,
the roof-mount temperature model below 1 MW) as well as its weather: the error is that of the
substitution as the model makes it, location and mounting together, for one year.

The TZ rows are used here under CC BY-NC 4.0 for non-commercial research; only aggregates are
written (totals, means, error figures). Run on cyclone1 with nice and at most 2 threads.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import pv_regional_scaling as prs  # noqa: E402

GRID_DIR = Path("/Data/gfi/vindenergi/nab015/highres-renewable-dataset/uncalibrated-v1.2/per-farm-production")
COUNTRIES = ("Spain", "Netherlands", "Ukraine")
BLOCK = 23  # time chunk of the files


def farm_table(countries) -> pd.DataFrame:
    import weather_energy_monthly as wem

    pv = wem.load_pv_tracker(sources={}, drop_tz=False, verbose=False)
    domain = set(wem.countries_tracker)
    rows = []
    for country in sorted(domain & set(pv["Country/Area"])):
        sub = pv[pv["Country/Area"] == country]
        sub = sub[wem.pv_fleet_2025_mask(sub, country)].copy()
        sub["Latitude"] = pd.to_numeric(sub["Latitude"], errors="coerce")
        sub["Longitude"] = pd.to_numeric(sub["Longitude"], errors="coerce")
        sub = sub.dropna(subset=["Latitude", "Longitude"])
        rows.append(sub)
    fleet = pd.concat(rows, ignore_index=True)
    fleet["capp"] = prs.capacity(fleet) * prs.rating_factor(fleet["Capacity Rating"], prs.MWP)
    fleet["tz"] = prs.is_tz(fleet)
    fleet["Region"] = None
    targets = prs.read_targets(ROOT / "data" / "pv_regional_targets.csv")
    for country in countries:
        m = (fleet["Country/Area"] == country).to_numpy()
        case = prs.REGIONAL if (targets["Country"] == country).any() else prs.LIKE_FOR_LIKE
        fleet.loc[m, "Region"] = prs.assign_regions(fleet[m], country, case).to_numpy()
    return fleet


def cell_energy(year: int, grid_dir: Path, fleet: pd.DataFrame, countries) -> tuple[pd.DataFrame, dict]:
    """Cells (y, x) of the fleet and their energy in the year (MWh) for the countries' boxes."""
    import netCDF4
    import weather_energy_monthly as wem

    first = grid_dir / str(year) / f"01_{year}_pv_wind_grid.nc"
    with netCDF4.Dataset(first) as d:
        lat, lon = d["latitude"][:], d["longitude"][:]
    idx = wem.GridIndexer(np.asarray(lat), np.asarray(lon))
    y, x = idx.map_points(fleet["Latitude"].to_numpy(float), fleet["Longitude"].to_numpy(float))
    fleet["y"], fleet["x"] = y, x
    boxes = {}
    for c in countries:
        s = fleet[fleet["Country/Area"] == c]
        boxes[c] = (int(s.y.min()), int(s.y.max()) + 1, int(s.x.min()), int(s.x.max()) + 1)
    energy = {c: np.zeros((b[1] - b[0], b[3] - b[2])) for c, b in boxes.items()}
    hours = 0
    for month in range(1, 13):
        path = grid_dir / str(year) / f"{month:02d}_{year}_pv_wind_grid.nc"
        with netCDF4.Dataset(path) as d:
            v = d["pv_power_mw"]
            v.set_auto_mask(False)
            n = v.shape[0]
            hours += n
            for t0 in range(0, n, BLOCK):
                t1 = min(n, t0 + BLOCK)
                for c, (y0, y1, x0, x1) in boxes.items():
                    energy[c] += v[t0:t1, y0:y1, x0:x1].astype(np.float64).sum(axis=0)
        print(f"{path.name}: done", flush=True)
    return energy, {"boxes": boxes, "hours": hours}


def farm_yields(fleet: pd.DataFrame, energy: dict, boxes: dict, country: str) -> pd.DataFrame:
    """The country's rows with the specific yield of their cell (MWh/MWp) and whether it is > 0."""
    cell_cap = fleet.groupby(["y", "x"])["capp"].sum()
    y0, y1, x0, x1 = boxes[country]
    s = fleet[fleet["Country/Area"] == country].copy()
    e = energy[country][s.y.to_numpy() - y0, s.x.to_numpy() - x0]
    cap = cell_cap.reindex(pd.MultiIndex.from_arrays([s.y, s.x])).to_numpy()
    s["yield"] = np.where(cap > 0, e / cap, np.nan)
    s["covered"] = s["yield"] > 0
    return s


def _wmean(g: pd.DataFrame) -> float:
    ok = g[g.covered]
    return float((ok.capp * ok["yield"]).sum() / ok.capp.sum()) if ok.capp.sum() > 0 else np.nan


def check(fleet: pd.DataFrame, energy: dict, boxes: dict, countries) -> tuple[pd.DataFrame, pd.DataFrame]:
    out, nat = [], []
    for c in countries:
        s = farm_yields(fleet, energy, boxes, c)
        for region, g in s.groupby("Region"):
            rec = {"Country": c, "Region": region}
            for name, grp in (("TZ", g[g.tz]), ("Remaining", g[~g.tz])):
                ok = grp[grp.covered]
                rec[f"{name} MWp-eq"] = grp.capp.sum()
                rec[f"{name} covered (%)"] = 100 * ok.capp.sum() / grp.capp.sum() if grp.capp.sum() > 0 else np.nan
                rec[f"{name} yield (MWh/MWp)"] = (ok.capp * ok["yield"]).sum() / ok.capp.sum() if ok.capp.sum() > 0 else np.nan
            rec["Error (%)"] = 100 * (rec["Remaining yield (MWh/MWp)"] / rec["TZ yield (MWh/MWp)"] - 1)
            out.append(rec)
        r = pd.DataFrame([o for o in out if o["Country"] == c])
        both = r.dropna(subset=["TZ yield (MWh/MWp)", "Remaining yield (MWh/MWp)"])
        ok = s[s.covered]
        tz_y = (ok[ok.tz].capp * ok[ok.tz]["yield"]).sum() / ok[ok.tz].capp.sum()
        rem_y = (ok[~ok.tz].capp * ok[~ok.tz]["yield"]).sum() / ok[~ok.tz].capp.sum()
        # Regional scaling: the TZ capacity of each region produces at the region's remaining yield.
        w = both["TZ MWp-eq"]
        regional = (w * both["Remaining yield (MWh/MWp)"]).sum() / (w * both["TZ yield (MWh/MWp)"]).sum() - 1
        nat.append({"Country": c, "TZ MWp-eq": s[s.tz].capp.sum(), "Remaining MWp-eq": s[~s.tz].capp.sum(),
                    "TZ yield (MWh/MWp)": tz_y, "Remaining yield (MWh/MWp)": rem_y,
                    "Error, national weights (%)": 100 * (rem_y / tz_y - 1),
                    "Error, regional scaling (%)": 100 * regional,
                    "TZ MWp-eq in regions without remaining yield": r["TZ MWp-eq"].sum() - w.sum(),
                    "Covered (%)": 100 * ok.capp.sum() / s.capp.sum()})
    return pd.DataFrame(out), pd.DataFrame(nat)


# ------------------------------------------------------------------------------------ OSM

OSM_RADIUS_KM = 2.0
_MW_RE = r"^\s*([0-9]+(?:[.,][0-9]+)?)\s*(GW|MW|MWp|kW|kWp|W)?\s*$"


def osm_mw(text) -> float:
    """MW from an OSM plant:output:electricity value ('12 MW', '450 kWp', 'yes': NaN)."""
    import re
    if not isinstance(text, str):
        return np.nan
    m = re.match(_MW_RE, text.replace(" ", " "), flags=re.IGNORECASE)
    if not m:
        return np.nan
    v = float(m.group(1).replace(",", "."))
    unit = (m.group(2) or "MW").lower()
    return v * {"gw": 1000.0, "mw": 1.0, "mwp": 1.0, "kw": 1e-3, "kwp": 1e-3, "w": 1e-6}[unit]


def read_osm(path: Path) -> pd.DataFrame:
    import json
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = []
    for e in data.get("elements", []):
        c = e.get("center") or {"lat": e.get("lat"), "lon": e.get("lon")}
        if c.get("lat") is None:
            continue
        rows.append({"lat": c["lat"], "lon": c["lon"], "mw": osm_mw(e.get("tags", {}).get("plant:output:electricity"))})
    return pd.DataFrame(rows, columns=["lat", "lon", "mw"])


def _near(lat_a, lon_a, lat_b, lon_b, km: float) -> np.ndarray:
    """For each point a: is a point b within km (haversine; via a KD-tree on unit vectors)."""
    from scipy.spatial import cKDTree

    def xyz(lat, lon):
        la, lo = np.radians(lat), np.radians(lon)
        return np.column_stack((np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)))

    if len(lat_b) == 0:
        return np.zeros(len(lat_a), dtype=bool)
    d, _ = cKDTree(xyz(lat_b, lon_b)).query(xyz(lat_a, lon_a), k=1)
    return d <= 2 * np.sin(km / 6371.0 / 2)


def osm_assessment(fleet: pd.DataFrame, energy: dict, boxes: dict, osm_paths: dict[str, Path]) -> pd.DataFrame:
    """What OpenStreetMap's solar plants (power=plant, plant:source=solar) would give in place of
    the TZ rows: aggregates only. Error with OSM: the TZ capacity that has an OSM plant within
    OSM_RADIUS_KM keeps its own yield (OSM would restore it in place, if its capacity were tagged
    as GEM's); the rest is substituted by the region's remaining farms as now."""
    out = []
    for c, path in osm_paths.items():
        osm = read_osm(path)
        s = farm_yields(fleet, energy, boxes, c)
        tz, rem = s[s.tz], s[~s.tz]
        tz_hit = _near(tz.Latitude.to_numpy(), tz.Longitude.to_numpy(), osm.lat.to_numpy(), osm.lon.to_numpy(), OSM_RADIUS_KM)
        rem_hit = _near(rem.Latitude.to_numpy(), rem.Longitude.to_numpy(), osm.lat.to_numpy(), osm.lon.to_numpy(), OSM_RADIUS_KM)
        osm_by_rem = _near(osm.lat.to_numpy(), osm.lon.to_numpy(), rem.Latitude.to_numpy(), rem.Longitude.to_numpy(), OSM_RADIUS_KM)
        osm_by_tz = _near(osm.lat.to_numpy(), osm.lon.to_numpy(), tz.Latitude.to_numpy(), tz.Longitude.to_numpy(), OSM_RADIUS_KM)
        num = den = 0.0
        for region, g in s.groupby("Region"):
            gt = g[g.tz]
            if gt.capp.sum() == 0:
                continue
            hit = tz_hit[np.isin(tz.index, gt.index)]
            y_tz, y_rem = _wmean(gt), _wmean(g[~g.tz])
            y_hit = _wmean(gt[hit]) if hit.any() else 0.0
            if not np.isfinite(y_rem):
                continue
            den += gt.capp.sum() * y_tz
            num += gt[hit].capp.sum() * y_hit + gt[~hit].capp.sum() * y_rem
        extra = ~osm_by_rem
        out.append({
            "Country": c, "OSM solar plants": len(osm), "With capacity tag": int(osm.mw.notna().sum()),
            "Tagged MW": float(osm.mw.sum()),
            f"TZ MWp-eq with an OSM plant within {OSM_RADIUS_KM:g} km (%)": 100 * tz[tz_hit].capp.sum() / tz.capp.sum(),
            f"Remaining MWp-eq with an OSM plant within {OSM_RADIUS_KM:g} km (%)": 100 * rem[rem_hit].capp.sum() / rem.capp.sum(),
            "OSM plants not near a remaining row": int(extra.sum()),
            "  of which tagged MW": float(osm.mw[extra].sum()),
            "  of which near a TZ row": int((extra & osm_by_tz).sum()),
            "  near a TZ row, tagged MW": float(osm.mw[extra & osm_by_tz].sum()),
            "Error with OSM in place of the matched TZ rows (%)": 100 * (num / den - 1) if den > 0 else np.nan,
        })
    return pd.DataFrame(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--year", type=int, default=2024)
    ap.add_argument("--grid-dir", type=Path, default=GRID_DIR)
    ap.add_argument("--out", type=Path, required=True, help="folder for pv_tz_error_regions.csv and pv_tz_error_national.csv")
    ap.add_argument("--cache", type=Path, help="npz of the cell energies (read if present, else written)")
    ap.add_argument("--osm-date", help="snapshot date of fleet_registers/<CC>/osm/<date>/overpass_solar_plants.json; "
                                       "the OSM assessment runs for the countries whose national error exceeds 1 %%")
    args = ap.parse_args(argv)
    fleet = farm_table(COUNTRIES)
    if args.cache is not None and args.cache.is_file():
        import weather_energy_monthly as wem
        import netCDF4
        z = np.load(args.cache, allow_pickle=False)
        with netCDF4.Dataset(args.grid_dir / str(args.year) / f"01_{args.year}_pv_wind_grid.nc") as d:
            idx = wem.GridIndexer(np.asarray(d["latitude"][:]), np.asarray(d["longitude"][:]))
        fleet["y"], fleet["x"] = idx.map_points(fleet["Latitude"].to_numpy(float), fleet["Longitude"].to_numpy(float))
        energy = {c: z[f"energy_{c}"] for c in COUNTRIES}
        meta = {"boxes": {c: tuple(int(v) for v in z[f"box_{c}"]) for c in COUNTRIES}, "hours": int(z["hours"])}
    else:
        energy, meta = cell_energy(args.year, args.grid_dir, fleet, COUNTRIES)
        if args.cache is not None:
            np.savez(args.cache, hours=meta["hours"], **{f"energy_{c}": e for c, e in energy.items()},
                     **{f"box_{c}": np.array(b) for c, b in meta["boxes"].items()})
    regions, national = check(fleet, energy, meta["boxes"], COUNTRIES)
    args.out.mkdir(parents=True, exist_ok=True)
    regions.to_csv(args.out / "pv_tz_error_regions.csv", index=False, float_format="%.4f")
    national.to_csv(args.out / "pv_tz_error_national.csv", index=False, float_format="%.4f")
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 20)
    print(f"year {args.year}, {meta['hours']} hours")
    print(regions.round(2).to_string(index=False))
    print(national.round(3).to_string(index=False))
    if args.osm_date:
        import fetch_util
        over = national.loc[national["Error, regional scaling (%)"].abs() > 1.0, "Country"]
        codes = {"Spain": "ES", "Netherlands": "NL", "Ukraine": "UA"}
        paths = {c: fetch_util.snapshot_dir(codes[c], "osm", args.osm_date, create=False) / "overpass_solar_plants.json"
                 for c in over}
        osm = osm_assessment(fleet, energy, meta["boxes"], paths)
        osm.to_csv(args.out / "pv_tz_osm_assessment.csv", index=False, float_format="%.3f")
        print(osm.round(2).T.to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
