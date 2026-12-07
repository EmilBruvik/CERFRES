#!/usr/bin/env python3
"""France: the Géorisques onshore fleet, the GEM supplement, and the yearly totals, with a report.

Reads GEM's wind tracker, the Géorisques and ODRÉ snapshots written by scripts/fetch_fr_registers.py
(<FLEET_REGISTER_DIR>/FR/georisques|odre|geo_api_communes/<date>/) and data/official_wind_capacity.csv.
No weather data, and no write outside OUTDIR.

1. Parks: the Géorisques build (fleet_georisques.park_phases): parks kept and dropped, the
   capacity rule's cases and MW, dismantled parks whose commissioning date is after their
   dismantling date.
2. Repowering (renouvellement Notable / Substantiel): history kept or lost, MW.
3. GEM supplement (fleet_sources.supplement_unmatched_gem with fleet_georisques' rule): GEM onshore
   rows kept as "not in Géorisques", MW per year (31 December), the largest, and the ODRÉ
   installations near the three largest.
4. Totals 2000-2025 on 31 December, onshore / offshore / total: GEM only, Géorisques only,
   Géorisques + supplement, against SDES, Energy-Charts, ENTSO-E and the ODRÉ year-end snapshots.
5. Before OREOL: ODRÉ installations of each year-end snapshot that are not in the current register
   (dismantled or repowered since), against the dismantled MW the fleet keeps.
6. Spot checks: Village du Richebourg, Fontenelle-Montby / Energies du Plateau Central, Melle.

    python scripts/fr_registers_qa.py OUTDIR
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import official_tables
import fleet_georisques as fg
import fleet_sources as fs
import wind_fleet
from es_registers_qa import fmt, yearly_table

COUNTRY = "France"
CODE = "FR"
YEARS = range(2000, 2026)
OFFICIAL = ("SDES", "Energy-Charts", "ENTSO-E NGC")
ODRE_COL = "ODRÉ snapshot"
SUPPLEMENT_TAG = f"(not in {fg.LABEL})"
SPOT_RADIUS_KM = 10.0
SPOT = {
    "Village du Richebourg": r"RICHEBOURG",
    "Fontenelle-Montby / Energies du Plateau Central": r"FONTENELLE|MONTBY|PLATEAU CENTRAL",
    "Melle": r"\bMELLE\b",
}


# ------------------------------------------------------------------------------------ inputs

def read_gem() -> pd.DataFrame:
    import weather_energy_monthly as wem

    gem = pd.concat([wem._read_tracker_csv(config.WIND_TRACKER_CSV), wem._read_tracker_csv(config.WIND_TRACKER_BELOW_CSV)],
                    ignore_index=True)
    gem = fs.standardize(gem[gem["Country/Area"] == COUNTRY], fs.WIND, source=fs.gem_source_label(config.WIND_TRACKER_CSV),
                         numeric=True)
    return gem.reset_index(drop=True)


def read_communes(date: str) -> pd.DataFrame:
    path = Path(config.FLEET_REGISTER_DIR) / CODE / "geo_api_communes" / date / "communes.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return pd.DataFrame({"code": [c["code"] for c in data], "nom": [c["nom"] for c in data],
                         "lon": [c["centre"]["coordinates"][0] if c.get("centre") else np.nan for c in data],
                         "lat": [c["centre"]["coordinates"][1] if c.get("centre") else np.nan for c in data]})


def read_odre(odre_path: Path, which: str) -> pd.DataFrame:
    o = pd.read_parquet(odre_path / "derived" / f"odre_{which}.parquet")
    o = o[o["filiere"] == "Eolien"].copy()
    o["date"] = o["datemiseenservice"].where(o["datemiseenservice"].notna(), o["dateraccordement"])
    o["MW"] = pd.to_numeric(o["puismaxinstallee"], errors="coerce") / 1000.0
    tech = o["technologie"].fillna("")
    o["bucket"] = np.where(tech.str.startswith("En mer"), "offshore", np.where(tech.isin(["Terrestre", ""]), "onshore", "other"))
    o["in_service"] = o["regime"].fillna("") == "En service"
    return o


def odre_snapshot_totals(odre_path: Path) -> pd.DataFrame:
    """MW in service per year-end snapshot: onshore (Terrestre or no technology), offshore."""
    rows = []
    for y in fetch_years():
        o = read_odre(odre_path, str(y))
        o = o[o["in_service"]]
        on, off = o.loc[o["bucket"] == "onshore", "MW"].sum(), o.loc[o["bucket"] == "offshore", "MW"].sum()
        rows.append({"Year": y, "onshore": on, "offshore": off, "total": on + off,
                     "onshore no technology": o.loc[(o["bucket"] == "onshore") & o["technologie"].isna(), "MW"].sum()})
    return pd.DataFrame(rows)


def fetch_years():
    from fetch_fr_registers import ODRE_SNAPSHOT_YEARS
    return ODRE_SNAPSHOT_YEARS


def near_communes(communes: pd.DataFrame, lat: float, lon: float, km: float) -> pd.DataFrame:
    d = fs.haversine_km(lat, lon, communes["lat"].to_numpy(), communes["lon"].to_numpy())
    return communes.assign(km=d)[d <= km]


def odre_near(odre: pd.DataFrame, communes: pd.DataFrame, lat: float, lon: float, km: float = SPOT_RADIUS_KM) -> pd.DataFrame:
    c = near_communes(communes, lat, lon, km)
    o = odre[odre["codeinseecommune"].isin(c["code"]) & (odre["bucket"] == "onshore")]
    o = o.merge(c[["code", "nom", "km"]], left_on="codeinseecommune", right_on="code", how="left")
    return o.sort_values("km")[["nominstallation", "codeinseecommune", "nom", "km", "MW", "date", "regime"]]


# ------------------------------------------------------------------------------------ sections

def supplement(gem: pd.DataFrame, phases: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    rule = fs.WIND_LOADERS[fg.NAME].supplement
    onshore = gem[fs.installation_bucket(gem["Installation Type"]) == fs.ONSHORE]
    return fs.supplement_unmatched_gem(onshore, phases, rule, fg.LABEL)


def mw_on(df: pd.DataFrame, day) -> float:
    if df.empty:
        return 0.0
    return float(pd.to_numeric(df["Capacity (MW)"], errors="coerce").fillna(0).to_numpy()[wind_fleet.operating_on(df, day)].sum())


def supplement_by_year(added: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame([{"Year": y, "MW": mw_on(added, f"{y}-12-31"),
                          "rows": int(wind_fleet.operating_on(added, f"{y}-12-31").sum()) if len(added) else 0}
                         for y in YEARS])


def totals(fleets: dict[str, pd.DataFrame], official: pd.DataFrame, odre_tot: pd.DataFrame) -> dict[str, pd.DataFrame]:
    out = {}
    for comp in ("onshore", "offshore", "total"):
        t = yearly_table(fleets, official, COUNTRY, CODE, comp)
        t = t.merge(odre_tot[["Year", comp]].rename(columns={comp: ODRE_COL}), on="Year", how="left")
        out[comp] = t
    return out


def odre_gone(odre_path: Path, phases: pd.DataFrame, added: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Per year-end snapshot Y: onshore MW in service in Y that the current register no longer
    lists (dismantled, or repowered with a new date), against the dismantled MW the fleet still
    counts on 31 December Y.

    Installations are split and renamed between exports, and their IDs change, so the comparison
    is by commune balance: per commune, the snapshot MW minus the current register's MW in
    service with a date on or before 31 December Y (or no date), where positive; per department
    the sum is capped at the department's own deficit, so a commune code that changed (communes
    nouvelles) does not count as gone."""
    cur = read_odre(odre_path, "current")
    cur = cur[(cur["bucket"] == "onshore") & cur["in_service"] & (cur["MW"] > 0)]
    retired = phases[phases["Status"] == "retired"]
    sup_ret = added[added["Status"].isin(list(wind_fleet.ENDED_STATUSES))] if len(added) else added
    rows, gone_rows = [], []
    for y in fetch_years():
        day = pd.Timestamp(f"{y}-12-31")
        o = read_odre(odre_path, str(y))
        o = o[o["in_service"] & (o["bucket"] == "onshore") & (o["MW"] > 0)]
        c = cur[cur["date"].isna() | (cur["date"] <= day)]
        snap = o.groupby(["codedepartement", "codeinseecommune"])["MW"].sum()
        now = c.groupby(["codedepartement", "codeinseecommune"])["MW"].sum()
        bal = pd.concat({"snapshot": snap, "current": now}, axis=1).fillna(0.0)
        bal["gone"] = (bal["snapshot"] - bal["current"]).clip(lower=0.0)
        dep = bal.groupby(level=0)[["snapshot", "current", "gone"]].sum()
        dep["deficit"] = (dep["snapshot"] - dep["current"]).clip(lower=0.0)
        dep["gone capped"] = dep[["gone", "deficit"]].min(axis=1)
        g = bal[bal["gone"] > 0.05].reset_index()
        names = o.drop_duplicates("codeinseecommune").set_index("codeinseecommune")["commune"]
        g["commune"] = g["codeinseecommune"].map(names)
        gone_rows.append(g.assign(snapshot=y))
        rows.append({"Year": y, "ODRÉ snapshot onshore (MW)": o["MW"].sum(),
                     "current register, dated ≤ year (MW)": c["MW"].sum(),
                     "gone by commune (MW)": bal["gone"].sum(), "gone, capped by department (MW)": dep["gone capped"].sum(),
                     "communes": int(len(g)),
                     "Géorisques dismantled parks counted (MW)": mw_on(retired, day),
                     "GEM supplement ended rows counted (MW)": mw_on(sup_ret, day)})
    return pd.DataFrame(rows), pd.concat(gone_rows, ignore_index=True)


