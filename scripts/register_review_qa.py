#!/usr/bin/env python3
"""Review of a national register source against GEM and the official totals (UK, SE, DK, NO).

For one country: the fleet before (GEM, with the correction and exclusion lists; the country's
entry removed from config.WIND_FLEET_SOURCES / PV_FLEET_SOURCES) and after (the country's
register source), in operation on 31 December of 2000-2025, onshore and offshore, against the
preferred official value of each year (national, then Energy-Charts, then ENTSO-E; as
fleet_totals_qa.py), and the country's own checks:

  UK  REPD statuses, phases vs GEM rows, the GEM supplement, offshore per project (REPD vs GEM),
      Northern Ireland against ET 6.1, the small-turbine gap to ET 6.1, decommissioned schemes,
      utility PV before/after against DESNZ ET 6.1 solar.
  SE  Vindbrukskollen layers and statuses, turbines left out, the GEM supplement by start year,
      the 2024-2025 lag against Energimyndigheten, SE1-SE4 and county x zone.
  DK  ENS files and statuses, turbines left out, DK1/DK2, what the published files contain
      (aggregates only).
  NO  NVE plants and groups, placement, GEM rows not kept, the existing corrections, totals
      against each official source, NO1-NO5 and NVE's zone field.

Denmark's review holds aggregates only (the ENS register may not be redistributed).

    python scripts/register_review_qa.py OUTDIR --country UK

Writes OUTDIR/review_<CC>.md and CSVs <cc>_*.csv. Reads farm tables only; no weather data.
"""
from __future__ import annotations

import argparse
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import official_tables
import fleet_sources as fs
import wind_fleet as wf
import weather_energy_monthly as wem

YEARS = range(2000, wf.FLEET_YEAR + 1)
COUNTRY = {"UK": "United Kingdom", "SE": "Sweden", "DK": "Denmark", "NO": "Norway"}
SOURCE = {"UK": "repd", "SE": "vbk", "DK": "ens", "NO": "nve"}


def fmt(v, digits=0) -> str:
    if v is None or (isinstance(v, (float, np.floating)) and not np.isfinite(v)):
        return ""
    return f"{v:,.{digits}f}".replace(",", " ")


