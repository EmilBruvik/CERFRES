#!/usr/bin/env python3
"""QA of step 5b: distributed (rooftop) PV per month from official totals (pv_distributed.py).

Compares the PV fleet as the pipeline models it now (config: PV_DISTRIBUTED_METHOD,
PV_DISTRIBUTED_SERIES, PV_TZ_OFFICIAL_SHAPE, PV_CONSTANT_SCALE_PRE_TZ) with the model before step 5b
(every country on the constant scale but Germany's dated MaStR table, the remaining-row timing of
step 4c, the scale from the scaled utility), from MW only: no weather is read.

Writes into OUT_DIR:
    pv_distributed_qa.md             the report
    pv_distributed_methods.csv       method, series, rating, official range, TZ timing per country
    pv_distributed_year_end.csv      December 2010-2025 per country: utility and distributed before /
                                     after, total after, official, ratio (MWac-eq; official in its rating)
    pv_distributed_dec2025.csv       the 2025 fleet's distributed PV (the _2025 series and the grid)
                                     before / after, flagged where it moves by more than 20 %
    pv_distributed_floored.csv       country-years whose December is floored (utility above the official total)
    pv_distributed_factor_change.csv expected change of the PV factor in 2015 and 2020 (before / after)

    python scripts/pv_distributed_qa.py OUT_DIR
"""
from __future__ import annotations

import argparse
import resource
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import official_tables
import fleet_sources
import pv_distributed as pvd
import pv_regional_scaling as prs
import weather_energy_monthly as wem
from build_factor_qa import pv_area_capacity

YEARS = list(range(2010, 2026))
FACTOR_YEARS = (2015, 2020)
FLAG = 0.20
BEFORE_METHODS = {"Germany": pvd.DATED}


def log(msg: str) -> None:
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6
    print(f"[{time.strftime('%H:%M:%S')}] {msg} (maxrss {rss:.1f} GB)", flush=True)


def areas_by_country() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for c, a in zip(wem.countries_tracker, wem.countries_codes):
        out.setdefault(c, []).append(a)
    return out


def country_capacity(pv: pd.DataFrame, dist: pd.DataFrame, country: str, areas: list[str]) -> pd.DataFrame:
    """Utility, distributed and total MWac-eq of a country per year and month (sum of its areas)."""
    parts = [pv_area_capacity(pv, dist, country, a, years=YEARS, months=tuple(range(1, 13)), ac_equivalent=True)
             for a in areas]
    t = pd.concat(parts).groupby(["Year", "Month"], as_index=False)[["utility_mw", "distributed_mw", "total_mw"]].sum()
    return t


