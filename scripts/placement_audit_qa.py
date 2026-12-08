#!/usr/bin/env python3
"""Audit of the per-farm multipliers (step 11): how much any real farm is scaled, per country and path.

For every country and technology, from the fleet tables the monthly script builds
(weather_energy_monthly.load_pv_tracker, load_distributed_pv_tracker, load_wind_tracker; no weather
is read):

Utility PV (MWac-equivalent, rows with coordinates, as the power model counts them):
    the scaling path (pv_regional_scaling: case, timing, placement), the largest effective
    multiplier of a real farm (capacity the power model is given x multiplier / its own capacity)
    over every month 1995-2025 in which it is in operation, and in the PV 2025 fleet. A carrier copy
    of a real row ("PVSCALE:<id>:<month>", same site and capacity) counts at its farm's site: its
    factor is a multiplier of that site. Also the largest MW on carrier rows (copies, region points,
    grid points) in any month and in the 2025 fleet, and the MW at imputed starts.
Distributed PV: the 2025 scale (1 + D25 / U25, or the constant scale) on the utility profile in the
    country series. It is no capacity at a farm (the grid spreads it by population; per-farm output
    has none), so it is reported, not capped.
Wind (onshore, 31 December 1995-2025): the largest (own + estimate MW at the farm) / own of a real
    farm (wind_regional_scaling.farm_check), and the MW of estimate rows on grid points or capitals
    and of synthetic retired farms (synthetic_history, at cells), largest year end.

Writes into OUT_DIR:
    placement_audit.md          the tables (countries above the cap first)
    placement_audit_pv.csv      per PV country
    placement_audit_wind.csv    per wind country
    placement_totals_pv.csv     per PV country and month (1980-2025, plus "2025 fleet"): utility
                                MWac-eq, and per bidding zone (the totals check of step 11)
    placement_totals_wind.csv   per wind country: onshore MW on 31 December 1995-2025

    python scripts/placement_audit_qa.py OUT_DIR [--compare OTHER_DIR]

--compare: the largest relative difference of the national totals against OTHER_DIR's
placement_totals_*.csv (step 11: placement only, so within 1e-6).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import farm_placement as fp
import pv_regional_scaling as prs
import weather_energy_monthly as wem
import wind_fleet
import wind_regional_scaling as wrs
from pv_distributed_qa import area_2025, areas_by_country, md_table

PV_CAP, WIND_CAP = 3.0, 2.0
FIRST_YEAR = 1995
WIND_YEARS = list(range(FIRST_YEAR, 2026))
ZONE_COL = "Bidding zone"


def _orig_id(carrier_id: str) -> str | None:
    """The real row's ID of a carrier copy "PVSCALE:<id>:<YYYY-MM>"; None for point / grid rows."""
    s = str(carrier_id)
    if not s.startswith(prs.CARRIER_PREFIX):
        return None
    body = s[len(prs.CARRIER_PREFIX):]
    if body.startswith(fp.GRID_PREFIX):
        return None
    head, _, tail = body.rpartition(":")
    return head if head and len(tail) == 7 and tail[4] == "-" else None


