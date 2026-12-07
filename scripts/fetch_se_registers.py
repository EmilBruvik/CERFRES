#!/usr/bin/env python3
"""Download Vindbrukskollen (Sweden's wind-turbine register) and derive the table the loader reads.

Source
------
Länsstyrelserna (the county administrative boards) with Energimyndigheten, Vindbrukskollen,
two turbine layers (LAYERS), one point per turbine:

- "LST Vindbrukskollen vindkraftverk miljötillstånd" (ext_foms_val.VBK_miljotillstand_vindkraftverk):
  projects that went through the environmental permit process (built, dismantled, current and
  dropped projects); turbine ID TIV_ID, project area ParentGUID.
- "LST Vindbrukskollen vindkraftverk anmälan och bygglov" (ext_foms_val.VBK_ovr_vindkraftverk):
  turbines built under a notification or a building permit only (smaller and older ones; built
  and dismantled only); turbine ID ETV_ID, no ParentGUID. Its UPPFORT of 1900-01-01 marks an
  unknown date.

Licence: CC0 1.0 for both (their ISO 19139 metadata records in Länsstyrelsernas
geodatakatalog; "Ingen begränsning" of access). The download link of each is read from its
INSPIRE ATOM feed; the feeds and the metadata records are saved with the data as the licence
record. Each zip holds a shapefile and a GeoPackage of the same layer; the GeoPackage is read with
sqlite3 (no GIS packages).

cyclone1 reached ext-dokument.lansstyrelsen.se on 2026-12-05 (the Windows curl fallback was not
needed).

Steps
-----
1. download into <config.FLEET_REGISTER_DIR>/SE/vbk/<date>/ (MANIFEST.json): per layer the zip,
   the ATOM feed and the metadata record.
2. derive into <snapshot>/derived/ (DERIVED.json written last):

   vbk_turbines.parquet  every turbine of both layers: layer ("miljötillstånd" / "anmälan och
                         bygglov"), object_id (unique within a layer), turbine_id (TIV_ID / ETV_ID), verk_id (VERKID, historic),
                         omr_id (OMRID), parent (ParentGUID: the project area), project (PROJNAMN),
                         status (STATUS), total_height_m, hub_m, rotor_m, maker (FABRIKATID; None for
                         "Uppgift saknas"), model, planned_mw, installed_mw (per turbine), built
                         (UPPFORT), dismantled (NEDMONTERAD: Ja/Nej), dismantled_date
                         (NEDMONTERAD_AR), county (LANSKOD), municipality (KOMKOD), e, n (SWEREF 99
                         TM, EPSG:3006; X_KOORD = E, Y_KOORD = N), ground_m (Z_KOORD), lat, lon
                         (WGS84 = GRS80/SWEREF 99 for this purpose, geodesy.sweref99tm_to_wgs84),
                         created, changed
   summary.md            turbines and MW by status, years, coordinates

E/N of 0 are missing coordinates (projects without placed turbines); they become NaN. The point
geometry is compared with E/N in summary.md.

    python scripts/fetch_se_registers.py                     # download today and derive
    python scripts/fetch_se_registers.py --date 2026-12-05 --skip-download
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sqlite3
import struct
import sys
import tempfile
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fetch_util
import geodesy

GROUP, SOURCE = "SE", "vbk"
DERIVED = "derived"
MARKER = "DERIVED.json"
DERIVED_VERSION = 1

ATOM = "https://ext-dokument.lansstyrelsen.se/gemensamt/geodata/ATOM/ATOM_{layer}.xml"
METADATA = "https://ext-geodatakatalog.lansstyrelsen.se/GeodataKatalogen/srv/api/records/{id}/formatters/xml"
# layer -> (short name, metadata record, file-name suffix of the saved feed and record)
LAYERS = {
    "ext_foms_val.VBK_miljotillstand_vindkraftverk": ("miljötillstånd", "ed5814b2-08bf-493a-a164-7819e1b590d6", ""),
    "ext_foms_val.VBK_ovr_vindkraftverk": ("anmälan och bygglov", "1aef8607-7f79-4b1e-9e08-03b828b38248", "_ovr"),
}
LICENCE = "CC0 1.0"
LICENCE_URL = "https://creativecommons.org/publicdomain/zero/1.0/legalcode.sv"
ATTRIBUTION = "Länsstyrelserna, Vindbrukskollen (vindkraftverk), CC0 1.0"

COLUMNS = {
    "OBJECTID": "object_id", "TIV_ID": "turbine_id", "VERKID": "verk_id", "OMRID": "omr_id",
    "ParentGUID": "parent", "PROJNAMN": "project", "STATUS": "status", "TOTALHOJD": "total_height_m",
    "NAVHOJD": "hub_m", "ROTDIAMETER": "rotor_m", "FABRIKATID": "maker", "MODELL": "model",
    "PLAN_EFFEKT_TOT": "planned_mw", "INST_EFFEKT_TOT": "installed_mw", "UPPFORT": "built",
    "NEDMONTERAD": "dismantled", "NEDMONTERAD_AR": "dismantled_date", "LANSKOD": "county",
    "KOMKOD": "municipality", "X_KOORD": "e", "Y_KOORD": "n", "Z_KOORD": "ground_m",
    "skapad_datum": "created", "andrad_datum": "changed",
}
TEXT = ["turbine_id", "verk_id", "omr_id", "parent", "project", "status", "maker", "model", "dismantled",
        "county", "municipality"]
NUMBER = ["object_id", "total_height_m", "hub_m", "rotor_m", "planned_mw", "installed_mw", "e", "n", "ground_m"]
DATES = ["built", "dismantled_date", "created", "changed"]
MISSING_TEXT = {"Uppgift saknas"}


# ------------------------------------------------------------------------------------ download

def zip_url(atom_xml: str) -> str:
    """The zip link of the ATOM feed."""
    m = re.search(r'<link href="([^"]+\.zip)"', atom_xml)
    if not m:
        raise ValueError("no zip link in the Vindbrukskollen ATOM feed")
    return m.group(1)


def download(date: str | None) -> Path:
    directory = fetch_util.snapshot_dir(GROUP, SOURCE, date)
    for layer, (short, meta_id, suffix) in LAYERS.items():
        path, _, _ = fetch_util.fetch(ATOM.format(layer=layer), directory, f"atom_feed{suffix}.xml", LICENCE,
                                      LICENCE_URL, "INSPIRE ATOM feed of the dataset (download link, update time)")
        url = zip_url(path.read_text(encoding="utf-8"))
        fetch_util.fetch(METADATA.format(id=meta_id), directory, f"metadata{suffix}_iso19139.xml", LICENCE,
                         LICENCE_URL, f"ISO 19139 metadata record {meta_id} (states CC0 1.0, EPSG:3006)")
        path, entry, new = fetch_util.fetch(url, directory, f"{layer}.zip", LICENCE, LICENCE_URL,
                                            f"Vindbrukskollen wind turbines, {short} (shapefile + GeoPackage, "
                                            "SWEREF 99 TM)", timeout=600)
        print(f"{'Downloaded' if new else 'Present'}: {path} ({entry['bytes']} bytes)", flush=True)
    return directory


# ------------------------------------------------------------------------------------ derive

def gpkg_point(blob) -> tuple[float, float]:
    """(x, y) of the first point of a GeoPackage point or multipoint blob; NaN if empty."""
    if blob is None or len(blob) < 8 or blob[:2] != b"GP":
        return np.nan, np.nan
    flags = blob[3]
    env = (flags >> 1) & 0x07
    off = 8 + {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}.get(env, 0)
    wkb = blob[off:]
    if len(wkb) < 5:
        return np.nan, np.nan
    end = "<" if wkb[0] == 1 else ">"
    gtype = struct.unpack(end + "I", wkb[1:5])[0] % 1000
    if gtype == 1:
        x, y = struct.unpack(end + "dd", wkb[5:21])
    elif gtype == 4:
        if struct.unpack(end + "I", wkb[5:9])[0] == 0:
            return np.nan, np.nan
        end2 = "<" if wkb[9] == 1 else ">"
        x, y = struct.unpack(end2 + "dd", wkb[14:30])
    else:
        return np.nan, np.nan
    return x, y


def read_gpkg(path: str | Path) -> pd.DataFrame:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        table, geom = con.execute(
            "select c.table_name, g.column_name from gpkg_contents c join gpkg_geometry_columns g "
            "on g.table_name = c.table_name where c.data_type = 'features'").fetchone()
        df = pd.read_sql(f'select * from "{table}"', con)
    finally:
        con.close()
    xy = [gpkg_point(b) for b in df.pop(geom)]
    df["geom_e"] = [p[0] for p in xy]
    df["geom_n"] = [p[1] for p in xy]
    return df


def parse(raw: pd.DataFrame) -> pd.DataFrame:
    """The turbine table with parsed columns and WGS84 coordinates."""
    out = pd.DataFrame(index=raw.index)
    for src, dst in COLUMNS.items():
        out[dst] = raw[src] if src in raw.columns else None
    if "turbine_id" in out.columns and out["turbine_id"].isna().all() and "ETV_ID" in raw.columns:
        out["turbine_id"] = raw["ETV_ID"]           # the notification layer's turbine ID
    for c in TEXT:
        t = out[c].astype("string").str.strip()
        t = t.where((t != "") & ~t.isin(MISSING_TEXT))
        out[c] = t.astype(object).where(t.notna(), None)
    for c in NUMBER:
        out[c] = pd.to_numeric(out[c], errors="coerce").astype(float)
    for c in DATES:
        out[c] = pd.to_datetime(out[c], errors="coerce")
    for c in ("e", "n"):
        out[c] = out[c].where(out[c] > 0)
    out["geom_e"] = pd.to_numeric(raw.get("geom_e"), errors="coerce") if "geom_e" in raw.columns else np.nan
    out["geom_n"] = pd.to_numeric(raw.get("geom_n"), errors="coerce") if "geom_n" in raw.columns else np.nan
    lat, lon = geodesy.sweref99tm_to_wgs84(out["e"].to_numpy(), out["n"].to_numpy())
    out["lat"], out["lon"] = lat, lon
    return out


def summary(t: pd.DataFrame, src: str) -> str:
    lines = [f"# Vindbrukskollen, derived from {src}", ""]
    g = t.groupby([t["layer"], t["status"].fillna("(none)")]).agg(
        turbines=("object_id", "size"), installed_mw=("installed_mw", "sum"), planned_mw=("planned_mw", "sum"),
        built=("built", "count"), dismantled_date=("dismantled_date", "count"),
        with_xy=("e", "count")).reset_index()
    lines += ["| Layer | Status | Turbines | Installed MW | Planned MW | UPPFORT set | NEDMONTERAD_AR set | With E/N |",
              "|---|---|---:|---:|---:|---:|---:|---:|"]
    for _, r in g.iterrows():
        lines.append(f"| {r['layer']} | {r['status']} | {r['turbines']} | {r['installed_mw']:.1f} | {r['planned_mw']:.1f} | "
                     f"{r['built']} | {r['dismantled_date']} | {r['with_xy']} |")
    d = np.hypot(t["e"] - t["geom_e"], t["n"] - t["geom_n"])
    lines += ["", f"E/N against the point geometry: {int((d <= 1).sum())} within 1 m, {int((d > 1).sum())} further, "
              f"{int(d.isna().sum())} without one or the other.",
              f"Built (UPPFORT) {t['built'].min():%Y-%m-%d} to {t['built'].max():%Y-%m-%d}; "
              f"lat {t['lat'].min():.3f}–{t['lat'].max():.3f}, lon {t['lon'].min():.3f}–{t['lon'].max():.3f}."]
    return "\n".join(lines) + "\n"


def derive(directory: Path) -> Path:
    tables, names, sums = [], [], {}
    for layer, (short, _, _) in LAYERS.items():
        src = directory / f"{layer}.zip"
        if not src.is_file():
            raise FileNotFoundError(f"no {src.name} in {directory}")
        with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(src) as z:
            name = next(n for n in z.namelist() if n.lower().endswith(".gpkg"))
            raw = read_gpkg(Path(z.extract(name, tmp)))
        t = parse(raw)
        t.insert(0, "layer", short)
        tables.append(t)
        names.append(f"{src.name}/{name}")
        sums[src.name] = fetch_util.sha256_of(src)
    table = pd.concat(tables, ignore_index=True)
    key = table["layer"] + "|" + table["object_id"].astype(str)
    if key.duplicated().any():
        raise ValueError("Vindbrukskollen OBJECTIDs repeat within a layer")
    out = directory / DERIVED
    out.mkdir(exist_ok=True)
    table.to_parquet(out / "vbk_turbines.parquet", index=False)
    (out / "summary.md").write_text(summary(table, ", ".join(names)), encoding="utf-8")
    (out / MARKER).write_text(json.dumps({
        "version": DERIVED_VERSION, "source": names, "sha256": sums,
        "rows": int(len(table)), "written": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "transform": "geodesy.sweref99tm_to_wgs84 (TM inverse on GRS80; SWEREF 99 = ETRS89 = WGS84 at < 1 m)",
    }, indent=2) + "\n", encoding="utf-8")
    print(f"Derived {len(table)} turbines into {out}", flush=True)
    return out


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--date", help="snapshot date (default: today)")
    p.add_argument("--skip-download", action="store_true")
    a = p.parse_args(argv)
    directory = (fetch_util.snapshot_dir(GROUP, SOURCE, a.date, create=False) if a.skip_download
                 else download(a.date))
    derive(directory)


if __name__ == "__main__":
    main()