def spot_checks(gem: pd.DataFrame, phases: pd.DataFrame, sup_report: pd.DataFrame, odre: pd.DataFrame,
                communes: pd.DataFrame) -> list[str]:
    L = []
    up = lambda s: s.astype(str).str.upper()  # noqa: E731
    for title, pat in SPOT.items():
        L += [f"### {title}", ""]
        geo = phases[up(phases["Project Name"]).str.contains(pat) | up(phases["City"]).str.contains(pat)]
        gm = gem[up(gem["Project Name"]).str.contains(pat)]
        L.append("Géorisques parks:")
        L.append("")
        for _, r in geo.iterrows():
            L.append(f"- {r['Project Name']} ({r['Source ID']}): {r['Capacity (MW)']:.1f} MW, {r['Number of turbines']:.0f} × "
                     f"{r['Turbine model']}, {r['Status']}, start {r['Start date']:%Y-%m-%d}, "
                     f"({r['Latitude']:.4f}, {r['Longitude']:.4f}), communes {r['City']}; capacity rule: {r['Capacity rule']}"
                     if pd.notna(r["Start date"]) else
                     f"- {r['Project Name']} ({r['Source ID']}): {r['Capacity (MW)']:.1f} MW, {r['Status']}, no start; "
                     f"({r['Latitude']:.4f}, {r['Longitude']:.4f}), communes {r['City']}")
        if geo.empty:
            L.append("- none")
        L += ["", "GEM rows:", ""]
        for _, r in gm.iterrows():
            d = fs.haversine_km(r["Latitude"], r["Longitude"], geo["Latitude"].to_numpy(), geo["Longitude"].to_numpy()) if len(geo) else np.array([])
            s = sup_report[sup_report[fs.ID_COL] == r[fs.ID_COL]]
            verdict = ("not a candidate (undated or no coordinates)" if s.empty else
                       f"matched ({s['matched'].iloc[0]}: {s['source IDs'].iloc[0]}, {s['source MW'].iloc[0]:.1f} MW)"
                       if isinstance(s["matched"].iloc[0], str) else "kept as supplement")
            L.append(f"- {r['Project Name']} / {r['Phase Name']} ({r[fs.ID_COL]}): {r['Capacity (MW)']:.1f} MW, {r['Status']}, "
                     f"start {fmt(r['Start year'])}, ({r['Latitude']:.4f}, {r['Longitude']:.4f}); nearest Géorisques park "
                     f"{fmt(d.min(), 1) if len(d) else '–'} km; supplement: {verdict}")
        if gm.empty:
            L.append("- none")
        if len(geo):
            w = geo["Capacity (MW)"].to_numpy()
            lat, lon = np.average(geo["Latitude"], weights=w), np.average(geo["Longitude"], weights=w)
            o = odre_near(odre, communes, lat, lon, 5.0)
            L += ["", "ODRÉ (current register) onshore installations in communes within 5 km:", ""]
            L += [f"- {r['nominstallation']} ({r['nom']} {r['codeinseecommune']}, {r['km']:.1f} km): {r['MW']:.2f} MW, "
                  f"{r['date']:%Y-%m-%d}" if pd.notna(r["date"]) else
                  f"- {r['nominstallation']} ({r['nom']}): {r['MW']:.2f} MW, no date" for _, r in o.iterrows()] or ["- none"]
        L.append("")
    return L


