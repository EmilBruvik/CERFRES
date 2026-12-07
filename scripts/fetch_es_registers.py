#!/usr/bin/env python3
"""Download the Spanish wind registers (MITECO Electra, Junta de Castilla y León) and derive tables.

Sources
-------
1. MITECO, "Registro administrativo de instalaciones de producción de energía eléctrica" (Electra).
   Catalogue: CATALOGUE_URL. Licence CC BY 4.0. Files: the XLSX and CSV export (ELECTRA_XLSX_URL,
   ELECTRA_CSV_URL). Sheet "Fases": one row per installation phase, without a technology field.
2. Junta de Castilla y León, "Parques eólicos en Castilla y León" (JCYL_PAGE_URL): the list of farms
   in operation at 31/12/2025 (XLSX) and the turbine shapefile (ZIP, ETRS89 / UTM 30N,
   EPSG:25830). Emil confirmed on 2026-12-05 that these files may be redistributed.

Steps
-----
1. download through fetch_util into <config.FLEET_REGISTER_DIR>/ES/electra/<date>/ and
   ES/jcyl/<date>/ (MANIFEST.json each). The source pages are saved too, as the record of the
   licence text.
2. convert into <snapshot>/derived/ of each source (written last: DERIVED.json):

   electra/derived/electra_phases.parquet   every phase row of "Fases", parsed: kW as float
                                            (decimal comma), dates as dates, plus the wind rule
                                            (is_wind, wind_rule) of electra_wind_rule()
   electra/derived/electra_wind.csv          the rows classified as wind
   electra/derived/summary.md                counts, MW, the rule's hits per pattern, borderline names
   jcyl/derived/jcyl_farms.csv               the farm list (one row per farm)
   jcyl/derived/jcyl_turbines.csv            one row per turbine with lat/lon (WGS84; ETRS89 is
                                             treated as WGS84, < 1 m)
   jcyl/derived/summary.md

The shapefile is read with the standard library (shapefile_points: dBase attributes and point
geometry), because pyshp, fiona and geopandas are not installed on cyclone1. UTM is inverted with
utm_to_latlon (Krüger series, GRS80).

    python scripts/fetch_es_registers.py                       # download today and convert
    python scripts/fetch_es_registers.py --date 2026-12-05 --skip-download
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import math
import re
import struct
import sys
import unicodedata
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import fetch_util

GROUP = "ES"
ELECTRA, JCYL = "electra", "jcyl"
DERIVED = "derived"
MARKER = "DERIVED.json"
DERIVED_VERSION = 1

CATALOGUE_URL = "https://catalogo.datosabiertos.miteco.gob.es/catalogo/dataset/99675f6c-d6ed-4aba-9de3-72a925d418bc"
ELECTRA_XLSX_URL = "https://energia.serviciosmin.gob.es/Electra/descargarExcelProduccion.aspx"
ELECTRA_CSV_URL = "https://energia.serviciosmin.gob.es/Electra/descargarCSVProduccion.aspx"
ELECTRA_LICENCE = "CC BY 4.0"
ELECTRA_LICENCE_URL = "https://creativecommons.org/licenses/by/4.0/"
ELECTRA_ATTRIBUTION = ("Ministerio para la Transición Ecológica y el Reto Demográfico (MITECO), Registro "
                       "administrativo de instalaciones de producción de energía eléctrica, CC BY 4.0")

JCYL_HOST = "https://energia.jcyl.es"
JCYL_PAGE_URL = f"{JCYL_HOST}/web/es/energias-renovables-ordenacion-energetica/parques-eolicos-castilla-leon.html"
JCYL_LICENCE = "redistribution confirmed by Emil Bruvik on 2026-12-05 (no licence stated on the page)"
JCYL_ATTRIBUTION = "Junta de Castilla y León, Ente Regional de la Energía (EREN), Parques eólicos en Castilla y León"
# Links on the page (2026-12-05); found again on the saved page if they change.
JCYL_XLSX_RE = re.compile(r'href="([^"]*Parques_eolicos_en_funcionamiento\.xlsx[^"]*)"', re.IGNORECASE)
JCYL_ZIP_RE = re.compile(r'href="([^"]*En%20servicio%20PE[^"]*\.zip[^"]*)"', re.IGNORECASE)


# ------------------------------------------------------------------------------------ geodesy

GRS80_A = 6378137.0
GRS80_F = 1 / 298.257222101


def utm_to_latlon(easting, northing, zone: int = 30, a: float = GRS80_A, f: float = GRS80_F):
    """(lat, lon) in degrees from UTM (northern hemisphere), Krüger's series to n^3 (mm accuracy
    within a few degrees of the central meridian). ETRS89 / UTM 30N is EPSG:25830."""
    e = np.asarray(easting, dtype=float)
    nn = np.asarray(northing, dtype=float)
    k0, e0 = 0.9996, 500000.0
    n = f / (2 - f)
    big_a = a / (1 + n) * (1 + n ** 2 / 4 + n ** 4 / 64)
    beta = (n / 2 - 2 * n ** 2 / 3 + 37 * n ** 3 / 96, n ** 2 / 48 + n ** 3 / 15, 17 * n ** 3 / 480)
    delta = (2 * n - 2 * n ** 2 / 3 - 2 * n ** 3, 7 * n ** 2 / 3 - 8 * n ** 3 / 5, 56 * n ** 3 / 15)
    xi = nn / (k0 * big_a)
    eta = (e - e0) / (k0 * big_a)
    xi_p, eta_p = xi.copy(), eta.copy()
    for j, b in enumerate(beta, start=1):
        xi_p = xi_p - b * np.sin(2 * j * xi) * np.cosh(2 * j * eta)
        eta_p = eta_p - b * np.cos(2 * j * xi) * np.sinh(2 * j * eta)
    chi = np.arcsin(np.sin(xi_p) / np.cosh(eta_p))
    phi = chi.copy()
    for j, d in enumerate(delta, start=1):
        phi = phi + d * np.sin(2 * j * chi)
    lon0 = np.deg2rad(zone * 6 - 183)
    lam = lon0 + np.arctan2(np.sinh(eta_p), np.cos(xi_p))
    return np.rad2deg(phi), np.rad2deg(lam)


# ------------------------------------------------------------------------------------ shapefile

def read_dbf(data: bytes, encoding: str = "utf-8") -> pd.DataFrame:
    """A dBase III table (the .dbf of a shapefile) as text columns; deleted records dropped."""
    n_rec, header_len, rec_len = struct.unpack("<IHH", data[4:12])
    fields = []
    pos = 32
    while data[pos] != 0x0D:
        name = data[pos:pos + 11].split(b"\x00")[0].decode("ascii", "replace")
        ftype = chr(data[pos + 11])
        flen = data[pos + 16]
        fields.append((name, ftype, flen))
        pos += 32
    rows = []
    for i in range(n_rec):
        start = header_len + i * rec_len
        rec = data[start:start + rec_len]
        if rec[:1] == b"*":
            continue
        off = 1
        vals = []
        for name, ftype, flen in fields:
            raw = rec[off:off + flen]
            off += flen
            try:
                txt = raw.decode(encoding).strip()
            except UnicodeDecodeError:
                txt = raw.decode("latin1").strip()
            vals.append(txt or None)
        rows.append(vals)
    out = pd.DataFrame(rows, columns=[f[0] for f in fields])
    for name, ftype, _ in fields:
        if ftype in ("N", "F"):
            out[name] = pd.to_numeric(out[name], errors="coerce")
    out.attrs["field_types"] = {f[0]: f[1] for f in fields}
    return out


def read_shp_points(data: bytes) -> np.ndarray:
    """(n, 2) x, y of a point shapefile (.shp, shape type 1, 11 or 21); NaN for null shapes."""
    shape_type = struct.unpack("<i", data[32:36])[0]
    if shape_type not in (1, 11, 21):
        raise ValueError(f"not a point shapefile (shape type {shape_type})")
    pos = 100
    xy = []
    while pos < len(data):
        _, content_words = struct.unpack(">ii", data[pos:pos + 8])
        rec_type = struct.unpack("<i", data[pos + 8:pos + 12])[0]
        if rec_type == 0:
            xy.append((np.nan, np.nan))
        else:
            xy.append(struct.unpack("<dd", data[pos + 12:pos + 28]))
        pos += 8 + 2 * content_words
    return np.array(xy, dtype=float).reshape(-1, 2)


def shapefile_points(zip_path: str | Path) -> tuple[pd.DataFrame, str]:
    """(attributes with x and y, .prj text) of the one point shapefile in a ZIP."""
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        stem = next(n[:-4] for n in names if n.lower().endswith(".shp"))
        cpg = next((n for n in names if n.lower() == (stem + ".cpg").lower()), None)
        encoding = z.read(cpg).decode("ascii").strip().lower() if cpg else "latin1"
        encoding = {"utf8": "utf-8", "1252": "cp1252"}.get(encoding, encoding)
        attrs = read_dbf(z.read(stem + ".dbf"), encoding)
        xy = read_shp_points(z.read(stem + ".shp"))
        prj = z.read(stem + ".prj").decode("ascii", "replace") if (stem + ".prj") in names else ""
    if len(attrs) != len(xy):
        raise ValueError(f"{zip_path}: {len(attrs)} records in the .dbf, {len(xy)} in the .shp")
    attrs["x"], attrs["y"] = xy[:, 0], xy[:, 1]
    return attrs, prj


# ------------------------------------------------------------------------------------ download

def download(date: str | None) -> tuple[Path, Path]:
    import requests

    e_dir = fetch_util.snapshot_dir(GROUP, ELECTRA, date)
    j_dir = fetch_util.snapshot_dir(GROUP, JCYL, date)
    for url, name, note in (
        (ELECTRA_XLSX_URL, "electra_produccion.xlsx", "Electra export (XLSX), sheets incl. 'Fases'"),
        (ELECTRA_CSV_URL, "electra_produccion.csv", "Electra export (CSV)"),
    ):
        path, entry, new = fetch_util.fetch(url, e_dir, name, ELECTRA_LICENCE, ELECTRA_LICENCE_URL, note, timeout=900)
        print(f"{'Downloaded' if new else 'Present'}: {path} ({entry['bytes']} bytes)", flush=True)
    try:
        fetch_util.fetch(CATALOGUE_URL, e_dir, "catalogue_page.html", ELECTRA_LICENCE, ELECTRA_LICENCE_URL,
                         "MITECO open-data catalogue page (licence statement)")
    except Exception as exc:  # the catalogue's certificate chain fails on cyclone1
        print(f"Catalogue page not downloaded here ({exc}); fetch it with curl from another machine.", flush=True)

    page, _, _ = fetch_util.fetch(JCYL_PAGE_URL, j_dir, "page.html", JCYL_LICENCE, None,
                                  "Junta de Castilla y León wind page (links and dates)")
    html = page.read_text(encoding="utf-8", errors="replace")
    for regex, name, note in (
        (JCYL_XLSX_RE, "parques_eolicos_en_funcionamiento_20251231.xlsx", "Parques eólicos en funcionamiento a 31/12/2025"),
        (JCYL_ZIP_RE, "en_servicio_PE_20251104.zip", "GIS: turbines in service (shapefile, EPSG:25830), 4/11/2025"),
    ):
        m = regex.search(html)
        if not m:
            raise RuntimeError(f"link for {name} not found on {JCYL_PAGE_URL}")
        url = JCYL_HOST + m.group(1).replace("&amp;", "&")
        path, entry, new = fetch_util.fetch(url, j_dir, name, JCYL_LICENCE, None, note, timeout=600)
        print(f"{'Downloaded' if new else 'Present'}: {path} ({entry['bytes']} bytes)", flush=True)
    return e_dir, j_dir


# ------------------------------------------------------------------------------------ convert

def _write_marker(directory: Path, meta: dict) -> None:
    meta = {"derived_version": DERIVED_VERSION, "written": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "script": "scripts/fetch_es_registers.py"} | meta
    (directory / MARKER).write_text(json.dumps(meta, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")


def _mw(x) -> str:
    return f"{x:,.0f}".replace(",", " ")


def convert_electra(snapshot: Path) -> pd.DataFrame:
    import fleet_es

    xlsx = snapshot / "electra_produccion.xlsx"
    rows = fetch_util.read_xlsx(xlsx, "Fases")
    electra = fleet_es.parse_electra(rows)
    out = snapshot / DERIVED
    out.mkdir(exist_ok=True)
    electra.to_parquet(out / "electra_phases.parquet", index=False)
    wind = electra[electra["is_wind"]]
    wind.to_csv(out / "electra_wind.csv", index=False, lineterminator="\n")

    end25 = pd.Timestamp("2025-12-31")
    live = fleet_es.in_service_on(electra, end25)
    lines = [f"# Electra snapshot {snapshot.name}", "",
             f"Source: {ELECTRA_XLSX_URL} (sheet Fases). {ELECTRA_ATTRIBUTION}.", "",
             f"Phase rows: {len(electra)}; gross MW {_mw(electra['mw'].sum())}; with a commissioning date "
             f"{int(electra['start'].notna().sum())}; with a decommissioning date {int(electra['end'].notna().sum())}.",
             "", "## Wind rule (fleet_es.electra_wind_rule)", "",
             "| Rule | Rows | MW (all) | MW in service end-2025 |", "|---|---:|---:|---:|"]
    for rule, g in electra.groupby("wind_rule"):
        lines.append(f"| {rule} | {len(g)} | {_mw(g['mw'].sum())} | {_mw(g.loc[live[g.index], 'mw'].sum())} |")
    lines += ["", f"Wind (rule): {len(wind)} rows, {_mw(wind['mw'].sum())} MW; in service at the end of 2025: "
              f"{int(live[wind.index].sum())} rows, {_mw(wind.loc[live[wind.index], 'mw'].sum())} MW.", "",
              "Wind by community, in service at the end of 2025 (MW):", ""]
    by_c = wind[live[wind.index]].groupby("community")["mw"].sum().sort_values(ascending=False)
    lines += [f"- {c}: {_mw(v)}" for c, v in by_c.items()]
    lines += ["", "## Borderline names", "", "Conflicts (registry and name disagree; not wind):", ""]
    conf = electra[electra["wind_rule"] == fleet_es.RULE_CONFLICT].sort_values("mw", ascending=False)
    lines += [f"- {r['name']} | {r['registry']} | {r['mw']:.2f} MW | {r['community']}" for _, r in conf.head(25).iterrows()]
    lines += ["", "Wind by name only, largest (no category in the registry number):", ""]
    by_name = wind[wind["wind_rule"] == fleet_es.RULE_NAME].sort_values("mw", ascending=False)
    lines += [f"- {r['name']} | {r['registry']} | {r['mw']:.2f} MW | {r['community']}" for _, r in by_name.head(15).iterrows()]
    text = "\n".join(lines) + "\n"
    (out / "summary.md").write_text(text, encoding="utf-8")
    _write_marker(out, {"source": str(xlsx), "sha256": fetch_util.sha256_of(xlsx), "rows": len(electra),
                        "wind_rows": int(len(wind))})
    print(text, flush=True)
    return electra


def convert_jcyl(snapshot: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    import fleet_es

    xlsx = snapshot / "parques_eolicos_en_funcionamiento_20251231.xlsx"
    rows = fetch_util.read_xlsx(xlsx, 0)
    header = [str(h).strip() if h is not None else "" for h in rows[0]]
    data = [r + [None] * (len(header) - len(r)) for r in rows[1:] if r and r[1] is not None]
    raw = pd.DataFrame([r[:len(header)] for r in data], columns=header)
    farms = pd.DataFrame({
        "number": pd.to_numeric(raw.iloc[:, 0], errors="coerce"),
        "name": raw.iloc[:, 1].astype(str).str.strip(),
        "municipality": raw.iloc[:, 2].astype("string").str.strip().astype(object),
        "province": raw.iloc[:, 3].astype("string").str.strip().astype(object),
        "kw": pd.to_numeric(raw.iloc[:, 4], errors="coerce"),
        "turbines": pd.to_numeric(raw.iloc[:, 5], errors="coerce"),
        "maker": raw.iloc[:, 6].astype("string").str.strip().astype(object),
        "unit_kw": pd.to_numeric(raw.iloc[:, 7], errors="coerce"),
        "start": pd.to_datetime(raw.iloc[:, 8].astype("string").str.strip(), format="%d/%m/%Y", errors="coerce"),
        "registry": raw.iloc[:, 9].astype("string").str.strip().astype(object),
    })
    # Dates stored as Excel serial numbers.
    serial = pd.to_numeric(raw.iloc[:, 8], errors="coerce")
    fill = farms["start"].isna() & serial.notna()
    farms.loc[fill, "start"] = pd.Timestamp("1899-12-30") + pd.to_timedelta(serial[fill], unit="D")
    farms["name_base"] = farms["name"].map(lambda n: fleet_es.normalize_name(n)[0])
    farms["name_phase"] = farms["name"].map(lambda n: fleet_es.normalize_name(n)[1])
    farms["registry_key"] = farms["registry"].map(fleet_es.registry_key)
    farms["province_key"] = farms["province"].map(fleet_es.key)

    zpath = snapshot / "en_servicio_PE_20251104.zip"
    attrs, prj = shapefile_points(zpath)
    if "UTM_Zone_30N" not in prj and "UTM zone 30N" not in prj:
        raise ValueError(f"{zpath}: unexpected projection {prj[:80]}")
    cols = list(attrs.columns)
    tech = next(c for c in cols if c.startswith("TECNOLOG"))
    lat, lon = utm_to_latlon(attrs["x"], attrs["y"], zone=30)
    turbines = pd.DataFrame({
        "farm": attrs["NOMBRE_PE"], "province": attrs["PROVINCIA"], "farm_kw": attrs["POTENCIA_P"],
        "farm_turbines": attrs["NUMERO_AER"], "maker": attrs[tech], "turbine_no": attrs["AERO_NUMER"],
        "unit_kw": attrs["POTENCIA_U"],
        "start": pd.to_datetime(attrs["FECHA_PUES"], format="%d/%m/%Y", errors="coerce"),
        "registry": attrs["COD_RG_AUT"], "x_25830": attrs["x"], "y_25830": attrs["y"], "lat": lat, "lon": lon,
    })
    turbines["registry_key"] = turbines["registry"].map(fleet_es.registry_key)

    out = snapshot / DERIVED
    out.mkdir(exist_ok=True)
    farms.to_csv(out / "jcyl_farms.csv", index=False, lineterminator="\n", date_format="%Y-%m-%d")
    turbines.to_csv(out / "jcyl_turbines.csv", index=False, lineterminator="\n", date_format="%Y-%m-%d")
    in_gis = farms["registry_key"].isin(set(turbines["registry_key"]) - {""})
    lines = [f"# Castilla y León wind files, snapshot {snapshot.name}", "", f"{JCYL_ATTRIBUTION}.", "",
             f"Farms in operation at 31/12/2025 (XLSX): {len(farms)}, {_mw(farms['kw'].sum() / 1000)} MW, "
             f"{int(farms['turbines'].sum())} turbines; without a date: {int(farms['start'].isna().sum())}.",
             f"Turbine shapefile (4/11/2025, EPSG:25830): {len(turbines)} turbines, "
             f"{_mw(turbines['unit_kw'].sum() / 1000)} MW, {turbines['registry_key'].nunique()} registry codes, "
             f"{int(turbines['start'].isna().sum())} without a date.",
             f"Farms of the list with turbines in the shapefile (same registry code): {int(in_gis.sum())} "
             f"({_mw(farms.loc[in_gis, 'kw'].sum() / 1000)} MW); without: {int((~in_gis).sum())} "
             f"({_mw(farms.loc[~in_gis, 'kw'].sum() / 1000)} MW).", ""]
    lines += [f"- not in the shapefile: {r['name']} ({r['province']}), {r['kw'] / 1000:.1f} MW, {r['start']:%Y-%m-%d}, "
              f"{r['registry']}" for _, r in farms[~in_gis].iterrows() if pd.notna(r["start"])]
    text = "\n".join(lines) + "\n"
    (out / "summary.md").write_text(text, encoding="utf-8")
    _write_marker(out, {"farms": len(farms), "turbines": len(turbines),
                        "sha256": {p.name: fetch_util.sha256_of(p) for p in (xlsx, zpath)}})
    print(text, flush=True)
    return farms, turbines


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--date", help="snapshot date (default: today)")
    parser.add_argument("--skip-download", action="store_true")
    parser.add_argument("--download-only", action="store_true")
    args = parser.parse_args(argv)
    if args.skip_download:
        e_dir = fetch_util.snapshot_dir(GROUP, ELECTRA, args.date, create=False)
        j_dir = fetch_util.snapshot_dir(GROUP, JCYL, args.date, create=False)
    else:
        e_dir, j_dir = download(args.date)
    if args.download_only:
        return
    convert_electra(e_dir)
    convert_jcyl(j_dir)


if __name__ == "__main__":
    main()
