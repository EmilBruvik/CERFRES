"""Romania review of GEM's wind rows (docs/fleet_sources.md, section Romania).

GEM's Romanian wind rows count about 1.8 GW more in 2025 than the official totals. This module
flags the rows that need a look; the fixes themselves are in the repository's exclusion and
correction lists (data/wind_fleet_exclusions.csv, data/wind_fleet_corrections.csv), each with its
reason and source. Rows that look wrong but have no open source for a fix stay unchanged and are
listed in DOUBTFUL.

Flags (flag_rows), on all of a country's rows:

- FLAG_DUPLICATE: another row within DUP_KM km whose name shares a word (diacritics and generic
  words such as "wind", "farm" removed; words of at least 4 letters).
- FLAG_PHASES: a whole-farm row next to its phases: a row of the same project whose phase name
  joins other rows' phases ("1 & 2" with a "1" or "2"), or whose MW equals the sum of at least two
  other rows of the project (within 5 %).
- FLAG_STATUS: status other than "operating" (not built, or not yet).
- FLAG_LATE: start year after LATE_YEAR.
- FLAG_UNDATED: operating without a start year (in no fleet).
- FLAG_TOP: among the TOP_N largest operating rows.
- FLAG_CENTROID: on GEM's country placeholder point (CENTROIDS).

osm_counts() counts OpenStreetMap wind turbines (ODbL) near each row: a farm with none within
10 km was most likely never built (unless its point is a placeholder).

pandas and numpy only.
"""
from __future__ import annotations

import re
import unicodedata

import numpy as np
import pandas as pd

ID_COL = "GEM phase ID"

DUP_KM = 3.0
LATE_YEAR = 2016
TOP_N = 20
# GEM's placeholder point for rows without a location (country centroid), per country.
CENTROIDS = {"Romania": (45.9852, 24.6859)}
GENERIC_WORDS = {
    "wind", "farm", "farms", "park", "parc", "parcul", "eolian", "eolic", "eolica", "eoliene", "cee",
    "solar", "project", "power", "energy", "phase", "etapa", "romania",
}

FLAG_DUPLICATE = f"duplicate (within {DUP_KM:g} km, name overlap)"
FLAG_PHASES = "whole row + phases"
FLAG_STATUS = "status not operating"
FLAG_LATE = f"start after {LATE_YEAR}"
FLAG_UNDATED = "operating, no start year"
FLAG_TOP = f"top {TOP_N} MW"
FLAG_CENTROID = "on country placeholder point"
FLAGS = (FLAG_DUPLICATE, FLAG_PHASES, FLAG_STATUS, FLAG_LATE, FLAG_UNDATED, FLAG_TOP, FLAG_CENTROID)

