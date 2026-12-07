#!/usr/bin/env python3
"""Germany from the Marktstammdatenregister: unit, phase, PV-split and yearly checks.

Reads the configured MaStR snapshot (fleet_mastr.py) and GEM, no weather data, and writes to
OUTDIR:

    mastr_DE_units.csv        wind and PV units by status class, kept or dropped (reason), MW
    mastr_DE_phases.csv       wind phase-size distribution (turbines per phase, MW per phase)
    mastr_DE_years.csv        Germany per year 2000-2025 (31 December): MaStR and GEM fleet (wind
                              onshore/offshore, PV utility and distributed), official values, ratios
    mastr_DE_qa.md            the summary: unit counts, temporary shutdowns, phases versus GEM rows,
                              runtime factor, coarser grouping, PV split, the year table and the
                              years before 2019

    python scripts/mastr_qa.py OUTDIR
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
import wind_fleet
import weather_energy_monthly as wem

COUNTRY = "Germany"
YEARS = list(range(2000, wind_fleet.FLEET_YEAR + 1))
CHECK_YEARS = (2000, 2005, 2010, 2015, 2019)
COARSE_CELL_DEG = 0.05   # about the CERRA grid spacing (5.5 km)


def _fmt(v, digits=0) -> str:
    if v is None or (isinstance(v, (float, np.floating)) and not np.isfinite(v)):
        return ""
    return f"{v:,.{digits}f}".replace(",", " ")


def _md_table(df: pd.DataFrame, digits: dict | None = None) -> list[str]:
    digits = digits or {}
    lines = ["| " + " | ".join(str(c) for c in df.columns) + " |",
             "|" + "|".join("---:" if pd.api.types.is_numeric_dtype(df[c]) else "---" for c in df.columns) + "|"]
    for _, r in df.iterrows():
        cells = []
        for c in df.columns:
            v = r[c]
            if c == "Year":
                cells.append(str(int(v)))
                continue
            cells.append(_fmt(float(v), digits.get(c, 0)) if isinstance(v, (int, float, np.integer, np.floating))
                         and not isinstance(v, bool) else ("" if v is None or (isinstance(v, float) and np.isnan(v)) else str(v)))
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def mw_on(df: pd.DataFrame, day: str, operating=("operating",)) -> np.ndarray:
    return wind_fleet.operating_on(df, day, operating)


def _offshore(df: pd.DataFrame) -> np.ndarray:
    return df["Installation Type"].astype(str).str.lower().str.contains("offshore", regex=False).to_numpy()


# ------------------------------------------------------------------------------------ units

def unit_table(report: pd.DataFrame, kind: str) -> pd.DataFrame:
    r = report.assign(kept=report["reason"].isna(), reason=report["reason"].fillna("kept"))
    t = r.groupby(["cls", "reason"]).agg(Units=("mw", "size"), MW=("mw", lambda s: s.fillna(0).sum())).reset_index()
    t.insert(0, "Kind", kind)
    return t.rename(columns={"cls": "Status class", "reason": "Kept or reason"})


def temporary_lines(report: pd.DataFrame) -> list[str]:
    tmp = report[report["cls"] == fm.TEMPORARY]
    ended = report["end_kind"] == fm.TEMPORARY
    ignored = report["temp_mw_ignored"] & report["reason"].isna()
    past = (report["cls"] == fm.OPERATING) & report["temp_mw_ignored"] & report["reason"].isna()
    return [
        f"- Units temporarily shut down now: {len(tmp):,} ({tmp['mw'].sum():,.1f} MW).",
        f"- Of these ended at the start of the shutdown (status mothballed, End date = day before "
        f"DatumBeginnVoruebergehendeStilllegung): {int((ended & report['reason'].isna()).sum()):,} "
        f"({report.loc[ended & report['reason'].isna(), 'mw'].sum():,.1f} MW); by year of the end: "
        + ", ".join(f"{int(y)} {mw:,.0f} MW" for y, mw in report[ended & report['reason'].isna()]
                    .groupby(report['end'].dt.year)['mw'].sum().items()) + ".",
        f"- Counted as operating although temporarily shut down now (no shutdown date): "
        f"{int((ignored & (report['cls'] == fm.TEMPORARY)).sum()):,} "
        f"({report.loc[ignored & (report['cls'] == fm.TEMPORARY), 'mw'].sum():,.1f} MW).",
        f"- In operation now after a past temporary shutdown (gap not modelled): {int(past.sum()):,} "
        f"({report.loc[past, 'mw'].sum():,.1f} MW).",
    ]


# ------------------------------------------------------------------------------------ phases

def phase_distribution(phases: pd.DataFrame) -> pd.DataFrame:
    bins = [0, 1, 2, 5, 10, 20, 50, 10_000]
    labels = ["1", "2", "3-5", "6-10", "11-20", "21-50", ">50"]
    n = pd.cut(phases["Number of turbines"], bins, labels=labels)
    t = phases.groupby(n, observed=False).agg(Phases=("Capacity (MW)", "size"), MW=("Capacity (MW)", "sum"))
    t = t.reset_index().rename(columns={"Number of turbines": "Turbines per phase"})
    t["Share of phases (%)"] = 100 * t["Phases"] / t["Phases"].sum()
    t["Share of MW (%)"] = 100 * t["MW"] / t["MW"].sum()
    return t


def coarse_grouping(units: pd.DataFrame, cell_deg: float = COARSE_CELL_DEG) -> dict:
    """A coarser grouping: grid cell of cell_deg, commissioning year, end and on/offshore (no
    Lokation, maker or type). Returns phase count and the capacity-weighted distance (km) of
    units from their phase's centre, also for the fine phases."""
    u = units.copy()
    cell = (np.floor(u["lat"] / cell_deg).astype(int).astype(str) + "_"
            + np.floor(u["lon"] / cell_deg).astype(int).astype(str))
    key = (cell + "|" + u["start"].dt.year.astype(str) + "|" + u["end"].dt.strftime("%Y-%m-%d").fillna("-") + "|"
           + u["end_kind"].fillna("-").astype(str) + "|" + u["offshore"].astype(str))

    def displacement(groups: pd.Series) -> float:
        w = u["mw"]
        clat = (u["lat"] * w).groupby(groups).transform("sum") / w.groupby(groups).transform("sum")
        clon = (u["lon"] * w).groupby(groups).transform("sum") / w.groupby(groups).transform("sum")
        dx = np.deg2rad(u["lon"] - clon) * fm.EARTH_KM * np.cos(np.deg2rad(u["lat"]))
        dy = np.deg2rad(u["lat"] - clat) * fm.EARTH_KM
        return float(np.average(np.hypot(dx, dy), weights=w))

    in25 = wind_fleet.operating_on(pd.DataFrame({
        "Status": np.where(u["end_kind"].isna(), "operating", "retired"),
        "Start date": u["start"], "End date": u["end"]}), "2025-12-31")
    return {
        "fine_phases": int(u["phase"].nunique()),
        "coarse_phases": int(key.nunique()),
        "coarse_phases_2025": int(key[in25].nunique()),
        "fine_km": displacement(u["phase"]),
        "coarse_km": displacement(key),
    }


