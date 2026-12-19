"""Germany from the Marktstammdatenregister (MaStR): wind farm phases, utility PV plants and distributed PV.

Reads the unit tables that scripts/fetch_mastr.py derives from the Gesamtdatenexport
(<config.MASTR_DIR>/<YYYY-MM-DD>/derived/; the latest snapshot with a DERIVED.json, or
config.MASTR_SNAPSHOT if set) and returns rows in the standard farm table of fleet_sources.py.
Registered there as the source "mastr" for wind and PV. Licence dl-de/by-2-0; attribution
ATTRIBUTION below.

Units (both kinds)
------------------
- Status (EinheitBetriebsstatus): "In Betrieb" -> operating; "Endgültig stillgelegt" -> final
  shutdown; "Vorübergehend stillgelegt" -> temporary shutdown; "In Planung" -> left out (never
  built).
- Start date: Inbetriebnahmedatum. Units without one are left out (reported).
- End date: DatumEndgueltigeStilllegung for final shutdowns. A final shutdown without a date is
  left out (it could not be placed in time; reported).
- Temporary shutdowns (TEMPORARY_SHUTDOWN = "end"): a unit that is temporarily shut down now
  ends the day before DatumBeginnVoruebergehendeStilllegung (status "mothballed" with an End
  date, so it counts up to then). Without a shutdown date it stays operating. A unit in operation
  with a past shutdown and a resumption date counts as operating throughout (one period per row).
  With TEMPORARY_SHUTDOWN = "operating" every temporary shutdown counts as operating.
- Capacity: Bruttoleistung (kW; PV: module peak, MWp). Units without capacity or coordinates are
  left out (reported). Coordinates outside Germany's box (with the offshore zone) that fit when
  latitude and longitude are swapped are swapped; others are left out.
- Units whose Land is set and is not Deutschland are left out.

Wind phases (wind_phases)
-------------------------
Turbines are grouped when they share: the Lokation (LokationMaStRNummer; where it is missing,
the wind park name, NameWindpark; where both are missing the unit stands alone), onshore or
offshore, the commissioning month (WIND_PHASE_PERIOD; the year before step 12), the end (date and
kind; or none), and manufacturer and type.
A group that spans more than MAX_SPAN_KM is split by k-means (k = 2, 3, ... until every part
spans at most MAX_SPAN_KM). Per phase: capacity = sum of Bruttoleistung; coordinates, hub height
and rotor diameter = capacity-weighted means; Start date = earliest commissioning date; End date
= the common end; Turbine model = "Hersteller Typenbezeichnung"; Number of turbines; Installation
Type "Onshore" or "Offshore hard mount" (from WindAnLandOderAufSee); Status "operating", "retired" (final
shutdown with a date) or "mothballed" (temporary shutdown, see above); GEM phase ID
"MASTR:<MaStR number of the phase's first unit>" (earliest commissioning date, then number).

PV (pv_plants, pv_distributed)
------------------------------
Utility PV: ground-mounted units (ArtDerSolaranlage in GROUND_MOUNTED) grouped into plants by
Lokation (where missing, the solar park name NameDesSolarparks; else the unit alone),
commissioning year (not month: PV is unchanged by step 12) and end, split above MAX_SPAN_KM like wind, and kept
where the plant has at least PV_UTILITY_THRESHOLD_MW (MWp): the smallest German phase in GEM's
solar tracker is 1.0 MW. Capacity (MW) is MWp ("MWp/dc", as GEM's German rows); Capacity (MWac)
is the net rating (Nettonennleistung: the smaller of module and inverter power; where missing,
the inverter power capped at the module power).
Distributed PV: every other unit (rooftop, balcony, small ground-mounted plants, units without
coordinates), aggregated into rows per commissioning month, end date and status, in MWp, so the
distributed total in operation on any date follows from MaStR's dates.

pandas and numpy only.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

COUNTRY = "Germany"
NAME = "mastr"
ID_PREFIX = "MASTR:"
ATTRIBUTION = ("© Bundesnetzagentur, Marktstammdatenregister (MaStR), "
               "Datenlizenz Deutschland – Namensnennung – Version 2.0")
DERIVED = "derived"
MARKER = "DERIVED.json"

MAX_SPAN_KM = 10.0
PV_UTILITY_THRESHOLD_MW = 1.0
TEMPORARY_SHUTDOWN = "end"          # or "operating"
# ArtDerSolaranlage of ground-mounted PV ("Freifläche" in older schemas). Not ground-mounted:
# Gebäudesolaranlage, Steckerfertige Solaranlage (balcony), Sonstige Solaranlage.
GROUND_MOUNTED = ("Freiflächensolaranlage", "Freifläche")

OPERATING, FINAL, TEMPORARY, PLANNED, UNKNOWN = "operating", "final", "temporary", "planned", "unknown"
# Germany including the North Sea and Baltic offshore zones.
LAT_RANGE = (47.2, 55.9)
LON_RANGE = (5.5, 15.1)
EARTH_KM = 6371.0

SOLAR_COLUMNS = [
    "EinheitMastrNummer", "NameStromerzeugungseinheit", "LokationMaStRNummer", "LokationMastrNummer",
    "EinheitBetriebsstatus", "Inbetriebnahmedatum", "DatumEndgueltigeStilllegung",
    "DatumBeginnVoruebergehendeStilllegung", "DatumWiederaufnahmeBetrieb", "Bruttoleistung", "Nettonennleistung",
    "ZugeordneteWirkleistungWechselrichter", "Laengengrad", "Breitengrad", "Lage", "ArtDerSolaranlage", "Land",
    "Bundesland", "NameDesSolarparks",
]


# ------------------------------------------------------------------------------------ snapshot

def snapshot_dir(root: str | Path | None = None, date: str | None = None) -> Path:
    """The snapshot folder to read: date if given (config.MASTR_SNAPSHOT by default), else the
    latest <root>/<YYYY-MM-DD>/ whose derived/ has a DERIVED.json. root: config.MASTR_DIR."""
    if root is None or date is None:
        import config
        root = config.MASTR_DIR if root is None else root
        date = getattr(config, "MASTR_SNAPSHOT", None) if date is None else date
    root = Path(root)
    if date:
        path = root / date
        if not (path / DERIVED / MARKER).is_file():
            raise FileNotFoundError(f"MaStR snapshot {path} has no {DERIVED}/{MARKER}; run scripts/fetch_mastr.py")
        return path
    dated = sorted(p for p in root.glob("????-??-??") if (p / DERIVED / MARKER).is_file())
    if not dated:
        raise FileNotFoundError(f"no converted MaStR snapshot under {root}; run scripts/fetch_mastr.py")
    return dated[-1]


def snapshot_meta(path: str | Path) -> dict:
    return json.loads((Path(path) / DERIVED / MARKER).read_text(encoding="utf-8"))


def source_label(path: str | Path) -> str:
    return f"MaStR {Path(path).name}"


def read_wind_units(path: str | Path) -> pd.DataFrame:
    return pd.read_parquet(Path(path) / DERIVED / "wind_units.parquet")


def read_solar_units(path: str | Path) -> pd.DataFrame:
    parts = sorted((Path(path) / DERIVED / "solar_units").glob("part-*.parquet"))
    frames = []
    for p in parts:
        import pyarrow.parquet as pq
        names = set(pq.read_schema(p).names)
        frames.append(pd.read_parquet(p, columns=[c for c in SOLAR_COLUMNS if c in names]))
    return pd.concat(frames, ignore_index=True)


# ------------------------------------------------------------------------------------ units

def _col(df: pd.DataFrame, *names: str) -> pd.Series:
    """The first of the named columns that exists (as object), else an empty column."""
    for name in names:
        if name in df.columns:
            return df[name].astype(object).where(df[name].notna(), None)
    return pd.Series(None, index=df.index, dtype=object)


def _text(s: pd.Series) -> pd.Series:
    """Stripped text as object with None for missing or empty."""
    t = s.astype("string").str.strip()
    t = t.where(t != "")
    return t.astype(object).where(t.notna(), None)


def _date(df: pd.DataFrame, name: str) -> pd.Series:
    if name not in df.columns:
        return pd.Series(pd.NaT, index=df.index, dtype="datetime64[ns]")
    return pd.to_datetime(df[name], errors="coerce")


def _num(df: pd.DataFrame, name: str) -> pd.Series:
    if name not in df.columns:
        return pd.Series(np.nan, index=df.index, dtype=float)
    return pd.to_numeric(df[name], errors="coerce").astype(float)


def status_class(values) -> np.ndarray:
    """Decoded EinheitBetriebsstatus -> operating, final, temporary, planned or unknown."""
    def one(v) -> str:
        if not isinstance(v, str):
            return UNKNOWN
        t = v.lower()
        if "endg" in t:
            return FINAL
        if "vorüber" in t or "voruebergehend" in t or "vorubergehend" in t:
            return TEMPORARY
        if "planung" in t:
            return PLANNED
        if "betrieb" in t:
            return OPERATING
        return UNKNOWN
    s = pd.Series(values, dtype=object)
    lookup = {v: one(v) for v in s.dropna().unique()}
    return s.map(lambda v: lookup.get(v, UNKNOWN) if isinstance(v, str) else UNKNOWN).to_numpy(dtype=object)


def prepare_units(raw: pd.DataFrame, temporary: str = TEMPORARY_SHUTDOWN) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(units that can be placed in the fleet, all units with a drop reason).

    Columns of the first: id, lokation, name, park, cls (status class), start, end, end_kind
    ("final", "temporary" or None), mw, lat, lon, offshore, land, bundesland, temp_mw_ignored
    (bool: a temporary shutdown counted as operating). The second has every input unit with
    reason (None where kept) and mw, cls, end_kind, for the report.
    """
    if temporary not in ("end", "operating"):
        raise ValueError(f"temporary must be 'end' or 'operating', got {temporary!r}")
    u = pd.DataFrame(index=raw.index)
    u["id"] = _text(_col(raw, "EinheitMastrNummer"))
    u["lokation"] = _text(_col(raw, "LokationMaStRNummer", "LokationMastrNummer"))
    u["name"] = _text(_col(raw, "NameStromerzeugungseinheit"))
    u["park"] = _text(_col(raw, "NameWindpark", "NameDesSolarparks"))
    u["cls"] = status_class(_col(raw, "EinheitBetriebsstatus"))
    u["start"] = _date(raw, "Inbetriebnahmedatum")
    final_date = _date(raw, "DatumEndgueltigeStilllegung")
    tmp_start = _date(raw, "DatumBeginnVoruebergehendeStilllegung")
    resume = _date(raw, "DatumWiederaufnahmeBetrieb")
    u["mw"] = _num(raw, "Bruttoleistung") / 1000.0
    lat, lon = _num(raw, "Breitengrad"), _num(raw, "Laengengrad")
    # Wind: WindAnLandOderAufSee ("Windenergie an Land" / "auf See"; Lage in older schemas).
    # PV: ArtDerSolaranlage (Freiflächensolaranlage, Gebäudesolaranlage, ...).
    lage = _text(_col(raw, "WindAnLandOderAufSee", "Lage", "ArtDerSolaranlage")).fillna("")
    u["lage"] = lage
    u["offshore"] = lage.str.lower().str.contains("see", regex=False) & ~lage.str.lower().str.contains("land", regex=False)
    u["land"] = _text(_col(raw, "Land"))
    u["bundesland"] = _text(_col(raw, "Bundesland"))

    # Coordinates: swap where only the swapped pair is inside Germany's box.
    def inside(a, b):
        return a.between(*LAT_RANGE) & b.between(*LON_RANGE)
    swap = ~inside(lat, lon) & inside(lon, lat)
    lat, lon = lat.where(~swap, lon), lon.where(~swap, lat)
    u["lat"], u["lon"] = lat, lon
    u["swapped"] = swap
    good_xy = inside(lat, lon)

    end = pd.Series(pd.NaT, index=u.index, dtype="datetime64[ns]")
    end_kind = pd.Series(None, index=u.index, dtype=object)
    is_final = u["cls"] == FINAL
    end[is_final] = final_date[is_final]
    end_kind[is_final] = FINAL
    is_temp = u["cls"] == TEMPORARY
    ends_temp = is_temp & tmp_start.notna() & (resume.isna() | (resume < tmp_start))
    u["temp_mw_ignored"] = (is_temp & ~ends_temp) | ((u["cls"] == OPERATING) & tmp_start.notna())
    if temporary == "end":
        end[ends_temp] = tmp_start[ends_temp] - pd.Timedelta(days=1)
        end_kind[ends_temp] = TEMPORARY
    else:
        u.loc[is_temp, "temp_mw_ignored"] = True
    u["end"] = end
    u["end_kind"] = end_kind

    reason = pd.Series(None, index=u.index, dtype=object)
    checks = [
        ("planned", u["cls"] == PLANNED),
        ("status unknown", u["cls"] == UNKNOWN),
        ("outside Germany (Land)", u["land"].notna() & ~u["land"].fillna("").str.contains("Deutschland", regex=False)),
        ("no commissioning date", u["start"].isna()),
        ("final shutdown without date", is_final & final_date.isna()),
        ("ended before commissioning", u["end"].notna() & (u["end"] < u["start"])),
        ("no capacity", ~(u["mw"] > 0)),
        ("no coordinates", lat.isna() | lon.isna()),
        ("coordinates outside Germany", ~good_xy),
    ]
    for label, cond in checks:
        hit = reason.isna() & cond.fillna(False).to_numpy()
        reason[hit] = label
    u["reason"] = reason
    return u[reason.isna()].copy(), u


