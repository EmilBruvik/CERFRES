"""United Kingdom from the Renewable Energy Planning Database (REPD, DESNZ): wind phases and utility PV.

Reads the table that scripts/fetch_uk_registers.py derives (<config.REPD_DIR>/<YYYY-MM-DD>/derived/
repd.parquet; the latest snapshot with a DERIVED.json, or config.REPD_SNAPSHOT). Registered in
fleet_sources as "repd" for wind (onshore and offshore, with a GEM supplement) and for PV.
Licence: Open Government Licence v3.0; attribution ATTRIBUTION.

REPD lists schemes going through the planning system: one row per project or extension, at or
above 1 MW until 2021 and 150 kW since. Smaller schemes are missing (single turbines, most
rooftop PV).

Wind (wind_phases)
------------------
One phase per REPD row of Technology Type "Wind Onshore" or "Wind Offshore" whose Development
Status (short) is in STATUS:

- Status: Operational -> operating; Decommissioned -> retired (with an End date, below);
  Under Construction -> construction; Awaiting Construction -> pre-construction. The last two
  never count; they are kept so that the GEM supplement does not keep a GEM row for a farm REPD
  lists as not yet built. Other statuses (applications, refusals, withdrawn, abandoned,
  expired, revised) are left out.
- Start date: the "Operational" date. Operational rows without one take the start year of the
  GEM row they match (within GEM_MATCH_KM, capacity within GEM_MATCH_TOLERANCE), else stay
  undated (they never count; reported).
- End date (Decommissioned rows): REPD has no decommissioning date. The end is the "Record Last
  Updated" date (the record was set to Decommissioned by then: an upper bound), or, where an
  operational REPD wind row of the same type within SUCCESSOR_KM started later (a repowering),
  the day before that row's start, if earlier. The successor rule needs the row's own Operational
  date; a Decommissioned row without one keeps the Record Last Updated date.
- Capacity: Installed Capacity (MWelec). Coordinates: X/Y (British National Grid, also for
  Northern Ireland) to WGS84 (geodesy.osgb_to_wgs84, about 5 m).
- Installation Type: "Onshore"; offshore "Offshore hard mount", or "Offshore floating" where the
  site name has a FLOATING_WORDS word (Hywind, Kincardine, ...).
- Number of turbines: No. of Turbines. Tip height (m): Height of Turbines (m) (REPD's height
  is the tip height: Moray East 204 m with 164 m rotors).
- Rotor diameter (m): REPD has none, and neither has GEM, so a GEM match cannot supply one. It
  is filled as the GEM path chooses the turbine now: the rotor of
  functions.map_turbine_model(start year, installation type) (the number at the end of the
  model name); "Rotor source" says so. Hub height (m) = tip height - rotor / 2 where both are
  known. Turbine model: empty (REPD has no maker or model). The power model reads only
  position, capacity, start year and installation type, so these columns are metadata.
- GEM phase ID "REPD:<Ref ID>"; Source "REPD <snapshot date>"; Project Name the site name.

Offshore, per project (offshore_choice): GEM's offshore phases share REPD's points and
capacities for every operating UK farm (0.0 km). REPD is used for every project (dates to the
day, Moray East and Neart na Gaoithe that GEM lacks, no duplicates), except where
GEM_PREFERRED_OFFSHORE lists a REPD row: that row is left out, so the GEM supplement keeps GEM's
phase. Now Dogger Bank A & B (REPD 2541, 2 400 MW, under construction): GEM has Dogger Bank A
(1 200 MW) in operation since 2023, which REPD does not show.

GEM supplement: GEM rows that are dated and match no REPD row (radius 5 km onshore and
OFFSHORE_SUPPLEMENT_KM offshore, capacity ±30 %, fleet_sources.GemSupplement) are kept as
"GEM 2026-02 (not in REPD)".

PV (pv_plants)
--------------
REPD rows of Technology Type "Solar Photovoltaics", status Operational (or Decommissioned, with
the end rule above), mounting in UTILITY_MOUNTING (ground-mounted, ground and roof, floating) and
at least PV_UTILITY_THRESHOLD_MW: GEM's smallest operating UK solar phase is 1.0 MW. Capacity
Rating "unknown", as GEM's UK rows: REPD gives MWelec without saying AC or DC. GEM's distributed
PV row for the UK stays (the distributed scale is computed as before).

pandas and numpy only (functions is imported lazily for the rotor; NaN without it).
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

COUNTRY = "United Kingdom"
NAME = "repd"
ID_PREFIX = "REPD:"
LABEL = "REPD"
ATTRIBUTION = ("Department for Energy Security and Net Zero, Renewable Energy Planning Database (REPD), "
               "contains public sector information licensed under the Open Government Licence v3.0")
DERIVED = "derived"
MARKER = "DERIVED.json"

WIND_TECH = {"Wind Onshore": "onshore", "Wind Offshore": "offshore"}
STATUS = {
    "Operational": "operating",
    "Decommissioned": "retired",
    "Under Construction": "construction",
    "Awaiting Construction": "pre-construction",
}
FLOATING_WORDS = ("hywind", "kincardine", "floating", "pentland", "dounreay tr", "erebus", "twinhub")
SUCCESSOR_KM = 2.0
# GEM supplement radius for offshore rows: GEM's Moray West point is 16 km from REPD's, Aberdeen
# Offshore (a duplicate of EOWDC) 10 km; onshore keeps the default 5 km.
OFFSHORE_SUPPLEMENT_KM = 25.0
GEM_MATCH_KM = 2.0
GEM_MATCH_TOLERANCE = 0.30
# REPD rows left out so that GEM's phases of the project are kept (the supplement): Ref ID -> why.
GEM_PREFERRED_OFFSHORE = {
    "2541": "Dogger Bank A & B: REPD 2 400 MW under construction; GEM has Dogger Bank A (1 200 MW) "
            "in operation from 2023 (first power October 2023) and B under construction",
}

PV_UTILITY_THRESHOLD_MW = 1.0
UTILITY_MOUNTING = ("Ground", "Ground & Roof", "Floating")
PV_STATUS = {"Operational": "operating", "Decommissioned": "retired"}


# ------------------------------------------------------------------------------------ snapshot

def snapshot_dir(root: str | Path | None = None, date: str | None = None) -> Path:
    """The REPD snapshot: date if given (config.REPD_SNAPSHOT by default), else the latest
    <root>/<YYYY-MM-DD>/ with derived/DERIVED.json. root: config.REPD_DIR."""
    if root is None or date is None:
        import config
        root = config.REPD_DIR if root is None else root
        date = getattr(config, "REPD_SNAPSHOT", None) if date is None else date
    root = Path(root)
    if date:
        path = root / date
        if not (path / DERIVED / MARKER).is_file():
            raise FileNotFoundError(f"REPD snapshot {path} has no {DERIVED}/{MARKER}; run scripts/fetch_uk_registers.py")
        return path
    dated = sorted(p for p in root.glob("????-??-??") if (p / DERIVED / MARKER).is_file())
    if not dated:
        raise FileNotFoundError(f"no converted REPD snapshot under {root}; run scripts/fetch_uk_registers.py")
    return dated[-1]


def source_label(path: str | Path) -> str:
    return f"{LABEL} {Path(path).name}"


def read_repd(path: str | Path) -> pd.DataFrame:
    return pd.read_parquet(Path(path) / DERIVED / "repd.parquet")


# ------------------------------------------------------------------------------------ helpers

def mapped_rotor(start_year, installation_type) -> float:
    """Rotor diameter (m) of the turbine the GEM path maps a farm to
    (functions.map_turbine_model: the number after the last '_' of the model name); NaN if the
    year is unknown or functions cannot be imported."""
    if start_year is None or not np.isfinite(start_year):
        return np.nan
    try:
        import functions
    except Exception:  # pragma: no cover - the weather stack is missing
        return np.nan
    model, _ = functions.map_turbine_model(int(start_year), installation_type)
    m = re.search(r"_(\d+(?:\.\d+)?)$", str(model))
    return float(m.group(1)) if m else np.nan


def installation_type(technology: str, site: str | None) -> str:
    if WIND_TECH.get(technology) != "offshore":
        return "Onshore"
    name = str(site or "").lower()
    return "Offshore floating" if any(w in name for w in FLOATING_WORDS) else "Offshore hard mount"


def decommissioning_ends(wind: pd.DataFrame) -> pd.Series:
    """End date of each Decommissioned row (see the module docstring); NaT elsewhere."""
    from fleet_sources import haversine_km

    end = pd.Series(pd.NaT, index=wind.index, dtype="datetime64[ns]")
    op = wind[(wind["status"] == "Operational") & wind["operational"].notna()]
    for i, r in wind[wind["status"] == "Decommissioned"].iterrows():
        cand = r["record_updated"]
        same = op[op["technology"] == r["technology"]]
        # A successor needs the row's own Operational date: without it, any older neighbour
        # would count and could give an end date before the row's start.
        if len(same) and np.isfinite(r["lat"]) and pd.notna(r["operational"]):
            d = haversine_km(r["lat"], r["lon"], same["lat"].to_numpy(), same["lon"].to_numpy())
            later = same[(d <= SUCCESSOR_KM) & (same["operational"] > r["operational"])]
            if len(later):
                succ = later["operational"].min() - pd.Timedelta(days=1)
                cand = succ if pd.isna(cand) else min(cand, succ)
        end[i] = cand
    return end


def gem_rows(kind: str = "wind") -> pd.DataFrame | None:
    """GEM's UK rows (standardized), for the start-year fallback; None if the tracker is missing."""
    import config
    import fleet_sources as fs

    paths = ([config.WIND_TRACKER_CSV, config.WIND_TRACKER_BELOW_CSV] if kind == "wind" else [config.SOLAR_TRACKER_CSV])
    frames = []
    for p in paths:
        if not Path(p).is_file():
            return None
        for enc in ("utf-8", "latin1"):
            try:
                frames.append(pd.read_csv(p, sep=";", decimal=",", encoding=enc, low_memory=False))
                break
            except UnicodeDecodeError:
                continue
    g = pd.concat(frames, ignore_index=True)
    return fs.standardize(g[g["Country/Area"] == COUNTRY], kind, numeric=True)


