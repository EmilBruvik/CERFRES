#!/usr/bin/env python3
"""Download the Danish Energy Agency's wind turbine register and derive the table the loader reads.

Source
------
Energistyrelsen (ENS), "Stamdataregister for vindkraftanlæg", from DATA_PAGE:

  vinddata_ultimo_<MM>_<YYYY>.xlsx           "Vinddata": every turbine in operation and those
                                             deregistered in the last three years, with monthly
                                             production; Parknummer (relation) for parks.
  historiske_vinddata_ultimo_<YYYY>.xlsx     "Historiske vinddata": turbines deregistered more than
                                             three years ago, with yearly production.

Terms: the page states no licence; its disclaimer makes users responsible for any use. Per Emil
(2026-12-05) the register may be used for farm capacities and for quality checks, but its exact
data must not be redistributed: published outputs must not reproduce its per-turbine or per-farm
data. The files and the derived table stay under config.FLEET_REGISTER_DIR, outside the
repository and outside the published dataset; see fleet_ens.py and fleet_sources.published_*.

Known quirks (handled in parse):
- In the "Vinddata" file the headers "Kommune" and "Type af placering" are swapped: the column
  headed Kommune holds LAND/HAV and the other the municipality ("730 - Randers"). The columns are
  assigned by content (the one holding LAND/HAV is the placement).
- "Vinddata" has text cells with decimal commas and ISO dates; "Historiske vinddata" has numbers
  and Excel serial dates.
- Coordinates: UTM zone 32, ETRS89 (EPSG:25832), also for Bornholm in these files (eastings near
  870 000). An easting below 700 000 on Bornholm (kommune 400) is read as zone 33, as the page
  describes. (500 000, 6 250 000) with "Kommune Ukendt" is a placeholder: no coordinates.
  Checked with Horns Rev 1 (summary.md).
- Rotor diameter and hub height of 0.1 (or 0) mean unknown.

Steps
-----
1. download into <config.FLEET_REGISTER_DIR>/DK/ens/<date>/ (MANIFEST.json): the data page and the
   two files (their media links are read from the page).
2. derive into <snapshot>/derived/ (DERIVED.json written last):

   ens_turbines.parquet  gsrn, park (Parknummer; current file only), connected, deregistered,
                         kw, rotor_m, hub_m, maker, model, kommune, placement (LAND / HAV),
                         x, y, zone (32/33), lat, lon, coordinate_origin, file ("current" /
                         "historical"); one row per GSRN (the current file wins over the
                         historical one)
   summary.md            counts and MW by file, placement and status (aggregates only)

    python scripts/fetch_dk_registers.py                     # download today and derive
    python scripts/fetch_dk_registers.py --date 2026-12-05 --skip-download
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

import fetch_util
import geodesy

GROUP, SOURCE = "DK", "ens"
DERIVED = "derived"
MARKER = "DERIVED.json"
DERIVED_VERSION = 1

DATA_PAGE = "https://ens.dk/analyser-og-statistik/data-oversigt-over-energisektoren"
LICENCE = ("no licence stated; use for capacities and QA only, no redistribution of the per-turbine or "
           "per-farm data (Emil, 2026-12-05)")
LABEL = "ENS Stamdataregister (not redistributed)"
ATTRIBUTION = "Energistyrelsen, Stamdataregister for vindkraftanlæg (used for capacities and checks; not redistributed)"
PLACEHOLDER_XY = (500000.0, 6250000.0)
EXCEL_EPOCH = pd.Timestamp("1899-12-30")

HEADERS = {
    "Møllenummer (GSRN)": "gsrn", "Parknummer (relation)": "park", "Dato for oprindelig nettilslutning": "connected",
    "Dato for afmeldning": "deregistered", "Kapacitet (kW)": "kw", "Rotor-diameter (m)": "rotor_m",
    "Navhøjde (m)": "hub_m", "Fabrikat": "maker", "Typebetegnelse": "model", "Kommune": "kommune",
    "Type af placering": "placement", "MatrikelLav": "ejerlav", "Matrikel-nummer": "matrikel",
    "UTM x-koordinat": "x", "UTM y-koordinat": "y", "Koordinatoprindelse": "coordinate_origin",
}
FILES = {"current": re.compile(r"Vinddata \(ultimo (\d+) (\d{4})\)", re.I),
         "historical": re.compile(r"Historiske vinddata \(ultimo (\d{4})\)", re.I)}


# ------------------------------------------------------------------------------------ download

def file_links(html: str) -> dict[str, tuple[str, str]]:
    """kind -> (url, file name) of the two turbine files on the data page."""
    out = {}
    for href, text in re.findall(r'href="([^"]*/media/\d+/download)"[^>]*>\s*([^<]+)', html):
        text = " ".join(text.split())
        for kind, pat in FILES.items():
            m = pat.search(text)
            if m and kind not in out and not (kind == "current" and text.lower().startswith("historiske")):
                url = href if href.startswith("http") else "https://ens.dk" + href
                name = (f"vinddata_ultimo_{int(m.group(1)):02d}_{m.group(2)}.xlsx" if kind == "current"
                        else f"historiske_vinddata_ultimo_{m.group(1)}.xlsx")
                out[kind] = (url, name)
    missing = set(FILES) - set(out)
    if missing:
        raise ValueError(f"ENS data page: no link for {sorted(missing)}")
    return out


def download(date: str | None) -> Path:
    directory = fetch_util.snapshot_dir(GROUP, SOURCE, date)
    page, _, _ = fetch_util.fetch(DATA_PAGE, directory, "data_page.html", LICENCE, DATA_PAGE,
                                  "ENS data page: links, field definitions, disclaimer (Ansvarsfraskrivelse)")
    for kind, (url, name) in file_links(page.read_text(encoding="utf-8")).items():
        path, entry, new = fetch_util.fetch(url, directory, name, LICENCE, DATA_PAGE, f"Stamdataregister, {kind} file",
                                            timeout=600)
        print(f"{'Downloaded' if new else 'Present'}: {path} ({entry['bytes']} bytes)", flush=True)
    return directory


# ------------------------------------------------------------------------------------ derive

def _num(v) -> float:
    if v is None:
        return np.nan
    if isinstance(v, (int, float, np.integer, np.floating)):
        return float(v)
    t = str(v).strip().replace(".", "").replace(",", ".") if "," in str(v) else str(v).strip()
    try:
        return float(t)
    except ValueError:
        return np.nan


def _date(v) -> pd.Timestamp:
    if v is None or (isinstance(v, str) and not v.strip()):
        return pd.NaT
    if isinstance(v, (int, float, np.integer, np.floating)):
        return EXCEL_EPOCH + pd.Timedelta(days=float(v)) if np.isfinite(v) and v > 0 else pd.NaT
    return pd.to_datetime(str(v).strip(), errors="coerce")


def _text(v):
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return None
    if isinstance(v, float):
        v = f"{v:.0f}" if v == int(v) else f"{v:g}"
    t = str(v).strip()
    return t or None


def read_sheet(rows: list[list]) -> pd.DataFrame:
    """The register rows of one sheet, columns renamed by HEADERS (production columns dropped)."""
    hi = next(i for i, r in enumerate(rows) if r and isinstance(r[0], str) and r[0].startswith("Møllenummer"))
    header = [str(h).strip() if h is not None else "" for h in rows[hi]]
    keep = {j: HEADERS[h] for j, h in enumerate(header) if h in HEADERS}
    data = [[r[j] if j < len(r) else None for j in keep] for r in rows[hi + 1:] if r and r[0] not in (None, "")]
    return pd.DataFrame(data, columns=list(keep.values()))


def parse(raw: pd.DataFrame, kind: str) -> pd.DataFrame:
    """Typed table of one file (see the module docstring)."""
    t = pd.DataFrame(index=raw.index)
    # Swapped headers: the column with LAND/HAV is the placement.
    a = raw["kommune"].astype(str).str.strip().str.upper()
    swapped = a.isin(["LAND", "HAV"]).mean() > 0.5
    t["kommune"] = (raw["placement"] if swapped else raw["kommune"]).map(_text)
    t["placement"] = (raw["kommune"] if swapped else raw["placement"]).map(_text).str.upper()
    t["gsrn"] = raw["gsrn"].map(lambda v: _text(v).split(".")[0] if _text(v) else None)
    t["park"] = raw["park"].map(_text) if "park" in raw.columns else None
    t["connected"] = pd.to_datetime(raw["connected"].map(_date))
    t["deregistered"] = pd.to_datetime(raw["deregistered"].map(_date))
    for c in ("kw", "rotor_m", "hub_m", "x", "y"):
        t[c] = raw[c].map(_num).astype(float)
    for c in ("rotor_m", "hub_m"):
        t[c] = t[c].where(t[c] > 1.0)
    for c in ("maker", "model", "ejerlav", "matrikel", "coordinate_origin"):
        t[c] = raw[c].map(_text) if c in raw.columns else None
    for c in ("maker", "model"):
        t[c] = t[c].where(~t[c].isin(["Ukendt"]), None)
    placeholder = (t["x"] == PLACEHOLDER_XY[0]) & (t["y"] == PLACEHOLDER_XY[1])
    bad = placeholder | ~(t["x"] > 0) | ~(t["y"] > 0)
    t.loc[bad, ["x", "y"]] = np.nan
    bornholm = t["kommune"].fillna("").str.startswith("400")
    t["zone"] = np.where(bornholm & (t["x"] < 700000), 33, 32)
    lat, lon = np.full(len(t), np.nan), np.full(len(t), np.nan)
    for z in (32, 33):
        m = (t["zone"] == z).to_numpy()
        if m.any():
            lat[m], lon[m] = geodesy.utm_to_wgs84(t["x"].to_numpy()[m], t["y"].to_numpy()[m], z)
    t["lat"], t["lon"] = lat, lon
    t["file"] = kind
    t.attrs["swapped_headers"] = bool(swapped)
    return t


def combine(current: pd.DataFrame, historical: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """One row per GSRN; the current file wins. Returns (table, rows of the historical file dropped)."""
    both = pd.concat([current, historical], ignore_index=True)
    dup = both["gsrn"].notna() & both["gsrn"].duplicated(keep="first")
    return both[~dup].reset_index(drop=True), int(dup.sum())


def summary(t: pd.DataFrame, notes: list[str]) -> str:
    """Aggregates only (no turbine or park rows)."""
    lines = ["# ENS Stamdataregister, derived (aggregates only; the register is not redistributed)", "", *notes, ""]
    t = t.assign(status=np.where(t["deregistered"].notna(), "deregistered", "in operation"))
    g = t.groupby(["file", "placement", "status"], dropna=False).agg(turbines=("gsrn", "size"), mw=("kw", "sum"))
    g["mw"] = g["mw"] / 1000.0
    lines += ["| File | Placement | Status | Turbines | MW |", "|---|---|---|---:|---:|"]
    for (f, p, s), r in g.iterrows():
        lines.append(f"| {f} | {p} | {s} | {r['turbines']} | {r['mw']:.1f} |")
    lines += ["", f"Without coordinates: {int(t['lat'].isna().sum())} turbines; without a connection date: "
              f"{int(t['connected'].isna().sum())}; zone 33: {int((t['zone'] == 33).sum())}.",
              f"Connected {t['connected'].min():%Y-%m-%d} to {t['connected'].max():%Y-%m-%d}; lat "
              f"{t['lat'].min():.3f}–{t['lat'].max():.3f}, lon {t['lon'].min():.3f}–{t['lon'].max():.3f}."]
    # Horns Rev 1 check: offshore turbines connected in 2002 west of 8 E.
    hr = t[(t["placement"] == "HAV") & (t["connected"].dt.year == 2002) & (t["lon"] < 8.0)]
    if len(hr):
        lines += [f"Horns Rev 1 check: {len(hr)} offshore turbines connected in 2002 west of 8° E, {hr['kw'].sum() / 1000:.0f} MW, "
                  f"centre {hr['lat'].mean():.4f} N {hr['lon'].mean():.4f} E (the farm is at about 55.49 N, 7.84 E)."]
    return "\n".join(lines) + "\n"


def derive(directory: Path) -> Path:
    cur = sorted(directory.glob("vinddata_ultimo_*.xlsx"))
    hist = sorted(directory.glob("historiske_vinddata_ultimo_*.xlsx"))
    if not cur or not hist:
        raise FileNotFoundError(f"ENS files missing in {directory}")
    c = parse(read_sheet(fetch_util.read_xlsx(cur[-1])), "current")
    h = parse(read_sheet(fetch_util.read_xlsx(hist[-1])), "historical")
    table, dropped = combine(c, h)
    notes = [f"Files: {cur[-1].name} ({len(c)} rows; headers Kommune / Type af placering swapped: "
             f"{c.attrs['swapped_headers']}), {hist[-1].name} ({len(h)} rows; swapped: {h.attrs['swapped_headers']}). "
             f"GSRNs in both: {dropped} (current file kept)."]
    out = directory / DERIVED
    out.mkdir(exist_ok=True)
    table.to_parquet(out / "ens_turbines.parquet", index=False)
    (out / "summary.md").write_text(summary(table, notes), encoding="utf-8")
    (out / MARKER).write_text(json.dumps({
        "version": DERIVED_VERSION, "source": [cur[-1].name, hist[-1].name],
        "sha256": {p.name: fetch_util.sha256_of(p) for p in (cur[-1], hist[-1])},
        "rows": int(len(table)), "written": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "transform": "geodesy.utm_to_wgs84 (zone 32, ETRS89; zone 33 for Bornholm eastings < 700 000)",
        "redistributable": False,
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
