#!/usr/bin/env python3
"""QA of step 6 (Italy): wind and PV per year and per region, before and after.

Before = the step 5c model (GEM's wind alone; PV like for like after the TZ drop, distributed PV on
the constant scale); after = config (wind regional scaling to Terna, wind_regional_scaling.py; utility
PV scaled to Energy-Charts' plants of 1 MW and more, pv_regional_scaling.py; distributed PV the
official residual of Terna's all-PV series, pv_distributed.py). From MW only: no weather is read.

Writes into OUT_DIR:
    it_qa.md                  the report
    it_wind_years.csv         31 December 2005-2025: onshore / offshore before and after, added,
                              official (Terna, else Eurostat), Energy-Charts, ratios
    it_wind_regions.csv       per region, 2010-2025 (Terna's regional years): Terna, target, GEM,
                              GEM undated, added, after
    it_pv_years.csv           December 2010-2025: utility and distributed before / after (MWac-eq),
                              official all-PV (Terna / Eurostat, MWp -> MWac-eq), Energy-Charts >= 1 MW
    it_pv_regions_2025.csv    per region, December 2025: utility as built (GEM and after), Terna all PV

Step 6b (placement on real farms, farm_placement.py; before = step 6, config.WIND_PLACEMENT and
PV_PLACEMENT off; after = config):
    it_placement_wind_2025.csv   per region, 31 December 2025, before and after: real dated, real
                                 imputed, estimate at farms, on grid points, total, largest multiplier
    it_placement_pv_2025.csv     the same for utility PV, December 2025 (MWac-eq; carriers = grid
                                 points after, capital / copy carriers before)
    it_placement_wind_years.csv  after, per region and year 2000-2025 (wind) ...
    it_placement_pv_years.csv    ... and 2010-2025 (PV, December)
    it_imputed_wind.csv          the undated wind farms: imputed year, hint, or left out
    it_imputed_pv.csv            the undated utility PV rows: imputed month, or left out
    it_farm_check_wind.csv       per real farm: largest added MW and multiplier, within the cap
    it_farm_check_pv.csv         per real PV row: largest multiplier (as built and 2025 fleet), within the cap

    python scripts/it_qa.py OUT_DIR
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import official_tables
import pv_distributed as pvd
import pv_regional_scaling as prs
import regions
import weather_energy_monthly as wem
import wind_fleet
import wind_regional_scaling as wrs
from build_factor_qa import pv_area_capacity
from pv_distributed_qa import area_2025, areas_by_country, fmt, md_table

COUNTRY, AREA = "Italy", "IT"
WIND_YEARS = list(range(2005, 2026))
PV_YEARS = list(range(2010, 2026))
WIND_SOURCES = ("Terna", "Eurostat nrg_inf_epcrw")
# GSE, Solare fotovoltaico - Rapporto statistico 2025 (classes N-P, plants above 1 MW, MW DC) and
# Energia da FER in Italia 2024: a check of the >= 1 MW series only (GSE's site licence is CC BY-NC-SA
# 3.0 IT; the figures are not used in the model).
GSE_ABOVE_1MW_DC = {2021: 4826.0, 2022: 5359.0, 2023: 6563.0, 2024: 9606.6, 2025: 13286.5}


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def mw_on(df: pd.DataFrame, day: str, mask: np.ndarray) -> float:
    on = wind_fleet.operating_on(df, day) & mask
    return float(pd.to_numeric(df.loc[on, "Capacity (MW)"], errors="coerce").sum())


def wind_tables(official: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, wrs.CountryReport]:
    before, _ = wem.load_wind_tracker(verbose=False, wind_scaling={}, official=official)
    after, _ = wem.load_wind_tracker(verbose=False, official=official)
    rep = wrs.get_reports(after)[COUNTRY]
    b = before[before["Country/Area"] == COUNTRY]
    a = after[after["Country/Area"] == COUNTRY]
    est = wrs.estimate_mask(a)
    off_b = ~wrs._onshore(b)
    off_a = ~wrs._onshore(a)
    nat = wrs.series(official, AREA, WIND_SOURCES, 2000, 2025).set_index("Year")
    ec = wrs.series(official, AREA, ["Energy-Charts"], 2000, 2025).set_index("Year")
    off_o = official[(official["Area"] == AREA)]
    rows = []
    for y in WIND_YEARS:
        d = f"{y}-12-31"
        on_b, of_b = mw_on(b, d, ~off_b), mw_on(b, d, off_b)
        on_a, of_a = mw_on(a, d, ~off_a), mw_on(a, d, off_a)
        o = nat.loc[y] if y in nat.index else None
        src = None if o is None else o["Source"]
        tot = None
        if src is not None:
            r = off_o[(off_o["Source"] == src) & (off_o["Year"] == y)]
            tot = float(r["Total (MW)"].iloc[0]) if len(r) else None
        rows.append({"Year": y, "Onshore before": on_b, "Offshore before": of_b, "Total before": on_b + of_b,
                     "Added (estimate)": mw_on(a, d, est), "Onshore after": on_a, "Offshore after": of_a,
                     "Total after": on_a + of_a, "Official total": tot, "Official source": src,
                     "Ratio before": (on_b + of_b) / tot if tot else np.nan,
                     "Ratio after": (on_a + of_a) / tot if tot else np.nan,
                     "Energy-Charts (>= 1 MW)": ec["MW"].get(y, np.nan)})
    years = pd.DataFrame(rows)

    reg_b = regions.assign(b, COUNTRY)
    reg_a = pd.Series(None, index=a.index, dtype=object)
    reg_a[~est] = regions.assign(a[~est], COUNTRY)
    reg_a[est] = a.loc[est, wrs.REGION_COL]
    und = wrs.undated_operating(b)
    terna = official[(official["Source"] == "Terna") & official["Area"].isin(list(regions.REGIONS[COUNTRY]))]
    reg_years = sorted(set(terna["Year"]))
    rr = []
    for y in reg_years:
        d = f"{y}-12-31"
        for code, name in regions.REGIONS[COUNTRY].items():
            mb, ma = (reg_b == code).to_numpy(), (reg_a == code).to_numpy()
            t = terna[(terna["Area"] == code) & (terna["Year"] == y)]["Total (MW)"]
            tg = rep.targets[(rep.targets["Region"] == code) & (rep.targets["Year"] == y)]
            rr.append({"Year": y, "Region": code, "Name": name,
                       "Terna (on+offshore)": float(t.iloc[0]) if len(t) else np.nan,
                       "Target onshore": float(tg["MW"].iloc[0]) if len(tg) else np.nan,
                       "Target kind": tg["Kind"].iloc[0] if len(tg) else "",
                       "GEM onshore": mw_on(b, d, mb & ~off_b), "GEM offshore": mw_on(b, d, mb & off_b),
                       "GEM undated (no fleet)": float(pd.to_numeric(b.loc[mb & und, "Capacity (MW)"]).sum()),
                       "Added (estimate)": mw_on(a, d, ma & est), "Onshore after": mw_on(a, d, ma & ~off_a)})
    return years, pd.DataFrame(rr), rep


def pv_tables(official: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    targets = prs.read_targets(config.PV_REGIONAL_TARGETS_CSV)
    pv_after = wem.load_pv_tracker(verbose=False)
    pv_before = wem.load_pv_tracker(verbose=False, targets=targets[targets["Country"] != COUNTRY])
    dist = wem.load_distributed_pv_tracker(verbose=False)
    wem.distributed_model(pv_after, dist)
    before_methods = {**config.PV_DISTRIBUTED_METHOD, COUNTRY: pvd.CONSTANT}
    wem.set_distributed_model(pv_before, dist, wem.build_distributed_model(pv_before, dist, methods=before_methods))
    areas = areas_by_country()[COUNTRY]
    assert len(areas) == 1, areas
    area = areas[0]
    cap_a = pv_area_capacity(pv_after, dist, COUNTRY, area, years=PV_YEARS, months=(12,), ac_equivalent=True)
    cap_b = pv_area_capacity(pv_before, dist, COUNTRY, area, years=PV_YEARS, months=(12,), ac_equivalent=True)
    ye = pvd.official_year_ends(official, AREA, official_tables.config_entries(config.PV_DISTRIBUTED_SERIES)[COUNTRY]["sources"])
    o = dict(zip(ye["Year"].astype(int), zip(ye["MW"], ye["Source"])))
    ec = pvd.official_year_ends(official, AREA, ["Energy-Charts"])
    ec = dict(zip(ec["Year"].astype(int), ec["MW"]))
    conv = pvd.to_ac(official_tables.config_entries(config.PV_DISTRIBUTED_SERIES)[COUNTRY]["rating"])
    rows = []
    for y in PV_YEARS:
        ra = cap_a[cap_a["Year"] == y].iloc[0]
        rb = cap_b[cap_b["Year"] == y].iloc[0]
        ov, osrc = o.get(y, (np.nan, ""))
        rows.append({"Year": y, "Utility before": rb["utility_mw"], "Utility after": ra["utility_mw"],
                     "Energy-Charts >= 1 MW (MWac)": ec.get(y, np.nan),
                     "GSE > 1 MW (MWp, check)": GSE_ABOVE_1MW_DC.get(y, np.nan),
                     "Distributed before": rb["distributed_mw"], "Distributed after": ra["distributed_mw"],
                     "Total before": rb["total_mw"], "Total after": ra["total_mw"],
                     "Official all PV (MWp)": ov, "Official source": osrc,
                     "Official all PV (MWac-eq)": ov * conv if np.isfinite(ov) else np.nan,
                     "Total after / official": ra["total_mw"] / (ov * conv) if np.isfinite(ov) and ov > 0 else np.nan,
                     "Total before / official": rb["total_mw"] / (ov * conv) if np.isfinite(ov) and ov > 0 else np.nan})
    years = pd.DataFrame(rows)
    _, u_a, s_a = area_2025(pv_after, dist, COUNTRY, area)
    _, u_b, s_b = area_2025(pv_before, dist, COUNTRY, area)
    fleet25 = {"U25 before": u_b, "U25 after": u_a, "Distributed 2025 before": u_b * (s_b - 1.0),
               "Distributed 2025 after": u_a * (s_a - 1.0), "Scale before": s_b, "Scale after": s_a,
               "GEM distributed MW": wem.distributed_2025_mw(dist, COUNTRY)}
    sc = prs.get_scaling(pv_after)
    rec = sc.countries.set_index("Country").loc[COUNTRY] if sc is not None else None
    fleet25["TZ case after"] = rec["Case"] if rec is not None else ""
    fleet25["Target regions"] = rec.get("Target regions", "") if rec is not None else ""

    # per region, December 2025, as built (utility rows in operation with their multiplier)
    p = pv_after[pv_after["Country/Area"] == COUNTRY]
    on = wind_fleet.in_operation(p, 2025, 12, wem.pv_statuses(COUNTRY))
    cap = pd.to_numeric(p["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    cap_ac = cap * prs.rating_factor(p["Capacity Rating"], prs.MWAC)
    mult = prs.multiplier(p, 2025, 12, sc)
    in25 = wind_fleet.in_pv_fleet_2025(p, wem.pv_statuses(COUNTRY))
    reg = regions.assign(p, COUNTRY)
    if prs.REGION_COL in p.columns:   # the scaling's own regions (carriers at a capital included)
        reg = p[prs.REGION_COL].where(p[prs.REGION_COL].notna(), reg)
    reg = reg.to_numpy(dtype=object)
    carrier = p[prs.ID_COL].astype(str).str.startswith(
        prs.CARRIER_PREFIX).to_numpy()
    terna = official[(official["Source"] == "Terna") & (official["Year"] == 2025)].set_index("Area")["Total (MW)"]
    rr = []
    for code, name in regions.REGIONS[COUNTRY].items():
        m = reg == code
        rr.append({"Region": code, "Name": name,
                   "GEM utility as built (MWac-eq)": float(cap_ac[m & on & ~carrier].sum()),
                   "Utility as built after (MWac-eq)": float((cap_ac * mult)[m & on].sum()),
                   "of which carriers (MWac-eq)": float((cap_ac * mult)[m & on & carrier].sum()),
                   "GEM utility 2025 fleet incl. undated (MWac-eq)": float(cap_ac[m & in25 & ~carrier].sum()),
                   "Terna all PV (MWp)": float(terna.get(code, np.nan))})
    return years, pd.DataFrame(rr), fleet25


def _before_after(before: pd.DataFrame, after: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    b = before.set_index("Region")[cols].add_suffix(" (step 6)")
    a = after.set_index("Region")[cols].add_suffix(" (6b)")
    t = b.join(a, how="outer").reset_index()
    t.insert(1, "Name", [regions.name(COUNTRY, c) for c in t["Region"]])
    order = [c for pair in zip(b.columns, a.columns) for c in pair]
    return t[["Region", "Name"] + order]


def _with_total(t: pd.DataFrame) -> pd.DataFrame:
    tot = {c: (t[c].sum() if c.endswith(")") and "multiplier" not in c else np.nan) for c in t.columns}
    tot.update({"Region": "IT", "Name": "Italy"})
    for c in t.columns:
        if "multiplier" in c:
            tot[c] = t[c].max()
    return pd.concat([t, pd.DataFrame([tot])], ignore_index=True)


def placement_tables(official: pd.DataFrame) -> dict:
    """Step 6b against step 6 (placement off): per region and year, the farm check and the undated rows."""
    import farm_placement as fp

    out = {}
    w6, _ = wem.load_wind_tracker(verbose=False, official=official, wind_placement={})
    w7, _ = wem.load_wind_tracker(verbose=False, official=official)
    years = range(2000, 2026)
    s6, s7 = wrs.placement_stats(w6, COUNTRY, years), wrs.placement_stats(w7, COUNTRY, years)
    cols = ["Real dated (MW)", "Real imputed (MW)", "Synthetic at farms (MW)", "Synthetic on grid (MW)",
            "Total onshore (MW)", "Largest multiplier"]
    out["wind_2025"] = _with_total(_before_after(s6[s6["Year"] == 2025], s7[s7["Year"] == 2025], cols))
    out["wind_years"] = s7
    d = s6.merge(s7, on=["Year", "Region"], suffixes=("_6", "_7"))
    out["wind_max_diff"] = float((d["Total onshore (MW)_6"] - d["Total onshore (MW)_7"]).abs().max())
    w_spec = fp.spec_from_config(COUNTRY, config.WIND_PLACEMENT[COUNTRY])
    out["wind_check"] = wrs.farm_check(w7, COUNTRY, years, w_spec.max_scale)
    out["wind_check_step6"] = wrs.farm_check(w6, COUNTRY, years, w_spec.max_scale)
    out["wind_imputed"] = wrs.get_reports(w7)[COUNTRY].imputed
    out["wind_rows"] = (int(wrs.estimate_mask(w6[w6["Country/Area"] == COUNTRY]).sum()),
                        int(wrs.estimate_mask(w7[w7["Country/Area"] == COUNTRY]).sum()))
    del w6, w7

    st = wem.pv_statuses(COUNTRY)
    pv6 = wem.load_pv_tracker(verbose=False, pv_placement={})
    pv7 = wem.load_pv_tracker(verbose=False)
    pyears = range(2010, 2026)
    p6, p7 = prs.placement_stats(pv6, COUNTRY, st, pyears), prs.placement_stats(pv7, COUNTRY, st, pyears)
    pcols = ["Real dated (MWac-eq)", "Real imputed (MWac-eq)", "Synthetic at farms (MWac-eq)", "Carriers (MWac-eq)",
             "Total (MWac-eq)", "Largest multiplier"]
    out["pv_2025"] = _with_total(_before_after(p6[p6["Year"] == 2025], p7[p7["Year"] == 2025], pcols))
    out["pv_years"] = p7
    d = p6.merge(p7, on=["Year", "Region"], suffixes=("_6", "_7"), how="outer").fillna(0.0)
    out["pv_max_diff"] = float((d["Total (MWac-eq)_6"] - d["Total (MWac-eq)_7"]).abs().max())
    p_spec = fp.spec_from_config(COUNTRY, config.PV_PLACEMENT[COUNTRY])
    out["pv_check"] = prs.farm_check(pv7, COUNTRY, st, p_spec.max_scale)
    out["pv_check_step6"] = prs.farm_check(pv6, COUNTRY, st, p_spec.max_scale)
    out["pv_imputed"] = prs.get_scaling(pv7).imputed
    for name, d_ in (("pv_rows_6", pv6), ("pv_rows_7", pv7)):
        p = d_[d_["Country/Area"] == COUNTRY]
        out[name] = (len(p), int(p[prs.ID_COL].astype(str).str.startswith(prs.CARRIER_PREFIX).sum()))
    u25 = []
    for d_ in (pv6, pv7):
        p = d_[d_["Country/Area"] == COUNTRY]
        in25 = wind_fleet.in_pv_fleet_2025(p, st) & prs._has_xy(p)
        cap = prs.capacity(p) * prs.rating_factor(p["Capacity Rating"], prs.MWAC)
        u25.append(float((cap * prs.multiplier_2025(p))[in25].sum()))
    out["pv_u25"] = tuple(u25)
    out["specs"] = (w_spec, p_spec)
    return out


def placement_report(pl: dict) -> list[str]:
    w_spec, p_spec = pl["specs"]
    wi, pi = pl["wind_imputed"], pl["pv_imputed"]
    w_ok, p_ok = wi["Imputed year"].notna(), pi["Imputed month"].notna()
    wy = wi.loc[w_ok, "Imputed year"].astype(int).value_counts().sort_index()
    py = pd.to_datetime(pi.loc[p_ok, "Imputed month"]).dt.year.value_counts().sort_index()
    wc, pc = pl["wind_check"], pl["pv_check"]
    lines = ["## Step 6b: estimated capacity on real farms", "",
             f"Before: step 6 (config.WIND_PLACEMENT and PV_PLACEMENT off). After: config (undated real farms first, "
             f"then at most max_scale = {w_spec.max_scale:g} (wind) / {p_spec.max_scale:g} (PV) times a farm's own "
             f"capacity, the rest on grid points of the region: wind by farm density, PV by WorldPop population; "
             f"{w_spec.grid_deg:g} degree cells, region by the nearest named farm row or capital).", "",
             f"- Totals per region and year, after minus before: wind max |difference| {pl['wind_max_diff']:.2e} MW "
             f"(31 December 2000-2025), PV {pl['pv_max_diff']:.2e} MWac-eq (December 2010-2025); PV 2025 fleet "
             f"{fmt(pl['pv_u25'][0])} → {fmt(pl['pv_u25'][1])} MWac-eq.",
             f"- Wind undated farms brought in: {int(w_ok.sum())} ({fmt(wi.loc[w_ok, 'MW'].sum())} MW); left out "
             f"{int((~w_ok).sum())} ({fmt(wi.loc[~w_ok, 'MW'].sum())} MW: "
             + ", ".join(f"{r['Project Name']} {fmt(r['MW'])} MW ({r['Region']})" for _, r in wi[~w_ok].iterrows())
             + "). Imputed years: " + ", ".join(f"{y} {n}" for y, n in wy.items()) + ".",
             f"- Utility PV undated rows brought in: {int(p_ok.sum())} ({fmt(pi.loc[p_ok, 'MW (target rating)'].sum())} "
             f"MWac-eq); left out {int((~p_ok).sum())} ({fmt(pi.loc[~p_ok, 'MW (target rating)'].sum())} MWac-eq). "
             "Imputed years: " + ", ".join(f"{y} {n}" for y, n in py.items()) + ".",
             f"- Estimate rows (wind): {pl['wind_rows'][0]} → {pl['wind_rows'][1]}; Italian PV rows (carriers): "
             f"{pl['pv_rows_6'][0]} ({pl['pv_rows_6'][1]}) → {pl['pv_rows_7'][0]} ({pl['pv_rows_7'][1]}).",
             f"- Per-farm check: wind {len(wc)} farms, {int((~wc['Within cap']).sum())} above the cap (step 6: "
             f"{int((~pl['wind_check_step6']['Within cap']).sum())} of {len(pl['wind_check_step6'])}); PV {len(pc)} rows, "
             f"{int((~pc['Within cap']).sum())} above the cap (step 6: {int((~pl['pv_check_step6']['Within cap']).sum())} "
             f"of {len(pl['pv_check_step6'])}).", "",
             "### Wind per region, 31 December 2025 (MW)", "",
             md_table(pl["wind_2025"], list(pl["wind_2025"].columns),
                      {c: 2 for c in pl["wind_2025"].columns if "multiplier" in c}), "",
             "### Utility PV per region, December 2025 (MWac-eq)", "",
             "Before, Carriers are step 6's capital and copy carriers; after, grid points. Synthetic at farms is what "
             "the multipliers add to the farms' own capacity.", "",
             md_table(pl["pv_2025"], list(pl["pv_2025"].columns),
                      {c: 2 for c in pl["pv_2025"].columns if "multiplier" in c}), ""]
    return lines


def report(wy, wr, rep, py, pr, f25, out: Path, pl: dict | None = None) -> str:
    lines = ["# Step 6 QA: Italy", "",
             "Before: GEM's wind alone; PV like for like after the TZ drop, distributed PV on the constant scale "
             "(step 5c). After: config (wind regional scaling, utility PV scaled to Energy-Charts' plants of "
             "1 MW and more, distributed PV = official residual of Terna's all-PV series in MWp/dc). MW at 31 December.",
             "", "## Wind, Italy, per year", "",
             md_table(wy, ["Year", "Onshore before", "Offshore before", "Added (estimate)", "Total after",
                           "Official total", "Official source", "Ratio before", "Ratio after",
                           "Energy-Charts (>= 1 MW)"], {"Ratio before": 3, "Ratio after": 3}), ""]
    last = wr[wr["Year"] == wr["Year"].max()]
    lines += [f"## Wind per region, {int(wr['Year'].max())}", "",
              md_table(last, ["Region", "Name", "Terna (on+offshore)", "Target onshore", "GEM onshore", "GEM offshore",
                              "GEM undated (no fleet)", "Added (estimate)", "Onshore after"], {}), "",
              f"Estimate rows: {rep.rows}; regional targets: {rep.regional}; onshore MW with no region: "
              f"{rep.region_mw_unassigned:.1f}.", "",
              "## PV, Italy, December (MWac-equivalent)", "",
              md_table(py, ["Year", "Utility before", "Utility after", "Energy-Charts >= 1 MW (MWac)",
                            "GSE > 1 MW (MWp, check)", "Distributed before", "Distributed after", "Total before",
                            "Total after", "Official all PV (MWac-eq)", "Official source", "Total before / official",
                            "Total after / official"], {"Total before / official": 3, "Total after / official": 3}),
              "", "## PV 2025 fleet (the _2025 series and the grid)", ""]
    lines += [f"- {k}: {fmt(v, 3) if isinstance(v, float) and k.startswith('Scale') else (fmt(v) if isinstance(v, float) else v)}"
              for k, v in f25.items()]
    lines += ["", "## Utility PV per region, December 2025", "",
              md_table(pr, ["Region", "Name", "GEM utility as built (MWac-eq)", "Utility as built after (MWac-eq)",
                            "GEM utility 2025 fleet incl. undated (MWac-eq)", "Terna all PV (MWp)"], {}), ""]
    if pl is not None:
        lines += placement_report(pl)
    text = "\n".join(lines) + "\n"
    (out / "it_qa.md").write_text(text, encoding="utf-8")
    return text


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("out_dir", type=Path)
    args = p.parse_args(argv)
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)
    wind_official = official_tables.read_wind()
    pv_official = wem.official_pv_table()
    log("wind")
    wy, wr, rep = wind_tables(wind_official)
    wy.to_csv(out / "it_wind_years.csv", index=False)
    wr.to_csv(out / "it_wind_regions.csv", index=False)
    log("pv")
    py, pr, f25 = pv_tables(pv_official)
    py.to_csv(out / "it_pv_years.csv", index=False)
    pr.to_csv(out / "it_pv_regions_2025.csv", index=False)
    log("placement (6b)")
    pl = placement_tables(wind_official)
    pl["wind_2025"].to_csv(out / "it_placement_wind_2025.csv", index=False)
    pl["pv_2025"].to_csv(out / "it_placement_pv_2025.csv", index=False)
    pl["wind_years"].to_csv(out / "it_placement_wind_years.csv", index=False)
    pl["pv_years"].to_csv(out / "it_placement_pv_years.csv", index=False)
    pl["wind_imputed"].to_csv(out / "it_imputed_wind.csv", index=False)
    pl["pv_imputed"].to_csv(out / "it_imputed_pv.csv", index=False)
    pl["wind_check"].to_csv(out / "it_farm_check_wind.csv", index=False)
    pl["pv_check"].to_csv(out / "it_farm_check_pv.csv", index=False)
    print(report(wy, wr, rep, py, pr, f25, out, pl))
    log("done")


if __name__ == "__main__":
    main()
