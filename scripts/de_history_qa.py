#!/usr/bin/env python3
"""Germany before MaStR: synthetic retired wind farms and the per-year distributed PV.

Reads the farm tables as the pipeline loads them (no weather data) and writes to OUTDIR:

    history_DE_gap.csv        per year: official onshore (source), MaStR onshore, gap G, the fit F,
                              synthetic MW in operation on 31 December (synthetic_history.py)
    history_DE_schedule.csv   MW built and removed per year
    history_DE_cohorts.csv    the cohorts (build year, removal year, MW) the rows hold
    history_DE_rows.csv       the synthetic rows (standard wind table)
    history_DE_wind.csv       2000-2025 onshore: MaStR alone, MaStR + synthetic, official, ratios
    history_DE_pv.csv         2000-2025 PV: utility, distributed as modelled before and after,
                              MaStR by date, utility + distributed against Energy-Charts
    history_DE_factor.csv     2015 and 2020 by month: modelled as-built PV capacity before and after,
                              and the implied factor ratio (capacity only)
    history_DE_qa.md          the summary

    python scripts/de_history_qa.py OUTDIR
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
import fleet_mastr as fm
import fleet_sources as fs
import synthetic_history as sh
import wind_fleet
import weather_energy_monthly as wem
from mastr_qa import _md_table, official_by_date, official_value

COUNTRY, AREA = "Germany", "Germany (DE)"
YEARS = list(range(2000, wind_fleet.FLEET_YEAR + 1))
TARGET_YEARS = range(2002, 2019)
TARGET = 0.02
FACTOR_YEARS = (2015, 2020)


def onshore_year_end(fleet: pd.DataFrame, years) -> pd.Series:
    de = fleet[fleet["Country/Area"] == COUNTRY]
    return sh.fleet_year_end(de, years, onshore=True)


def wind_table(alone: pd.DataFrame, with_synth: pd.DataFrame, official: pd.DataFrame) -> pd.DataFrame:
    a, s = onshore_year_end(alone, YEARS), onshore_year_end(with_synth, YEARS)
    off = sh.official_series(official, "DE", ("Energy-Charts", "AGEE-Stat"), "onshore")
    off = off.set_index("Year")
    t = pd.DataFrame({"Year": YEARS, "MaStR alone": a.to_numpy(), "MaStR + synthetic": s.to_numpy()})
    t["Synthetic"] = t["MaStR + synthetic"] - t["MaStR alone"]
    t["Official"] = t["Year"].map(off["Official (MW)"])
    t["Official source"] = t["Year"].map(off["Source"])
    t["Ratio alone"] = t["MaStR alone"] / t["Official"]
    t["Ratio with synthetic"] = t["MaStR + synthetic"] / t["Official"]
    t["Within ±2 %"] = np.where(t["Official"].notna(),
                                np.where((t["Ratio with synthetic"] - 1).abs() <= TARGET, "yes", "no"), "")
    return t


def pv_table(pv: pd.DataFrame, dist: pd.DataFrame, pv_off: pd.DataFrame) -> tuple[pd.DataFrame, float, float]:
    fleet, scale = wem.select_pv_fleet(pv, dist, COUNTRY, AREA)
    statuses = wem.pv_statuses(COUNTRY)
    cap = pd.to_numeric(fleet["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy()
    u25 = float(cap[wem.pv_fleet_2025_mask(fleet, COUNTRY)].sum())
    rows = []
    for y in YEARS:
        day = f"{y}-12-31"
        u_dec = float(cap[wind_fleet.in_operation(fleet, y, 12, statuses)].sum())   # as the calculator, December
        before = u_dec * (scale - 1.0)
        after = wem.asbuilt_pv_with_distributed(u_dec, u25, scale, wem.distributed_ratio(dist, COUNTRY, y, 12)) - u_dec
        by_date = wem.distributed_mw(dist, COUNTRY, y, day=day)
        u_day = float(cap[wind_fleet.operating_on(fleet, day, statuses)].sum())
        ec = official_value(pv_off, y, "Energy-Charts", "total")
        rows.append({"Year": y, "Utility (Dec)": u_dec, "Distributed before": before, "Distributed after": after,
                     "MaStR distributed by date (31 Dec)": by_date, "Utility (31 Dec)": u_day,
                     "Total before": u_dec + before, "Total after": u_dec + after, "Energy-Charts PV": ec,
                     "Ratio before": (u_dec + before) / ec if ec else np.nan,
                     "Ratio after": (u_dec + after) / ec if ec else np.nan})
    return pd.DataFrame(rows), scale, u25


def factor_table(pv: pd.DataFrame, dist: pd.DataFrame) -> pd.DataFrame:
    """Modelled as-built capacity per month before (utility x scale) and after (utility + the
    month's distributed MW); the factor is about actual / modelled energy, so with the same
    profile per MW it changes by before / after."""
    fleet, scale = wem.select_pv_fleet(pv, dist, COUNTRY, AREA)
    statuses = wem.pv_statuses(COUNTRY)
    cap = pd.to_numeric(fleet["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy()
    u25 = float(cap[wem.pv_fleet_2025_mask(fleet, COUNTRY)].sum())
    rows = []
    for y in FACTOR_YEARS:
        for m in range(1, 13):
            u = float(cap[wind_fleet.in_operation(fleet, y, m, statuses)].sum())
            before = u * scale
            after = wem.asbuilt_pv_with_distributed(u, u25, scale, wem.distributed_ratio(dist, COUNTRY, y, m))
            rows.append({"Year": y, "Month": m, "Utility": u, "Modelled before": before, "Modelled after": after,
                         "Factor after / before": before / after})
    return pd.DataFrame(rows)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out_dir", type=Path)
    args = parser.parse_args(argv)
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)

    official = official_tables.read_wind()
    spec = fm.history()
    mastr = fs.standardize(fm.load_wind(COUNTRY), fs.WIND, source="MaStR", numeric=True)
    synth, rep = sh.build_history(mastr, official, spec)
    s = rep.schedule

    # The fleets as the pipeline loads them: flag on (config) and off.
    with_synth, _ = wem.load_wind_tracker(verbose=False)
    alone, _ = wem.load_wind_tracker(verbose=False, history={})
    is_synth = with_synth["GEM phase ID"].astype(str).str.startswith(spec.id_prefix).to_numpy()
    in25 = wind_fleet.in_fleet_2025(with_synth)
    same_without = (len(alone) == int((~is_synth).sum())
                    and set(alone["GEM phase ID"]) == set(with_synth.loc[~is_synth, "GEM phase ID"]))
    modelled = {f"{y}-{m:02d}": int(wind_fleet.in_operation(with_synth[is_synth], y, m).sum())
                for y, m in ((2000, 6), (2005, 6), (2012, 6), (2018, 6), (2019, 12), (2025, 12))}

    gap = rep.gap.set_index("Year")
    gap["Fit"] = s.fit
    gap["Synthetic (31 Dec)"] = sh.in_operation_year_end(rep.pairs, gap.index)
    gap = gap.reset_index()
    gap.to_csv(out / "history_DE_gap.csv", index=False, lineterminator="\n")
    years = range(int(s.build.index.min()), spec.last_year + 1)
    sched = pd.DataFrame({"Year": list(years)})
    sched["Built (MW)"] = sched["Year"].map(s.build).fillna(0.0)
    sched["Removed (MW)"] = sched["Year"].map(s.removal).fillna(0.0)
    sched["Built, rows (MW)"] = sched["Year"].map(rep.pairs.groupby("build")["MW"].sum()).fillna(0.0)
    sched["Synthetic (31 Dec)"] = sh.in_operation_year_end(rep.pairs, sched["Year"]).to_numpy()
    sched.to_csv(out / "history_DE_schedule.csv", index=False, lineterminator="\n")
    rep.pairs.to_csv(out / "history_DE_cohorts.csv", index=False, lineterminator="\n")
    synth.to_csv(out / "history_DE_rows.csv", index=False, lineterminator="\n")

    wt = wind_table(alone, with_synth, official)
    wt.to_csv(out / "history_DE_wind.csv", index=False, lineterminator="\n")

    pv = wem.load_pv_tracker(verbose=False)
    dist = wem.load_distributed_pv_tracker(verbose=False)
    pv_off = official_by_date(official_tables.read_pv())
    pt, scale, u25 = pv_table(pv, dist, pv_off)
    pt.to_csv(out / "history_DE_pv.csv", index=False, lineterminator="\n")
    ft = factor_table(pv, dist)
    ft.to_csv(out / "history_DE_factor.csv", index=False, lineterminator="\n")
    fsum = ft.groupby("Year").agg(before=("Modelled before", "mean"), after=("Modelled after", "mean"))
    fsum["ratio"] = fsum["before"] / fsum["after"]

    target = wt[wt["Year"].isin(TARGET_YEARS)]
    alt = sh.schedule(rep.gap.set_index("Year")["Gap (MW)"], sh.build_weights(mastr), spec.last_year,
                      int(rep.gap.loc[rep.gap["Gap (MW)"].idxmax(), "Year"]))
    alt_ratio = ((alt.synthetic + rep.gap.set_index("Year")["Fleet (MW)"]) / rep.gap.set_index("Year")["Official (MW)"])
    off_gap = rep.offshore_gap

    lines = [
        "# Germany before MaStR: synthetic retired wind farms and per-year distributed PV", "",
        f"Written by `scripts/de_history_qa.py`. MaStR snapshot {fm.source_label(fm.snapshot_dir())}; official values "
        "`data/official_wind_capacity.csv` (Energy-Charts from 2002, AGEE-Stat (UBA) for 2000–2001) and "
        "`data/official_pv_capacity.csv`. No weather data.", "",
        "## A. Synthetic retired wind farms", "",
        "### Gap and fit", "",
        f"G = official onshore − MaStR onshore in operation on 31 December. Peak year (least squares over the official "
        f"years): **{s.peak_year}**, F(peak) = {float(s.fit.iloc[0]):,.0f} MW. Misfit per candidate peak (MW²): "
        + ", ".join(f"{k} {v:,.0f}" for k, v in s.sse.head(6).items()) + ", …", "",
        *_md_table(gap.rename(columns={"Official (MW)": "Official", "Fleet (MW)": "MaStR onshore", "Gap (MW)": "G"}),
                   {}), "",
        f"With the largest G as the peak ({int(rep.gap.loc[rep.gap['Gap (MW)'].idxmax(), 'Year'])}) instead, the "
        "build would follow MaStR's commissioning up to that year and the ratio would be "
        + ", ".join(f"{y} {alt_ratio[y]:.3f}" for y in (2000, 2002, 2005, 2008)) + ".", "",
        "Offshore: official − MaStR offshore = "
        + (f"{off_gap['Gap (MW)'].abs().max():.1f} MW at most over {len(off_gap)} years "
           f"({int(off_gap['Year'].min())}–{int(off_gap['Year'].max())})" if len(off_gap) else "no official values")
        + ": no offshore gap, no synthetic offshore farms.", "",
        "### Build and removal (MW per year)", "",
        "Built: F(peak) spread over the build years by MaStR's onshore capacity commissioned per year (all units, also "
        "those shut down since). Removed: F(y−1) − F(y), and all that is left in "
        f"{spec.last_year}. Rows: cohorts below {spec.quantum_mw / 2:g} MW joined to the cohort with the same removal "
        "year and the nearest build year.", "",
        *_md_table(sched, {"Built (MW)": 1, "Removed (MW)": 1, "Built, rows (MW)": 1}), "",
        "Cohorts (oldest removed first):", "",
        *_md_table(rep.pairs.astype({"build": str, "removal": str}).rename(
            columns={"build": "Build", "removal": "Removal"}), {"MW": 1}), "",
        "### Rows", "",
        f"- {len(synth)} rows, {synth['Capacity (MW)'].sum():,.1f} MW, in {synth['Project Name'].nunique()} of "
        f"{len(rep.cells)} cells of {spec.cell_deg}° (cells weighted by surviving MaStR onshore capacity commissioned "
        f"before {spec.location_before}; the cells with rows hold "
        f"{rep.cells.set_index('cell').loc[sorted(set(rep.allocation['cell'])), 'weight'].sum():.0%} of the weight). "
        f"Row size {synth['Capacity (MW)'].min():.1f}–{synth['Capacity (MW)'].max():.1f} MW.",
        f"- Hub height {synth['Hub height (m)'].min():.0f}–{synth['Hub height (m)'].max():.0f} m, rotor "
        f"{synth['Rotor diameter (m)'].min():.0f}–{synth['Rotor diameter (m)'].max():.0f} m (capacity-weighted MaStR "
        "means of the build year).",
        f"- In the loaded fleet: {int(is_synth.sum())} synthetic rows; in the 2025 fleet: {int((is_synth & in25).sum())} "
        f"(so none reaches the per-farm or grid outputs, which take the 2025 fleet only). Flag off "
        f"(`config.WIND_SYNTHETIC_HISTORY = {{'Germany': False}}`) gives the fleet without them: "
        f"{'yes' if same_without else 'NO'} (same rows and IDs).",
        "- Synthetic rows modelled per month (as-built): " + ", ".join(f"{k} {v}" for k, v in modelled.items()) + ".",
        "- Repowering: MaStR's unit table (EinheitenWind) has no repowering field (only the land use before "
        "construction, for 3 444 units, and InbetriebnahmedatumAmAktuellenStandort, for 9), so there is no alternative "
        "placement to compare.", "",
        "### A.6 Onshore per year (31 December)", "",
        f"Target: within ±{TARGET:.0%} for {TARGET_YEARS.start}–{TARGET_YEARS.stop - 1}: "
        f"{int((target['Within ±2 %'] == 'yes').sum())} of {len(target)} years; largest deviation "
        f"{(target['Ratio with synthetic'] - 1).abs().max():.2%} ({int(target.loc[(target['Ratio with synthetic'] - 1).abs().idxmax(), 'Year'])}).", "",
        *_md_table(wt, {"Ratio alone": 3, "Ratio with synthetic": 3}), "",
        "## B. Per-year distributed PV", "",
        f"Germany's distributed table is MaStR's (dated). Scale from the 2025 fleet: {scale:.3f} (utility 2025 fleet "
        f"{u25:,.0f} MWp). Before: distributed = utility × (scale − 1). After: the MaStR distributed units in operation "
        "in December of the year (as the as-built series in that month). Utility: the as-built fleet in December.", "",
        "### B.4 PV per year", "",
        *_md_table(pt, {"Ratio before": 3, "Ratio after": 3}), "",
        "### Calibration factor", "",
        "The PV factor is computed from the as-built series including distributed PV "
        "(`PVCalculator.country_timeseries`: `_factor_from_asbuilt(mw_asbuilt_agg, ...)`), so it changes. It is about "
        "actual / modelled energy; with the same profile per MW, the factor changes by modelled before / after. "
        "Mean over the months:", "",
        *[f"- {y}: modelled as-built capacity {r['before']:,.0f} → {r['after']:,.0f} MW; factor × {r['ratio']:.3f} "
          f"({100 * (r['ratio'] - 1):+.1f} %)." for y, r in fsum.iterrows()], "",
        "The profile per MW also changes: before, distributed PV followed the as-built utility fleet's output per MW; "
        "after, it follows the 2025 distributed series (the 2025 utility fleet's output per MW). That part needs a run "
        "with weather and is not included.", "",
    ]
    (out / "history_DE_qa.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
