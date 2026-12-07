#!/usr/bin/env python3
"""Zone totals check: the fleet's MW in operation per bidding zone against ENTSO-E's A68 values.

ENTSO-E's installed capacity per production type (A68, Transparency Regulation 14.1.A; rows with
Source "ENTSO-E Transparency, A68" in data/official_wind_capacity.csv and
data/official_pv_capacity.csv) is the net capacity installed on 1 January of the labelled year. A
value labelled Y is compared with the fleet in operation on 31 December Y-1
(wind_fleet.fleet_date), so "As of 2026-01-01" checks the 2025 fleet.

Zones (fetch_official_capacity.ENTSOE_ZONES) and how farms are put in them:
- single-zone countries: the country's rows (Area = the country code);
- NO1-NO5, SE1-SE4: the pipeline's bidding-zone column (bidding_zones, polygons);
- DK1 / DK2: the pipeline's bidding-zone column (polygons; step 8, longitude 10.9 E before);
- DE-LU = Germany + Luxembourg; DE-AT-LU (until 2018) = Germany + Austria + Luxembourg;
- Italian zones: the ENTSO-E zone polygons (bidding_zones.assign_zones with codes); IT-South
  includes Calabria before 2021, when IT-Calabria became a zone. (In the 2026-12-06 snapshot the
  Italian zones have no A68 data; Italy is compared as a whole, Area IT.)
- GB = United Kingdom without Northern Ireland; IE-SEM = Ireland + Northern Ireland (State/Province
  "Northern Ireland", or a UK farm in the box 54.0-55.32 N, 8.2-5.4 W);
- UA-IPS / UA-BEI are not compared (no polygons for the Burshtyn island).

PV: the utility fleet in MWac-equivalent (MWp / 1.25, the model's DC/AC ratio; rows scaled for the
TZ removal with their multiplier on the day), compared alone and with distributed PV added as the
model has it on that day: the official residual of pv_distributed (MWac-equivalent), the dated
register (Germany, MaStR, in MWac-equivalent), or utility x (scale - 1) for constant-scale
countries. A zone gets each country's distributed PV in proportion to its share of that country's
2025 utility PV, as select_pv_fleet shares it between zones. A68's definition counts units of 1 MW
and more; what each TSO includes below that (rooftop PV) is not documented, so both ratios are given.

Reads the farm tables (no weather data). Writes OUTDIR/zone_wind_qa.csv, OUTDIR/zone_pv_qa.csv
and OUTDIR/zone_totals_qa.md.

    python scripts/zone_totals_qa.py OUTDIR
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bidding_zones
import config
import official_tables
import fetch_official_capacity as foc
import fleet_totals_qa as fqa
import pv_regional_scaling as prs
import wind_fleet
import weather_energy_monthly as wem

A68 = wind_fleet.SOURCE_ENTSOE_A68
YEARS = range(2015, 2027)
REPORT_AS_OF = ("2026-01-01", "2025-01-01")
LIMIT = wind_fleet.CHECK_TOLERANCE
IT_GEO = {"IT-North": "ITNORD", "IT-Centre-North": "ITCNOR", "IT-Centre-South": "ITCSUD", "IT-South": "ITSUD",
          "IT-Sicily": "ITSICI", "IT-Sardinia": "ITSARD", "IT-Calabria": "ITCALA"}
IT_SOUTH_OLD = "IT-South (with Calabria)"     # IT-South before 2021
IT_CALABRIA_FIRST_YEAR = 2021
NI_BOX = (54.0, 55.32, -8.2, -5.4)             # lat min, lat max, lon min, lon max
NOT_COMPARED = ("UA-IPS", "UA-BEI")


def northern_ireland(fleet: pd.DataFrame) -> np.ndarray:
    """UK rows in Northern Ireland: State/Province says so, or the point is in NI_BOX."""
    uk = (fleet["Country/Area"] == "United Kingdom").to_numpy()
    state = fleet.get("State/Province", pd.Series("", index=fleet.index)).astype(str)
    named = state.str.contains("Northern Ireland", case=False, regex=False).to_numpy()
    lat = pd.to_numeric(fleet["Latitude"], errors="coerce").to_numpy()
    lon = pd.to_numeric(fleet["Longitude"], errors="coerce").to_numpy()
    lo_lat, hi_lat, lo_lon, hi_lon = NI_BOX
    with np.errstate(invalid="ignore"):
        boxed = (lat >= lo_lat) & (lat <= hi_lat) & (lon >= lo_lon) & (lon <= hi_lon)
    return uk & (named | boxed)


def italian_zones(fleet: pd.DataFrame) -> np.ndarray:
    """GeoJSON zone code (ITNORD, ...) of each Italian row with coordinates, else None."""
    out = np.full(len(fleet), None, dtype=object)
    it = (fleet["Country/Area"] == "Italy").to_numpy()
    if it.any():
        lat = pd.to_numeric(fleet.loc[it, "Latitude"], errors="coerce").to_numpy()
        lon = pd.to_numeric(fleet.loc[it, "Longitude"], errors="coerce").to_numpy()
        out[it] = bidding_zones.assign_zones(lat, lon, "Italy", codes=tuple(IT_GEO.values()))
    return out


def zone_masks(fleet: pd.DataFrame) -> dict[str, np.ndarray]:
    """Zone label (ENTSOE_ZONES, plus IT_SOUTH_OLD) -> boolean mask over fleet."""
    country = fleet["Country/Area"].astype(str).to_numpy()
    codes = fqa.country_codes()
    masks = {}
    for label, (_, c, _) in foc.ENTSOE_ZONES.items():
        if codes.get(c) == label:
            masks[label] = country == c
    masks["DE-LU"] = np.isin(country, ["Germany", "Luxembourg"])
    masks["DE-AT-LU"] = np.isin(country, ["Germany", "Austria", "Luxembourg"])
    if wem.BIDDING_ZONE_COL not in fleet.columns:
        fleet = wem.add_bidding_zones(fleet.copy(), wem.LOCATION_COLS_WIND)
    zone = fleet[wem.BIDDING_ZONE_COL].to_numpy(dtype=object)
    for z in ("NO1", "NO2", "NO3", "NO4", "NO5", "SE1", "SE2", "SE3", "SE4", "DK1", "DK2"):
        masks[z] = zone == z
    it = italian_zones(fleet)
    for label, geo in IT_GEO.items():
        masks[label] = it == geo
    masks[IT_SOUTH_OLD] = (it == IT_GEO["IT-South"]) | (it == IT_GEO["IT-Calabria"])
    ni = northern_ireland(fleet)
    masks["GB"] = (country == "United Kingdom") & ~ni
    masks["IE-SEM"] = (country == "Ireland") | ni
    return masks


def a68_rows(official: pd.DataFrame) -> pd.DataFrame:
    """The A68 rows of an official table, IT-South before 2021 relabelled IT_SOUTH_OLD."""
    t = official[(official["Source"] == A68) & official["Year"].isin(list(YEARS))].copy()
    old = (t["Area"] == "IT-South") & (t["Year"] < IT_CALABRIA_FIRST_YEAR)
    t.loc[old, "Area"] = IT_SOUTH_OLD
    return t[~t["Area"].isin(NOT_COMPARED)]


def _restore(comp: pd.DataFrame) -> pd.DataFrame:
    comp = comp.copy()
    comp["Zone note"] = np.where(comp["Area"] == IT_SOUTH_OLD, "IT-South incl. Calabria (before 2021)", "")
    comp.loc[comp["Area"] == IT_SOUTH_OLD, "Area"] = "IT-South"
    return comp


def wind_zone_comparison(official: pd.DataFrame, kept: pd.DataFrame | None = None) -> pd.DataFrame:
    if kept is None:
        kept, _ = wem.load_wind_tracker(verbose=False)
    comp = wind_fleet.compare_to_official(kept, a68_rows(official), zone_masks(kept), YEARS)
    return _restore(comp)


def pv_zone_comparison(official: pd.DataFrame, pv: pd.DataFrame | None = None,
                       distributed: pd.DataFrame | None = None) -> tuple[pd.DataFrame, dict[str, str]]:
    """(comparison with utility and utility + distributed, distributed method per country)."""
    if pv is None:
        pv = wem.load_pv_tracker(verbose=False)
    if distributed is None:
        distributed = wem.load_distributed_pv_tracker(verbose=False)
    codes = fqa.country_codes()
    has_xy = (pd.to_numeric(pv["Latitude"], errors="coerce").notna()
              & pd.to_numeric(pv["Longitude"], errors="coerce").notna()).to_numpy()
    masks = {k: m & has_xy for k, m in zone_masks(pv).items()}
    cap = (pd.to_numeric(pv["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
           * prs.rating_factor(pv["Capacity Rating"], prs.MWAC))
    scaling = prs.get_scaling(pv)

    def capacity_on(day):
        return cap * scaling.multiplier_on(pv, day) if scaling is not None else cap

    countries = sorted({c for c in wem.countries_tracker if wem.pv_statuses(c)})
    model = wem.distributed_model(pv, distributed)
    country_mask = {c: (pv["Country/Area"] == c).to_numpy() & has_xy for c in countries}
    # The utility fleet on a day is counted as compare_to_official counts it (status "operating").
    active_cache: dict = {}

    def active_on(day):
        key = pd.Timestamp(day).normalize()
        if key not in active_cache:
            active_cache[key] = (wind_fleet.operating_on(pv, key), capacity_on(key))
        return active_cache[key]

    on_2025, fleet_2025 = active_on("2025-12-31")
    method, dist_fn = {}, {}
    for c in countries:
        res = model.residuals.get(c)
        rows = wem.dated_distributed_rows(distributed, c)
        if res is not None:
            method[c] = "official residual"
            dist_fn[c] = (lambda day, res=res: float(res.distributed_on(day)))
        elif rows is not None:
            method[c] = "dated register (MWac-equivalent)"
            mw = (pd.to_numeric(rows["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
                  * (prs.rating_factor(rows["Capacity Rating"], prs.MWAC) if "Capacity Rating" in rows.columns else 1.0))
            dist_fn[c] = (lambda day, rows=rows, mw=mw, c=c:
                          float(mw[wind_fleet.operating_on(rows, day, wem.pv_statuses(c))].sum()))
        else:
            _, s = wem.select_pv_fleet(pv, distributed, c, f"{c} ({codes[c]})")
            method[c] = f"constant scale {s:.3f}"
            dist_fn[c] = (lambda day, s=s, c=c: (s - 1.0) * float(active_on(day)[1][country_mask[c] & active_on(day)[0]].sum()))
    dist_cache: dict = {}

    def dist_of(c, day):
        key = (c, pd.Timestamp(day).normalize())
        if key not in dist_cache:
            dist_cache[key] = dist_fn[c](key[1])
        return dist_cache[key]

    def zone_dist(zone_mask):
        shares = {}
        for c in countries:
            base = float(fleet_2025[country_mask[c] & on_2025].sum())
            part = float(fleet_2025[country_mask[c] & zone_mask & on_2025].sum())
            if base > 0 and part > 0:
                shares[c] = part / base
        return lambda day: sum(sh * dist_of(c, day) for c, sh in shares.items())

    distributed_on = {z: zone_dist(m) for z, m in masks.items()}
    off = a68_rows(official)
    comp = wind_fleet.compare_to_official(pv, off, masks, YEARS, kind="pv", distributed_on=distributed_on,
                                          capacity_on=capacity_on)
    comp = _restore(comp)
    official_mw = comp["Official (MW)"].astype(float).where(comp["Official (MW)"].astype(float) > 0)
    comp["Ratio incl. distributed"] = comp["Fleet incl. distributed (MW)"].astype(float) / official_mw
    comp["Flag incl. distributed"] = [wind_fleet.flag(r) for r in comp["Ratio incl. distributed"]]
    return comp, method


# ------------------------------------------------------------------------------ report

def _fmt(v, digits=0):
    return fqa._fmt(v, digits)


def outside(comp: pd.DataFrame, as_of: str, ratio_col: str = "Ratio", components=("total",)) -> pd.DataFrame:
    c = comp[(comp["As of"] == as_of) & comp["Used"] & comp["Component"].isin(components)]
    r = c[ratio_col].astype(float)
    return c[np.isfinite(r) & ((r - 1.0).abs() > LIMIT + 1e-12)].sort_values(ratio_col)


def wind_lines(comp: pd.DataFrame, as_of: str) -> list[str]:
    c = comp[(comp["As of"] == as_of) & comp["Used"]].sort_values(["Country", "Area", "Component"])
    lines = ["| Zone | Component | Fleet MW | A68 MW | Ratio | Flag |", "|---|---|---:|---:|---:|---|"]
    for _, r in c.iterrows():
        lines.append(f"| {r['Area']} | {r['Component']} | {_fmt(r['Fleet (MW)'])} | {_fmt(r['Official (MW)'])} | "
                     f"{_fmt(r['Ratio'], 2)} | {r['Flag']} |")
    return lines


def pv_lines(comp: pd.DataFrame, as_of: str) -> list[str]:
    c = comp[(comp["As of"] == as_of) & comp["Used"]].sort_values(["Country", "Area"])
    lines = ["| Zone | Utility MWac | Utility + distributed MWac | A68 MW | Ratio utility | Ratio incl. distributed |",
             "|---|---:|---:|---:|---:|---:|"]
    for _, r in c.iterrows():
        lines.append(f"| {r['Area']} | {_fmt(r['Fleet (MW)'])} | {_fmt(r['Fleet incl. distributed (MW)'])} | "
                     f"{_fmt(r['Official (MW)'])} | {_fmt(r['Ratio'], 2)} | {_fmt(r['Ratio incl. distributed'], 2)} |")
    return lines


def _names(t: pd.DataFrame, col: str = "Ratio") -> str:
    if t.empty:
        return "none"
    return ", ".join(f"{a} {float(x):.2f}" for a, x in zip(t["Area"], t[col]))


def dk_shares(wind: pd.DataFrame, as_of: str, component: str = "total") -> tuple[float, float]:
    """(DK2's share of DK1 + DK2 wind in the fleet, in A68) for one As of; NaN where missing."""
    c = wind[(wind["As of"] == as_of) & (wind["Component"] == component) & wind["Area"].isin(["DK1", "DK2"])]
    c = c.groupby("Area")[["Fleet (MW)", "Official (MW)"]].first().astype(float)
    if set(c.index) != {"DK1", "DK2"}:
        return np.nan, np.nan
    tot = c.sum()
    return float(c.loc["DK2", "Fleet (MW)"] / tot["Fleet (MW)"]), float(c.loc["DK2", "Official (MW)"] / tot["Official (MW)"])


def dk_share_line(wind: pd.DataFrame, as_of: str) -> str:
    f, a = dk_shares(wind, as_of)
    return f"DK2's share of Denmark's wind (DK1 + DK2): fleet {f:.1%}, A68 {a:.1%}."


def summary_markdown(wind: pd.DataFrame, pv: pd.DataFrame, method: dict[str, str], out_dir: Path) -> str:
    lines = [
        "# Zone totals QA (ENTSO-E A68)",
        "",
        f"Written by `scripts/zone_totals_qa.py` to `{out_dir}`. Fleet: as in `scripts/fleet_totals_qa.py` (GEM with "
        f"the national sources of config, the correction and exclusion lists). Official: the rows with Source "
        f"\"{A68}\" in `data/official_wind_capacity.csv` and `data/official_pv_capacity.csv`.",
        "",
        "A68 is the net capacity installed on 1 January of the labelled year (ENTSO-E Detailed Data Descriptions, "
        "14.1.A); a value as of 1 January Y is compared with the fleet on 31 December Y-1. Ratio = fleet / A68; "
        f"outside ±{LIMIT:.0%} = beyond the QA's \"check\" band. Values whose note starts with \"not used in QA\" "
        "(a zero after a positive value) are in the CSVs but not judged. UA-IPS and UA-BEI are not compared.",
        "",
        "Zone assignment: see the script's docstring (NO, SE and DK by the pipeline's polygons; Italian zones by "
        "the ENTSO-E polygons; Northern Ireland in IE-SEM, not GB; DE-LU includes Luxembourg).",
        "",
    ]
    for as_of in REPORT_AS_OF:
        fleet_day = (pd.Timestamp(as_of) - pd.Timedelta(days=1)).date().isoformat()
        w_tot = outside(wind, as_of)
        w_on = outside(wind, as_of, components=("onshore",))
        w_off = outside(wind, as_of, components=("offshore",))
        p_u = outside(pv, as_of)
        p_d = outside(pv, as_of, "Ratio incl. distributed")
        lines += [
            f"## As of {as_of} (fleet on {fleet_day})",
            "",
            f"- Wind total outside ±{LIMIT:.0%}: {_names(w_tot)}.",
            f"- Wind onshore outside ±{LIMIT:.0%}: {_names(w_on)}.",
            f"- Wind offshore outside ±{LIMIT:.0%}: {_names(w_off)}.",
            f"- PV, utility only, outside ±{LIMIT:.0%}: {_names(p_u)}.",
            f"- PV, utility + distributed, outside ±{LIMIT:.0%}: {_names(p_d, 'Ratio incl. distributed')}.",
            f"- {dk_share_line(wind, as_of)}",
            "",
            "### Wind",
            "",
            *wind_lines(wind, as_of),
            "",
            "### PV (MWac-equivalent)",
            "",
            *pv_lines(pv, as_of),
            "",
        ]
    lines += ["## Distributed PV per country (as the model has it)", "",
              ", ".join(f"{c}: {m}" for c, m in sorted(method.items())), ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--wind-official", type=Path, default=None,
                        help="official wind table (default: official_tables, the full table outside git)")
    parser.add_argument("--pv-official", type=Path, default=None,
                        help="official PV table (default: official_tables, the full table outside git)")
    args = parser.parse_args(argv)

    wind_off = wind_fleet.read_official(args.wind_official or official_tables.wind_csv())
    pv_off = wind_fleet.read_official(args.pv_official or official_tables.pv_csv())
    print(f"Official tables: {official_tables.require_same_mode(wind_off, pv_off)}", flush=True)
    wind = wind_zone_comparison(wind_off)
    pv, method = pv_zone_comparison(pv_off)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    wind.to_csv(args.out_dir / "zone_wind_qa.csv", index=False, lineterminator="\n")
    pv.to_csv(args.out_dir / "zone_pv_qa.csv", index=False, lineterminator="\n")
    md = summary_markdown(wind, pv, method, args.out_dir)
    (args.out_dir / "zone_totals_qa.md").write_text(md, encoding="utf-8")
    print(md)
    print(f"Wrote {len(wind)} wind and {len(pv)} PV rows to {args.out_dir}")


if __name__ == "__main__":
    main()
