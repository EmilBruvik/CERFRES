#!/usr/bin/env python3
"""Spain, step 7b: match GEM's wind rows to the regional registers of Navarra and Castilla y León,
write the corrections and the register additions, and report what they change.

Reads GEM's wind tracker (Spain, raw), the derived register tables of
scripts/fetch_regional_registers.py (<FLEET_REGISTER_DIR>/ES/navarra/<date>/derived/navarra_farms.csv,
ES/jcyl_opendata/<date>/derived/cyl_farms.csv) and the current corrections. No weather data.
Matching rules: fleet_es.match_register (GEM rows of the community, any status except cancelled;
GEM's rows of the other communities only to block an addition).

Corrections (data/wind_fleet_corrections.csv, Source starting with a REGISTERS label), per
matched GEM row, unless the register farm is a repowering (and the GEM row is not), or the
register's start is after FLEET_YEAR:
- Status "operating" for a GEM row of construction / pre-construction / announced / shelved
  status that the register lists in service by the end of FLEET_YEAR;
- Start year from the register: filled where GEM has none; with Replaces where GEM's year differs
  (not for a register farm shared by several GEM phases, which are only filled); never for a row
  that already has a Start year correction (Electra), whose differing years are reported;
- Capacity (MW) with Replaces where the register differs by more than CAP_MIN_DIFF MW, for a
  one-to-one match (a match by name and location only if GEM has no other operating or
  construction row of the project);
- Latitude and Longitude with Replaces where GEM's point lies more than fleet_es.REG_NAME_KM from
  the register farm's turbines (exact names only, see match_register).
Additions (data/wind_fleet_additions.csv, IDs "NAV:..." and "JCYL:..."): register farms no GEM row
matches, not blocked (match_register), located, with a start up to FLEET_YEAR, not repowerings.

    python scripts/es_regional_registers_qa.py OUTDIR [--date 2026-12-06] [--write] [--no-scaling]

--write replaces the register rows of the corrections and additions CSVs; without it the files
are only proposed in OUTDIR. The report compares Spain's regional placement (2025) before (the
corrections without the register rows, no additions) and after; --no-scaling skips that (it
loads the whole fleet twice).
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
import fleet_es
import wind_fleet

FLEET_YEAR = wind_fleet.FLEET_YEAR
CAP_MIN_DIFF = 0.5
NOT_MATCHED_STATUSES = ("cancelled", "cancelled - inferred 4 y")
TO_OPERATING = ("construction", "pre-construction", "announced", "shelved", "shelved - inferred 2 y")

# community -> register description. label: the start of Source in the corrections (the rows this
# script owns); prefix: the ID prefix of its additions.
REGISTERS = {
    "Navarra": {
        "code": "ES-NC", "source": "navarra", "file": "navarra_farms.csv", "prefix": "NAV",
        "label": "Gobierno de Navarra, IDENA",
        "attribution": ("Fuente de los datos: Gobierno de Navarra (IDENA, Parques eólicos en servicio y Aerogeneradores en "
                        "servicio; última actualización 2026-06-01), CC BY 4.0"),
        "modified": ("modified by CERFRES: parks matched to GEM, placed at the mean of their turbine points (else of the "
                     "park line), PUESTSERV taken as the year in service"),
    },
    "Castilla y León": {
        "code": "ES-CL", "source": "jcyl_opendata", "file": "cyl_farms.csv", "prefix": "JCYL",
        "label": "Junta de Castilla y León, datos abiertos",
        "attribution": ("Junta de Castilla y León, Datos abiertos de Castilla y León, Parques eólicos en funcionamiento, "
                        "CC BY 4.0; locations from the turbine shapefile of energia.jcyl.es (EREN)"),
        "modified": ("modified by CERFRES: rows summed per farm, dates from the energia.jcyl.es farm list (the portal "
                     "export swaps day and month where the day is 12 or less), farms matched to GEM"),
    },
}


def snapshot(source: str, date: str | None) -> Path:
    root = Path(config.FLEET_REGISTER_DIR) / "ES" / source
    if date:
        return root / date
    return sorted(p for p in root.glob("????-??-??") if (p / "derived" / "DERIVED.json").is_file())[-1]


def read_register(community: str, date: str | None) -> tuple[pd.DataFrame, Path]:
    spec = REGISTERS[community]
    snap = snapshot(spec["source"], date)
    reg = pd.read_csv(snap / "derived" / spec["file"], parse_dates=["start"])
    reg["repowering"] = reg["repowering"].astype(str).str.lower().isin(["true", "1"])
    return reg, snap


def _num(x) -> float:
    return float(pd.to_numeric(pd.Series([x]), errors="coerce").iloc[0])


def _same_project_live(gem: pd.DataFrame) -> pd.Series:
    """Per GEM row: the number of other operating or construction rows of the same project name."""
    live = gem["Status"].isin(["operating", "construction"])
    n = gem[live].groupby("Project Name").size()
    return gem["Project Name"].map(n).fillna(0).astype(int) - live.astype(int)


def _source(spec: dict, snap: Path) -> str:
    return f"{spec['label']} {snap.name} (CC BY 4.0)"


def _reg_text(r) -> str:
    start = r["reg_start"]
    when = ("no date" if pd.isna(start) else
            (f"in service {start.year}" if "year" in str(r["reg_precision"]) else f"in service {start:%Y-%m-%d}"))
    return f"{r['reg_names']} ({r['reg_ids']}; {r['reg_mw']:.2f} MW, {when})"


def corrections_for(m: pd.DataFrame, gem_all: pd.DataFrame, existing: pd.DataFrame, spec: dict, snap: Path
                    ) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(corrections, notes per matched row on what was not corrected and why)."""
    src = _source(spec, snap)
    have = set(zip(existing["GEM phase ID"], existing["Field"]))
    electra_year = existing[(existing["Field"] == "Start year")].set_index("GEM phase ID")["Value"]
    others = _same_project_live(gem_all).reindex(m.index).fillna(0)
    open_rows = m[~m["match"].isin(fleet_es.REG_MATCHED) & m["Status"].isin(fleet_es.BLOCKING_STATUSES)]
    o_lat = pd.to_numeric(open_rows["Latitude"], errors="coerce").to_numpy(float)
    o_lon = pd.to_numeric(open_rows["Longitude"], errors="coerce").to_numpy(float)

    def open_near(lat, lon) -> list[str]:
        """Unmatched GEM rows within REG_NEAR_KM of a point (a capacity change there may double count)."""
        if not (np.isfinite(lat) and np.isfinite(lon)) or not len(open_rows):
            return []
        d = fleet_es.haversine_km(lat, lon, o_lat, o_lon)
        return [f"{open_rows['Project Name'].iloc[j]} {_num(open_rows['Capacity (MW)'].iloc[j]):g} MW"
                for j in np.flatnonzero(d <= fleet_es.REG_NEAR_KM)]

    rows, notes = [], []
    for k, r in m[m["match"].isin(fleet_es.REG_MATCHED)].iterrows():
        gid, proj = r["GEM phase ID"], r["Project Name"]
        status = r["Status"]
        start = r["reg_start"]
        ryear = int(start.year) if pd.notna(start) else None
        gyear = _num(r["Start year"])
        gmw = _num(r["Capacity (MW)"])
        phase = fleet_es.gem_phase(r.get("Phase Name"))
        base = (f"{spec['attribution']}: {_reg_text(r)}; matched to GEM by {r['match']}"
                f"{' (' + str(r['how']) + ')' if isinstance(r['how'], str) else ''}"
                f"{', ' + format(r['distance_km'], '.1f') + ' km' if np.isfinite(r['distance_km']) else ''}. {spec['modified']}.")
        why = []

        def add(field, value, replaces="", extra=""):
            if (gid, field) in have:
                why.append(f"{field}: already corrected by another source")
                return
            rows.append({"GEM phase ID": gid, "Project": proj, "Country": fleet_es.COUNTRY, "Field": field,
                         "Value": value, "Source": src, "Note": (extra + " " if extra else "") + base,
                         wind_fleet.REPLACES_COL: replaces})

        if ryear is not None and ryear > FLEET_YEAR:
            # Not in service by the end of FLEET_YEAR per the register (a repowering under way, e.g.
            # Montes de Cierzo, whose old phases the register still lists): the start year only.
            txt = f"The register lists the farm in service from {ryear}."
            if gid in electra_year.index:
                why.append(f"register start {ryear}; Start year already corrected by Electra")
            elif not np.isfinite(gyear):
                add("Start year", str(ryear), extra=txt)
            elif int(gyear) != ryear and r["n_gem_sharing"] == 1:
                add("Start year", str(ryear), str(int(gyear)), extra=f"GEM year {int(gyear)}. " + txt)
            why.append(f"register start {ryear} after {FLEET_YEAR}: start year only")
            notes.append({"GEM phase ID": gid, "Project": proj, "match": r["match"], "not corrected": "; ".join(why)})
            continue
        repower = bool(r["reg_repowering"]) and phase != "RP"
        if repower:
            why.append("register farm is a repowering of a GEM phase that is not one")
        if status in ("retired", "mothballed"):
            why.append(f"GEM status {status}, register in service: left for review")
        elif not repower:
            # Status
            if status in TO_OPERATING and ryear is not None:
                add("Status", wind_fleet.OPERATING, extra=f"GEM status '{status}'; the register lists the farm in service.")
            # Start year
            if ryear is None:
                why.append("register has no date")
            elif gid in electra_year.index:
                if int(float(electra_year[gid])) != ryear:
                    why.append(f"Start year {electra_year[gid]} from Electra differs from the register's {ryear}")
            elif not np.isfinite(gyear):
                add("Start year", str(ryear))
            elif int(gyear) != ryear:
                if r["n_gem_sharing"] > 1:
                    why.append(f"GEM year {int(gyear)} vs register {ryear}, register farm shared by {r['n_gem_sharing']} GEM rows")
                else:
                    add("Start year", str(ryear), str(int(gyear)), extra=f"GEM year {int(gyear)}.")
            # Capacity
            one_to_one = r["n_gem_sharing"] == 1 and (r["match"] != fleet_es.REG_NAME_LOCATION or others[k] == 0)
            if np.isfinite(gmw) and abs(r["reg_mw"] - gmw) > CAP_MIN_DIFF:
                nearby = (open_near(_num(r["Latitude"]), _num(r["Longitude"])) + open_near(r["reg_lat"], r["reg_lon"])
                          if r["match"] == fleet_es.REG_NAME_LOCATION else [])
                if nearby:
                    why.append(f"capacity GEM {gmw:g} vs register {r['reg_mw']:.2f} MW, unmatched GEM row nearby: "
                               + "; ".join(dict.fromkeys(nearby)))
                elif one_to_one:
                    add("Capacity (MW)", f"{r['reg_mw']:g}", f"{gmw!r}", extra=f"GEM {gmw:g} MW.")
                else:
                    why.append(f"capacity GEM {gmw:g} vs register {r['reg_mw']:.2f} MW, not one-to-one")
        # Coordinates
        d = r["distance_km"]
        if np.isfinite(d) and d > fleet_es.REG_NAME_KM and r["reg_located"] == "turbines" and r["n_gem_sharing"] == 1:
            glat, glon = _num(r["Latitude"]), _num(r["Longitude"])
            if np.isfinite(glat) and np.isfinite(glon):
                txt = f"GEM's point ({glat:.4f}, {glon:.4f}) is {d:.0f} km from the register farm's turbines."
                add("Latitude", f"{r['reg_lat']:.5f}", f"{glat!r}", extra=txt)
                add("Longitude", f"{r['reg_lon']:.5f}", f"{glon!r}", extra=txt)
        if why:
            notes.append({"GEM phase ID": gid, "Project": proj, "match": r["match"], "not corrected": "; ".join(why)})
    cols = wind_fleet.CORRECTION_COLUMNS + [wind_fleet.REPLACES_COL]
    return pd.DataFrame(rows, columns=cols), pd.DataFrame(notes, columns=["GEM phase ID", "Project", "match", "not corrected"])


