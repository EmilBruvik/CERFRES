"""Denmark from the Danish Energy Agency's wind turbine register (ENS Stamdataregister).

Reads the turbine table that scripts/fetch_dk_registers.py derives from ENS's "Vinddata" and
"Historiske vinddata" files (<config.ENS_DIR>/<YYYY-MM-DD>/derived/; the latest snapshot with a
DERIVED.json, or config.ENS_SNAPSHOT if set) and returns wind phases (onshore and offshore) in the
standard farm table of fleet_sources.py. Registered there as the source "ens" with
redistributable=False.

Terms
-----
The register may be used for farm capacities and for quality checks, but its exact data are not
redistributed (Emil, 2026-12-05): published outputs must not reproduce its per-turbine or per-farm
data. The rows carry Source LABEL; fleet_sources.published_rows() / published_farm_table() /
published_coordinates() keep them out of published per-farm tables and place their power in the
gridded output at 0.25° resolution (see docs/fleet_sources.md, Denmark).

Turbines
--------
- Start date: Dato for oprindelig nettilslutning (first grid connection). End date: Dato for
  afmeldning (deregistration); a deregistered turbine is "retired" up to that day.
- Capacity: Kapacitet (kW). Turbines without capacity, connection date or coordinates are left out
  (reported; in the 2026-12-05 files mostly household turbines of a few kW without coordinates).
- Placement: "HAV" -> "Offshore hard mount", "LAND" -> "Onshore". Turbines without a placement
  and with coordinates are onshore.
- Coordinates (step 14): an onshore turbine more than FAR_KM from the capacity-weighted median of its
  municipality's onshore turbines (municipalities with at least MIN_KOMMUNE turbines) and more than
  ISOLATED_KM from every other onshore turbine of the register is a coordinate error (such as an
  onshore turbine of a Zealand municipality placed in the North Sea): it is moved to that median
  (column coord_fix of the turbine report). Turbines far from their municipality but
  among other turbines are kept: the test field at Østerild holds turbines registered to the
  makers' municipalities (Ikast-Brande, Aarhus).

Phases (wind_phases)
--------------------
Turbines are grouped when they share the site (Parknummer, in the current file; where missing,
the municipality), placement, connection month (fleet_mastr.WIND_PHASE_PERIOD; the year before
step 12), deregistration date and model (maker + type; where
both are unknown, "kW rotor"), then split where a group spans more than MAX_SPAN_KM
(fleet_mastr.assign_phases). Per phase: capacity = sum; coordinates, hub height, rotor diameter =
capacity-weighted means; Start date = first connection; GEM phase ID "ENS:<GSRN of the first
turbine>". Project Name is "ENS <municipality>" with no park name (the register has none).
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

COUNTRY = "Denmark"
NAME = "ens"
ID_PREFIX = "ENS:"
LABEL = "ENS Stamdataregister (not redistributed)"
ATTRIBUTION = "Energistyrelsen, Stamdataregister for vindkraftanlæg (used for capacities and checks; not redistributed)"
DERIVED = "derived"
MARKER = "DERIVED.json"
MAX_SPAN_KM = 10.0
PLACEMENT = {"HAV": "Offshore hard mount", "LAND": "Onshore"}
#step 14: onshore coordinate errors (prepare, fix_coordinates)
FAR_KM = 50.0
ISOLATED_KM = 20.0
MIN_KOMMUNE = 3
COORD_FIX = "moved to the municipality's median (isolated, far from the municipality)"


# ------------------------------------------------------------------------------------ snapshot

def snapshot_dir(root: str | Path | None = None, date: str | None = None) -> Path:
    """The ENS snapshot: date if given (config.ENS_SNAPSHOT by default), else the latest
    <root>/<YYYY-MM-DD>/ with derived/DERIVED.json. root: config.ENS_DIR."""
    if root is None or date is None:
        import config
        root = config.ENS_DIR if root is None else root
        date = getattr(config, "ENS_SNAPSHOT", None) if date is None else date
    root = Path(root)
    if date:
        path = root / date
        if not (path / DERIVED / MARKER).is_file():
            raise FileNotFoundError(f"ENS snapshot {path} has no {DERIVED}/{MARKER}; run scripts/fetch_dk_registers.py")
        return path
    dated = sorted(p for p in root.glob("????-??-??") if (p / DERIVED / MARKER).is_file())
    if not dated:
        raise FileNotFoundError(f"no converted ENS snapshot under {root}; run scripts/fetch_dk_registers.py")
    return dated[-1]


def snapshot_meta(path: str | Path) -> dict:
    return json.loads((Path(path) / DERIVED / MARKER).read_text(encoding="utf-8"))


def read_turbines(path: str | Path) -> pd.DataFrame:
    return pd.read_parquet(Path(path) / DERIVED / "ens_turbines.parquet")


# ------------------------------------------------------------------------------------ turbines

def prepare(t: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(turbines for phases, every turbine with a reason where left out); columns as
    fleet_mastr.assign_phases expects."""
    u = pd.DataFrame(index=t.index)
    u["id"] = t["gsrn"].astype(object)
    park = t["park"] if "park" in t.columns else pd.Series(None, index=t.index, dtype=object)
    park = park.where(park.notna() & (park.astype(str).str.strip() != ""), None)
    u["lokation"] = ("PARK:" + park.astype(str)).where(park.notna(), "KOMMUNE:" + t["kommune"].fillna("?").astype(str))
    u["park"] = None
    u["kommune"] = t["kommune"]
    u["start"] = pd.to_datetime(t["connected"])
    u["end"] = pd.to_datetime(t["deregistered"])
    u["end_kind"] = np.where(u["end"].notna(), "final", None)
    u["mw"] = t["kw"] / 1000.0
    u["lat"], u["lon"] = t["lat"], t["lon"]
    placement = t["placement"].where(t["placement"].isin(list(PLACEMENT)), "LAND")
    u["placement"] = placement
    u["offshore"] = placement == "HAV"
    u["maker"], u["model"] = t["maker"], t["model"]
    u["hub"], u["rotor"] = t["hub_m"], t["rotor_m"]
    names = [" ".join(x for x in (m, ty) if isinstance(x, str)) or None for m, ty in zip(t["maker"], t["model"])]
    fallback = [f"{k:g} kW" + (f" {r:g} m" if r == r else "") for k, r in zip(t["kw"], t["rotor_m"])]
    u["turbine_model"] = names
    u["model_key"] = [n if n else f for n, f in zip(names, fallback)]
    u["file"] = t["file"]
    reason = pd.Series(None, index=t.index, dtype=object)
    checks = [
        ("no GSRN", u["id"].isna()),
        ("no connection date", u["start"].isna()),
        ("deregistered before connection", u["end"].notna() & (u["end"] < u["start"])),
        ("no capacity", ~(u["mw"] > 0)),
        ("no coordinates", u["lat"].isna() | u["lon"].isna()),
    ]
    for label, cond in checks:
        hit = reason.isna() & cond.fillna(False).to_numpy()
        reason[hit] = label
    u["reason"] = reason
    u["coord_fix"] = None
    kept = u[reason.isna()].copy()
    fix = fix_coordinates(kept)
    if len(fix):
        kept.loc[fix.index, ["lat", "lon"]] = fix[["lat", "lon"]].to_numpy()
        kept.loc[fix.index, "coord_fix"] = COORD_FIX
        u.loc[fix.index, "coord_fix"] = COORD_FIX
    return kept, u


