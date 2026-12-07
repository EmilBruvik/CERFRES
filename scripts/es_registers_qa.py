#!/usr/bin/env python3
"""Spain: match GEM's wind rows to the Electra register and the Castilla y León files, and report.

Reads GEM's wind tracker (Spain), Electra (<FLEET_REGISTER_DIR>/ES/electra/<date>/derived/) and the
Castilla y León tables (ES/jcyl/<date>/derived/) written by scripts/fetch_es_registers.py. No
weather data. Matching rules: fleet_es.match_gem.

1. Undated operating GEM rows -> Electra: matched / ambiguous / unmatched, with the proposed
   corrections (Start year; End date where Electra has a FECHABAJA for every matched phase). A
   match whose Electra phases are also matched by a dated GEM row is reported as a possible
   duplicate and gets no correction.
2. Dated operating GEM rows -> Electra: start-year differences (report only).
3. Castilla y León: GEM rows of the region -> CyL farms (registry code via Electra, else name and
   capacity), distance from the GEM point to the CyL turbine centroid, date differences, and the
   MW a regional replacement would change per year.
4. Electra wind installations of at least 10 MW in service at the end of 2025 that match no GEM
   row of Spain (any status).
5. Spain per year against the official values, before and after the corrections.

    python scripts/es_registers_qa.py OUTDIR [--date 2026-12-05] [--write-corrections]

--write-corrections replaces the Electra rows of data/wind_fleet_corrections.csv (Source starting
with "MITECO Electra") by the proposed ones; other rows are kept.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import official_tables
import fleet_es
import wind_fleet

YEARS = range(2000, 2026)
END_2025 = pd.Timestamp("2025-12-31")
BIG_MW = 10.0
GEM_COLS = ["Project Name", "Phase Name", "Capacity (MW)", "Status", "Start year", "Retired year", "State/Province",
            "Major area (prefecture, district)", "Local area (taluk, county)", "Latitude", "Longitude",
            "Installation Type", "GEM phase ID"]


def read_gem_spain() -> pd.DataFrame:
    import weather_energy_monthly as wem

    gem = pd.concat([wem._read_tracker_csv(config.WIND_TRACKER_CSV), wem._read_tracker_csv(config.WIND_TRACKER_BELOW_CSV)],
                    ignore_index=True)
    es = gem[gem["Country/Area"] == fleet_es.COUNTRY].copy()
    for c in ("Capacity (MW)", "Start year", "Retired year", "Latitude", "Longitude"):
        es[c] = pd.to_numeric(es[c], errors="coerce")
    return es


def snapshot(source: str, date: str | None) -> Path:
    root = Path(config.FLEET_REGISTER_DIR) / "ES" / source
    if date:
        return root / date
    return sorted(p for p in root.glob("????-??-??") if (p / "derived" / "DERIVED.json").is_file())[-1]


def read_cyl(path: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    farms = pd.read_csv(path / "derived" / "jcyl_farms.csv", parse_dates=["start"])
    turbines = pd.read_csv(path / "derived" / "jcyl_turbines.csv", parse_dates=["start"])
    farms["registry_key"] = farms["registry"].map(fleet_es.registry_key)
    farms["province_key"] = farms["province"].map(fleet_es.key)
    farms["name_base"] = farms["name_base"].fillna("")
    turbines["registry_key"] = turbines["registry"].map(fleet_es.registry_key)
    return farms, turbines


def fmt(x, d=0) -> str:
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return ""
    return f"{x:,.{d}f}".replace(",", " ")


def _join(values) -> str:
    return " | ".join(str(v) for v in values if isinstance(v, str) or (v is not None and pd.notna(v)))


def is_operating(gem: pd.DataFrame) -> pd.Series:
    return gem["Status"] == "operating"


# ------------------------------------------------------------------------------------ 1. undated

def undated_matches(gem: pd.DataFrame, electra: pd.DataFrame, farms: pd.DataFrame, label: str
                    ) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(match table of the undated operating rows, proposed corrections)."""
    op = gem[is_operating(gem)]
    undated = op[op["Start year"].isna()]
    dated = op[op["Start year"].notna()]
    m_und = fleet_es.match_gem(undated, electra, farms)
    m_dat = fleet_es.match_gem(dated, electra, farms)
    used = {}
    for gid, rows in zip(m_dat["GEM phase ID"], m_dat["electra_rows"]):
        if isinstance(rows, str):
            for r in rows.split(";"):
                used.setdefault(r, gid)
    dup = []
    for rows in m_und["electra_rows"]:
        hits = sorted({used[r] for r in rows.split(";") if r in used}) if isinstance(rows, str) else []
        dup.append(";".join(hits) if hits else None)
    m_und["duplicate_of"] = dup

    # A row whose matched phases all ended: does the same base have a phase still in service?
    live_bases = set((electra.loc[fleet_es.in_service_on(electra, END_2025), "community"].fillna("?") + "|"
                      + electra.loc[fleet_es.in_service_on(electra, END_2025), "name_base"]))
    corr = []
    for _, r in m_und.iterrows():
        if r["match"] != fleet_es.CONFIDENT:
            continue
        if isinstance(r["duplicate_of"], str) and r["duplicate_of"]:
            continue
        rows = electra.set_index("row").loc[[int(x) for x in r["electra_rows"].split(";")]]
        live = rows[rows["mw"] > 0]
        parts = [f"{n} (registry {reg if isinstance(reg, str) else 'none'}, phase {int(p) if pd.notna(p) else '?'}, "
                 f"{kw:,.0f} kW, in service {s:%Y-%m-%d}" if pd.notna(s) else
                 f"{n} (registry {reg if isinstance(reg, str) else 'none'}, {kw:,.0f} kW, no commissioning date"
                 for n, reg, p, kw, s in zip(live["name"], live["registry"], live["phase_no"], live["mw"] * 1000,
                                             live["start"])]
        parts = [p + (f", decommissioned {e:%Y-%m-%d})" if pd.notna(e) else ")") for p, e in zip(parts, live["end"])]
        pool = "" if r["how"].startswith("wind") else " Electra row not classified as wind by the rule (plain name); technology from GEM."
        note = (f"Electra {r['community']}: " + "; ".join(parts) + f". Sum {r['electra_mw']:.2f} MW vs GEM "
                f"{r['Capacity (MW)']:g} MW; matched on {r['how'].split(': ', 1)[1]}, name score {r['score']:.2f}.{pool}")
        if pd.notna(r["start"]):
            if not r["all_dated"]:
                note += " Some matched phases have no commissioning date; the earliest date is used."
            corr.append({"GEM phase ID": r["GEM phase ID"], "Project": r["Project Name"], "Country": fleet_es.COUNTRY,
                         "Field": "Start year", "Value": str(int(r["start"].year)), "Source": label, "Note": note})
        # An end only for phases that were commissioned: Electra also gives FECHABAJA to rows that
        # never had a commissioning date (e.g. Catalan farms re-registered in 2002-2004).
        if pd.notna(r["end"]) and pd.notna(r["start"]):
            key = f"{r['community']}|{fleet_es.gem_base(r['Project Name'])}"
            if key in live_bases:
                m_und.loc[_, "note"] = (str(r["note"]) + " Electra phases decommissioned, but the same name has a "
                                        "phase in service: no End date.").strip()
            else:
                corr.append({"GEM phase ID": r["GEM phase ID"], "Project": r["Project Name"],
                             "Country": fleet_es.COUNTRY, "Field": "End date", "Value": f"{r['end']:%Y-%m-%d}",
                             "Source": label, "Note": "FECHABAJA of every matched Electra phase; latest: "
                             f"{r['end']:%Y-%m-%d}. " + note})
    return m_und, pd.DataFrame(corr, columns=wind_fleet.CORRECTION_COLUMNS), m_dat


