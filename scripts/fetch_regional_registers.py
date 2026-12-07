#!/usr/bin/env python3
"""Download the openly licensed regional wind-farm registers of step 7b and derive farm tables.

Sources (all CC BY 4.0; licence pages saved with each snapshot)
---------------------------------------------------------------
1. Navarra (ES): Gobierno de Navarra, IDENA, "Parques eólicos en servicio" (WFS layer
   IDENA:ENERGI_Lin_Peolico: name, POT_MW, NUMAEROS, PUESTSERV = year in service, RAIPEE, ...) and
   "Aerogeneradores en servicio" (IDENA:ENERGI_Sym_AeroGen: one point per turbine, PARQUE = the
   park's name, MODELO, POT_MW), EPSG:25830. Licence: Navarra's terms of use ("Todos los conjuntos de
   datos que ofrece el Gobierno de Navarra, si no se indica lo contrario, se publican bajo los
   términos de la licencia Creative Commons Reconocimiento 4.0 Internacional"); attribution "Fuente
   de los datos: Gobierno de Navarra", with the date of the last update (catalogue: modified
   2026-06-01) and modified data marked as such. BEGINLIFE is a system date (29/10/2026 on every
   feature) and is not used.
2. Castilla y León (ES): Junta de Castilla y León, open-data portal, "Parques eólicos en
   funcionamiento" (dataset parques-eolicos; CC BY 4.0, "Creative Commons Reconocimiento 4.0"):
   name, municipality, province, total kW, turbines, technology, unit kW, fecha_puesta_en_marcha
   (full date; where the day is 12 or less, the export mostly swaps day and month, so the date of
   the XLSX below is used where the farm joins, see portal_date). No coordinates: the farms are placed with the turbine shapefile of the energia.jcyl.es
   page (snapshot ES/jcyl/2026-12-05, redistribution confirmed by Emil on 5 December 2026), joined
   through the XLSX farm list of the same page (registry code) by name, province and kW.
3. Lower Austria (AT): Land Niederösterreich, "Windkraftanlagen in Niederösterreich" (data.gv.at
   e1b09772-fd28-44db-9e35-f986d9f9882c; WFS layer OGD:RRU_WINDKRAFTANLAGEN, CC BY 4.0, attribution
   "Datenquelle: Land Niederösterreich - data.noe.gv.at"): one row per turbine of the permit
   procedures under UVP-G 2000 / NÖ ElWG 2005, with STATUS (Errichtet = built), VORHABEN (project),
   LEISTG_WKA (MW), DAT_MELD ("Datum Fertigstellungsmeldung", the completion report; local midnight
   stored in UTC), WGS84 coordinates. No commissioning date as such.

Derived tables (<snapshot>/derived/, DERIVED.json last), one row per register farm in the
columns of REGISTER_COLUMNS (fleet_es.REGISTER_COLUMNS): reg_id, name, name_base, name_phase,
community, province, municipality, mw, turbines, start, start_precision ("day", "year"),
latitude, longitude, located ("turbines", "park line", "none"), registry, model, repowering, note.

    python scripts/fetch_regional_registers.py                     # download today and derive
    python scripts/fetch_regional_registers.py --date 2026-12-06 --skip-download
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import fetch_util
import fetch_es_registers as fer
import fleet_es

DERIVED = "derived"
MARKER = "DERIVED.json"
DERIVED_VERSION = 1
CC_BY = "CC BY 4.0"
CC_BY_URL = "https://creativecommons.org/licenses/by/4.0/"

# Navarra
NAV_GROUP, NAV_SOURCE = "ES", "navarra"
NAV_WFS = "https://idena.navarra.es/ogc/wfs"
NAV_PARKS, NAV_TURBINES = "IDENA:ENERGI_Lin_Peolico", "IDENA:ENERGI_Sym_AeroGen"
NAV_TERMS_URL = "https://filescartografia.navarra.es/T%C3%A9rminos%20de%20uso%20de%20la%20informaci%C3%B3n.pdf"
NAV_CATALOGUE = "https://datos.gob.es/catalogo/a15002917-parques-eolicos-en-servicio1"
NAV_ATTRIBUTION = "Fuente de los datos: Gobierno de Navarra (IDENA, Parques eólicos en servicio; última actualización 2026-06-01)"

# Castilla y León (open-data portal)
CYL_GROUP, CYL_SOURCE = "ES", "jcyl_opendata"
CYL_API = "https://analisis.datosabiertos.jcyl.es/api/explore/v2.1/catalog/datasets/parques-eolicos"
CYL_PAGE = "https://datosabiertos.jcyl.es/web/jcyl/set/es/energia/parques-eolicos/1285027615726"
CYL_LICENCE_URL = "https://creativecommons.org/licenses/by/4.0/deed.es_ES"
CYL_ATTRIBUTION = "Junta de Castilla y León, Datos abiertos de Castilla y León, Parques eólicos en funcionamiento (CC BY 4.0)"
CYL_SHAPEFILE_SNAPSHOT = "2026-12-05"     # ES/jcyl/<date>: the energia.jcyl.es XLSX and turbine shapefile

# Lower Austria
NOE_GROUP, NOE_SOURCE = "AT", "noe"
NOE_WFS = "https://sdi.noe.gv.at/at.gv.noe.geoserver/OGD/wfs"
NOE_LAYER = "OGD:RRU_WINDKRAFTANLAGEN"
NOE_PAGE = "https://www.data.gv.at/katalog/datasets/e1b09772-fd28-44db-9e35-f986d9f9882c"
NOE_TERMS = "https://www.noe.gv.at/noe/Open-Government-Data/Nutzungsbedingungen.html"
NOE_LICENCE_URL = "https://creativecommons.org/licenses/by/4.0/deed.de"
NOE_ATTRIBUTION = "Datenquelle: Land Niederösterreich - data.noe.gv.at (Windkraftanlagen in Niederösterreich, CC BY 4.0)"

REGISTER_COLUMNS = fleet_es.REGISTER_COLUMNS


# ------------------------------------------------------------------------------------ download

def download(date: str | None) -> dict[str, Path]:
    out = {}
    d = fetch_util.snapshot_dir(NAV_GROUP, NAV_SOURCE, date)
    for name, layer in (("parks", NAV_PARKS), ("turbines", NAV_TURBINES)):
        fetch_util.fetch(NAV_WFS, d, f"navarra_{name}.json", CC_BY, NAV_TERMS_URL,
                         note=f"IDENA WFS GetFeature {layer} (GeoJSON, EPSG:25830); {NAV_ATTRIBUTION}",
                         params={"service": "WFS", "version": "2.0.0", "request": "GetFeature", "typeNames": layer,
                                 "outputFormat": "application/json"}, timeout=300)
    fetch_util.fetch(NAV_WFS, d, "wfs_capabilities.xml", CC_BY, NAV_TERMS_URL, note="IDENA WFS GetCapabilities",
                     params={"service": "WFS", "request": "GetCapabilities"})
    fetch_util.fetch(NAV_TERMS_URL, d, "terminos_de_uso.pdf", CC_BY, NAV_TERMS_URL,
                     note="Gobierno de Navarra, Términos de uso de la información (licence: CC BY 4.0 unless stated)")
    fetch_util.fetch(NAV_CATALOGUE, d, "catalogue_page.html", CC_BY, NAV_TERMS_URL,
                     note="datos.gob.es record of 'Parques eólicos en servicio' (licence URI CC_BY_4_0)")
    out["navarra"] = d

    d = fetch_util.snapshot_dir(CYL_GROUP, CYL_SOURCE, date)
    fetch_util.fetch(f"{CYL_API}/exports/csv", d, "parques_eolicos.csv", CC_BY, CYL_LICENCE_URL,
                     note=f"Opendatasoft export (';'-separated); {CYL_ATTRIBUTION}", params={"delimiter": ";"})
    fetch_util.fetch(CYL_API, d, "dataset_metadata.json", CC_BY, CYL_LICENCE_URL,
                     note="Opendatasoft dataset record (licence 'CC BY 4.0 ES', dates)")
    fetch_util.fetch(CYL_PAGE, d, "dataset_page.html", CC_BY, CYL_LICENCE_URL,
                     note="datosabiertos.jcyl.es dataset page (licence 'Creative Commons Reconocimiento 4.0')")
    out["cyl"] = d

    d = fetch_util.snapshot_dir(NOE_GROUP, NOE_SOURCE, date)
    fetch_util.fetch(NOE_WFS, d, "windkraftanlagen.json", CC_BY, NOE_LICENCE_URL,
                     note=f"NÖ WFS GetFeature {NOE_LAYER} (GeoJSON, EPSG:4326); {NOE_ATTRIBUTION}",
                     params={"request": "GetFeature", "version": "1.1.0", "typeName": NOE_LAYER, "srsName": "EPSG:4326",
                             "outputFormat": "application/json"}, timeout=300)
    fetch_util.fetch(NOE_PAGE, d, "dataset_page.html", CC_BY, NOE_LICENCE_URL,
                     note="data.gv.at record (licence 'Creative Commons Namensnennung 4.0 International')")
    fetch_util.fetch(NOE_TERMS, d, "nutzungsbedingungen.html", CC_BY, NOE_LICENCE_URL,
                     note="Land Niederösterreich, OGD Nutzungsbedingungen (attribution text)")
    out["noe"] = d
    return out


# ------------------------------------------------------------------------------------ derive

def _features(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["features"]


def _vertices(geom: dict) -> np.ndarray:
    """All coordinates of a GeoJSON geometry as an (n, 2) array."""
    def walk(c):
        if isinstance(c, (list, tuple)) and c and isinstance(c[0], (int, float)):
            yield c[:2]
        elif isinstance(c, (list, tuple)):
            for x in c:
                yield from walk(x)
    pts = list(walk(geom.get("coordinates", []))) if geom else []
    return np.asarray(pts, dtype=float).reshape(-1, 2)


def derive_navarra(d: Path) -> pd.DataFrame:
    """One row per park in service (parks layer), placed at the mean of its turbines (turbine
    layer, PARQUE = NOMBRE), else of its line's vertices; start = PUESTSERV (year)."""
    parks = _features(d / "navarra_parks.json")
    turbines = _features(d / "navarra_turbines.json")
    tb = pd.DataFrame([{**f["properties"], "_xy": _vertices(f["geometry"])} for f in turbines])
    tb["x"] = [xy[0, 0] if len(xy) else np.nan for xy in tb["_xy"]]
    tb["y"] = [xy[0, 1] if len(xy) else np.nan for xy in tb["_xy"]]
    tb["key"] = tb["PARQUE"].map(fleet_es.key)
    rows = []
    for f in parks:
        p = f["properties"]
        name = str(p.get("NOMBRE") or "").strip()
        t = tb[tb["key"] == fleet_es.key(name)]
        if len(t):
            x, y, located = float(t["x"].mean()), float(t["y"].mean()), "turbines"
        else:
            v = _vertices(f["geometry"])
            x, y, located = (float(v[:, 0].mean()), float(v[:, 1].mean()), "park line") if len(v) else (np.nan, np.nan, "none")
        lat, lon = fer.utm_to_latlon(x, y, zone=30) if np.isfinite(x) else (np.nan, np.nan)
        year = pd.to_numeric(p.get("PUESTSERV"), errors="coerce")
        base, phase = fleet_es.normalize_name(name)
        models = " | ".join(dict.fromkeys(str(m) for m in t["MODELO"].dropna())) if len(t) else None
        rows.append({"reg_id": f"NAV:{fleet_es.key(name)}", "name": name, "name_base": base, "name_phase": phase,
                     "community": "Navarra", "province": "NAVARRA", "municipality": None,
                     "mw": float(pd.to_numeric(p.get("POT_MW"), errors="coerce")),
                     "turbines": float(pd.to_numeric(p.get("NUMAEROS"), errors="coerce")),
                     "start": pd.Timestamp(f"{int(year)}-01-01") if np.isfinite(year) else pd.NaT,
                     "start_precision": "year", "latitude": float(lat), "longitude": float(lon), "located": located,
                     "registry": p.get("RAIPEE"), "model": models,
                     "repowering": bool(fleet_es.REPOWER_RE.search(fleet_es.ascii_upper(name))),
                     "note": f"PROMOTOR {p.get('PROMOTOR')}; EXPEDIENTE {p.get('EXPEDIENTE')}; turbine points {len(t)}"})
    out = pd.DataFrame(rows, columns=REGISTER_COLUMNS)
    dup = out["reg_id"].duplicated(keep=False)
    out.loc[dup, "reg_id"] = out.loc[dup, "reg_id"] + ":" + out[dup].groupby("reg_id").cumcount().add(1).astype(str)
    return out