def modelled_rows(df: pd.DataFrame, year: int, month: int, pv_statuses=None) -> np.ndarray:
    """Rows the calculators model in a month: the as-built fleet or the fixed 2025 fleet."""
    if pv_statuses is None:
        return wind_fleet.in_operation(df, year, month) | wind_fleet.in_fleet_2025(df)
    return wind_fleet.in_operation(df, year, month, pv_statuses) | wind_fleet.in_pv_fleet_2025(df, pv_statuses)


# ------------------------------------------------------------------------------------ years

def official_by_date(official: pd.DataFrame) -> pd.DataFrame:
    o = official[official["Area"] == "DE"].copy()
    o["Fleet date"] = o["As of"].map(wind_fleet.fleet_date)
    o["Year end"] = o["Fleet date"].dt.year
    o = o[(o["Fleet date"].dt.month == 12) & (o["Fleet date"].dt.day == 31)]
    return o


def official_value(o: pd.DataFrame, year: int, source_prefix: str, component: str) -> float:
    r = o[(o["Year end"] == year) & o["Source"].str.startswith(source_prefix)]
    if r.empty:
        return np.nan
    r = r.iloc[0]
    vals = {"onshore": r["Onshore (MW)"], "offshore": r["Offshore (MW)"], "total": r["Total (MW)"]}
    if component == "total" and not np.isfinite(vals["total"]) and np.isfinite(vals["onshore"]) and np.isfinite(vals["offshore"]):
        return float(vals["onshore"] + vals["offshore"])
    return float(vals[component]) if np.isfinite(vals[component]) else np.nan