# ------------------------------------------------------------------------------------ 3. CyL

def cyl_pseudo_electra(farms: pd.DataFrame) -> pd.DataFrame:
    """The CyL farm list in parse_electra's columns, so match_gem can match GEM rows to it."""
    return pd.DataFrame({
        "row": np.arange(len(farms)), "name": farms["name"], "mw": farms["kw"] / 1000.0, "start": farms["start"],
        "end": pd.NaT, "registry": farms["registry"], "community": "Castilla y León",
        "name_base": farms["name_base"].fillna(""), "name_phase": farms["name_phase"].where(farms["name_phase"].notna(), None),
        "phase_no": np.nan, "is_wind": True, "wind_rule": fleet_es.RULE_REGISTRY, "kw_gross": farms["kw"],
    })


def farm_centroids(farms: pd.DataFrame, turbines: pd.DataFrame) -> pd.DataFrame:
    """Per CyL farm (index of farms): capacity-weighted centroid of its turbines in the shapefile,
    found by registry code, else (farms without a code) by name and province."""
    tb = turbines.assign(base=turbines["farm"].map(lambda n: fleet_es.normalize_name(n)),
                         prov=turbines["province"].map(fleet_es.key))
    rows = []
    for i, f in farms.iterrows():
        if f["registry_key"]:
            t = tb[tb["registry_key"] == f["registry_key"]]
        else:
            t = tb[(tb["base"] == fleet_es.normalize_name(f["name"])) & (tb["prov"] == f["province_key"])]
        if len(t):
            w = t["unit_kw"].to_numpy(dtype=float)
            rows.append({"farm": i, "t_lat": np.average(t["lat"], weights=w), "t_lon": np.average(t["lon"], weights=w),
                         "t_mw": w.sum() / 1000, "t_n": len(t), "t_start": t["start"].min()})
    return pd.DataFrame(rows).set_index("farm")


