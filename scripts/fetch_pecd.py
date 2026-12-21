#!/usr/bin/env python3
"""Download the PECD 4.2 files the benchmark needs (step 16) from the Copernicus Climate Data Store.

Dataset: "Climate and energy related variables from the Pan-European Climate Database derived from
reanalysis and climate projections", CDS id sis-energy-pecd, DOI 10.24381/cds.f323c5ec, licence
CC BY 4.0. PECD version 4.2 (pecd_version "pecd4_2"), ERA5 reanalysis, historical period, file
version fv1.

What is fetched (REQUESTS, per year):

- ``won``: wind onshore capacity factor, technology 30 (existing onshore), energy scenario
  resource_grade_b, per PEON zone (Pan-European onshore zones);
- ``wof``: wind offshore capacity factor, technology 20 (existing offshore), resource_grade_b, per
  PEOF zone;
- ``pv``: solar PV capacity factor, technologies 60 (industrial rooftop), 61 (residential rooftop),
  62 (utility fixed) and 63 (utility single-axis tracking), per NUTS 0 (country);

and once (MASKS, no year): the PEON, PEOF and NUTS 0 region masks, the wind power regions mask and
the solar PV mask, so the zone areas can be checked.

Layout:

    <root>/<YYYY-MM-DD>/<name>.zip         the file as the CDS delivers it (a zip of CSVs / NetCDF)
    <root>/<YYYY-MM-DD>/<name>.zip.json    request, retrieval time (UTC), sha256, bytes, members,
                                           licence, citation
    <root>/<YYYY-MM-DD>/catalogue.json     the CDS catalogue record (licence, DOI), saved once
    <root>/<YYYY-MM-DD>/README.txt         licence and citation, saved once

root defaults to /Data/gfi/vindenergi/nab015/PECD4.2; the date is the day of the run (UTC). A file
is not downloaded again when a file of the same name with a sidecar whose sha256 matches already
exists in any dated folder under root (it is reported as "already present"). Nothing on disk is
overwritten or deleted: downloads go to <name>.part and are renamed when complete.

Needs the cdsapi package (not part of CERFRES_v1.2_env; on cyclone2 /tmp/nab015_pecd/venv has it)
and a CDS key in ~/.cdsapirc for which the dataset's licence has been accepted. The key is never
printed or written. A request is queued at the CDS and takes minutes.

    python scripts/fetch_pecd.py --years 2015 2020
    python scripts/fetch_pecd.py --years 2015 --only won pv --dry-run
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
import zipfile
from pathlib import Path

DATASET = "sis-energy-pecd"
DOI = "10.24381/cds.f323c5ec"
LICENCE = "CC BY 4.0"
LICENCE_URL = "https://creativecommons.org/licenses/by/4.0/"
CATALOGUE_URL = f"https://cds.climate.copernicus.eu/api/catalogue/v1/collections/{DATASET}"
CITATION = ("Copernicus Climate Change Service (C3S): Climate and energy related variables from the Pan-European "
            "Climate Database derived from reanalysis and climate projections, PECD version 4.2, file version fv1, "
            f"Copernicus Climate Change Service (C3S) Climate Data Store (CDS), DOI: {DOI}")
DEFAULT_ROOT = Path("/Data/gfi/vindenergi/nab015/PECD4.2")

BASE = {"pecd_version": "pecd4_2", "temporal_period": ["historical"], "origin": ["era5_reanalysis"],
        "file_version": ["fv1"]}
REQUESTS = {
    "won": {"variable": ["wind_power_onshore_capacity_factor"], "technology": ["30"],
            "energy_scenario": ["resource_grade_b"], "spatial_resolution": ["peon"]},
    "wof": {"variable": ["wind_power_offshore_capacity_factor"], "technology": ["20"],
            "energy_scenario": ["resource_grade_b"], "spatial_resolution": ["peof"]},
    "pv": {"variable": ["solar_photovoltaic_generation_capacity_factor"], "technology": ["60", "61", "62", "63"],
           "spatial_resolution": ["nuts_0"]},
}
MASKS = {"masks": {"pecd_version": "pecd4_2", "file_version": ["fv1"],
                   "variable": ["peon_region_mask", "peof_region_mask", "nuts_0_region_mask",
                                "wind_power_regions_mask", "solar_pv_mask"]}}


def file_name(key: str, year: int | None) -> str:
    """The stored name of one request: pecd42_<year>_<key>.zip; pecd42_<key>.zip for the masks."""
    return f"pecd42_{key}.zip" if year is None else f"pecd42_{int(year)}_{key}.zip"


def request_for(key: str, year: int | None) -> dict:
    """The CDS request of one key (REQUESTS with BASE and the year; MASKS as is), a fresh copy."""
    if key in MASKS:
        return json.loads(json.dumps(MASKS[key]))
    if key not in REQUESTS:
        raise KeyError(f"unknown request {key!r}: use one of {sorted(REQUESTS) + sorted(MASKS)}")
    if year is None:
        raise ValueError(f"request {key!r} needs a year")
    return {**json.loads(json.dumps(BASE)), **json.loads(json.dumps(REQUESTS[key])), "year": [str(int(year))]}


def plan(years, only=None, masks: bool = True) -> list[tuple[str, int | None]]:
    """(key, year) pairs to fetch, in order: per year the data requests, then the masks once."""
    keys = [k for k in REQUESTS if only is None or k in only]
    out = [(k, int(y)) for y in years for k in keys]
    if masks and (only is None or "masks" in only):
        out.append(("masks", None))
    return out


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_existing(root: Path, name: str) -> Path | None:
    """The newest dated folder's copy of name whose sidecar sha256 matches the file, or None."""
    if not root.exists():
        return None
    for d in sorted((p for p in root.iterdir() if p.is_dir()), reverse=True):
        f, side = d / name, d / (name + ".json")
        if f.exists() and side.exists():
            try:
                meta = json.loads(side.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            if meta.get("sha256") == sha256_of(f):
                return f
    return None


def members(path: Path) -> list[dict]:
    try:
        with zipfile.ZipFile(path) as z:
            return [{"name": i.filename, "bytes": i.file_size} for i in z.infolist()]
    except zipfile.BadZipFile:
        return []


def write_new(path: Path, text: str) -> None:
    """Write text to a file that must not exist yet (never overwrite)."""
    with open(path, "x", encoding="utf-8") as f:
        f.write(text)


def save_catalogue(folder: Path) -> None:
    """The CDS catalogue record (licence, DOI) and a README, each once per folder."""
    cat = folder / "catalogue.json"
    if not cat.exists():
        try:
            import requests
            r = requests.get(CATALOGUE_URL, timeout=60)
            r.raise_for_status()
            write_new(cat, json.dumps(r.json(), indent=1))
        except Exception as e:  # the data are still usable; the README holds the licence
            print(f"Warning: catalogue record not saved: {type(e).__name__}: {str(e)[:200]}", flush=True)
    readme = folder / "README.txt"
    if not readme.exists():
        write_new(readme, (
            "PECD 4.2 files for the CERFRES benchmark (scripts/fetch_pecd.py, step 16).\n\n"
            f"Source: Copernicus Climate Data Store, dataset {DATASET}, DOI {DOI}.\n"
            f"Licence: {LICENCE} ({LICENCE_URL}); catalogue.json is the CDS record.\n"
            f"Cite as: {CITATION}.\n"
            "Each <name>.zip has a <name>.zip.json with the request, retrieval time (UTC) and sha256.\n"
            "Contains modified Copernicus Climate Change Service information; neither the European Commission nor "
            "ECMWF is responsible for any use that may be made of the Copernicus information or data it contains.\n"))


def fetch_one(client, folder: Path, key: str, year: int | None) -> Path:
    name = file_name(key, year)
    req = request_for(key, year)
    target = folder / name
    tmp = folder / (name + ".part")
    if tmp.exists() or target.exists():
        raise FileExistsError(f"{tmp if tmp.exists() else target} exists: look at it and move it away first")
    started = dt.datetime.now(dt.timezone.utc)
    client.retrieve(DATASET, req, str(tmp))
    if target.exists():
        raise FileExistsError(f"{target} appeared during the download; the new copy is left at {tmp}")
    os.rename(tmp, target)
    meta = {"file": name, "dataset": DATASET, "request": req,
            "retrieved_utc": started.isoformat(timespec="seconds"),
            "finished_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "sha256": sha256_of(target), "bytes": target.stat().st_size, "members": members(target),
            "licence": LICENCE, "licence_url": LICENCE_URL, "doi": DOI, "citation": CITATION,
            "script": "scripts/fetch_pecd.py"}
    write_new(folder / (name + ".json"), json.dumps(meta, indent=1))
    return target


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--years", type=int, nargs="+", default=[2015, 2020])
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument("--date", default=None, help="dated folder name (default: today, UTC)")
    ap.add_argument("--only", nargs="+", default=None, help=f"keys among {sorted(REQUESTS) + sorted(MASKS)}")
    ap.add_argument("--no-masks", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="print the requests and exit")
    a = ap.parse_args(argv)
    todo = plan(a.years, a.only, masks=not a.no_masks)
    if a.dry_run:
        for key, year in todo:
            print(file_name(key, year), json.dumps(request_for(key, year)))
        return 0
    date = a.date or dt.datetime.now(dt.timezone.utc).date().isoformat()
    folder = a.root / date
    folder.mkdir(parents=True, exist_ok=True)
    save_catalogue(folder)
    import cdsapi  # reads ~/.cdsapirc; the key is not printed
    client = cdsapi.Client()
    failed = 0
    for key, year in todo:
        name = file_name(key, year)
        have = find_existing(a.root, name)
        if have is not None:
            print(f"already present: {have}", flush=True)
            continue
        try:
            got = fetch_one(client, folder, key, year)
            print(f"OK {got} ({got.stat().st_size} bytes)", flush=True)
        except Exception as e:
            failed += 1
            print(f"FAIL {name}: {type(e).__name__}: {str(e)[:500]}", flush=True)
    print(f"DONE {len(todo) - failed} of {len(todo)} in {folder}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