# ------------------------------------------------------------------------------------ grouping

def _xy_km(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    lat0 = np.deg2rad(np.mean(lat))
    return np.column_stack([np.deg2rad(lon) * EARTH_KM * np.cos(lat0), np.deg2rad(lat) * EARTH_KM])


def span_km(lat, lon) -> float:
    """Largest distance between two points (km; local equirectangular)."""
    lat, lon = np.asarray(lat, float), np.asarray(lon, float)
    if len(lat) < 2:
        return 0.0
    p = _xy_km(lat, lon)
    d = np.sqrt(((p[:, None, :] - p[None, :, :]) ** 2).sum(-1))
    return float(d.max())


def _kmeans(p: np.ndarray, k: int, iters: int = 100) -> np.ndarray:
    """Lloyd's k-means with deterministic farthest-point seeds (first seed: point 0)."""
    centres = [p[0]]
    dist = ((p - p[0]) ** 2).sum(1)
    for _ in range(1, k):
        centres.append(p[int(np.argmax(dist))])
        dist = np.minimum(dist, ((p - centres[-1]) ** 2).sum(1))
    c = np.array(centres)
    labels = np.zeros(len(p), dtype=int)
    for _ in range(iters):
        new = ((p[:, None, :] - c[None, :, :]) ** 2).sum(-1).argmin(1)
        if _ and np.array_equal(new, labels):
            break
        labels = new
        for j in range(k):
            if (labels == j).any():
                c[j] = p[labels == j].mean(0)
    return labels


def split_by_distance(lat, lon, max_km: float = MAX_SPAN_KM) -> np.ndarray:
    """Cluster labels (0..k-1) so that no cluster spans more than max_km; all 0 if it fits."""
    lat, lon = np.asarray(lat, float), np.asarray(lon, float)
    n = len(lat)
    if n < 2 or span_km(lat, lon) <= max_km:
        return np.zeros(n, dtype=int)
    p = _xy_km(lat, lon)
    for k in range(2, n + 1):
        labels = _kmeans(p, k)
        if all(span_km(lat[labels == j], lon[labels == j]) <= max_km for j in np.unique(labels)):
            # Renumber in order of first appearance, so labels are stable.
            _, first = np.unique(labels, return_index=True)
            order = {old: new for new, old in enumerate(labels[np.sort(first)])}
            return np.array([order[x] for x in labels], dtype=int)
    return np.arange(n)


#commissioning period that wind turbines are grouped by (step 12): "month", so that each turbine
#counts from its own commissioning month. With "year" (v1.3.0), all turbines of a farm commissioned
#in one year formed one phase that counted from the first one's date: Global Tech I's 2015 turbines
#(70, of 80) all from 6 January 2015, although they were commissioned until July. PV plants are
#still grouped by year (split_pv).
WIND_PHASE_PERIODS = ("month", "year")


def wind_phase_period() -> str:
    """config.WIND_PHASE_PERIOD if set ("month" or "year"), else "month"."""
    try:
        import config
        period = getattr(config, "WIND_PHASE_PERIOD", "month")
    except ImportError:  # pragma: no cover
        period = "month"
    if period not in WIND_PHASE_PERIODS:
        raise ValueError(f"WIND_PHASE_PERIOD must be one of {WIND_PHASE_PERIODS}, got {period!r}")
    return period


def group_keys(units: pd.DataFrame, by_name: bool, extra: list[str], period: str = "year") -> pd.Series:
    """Group key per unit: location (Lokation, else park name if by_name, else the unit itself),
    commissioning year (period "year") or month ("month"), end date and kind, and the extra columns."""
    if period not in WIND_PHASE_PERIODS:
        raise ValueError(f"period must be one of {WIND_PHASE_PERIODS}, got {period!r}")
    loc = units["lokation"].copy()
    if by_name:
        name = units["park"].map(lambda v: "NAME:" + v.lower() if isinstance(v, str) else None)
        loc = loc.where(loc.notna(), name)
    loc = loc.where(loc.notna(), "UNIT:" + units["id"].astype(str))
    when = (units["start"].dt.strftime("%Y-%m").fillna("<NA>") if period == "month"
            else units["start"].dt.year.astype("Int64").astype(str))
    parts = [loc.astype(str),
             when,
             units["end"].dt.strftime("%Y-%m-%d").fillna("-"),
             units["end_kind"].fillna("-").astype(str)]
    parts += [units[c].fillna("").astype(str) for c in extra]
    key = parts[0]
    for p in parts[1:]:
        key = key + "|" + p
    return key


def assign_phases(units: pd.DataFrame, by_name: bool, extra: list[str], max_km: float = MAX_SPAN_KM,
                  period: str = "year") -> pd.Series:
    """Phase number per unit: group by group_keys (commissioning year or month: period), then split
    groups wider than max_km."""
    key = group_keys(units, by_name, extra, period)
    phase = pd.Series(-1, index=units.index, dtype=np.int64)
    next_id = 0
    for _, idx in key.groupby(key, sort=True).groups.items():
        idx = list(idx)
        if len(idx) == 1:
            phase[idx[0]] = next_id
            next_id += 1
            continue
        sub = units.loc[idx].sort_values(["start", "id"])
        labels = split_by_distance(sub["lat"].to_numpy(), sub["lon"].to_numpy(), max_km)
        phase[sub.index] = next_id + labels
        next_id += int(labels.max()) + 1
    return phase


def _wmean(values: pd.Series, weights: pd.Series) -> float:
    ok = values.notna() & (weights > 0)
    if not ok.any():
        return np.nan
    return float(np.average(values[ok], weights=weights[ok]))


def _mode(values: pd.Series):
    v = values.dropna()
    return v.value_counts().index[0] if len(v) else None


def _phase_status(end_kind) -> str:
    return {FINAL: "retired", TEMPORARY: "mothballed"}.get(end_kind, "operating")


# ------------------------------------------------------------------------------------ wind

def wind_units(raw: pd.DataFrame, temporary: str = TEMPORARY_SHUTDOWN) -> tuple[pd.DataFrame, pd.DataFrame]:
    """prepare_units plus maker, type, model, hub height and rotor diameter."""
    units, report = prepare_units(raw, temporary)
    maker = _text(_col(raw, "Hersteller")).reindex(units.index)
    typ = _text(_col(raw, "Typenbezeichnung")).reindex(units.index)
    units["maker"], units["type"] = maker, typ
    units["model"] = [(" ".join(x for x in (m, t) if isinstance(x, str)) or None) for m, t in zip(maker, typ)]
    units["hub"] = _num(raw, "Nabenhoehe").reindex(units.index)
    units["rotor"] = _num(raw, "Rotordurchmesser").reindex(units.index)
    return units, report


def wind_phases(raw: pd.DataFrame, label: str, temporary: str = TEMPORARY_SHUTDOWN,
                max_km: float = MAX_SPAN_KM, period: str | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(standard wind table, one row per phase; unit report from prepare_units with phase IDs).
    period: commissioning period of a phase, "month" or "year" (default wind_phase_period())."""
    units, report = wind_units(raw, temporary)
    period = wind_phase_period() if period is None else period
    units["phase"] = assign_phases(units, by_name=True, extra=["offshore", "maker", "type"], max_km=max_km,
                                   period=period)
    rows = []
    for _, g in units.sort_values(["start", "id"]).groupby("phase", sort=False):
        first = g.iloc[0]
        w = g["mw"]
        offshore = bool(first["offshore"])
        rows.append({
            "Country/Area": COUNTRY,
            "Project Name": _mode(g["park"]) or first["lokation"] or first["name"] or first["id"],
            "Phase Name": f"{int(first['start'].year)}" + (f" {first['model']}" if first["model"] else ""),
            "Capacity (MW)": float(w.sum()),
            "Status": _phase_status(first["end_kind"]),
            "Latitude": _wmean(g["lat"], w),
            "Longitude": _wmean(g["lon"], w),
            "Installation Type": "Offshore hard mount" if offshore else "Onshore",
            "GEM phase ID": ID_PREFIX + str(first["id"]),
            "Start date": g["start"].min(),
            "End date": first["end"],
            "Hub height (m)": _wmean(g["hub"], w),
            "Rotor diameter (m)": _wmean(g["rotor"], w),
            "Turbine model": first["model"],
            "Number of turbines": int(len(g)),
            "Source": label,
            "Source ID": str(first["id"]),
            "State/Province": first["bundesland"],
            "MaStR Lokation": first["lokation"],
            "MaStR units": ";".join(g["id"].astype(str)),
        })
    phases = pd.DataFrame(rows)
    report["phase_id"] = None
    if len(units):
        first_id = units.sort_values(["start", "id"]).groupby("phase")["id"].first()
        report.loc[units.index, "phase_id"] = (ID_PREFIX + units["phase"].map(first_id).astype(str)).to_numpy()
    return phases, report


# ------------------------------------------------------------------------------------ PV

def solar_units(raw: pd.DataFrame, temporary: str = TEMPORARY_SHUTDOWN) -> tuple[pd.DataFrame, pd.DataFrame]:
    """prepare_units for PV, with the AC capacity and the ground-mounted flag. Units without
    coordinates are kept here (they go to distributed PV) and flagged has_xy False."""
    units, report = prepare_units(raw, temporary)
    # Units dropped only for their coordinates stay: they are distributed PV.
    xy = report["reason"].isin(["no coordinates", "coordinates outside Germany"])
    keep = report[xy].copy()
    keep["reason"] = None
    units = pd.concat([units.assign(has_xy=True), keep.assign(has_xy=False)]).sort_index()
    report.loc[xy, "reason"] = None
    # Nettonennleistung: MaStR's net rating for PV, the smaller of module and inverter power. The
    # inverter field (ZugeordneteWirkleistungWechselrichter) is not used directly: in the
    # 2026-12-05 export it exceeds 3 x the module power for 35 838 operating units (43.5 GW),
    # apparently watts entered as kW or shared inverters. Where the net rating is missing, the
    # inverter power capped at the module power.
    net = _num(raw, "Nettonennleistung")
    inv = _num(raw, "ZugeordneteWirkleistungWechselrichter").clip(upper=_num(raw, "Bruttoleistung"))
    ac = net.where(net > 0, inv)
    units["mw_ac"] = (ac / 1000.0).reindex(units.index)
    units["ground"] = units["lage"].isin(GROUND_MOUNTED)
    return units, report


def split_pv(units: pd.DataFrame, threshold_mw: float = PV_UTILITY_THRESHOLD_MW,
             max_km: float = MAX_SPAN_KM) -> pd.Series:
    """Plant ID ("MASTR:<first unit>") of each unit in a utility plant, None for distributed.

    Ground-mounted units with coordinates are grouped into plants (Lokation, else the solar park
    name NameDesSolarparks, else the unit itself; commissioning year; end), split above max_km;
    plants of at least threshold_mw (MWp) are utility.
    """
    plant = pd.Series(None, index=units.index, dtype=object)
    cand = units[units["ground"] & units["has_xy"]].copy()
    if cand.empty:
        return plant
    cand["phase"] = assign_phases(cand, by_name=True, extra=[], max_km=max_km)
    size = cand.groupby("phase")["mw"].transform("sum")
    big = cand[size >= threshold_mw - 1e-9]
    first = big.sort_values(["start", "id"]).groupby("phase")["id"].first()
    plant[big.index] = (ID_PREFIX + big["phase"].map(first).astype(str)).to_numpy()
    return plant


def pv_plants(units: pd.DataFrame, plant: pd.Series, label: str) -> pd.DataFrame:
    """Standard PV table: one row per utility plant."""
    rows = []
    sub = units[plant.notna()].assign(plant=plant[plant.notna()])
    for pid, g in sub.sort_values(["start", "id"]).groupby("plant", sort=False):
        first = g.iloc[0]
        w = g["mw"]
        rows.append({
            "Country/Area": COUNTRY,
            "Project Name": _mode(g["park"]) or _mode(g["name"]) or first["lokation"] or first["id"],
            "Phase Name": f"{int(first['start'].year)}",
            "Capacity (MW)": float(w.sum()),
            "Capacity Rating": "MWp/dc",
            "Technology Type": "PV",
            "Status": _phase_status(first["end_kind"]),
            "Latitude": _wmean(g["lat"], w),
            "Longitude": _wmean(g["lon"], w),
            "GEM phase ID": pid,
            "Capacity (MWac)": float(g["mw_ac"].fillna(0.0).sum()),
            "Capacity (MWp)": float(w.sum()),
            "Start date": g["start"].min(),
            "End date": first["end"],
            "Source": label,
            "Source ID": pid[len(ID_PREFIX):],
            "State/Province": first["bundesland"],
            "MaStR Lokation": first["lokation"],
            "Number of units": int(len(g)),
        })
    return pd.DataFrame(rows)


def pv_distributed_rows(units: pd.DataFrame, plant: pd.Series, label: str) -> pd.DataFrame:
    """Distributed PV (every unit not in a utility plant) as rows per commissioning month, end
    date and status: Country/Area, Capacity (MW) (MWp), Capacity Rating, Capacity (MWac),
    Status, Start date (first day of the month; the earliest unit's date is kept in the month,
    so a month's units count from its first day), End date, Number of units, Source."""
    d = units[plant.isna()].copy()
    if d.empty:
        return pd.DataFrame(columns=["Country/Area", "Capacity (MW)", "Capacity Rating", "Status", "Start date",
                                     "End date", "Capacity (MWac)", "Number of units", "Source"])
    d["month"] = d["start"].dt.to_period("M").dt.to_timestamp()
    d["end_s"] = d["end"].dt.strftime("%Y-%m-%d").fillna("-")
    d["status"] = d["end_kind"].map(_phase_status)
    agg = d.groupby(["month", "end_s", "status"], sort=True).agg(
        mw=("mw", "sum"), mw_ac=("mw_ac", "sum"), n=("id", "size")).reset_index()
    return pd.DataFrame({
        "Country/Area": COUNTRY,
        "Capacity (MW)": agg["mw"],
        "Capacity Rating": "MWp/dc",
        "Status": agg["status"],
        "Start date": agg["month"],
        "End date": pd.to_datetime(agg["end_s"].replace("-", None)),
        "Capacity (MWac)": agg["mw_ac"],
        "Number of units": agg["n"],
        "Source": label,
    })


# ------------------------------------------------------------------------------------ cached loaders

@lru_cache(maxsize=2)
def _wind(path: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    return wind_phases(read_wind_units(path), source_label(path))


@lru_cache(maxsize=2)
def _pv(path: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """(utility plants, distributed rows, units with plant ID, unit report)."""
    label = source_label(path)
    units, report = solar_units(read_solar_units(path))
    plant = split_pv(units)
    units = units.assign(plant=plant)
    return pv_plants(units, plant, label), pv_distributed_rows(units, plant, label), units, report


def _check_country(country: str) -> None:
    if country != COUNTRY:
        raise ValueError(f"the MaStR source covers {COUNTRY} only, not {country}")


def load_wind(country: str) -> pd.DataFrame:
    _check_country(country)
    return _wind(str(snapshot_dir()))[0]


def load_pv(country: str) -> pd.DataFrame:
    _check_country(country)
    return _pv(str(snapshot_dir()))[0]


def load_pv_distributed(country: str) -> pd.DataFrame:
    _check_country(country)
    return _pv(str(snapshot_dir()))[1]


def wind_report(path: str | Path | None = None) -> pd.DataFrame:
    return _wind(str(snapshot_dir() if path is None else Path(path)))[1]


def pv_units(path: str | Path | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(PV units with their plant ID, unit report) of a snapshot (default: the configured one)."""
    out = _pv(str(snapshot_dir() if path is None else Path(path)))
    return out[2], out[3]


def history():
    """Synthetic retired onshore farms before MaStR (2019): the gap to Energy-Charts (from 2002;
    AGEE-Stat for 1990-2001, the years before 2000 from step 15; the fit follows the gap before its
    peak as well, pre_peak "gap"), see synthetic_history.py."""
    import synthetic_history
    return synthetic_history.SyntheticHistory(
        country=COUNTRY, area="DE", id_prefix="SYNTH_DE:", label="Synthetic: MaStR gap to Energy-Charts",
        official_sources=("Energy-Charts", "AGEE-Stat"), last_year=REGISTER_START_YEAR,
        pre_peak="gap")   # step 15: the years before the peak follow the gap (AGEE-Stat 1990-1999)


REGISTER_START_YEAR = 2019   # MaStR: every unit in operation on 31 January 2019 had to be registered


def sources():
    """The FleetSource entries for fleet_sources.register()."""
    import fleet_sources as fs
    return [
        fs.FleetSource(NAME, fs.WIND, load_wind, ID_PREFIX, "MaStR", None,
                       "Marktstammdatenregister wind units grouped into farm phases (onshore and offshore)",
                       history=history()),
        fs.FleetSource(NAME, fs.PV, load_pv, ID_PREFIX, "MaStR", None,
                       "Marktstammdatenregister ground-mounted PV plants of at least 1 MWp",
                       load_distributed=load_pv_distributed),
    ]