def cyl_check(gem: pd.DataFrame, m_all: pd.DataFrame, farms: pd.DataFrame, turbines: pd.DataFrame
              ) -> pd.DataFrame:
    """One row per operating GEM row in Castilla y León with its CyL farms, distance and dates."""
    comm = [fleet_es.community(s, p) for s, p in zip(gem["State/Province"], gem["Major area (prefecture, district)"])]
    cyl_gem = gem[(np.array(comm, dtype=object) == "Castilla y León") & is_operating(gem).to_numpy()]
    m_all = m_all.loc[m_all.index.intersection(cyl_gem.index)]
    farms = farms.reset_index(drop=True)
    pseudo = cyl_pseudo_electra(farms)
    by_name = fleet_es.match_gem(cyl_gem, pseudo)
    cent = farm_centroids(farms, turbines)
    codes = {k: i for i, k in enumerate(farms["registry_key"]) if k}
    out = []
    for idx, g in cyl_gem.iterrows():
        rows, how = [], None
        if idx in m_all.index and m_all.at[idx, "match"] == fleet_es.CONFIDENT and isinstance(m_all.at[idx, "registry"], str):
            cand = [fleet_es.registry_key(r) for r in m_all.at[idx, "registry"].split("|")]
            rows = [codes[r] for r in cand if r and r in codes]
            how = "registry via Electra" if rows else None
        if not rows and by_name.at[idx, "match"] == fleet_es.CONFIDENT:
            rows = [int(x) for x in by_name.at[idx, "electra_rows"].split(";")]
            how = "name and capacity"
        f = farms.iloc[sorted(set(rows))] if rows else farms.iloc[0:0]
        t = cent.loc[cent.index.intersection(f.index)] if rows else cent.iloc[0:0]
        rec = {"GEM phase ID": g["GEM phase ID"], "Project": g["Project Name"], "Phase": g["Phase Name"],
               "GEM MW": g["Capacity (MW)"], "GEM start year": g["Start year"], "GEM lat": g["Latitude"],
               "GEM lon": g["Longitude"], "How": how, "CyL farms": _join(f["name"]),
               "CyL registry": _join(f["registry"]), "CyL MW": f["kw"].sum() / 1000 if len(f) else np.nan,
               "GEM province": g["Major area (prefecture, district)"], "GEM location accuracy": g.get("Location accuracy"),
               "CyL province": _join(dict.fromkeys(f["province"])), "CyL municipality": _join(f["municipality"]),
               "CyL start": f["start"].min() if len(f) else pd.NaT,
               "Turbine MW": t["t_mw"].sum() if len(t) else np.nan}
        if len(t):
            w = t["t_mw"].to_numpy()
            lat = np.average(t["t_lat"], weights=w)
            lon = np.average(t["t_lon"], weights=w)
            import fetch_fr_registers as ffr
            rec.update({"Turbine lat": lat, "Turbine lon": lon,
                        "Distance (km)": float(ffr.haversine_km(g["Latitude"], g["Longitude"], lat, lon))})
        out.append(rec)
    res = pd.DataFrame(out)
    res["Year difference (GEM - CyL)"] = res["GEM start year"] - pd.to_datetime(res["CyL start"]).dt.year
    return res


def cyl_replacement(kept: pd.DataFrame, farms: pd.DataFrame, turbines: pd.DataFrame) -> pd.DataFrame:
    """MW in operation on 31 December per year: GEM (patched) in Castilla y León, the CyL turbines
    (shapefile, by turbine date) plus the list's farms that are not in the shapefile, and the list."""
    es = kept[kept["Country/Area"] == fleet_es.COUNTRY]
    comm = np.array([fleet_es.community(s, p) for s, p in zip(es["State/Province"], es["Major area (prefecture, district)"])],
                    dtype=object)
    cyl = es[comm == "Castilla y León"]
    mw = pd.to_numeric(cyl["Capacity (MW)"], errors="coerce").fillna(0).to_numpy()
    farms = farms.reset_index(drop=True)
    missing = farms[~farms.index.isin(farm_centroids(farms, turbines).index)]
    rows = []
    for y in YEARS:
        day = pd.Timestamp(f"{y}-12-31")
        gem_mw = mw[wind_fleet.operating_on(cyl, day)].sum()
        t_mw = turbines.loc[turbines["start"] <= day, "unit_kw"].sum() / 1000
        t_mw += missing.loc[missing["start"] <= day, "kw"].sum() / 1000
        l_mw = farms.loc[farms["start"] <= day, "kw"].sum() / 1000
        rows.append({"Year": y, "GEM patched (MW)": gem_mw, "CyL turbines + unmapped farms (MW)": t_mw,
                     "CyL farm list (MW)": l_mw, "Change if replaced (MW)": t_mw - gem_mw})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------------------------ 4. Electra not in GEM

