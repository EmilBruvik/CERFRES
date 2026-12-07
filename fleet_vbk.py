"""Sweden from Vindbrukskollen (VBK): onshore wind farm phases from the turbine register.

Reads the turbine table that scripts/fetch_se_registers.py derives from Länsstyrelsernas two
turbine layers, "vindkraftverk miljötillstånd" (environmental-permit projects) and "vindkraftverk
anmälan och bygglov" (turbines under a notification or building permit only: smaller and older
ones), from <config.VBK_DIR>/<YYYY-MM-DD>/derived/ (the latest snapshot with a DERIVED.json, or
config.VBK_SNAPSHOT if set), and returns rows in the standard farm table of fleet_sources.py.
Registered there as the source "vbk" (wind, onshore only). Licence CC0 1.0; attribution
ATTRIBUTION below (not required by CC0, given anyway).

Turbines
--------
- STATUS "Uppförd" (built) -> operating; "Nedmonterad" (dismantled) -> retired, End date =
  NEDMONTERAD_AR (a dismantled turbine without that date is left out). "Aktuell" (current
  project: permitted, appealed or being built; no construction date) and "Ej aktuell" (dropped)
  are left out, as are turbines without a status. Built turbines of "Ej aktuell" projects (four
  in 2026-12-05, without capacity) are left out and reported.
- Start date: UPPFORT (date the turbine was erected); 1900-01-01 (notification layer: unknown)
  is left out (reported). Capacity: INST_EFFEKT_TOT (MW per turbine);
  where missing, PLAN_EFFEKT_TOT (reported). Turbines without capacity or coordinates are left
  out (reported).
- Coordinates: SWEREF 99 TM (EPSG:3006) -> WGS84 with geodesy.sweref99tm_to_wgs84.
- Offshore: Vindbrukskollen has no offshore flag and lists none of the sea farms (Lillgrund,
  Kårehamn, ...); it does list Vindpark Vänern (lake turbines on Hammarö), which GEM and
  Energimyndigheten count as offshore. A VBK project whose built turbines lie within
  OFFSHORE_OVERLAP_KM of an operating or retired GEM offshore row with capacity within ±30 % is
  left out, so GEM's offshore row (kept: the source covers onshore only) is not counted twice.

Phases (wind_phases)
--------------------
Turbines are grouped when they share the layer and the project area (ParentGUID; where missing
OMRID, as in the notification layer, then the project name), the year erected, the dismantling date, and the model (MODELL; where missing
"maker rotor m MW"). A group spanning more than MAX_SPAN_KM is split (fleet_mastr.assign_phases,
k-means). Per phase: capacity = sum; coordinates, hub height, rotor diameter = capacity-weighted
means; Start date = first erected; End date = the common dismantling date; GEM phase ID
"VBK:<TIV_ID of the first turbine>" (earliest date, then TIV_ID).

GEM supplement
--------------
Vindbrukskollen grew out of the permit records and may miss early turbines. GEM onshore rows
starting before
SUPPLEMENT_BEFORE_YEAR with no built VBK turbine within SUPPLEMENT_KM are kept
(fleet_sources.GemSupplement with presence_km). GEM offshore rows stay (covers = onshore).
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

COUNTRY = "Sweden"
NAME = "vbk"
ID_PREFIX = "VBK:"
LABEL = "Vindbrukskollen"
ATTRIBUTION = "Länsstyrelserna, Vindbrukskollen (vindkraftverk), CC0 1.0"
DERIVED = "derived"
MARKER = "DERIVED.json"

MAX_SPAN_KM = 10.0
OFFSHORE_OVERLAP_KM = 5.0
OFFSHORE_TOLERANCE = 0.30
SUPPLEMENT_BEFORE_YEAR = 2008
SUPPLEMENT_KM = 2.0

BUILT, DISMANTLED = "Uppförd", "Nedmonterad"
STATUS = {BUILT: "operating", DISMANTLED: "retired"}
PERMIT_LAYER, NOTIFICATION_LAYER = "miljötillstånd", "anmälan och bygglov"
LAYER_TAG = {PERMIT_LAYER: "M", NOTIFICATION_LAYER: "A"}
PLACEHOLDER_BEFORE_YEAR = 1950       # UPPFORT 1900-01-01 marks an unknown date


# ------------------------------------------------------------------------------------ snapshot

def snapshot_dir(root: str | Path | None = None, date: str | None = None) -> Path:
    """The VBK snapshot: date if given (config.VBK_SNAPSHOT by default), else the latest
    <root>/<YYYY-MM-DD>/ with derived/DERIVED.json. root: config.VBK_DIR."""
    if root is None or date is None:
        import config
        root = config.VBK_DIR if root is None else root
        date = getattr(config, "VBK_SNAPSHOT", None) if date is None else date
    root = Path(root)
    if date:
        path = root / date
        if not (path / DERIVED / MARKER).is_file():
            raise FileNotFoundError(f"VBK snapshot {path} has no {DERIVED}/{MARKER}; run scripts/fetch_se_registers.py")
        return path
    dated = sorted(p for p in root.glob("????-??-??") if (p / DERIVED / MARKER).is_file())
    if not dated:
        raise FileNotFoundError(f"no converted VBK snapshot under {root}; run scripts/fetch_se_registers.py")
    return dated[-1]


def snapshot_meta(path: str | Path) -> dict:
    return json.loads((Path(path) / DERIVED / MARKER).read_text(encoding="utf-8"))


def source_label(path: str | Path) -> str:
    return f"{LABEL} {Path(path).name}"


def read_turbines(path: str | Path) -> pd.DataFrame:
    return pd.read_parquet(Path(path) / DERIVED / "vbk_turbines.parquet")


def gem_offshore() -> pd.DataFrame | None:
    """GEM's Swedish offshore rows (standardized), or None if the tracker is missing."""
    import config
    import fleet_sources as fs

    if not Path(config.WIND_TRACKER_CSV).is_file():
        return None
    for enc in ("utf-8", "latin1"):
        try:
            g = pd.read_csv(config.WIND_TRACKER_CSV, sep=";", decimal=",", encoding=enc, low_memory=False)
            break
        except UnicodeDecodeError:
            continue
    g = fs.standardize(g[g["Country/Area"] == COUNTRY], fs.WIND, numeric=True)
    return g[fs.installation_bucket(g["Installation Type"]) == fs.OFFSHORE]


