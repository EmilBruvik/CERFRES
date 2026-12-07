#!/usr/bin/env python3
"""Download NVE's wind power plant data (API and map service) and derive the tables the loader reads.

Source
------
Norges vassdrags- og energidirektorat (NVE), "Vindkraftverk": licensed wind power plants.
Licence: NLOD 2.0 (Norsk lisens for offentlige data; the Geonorge metadata record GEONORGE_ID,
"Åpne data", saved with the data).

- API (API, JSON): GetWindPowerPlants (every plant NVE lists, also those out of service) and
  GetWindPowerPlantsInOperation. Per plant: VindkraftAnleggId, AnleggsNr, Navn, first commissioning,
  installed MW, Elspot area, county, municipality, plant averages (hub height, rotor diameter,
  generator kW), and "Turbiner": the turbine groups (number of turbines, kW, maker, type, date in
  operation DatoIdriftsatt, date out of operation DatoUtavdrift). No coordinates.
- Map service MAPSERVER (ArcGIS REST, EPSG:25833): layer 0 Vindkraft_utbygd (built plants, one
  point each), layer 4 Vindturbin (turbine points with anleggsnr), and the other plant point
  layers (under construction, licensed, ...) for plants not in layer 0. Coordinates: UTM 33,
  ETRS89 -> WGS84 with geodesy.utm_to_wgs84.

Steps
-----
1. download into <config.FLEET_REGISTER_DIR>/NO/nve/<date>/ (MANIFEST.json): the two API lists,
   the map service layers as ArcGIS JSON (all features, paged), the layer descriptions and the
   Geonorge record.
2. derive into <snapshot>/derived/ (DERIVED.json written last):

   nve_groups.parquet     one row per turbine group: plant_id, anleggsnr, plant, group_id
                          (TurbinID), turbines, kw, maker, model, in_operation, out_of_operation,
                          plant_mw, zone (NO1-NO5), county, municipality, hub_m, rotor_m (plant
                          averages), in_operation_list (bool: also in GetWindPowerPlantsInOperation),
                          lat, lon (turbine centroid of the plant, else its plant point, else a
                          map plant with the same first name word), xy_source
   nve_turbines.parquet   turbine points: anleggsnr, plant, status, lat, lon
   summary.md

    python scripts/fetch_no_registers.py                     # download today and derive
    python scripts/fetch_no_registers.py --date 2026-12-05 --skip-download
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

import fetch_util
import geodesy

GROUP, SOURCE = "NO", "nve"
DERIVED = "derived"
MARKER = "DERIVED.json"
DERIVED_VERSION = 1

API = "https://api.nve.no/web/WindPowerplant/{name}"
API_LISTS = ("GetWindPowerPlants", "GetWindPowerPlantsInOperation")
MAPSERVER = "https://kart.nve.no/enterprise/rest/services/Vindkraft2/MapServer"
POINT_LAYERS = {0: "Vindkraft_utbygd", 1: "Vindkraft_under_bygging", 2: "Vindkraft_konsesjon_gitt_ikke_utbygd",
                4: "Vindturbin", 5: "Vindkraft_konsesjonsbehandling", 6: "Vindkraft_under_behandling",
                7: "Vindkraft_konsesjon_gitt"}
TURBINE_LAYER = 4
GEONORGE_ID = "ac249604-cd82-490c-83cc-9cd24fe18088"
GEONORGE = f"https://kartkatalog.geonorge.no/api/getdata/{GEONORGE_ID}"
LICENCE = "NLOD 2.0"
LICENCE_URL = "https://data.norge.no/nlod/no/2.0"
ATTRIBUTION = "Norges vassdrags- og energidirektorat (NVE), Vindkraftverk, NLOD 2.0"
UTM_ZONE = 33
PAGE = 1000


# ------------------------------------------------------------------------------------ download

def download(date: str | None) -> Path:
    directory = fetch_util.snapshot_dir(GROUP, SOURCE, date)
    fetch_util.fetch(GEONORGE, directory, "geonorge_record.json", LICENCE, LICENCE_URL,
                     "Geonorge metadata of NVE's Vindkraftverk dataset (licence NLOD 2.0, 'Åpne data')")
    for name in API_LISTS:
        fetch_util.fetch(API.format(name=name), directory, f"{name}.json", LICENCE, LICENCE_URL,
                         f"NVE wind power API, {name}")
    for layer, name in POINT_LAYERS.items():
        fetch_util.fetch(f"{MAPSERVER}/{layer}?f=json", directory, f"layer{layer}_{name}_info.json", LICENCE,
                         LICENCE_URL, f"Vindkraft2 layer {layer} description")
        offset = 0
        while True:
            url = (f"{MAPSERVER}/{layer}/query?where=1%3D1&outFields=*&returnGeometry=true&orderByFields=objectid"
                   f"&resultOffset={offset}&resultRecordCount={PAGE}&f=json")
            fname = f"layer{layer}_{name}_{offset:05d}.json"
            path, _, _ = fetch_util.fetch(url, directory, fname, LICENCE, LICENCE_URL,
                                          f"Vindkraft2 layer {layer} features from {offset} (EPSG:25833)")
            js = json.loads(path.read_text(encoding="utf-8"))
            if not js.get("exceededTransferLimit") or not js.get("features"):
                break
            offset += PAGE
    print(f"Downloaded NVE wind data into {directory}", flush=True)
    return directory


# ------------------------------------------------------------------------------------ derive

def _date(v) -> pd.Timestamp:
    return pd.to_datetime(v, errors="coerce") if v else pd.NaT


def groups_table(plants: list[dict], in_operation_ids: set) -> pd.DataFrame:
    """One row per turbine group of the API list."""
    rows = []
    for p in plants:
        base = {
            "plant_id": p.get("VindkraftAnleggId"), "anleggsnr": p.get("AnleggsNr"), "plant": p.get("Navn"),
            "plant_mw": p.get("InstallertEffekt_MW"), "first_stage": _date(p.get("IdriftsettelseForsteByggetrinn")),
            "zone": f"NO{p['ElspotomraadeNummer']}" if p.get("ElspotomraadeNummer") else None,
            "county": p.get("Fylke"), "municipality": p.get("Kommune"),
            "hub_m": p.get("GjsnittNavhoeyde"), "rotor_m": p.get("GjsnittRotordiameter"),
            "turbines_operative": p.get("AntallOperativeTurbiner"),
            "in_operation_list": p.get("VindkraftAnleggId") in in_operation_ids,
        }
        groups = p.get("Turbiner") or []
        if not groups:
            rows.append({**base, "group_id": None, "turbines": np.nan, "kw": np.nan, "maker": None, "model": None,
                         "in_operation": pd.NaT, "out_of_operation": pd.NaT})
        for g in groups:
            rows.append({**base, "group_id": g.get("TurbinID"), "turbines": g.get("AntallTurbiner"),
                         "kw": g.get("TurbinStorrelse_kW"), "maker": g.get("TurbinProdusent"),
                         "model": g.get("TurbinType"), "in_operation": _date(g.get("DatoIdriftsatt")),
                         "out_of_operation": _date(g.get("DatoUtavdrift"))})
    t = pd.DataFrame(rows)
    for c in ("plant_mw", "hub_m", "rotor_m", "turbines", "kw"):
        t[c] = pd.to_numeric(t[c], errors="coerce").astype(float)
    for c in ("hub_m", "rotor_m"):
        t[c] = t[c].where(t[c] > 1.0)
    return t


def layer_points(directory: Path, layer: int) -> pd.DataFrame:
    rows = []
    for path in sorted(directory.glob(f"layer{layer}_{POINT_LAYERS[layer]}_[0-9]*.json")):
        for f in json.loads(path.read_text(encoding="utf-8")).get("features", []):
            a, g = f.get("attributes", {}), f.get("geometry") or {}
            rows.append({"layer": layer, "anleggsnr": a.get("anleggsnr"), "plant": a.get("anleggnavn"),
                         "status": a.get("status"), "x": g.get("x"), "y": g.get("y")})
    t = pd.DataFrame(rows, columns=["layer", "anleggsnr", "plant", "status", "x", "y"])
    t["x"], t["y"] = pd.to_numeric(t["x"], errors="coerce"), pd.to_numeric(t["y"], errors="coerce")
    lat, lon = geodesy.utm_to_wgs84(t["x"].to_numpy(float), t["y"].to_numpy(float), UTM_ZONE)
    t["lat"], t["lon"] = lat, lon
    return t


def _first_word(name) -> str:
    return str(name or "").strip().lower().split(" ")[0].strip(",")


def place(groups: pd.DataFrame, turbines: pd.DataFrame, plant_points: pd.DataFrame) -> pd.DataFrame:
    """lat/lon per group: the plant's turbine centroid, else its plant point (layer 0 first), else
    the point of a map plant whose name starts with the same word (Valsneset testpark ->
    Valsneset; Lindesnes -> Lindesnes), turbine points first."""
    tc = turbines.dropna(subset=["lat"]).groupby("anleggsnr")[["lat", "lon"]].mean()
    pp = plant_points.dropna(subset=["lat"]).sort_values("layer").drop_duplicates("anleggsnr").set_index("anleggsnr")
    by_name = pd.concat([turbines.dropna(subset=["lat"]).assign(layer=-1), plant_points.dropna(subset=["lat"])])
    by_name = by_name.assign(w=by_name["plant"].map(_first_word))
    lat, lon, src = [], [], []
    for a, name in zip(groups["anleggsnr"], groups["plant"]):
        hit = by_name[by_name["w"] == _first_word(name)]
        if a in tc.index:
            lat.append(tc.at[a, "lat"]); lon.append(tc.at[a, "lon"]); src.append("turbine centroid")
        elif a in pp.index:
            lat.append(pp.at[a, "lat"]); lon.append(pp.at[a, "lon"]); src.append(f"plant point (layer {pp.at[a, 'layer']})")
        elif len(hit):
            first = hit.sort_values("layer")
            first = first[first["layer"] == first["layer"].iloc[0]]
            first = first[first["anleggsnr"] == first["anleggsnr"].iloc[0]]
            lat.append(first["lat"].mean()); lon.append(first["lon"].mean())
            src.append(f"name match: {first['plant'].iloc[0]} ({'turbines' if first['layer'].iloc[0] < 0 else 'layer ' + str(first['layer'].iloc[0])})")
        else:
            lat.append(np.nan); lon.append(np.nan); src.append(None)
    out = groups.copy()
    out["lat"], out["lon"], out["xy_source"] = lat, lon, src
    return out


def summary(g: pd.DataFrame, turbines: pd.DataFrame) -> str:
    lines = ["# NVE wind power plants, derived", ""]
    plants = g.drop_duplicates("plant_id")
    lines += [f"API plants: {len(plants)} ({int(plants['in_operation_list'].sum())} in the in-operation list); turbine "
              f"groups: {len(g)}; plants without groups: {int(g['group_id'].isna().sum())}.",
              f"Turbine points (layer {TURBINE_LAYER}): {len(turbines)}; groups placed by "
              + ", ".join(f"{k}: {v}" for k, v in g["xy_source"].fillna("none").value_counts().items()) + ".", ""]
    g = g.assign(mw=g["turbines"] * g["kw"] / 1000,
                 state=np.where(g["out_of_operation"].notna(), "out of operation", "in operation"))
    s = g.groupby(["zone", "state"]).agg(groups=("group_id", "size"), turbines=("turbines", "sum"), mw=("mw", "sum"))
    lines += ["| Zone | State | Groups | Turbines | MW |", "|---|---|---:|---:|---:|"]
    for (z, st), r in s.iterrows():
        lines.append(f"| {z} | {st} | {r['groups']} | {r['turbines']:.0f} | {r['mw']:.1f} |")
    d = (plants.set_index("plant_id")["plant_mw"]
         - g.assign(mw=np.where(g["out_of_operation"].isna(), g["mw"], 0)).groupby("plant_id")["mw"].sum()).abs()
    lines += ["", f"Plant MW against the sum of its groups in operation: {int((d <= 0.5).sum())} within 0.5 MW, "
              f"{int((d > 0.5).sum())} differ."]
    return "\n".join(lines) + "\n"


def derive(directory: Path) -> Path:
    plants = json.loads((directory / "GetWindPowerPlants.json").read_text(encoding="utf-8"))
    in_op = json.loads((directory / "GetWindPowerPlantsInOperation.json").read_text(encoding="utf-8"))
    groups = groups_table(plants, {p["VindkraftAnleggId"] for p in in_op})
    # Plants only in the in-operation list (none in 2026-12-05) are added.
    extra = [p for p in in_op if p["VindkraftAnleggId"] not in set(groups["plant_id"])]
    if extra:
        groups = pd.concat([groups, groups_table(extra, {p["VindkraftAnleggId"] for p in extra})], ignore_index=True)
    turbines = layer_points(directory, TURBINE_LAYER)
    points = pd.concat([layer_points(directory, k) for k in POINT_LAYERS if k != TURBINE_LAYER], ignore_index=True)
    groups = place(groups, turbines, points)
    out = directory / DERIVED
    out.mkdir(exist_ok=True)
    groups.to_parquet(out / "nve_groups.parquet", index=False)
    turbines.to_parquet(out / "nve_turbines.parquet", index=False)
    (out / "summary.md").write_text(summary(groups, turbines), encoding="utf-8")
    (out / MARKER).write_text(json.dumps({
        "version": DERIVED_VERSION, "source": [f"{n}.json" for n in API_LISTS] + ["Vindkraft2 layers " +
                                                                                   ", ".join(map(str, POINT_LAYERS))],
        "rows": int(len(groups)), "written": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "transform": f"geodesy.utm_to_wgs84 (zone {UTM_ZONE}, ETRS89 = EPSG:25833)",
    }, indent=2) + "\n", encoding="utf-8")
    print(f"Derived {len(groups)} turbine groups into {out}", flush=True)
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