def electra_not_in_gem(electra: pd.DataFrame, gem: pd.DataFrame) -> pd.DataFrame:
    live = electra[fleet_es.in_service_on(electra, END_2025) & electra["is_wind"] & (electra["mw"] > 0)]
    inst = live.groupby(["community", "name_base"], dropna=False).agg(
        mw=("mw", "sum"), names=("name", lambda s: " | ".join(dict.fromkeys(s.astype(str)))),
        registry=("registry", lambda s: " | ".join(dict.fromkeys(x for x in s if isinstance(x, str)))),
        first=("start", "min"), rows=("row", "size")).reset_index()
    inst = inst[inst["mw"] >= BIG_MW]
    gem_c = [fleet_es.community(s, p) for s, p in zip(gem["State/Province"], gem["Major area (prefecture, district)"])]
    gem_b = [fleet_es.gem_base(n) for n in gem["Project Name"]]
    keep = []
    for _, r in inst.iterrows():
        best = 0.0
        for c, b in zip(gem_c, gem_b):
            if c is not None and c != r["community"]:
                continue
            best = max(best, fleet_es.name_similarity(r["name_base"], b))
            if best >= fleet_es.NAME_MIN:
                break
        keep.append(best < fleet_es.NAME_MIN)
    return inst[np.array(keep, dtype=bool)].sort_values("mw", ascending=False)


# ------------------------------------------------------------------------------------ 5. totals

def spain_totals(kept: pd.DataFrame, official: pd.DataFrame) -> pd.DataFrame:
    es = (kept["Country/Area"] == fleet_es.COUNTRY).to_numpy()
    return wind_fleet.compare_to_official(kept, official[official["Country"] == fleet_es.COUNTRY], {"ES": es}, YEARS)


OFFICIAL_ORDER = ("REE", "Energy-Charts", "ENTSO-E NGC")


def yearly_table(fleets: dict[str, pd.DataFrame], official: pd.DataFrame, country: str, code: str,
                 component: str = "total") -> pd.DataFrame:
    """MW in operation on 31 December of each year for each named fleet, and the official values
    whose fleet date (wind_fleet.fleet_date) is that day, by source; ratio of the last fleet to the
    preferred value (national, then Energy-Charts, then ENTSO-E)."""
    col = {"total": "Total (MW)", "onshore": "Onshore (MW)", "offshore": "Offshore (MW)"}[component]
    off = official[(official["Area"] == code)].copy()
    off["fleet_year"] = off["As of"].map(lambda d: wind_fleet.fleet_date(d).year)
    off["day_ok"] = off["As of"].map(lambda d: (wind_fleet.fleet_date(d).month, wind_fleet.fleet_date(d).day) == (12, 31))
    off = off[off["day_ok"] & ~off["Note"].str.startswith(wind_fleet.NOT_FOR_QA)]
    if component == "total":
        vals = off["Total (MW)"].where(off["Total (MW)"].notna(), off["Onshore (MW)"] + off["Offshore (MW)"].fillna(0))
    else:
        vals = off[col]
    off = off.assign(value=vals)
    rows = []
    for y in YEARS:
        day = pd.Timestamp(f"{y}-12-31")
        rec = {"Year": y}
        for name, df in fleets.items():
            sub = df[df["Country/Area"] == country]
            mw = pd.to_numeric(sub["Capacity (MW)"], errors="coerce").fillna(0).to_numpy()
            on = wind_fleet.operating_on(sub, day)
            if component != "total":
                offshore = sub["Installation Type"].astype(str).str.lower().str.contains("offshore").to_numpy()
                on = on & (offshore if component == "offshore" else ~offshore)
            rec[name] = float(mw[on].sum())
        o = off[off["fleet_year"] == y]
        pref = None
        for s, v in zip(o["Source"], o["value"]):
            if pd.notna(v):
                rec[s] = float(v)
        for s in sorted(rec.keys() - {"Year"} - set(fleets), key=lambda s: (wind_fleet.source_rank(s), s)):
            pref = pref or s
        rec["Preferred"] = pref
        last = list(fleets)[-1]
        rec["Ratio"] = rec[last] / rec[pref] if pref and rec[pref] > 0 else np.nan
        rows.append(rec)
    return pd.DataFrame(rows)


def load_kept(corrections: pd.DataFrame) -> pd.DataFrame:
    import weather_energy_monthly as wem

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "corrections.csv"
        corrections.to_csv(path, index=False)
        kept, _ = wem.load_wind_tracker(corrections_path=path, verbose=False)
    return kept


# ------------------------------------------------------------------------------------ report

