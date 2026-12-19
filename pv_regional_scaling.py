"""Remove GEM's TransitionZero (TZ) solar rows and restore their capacity by scaling the open rows.

GEM's solar tracker rows that carry a TZ ID ("TZ: <n>" in Other IDs (unit/phase)) come partly or
fully from TransitionZero's Solar Asset Mapper, CC BY-NC 4.0, which the release cannot carry.
Decided by Emil on 5 December 2026: drop them, and restore the capacity by scaling the remaining
(open) rows. pandas and numpy only.

1. Drop (config.PV_DROP_TZ, default True): every PV row whose Other IDs (unit/phase) holds a TZ
   ID is removed, in every country (drop_tz). Register rows (MaStR) have no such column.
2. Scale, per country that lost TZ rows and whose PV is modelled (case_for):
   - "regional": the country has dated regional targets (Country, Region, Date, MW, Rating,
     Source; data/pv_regional_targets.csv, scripts/build_pv_targets.py): Spain (autonomous
     communities, REE and Electra) and the Netherlands (provinces, CBS). Steps 3-4 below.
     Italy (step 6) has national targets only (Region = "Italy": Energy-Charts' PV, which follows
     plants of 1 MW and more). A country with national targets and a region map (regions.py) has
     each target shared out over its regions in proportion to the region's capacity in the PV
     2025 fleet, undated operating rows included (split_national; "national, shared by region"),
     and is then scaled per region: most of Italy's GEM utility PV is undated (in the 2025 fleet
     only), so one national factor on the dated rows would put the capacity of the undated farms
     on the few dated ones (Lazio 4.6 GW of utility PV at the end of 2025 against 4.1 GWp of PV in
     all in Terna's table). Before the first target date the national level follows the dated
     rows (k0 x their capacity), as one national factor held backward would. A country with
     national targets and no region map is one region (NATIONAL).
   - "like_for_like" (decided by Emil on 5 December 2026, replacing the earlier scaling to
     official totals x sigma): every other country. One constant per country,
     m = (U_rem + U_tz) / U_rem, with U_rem the remaining (non-TZ) and U_tz the TZ utility
     capacity of the PV 2025 fleet (wind_fleet.in_pv_fleet_2025, rows with coordinates, as
     select_pv_fleet counts them), in MWac-equivalent (MWp/dc rows at MWp / 1.25, as the power
     model produces energy from them). The country's utility capacity in every month is m times
     its remaining rows in operation (like_for_like, scale_like_for_like): the 2025 utility
     capacity equals that of v1.2.0 with the TZ rows, and the timing follows the remaining rows.
     Official totals are not used, so a country's rooftop PV is never put on its farms. Where that
     capacity sits is step 5 (since step 11, m no longer multiplies the remaining farms
     themselves). A country with no remaining utility row in the 2025 fleet is only dropped.
     Timing (step 5b, decided by Emil on 5 December 2026): where few rows remain (m above
     config.PV_TZ_SHAPE_MIN_M, 2) and the country has a usable official PV series (shape: its
     PV_DISTRIBUTED_METHOD is "official_residual"; config.PV_TZ_OFFICIAL_SHAPE, on), the timing
     comes from the official total instead: the country is one region with targets
     U25 x O(t) / O(December 2025) (shape_targets; for a series that ends in 2024, O(December
     2024) stands for the share of U25 already in operation then, from the dates of the remaining
     and TZ rows together, as one aggregate number), which gives the national capacity of every
     month as in steps 3-4 (then placed by step 5). The 2025 utility capacity stays the same.
     Timing "official_shape" or "remaining_rows" is in Scaling.countries; config.PV_TZ_TIMING
     overrides it per country.
   - "dropped": the TZ rows are dropped and their MW reported.
   config.PV_TZ_SCALING (country -> "regional" / "like_for_like" / "dropped") overrides the choice.
3. Within a region (regional case), the target of each month is shared out over the remaining
   rows in operation in that month (wind_fleet.in_operation) in proportion to their capacity:
   k(region, month) = target / sum of their capacity, with each row's capacity converted to the
   target's rating (MWac <-> MWp at the model's DC/AC ratio of 1.25; "unknown" counts as MWac, as
   in functions.estimate_power_final). Targets are linear in time between their dates and taken
   at each month's last day; before the first and after the last target date k is held.
   The 2025 fleet gets its own k from the rows of the PV 2025 fleet (wind_fleet.in_pv_fleet_2025,
   which includes undated operating rows) and the December 2025 target; without a target in
   December 2025, its effective capacity is that of the as-built fleet in December 2025.
4. Fallback: where a region has target MW in a month but no remaining row in operation, the
   capacity goes to copies of the region's rows in operation in the nearest later month with rows
   (active only in those months), else to one row at the region's point (its capital, REGION_POINTS
   or regions.CAPITALS: a population proxy). These carrier rows have IDs "PVSCALE:..." and their own
   scaling keys. Steps 3-4 alone are step 6's placement: with config.PV_PLACEMENT = {} they are
   the result; otherwise step 5 places their capacity.
5. Placement on real farms (step 6b; config.PV_PLACEMENT, farm_placement.py), so that no real
   farm carries more than max_scale (3) times its own capacity (scale_country_placed). Its undated
   operating rows first get an imputed start month under the region's capacity (they become real
   as-built farms, flagged farm_placement.IMPUTED_COL); then every real row of the region gets
   k = min(capacity / W, max_scale) and the rest goes to grid carriers at the region's populated
   cells, weighted by population (WorldPop, the distributed-PV rasters; IDs "PVSCALE:grid:...";
   the region point where it has no cell; the farms' own 0.25 degree boxes where there is neither).
   placement_stats and farm_check report the split and the cap.
   - Italy (listed by name, regional targets): its targets are placed directly (step 6b).
   - Every other scaled country (the "*" entry, step 11): the capacity its own path gives, per
     region (the country where it has no region map, as for every like-for-like country) and
     month and in the PV 2025 fleet (effective_targets of steps 2-4: carriers included, rows with
     coordinates, MWac-equivalent), is placed instead of multiplying its remaining farms: regional
     (Spain, the Netherlands; grid cells take the region of the nearest farm row or region point,
     row_region_cells), like for like (m) and official shape (the per-month factors and the
     carrier copies). So every national and regional total of every month, and of the 2025
     fleet, is exactly that of steps 2-4. Undated rows that fit nowhere stay in the 2025 fleet
     with the region's 2025 factor, as steps 2-4 had them (Italy gives them factor 0). Before step
     11 the remaining farms of these countries carried up to 387 times their capacity (Estonia;
     Croatia 151, Hungary 145, the Netherlands 103, Spain 35).

How the scaling enters the pipeline: a per-row, per-month multiplier on the output of the
unchanged power model (Scaling.multiplier, Scaling.multiplier_2025), not a change of Capacity (MW).
The model is linear in capacity for a fixed mounting choice, so this equals scaling the capacity;
writing the scaled capacity into Capacity (MW) would instead flip the model's choices made from it
(single-axis tracking above 50 MW from 2019, the roof-mount temperature model below 1 MW) and would
need a different value in every month. Rows keep their GEM capacity; the factors live in
Scaling, attached to the farm table as df.attrs["pv_scaling"] (get_scaling), and each scaled row
has a key in column "PV scaling key". Consumers: weather_energy_monthly.PVCalculator (as-built and
2025 series, per-farm output), select_pv_fleet (the distributed scale from the effective 2025
capacity), scripts/fleet_totals_qa.py and scripts/build_factor_qa.py.

Per-farm outputs in scaled countries are therefore regional (or, in the like-for-like case,
national) estimates, not plant-level values; grid carriers and imputed starts are flagged as
estimates (carrier IDs "PVSCALE:", farm_placement.IMPUTED_COL).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping

import numpy as np
import pandas as pd

import regions as regions_mod

ID_COL = "GEM phase ID"
TZ_COL = "Other IDs (unit/phase)"
KEY_COL = "PV scaling key"
REGION_COL = "PV scaling region"
ATTR = "pv_scaling"
CARRIER_PREFIX = "PVSCALE:"
DC_AC_RATIO = 1.25  # functions.estimate_power_final
MWAC, MWP = "MWac", "MWp/dc"
REGIONAL, LIKE_FOR_LIKE, DROPPED, NONE = "regional", "like_for_like", "dropped", "none"
NATIONAL = "national"  # scale_country only: regional case whose targets are national (one region)
SHARED_BY_REGION = "national, shared by region"  # Scaling.countries "Target regions": split_national
CASES = (REGIONAL, LIKE_FOR_LIKE, DROPPED)
# Timing of a like-for-like country (step 5b): the remaining rows' own dates, or the official total's shape
REMAINING, SHAPE = "remaining_rows", "official_shape"
TIMINGS = (REMAINING, SHAPE)
FIRST_MONTH = pd.Period("1980-01", "M")
LAST_MONTH = pd.Period("2025-12", "M")
FLEET_MONTH = pd.Period("2025-12", "M")
TARGET_COLUMNS = ["Country", "Region", "Date", "MW", "Rating", "Source"]
TZ_RE = re.compile(r"(?:^|[\s,;])TZ\s*:")

# Region points for the fallback with no remaining row (capitals, as a population proxy; WGS84).
REGION_POINTS: dict[tuple[str, str], tuple[float, float]] = {
    ("Spain", "Andalucía"): (37.389, -5.984), ("Spain", "Aragón"): (41.649, -0.889),
    ("Spain", "Principado de Asturias"): (43.362, -5.849), ("Spain", "Baleares"): (39.570, 2.650),
    ("Spain", "Canarias"): (28.124, -15.430), ("Spain", "Cantabria"): (43.462, -3.810),
    ("Spain", "Castilla-La Mancha"): (39.863, -4.027), ("Spain", "Castilla y León"): (41.652, -4.724),
    ("Spain", "Cataluña"): (41.385, 2.173), ("Spain", "Ceuta"): (35.889, -5.319),
    ("Spain", "Comunidad Valenciana"): (39.470, -0.376), ("Spain", "Extremadura"): (38.916, -6.344),
    ("Spain", "Galicia"): (42.878, -8.544), ("Spain", "Comunidad de Madrid"): (40.417, -3.704),
    ("Spain", "Melilla"): (35.292, -2.938), ("Spain", "Región de Murcia"): (37.992, -1.131),
    ("Spain", "Navarra"): (42.812, -1.646), ("Spain", "País Vasco"): (42.846, -2.672),
    ("Spain", "La Rioja"): (42.465, -2.445),
    ("Netherlands", "Groningen"): (53.219, 6.567), ("Netherlands", "Fryslân"): (53.201, 5.799),
    ("Netherlands", "Drenthe"): (52.993, 6.564), ("Netherlands", "Overijssel"): (52.517, 6.083),
    ("Netherlands", "Flevoland"): (52.518, 5.471), ("Netherlands", "Gelderland"): (51.985, 5.899),
    ("Netherlands", "Utrecht"): (52.091, 5.122), ("Netherlands", "Noord-Holland"): (52.387, 4.646),
    ("Netherlands", "Zuid-Holland"): (52.070, 4.300), ("Netherlands", "Zeeland"): (51.499, 3.611),
    ("Netherlands", "Noord-Brabant"): (51.697, 5.304), ("Netherlands", "Limburg"): (50.851, 5.691),
}

# GEM State/Province -> CBS province (the tracker mixes Dutch, English and misspelt names).
NL_PROVINCES = {
    "GRONINGEN": "Groningen", "FRYSLAN": "Fryslân", "FRIESLAND": "Fryslân", "FRISIA": "Fryslân",
    "DRENTHE": "Drenthe", "DRENTHEPROVINCE": "Drenthe", "OVERIJSSEL": "Overijssel", "FLEVOLAND": "Flevoland",
    "GELDERLAND": "Gelderland", "UTRECHT": "Utrecht", "NOORDHOLLAND": "Noord-Holland",
    "NORTHHOLLAND": "Noord-Holland", "ZUIDHOLLAND": "Zuid-Holland", "SOUTHHOLLAND": "Zuid-Holland",
    "ZEELAND": "Zeeland", "ZEEALAND": "Zeeland", "NOORDBRABANT": "Noord-Brabant", "NORTHBRABANT": "Noord-Brabant",
    "NORTHBARBANT": "Noord-Brabant", "LIMBURG": "Limburg",
}


# ------------------------------------------------------------------------------------ helpers

def _key(text) -> str:
    import unicodedata
    if text is None or (isinstance(text, float) and np.isnan(text)):
        return ""
    t = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii").upper()
    return re.sub(r"[^A-Z0-9]", "", t)


def is_tz(df: pd.DataFrame) -> np.ndarray:
    """Rows whose Other IDs (unit/phase) holds a TransitionZero ID ('TZ: 1234').

    Without that column the table may hold only register rows (GEM phase IDs with a source prefix,
    e.g. 'MASTR:...'), which have no TZ IDs: all False. A table with GEM rows (or without IDs) and
    without the column raises ValueError (step 8): a renamed column in a GEM release would
    otherwise keep the CC BY-NC TransitionZero rows without a word."""
    if TZ_COL not in df.columns:
        if not len(df):
            return np.zeros(0, dtype=bool)
        ids = df["GEM phase ID"].astype(str) if "GEM phase ID" in df.columns else None
        if ids is not None and ids.str.match(r"^[A-Z][A-Z0-9_]*:").all():
            return np.zeros(len(df), dtype=bool)
        raise ValueError(f"is_tz: no {TZ_COL!r} column in a table with GEM rows; the TransitionZero rows "
                         "cannot be found (has GEM renamed the column?)")
    return df[TZ_COL].fillna("").astype(str).str.contains(TZ_RE).to_numpy(dtype=bool)


def drop_tz(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(df without the TZ rows, the TZ rows). Same index for the kept rows."""
    tz = is_tz(df)
    return df[~tz], df[tz]