def year_table(wind_new, wind_gem, pv_new, pv_gem, dist_new, scale_new, scale_gem, wind_off, pv_off,
               wind_units_all) -> pd.DataFrame:
    rows = []
    de_new = wind_new[wind_new["Country/Area"] == COUNTRY]
    de_gem = wind_gem[wind_gem["Country/Area"] == COUNTRY]
    off_new, off_gem = _offshore(de_new), _offshore(de_gem)
    cap_new = pd.to_numeric(de_new["Capacity (MW)"], errors="coerce").to_numpy()
    cap_gem = pd.to_numeric(de_gem["Capacity (MW)"], errors="coerce").to_numpy()
    pvs = wem.pv_statuses(COUNTRY)
    pn = pv_new[(pv_new["Country/Area"] == COUNTRY)]
    pg = pv_gem[(pv_gem["Country/Area"] == COUNTRY)
                & pd.to_numeric(pv_gem["Latitude"], errors="coerce").notna()
                & pd.to_numeric(pv_gem["Longitude"], errors="coerce").notna()]
    dn = dist_new[dist_new["Country/Area"] == COUNTRY]
    # Every wind unit with a commissioning date, also those the loader drops (no coordinates,
    # no capacity): the register's own total.
    wa = wind_units_all
    wa_tab = pd.DataFrame({"Status": np.where(wa["end"].notna(), "retired", "operating"),
                           "Start date": wa["start"], "End date": wa["end"]})
    wa_mw = wa["mw"].fillna(0.0).to_numpy()
    for y in YEARS:
        day = f"{y}-12-31"
        a, g = mw_on(de_new, day), mw_on(de_gem, day)
        row = {
            "Year": y,
            "MaStR onshore": cap_new[a & ~off_new].sum(), "MaStR offshore": cap_new[a & off_new].sum(),
            "MaStR wind": cap_new[a].sum(),
            "MaStR all units": wa_mw[mw_on(wa_tab, day)].sum(),
            "GEM onshore": cap_gem[g & ~off_gem].sum(), "GEM offshore": cap_gem[g & off_gem].sum(),
            "GEM wind": cap_gem[g].sum(),
        }
        for label, prefix in (("EC", "Energy-Charts"), ("ENTSO-E", "ENTSO-E"), ("BNetzA", "BNetzA")):
            for comp in ("onshore", "offshore", "total"):
                row[f"{label} {comp}"] = official_value(wind_off, y, prefix, comp)
        ref = row["EC total"] if np.isfinite(row["EC total"]) else row["ENTSO-E total"]
        if y == wind_fleet.FLEET_YEAR and np.isfinite(row["BNetzA onshore"]):
            ref = row["BNetzA onshore"] + row["BNetzA offshore"]
        row["Official wind (ref)"] = ref
        row["Ratio MaStR"] = row["MaStR wind"] / ref if ref else np.nan
        row["Ratio GEM"] = row["GEM wind"] / ref if ref else np.nan
        # PV (MWp): utility plants, distributed by date, as modelled (utility x the 2025 scale)
        un = pd.to_numeric(pn["Capacity (MW)"], errors="coerce").to_numpy()[mw_on(pn, day, pvs)].sum()
        dd = pd.to_numeric(dn["Capacity (MW)"], errors="coerce").to_numpy()[mw_on(dn, day, pvs)].sum()
        ug = pd.to_numeric(pg["Capacity (MW)"], errors="coerce").to_numpy()[mw_on(pg, day, pvs)].sum()
        row.update({
            "MaStR PV utility": un, "MaStR PV distributed": dd, "MaStR PV total": un + dd,
            # The as-built series: utility + distributed in operation (dated MaStR table);
            # before: utility x the 2025 scale.
            "MaStR PV as modelled": un + dd,
            "MaStR PV utility x 2025 scale": un * scale_new,
            "GEM PV utility": ug, "GEM PV as modelled": ug * scale_gem,
            "EC PV": official_value(pv_off, y, "Energy-Charts", "total"),
            "ENTSO-E PV": official_value(pv_off, y, "ENTSO-E", "total"),
        })
        pref = row["EC PV"] if np.isfinite(row["EC PV"]) else row["ENTSO-E PV"]
        row["Ratio MaStR PV total"] = row["MaStR PV total"] / pref if pref else np.nan
        row["Ratio MaStR PV as modelled"] = row["MaStR PV as modelled"] / pref if pref else np.nan
        row["Ratio GEM PV as modelled"] = row["GEM PV as modelled"] / pref if pref else np.nan
        rows.append(row)
    return pd.DataFrame(rows)