def md_table(df: pd.DataFrame, digits: dict | None = None, index: bool = True) -> list[str]:
    digits = digits or {}
    d = df.reset_index() if index else df
    lines = ["| " + " | ".join(str(c) for c in d.columns) + " |",
             "|" + "|".join("---:" if pd.api.types.is_numeric_dtype(d[c]) else "---" for c in d.columns) + "|"]
    for _, r in d.iterrows():
        cells = []
        for c in d.columns:
            v = r[c]
            numeric = isinstance(v, (float, np.floating, int, np.integer)) and not isinstance(v, bool)
            if numeric and str(c).lower().endswith("year"):
                cells.append(f"{int(v)}" if np.isfinite(v) else "")
            elif numeric:
                cells.append(fmt(float(v), digits.get(c, 0)))
            else:
                cells.append("" if v is None or (isinstance(v, float) and np.isnan(v)) else str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return lines


# ------------------------------------------------------------------------------------ fleets

def wind_fleets(cc: str, source: str | None = None, history=None):
    """(before, after) wind tables: config's sources without / with the country's register."""
    country = COUNTRY[cc]
    base = {c: s for c, s in config.WIND_FLEET_SOURCES.items() if c != country}
    after_src = {**base, country: source or SOURCE[cc]}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        before, _ = wem.load_wind_tracker(sources=base, verbose=False, history=history)
        after, _ = wem.load_wind_tracker(sources=after_src, verbose=False, history=history)
    return before, after


def year_end(df: pd.DataFrame, country: str, mask=None) -> pd.DataFrame:
    """MW in operation on 31 December, onshore and offshore, per year."""
    u = df[df["Country/Area"] == country] if mask is None else df[mask]
    b = fs.installation_bucket(u["Installation Type"])
    mw = pd.to_numeric(u["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy()
    rows = []
    for y in YEARS:
        m = wf.operating_on(u, f"{y}-12-31")
        rows.append({"Year": y, "onshore": mw[m & (b == fs.ONSHORE)].sum(), "offshore": mw[m & (b == fs.OFFSHORE)].sum()})
    return pd.DataFrame(rows).set_index("Year")


def official_year_end(area: str, path=None) -> pd.DataFrame:
    """Preferred official value per year (national, Energy-Charts, ENTSO-E, Eurostat; values whose
    note starts with 'not used in QA' left out): onshore, offshore, total, source."""
    off = wf.read_official(path or official_tables.wind_csv())
    off = off[(off["Area"] == area) & ~off["Note"].str.startswith(wf.NOT_FOR_QA)].copy()
    off["_rank"] = off["Source"].map(wf.source_rank)
    off = off.sort_values(["Year", "_rank", "As of"], ascending=[True, True, False]).drop_duplicates("Year")
    out = off.set_index("Year")[["Onshore (MW)", "Offshore (MW)", "Total (MW)", "Source", "As of"]]
    out.columns = ["official onshore", "official offshore", "official total", "official source", "as of"]
    return out


def yearly_table(cc: str, before: pd.DataFrame, after: pd.DataFrame, area: str | None = None) -> pd.DataFrame:
    country = COUNTRY[cc]
    b, a = year_end(before, country), year_end(after, country)
    t = pd.DataFrame({"before onshore": b["onshore"], "before offshore": b["offshore"],
                      "after onshore": a["onshore"], "after offshore": a["offshore"]})
    t = t.join(official_year_end(area or cc), how="left")
    tot = t["official total"].where(t["official total"].notna(), t["official onshore"] + t["official offshore"].fillna(0))
    t["ratio before"] = (t["before onshore"] + t["before offshore"]) / tot
    t["ratio after"] = (t["after onshore"] + t["after offshore"]) / tot
    t["onshore ratio before"] = t["before onshore"] / t["official onshore"]
    t["onshore ratio after"] = t["after onshore"] / t["official onshore"]
    t["offshore ratio before"] = t["before offshore"] / t["official offshore"].replace(0, np.nan)
    t["offshore ratio after"] = t["after offshore"] / t["official offshore"].replace(0, np.nan)
    return t


def closeness(t: pd.DataFrame, first: int = 2000) -> dict:
    """Mean |1 - ratio| over the years with an official total, before and after, and the years
    where after is further from 1 than before by more than 0.005."""
    s = t.loc[t.index >= first]
    s = s[np.isfinite(s["ratio before"]) & np.isfinite(s["ratio after"])]
    db, da = (s["ratio before"] - 1).abs(), (s["ratio after"] - 1).abs()
    worse = s.index[(da - db) > 0.005].tolist()
    return {"years": len(s), "before": float(db.mean()) if len(s) else np.nan,
            "after": float(da.mean()) if len(s) else np.nan, "worse years": worse}


def yearly_lines(t: pd.DataFrame) -> list[str]:
    cols = ["before onshore", "before offshore", "after onshore", "after offshore", "official onshore",
            "official offshore", "official total", "official source", "ratio before", "ratio after"]
    show = t[cols].copy()
    return md_table(show, {"ratio before": 2, "ratio after": 2})


# ------------------------------------------------------------------------------------ UK

def uk_review(out_dir: Path) -> str:
    import fetch_util
    import fleet_repd
    import pv_regional_scaling as prs

    cc, country = "UK", COUNTRY["UK"]
    snap = fleet_repd.snapshot_dir()
    repd = fleet_repd.read_repd(snap)
    phases, report = fleet_repd._wind(str(snap))
    before, after = wind_fleets(cc)
    t = yearly_table(cc, before, after)
    t.to_csv(out_dir / "uk_wind_years.csv", lineterminator="\n")
    close = closeness(t)
    lines = [f"# United Kingdom: REPD review", "",
             f"Source: {fleet_repd.ATTRIBUTION}. Snapshot `{snap}` ({', '.join(sorted(p.name for p in snap.glob('*.csv')))}).",
             ""]

    # Statuses
    w = repd[repd["technology"].isin(["Wind Onshore", "Wind Offshore", "Solar Photovoltaics"])]
    st = w.groupby(["technology", "status"]).agg(rows=("ref_id", "size"), MW=("mw", "sum")).reset_index()
    lines += ["## REPD statuses (wind and solar PV)", "", *md_table(st, index=False), ""]

    # Phases vs GEM
    gem_uk = before[before["Country/Area"] == country]
    aft_uk = after[after["Country/Area"] == country]
    sup = aft_uk[aft_uk["Source"].astype(str).str.contains("not in")]
    in25 = lambda d: d[wf.in_fleet_2025(d)]  # noqa: E731
    lines += ["## Phases", "",
              f"- REPD wind rows used: {len(phases)} (by status: "
              + ", ".join(f"{k} {v}" for k, v in phases['Status'].value_counts().items()) + ").",
              f"- In the 2025 fleet: REPD {len(in25(phases))} phases, {in25(phases)['Capacity (MW)'].sum():,.0f} MW; "
              f"GEM before {len(in25(gem_uk))} rows, {in25(gem_uk)['Capacity (MW)'].sum():,.0f} MW "
              f"({len(gem_uk)} GEM UK rows of all statuses).",
              f"- GEM rows kept as 'not in REPD' (dated, no REPD row within 5 km onshore / "
              f"{fleet_repd.OFFSHORE_SUPPLEMENT_KM:g} km offshore within ±30 %): {len(sup)}, "
              f"{sup['Capacity (MW)'].sum():,.0f} MW: "
              + "; ".join(f"{r['Project Name']} {r['Phase Name']} ({r['Capacity (MW)']:.0f} MW, {r['Start year']:.0f})"
                          for _, r in sup.iterrows()) + ".",
              f"- REPD rows left out for GEM: " + "; ".join(f"{k}: {v}" for k, v in fleet_repd.GEM_PREFERRED_OFFSHORE.items()) + ".",
              ""]
    nodate = report[report["start from GEM"].notna()]
    undated = phases[(phases["Status"] == "operating") & phases["Start year"].isna()]
    lines += [f"- Operational without an Operational date: {len(nodate) + len(undated)} "
              f"({', '.join(f'{r.site} {r.mw:g} MW, start year from GEM {r[-1]}' for r in nodate[['site', 'mw', 'start from GEM']].itertuples())}"
              f"{'; undated: ' + ', '.join(undated['Project Name']) if len(undated) else ''}).", ""]
    dec = report[report["status"] == "Decommissioned"][["ref_id", "site", "technology", "mw", "operational", "end"]]
    lines += ["### Decommissioned schemes", "",
              "REPD has no decommissioning date. End = the day before a later operational REPD scheme of the same type "
              f"within {fleet_repd.SUCCESSOR_KM:g} km (repowering), else the record's last update (an upper bound).", "",
              *md_table(dec.assign(operational=dec["operational"].dt.date, end=dec["end"].dt.date), index=False), ""]

    # Totals
    lines += ["## Wind in operation on 31 December (MW)", "",
              "Before: GEM (February 2026) with the correction and exclusion lists. After: REPD + GEM supplement. "
              "Official: DESNZ ET 6.1 (from 2009).", "", *yearly_lines(t), "",
              f"Mean |1 − ratio| over {close['years']} years with an official value: before {close['before']:.3f}, "
              f"after {close['after']:.3f}. Years where after is further from 1 (by > 0.005): "
              f"{', '.join(map(str, close['worse years'])) or 'none'}.", ""]

    # Offshore per project
    g_off = gem_uk[fs.installation_bucket(gem_uk["Installation Type"]) == fs.OFFSHORE]
    g_off = g_off[g_off["Status"].isin(["operating", "retired", "construction"])]
    r_off = repd[(repd["technology"] == "Wind Offshore") & repd["status"].isin(["Operational", "Decommissioned", "Under Construction"])]
    rows = []
    used = set()
    for _, r in r_off.sort_values("operational").iterrows():
        d = fs.haversine_km(r["lat"], r["lon"], g_off["Latitude"].to_numpy(float), g_off["Longitude"].to_numpy(float))
        ok = (d <= fleet_repd.OFFSHORE_SUPPLEMENT_KM) & (np.abs(g_off["Capacity (MW)"].to_numpy(float) - r["mw"]) <= 0.3 * r["mw"])
        j = int(np.argmin(np.where(ok, d, np.inf))) if ok.any() else None
        gr = g_off.iloc[j] if j is not None else None
        if gr is not None:
            used.add(gr["GEM phase ID"])
        choice = "GEM" if str(r["ref_id"]) in fleet_repd.GEM_PREFERRED_OFFSHORE else "REPD"
        rows.append({"REPD": f"{r['ref_id']} {r['site']}", "REPD status": r["status"], "REPD MW": r["mw"],
                     "REPD operational": r["operational"].date() if pd.notna(r["operational"]) else "",
                     "GEM": f"{gr['Project Name']} {gr['Phase Name']}" if gr is not None else "",
                     "GEM status": gr["Status"] if gr is not None else "", "GEM MW": gr["Capacity (MW)"] if gr is not None else np.nan,
                     "GEM start year": gr["Start year"] if gr is not None else np.nan,
                     "km": d[j] if j is not None else np.nan, "used": choice})
    for _, gr in g_off[~g_off["GEM phase ID"].isin(used) & (g_off["Status"] != "construction")].iterrows():
        rows.append({"REPD": "", "REPD status": "", "REPD MW": np.nan, "REPD operational": "",
                     "GEM": f"{gr['Project Name']} {gr['Phase Name']}", "GEM status": gr["Status"],
                     "GEM MW": gr["Capacity (MW)"], "GEM start year": gr["Start year"], "km": np.nan,
                     "used": "GEM (supplement)" if gr["GEM phase ID"] in set(sup["GEM phase ID"]) else "dropped (duplicate / matched)"})
    op = pd.DataFrame(rows)
    op.to_csv(out_dir / "uk_offshore_projects.csv", index=False, lineterminator="\n")
    lines += ["## Offshore, per project", "",
              "Each REPD offshore scheme (operational, decommissioned, under construction) with the nearest GEM offshore "
              f"phase within {fleet_repd.OFFSHORE_SUPPLEMENT_KM:g} km and ±30 % MW; then GEM phases that match none.", "",
              *md_table(op, {"km": 1, "GEM start year": 0}, index=False), ""]

    # Northern Ireland
    ni_rows = fetch_util.read_xlsx(Path(config.FLEET_REGISTER_DIR) / "UK" / "desnz_et61" / "2026-12-05" / "ET_6.1_SEP_26.xlsx",
                                   "Northern Ireland - Annual")
    hdr = next(r for r in ni_rows if r and isinstance(r[0], str) and r[0].startswith("CUMULATIVE"))
    wind = next(r for r in ni_rows if r and isinstance(r[0], str) and r[0].strip() == "Wind")
    et_ni = {int(float(y)): v for y, v in zip(hdr[1:], wind[1:]) if y and isinstance(v, float)}
    ni_mask = (after["Country/Area"] == country) & (after.get("State/Province") == "Northern Ireland")
    ni = year_end(after, country, ni_mask.to_numpy())
    ni_t = pd.DataFrame({"REPD NI": ni["onshore"], "ET 6.1 NI": pd.Series(et_ni)}).dropna()
    ni_t["ratio"] = ni_t["REPD NI"] / ni_t["ET 6.1 NI"]
    ni_t.index.name = "Year"
    lines += ["## Northern Ireland", "",
              f"REPD covers Northern Ireland: {int(((phases['State/Province'] == 'Northern Ireland') & (phases['Status'] == 'operating')).sum())} "
              "operating onshore schemes, with British National Grid X/Y like the rest (converted to 54.1–55.2 N, 5.5–8.1 W). "
              "The pipeline has one UK area, \"United Kingdom (UK)\" (ENTSO-E 10Y1001A1001A92E), and no zone split for the UK: "
              "Northern Ireland's farms are in it, not in IE-SEM (10Y1001A1001A59C, Northern Ireland's market) "
              "or in GB. The bidding-zone polygons (entsoe-py 0.6.18) have no GB or IE_SEM zone, so no point test is possible; "
              "bidding_zones.py assigns only NO and SE. Unchanged; GEM's UK rows include Northern Ireland the same way.", "",
              *md_table(ni_t, {"ratio": 2}), ""]

    # Small turbines
    gap = t[["after onshore", "official onshore"]].dropna().assign(gap=lambda d: d["official onshore"] - d["after onshore"])
    gap["REPD / ET 6.1"] = gap["after onshore"] / gap["official onshore"]
    gap.to_csv(out_dir / "uk_small_turbine_gap.csv", lineterminator="\n")
    lines += ["## Onshore below REPD's threshold", "",
              "REPD lists schemes of at least 1 MW (150 kW since 2021); single turbines and small schemes are missing. "
              "Gap = ET 6.1 onshore − REPD onshore (after) on 31 December.", "",
              *md_table(gap, {"REPD / ET 6.1": 3}), ""]

    # PV
    pv_t = uk_pv_table()
    pv_t.to_csv(out_dir / "uk_pv_years.csv", lineterminator="\n")
    lines += ["## Utility PV", "",
              f"Before: GEM's UK solar rows (TZ rows dropped, the rest scaled to the national official total: "
              f"pv_regional_scaling). After: REPD operational schemes, ground-mounted / ground & roof / floating, "
              f"≥ {fleet_repd.PV_UTILITY_THRESHOLD_MW:g} MW. Both plus GEM's distributed UK row (utility × the 2025 "
              "distributed scale of select_pv_fleet, unchanged). Official: DESNZ ET 6.1 solar photovoltaics (all sizes) "
              "and Energy-Charts (to 2020).", "",
              *md_table(pv_t, {c: 2 for c in pv_t.columns if "/" in c}), ""]
    s = pv_t[np.isfinite(pv_t["before / DESNZ"]) & np.isfinite(pv_t["after / DESNZ"])]
    db, da = (s["before / DESNZ"] - 1).abs().mean(), (s["after / DESNZ"] - 1).abs().mean()
    on = config.PV_FLEET_SOURCES.get(country) == "repd"
    lines += [f"Mean |1 − ratio| against DESNZ over {len(s)} years: before {db:.3f}, after {da:.3f}. "
              f"Distributed scale (2025): before {pv_t.attrs['scale'][0]:.3f}, after {pv_t.attrs['scale'][1]:.3f}. "
              + ("UK PV uses REPD (config.PV_FLEET_SOURCES)." if on else
                 "UK PV stays on GEM: REPD is not at least as close to DESNZ. The repd PV loader is registered but "
                 "switched off (config.PV_FLEET_SOURCES)."), ""]
    return "\n".join(lines) + "\n"


def uk_pv_table() -> pd.DataFrame:
    import pv_regional_scaling as prs

    country = COUNTRY["UK"]
    off = official_tables.read_pv()
    off = off[off["Area"] == "UK"].set_index(["Source", "Year"])["Total (MW)"]
    saved = dict(config.PV_FLEET_SOURCES)

    def series(sources):
        config.PV_FLEET_SOURCES = sources
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                pv = wem.load_pv_tracker(verbose=False)
                dist = wem.load_distributed_pv_tracker(verbose=False)
        finally:
            config.PV_FLEET_SOURCES = saved
        u = pv[(pv["Country/Area"] == country) & pd.to_numeric(pv["Latitude"], errors="coerce").notna()]
        _, scale = wem.select_pv_fleet(pv, dist, country, "United Kingdom (UK)")
        sc = prs.get_scaling(pv)
        cap = pd.to_numeric(u["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy()
        res = {}
        for y in YEARS:
            day = pd.Timestamp(f"{y}-12-31")
            m = wf.operating_on(u, day, wem.pv_statuses(country))
            k = sc.multiplier_on(pv, day)[pv.index.get_indexer(u.index)] if sc is not None else np.ones(len(u))
            res[y] = float((cap * k)[m].sum()), scale
        return res

    base = {c: s for c, s in saved.items() if c != country}
    b, a = series(base), series({**base, country: "repd"})
    rows = []
    for y in YEARS:
        rows.append({"Year": y, "before utility": b[y][0], "before +distributed": b[y][0] * b[y][1],
                     "after utility": a[y][0], "after +distributed": a[y][0] * a[y][1],
                     "DESNZ": off.get(("DESNZ", y), np.nan), "Energy-Charts": off.get(("Energy-Charts", y), np.nan)})
    t = pd.DataFrame(rows).set_index("Year")
    t["before / DESNZ"] = t["before +distributed"] / t["DESNZ"]
    t["after / DESNZ"] = t["after +distributed"] / t["DESNZ"]
    t.attrs["scale"] = (b[2025][1], a[2025][1])
    return t


# ------------------------------------------------------------------------------------ zones

def zone_year_end(df: pd.DataFrame, country: str, zones: list[str]) -> pd.DataFrame:
    """MW (onshore + offshore) in operation on 31 December per bidding zone (BIDDING_ZONE_COL,
    assigned from coordinates by weather_energy_monthly.add_bidding_zones)."""
    u = df[df["Country/Area"] == country]
    z = u[wem.BIDDING_ZONE_COL].to_numpy(dtype=object)
    mw = pd.to_numeric(u["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy()
    rows = []
    for y in YEARS:
        m = wf.operating_on(u, f"{y}-12-31")
        rows.append({"Year": y, **{k: mw[m & (z == k)].sum() for k in zones},
                     "no zone": mw[m & pd.isna(z)].sum()})
    return pd.DataFrame(rows).set_index("Year")


def zone_table(before: pd.DataFrame, after: pd.DataFrame, country: str, zones: list[str],
               official_zone=lambda z: z) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(per-year table: before, after, official per zone and ratios; closeness per zone)."""
    b, a = zone_year_end(before, country, zones), zone_year_end(after, country, zones)
    cols, close = {}, []
    for z in zones:
        off = official_year_end(official_zone(z))
        tot = off["official total"].reindex(b.index)
        cols[(z, "before")], cols[(z, "after")], cols[(z, "official")] = b[z], a[z], tot
        cols[(z, "ratio before")], cols[(z, "ratio after")] = b[z] / tot, a[z] / tot
        t = pd.DataFrame({"ratio before": b[z] / tot, "ratio after": a[z] / tot})
        c = closeness(t)
        close.append({"zone": z, "years": c["years"], "mean |1-r| before": c["before"],
                      "mean |1-r| after": c["after"], "worse years": ", ".join(map(str, c["worse years"])) or "none"})
    t = pd.DataFrame(cols)
    t.columns = [f"{z} {k}" for z, k in t.columns]
    t["no zone after"] = a["no zone"]
    return t, pd.DataFrame(close)


# ------------------------------------------------------------------------------------ SE

def se_review(out_dir: Path) -> str:
    import fleet_vbk
    import fetch_se_registers as fse

    cc, country = "SE", COUNTRY["SE"]
    snap = fleet_vbk.snapshot_dir()
    turb = fleet_vbk.read_turbines(snap)
    phases, report = fleet_vbk._wind(str(snap))
    before, after = wind_fleets(cc)
    t = yearly_table(cc, before, after)
    t.to_csv(out_dir / "se_wind_years.csv", lineterminator="\n")
    close = closeness(t)
    lines = ["# Sweden: Vindbrukskollen review", "",
             f"Source: {fleet_vbk.ATTRIBUTION}. Snapshot `{snap}` (layers: "
             + ", ".join(f"{k}.zip" for k in fse.LAYERS) + "). Retrieved from cyclone1 (no Windows fallback needed).", ""]

    st = turb.groupby([turb["layer"], turb["status"].fillna("(none)")]).agg(
        turbines=("object_id", "size"), installed_MW=("installed_mw", "sum"), planned_MW=("planned_mw", "sum"),
        erected_date=("built", "count"), dismantled_date=("dismantled_date", "count")).reset_index()
    lines += ["## Vindbrukskollen layers and statuses", "", *md_table(st, index=False), ""]

    rs = report.assign(reason=report["reason"].fillna("used")).groupby(["layer", "reason"]).agg(
        turbines=("id", "size"), MW=("mw", "sum")).reset_index()
    lines += ["## Turbines used and left out", "", *md_table(rs, index=False), ""]
    off = report[report["offshore_match"].notna()]
    if len(off):
        lines += [f"Left out as a GEM offshore farm: {off['project'].iloc[0]} ({len(off)} turbines, "
                  f"{off['mw'].sum():.1f} MW) = {off['offshore_match'].iloc[0]}; GEM's offshore row stays.", ""]

    gem_se = before[before["Country/Area"] == country]
    gem_on = gem_se[fs.installation_bucket(gem_se["Installation Type"]) == fs.ONSHORE]
    in25 = lambda d: d[wf.in_fleet_2025(d)]  # noqa: E731
    aft = after[after["Country/Area"] == country]
    sup = aft[aft["Source"].astype(str).str.contains("not in")]
    lines += ["## Phases", "",
              f"- VBK phases: {len(phases)} (" + ", ".join(f"{k} {v}" for k, v in phases["Status"].value_counts().items())
              + f"); by layer: " + ", ".join(f"{k} {v}" for k, v in phases["VBK layer"].value_counts().items()) + ".",
              f"- In the 2025 fleet (onshore): VBK {len(in25(phases))} phases, {in25(phases)['Capacity (MW)'].sum():,.0f} MW; "
              f"GEM before {len(in25(gem_on))} rows, {in25(gem_on)['Capacity (MW)'].sum():,.0f} MW "
              f"({len(gem_on)} GEM onshore rows of all statuses).", ""]

    # GEM supplement
    rule = fs.WIND_LOADERS["vbk"].supplement
    dropped = gem_on.copy()
    kept, rep = fs.supplement_unmatched_gem(dropped, phases, rule, fleet_vbk.LABEL, fleet_vbk.load_points(country))
    by_year = rep.groupby(rep["Start year"].astype("Int64")).agg(
        candidates=("GEM phase ID", "size"), candidate_MW=("Capacity (MW)", "sum"),
        kept=("matched", lambda s: int(s.isna().sum())),
        kept_MW=("Capacity (MW)", lambda s: float(s[rep.loc[s.index, "matched"].isna()].sum())))
    by_year.index.name = "GEM start year"
    rep.to_csv(out_dir / "se_gem_supplement.csv", index=False, lineterminator="\n")
    lines += ["## GEM rows kept", "",
              f"GEM onshore rows starting before {rule.before_year} are kept when no erected VBK turbine (either layer, "
              f"any status) lies within {rule.presence_km:g} km. GEM offshore rows are kept as they are (VBK covers "
              f"onshore). Kept: {len(kept)} rows, {kept['Capacity (MW)'].sum():,.1f} MW.", "",
              *md_table(by_year, {"candidate_MW": 1, "kept_MW": 1}), "",
              "Each candidate with its nearest VBK turbine: `se_gem_supplement.csv`.", ""]
    later = gem_on[wf.ever_in_operation(gem_on) & (gem_on["Start year"] >= rule.before_year)]
    lines += [f"GEM onshore rows from {rule.before_year} on are replaced by VBK without a test: {len(later)} dated rows, "
              f"{later['Capacity (MW)'].sum():,.0f} MW.", ""]

    lines += ["## Wind in operation on 31 December (MW)", "",
              "Before: GEM (February 2026), above and below its threshold. After: VBK onshore + GEM offshore (+ kept GEM "
              "rows). Official: Energimyndigheten EN0105_5 (on- and offshore, year-end; from 2003).", "",
              *yearly_lines(t), "",
              f"Mean |1 − ratio| over {close['years']} years with an official value: before {close['before']:.3f}, "
              f"after {close['after']:.3f}. Years where after is further from 1 (by > 0.005): "
              f"{', '.join(map(str, close['worse years'])) or 'none'}.", ""]

    # Lag: additions per year
    add = pd.DataFrame({"VBK onshore added": t["after onshore"].diff(),
                        "official onshore added": t["official onshore"].diff()}).loc[2015:]
    add["VBK / official"] = add["VBK onshore added"] / add["official onshore added"]
    lines += ["## Recent years (register lag)", "",
              "Net additions per year, onshore. VBK's latest erection date in the snapshot: "
              f"{turb['built'].max():%Y-%m-%d}. 2026 erections are not in the 2025 values.", "",
              *md_table(add, {"VBK / official": 2}), ""]

    # Zones
    zones = ["SE1", "SE2", "SE3", "SE4"]
    zt, zc = zone_table(before, after, country, zones)
    zt.to_csv(out_dir / "se_zone_years.csv", lineterminator="\n")
    show = zt[[f"{z} {k}" for z in zones for k in ("after", "official", "ratio after")]]
    lines += ["## Bidding zones SE1–SE4", "",
              "Zones from coordinates (bidding_zones.assign_zones on the entsoe-py polygons, after the register rows "
              "replace GEM's), against Energimyndigheten EN0105_2 (installed MW per elområde at year-end; on- and "
              "offshore). Before/after per zone in `se_zone_years.csv`.", "",
              *md_table(zc, {"mean |1-r| before": 3, "mean |1-r| after": 3}, index=False), "",
              *md_table(show.loc[2003:], {c: 2 for c in show.columns if "ratio" in c}), "",
              f"MW without a zone (after, 2025): {zt.loc[2025, 'no zone after']:.1f}.", ""]
    a25 = after[(after["Country/Area"] == country) & wf.operating_on(after, "2025-12-31")]
    xt = a25.pivot_table(index=a25["State/Province"].fillna("(GEM offshore)"), columns=wem.BIDDING_ZONE_COL,
                         values="Capacity (MW)", aggfunc="sum", fill_value=0.0)
    xt.index.name, xt.columns.name = "county (län)", None
    xt.to_csv(out_dir / "se_county_zone_2025.csv", lineterminator="\n")
    lines += ["MW in operation on 31 December 2025 by county and assigned zone (after). Counties split by the polygons: "
              "Gävleborg, Jämtland (SE2/SE3), Västerbotten (SE1/SE2), Halland, Kalmar, Kronoberg (SE3/SE4). "
              "Energimyndigheten's zone values come from the grid operators; the differences above (SE3 high, SE4 and "
              "SE1 low) are along these borders, where the entsoe-py polygons are simplified. The assignment is left as "
              "it is (the same polygons place GEM's rows).", "", *md_table(xt), ""]
    on = config.WIND_FLEET_SOURCES.get(country) == "vbk"
    lines += ["## Decision", "",
              ("Sweden uses Vindbrukskollen (config.WIND_FLEET_SOURCES)." if on else
               "Sweden stays on GEM (config.WIND_FLEET_SOURCES); the vbk loader is registered but switched off."), ""]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------------ DK

def dk_review(out_dir: Path) -> str:
    """Aggregates only: the ENS register may not be redistributed (no turbine, park or phase rows,
    no names, IDs or coordinates in this file or its CSVs)."""
    import fleet_ens

    cc, country = "DK", COUNTRY["DK"]
    snap = fleet_ens.snapshot_dir()
    turb = fleet_ens.read_turbines(snap)
    phases, report = fleet_ens._wind(str(snap))
    before, after = wind_fleets(cc)
    t = yearly_table(cc, before, after)
    t.to_csv(out_dir / "dk_wind_years.csv", lineterminator="\n")
    close = closeness(t)
    meta = fleet_ens.snapshot_meta(snap)
    lines = ["# Denmark: ENS Stamdataregister review (aggregates only)", "",
             f"Source: {fleet_ens.ATTRIBUTION}. Snapshot `{snap}` ({', '.join(meta['source'])}). The register is used "
             "for capacities and checks and is not redistributed: this review, its CSVs and every published file "
             "hold aggregates only.", ""]

    t2 = turb.assign(placement=turb["placement"].fillna("(none)"),
                     status=np.where(turb["deregistered"].notna(), "deregistered", "in operation"))
    st = t2.groupby(["file", "placement", "status"]).agg(turbines=("gsrn", "size"), MW=("kw", "sum")).reset_index()
    st["MW"] = st["MW"] / 1000
    lines += ["## Register files, placement and status", "",
              "The current file has the headers Kommune / Type af placering swapped (assigned by content). UTM zone "
              "32 (EPSG:25832) checked with Horns Rev 1 (80 turbines, 160 MW at 55.486 N, 7.841 E).", "",
              *md_table(st, {"MW": 1}, index=False), ""]
    rs = report.assign(reason=report["reason"].fillna("used")).groupby("reason").agg(
        turbines=("id", "size"), MW=("mw", "sum")).reset_index()
    lines += ["## Turbines used and left out", "", *md_table(rs, {"MW": 1}, index=False), ""]

    gem_dk = before[before["Country/Area"] == country]
    in25 = lambda d: d[wf.in_fleet_2025(d)]  # noqa: E731
    b = lambda d: fs.installation_bucket(d["Installation Type"])  # noqa: E731
    ph25, g25 = in25(phases), in25(gem_dk)
    lines += ["## Phases", "",
              f"- ENS phases: {len(phases)} (" + ", ".join(f"{k} {v}" for k, v in phases["Status"].value_counts().items())
              + "), from turbines grouped by park number (else municipality), placement, connection year, "
              "deregistration date and model, split above 10 km.",
              f"- In the 2025 fleet: ENS {len(ph25)} phases, {ph25['Capacity (MW)'].sum():,.0f} MW "
              f"(onshore {ph25.loc[b(ph25) == fs.ONSHORE, 'Capacity (MW)'].sum():,.0f}, offshore "
              f"{ph25.loc[b(ph25) == fs.OFFSHORE, 'Capacity (MW)'].sum():,.0f}); GEM before {len(g25)} rows, "
              f"{g25['Capacity (MW)'].sum():,.0f} MW ({len(gem_dk)} GEM rows of all statuses). No GEM rows are kept "
              "(the register lists every grid-connected turbine).", ""]

    lines += ["## Wind in operation on 31 December (MW)", "",
              "Before: GEM (February 2026). After: ENS phases. Official: ENS energy statistics (from 2000); the "
              "same agency, so the comparison checks the conversion and grouping rather than coverage.", "",
              *yearly_lines(t), "",
              f"Mean |1 − ratio| over {close['years']} years with an official value: before {close['before']:.3f}, "
              f"after {close['after']:.3f}. Years where after is further from 1 (by > 0.005): "
              f"{', '.join(map(str, close['worse years'])) or 'none'}.", ""]

    # DK1 / DK2 (the pipeline's bidding-zone polygons; step 8)
    import bidding_zones
    rows = []
    for y in YEARS:
        r = {"Year": y}
        for lab, df in (("before", before), ("after", after)):
            u = df[df["Country/Area"] == country]
            m = wf.operating_on(u, f"{y}-12-31")
            zone = bidding_zones.assign_zones(pd.to_numeric(u["Latitude"], errors="coerce").to_numpy(float),
                                              pd.to_numeric(u["Longitude"], errors="coerce").to_numpy(float), country)
            mw = pd.to_numeric(u["Capacity (MW)"], errors="coerce").fillna(0).to_numpy(float)
            r[f"DK1 {lab}"], r[f"DK2 {lab}"] = mw[m & (zone == "DK1")].sum(), mw[m & (zone == "DK2")].sum()
        rows.append(r)
    z = pd.DataFrame(rows).set_index("Year")
    z.to_csv(out_dir / "dk_zone_years.csv", lineterminator="\n")
    lines += ["## DK1 / DK2", "",
              "The pipeline assigns DK1 / DK2 from the ENTSO-E bidding-zone polygons (bidding_zones, step 8; offshore "
              "farms take the nearer zone, so Anholt is in DK1). Until step 8 it split Denmark at longitude 10.9° E, "
              "which put Anholt (11.2° E) in DK2. ENTSO-E A68 gives DK1 and DK2 per year "
              "(scripts/zone_totals_qa.py).", "",
              *md_table(z.loc[[2000, 2005, 2010, 2015, 2020, 2025]]), ""]

    # Published files
    boxes = phases.assign(b=(np.floor(phases["Latitude"] / fs.PUBLISH_CELL_DEG)).astype(int).astype(str) + "/"
                          + (np.floor(phases["Longitude"] / fs.PUBLISH_CELL_DEG)).astype(int).astype(str))
    b25 = boxes[wf.in_fleet_2025(boxes)]
    per_box = b25.groupby("b")["Capacity (MW)"].sum()
    lines += ["## What the published files contain for Denmark", "",
              "- Country-aggregated series (`*_pv_wind_country_timeseries.nc`): DK1 and DK2 wind modelled from the ENS "
              "phases at their own coordinates (as for every country).",
              f"- Gridded output (`*_pv_wind_grid.nc`, 'per-farm-production'): the power of each ENS phase is written to "
              f"the grid cell at the centre of its {fs.PUBLISH_CELL_DEG}° box (fleet_sources.published_cells; "
              f"weather_energy_monthly.add_grid_cells), not to its own cell; a box with fewer than "
              f"{fs.publish_min_rows()} phases in the 2025 fleet is merged into the nearest box of the same zone and "
              f"bucket that has enough (step 8). In the 2025 fleet the {len(b25)} phases fall "
              f"in {per_box.size} boxes (median {per_box.median():,.0f} MW per box). Grid totals still equal the series.",
              "- Correction factors: one factor per area, as before.",
              "- QA tables with farm rows (fleet_qa.py: wind_fleet_qa.csv, *_2025_changes.csv): ENS rows are replaced "
              "by aggregate rows per country, installation type and reason/status (fleet_sources.published_farm_table).",
              "- This review and fleet_totals_qa: yearly totals only.",
              "- The repository holds no ENS data; the downloaded files and the derived table stay under "
              "fleet_registers/DK/ens/ (not published).", ""]
    on = config.WIND_FLEET_SOURCES.get(country) == "ens"
    lines += ["## Decision", "",
              ("Denmark uses the ENS register (config.WIND_FLEET_SOURCES), with redistributable=False." if on else
               "Denmark stays on GEM; the ens loader is registered but switched off."), ""]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------------ NO

def _official_series(area: str, source: str) -> pd.Series:
    off = official_tables.read_wind()
    off = off[(off["Area"] == area) & (off["Source"] == source)]
    tot = off["Total (MW)"].where(off["Total (MW)"].notna(), off["Onshore (MW)"] + off["Offshore (MW)"].fillna(0))
    return pd.Series(tot.to_numpy(float), index=off["Year"].to_numpy(int)).groupby(level=0).last()


def no_review(out_dir: Path) -> str:
    import fleet_nve

    cc, country = "NO", COUNTRY["NO"]
    snap = fleet_nve.snapshot_dir()
    groups = fleet_nve.read_groups(snap)
    phases, report = fleet_nve._wind(str(snap))
    before, after = wind_fleets(cc)
    t = yearly_table(cc, before, after)
    t.to_csv(out_dir / "no_wind_years.csv", lineterminator="\n")
    close = closeness(t)
    lines = ["# Norway: NVE review", "",
             f"Source: {fleet_nve.ATTRIBUTION}. Snapshot `{snap}`: the wind power API (GetWindPowerPlants: every plant "
             "NVE lists, in and out of operation, with its turbine groups; GetWindPowerPlantsInOperation) and the "
             "Vindkraft2 map service (turbine points, layer 4; plant points, layers 0-2 and 5-7). Retrieved from "
             "cyclone1 (no Windows fallback needed).", ""]

    g = report.assign(mw=report["turbines"] * report["kw"] / 1000,
                      state=np.where(report["out_of_operation"].notna(), "out of operation", "in operation"))
    plants = groups.drop_duplicates("plant_id")
    st = g.groupby([g["zone"].fillna("(none)"), "state"]).agg(
        plants=("plant_id", "nunique"), groups=("group_id", "size"), turbines=("turbines", "sum"),
        MW=("mw", "sum")).reset_index()
    lines += ["## Plants and turbine groups", "",
              f"{len(plants)} plants, {len(groups)} turbine groups. NVE's zone field (elspotområde) per group:", "",
              *md_table(st, {"MW": 1}, index=False), ""]
    xy = g["xy_source"].fillna("(none)").str.split(":").str[0].str.replace(r" \(layer \d\)", "", regex=True)
    pl = g.groupby(xy).agg(groups=("group_id", "size"), MW=("mw", "sum"))
    pl.index.name = "coordinates from"
    rs = g.assign(reason=g["reason"].fillna("used")).groupby("reason").agg(groups=("group_id", "size"), MW=("mw", "sum"))
    left = g[g["reason"].notna()]
    names = g[g["xy_source"].fillna("").str.startswith("name match")].drop_duplicates("plant")
    lines += ["## Coordinates and groups left out", "", *md_table(pl, {"MW": 1}), "",
              "Name matches: " + ("; ".join(f"{r.plant} → {r.xy_source.split(': ', 1)[1]}" for r in names.itertuples())
                                  or "none") + ".", "", *md_table(rs, {"MW": 1}), "",
              "Left out: " + ("; ".join(f"{r.plant} ({r.turbines:.0f} × {r.kw:g} kW, {r.in_operation:%Y}–"
                                       f"{r.out_of_operation:%Y}, {r.reason})" if pd.notna(r.out_of_operation) else
                                       f"{r.plant} ({r.turbines:.0f} × {r.kw:g} kW, {r.reason})"
                                       for r in left.itertuples()) or "none") + ".", ""]

    gem_no = before[before["Country/Area"] == country]
    in25 = lambda d: d[wf.in_fleet_2025(d)]  # noqa: E731
    b = lambda d: fs.installation_bucket(d["Installation Type"])  # noqa: E731
    ph25, g25 = in25(phases), in25(gem_no)
    lines += ["## Phases", "",
              f"- NVE phases: {len(phases)} (" + ", ".join(f"{k} {v}" for k, v in phases["Status"].value_counts().items())
              + "), from turbine groups merged per plant, year in operation, date out of operation and maker + type + "
              "kW. Plants out of operation are included (their groups end on their date out of operation).",
              f"- In the 2025 fleet: NVE {len(ph25)} phases, {ph25['Capacity (MW)'].sum():,.1f} MW (onshore "
              f"{ph25.loc[b(ph25) == fs.ONSHORE, 'Capacity (MW)'].sum():,.1f}, offshore "
              f"{ph25.loc[b(ph25) == fs.OFFSHORE, 'Capacity (MW)'].sum():,.1f}); corrected GEM before {len(g25)} rows, "
              f"{g25['Capacity (MW)'].sum():,.1f} MW ({len(gem_no)} GEM rows of all statuses).", ""]

    # what the default supplement would keep, and why none is kept
    dropped = gem_no[gem_no["GEM phase ID"].astype(str).str.startswith("G")]
    kept, rep = fs.supplement_unmatched_gem(dropped, phases, fs.GemSupplement(), fleet_nve.LABEL)
    rep.to_csv(out_dir / "no_gem_unmatched.csv", index=False, lineterminator="\n")
    show = kept[["Project Name", "Phase Name", "Capacity (MW)", "Status", "Start year", "Retired year",
                 "Installation Type"]].sort_values("Capacity (MW)", ascending=False)
    lines += ["## GEM rows not kept", "",
              "No GEM row is kept: NVE licenses every grid-connected plant and its list is the basis of the official "
              "totals. The default rule (dated GEM rows with no NVE phase within 5 km and ±30 %) would keep these "
              f"{len(kept)} rows ({kept['Capacity (MW)'].sum():,.0f} MW). They are NVE plants placed 8-10 km away in "
              "GEM (Tonstad, Hennøy), Hundhammerfjellet's GEM rows (NVE: 17 turbine groups, the 2020 repowering "
              "50.4 MW), or offshore test areas that GEM lists as 10 MW operating each but that are unbuilt apart from "
              "Zephyros (Hywind Demo at Karmøy), which NVE lists.", "",
              *md_table(show, {"Capacity (MW)": 1}, index=False), ""]

    # corrections
    corr = pd.read_csv(config.WIND_FLEET_CORRECTIONS_CSV)
    corr = corr[corr["Country"] == country]
    rows = []
    for r in corr.to_dict("records"):
        gr = gem_no[gem_no["GEM phase ID"] == r["GEM phase ID"]]
        if gr.empty:
            continue
        lat, lon = float(gr["Latitude"].iloc[0]), float(gr["Longitude"].iloc[0])
        d = _km(lat, lon, phases["Latitude"].to_numpy(float), phases["Longitude"].to_numpy(float))
        near = phases[d < 10]
        rows.append({"GEM project": r["Project"], "field": r["Field"], "corrected to": r["Value"],
                     "GEM row after correction": f"{gr['Status'].iloc[0]}, {gr['Start year'].iloc[0]:.0f}",
                     "NVE within 10 km": "; ".join(sorted({f"{p} {s:%Y}" for p, s in
                                                           zip(near["Project Name"], near["Start date"])})) or "none"})
    lines += ["## Existing corrections", "",
              f"data/wind_fleet_corrections.csv has {len(corr)} Norwegian rows (from NVE's list). They are still applied "
              "to GEM before the source replaces it (the 'before' fleet, and the GEM path if Norway is switched off); "
              "with NVE the corrected values come from the register itself:", "",
              *md_table(pd.DataFrame(rows), index=False), ""]

    # yearly
    ngc = _official_series("NO", "ENTSO-E NGC")
    ec = _official_series("NO", "Energy-Charts")
    alt = pd.DataFrame({"before": t["before onshore"] + t["before offshore"],
                        "after": t["after onshore"] + t["after offshore"]})
    alt["ENTSO-E NGC"], alt["Energy-Charts"] = ngc.reindex(alt.index), ec.reindex(alt.index)
    for s in ("ENTSO-E NGC", "Energy-Charts"):
        alt[f"before / {s}"], alt[f"after / {s}"] = alt["before"] / alt[s], alt["after"] / alt[s]
    alt.to_csv(out_dir / "no_wind_years_by_source.csv", lineterminator="\n")
    c_ngc = closeness(alt.rename(columns={"before / ENTSO-E NGC": "ratio before", "after / ENTSO-E NGC": "ratio after"}))
    c_ec = closeness(alt.rename(columns={"before / Energy-Charts": "ratio before", "after / Energy-Charts": "ratio after"}))
    lines += ["## Wind in operation on 31 December (MW)", "",
              "Before: GEM (February 2026) with the corrections. After: NVE phases. Official: the preferred value per "
              "year (SSB for 2025, Energy-Charts 2014-2024, ENTSO-E NGC 2010-2013).", "",
              *yearly_lines(t), "",
              f"Mean |1 − ratio| over {close['years']} years with an official value: before {close['before']:.3f}, "
              f"after {close['after']:.3f}. Years where after is further from 1 (by > 0.005): "
              f"{', '.join(map(str, close['worse years'])) or 'none'}.", "",
              "Energy-Charts' Norwegian series runs about one year ahead of ENTSO-E's and of NVE's commissioning dates "
              "in 2017-2020 (Energy-Charts' 2019 and 2018 values are within 0.2 % of NGC's 2020 and 2019 values), so "
              "both are shown against each source:", "",
              *md_table(alt.loc[2010:], {c: 2 for c in alt.columns if "/" in c}), "",
              f"Mean |1 − ratio| against ENTSO-E NGC ({c_ngc['years']} years): before {c_ngc['before']:.3f}, after "
              f"{c_ngc['after']:.3f}; against Energy-Charts ({c_ec['years']} years): before {c_ec['before']:.3f}, after "
              f"{c_ec['after']:.3f}.", ""]

    # zones
    zones = ["NO1", "NO2", "NO3", "NO4", "NO5"]
    zt, zc = zone_table(before, after, country, zones)
    zt.to_csv(out_dir / "no_zone_years.csv", lineterminator="\n")
    show = zt[[f"{z} {k}" for z in zones for k in ("before", "after")]].loc[[2005, 2010, 2015, 2018, 2020, 2022, 2025]]
    z25 = pd.DataFrame({"before": zt.loc[2025, [f"{z} before" for z in zones]].to_numpy(),
                        "after": zt.loc[2025, [f"{z} after" for z in zones]].to_numpy(),
                        "official (NVE list)": zt.loc[2025, [f"{z} official" for z in zones]].to_numpy()}, index=zones)
    z25["ratio before"] = z25["before"] / z25["official (NVE list)"].replace(0, np.nan)
    z25["ratio after"] = z25["after"] / z25["official (NVE list)"].replace(0, np.nan)
    z25.index.name = "zone"
    a25 = after[(after["Country/Area"] == country) & wf.operating_on(after, "2025-12-31")]
    xt = a25.pivot_table(index=a25["NVE zone"].fillna("(none)"), columns=wem.BIDDING_ZONE_COL,
                         values="Capacity (MW)", aggfunc="sum", fill_value=0.0)
    xt.index.name, xt.columns.name = "NVE zone field", None
    lines += ["## Bidding zones NO1–NO5", "",
              "Zones from coordinates (bidding_zones.assign_zones on the entsoe-py polygons). Official per zone: NVE's "
              "list of plants in operation (2026, taken as end-2025), the only year with zone values.", "",
              *md_table(z25, {"ratio before": 2, "ratio after": 2}), "",
              "Per year (before / after, MW):", "", *md_table(show), "",
              "NVE's own zone field against the zone from coordinates (after, MW in operation at the end of 2025):", "",
              *md_table(xt, {c: 1 for c in xt.columns}), "",
              f"MW without a zone (after, 2025): {zt.loc[2025, 'no zone after']:.1f}.", ""]

    on = config.WIND_FLEET_SOURCES.get(country) == "nve"
    lines += ["## Decision", "",
              ("Norway uses NVE (config.WIND_FLEET_SOURCES)." if on else
               "Norway stays on the corrected GEM fleet (config.WIND_FLEET_SOURCES); the nve loader is registered but "
               "switched off."), ""]
    return "\n".join(lines) + "\n"


def _km(lat, lon, lats, lons):
    p1, p2 = np.radians(lat), np.radians(lats)
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(np.radians(lons - lon) / 2) ** 2
    return 2 * 6371.0 * np.arcsin(np.sqrt(a))


REVIEWS = {"UK": uk_review, "SE": se_review, "DK": dk_review, "NO": no_review}


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("out_dir", type=Path)
    p.add_argument("--country", required=True, choices=sorted(COUNTRY))
    a = p.parse_args(argv)
    a.out_dir.mkdir(parents=True, exist_ok=True)
    md = REVIEWS[a.country](a.out_dir)
    path = a.out_dir / f"review_{a.country}.md"
    path.write_text(md, encoding="utf-8")
    print(md)
    print(f"Wrote {path}")


if __name__ == "__main__":
    main()