def _hav_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = (np.radians(np.asarray(x, dtype=float)) for x in (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))


def _wmedian(v: np.ndarray, w: np.ndarray) -> float:
    o = np.argsort(v)
    c = np.cumsum(w[o])
    return float(v[o][np.searchsorted(c, c[-1] / 2.0)])


def fix_coordinates(u: pd.DataFrame, far_km: float = FAR_KM, isolated_km: float = ISOLATED_KM,
                    min_kommune: int = MIN_KOMMUNE) -> pd.DataFrame:
    """New lat, lon (index of u) of the onshore turbines whose coordinates are taken as errors: more
    than far_km from the capacity-weighted median of the onshore turbines of their municipality
    (with at least min_kommune of them) and more than isolated_km from every other onshore turbine.
    The other far turbines of the same municipality do not count as neighbours (two turbines at the
    same wrong point). They get that median. u: prepare's columns (lat, lon, mw, kommune, offshore)."""
    on = u[~u["offshore"].astype(bool) & u["lat"].notna() & u["lon"].notna() & u["kommune"].notna()]
    out = []
    for _, g in on.groupby("kommune"):
        if len(g) < min_kommune:
            continue
        w = g["mw"].to_numpy(dtype=float)
        mlat, mlon = _wmedian(g["lat"].to_numpy(dtype=float), w), _wmedian(g["lon"].to_numpy(dtype=float), w)
        far = g[_hav_km(g["lat"], g["lon"], mlat, mlon) > far_km]
        others = on.drop(index=far.index)
        for i, r in far.iterrows():
            if len(others) and _hav_km(r["lat"], r["lon"], others["lat"], others["lon"]).min() <= isolated_km:
                continue
            out.append((i, mlat, mlon))
    return pd.DataFrame([(a, b) for _, a, b in out], index=[i for i, _, _ in out], columns=["lat", "lon"])


