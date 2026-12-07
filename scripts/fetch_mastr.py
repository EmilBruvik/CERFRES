#!/usr/bin/env python3
"""Download the Marktstammdatenregister (MaStR) Gesamtdatenexport and derive wind and PV unit tables.

Source: Bundesnetzagentur, https://www.marktstammdatenregister.de/MaStR/Datendownload (the daily
full export, Gesamtdatenexport_<YYYYMMDD>_<schema>.zip, about 3.3 GB). Licence: Datenlizenz
Deutschland - Namensnennung - Version 2.0 (dl-de/by-2-0). Attribution:
"© Bundesnetzagentur, Marktstammdatenregister (MaStR), Datenlizenz Deutschland – Namensnennung – Version 2.0".

Steps:

1. download: the export link is read from the download page; the ZIP goes to
   <config.FLEET_REGISTER_DIR>/DE/mastr/<YYYY-MM-DD>/ through fetch_util (MANIFEST.json with URL,
   size, sha256 and licence).
2. convert: only these members are streamed from the ZIP (never extracted): EinheitenWind.xml,
   EinheitenSolar_*.xml, Katalogwerte.xml and Katalogkategorien.xml. The XML files are UTF-16;
   they are parsed with xml.etree.ElementTree.iterparse. Catalogue codes (status, location type,
   manufacturer, Bundesland, ...) are decoded with Katalogwerte. Written to <snapshot>/derived/:

       wind_units.parquet         one row per wind unit, every field of EinheitenWind
       solar_units/part-NNN.parquet  one row per PV unit, the fields in SOLAR_FIELDS (one part per
                                  XML member)
       fields.json                the fields seen in each member, with counts, and which were kept
       summary.md                 counts and MW by status, location type and commissioning year
       DERIVED.json               written last: export file, sha256, schema version, row counts.
                                  fleet_mastr.py only reads a snapshot that has it.

   Field names and units are MaStR's: capacities in kW (Bruttoleistung, Nettonennleistung,
   ZugeordneteWirkleistungWechselrichter), coordinates in WGS84 degrees, dates as dates. Each
   decoded catalogue field keeps its code in <field>_Id.
3. A summary is printed (also in summary.md).

    python scripts/fetch_mastr.py                  # download today's export and convert it
    python scripts/fetch_mastr.py --date 2026-12-05 --skip-download   # convert an existing snapshot
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import multiprocessing
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import fetch_util

PAGE_URL = "https://www.marktstammdatenregister.de/MaStR/Datendownload"
EXPORT_RE = re.compile(r"https://download\.marktstammdatenregister\.de/Gesamtdatenexport_(\d{8})_([0-9.]+)\.zip")
LICENCE = "Datenlizenz Deutschland – Namensnennung – Version 2.0 (dl-de/by-2-0)"
LICENCE_URL = "https://www.govdata.de/dl-de/by-2-0"
ATTRIBUTION = ("© Bundesnetzagentur, Marktstammdatenregister (MaStR), "
               "Datenlizenz Deutschland – Namensnennung – Version 2.0")
GROUP, SOURCE = "DE", "mastr"
DERIVED = "derived"
MARKER = "DERIVED.json"
DERIVED_VERSION = 1

WIND_MEMBER = "EinheitenWind.xml"
SOLAR_MEMBER_RE = re.compile(r"^EinheitenSolar(_\d+)?\.xml$")
CATALOGUE_VALUES = "Katalogwerte.xml"
CATALOGUE_CATEGORIES = "Katalogkategorien.xml"
RECORD_TAGS = {"wind": "EinheitWind", "solar": "EinheitSolar"}

# PV fields kept (those present in the export; the rest are listed in fields.json).
SOLAR_FIELDS = [
    "EinheitMastrNummer", "NameStromerzeugungseinheit", "LokationMaStRNummer", "LokationMastrNummer",
    "EinheitBetriebsstatus", "EinheitSystemstatus", "Inbetriebnahmedatum", "GeplantesInbetriebnahmedatum",
    "DatumEndgueltigeStilllegung", "DatumBeginnVoruebergehendeStilllegung", "DatumWiederaufnahmeBetrieb",
    "Bruttoleistung", "Nettonennleistung", "ZugeordneteWirkleistungWechselrichter", "AnzahlModule",
    "Laengengrad", "Breitengrad", "Lage", "ArtDerSolaranlage", "SolaranlagenKategorie", "NameDesSolarparks",
    "ArtDerFlaeche", "ArtDerFlaecheIds", "GroesseDerInAnspruchGenommenenFlaecheInHektar", "Nebenausrichtung",
    "NebenausrichtungNeigungswinkel", "Kraftwerksnummer",
    "Nutzungsbereich", "Hauptausrichtung", "HauptausrichtungNeigungswinkel", "Leistungsbegrenzung",
    "EinheitlicheAusrichtungUndNeigungswinkel", "InAnspruchGenommeneFlaeche", "InAnspruchGenommeneAckerflaeche",
    "Bundesland", "Land", "Landkreis", "Gemeinde", "Gemeindeschluessel", "Postleitzahl",
    "Registrierungsdatum", "DatumLetzteAktualisierung", "EegMaStRNummer", "Energietraeger",
]

# Fields whose values are Katalogwerte IDs. Decoded where present; a value that is not a known
# ID is kept as it is and counted in fields.json.
CATALOGUE_FIELDS = {
    "EinheitBetriebsstatus", "EinheitSystemstatus", "Lage", "Seelage", "ClusterNordsee", "ClusterOstsee",
    "Bundesland", "Land", "Hersteller", "Technologie", "ArtDerSolaranlage", "ArtDerFlaeche", "Nutzungsbereich",
    "Hauptausrichtung", "HauptausrichtungNeigungswinkel", "Nebenausrichtung", "NebenausrichtungNeigungswinkel",
    "Leistungsbegrenzung", "Energietraeger", "WindAnLandOderAufSee", "Betriebsstatus",
    "Einspeisungsart", "NetzbetreiberpruefungStatus", "SolaranlagenKategorie",
    "UeberwiegendeNutzungsartDerFlaecheVorErrichtung", "VorherigerNutzungsartenbereichDerFlaeche",
}
# Comma-separated lists of Katalogwerte IDs.
CATALOGUE_LIST_FIELDS = {"ArtDerFlaecheIds"}
NUMERIC_FIELDS = {
    "Bruttoleistung", "Nettonennleistung", "ZugeordneteWirkleistungWechselrichter", "AnzahlModule",
    "Laengengrad", "Breitengrad", "Nabenhoehe", "Rotordurchmesser", "InAnspruchGenommeneFlaeche",
    "InAnspruchGenommeneAckerflaeche", "KuestenentfernungMeter", "WassertiefeMeter", "Rotorblattenteisungssystem_nv",
}
DATE_FIELDS = {
    "Inbetriebnahmedatum", "GeplantesInbetriebnahmedatum", "DatumEndgueltigeStilllegung",
    "DatumBeginnVoruebergehendeStilllegung", "DatumWiederaufnahmeBetrieb", "Registrierungsdatum",
    "DatumLetzteAktualisierung", "DatumDesBetreiberwechsels", "DatumRegistrierungDesBetreiberwechsels",
}


# ------------------------------------------------------------------------------------ download

def find_export_url(session: requests.Session | None = None) -> str:
    """The Gesamtdatenexport link on the MaStR download page (the latest, if several)."""
    http = session or requests.Session()
    resp = http.get(PAGE_URL, timeout=120, headers={"User-Agent": fetch_util.USER_AGENT})
    resp.raise_for_status()
    links = sorted(set(EXPORT_RE.findall(resp.text)), reverse=True)
    if not links:
        raise RuntimeError(f"no Gesamtdatenexport link found on {PAGE_URL}")
    date, version = links[0]
    return f"https://download.marktstammdatenregister.de/Gesamtdatenexport_{date}_{version}.zip"


def export_note(url: str) -> str:
    m = EXPORT_RE.search(url)
    schema = m.group(2) if m else "unknown"
    return (f"MaStR Gesamtdatenexport (full XML export, schema version {schema}), linked from {PAGE_URL}. "
            f"Attribution: {ATTRIBUTION}.")


def download(url: str, directory: Path) -> Path:
    filename = url.rsplit("/", 1)[1]
    path, entry, downloaded = fetch_util.fetch(url, directory, filename, LICENCE, LICENCE_URL, export_note(url),
                                               timeout=600)
    # A file fetched earlier (e.g. with the fetch_util CLI) keeps its checksum and time, but gets
    # this script's licence and note text.
    if entry.get("licence") != LICENCE or entry.get("licence_url") != LICENCE_URL or entry.get("note") != export_note(url):
        entry = dict(entry, licence=LICENCE, licence_url=LICENCE_URL, note=export_note(url))
        fetch_util.record(directory, entry)
    print(f"{'Downloaded' if downloaded else 'Already present'}: {path} ({entry['bytes']:,} bytes, sha256 {entry['sha256']})",
          flush=True)
    return path


# ------------------------------------------------------------------------------------ parsing

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def iter_records(zip_path: str | Path, member: str, record_tag: str):
    """Yield one {field: text} dict per record element of a ZIP member, streamed (UTF-16 XML)."""
    with zipfile.ZipFile(zip_path) as z, z.open(member) as f:
        context = ET.iterparse(f, events=("start", "end"))
        _, root = next(context)
        for event, elem in context:
            if event != "end" or _local(elem.tag) != record_tag:
                continue
            yield {_local(child.tag): child.text for child in elem}
            elem.clear()
            root.clear()


def read_catalogue(zip_path: str | Path) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """(value ID -> Wert, value ID -> category ID, category ID -> category name)."""
    values, value_cat, categories = {}, {}, {}
    for rec in iter_records(zip_path, CATALOGUE_VALUES, "Katalogwert"):
        values[str(rec.get("Id")).strip()] = rec.get("Wert")
        value_cat[str(rec.get("Id")).strip()] = str(rec.get("KatalogKategorieId")).strip()
    for rec in iter_records(zip_path, CATALOGUE_CATEGORIES, "Katalogkategorie"):
        categories[str(rec.get("Id")).strip()] = rec.get("Name")
    return values, value_cat, categories


def typed_frame(records: list[dict], columns: list[str], catalogue: dict[str, str],
                unknown_codes: collections.Counter) -> pd.DataFrame:
    """Records as a DataFrame: numbers float, dates datetime64, catalogue fields decoded."""
    df = pd.DataFrame.from_records(records, columns=columns)
    for col in columns:
        if col in NUMERIC_FIELDS:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        elif col in DATE_FIELDS:
            df[col] = pd.to_datetime(df[col], errors="coerce", format="ISO8601")
        elif col in CATALOGUE_FIELDS:
            codes = df[col].astype("string").str.strip()
            decoded = codes.map(catalogue, na_action="ignore")
            unknown = codes.notna() & decoded.isna()
            for code, n in codes[unknown].value_counts().items():
                unknown_codes[f"{col}={code}"] += int(n)
            df[col + "_Id"] = codes
            df[col] = decoded.where(~unknown, codes).astype("string")
        elif col in CATALOGUE_LIST_FIELDS:
            raw = df[col].astype("string")
            df[col + "_Id"] = raw
            df[col] = raw.map(lambda s: ", ".join(catalogue.get(p.strip(), p.strip()) for p in s.split(","))
                              if isinstance(s, str) else None).astype("string")
        else:
            df[col] = df[col].astype("string")
    return df


def convert_member(zip_path: str, member: str, kind: str, out_path: str, keep: list[str] | None,
                   catalogue: dict[str, str]) -> dict:
    """Parse one member into a parquet file. keep None = every field seen. Returns field counts."""
    t0 = time.time()
    seen: collections.Counter = collections.Counter()
    records = []
    for rec in iter_records(zip_path, member, RECORD_TAGS[kind]):
        seen.update(rec.keys())
        records.append(rec if keep is None else {k: rec.get(k) for k in keep})
    present = sorted(seen) if keep is None else [k for k in keep if k in seen]
    unknown_codes: collections.Counter = collections.Counter()
    df = typed_frame([{k: r.get(k) for k in present} for r in records], present, catalogue, unknown_codes)
    tmp = out_path + ".part"
    df.to_parquet(tmp, index=False)
    os.replace(tmp, out_path)
    os.chmod(out_path, fetch_util.FILE_MODE)
    print(f"  {member}: {len(df):,} {kind} units, {len(seen)} fields, {time.time() - t0:.0f} s", flush=True)
    return {"member": member, "rows": len(df), "fields": dict(seen), "kept": present,
            "unknown_codes": dict(unknown_codes)}


def _single_thread() -> None:
    """Keep each process to one compute thread (cyclone1 rule: at most 2 threads in all)."""
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[var] = "1"
    try:
        import pyarrow
        pyarrow.set_cpu_count(1)
        pyarrow.set_io_thread_count(1)
    except ImportError:
        pass


def _solar_sort_key(name: str) -> int:
    m = re.search(r"_(\d+)\.xml$", name)
    return int(m.group(1)) if m else 0


def convert(zip_path: Path, out_dir: Path, workers: int = 2) -> dict:
    """Derive the unit tables from the export; see the module docstring."""
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, fetch_util.DIR_MODE)
    (out_dir / MARKER).unlink(missing_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        members = z.namelist()
    solar_members = sorted((m for m in members if SOLAR_MEMBER_RE.match(m)), key=_solar_sort_key)
    for needed in (WIND_MEMBER, CATALOGUE_VALUES, CATALOGUE_CATEGORIES):
        if needed not in members:
            raise RuntimeError(f"{zip_path.name} has no {needed}")
    if not solar_members:
        raise RuntimeError(f"{zip_path.name} has no EinheitenSolar*.xml")
    print(f"Members used: {WIND_MEMBER}, {len(solar_members)} EinheitenSolar files, "
          f"{CATALOGUE_VALUES}, {CATALOGUE_CATEGORIES}", flush=True)

    values, value_cat, categories = read_catalogue(zip_path)
    print(f"Catalogue: {len(values):,} values in {len(categories)} categories", flush=True)
    catalogue_rows = pd.DataFrame({"Id": list(values), "Wert": list(values.values()),
                                   "KatalogKategorieId": [value_cat[k] for k in values]})
    catalogue_rows["Kategorie"] = catalogue_rows["KatalogKategorieId"].map(categories)
    catalogue_rows.to_csv(out_dir / "catalogue.csv.gz", index=False)

    wind_info = convert_member(str(zip_path), WIND_MEMBER, "wind", str(out_dir / "wind_units.parquet"), None, values)

    solar_dir = out_dir / "solar_units"
    solar_dir.mkdir(exist_ok=True)
    os.chmod(solar_dir, fetch_util.DIR_MODE)
    for old in solar_dir.glob("part-*.parquet"):
        old.unlink()
    jobs = [(str(zip_path), m, "solar", str(solar_dir / f"part-{_solar_sort_key(m):03d}.parquet"), SOLAR_FIELDS, values)
            for m in solar_members]
    if workers <= 1:
        solar_infos = [convert_member(*job) for job in jobs]
    else:
        # spawn, not fork: the parent may hold pyarrow threads. One worker = one thread.
        with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn"),
                                 initializer=_single_thread) as pool:
            solar_infos = list(pool.map(convert_member, *zip(*jobs)))

    all_solar_fields: collections.Counter = collections.Counter()
    for info in solar_infos:
        all_solar_fields.update(info["fields"])
    fields = {
        "wind": {"member": WIND_MEMBER, "rows": wind_info["rows"], "fields": wind_info["fields"],
                 "kept": wind_info["kept"], "unknown_codes": wind_info["unknown_codes"]},
        "solar": {"members": [i["member"] for i in solar_infos], "rows": sum(i["rows"] for i in solar_infos),
                  "fields": dict(all_solar_fields),
                  "kept": sorted({k for i in solar_infos for k in i["kept"]}),
                  "not_kept": sorted(set(all_solar_fields) - {k for i in solar_infos for k in i["kept"]}),
                  "missing_from_SOLAR_FIELDS": sorted(set(SOLAR_FIELDS) - set(all_solar_fields)),
                  "unknown_codes": dict(sum((collections.Counter(i["unknown_codes"]) for i in solar_infos),
                                            collections.Counter()))},
    }
    (out_dir / "fields.json").write_text(json.dumps(fields, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"wind_rows": wind_info["rows"], "solar_rows": fields["solar"]["rows"],
            "solar_members": len(solar_members)}


# ------------------------------------------------------------------------------------ summary

def _mw(df: pd.DataFrame) -> pd.Series:
    return pd.to_numeric(df["Bruttoleistung"], errors="coerce").fillna(0.0) / 1000.0


def _table(df: pd.DataFrame, by: pd.Series, title: str) -> list[str]:
    g = pd.DataFrame({"key": by.astype("string").fillna("(missing)"), "MW": _mw(df)}).groupby("key")["MW"]
    t = pd.DataFrame({"Units": g.size(), "MW": g.sum()}).sort_index()
    lines = [f"**{title}**", "", "| | Units | MW (gross) |", "|---|---:|---:|"]
    for key, r in t.iterrows():
        lines.append(f"| {key} | {int(r['Units']):,} | {r['MW']:,.1f} |")
    lines.append(f"| total | {int(t['Units'].sum()):,} | {t['MW'].sum():,.1f} |")
    return lines + [""]


def summary_lines(wind: pd.DataFrame, solar: pd.DataFrame, meta: dict) -> list[str]:
    lines = [f"# MaStR snapshot {meta['snapshot']}", "",
             f"Export `{meta['export_file']}` (schema {meta['schema_version']}), sha256 `{meta['sha256']}`. "
             f"{ATTRIBUTION}.", "", "MW are gross capacity (Bruttoleistung; PV: module peak, MWp).", "", "## Wind", ""]
    lines += _table(wind, wind["EinheitBetriebsstatus"], "By status")
    lage_col = next((c for c in ("WindAnLandOderAufSee", "Lage") if c in wind.columns), None)
    lage = wind[lage_col] if lage_col else pd.Series(pd.NA, index=wind.index)
    lines += _table(wind, lage, f"By location ({lage_col})")
    lines += _table(wind, lage.astype("string") + " / " + wind["EinheitBetriebsstatus"].astype("string"),
                    "By location and status")
    lines += _table(wind, wind["Inbetriebnahmedatum"].dt.year.astype("Int64").astype("string"),
                    "By year of commissioning")
    lines += ["## PV", ""]
    lines += _table(solar, solar["EinheitBetriebsstatus"], "By status")
    if "Lage" in solar.columns:
        lines += _table(solar, solar["Lage"], "By location type (Lage)")
    if "ArtDerSolaranlage" in solar.columns:
        lines += _table(solar, solar["ArtDerSolaranlage"], "By ArtDerSolaranlage")
        lines += _table(solar, solar["ArtDerSolaranlage"].astype("string") + " / "
                        + solar["EinheitBetriebsstatus"].astype("string"), "By ArtDerSolaranlage and status")
    lines += _table(solar, solar["Inbetriebnahmedatum"].dt.year.astype("Int64").astype("string"),
                    "By year of commissioning")
    return lines


def read_solar(out_dir: Path, columns: list[str] | None = None) -> pd.DataFrame:
    parts = sorted((out_dir / "solar_units").glob("part-*.parquet"))
    return pd.concat([pd.read_parquet(p, columns=columns) for p in parts], ignore_index=True)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--date", help="snapshot date folder (default: today)")
    parser.add_argument("--url", help="export URL (default: read from the download page)")
    parser.add_argument("--skip-download", action="store_true", help="use the ZIP already in the snapshot")
    parser.add_argument("--workers", type=int, default=2, help="processes for the PV members (default 2)")
    parser.add_argument("--root", type=Path, help="default: config.FLEET_REGISTER_DIR")
    args = parser.parse_args(argv)
    _single_thread()

    directory = fetch_util.snapshot_dir(GROUP, SOURCE, args.date, args.root)
    if args.skip_download:
        zips = sorted(directory.glob("Gesamtdatenexport_*.zip"))
        if len(zips) != 1:
            raise SystemExit(f"expected one Gesamtdatenexport ZIP in {directory}, found {len(zips)}")
        zip_path = zips[0]
    else:
        zip_path = download(args.url or find_export_url(), directory)
    entry = fetch_util.manifest_entry(directory, zip_path.name)
    if entry is None:
        raise SystemExit(f"{zip_path.name} is not in {directory / fetch_util.MANIFEST}")
    m = EXPORT_RE.search(entry["url"])

    out_dir = directory / DERIVED
    t0 = time.time()
    counts = convert(zip_path, out_dir, args.workers)
    meta = {
        "derived_version": DERIVED_VERSION,
        "snapshot": directory.name,
        "export_file": zip_path.name,
        "export_date": dt.datetime.strptime(m.group(1), "%Y%m%d").date().isoformat() if m else None,
        "schema_version": m.group(2) if m else None,
        "url": entry["url"],
        "sha256": entry["sha256"],
        "bytes": entry["bytes"],
        "licence": LICENCE,
        "licence_url": LICENCE_URL,
        "attribution": ATTRIBUTION,
        "created": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "script": "scripts/fetch_mastr.py",
        **counts,
    }
    wind = pd.read_parquet(out_dir / "wind_units.parquet")
    kept = json.loads((out_dir / "fields.json").read_text(encoding="utf-8"))["solar"]["kept"]
    solar = read_solar(out_dir, [c for c in ("EinheitBetriebsstatus", "Lage", "ArtDerSolaranlage",
                                             "Inbetriebnahmedatum", "Bruttoleistung") if c in kept])
    lines = summary_lines(wind, solar, meta)
    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out_dir / MARKER).write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for p in out_dir.rglob("*"):
        if p.is_file():
            os.chmod(p, fetch_util.FILE_MODE)
    print("\n".join(lines))
    print(f"Converted in {time.time() - t0:.0f} s; wrote {out_dir}", flush=True)


if __name__ == "__main__":
    main()
