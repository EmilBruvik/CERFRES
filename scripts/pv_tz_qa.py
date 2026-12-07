#!/usr/bin/env python3
"""QA of the TZ removal and the PV scaling (pv_regional_scaling): pv_tz_qa.md.

Compares the PV fleet with GEM's TransitionZero rows kept (config.PV_DROP_TZ False, as in
v1.2.0) and dropped with the remaining rows scaled (the default: regional targets for Spain and
the Netherlands, like for like elsewhere), against the official totals, with the same comparison
as scripts/fleet_totals_qa.py. Aggregates only: no TZ row is written.

    python scripts/pv_tz_qa.py OUTDIR [--targets-report DIR] [--error-dir DIR] [--previous DIR]

--targets-report: the folder of scripts/build_pv_targets.py --report-dir (pv_targets_es_years.csv,
  pv_targets_nl_years.csv).
--error-dir: the folder of scripts/pv_tz_error_check.py --out (pv_tz_error_*.csv, pv_tz_osm_assessment.csv).
--previous: a QA folder of the earlier scaling (pv_totals_qa.csv of fleet_totals_qa.py and
  pv_tz_countries.csv of this script), shown as "step 4" next to before and after.

Writes OUTDIR/pv_tz_qa.md, pv_tz_countries.csv, pv_tz_years.csv, pv_tz_fleet_2025.csv,
pv_tz_fallback.csv, pv_tz_gaps.csv, pv_tz_nl_cbs.csv. Reads farm tables and official totals; no
weather data.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import official_tables
import pv_regional_scaling as prs
import wind_fleet
import weather_energy_monthly as wem
import fleet_totals_qa as ftq

YEARS = range(2010, wind_fleet.FLEET_YEAR + 1)
GAP_RATIO = 1.0 - wind_fleet.CHECK_TOLERANCE  # official far above utility + distributed: fleet_totals_qa's "gap"
REE_ESTIMATE = "CERFRES estimate from REE figures"

LICENCES = {
    "REE": "REE (Red Eléctrica): REData and the renewables report 2025. REE's legal notice allows publication "
           "in academic material when REE is named as the source, the data are not altered and the date of the "
           "last update is stated. Only the per-community values at 31.12.2025 (renewables report; the page gives "
           "no update date, data at 31.12.2025) and REData's values (last update in `pv_targets.md`) are REE's, "
           f"unchanged; the values without self-consumption for 2015–2024 and all targets between year ends are "
           f"{REE_ESTIMATE}, not REE data",
    "Electra": "Electra (MITECO register of production installations), as in docs/fleet_sources.md (Spain)",
    "CBS": "CBS StatLine 85005NED and 84783NED, CC BY 4.0",
}


def _fmt(v, d=0):
    if v is None or (isinstance(v, (float, np.floating)) and not np.isfinite(v)):
        return ""
    return f"{v:,.{d}f}".replace(",", " ")


def fleet_2025_totals(pv: pd.DataFrame, distributed: pd.DataFrame) -> pd.DataFrame:
    """Per country: the PV 2025 fleet as modelled: utility (x the 2025 multiplier) and utility x scale."""
    codes = ftq.country_codes()
    s = prs.get_scaling(pv)
    rows = []
    for c in sorted({c for c in wem.countries_tracker if wem.pv_statuses(c)}):
        fleet, scale = wem.select_pv_fleet(pv, distributed, c, f"{c} ({codes[c]})")
        m = wem.pv_fleet_2025_mask(fleet, c)
        mult = prs.multiplier_2025(fleet, s)
        u = float((prs.capacity(fleet) * mult)[m].sum())
        u_ac = float((prs.capacity(fleet) * mult * prs.rating_factor(fleet["Capacity Rating"], prs.MWAC))[m].sum())
        rows.append({"Country": c, "Area": codes[c], "Utility (MW)": u, "Scale": scale, "Total (MW)": u * scale,
                     "Utility (MWac-eq)": u_ac, "Total (MWac-eq)": u_ac * scale})
    return pd.DataFrame(rows)


def _pref(comparison: pd.DataFrame | None, year: int, area: str):
    if comparison is None or comparison.empty:
        return None
    p = wind_fleet.preferred_table(comparison, year)
    p = p[p["Area"] == area]
    return p.iloc[0] if len(p) else None


def year_table(before: pd.DataFrame, after: pd.DataFrame, before_ac: pd.DataFrame, after_ac: pd.DataFrame,
               area: str, previous: pd.DataFrame | None = None) -> pd.DataFrame:
    """Per year: the preferred official value and the compared fleet (utility + distributed) before,
    after (and in the earlier step 4, raw), in raw MW (fleet_totals_qa's convention) and in
    MWac-equivalent."""
    out = []
    for y in YEARS:
        ra, rb, rac, rbc, rp = (_pref(t, y, area) for t in (after, before, after_ac, before_ac, previous))
        if ra is None:
            out.append({"Area": area, "Year": y})
            continue
        get = lambda r, col: r[col] if r is not None else np.nan  # noqa: E731
        out.append({"Area": area, "Year": y, "Source": ra["Source"], "As of": ra["As of"],
                    "Official (MW)": ra["Official (MW)"],
                    "Before (MW)": get(rb, "Compared fleet (MW)"), "Step 4 (MW)": get(rp, "Compared fleet (MW)"),
                    "After (MW)": ra["Compared fleet (MW)"],
                    "Ratio before": get(rb, "Ratio"), "Ratio step 4": get(rp, "Ratio"), "Ratio after": ra["Ratio"],
                    "Before (MWac-eq)": get(rbc, "Compared fleet (MW)"), "After (MWac-eq)": get(rac, "Compared fleet (MW)"),
                    "Ratio before (MWac-eq)": get(rbc, "Ratio"), "Ratio after (MWac-eq)": get(rac, "Ratio")})
    return pd.DataFrame(out)


def official_licences(official: pd.DataFrame, area: str) -> str:
    o = official[official["Area"] == area]
    pairs = sorted({f"{s}: {l}" for s, l in zip(o["Source"], o["Licence"].fillna("not stated"))})
    return "; ".join(pairs)


def cbs_official(nl_years: pd.DataFrame) -> pd.DataFrame:
    """CBS's Dutch total PV (MWp) at the year ends as an official table for compare_to_official."""
    t = nl_years.dropna(subset=["CBS total (MWp)"])
    return pd.DataFrame({"Country": "Netherlands", "Area": "NL", "Year": t.index.astype(int),
                         "As of": pd.to_datetime([f"{y}-12-31" for y in t.index]), "Onshore (MW)": np.nan,
                         "Offshore (MW)": np.nan, "Total (MW)": t["CBS total (MWp)"].to_numpy(dtype=float),
                         "Source": "CBS 85005NED / 84783NED total", "Note": wind_fleet.ROOFTOP_INCLUDED,
                         "Licence": "CC BY 4.0"})


def gap_table(years: pd.DataFrame) -> pd.DataFrame:
    """Per area, the latest year with an official value: official far above utility + distributed
    (raw ratio after < GAP_RATIO): a distributed-PV gap, not a TZ effect."""
    rows = []
    for area, t in years.dropna(subset=["Official (MW)"]).groupby("Area"):
        r = t.sort_values("Year").iloc[-1]
        if np.isfinite(r["Ratio after"]) and r["Ratio after"] < GAP_RATIO:
            rows.append({"Area": area, "Year": int(r["Year"]), "Source": r["Source"], "Official (MW)": r["Official (MW)"],
                         "After (MW)": r["After (MW)"], "Ratio after": r["Ratio after"],
                         "Gap (MW)": r["Official (MW)"] - r["After (MW)"],
                         "After (MWac-eq)": r["After (MWac-eq)"], "Ratio after (MWac-eq)": r["Ratio after (MWac-eq)"],
                         "Gap (MWac-eq)": r["Official (MW)"] - r["After (MWac-eq)"]})
    return pd.DataFrame(rows)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--targets-report", type=Path)
    ap.add_argument("--error-dir", type=Path)
    ap.add_argument("--previous", type=Path)
    args = ap.parse_args(argv)
    official = official_tables.read_pv()
    codes = ftq.country_codes()
    names = {v: k for k, v in codes.items()}
    domain = {c for c in wem.countries_tracker if wem.pv_statuses(c)}

    import time
    t0 = time.time()

    def progress(what: str) -> None:
        print(f"[pv_tz_qa {time.time() - t0:7.0f} s] {what}", flush=True)

    progress("loading the distributed PV tracker")
    distributed = wem.load_distributed_pv_tracker(verbose=False)
    progress("loading the PV fleet with the TZ rows (v1.2.0)")
    pv_b = wem.load_pv_tracker(verbose=False, drop_tz=False)
    progress("loading the PV fleet without the TZ rows, scaled")
    pv_a = wem.load_pv_tracker(verbose=False, drop_tz=True)
    progress("comparing with the official totals")
    before, _, _ = ftq.pv_comparison(official, drop_tz=False, pv=pv_b, distributed=distributed)
    after, scale_a, _ = ftq.pv_comparison(official, drop_tz=True, pv=pv_a, distributed=distributed)
    before_ac, _, _ = ftq.pv_comparison(official, drop_tz=False, ac_equivalent=True, pv=pv_b, distributed=distributed)
    after_ac, _, _ = ftq.pv_comparison(official, drop_tz=True, ac_equivalent=True, pv=pv_a, distributed=distributed)
    progress("the 2025 fleet before and after")
    s = prs.get_scaling(pv_a)
    t25 = fleet_2025_totals(pv_b, distributed).merge(
        fleet_2025_totals(pv_a, distributed), on=["Country", "Area"], suffixes=(" before", " after"))
    progress("writing")

    previous, prev_cases = None, {}
    if args.previous is not None and (args.previous / "pv_totals_qa.csv").is_file():
        previous = pd.read_csv(args.previous / "pv_totals_qa.csv")
        previous["Preferred"] = previous["Preferred"].astype(str).str.lower().eq("true")
        pc = args.previous / "pv_tz_countries.csv"
        if pc.is_file():
            prev_cases = pd.read_csv(pc).set_index("Country")["Case"].to_dict()

    countries = s.countries.copy()
    in_domain = countries["Country"].isin(domain)
    countries["Case before (step 4)"] = countries["Country"].map(prev_cases)
    reg = s.regions.copy()
    fb = reg[reg["Fallback (MW)"] > 0]
    fallback = (fb.groupby(["Country", "Region", "Fallback"])
                .agg(first=("Month", "min"), last=("Month", "max"), max_mw=("Fallback (MW)", "max"))
                .reset_index())
    dec25 = reg[reg["Month"] == "2025-12"].groupby("Country")["Fallback (MW)"].sum()
    countries["Fallback MW, Dec 2025"] = countries["Country"].map(dec25).fillna(0.0)
    countries["Fallback MW, max month"] = countries["Country"].map(
        reg.groupby(["Country", "Month"])["Fallback (MW)"].sum().groupby("Country").max()).fillna(0.0)

    # Per-year tables: every like-for-like country (all changed their case), Spain, the Netherlands.
    l4l = countries[in_domain & countries["Case"].eq(prs.LIKE_FOR_LIKE)]["Country"].tolist()
    focus = sorted(set(l4l) | {"Spain", "Netherlands"} & set(countries["Country"]))
    years = pd.concat([year_table(before, after, before_ac, after_ac, codes[c], previous) for c in focus],
                      ignore_index=True)
    years.insert(0, "Country", years["Area"].map(names))
    gaps = gap_table(years)
    if len(gaps):
        gaps.insert(0, "Country", gaps["Area"].map(names))
        gaps = gaps.sort_values("Gap (MW)", ascending=False)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    countries.to_csv(args.out_dir / "pv_tz_countries.csv", index=False, lineterminator="\n")
    fallback.to_csv(args.out_dir / "pv_tz_fallback.csv", index=False, lineterminator="\n")
    t25.to_csv(args.out_dir / "pv_tz_fleet_2025.csv", index=False, lineterminator="\n")
    years.to_csv(args.out_dir / "pv_tz_years.csv", index=False, lineterminator="\n")
    gaps.to_csv(args.out_dir / "pv_tz_gaps.csv", index=False, lineterminator="\n")

    L = ["# PV: TransitionZero rows removed, capacity restored by scaling", "",
         f"Written by `scripts/pv_tz_qa.py` to `{args.out_dir}`. Fleet as in `fleet_totals_qa.md` of this folder; "
         "before = GEM's TZ rows kept (`config.PV_DROP_TZ = False`, as in v1.2.0), after = dropped and the "
         "remaining rows scaled (`pv_regional_scaling`)"
         + (f"; step 4 = the earlier scaling to official totals × σ (`{args.previous}`)" if previous is not None else "")
         + ". Aggregates only.", "",
         "## TZ rows removed and the case per modelled country", "",
         "Rows and MW over all statuses; 2025 fleet = `wind_fleet.in_pv_fleet_2025`. Case: regional (dated "
         "regional targets: Spain, Netherlands), like_for_like (one factor m per country, m = (U_rem + U_tz) / U_rem "
         "in MWac-equivalent over the 2025 fleet, on every remaining row in every month), dropped (no remaining "
         "utility row in the 2025 fleet). Fallback (regional case only): MW with no remaining row in operation.", "",
         "| Country | TZ rows | TZ MW | TZ MW, 2025 fleet | Remaining MW, 2025 fleet | Case (step 4 → now) | m | "
         "Fallback MW, Dec 2025 | Fallback MW, max month |", "|---|---:|---:|---:|---:|---|---:|---:|---:|"]
    for _, r in countries[in_domain].sort_values("Country").iterrows():
        prev = r["Case before (step 4)"]
        case = f"{prev} → {r['Case']}" if isinstance(prev, str) and prev != r["Case"] else r["Case"]
        L.append(f"| {r['Country']} | {r['TZ rows']} | {_fmt(r['TZ MW'], 1)} | {_fmt(r['TZ MW, 2025 fleet'], 1)} | "
                 f"{_fmt(r['Remaining MW, 2025 fleet'], 1)} | {case} | {_fmt(r.get('m'), 4)} | "
                 f"{_fmt(r['Fallback MW, Dec 2025'], 1)} | {_fmt(r['Fallback MW, max month'], 1)} |")
    no_tz = sorted(domain - set(countries["Country"]))
    out_dom = countries[~in_domain]
    L += ["", f"Modelled countries without TZ rows: {', '.join(no_tz) if no_tz else 'none'}.", "",
          f"Outside the modelled domain the TZ rows are dropped as well and nothing is scaled: {len(out_dom)} countries, "
          f"{int(out_dom['TZ rows'].sum())} rows, {_fmt(out_dom['TZ MW'].sum())} MW.", "",
          f"In all: {int(countries['TZ rows'].sum())} rows, {_fmt(countries['TZ MW'].sum())} MW dropped; in the modelled "
          f"domain {int(countries.loc[in_domain, 'TZ rows'].sum())} rows, {_fmt(countries.loc[in_domain, 'TZ MW'].sum())} MW "
          f"({_fmt(countries.loc[in_domain, 'TZ MW, 2025 fleet'].sum())} MW of the 2025 fleet).", ""]
    dropped_notes = countries[in_domain & countries["Case"].eq(prs.DROPPED)]
    if len(dropped_notes):
        L += ["Dropped without scaling: " + "; ".join(
            f"{r['Country']} ({r['Note'] if isinstance(r.get('Note'), str) else 'set in config.PV_TZ_SCALING'}, "
            f"{_fmt(r['TZ MW, 2025 fleet'], 1)} MW of TZ rows in the 2025 fleet)"
            for _, r in dropped_notes.iterrows()) + ".", ""]

    t25i = t25.set_index("Country")
    L += ["### Like-for-like: m and the 2025 utility capacity", "",
          "U = utility capacity of the PV 2025 fleet with coordinates, as `select_pv_fleet` counts it, times its 2025 "
          "multiplier. m is set in MWac-equivalent (MWp/dc rows at MWp / 1.25), so U in MWac-eq after equals U before "
          "(v1.2.0 with the TZ rows); in raw MW (Capacity (MW) whatever its rating) it differs where the TZ rows' "
          "rating mix differs from the remaining rows'. The distributed scale (utility + distributed) / utility of "
          "`select_pv_fleet` is computed per raw MW, so it moves with the raw figure; total = utility × scale.", "",
          "| Country | m | U before, MWac-eq | U after, MWac-eq | U before, raw | U after, raw | Scale before | "
          "Scale after | Total before, MWac-eq | Total after, MWac-eq |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for _, r in countries[in_domain & countries["Case"].eq(prs.LIKE_FOR_LIKE)].sort_values("Country").iterrows():
        f = t25i.loc[r["Country"]]
        L.append(f"| {r['Country']} | {r['m']:.4f} | {_fmt(f['Utility (MWac-eq) before'], 1)} | "
                 f"{_fmt(f['Utility (MWac-eq) after'], 1)} | {_fmt(f['Utility (MW) before'], 1)} | "
                 f"{_fmt(f['Utility (MW) after'], 1)} | {f['Scale before']:.3f} | {f['Scale after']:.3f} | "
                 f"{_fmt(f['Total (MWac-eq) before'])} | {_fmt(f['Total (MWac-eq) after'])} |")
    L += ["", "### Regional case: sources and licences", "",
          f"- Spain: {LICENCES['REE']}; {LICENCES['Electra']}.", f"- Netherlands: {LICENCES['CBS']}.", ""]

    if args.targets_report is not None and (args.targets_report / "pv_targets_es_years.csv").is_file():
        y = pd.read_csv(args.targets_report / "pv_targets_es_years.csv", index_col=0)
        excl = [c for c in y.columns if c.startswith("excl. self-consumption, sum of communities")][0]
        inc = [c for c in y.columns if c.startswith("REE REData incl.")][0]
        ratio_col = [c for c in y.columns if c.startswith("Electra / ")][0]
        L += ["## Spain: Electra against REE (MW at 31 December)", "",
              "REData (incl. self-consumption) is REE's, unchanged. The values without self-consumption are REE's for "
              f"2025 (sum of the communities in the renewables report) and {REE_ESTIMATE} for 2015–2024 (REData less "
              "an estimate of self-consumption from REE's national report figures). Electra within ±5 % of them would "
              "have been used directly; it is 0.56–0.72 in every year, so each community is scaled to them at the "
              "year ends with Electra's timing in between (months linear).", "",
              f"| Year | Electra PV (all) | REData incl. self-consumption (REE) | Excl. self-consumption ({REE_ESTIMATE}; "
              "2025 REE) | Electra / excl. | Used |", "|---|---:|---:|---:|---:|---|"]
        for yr, r in y.iterrows():
            if yr < 2015:
                continue
            ratio = r[ratio_col]
            used = "Electra" if np.isfinite(ratio) and abs(ratio - 1) <= 0.05 else "excl. × Electra timing"
            L.append(f"| {yr} | {_fmt(r['Electra PV (all)'])} | {_fmt(r.get(inc))} | {_fmt(r.get(excl))} | "
                     f"{_fmt(ratio, 2)} | {used} |")
        L += ["", "Before 2015 REE has no data in REData: the 2015 scale of each community is held (Electra's growth "
              "only). See `pv_targets.md` for the PV rule, its borderline rows, the scale per community and the REE "
              "update dates.", ""]

    nl_cbs = None
    nl_path = None if args.targets_report is None else args.targets_report / "pv_targets_nl_years.csv"
    if nl_path is not None and nl_path.is_file():
        nl_years = pd.read_csv(nl_path, index_col=0)
        cbs = cbs_official(nl_years)
        cb, _, _ = ftq.pv_comparison(cbs, drop_tz=False, pv=pv_b, distributed=distributed)
        ca, _, _ = ftq.pv_comparison(cbs, drop_tz=True, pv=pv_a, distributed=distributed)
        cbc, _, _ = ftq.pv_comparison(cbs, drop_tz=False, ac_equivalent=True, pv=pv_b, distributed=distributed)
        cac, _, _ = ftq.pv_comparison(cbs, drop_tz=True, ac_equivalent=True, pv=pv_a, distributed=distributed)
        nl_cbs = year_table(cb, ca, cbc, cac, "NL")
        nl_off = years[years["Area"] == "NL"].set_index("Year")
        nl_cbs = nl_cbs.set_index("Year")
        for col in ("Before (MWac-eq)", "After (MWac-eq)"):
            nl_cbs[col.replace("MWac-eq", "MWp-eq")] = nl_cbs[col] * prs.DC_AC_RATIO
        nl_cbs["Ratio before (MWp-eq)"] = nl_cbs["Before (MWp-eq)"] / nl_cbs["Official (MW)"]
        nl_cbs["Ratio after (MWp-eq)"] = nl_cbs["After (MWp-eq)"] / nl_cbs["Official (MW)"]
        nl_cbs["Preferred official (MW)"] = nl_off["Official (MW)"]
        nl_cbs["Preferred source"] = nl_off["Source"]
        nl_cbs["Step 4 (MW)"] = nl_off["Step 4 (MW)"]
        nl_cbs.reset_index().to_csv(args.out_dir / "pv_tz_nl_cbs.csv", index=False, lineterminator="\n")
        L += ["## Netherlands: utility + distributed against CBS's total PV (31 December)", "",
              "Target: CBS total PV less the model's distributed PV, shared by province over CBS large-scale PV "
              "(> 15 kWp, field + roof); see `pv_targets.md` for the overlap with GEM's distributed row. CBS values "
              "are MWp. MWp-eq = the model's MWac-equivalent × 1.25 (its DC/AC ratio), the measure the targets are "
              "set in; raw = Capacity (MW) whatever its rating. Step 4 = the earlier target (CBS groot op veld), raw, "
              "on the preferred official value's date.", "",
              "| Year | CBS total (MWp) | Before, MWp-eq | After, MWp-eq | Ratio before | Ratio after | Before, raw | "
              "After, raw | Ratio after, raw | Step 4, raw | Preferred official (source) |",
              "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
        for yr, r in nl_cbs.iterrows():
            if not np.isfinite(r.get("Official (MW)", np.nan)):
                continue
            src = r["Preferred source"] if isinstance(r["Preferred source"], str) else ""
            L.append(f"| {yr} | {_fmt(r['Official (MW)'])} | {_fmt(r['Before (MWp-eq)'])} | {_fmt(r['After (MWp-eq)'])} | "
                     f"{_fmt(r['Ratio before (MWp-eq)'], 2)} | {_fmt(r['Ratio after (MWp-eq)'], 2)} | "
                     f"{_fmt(r['Before (MW)'])} | {_fmt(r['After (MW)'])} | {_fmt(r['Ratio after'], 2)} | "
                     f"{_fmt(r['Step 4 (MW)'])} | {_fmt(r['Preferred official (MW)'])} ({src}) |")
        L.append("")

    L += ["## Fallback (regional case): MW with no remaining row", "",
          "| Country | Region | Fallback | First month | Last month | Max MW |", "|---|---|---|---|---|---:|"]
    for _, r in fallback[fallback["Country"].isin(domain)].iterrows():
        L.append(f"| {r['Country']} | {r['Region']} | {r['Fallback']} | {r['first']} | {r['last']} | {_fmt(r['max_mw'], 1)} |")

    L += ["", "## Distributed-PV gaps (not a TZ effect)", "",
          f"Countries whose latest official PV total is far above utility + distributed as modelled after the change "
          f"(raw ratio below {GAP_RATIO:.2f}, `fleet_totals_qa`'s gap): rooftop PV that the model lacks (no or a small "
          "row in GEM's distributed tracker). Not changed here.", "",
          "| Country | Year | Official (MW) | Source | After, raw | Ratio, raw | Gap, raw (MW) | After, MWac-eq | "
          "Ratio, MWac-eq | Gap, MWac-eq (MW) |", "|---|---:|---:|---|---:|---:|---:|---:|---:|---:|"]
    for _, r in gaps.iterrows():
        L.append(f"| {r['Country']} | {r['Year']} | {_fmt(r['Official (MW)'])} | {r['Source']} | {_fmt(r['After (MW)'])} | "
                 f"{_fmt(r['Ratio after'], 2)} | {_fmt(r['Gap (MW)'])} | {_fmt(r['After (MWac-eq)'])} | "
                 f"{_fmt(r['Ratio after (MWac-eq)'], 2)} | {_fmt(r['Gap (MWac-eq)'])} |")

    L += ["", "## Per country: fleet against the official total, 2010–2025", "",
          "Fleet = utility + distributed as modelled (`fleet_totals_qa`'s compared fleet) on the preferred official "
          "value's date; ratio = fleet / official. Raw MW sums Capacity (MW) whatever its rating (`fleet_totals_qa`'s "
          "convention); MWac-eq counts MWp/dc rows at MWp / 1.25, as the power model does. Every like-for-like "
          "country, Spain and the Netherlands.", ""]
    for c in focus:
        t = years[years["Area"] == codes[c]]
        L += [f"### {c}", "", "| Year | Official (MW) | Source | Before, raw | Step 4, raw | After, raw | Ratio before | "
              "Ratio step 4 | Ratio after | Before, MWac-eq | After, MWac-eq | Ratio before, MWac-eq | Ratio after, MWac-eq |",
              "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for _, r in t.iterrows():
            if not np.isfinite(r.get("Official (MW)", np.nan)):
                continue
            L.append(f"| {r['Year']} | {_fmt(r.get('Official (MW)'))} | {r.get('Source') if isinstance(r.get('Source'), str) else ''} | "
                     f"{_fmt(r.get('Before (MW)'))} | {_fmt(r.get('Step 4 (MW)'))} | {_fmt(r.get('After (MW)'))} | "
                     f"{_fmt(r.get('Ratio before'), 2)} | {_fmt(r.get('Ratio step 4'), 2)} | {_fmt(r.get('Ratio after'), 2)} | "
                     f"{_fmt(r.get('Before (MWac-eq)'))} | {_fmt(r.get('After (MWac-eq)'))} | "
                     f"{_fmt(r.get('Ratio before (MWac-eq)'), 2)} | {_fmt(r.get('Ratio after (MWac-eq)'), 2)} |")
        L.append("")

    L += ["## The PV 2025 fleet as modelled, before and after", "",
          "Utility × its 2025 multiplier; total = utility × the distributed scale (utility + distributed). Raw MW "
          "and MWac-equivalent as above. Countries whose MWac-eq total changes by more than 1 MW.", "",
          "| Country | Utility before, raw | Utility after, raw | Total before, MWac-eq | Total after, MWac-eq | Change, MWac-eq |",
          "|---|---:|---:|---:|---:|---:|"]
    ch = t25[(t25["Total (MWac-eq) after"] - t25["Total (MWac-eq) before"]).abs() > 1]
    for _, r in ch.iterrows():
        L.append(f"| {r['Country']} | {_fmt(r['Utility (MW) before'])} | {_fmt(r['Utility (MW) after'])} | "
                 f"{_fmt(r['Total (MWac-eq) before'])} | {_fmt(r['Total (MWac-eq) after'])} | "
                 f"{_fmt(r['Total (MWac-eq) after'] - r['Total (MWac-eq) before'])} |")
    L.append(f"| all modelled countries | {_fmt(t25['Utility (MW) before'].sum())} | {_fmt(t25['Utility (MW) after'].sum())} | "
             f"{_fmt(t25['Total (MWac-eq) before'].sum())} | {_fmt(t25['Total (MWac-eq) after'].sum())} | "
             f"{_fmt(t25['Total (MWac-eq) after'].sum() - t25['Total (MWac-eq) before'].sum())} |")
    L += ["", f"Raw MW, all modelled countries: utility {_fmt(t25['Utility (MW) before'].sum())} → "
          f"{_fmt(t25['Utility (MW) after'].sum())}; utility + distributed {_fmt(t25['Total (MW) before'].sum())} → "
          f"{_fmt(t25['Total (MW) after'].sum())}. MWac-eq utility {_fmt(t25['Utility (MWac-eq) before'].sum())} → "
          f"{_fmt(t25['Utility (MWac-eq) after'].sum())}.", ""]

    if args.error_dir is not None and (args.error_dir / "pv_tz_error_national.csv").is_file():
        er = pd.read_csv(args.error_dir / "pv_tz_error_regions.csv")
        en = pd.read_csv(args.error_dir / "pv_tz_error_national.csv")
        L += ["## Error check (internal; aggregates of the TZ rows)", "",
              f"From `{args.error_dir}` (`scripts/pv_tz_error_check.py`; not rerun: it depends only on the v1.2.0 "
              "grid and on which rows are TZ, not on the targets). Specific yield of 2024 (MWh per MWp-equivalent) of "
              "the TZ farms and of the remaining farms that take their capacity; error = remaining / TZ − 1. In the "
              "like-for-like case the national weights apply.", "",
              "| Country | TZ MWp-eq | Remaining MWp-eq | TZ yield | Remaining yield | Error, national weights | "
              "Error, regional scaling |", "|---|---:|---:|---:|---:|---:|---:|"]
        for _, r in en.iterrows():
            L.append(f"| {r['Country']} | {_fmt(r['TZ MWp-eq'])} | {_fmt(r['Remaining MWp-eq'])} | "
                     f"{_fmt(r['TZ yield (MWh/MWp)'])} | {_fmt(r['Remaining yield (MWh/MWp)'])} | "
                     f"{_fmt(r['Error, national weights (%)'], 1)} % | {_fmt(r['Error, regional scaling (%)'], 1)} % |")
        L += ["", "Per region:", "", "| Country | Region | TZ MWp-eq | Remaining MWp-eq | TZ yield | Remaining yield | Error |",
              "|---|---|---:|---:|---:|---:|---:|"]
        for _, r in er.iterrows():
            L.append(f"| {r['Country']} | {r['Region']} | {_fmt(r['TZ MWp-eq'])} | {_fmt(r['Remaining MWp-eq'])} | "
                     f"{_fmt(r['TZ yield (MWh/MWp)'])} | {_fmt(r['Remaining yield (MWh/MWp)'])} | "
                     f"{_fmt(r['Error (%)'], 1) + ' %' if np.isfinite(r['Error (%)']) else 'no remaining row'} |")
        L.append("")
    text = "\n".join(L) + "\n"
    (args.out_dir / "pv_tz_qa.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