def match_gem(lat, lon, mw, gem: pd.DataFrame | None, bucket: str) -> pd.Series | None:
    """The nearest GEM row of the same bucket within GEM_MATCH_KM whose capacity is within
    GEM_MATCH_TOLERANCE, or None."""
    from fleet_sources import haversine_km, installation_bucket

    if gem is None or not np.isfinite(lat) or not np.isfinite(mw):
        return None
    g = gem[installation_bucket(gem["Installation Type"]) == bucket] if "Installation Type" in gem.columns else gem
    d = haversine_km(lat, lon, g["Latitude"].to_numpy(dtype=float), g["Longitude"].to_numpy(dtype=float))
    gm = g["Capacity (MW)"].to_numpy(dtype=float)
    ok = (d <= GEM_MATCH_KM) & (np.abs(gm - mw) <= GEM_MATCH_TOLERANCE * mw)
    if not ok.any():
        return None
    return g.iloc[int(np.argmin(np.where(ok, d, np.inf)))]


# ------------------------------------------------------------------------------------ wind

def wind_phases(repd: pd.DataFrame, label: str, gem: pd.DataFrame | None = None,
                preferred_gem: dict | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(standard wind table, report with one row per REPD wind row considered)."""
    preferred_gem = GEM_PREFERRED_OFFSHORE if preferred_gem is None else preferred_gem
    w = repd[repd["technology"].isin(list(WIND_TECH))].copy()
    w["ref_id"] = w["ref_id"].astype(str)
    w = w[w["status"].isin(list(STATUS))]
    end = decommissioning_ends(w)
    rows, report = [], []
    for i, r in w.iterrows():
        bucket = WIND_TECH[r["technology"]]
        rec = {"ref_id": r["ref_id"], "site": r["site"], "technology": r["technology"], "status": r["status"],
               "mw": r["mw"], "operational": r["operational"], "end": end[i], "dropped": None,
               "start from GEM": None}
        if r["ref_id"] in preferred_gem:
            rec["dropped"] = "GEM preferred: " + preferred_gem[r["ref_id"]]
            report.append(rec)
            continue
        if not (r["mw"] > 0):
            rec["dropped"] = "no capacity"
            report.append(rec)
            continue
        if not np.isfinite(r["lat"]):
            rec["dropped"] = "no coordinates"
            report.append(rec)
            continue
        start = r["operational"]
        start_year = float(start.year) if pd.notna(start) else np.nan
        if pd.isna(start) and r["status"] in ("Operational", "Decommissioned"):
            hit = match_gem(r["lat"], r["lon"], r["mw"], gem, bucket)
            if hit is not None and np.isfinite(hit["Start year"]):
                start_year = float(hit["Start year"])
                rec["start from GEM"] = f"{hit['GEM phase ID']} ({start_year:.0f})"
        itype = installation_type(r["technology"], r["site"])
        rotor = mapped_rotor(start_year, itype)
        tip = r["height_m"] if r["height_m"] > 0 else np.nan
        hub = tip - rotor / 2 if np.isfinite(tip) and np.isfinite(rotor) and tip - rotor / 2 > 0 else np.nan
        status = STATUS[r["status"]]
        rows.append({
            "Country/Area": COUNTRY,
            "Project Name": r["site"] or r["ref_id"],
            "Phase Name": "--",
            "Capacity (MW)": float(r["mw"]),
            "Status": status,
            "Start year": start_year,
            "Latitude": float(r["lat"]),
            "Longitude": float(r["lon"]),
            "Installation Type": itype,
            "GEM phase ID": ID_PREFIX + r["ref_id"],
            "Start date": start,
            "End date": end[i] if status == "retired" else pd.NaT,
            "Hub height (m)": hub,
            "Rotor diameter (m)": rotor,
            "Turbine model": None,
            "Number of turbines": r["turbines"],
            "Source": label,
            "Source ID": r["ref_id"],
            "State/Province": r["country"],
            "Local area (taluk, county)": r["county"],
            "Region": r["region"],
            "Tip height (m)": tip,
            "Turbine capacity (MW)": r["turbine_mw"],
            "Rotor source": "functions.map_turbine_model (start year)" if np.isfinite(rotor) else None,
            "REPD status": r["status_long"],
        })
        report.append(rec)
    out = pd.DataFrame(rows)
    for c in ("Start date", "End date"):
        out[c] = pd.to_datetime(out[c], errors="coerce")
    return out, pd.DataFrame(report)


# ------------------------------------------------------------------------------------ PV

def pv_plants(repd: pd.DataFrame, label: str, threshold_mw: float = PV_UTILITY_THRESHOLD_MW) -> pd.DataFrame:
    """Standard PV table: one row per utility REPD solar scheme (module docstring)."""
    s = repd[(repd["technology"] == "Solar Photovoltaics") & repd["status"].isin(list(PV_STATUS))].copy()
    s["ref_id"] = s["ref_id"].astype(str)
    s = s[s["mounting"].isin(UTILITY_MOUNTING) & (s["mw"] >= threshold_mw - 1e-9) & np.isfinite(s["lat"])]
    end = pd.Series(pd.NaT, index=s.index, dtype="datetime64[ns]")
    dec = s["status"] == "Decommissioned"
    end[dec] = s.loc[dec, "record_updated"]
    out = pd.DataFrame({
        "Country/Area": COUNTRY,
        "Project Name": s["site"].fillna(s["ref_id"]),
        "Phase Name": "--",
        "Capacity (MW)": s["mw"].astype(float),
        "Capacity Rating": "unknown",
        "Technology Type": "PV",
        "Status": s["status"].map(PV_STATUS),
        "Latitude": s["lat"].astype(float),
        "Longitude": s["lon"].astype(float),
        "GEM phase ID": ID_PREFIX + s["ref_id"],
        "Start date": pd.to_datetime(s["operational"]),
        "End date": end,
        "Source": label,
        "Source ID": s["ref_id"],
        "State/Province": s["country"],
        "Local area (taluk, county)": s["county"],
        "Mounting": s["mounting"],
    })
    return out.reset_index(drop=True)


# ------------------------------------------------------------------------------------ loaders

@lru_cache(maxsize=2)
def _wind(path: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    return wind_phases(read_repd(path), source_label(path), gem_rows("wind"))


@lru_cache(maxsize=2)
def _pv(path: str) -> pd.DataFrame:
    return pv_plants(read_repd(path), source_label(path))


def _check_country(country: str) -> None:
    if country != COUNTRY:
        raise ValueError(f"the REPD source covers {COUNTRY} only, not {country}")


def load_wind(country: str) -> pd.DataFrame:
    _check_country(country)
    return _wind(str(snapshot_dir()))[0]


def load_pv(country: str) -> pd.DataFrame:
    _check_country(country)
    return _pv(str(snapshot_dir()))


def wind_report(path: str | Path | None = None) -> pd.DataFrame:
    return _wind(str(snapshot_dir() if path is None else Path(path)))[1]


def sources():
    """The FleetSource entries for fleet_sources.register()."""
    import fleet_sources as fs
    return [
        fs.FleetSource(NAME, fs.WIND, load_wind, ID_PREFIX, LABEL, None,
                       "REPD wind schemes (onshore and offshore), one phase per row; GEM rows not in REPD kept",
                       supplement=fs.GemSupplement(offshore_radius_km=OFFSHORE_SUPPLEMENT_KM)),
        fs.FleetSource(NAME, fs.PV, load_pv, ID_PREFIX, LABEL, None,
                       "REPD operational ground-mounted solar schemes of at least 1 MW"),
    ]