def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--date", default=None, help="snapshot date of both registers (default: latest)")
    parser.add_argument("--write-corrections", action="store_true")
    args = parser.parse_args(argv)
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)

    e_snap, j_snap = snapshot("electra", args.date), snapshot("jcyl", args.date)
    label = f"{fleet_es.ELECTRA_LABEL} {e_snap.name}"
    electra = pd.read_parquet(e_snap / "derived" / "electra_phases.parquet")
    farms, turbines = read_cyl(j_snap)
    gem = read_gem_spain()

    # Precision of the wind rule in Castilla y León: rule rows vs the CyL list (same registry code).
    cyl_e = electra[electra["community"] == "Castilla y León"]
    cyl_e_reg = cyl_e["registry"].map(fleet_es.registry_key)
    cyl_codes = set(farms["registry_key"]) - {""}
    in_list = cyl_e_reg.isin(cyl_codes)
    live = fleet_es.in_service_on(cyl_e, END_2025) & (cyl_e["mw"] > 0).to_numpy()
    e_codes = set(cyl_e_reg) - {""}
    e_wind_codes = set(cyl_e_reg[cyl_e["is_wind"]]) - {""}
    # Rule rows in service whose code is not on the CyL list: on the list by name?
    cyl_bases = list(farms["name_base"])
    by_name = cyl_e["name_base"].map(lambda b: any(fleet_es.name_similarity(b, c) >= fleet_es.NAME_MIN for c in cyl_bases))
    not_listed = cyl_e[cyl_e["is_wind"] & live & ~in_list & ~by_name.to_numpy()]
    prec = {
        "rule wind rows in service": int((cyl_e["is_wind"] & live).sum()),
        "rule wind MW in service": float(cyl_e.loc[cyl_e["is_wind"] & live, "mw"].sum()),
        "of which in the CyL list (registry)": float(cyl_e.loc[cyl_e["is_wind"] & live & in_list, "mw"].sum()),
        "of which in the CyL list by name only": float(cyl_e.loc[cyl_e["is_wind"] & live & ~in_list & by_name.to_numpy(), "mw"].sum()),
        "rule wind in service not in the CyL list": not_listed[["name", "registry", "mw", "start", "wind_rule"]],
        "CyL list rows found in Electra (registry)": int(farms["registry_key"].isin(e_codes).sum()),
        "CyL list MW found in Electra": float(farms.loc[farms["registry_key"].isin(e_codes), "kw"].sum() / 1000),
        "CyL list MW whose Electra rows the rule calls wind": float(farms.loc[farms["registry_key"].isin(
            e_wind_codes), "kw"].sum() / 1000),
        "Electra rows of CyL-list codes not called wind": cyl_e.loc[in_list & ~cyl_e["is_wind"] & live,
                                                                    ["name", "registry", "mw", "wind_rule"]],
    }

    m_und, corr, m_dat = undated_matches(gem, electra, farms, label)
    corr.to_csv(out / "es_proposed_corrections.csv", index=False, lineterminator="\n")
    m_und.to_csv(out / "es_undated_matches.csv", index=False, lineterminator="\n", date_format="%Y-%m-%d")

    # 2. Dated rows.
    d = m_dat[m_dat["match"] == fleet_es.CONFIDENT].copy()
    d["Electra year"] = d["start"].dt.year
    d["Difference (GEM - Electra)"] = d["Start year"] - d["Electra year"]
    d.to_csv(out / "es_dated_matches.csv", index=False, lineterminator="\n", date_format="%Y-%m-%d")

    # Corrections and totals.
    base_corr = wind_fleet.read_corrections(config.WIND_FLEET_CORRECTIONS_CSV)
    base_corr = base_corr[~base_corr["Source"].str.startswith(fleet_es.ELECTRA_LABEL)]
    new_corr = pd.concat([base_corr, corr], ignore_index=True)
    if args.write_corrections:
        new_corr.to_csv(config.WIND_FLEET_CORRECTIONS_CSV, index=False, lineterminator="\n")
        print(f"Wrote {len(corr)} Electra corrections ({len(new_corr)} in all) to {config.WIND_FLEET_CORRECTIONS_CSV}")
    official = official_tables.read_wind()
    kept_before = load_kept(base_corr)
    kept_after = load_kept(new_corr)
    spain_totals(kept_after, official).to_csv(out / "es_totals_qa.csv", index=False, lineterminator="\n")
    tot = yearly_table({"GEM before patch (MW)": kept_before, "GEM patched (MW)": kept_after}, official,
                       fleet_es.COUNTRY, "ES")
    tot.to_csv(out / "es_totals_by_year.csv", index=False, lineterminator="\n")

    # 3. CyL.
    op = gem[is_operating(gem)]
    m_all = pd.concat([m_und, m_dat])
    # Use start years after the patch for the date comparison.
    gem_after = op.copy()
    applied = corr[corr["Field"] == "Start year"].set_index("GEM phase ID")["Value"].astype(float)
    fill = gem_after["Start year"].isna() & gem_after["GEM phase ID"].isin(applied.index)
    if fill.any():
        gem_after.loc[fill, "Start year"] = gem_after.loc[fill, "GEM phase ID"].map(applied).astype(float)
    cyl = cyl_check(gem_after, m_all, farms, turbines)
    cyl.to_csv(out / "es_cyl_check.csv", index=False, lineterminator="\n", date_format="%Y-%m-%d")
    repl = cyl_replacement(kept_after, farms, turbines)
    repl.to_csv(out / "es_cyl_replacement.csv", index=False, lineterminator="\n")

    # 4. Electra not in GEM.
    missing = electra_not_in_gem(electra, gem)
    missing.to_csv(out / "es_electra_not_in_gem.csv", index=False, lineterminator="\n", date_format="%Y-%m-%d")

    md = report(gem, electra, m_und, corr, d, cyl, repl, missing, tot, prec, label, e_snap, j_snap, farms, turbines)
    (out / "es_registers_qa.md").write_text(md, encoding="utf-8")
    print(md)


