"""France, onshore wind, from Géorisques "Éolien terrestre" (OREOL): one phase per park.

Reads the tables that scripts/fetch_fr_registers.py derives (<config.GEORISQUES_DIR>/<YYYY-MM-DD>/
derived/: turbines.parquet, parks.parquet; the latest snapshot with a DERIVED.json, or
config.GEORISQUES_SNAPSHOT) and the ODRÉ register (<config.ODRE_DIR>/<date>/derived/odre_current.parquet)
for the capacity check. Registered in fleet_sources as "georisques" for wind, onshore only
(covers={"onshore"}): GEM keeps France's offshore rows. Licence Ouverte / Etalab 2.0; attribution
ATTRIBUTION below.

Parks (park_phases)
-------------------
parc.csv has one row per commune of a park; fetch_fr_registers keeps one row per id_parc. Per park
with turbines:

- Coordinates: capacity-weighted centroid of its turbines (GML points, EPSG:4326).
- Capacity: sum of the turbine MW after the capacity rule below.
- Start date: date_mise_en_service. End date: date_debut_demantelement for parks being dismantled
  ("En démantèlement"); the park counts up to that day.
- Status (etat_parc): "En exploitation" -> operating, "En construction" -> construction, "En
  attente de construction" -> pre-construction, "En démantèlement" -> retired (with the end date).
  Parks without an etat_parc are applications under review ("En instruction"): left out.
- Hub height (hauteur_mat_nacelle) and rotor diameter: capacity-weighted; Turbine model: the
  "constructeur reference_modele" with the most MW; Number of turbines.
- GEM phase ID "GEORISQUES:<id_parc>"; Source "Géorisques <date>"; Installation Type "Onshore".

A dismantled park whose commissioning date is after its dismantling date (the date was overwritten
when the park was repowered) has no usable start: it is kept with Start date empty, so it never
counts, and is listed in the report (repowering_report).

Capacity rule (capacity_rule)
-----------------------------
1. Turbine level: a turbine whose MW is above MAX_TURBINE_MW, or more than TURBINE_RATING_FACTOR
   times (or less than 1 / that) the rating of its model, gets the model rating. The model rating
   is the most common turbine MW of that reference_modele over all turbines with at least
   MIN_MODEL_TURBINES turbines.
2. Park level: where the park MW (puissance_parc_mw) and the turbine sum differ by more than
   PARK_TOLERANCE (20 %), the value is chosen by evidence: the ODRÉ capacity of wind installations
   in the park's communes commissioned within ODRE_DATE_WINDOW_DAYS of the park, if one of the two
   values is within PARK_TOLERANCE of it; else the turbine count x model rating, if one is within
   PARK_TOLERANCE of it; else the turbine sum. The choice is recorded per park ("Capacity rule").

pandas and numpy only.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

COUNTRY = "France"
NAME = "georisques"
ID_PREFIX = "GEORISQUES:"
LABEL = "Géorisques"
ATTRIBUTION = ("Géorisques, base Éolien terrestre (OREOL), Ministère de la Transition écologique / BRGM, "
               "Licence Ouverte / Etalab 2.0")
DERIVED = "derived"
MARKER = "DERIVED.json"

STATUS = {
    "En exploitation": "operating",
    "En construction": "construction",
    "En attente de construction": "pre-construction",
    "En démantèlement": "retired",
}
MAX_TURBINE_MW = 8.0
TURBINE_RATING_FACTOR = 2.0
MIN_MODEL_TURBINES = 3
PARK_TOLERANCE = 0.20
ODRE_DATE_WINDOW_DAYS = 366

RULE_TURBINES = "turbine sum"
RULE_PARK_ODRE = "park MW (ODRÉ agrees)"
RULE_TURB_ODRE = "turbine sum (ODRÉ agrees)"
RULE_PARK_MODEL = "park MW (count x model rating agrees)"
RULE_TURB_MODEL = "turbine sum (count x model rating agrees)"
RULE_TURB_DEFAULT = "turbine sum (no evidence for the park MW)"


# ------------------------------------------------------------------------------------ snapshot

def snapshot_dir(root: str | Path | None = None, date: str | None = None) -> Path:
    """The Géorisques snapshot: date if given (config.GEORISQUES_SNAPSHOT by default), else the
    latest <root>/<YYYY-MM-DD>/ with derived/DERIVED.json. root: config.GEORISQUES_DIR."""
    if root is None or date is None:
        import config
        root = config.GEORISQUES_DIR if root is None else root
        date = getattr(config, "GEORISQUES_SNAPSHOT", None) if date is None else date
    root = Path(root)
    if date:
        path = root / date
        if not (path / DERIVED / MARKER).is_file():
            raise FileNotFoundError(f"Géorisques snapshot {path} has no {DERIVED}/{MARKER}; run scripts/fetch_fr_registers.py")
        return path
    dated = sorted(p for p in root.glob("????-??-??") if (p / DERIVED / MARKER).is_file())
    if not dated:
        raise FileNotFoundError(f"no converted Géorisques snapshot under {root}; run scripts/fetch_fr_registers.py")
    return dated[-1]


def odre_dir(root: str | Path | None = None, date: str | None = None) -> Path | None:
    """The ODRÉ snapshot used for the capacity check (config.ODRE_DIR; same rule), or None."""
    if root is None or date is None:
        import config
        root = getattr(config, "ODRE_DIR", None) if root is None else root
        date = getattr(config, "ODRE_SNAPSHOT", None) if date is None else date
    if root is None:
        return None
    root = Path(root)
    if date:
        return root / date if (root / date / DERIVED / MARKER).is_file() else None
    dated = sorted(p for p in root.glob("????-??-??") if (p / DERIVED / MARKER).is_file())
    return dated[-1] if dated else None


def source_label(path: str | Path) -> str:
    return f"{LABEL} {Path(path).name}"


def read_tables(path: str | Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    d = Path(path) / DERIVED
    return pd.read_parquet(d / "turbines.parquet"), pd.read_parquet(d / "parks.parquet")


def read_odre_wind(path: str | Path | None) -> pd.DataFrame | None:
    if path is None:
        return None
    f = Path(path) / DERIVED / "odre_current.parquet"
    if not f.is_file():
        return None
    o = pd.read_parquet(f)
    return o[(o["filiere"] == "Eolien") & (o["technologie"] == "Terrestre")].copy()


# ------------------------------------------------------------------------------------ capacity

def _model_key(maker, model) -> str:
    return f"{str(maker or '').strip().upper()} {str(model or '').strip().upper()}".strip()


def model_ratings(turbines: pd.DataFrame, min_turbines: int = MIN_MODEL_TURBINES) -> pd.Series:
    """Most common turbine MW per model key (maker + reference_modele), for models with at least
    min_turbines turbines."""
    key = [_model_key(a, b) for a, b in zip(turbines["constructeur"], turbines["reference_modele"])]
    t = pd.DataFrame({"key": key, "mw": pd.to_numeric(turbines["puissance_mw"], errors="coerce")}).dropna()
    t = t[(t["mw"] > 0) & (t["key"] != "")]
    counts = t.groupby("key").size()
    ok = counts[counts >= min_turbines].index
    return t[t["key"].isin(ok)].groupby("key")["mw"].agg(lambda s: s.value_counts().index[0])


def fix_turbine_mw(turbines: pd.DataFrame, ratings: pd.Series) -> tuple[pd.Series, pd.Series]:
    """(fixed MW, fixed flag) per turbine: step 1 of the capacity rule."""
    mw = pd.to_numeric(turbines["puissance_mw"], errors="coerce")
    key = pd.Series([_model_key(a, b) for a, b in zip(turbines["constructeur"], turbines["reference_modele"])],
                    index=turbines.index)
    rating = key.map(ratings)
    off = rating.notna() & ((mw > TURBINE_RATING_FACTOR * rating) | (mw < rating / TURBINE_RATING_FACTOR))
    bad = (mw > MAX_TURBINE_MW) | off | (mw.isna() & rating.notna())
    fixed = mw.where(~(bad & rating.notna()), rating)
    return fixed, bad & rating.notna()


def odre_capacity(park: pd.Series, odre: pd.DataFrame | None) -> float:
    """MW of ODRÉ onshore wind installations in the park's communes commissioned within
    ODRE_DATE_WINDOW_DAYS of the park (datemiseenservice, else dateraccordement); NaN if none."""
    if odre is None or pd.isna(park.get("date_mise_en_service")):
        return np.nan
    codes = set(str(park.get("codes_insee") or "").split("|")) - {""}
    if not codes:
        return np.nan
    o = odre[odre["codeinseecommune"].isin(codes) | odre.get("codeinseecommuneimplantation", odre["codeinseecommune"]).isin(codes)]
    if o.empty:
        return np.nan
    when = o["datemiseenservice"].where(o["datemiseenservice"].notna(), o["dateraccordement"])
    near = (when - park["date_mise_en_service"]).abs() <= pd.Timedelta(days=ODRE_DATE_WINDOW_DAYS)
    mw = o.loc[near, "puismaxinstallee"].sum() / 1000.0
    return float(mw) if mw > 0 else np.nan


def _close(a: float, b: float, tol: float = PARK_TOLERANCE) -> bool:
    return bool(np.isfinite(a) and np.isfinite(b) and b > 0 and abs(a - b) <= tol * b)


def capacity_rule(park_mw: float, turbine_mw: float, model_mw: float, odre_mw: float) -> tuple[float, str]:
    """(capacity, rule) of a park: step 2 of the capacity rule (module docstring)."""
    if not np.isfinite(park_mw) or park_mw <= 0 or _close(turbine_mw, park_mw) or _close(park_mw, turbine_mw):
        return turbine_mw, RULE_TURBINES
    for evidence, (r_park, r_turb) in ((odre_mw, (RULE_PARK_ODRE, RULE_TURB_ODRE)),
                                       (model_mw, (RULE_PARK_MODEL, RULE_TURB_MODEL))):
        if not np.isfinite(evidence):
            continue
        dp, dt_ = abs(park_mw - evidence), abs(turbine_mw - evidence)
        if _close(park_mw, evidence) and (dp <= dt_ or not _close(turbine_mw, evidence)):
            return park_mw, r_park
        if _close(turbine_mw, evidence):
            return turbine_mw, r_turb
    return turbine_mw, RULE_TURB_DEFAULT


# ------------------------------------------------------------------------------------ parks

def _wmean(values: pd.Series, weights: pd.Series) -> float:
    ok = values.notna() & (weights > 0)
    if not ok.any():
        return np.nan
    return float(np.average(values[ok], weights=weights[ok]))


def park_phases(turbines: pd.DataFrame, parks: pd.DataFrame, label: str,
                odre: pd.DataFrame | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(standard wind table, one row per park; per-park report with both capacities and the rule)."""
    ratings = model_ratings(turbines)
    t = turbines.copy()
    t["mw_fixed"], t["mw_fixed_flag"] = fix_turbine_mw(t, ratings)
    t["model"] = [(" ".join(str(x).strip() for x in (a, b) if isinstance(x, str) and x.strip()) or None)
                  for a, b in zip(t["constructeur"], t["reference_modele"])]
    t["rating"] = pd.Series([_model_key(a, b) for a, b in zip(t["constructeur"], t["reference_modele"])],
                            index=t.index).map(ratings)
    by_park = {k: g for k, g in t.groupby("id_parc", sort=False)}
    rows, report = [], []
    for _, p in parks.iterrows():
        pid = p["id_parc"]
        state = p.get("etat_parc")
        status = STATUS.get(state) if isinstance(state, str) else None
        g = by_park.get(pid)
        rec = {"id_parc": pid, "name": p.get("nom_usuel"), "etat_parc": state, "status": status,
               "park MW": p.get("puissance_parc_mw"), "park turbines": p.get("nombre_aerogenerateur"),
               "turbines": 0 if g is None else len(g), "renouvellement": p.get("renouvellement"),
               "start": p.get("date_mise_en_service"), "dismantling": p.get("date_debut_demantelement"),
               "communes": p.get("communes"), "codes_insee": p.get("codes_insee")}
        if status is None or g is None or g.empty:
            rec["dropped"] = "no etat_parc (application under review)" if status is None else "no turbines"
            report.append(rec)
            continue
        w_raw = pd.to_numeric(g["puissance_mw"], errors="coerce")
        w = g["mw_fixed"].fillna(w_raw)
        turbine_mw = float(w.sum())
        model_mw = float(g["rating"].sum()) if g["rating"].notna().all() else np.nan
        odre_mw = np.nan
        park_mw = float(p.get("puissance_parc_mw")) if pd.notna(p.get("puissance_parc_mw")) else np.nan
        if np.isfinite(park_mw) and not (_close(turbine_mw, park_mw) or _close(park_mw, turbine_mw)):
            odre_mw = odre_capacity(p, odre)
        cap, rule = capacity_rule(park_mw, turbine_mw, model_mw, odre_mw)
        start = p.get("date_mise_en_service")
        end = p.get("date_debut_demantelement") if status == "retired" else pd.NaT
        start_after_end = bool(pd.notna(start) and pd.notna(end) and start > end)
        if start_after_end:
            start = pd.NaT
        model_mw_by = g.groupby("model")["mw_fixed"].sum()
        rec.update({"turbine MW (raw)": float(w_raw.sum()), "turbine MW": turbine_mw, "turbines fixed": int(g["mw_fixed_flag"].sum()),
                    "count x model rating": model_mw, "ODRÉ MW": odre_mw, "capacity": cap, "rule": rule,
                    "start after dismantling": start_after_end, "dropped": None})
        report.append(rec)
        weights = w if cap == turbine_mw else w * (cap / turbine_mw if turbine_mw > 0 else 1.0)
        rows.append({
            "Country/Area": COUNTRY,
            "Project Name": p.get("nom_usuel") or pid,
            "Phase Name": "--",
            "Capacity (MW)": cap,
            "Status": status,
            "Latitude": _wmean(g["lat"], weights),
            "Longitude": _wmean(g["lon"], weights),
            "Installation Type": "Onshore",
            "GEM phase ID": ID_PREFIX + str(pid),
            "Start date": start,
            "End date": end,
            "Hub height (m)": _wmean(pd.to_numeric(g["hauteur_mat_nacelle"], errors="coerce"), weights),
            "Rotor diameter (m)": _wmean(pd.to_numeric(g["diametre_rotor"], errors="coerce"), weights),
            "Turbine model": model_mw_by.idxmax() if len(model_mw_by) else None,
            "Number of turbines": int(len(g)),
            "Source": label,
            "Source ID": str(pid),
            "State/Province": p.get("code_reg"),
            "City": p.get("communes"),
            "Capacity rule": rule,
            "Renouvellement": p.get("renouvellement"),
        })
    out = pd.DataFrame(rows)
    for c in ("Start date", "End date"):
        out[c] = pd.to_datetime(out[c], errors="coerce")
    return out, pd.DataFrame(report)


