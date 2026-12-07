#!/usr/bin/env python3
"""PV in Spain and France: the GEM rows with a TZ ID (CC BY-NC 4.0) and what open registers could
replace them. Assessment only: nothing here changes the fleet.

Reads GEM's solar tracker, Electra (<FLEET_REGISTER_DIR>/ES/electra/<date>/derived/electra_phases.parquet),
ODRÉ (FR/odre/<date>/derived/odre_current.parquet) and the geo.api.gouv.fr commune centres
(FR/geo_api_communes/<date>/communes.json), all written by scripts/fetch_es_registers.py and
scripts/fetch_fr_registers.py.

1. GEM: rows of the solar tracker whose "Other IDs (unit/phase)" contain "TZ", per start year, and
   their MW in the PV 2025 fleet (wind_fleet.in_pv_fleet_2025 with the country's PV statuses).
2. Registers: Electra PV (category b.1.1 in the registry number, or a solar name where the number has
   no category) and ODRÉ PV (filière Solaire), MW in service at the end of 2025 by size class.
3. Placement: how far a register installation would sit from its true place. Spain: Electra gives
   only the autonomous community; the capacity-weighted distance of GEM's non-TZ PV points to their
   community's capacity-weighted centre is the error of a community-centroid placement. France: ODRÉ
   gives the commune; the distance of GEM's non-TZ PV points to the nearest commune centre is the
   error of a commune-centroid placement (a lower bound: the nearest centre is not always the
   commune's own).

    python scripts/pv_es_fr_assessment.py OUTDIR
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
import fleet_es
import fleet_sources as fs
import wind_fleet
from es_registers_qa import fmt

END_2025 = pd.Timestamp("2025-12-31")
SOLAR_NAME_RE = re.compile(r"SOLAR|FOTOVOLT|\bFV\b|\bISF\b|\bHSF\b|\bPSF\b|HUERTO|\bPV\b|HELIO")
SIZE_BINS = [0, 0.036, 0.1, 0.25, 1.0, 5.0, 10.0, 50.0, np.inf]
SIZE_LABELS = ["< 36 kW", "36–100 kW", "100–250 kW", "0.25–1 MW", "1–5 MW", "5–10 MW", "10–50 MW", "≥ 50 MW"]


def latest(cc: str, source: str) -> Path:
    root = Path(config.FLEET_REGISTER_DIR) / cc / source
    return sorted(p for p in root.glob("????-??-??") if (p / "derived" / "DERIVED.json").is_file() or (p / "communes.json").is_file())[-1]


def read_gem_solar() -> pd.DataFrame:
    import weather_energy_monthly as wem

    g = wem._read_tracker_csv(config.SOLAR_TRACKER_CSV)
    g = fs.standardize(g[g["Country/Area"].isin(["Spain", "France"])], fs.PV, numeric=True)
    g["TZ"] = g["Other IDs (unit/phase)"].fillna("").astype(str).str.contains("TZ")
    fleet = np.zeros(len(g), dtype=bool)
    for c in ("Spain", "France"):
        m = (g["Country/Area"] == c).to_numpy()
        fleet[m] = wind_fleet.in_pv_fleet_2025(g[m], wem.pv_statuses(c))
    g["fleet_2025"] = fleet
    return g.reset_index(drop=True)


def electra_pv(path: Path) -> pd.DataFrame:
    """Electra's PV rows by fleet_es.electra_pv (which also leaves out solar-thermal names and
    cancelled registrations), with columns rule and in_2025."""
    e = fleet_es.electra_pv(pd.read_parquet(path / "derived" / "electra_phases.parquet"))
    e["rule"] = e["pv_rule"]
    e["in_2025"] = fleet_es.in_service_on(e, END_2025)
    return e


def odre_pv(path: Path) -> pd.DataFrame:
    o = pd.read_parquet(path / "derived" / "odre_current.parquet")
    o = o[o["filiere"] == "Solaire"].copy()
    o["date"] = o["datemiseenservice"].where(o["datemiseenservice"].notna(), o["dateraccordement"])
    o["MW"] = pd.to_numeric(o["puismaxinstallee"], errors="coerce") / 1000.0
    o["n"] = pd.to_numeric(o["nbinstallations"], errors="coerce").fillna(1)
    o["aggregated"] = o["n"] > 1
    o["in_2025"] = (o["regime"].fillna("") == "En service") & (o["date"].isna() | (o["date"] <= END_2025))
    return o


def read_communes(path: Path) -> pd.DataFrame:
    data = json.loads((path / "communes.json").read_text(encoding="utf-8"))
    return pd.DataFrame({"code": [c["code"] for c in data],
                         "lon": [c["centre"]["coordinates"][0] if c.get("centre") else np.nan for c in data],
                         "lat": [c["centre"]["coordinates"][1] if c.get("centre") else np.nan for c in data]}).dropna()


def weighted_quantiles(x: np.ndarray, w: np.ndarray, qs=(0.5, 0.9)) -> list[float]:
    ok = np.isfinite(x) & (w > 0)
    x, w = x[ok], w[ok]
    if not len(x):
        return [np.nan] * len(qs)
    o = np.argsort(x)
    cw = np.cumsum(w[o]) / w.sum()
    return [float(x[o][np.searchsorted(cw, q)]) for q in qs]


def es_community_error(g: pd.DataFrame) -> pd.DataFrame:
    es = g[(g["Country/Area"] == "Spain") & ~g["TZ"] & g["fleet_2025"]].copy()
    es["community"] = [fleet_es.community(s, p) for s, p in zip(es["State/Province"], es["Major area (prefecture, district)"])]
    rows = []
    for c, sub in es.groupby("community"):
        w = sub["Capacity (MW)"].to_numpy(dtype=float)
        lat, lon = np.average(sub["Latitude"], weights=w), np.average(sub["Longitude"], weights=w)
        d = fs.haversine_km(sub["Latitude"].to_numpy(), sub["Longitude"].to_numpy(), lat, lon)
        q50, q90 = weighted_quantiles(d, w)
        rows.append({"community": c, "rows": len(sub), "MW": w.sum(), "median km": q50, "p90 km": q90, "d": d, "w": w})
    allw = np.concatenate([r["w"] for r in rows])
    alld = np.concatenate([r["d"] for r in rows])
    q50, q90 = weighted_quantiles(alld, allw)
    out = pd.DataFrame([{k: v for k, v in r.items() if k not in ("d", "w")} for r in rows]).sort_values("MW", ascending=False)
    out.attrs["all"] = (q50, q90)
    return out


def fr_commune_error(g: pd.DataFrame, communes: pd.DataFrame) -> tuple[float, float]:
    fr = g[(g["Country/Area"] == "France") & ~g["TZ"] & g["fleet_2025"]]
    lat, lon = communes["lat"].to_numpy(), communes["lon"].to_numpy()
    d = np.array([fs.haversine_km(a, b, lat, lon).min() for a, b in zip(fr["Latitude"], fr["Longitude"])])
    return tuple(weighted_quantiles(d, fr["Capacity (MW)"].to_numpy(dtype=float)))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out_dir", type=Path)
    args = parser.parse_args(argv)
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)

    g = read_gem_solar()
    e_path, o_path, c_path = latest("ES", "electra"), latest("FR", "odre"), latest("FR", "geo_api_communes")
    e = electra_pv(e_path)
    o = odre_pv(o_path)
    communes = read_communes(c_path)
    es_err = es_community_error(g)
    fr_err = fr_commune_error(g, communes)

    L = ["# PV in Spain and France: GEM TZ rows and open replacements", "",
         f"GEM solar tracker {fs.gem_source_label(config.SOLAR_TRACKER_CSV)}; Electra {e_path.name}; ODRÉ {o_path.name} "
         f"(current register); communes {c_path.name}.", "", "## 1. GEM rows with a TZ ID (CC BY-NC 4.0)", "",
         "| Country | Rows | MW (all statuses) | PV 2025 fleet: rows | PV 2025 fleet: MW | Share of the country's PV 2025 fleet | Rating |",
         "|---|---:|---:|---:|---:|---:|---|"]
    for c in ("Spain", "France"):
        sub = g[g["Country/Area"] == c]
        tz = sub[sub["TZ"]]
        f_all = sub.loc[sub["fleet_2025"], "Capacity (MW)"].sum()
        f_tz = tz.loc[tz["fleet_2025"], "Capacity (MW)"]
        L.append(f"| {c} | {len(tz)} | {fmt(tz['Capacity (MW)'].sum())} | {int(tz['fleet_2025'].sum())} | {fmt(f_tz.sum())} | "
                 f"{f_tz.sum() / f_all:.0%} of {fmt(f_all)} MW | "
                 + ", ".join(f"{k} {v}" for k, v in tz["Capacity Rating"].value_counts().items()) + " |")
    L += ["", "PV 2025 fleet TZ rows by start year (MW; rows):", "", "| Start year | Spain | France |", "|---|---:|---:|"]
    by = {}
    for c in ("Spain", "France"):
        tz = g[(g["Country/Area"] == c) & g["TZ"] & g["fleet_2025"]]
        yr = tz["Start year"].where(tz["Start year"].notna(), -1).astype(int)
        by[c] = tz.groupby(yr)["Capacity (MW)"].agg(["sum", "size"])
    years = sorted(set(by["Spain"].index) | set(by["France"].index))
    for y in years:
        cells = [f"{fmt(by[c]['sum'].get(y, 0))} ({int(by[c]['size'].get(y, 0))})" for c in ("Spain", "France")]
        L.append(f"| {'undated' if y < 0 else y} | " + " | ".join(cells) + " |")
    pd.concat({c: by[c] for c in by}, names=["country", "start year"]).to_csv(out / "pv_tz_rows_by_year.csv")
    g[g["TZ"]].to_csv(out / "pv_tz_rows.csv", index=False)

    L += ["", "## 2. Electra PV (Spain)", "",
          "PV rows: registry category b.1.1, or no category and a solar word in the name (SOLAR, FOTOVOLT, FV, ISF, HSF, PSF, "
          "HUERTO, PV, HELIO). Location: autonomous community only. In service at the end of 2025 (commissioned, no "
          "FECHABAJA, not cancelled):", "", "| Size | Rows | MW | dated MW |", "|---|---:|---:|---:|"]
    es25 = e[e["in_2025"]].copy()
    es25["size"] = pd.cut(es25["mw"], SIZE_BINS, labels=SIZE_LABELS, right=False)
    for s, sub in es25.groupby("size", observed=True):
        L.append(f"| {s} | {len(sub)} | {fmt(sub['mw'].sum())} | {fmt(sub.loc[sub['start'].notna(), 'mw'].sum())} |")
    L.append(f"| all | {len(es25)} | {fmt(es25['mw'].sum())} | {fmt(es25.loc[es25['start'].notna(), 'mw'].sum())} |")
    L += ["", "By rule (MW in service end-2025): " + "; ".join(f"{k} {fmt(v)}" for k, v in es25.groupby("rule")["mw"].sum().items())
          + f". Rows without a community: {int(es25['community'].isna().sum())} ({fmt(es25.loc[es25['community'].isna(), 'mw'].sum())} MW).",
          "", "Placement error of a community-centroid placement (capacity-weighted distance of GEM's non-TZ PV 2025 points to "
          f"their community's weighted centre): median {es_err.attrs['all'][0]:.0f} km, p90 {es_err.attrs['all'][1]:.0f} km.", "",
          "| Community | GEM non-TZ rows | MW | median km | p90 km | Electra PV ≥ 1 MW in service (MW) |", "|---|---:|---:|---:|---:|---:|"]
    big = es25[es25["mw"] >= 1].groupby("community")["mw"].sum()
    for _, r in es_err.iterrows():
        L.append(f"| {r['community']} | {r['rows']} | {fmt(r['MW'])} | {r['median km']:.0f} | {r['p90 km']:.0f} | {fmt(big.get(r['community'], np.nan))} |")
    es25.drop(columns=["size"]).to_csv(out / "pv_electra_in_service_2025.csv", index=False)

    L += ["", "## 3. ODRÉ PV (France)", "",
          "Rows of the current register, filière Solaire, in service with a date on or before 31 December 2025 (or no date). "
          "Installations below 36 kW are aggregated per commune (nbinstallations > 1, no date).", "",
          "| Size (per row) | Rows | Installations | MW | dated MW | aggregated MW |", "|---|---:|---:|---:|---:|---:|"]
    fr25 = o[o["in_2025"]].copy()
    fr25["size"] = pd.cut(fr25["MW"] / fr25["n"], SIZE_BINS, labels=SIZE_LABELS, right=False)
    for s, sub in fr25.groupby("size", observed=True):
        L.append(f"| {s} | {len(sub)} | {int(sub['n'].sum())} | {fmt(sub['MW'].sum())} | {fmt(sub.loc[sub['date'].notna(), 'MW'].sum())} | "
                 f"{fmt(sub.loc[sub['aggregated'], 'MW'].sum())} |")
    L.append(f"| all | {len(fr25)} | {int(fr25['n'].sum())} | {fmt(fr25['MW'].sum())} | {fmt(fr25.loc[fr25['date'].notna(), 'MW'].sum())} | "
             f"{fmt(fr25.loc[fr25['aggregated'], 'MW'].sum())} |")
    known = fr25["codeinseecommune"].isin(communes["code"])
    ge36 = fr25[~fr25["aggregated"] & (fr25["MW"] >= 0.036)]
    ge1 = fr25[~fr25["aggregated"] & (fr25["MW"] >= 1)]
    L += ["", f"Rows whose commune code has a centre in geo.api.gouv.fr: {known.mean():.1%} of rows, "
          f"{fr25.loc[known, 'MW'].sum() / fr25['MW'].sum():.1%} of MW (the rest are old commune codes or overseas).",
          f"Individual installations ≥ 36 kW: {len(ge36)} rows, {fmt(ge36['MW'].sum())} MW ({fmt(ge36.loc[ge36['date'].notna(), 'MW'].sum())} MW dated); "
          f"≥ 1 MW: {len(ge1)} rows, {fmt(ge1['MW'].sum())} MW.",
          f"Placement error of a commune-centroid placement (capacity-weighted distance of GEM's non-TZ PV 2025 points to the nearest "
          f"commune centre, a lower bound): median {fr_err[0]:.1f} km, p90 {fr_err[1]:.1f} km."]
    fr25.drop(columns=["size"])[["nominstallation", "codeinseecommune", "commune", "codedepartement", "MW", "n", "date", "regime",
                                 "technologie"]].to_csv(out / "pv_odre_in_service_2025.csv", index=False)

    text = "\n".join(L) + "\n"
    (out / "pv_es_fr_assessment.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
