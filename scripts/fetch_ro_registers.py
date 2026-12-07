#!/usr/bin/env python3
"""Download the Romanian sources of the Romania review (docs/fleet_sources.md, section Romania).

Sources
-------
1. ANRE (Autoritatea Națională de Reglementare în Domeniul Energiei), lists of producers and
   plants accredited for the green-certificate scheme (ANRE_FILES), from
   https://anre.ro/surse-regenerabile. **No licence is stated** on anre.ro: used only to check
   GEM's rows, never as a fleet source, and not redistributed (the files and the transcription
   stay in the snapshot folder, outside the repository and the dataset). anre.ro is not reachable
   from cyclone1: the files were fetched with curl on Windows (same User-Agent as fetch_util) and
   copied into the snapshot; record_anre() then writes their MANIFEST entries (retrieval time =
   the file's modification time, which the copy keeps).
2. OpenStreetMap through the Overpass API (OVERPASS_URLS, public mirrors tried in turn): wind turbines
   (generator:source=wind) and wind power plants (power=plant) in Romania's bounding box, with
   tags and centre points. © OpenStreetMap contributors, ODbL 1.0: open; used here to check whether
   farms are built (turbines near a GEM row), not as a fleet source.
3. English Wikipedia, "List of wind farms in Romania" (raw wikitext), CC BY-SA 4.0: project
   statuses of about 2010–2013; used to check rows and as an open source for a few start years.

Eurostat's capacity table (nrg_inf_epcrw, CC BY 4.0) is fetched by
scripts/fetch_official_capacity.py (fetch_eurostat), into RO/eurostat/<date>/.

Derived tables (<snapshot>/derived/):
   osm/derived/osm_turbines.csv   one row per wind turbine node: id, lat, lon, name, operator,
                                  start_date, generator:output:electricity
   osm/derived/osm_plants.csv     one row per wind power=plant element: type, id,
                                  centre lat/lon, name, operator, plant:source,
                                  plant:output:electricity, start_date
   anre/derived/anre_2022_wind.csv       hand transcription of the 2022 list's wind section
                                         (used with citation, not redistributed)
   anre/derived/gem_anre_wind_match.csv  GEM row -> ANRE plants

    python scripts/fetch_ro_registers.py --osm                # download OSM today and convert
    python scripts/fetch_ro_registers.py --wikipedia --date 2026-12-05
    python scripts/fetch_ro_registers.py --record-anre --date 2026-12-05
    python scripts/fetch_ro_registers.py --convert-osm --date 2026-12-05
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import urllib.parse
from pathlib import Path

import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fetch_util

GROUP = "RO"
ANRE, OSM = "anre", "osm"
DERIVED = "derived"

ANRE_PAGE = "https://anre.ro/surse-regenerabile"
# Emil's decision of 2026-12-06: the lists may be used in research with citation (ANRE, list title,
# date, URL). anre.ro still states no licence, so the PDFs themselves are not redistributed.
ANRE_LICENCE = ("not stated (anre.ro states no licence for these files); used with citation "
                "(decision 2026-12-06), PDFs not redistributed")
ANRE_LICENCE_URL = None
ANRE_BASE = "https://anre.ro/wp-content/uploads/"
# (path under ANRE_BASE, note)
ANRE_FILES = [
    ("2023/03/Lista_producatori_si_centrale_acreditate_2022.pdf",
     "Producers and plants accredited for green certificates, updated 31.12.2022: operator, plant, type, MW "
     "(wind total 2 959.980 MW). Image PDF; wind section transcribed by hand (derived/anre_2022_wind.csv)"),
    ("2023/03/lista_site_acreditati_31.12.2021.pdf", "Accredited producers and plants at 31.12.2021"),
    ("2023/03/lista_producatori_acreditati_2020.pdf", "Accredited producers and plants, 2020"),
    ("2023/03/lista_prod_si_centrale_la_31_12_2019.pdf", "Accredited producers and plants at 31.12.2019"),
    ("2023/03/Registrul_centralelor_E-SRE_acreditate_2018.pdf", "Register of accredited E-SRE plants, 2018"),
    ("2023/03/Registrul_centralelor_E-SRE_acreditate_31_12_2017_actualizat.pdf",
     "Register of accredited E-SRE plants at 31.12.2017"),
    ("2023/03/Lista_operatori_economici_acreditati_la_31.12.2016.pdf", "Accredited operators at 31.12.2016"),
    ("2023/03/Lista_producatori-31.12.2015.pdf", "Accredited producers at 31.12.2015"),
    ("2023/03/Lista_producatorilor_acreditati_pe_centrale_la_31.12.2014_pentru_site.pdf",
     "Accredited producers per plant at 31.12.2014 (scan; totals page: wind 2 174.39 MW, solar 1 229.79 MW)"),
    ("2023/03/13-12-14-01-06-09Lista_Prod_E-SRE__acreditati_centrale__28.08.2013.pdf",
     "Accredited operators and plants at 28.08.2013 (names only; totals: wind 2 242.99 MW, solar 546.67 MW)"),
    ("2023/03/Lista_producatori_cu_decizii_acred_suspendate_2022.pdf",
     "Producers whose accreditation decisions were suspended, 2022"),
    ("2023/03/lista_retragere_suspendare.pdf", "Accreditations withdrawn or suspended"),
]
CURL_NOTE = ("fetched with curl on Windows (anre.ro is not reachable from cyclone1) with User-Agent "
             f"'{fetch_util.USER_AGENT}' and copied here; retrieved = file modification time. Page: {ANRE_PAGE}")

OVERPASS_URLS = ("https://maps.mail.ru/osm/tools/overpass/api/interpreter",
                 "https://overpass.kumi.systems/api/interpreter",
                 "https://overpass-api.de/api/interpreter")
OSM_LICENCE = "ODbL 1.0 (© OpenStreetMap contributors)"
OSM_LICENCE_URL = "https://www.openstreetmap.org/copyright"
# Romania's bounding box (south, west, north, east); a box is much cheaper for the servers than
# the country area. Turbines in neighbouring countries inside the box are kept: rows are only
# compared with turbines near them.
OSM_BBOX = (43.6, 20.2, 48.3, 29.8)
OSM_QUERY = """[out:json][timeout:600][bbox:{s},{w},{n},{e}];
(
  node["generator:source"="wind"];
  nwr["power"="plant"]["plant:source"="wind"];
);
out center tags;""".format(s=OSM_BBOX[0], w=OSM_BBOX[1], n=OSM_BBOX[2], e=OSM_BBOX[3])
OSM_FILE = "osm_wind_RO.json"

WIKIPEDIA = "wikipedia"
WIKI_PAGE = "List_of_wind_farms_in_Romania"
WIKI_URL = f"https://en.wikipedia.org/w/index.php?title={WIKI_PAGE}&action=raw"
WIKI_FILE = f"{WIKI_PAGE}.wikitext"
WIKI_LICENCE = "CC BY-SA 4.0 (Wikipedia contributors)"
WIKI_LICENCE_URL = "https://creativecommons.org/licenses/by-sa/4.0/"


def fetch_wikipedia(date: str | None = None, root=None) -> Path:
    """Wikitext of the English Wikipedia list of Romanian wind farms (statuses about 2010–2013)."""
    directory = fetch_util.snapshot_dir(GROUP, WIKIPEDIA, date, root)
    fetch_util.fetch(WIKI_URL, directory, WIKI_FILE, WIKI_LICENCE, WIKI_LICENCE_URL,
                     note="Raw wikitext of the current revision. The table's statuses date from about "
                          "2010-2013 (projects 'Approved', 'Under construction', 'Commissioned'). Used to "
                          "check GEM rows.")
    return directory


def anre_filename(path: str) -> str:
    return path.rsplit("/", 1)[-1]


def record_anre(directory: Path) -> list[dict]:
    """MANIFEST entries for the ANRE files present in directory (fetched with curl on Windows).

    A file already recorded with the same sha256 keeps its entry. Files of ANRE_FILES that are
    missing are reported, not recorded.
    """
    directory = Path(directory)
    out = []
    for path, note in ANRE_FILES:
        name = anre_filename(path)
        f = directory / name
        if not f.is_file():
            print(f"ANRE {name}: not in {directory}", flush=True)
            continue
        sha = fetch_util.sha256_of(f)
        old = fetch_util.manifest_entry(directory, name)
        if old is not None and old["sha256"] == sha:
            out.append(old)
            continue
        mtime = dt.datetime.fromtimestamp(f.stat().st_mtime, dt.timezone.utc)
        entry = {
            "file": name, "url": ANRE_BASE + path, "retrieved": mtime.isoformat(timespec="seconds"),
            "sha256": sha, "bytes": f.stat().st_size, "licence": ANRE_LICENCE, "licence_url": ANRE_LICENCE_URL,
            "note": f"{note}. {CURL_NOTE}",
        }
        fetch_util.record(directory, entry)
        out.append(entry)
    return out


def _drop_entry(directory: Path, name: str) -> None:
    entries = [e for e in fetch_util.read_manifest(directory) if e["file"] != name]
    if entries:
        fetch_util.write_manifest(directory, entries)
    else:
        (Path(directory) / fetch_util.MANIFEST).unlink(missing_ok=True)


def fetch_osm(date: str | None = None, root=None) -> Path:
    """Overpass answer as OSM_FILE. A mirror may answer HTTP 200 with an HTML error page: such an
    answer is deleted (file and manifest entry) and the next mirror is tried."""
    directory = fetch_util.snapshot_dir(GROUP, OSM, date, root)
    for mirror in OVERPASS_URLS:
        url = mirror + "?data=" + urllib.parse.quote(OSM_QUERY)
        try:
            path, _, _ = fetch_util.fetch(
                url, directory, OSM_FILE, OSM_LICENCE, OSM_LICENCE_URL, timeout=900, retries=4,
                note=f"Overpass API ({mirror}): wind turbines (generator:source=wind) and wind power plants "
                     f"(power=plant) in the bounding box {OSM_BBOX} (Romania), 'out center tags'. "
                     "Used to check GEM rows.")
        except requests.RequestException as err:
            print(f"Overpass {mirror}: {str(err)[:120]}; trying the next mirror", flush=True)
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if "elements" not in data or data.get("remark", "").lower().startswith("runtime error"):
                raise ValueError(data.get("remark", "no elements"))
            return directory
        except ValueError as err:
            print(f"Overpass {mirror}: not a complete answer ({str(err)[:120]}); trying the next mirror", flush=True)
            path.unlink()
            _drop_entry(directory, OSM_FILE)
    raise RuntimeError("no Overpass mirror gave a complete answer")


def _num_mw(value) -> float | None:
    """'2 MW', '2000 kW', '2.3', '1,5 MW' -> MW; None if unreadable."""
    if value is None:
        return None
    s = str(value).strip().replace(",", ".").lower()
    factor = 1.0
    for unit, f in (("mwp", 1.0), ("kwp", 1e-3), ("gw", 1e3), ("mw", 1.0), ("kw", 1e-3), ("w", 1e-6)):
        if s.endswith(unit):
            s, factor = s[: -len(unit)].strip(), f
            break
    try:
        return float(s) * factor
    except ValueError:
        return None


def osm_tables(data: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(turbines, plants) from an Overpass JSON answer ('out center tags')."""
    turbines, plants = [], []
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        lat = el.get("lat", el.get("center", {}).get("lat"))
        lon = el.get("lon", el.get("center", {}).get("lon"))
        common = {"osm_type": el.get("type"), "osm_id": el.get("id"), "lat": lat, "lon": lon,
                  "name": tags.get("name"), "operator": tags.get("operator"), "start_date": tags.get("start_date")}
        if tags.get("power") == "plant":
            plants.append(common | {"plant_source": tags.get("plant:source"),
                                    "output_mw": _num_mw(tags.get("plant:output:electricity")),
                                    "output_tag": tags.get("plant:output:electricity")})
        elif tags.get("generator:source") == "wind" and el.get("type") == "node":
            turbines.append(common | {"output_mw": _num_mw(tags.get("generator:output:electricity")),
                                      "output_tag": tags.get("generator:output:electricity")})
    cols_t = ["osm_type", "osm_id", "lat", "lon", "name", "operator", "start_date", "output_mw", "output_tag"]
    cols_p = cols_t[:7] + ["plant_source", "output_mw", "output_tag"]
    return pd.DataFrame(turbines, columns=cols_t), pd.DataFrame(plants, columns=cols_p)


