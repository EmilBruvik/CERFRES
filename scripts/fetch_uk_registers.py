#!/usr/bin/env python3
"""Download the UK Renewable Energy Planning Database (REPD) and derive the table the loader reads.

Source
------
DESNZ, "Renewable Energy Planning Database: quarterly extract" (managed by Barbour ABI),
PAGE_URL. Licence: Open Government Licence v3.0 (the GOV.UK page footer: "All content is available
under the Open Government Licence v3.0, except where otherwise stated"). The attachment URL of the
latest CSV is read from the GOV.UK content API (CONTENT_API), so a new quarter is found without
editing this script; the API record and the page HTML are saved as the licence record.

Steps
-----
1. download into <config.FLEET_REGISTER_DIR>/UK/repd/<date>/ (MANIFEST.json): the CSV, the page
   (HTML) and the content-API record (JSON).
2. derive into <snapshot>/derived/ (DERIVED.json written last):

   repd.parquet   every REPD row, parsed: ref_id, site, technology, status (short and long),
                  mw (Installed Capacity (MWelec)), turbine_mw, turbines, height_m (Height of
                  Turbines), mounting (Mounting Type for Solar), dates (operational,
                  under_construction, record_updated, permission_granted, ...), x, y (British
                  National Grid, EPSG:27700), lat, lon (WGS84, geodesy.osgb_to_wgs84), country,
                  region, county, new_ref / old_ref (re-applications), solar_area_m2
   summary.md     rows and MW by technology and status, coordinates, dates

The CSV is cp1252. Dates are dd/mm/yyyy. Northern Ireland rows carry British National Grid
coordinates too (checked against GEM and the Irish Grid ranges in summary.md).

    python scripts/fetch_uk_registers.py                     # download today and derive
    python scripts/fetch_uk_registers.py --date 2026-12-05 --skip-download
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import fetch_util
import geodesy

GROUP, SOURCE = "UK", "repd"
DERIVED = "derived"
MARKER = "DERIVED.json"
DERIVED_VERSION = 1

PAGE_URL = "https://www.gov.uk/government/publications/renewable-energy-planning-database-quarterly-extract"
CONTENT_API = "https://www.gov.uk/api/content/government/publications/renewable-energy-planning-database-quarterly-extract"
LICENCE = "OGL v3.0"
LICENCE_URL = "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"
ATTRIBUTION = ("Department for Energy Security and Net Zero, Renewable Energy Planning Database (REPD), "
               "contains public sector information licensed under the Open Government Licence v3.0")

DATE_COLUMNS = {
    "Operational": "operational",
    "Under Construction": "under_construction",
    "Record Last Updated (dd/mm/yyyy)": "record_updated",
    "Planning Application Submitted": "application_submitted",
    "Planning Permission  Granted": "permission_granted",
    "Planning Permission Expired": "permission_expired",
}
TEXT_COLUMNS = {
    "Ref ID": "ref_id", "Old Ref ID": "old_ref_id", "Site Name": "site", "Technology Type": "technology",
    "Development Status (short)": "status", "Development Status": "status_long",
    "Operator (or Applicant)": "operator", "Mounting Type for Solar": "mounting", "Country": "country",
    "Region": "region", "County": "county", "Offshore Wind Round": "offshore_round",
    "Storage Type": "storage_type", "Are they re-applying (New REPD Ref)": "new_ref",
    "Are they re-applying (Old REPD Ref) ": "old_ref", "CfD Allocation Round": "cfd_round",
}
NUMBER_COLUMNS = {
    "Installed Capacity (MWelec)": "mw", "Turbine Capacity (MW)": "turbine_mw", "No. of Turbines": "turbines",
    "Height of Turbines (m)": "height_m", "X-coordinate": "x", "Y-coordinate": "y",
    "Solar Site Area (sqm)": "solar_area_m2", "CfD Capacity (MW)": "cfd_mw",
}


# ------------------------------------------------------------------------------------ download

def latest_csv(api_json: dict) -> tuple[str, str]:
    """(url, file name) of the CSV attachment of the content-API record."""
    for a in api_json.get("details", {}).get("attachments", []):
        url = a.get("url") or ""
        if url.lower().endswith(".csv"):
            return url, url.rsplit("/", 1)[-1]
    raise ValueError("no CSV attachment on the REPD page")


def download(date: str | None) -> Path:
    directory = fetch_util.snapshot_dir(GROUP, SOURCE, date)
    path, _, _ = fetch_util.fetch(CONTENT_API, directory, "publication_page.json", LICENCE, LICENCE_URL,
                                  "GOV.UK content API record of the publication page (attachments, change history)")
    url, name = latest_csv(json.loads(path.read_text(encoding="utf-8")))
    fetch_util.fetch(PAGE_URL, directory, "publication_page.html", LICENCE, LICENCE_URL,
                     "Publication page HTML; footer states the OGL v3.0")
    path, entry, new = fetch_util.fetch(url, directory, name, LICENCE, LICENCE_URL,
                                        f"REPD CSV from {PAGE_URL}", timeout=600)
    print(f"{'Downloaded' if new else 'Present'}: {path} ({entry['bytes']} bytes)", flush=True)
    return directory


# ------------------------------------------------------------------------------------ derive

def _num(s: pd.Series) -> pd.Series:
    t = s.astype("string").str.replace(",", "", regex=False).str.strip()
    return pd.to_numeric(t.where(t != ""), errors="coerce").astype(float)


def _text(s: pd.Series) -> pd.Series:
    t = s.astype("string").str.strip()
    t = t.where(t != "")
    return t.astype(object).where(t.notna(), None)


def read_repd_csv(path: str | Path) -> pd.DataFrame:
    for enc in ("utf-8", "cp1252"):
        try:
            return pd.read_csv(path, encoding=enc, dtype=str, keep_default_na=False)
        except UnicodeDecodeError:
            continue
    return pd.read_csv(path, encoding="latin1", dtype=str, keep_default_na=False)


def parse(raw: pd.DataFrame) -> pd.DataFrame:
    """The REPD table with parsed columns and WGS84 coordinates."""
    out = pd.DataFrame(index=raw.index)
    for src, dst in TEXT_COLUMNS.items():
        out[dst] = _text(raw[src]) if src in raw.columns else None
    for src, dst in NUMBER_COLUMNS.items():
        out[dst] = _num(raw[src]) if src in raw.columns else np.nan
    for src, dst in DATE_COLUMNS.items():
        out[dst] = (pd.to_datetime(raw[src].str.strip(), format="%d/%m/%Y", errors="coerce")
                    if src in raw.columns else pd.NaT)
    lat, lon = geodesy.osgb_to_wgs84(out["x"].to_numpy(), out["y"].to_numpy())
    out["lat"], out["lon"] = lat, lon
    return out


def summary(t: pd.DataFrame, src: str) -> str:
    lines = [f"# REPD, derived from {src}", ""]
    piv = t.groupby(["technology", "status"]).agg(rows=("ref_id", "size"), mw=("mw", "sum")).reset_index()
    lines += ["| Technology | Status | Rows | MW |", "|---|---|---:|---:|"]
    for _, r in piv.iterrows():
        lines.append(f"| {r['technology']} | {r['status']} | {r['rows']} | {r['mw']:.1f} |")
    lines += ["", f"Rows without coordinates: {int(t['x'].isna().sum())}.", ""]
    for c in ("England", "Scotland", "Wales", "Northern Ireland"):
        s = t[t["country"] == c]
        if len(s):
            lines.append(f"- {c}: {len(s)} rows; x {s['x'].min():.0f}–{s['x'].max():.0f}, y {s['y'].min():.0f}–"
                         f"{s['y'].max():.0f}; lat {s['lat'].min():.3f}–{s['lat'].max():.3f}, "
                         f"lon {s['lon'].min():.3f}–{s['lon'].max():.3f}")
    return "\n".join(lines) + "\n"


def derive(directory: Path) -> Path:
    csvs = sorted(p for p in directory.glob("*.csv") if "REPD" in p.name.upper())
    if not csvs:
        raise FileNotFoundError(f"no REPD CSV in {directory}")
    src = csvs[-1]
    raw = read_repd_csv(src)
    # Exact duplicate rows (Q3 2026: one, Ref ID 7679, Draffanmarshill Farm) are dropped.
    dup = raw.duplicated()
    if dup.any():
        print(f"Dropped {int(dup.sum())} exact duplicate rows (Ref ID {sorted(raw.loc[dup, 'Ref ID'])})", flush=True)
    table = parse(raw[~dup].reset_index(drop=True))
    left = table["ref_id"][table["ref_id"].duplicated()]
    if len(left):
        raise ValueError(f"REPD Ref IDs repeated with different content: {sorted(left)}")
    out = directory / DERIVED
    out.mkdir(exist_ok=True)
    table.to_parquet(out / "repd.parquet", index=False)
    (out / "summary.md").write_text(summary(table, src.name), encoding="utf-8")
    (out / MARKER).write_text(json.dumps({
        "version": DERIVED_VERSION, "source": src.name, "sha256": fetch_util.sha256_of(src),
        "rows": int(len(table)), "written": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "transform": "geodesy.osgb_to_wgs84 (TM inverse on Airy 1830 + OS Helmert, ~5 m)",
    }, indent=2) + "\n", encoding="utf-8")
    print(f"Derived {len(table)} rows into {out}", flush=True)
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