# ------------------------------------------------------------------------------------ main

def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out_dir", type=Path)
    args = parser.parse_args(argv)
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)

    g_path, o_path = fg.snapshot_dir(), fg.odre_dir()
    date = g_path.name
    phases, park_rep = fg.build(g_path)
    rp = fg.repowering_report(park_rep, phases)
    gem = read_gem()
    added, sup_rep = supplement(gem, phases)
    communes = read_communes(o_path.name)
    odre_cur = read_odre(o_path, "current")
    odre_tot = odre_snapshot_totals(o_path)

    import weather_energy_monthly as wem

    others = {k: v for k, v in config.WIND_FLEET_SOURCES.items() if k != COUNTRY}
    before, _ = wem.load_wind_tracker(verbose=False, sources=others)
    after, _ = wem.load_wind_tracker(verbose=False)
    after_fr = after[after["Country/Area"] == COUNTRY]
    geo_only = after_fr[~after_fr["Source"].astype(str).str.endswith(SUPPLEMENT_TAG)]
    fleets = {"GEM (MW)": before, "Géorisques only (MW)": geo_only, "Géorisques + GEM supplement (MW)": after}
    official = official_tables.read_wind()
    official["Note"] = official["Note"].fillna("")
    tot = totals(fleets, official, odre_tot)
    gone, gone_rows = odre_gone(o_path, phases, added)
    by_year = supplement_by_year(added)

    park_rep.to_csv(out / "fr_georisques_parks.csv", index=False)
    rp.to_csv(out / "fr_georisques_repowering.csv", index=False)
    sup_rep.to_csv(out / "fr_gem_supplement_matching.csv", index=False)
    added.to_csv(out / "fr_gem_supplement_rows.csv", index=False)
    for comp, t in tot.items():
        t.to_csv(out / f"fr_totals_by_year_{comp}.csv", index=False)
    gone.to_csv(out / "fr_before_oreol.csv", index=False)
    gone_rows.to_csv(out / "fr_odre_not_in_current.csv", index=False)

    text = report(date, o_path.name, phases, park_rep, rp, added, sup_rep, by_year, tot, gone, gem, odre_cur, communes)
    (out / "fr_registers_qa.md").write_text(text, encoding="utf-8")
    print(text)