def portal_date(value) -> pd.Timestamp:
    """The CyL portal's fecha_puesta_en_marcha, with day and month put back.

    The export writes ISO dates, but where the day is 12 or less, it swaps day and month (a
    day-first date read month-first upstream): SIERRA DEL MADERO FASE I is '1998-01-05' on the
    portal and 1 May 1998 in the energia.jcyl.es XLSX; 157 portal dates differ from the XLSX in this
    way (snapshot 2026-12-06). Four do not (VALDEPERO, PINTA Y GUINDALERA, LOS PEDREJONES, ENCINA
    are right as published), so derive_cyl takes the XLSX date wherever the farm joins and uses this
    only for a farm without one. The year is never affected."""
    t = pd.to_datetime(value, errors="coerce")
    if pd.isna(t) or t.day > 12:
        return t
    return pd.Timestamp(year=t.year, month=t.day, day=t.month)


def derive_cyl(d: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(farms, comparison with the energia.jcyl.es XLSX). The portal's rows are summed per farm
    (a farm with two turbine models or two provinces has several rows); each farm is joined to the
    XLSX list (registry code) by name base and province, and placed at the capacity-weighted centroid
    of its turbines in the shapefile (fleet_es / es_registers_qa.farm_centroids)."""
    import es_registers_qa as erq

    t = pd.read_csv(d / "parques_eolicos.csv", sep=";", dtype=str)
    t.columns = [c.strip() for c in t.columns]
    t["kw"] = pd.to_numeric(t["potencia_total_kw"], errors="coerce")
    t["n"] = pd.to_numeric(t["no_aerogene_radores"], errors="coerce")
    t["date"] = t["fecha_puesta_en_marcha"].map(portal_date)
    t["province_key"] = t["provincia"].map(fleet_es.key)
    g = t.groupby(["no", "nombre"], sort=False, dropna=False).agg(
        municipality=("termino_municipal", lambda s: " | ".join(dict.fromkeys(s.dropna()))),
        province=("provincia", lambda s: " | ".join(dict.fromkeys(s.dropna()))),
        province_key=("province_key", "first"), kw=("kw", "sum"), turbines=("n", "sum"), start=("date", "min"),
        model=("tecnologia", lambda s: " | ".join(dict.fromkeys(s.dropna()))), rows=("kw", "size")).reset_index()
    snap = Path(config.FLEET_REGISTER_DIR) / "ES" / "jcyl" / CYL_SHAPEFILE_SNAPSHOT
    farms_x, turbines = erq.read_cyl(snap)
    farms_x = farms_x.reset_index(drop=True)
    cent = erq.farm_centroids(farms_x, turbines)
    farms_x["xkey"] = farms_x["name"].map(fleet_es.key) + "|" + farms_x["province_key"]
    rows, comp = [], []
    used = set()
    for _, r in g.iterrows():
        k = fleet_es.key(r["nombre"]) + "|" + str(r["province_key"])
        hit = farms_x.index[(farms_x["xkey"] == k) & ~farms_x.index.isin(used)]
        if not len(hit):    # same name in the other province of a two-province farm, or kW only
            hit = farms_x.index[(farms_x["name"].map(fleet_es.key) == fleet_es.key(r["nombre"])) & ~farms_x.index.isin(used)]
        i = int(hit[0]) if len(hit) else None
        if i is not None:
            used.add(i)
        x = farms_x.loc[i] if i is not None else None
        c = cent.loc[i] if (i is not None and i in cent.index) else None
        base, phase = fleet_es.normalize_name(r["nombre"])
        reg = x["registry"] if x is not None and isinstance(x["registry"], str) else None
        rows.append({"reg_id": f"JCYL:{fleet_es.registry_key(reg) or 'no' + str(r['no'])}", "name": r["nombre"],
                     "name_base": base, "name_phase": phase, "community": "Castilla y León", "province": r["province"],
                     "municipality": r["municipality"], "mw": r["kw"] / 1000.0, "turbines": r["turbines"],
                     "start": x["start"] if (x is not None and pd.notna(x["start"])) else r["start"],
                     "start_precision": "day",
                     "latitude": float(c["t_lat"]) if c is not None else np.nan,
                     "longitude": float(c["t_lon"]) if c is not None else np.nan,
                     "located": "turbines" if c is not None else "none", "registry": reg, "model": r["model"],
                     "repowering": bool((reg and "/REP" in fleet_es.registry_key(reg))
                                        or fleet_es.REPOWER_RE.search(fleet_es.ascii_upper(r["nombre"]))),
                     "note": (f"turbine shapefile: {int(c['t_n'])} turbines, {c['t_mw']:.1f} MW, earliest turbine date "
                              f"{pd.Timestamp(c['t_start']):%Y-%m-%d}" if c is not None and pd.notna(c["t_start"])
                              else "not in the turbine shapefile")})
        comp.append({"no": r["no"], "name": r["nombre"], "portal kW": r["kw"], "portal date": r["start"],
                     "xlsx kW": x["kw"] if x is not None else np.nan, "xlsx date": x["start"] if x is not None else pd.NaT,
                     "registry": reg})
    out = pd.DataFrame(rows, columns=REGISTER_COLUMNS)
    dup = out["reg_id"].duplicated(keep=False)
    out.loc[dup, "reg_id"] = out.loc[dup, "reg_id"] + ":" + out[dup].groupby("reg_id").cumcount().add(1).astype(str)
    return out, pd.DataFrame(comp)


def derive_noe(d: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(farms, turbines). Built turbines (STATUS Errichtet) grouped per project (VORHABEN) and year
    of the completion report (DAT_MELD in Europe/Vienna): one register farm each, at the mean of its
    turbines; start = the earliest completion report of the group (day)."""
    feats = _features(d / "windkraftanlagen.json")
    t = pd.DataFrame([f["properties"] for f in feats])
    t["meld"] = pd.to_datetime(t["DAT_MELD"], utc=True, errors="coerce").dt.tz_convert("Europe/Vienna").dt.tz_localize(None).dt.normalize()
    t["mw"] = pd.to_numeric(t["LEISTG_WKA"], errors="coerce")
    t["lat"] = pd.to_numeric(t["WGS84_LAT"], errors="coerce")
    t["lon"] = pd.to_numeric(t["WGS84_LONG"], errors="coerce")
    built = t[t["STATUS"].astype(str).str.strip() == "Errichtet"].copy()
    built["year"] = built["meld"].dt.year
    rows = []
    for (proj, year), g in built.groupby(["VORHABEN", "year"], dropna=False, sort=True):
        name = str(proj).strip()
        rows.append({"reg_id": f"NOE:{fleet_es.key(name)}:{int(year) if pd.notna(year) else 'nodate'}", "name": name,
                     "name_base": name.upper(), "name_phase": None, "community": "Niederösterreich",
                     "province": " | ".join(dict.fromkeys(g["PBNAME"].dropna().astype(str))),
                     "municipality": " | ".join(dict.fromkeys(g["PGNAME"].dropna().astype(str))),
                     "mw": float(g["mw"].sum()), "turbines": float(len(g)), "start": g["meld"].min(),
                     "start_precision": "day", "latitude": float(g["lat"].mean()), "longitude": float(g["lon"].mean()),
                     "located": "turbines", "registry": None,
                     "model": " | ".join(dict.fromkeys(g["TYPE"].dropna().astype(str))),
                     "repowering": bool(g["REPOWERING"].astype(str).str.strip().str.lower().isin(["ja", "j", "true", "1", "yes"]).any()),
                     "note": f"BETREIBER {' | '.join(dict.fromkeys(g['BETREIBER'].dropna().astype(str)))}; completion "
                             f"reports {g['meld'].min():%Y-%m-%d} to {g['meld'].max():%Y-%m-%d}"})
    return pd.DataFrame(rows, columns=REGISTER_COLUMNS), t


def write_derived(d: Path, tables: dict[str, pd.DataFrame], summary: list[str], meta: dict) -> None:
    out = d / DERIVED
    out.mkdir(exist_ok=True)
    for name, df in tables.items():
        df.to_csv(out / name, index=False, lineterminator="\n")
    (out / "summary.md").write_text("\n".join(summary) + "\n", encoding="utf-8")
    sha = {e["file"]: e["sha256"] for e in fetch_util.read_manifest(d)}
    (out / MARKER).write_text(json.dumps({"derived_version": DERIVED_VERSION,
                                          "written": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                                          "script": "scripts/fetch_regional_registers.py", "sha256": sha, **meta},
                                         indent=2) + "\n", encoding="utf-8")


def _mw(x) -> str:
    return f"{x:,.1f}".replace(",", " ")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--date", default=None)
    parser.add_argument("--skip-download", action="store_true")
    args = parser.parse_args(argv)
    date = args.date or fetch_util.today()
    if args.skip_download:
        dirs = {"navarra": fetch_util.snapshot_dir(NAV_GROUP, NAV_SOURCE, date, create=False),
                "cyl": fetch_util.snapshot_dir(CYL_GROUP, CYL_SOURCE, date, create=False),
                "noe": fetch_util.snapshot_dir(NOE_GROUP, NOE_SOURCE, date, create=False)}
    else:
        dirs = download(date)

    nav = derive_navarra(dirs["navarra"])
    write_derived(dirs["navarra"], {"navarra_farms.csv": nav},
                  ["# Navarra wind parks in service (IDENA), snapshot " + date, "", NAV_ATTRIBUTION, "",
                   f"Parks: {len(nav)}, {_mw(nav['mw'].sum())} MW, {int(nav['turbines'].sum())} turbines; "
                   f"located by turbines {int((nav['located'] == 'turbines').sum())}, by the park line "
                   f"{int((nav['located'] == 'park line').sum())}; years {int(nav['start'].dt.year.min())}-"
                   f"{int(nav['start'].dt.year.max())}.",
                   f"Parks in service after 2025: {', '.join(nav.loc[nav['start'].dt.year > 2025, 'name'])}."],
                  {"farms": len(nav)})
    cyl, comp = derive_cyl(dirs["cyl"])
    same = (np.isclose(comp["portal kW"], comp["xlsx kW"]) & (comp["portal date"] == comp["xlsx date"])).sum()
    write_derived(dirs["cyl"], {"cyl_farms.csv": cyl, "cyl_portal_vs_xlsx.csv": comp},
                  ["# Castilla y León wind farms in operation (open-data portal), snapshot " + date, "", CYL_ATTRIBUTION, "",
                   f"Farms: {len(cyl)}, {_mw(cyl['mw'].sum())} MW, {int(cyl['turbines'].sum())} turbines; without a "
                   f"date: {int(cyl['start'].isna().sum())}; located by the turbine shapefile (ES/jcyl/{CYL_SHAPEFILE_SNAPSHOT}): "
                   f"{int((cyl['located'] == 'turbines').sum())}.",
                   f"Against the energia.jcyl.es XLSX of 31/12/2025: {int(comp['xlsx kW'].notna().sum())} farms joined, "
                   f"{int(same)} with the same kW and date."],
                  {"farms": len(cyl)})
    noe, tb = derive_noe(dirs["noe"])
    st = tb["STATUS"].astype(str).str.strip().value_counts()
    write_derived(dirs["noe"], {"noe_farms.csv": noe, "noe_turbines.csv": tb},
                  ["# Lower Austria wind turbines (Land Niederösterreich), snapshot " + date, "", NOE_ATTRIBUTION, "",
                   "Turbines by STATUS: " + ", ".join(f"{k} {v}" for k, v in st.items()) + ".",
                   f"Built turbines grouped per project and completion-report year: {len(noe)} farms, "
                   f"{_mw(noe['mw'].sum())} MW; completion reports {noe['start'].min():%Y-%m-%d} to {noe['start'].max():%Y-%m-%d}."],
                  {"farms": len(noe)})
    print(f"Navarra {len(nav)} parks {nav['mw'].sum():.1f} MW; CyL {len(cyl)} farms {cyl['mw'].sum():.1f} MW; "
          f"NÖ {len(noe)} farms {noe['mw'].sum():.1f} MW")


if __name__ == "__main__":
    main()