def wind_phases(t: pd.DataFrame, label: str = LABEL, max_km: float = MAX_SPAN_KM,
                period: str | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(standard wind table, one row per phase; turbine report with reasons and phase IDs).
    period: connection period of a phase, "month" or "year" (default fleet_mastr.wind_phase_period())."""
    from fleet_mastr import _mode, _wmean, assign_phases, wind_phase_period

    units, report = prepare(t)
    period = wind_phase_period() if period is None else period
    units["phase"] = assign_phases(units, by_name=False, extra=["placement", "model_key"], max_km=max_km,
                                   period=period)
    rows = []
    for _, g in units.sort_values(["start", "id"]).groupby("phase", sort=False):
        first = g.iloc[0]
        w = g["mw"]
        kommune = _mode(g["kommune"])
        rows.append({
            "Country/Area": COUNTRY,
            "Project Name": f"ENS {kommune}" if kommune else "ENS",
            "Phase Name": f"{int(first['start'].year)}",
            "Capacity (MW)": float(w.sum()),
            "Status": "retired" if pd.notna(first["end"]) else "operating",
            "Latitude": _wmean(g["lat"], w),
            "Longitude": _wmean(g["lon"], w),
            "Installation Type": PLACEMENT[first["placement"]],
            "GEM phase ID": ID_PREFIX + str(first["id"]),
            "Start date": g["start"].min(),
            "End date": first["end"],
            "Hub height (m)": _wmean(g["hub"], w),
            "Rotor diameter (m)": _wmean(g["rotor"], w),
            "Turbine model": first["turbine_model"],
            "Number of turbines": int(len(g)),
            "Source": label,
            "Source ID": str(first["id"]),
            "Local area (taluk, county)": kommune,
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


# ------------------------------------------------------------------------------------ loaders

@lru_cache(maxsize=2)
def _wind(path: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    return wind_phases(read_turbines(path))


def _check_country(country: str) -> None:
    if country != COUNTRY:
        raise ValueError(f"the ENS source covers {COUNTRY} only, not {country}")


def load_wind(country: str) -> pd.DataFrame:
    _check_country(country)
    return _wind(str(snapshot_dir()))[0]


def wind_report(path: str | Path | None = None) -> pd.DataFrame:
    return _wind(str(snapshot_dir() if path is None else Path(path)))[1]


def sources():
    """The FleetSource entries for fleet_sources.register()."""
    import fleet_sources as fs
    return [
        fs.FleetSource(NAME, fs.WIND, load_wind, ID_PREFIX, LABEL, None,
                       "ENS Stamdataregister turbines grouped into phases (onshore and offshore); used for capacities "
                       "and the modelled series, not redistributed per farm",
                       redistributable=False),
    ]