def month_index(period: pd.Period) -> int:
    return int(np.clip((period - FIRST_MONTH).n, 0, (LAST_MONTH - FIRST_MONTH).n))


MONTHS = pd.period_range(FIRST_MONTH, LAST_MONTH, freq="M")
N_MONTHS = len(MONTHS)


def _month_bounds() -> tuple[np.ndarray, np.ndarray]:
    lo = MONTHS.start_time.to_numpy(dtype="datetime64[D]")
    hi = MONTHS.end_time.normalize().to_numpy(dtype="datetime64[D]")
    return lo, hi


def active_matrix(df: pd.DataFrame, statuses) -> np.ndarray:
    """(months x rows) bool: row in operation on some day of the month (wind_fleet.in_operation)."""
    import wind_fleet

    first, last, counted = wind_fleet.operating_period(df, statuses)
    lo, hi = _month_bounds()
    starts = ~np.isnat(first)[None, :] & (first[None, :] <= hi[:, None])
    not_ended = np.isnat(last)[None, :] | (last[None, :] >= lo[:, None])
    return counted[None, :] & starts & not_ended


def rating_factor(ratings, target_rating: str) -> np.ndarray:
    """Factor from each row's rating to target_rating (MWac or MWp/dc); unknown counts as MWac."""
    r = pd.Series(ratings, dtype=object).fillna("unknown").astype(str).to_numpy()
    is_dc = r == MWP
    if target_rating == MWP:
        return np.where(is_dc, 1.0, DC_AC_RATIO)
    return np.where(is_dc, 1.0 / DC_AC_RATIO, 1.0)


def monthly_target(targets: pd.DataFrame) -> np.ndarray:
    """Target MW of each month (MONTHS) for one region: linear in time between the target dates,
    taken on the month's last day; NaN before the first and after the last date."""
    t = targets.dropna(subset=["Date", "MW"]).sort_values("Date")
    t = t.groupby("Date", as_index=False)["MW"].last()
    if t.empty:
        return np.full(N_MONTHS, np.nan)
    x = pd.to_datetime(t["Date"]).to_numpy(dtype="datetime64[D]").astype(np.int64)
    y = t["MW"].to_numpy(dtype=float)
    _, hi = _month_bounds()
    q = hi.astype(np.int64)
    out = np.interp(q, x, y)
    out[(q < x[0]) | (q > x[-1])] = np.nan
    return out


def _hold(values: np.ndarray) -> np.ndarray:
    """NaNs filled with the nearest finite value before (else after) them; all-NaN stays NaN."""
    s = pd.Series(values)
    return s.ffill().bfill().to_numpy(dtype=float)


# ------------------------------------------------------------------------------------ regions

def assign_regions(df: pd.DataFrame, country: str, case: str) -> pd.Series:
    """Region of each row of one country: Spain's autonomous community (fleet_es.community from
    State/Province, else the province), a Dutch province (NL_PROVINCES), or the country itself
    for the like-for-like case. Rows whose name does not map take the region of the nearest mapped row
    (great-circle distance)."""
    if case != REGIONAL:
        return pd.Series(country, index=df.index, dtype=object)
    if country == "Spain":
        import fleet_es
        reg = [fleet_es.community(s, p) for s, p in zip(df.get("State/Province", pd.Series(index=df.index)),
                                                         df.get("Major area (prefecture, district)", pd.Series(index=df.index)))]
    elif country == "Netherlands":
        reg = [NL_PROVINCES.get(_key(s)) for s in df.get("State/Province", pd.Series(index=df.index))]
    elif regions_mod.has_regions(country):
        return regions_mod.assign(df, country)   # ISO 3166-2 codes (regions.py), nearest mapped row
    else:
        raise ValueError(f"no regional mapping for {country}")
    reg = pd.Series(reg, index=df.index, dtype=object)
    missing = reg.isna().to_numpy()
    if missing.any() and (~missing).any():
        import fleet_sources
        lat = pd.to_numeric(df["Latitude"], errors="coerce").to_numpy(dtype=float)
        lon = pd.to_numeric(df["Longitude"], errors="coerce").to_numpy(dtype=float)
        known = np.where(~missing & np.isfinite(lat))[0]
        for i in np.where(missing & np.isfinite(lat))[0]:
            d = fleet_sources.haversine_km(lat[i], lon[i], lat[known], lon[known])
            reg.iloc[i] = reg.iloc[known[int(np.argmin(d))]]
    return reg


