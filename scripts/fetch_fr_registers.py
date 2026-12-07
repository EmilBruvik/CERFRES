#!/usr/bin/env python3
"""Download the French wind registers (Géorisques éolien terrestre, ODRÉ national register) and derive tables.

Sources (all Licence Ouverte / Etalab 2.0)
------------------------------------------
1. Géorisques "Éolien terrestre" (OREOL database, Ministère de la Transition écologique / BRGM),
   GEORISQUES_PAGE_URL. WFS layers ms:eolienne_wfs (turbines) and ms:parc_wfs (parks):
   - eolienne.csv, parc.csv: the CSV downloads named on the Géorisques page (SRSNAME EPSG:3857).
     In the CSV, turbine coordinates are attributes x_aerogenerateur / y_aerogenerateur in the CRS
     of the column epsg (2154, Lambert-93, in metropolitan France), printed with about 7
     significant digits (y to 10 m in some rows); x_parc / y_parc of parc.csv are lon / lat.
   - eolienne_4326.gml: the same turbine layer as GML 3.2 with SRSNAME EPSG:4326: the point
     geometry to 6 decimals (about 0.1 m). Used for the turbine coordinates.
   parc.csv has one row per commune of a park: deduplicated on id_parc.
2. ODRÉ "Registre national des installations de production et de stockage d'électricité"
   (RTE, Enedis, EDF SEI, ELD): the current dataset (ODRE_DATASET) and the year-end snapshots
   ODRE_DATASET-3112YY, YY = 17 ... 25. Full CSV exports (';'), with dataset metadata (JSON).
3. Commune centroids (PV assessment only): geo.api.gouv.fr "Découpage administratif" (from IGN
   Admin Express; Licence Ouverte / Etalab 2.0): code INSEE, name, centre.

Derived tables in <snapshot>/derived/ (DERIVED.json last):
   georisques/derived/turbines.parquet   one row per turbine: CSV attributes, lat/lon from the GML
                                          (Lambert-93 inverse of the CSV x/y where the GML lacks it),
                                          and the distance between the two
   georisques/derived/parks.parquet      one row per id_parc (communes joined with '|')
   odre/derived/odre_<snapshot>.parquet  wind and solar rows of each export (all columns)
   odre/derived/odre_totals.csv          MW per snapshot, filière and technology (in service)

    python scripts/fetch_fr_registers.py                       # download today and convert
    python scripts/fetch_fr_registers.py --date 2026-12-05 --skip-download
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import fetch_util

GROUP = "FR"
GEORISQUES, ODRE, COMMUNES = "georisques", "odre", "geo_api_communes"
DERIVED = "derived"
MARKER = "DERIVED.json"
DERIVED_VERSION = 2  # 2: ODRÉ dates in yyyy-mm-dd (311222) parsed

LICENCE = "Licence Ouverte / Open Licence 2.0 (Etalab)"
LICENCE_URL = "https://www.etalab.gouv.fr/licence-ouverte-open-licence/"
GEORISQUES_PAGE_URL = "https://www.georisques.gouv.fr/donnees/bases-de-donnees/eolien-terrestre"
GEORISQUES_ATTRIBUTION = ("Géorisques, base Éolien terrestre (OREOL), Ministère de la Transition écologique / "
                          "BRGM, Licence Ouverte / Etalab 2.0")
WFS = "https://mapsref.brgm.fr/wxs/georisques/georisques_dl?SERVICE=WFS&VERSION=2.0.0&REQUEST=GetFeature"
WFS_CSV = WFS + "&TYPENAMES=ms:{layer}&SRSNAME=urn:ogc:def:crs:EPSG::3857&OUTPUTFORMAT=CSV"
WFS_GML_4326 = WFS + "&TYPENAMES=ms:{layer}&SRSNAME=urn:ogc:def:crs:EPSG::4326"

ODRE_API = "https://odre.opendatasoft.com/api/explore/v2.1/catalog/datasets"
ODRE_DATASET = "registre-national-installation-production-stockage-electricite-agrege"
ODRE_SNAPSHOT_YEARS = tuple(range(2017, 2026))
ODRE_ATTRIBUTION = ("ODRÉ, Registre national des installations de production et de stockage d'électricité "
                    "(RTE, Enedis, EDF SEI, ELD), Licence Ouverte / Etalab 2.0")
ODRE_KEEP_FILIERES = ("Eolien", "Solaire")

COMMUNES_URL = ("https://geo.api.gouv.fr/communes?fields=code,nom,centre,codeDepartement,codeRegion,population"
                "&format=json&geometry=centre")
COMMUNES_PAGE_URL = "https://geo.api.gouv.fr/decoupage-administratif"


def odre_dataset_id(year: int | None) -> str:
    """The current dataset (year None) or the year-end snapshot of year (…-3112YY)."""
    return ODRE_DATASET if year is None else f"{ODRE_DATASET}-3112{year % 100:02d}"


# ------------------------------------------------------------------------------------ geodesy

GRS80_A = 6378137.0
GRS80_E = 0.0818191910428158


def lambert93_to_latlon(x, y):
    """(lat, lon) in degrees from RGF93 / Lambert-93 (EPSG:2154): Lambert conformal conic with two
    standard parallels (44°, 49°), origin 46.5° N 3° E, false easting 700 000 m, northing 6 600 000 m."""
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    a, e = GRS80_A, GRS80_E
    phi1, phi2, phi0, lam0 = map(np.deg2rad, (49.0, 44.0, 46.5, 3.0))
    x0, y0 = 700000.0, 6600000.0

    def m(phi):
        return np.cos(phi) / np.sqrt(1 - (e * np.sin(phi)) ** 2)

    def t(phi):
        return np.tan(np.pi / 4 - phi / 2) / ((1 - e * np.sin(phi)) / (1 + e * np.sin(phi))) ** (e / 2)

    n = (np.log(m(phi1)) - np.log(m(phi2))) / (np.log(t(phi1)) - np.log(t(phi2)))
    big_f = m(phi1) / (n * t(phi1) ** n)
    rho0 = a * big_f * t(phi0) ** n
    dx, dy = x - x0, rho0 - (y - y0)
    rho = np.sign(n) * np.sqrt(dx ** 2 + dy ** 2)
    theta = np.arctan2(dx, dy)
    tt = (rho / (a * big_f)) ** (1 / n)
    phi = np.pi / 2 - 2 * np.arctan(tt)
    for _ in range(10):
        phi = np.pi / 2 - 2 * np.arctan(tt * ((1 - e * np.sin(phi)) / (1 + e * np.sin(phi))) ** (e / 2))
    lam = theta / n + lam0
    return np.rad2deg(phi), np.rad2deg(lam)


def haversine_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = (np.deg2rad(np.asarray(v, dtype=float)) for v in (lat1, lon1, lat2, lon2))
    h = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * np.arcsin(np.sqrt(np.clip(h, 0, 1)))


# ------------------------------------------------------------------------------------ download

def download(date: str | None) -> dict[str, Path]:
    g_dir = fetch_util.snapshot_dir(GROUP, GEORISQUES, date)
    o_dir = fetch_util.snapshot_dir(GROUP, ODRE, date)
    c_dir = fetch_util.snapshot_dir(GROUP, COMMUNES, date)

    def get(url, directory, name, note, licence=LICENCE, timeout=1800):
        for attempt in range(6):
            try:
                path, entry, new = fetch_util.fetch(url, directory, name, licence, LICENCE_URL, note, timeout=timeout)
                print(f"{'Downloaded' if new else 'Present'}: {path} ({entry['bytes']} bytes)", flush=True)
                return path
            except Exception as exc:  # network drops: wait and retry
                wait = 60 * (attempt + 1)
                print(f"  {name}: {exc}; retry in {wait} s", flush=True)
                import time
                time.sleep(wait)
        raise RuntimeError(f"could not download {url}")

    get(GEORISQUES_PAGE_URL, g_dir, "page.html", "Géorisques page 'Éolien terrestre' (licence and download links)")
    get(WFS_CSV.format(layer="eolienne_wfs"), g_dir, "eolienne.csv", "WFS ms:eolienne_wfs, CSV (turbines)")
    get(WFS_CSV.format(layer="parc_wfs"), g_dir, "parc.csv", "WFS ms:parc_wfs, CSV (parks; one row per commune)")
    get(WFS_GML_4326.format(layer="eolienne_wfs"), g_dir, "eolienne_4326.gml",
        "WFS ms:eolienne_wfs, GML 3.2 in EPSG:4326 (turbine point geometry)")

    for year in (None,) + ODRE_SNAPSHOT_YEARS:
        ds = odre_dataset_id(year)
        get(f"{ODRE_API}/{ds}", o_dir, f"{ds}.json", "ODRÉ dataset metadata (licence, title, dates)")
        get(f"{ODRE_API}/{ds}/exports/csv?delimiter=%3B", o_dir, f"{ds}.csv", "ODRÉ full CSV export")

    get(COMMUNES_URL, c_dir, "communes.json", "geo.api.gouv.fr communes with centre (from IGN Admin Express)")
    get(COMMUNES_PAGE_URL, c_dir, "page.html", "geo.api.gouv.fr documentation page (source and licence)")
    return {GEORISQUES: g_dir, ODRE: o_dir, COMMUNES: c_dir}


# ------------------------------------------------------------------------------------ convert

GML_NS = {"gml": "http://www.opengis.net/gml/3.2", "ms": "http://mapserver.gis.umn.edu/mapserver",
          "wfs": "http://www.opengis.net/wfs/2.0"}


def read_gml_points(path: Path) -> pd.DataFrame:
    """id_aerogenerateur, id_parc, lat, lon of every feature of the turbine GML (EPSG:4326, axis
    order lat lon)."""
    rows = []
    member = f"{{{GML_NS['ms']}}}eolienne_wfs"
    for _, el in ET.iterparse(path, events=("end",)):
        if el.tag != member:
            continue
        pos = el.find(".//gml:pos", GML_NS)
        tid = el.find("ms:id_aerogenerateur", GML_NS)
        pid = el.find("ms:id_parc", GML_NS)
        lat, lon = (float(v) for v in pos.text.split()) if pos is not None and pos.text else (np.nan, np.nan)
        rows.append({"id_aerogenerateur": tid.text if tid is not None else None,
                     "id_parc": pid.text if pid is not None else None, "lat_gml": lat, "lon_gml": lon})
        el.clear()
    return pd.DataFrame(rows)


def _write_marker(directory: Path, meta: dict) -> None:
    meta = {"derived_version": DERIVED_VERSION, "written": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "script": "scripts/fetch_fr_registers.py"} | meta
    (directory / MARKER).write_text(json.dumps(meta, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")


def convert_georisques(snapshot: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    turb = pd.read_csv(snapshot / "eolienne.csv", dtype=str, encoding="utf-8")
    parc = pd.read_csv(snapshot / "parc.csv", dtype=str, encoding="utf-8")
    for c in ("puissance_mw", "hauteur_totale", "hauteur_mat_nacelle", "diametre_rotor", "x_aerogenerateur",
              "y_aerogenerateur"):
        turb[c] = pd.to_numeric(turb[c], errors="coerce")
    turb["date_maj"] = pd.to_datetime(turb["date_maj"], errors="coerce")
    gml = read_gml_points(snapshot / "eolienne_4326.gml")
    if gml["id_aerogenerateur"].duplicated().any():
        raise ValueError("duplicated turbine IDs in the GML")
    turb = turb.merge(gml.drop(columns="id_parc"), on="id_aerogenerateur", how="left", validate="one_to_one")
    lat93, lon93 = np.full(len(turb), np.nan), np.full(len(turb), np.nan)
    l93 = turb["epsg"] == "2154"
    lat93[l93.to_numpy()], lon93[l93.to_numpy()] = lambert93_to_latlon(turb.loc[l93, "x_aerogenerateur"],
                                                                         turb.loc[l93, "y_aerogenerateur"])
    turb["lat_csv"], turb["lon_csv"] = lat93, lon93
    turb["lat"] = turb["lat_gml"].where(turb["lat_gml"].notna(), turb["lat_csv"])
    turb["lon"] = turb["lon_gml"].where(turb["lon_gml"].notna(), turb["lon_csv"])
    turb["gml_vs_csv_m"] = haversine_km(turb["lat_gml"], turb["lon_gml"], turb["lat_csv"], turb["lon_csv"]) * 1000

    communes = parc.groupby("id_parc").agg(
        communes=("nom_commune", lambda s: "|".join(dict.fromkeys(x for x in s if isinstance(x, str)))),
        codes_insee=("code_insee", lambda s: "|".join(dict.fromkeys(x for x in s if isinstance(x, str)))),
        commune_rows=("id_parc", "size"))
    parks = parc.drop_duplicates("id_parc").set_index("id_parc").drop(columns=["code_insee", "nom_commune"])
    parks = parks.join(communes).reset_index()
    parks["puissance_parc_mw"] = pd.to_numeric(parks["puissance_parc_mw"], errors="coerce")
    parks["nombre_aerogenerateur"] = pd.to_numeric(parks["nombre_aerogenerateur"], errors="coerce")
    for c in ("x_parc", "y_parc"):
        parks[c] = pd.to_numeric(parks[c], errors="coerce")
    for c in [c for c in parks.columns if c.startswith("date_")]:
        parks[c] = pd.to_datetime(parks[c], errors="coerce")
    # Rows of one park that disagree on anything but the commune (should not happen).
    varying = [c for c in parc.columns if c not in ("code_insee", "nom_commune")
               and (parc.groupby("id_parc")[c].nunique(dropna=False) > 1).any()]

    out = snapshot / DERIVED
    out.mkdir(exist_ok=True)
    turb.to_parquet(out / "turbines.parquet", index=False)
    parks.to_parquet(out / "parks.parquet", index=False)
    dist = turb["gml_vs_csv_m"]
    lines = [f"# Géorisques éolien terrestre, snapshot {snapshot.name}", "", f"{GEORISQUES_ATTRIBUTION}.", "",
             f"parc.csv: {len(parc)} rows (one per commune), {len(parks)} parks (id_parc). Columns that vary within "
             f"a park other than the commune: {varying or 'none'}.",
             f"eolienne.csv: {len(turb)} turbines; epsg values {turb['epsg'].value_counts().to_dict()}; GML points "
             f"found for {int(turb['lat_gml'].notna().sum())}.",
             f"GML (EPSG:4326) against the CSV's Lambert-93 x/y (inverted here): median {dist.median():.1f} m, "
             f"99th percentile {dist.quantile(0.99):.1f} m, max {dist.max():.1f} m.", "",
             "| etat_parc | Parks | Park MW | Turbines | Turbine MW |", "|---|---:|---:|---:|---:|"]
    for state in list(parks["etat_parc"].dropna().unique()) + [None]:
        p = parks[parks["etat_parc"].isna()] if state is None else parks[parks["etat_parc"] == state]
        t = turb[turb["etat_parc"].isna()] if state is None else turb[turb["etat_parc"] == state]
        lines.append(f"| {state or '(empty: en instruction)'} | {len(p)} | {p['puissance_parc_mw'].sum():,.1f} | {len(t)} | "
                     f"{t['puissance_mw'].sum():,.1f} |".replace(",", " "))
    lines += ["", f"renouvellement: {parks['renouvellement'].value_counts(dropna=False).to_dict()}"]
    text = "\n".join(lines) + "\n"
    (out / "summary.md").write_text(text, encoding="utf-8")
    _write_marker(out, {"turbines": len(turb), "parks": len(parks), "parc_rows": len(parc),
                        "sha256": {p: fetch_util.sha256_of(snapshot / p) for p in ("eolienne.csv", "parc.csv",
                                                                                   "eolienne_4326.gml")}})
    print(text, flush=True)
    return turb, parks


ODRE_DATES = ("dateraccordement", "datederaccordement", "datemiseenservice", "datedebutversion")


def read_odre_csv(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, sep=";", dtype=str, encoding="utf-8-sig", low_memory=False)
    for c in ODRE_DATES:
        if c in df.columns:
            # dd/mm/yyyy in most exports; the 311222 snapshot writes yyyy-mm-dd
            s = df[c]
            dmy = pd.to_datetime(s, format="%d/%m/%Y", errors="coerce")
            df[c] = dmy.fillna(pd.to_datetime(s, format="%Y-%m-%d", errors="coerce"))
    for c in ("puismaxinstallee", "puismaxrac", "nbgroupes", "nbinstallations"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def convert_odre(snapshot: Path) -> pd.DataFrame:
    out = snapshot / DERIVED
    out.mkdir(exist_ok=True)
    totals = []
    for year in (None,) + ODRE_SNAPSHOT_YEARS:
        ds = odre_dataset_id(year)
        df = read_odre_csv(snapshot / f"{ds}.csv")
        meta = json.loads((snapshot / f"{ds}.json").read_text(encoding="utf-8"))
        title = meta.get("metas", {}).get("default", {}).get("title")
        keep = df[df["filiere"].isin(ODRE_KEEP_FILIERES)].copy()
        keep["snapshot"] = "current" if year is None else str(year)
        keep.to_parquet(out / f"odre_{'current' if year is None else year}.parquet", index=False)
        for (fil, tech, reg), g in keep.groupby(["filiere", "technologie", "regime"], dropna=False):
            totals.append({"snapshot": "current" if year is None else year, "title": title, "filiere": fil,
                           "technologie": tech, "regime": reg, "rows": len(g),
                           "installations": g["nbinstallations"].sum(), "MW": g["puismaxinstallee"].sum() / 1000})
    tot = pd.DataFrame(totals)
    tot.to_csv(out / "odre_totals.csv", index=False, lineterminator="\n")
    _write_marker(out, {"datasets": [odre_dataset_id(y) for y in (None,) + ODRE_SNAPSHOT_YEARS]})
    wind = tot[tot["filiere"] == "Eolien"].pivot_table(index="snapshot", columns="technologie", values="MW", aggfunc="sum")
    print(wind.round(0).to_string(), flush=True)
    return tot


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--date", help="snapshot date (default: today)")
    parser.add_argument("--skip-download", action="store_true")
    parser.add_argument("--download-only", action="store_true")
    args = parser.parse_args(argv)
    if args.skip_download:
        dirs = {s: fetch_util.snapshot_dir(GROUP, s, args.date, create=False) for s in (GEORISQUES, ODRE, COMMUNES)}
    else:
        dirs = download(args.date)
    if args.download_only:
        return
    convert_georisques(dirs[GEORISQUES])
    convert_odre(dirs[ODRE])


if __name__ == "__main__":
    main()