def pv_audit(pv: pd.DataFrame, dist: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    s = prs.get_scaling(pv)
    info = s.countries.set_index("Country") if s is not None and len(s.countries) else pd.DataFrame()
    m0 = prs.month_index(pd.Period(f"{FIRST_YEAR}-01", "M"))
    areas = areas_by_country()
    rows, totals = [], []
    for country in sorted(pv["Country/Area"].dropna().unique()):
        st = wem.pv_statuses(country)
        if not st:
            continue
        p = pv[pv["Country/Area"] == country]
        xy = prs._has_xy(p)
        cap = prs.capacity(p)
        cap_ac = cap * prs.rating_factor(p["Capacity Rating"], prs.MWAC)
        ids = p[prs.ID_COL].astype(str)
        carrier = ids.str.startswith(prs.CARRIER_PREFIX).to_numpy()
        real = ~carrier & xy & (cap > 0)
        act = prs.active_matrix(p, st) & xy[None, :]
        idx = s._index(p) if s is not None else np.full(len(p), -1)
        F = np.ones((prs.N_MONTHS, len(p)))
        if (idx >= 0).any():
            F[:, idx >= 0] = s.factors[idx[idx >= 0], :].T
        f25 = s.multiplier_2025(p) if s is not None else np.ones(len(p))
        in25 = wind_fleet.in_pv_fleet_2025(p, st) & xy
        # per-site multiplier: real rows' own factor; copies' factor at their farm's site
        Fm = np.where(act & real[None, :], F, -np.inf)
        copy = np.array([_orig_id(i) is not None for i in ids]) & carrier
        Fc = np.where(act & copy[None, :], F, -np.inf)
        site = np.maximum(Fm, Fc)[m0:]
        best = site.max() if site.size else -np.inf
        jm, jr = np.unravel_index(int(np.argmax(site)), site.shape) if site.size else (0, 0)
        b25 = np.where(in25 & (real | copy), f25, -np.inf)
        best25 = b25.max() if len(b25) else -np.inf
        eff = (act * F) * cap_ac[None, :]                     # months x rows, MWac-eq
        car_m = eff[:, carrier].sum(axis=1)
        grid_rows = ids.str.startswith(prs.CARRIER_PREFIX + fp.GRID_PREFIX).to_numpy()
        car25 = float((cap_ac * f25)[in25 & carrier].sum())
        imp = fp.imputed_mask(p)
        tot = eff.sum(axis=1)
        tot25 = float((cap_ac * f25)[in25].sum())
        rec = info.loc[country] if country in info.index else pd.Series(dtype=object)
        case = rec.get("Case", "") if len(rec) else ""
        timing = rec.get("Timing", "") if len(rec) else ""
        placed = rec.get("Placement", "") if len(rec) else ""
        path = "unscaled" if not case else (f"{case}" + (f", {timing}" if isinstance(timing, str) and timing else "")
                                            + (", placed (6b)" if isinstance(placed, str) and placed else ""))
        dscale = np.nan
        for a in areas.get(country, [])[:1]:
            try:
                dscale = area_2025(pv, dist, country, a)[2]
            except Exception as e:  # noqa: BLE001 - reported, not fatal
                print(f"distributed scale {country}: {e}", flush=True)
        rows.append({
            "Country": country, "Path": path, "m": rec.get("m", np.nan) if len(rec) else np.nan,
            "Real rows (xy)": int(real.sum()), "Real MWac-eq 2025 fleet": float(cap_ac[real & in25].sum()),
            "Largest multiplier, as built": float(best) if np.isfinite(best) else np.nan,
            "Month of largest": str(prs.MONTHS[m0 + jm]) if np.isfinite(best) else "",
            "Row of largest": ids.iloc[jr] if np.isfinite(best) else "",
            "Largest multiplier, 2025 fleet": float(best25) if np.isfinite(best25) else np.nan,
            "Carrier MWac-eq, largest month": float(car_m[m0:].max()) if len(car_m) else 0.0,
            "Carrier MWac-eq, 2025 fleet": car25,
            "Grid-point rows": int(grid_rows.sum()), "Carrier rows": int(carrier.sum()),
            "Farm-box grid rows": int((grid_rows & ids.str.contains(":box:", regex=False).to_numpy()).sum()),
            "Imputed rows": int(imp.sum()), "Imputed MWac-eq": float(cap_ac[imp].sum()),
            "Utility MWac-eq, 2025 fleet": tot25, "Distributed scale 2025": dscale,
        })
        t = pd.DataFrame({"Country": country, "Zone": "", "Month": prs.MONTHS.astype(str), "MWac-eq": tot})
        t = pd.concat([t, pd.DataFrame([{"Country": country, "Zone": "", "Month": "2025 fleet", "MWac-eq": tot25}])])
        totals.append(t)
        if ZONE_COL in p.columns:
            z = p[ZONE_COL].astype(str).to_numpy()
            for zone in sorted(set(z)):
                sel = z == zone
                tz = pd.DataFrame({"Country": country, "Zone": zone, "Month": prs.MONTHS.astype(str),
                                   "MWac-eq": eff[:, sel].sum(axis=1)})
                tz = pd.concat([tz, pd.DataFrame([{"Country": country, "Zone": zone, "Month": "2025 fleet",
                                                   "MWac-eq": float((cap_ac * f25)[in25 & sel].sum())}])])
                totals.append(tz)
    out = pd.DataFrame(rows)
    worst = np.fmax(out["Largest multiplier, as built"], out["Largest multiplier, 2025 fleet"])
    out["Above cap"] = worst > PV_CAP + 1e-9
    return out, pd.concat(totals, ignore_index=True)


def wind_audit(wind: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows, totals = [], []
    reps = wrs.get_reports(wind)
    for country in sorted(wind["Country/Area"].dropna().unique()):
        w = wind[wind["Country/Area"] == country]
        on = wrs._onshore(w)
        e = wrs.estimate_mask(w)
        mw = wrs._mw(w)
        ids = w[wrs.ID_COL].astype(str)
        loc = w[wrs.LOCATION_COL].astype(str) if wrs.LOCATION_COL in w.columns else pd.Series("", index=w.index)
        at_grid = e & ~wrs._location_is_farm(loc)
        synth = ~e & ids.str.startswith("SYNTH_").to_numpy()   # synthetic_history rows (e.g. "SYNTH_DE:")
        est_grid, synth_mw, tot = [], [], []
        for y in WIND_YEARS:
            o = wind_fleet.operating_on(w, f"{y}-12-31")
            est_grid.append(float(mw[o & at_grid].sum()))
            synth_mw.append(float(mw[o & synth].sum()))
            tot.append(float(mw[o & on].sum()))
        best, yb, fb = np.nan, "", ""
        n_above = 0
        if e.any():
            chk = wrs.farm_check(wind, country, WIND_YEARS, WIND_CAP)
            if len(chk):
                j = int(np.nanargmax(chk["Largest multiplier"].to_numpy(float)))
                best, yb, fb = float(chk["Largest multiplier"].iloc[j]), int(chk["Year of largest"].iloc[j]), chk[wrs.ID_COL].iloc[j]
                n_above = int((~chk["Within cap"]).sum())
        rep = reps.get(country)
        path = "unscaled"
        if rep is not None:
            path = ("regional" if rep.regional else "national") + (", placed (6b)" if rep.placement is not None else "")
        cell_ratio = np.nan
        if synth.any():
            path = "synthetic history" if path == "unscaled" else path + "; synthetic history"
            # synthetic retired farms sit at 0.25 degree cells (capacity-weighted centroid of the
            # cell's farms): (synthetic + real onshore in operation) / real in the same cell
            cell = fp.cell_key(pd.to_numeric(w["Latitude"], errors="coerce"),
                               pd.to_numeric(w["Longitude"], errors="coerce"), 0.25)
            real_on = ~e & ~synth & on & (mw > 0)
            for y in WIND_YEARS:
                o = wind_fleet.operating_on(w, f"{y}-12-31")
                s_c = pd.Series(mw[o & synth]).groupby(cell[o & synth]).sum()
                r_c = pd.Series(mw[o & real_on]).groupby(cell[o & real_on]).sum().reindex(s_c.index).fillna(0.0)
                with np.errstate(divide="ignore"):
                    ratio = ((s_c + r_c) / r_c).replace(np.inf, np.nan)
                if ratio.notna().any():
                    cell_ratio = np.nanmax([cell_ratio, float(ratio.max())])
        rows.append({"Country": country, "Path": path, "Real onshore farms": int((~e & on & (mw > 0)).sum()),
                     "Largest multiplier": best if e.any() else 1.0, "Year of largest": yb, "Farm of largest": fb,
                     "Farms above cap": n_above, "Estimate MW on grid/capital, largest year end": max(est_grid),
                     "Estimate MW on grid/capital, 2025": est_grid[-1],
                     "Estimate MW at farms, 2025": float(mw[wind_fleet.operating_on(w, "2025-12-31") & e & ~at_grid].sum()),
                     "Synthetic history MW, largest year end": max(synth_mw),
                     "Synthetic: largest cell ratio": cell_ratio,
                     "Imputed farms": int(fp.imputed_mask(w).sum())})
        totals.append(pd.DataFrame({"Country": country, "Year": WIND_YEARS, "Onshore MW": tot}))
    out = pd.DataFrame(rows)
    out["Above cap"] = out["Largest multiplier"] > WIND_CAP + 1e-6
    return out, pd.concat(totals, ignore_index=True)


def compare(out_dir: Path, other: Path) -> str:
    lines = []
    for name, keys, val in (("placement_totals_pv.csv", ["Country", "Zone", "Month"], "MWac-eq"),
                            ("placement_totals_wind.csv", ["Country", "Year"], "Onshore MW")):
        a = pd.read_csv(out_dir / name, keep_default_na=False).set_index(keys)[val].astype(float)
        b = pd.read_csv(other / name, keep_default_na=False).set_index(keys)[val].astype(float)
        a, b = a.align(b, fill_value=0.0)
        rel = (a - b).abs() / np.maximum(b.abs(), 1e-9)
        rel[(a.abs() < 1e-9) & (b.abs() < 1e-9)] = 0.0
        if "Zone" in keys:
            nat = rel[rel.index.get_level_values("Zone") == ""]
            zon = rel[rel.index.get_level_values("Zone") != ""]
            lines.append(f"{name}: national, largest relative difference {nat.max():.3e} at {nat.idxmax()}")
            if len(zon):
                big = zon[zon > 1e-6]
                lines.append(f"{name}: bidding zones, largest relative difference {zon.max():.3e} at {zon.idxmax()}; "
                             f"{big.index.get_level_values('Zone').unique().tolist()} differ by more than 1e-6")
        else:
            lines.append(f"{name}: largest relative difference {rel.max():.3e} at {rel.idxmax()}")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out_dir")
    ap.add_argument("--compare", default=None)
    ap.add_argument("--skip-wind", action="store_true")
    ap.add_argument("--skip-pv", action="store_true", help="reuse OUT_DIR's PV tables")
    args = ap.parse_args()
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if args.skip_pv:
        pa = pd.read_csv(out / "placement_audit_pv.csv")
    else:
        pv = wem.load_pv_tracker(verbose=True)
        dist = wem.load_distributed_pv_tracker(verbose=False)
        pa, pt = pv_audit(pv, dist)
        pa.to_csv(out / "placement_audit_pv.csv", index=False)
        pt.to_csv(out / "placement_totals_pv.csv", index=False)
    md = ["# Per-farm multipliers (step 11 audit)", "",
          f"PV cap {PV_CAP:g}, wind cap {WIND_CAP:g}. As built: every month {FIRST_YEAR}-2025 (PV) / 31 December (wind).", "",
          "## Utility PV", ""]
    cols = ["Country", "Path", "m", "Largest multiplier, as built", "Month of largest", "Largest multiplier, 2025 fleet",
            "Carrier MWac-eq, largest month", "Carrier MWac-eq, 2025 fleet", "Imputed MWac-eq", "Real rows (xy)",
            "Distributed scale 2025", "Above cap"]
    pa = pa.sort_values(["Above cap", "Largest multiplier, as built"], ascending=[False, False])
    md.append(md_table(pa, cols, nd={"m": 2, "Largest multiplier, as built": 2, "Largest multiplier, 2025 fleet": 2,
                                     "Distributed scale 2025": 2}))
    if not args.skip_wind:
        wind, _ = wem.load_wind_tracker(verbose=False)
        wa, wt = wind_audit(wind)
        wa.to_csv(out / "placement_audit_wind.csv", index=False)
        wt.to_csv(out / "placement_totals_wind.csv", index=False)
        wa = wa.sort_values(["Above cap", "Largest multiplier"], ascending=[False, False])
        md += ["", "## Wind (onshore)", "",
               md_table(wa, ["Country", "Path", "Largest multiplier", "Year of largest", "Farms above cap",
                             "Estimate MW on grid/capital, largest year end", "Estimate MW on grid/capital, 2025",
                             "Estimate MW at farms, 2025", "Synthetic history MW, largest year end",
                             "Synthetic: largest cell ratio", "Imputed farms", "Above cap"],
                        nd={"Largest multiplier": 2, "Synthetic: largest cell ratio": 2})]
    if args.compare:
        md += ["", "## Totals against " + args.compare, "", compare(out, Path(args.compare))]
    (out / "placement_audit.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md), flush=True)


if __name__ == "__main__":
    main()