def additions_for(reg: pd.DataFrame, community: str, spec: dict, snap: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(additions, register-only farms not added, with the reason)."""
    src = _source(spec, snap)
    rows, skipped = [], []
    for _, f in reg[reg["status"] == "register only"].iterrows():
        why = []
        if isinstance(f["blocked"], str) and f["blocked"]:
            why.append(f["blocked"])
        if f["located"] == "none" or not np.isfinite(_num(f["latitude"])):
            why.append("not located")
        if pd.isna(f["start"]):
            why.append("no date")
        elif f["start"].year > FLEET_YEAR:
            why.append(f"in service from {f['start'].year}")
        if bool(f["repowering"]):
            why.append("repowering (the register gives the original farm's date or the repowering's)")
        if why:
            skipped.append({"reg_id": f["reg_id"], "name": f["name"], "mw": f["mw"],
                            "start": f["start"], "reason": " / ".join(why)})
            continue
        year_only = f["start_precision"] == "year"
        rid = f["reg_id"]
        if not rid.startswith(spec["prefix"] + ":"):
            raise ValueError(f"register ID {rid} lacks the prefix {spec['prefix']}")
        rows.append({
            "ID": rid, "Project": str(f["name"]), "Country": fleet_es.COUNTRY, "State/Province": community,
            "Capacity (MW)": f"{float(f['mw']):g}",
            "Start date": f"{f['start'].year}" if year_only else f"{f['start']:%Y-%m-%d}", "End date": "",
            "Latitude": f"{float(f['latitude']):.5f}", "Longitude": f"{float(f['longitude']):.5f}",
            "Installation Type": "Onshore",
            "Number of turbines": "" if pd.isna(f["turbines"]) else f"{int(f['turbines'])}",
            "Turbine model": "" if pd.isna(f["model"]) else str(f["model"]),
            "Source": src,
            "Note": (f"{spec['attribution']}. Not in GEM: no GEM row of {community} matches it by name and capacity, "
                     f"name and location, or location and capacity (fleet_es.match_register); located by "
                     f"{f['located']}{'; registry ' + str(f['registry']) if isinstance(f['registry'], str) else ''}"
                     f"{'; start year only' if year_only else ''}. {spec['modified']}."),
        })
    return (pd.DataFrame(rows, columns=wind_fleet.ADDITION_COLUMNS),
            pd.DataFrame(skipped, columns=["reg_id", "name", "mw", "start", "reason"]))


def run_matching(date: str | None) -> dict:
    import es_registers_qa as erq

    gem = erq.read_gem_spain()
    gem["community"] = [fleet_es.community(s, p) for s, p in zip(gem["State/Province"],
                                                                 gem["Major area (prefecture, district)"])]
    gem = gem[~gem["Status"].isin(NOT_MATCHED_STATUSES)]
    existing = wind_fleet.read_corrections(config.WIND_FLEET_CORRECTIONS_CSV)
    labels = tuple(spec["label"] for spec in REGISTERS.values())
    base = existing[~existing["Source"].str.startswith(labels)]
    out = {"base_corrections": base, "existing": existing, "communities": {}}
    for comm, spec in REGISTERS.items():
        reg, snap = read_register(comm, date)
        g = gem[gem["community"] == comm].drop(columns=["community"])
        elsewhere = gem[gem["community"] != comm].drop(columns=["community"])
        m, r = fleet_es.match_register(g, reg, elsewhere=elsewhere)
        corr, notes = corrections_for(m, gem.drop(columns=["community"]), base, spec, snap)
        adds, skipped = additions_for(r, comm, spec, snap)
        out["communities"][comm] = {"spec": spec, "snap": snap, "register": r, "matches": m, "corrections": corr,
                                    "notes": notes, "additions": adds, "skipped": skipped}
    return out


def placement(corrections: pd.DataFrame, additions: pd.DataFrame | None, years=(FLEET_YEAR,)) -> pd.DataFrame:
    import weather_energy_monthly as wem
    import wind_regional_scaling as wrs

    with tempfile.TemporaryDirectory() as tmp:
        cpath = Path(tmp) / "corrections.csv"
        corrections.to_csv(cpath, index=False)
        apath = ""
        if additions is not None and len(additions):
            apath = Path(tmp) / "additions.csv"
            additions.to_csv(apath, index=False)
        kept, _ = wem.load_wind_tracker(corrections_path=cpath, additions_path=apath, verbose=False)
    return wrs.placement_stats(kept, fleet_es.COUNTRY, list(years))


def fmt(x, d=0) -> str:
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return ""
    return f"{x:,.{d}f}".replace(",", " ")


def md_table(df: pd.DataFrame) -> list[str]:
    cols = list(df.columns)
    lines = ["| " + " | ".join(map(str, cols)) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for _, r in df.iterrows():
        lines.append("| " + " | ".join(fmt(v, 1) if isinstance(v, float) else str(v) for v in r) + " |")
    return lines


def report(res: dict, before: pd.DataFrame | None, after: pd.DataFrame | None) -> str:
    L = ["# Spain: regional registers of Navarra and Castilla y León (step 7b)", "",
         "Matching: fleet_es.match_register; corrections and additions: scripts/es_regional_registers_qa.py.", ""]
    for comm, c in res["communities"].items():
        m, r, corr, adds = c["matches"], c["register"], c["corrections"], c["additions"]
        op = m["Status"] == "operating"
        matched = m["match"].isin(fleet_es.REG_MATCHED)
        L += [f"## {comm}", "", f"Register: {c['spec']['attribution']} (snapshot {c['snap'].name}); "
              f"{len(r)} farms, {fmt(r['mw'].sum(), 1)} MW.", "",
              "| | farms / rows | MW |", "|---|---|---|",
              f"| register farms matched | {int((r['status'] == 'matched').sum())} | {fmt(r.loc[r['status'] == 'matched', 'mw'].sum(), 1)} |",
              f"| register only | {int((r['status'] == 'register only').sum())} | {fmt(r.loc[r['status'] == 'register only', 'mw'].sum(), 1)} |",
              f"| of which added | {len(adds)} | {fmt(pd.to_numeric(adds['Capacity (MW)']).sum(), 1)} |",
              f"| of which blocked (may be a GEM row) | {int(r['blocked'].notna().sum())} | {fmt(r.loc[r['blocked'].notna(), 'mw'].sum(), 1)} |",
              f"| GEM rows matched (all statuses) | {int(matched.sum())} | {fmt(pd.to_numeric(m.loc[matched, 'Capacity (MW)']).sum(), 1)} |",
              f"| GEM operating rows matched | {int((matched & op).sum())} | {fmt(pd.to_numeric(m.loc[matched & op, 'Capacity (MW)']).sum(), 1)} |",
              f"| GEM operating rows not matched (GEM only, ambiguous, ...) | {int((~matched & op).sum())} | "
              f"{fmt(pd.to_numeric(m.loc[~matched & op, 'Capacity (MW)']).sum(), 1)} |", "",
              "GEM rows by match: " + ", ".join(f"{k} {v}" for k, v in m["match"].value_counts().items()) + ".", "",
              "Corrections by field: " + (", ".join(f"{k} {v}" for k, v in corr["Field"].value_counts().items()) or "none")
              + (f" (of which with Replaces: {int((corr[wind_fleet.REPLACES_COL] != '').sum())})" if len(corr) else "") + ".", ""]
        y = m.loc[matched & op].copy()
        dy = (pd.to_numeric(y["Start year"], errors="coerce") - y["reg_start"].dt.year).dropna()
        L += [f"Start year GEM - register (operating, dated, matched): same {int((dy == 0).sum())}, differ "
              f"{int((dy != 0).sum())} (by 1 year {int((dy.abs() == 1).sum())}, by more {int((dy.abs() > 1).sum())}); "
              f"GEM undated {int(pd.to_numeric(y['Start year'], errors='coerce').isna().sum())}.", ""]
        sy = corr[(corr["Field"] == "Start year") & (corr[wind_fleet.REPLACES_COL] != "")]
        big = sy[(pd.to_numeric(sy["Value"]) - pd.to_numeric(sy[wind_fleet.REPLACES_COL])).abs() > 3]
        if len(big):
            L += ["Start years changed by more than 3 years (for review; the register's date is used):", ""]
            L += md_table(big[["GEM phase ID", "Project", wind_fleet.REPLACES_COL, "Value"]].rename(
                columns={wind_fleet.REPLACES_COL: "GEM", "Value": "register"})) + [""]
        if len(c["notes"]):
            L += ["Matched rows not (fully) corrected:", ""] + md_table(c["notes"]) + [""]
        if len(c["skipped"]):
            L += ["Register-only farms not added:", ""] + md_table(c["skipped"].assign(start=c["skipped"]["start"].astype(str))) + [""]
    if before is not None and after is not None:
        L += ["## Regional placement, 31 December 2025 (wind_regional_scaling.placement_stats)", "",
              "Before: the corrections without the register rows and no additions; after: with both.", ""]
        cols = ["Real dated (MW)", "Real imputed (MW)", "Synthetic at farms (MW)", "Synthetic on grid (MW)", "Total onshore (MW)"]
        t = before.set_index("Region")[cols].join(after.set_index("Region")[cols], lsuffix=" before", rsuffix=" after", how="outer")
        codes = [s["code"] for s in REGISTERS.values()]
        show = t.loc[[c for c in codes if c in t.index]].copy()
        show.loc["Spain"] = t.sum()
        L += md_table(show.reset_index()) + [""]
    return "\n".join(L) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--date", default=None, help="snapshot date of both registers (default: latest)")
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--no-scaling", action="store_true")
    args = parser.parse_args(argv)
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)

    res = run_matching(args.date)
    corr = pd.concat([c["corrections"] for c in res["communities"].values()], ignore_index=True)
    adds = pd.concat([c["additions"] for c in res["communities"].values()], ignore_index=True)
    for comm, c in res["communities"].items():
        tag = c["spec"]["prefix"].lower()
        c["matches"].to_csv(out / f"es_{tag}_gem_matches.csv", index=False, lineterminator="\n", date_format="%Y-%m-%d")
        c["register"].to_csv(out / f"es_{tag}_register_status.csv", index=False, lineterminator="\n", date_format="%Y-%m-%d")
    corr.to_csv(out / "es_register_proposed_corrections.csv", index=False, lineterminator="\n")
    adds.to_csv(out / "es_register_proposed_additions.csv", index=False, lineterminator="\n")

    base = res["base_corrections"]
    new_corr = pd.concat([base, corr], ignore_index=True).fillna({wind_fleet.REPLACES_COL: ""})
    existing_adds = wind_fleet.read_additions(config.WIND_FLEET_ADDITIONS_CSV)
    prefixes = tuple(spec["prefix"] + ":" for spec in REGISTERS.values())
    new_adds = pd.concat([existing_adds[~existing_adds["ID"].str.startswith(prefixes)], adds], ignore_index=True)
    with tempfile.TemporaryDirectory() as tmp:     # validate both before anything is written
        p = Path(tmp) / "c.csv"
        new_corr.to_csv(p, index=False)
        wind_fleet.read_corrections(p)
        p = Path(tmp) / "a.csv"
        new_adds.to_csv(p, index=False)
        wind_fleet.read_additions(p)
    if args.write:
        new_corr.to_csv(config.WIND_FLEET_CORRECTIONS_CSV, index=False, lineterminator="\n")
        new_adds.to_csv(config.WIND_FLEET_ADDITIONS_CSV, index=False, lineterminator="\n")
        print(f"Wrote {len(corr)} register corrections ({len(new_corr)} in all) and {len(adds)} additions "
              f"({len(new_adds)} in all)")

    before = after = None
    if not args.no_scaling:
        before = placement(base, existing_adds[~existing_adds["ID"].str.startswith(prefixes)])
        after = placement(new_corr, new_adds)
        before.to_csv(out / "es_placement_2025_before.csv", index=False, lineterminator="\n")
        after.to_csv(out / "es_placement_2025_after.csv", index=False, lineterminator="\n")
    md = report(res, before, after)
    (out / "es_regional_registers_qa.md").write_text(md, encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