# ------------------------------------------------------------------------------------ turbines

def prepare(t: pd.DataFrame, gem_off: pd.DataFrame | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(turbines for phases, every turbine with a reason where left out).

    Columns of the first, as fleet_mastr.assign_phases expects: id, lokation, park, start, end,
    end_kind, lat, lon, mw, and maker, model, model_key, hub, rotor, county, municipality.
    """
    u = pd.DataFrame(index=t.index)
    u["id"] = t["turbine_id"].where(t["turbine_id"].notna(), "OBJ" + t["object_id"].astype("Int64").astype(str))
    u["status"] = t["status"]
    loc = t["parent"].where(t["parent"].notna(), t["omr_id"])
    loc = loc.where(loc.notna(), t["project"].map(lambda v: "NAME:" + v.lower() if isinstance(v, str) else None))
    layer = t["layer"] if "layer" in t.columns else pd.Series(PERMIT_LAYER, index=t.index)
    u["layer"] = layer
    u["lokation"] = (layer.map(LAYER_TAG).fillna("?") + ":" + loc.astype(str)).where(loc.notna(), None)
    u["park"] = t["project"]
    u["start"] = pd.to_datetime(t["built"])
    u["end"] = pd.to_datetime(t["dismantled_date"]).where(t["status"] == DISMANTLED)
    u["end_kind"] = np.where(t["status"] == DISMANTLED, "final", None)
    mw = t["installed_mw"].where(t["installed_mw"] > 0)
    u["mw_from_plan"] = mw.isna() & (t["planned_mw"] > 0)
    u["mw"] = mw.where(mw.notna(), t["planned_mw"].where(t["planned_mw"] > 0))
    u["lat"], u["lon"] = t["lat"], t["lon"]
    u["maker"], u["model"] = t["maker"], t["model"]
    u["hub"], u["rotor"] = t["hub_m"], t["rotor_m"]
    fallback = [" ".join(x for x in (m, f"{r:g} m" if r == r else None, f"{w:g} MW" if w == w else None) if x)
                for m, r, w in zip(t["maker"].fillna("?"), t["rotor_m"], u["mw"])]
    u["model_key"] = t["model"].where(t["model"].notna(), pd.Series(fallback, index=t.index))
    u["county"], u["municipality"] = t["county"], t["municipality"]
    u["project"] = t["project"]

    reason = pd.Series(None, index=t.index, dtype=object)
    checks = [
        ("status not built or dismantled", ~t["status"].isin(list(STATUS))),
        ("no date erected", u["start"].isna()),
        ("date erected is the placeholder 1900-01-01", u["start"].dt.year < PLACEHOLDER_BEFORE_YEAR),
        ("dismantled without date", (t["status"] == DISMANTLED) & u["end"].isna()),
        ("no capacity", ~(u["mw"] > 0)),
        ("no coordinates", u["lat"].isna() | u["lon"].isna()),
    ]
    for label, cond in checks:
        hit = reason.isna() & cond.fillna(False).to_numpy()
        reason[hit] = label
    # Projects that are a GEM offshore farm (Vänern).
    u["offshore_match"] = None
    if gem_off is not None and len(gem_off):
        from fleet_sources import haversine_km
        import wind_fleet

        g = gem_off[wind_fleet.ever_in_operation(gem_off)]
        ok = reason.isna()
        for loc_id, idx in u[ok].groupby("lokation").groups.items():
            sub = u.loc[idx]
            la, lo = np.average(sub["lat"], weights=sub["mw"]), np.average(sub["lon"], weights=sub["mw"])
            d = haversine_km(la, lo, g["Latitude"].to_numpy(float), g["Longitude"].to_numpy(float))
            gm = g["Capacity (MW)"].to_numpy(float)
            hit = (d <= OFFSHORE_OVERLAP_KM) & (np.abs(gm - sub["mw"].sum()) <= OFFSHORE_TOLERANCE * gm)
            if hit.any():
                j = int(np.argmin(np.where(hit, d, np.inf)))
                name = f"{g['GEM phase ID'].iloc[j]} {g['Project Name'].iloc[j]} ({d[j]:.1f} km)"
                reason[idx] = "GEM offshore farm: " + name
                u.loc[idx, "offshore_match"] = name
    u["reason"] = reason
    return u[reason.isna()].copy(), u


def wind_phases(t: pd.DataFrame, label: str, gem_off: pd.DataFrame | None = None,
                max_km: float = MAX_SPAN_KM) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(standard wind table, one row per phase; turbine report with reasons and phase IDs)."""
    from fleet_mastr import _mode, _wmean, assign_phases

    units, report = prepare(t, gem_off)
    units["phase"] = assign_phases(units, by_name=False, extra=["model_key"], max_km=max_km)
    rows = []
    for _, g in units.sort_values(["start", "id"]).groupby("phase", sort=False):
        first = g.iloc[0]
        w = g["mw"]
        rows.append({
            "Country/Area": COUNTRY,
            "Project Name": _mode(g["park"]) or first["id"],
            "Phase Name": f"{int(first['start'].year)}" + (f" {first['model_key']}" if first["model_key"] else ""),
            "Capacity (MW)": float(w.sum()),
            "Status": STATUS[first["status"]],
            "Latitude": _wmean(g["lat"], w),
            "Longitude": _wmean(g["lon"], w),
            "Installation Type": "Onshore",
            "GEM phase ID": ID_PREFIX + str(first["id"]),
            "Start date": g["start"].min(),
            "End date": first["end"],
            "Hub height (m)": _wmean(g["hub"], w),
            "Rotor diameter (m)": _wmean(g["rotor"], w),
            "Turbine model": " ".join(x for x in (first["maker"], first["model"]) if isinstance(x, str)) or None,
            "Number of turbines": int(len(g)),
            "Source": label,
            "Source ID": str(first["id"]),
            "State/Province": _mode(g["county"]),
            "Local area (taluk, county)": _mode(g["municipality"]),
            "VBK project area": first["lokation"],
            "VBK layer": first["layer"],
            "VBK turbines": ";".join(g["id"].astype(str)),
            "Capacity from planned MW": int(g["mw_from_plan"].sum()),
        })
    phases = pd.DataFrame(rows)
    for c in ("Start date", "End date"):
        if c in phases.columns:
            phases[c] = pd.to_datetime(phases[c], errors="coerce")
    report["phase_id"] = None
    if len(units):
        first_id = units.sort_values(["start", "id"]).groupby("phase")["id"].first()
        report.loc[units.index, "phase_id"] = (ID_PREFIX + units["phase"].map(first_id).astype(str)).to_numpy()
    return phases, report


def built_points(t: pd.DataFrame) -> pd.DataFrame:
    """Latitude/Longitude of every turbine that was ever erected (a date erected and
    coordinates, any status): the points of the GEM supplement's presence test."""
    m = t["built"].notna() & t["lat"].notna() & t["lon"].notna()
    return pd.DataFrame({"Latitude": t.loc[m, "lat"].to_numpy(float), "Longitude": t.loc[m, "lon"].to_numpy(float)})


# ------------------------------------------------------------------------------------ loaders

@lru_cache(maxsize=2)
def _wind(path: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    return wind_phases(read_turbines(path), source_label(path), gem_offshore())


@lru_cache(maxsize=2)
def _points(path: str) -> pd.DataFrame:
    return built_points(read_turbines(path))


def _check_country(country: str) -> None:
    if country != COUNTRY:
        raise ValueError(f"the Vindbrukskollen source covers {COUNTRY} only, not {country}")


def load_wind(country: str) -> pd.DataFrame:
    _check_country(country)
    return _wind(str(snapshot_dir()))[0]


def load_points(country: str) -> pd.DataFrame:
    _check_country(country)
    return _points(str(snapshot_dir()))


def wind_report(path: str | Path | None = None) -> pd.DataFrame:
    return _wind(str(snapshot_dir() if path is None else Path(path)))[1]


def sources():
    """The FleetSource entries for fleet_sources.register()."""
    import fleet_sources as fs
    return [
        fs.FleetSource(NAME, fs.WIND, load_wind, ID_PREFIX, LABEL, frozenset({fs.ONSHORE}),
                       "Vindbrukskollen built and dismantled turbines grouped into phases (onshore); GEM offshore "
                       f"rows and GEM rows before {SUPPLEMENT_BEFORE_YEAR} with no VBK turbine within "
                       f"{SUPPLEMENT_KM:g} km kept",
                       supplement=fs.GemSupplement(before_year=SUPPLEMENT_BEFORE_YEAR, presence_km=SUPPLEMENT_KM,
                                                   points=load_points)),
    ]