def area_2025(pv: pd.DataFrame, dist: pd.DataFrame, country: str, area: str) -> tuple[float, float, float]:
    """(U25 raw MW, U25 MWac-eq, scale) of an area: the 2025 fleet with its 2025 multiplier."""
    fleet, scale = wem.select_pv_fleet(pv, dist, country, area)
    if not len(fleet):
        return 0.0, 0.0, 1.0
    scaling = prs.get_scaling(pv)
    cap = pd.to_numeric(fleet["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    cap_ac = cap * prs.rating_factor(fleet["Capacity Rating"], prs.MWAC)
    m25 = prs.multiplier_2025(fleet, scaling)
    in25 = wem.pv_fleet_2025_mask(fleet, country)
    return float((cap * m25)[in25].sum()), float((cap_ac * m25)[in25].sum()), float(scale)


def official_series(official: pd.DataFrame, country: str, code: str | None) -> tuple[pd.DataFrame, str, str]:
    """The official year ends a country is compared with: its PV_DISTRIBUTED_SERIES (residual), else
    the preferred value of every source (read as MWac)."""
    spec = official_tables.config_entries(config.PV_DISTRIBUTED_SERIES).get(country, {})
    if code is None:
        return pd.DataFrame(columns=["Date", "MW", "Source", "Year"]), prs.MWAC, ""
    ye = pvd.official_year_ends(official, code, spec.get("sources"))
    return ye, spec.get("rating", prs.MWAC), ", ".join(spec.get("sources", ["all (preferred per year)"]))


def fmt(v, nd=0) -> str:
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return "–"
    return f"{v:,.{nd}f}".replace(",", " ")


PLAIN = {"Year", "First official", "Last official"}  # printed as they are (no thousands space)


def md_table(df: pd.DataFrame, cols: list[str], nd: dict | None = None) -> str:
    nd = nd or {}
    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for _, r in df.iterrows():
        cells = []
        for c in cols:
            v = r[c]
            if c in PLAIN:
                cells.append(str(int(v)) if isinstance(v, (int, float, np.integer, np.floating))
                             and np.isfinite(v) else str(v))
            elif isinstance(v, (bool, np.bool_)):
                cells.append("**yes**" if v else "")
            elif isinstance(v, (int, float, np.floating, np.integer)):
                cells.append(fmt(float(v), nd.get(c, 0)))
            else:
                cells.append(str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def factor_wide(factor: pd.DataFrame) -> pd.DataFrame:
    out = []
    for c, g in factor.groupby("Country", sort=True):
        row = {"Country": c}
        for _, r in g.iterrows():
            y = int(r["Year"])
            row[f"{y} MW before"] = r["Modelled MWac-eq before (mean)"]
            row[f"{y} MW after"] = r["Modelled MWac-eq after (mean)"]
            row[f"{y} factor after / before"] = r["Factor after / before"]
        out.append(row)
    return pd.DataFrame(out)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("out_dir", type=Path)
    args = p.parse_args(argv)
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    log("loading the PV fleets (after: config; before: remaining-row timing)")
    pv_after = wem.load_pv_tracker(verbose=False)
    pv_before = wem.load_pv_tracker(verbose=False, official_shape=False)
    dist = wem.load_distributed_pv_tracker(verbose=False)
    official = wem.official_pv_table()
    model_after = wem.distributed_model(pv_after, dist)
    model_before = wem.build_distributed_model(pv_before, dist, methods=BEFORE_METHODS, pre_tz=False)
    wem.set_distributed_model(pv_before, dist, model_before)
    log("models built")

    codes = wem.country_area_codes()
    by_country = areas_by_country()
    sc_after = prs.get_scaling(pv_after)
    tz = sc_after.countries.set_index("Country") if sc_after is not None else pd.DataFrame()

    # ---- methods
    meth_rows = []
    for country in by_country:
        m = model_after.method(country)
        res = model_after.residuals.get(country)
        spec = official_tables.config_entries(config.PV_DISTRIBUTED_SERIES).get(country, {})
        rec = tz.loc[country] if country in tz.index else None
        meth_rows.append({
            "Country": country, "Configured": config.PV_DISTRIBUTED_METHOD.get(country, pvd.CONSTANT), "Method": m,
            "Sources": ", ".join(spec.get("sources", [])) if m == pvd.RESIDUAL else "",
            "Rating": spec.get("rating", prs.MWAC) if m == pvd.RESIDUAL else "",
            "First official": int(res.year_ends["Year"].iloc[0]) if res is not None and len(res.year_ends) else "",
            "Last official": int(res.year_ends["Year"].iloc[-1]) if res is not None and len(res.year_ends) else "",
            "Floored years": " ".join(str(y) for y in res.floored_years()) if res is not None else "",
            "TZ case": rec["Case"] if rec is not None else "",
            "TZ m": float(rec["m"]) if rec is not None and np.isfinite(rec["m"]) else np.nan,
            "TZ timing": rec.get("Timing", "") if rec is not None and isinstance(rec.get("Timing", ""), str) else "",
            "Pre-TZ scale": model_after.pre_tz_scale.get(country, np.nan),
            "Note": model_after.notes.get(country, ""),
        })
    methods = pd.DataFrame(meth_rows)
    methods.to_csv(out / "pv_distributed_methods.csv", index=False)
    log("methods written")

    # ---- capacity per country, before / after
    year_rows, factor_rows, dec_rows, floored_rows = [], [], [], []
    for country, areas in by_country.items():
        if not wem.pv_statuses(country):
            continue
        a = country_capacity(pv_after, dist, country, areas)
        b = country_capacity(pv_before, dist, country, areas)
        ye, rating, src = official_series(official, country, codes.get(country))
        conv = pvd.to_ac(rating)
        o_by_year = dict(zip(ye["Year"].astype(int), ye["MW"])) if len(ye) else {}
        res = model_after.residuals.get(country)
        for y in YEARS:
            ra = a[(a["Year"] == y) & (a["Month"] == 12)].iloc[0]
            rb = b[(b["Year"] == y) & (b["Month"] == 12)].iloc[0]
            o = o_by_year.get(y, np.nan)
            total_r = ra["total_mw"] / conv
            year_rows.append({
                "Country": country, "Year": y, "Method": model_after.method(country),
                "Utility before": rb["utility_mw"], "Utility after": ra["utility_mw"],
                "Distributed before": rb["distributed_mw"], "Distributed after": ra["distributed_mw"],
                "Total before": rb["total_mw"], "Total after": ra["total_mw"],
                "Official": o, "Official rating": rating, "Official sources": src,
                "Total after / official": total_r / o if np.isfinite(o) and o > 0 else np.nan,
                "Floored": bool(res is not None and y in res.floored_years()),
            })
        if res is not None:
            for y in res.floored_years():
                i = prs.month_index(pd.Period(year=y, month=12, freq="M"))
                floored_rows.append({"Country": country, "Year": y, "Official": res.official[i], "Rating": res.rating,
                                     "Utility MWac-eq": res.utility[i],
                                     "Utility in the official rating": res.utility[i] / pvd.to_ac(res.rating)})
        for y in FACTOR_YEARS:
            sa = a[a["Year"] == y]["total_mw"].sum()
            sb = b[b["Year"] == y]["total_mw"].sum()
            factor_rows.append({"Country": country, "Year": y, "Modelled MWac-eq before (mean)": sb / 12.0,
                                "Modelled MWac-eq after (mean)": sa / 12.0,
                                # undefined where the old model had no PV in the year (factor infinite before)
                                "Factor after / before": sb / sa if sa > 0 and sb > 0 else np.nan})
        # the 2025 fleet: distributed MWac-eq = U25 MWac-eq x (scale - 1), per area
        d_after = d_before = u25 = 0.0
        for area in areas:
            _, u_ac, s_a = area_2025(pv_after, dist, country, area)
            _, u_ac_b, s_b = area_2025(pv_before, dist, country, area)
            d_after += u_ac * (s_a - 1.0)
            d_before += u_ac_b * (s_b - 1.0)
            u25 += u_ac
        dec_a = a[(a["Year"] == 2025) & (a["Month"] == 12)].iloc[0]
        dec_rows.append({
            "Country": country, "Method": model_after.method(country), "GEM distributed MW": wem.distributed_2025_mw(dist, country),
            "U25 MWac-eq": u25, "Distributed 2025 before": d_before, "Distributed 2025 after": d_after,
            "Change": d_after / d_before - 1.0 if d_before > 0 else (np.inf if d_after > 0 else 0.0),
            "Total 2025 after": u25 + d_after, "As-built total Dec 2025 after": dec_a["total_mw"],
            "As-built distributed Dec 2025 after": dec_a["distributed_mw"],
        })
        log(f"{country}: done")

    year_end = pd.DataFrame(year_rows)
    year_end.to_csv(out / "pv_distributed_year_end.csv", index=False)
    dec = pd.DataFrame(dec_rows)
    dec["Flag (> 20 %)"] = dec["Change"].abs() > FLAG
    dec.to_csv(out / "pv_distributed_dec2025.csv", index=False)
    floored = pd.DataFrame(floored_rows, columns=["Country", "Year", "Official", "Rating", "Utility MWac-eq",
                                                  "Utility in the official rating"])
    floored.to_csv(out / "pv_distributed_floored.csv", index=False)
    factor = pd.DataFrame(factor_rows)
    factor.to_csv(out / "pv_distributed_factor_change.csv", index=False)

    # ---- checks
    pv_dk = pv_after[pv_after["Country/Area"] == "Denmark"]
    dk_restricted = int(fleet_sources.restricted_mask(pv_dk).sum()) if len(pv_dk) else 0
    dk_sources = ", ".join(sorted(pv_dk["Source"].astype(str).unique())) if "Source" in pv_dk.columns else ""
    uk = year_end[year_end["Country"] == "United Kingdom"][["Year", "Total before", "Total after", "Official",
                                                            "Total after / official"]].copy()
    uk["Total before / official"] = uk["Total before"] * 1.25 / uk["Official"]   # DESNZ is MWp/dc

    changed = sorted(set(year_end.loc[(year_end["Distributed after"] - year_end["Distributed before"]).abs() > 0.5,
                                      "Country"])
                     | set(year_end.loc[(year_end["Utility after"] - year_end["Utility before"]).abs() > 0.5, "Country"]))

    # ---- report
    L = ["# Step 5b: distributed PV from official totals — QA", "",
         f"Generated {time.strftime('%Y-%m-%d %H:%M')} by `scripts/pv_distributed_qa.py`, MW only (no weather read). "
         "Before: every country on the constant scale except Germany (MaStR dated table), the remaining-row timing "
         "of step 4c and the scale from the scaled utility. After: config (`PV_DISTRIBUTED_METHOD`, "
         "`PV_DISTRIBUTED_SERIES`, `PV_TZ_OFFICIAL_SHAPE` = "
         f"{config.PV_TZ_OFFICIAL_SHAPE}, `PV_TZ_SHAPE_MIN_M` = {config.PV_TZ_SHAPE_MIN_M}, "
         f"`PV_CONSTANT_SCALE_PRE_TZ` = {config.PV_CONSTANT_SCALE_PRE_TZ}).", "",
         "Modelled capacities are MWac-equivalent (MWp/dc rows / 1.25, unknown counted as MWac), as the power "
         "model produces energy from them. The official values are in the rating of the country's series; "
         "*Total after / official* converts the modelled total to that rating.", "",
         "## Method, series and units per country", "",
         md_table(methods[methods["Country"].isin([c for c in by_country if wem.pv_statuses(c)])],
                  ["Country", "Method", "Sources", "Rating", "First official", "Last official", "Floored years",
                   "TZ case", "TZ m", "TZ timing", "Pre-TZ scale"], {"TZ m": 2, "Pre-TZ scale": 3}), "",
         "## The 2025 fleet (the `_2025` series and the grid), before and after", "",
         "Distributed MWac-eq of the 2025 fleet = U25 x (scale − 1). Flag: change over 20 %. The as-built "
         "total of December 2025 differs from the 2025 total only by undated utility rows (in the 2025 fleet, "
         "never as built).", "",
         md_table(dec.assign(**{"Change %": 100 * dec["Change"]}),
                  ["Country", "Method", "GEM distributed MW", "U25 MWac-eq", "Distributed 2025 before",
                   "Distributed 2025 after", "Change %", "Flag (> 20 %)", "Total 2025 after",
                   "As-built total Dec 2025 after"], {"Change %": 1}), "",
         "## Expected factor change, 2015 and 2020 (MW only)", "",
         "The factor is actual / modelled energy; with the same profile per MW it changes by modelled before / "
         "after (summed over the months). Modelled MW: mean of the 12 months, MWac-eq. *–*: no modelled PV "
         "before (the factor was undefined), or none at all.", "",
         md_table(factor_wide(factor),
                  ["Country", "2015 MW before", "2015 MW after", "2015 factor after / before",
                   "2020 MW before", "2020 MW after", "2020 factor after / before"],
                  {"2015 factor after / before": 3, "2020 factor after / before": 3}), "",
         "## Floored country-years (utility above the official total)", "",
         md_table(floored, ["Country", "Year", "Official", "Rating", "Utility MWac-eq",
                            "Utility in the official rating"]) if len(floored) else "None.", "",
         "## Official-shape timing: utility before / after (December, MWac-eq)", ""]
    shape_c = [c for c in methods.loc[methods["TZ timing"] == prs.SHAPE, "Country"]]
    if shape_c:
        piv = year_end[year_end["Country"].isin(shape_c)]
        for c in shape_c:
            t = piv[piv["Country"] == c]
            L.append(f"- **{c}**: " + "; ".join(f"{int(r.Year)} {fmt(r['Utility before'])} → {fmt(r['Utility after'])}"
                                                for _, r in t.iterrows() if r.Year in (2010, 2013, 2015, 2018, 2020,
                                                                                        2022, 2024, 2025)))
    else:
        L.append("No country uses the official-shape timing.")
    L += ["", "## Year-end tables of the changed countries (MWac-eq; official in its rating)", ""]
    for c in changed:
        t = year_end[year_end["Country"] == c]
        L += [f"### {c} ({t['Method'].iloc[0]}; official: {t['Official sources'].iloc[0] or '–'}, "
              f"{t['Official rating'].iloc[0]})", "",
              md_table(t, ["Year", "Utility before", "Utility after", "Distributed before", "Distributed after",
                           "Total after", "Official", "Total after / official"], {"Total after / official": 2}), ""]
    L += ["## Checks", "",
          f"- Denmark PV rows: {len(pv_dk)} (sources: {dk_sources or '–'}); restricted (not redistributed) rows: "
          f"{dk_restricted}. The Danish wind register's publication handling (fleet_sources.restricted_mask) "
          "touches only rows from a source with redistributable=False; "
          + ("no Danish PV row is one." if dk_restricted == 0 else "some Danish PV rows are restricted: check."),
          "- United Kingdom against DESNZ ET 6.1 (MWp/dc; total / official per December, before → after; "
          "after is 1 wherever D > 0, by construction): "
          + "; ".join(f"{int(r.Year)} {fmt(r['Total before / official'], 2)} → {fmt(r['Total after / official'], 2)}"
                      for _, r in uk.iterrows()), "",
          f"Run time {time.time() - t0:.0f} s."]
    (out / "pv_distributed_qa.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    log(f"wrote {out / 'pv_distributed_qa.md'}")


if __name__ == "__main__":
    main()
