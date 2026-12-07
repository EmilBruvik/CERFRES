"""Norway from NVE's wind power plant data: phases from the turbine groups of the NVE API.

Reads the tables that scripts/fetch_no_registers.py derives from NVE's wind power API
(GetWindPowerPlants: every plant NVE lists, also those out of service, with its turbine groups)
and NVE's Vindkraft2 map service (turbine and plant points), from <config.NVE_DIR>/<YYYY-MM-DD>/
derived/ (the latest snapshot with a DERIVED.json, or config.NVE_SNAPSHOT if set), and returns
rows in the standard farm table of fleet_sources.py. Registered there as the source "nve" (wind).
Licence NLOD 2.0; attribution ATTRIBUTION below.

Turbine groups and phases
-------------------------
NVE lists per plant its turbine groups (number of turbines, kW, maker, type, date in operation,
date out of operation). Groups of a plant are merged into one phase when they share the year in
operation, the date out of operation and maker + type + kW. Per phase: capacity = turbines x kW;
Start date = first date in operation; End date = date out of operation (status "retired"), else
"operating"; Number of turbines; hub height and rotor diameter = the plant's averages (NVE gives
no per-group values); coordinates = the centroid of the plant's turbine points in the map
service (else its plant point, else a map plant with the same first name word); groups that
cannot be placed are left out (reported). GEM phase ID "NVE:<VindkraftAnleggId>-<TurbinID of the
first group>". Installation Type "Onshore", except OFFSHORE_PLANTS.

No GEM supplement
-----------------
NVE licenses every wind power plant connected to the grid in Norway (onshore and at sea) and the
official totals are built from its list, so no GEM row is kept. With the default supplement
(5 km, ±30 %) the GEM rows kept were the same farms placed 8-10 km from NVE's turbines (Tonstad,
Hennøy), Hundhammerfjellet's GEM rows that lump its turbine groups differently, and the offshore
test areas (Karmøy, Kvitsøy, Rennesøy, MET Centre: 10 MW each in GEM, unbuilt except Zephyros,
which NVE lists): about 360 MW too much from 2020.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import pandas as pd

COUNTRY = "Norway"
NAME = "nve"
ID_PREFIX = "NVE:"
LABEL = "NVE"
ATTRIBUTION = "Norges vassdrags- og energidirektorat (NVE), Vindkraftverk, NLOD 2.0"
DERIVED = "derived"
MARKER = "DERIVED.json"
# NVE plants at sea (the list has no placement field): plant name -> Installation Type.
OFFSHORE_PLANTS = {"Zephyros": "Offshore floating"}


def snapshot_dir(root: str | Path | None = None, date: str | None = None) -> Path:
    """The NVE snapshot: date if given (config.NVE_SNAPSHOT by default), else the latest
    <root>/<YYYY-MM-DD>/ with derived/DERIVED.json. root: config.NVE_DIR."""
    if root is None or date is None:
        import config
        root = config.NVE_DIR if root is None else root
        date = getattr(config, "NVE_SNAPSHOT", None) if date is None else date
    root = Path(root)
    if date:
        path = root / date
        if not (path / DERIVED / MARKER).is_file():
            raise FileNotFoundError(f"NVE snapshot {path} has no {DERIVED}/{MARKER}; run scripts/fetch_no_registers.py")
        return path
    dated = sorted(p for p in root.glob("????-??-??") if (p / DERIVED / MARKER).is_file())
    if not dated:
        raise FileNotFoundError(f"no converted NVE snapshot under {root}; run scripts/fetch_no_registers.py")
    return dated[-1]


def source_label(path: str | Path) -> str:
    return f"{LABEL} {Path(path).name}"


def read_groups(path: str | Path) -> pd.DataFrame:
    return pd.read_parquet(Path(path) / DERIVED / "nve_groups.parquet")


def wind_phases(groups: pd.DataFrame, label: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(standard wind table, one row per phase; group report with reasons and phase IDs)."""
    g = groups.copy()
    g["mw"] = g["turbines"] * g["kw"] / 1000.0
    reason = pd.Series(None, index=g.index, dtype=object)
    checks = [("no turbine group", g["group_id"].isna()), ("no date in operation", g["in_operation"].isna()),
              ("no capacity", ~(g["mw"] > 0)), ("no coordinates", g["lat"].isna() | g["lon"].isna()),
              ("out of operation before in operation", g["out_of_operation"] < g["in_operation"])]
    for lab, cond in checks:
        hit = reason.isna() & cond.fillna(False).to_numpy()
        reason[hit] = lab
    g["reason"] = reason
    use = g[reason.isna()].copy()
    use["model_key"] = (use["maker"].fillna("?") + " " + use["model"].fillna("?") + " "
                        + use["kw"].map(lambda v: f"{v:g} kW"))
    key = [use["plant_id"].astype(str), use["in_operation"].dt.year.astype(str),
           use["out_of_operation"].dt.strftime("%Y-%m-%d").fillna("-"), use["model_key"]]
    use["phase_key"] = key[0] + "|" + key[1] + "|" + key[2] + "|" + key[3]
    rows, phase_of = [], {}
    for _, p in use.sort_values(["in_operation", "group_id"]).groupby("phase_key", sort=False):
        first = p.iloc[0]
        pid = f"{ID_PREFIX}{int(first['plant_id'])}-{int(first['group_id'])}"
        for i in p.index:
            phase_of[i] = pid
        model = " ".join(x for x in (first["maker"], first["model"]) if isinstance(x, str)) or None
        rows.append({
            "Country/Area": COUNTRY,
            "Project Name": first["plant"],
            "Phase Name": f"{int(first['in_operation'].year)}" + (f" {model}" if model else ""),
            "Capacity (MW)": float(p["mw"].sum()),
            "Status": "retired" if pd.notna(first["out_of_operation"]) else "operating",
            "Latitude": float(first["lat"]),
            "Longitude": float(first["lon"]),
            "Installation Type": OFFSHORE_PLANTS.get(first["plant"], "Onshore"),
            "GEM phase ID": pid,
            "Start date": p["in_operation"].min(),
            "End date": first["out_of_operation"],
            "Hub height (m)": first["hub_m"],
            "Rotor diameter (m)": first["rotor_m"],
            "Turbine model": model,
            "Number of turbines": int(p["turbines"].sum()),
            "Source": label,
            "Source ID": f"{int(first['plant_id'])}-{int(first['group_id'])}",
            "State/Province": first["county"],
            "Local area (taluk, county)": first["municipality"],
            "NVE zone": first["zone"],
            "NVE anleggsnr": first["anleggsnr"],
            "NVE coordinates": first["xy_source"],
        })
    phases = pd.DataFrame(rows)
    for c in ("Start date", "End date"):
        if c in phases.columns:
            phases[c] = pd.to_datetime(phases[c], errors="coerce")
    g["phase_id"] = pd.Series(phase_of, dtype=object).reindex(g.index)
    return phases, g


@lru_cache(maxsize=2)
def _wind(path: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    return wind_phases(read_groups(path), source_label(path))


def _check_country(country: str) -> None:
    if country != COUNTRY:
        raise ValueError(f"the NVE source covers {COUNTRY} only, not {country}")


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
                       "NVE turbine groups (API) merged into phases, placed at the plant's turbine points (map "
                       "service); no GEM rows kept (NVE lists every licensed plant)"),
    ]