# Rows left unchanged although doubtful: GEM phase ID -> note. ANRE's lists may be used in research
# with citation (Emil, 2026-12-06; step 5c): the start years and the capacity they settle are now
# in data/wind_fleet_corrections.csv (Alpha Wind Nord 1 and 2, Gemenele, Mireasa 2, Dorobanțu,
# Topliceni -> 2013; Casimcea Verbund phase 1 -> 75.9 MW). What ANRE does not settle stays here.
DOUBTFUL = {
    "G100000925500": "Pecineaga, 48 MW, 2025: only 2 turbines within 10 km in OSM (an older small plant); kept, as "
                     "GEM's research is recent (2025) and OSM may lag.",
    "G100000925502": "Ruginoasa, 60 MW, 2024: OSM has DTEK turbines here tagged 2023-12-30; kept (year within one).",
    "G100000911314": "Curcubăta, 12 MW, 2016: OSM 'Curcubata Mare Wind Farm' 12 MW, start 2016, 5 turbines; not in "
                     "ANRE's green-certificate lists; kept.",
    "G100000919043": "Cernavodă-Peștera phase 1, 69 MW, GEM 2011: OSM 'Cernavodă Wind Farm' (138 MW) start_date 2010; "
                     "ANRE only shows it accredited by 28.08.2013 (its earliest list), which does not settle 2010 or "
                     "2011; unchanged.",
    "G100000919044": "Cernavodă-Peștera phase 2, 69 MW, GEM 2011: as phase 1 (OSM 2010; ANRE by 28.08.2013), unchanged.",
    "G100000916979": "Babadag phase 1, 34 MW, GEM 2012: OSM 'Parc Eolian Babadag I' (65.1 MW, several phases) start "
                     "2010-04; ANRE lists 'CEE Babadag I' (33.6 MW) by 28.08.2013, which does not settle 2010-2012; "
                     "unchanged.",
    "G100000919999": "Adamdel, 484 MW, operating but undated, on the placeholder point; no turbines can be checked and "
                     "no such farm is in ANRE's lists. In no fleet (no start year), so left unchanged.",
    "G100000913861": "Cerna, 18 MW, undated: in ANRE's 31.12.2014 list, not in its 28.08.2013 or 2022 lists; ANRE gives "
                     "no year; unchanged (in no fleet).",
    "G100000910472": "Cudalbi, 10 MW, undated: no open source for the year (in no fleet).",
    "G100000910594": "Insurăței, 10 MW, undated: no open source for the year (in no fleet).",
    "G100000910445": "Cee Nicolae Bălcescu, 10 MW, undated, on the placeholder point: no open source for the year.",
    "G100000910442": "Casimcea phase 2, 10 MW, undated: ANRE gives 5.8 MW (CEE Casimcea 2, in the 28.08.2013 list); "
                     "in no fleet (no start year), so neither year nor MW is changed.",
    "G100000917066": "Stejaru, 34 MW, 2014: GEM's point (44.18 N 24.88 E, Teleorman) is far from the farm in Tulcea "
                     "county; location not corrected (no correction field for coordinates). Step 14: moved to the "
                     "median of GEM's Tulcea farms (data/wind_fleet_corrections.csv).",
    "G100000919070": "Gebeleșis Erg, 70 MW, 2013: no turbines within 10 km of GEM's point; the farm (ERG's Corni / "
                     "Băleni area) lies about 45 km north; location not corrected.",
}


# Flagged rows that were checked and kept as they are: GEM phase ID -> note.
CHECKED = {
    "G100000919820": "Cogealac part of the Fântânele-Cogealac complex: OSM gives 600 MW for the complex = Fântânele "
                     "(85 + 262 MW, GEM G100000919261/G100000919832) + Cogealac (252 MW); not a duplicate.",
    "G100000919460": "Crucea North, 108 MW: OSM 'Crucea North Wind Farm' 108 MW; the nearby row is Crucea Est "
                     "(pre-construction), another project.",
    "G100000918267": "Moldova Nouă, 48 MW: 20 OSM turbines within 3 km (Enel's Sfânta Elena farm); the nearby row "
                     "is Windkraft Simonsfeld's Sfânta Elena, shelved.",
    "G100000917107": "Agighiol Valea Nucarilor, 35 MW: OSM 'Agighiol Wind Farm' 34 MW; the 70 MW row 1.5 km away "
                     "(G100000919086) is excluded as its duplicate.",
    "G100000913685": "Baia Holrom, 17 MW, on the placeholder point: the name match is Baia Blue Planet (cancelled); "
                     "kept, location unknown.",
    "G100000910441": "Casimcea 1, 10 MW (Electricom), on the placeholder point: the name match is Casimcea Verbund, "
                     "another owner; kept, location unknown.",
    "G100000919067": "Corugea, 70 MW (Enel), on the placeholder point: kept, location unknown. Step 14: moved to the "
                     "median of GEM's Tulcea farms (data/wind_fleet_corrections.csv), as every operating row on the "
                     "placeholder point with a county.",
    "G100000919083": "Sălbatica 2, 70 MW (Enel), on the placeholder point: OSM's Sălbatica cluster (near phase 1) has "
                     "turbines for both phases; kept, location not corrected.",
}