def report(gem, electra, m_und, corr, d, cyl, repl, missing, tot, prec, label, e_snap, j_snap, farms, turbines) -> str:
    L = [f"# Spain: GEM wind rows against Electra and Castilla y León ({label})", "",
         f"Written by `scripts/es_registers_qa.py`. Electra: `{e_snap}`; Castilla y León: `{j_snap}`.", ""]

    # Rule.
    live = fleet_es.in_service_on(electra, END_2025) & (electra["mw"] > 0).to_numpy()
    w = electra["is_wind"]
    L += ["## Electra wind rule", "",
          f"Rows found: {int(w.sum())} of {len(electra)} ({fmt(electra.loc[w, 'mw'].sum())} MW, all dates and "
          f"states); in service at the end of 2025: {int((w & live).sum())} rows, {fmt(electra.loc[w & live, 'mw'].sum())} MW "
          f"(REE 33 274 MW).", "",
          "| Rule | Rows | MW in service end-2025 |", "|---|---:|---:|"]
    for rule, g in electra.groupby("wind_rule"):
        L.append(f"| {rule} | {len(g)} | {fmt(g.loc[live[g.index], 'mw'].sum())} |")
    L += ["", "Check in Castilla y León (the CyL list is wind only; registry codes are shared):", "",
          f"- rule wind rows in service: {prec['rule wind rows in service']}, {fmt(prec['rule wind MW in service'])} MW, "
          f"of which {fmt(prec['of which in the CyL list (registry)'])} MW have a registry code of the CyL list and "
          f"{fmt(prec['of which in the CyL list by name only'])} MW a name on it; "
          f"{fmt(prec['rule wind in service not in the CyL list']['mw'].sum())} MW "
          f"({len(prec['rule wind in service not in the CyL list'])} rows) are on neither (listed below);",
          f"- CyL list farms found in Electra by registry code: {prec['CyL list rows found in Electra (registry)']} of "
          f"{len(farms)} ({fmt(prec['CyL list MW found in Electra'])} of {fmt(farms['kw'].sum() / 1000)} MW); the rule "
          f"calls {fmt(prec['CyL list MW whose Electra rows the rule calls wind'])} MW of them wind.", ""]
    nl = prec["rule wind in service not in the CyL list"].sort_values("mw", ascending=False)
    if len(nl):
        L += ["Rule wind rows in service in Castilla y León that are not on the CyL list (by code or name), largest:", ""]
        L += [f"- {r['name']} | {r['registry']} | {r['mw']:.2f} MW | {pd.Timestamp(r['start']):%Y-%m-%d} | {r['wind_rule']}"
              for _, r in nl.head(15).iterrows()]
        L.append("")
    miss = prec["Electra rows of CyL-list codes not called wind"]
    if len(miss):
        L += ["Electra rows in service with a CyL-list code that the rule does not call wind:", ""]
        L += [f"- {r['name']} | {r['registry']} | {r['mw']:.2f} MW | {r['wind_rule']}" for _, r in miss.iterrows()]
        L.append("")

    # 1. Undated.
    und = m_und
    L += ["## Undated operating GEM rows", "",
          f"{len(und)} rows, {fmt(und['Capacity (MW)'].sum())} MW.", "",
          "| Result | Rows | MW |", "|---|---:|---:|"]
    for k in (fleet_es.CONFIDENT, fleet_es.AMBIGUOUS, fleet_es.UNMATCHED):
        g = und[und["match"] == k]
        L.append(f"| {k} | {len(g)} | {fmt(g['Capacity (MW)'].sum())} |")
    conf = und[und["match"] == fleet_es.CONFIDENT]
    is_dup = conf["duplicate_of"].map(lambda v: isinstance(v, str) and bool(v))
    dup = conf[is_dup]
    nodate = conf[~is_dup & conf["start"].isna()]
    pool_u = conf[conf["how"].fillna("").str.startswith("unclassified")]
    L += ["", f"Confident matches: {len(conf)} ({fmt(conf['Capacity (MW)'].sum())} MW); of these "
          f"{len(pool_u)} ({fmt(pool_u['Capacity (MW)'].sum())} MW) are to Electra rows the rule does not call wind; "
          f"{len(dup)} ({fmt(dup['Capacity (MW)'].sum())} MW) share Electra phases with a dated GEM row (possible "
          f"duplicates, no correction); {len(nodate)} ({fmt(nodate['Capacity (MW)'].sum())} MW) match Electra phases "
          "without a commissioning date.", "",
          f"Corrections: {int((corr['Field'] == 'Start year').sum())} start years "
          f"({fmt(und.loc[und['GEM phase ID'].isin(corr.loc[corr['Field'] == 'Start year', 'GEM phase ID']), 'Capacity (MW)'].sum())} MW), "
          f"{int((corr['Field'] == 'End date').sum())} end dates.", ""]
    if len(dup):
        L += ["Possible duplicates:", ""]
        L += [f"- {r['Project Name']} {r['Phase Name']} ({r['Capacity (MW)']:g} MW, {r['GEM phase ID']}) = "
              f"{r['electra_names']}; dated GEM row(s) {r['duplicate_of']}" for _, r in dup.iterrows()]
        L.append("")
    amb = und[und["match"] == fleet_es.AMBIGUOUS]
    if len(amb):
        L += ["Ambiguous:", ""]
        L += [f"- {r['Project Name']} {r['Phase Name']} ({r['Capacity (MW)']:g} MW, {r['community']}): {r['note']}"
              for _, r in amb.iterrows()]
        L.append("")
    un = und[und["match"] == fleet_es.UNMATCHED].sort_values("Capacity (MW)", ascending=False)
    L += ["15 largest unmatched (best name candidate in brackets):", "",
          "| Project | Phase | MW | Community | Best Electra candidate | Score |", "|---|---|---:|---|---|---:|"]
    for _, r in un.head(15).iterrows():
        L.append(f"| {r['Project Name']} | {r['Phase Name']} | {r['Capacity (MW)']:g} | {r['community']} | "
                 f"{r['electra_names'] or ''} | {r['score']:.2f} |")
    L.append("")
    ends = corr[corr["Field"] == "End date"]
    if len(ends):
        L += ["End dates from FECHABAJA:", ""]
        L += [f"- {r['Project']} ({r['GEM phase ID']}): {r['Value']}" for _, r in ends.iterrows()]
        L.append("")

    # 2. Dated.
    diff = d["Difference (GEM - Electra)"]
    L += ["## Dated operating GEM rows: start year against Electra (no change made)", "",
          f"{len(d)} confident matches ({fmt(d['Capacity (MW)'].sum())} MW) of "
          f"{int((gem['Status'] == 'operating').sum() - len(m_und))} dated operating rows.", "",
          "| GEM − Electra (years) | Rows | MW |", "|---|---:|---:|"]
    bins = [(-99, -3, "≤ −3"), (-2, -2, "−2"), (-1, -1, "−1"), (0, 0, "0"), (1, 1, "+1"), (2, 2, "+2"), (3, 99, "≥ +3")]
    for lo, hi, lab in bins:
        g = d[(diff >= lo) & (diff <= hi)]
        L.append(f"| {lab} | {len(g)} | {fmt(g['Capacity (MW)'].sum())} |")
    nod = d[d["Electra year"].isna()]
    L += [f"| Electra undated | {len(nod)} | {fmt(nod['Capacity (MW)'].sum())} |", "",
          "Largest disagreements (|difference| ≥ 3 years, by MW):", "",
          "| Project | Phase | MW | GEM year | Electra year | Electra name |", "|---|---|---:|---:|---:|---|"]
    big = d[diff.abs() >= 3].sort_values("Capacity (MW)", ascending=False)
    for _, r in big.head(15).iterrows():
        L.append(f"| {r['Project Name']} | {r['Phase Name']} | {r['Capacity (MW)']:g} | {int(r['Start year'])} | "
                 f"{int(r['Electra year'])} | {r['electra_names']} |")
    L.append("")

    # 3. CyL.
    matched = cyl[cyl["How"].notna()]
    dist = matched["Distance (km)"].dropna()
    yd = matched["Year difference (GEM - CyL)"].dropna()
    L += ["## Castilla y León", "",
          f"CyL list: {len(farms)} farms, {fmt(farms['kw'].sum() / 1000)} MW; shapefile {len(turbines)} turbines "
          f"({fmt(turbines['unit_kw'].sum() / 1000)} MW).", "",
          f"Operating GEM rows in the region: {len(cyl)} ({fmt(cyl['GEM MW'].sum())} MW); matched to CyL farms: "
          f"{len(matched)} ({fmt(matched['GEM MW'].sum())} MW; by registry via Electra "
          f"{int((matched['How'] == 'registry via Electra').sum())}, by name and capacity "
          f"{int((matched['How'] == 'name and capacity').sum())}).", "",
          f"Distance GEM point – CyL turbine centroid ({len(dist)} rows): median {dist.median():.2f} km, 90th percentile "
          f"{dist.quantile(0.9):.2f} km; > 2 km: {int((dist > 2).sum())}; > 5 km: {int((dist > 5).sum())}; > 10 km: "
          f"{int((dist > 10).sum())}.", "",
          "| Distance | Rows | GEM MW |", "|---|---:|---:|"]
    for lo, hi, lab in ((0, 1, "< 1 km"), (1, 2, "1–2 km"), (2, 5, "2–5 km"), (5, 10, "5–10 km"), (10, 1e9, "≥ 10 km")):
        g = matched[(matched["Distance (km)"] >= lo) & (matched["Distance (km)"] < hi)]
        L.append(f"| {lab} | {len(g)} | {fmt(g['GEM MW'].sum())} |")
    far = matched[matched["Distance (km)"] > 10].sort_values("Distance (km)", ascending=False)
    other_prov = far[far["GEM province"].map(fleet_es.key) != far["CyL province"].map(fleet_es.key)]
    L += ["", f"Farther than 10 km ({len(far)} rows, {fmt(far['GEM MW'].sum())} MW; GEM's province differs from the "
          f"CyL list's for {len(other_prov)} of them, i.e. GEM places the farm in the wrong province):", "",
          "| GEM project | Phase | MW | km | GEM province (accuracy) | CyL farm | CyL province, municipality |",
          "|---|---|---:|---:|---|---|---|"]
    L += [f"| {r['Project']} | {r['Phase']} | {r['GEM MW']:g} | {r['Distance (km)']:.1f} | {r['GEM province']} "
          f"({r['GEM location accuracy']}) | {r['CyL farms']} | {r['CyL province']}, {str(r['CyL municipality'])[:50]} |"
          for _, r in far.iterrows()]
    L += ["", f"Start year, GEM (after the patch) − CyL list ({len(yd)} rows): equal {int((yd == 0).sum())}, ±1 "
          f"{int((yd.abs() == 1).sum())}, ≥ 2 years apart {int((yd.abs() >= 2).sum())}.", ""]
    for _, r in matched[matched["Year difference (GEM - CyL)"].abs() >= 2].sort_values("GEM MW", ascending=False).head(15).iterrows():
        L.append(f"- {r['Project']} {r['Phase']} ({r['GEM MW']:g} MW): GEM {int(r['GEM start year'])}, CyL "
                 f"{pd.Timestamp(r['CyL start']):%Y-%m-%d} ({r['CyL farms']})")
    L += ["", "**Regional replacement estimate** (not implemented): MW in operation on 31 December.", "",
          "| Year | GEM patched | CyL turbines + farms not in the shapefile | CyL list | Change if replaced |",
          "|---|---:|---:|---:|---:|"]
    for _, r in repl.iterrows():
        if r["Year"] in (2000, 2005, 2010, 2015, 2018, 2020, 2022, 2023, 2024, 2025):
            L.append(f"| {int(r['Year'])} | {fmt(r['GEM patched (MW)'])} | {fmt(r['CyL turbines + unmapped farms (MW)'])} | "
                     f"{fmt(r['CyL farm list (MW)'])} | {r['Change if replaced (MW)']:+,.0f} |".replace(",", " "))
    L += ["", "The CyL dates are commissioning dates of farms that are still in operation; repowered farms keep "
          "the original date (e.g. Aldeavieja, `…/REP`) and farms dismantled before 2025 are not in the files, so "
          "early years of a replacement would be both too early (repowered turbines) and too low (dismantled farms).", ""]

    # 4. Electra not in GEM.
    L += [f"## Electra wind installations ≥ {BIG_MW:g} MW in service at the end of 2025 with no GEM row", "",
          f"{len(missing)} installations, {fmt(missing['mw'].sum())} MW (rule-classified rows only, grouped by community "
          "and base name; no GEM row of Spain of any status with a similar name in the community). They have no "
          "coordinates and are not added.", "",
          "| Name | Community | MW | First in service | Registry |", "|---|---|---:|---|---|"]
    for _, r in missing.head(20).iterrows():
        L.append(f"| {r['names'][:80]} | {r['community']} | {r['mw']:.1f} | {pd.Timestamp(r['first']):%Y-%m-%d} | "
                 f"{r['registry'][:40]} |")
    cyl_m = missing[missing["community"] == "Castilla y León"]
    L += ["", f"Of these, in Castilla y León (could be placed from the CyL shapefile): {len(cyl_m)}, "
          f"{fmt(cyl_m['mw'].sum())} MW.", ""]

    # 5. Totals.
    L += ["## Spain per year against official totals", "",
          "MW in operation on 31 December (wind_fleet.operating_on). Official values are placed on the day they "
          "describe (ENTSO-E's 1 January values on 31 December of the year before). Before = GEM with the other "
          "corrections; patched = with the Electra corrections. Ratio = patched / preferred (REE, then Energy-Charts, "
          "then ENTSO-E).", ""]
    L += totals_lines(tot, "GEM before patch (MW)", "GEM patched (MW)")
    r = tot[tot["Year"] == 2025].iloc[0]
    L += ["", f"Remaining 2025 gap: {r['GEM patched (MW)'] - r[r['Preferred']]:+,.0f} MW against {r['Preferred']} "
          f"({r[r['Preferred']]:,.0f} MW), ratio {r['Ratio']:.3f}; the patch adds "
          f"{r['GEM patched (MW)'] - r['GEM before patch (MW)']:+,.0f} MW at the end of 2025.".replace(",", " ")]
    return "\n".join(L) + "\n"


def totals_lines(tot: pd.DataFrame, before: str, after: str, sources=OFFICIAL_ORDER) -> list[str]:
    srcs = [s for s in sources if s in tot.columns]
    head = "| Year | " + " | ".join([before.replace(" (MW)", ""), after.replace(" (MW)", "")] + srcs) + " | Ratio |"
    lines = [head, "|---|" + "---:|" * (2 + len(srcs) + 1)]
    for _, r in tot.iterrows():
        vals = [fmt(r[before]), fmt(r[after])] + [fmt(r.get(s)) for s in srcs]
        lines.append(f"| {int(r['Year'])} | " + " | ".join(vals) + f" | {fmt(r['Ratio'], 2)} |")
    return lines


if __name__ == "__main__":
    main()
