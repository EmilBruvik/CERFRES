"""The standard farm table that every fleet source returns, and the per-country source switch.

Standard wind table
-------------------
One row per farm phase. The first columns are those the pipeline already reads from the GEM wind
tracker, so GEM rows pass through unchanged:

    Country/Area        tracker country name ("Germany", "United Kingdom", ...)
    Project Name        farm name
    Phase Name          phase within the farm ("--" or empty if none)
    Capacity (MW)       nameplate capacity of the phase
    Status              "operating", "retired", "mothballed", "construction", ... (GEM's words)
    Start year          commissioning year (float; NaN if unknown)
    Retired year        decommissioning year (float; NaN if none or unknown)
    Latitude, Longitude WGS84 degrees
    Installation Type   "Onshore", "Offshore hard mount", "Offshore floating", ... ; anything
                        containing "offshore" counts as offshore, everything else as onshore
    GEM phase ID        unique row ID. GEM rows: GEM's phase ID (G1000...). Register rows: the
                        source prefix and the register's own ID, e.g. "MASTR:SEE912345678901",
                        so IDs are unique across sources and the exclusion and correction lists
                        (keyed on this column) work for every source.

and these columns, which may be empty:

    Start date          commissioning date (pandas datetime64; NaT if only the year is known)
    End date            decommissioning date (datetime64; NaT if none or unknown)
    Hub height (m), Rotor diameter (m), Turbine model, Number of turbines
    Source              source and snapshot, e.g. "GEM 2026-02", "MaStR 2026-12-05"
    Source ID           the register's own ID (for GEM rows, the GEM phase ID)

standardize() fills Start year from Start date, and Retired year from End date, where the year is
missing, so code that reads only the year columns sees register dates too. Other columns of the
source (GEM's place-name columns, used as a bidding-zone fallback) are kept, and missing standard
columns are appended, so a GEM table keeps its columns, order and values.

Standard PV table
-----------------
The same, without the turbine columns and Installation Type, plus the solar tracker's columns:

    Capacity Rating     what Capacity (MW) measures: "MWac", "MWp/dc" or "unknown" (as GEM)
    Technology Type     GEM's technology ("PV", "Assumed PV", ...)
    Capacity (MWac), Capacity (MWp)   optional, for registers that give both. Where Capacity (MW)
                        is empty, standardize() takes MWac (rating "MWac"), else MWp ("MWp/dc").

The rules of which rows are in a fleet in a given month, from these dates, are in wind_fleet.py.

Source switch
-------------
config.WIND_FLEET_SOURCES and config.PV_FLEET_SOURCES map a country to a registered source name.
A country that is not listed, or is mapped to "GEM", keeps the GEM rows. For any other source,
apply_fleet_sources() drops that country's GEM rows of the installation types the source covers
(FleetSource.covers; None = all) and appends the loader's rows; GEM rows of the other types stay
(e.g. a register without offshore farms keeps GEM's offshore rows). Loaders are registered in
WIND_LOADERS / PV_LOADERS with register(). Registered: "mastr" (Germany, wind and PV; fleet_mastr.py)
and "georisques" (France, onshore wind; fleet_georisques.py).

Replace + supplement: a source may set FleetSource.supplement (GemSupplement). The replaced GEM
rows that are dated and match no source row (no set of source rows within radius_km whose summed
capacity is within ±capacity_tolerance of the GEM row's, or of its project's) are then kept, with
Source "<GEM source> (not in <label>)", e.g. "GEM 2026-02 (not in Géorisques)". Used where the
register misses farms that GEM dates (Géorisques lists ICPE-registered farms only).

Synthetic history: a wind source may set FleetSource.history (synthetic_history.SyntheticHistory).
Where config.WIND_SYNTHETIC_HISTORY[country] is true, synthetic retired farms that close the gap
to the official onshore capacity before the register started are appended to the source's rows
(IDs with the history's own prefix, e.g. "SYNTH_DE:"); they all end before the register started,
so they are never in the 2025 fleet. Used for Germany (MaStR, before 2019).

Distributed PV
--------------
GEM's distributed-PV tracker gives one capacity per country, without dates; select_pv_fleet turns
the part in the PV 2025 fleet into the country's distributed scale. A PV source may also give
distributed rows (FleetSource.load_distributed: Country/Area, Capacity (MW), Capacity Rating,
Status, and optionally Start date / End date). apply_distributed_sources() then replaces that
country's rows of the distributed table with them; dated rows count where they are in the PV
2025 fleet (wind_fleet.in_pv_fleet_2025), undated rows by status, as GEM's.

pandas and numpy only, so the rules can be tested without the weather stack.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping

import numpy as np
import pandas as pd

ID_COL = "GEM phase ID"
GEM = "GEM"
ONSHORE, OFFSHORE = "onshore", "offshore"
WIND, PV = "wind", "pv"

GEM_WIND_COLUMNS = [
    "Country/Area", "Project Name", "Phase Name", "Capacity (MW)", "Status", "Start year",
    "Retired year", "Latitude", "Longitude", "Installation Type", ID_COL,
]
GEM_PV_COLUMNS = [
    "Country/Area", "Project Name", "Phase Name", "Capacity (MW)", "Capacity Rating", "Technology Type",
    "Status", "Start year", "Retired year", "Latitude", "Longitude", ID_COL,
]
DATE_COLUMNS = ["Start date", "End date"]
TURBINE_COLUMNS = ["Hub height (m)", "Rotor diameter (m)", "Turbine model", "Number of turbines"]
SOURCE_COLUMNS = ["Source", "Source ID"]
PV_CAPACITY_COLUMNS = ["Capacity (MWac)", "Capacity (MWp)"]

WIND_COLUMNS = GEM_WIND_COLUMNS + DATE_COLUMNS + TURBINE_COLUMNS + SOURCE_COLUMNS
PV_COLUMNS = GEM_PV_COLUMNS + PV_CAPACITY_COLUMNS + DATE_COLUMNS + SOURCE_COLUMNS
COLUMNS = {WIND: WIND_COLUMNS, PV: PV_COLUMNS}

_NUMERIC = {
    "Capacity (MW)", "Start year", "Retired year", "Latitude", "Longitude", "Hub height (m)",
    "Rotor diameter (m)", "Number of turbines", "Capacity (MWac)", "Capacity (MWp)",
}
_MONTHS = {m: k for k, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september",
     "october", "november", "december"], start=1)}


def gem_source_label(path: str | Path) -> str:
    """'GEM 2026-02' from a tracker file name such as Global-Wind-Power-Tracker-February-2026.csv."""
    m = re.search(r"-(january|february|march|april|may|june|july|august|september|october|november|december)-(\d{4})",
                  Path(path).name, flags=re.IGNORECASE)
    if not m:
        return GEM
    return f"{GEM} {m.group(2)}-{_MONTHS[m.group(1).lower()]:02d}"


def installation_bucket(values) -> np.ndarray:
    """'offshore' where the Installation Type contains 'offshore' (any case), else 'onshore'."""
    txt = pd.Series(values, dtype=object).astype(str).str.lower()
    return np.where(txt.str.contains("offshore", regex=False), OFFSHORE, ONSHORE)


def standardize(
    df: pd.DataFrame, kind: str = WIND, source: str | None = None, numeric: bool = False
) -> pd.DataFrame:
    """A copy of df with every standard column of kind ('wind' or 'pv') present.

    Missing columns are appended, empty; existing columns keep their order and values, so a GEM
    table only gains columns. Start date and End date become datetime64. numeric=True also
    converts the numeric standard columns with pd.to_numeric (for register rows). Source is set
    to source where empty; Source ID defaults to the GEM phase ID. Start year / Retired year are
    filled from Start date / End date where empty.
    """
    if kind not in COLUMNS:
        raise ValueError(f"kind must be one of {sorted(COLUMNS)}, got {kind!r}")
    out = df.copy()
    for col in COLUMNS[kind]:
        if col not in out.columns:
            out[col] = pd.Series(pd.NaT, index=out.index, dtype="datetime64[ns]") if col in DATE_COLUMNS else np.nan
    for col in DATE_COLUMNS:
        out[col] = pd.to_datetime(out[col], errors="coerce")
    if numeric:
        for col in sorted(_NUMERIC & set(out.columns)):
            out[col] = pd.to_numeric(out[col], errors="coerce")
    for year_col, date_col in (("Start year", "Start date"), ("Retired year", "End date")):
        fill = out[year_col].isna() & out[date_col].notna()
        if fill.any():
            out.loc[fill, year_col] = out.loc[fill, date_col].dt.year.astype(float)
    if kind == PV:
        no_mw = out["Capacity (MW)"].isna()
        ac = no_mw & out["Capacity (MWac)"].notna()
        dc = no_mw & ~ac & out["Capacity (MWp)"].notna()
        out.loc[ac, "Capacity (MW)"] = out.loc[ac, "Capacity (MWac)"]
        out.loc[ac, "Capacity Rating"] = "MWac"
        out.loc[dc, "Capacity (MW)"] = out.loc[dc, "Capacity (MWp)"]
        out.loc[dc, "Capacity Rating"] = "MWp/dc"
    out["Source"] = out["Source"].astype(object)
    if source is not None:
        out.loc[out["Source"].isna(), "Source"] = source
    out["Source ID"] = out["Source ID"].astype(object)
    no_sid = out["Source ID"].isna()
    out.loc[no_sid, "Source ID"] = out.loc[no_sid, ID_COL]
    return out


EARTH_KM = 6371.0


def haversine_km(lat1, lon1, lat2, lon2) -> np.ndarray:
    """Great-circle distance in km (broadcasts)."""
    lat1, lon1, lat2, lon2 = (np.deg2rad(np.asarray(v, dtype=float)) for v in (lat1, lon1, lat2, lon2))
    h = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_KM * np.arcsin(np.sqrt(np.clip(h, 0.0, 1.0)))


@dataclass(frozen=True)
class GemSupplement:
    """'Replace + supplement unmatched GEM': GEM rows that the source replaces but that match no
    source row are kept, with Source '<GEM label> (not in <source label>)'.

    A dropped GEM row is kept when it is dated (dated_only: it operates on some day,
    wind_fleet.ever_in_operation) and has valid coordinates, and no set of at most max_rows
    source rows within radius_km sums to its capacity within capacity_tolerance; the same test
    is also made for the summed dated rows of its project (same Project Name within radius_km),
    so a GEM farm split into phases matches one source park, and a GEM row that lumps several
    farms (e.g. one row per commune) matches the parks that make it up. Source rows with
    coordinates take part if they operate on some day (wind_fleet.ever_in_operation). A source row
    that never operates (planned, under construction, or ended without a start) takes part only
    for a GEM row with a Start year of unbuilt_from_year or later: GEM lists some farms as
    "operating" before they are built, and the register's planned or construction park then
    stands for them (they are not kept); an older, dated GEM farm is not cancelled by an unbuilt
    project next to it (a repowering or extension; step 8: in France this dropped 23 farms, 363 MW,
    such as La Voie Sacrée, 54 MW, 2007). unbuilt_from_year None: unbuilt rows never take part.
    offshore_radius_km: the radius for GEM offshore rows (Installation Type containing
    "offshore"); None = radius_km. Offshore positions are farm centroids or landfall points that
    differ more than onshore ones (UK: GEM's Moray West point is 16 km from REPD's).
    before_year: only GEM rows with a Start year before it are candidates; the others are
    dropped (Sweden: the register is complete from 2008, so only older farms are kept).
    presence_km: a candidate is matched when any source point lies within presence_km, with no
    capacity test (radius_km and the capacity rule are then unused). The points are
    points(country) where given (e.g. the register's built turbines, Latitude/Longitude), else the
    source rows.
    """
    radius_km: float = 5.0
    capacity_tolerance: float = 0.30
    max_rows: int = 6
    max_candidates: int = 12
    dated_only: bool = True
    offshore_radius_km: float | None = None
    before_year: int | None = None
    presence_km: float | None = None
    points: Callable[[str], pd.DataFrame] | None = field(default=None, compare=False)
    unbuilt_from_year: int | None = 2023


@dataclass(frozen=True)
class FleetSource:
    """A farm-list source for some countries.

    load(country) returns the source's rows for that country (any columns standardize() accepts).
    covers: the installation buckets ('onshore', 'offshore') the source lists; None means all.
    The loader must not return rows of other buckets. id_prefix: every row's GEM phase ID must
    start with it (e.g. 'MASTR:'). label: the Source value where a row has none, e.g. 'MaStR'.
    load_distributed (PV only, optional): load_distributed(country) returns the source's
    distributed PV rows, which replace the country's rows of GEM's distributed tracker.
    supplement (optional): keep the replaced GEM rows that match no source row (GemSupplement).
    history (wind only, optional): synthetic_history.SyntheticHistory. Where
    config.WIND_SYNTHETIC_HISTORY is on for the country, synthetic retired farms for the years
    before the register started are appended to the source's rows (synthetic_history.py).
    redistributable: False for a register whose terms allow use for capacities and checks but not
    redistribution of its per-farm or per-turbine data (Denmark, ENS). Its rows may feed the
    modelled series (country, zone, grid-cell aggregates), but no published per-farm output may
    be built from them: see published_rows(), published_farm_table() and published_coordinates().
    """
    name: str
    kind: str
    load: Callable[[str], pd.DataFrame]
    id_prefix: str
    label: str
    covers: frozenset[str] | None = None
    description: str = ""
    load_distributed: Callable[[str], pd.DataFrame] | None = None
    supplement: GemSupplement | None = None
    history: object | None = None  # synthetic_history.SyntheticHistory
    redistributable: bool = True


WIND_LOADERS: dict[str, FleetSource] = {}
PV_LOADERS: dict[str, FleetSource] = {}
LOADERS = {WIND: WIND_LOADERS, PV: PV_LOADERS}


def register(source: FleetSource, registry: dict[str, FleetSource] | None = None) -> FleetSource:
    """Add source to its kind's registry (or to registry, for tests)."""
    if source.name == GEM:
        raise ValueError("'GEM' is the default and cannot be registered")
    if not source.id_prefix or not source.id_prefix.endswith(":"):
        raise ValueError(f"{source.name}: id_prefix must end with ':', got {source.id_prefix!r}")
    if source.covers is not None and not set(source.covers) <= {ONSHORE, OFFSHORE}:
        raise ValueError(f"{source.name}: covers must be a subset of {{'onshore', 'offshore'}}")
    if source.kind == PV and source.covers is not None:
        raise ValueError(f"{source.name}: a PV source covers every row (covers=None)")
    if source.kind != PV and source.load_distributed is not None:
        raise ValueError(f"{source.name}: only a PV source can give distributed PV")
    if source.kind != WIND and source.history is not None:
        raise ValueError(f"{source.name}: only a wind source can add synthetic retired farms")
    if source.history is not None and source.history.id_prefix == source.id_prefix:
        raise ValueError(f"{source.name}: synthetic rows need their own id_prefix")
    target = LOADERS[source.kind] if registry is None else registry
    target[source.name] = source
    return source


def _buckets(df: pd.DataFrame, kind: str) -> np.ndarray:
    if kind == PV or "Installation Type" not in df.columns:
        return np.full(len(df), ONSHORE, dtype=object)
    return installation_bucket(df["Installation Type"])


def replace_country(
    df: pd.DataFrame, country: str, rows: pd.DataFrame, covers: frozenset[str] | None, kind: str = WIND
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(df with country's covered rows replaced by rows, the GEM rows that were dropped).

    rows must all be of country and of a covered bucket. The result has a fresh RangeIndex.
    """
    if len(rows) and not (rows["Country/Area"] == country).all():
        raise ValueError(f"source rows for {country} include other countries: "
                         f"{sorted(set(rows['Country/Area']) - {country})}")
    if covers is not None and len(rows):
        outside = ~np.isin(_buckets(rows, kind), list(covers))
        if outside.any():
            raise ValueError(f"source rows for {country}: {int(outside.sum())} rows outside the covered types {sorted(covers)}")
    in_country = (df["Country/Area"] == country).to_numpy()
    covered = np.ones(len(df), dtype=bool) if covers is None else np.isin(_buckets(df, kind), list(covers))
    drop = in_country & covered
    out = pd.concat([df[~drop], rows], ignore_index=True)
    return out, df[drop]


def _subset_sum_hit(values: np.ndarray, target: float, tol: float, max_rows: int) -> tuple[int, ...] | None:
    """Indices of a non-empty subset of at most max_rows values whose sum is within tol x target
    of target (the smallest such subset, nearest first), or None."""
    from itertools import combinations

    lo, hi = (1 - tol) * target, (1 + tol) * target
    n = len(values)
    for k in range(1, min(max_rows, n) + 1):
        for combo in combinations(range(n), k):
            s = values[list(combo)].sum()
            if lo <= s <= hi:
                return combo
    return None


def supplement_unmatched_gem(
    gem: pd.DataFrame, source_rows: pd.DataFrame, rule: GemSupplement, label: str,
    points: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(GEM rows to keep, match report for every candidate GEM row): see GemSupplement.

    gem: the GEM rows the source replaces (standardized). The kept rows get Source
    '<their Source> (not in <label>)'. The report has GEM phase ID, Project Name, Capacity (MW),
    candidate, matched ('row' / 'project' / 'presence' / None), matched source IDs and their MW.
    points: Latitude/Longitude for the presence test (rule.presence_km); default the source rows.
    """
    import wind_fleet

    lat = pd.to_numeric(gem["Latitude"], errors="coerce").to_numpy(dtype=float)
    lon = pd.to_numeric(gem["Longitude"], errors="coerce").to_numpy(dtype=float)
    mw = pd.to_numeric(gem["Capacity (MW)"], errors="coerce").to_numpy(dtype=float)
    dated = wind_fleet.ever_in_operation(gem) if rule.dated_only else np.ones(len(gem), dtype=bool)
    cand = dated & np.isfinite(lat) & np.isfinite(lon) & (mw > 0)
    if rule.before_year is not None:
        start = pd.to_numeric(gem["Start year"], errors="coerce").to_numpy(dtype=float)
        cand &= start < rule.before_year
    if rule.presence_km is not None:
        pts = source_rows if points is None else points
        p_lat = pd.to_numeric(pts["Latitude"], errors="coerce").to_numpy(dtype=float)
        p_lon = pd.to_numeric(pts["Longitude"], errors="coerce").to_numpy(dtype=float)
        ok = np.isfinite(p_lat) & np.isfinite(p_lon)
        p_lat, p_lon = p_lat[ok], p_lon[ok]
        report = []
        keep = np.zeros(len(gem), dtype=bool)
        for i in np.where(cand)[0]:
            d = haversine_km(lat[i], lon[i], p_lat, p_lon) if len(p_lat) else np.array([np.inf])
            hit = bool((d <= rule.presence_km).any())
            keep[i] = not hit
            report.append({ID_COL: gem[ID_COL].iloc[i],
                           "Project Name": gem["Project Name"].iloc[i] if "Project Name" in gem.columns else "",
                           "Capacity (MW)": mw[i], "Latitude": lat[i], "Longitude": lon[i],
                           "Start year": gem["Start year"].iloc[i], "matched": "presence" if hit else None,
                           "source IDs": None, "source MW": np.nan, "nearest km": float(d.min())})
        kept = gem[keep].copy()
        kept["Source"] = kept["Source"].fillna(GEM).astype(str) + f" (not in {label})"
        return kept, pd.DataFrame(report)
    s_lat = pd.to_numeric(source_rows["Latitude"], errors="coerce").to_numpy(dtype=float)
    s_lon = pd.to_numeric(source_rows["Longitude"], errors="coerce").to_numpy(dtype=float)
    s_mw = pd.to_numeric(source_rows["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    s_built = wind_fleet.ever_in_operation(source_rows)
    s_first, _, _ = wind_fleet.operating_period(source_rows)
    s_status = source_rows["Status"].to_numpy(dtype=object)
    s_ended_undated = np.isin(s_status, list(wind_fleet.ENDED_STATUSES)) & np.isnat(s_first)
    s_ok = np.isfinite(s_lat) & np.isfinite(s_lon) & (s_mw > 0) & ~s_ended_undated
    s_unbuilt = s_ok & ~s_built
    s_ok_built = s_ok & s_built
    g_start = pd.to_numeric(gem["Start year"], errors="coerce").to_numpy(dtype=float)
    s_id = source_rows[ID_COL].astype(str).to_numpy()
    offshore = (installation_bucket(gem["Installation Type"]) == OFFSHORE if "Installation Type" in gem.columns
                else np.zeros(len(gem), dtype=bool))
    radius = np.where(offshore & (rule.offshore_radius_km is not None),
                      rule.offshore_radius_km if rule.offshore_radius_km is not None else rule.radius_km,
                      rule.radius_km)

    def pool(i) -> np.ndarray:
        """The source rows that may match GEM row i (see the class docstring)."""
        recent = (rule.unbuilt_from_year is not None and np.isfinite(g_start[i])
                  and g_start[i] >= rule.unbuilt_from_year)
        return s_ok if recent else s_ok_built

    def near(la, lo_, r, ok):
        d = haversine_km(la, lo_, s_lat, s_lon)
        idx = np.where(ok & (d <= r))[0]
        return idx[np.argsort(d[idx])][: rule.max_candidates]

    def test(la, lo_, target, r, ok):
        idx = near(la, lo_, r, ok)
        if not len(idx):
            return None
        hit = _subset_sum_hit(s_mw[idx], target, rule.capacity_tolerance, rule.max_rows)
        return None if hit is None else idx[list(hit)]

    report = []
    keep = np.zeros(len(gem), dtype=bool)
    names = gem["Project Name"].astype(str).to_numpy() if "Project Name" in gem.columns else np.full(len(gem), "")
    for i in np.where(cand)[0]:
        ok = pool(i)
        how, hit = None, test(lat[i], lon[i], mw[i], radius[i], ok)
        if hit is not None:
            how = "row"
        else:
            same = np.where(cand & (names == names[i]))[0]
            same = same[haversine_km(lat[i], lon[i], lat[same], lon[same]) <= radius[i]]
            if len(same) > 1:
                w = mw[same]
                hit = test(np.average(lat[same], weights=w), np.average(lon[same], weights=w), w.sum(), radius[i], ok)
                how = "project" if hit is not None else None
        keep[i] = how is None
        report.append({ID_COL: gem[ID_COL].iloc[i], "Project Name": names[i], "Capacity (MW)": mw[i],
                       "Latitude": lat[i], "Longitude": lon[i], "Start year": gem["Start year"].iloc[i],
                       "matched": how,
                       "source IDs": ";".join(s_id[hit]) if hit is not None else None,
                       "source MW": float(s_mw[hit].sum()) if hit is not None else np.nan})
    kept = gem[keep].copy()
    kept["Source"] = kept["Source"].fillna(GEM).astype(str) + f" (not in {label})"
    return kept, pd.DataFrame(report)


def check_unique_ids(df: pd.DataFrame, what: str = "fleet") -> None:
    ids = df[ID_COL].astype(str)
    dup = ids[ids.duplicated()]
    if len(dup):
        raise ValueError(f"{what}: duplicated {ID_COL} {sorted(set(dup))[:10]}")


def apply_fleet_sources(
    df: pd.DataFrame,
    sources: Mapping[str, str] | None,
    kind: str = WIND,
    loaders: Mapping[str, FleetSource] | None = None,
    verbose: bool = True,
    history: Mapping[str, bool] | None = None,
    official: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Replace the GEM rows of each country in sources by its source's rows.

    df is the standardized GEM table. With no source other than GEM, df is returned unchanged
    (same object, same index). Otherwise the result has a fresh RangeIndex and unique IDs.
    history: country -> on/off for the synthetic retired farms of sources with a
    FleetSource.history (default config.WIND_SYNTHETIC_HISTORY); official: the official
    capacity table they are fitted to (default official_tables.read_wind()).
    """
    loaders = LOADERS[kind] if loaders is None else loaders
    active = {c: s for c, s in (sources or {}).items() if s != GEM}
    if not active:
        return df
    unknown = sorted({s for s in active.values() if s not in loaders})
    if unknown:
        raise ValueError(f"{kind} fleet source(s) {unknown} are not registered; known: {sorted(loaders)}")
    out = df
    for country, name in active.items():
        source = loaders[name]
        if source.kind != kind:
            raise ValueError(f"source {name} is a {source.kind} source, not {kind}")
        rows = standardize(source.load(country), kind, source=source.label, numeric=True)
        bad = ~rows[ID_COL].astype(str).str.startswith(source.id_prefix)
        if bad.any():
            raise ValueError(f"{name} rows for {country}: {int(bad.sum())} IDs without the prefix {source.id_prefix!r}")
        register_rows = rows
        synth = add_synthetic_history(rows, country, source, history, official, verbose)
        if synth is not None:
            rows = pd.concat([rows, synth], ignore_index=True)
        out, dropped = replace_country(out, country, rows, source.covers, kind)
        added = dropped.iloc[0:0]
        if source.supplement is not None and len(dropped):
            pts = source.supplement.points(country) if source.supplement.points is not None else None
            added, _ = supplement_unmatched_gem(dropped, register_rows, source.supplement, source.label, pts)
            out = pd.concat([out, added], ignore_index=True)
        if verbose:
            mw_old = pd.to_numeric(dropped["Capacity (MW)"], errors="coerce").sum()
            mw_new = pd.to_numeric(register_rows["Capacity (MW)"], errors="coerce").sum()
            kept = "all types" if source.covers is None else "+".join(sorted(source.covers))
            print(f"{kind} fleet {country}: {len(dropped)} GEM rows ({mw_old:.1f} MW, {kept}) replaced by "
                  f"{len(register_rows)} {source.label} rows ({mw_new:.1f} MW)", flush=True)
            if source.supplement is not None:
                rule = source.supplement
                mw_add = pd.to_numeric(added["Capacity (MW)"], errors="coerce").sum()
                test = (f"no {source.label} point within {rule.presence_km:g} km" if rule.presence_km is not None
                        else f"no {source.label} row within {rule.radius_km:g} km within ±{rule.capacity_tolerance:.0%}")
                if rule.before_year is not None:
                    test = f"start before {rule.before_year}, " + test
                print(f"{kind} fleet {country}: {len(added)} GEM rows ({mw_add:.1f} MW) kept as "
                      f"'not in {source.label}' (dated, {test})", flush=True)
    check_unique_ids(out, f"{kind} fleet after source replacement")
    return out


# ------------------------------------------------------------------------------------ publication

#Restricted rows (sources with redistributable=False) appear in published gridded output only at
#this resolution: their power goes to the grid cell at the centre of their PUBLISH_CELL_DEG box.
PUBLISH_CELL_DEG = 0.25
RESTRICTED_LABEL = "not redistributed"


def restricted_prefixes(loaders: Mapping[str, FleetSource] | None = None) -> tuple[str, ...]:
    """ID prefixes of the registered sources whose per-farm data may not be redistributed."""
    regs = [loaders] if loaders is not None else [WIND_LOADERS, PV_LOADERS]
    return tuple(sorted({s.id_prefix for reg in regs for s in reg.values() if not s.redistributable}))


def restricted_mask(df: pd.DataFrame, loaders: Mapping[str, FleetSource] | None = None) -> np.ndarray:
    """True for rows from a source with redistributable=False (by GEM phase ID prefix)."""
    prefixes = restricted_prefixes(loaders)
    if not prefixes or ID_COL not in df.columns or not len(df):
        return np.zeros(len(df), dtype=bool)
    return df[ID_COL].astype(str).str.startswith(prefixes).to_numpy()


def published_rows(df: pd.DataFrame, loaders: Mapping[str, FleetSource] | None = None) -> np.ndarray:
    """True for rows that a published per-farm table may show as they are."""
    return ~restricted_mask(df, loaders)


#the fewest restricted units a published cell may be built from, in any published fleet (step 8; the
#ENS terms forbid per-farm series): config.PUBLISH_MIN_RESTRICTED_SITES (before step 26
#PUBLISH_MIN_RESTRICTED_ROWS) overrides it
PUBLISH_MIN_ROWS = 3
#columns with each row's place in published gridded output (add_publish_coordinates)
PUBLISH_LAT, PUBLISH_LON = "Publish latitude", "Publish longitude"
#column with each restricted row's site (restricted_sites), set by add_publish_coordinates
PUBLISH_SITE = "Publish site"
#what the k of published_cells counts (step 26): "sites" (restricted_sites: a farm or register site
#counts once however many register rows it has) or "rows" (each register row; the rule of steps 8-25)
PUBLISH_UNITS = ("rows", "sites")
#register site keys that join farms into one site (restricted_sites): the ENS park number
SITE_KEY_COL = "MaStR Lokation"
SITE_KEY_PREFIXES = ("PARK:",)


def publish_min_rows(k: int | None = None) -> int:
    """k, else config.PUBLISH_MIN_RESTRICTED_SITES, else config.PUBLISH_MIN_RESTRICTED_ROWS, else
    PUBLISH_MIN_ROWS."""
    if k is not None:
        return int(k)
    try:
        import config
        return int(getattr(config, "PUBLISH_MIN_RESTRICTED_SITES",
                           getattr(config, "PUBLISH_MIN_RESTRICTED_ROWS", PUBLISH_MIN_ROWS)))
    except ImportError:
        return PUBLISH_MIN_ROWS


def publish_unit(unit: str | None = None) -> str:
    """unit, else config.PUBLISH_RESTRICTED_UNIT, else "rows" (the rule before step 26)."""
    if unit is None:
        try:
            import config
            unit = getattr(config, "PUBLISH_RESTRICTED_UNIT", "rows")
        except ImportError:
            unit = "rows"
    if unit not in PUBLISH_UNITS:
        raise ValueError(f"unknown publish unit {unit!r} (one of {PUBLISH_UNITS})")
    return unit


def restricted_sites(df: pd.DataFrame, loaders: Mapping[str, FleetSource] | None = None,
                     farm: pd.Series | np.ndarray | None = None) -> np.ndarray:
    """Site label per row (object array; None for unrestricted rows): restricted rows joined by farm
    (farm; default wind_farms.farm_groups for a wind table, each row alone otherwise) and by
    register site key (SITE_KEY_COL with a SITE_KEY_PREFIXES prefix), whichever joins more, so that
    one site is never counted twice where its register rows form separate farms of the model. The
    label is the site's first farm label in sorted order."""
    r = restricted_mask(df, loaders)
    out = np.full(len(df), None, dtype=object)
    if not r.any():
        return out
    if farm is None:
        if "Installation Type" in df.columns:
            import wind_farms
            farm = wind_farms.farm_groups(df)
        else:
            farm = df[ID_COL].astype(str)
    farm = np.asarray(farm, dtype=object).astype(str)
    idx = np.flatnonzero(r)
    labels = sorted(set(farm[idx]))
    pos = {f: j for j, f in enumerate(labels)}
    parent = list(range(len(labels)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    if SITE_KEY_COL in df.columns:
        key = df[SITE_KEY_COL].to_numpy(dtype=object)
        first: dict = {}
        for i in idx:
            kk = key[i]
            if isinstance(kk, str) and kk.startswith(SITE_KEY_PREFIXES):
                a = pos[farm[i]]
                if kk in first:
                    ra, rb = find(a), find(first[kk])
                    if ra != rb:
                        parent[max(ra, rb)] = min(ra, rb)
                else:
                    first[kk] = a
    for i in idx:
        out[i] = labels[find(pos[farm[i]])]
    return out


def publish_units(df: pd.DataFrame, unit: str | None = None,
                  loaders: Mapping[str, FleetSource] | None = None) -> np.ndarray | None:
    """Unit label per row for published_cells: None for "rows"; for "sites" the table's PUBLISH_SITE
    column where it has one, else restricted_sites."""
    if publish_unit(unit) == "rows":
        return None
    if PUBLISH_SITE in df.columns:
        return df[PUBLISH_SITE].to_numpy(dtype=object)
    return restricted_sites(df, loaders)


def _box_centre(v: np.ndarray, cell_deg: float) -> np.ndarray:
    return (np.floor(v / cell_deg) + 0.5) * cell_deg


@dataclass
class PublishCells:
    """Where restricted rows are written in published gridded output (published_cells).

    lat, lon: per row of the table (unrestricted rows: their own coordinates). report: one row per
    restricted row whose cell was merged into another (columns index, group, MW, from_lat, from_lon,
    to_lat, to_lon, km: the distance between the two box centres)."""
    lat: np.ndarray
    lon: np.ndarray
    report: pd.DataFrame


def published_cells(df: pd.DataFrame, cell_deg: float = PUBLISH_CELL_DEG, k: int | None = None,
                    states: list[np.ndarray] | None = None, zone_col: str | None = "Bidding zone",
                    loaders: Mapping[str, FleetSource] | None = None, units: np.ndarray | None = None,
                    start: tuple[np.ndarray, np.ndarray] | None = None) -> PublishCells:
    """Published coordinates for gridded output, with no cell built from fewer than k restricted rows.

    units (step 26): a label per row; rows with one label count once (publish_units, restricted_sites;
    None: every row counts, the rule of steps 8-25). Read "rows" below as units. start: (lat, lon)
    where the restricted rows start, e.g. the published cells of an earlier rule, which are then
    merged whole (default: the centre of their own box); the report's from_lat / from_lon are then
    the start cells.

    Restricted rows (restricted_mask) start at the centre of their cell_deg box. states: boolean
    masks over df, one per published fleet (e.g. [wind_fleet.in_fleet_2025(df)]); default one state
    with every row. Within each group of country, bidding zone (zone_col, where df has it) and
    installation bucket (onshore and offshore are separate grid variables), a cell that holds 1 to
    k-1 restricted rows of some state is merged, with all its rows, into the nearest cell of the
    group (box centre to box centre) whose merged count is 0 or at least k in every state; if no
    cell gives that, into the nearest cell, and the test is repeated. A group that cannot reach k
    (fewer than k rows in a state) is merged across the country's zones; a country and bucket
    with fewer than k restricted rows in a state raises ValueError. Unrestricted rows keep their
    own coordinates. The modelled power is not affected (it uses the rows' own coordinates)."""
    k = publish_min_rows(k)
    lat = pd.to_numeric(df["Latitude"], errors="coerce").to_numpy(dtype=float).copy()
    lon = pd.to_numeric(df["Longitude"], errors="coerce").to_numpy(dtype=float).copy()
    m = restricted_mask(df, loaders) & np.isfinite(lat) & np.isfinite(lon)
    empty = pd.DataFrame(columns=["index", "group", "MW", "from_lat", "from_lon", "to_lat", "to_lon", "km"])
    if not m.any():
        return PublishCells(lat, lon, empty)
    if states is None:
        states = [np.ones(len(df), dtype=bool)]
    S = np.column_stack([np.asarray(s, dtype=bool) for s in states])  # rows x states
    unit = None if units is None else np.asarray(units, dtype=object)
    slat, slon = lat, lon
    if start is not None:
        slat, slon = np.asarray(start[0], dtype=float), np.asarray(start[1], dtype=float)
        if not (np.isfinite(slat[m]).all() and np.isfinite(slon[m]).all()):
            raise ValueError("start coordinates missing for restricted rows")
    iy = np.floor(slat / cell_deg).astype("float")
    ix = np.floor(slon / cell_deg).astype("float")
    cell = {i: (int(iy[i]), int(ix[i])) for i in np.flatnonzero(m)}   # row -> (iy, ix) of its cell
    country = df["Country/Area"].astype(str).to_numpy() if "Country/Area" in df.columns else np.full(len(df), "")
    zone = (df[zone_col].astype(object).where(df[zone_col].notna(), "").astype(str).to_numpy()
            if zone_col and zone_col in df.columns else np.full(len(df), ""))
    bucket = _buckets(df, WIND if "Installation Type" in df.columns else PV)
    mw = pd.to_numeric(df["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy(dtype=float)

    def centre(c):
        return (c[0] + 0.5) * cell_deg, (c[1] + 0.5) * cell_deg

    def count(idx: list[int]) -> np.ndarray:
        """Units per state among these rows."""
        if unit is None:
            return S[idx].sum(axis=0)
        u = unit[idx]
        return np.array([len(set(u[S[idx, j]])) for j in range(S.shape[1])])

    def thin(n: np.ndarray) -> bool:
        return bool(((n > 0) & (n < k)).any())

    def merge_group(rows: list[int]) -> bool:
        """Merge cells of these rows (in place in cell); False if the group cannot reach k."""
        while True:
            members: dict = {}
            for i in rows:
                members.setdefault(cell[i], []).append(i)
            counts = {c: count(idx) for c, idx in members.items()}
            bad = [c for c, n in counts.items() if thin(n)]
            if not bad:
                return True
            if len(members) == 1:
                return False
            bad.sort(key=lambda c: (int(counts[c][counts[c] > 0].min()), float(mw[members[c]].sum()), c))
            d = bad[0]
            dlat, dlon = centre(d)
            others = sorted((c for c in members if c != d),
                            key=lambda c: (float(haversine_km(dlat, dlon, *centre(c))), c))
            ok = [c for c in others if not thin(count(members[c] + members[d]))]
            target = ok[0] if ok else others[0]
            for i in members[d]:
                cell[i] = target

    groups: dict = {}
    for i in cell:
        groups.setdefault((country[i], bucket[i], zone[i]), []).append(i)
    failed: dict = {}
    for (c, b, z), rows in sorted(groups.items()):
        if not merge_group(rows):
            failed.setdefault((c, b), True)
    for c, b in sorted(failed):   # across the country's zones
        rows = [i for (cc, bb, _), r in groups.items() if (cc, bb) == (c, b) for i in r]
        if not merge_group(rows):
            raise ValueError(f"{c} ({b}): fewer than {k} restricted rows in a published fleet; "
                             "they cannot be written to a published grid")
    rep = []
    for i, c in cell.items():
        new_lat, new_lon = centre(c)
        old_lat, old_lon = _box_centre(slat[i], cell_deg), _box_centre(slon[i], cell_deg)
        if (int(iy[i]), int(ix[i])) != c:
            rep.append({"index": df.index[i], "group": f"{country[i]} {zone[i]} {bucket[i]}".replace("  ", " "),
                        "MW": mw[i], "from_lat": old_lat, "from_lon": old_lon, "to_lat": new_lat,
                        "to_lon": new_lon, "km": float(haversine_km(old_lat, old_lon, new_lat, new_lon))})
        lat[i], lon[i] = new_lat, new_lon
    return PublishCells(lat, lon, pd.DataFrame(rep, columns=empty.columns) if rep else empty)


def add_publish_coordinates(df: pd.DataFrame, states: list[np.ndarray] | None = None, k: int | None = None,
                            zone_col: str | None = "Bidding zone", cell_deg: float = PUBLISH_CELL_DEG,
                            loaders: Mapping[str, FleetSource] | None = None, verbose: bool = True,
                            unit: str | None = None) -> pd.DataFrame:
    """Set PUBLISH_LAT / PUBLISH_LON (in place; published_cells) and return df. Computed once for
    the whole table, so every month and area writes a row to the same cell. unit: what k counts
    (publish_unit; config.PUBLISH_RESTRICTED_UNIT); with "sites" PUBLISH_SITE holds each restricted
    row's site, which restricted_cell_counts then counts."""
    unit = publish_unit(unit)
    units = None
    if unit == "sites":
        units = restricted_sites(df, loaders)
        df[PUBLISH_SITE] = units
    elif PUBLISH_SITE in df.columns:
        df.drop(columns=PUBLISH_SITE, inplace=True)
    pc = published_cells(df, cell_deg, k, states, zone_col, loaders, units=units)
    df[PUBLISH_LAT] = pc.lat
    df[PUBLISH_LON] = pc.lon
    if verbose and len(pc.report):
        r = pc.report
        print(f"published grid: {len(r)} restricted rows ({r['MW'].sum():.1f} MW) of "
              f"{r.groupby(['from_lat', 'from_lon']).ngroups} cells with fewer than {publish_min_rows(k)} "
              f"restricted {unit} merged into nearby cells (largest move {r['km'].max():.1f} km)", flush=True)
    return df


def restricted_cell_counts(df: pd.DataFrame, cell_y: str, cell_x: str, mask: np.ndarray | None = None,
                           loaders: Mapping[str, FleetSource] | None = None) -> pd.Series:
    """Number of restricted units (within mask) per published grid cell and installation bucket:
    sites where the table has PUBLISH_SITE (add_publish_coordinates with unit "sites"), else rows."""
    r = restricted_mask(df, loaders)
    if mask is not None:
        r = r & np.asarray(mask, dtype=bool)   # not &=: restricted_mask may return a read-only view
    if not r.any():
        return pd.Series(dtype=int)
    sub = df[r]
    b = _buckets(sub, WIND if "Installation Type" in sub.columns else PV)
    keys = [sub[cell_y].to_numpy(), sub[cell_x].to_numpy(), b]
    if PUBLISH_SITE in sub.columns:
        return pd.Series(sub[PUBLISH_SITE].astype(str).to_numpy(), index=sub.index).groupby(keys).nunique()
    return pd.Series(1, index=sub.index).groupby(keys).sum()


def published_coordinates(df: pd.DataFrame, cell_deg: float = PUBLISH_CELL_DEG,
                          loaders: Mapping[str, FleetSource] | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(lat, lon) for placing rows in published gridded output: restricted rows at the PUBLISH_LAT /
    PUBLISH_LON that add_publish_coordinates set (cells of fewer than k restricted rows merged),
    else at the centre of their cell_deg box; the others at their own coordinates. The modelled
    power is not affected (it uses the rows' own coordinates); only where it is written."""
    lat = pd.to_numeric(df["Latitude"], errors="coerce").to_numpy(dtype=float).copy()
    lon = pd.to_numeric(df["Longitude"], errors="coerce").to_numpy(dtype=float).copy()
    m = restricted_mask(df, loaders)
    if PUBLISH_LAT in df.columns and PUBLISH_LON in df.columns:
        lat[m] = pd.to_numeric(df[PUBLISH_LAT], errors="coerce").to_numpy(dtype=float)[m]
        lon[m] = pd.to_numeric(df[PUBLISH_LON], errors="coerce").to_numpy(dtype=float)[m]
        return lat, lon
    lat[m] = _box_centre(lat[m], cell_deg)
    lon[m] = _box_centre(lon[m], cell_deg)
    return lat, lon


ESTIMATE_LABEL = "CERFRES estimate"
#column of wind_regional_scaling's estimate rows (capacity missing from a farm list, placed at
#existing farms): true for a row that is not a farm
ESTIMATE_COL = "CERFRES estimate"


def estimate_mask(df: pd.DataFrame) -> np.ndarray:
    """True for CERFRES estimate rows (ESTIMATE_COL true): capacity added by a scaling method,
    not a farm, so never shown as a farm in a published per-row table."""
    if ESTIMATE_COL not in df.columns or not len(df):
        return np.zeros(len(df), dtype=bool)
    return df[ESTIMATE_COL].astype(object).where(df[ESTIMATE_COL].notna(), False).astype(bool).to_numpy()


def published_farm_table(df: pd.DataFrame, loaders: Mapping[str, FleetSource] | None = None,
                         keys: tuple[str, ...] = ("Status", "Reason")) -> pd.DataFrame:
    """df for a published per-row table: unrestricted rows as they are; restricted rows replaced
    by one row per country, source, installation bucket and keys (those of the columns that df
    has), with summed capacity and the number of rows aggregated; no names, IDs, dates or
    coordinates. CERFRES estimate rows (estimate_mask) are aggregated the same way, with Project
    "(CERFRES estimate: aggregate)", so they never appear as farms. Works on the standard farm
    table and on wind_fleet.qa_table (Country, Project)."""
    est = estimate_mask(df)
    m = restricted_mask(df, loaders) | est
    if not m.any():
        return df
    r = df[m].copy()
    r["_estimate"] = est[m]
    has_type = "Installation Type" in r.columns
    r["_bucket"] = installation_bucket(r["Installation Type"]) if has_type else ""
    group = [c for c in ("Country/Area", "Country", "Area", "Source") if c in r.columns] + ["_bucket", "_estimate"]
    group += [k for k in keys if k in r.columns and k not in group]
    for c in group:
        r[c] = r[c].astype(object).where(r[c].notna(), "")
    agg = r.groupby(group, sort=True).agg(**{"Capacity (MW)": ("Capacity (MW)", lambda s: float(
        pd.to_numeric(s, errors="coerce").sum())), "Rows aggregated": (ID_COL, "size")}).reset_index()
    name = "Project Name" if "Project Name" in df.columns else "Project"
    agg[name] = np.where(agg["_estimate"].astype(bool), f"({ESTIMATE_LABEL}: aggregate)",
                         f"({RESTRICTED_LABEL}: aggregate)")
    if ESTIMATE_COL in df.columns:
        agg[ESTIMATE_COL] = agg["_estimate"].astype(bool)
    if has_type:
        agg["Installation Type"] = np.where(agg["_bucket"] == OFFSHORE, "Offshore (aggregate)", "Onshore (aggregate)")
    agg = agg.drop(columns=["_bucket", "_estimate"])
    cols = list(df.columns) + ["Rows aggregated"]
    return pd.concat([df[~m], agg], ignore_index=True).reindex(columns=cols)


def history_switch(history: Mapping[str, bool] | None = None) -> Mapping[str, bool]:
    """country -> synthetic history on/off: history, else config.WIND_SYNTHETIC_HISTORY."""
    if history is not None:
        return history
    import config
    return getattr(config, "WIND_SYNTHETIC_HISTORY", {})


def add_synthetic_history(
    rows: pd.DataFrame, country: str, source: FleetSource, history: Mapping[str, bool] | None = None,
    official: pd.DataFrame | None = None, verbose: bool = True,
) -> pd.DataFrame | None:
    """The standardized synthetic retired farms for country's source rows (synthetic_history.py),
    or None where the source has no history or the switch is off for the country."""
    if source.history is None or not history_switch(history).get(country, False):
        return None
    import synthetic_history
    import wind_fleet

    if official is None:
        import official_tables
        official = official_tables.read_wind()
    synth, report = synthetic_history.build_history(rows, official, source.history)
    synth = standardize(synth, WIND, source=source.history.label, numeric=True)
    if verbose and len(synth):
        s = report.schedule
        print(f"wind fleet {country}: {len(synth)} synthetic retired rows ({synth['Capacity (MW)'].sum():.1f} MW, "
              f"built {int(s.pairs['build'].min())}–{s.peak_year}, removed {int(s.pairs['removal'].min())}–"
              f"{int(s.pairs['removal'].max())}; {source.history.label})", flush=True)
    return synth


def apply_distributed_sources(
    distributed: pd.DataFrame,
    sources: Mapping[str, str] | None,
    loaders: Mapping[str, FleetSource] | None = None,
    verbose: bool = True,
) -> pd.DataFrame:
    """GEM's distributed-PV table with each country's rows replaced by its PV source's
    distributed rows, where that source has load_distributed. Other countries, and countries
    whose source has none, keep GEM's rows. Without such a source, distributed is returned
    unchanged (same object)."""
    loaders = PV_LOADERS if loaders is None else loaders
    active = {c: loaders[s] for c, s in (sources or {}).items()
              if s != GEM and s in loaders and loaders[s].load_distributed is not None}
    if not active:
        return distributed
    out = distributed
    for country, source in active.items():
        rows = source.load_distributed(country).copy()
        if len(rows) and not (rows["Country/Area"] == country).all():
            raise ValueError(f"{source.name} distributed rows for {country} include other countries")
        for col in DATE_COLUMNS:
            if col in rows.columns:
                rows[col] = pd.to_datetime(rows[col], errors="coerce")
        rows["Capacity (MW)"] = pd.to_numeric(rows["Capacity (MW)"], errors="coerce")
        old = out[out["Country/Area"] == country]
        out = pd.concat([out[out["Country/Area"] != country], rows], ignore_index=True)
        if verbose:
            mw_old = pd.to_numeric(old["Capacity (MW)"], errors="coerce").sum()
            print(f"pv distributed {country}: {len(old)} GEM rows ({mw_old:.1f} MW) replaced by {len(rows)} "
                  f"{source.label} rows ({rows['Capacity (MW)'].sum():.1f} MW, all dates)", flush=True)
    return out


def _register_builtin_sources() -> None:
    """Register the loaders that ship with the repository (fleet_mastr.py, fleet_georisques.py,
    fleet_repd.py, fleet_vbk.py, fleet_ens.py, fleet_nve.py)."""
    import fleet_ens
    import fleet_georisques
    import fleet_mastr
    import fleet_nve
    import fleet_repd
    import fleet_vbk

    for mod in (fleet_mastr, fleet_georisques, fleet_repd, fleet_vbk, fleet_ens, fleet_nve):
        for source in mod.sources():
            register(source)


_register_builtin_sources()