def report(date, odre_date, phases, rep, rp, added, sup_rep, by_year, tot, gone, gem, odre, communes) -> str:
    kept = rep[rep["dropped"].isna()]
    L = [f"# France: Géorisques {date}, ODRÉ {odre_date}", ""]
    L += ["## 1. Parks", ""]
    n_all = len(rep)
    L.append(f"{n_all} parks (one row per id_parc). Kept {len(kept)} ({kept['capacity'].sum():,.0f} MW); dropped "
             + "; ".join(f"{v}: {n}" for v, n in rep["dropped"].value_counts().items()) + ".")
    L += ["", "| Status | Parks | MW | Park MW as registered |", "|---|---:|---:|---:|"]
    for s, g in kept.groupby("status"):
        L.append(f"| {s} | {len(g)} | {fmt(g['capacity'].sum())} | {fmt(g['park MW'].sum())} |")
    L += ["", "Capacity rule (fleet_georisques docstring): turbines fixed to their model rating: "
          f"{int(kept['turbines fixed'].sum())} (turbine MW {kept['turbine MW (raw)'].sum():,.1f} → {kept['turbine MW'].sum():,.1f}).",
          "", "| Rule | Parks | MW |", "|---|---:|---:|"]
    for r, g in kept.groupby("rule"):
        L.append(f"| {r} | {len(g)} | {fmt(g['capacity'].sum(), 1)} |")
    d = kept[kept["rule"] != fg.RULE_TURBINES].copy()
    d["diff"] = (d["park MW"] - d["turbine MW"]).abs()
    L += ["", "Parks where park MW and turbine sum differ by more than 20 %:", "",
          "| Park | State | Park MW | Turbine sum | Turbines | Count × rating | ODRÉ | Used | Rule |", "|---|---|---:|---:|---:|---:|---:|---:|---|"]
    for _, r in d.sort_values("diff", ascending=False).iterrows():
        L.append(f"| {r['name']} ({r['id_parc']}) | {r['etat_parc']} | {fmt(r['park MW'], 1)} | {fmt(r['turbine MW'], 1)} | "
                 f"{r['turbines']} | {fmt(r['count x model rating'], 1)} | {fmt(r['ODRÉ MW'], 1)} | {fmt(r['capacity'], 1)} | {r['rule']} |")
    op = kept[kept["status"] == "operating"]
    L += ["", f"Operating: park MW as registered {op['park MW'].sum():,.1f}, after the rule {op['capacity'].sum():,.1f} MW "
          f"({op['capacity'].sum() - op['park MW'].sum():+,.1f})."]
    sae = kept[kept["start after dismantling"].astype(bool)]
    L += ["", f"Dismantled parks whose commissioning date is after the dismantling date (start dropped, never counted): "
          f"{len(sae)} parks, {sae['capacity'].sum():.1f} MW: "
          + "; ".join(f"{r['name']} ({r['capacity']:.1f} MW, start {r['start']:%Y-%m-%d}, dismantling {r['dismantling']:%Y-%m-%d})"
                      for _, r in sae.iterrows()) + "."]

    L += ["", "## 2. Repowering", "", "| Renouvellement | Handling | Parks | MW |", "|---|---|---:|---:|"]
    for (a, b), g in rp.groupby(["renouvellement", "handling"]):
        L.append(f"| {a} | {b} | {len(g)} | {fmt(g['MW'].sum(), 1)} |")

    cand = sup_rep
    L += ["", "## 3. GEM supplement", "",
          f"GEM onshore rows of France: {len(gem[fs.installation_bucket(gem['Installation Type']) == fs.ONSHORE])}; candidates (dated, with "
          f"coordinates): {len(cand)} ({cand['Capacity (MW)'].sum():,.0f} MW). Matched by row {int((cand['matched'] == 'row').sum())}, "
          f"by project {int((cand['matched'] == 'project').sum())}; kept as \"not in Géorisques\": {len(added)} rows "
          f"({pd.to_numeric(added['Capacity (MW)']).sum():,.1f} MW).", "",
          "MW of supplement rows in operation on 31 December:", "", "| Year | Rows | MW |", "|---|---:|---:|"]
    for _, r in by_year.iterrows():
        if r["Year"] % 5 == 0 or r["Year"] >= 2020:
            L.append(f"| {int(r['Year'])} | {int(r['rows'])} | {fmt(r['MW'], 1)} |")
    top = added.sort_values("Capacity (MW)", ascending=False).head(15)
    rule = fs.WIND_LOADERS[fg.NAME].supplement
    near_mw = np.array([phases["Capacity (MW)"].to_numpy()[fs.haversine_km(a, b, phases["Latitude"].to_numpy(),
                                                                            phases["Longitude"].to_numpy()) <= rule.radius_km].sum()
                        for a, b in zip(added["Latitude"], added["Longitude"])]) if len(added) else np.array([])
    amw = pd.to_numeric(added["Capacity (MW)"]).to_numpy() if len(added) else np.array([])
    L += ["", f"Supplement rows with no Géorisques park within {rule.radius_km:g} km: {int((near_mw == 0).sum())} "
          f"({amw[near_mw == 0].sum():,.1f} MW). Rows with some Géorisques capacity nearby but too little or too much "
          f"for the ±{rule.capacity_tolerance:.0%} test: {int((near_mw > 0).sum())} ({amw[near_mw > 0].sum():,.1f} MW); "
          f"upper bound of double counting (sum over rows of min(GEM MW, Géorisques MW within the radius)): "
          f"{np.minimum(amw, near_mw).sum():,.1f} MW."]
    L += ["", "Largest supplement rows (Géorisques MW within the radius: all parks with coordinates):", "",
          "| GEM row | MW | Status | Start | Lat, lon | Nearest Géorisques park | Géorisques parks / MW within 5 km |",
          "|---|---:|---|---:|---|---|---:|"]
    for _, r in top.iterrows():
        dd = fs.haversine_km(r["Latitude"], r["Longitude"], phases["Latitude"].to_numpy(), phases["Longitude"].to_numpy())
        j = int(np.nanargmin(dd))
        near = dd <= rule.radius_km
        L.append(f"| {r['Project Name']} / {r['Phase Name']} ({r[fs.ID_COL]}) | {r['Capacity (MW)']:.1f} | {r['Status']} | "
                 f"{int(r['Start year'])} | {r['Latitude']:.3f}, {r['Longitude']:.3f} | {phases['Project Name'].iloc[j]} "
                 f"({phases['Capacity (MW)'].iloc[j]:.1f} MW, {dd[j]:.1f} km) | {int(near.sum())} / "
                 f"{phases['Capacity (MW)'].to_numpy()[near].sum():.1f} |")
    L += ["", "ODRÉ spot checks of the three largest (current register, onshore, communes within 10 km):", ""]
    for _, r in top.head(3).iterrows():
        o = odre_near(odre, communes, r["Latitude"], r["Longitude"])
        L.append(f"- {r['Project Name']} ({r['Capacity (MW)']:.1f} MW, {int(r['Start year'])}): "
                 + ("; ".join(f"{x['nom']} {x['km']:.1f} km {x['MW']:.1f} MW {x['date']:%Y-%m-%d}" if pd.notna(x["date"]) else
                              f"{x['nom']} {x['MW']:.1f} MW" for _, x in o[o["MW"] >= 1].head(8).iterrows()) or "none ≥ 1 MW"))

    L += ["", "## 4. Totals (MW in operation on 31 December)", ""]
    for comp, t in tot.items():
        L += [f"### {comp}", ""]
        cols = [c for c in t.columns if c.endswith("(MW)")] + [c for c in OFFICIAL if c in t.columns] + [ODRE_COL]
        L.append("| Year | " + " | ".join(c.replace(" (MW)", "") for c in cols) + " | Ratio |")
        L.append("|---|" + "---:|" * (len(cols) + 1))
        for _, r in t.iterrows():
            L.append(f"| {int(r['Year'])} | " + " | ".join(fmt(r.get(c)) for c in cols) + f" | {fmt(r['Ratio'], 3)} |")
        L.append("")
    for comp in ("onshore", "offshore"):
        r = tot[comp].iloc[-1]
        last = list(c for c in tot[comp].columns if c.endswith("(MW)"))[-1]
        if r["Preferred"]:
            L.append(f"2025 {comp}: {r[last]:,.0f} MW vs {r['Preferred']} {r[r['Preferred']]:,.0f} MW, gap {r[last] - r[r['Preferred']]:+,.0f} MW.")

    L += ["", "## 5. Before OREOL (ODRÉ year-end snapshots)", "",
          "Onshore MW in service in each snapshot that the current register no longer lists (dismantled, or repowered with a "
          "new date), by commune balance (odre_gone docstring), and the dismantled MW the fleet still counts on that "
          "31 December. Early snapshots are incomplete.", "",
          "| Year | ODRÉ snapshot | Current register dated ≤ year | Gone by commune | Gone, capped by department | Communes | "
          "Géorisques dismantled counted | GEM supplement ended counted |",
          "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for _, r in gone.iterrows():
        L.append(f"| {int(r['Year'])} | {fmt(r['ODRÉ snapshot onshore (MW)'])} | {fmt(r['current register, dated ≤ year (MW)'])} | "
                 f"{fmt(r['gone by commune (MW)'], 1)} | {fmt(r['gone, capped by department (MW)'], 1)} | {int(r['communes'])} | "
                 f"{fmt(r['Géorisques dismantled parks counted (MW)'], 1)} | {fmt(r['GEM supplement ended rows counted (MW)'], 1)} |")

    L += ["", "## 6. Spot checks", ""]
    L += spot_checks(gem, phases, sup_rep, odre, communes)
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    main()