def convert_osm(directory: Path) -> tuple[Path, Path]:
    data = json.loads((Path(directory) / OSM_FILE).read_text(encoding="utf-8"))
    turbines, plants = osm_tables(data)
    out = Path(directory) / DERIVED
    out.mkdir(exist_ok=True)
    t, p = out / "osm_turbines.csv", out / "osm_plants.csv"
    turbines.to_csv(t, index=False)
    plants.to_csv(p, index=False)
    print(f"OSM: {len(turbines)} wind turbines, {len(plants)} plants "
          f"({(plants['plant_source'] == 'wind').sum()} wind, {(plants['plant_source'] == 'solar').sum()} solar)",
          flush=True)
    return t, p


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--date", default=None, help="snapshot date (default: today)")
    parser.add_argument("--root", type=Path, default=None, help="register root (default: config.FLEET_REGISTER_DIR)")
    parser.add_argument("--osm", action="store_true", help="download OSM and convert")
    parser.add_argument("--convert-osm", action="store_true", help="convert an existing OSM download")
    parser.add_argument("--record-anre", action="store_true", help="record the ANRE files copied into the snapshot")
    parser.add_argument("--wikipedia", action="store_true", help="download the Wikipedia list's wikitext")
    args = parser.parse_args(argv)
    if args.wikipedia:
        print(f"Wikipedia: {fetch_wikipedia(args.date, args.root)}", flush=True)
    if args.osm:
        convert_osm(fetch_osm(args.date, args.root))
    elif args.convert_osm:
        convert_osm(fetch_util.snapshot_dir(GROUP, OSM, args.date, args.root, create=False))
    if args.record_anre:
        directory = fetch_util.snapshot_dir(GROUP, ANRE, args.date, args.root)
        entries = record_anre(directory)
        print(f"ANRE: {len(entries)} files recorded in {directory}", flush=True)


if __name__ == "__main__":
    main()