def name_tokens(name) -> set[str]:
    """Words of a farm name without diacritics and generic words, at least 4 letters."""
    if name is None or (isinstance(name, float) and np.isnan(name)):
        return set()
    text = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode().lower()
    return {w for w in re.split(r"[^a-z0-9]+", text) if len(w) >= 4 and w not in GENERIC_WORDS and not w.isdigit()}


def names_overlap(a, b) -> bool:
    return bool(name_tokens(a) & name_tokens(b))


def haversine_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = (np.radians(np.asarray(v, dtype=float)) for v in (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * np.arcsin(np.sqrt(a))


def _names(df: pd.DataFrame) -> list[str]:
    other = df["Other Name(s)"] if "Other Name(s)" in df.columns else pd.Series("", index=df.index)
    return [f"{p} {o if isinstance(o, str) else ''}" for p, o in zip(df["Project Name"], other)]


def near_duplicates(df: pd.DataFrame, km: float = DUP_KM) -> dict:
    """Index -> IDs of the other rows within km whose names share a word. Rows of the same
    project (equal Project Name) are left to whole_and_phases."""
    lat = pd.to_numeric(df["Latitude"], errors="coerce").to_numpy(dtype=float)
    lon = pd.to_numeric(df["Longitude"], errors="coerce").to_numpy(dtype=float)
    names = _names(df)
    project = df["Project Name"].astype(str).str.strip().str.lower().to_numpy()
    ids = df[ID_COL].astype(str).to_numpy()
    out: dict = {}
    for i in range(len(df)):
        if not np.isfinite(lat[i]):
            continue
        d = haversine_km(lat[i], lon[i], lat, lon)
        for j in np.where(d <= km)[0]:
            if j == i or project[i] == project[j]:
                continue
            if names_overlap(names[i], names[j]):
                out.setdefault(df.index[i], []).append(ids[j])
    return out


def _phase_numbers(phase) -> set[str]:
    return set(re.findall(r"\d+", str(phase))) if isinstance(phase, str) or np.isfinite(phase) else set()


def whole_and_phases(df: pd.DataFrame, tolerance: float = 0.05) -> dict:
    """Index -> note for whole-farm rows that overlap their own phases (same Project Name)."""
    out: dict = {}
    mw = pd.to_numeric(df["Capacity (MW)"], errors="coerce")
    for _, group in df.groupby(df["Project Name"].astype(str).str.strip().str.lower()):
        if len(group) < 2:
            continue
        phases = {idx: _phase_numbers(p) for idx, p in group["Phase Name"].items()}
        for idx, nums in phases.items():
            others = [o for o in group.index if o != idx]
            if len(nums) >= 2:
                covered = [str(group.at[o, ID_COL]) for o in others if phases[o] and phases[o] <= nums]
                if covered:
                    out[idx] = f"phase '{group.at[idx, 'Phase Name']}' overlaps {', '.join(covered)}"
                    continue
            if len(others) >= 2:
                rest = float(mw[others].sum())
                if rest > 0 and abs(float(mw[idx]) - rest) <= tolerance * rest:
                    out[idx] = f"MW {float(mw[idx]):g} = sum of the other {len(others)} rows ({rest:g})"
    return out


def flag_rows(df: pd.DataFrame, country: str | None = None, top_n: int = TOP_N, late_year: int = LATE_YEAR,
              km: float = DUP_KM) -> pd.DataFrame:
    """A copy of df with columns Flags ('; '-joined FLAGS) and Flag details."""
    out = df.copy()
    flags = {idx: [] for idx in out.index}
    details = {idx: [] for idx in out.index}
    for idx, others in near_duplicates(out, km).items():
        flags[idx].append(FLAG_DUPLICATE)
        details[idx].append(f"near {', '.join(others)}")
    for idx, note in whole_and_phases(out).items():
        flags[idx].append(FLAG_PHASES)
        details[idx].append(note)
    status = out["Status"].astype(str).str.strip().str.lower()
    start = pd.to_numeric(out["Start year"], errors="coerce")
    mw = pd.to_numeric(out["Capacity (MW)"], errors="coerce")
    operating = status == "operating"
    top = set(mw[operating].sort_values(ascending=False, kind="stable").head(top_n).index)
    lat = pd.to_numeric(out["Latitude"], errors="coerce").round(4)
    lon = pd.to_numeric(out["Longitude"], errors="coerce").round(4)
    centroid = None
    if country is not None and country in CENTROIDS:
        centroid = CENTROIDS[country]
    for idx in out.index:
        if not operating[idx]:
            flags[idx].append(FLAG_STATUS)
        if np.isfinite(start[idx]) and start[idx] > late_year:
            flags[idx].append(FLAG_LATE)
        if operating[idx] and not np.isfinite(start[idx]):
            flags[idx].append(FLAG_UNDATED)
        if idx in top:
            flags[idx].append(FLAG_TOP)
        if centroid is not None and lat[idx] == round(centroid[0], 4) and lon[idx] == round(centroid[1], 4):
            flags[idx].append(FLAG_CENTROID)
    out["Flags"] = [("; ".join(flags[i])) for i in out.index]
    out["Flag details"] = [("; ".join(details[i])) for i in out.index]
    return out


def osm_counts(df: pd.DataFrame, turbines: pd.DataFrame, radius_km: float) -> tuple[np.ndarray, np.ndarray]:
    """(turbine count, turbine MW) within radius_km of each row; turbines without an output tag
    count as the median of those with one. NaN for rows without coordinates."""
    tlat = pd.to_numeric(turbines["lat"], errors="coerce").to_numpy(dtype=float)
    tlon = pd.to_numeric(turbines["lon"], errors="coerce").to_numpy(dtype=float)
    tmw = pd.to_numeric(turbines["output_mw"], errors="coerce")
    tmw = tmw.fillna(tmw.median() if tmw.notna().any() else 0.0).to_numpy(dtype=float)
    lat = pd.to_numeric(df["Latitude"], errors="coerce").to_numpy(dtype=float)
    lon = pd.to_numeric(df["Longitude"], errors="coerce").to_numpy(dtype=float)
    n = np.full(len(df), np.nan)
    m = np.full(len(df), np.nan)
    for i in range(len(df)):
        if not np.isfinite(lat[i]) or len(tlat) == 0:
            continue
        near = haversine_km(lat[i], lon[i], tlat, tlon) <= radius_km
        n[i], m[i] = near.sum(), tmw[near].sum()
    return n, m


def decisions(df: pd.DataFrame, exclusions: pd.DataFrame, correction_log: pd.DataFrame,
              doubtful: dict | None = None) -> pd.Series:
    """Decision per row: 'excluded: reason', 'corrected: Field old -> new' (applied corrections
    of the log of wind_fleet.apply_corrections), 'doubtful, unchanged', or 'kept'."""
    doubtful = DOUBTFUL if doubtful is None else doubtful
    excl = dict(zip(exclusions[ID_COL].astype(str), exclusions["Reason"])) if len(exclusions) else {}
    corr: dict = {}
    if correction_log is not None and len(correction_log):
        applied = correction_log[correction_log["Action"].astype(str).str.startswith("applied")]
        for _, r in applied.iterrows():
            old = pd.to_numeric(pd.Series([r["Old"]]), errors="coerce").iloc[0]
            old_s = "missing" if not np.isfinite(old) else f"{old:g}"
            corr.setdefault(str(r[ID_COL]), []).append(f"{r['Field']} {old_s} -> {r['Value']}")
    out = []
    for gem_id in df[ID_COL].astype(str):
        if gem_id in excl:
            out.append(f"excluded: {excl[gem_id]}")
        elif gem_id in corr:
            out.append("corrected: " + "; ".join(corr[gem_id]))
        elif gem_id in doubtful:
            out.append("doubtful, unchanged")
        else:
            out.append("kept")
    return pd.Series(out, index=df.index)