def split_national(rows: pd.DataFrame, country: str, targets: pd.DataFrame, statuses) -> pd.DataFrame:
    """National targets (one country) shared out over the country's regions (assign_regions,
    regions.py): each target row is repeated per region with MW x the region's share of the
    country's PV 2025 fleet (wind_fleet.in_pv_fleet_2025, undated operating rows included; rows
    with coordinates), in the targets' rating. Regions without capacity in that fleet get none.

    Before the first target date the national level follows the dated rows, as one national factor
    held backward would (k0 x W(t), W(t) the country's rows in operation in month t, k0 = T0 / W(t0)):
    a target row is added at the end of every earlier month with rows in operation, so that regions
    without dated rows (carriers) do not start all at once on the first target date."""
    import wind_fleet
    rating = targets["Rating"].dropna().iloc[0] if "Rating" in targets.columns and targets["Rating"].notna().any() else MWAC
    reg = assign_regions(rows, country, REGIONAL)
    xy = _has_xy(rows)
    w_all = capacity(rows) * rating_factor(rows["Capacity Rating"], rating)
    in25 = wind_fleet.in_pv_fleet_2025(rows, statuses) & xy
    share = pd.Series(w_all * in25, index=rows.index).groupby(reg).sum()
    share = share[share > 0]
    if share.empty:
        return targets
    share = share / share.sum()
    t = targets.dropna(subset=["Date", "MW"]).sort_values("Date")
    if len(t):
        d0 = pd.Timestamp(t["Date"].iloc[0])
        i0 = month_index(d0.to_period("M"))
        W = (active_matrix(rows, statuses) & xy[None, :]).astype(float) @ w_all
        if W[i0] > 0 and MONTHS[i0].end_time.normalize() == d0.normalize():
            k0 = float(t["MW"].iloc[0]) / W[i0]
            back = [{"Date": MONTHS[i].end_time.normalize(), "MW": k0 * W[i]} for i in range(i0) if W[i] > 0]
            if back:
                tmpl = t.iloc[[0]]
                b = pd.DataFrame([{**tmpl.iloc[0].to_dict(), **r} for r in back])
                if "Source" in b.columns:
                    b["Source"] = b["Source"].astype(str) + " (held back with the dated rows)"
                t = pd.concat([b, t], ignore_index=True)
    parts = []
    for region, s_r in share.items():
        tr = t.copy()
        tr["Region"] = region
        tr["MW"] = tr["MW"].astype(float) * float(s_r)
        parts.append(tr)
    return pd.concat(parts, ignore_index=True)


# ------------------------------------------------------------------------------------ targets

def read_targets(path: str | Path) -> pd.DataFrame:
    """The regional target table (TARGET_COLUMNS); a missing file means no regional targets."""
    path = Path(path)
    if not path.is_file():
        return pd.DataFrame(columns=TARGET_COLUMNS)
    t = pd.read_csv(path, encoding="utf-8")
    missing = [c for c in TARGET_COLUMNS if c not in t.columns]
    if missing:
        raise ValueError(f"{path}: missing columns {missing}")
    t["Date"] = pd.to_datetime(t["Date"])
    t["MW"] = pd.to_numeric(t["MW"], errors="raise")
    return t


# ------------------------------------------------------------------------------------ scaling

@dataclass
class Scaling:
    """Per-key monthly factors. factors[key_index, month_index] for the as-built months;
    factor_2025[key_index] for the PV 2025 fleet."""
    keys: list[str] = field(default_factory=list)
    factors: np.ndarray = field(default_factory=lambda: np.zeros((0, N_MONTHS)))
    factor_2025: np.ndarray = field(default_factory=lambda: np.zeros(0))
    countries: pd.DataFrame = field(default_factory=pd.DataFrame)  # one row per country: case, sources, MW
    regions: pd.DataFrame = field(default_factory=pd.DataFrame)    # per country, region, month
    dropped: pd.DataFrame = field(default_factory=pd.DataFrame)    # the TZ rows (for aggregate reports only)
    imputed: pd.DataFrame = field(default_factory=pd.DataFrame)    # step 6b: undated rows, imputed or left out

    def _index(self, df: pd.DataFrame) -> np.ndarray:
        if KEY_COL not in df.columns or not self.keys:
            return np.full(len(df), -1)
        pos = {k: i for i, k in enumerate(self.keys)}
        return np.array([pos.get(k, -1) if isinstance(k, str) else -1 for k in df[KEY_COL]], dtype=int)

    def multiplier(self, df: pd.DataFrame, year: int, month: int) -> np.ndarray:
        """Per-row multiplier of the as-built series in a month (1 for unscaled rows)."""
        idx = self._index(df)
        out = np.ones(len(df))
        has = idx >= 0
        if has.any():
            out[has] = self.factors[idx[has], month_index(pd.Period(year=int(year), month=int(month), freq="M"))]
        return out

    def multiplier_on(self, df: pd.DataFrame, day) -> np.ndarray:
        d = pd.Timestamp(day)
        return self.multiplier(df, d.year, d.month)

    def multiplier_2025(self, df: pd.DataFrame) -> np.ndarray:
        """Per-row multiplier of the PV 2025 fleet (1 for unscaled rows)."""
        idx = self._index(df)
        out = np.ones(len(df))
        has = idx >= 0
        out[has] = self.factor_2025[idx[has]]
        return out


def get_scaling(df: pd.DataFrame) -> Scaling | None:
    s = df.attrs.get(ATTR)
    return s if isinstance(s, Scaling) else None


def multiplier(df: pd.DataFrame, year: int, month: int, scaling: Scaling | None = None) -> np.ndarray:
    s = scaling if scaling is not None else get_scaling(df)
    return np.ones(len(df)) if s is None else s.multiplier(df, year, month)


def multiplier_2025(df: pd.DataFrame, scaling: Scaling | None = None) -> np.ndarray:
    s = scaling if scaling is not None else get_scaling(df)
    return np.ones(len(df)) if s is None else s.multiplier_2025(df)


def multiplier_on(df: pd.DataFrame, day, scaling: Scaling | None = None) -> np.ndarray:
    s = scaling if scaling is not None else get_scaling(df)
    return np.ones(len(df)) if s is None else s.multiplier_on(df, day)