def repowering_report(report: pd.DataFrame, phases: pd.DataFrame, radius_km: float = 2.0) -> pd.DataFrame:
    """Parks flagged renouvellement (Notable / Substantiel) in the fleet, with the dismantled
    parks of the fleet within radius_km: 'old turbines in a dismantled park' (history kept) or
    'history lost' (the park counts from its date with its current turbines)."""
    from fleet_sources import haversine_km

    rp = report[report["renouvellement"].isin(["Notable", "Substantiel"]) & report["dropped"].isna()].copy()
    ph = phases.set_index("Source ID")
    dis = phases[phases["Status"] == "retired"]
    out = []
    for _, r in rp.iterrows():
        me = ph.loc[str(r["id_parc"])]
        near = dis[(dis["Source ID"] != str(r["id_parc"]))]
        d = haversine_km(me["Latitude"], me["Longitude"], near["Latitude"].to_numpy(), near["Longitude"].to_numpy())
        hits = near[d <= radius_km]
        if r["status"] == "retired":
            how = "being dismantled (old turbines end on the dismantling date)"
            if r["start after dismantling"]:
                how += "; commissioning date after the dismantling date: no start, never counts"
        elif len(hits):
            how = "dismantled park within 2 km (likely the old turbines): history kept"
        else:
            how = "history lost: counts from its date with its current turbines"
        out.append({"id_parc": r["id_parc"], "name": r["name"], "renouvellement": r["renouvellement"],
                    "status": r["status"], "MW": r["capacity"], "start": r["start"], "dismantling": r["dismantling"],
                    "dismantled parks within 2 km": "; ".join(f"{n} ({m:.1f} MW, end {e:%Y-%m-%d})" if pd.notna(e) else f"{n} ({m:.1f} MW)"
                                                            for n, m, e in zip(hits["Project Name"], hits["Capacity (MW)"], hits["End date"])),
                    "handling": how})
    return pd.DataFrame(out)


# ------------------------------------------------------------------------------------ loaders

@lru_cache(maxsize=2)
def _build(path: str, odre_path: str | None) -> tuple[pd.DataFrame, pd.DataFrame]:
    turbines, parks = read_tables(path)
    return park_phases(turbines, parks, source_label(path), read_odre_wind(odre_path))


def build(path: str | Path | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(phases, report) of a snapshot (default: the configured one)."""
    p = snapshot_dir() if path is None else Path(path)
    o = odre_dir()
    return _build(str(p), None if o is None else str(o))


def load_wind(country: str) -> pd.DataFrame:
    if country != COUNTRY:
        raise ValueError(f"the Géorisques source covers {COUNTRY} only, not {country}")
    return build()[0]


def sources():
    """The FleetSource entries for fleet_sources.register()."""
    import fleet_sources as fs
    return [
        fs.FleetSource(NAME, fs.WIND, load_wind, ID_PREFIX, LABEL, frozenset({fs.ONSHORE}),
                       "Géorisques éolien terrestre: one phase per park (onshore); GEM keeps offshore",
                       supplement=fs.GemSupplement()),
    ]