# ------------------------------------------------------------------------------------ areas

def _km(lat1, lon1, lat2, lon2) -> np.ndarray:
    """Great-circle distance (km) between every point 1 (rows) and point 2 (columns)."""
    p1, l1 = np.deg2rad(np.asarray(lat1, float))[:, None], np.deg2rad(np.asarray(lon1, float))[:, None]
    p2, l2 = np.deg2rad(np.asarray(lat2, float))[None, :], np.deg2rad(np.asarray(lon2, float))[None, :]
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin((l2 - l1) / 2) ** 2
    return 2 * fm.EARTH_KM * np.arcsin(np.sqrt(a))


def area_lines(df: pd.DataFrame, kind: str, location_cols: list[str], near_km: float = 2.0) -> list[str]:
    """Germany is one area; Luxembourg is its own. Every German row must get area Germany (DE)
    only, and no MaStR row may sit on a Luxembourg farm of GEM."""
    area = wem.area_labels(df, location_cols)
    de = (df["Country/Area"] == COUNTRY).to_numpy()
    lu = (df["Country/Area"] == "Luxembourg").to_numpy()
    cap = pd.to_numeric(df["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy()
    labels = sorted(set(area[de].dropna()))
    lat = pd.to_numeric(df["Latitude"], errors="coerce").to_numpy()
    lon = pd.to_numeric(df["Longitude"], errors="coerce").to_numpy()
    ok_de = de & np.isfinite(lat) & np.isfinite(lon)
    ok_lu = lu & np.isfinite(lat) & np.isfinite(lon)
    close = []
    if ok_lu.any() and ok_de.any():
        d = _km(lat[ok_lu], lon[ok_lu], lat[ok_de], lon[ok_de])
        lu_rows, de_rows = df[ok_lu], df[ok_de]
        for i, j in zip(*np.nonzero(d < near_km)):
            close.append(f"{lu_rows['Project Name'].iloc[i]} (LU, {cap[ok_lu][i]:.1f} MW) – "
                         f"{de_rows['Project Name'].iloc[j]} ({de_rows['GEM phase ID'].iloc[j]}, {cap[ok_de][j]:.1f} MW), "
                         f"{d[i, j]:.2f} km")
    return [
        f"- {kind}: {int(de.sum()):,} German rows ({cap[de].sum():,.1f} MW), area labels {labels}, without an area "
        f"{int(area[de].isna().sum())}; German rows from MaStR: {int(df.loc[de, 'GEM phase ID'].astype(str).str.startswith(fm.ID_PREFIX).sum()):,}, "
        f"from GEM: {int((~df.loc[de, 'GEM phase ID'].astype(str).str.startswith(fm.ID_PREFIX)).sum()):,}. "
        f"Luxembourg rows (GEM): {int(lu.sum())} ({cap[lu].sum():,.1f} MW), area {sorted(set(area[lu].dropna()))}. "
        f"German rows within {near_km:g} km of a Luxembourg row: {len(close)}"
        + (": " + "; ".join(close[:10]) if close else "."),
    ]


# ------------------------------------------------------------------------------------ main

def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out_dir", type=Path)
    args = parser.parse_args(argv)
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)

    snap = fm.snapshot_dir()
    meta = fm.snapshot_meta(snap)
    label = fm.source_label(snap)

    # Wind units and phases
    phases, wreport = fm._wind(str(snap))
    wunits, _ = fm.wind_units(fm.read_wind_units(snap))
    wunits["phase"] = wreport.loc[wunits.index, "phase_id"]
    # PV units
    punits, preport = fm.pv_units(snap)
    plants, dist = fm._pv(str(snap))[:2]

    # Fleets: with MaStR (config) and GEM only
    # MaStR alone: the synthetic retired farms before 2019 are checked by scripts/de_history_qa.py.
    wind_new, _ = wem.load_wind_tracker(verbose=False, history={})
    wind_gem, _ = wem.load_wind_tracker(verbose=False, sources={})
    pv_new = wem.load_pv_tracker(verbose=False)
    pv_gem = wem.load_pv_tracker(verbose=False, sources={})
    dist_new = wem.load_distributed_pv_tracker(verbose=False)
    dist_gem = wem.load_distributed_pv_tracker(verbose=False, sources={})
    _, scale_new = wem.select_pv_fleet(pv_new, dist_new, COUNTRY, "Germany (DE)")
    _, scale_gem = wem.select_pv_fleet(pv_gem, dist_gem, COUNTRY, "Germany (DE)")

    units_tab = pd.concat([unit_table(wreport, "wind"), unit_table(preport, "pv")], ignore_index=True)
    units_tab.to_csv(out / "mastr_DE_units.csv", index=False, lineterminator="\n")
    dist_tab = phase_distribution(phases)
    dist_tab.to_csv(out / "mastr_DE_phases.csv", index=False, lineterminator="\n")

    wind_off = official_by_date(official_tables.read_wind())
    pv_off = official_by_date(official_tables.read_pv())
    dated = wreport[wreport["start"].notna() & wreport["cls"].isin([fm.OPERATING, fm.FINAL, fm.TEMPORARY])]
    years = year_table(wind_new, wind_gem, pv_new, pv_gem, dist_new, scale_new, scale_gem, wind_off, pv_off, dated)
    years.to_csv(out / "mastr_DE_years.csv", index=False, lineterminator="\n")

    # Phases vs GEM rows, runtime
    gem_de = wind_gem[wind_gem["Country/Area"] == COUNTRY]
    new_de = wind_new[wind_new["Country/Area"] == COUNTRY]
    runtime = []
    for y, m in ((2025, 12), (2015, 6), (2005, 6)):
        r_new, r_gem = modelled_rows(wind_new, y, m), modelled_rows(wind_gem, y, m)
        de_n = r_new[(wind_new["Country/Area"] == COUNTRY).to_numpy()].sum()
        de_g = r_gem[(wind_gem["Country/Area"] == COUNTRY).to_numpy()].sum()
        runtime.append({"Month": f"{y}-{m:02d}", "Germany rows GEM": int(de_g), "Germany rows MaStR": int(de_n),
                        "All rows GEM": int(r_gem.sum()), "All rows MaStR": int(r_new.sum()),
                        "Wind loop factor": r_new.sum() / r_gem.sum()})
    runtime = pd.DataFrame(runtime)
    pv_rt = []
    for y, m in ((2025, 6), (2015, 6)):
        n_new = sum(int(modelled_rows(pv_new[pv_new["Country/Area"] == c], y, m, wem.pv_statuses(c)).sum())
                    for c in set(wem.countries_tracker) if wem.pv_statuses(c))
        n_gem = sum(int(modelled_rows(pv_gem[pv_gem["Country/Area"] == c], y, m, wem.pv_statuses(c)).sum())
                    for c in set(wem.countries_tracker) if wem.pv_statuses(c))
        de_new = int(modelled_rows(pv_new[pv_new["Country/Area"] == COUNTRY], y, m, wem.pv_statuses(COUNTRY)).sum())
        de_gem = int(modelled_rows(pv_gem[pv_gem["Country/Area"] == COUNTRY], y, m, wem.pv_statuses(COUNTRY)).sum())
        pv_rt.append({"Month": f"{y}-{m:02d}", "Germany rows GEM": de_gem, "Germany rows MaStR": de_new,
                      "All rows GEM": n_gem, "All rows MaStR": n_new, "PV loop factor": n_new / n_gem})
    pv_rt = pd.DataFrame(pv_rt)
    coarse = coarse_grouping(wunits)

    # PV split, end of 2025
    d25 = "2025-12-31"
    pvs = wem.pv_statuses(COUNTRY)
    pu = punits.copy()
    pu_tab = pd.DataFrame({"Status": np.where(pu["end_kind"].isna(), "operating", "retired"),
                           "Start date": pu["start"], "End date": pu["end"]})
    on25 = wind_fleet.operating_on(pu_tab, d25)
    util = pu["plant"].notna()
    unit_level = pu["ground"] & pu["has_xy"] & (pu["mw"] >= fm.PV_UTILITY_THRESHOLD_MW)
    lage25 = pu[on25].groupby(pu["lage"].replace("", "(missing)"))[["mw", "mw_ac"]].sum()
    lage25["units"] = pu[on25].groupby(pu["lage"].replace("", "(missing)")).size()
    gem_pv_de = pv_gem[(pv_gem["Country/Area"] == COUNTRY)
                       & pd.to_numeric(pv_gem["Latitude"], errors="coerce").notna()
                       & pd.to_numeric(pv_gem["Longitude"], errors="coerce").notna()]
    pv_split = {
        "utility_mwp": pu.loc[on25 & util, "mw"].sum(), "utility_mwac": pu.loc[on25 & util, "mw_ac"].sum(),
        "dist_mwp": pu.loc[on25 & ~util, "mw"].sum(), "dist_mwac": pu.loc[on25 & ~util, "mw_ac"].sum(),
        "unit_level_mwp": pu.loc[on25 & unit_level, "mw"].sum(),
        "ground_small_mwp": pu.loc[on25 & pu["ground"] & ~util, "mw"].sum(),
        "no_xy_mwp": pu.loc[on25 & ~pu["has_xy"], "mw"].sum(),
        "plants_2025": int(wind_fleet.operating_on(plants, d25, pvs).sum()), "plants_all": len(plants),
        "gem_utility": pd.to_numeric(gem_pv_de["Capacity (MW)"], errors="coerce").to_numpy()[
            wind_fleet.in_pv_fleet_2025(gem_pv_de, pvs)].sum(),
        "gem_dist": pd.to_numeric(dist_gem.loc[dist_gem["Country/Area"] == COUNTRY, "Capacity (MW)"], errors="coerce").sum(),
        "scale_new": scale_new, "scale_gem": scale_gem,
    }

    lines = [
        f"# Germany from MaStR ({label})", "",
        f"Snapshot `{snap}`; export `{meta['export_file']}` (schema {meta['schema_version']}, {meta['bytes']:,} bytes, "
        f"sha256 `{meta['sha256']}`). {fm.ATTRIBUTION}.", "",
        "## Wind units", "",
        *_md_table(units_tab[units_tab["Kind"] == "wind"].drop(columns="Kind"), {"MW": 1}), "",
        "### Temporary shutdowns", "", *temporary_lines(wreport), "",
        "## Wind phases", "",
        f"- MaStR phases: {len(phases):,} ({phases['Capacity (MW)'].sum():,.1f} MW, all statuses with a start); "
        f"in operation on 31 December 2025: {int(mw_on(new_de, d25).sum()):,} "
        f"({pd.to_numeric(new_de['Capacity (MW)']).to_numpy()[mw_on(new_de, d25)].sum():,.1f} MW).",
        f"- GEM German rows: {len(gem_de):,} (all statuses), in operation on 31 December 2025: "
        f"{int(mw_on(gem_de, d25).sum()):,} "
        f"({pd.to_numeric(gem_de['Capacity (MW)']).to_numpy()[mw_on(gem_de, d25)].sum():,.1f} MW).",
        f"- Groups split for spanning more than {fm.MAX_SPAN_KM:g} km: see the turbine counts below; "
        f"phases from a Lokation: {int(phases['MaStR Lokation'].notna().sum()):,}, without: "
        f"{int(phases['MaStR Lokation'].isna().sum()):,}.", "",
        *_md_table(dist_tab, {"MW": 0, "Share of phases (%)": 1, "Share of MW (%)": 1}), "",
        "### Rows modelled per month (WindCalculator loop: one estimate_wind_power call per row)", "",
        *_md_table(runtime, {"Wind loop factor": 2}), "",
        "### PV rows modelled per month (PVCalculator: one estimate_power_final call per row)", "",
        *_md_table(pv_rt, {"PV loop factor": 2}), "",
        "### A coarser wind grouping (not adopted)", "",
        f"Grid cell of {COARSE_CELL_DEG}° (about the CERRA spacing), commissioning year, end and on/offshore, without "
        f"Lokation, maker and type: {coarse['coarse_phases']:,} phases ({coarse['coarse_phases_2025']:,} in the 2025 "
        f"fleet) instead of {coarse['fine_phases']:,}. Capacity-weighted distance of a turbine from its phase centre: "
        f"{coarse['coarse_km']:.2f} km (fine grouping {coarse['fine_km']:.2f} km). The power model uses only "
        "position, capacity, commissioning year and on/offshore, so the error is the position shift within a cell.", "",
        "## PV split, 31 December 2025", "",
        f"- Utility (ground-mounted plants ≥ {fm.PV_UTILITY_THRESHOLD_MW:g} MWp): {pv_split['utility_mwp']:,.0f} MWp / "
        f"{pv_split['utility_mwac']:,.0f} MWac in {pv_split['plants_2025']:,} plants ({pv_split['plants_all']:,} plants with all ends).",
        f"- Distributed (all other units): {pv_split['dist_mwp']:,.0f} MWp / {pv_split['dist_mwac']:,.0f} MWac; of which "
        f"ground-mounted plants below the threshold {pv_split['ground_small_mwp']:,.0f} MWp and units without "
        f"coordinates {pv_split['no_xy_mwp']:,.0f} MWp.",
        f"- Total: {pv_split['utility_mwp'] + pv_split['dist_mwp']:,.0f} MWp / "
        f"{pv_split['utility_mwac'] + pv_split['dist_mwac']:,.0f} MWac.",
        f"- With the threshold on single units instead of plants: {pv_split['unit_level_mwp']:,.0f} MWp utility.",
        f"- GEM: utility {pv_split['gem_utility']:,.0f} MW (2025 fleet), distributed {pv_split['gem_dist']:,.0f} MWac; "
        f"distributed scale GEM {pv_split['scale_gem']:.3f}, MaStR {pv_split['scale_new']:.3f}.", "",
        "By location type (Lage), units in operation on 31 December 2025:", "",
        *_md_table(lage25.reset_index().rename(columns={"lage": "Lage", "mw": "MWp", "mw_ac": "MWac", "units": "Units"}),
                   {"MWp": 0, "MWac": 0}), "",
        "## Germany per year (31 December)", "",
        "Wind MW. EC = Energy-Charts, ENTSO-E = ENTSO-E NGC (1 January of the next year read as 31 December), "
        "BNetzA = BNetzA onshore + WindGuard offshore. Ratio = fleet / reference (BNetzA in 2025, else Energy-Charts, "
        "else ENTSO-E). MaStR all units: every unit with a commissioning date, also those without coordinates or capacity.", "",
        *_md_table(years[["Year", "MaStR onshore", "MaStR offshore", "MaStR wind", "MaStR all units", "GEM onshore",
                          "GEM offshore", "GEM wind", "EC total", "ENTSO-E total", "Official wind (ref)",
                          "Ratio MaStR", "Ratio GEM"]], {"Ratio MaStR": 2, "Ratio GEM": 2}), "",
        "PV MW (MaStR MWp; GEM mostly MWp, distributed MWac). As modelled = utility + distributed by MaStR dates "
        "(the as-built series since the per-month distributed PV; equal to the total); utility × 2025 scale = the "
        "method before (distributed PV growing with the utility fleet).", "",
        *_md_table(years[["Year", "MaStR PV utility", "MaStR PV distributed", "MaStR PV total",
                          "MaStR PV utility x 2025 scale", "MaStR PV as modelled",
                          "GEM PV utility", "GEM PV as modelled", "EC PV", "ENTSO-E PV", "Ratio MaStR PV total",
                          "Ratio MaStR PV as modelled", "Ratio GEM PV as modelled"]],
                   {"Ratio MaStR PV total": 2, "Ratio MaStR PV as modelled": 2, "Ratio GEM PV as modelled": 2}), "",
        "## Areas: Germany and Luxembourg", "",
        "The pipeline compares Germany with ENTSO-E area 10Y1001A1001A83F (the German control area, not the "
        "DE-LU bidding zone) and Luxembourg with 10YLU-CEGEDEL-NQ (functions.get_area_code_mapping). MaStR lists "
        "units in Germany only; GEM's Luxembourg rows stay.", "",
        *area_lines(wind_new, "Wind", wem.LOCATION_COLS_WIND),
        *area_lines(pv_new, "PV", wem.LOCATION_COLS_PV), "",
        "## Years before 2019", "",
        "MaStR started in 2019; turbines shut down before then need not be registered. Shortfall = reference − MaStR wind.", "",
    ]
    for y in CHECK_YEARS:
        r = years[years["Year"] == y].iloc[0]
        ref = r["Official wind (ref)"]
        if np.isfinite(ref) and ref > 0:
            lines.append(f"- {y}: MaStR {r['MaStR wind']:,.0f} MW, reference {ref:,.0f} MW: shortfall "
                         f"{ref - r['MaStR wind']:,.0f} MW ({100 * (1 - r['MaStR wind'] / ref):.1f} %).")
        else:
            lines.append(f"- {y}: MaStR {r['MaStR wind']:,.0f} MW; no official value in the table.")
    (out / "mastr_DE_qa.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