def capacity(df: pd.DataFrame) -> np.ndarray:
    return pd.to_numeric(df["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy(dtype=float)


def _has_xy(df: pd.DataFrame) -> np.ndarray:
    lat = pd.to_numeric(df["Latitude"], errors="coerce")
    lon = pd.to_numeric(df["Longitude"], errors="coerce")
    return (lat.notna() & lon.notna()).to_numpy()


def _carrier_rows(template: pd.DataFrame, rows: pd.DataFrame, key: str, start: pd.Period, end: pd.Period,
                  note: str) -> pd.DataFrame:
    """Copies of rows, active from the first day of start to the last day of end (open if end is
    the last month), with key and carrier IDs."""
    c = rows.copy()
    c[ID_COL] = [f"{CARRIER_PREFIX}{i}:{start}" for i in c[ID_COL].astype(str)]
    c["Source ID"] = c[ID_COL]
    c["Source"] = note
    c["Start date"] = start.start_time
    c["Start year"] = float(start.year)
    open_end = end >= LAST_MONTH
    c["End date"] = pd.NaT if open_end else end.end_time.normalize()
    c["Retired year"] = np.nan if open_end else float(end.year)
    c["Status"] = "operating" if open_end else "retired"
    if TZ_COL in c.columns:
        c[TZ_COL] = np.nan
    c[KEY_COL] = key
    return c.reindex(columns=template.columns)


def _point_row(template: pd.DataFrame, country: str, region: str, point: tuple[float, float], mw: float,
               rating: str, key: str, start: pd.Period, end: pd.Period) -> pd.DataFrame:
    row = pd.DataFrame([{c: np.nan for c in template.columns}])
    row["Country/Area"] = country
    row["Project Name"] = f"Regional PV scaling, {region}"
    row["Phase Name"] = "--"
    row["Capacity (MW)"] = float(mw)
    row["Capacity Rating"] = rating
    row["Technology Type"] = "PV"
    row["Latitude"], row["Longitude"] = point
    row[ID_COL] = f"{_key(country)}:{_key(region)}"
    row["Source"] = "Regional PV scaling carrier (region point)"
    return _carrier_rows(template, row, key, start, end, "Regional PV scaling carrier (region point)")


def scale_country(
    df: pd.DataFrame, country: str, case: str, targets: pd.DataFrame, statuses,
    point: Callable[[str], tuple[float, float] | None] | None = None,
) -> tuple[pd.DataFrame, dict]:
    """Scale one country's rows (df: its rows after the TZ drop) to targets (Region, Date, MW,
    Rating). Returns (rows with REGION_COL and KEY_COL, plus carrier rows; info) where info has
    keys, factors, factor_2025 and a per-region-month table. case REGIONAL: regions from
    assign_regions; otherwise the whole country is one region (the official-shape timing)."""
    rows = df.copy()
    rows[REGION_COL] = assign_regions(rows, country, case if case == REGIONAL else LIKE_FOR_LIKE)
    rows[KEY_COL] = pd.Series(None, index=rows.index, dtype=object)
    xy = _has_xy(rows)
    first_rating = targets["Rating"].dropna().iloc[0] if "Rating" in targets.columns and targets["Rating"].notna().any() else MWAC
    cap = capacity(rows)
    act = active_matrix(rows, statuses) & xy[None, :]
    import wind_fleet
    in25 = wind_fleet.in_pv_fleet_2025(rows, statuses) & xy
    keys, factors, f25, table, carriers = [], [], [], [], []
    regions = sorted(set(targets["Region"].dropna()) | set(rows[REGION_COL].dropna()))
    for region in regions:
        t_reg = targets[targets["Region"] == region]
        rating = t_reg["Rating"].dropna().iloc[0] if len(t_reg) and t_reg["Rating"].notna().any() else first_rating
        in_r = (rows[REGION_COL] == region).to_numpy() & xy
        w = cap * rating_factor(rows["Capacity Rating"], rating) * in_r
        W = act.astype(float) @ w
        T = monthly_target(t_reg) if len(t_reg) else np.full(N_MONTHS, np.nan)
        defined = np.isfinite(T)
        with np.errstate(divide="ignore", invalid="ignore"):
            k = np.where(defined & (W > 0), T / W, np.nan)
        k = _hold(k)
        if not np.isfinite(k).any():
            k = np.ones(N_MONTHS)
        key = f"{country}|{region}"
        W25 = float((w * in25).sum())
        T25 = T[month_index(FLEET_MONTH)]
        if np.isfinite(T25):
            k25 = T25 / W25 if W25 > 0 else 0.0
        else:
            # No target in December 2025 (k held): the 2025 fleet gets the as-built fleet's
            # effective capacity of that month, so undated rows (in the 2025 fleet only) do not
            # add capacity the official totals never had.
            k_dec = float(k[month_index(FLEET_MONTH)])
            W_dec = float(W[month_index(FLEET_MONTH)])
            k25 = k_dec * W_dec / W25 if (W25 > 0 and W_dec > 0) else k_dec
        keys.append(key)
        factors.append(k)
        f25.append(k25)
        rows.loc[in_r, KEY_COL] = key
        # Fallback: target > 0 and no remaining row in operation.
        fb = defined & (T > 0) & (W <= 0)
        fb_mw = np.where(fb, T, 0.0)
        fb_how = np.full(N_MONTHS, "", dtype=object)
        n = 0
        m = 0
        while m < N_MONTHS:
            if not fb[m]:
                m += 1
                continue
            later = np.where((np.arange(N_MONTHS) > m) & (W > 0))[0]
            nxt = int(later[0]) if len(later) else None
            end = m
            while end + 1 < N_MONTHS and fb[end + 1] and (nxt is None or end + 1 < nxt):
                end += 1
            n += 1
            ckey = f"{key}|carrier{n}"
            if nxt is not None:
                src = rows[act[nxt] & in_r]
                c = _carrier_rows(rows, src, ckey, MONTHS[m], MONTHS[end],
                                  f"Regional PV scaling carrier (copy of a {region} row of {MONTHS[nxt]})")
                how = f"rows of {MONTHS[nxt]}"
            else:
                p = point(region) if point is not None else None
                if p is None:
                    print(f"pv scaling {country}/{region}: {T[m:end + 1].max():.1f} MW with no row and no region point; "
                          f"left out", flush=True)
                    m = end + 1
                    continue
                c = _point_row(rows, country, region, p, max(float(np.nanmax(T[m:end + 1])), 1.0), rating, ckey,
                               MONTHS[m], MONTHS[end])
                how = "region point"
            cw = float((capacity(c) * rating_factor(c["Capacity Rating"], rating)).sum())
            kc = np.zeros(N_MONTHS)
            kc[m:end + 1] = T[m:end + 1] / cw
            keys.append(ckey)
            factors.append(kc)
            # The 2025 fleet: the region's own 2025 rows (undated included) carry its December 2025
            # target where it has any (k25 above); a carrier counts there only where it has none.
            f25.append(kc[month_index(FLEET_MONTH)] if end >= month_index(FLEET_MONTH) and W25 <= 0 else 0.0)
            c[REGION_COL] = region
            carriers.append(c)
            fb_how[m:end + 1] = how
            m = end + 1
        table.append(pd.DataFrame({"Country": country, "Region": region, "Month": MONTHS.astype(str), "Target (MW)": T,
                                   "Rating": rating, "Weights (MW)": W, "Factor": k, "Fallback (MW)": fb_mw,
                                   "Fallback": fb_how, "Factor 2025": k25, "Weights 2025 (MW)": W25}))
    out = pd.concat([rows] + carriers, ignore_index=True) if carriers else rows
    return out, {"keys": keys, "factors": factors, "factor_2025": f25,
                 "table": pd.concat(table, ignore_index=True) if table else pd.DataFrame()}


# ------------------------------------------------------------------------------------ placement on real farms (6b)

NOT_PLACED = "not placed"
GRID_SOURCE = "Regional PV scaling carrier (grid point, population weights)"


def _undated(rows: pd.DataFrame, statuses) -> np.ndarray:
    import wind_fleet

    first, last, counted = wind_fleet.operating_period(rows, statuses)
    return counted & np.isnat(first) & np.isnat(last)


def _region_target(targets: pd.DataFrame, region: str, first_rating: str,
                   monthly: Mapping[str, np.ndarray] | None) -> tuple[np.ndarray, str]:
    """(target MW per month, rating) of one region: monthly[region] (MWac, step 11) where given,
    else monthly_target of the region's target rows in their rating."""
    t_reg = targets[targets["Region"] == region]
    rating = t_reg["Rating"].dropna().iloc[0] if len(t_reg) and t_reg["Rating"].notna().any() else first_rating
    if monthly is not None:
        return np.asarray(monthly.get(region, np.zeros(N_MONTHS)), dtype=float), MWAC
    return (monthly_target(t_reg) if len(t_reg) else np.full(N_MONTHS, np.nan)), rating


def impute_undated(rows: pd.DataFrame, country: str, targets: pd.DataFrame, statuses,
                   region: pd.Series, monthly: Mapping[str, np.ndarray] | None = None) -> tuple[dict, pd.DataFrame]:
    """(label -> start Timestamp, report): the undated operating rows of each region (coordinates,
    capacity > 0) get the first month from which they fit, with the farms imputed before them and
    the dated rows in operation, under the region's monthly target at every later month
    (farm_placement.impute, largest first, GEM's phase hints). Months without a target are not
    allowed. monthly (step 11): region -> MWac per month instead of the target table. Report: one
    row per undated farm (Region, ID, MW in the target's rating, Hint, Imputed month, NaN where it
    did not fit)."""
    import farm_placement as fp

    xy = _has_xy(rows)
    cap = capacity(rows)
    und = _undated(rows, statuses) & xy & (cap > 0)
    starts, rec = {}, []
    if not und.any():
        return starts, pd.DataFrame(rec)
    hints = fp.start_hints(rows, und)
    act = active_matrix(rows, statuses) & xy[None, :]
    reg = region.to_numpy(dtype=object)
    first_rating = targets["Rating"].dropna().iloc[0] if targets["Rating"].notna().any() else MWAC
    for code in sorted(set(reg[und]) - {None}, key=str):
        T, rating = _region_target(targets, code, first_rating, monthly)
        w = cap * rating_factor(rows["Capacity Rating"], rating) * (reg == code) * xy
        room = T - act.astype(float) @ w
        sel = rows.index[und & (reg == code)]
        h = hints.loc[sel]
        lower = pd.Series([month_index(pd.Period(f"{int(v)}-01", "M")) if np.isfinite(v) else 0 for v in h["lower"]],
                          index=sel)
        c = pd.Series(w[und & (reg == code)], index=sel)
        start, _ = fp.impute(c, room, lower, h["pred"])
        for i in sel:
            s = int(start[i])
            if s >= 0:
                starts[i] = MONTHS[s].start_time
            rec.append({"Country": country, "Region": code, ID_COL: rows.at[i, ID_COL],
                        "Project Name": rows.at[i, "Project Name"] if "Project Name" in rows.columns else None,
                        "MW (target rating)": float(c[i]), "Rating": rating, "Hint": h.at[i, "hint"],
                        "Imputed month": str(MONTHS[s]) if s >= 0 else None})
    return starts, pd.DataFrame(rec)


def _grid_rows(template: pd.DataFrame, country: str, region: str, cells: pd.DataFrame, peak: float, rating: str,
               start: pd.Period, end: pd.Period = LAST_MONTH) -> pd.DataFrame:
    """One carrier row per grid cell of the region (cells: cell, Latitude, Longitude, weight), in
    operation from start to end (open if end is the last month), Capacity (MW) = max(1, weight x peak)."""
    out = []
    for _, c in cells.iterrows():
        row = pd.DataFrame([{col: np.nan for col in template.columns}])
        row["Country/Area"] = country
        row["Project Name"] = f"Regional PV scaling, {region} (grid point)"
        row["Phase Name"] = "--"
        row["Capacity (MW)"] = max(1.0, float(c["weight"]) * peak)
        row["Capacity Rating"] = rating
        row["Technology Type"] = "PV"
        row["Latitude"], row["Longitude"] = float(c["Latitude"]), float(c["Longitude"])
        # region codes (IT-75) as they are; names (Castilla y León, a country) as plain keys
        reg_id = region if re.fullmatch(r"[A-Za-z0-9-]+", str(region)) else _key(region)
        row[ID_COL] = f"grid:{_key(country)}:{reg_id}:{c['cell']}"
        out.append(_carrier_rows(template, row, "", start, end, GRID_SOURCE))
    return pd.concat(out, ignore_index=True) if out else template.iloc[0:0]


FARM_BOXES = "farm boxes"


def region_grid(cells: pd.DataFrame | None, region: str, point: tuple[float, float] | None,
                farms: pd.DataFrame | None = None, grid_deg: float = 0.25) -> pd.DataFrame:
    """cell, Latitude, Longitude, weight (population, sum 1) of the region's cells; the region point
    (capital) where it has none; else (step 11: a country without a population raster and without a
    point) the region's real farms' own grid_deg boxes, capacity-weighted (farms: Latitude,
    Longitude, MW; farm_placement.farm_cells; cells named "box:<cell>"); empty without all three."""
    c = cells[cells["Region"] == region] if cells is not None and len(cells) else pd.DataFrame()
    if len(c) and c["population"].sum() > 0:
        return pd.DataFrame({"cell": c["cell"].astype(str).to_numpy(), "Latitude": c["Latitude"].to_numpy(float),
                             "Longitude": c["Longitude"].to_numpy(float),
                             "weight": (c["population"] / c["population"].sum()).to_numpy(float)})
    if point is not None:
        return pd.DataFrame({"cell": ["capital"], "Latitude": [point[0]], "Longitude": [point[1]], "weight": [1.0]})
    if farms is not None and len(farms):
        import farm_placement as fp

        b = fp.farm_cells(farms["Latitude"], farms["Longitude"], farms["MW"], grid_deg)
        if len(b) and b["population"].sum() > 0:
            return pd.DataFrame({"cell": "box:" + b["cell"].astype(str).to_numpy(), "Latitude": b["Latitude"].to_numpy(float),
                                 "Longitude": b["Longitude"].to_numpy(float),
                                 "weight": (b["population"] / b["population"].sum()).to_numpy(float)})
    return pd.DataFrame(columns=["cell", "Latitude", "Longitude", "weight"])


def row_region_cells(cells: pd.DataFrame | None, rows: pd.DataFrame, country: str) -> pd.DataFrame | None:
    """cells (farm_placement.CELL_COLUMNS) with Region from the nearest anchor: the rows (with
    coordinates) and their REGION_COL, plus the country's REGION_POINTS (step 11, for countries whose
    PV regions are not regions.py codes: Spain's autonomous communities by name, Dutch provinces).
    None without cells."""
    import farm_placement as fp

    if cells is None or not len(cells):
        return None
    xy = _has_xy(rows) & rows[REGION_COL].notna().to_numpy()
    a = pd.DataFrame({"Latitude": pd.to_numeric(rows.loc[xy, "Latitude"]).to_numpy(float),
                      "Longitude": pd.to_numeric(rows.loc[xy, "Longitude"]).to_numpy(float),
                      "Region": rows.loc[xy, REGION_COL].to_numpy(dtype=object)})
    pts = [(la, lo, r) for (c, r), (la, lo) in REGION_POINTS.items() if c == country]
    if pts:
        a = pd.concat([a, pd.DataFrame(pts, columns=["Latitude", "Longitude", "Region"])], ignore_index=True)
    out = cells.reset_index(drop=True).copy()
    out["Region"] = fp.region_of_cells(out, a).to_numpy()
    return out


def scale_country_placed(
    df: pd.DataFrame, country: str, targets: pd.DataFrame, statuses, placement,
    cells: pd.DataFrame | None = None, point: Callable[[str], tuple[float, float] | None] | None = None,
    one_region: bool = False, monthly: Mapping[str, np.ndarray] | None = None,
    target_2025: Mapping[str, float] | None = None, keep_undated_2025: bool = False,
) -> tuple[pd.DataFrame, dict]:
    """scale_country (regional case) with step 6b's placement (farm_placement.py; placement: a
    farm_placement.PlacementSpec). Same targets, so the same total per region and month:

    1. Undated operating rows get an imputed start (impute_undated) where placement.impute_undated;
       those that fit nowhere keep no start and get a key with factor 0 (also in the 2025 fleet:
       their capacity is not counted).
    2. Per region and month, every real row in operation (dated and imputed) gets
       k = min(target / W, max_scale), W their capacity in the target's rating (k held before the
       first target, as in scale_country): one multiplier per region, as the cap is proportional
       to capacity.
    3. The overflow, target - k W (all of the target where no row is in operation), goes to grid
       carriers: one row per populated cell of the region (cells, farm_placement.region_cells),
       factor weight x overflow / Capacity, active from the first month with overflow (to its last
       one where the 2025 fleet has no overflow); the region point where it has no cell, the farms'
       own boxes where it has neither (region_grid). The 2025 fleet the same with the December 2025
       target.

    one_region: national targets without a region map (Region = the country).

    Step 11 (every other scaled country, apply): monthly gives each region's MWac-equivalent per
    month and target_2025 its MWac-equivalent in the PV 2025 fleet directly (effective_targets of
    the country's own scaling path), instead of the target table (which then only names the
    regions); keep_undated_2025 keeps the undated rows that fit nowhere in the 2025 fleet (with the
    region's 2025 factor, as that path had them) instead of giving them factor 0.
    """
    import farm_placement as fp
    import wind_fleet

    rows = df.copy()
    rows[REGION_COL] = assign_regions(rows, country, LIKE_FOR_LIKE if one_region else REGIONAL)
    rows[KEY_COL] = pd.Series(None, index=rows.index, dtype=object)
    imputed = pd.DataFrame()
    if placement.impute_undated:
        starts, imputed = impute_undated(rows, country, targets, statuses, rows[REGION_COL], monthly)
        rows = fp.mark_imputed(rows, starts)
    elif fp.IMPUTED_COL not in rows.columns:
        rows[fp.IMPUTED_COL] = False
    xy = _has_xy(rows)
    cap = capacity(rows)
    # undated rows that did not fit: counted nowhere (step 6b), or only in the 2025 fleet (step 11)
    left = np.zeros(len(rows), dtype=bool) if keep_undated_2025 else _undated(rows, statuses)
    act = active_matrix(rows, statuses) & xy[None, :]
    in25 = wind_fleet.in_pv_fleet_2025(rows, statuses) & xy & ~left
    first_rating = targets["Rating"].dropna().iloc[0] if targets["Rating"].notna().any() else MWAC
    keys, factors, f25, table, carriers = [], [], [], [], []
    i25 = month_index(FLEET_MONTH)
    regions = set(targets["Region"].dropna()) | set(rows[REGION_COL].dropna())
    if monthly is not None:
        regions |= set(monthly)
    for region in sorted(regions, key=str):
        T, rating = _region_target(targets, region, first_rating, monthly)
        in_r = (rows[REGION_COL] == region).to_numpy() & xy
        w = cap * rating_factor(rows["Capacity Rating"], rating) * (in_r & ~left)
        W = act.astype(float) @ w
        defined = np.isfinite(T)
        with np.errstate(divide="ignore", invalid="ignore"):
            k_raw = np.where(defined & (W > 0), T / W, np.nan)
        k_raw = _hold(k_raw)
        if not np.isfinite(k_raw).any():
            k_raw = np.ones(N_MONTHS)
        k = np.minimum(k_raw, placement.max_scale)
        overflow = np.where(defined, np.maximum(0.0, np.nan_to_num(T) - k * W), 0.0)
        key = f"{country}|{region}"
        W25 = float((w * in25).sum())
        T25 = T[i25] if target_2025 is None else float(target_2025.get(region, 0.0))
        if np.isfinite(T25):
            k25 = min(T25 / W25, placement.max_scale) if W25 > 0 else 0.0
            ov25 = max(0.0, T25 - k25 * W25)
        else:
            k_dec, W_dec = float(k[i25]), float(W[i25])
            k25 = min(k_dec * W_dec / W25, placement.max_scale) if (W25 > 0 and W_dec > 0) else min(k_dec, placement.max_scale)
            ov25 = float(overflow[i25])
        keys.append(key)
        factors.append(k)
        f25.append(k25)
        rows.loc[in_r & ~left, KEY_COL] = key
        if (in_r & left).any():
            keys.append(f"{key}|{NOT_PLACED}")
            factors.append(np.zeros(N_MONTHS))
            f25.append(0.0)
            rows.loc[in_r & left, KEY_COL] = f"{key}|{NOT_PLACED}"
        grid_mw = np.zeros(N_MONTHS)
        if (overflow > 1e-9).any() or ov25 > 1e-9:
            p = point(region) if point is not None else None
            sel = in_r & (cap > 0)
            farms = pd.DataFrame({"Latitude": pd.to_numeric(rows.loc[sel, "Latitude"]).to_numpy(float),
                                  "Longitude": pd.to_numeric(rows.loc[sel, "Longitude"]).to_numpy(float),
                                  "MW": cap[sel]})
            g = region_grid(cells, region, p, farms, placement.grid_deg)
            if len(g) and str(g["cell"].iloc[0]).startswith("box:"):
                print(f"pv placement {country}/{region}: no population cell and no region point; the overflow "
                      f"({max(overflow.max(), ov25):.1f} MW at most) goes to {len(g)} {FARM_BOXES} of its farms",
                      flush=True)
            if g.empty:
                print(f"pv placement {country}/{region}: {max(overflow.max(), ov25):.1f} MW above the farms' cap "
                      f"with no grid point; left out", flush=True)
            else:
                on = np.where(overflow > 1e-9)[0]
                start = MONTHS[int(on[0])] if len(on) else FLEET_MONTH
                # step 11: carriers without capacity in the 2025 fleet end after their last month
                # with overflow (a carrier of factor 0 would sit in the 2025 fleet and its outputs)
                end = LAST_MONTH if ov25 > 1e-9 or not len(on) else MONTHS[int(on[-1])]
                peak = max(float(overflow.max()), ov25)
                c = _grid_rows(rows, country, region, g, peak, rating, start, end)
                cw = capacity(c) * rating_factor(c["Capacity Rating"], rating)
                for j in range(len(c)):
                    ckey = f"{key}|grid{j + 1}"
                    c.loc[c.index[j], KEY_COL] = ckey
                    keys.append(ckey)
                    factors.append(g["weight"].iloc[j] * overflow / cw[j])
                    f25.append(g["weight"].iloc[j] * ov25 / cw[j])
                c[REGION_COL] = region
                carriers.append(c)
                grid_mw = overflow
        table.append(pd.DataFrame({"Country": country, "Region": region, "Month": MONTHS.astype(str), "Target (MW)": T,
                                   "Rating": rating, "Weights (MW)": W, "Factor": k, "Factor uncapped": k_raw,
                                   "Fallback (MW)": grid_mw, "Fallback": np.where(grid_mw > 1e-9, "grid points", ""),
                                   "Factor 2025": k25, "Weights 2025 (MW)": W25, "Grid 2025 (MW)": ov25,
                                   "Imputed (MW)": act.astype(float) @ (w * fp.imputed_mask(rows))}))
    out = pd.concat([rows] + carriers, ignore_index=True) if carriers else rows.reset_index(drop=True)
    out[fp.IMPUTED_COL] = fp.imputed_mask(out)
    return out, {"keys": keys, "factors": factors, "factor_2025": f25,
                 "table": pd.concat(table, ignore_index=True) if table else pd.DataFrame(), "imputed": imputed}


def effective_targets(rows: pd.DataFrame, info: dict, statuses) -> tuple[dict, dict, float]:
    """(region -> MWac-equivalent per month, region -> MWac-equivalent in the PV 2025 fleet, the
    largest multiplier of a real row or of a carrier copy at its site in a month it is in operation
    or in the 2025 fleet) of one country's scaled rows (scale_country / scale_like_for_like output:
    REGION_COL, KEY_COL, carriers included; info their keys and factors). What the power model is
    given: capacity x multiplier of the rows with coordinates in operation, as select_pv_fleet and
    pv_distributed count them. Step 11 re-places exactly these totals (apply)."""
    import wind_fleet

    keys = list(info["keys"])
    s = Scaling(keys=keys, factors=np.array(info["factors"], dtype=float).reshape(len(keys), N_MONTHS),
                factor_2025=np.array(info["factor_2025"], dtype=float))
    xy = _has_xy(rows)
    cap = capacity(rows) * rating_factor(rows["Capacity Rating"], MWAC) * xy
    idx = s._index(rows)
    has = idx >= 0
    F = np.ones((N_MONTHS, len(rows)))
    F[:, has] = s.factors[idx[has]].T
    act = active_matrix(rows, statuses) & xy[None, :]
    in25 = wind_fleet.in_pv_fleet_2025(rows, statuses) & xy
    m25 = s.multiplier_2025(rows)
    reg = rows[REGION_COL].to_numpy(dtype=object)
    lost = (cap > 0) & pd.isna(rows[REGION_COL]).to_numpy()
    if lost.any():
        raise ValueError(f"effective_targets: {int(lost.sum())} rows with coordinates and capacity have no region")
    monthly, t25 = {}, {}
    for r in sorted(set(reg[cap > 0]), key=str):
        sel = (reg == r) & (cap > 0)
        monthly[r] = (act[:, sel] * F[:, sel]) @ cap[sel]
        t25[r] = float((cap * m25)[sel & in25].sum())
    ids = rows[ID_COL].astype(str)
    grid = ids.str.startswith(CARRIER_PREFIX + "grid:").to_numpy()
    point = rows["Source"].astype(str).str.contains("region point", regex=False).to_numpy() if "Source" in rows else False
    site = (cap > 0) & ~grid & ~point          # real rows and copies of real rows
    a = np.where(act & site[None, :], F, -np.inf)
    b = np.where(in25 & site, m25, -np.inf)
    best = max(float(a.max()) if a.size else -np.inf, float(b.max()) if b.size else -np.inf)
    return monthly, t25, best if np.isfinite(best) else np.nan


STATS_COLUMNS = ["Year", "Region", "Real dated (MWac-eq)", "Real imputed (MWac-eq)", "Synthetic at farms (MWac-eq)",
                 "Carriers (MWac-eq)", "Total (MWac-eq)", "Largest multiplier", "Farm with largest multiplier"]


def placement_stats(df: pd.DataFrame, country: str, statuses, years, scaling: Scaling | None = None,
                    month: int = 12) -> pd.DataFrame:
    """Per year (the month given, December by default) and scaling region, MWac-equivalent: real
    dated rows and rows with an imputed start at their own capacity, what their multipliers add
    (Synthetic at farms; negative where k < 1), carrier rows (grid points, a capital, copies of
    later rows) with their factors, the total, and the largest multiplier of a real row in operation."""
    import farm_placement as fp
    import wind_fleet

    s = scaling if scaling is not None else get_scaling(df)
    p = df[df["Country/Area"] == country]
    if p.empty:
        return pd.DataFrame(columns=STATS_COLUMNS)
    carrier = p[ID_COL].astype(str).str.startswith(CARRIER_PREFIX).to_numpy()
    imp = fp.imputed_mask(p)
    cap = capacity(p) * rating_factor(p["Capacity Rating"], MWAC)
    reg = (p[REGION_COL] if REGION_COL in p.columns else pd.Series(country, index=p.index)).to_numpy(dtype=object)
    ids = p[ID_COL].astype(str).to_numpy()
    out = []
    for y in years:
        on = wind_fleet.in_operation(p, int(y), month, statuses) & _has_xy(p)
        m = multiplier(p, int(y), month, s)
        for code in sorted(set(reg[on]) - {None}, key=str):
            r = on & (reg == code)
            real = r & ~carrier
            mm = np.where(real & (cap > 0), m, -np.inf)
            best = int(np.argmax(mm)) if np.isfinite(mm).any() else -1
            out.append({"Year": int(y), "Region": code,
                        "Real dated (MWac-eq)": float(cap[real & ~imp].sum()),
                        "Real imputed (MWac-eq)": float(cap[real & imp].sum()),
                        "Synthetic at farms (MWac-eq)": float((cap * (m - 1.0))[real].sum()),
                        "Carriers (MWac-eq)": float((cap * m)[r & carrier].sum()),
                        "Total (MWac-eq)": float((cap * m)[r].sum()),
                        "Largest multiplier": float(m[best]) if best >= 0 else np.nan,
                        "Farm with largest multiplier": ids[best] if best >= 0 else ""})
    return pd.DataFrame(out, columns=STATS_COLUMNS)


CHECK_COLUMNS = ["Region", ID_COL, "Project Name", "Capacity (MW)", "Capacity Rating", "Imputed", "Start date",
                 "Largest multiplier", "Month of largest", "Multiplier 2025 fleet", "Cap", "Within cap", "Note"]


def farm_check(df: pd.DataFrame, country: str, statuses, max_scale: float, scaling: Scaling | None = None) -> pd.DataFrame:
    """One row per real (non-carrier) row of country with a scaling key: its largest multiplier
    over the months it is in operation and in the 2025 fleet, and whether it is within max_scale."""
    import farm_placement as fp
    import wind_fleet

    s = scaling if scaling is not None else get_scaling(df)
    p = df[(df["Country/Area"] == country) & ~df[ID_COL].astype(str).str.startswith(CARRIER_PREFIX)]
    if p.empty or s is None:
        return pd.DataFrame(columns=CHECK_COLUMNS)
    idx = s._index(p)
    has = idx >= 0
    p, idx = p[has], idx[has]
    act = active_matrix(p, statuses)
    F = s.factors[idx, :].T                      # months x rows
    Fm = np.where(act, F, -np.inf)
    j = np.argmax(Fm, axis=0)
    best = Fm[j, np.arange(len(p))]
    f25 = np.where(wind_fleet.in_pv_fleet_2025(p, statuses), s.factor_2025[idx], np.nan)
    out = pd.DataFrame({"Region": p[REGION_COL].to_numpy() if REGION_COL in p.columns else country,
                        ID_COL: p[ID_COL].to_numpy(),
                        "Project Name": p["Project Name"].to_numpy() if "Project Name" in p.columns else None,
                        "Capacity (MW)": capacity(p), "Capacity Rating": p["Capacity Rating"].to_numpy(),
                        "Imputed": fp.imputed_mask(p), "Start date": p["Start date"].to_numpy(),
                        "Largest multiplier": np.where(np.isfinite(best), best, np.nan),
                        "Month of largest": np.where(np.isfinite(best), MONTHS[j].astype(str), ""),
                        "Multiplier 2025 fleet": f25, "Cap": max_scale})
    worst = np.fmax(out["Largest multiplier"].to_numpy(float), out["Multiplier 2025 fleet"].to_numpy(float))
    out["Within cap"] = ~(worst > max_scale + 1e-9)
    left = p[KEY_COL].astype(str).str.endswith(NOT_PLACED).to_numpy()
    out["Note"] = np.where(left, "undated, not placed (factor 0)", np.where(out["Within cap"], "", "above the cap"))
    return out[CHECK_COLUMNS]


def case_for(country: str, targets: pd.DataFrame, override: Mapping[str, str] | None = None) -> str:
    """regional (the country has regional targets), else like_for_like; override wins."""
    if override and country in override:
        case = override[country]
        if case not in CASES:
            raise ValueError(f"config.PV_TZ_SCALING[{country!r}] = {case!r}: use one of {CASES}")
        return case
    if (targets["Country"] == country).any():
        return REGIONAL
    return LIKE_FOR_LIKE


# ------------------------------------------------------------------------------------ like for like

def utility_2025(df: pd.DataFrame, statuses) -> tuple[float, float]:
    """(MWac-equivalent, raw MW) of the rows in the PV 2025 fleet with coordinates, as
    select_pv_fleet counts them (wind_fleet.in_pv_fleet_2025; MWp/dc at MWp / 1.25)."""
    import wind_fleet

    if len(df) == 0:
        return 0.0, 0.0
    in25 = wind_fleet.in_pv_fleet_2025(df, statuses) & _has_xy(df)
    cap = capacity(df)
    return (float((cap * rating_factor(df["Capacity Rating"], MWAC))[in25].sum()), float(cap[in25].sum()))


def like_for_like(rows: pd.DataFrame, tz_rows: pd.DataFrame, statuses) -> dict:
    """m = (U_rem + U_tz) / U_rem in MWac-equivalent over the PV 2025 fleet (NaN if U_rem = 0),
    with the numbers behind it. tz_rows enter only as this aggregate."""
    rem_ac, rem_raw = utility_2025(rows, statuses)
    tz_ac, tz_raw = utility_2025(tz_rows, statuses)
    m = (rem_ac + tz_ac) / rem_ac if rem_ac > 0 else np.nan
    return {"m": m, "Remaining MWac-eq, 2025 fleet": rem_ac, "TZ MWac-eq, 2025 fleet": tz_ac,
            "Remaining raw MW, 2025 fleet (xy)": rem_raw, "TZ raw MW, 2025 fleet (xy)": tz_raw,
            "Utility MWac-eq before": rem_ac + tz_ac, "Utility MWac-eq after": m * rem_ac if rem_ac > 0 else 0.0,
            "Utility raw MW before": rem_raw + tz_raw, "Utility raw MW after": m * rem_raw if rem_ac > 0 else 0.0}


def scale_like_for_like(rows: pd.DataFrame, country: str, m: float, statuses) -> tuple[pd.DataFrame, dict]:
    """One key for all of the country's remaining rows, factor m in every month and in the 2025
    fleet; a per-month table in the layout of scale_country's (MWac-equivalent)."""
    out = rows.copy()
    out[REGION_COL] = country
    key = f"{country}|{country}"
    out[KEY_COL] = key
    xy = _has_xy(out)
    w = capacity(out) * rating_factor(out["Capacity Rating"], MWAC) * xy
    W = active_matrix(out, statuses).astype(float) @ w
    import wind_fleet
    W25 = float((w * wind_fleet.in_pv_fleet_2025(out, statuses)).sum())
    table = pd.DataFrame({"Country": country, "Region": country, "Month": MONTHS.astype(str), "Target (MW)": m * W,
                          "Rating": MWAC, "Weights (MW)": W, "Factor": m, "Fallback (MW)": 0.0, "Fallback": "",
                          "Factor 2025": m, "Weights 2025 (MW)": W25})
    return out, {"keys": [key], "factors": [np.full(N_MONTHS, float(m))], "factor_2025": [float(m)], "table": table}


def active_share(rows: pd.DataFrame, statuses, date) -> float:
    """Share of the MWac-equivalent of rows in the PV 2025 fleet (with coordinates) that is in
    operation in the month of date, against December 2025; 1.0 when there is no such row."""
    import wind_fleet

    if len(rows) == 0:
        return 1.0
    w = (np.asarray(capacity(rows), dtype=float) * rating_factor(rows["Capacity Rating"], MWAC) * _has_xy(rows)
         * np.asarray(wind_fleet.in_pv_fleet_2025(rows, statuses), dtype=bool))
    act = active_matrix(rows, statuses).astype(float)
    i_ref = MONTHS.get_loc(FLEET_MONTH)
    at_ref = float(act[i_ref] @ w)
    if at_ref <= 0:
        return 1.0
    i = MONTHS.get_loc(pd.Period(pd.Timestamp(date), "M"))
    return min(1.0, float(act[i] @ w) / at_ref)


def shape_targets(country: str, level_ac: float, official: pd.DataFrame, last_share: float = 1.0) -> pd.DataFrame:
    """Targets (TARGET_COLUMNS, MWac) for the official-shape timing of a like-for-like country:
    level_ac x O(y) / O(December 2025) at each official year end (official: Date, MW, as
    pv_distributed.official_year_ends), plus December 2025 = level_ac.

    Where the official series ends before December 2025 (Croatia, Cyprus, Serbia and Slovakia
    end in 2024), its last value stands for last_share x level_ac: the share of the 2025 utility
    level already in operation at that date (apply: active_share of the country's remaining and TZ
    rows together, one aggregate number as for m). The 2025 builds
    then come in on their own dates instead of a year early. last_share = 1 pins the level to the
    last official year end."""
    o = official.dropna(subset=["Date", "MW"]).sort_values("Date")
    o = o[pd.to_datetime(o["Date"]) <= FLEET_MONTH.end_time.normalize()]
    if o.empty:
        return pd.DataFrame(columns=TARGET_COLUMNS)
    ref_date = FLEET_MONTH.end_time.normalize()
    at_ref = o[pd.to_datetime(o["Date"]) == ref_date]
    o_ref = float(at_ref["MW"].iloc[-1]) if len(at_ref) else float(o["MW"].iloc[-1])
    if o_ref <= 0:
        return pd.DataFrame(columns=TARGET_COLUMNS)
    share = 1.0 if len(at_ref) else float(np.clip(last_share, 0.0, 1.0))
    t = pd.DataFrame({"Country": country, "Region": country, "Date": pd.to_datetime(o["Date"]).to_numpy(),
                      "MW": share * level_ac * o["MW"].to_numpy(dtype=float) / o_ref, "Rating": MWAC,
                      "Source": "official-shape timing: 2025 utility level x official total / official Dec 2025"})
    if not len(at_ref):
        t = pd.concat([t, pd.DataFrame([{"Country": country, "Region": country, "Date": ref_date, "MW": level_ac,
                                         "Rating": MWAC, "Source": t["Source"].iloc[0]}])], ignore_index=True)
    return t


def timing_for(country: str, m: float, shape: Mapping[str, pd.DataFrame] | None, shape_min_m: float,
               timing: Mapping[str, str] | None = None) -> str:
    """REMAINING or SHAPE for a like-for-like country: SHAPE where m > shape_min_m and an official
    series is given (shape); timing (config.PV_TZ_TIMING) overrides."""
    if timing and country in timing:
        t = timing[country]
        if t not in TIMINGS:
            raise ValueError(f"config.PV_TZ_TIMING[{country!r}] = {t!r}: use one of {TIMINGS}")
        if t == SHAPE and not (shape and country in shape):
            raise ValueError(f"config.PV_TZ_TIMING[{country!r}] = {SHAPE!r} but no official series is given")
        return t
    if shape and country in shape and np.isfinite(m) and m > shape_min_m:
        return SHAPE
    return REMAINING


def _cells_for(cells, country: str, spec) -> pd.DataFrame | None:
    """The country's population cells: cells(country, spec.grid_deg) where cells is callable
    (weather_energy_monthly.population_cells, read on first use), else cells[country]; None if none."""
    if cells is None:
        return None
    c = cells(country, spec.grid_deg) if callable(cells) else cells.get(country)
    return c if c is not None and len(c) else None


def apply(
    df: pd.DataFrame,
    targets: pd.DataFrame,
    statuses_of: Callable[[str], tuple],
    override: Mapping[str, str] | None = None,
    verbose: bool = True,
    shape: Mapping[str, pd.DataFrame] | None = None,
    shape_min_m: float = 2.0,
    timing: Mapping[str, str] | None = None,
    placement: Mapping[str, Mapping] | None = None,
    cells: Mapping[str, pd.DataFrame] | None = None,
    hold: Callable[[pd.DataFrame], np.ndarray] | None = None,
) -> pd.DataFrame:
    """Drop the TZ rows of every country and scale each country that lost some (module docstring).
    hold(rows) (step 14): a mask of a country's remaining rows that stay out of the scaling: kept
    as they are with multiplier 1 and in none of its sums (the solar-thermal rows under the CSP
    model, pv_distributed.csp_mask: the PV targets hold no solar thermal).
    Returns a new table (fresh index) with KEY_COL and REGION_COL and the Scaling in
    attrs['pv_scaling']. statuses_of(country): the PV statuses that count (empty: PV not
    modelled, so the country is only dropped).

    shape (step 5b): country -> official year-end PV totals (Date, MW). A like-for-like country
    with m > shape_min_m and a shape keeps its 2025 utility level (m on the 2025 fleet) but takes
    its timing from the official total: utility(t) = level x O(t) / O(Dec 2025), as a per-month
    multiplier on the remaining rows (scale_country with the country as one region; where no
    remaining row is in operation, copies of the earliest later rows). timing overrides the choice
    per country (REMAINING or SHAPE).

    placement (step 6b, config.PV_PLACEMENT): country -> farm_placement entry, "*" for every
    other country (farm_placement.ALL, step 11). A regional country listed by name is scaled by
    scale_country_placed on its targets; every other country it covers is scaled as above and the
    capacity that gives, per region and month and in the 2025 fleet (effective_targets), is placed
    by scale_country_placed (undated farms first, the cap per farm, grid points). cells: country ->
    farm_placement.CELL_COLUMNS, or a callable (country, grid_deg) read on first use. Imputed rows
    are reported in Scaling.imputed; Scaling.countries has "Placement" and, for step 11, "Largest
    multiplier before placement"."""
    import farm_placement as fp
    import wind_fleet

    kept, dropped = drop_tz(df)
    imputed_parts = []
    parts = [kept[~kept["Country/Area"].isin(set(dropped["Country/Area"]))]]
    keys, factors, f25, tables, info_rows = [], [], [], [], []
    for country in sorted(set(dropped["Country/Area"])):
        rows = kept[kept["Country/Area"] == country]
        held = np.zeros(len(rows), dtype=bool) if hold is None else np.asarray(hold(rows), dtype=bool)
        if held.any():
            parts.append(rows[held])
            if verbose:
                print(f"pv TZ {country}: {int(held.sum())} rows ({capacity(rows[held]).sum():.1f} MW) kept out of "
                      "the scaling (multiplier 1)", flush=True)
            rows = rows[~held]
        drop_c = dropped[dropped["Country/Area"] == country]
        statuses = tuple(statuses_of(country))
        mw = capacity(drop_c)
        d25 = wind_fleet.in_pv_fleet_2025(drop_c, statuses) if statuses else np.zeros(len(drop_c), bool)
        rec = {"Country": country, "TZ rows": len(drop_c), "TZ MW": float(mw.sum()),
               "Rows kept out of the scaling": int(held.sum()),
               "TZ rows, 2025 fleet": int(d25.sum()), "TZ MW, 2025 fleet": float(mw[d25].sum()),
               "Remaining rows": len(rows), "Remaining MW, 2025 fleet": float(
                   capacity(rows)[wind_fleet.in_pv_fleet_2025(rows, statuses)].sum()) if statuses else 0.0}
        case = case_for(country, targets, override) if statuses else NONE
        point_of = lambda r, c=country: REGION_POINTS.get((c, r), regions_mod.CAPITALS.get(r))
        one_region = False
        if case == LIKE_FOR_LIKE:
            rec.update(like_for_like(rows, drop_c, statuses))
            if not np.isfinite(rec["m"]):
                case = DROPPED
                rec["Note"] = "no remaining utility row in the 2025 fleet: TZ capacity not restored"
        rec["Case"] = case
        out = None
        if case == REGIONAL:
            t = targets[targets["Country"] == country]
            rec["Target sources"] = "; ".join(sorted(set(t["Source"].astype(str))))
            # National targets only (Region = the country, e.g. Italy's plants of 1 MW and more):
            # shared by region where the country has a region map, else one region.
            national = set(t["Region"].astype(str)) == {country}
            shared = national and regions_mod.has_regions(country)
            if shared:
                t = split_national(rows, country, t, statuses)
            rec["Target regions"] = (SHARED_BY_REGION if shared else "national") if national else "regional"
            # its own PV_PLACEMENT entry: the targets are placed directly (step 6b, Italy); the
            # "*" entry re-places the capacity of step 6's scaling below (step 11)
            pspec = fp.spec_from_config(country, (placement or {}).get(country), "PV_PLACEMENT")
            if pspec is not None:
                one = national and not shared
                cells_c = _cells_for(cells, country, pspec)
                if cells_c is not None and one:
                    cells_c = cells_c.assign(Region=country)
                elif cells_c is not None and regions_mod.has_regions(country):
                    cells_c = fp.region_cells(cells_c, rows, country)
                else:
                    cells_c = None
                out, inf = scale_country_placed(rows, country, t, statuses, pspec, cells_c, point_of,
                                                one_region=one)
                rec["Placement"] = f"6b: undated first, max scale {pspec.max_scale:g}, grid points"
                if len(inf["imputed"]):
                    ok = inf["imputed"]["Imputed month"].notna()
                    rec["Undated rows imputed"] = int(ok.sum())
                    rec["Undated rows left out"] = int((~ok).sum())
                    imputed_parts.append(inf["imputed"])
            else:
                out, inf = scale_country(rows, country, NATIONAL if national and not shared else case, t, statuses,
                                         point_of)
                one_region = national and not shared
            rec["Fallback MW-months"] = float(inf["table"]["Fallback (MW)"].sum())
        elif case == LIKE_FOR_LIKE:
            rec["Timing"] = timing_for(country, rec["m"], shape, shape_min_m, timing)
            t_shape = None
            if rec["Timing"] == SHAPE:
                o_last = pd.to_datetime(shape[country].dropna(subset=["Date", "MW"])["Date"]).max()
                # the share from the whole GEM utility fleet (remaining + TZ rows, as one aggregate
                # number, like m): the remaining rows alone are what the shape timing distrusts
                # (Serbia's 27 MW are all dated 2025: share 0, against 0.70 for the whole fleet)
                share = (active_share(pd.concat([rows, drop_c]), statuses, o_last)
                         if pd.notna(o_last) and pd.Period(o_last, "M") < FLEET_MONTH else 1.0)
                rec["Share of 2025 level at last official date"] = share
                t_shape = shape_targets(country, rec["Utility MWac-eq before"], shape[country], share)
            if t_shape is not None and len(t_shape):
                out, inf = scale_country(rows, country, SHAPE, t_shape, statuses)
                rec["Fallback MW-months"] = float(inf["table"]["Fallback (MW)"].sum())
                rec["Target sources"] = "official-shape timing (" + ", ".join(
                    f"{int(pd.Timestamp(d).year)}" for d in shape[country]["Date"].iloc[[0, -1]]) + ")"
            else:
                rec["Timing"] = REMAINING
                out, inf = scale_like_for_like(rows, country, rec["m"], statuses)
                rec["Fallback MW-months"] = 0.0
            one_region = True
        replace_spec = fp.spec_from_config(country, fp.entry_for(placement, country), "PV_PLACEMENT")
        if out is not None and replace_spec is not None and not rec.get("Placement"):
            # Step 11: the capacity of this path, region by region and month by month (and in the
            # PV 2025 fleet), placed as in step 6b: undated farms first, the cap per farm, grid points.
            monthly, t25, before = effective_targets(out, inf, statuses)
            names = pd.DataFrame({"Country": country, "Region": sorted(monthly, key=str), "Date": pd.NaT,
                                  "MW": np.nan, "Rating": MWAC, "Source": "step 11: the path's own capacity"})
            if one_region:
                cells_c = _cells_for(cells, country, replace_spec)
                cells_c = cells_c.assign(Region=country) if cells_c is not None else None
            else:
                cells_c = row_region_cells(_cells_for(cells, country, replace_spec), out[~out[ID_COL].astype(str)
                                           .str.startswith(CARRIER_PREFIX)], country)
            out, inf = scale_country_placed(rows, country, names[TARGET_COLUMNS], statuses, replace_spec, cells_c,
                                            point_of, one_region=one_region, monthly=monthly, target_2025=t25,
                                            keep_undated_2025=True)
            rec["Placement"] = (f"step 11: the {case} path's capacity re-placed (undated first, max scale "
                                f"{replace_spec.max_scale:g}, grid points)")
            rec["Largest multiplier before placement"] = before
            rec["Fallback MW-months"] = float(inf["table"]["Fallback (MW)"].sum())
            if len(inf["imputed"]):
                ok = inf["imputed"]["Imputed month"].notna()
                rec["Undated rows imputed"] = int(ok.sum())
                rec["Undated rows left out"] = int((~ok).sum())
                imputed_parts.append(inf["imputed"])
        if out is not None:
            keys += inf["keys"]
            factors += inf["factors"]
            f25 += inf["factor_2025"]
            tables.append(inf["table"])
            parts.append(out)
            info_rows.append(rec)
            if verbose:
                extra = f" (m = {rec['m']:.4f}, {rec.get('Timing')})" if case == LIKE_FOR_LIKE else ""
                if "Largest multiplier before placement" in rec:
                    extra += (f"; placed (step 11): largest multiplier {rec['Largest multiplier before placement']:.2f} "
                              f"-> at most {replace_spec.max_scale:g}, grid points {rec['Fallback MW-months']:.0f} MW-months")
                print(f"pv TZ {country}: dropped {len(drop_c)} rows ({mw.sum():.1f} MW); {case} scaling{extra}", flush=True)
            continue
        parts.append(rows)
        info_rows.append(rec)
        if verbose:
            print(f"pv TZ {country}: dropped {len(drop_c)} rows ({mw.sum():.1f} MW); {rec['Case']}", flush=True)
    out = pd.concat(parts, ignore_index=True)
    for col in (KEY_COL, REGION_COL):
        if col not in out.columns:
            out[col] = pd.Series(None, index=out.index, dtype=object)
    if fp.IMPUTED_COL in out.columns:
        out[fp.IMPUTED_COL] = fp.imputed_mask(out)
    scaling = Scaling(keys=keys, factors=np.array(factors).reshape(len(keys), N_MONTHS),
                      factor_2025=np.array(f25, dtype=float), countries=pd.DataFrame(info_rows),
                      regions=pd.concat(tables, ignore_index=True) if tables else pd.DataFrame(), dropped=dropped,
                      imputed=pd.concat(imputed_parts, ignore_index=True) if imputed_parts else pd.DataFrame())
    out.attrs[ATTR] = scaling
    return out
