"""Wind capacity missing from the farm list, added as CERFRES estimate rows (regional scaling).

The wind counterpart of pv_regional_scaling.py (step 6, decided for Italy; written so that other
countries can be switched on by configuration only: config.WIND_REGIONAL_SCALING). Where a
country's farm list (GEM, or a register) stays short of the official installed capacity and no
openly licensed per-plant source exists to patch it, the missing onshore capacity is added as
estimate rows at the locations of the country's existing farms. pandas and numpy only.

Method (apply)
--------------
1. Targets. Per region r and year y, the official onshore capacity O_r(y) on 31 December
   (data/official_wind_capacity.csv: Area = the region code of regions.py, e.g. "IT-75"; values as
   of 1 January count for 31 December of the year before, wind_fleet.fleet_date), from the sources
   listed for the country, the first that has a value. A year with a value for every region (or
   for all but max_missing regions, whose value the source does not publish: they share what the
   national value leaves, KIND_RESIDUAL) uses them; a year with only a national value N(y) (Area =
   the country code) shares it by the regional shares of the nearest year with regional values
   (later year on ties) and is labelled a CERFRES estimate. A country without regions (or without
   regional values) is one region. Where a value gives no on/offshore split (Terna's wind), the farm
   list's offshore capacity in operation in the region (or country) is taken off it
   (without_listed_offshore), so only onshore capacity is added.
2. Gap. G_r(y) = max(0, O_r(y) - F_r(y)), F_r(y) the region's onshore capacity of the farm list in
   operation on 31 December (wind_fleet.operating_on; estimate rows of other methods excluded). The
   national sum is capped: where sum_r G_r(y) > max(0, N(y) - F(y)), every G_r(y) is scaled down by
   the same factor, so the country never exceeds its national value either (regions whose farm
   list is above their official value would otherwise push it over). Undated operating rows are
   in no fleet, so their capacity is part of the gap.
3. Cohorts. The added capacity A_r(y) = G_r(y) at the official year ends (linear between official
   years, none before the first). An increase from one year to the next is built in that year; a
   decrease removes the oldest cohorts first (as synthetic_history). Each cohort is cut into pieces
   of about quantum_mw; piece j of n starts on the first day of month 1 + floor(12 (j + 0.5) / n) of
   its build year (so the additions are spread over the year; one piece starts on 1 July), and a
   removed piece ends on 30 June of its removal year. On every 31 December, fleet + added = the
   target wherever the gap is positive.
4. Places. Pieces go to existing farms of the region in proportion to their capacity: the region's
   onshore rows in operation on 31 December of the build year, plus its undated operating rows
   (real farms of unknown age); else its rows of the 2025 fleet; a region without any farm gets its
   capital (regions.CAPITALS), so that its capacity stays in its region and bidding zone; a country
   without regions uses its own rows. Pieces are placed with a low-discrepancy sequence over the
   cumulative capacity (synthetic_history.GOLDEN), so each farm's share follows its capacity to
   within about one piece. A piece sits at a real farm's coordinates (or the capital). Hub height
   and rotor of the build year (synthetic_history.turbine_attributes; GEM rows choose the turbine
   from the start year).
5. Rows. Standard wind rows with Status "operating" (or "retired" with an End date where removed),
   Installation Type "Onshore", Project Name "CERFRES estimate: wind capacity missing from the
   farm list (<region>)", Source "CERFRES estimate (wind regional scaling to <sources>)",
   ESTIMATE_COL = True, REGION_COL = the region, IDs "WSCALE_<CC>:<region>:<farm ID>:<build>:<month>
   :<removal or open>". They are never real farms: fleet_sources.published_farm_table shows them only
   as aggregates, and the gridded output holds cells, not farms.

The estimate rows are in the as-built fleet and, where in operation in December 2025, in the 2025
fleet, so every wind series and the grid include them. Per-farm wind output in a scaled country is
therefore partly an estimate (the estimate rows' power sits in the cells of existing farms).

Placement on real farms (step 6b; config.WIND_PLACEMENT, farm_placement.py), for the countries
listed there; the others keep steps 4-5 above. A_r(y) (step 2, so every regional and national total
on 31 December stays as above) is first filled with the region's undated operating farms
(farm_placement.impute on A_r(y), largest first, GEM's phase hints; start 1 July of the imputed
year, IMPUTED_COL True); the estimate rows then take S_r(y) = A_r(y) - imputed MW in operation, in
cohorts as in step 3, and their pieces go to the region's real farms in operation on 31 December
of the build year (dated and imputed; undated farms that did not fit are no candidates) with at most
(max_scale - 1) x the farm's own capacity added at any year end (farm_placement.place_capped); the
rest goes to grid points of the region weighted by farm density ("Wind scaling location"
"grid:<cell>"). placement_stats and farm_check report the result. A country scaled as one region
(regional False, step 7) uses all its density cells (national_or_region_cells), so its overflow
is spread over the whole country.

Step 7 switched on Spain (REE's values per autonomous community) and, as one region each, the other
countries listed in config.WIND_REGIONAL_SCALING (national source first where one exists, then
Eurostat, then Energy-Charts: Energy-Charts' year values run ahead of the year end in several
countries, docs/fleet_sources.md).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

import numpy as np
import pandas as pd

import farm_placement as fp
import regions as regions_mod

ID_COL = "GEM phase ID"
LOCATION_COL = "Wind scaling location"
ESTIMATE_COL = "CERFRES estimate"
REGION_COL = "Wind scaling region"
ID_PREFIX = "WSCALE_"
LABEL = "CERFRES estimate (wind regional scaling)"
PROJECT = "CERFRES estimate: wind capacity missing from the farm list"
FLEET_YEAR = 2025
REMOVAL_DAY = "06-30"
KIND_OFFICIAL, KIND_SHARED = "official", "CERFRES estimate: national value x regional shares"
KIND_RESIDUAL = "CERFRES estimate: national value minus the published regions"


@dataclass(frozen=True)
class WindScalingSpec:
    """One country's regional wind scaling (config.WIND_REGIONAL_SCALING[country]).

    area: the national Area code ("IT"); sources: official Source names, in order of preference
    (exact match); regional: use the regional rows (regions.py) where the official table has them;
    first_year / last_year: the official years used; quantum_mw: the size of a piece; max_missing:
    the most regions a regional year may lack (they share what the national value leaves).
    """
    country: str
    area: str
    sources: tuple[str, ...]
    regional: bool = True
    first_year: int = 2000
    last_year: int = FLEET_YEAR
    quantum_mw: float = 10.0
    max_missing: int = 3

    @property
    def id_prefix(self) -> str:
        return f"{ID_PREFIX}{self.area}:"

    @property
    def label(self) -> str:
        return f"{LABEL[:-1]} to {', '.join(self.sources)})"


def spec_from_config(country: str, entry: Mapping, codes: Mapping[str, str]) -> WindScalingSpec:
    """A spec from a config entry {"sources": [...], "regional": bool, "first_year": int, ...}."""
    if "sources" not in entry or not entry["sources"]:
        raise ValueError(f"config.WIND_REGIONAL_SCALING[{country!r}] needs 'sources'")
    area = entry.get("area") or codes.get(country)
    if not area:
        raise ValueError(f"config.WIND_REGIONAL_SCALING[{country!r}]: no area code for the country")
    known = {"sources", "regional", "first_year", "last_year", "quantum_mw", "area", "max_missing"}
    extra = sorted(set(entry) - known)
    if extra:
        raise ValueError(f"config.WIND_REGIONAL_SCALING[{country!r}]: unknown keys {extra}")
    return WindScalingSpec(country=country, area=area, sources=tuple(entry["sources"]),
                           regional=bool(entry.get("regional", True)),
                           first_year=int(entry.get("first_year", 2000)),
                           last_year=int(entry.get("last_year", FLEET_YEAR)),
                           quantum_mw=float(entry.get("quantum_mw", 10.0)),
                           max_missing=int(entry.get("max_missing", 3)))


# ------------------------------------------------------------------------------------ helpers

def _onshore(df: pd.DataFrame) -> np.ndarray:
    if "Installation Type" not in df.columns:
        return np.ones(len(df), dtype=bool)
    return ~df["Installation Type"].astype(str).str.lower().str.contains("offshore", regex=False).to_numpy()


def estimate_mask(df: pd.DataFrame) -> np.ndarray:
    """Rows that are CERFRES estimates (ESTIMATE_COL true), not farms."""
    if ESTIMATE_COL not in df.columns:
        return np.zeros(len(df), dtype=bool)
    return df[ESTIMATE_COL].fillna(False).astype(bool).to_numpy()


def _mw(df: pd.DataFrame) -> np.ndarray:
    return pd.to_numeric(df["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy(dtype=float)


def region_of(rows: pd.DataFrame, spec: WindScalingSpec, use_regions: bool) -> pd.Series:
    """Region code per row (regions.assign), or the country code where regions are not used."""
    if use_regions:
        return regions_mod.assign(rows, spec.country)
    return pd.Series(spec.area, index=rows.index, dtype=object)


# ------------------------------------------------------------------------------------ targets

def _year_end(official: pd.DataFrame) -> pd.DataFrame:
    import wind_fleet

    o = official.copy()
    day = o["As of"].map(wind_fleet.fleet_date)
    ok = ((day.dt.month == 12) & (day.dt.day == 31)).to_numpy()
    o = o[ok].assign(_year=day[ok].dt.year.to_numpy())
    o = o[~o["Note"].astype(str).str.startswith(wind_fleet.NOT_FOR_QA)]
    on = pd.to_numeric(o["Onshore (MW)"], errors="coerce")
    tot = pd.to_numeric(o["Total (MW)"], errors="coerce")
    off = pd.to_numeric(o["Offshore (MW)"], errors="coerce")
    # Onshore: the onshore value; else total - offshore; else the total (no split given: _split
    # False, and scale_country takes the farm list's offshore capacity off it).
    o["_onshore"] = on.where(on.notna(), (tot - off.fillna(0.0)).where(tot.notna()))
    o["_split"] = (on.notna() | off.notna()).to_numpy()
    return o[o["_onshore"].notna()]


SERIES_COLUMNS = ["Year", "MW", "Source", "Split"]
TARGET_COLUMNS = ["Year", "Region", "MW", "Kind", "Source", "Split"]


def series(official: pd.DataFrame, area: str, sources, first: int, last: int) -> pd.DataFrame:
    """Year, MW (onshore, 31 December), Source, Split (on/offshore given) of one Area: per year the
    best of sources with a value by wind_fleet.preference_rank (the ranking the totals QA uses, so
    a scaled country is judged against its own target; step 7b): the first listed one."""
    import wind_fleet

    sources = list(sources)
    o = _year_end(official[official["Area"] == area])
    o = o[o["Source"].isin(sources)]
    out = []
    for year, g in o.groupby("_year"):
        if not first <= int(year) <= last:
            continue
        src = wind_fleet.preferred_source(dict.fromkeys(g["Source"]), sources)
        hit = g[g["Source"] == src]
        out.append({"Year": int(year), "MW": float(hit["_onshore"].iloc[0]), "Source": src,
                    "Split": bool(hit["_split"].iloc[0])})
    return pd.DataFrame(out, columns=SERIES_COLUMNS)


SOURCE_CHANGE_FALL_TOL = 0.02


class TargetFallWarning(UserWarning):
    """A scaling target falls by more than SOURCE_CHANGE_FALL_TOL where its source changes."""


def source_change_falls(official: pd.DataFrame, area: str, sources, first: int, last: int,
                        tol: float = SOURCE_CHANGE_FALL_TOL) -> pd.DataFrame:
    """Years where the target series of one Area (series(): the preferred source per year) changes
    source and its total (Total (MW), else onshore + offshore) falls by more than tol from the year
    before (step 8: Croatia's 2025 target fell from Eurostat's 1 303 MW to HOPS's normal operation
    alone, 1 237 MW, and removed 96 MW of estimate rows in mid-2025). Columns Year, From source, To
    source, From (MW), To (MW), Change. The total is compared, not the onshore value, so a change
    between a source with an onshore/offshore split and one without is not read as a fall."""
    cols = ["Year", "From source", "To source", "From (MW)", "To (MW)", "Change"]
    ser = series(official, area, sources, first, last)
    if len(ser) < 2:
        return pd.DataFrame(columns=cols)
    o = _year_end(official[official["Area"] == area])
    tot = pd.to_numeric(o["Total (MW)"], errors="coerce")
    alt = pd.to_numeric(o["Onshore (MW)"], errors="coerce").fillna(0.0) + pd.to_numeric(
        o["Offshore (MW)"], errors="coerce").fillna(0.0)
    o = o.assign(_total=tot.where(tot.notna(), alt))
    total = {(int(y), s): float(v) for y, s, v in zip(o["_year"], o["Source"], o["_total"])}
    out = []
    ser = ser.sort_values("Year").reset_index(drop=True)
    for a, b in zip(ser.iloc[:-1].itertuples(), ser.iloc[1:].itertuples()):
        if b.Year != a.Year + 1 or a.Source == b.Source:
            continue
        ta, tb = total.get((a.Year, a.Source), np.nan), total.get((b.Year, b.Source), np.nan)
        if np.isfinite(ta) and np.isfinite(tb) and ta > 0 and tb < ta * (1 - tol):
            out.append({"Year": int(b.Year), "From source": a.Source, "To source": b.Source, "From (MW)": ta,
                        "To (MW)": tb, "Change": tb / ta - 1})
    return pd.DataFrame(out, columns=cols)


def warn_source_change_falls(official: pd.DataFrame, spec: WindScalingSpec) -> pd.DataFrame:
    """source_change_falls for spec's national area, each as a TargetFallWarning (and printed)."""
    import warnings

    falls = source_change_falls(official, spec.area, spec.sources, spec.first_year, spec.last_year)
    for _, r in falls.iterrows():
        src_a, src_b, mw_a, mw_b = r["From source"], r["To source"], r["From (MW)"], r["To (MW)"]
        msg = (f"{spec.country}: the wind target falls {r['Change']:+.1%} where its source changes, "
               f"{int(r['Year']) - 1} {src_a} {mw_a:.1f} MW -> {int(r['Year'])} {src_b} {mw_b:.1f} MW "
               f"(estimate rows are removed; check the source, e.g. a part such as trial operation left out)")
        print(f"Warning: {msg}", flush=True)
        warnings.warn(msg, TargetFallWarning, stacklevel=2)
    return falls


def regional_years(reg: Mapping[str, pd.DataFrame], national: pd.DataFrame, max_missing: int) -> dict[int, dict]:
    """Year -> {region: (MW, Kind, Source, Split)} for the years with regional values: every region,
    or all but at most max_missing regions where the national value of the year is known; the
    missing regions (a value the source does not publish, e.g. Terna's '..' for a region with few
    plants) share what the national value leaves, equally (KIND_RESIDUAL)."""
    years = sorted(set().union(*(set(t["Year"]) for t in reg.values()))) if reg else []
    nat = national.set_index("Year") if len(national) else None
    out = {}
    for y in years:
        have = {c: t[t["Year"] == y].iloc[0] for c, t in reg.items() if (t["Year"] == y).any()}
        missing = [c for c in reg if c not in have]
        if missing and (len(missing) > max_missing or nat is None or y not in nat.index):
            continue
        vals = {c: (float(r["MW"]), KIND_OFFICIAL, str(r["Source"]), bool(r["Split"])) for c, r in have.items()}
        if missing:
            n = nat.loc[y]
            rest = max(0.0, float(n["MW"]) - sum(v[0] for v in vals.values())) / len(missing)
            for c in missing:
                vals[c] = (rest, KIND_RESIDUAL, f"{n['Source']} minus the published regions", bool(n["Split"]))
        out[int(y)] = vals
    return out


def targets(official: pd.DataFrame, spec: WindScalingSpec) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(regional targets: TARGET_COLUMNS; national: SERIES_COLUMNS). Regions are the country's
    regions.py codes where spec.regional and some year has regional values (regional_years); else
    the country is one region (its code) with the national values. A year with only a national
    value is shared by the regional shares of the nearest regional year (the later one on ties)."""
    national = series(official, spec.area, spec.sources, spec.first_year, spec.last_year)
    warn_source_change_falls(official, spec)
    codes = list(regions_mod.REGIONS.get(spec.country, {})) if spec.regional else []
    reg = {c: series(official, c, spec.sources, spec.first_year, spec.last_year) for c in codes}
    by_year = regional_years(reg, national, spec.max_missing) if reg else {}
    rows = []
    if not by_year:
        for _, r in national.iterrows():
            rows.append({"Year": int(r["Year"]), "Region": spec.area, "MW": float(r["MW"]), "Kind": KIND_OFFICIAL,
                         "Source": r["Source"], "Split": bool(r["Split"])})
        return pd.DataFrame(rows, columns=TARGET_COLUMNS), national
    complete = sorted(by_year)
    years = sorted(set(complete) | set(national["Year"]))
    for y in years:
        if y in by_year:
            for c, (v, kind, src, split) in by_year[y].items():
                rows.append({"Year": y, "Region": c, "MW": v, "Kind": kind, "Source": src, "Split": split})
            continue
        nrow = national[national["Year"] == y].iloc[0]
        n = float(nrow["MW"])
        ref = min(complete, key=lambda k: (abs(k - y), -k))
        tot = sum(v[0] for v in by_year[ref].values())
        for c, (v, _, _, _) in by_year[ref].items():
            share = v / tot if tot > 0 else 1.0 / len(by_year[ref])
            rows.append({"Year": y, "Region": c, "MW": n * share, "Kind": KIND_SHARED,
                         "Source": f"{nrow['Source']} x shares of {ref}", "Split": bool(nrow["Split"])})
    return pd.DataFrame(rows, columns=TARGET_COLUMNS), national


def without_listed_offshore(tgt: pd.DataFrame, national: pd.DataFrame, offshore: pd.DataFrame,
                            area: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Targets and national values whose source gives wind without an on/offshore split (Split
    false) minus the farm list's offshore MW in operation on 31 December in the same region (or the
    country), so that only onshore capacity is added."""
    def off(year, region):
        if offshore.empty or year not in offshore.index:
            return 0.0
        if region == area:
            return float(offshore.loc[year].sum())
        return float(offshore.loc[year].get(region, 0.0))
    t = tgt.copy()
    if len(t):
        sub = np.array([0.0 if s else off(int(y), r) for y, r, s in zip(t["Year"], t["Region"], t["Split"])])
        t["MW"] = np.maximum(0.0, t["MW"].to_numpy(dtype=float) - sub)
    n = national.copy()
    if len(n):
        sub = np.array([0.0 if s else off(int(y), area) for y, s in zip(n["Year"], n["Split"])])
        n["MW"] = np.maximum(0.0, n["MW"].to_numpy(dtype=float) - sub)
    return t, n


# ------------------------------------------------------------------------------------ gap and cohorts

def fleet_year_end(rows: pd.DataFrame, region: pd.Series, years, offshore: bool = False) -> pd.DataFrame:
    """Onshore (offshore: offshore) MW in operation on 31 December per year (rows) and region (columns)."""
    import wind_fleet

    on = ~_onshore(rows) if offshore else _onshore(rows)
    mw = _mw(rows)
    reg = region.to_numpy(dtype=object)
    out = {}
    for y in years:
        act = wind_fleet.operating_on(rows, f"{int(y)}-12-31") & on
        out[int(y)] = pd.Series(mw[act]).groupby(reg[act]).sum() if act.any() else pd.Series(dtype=float)
    return pd.DataFrame(out).T.fillna(0.0).sort_index()


def added_capacity(tgt: pd.DataFrame, national: pd.DataFrame, fleet: pd.DataFrame) -> pd.DataFrame:
    """A_r(y) at the target years (rows: years, columns: regions): max(0, target - fleet), scaled
    down where the regions' sum exceeds the national gap."""
    piv = tgt.pivot_table(index="Year", columns="Region", values="MW", aggfunc="first").sort_index()
    f = fleet.reindex(index=piv.index, columns=piv.columns).fillna(0.0)
    gap = (piv - f).clip(lower=0.0)
    if len(national):
        nat = national.set_index("Year")["MW"].reindex(piv.index)
        fleet_all = fleet.reindex(index=piv.index).fillna(0.0).sum(axis=1)
        room = (nat - fleet_all).clip(lower=0.0)
        s = gap.sum(axis=1)
        factor = np.where(nat.notna() & (s > room), room / s.where(s > 0, 1.0), 1.0)
        gap = gap.mul(factor, axis=0)
    return gap


def yearly(added: pd.DataFrame, last_year: int) -> pd.DataFrame:
    """A_r(y) for every year from the first target year to last_year: linear between target years,
    held after the last one."""
    if added.empty:
        return added
    years = range(int(added.index.min()), int(last_year) + 1)
    return added.reindex(years).interpolate(method="index", limit_area="inside").ffill().fillna(0.0)


def cohorts(a: pd.Series) -> pd.DataFrame:
    """(build, removal, MW) from one region's A(y): increases are built in their year, decreases
    remove the oldest cohorts first; removal NaN for cohorts still in operation at the end."""
    a = a.sort_index().astype(float)
    open_: list[list] = []          # [build, MW]
    pairs = []
    prev = 0.0
    for y, v in a.items():
        d = float(v) - prev
        if d > 1e-6:
            open_.append([int(y), d])
        elif d < -1e-6:
            need = -d
            while need > 1e-6 and open_:
                take = min(open_[0][1], need)
                pairs.append({"build": open_[0][0], "removal": int(y), "MW": take})
                open_[0][1] -= take
                need -= take
                if open_[0][1] <= 1e-6:
                    open_.pop(0)
        prev = float(v)
    pairs += [{"build": b, "removal": np.nan, "MW": mw} for b, mw in open_ if mw > 1e-6]
    out = pd.DataFrame(pairs, columns=["build", "removal", "MW"])
    if len(out):
        out = out.groupby(["build", "removal"], as_index=False, dropna=False)["MW"].sum()
    return out


# ------------------------------------------------------------------------------------ placement

def undated_operating(rows: pd.DataFrame) -> np.ndarray:
    """Rows with status "operating" but no start (not in any fleet): real farms of unknown age."""
    import wind_fleet

    first, last, counted = wind_fleet.operating_period(rows)
    return counted & np.isnat(first) & np.isnat(last)


CAPITAL_CELL = "capital"


def candidate_farms(rows: pd.DataFrame, region: pd.Series, code: str, year: int) -> pd.DataFrame:
    """cell (the farm's ID), Latitude, Longitude, weight: the region's onshore rows in operation on
    31 December of year, else its rows of the 2025 fleet, by capacity. Undated operating rows (real
    farms of unknown age, outside every fleet, so their capacity is part of the gap) count as in
    operation in every year. A region without any farm gets one location, its capital
    (regions.CAPITALS: cell "capital:<code>"), so that its capacity stays in the region and its
    bidding zone; a country without regions falls back to its own rows."""
    import wind_fleet

    lat = pd.to_numeric(rows["Latitude"], errors="coerce").to_numpy(dtype=float)
    lon = pd.to_numeric(rows["Longitude"], errors="coerce").to_numpy(dtype=float)
    mw = _mw(rows)
    base = _onshore(rows) & np.isfinite(lat) & np.isfinite(lon) & (mw > 0)
    in_reg = (region.to_numpy(dtype=object) == code)
    undated = undated_operating(rows)
    on_day = wind_fleet.operating_on(rows, f"{int(year)}-12-31") | undated
    fleet25 = wind_fleet.in_fleet_2025(rows) | undated
    for mask in (base & in_reg & on_day, base & in_reg & fleet25):
        if mask.any():
            sub = rows[mask]
            w = mw[mask]
            return pd.DataFrame({"cell": sub[ID_COL].astype(str).to_numpy(), "Latitude": lat[mask],
                                 "Longitude": lon[mask], "weight": w / w.sum()}).sort_values("cell").reset_index(drop=True)
    if code in regions_mod.CAPITALS:
        la, lo = regions_mod.CAPITALS[code]
        return pd.DataFrame({"cell": [f"{CAPITAL_CELL}:{code}"], "Latitude": [la], "Longitude": [lo], "weight": [1.0]})
    for mask in (base & on_day, base & fleet25):
        if mask.any():
            sub = rows[mask]
            w = mw[mask]
            return pd.DataFrame({"cell": sub[ID_COL].astype(str).to_numpy(), "Latitude": lat[mask],
                                 "Longitude": lon[mask], "weight": w / w.sum()}).sort_values("cell").reset_index(drop=True)
    return pd.DataFrame(columns=["cell", "Latitude", "Longitude", "weight"])


def start_months(n: int) -> np.ndarray:
    """Start month (1-12) of piece j of n: 1 + floor(12 (j + 0.5) / n)."""
    return 1 + np.floor(12.0 * (np.arange(n) + 0.5) / n).astype(int)


def place(rows: pd.DataFrame, region: pd.Series, code: str, pairs: pd.DataFrame, quantum_mw: float) -> pd.DataFrame:
    """One row per farm, cohort and start month: cell, Latitude, Longitude, build, month, removal, MW."""
    import synthetic_history

    out = []
    k0 = 0
    for build, g in pairs.groupby("build", sort=True):
        farms = candidate_farms(rows, region, code, int(build))
        if farms.empty:
            continue
        for _, p in g.iterrows():
            n = max(1, int(round(float(p["MW"]) / quantum_mw)))
            months = start_months(n)
            cum = np.cumsum(farms["weight"].to_numpy(dtype=float))
            cum /= cum[-1]
            u = np.mod((np.arange(k0, k0 + n) + 0.5) * synthetic_history.GOLDEN, 1.0)
            k0 += n
            idx = np.minimum(np.searchsorted(cum, u, side="right"), len(cum) - 1)
            piece = float(p["MW"]) / n
            t = pd.DataFrame({"i": idx, "month": months})
            for (i, m), c in t.groupby(["i", "month"]).size().items():
                out.append({"cell": farms["cell"].iloc[i], "Latitude": float(farms["Latitude"].iloc[i]),
                            "Longitude": float(farms["Longitude"].iloc[i]), "build": int(build), "month": int(m),
                            "removal": p["removal"], "MW": piece * int(c)})
    return pd.DataFrame(out, columns=["cell", "Latitude", "Longitude", "build", "month", "removal", "MW"])


# ------------------------------------------------------------------------------------ placement on real farms (6b)

def _real_mask(rows: pd.DataFrame) -> np.ndarray:
    lat = pd.to_numeric(rows["Latitude"], errors="coerce").to_numpy(dtype=float)
    lon = pd.to_numeric(rows["Longitude"], errors="coerce").to_numpy(dtype=float)
    return _onshore(rows) & np.isfinite(lat) & np.isfinite(lon) & (_mw(rows) > 0)


def impute_undated(rows: pd.DataFrame, region: pd.Series, added: pd.DataFrame) -> tuple[dict, pd.DataFrame]:
    """(label -> start Timestamp, report) for the undated operating onshore farms of each region:
    farm_placement.impute on A_r(y) (added: years x regions), start 1 July of the imputed year. The
    report has one row per undated farm: Region, ID, Project, Phase, MW, Hint, Imputed year (NaN
    where it did not fit)."""
    und = undated_operating(rows) & _real_mask(rows)
    starts, rec = {}, []
    if not und.any() or added.empty:
        return starts, pd.DataFrame(rec)
    hints = fp.start_hints(rows, und)
    years = np.array([int(y) for y in added.index])
    reg = region.to_numpy(dtype=object)
    mw = pd.Series(_mw(rows), index=rows.index)
    for code in sorted(set(reg[und]) - {None}, key=str):
        sel = rows.index[und & (reg == code)]
        room = added[code].to_numpy(dtype=float) if code in added.columns else np.full(len(years), np.nan)
        h = hints.loc[sel]
        lower = pd.Series([int(np.searchsorted(years, v)) if np.isfinite(v) else 0 for v in h["lower"]], index=sel)
        start, _ = fp.impute(mw[sel], room, lower, h["pred"])
        for i in sel:
            s = int(start[i])
            if s >= 0:
                starts[i] = pd.Timestamp(f"{int(years[s])}-07-01")
            r = rows.loc[i]
            rec.append({"Region": code, ID_COL: r[ID_COL], "Project Name": r.get("Project Name"),
                        "Phase Name": r.get("Phase Name"), "MW": float(mw[i]), "Hint": h.at[i, "hint"],
                        "Imputed year": float(years[s]) if s >= 0 else np.nan})
    return starts, pd.DataFrame(rec)


def _farms_on(rows: pd.DataFrame, region: pd.Series, code: str, year: int) -> pd.DataFrame:
    """cell (farm ID), Latitude, Longitude, MW, until: the region's real onshore farms in operation
    on 31 December of year (dated and imputed; undated rows are in no fleet)."""
    import wind_fleet

    first, last, counted = wind_fleet.operating_period(rows)
    on = wind_fleet.operating_on(rows, f"{int(year)}-12-31") & _real_mask(rows) & (region.to_numpy(dtype=object) == code)
    sub = rows[on]
    until = np.where(np.isnat(last[on]), np.nan,
                     (last[on] + np.timedelta64(1, "D")).astype("datetime64[Y]").astype(int) + 1970 - 1)
    return pd.DataFrame({"cell": sub[ID_COL].astype(str).to_numpy(),
                         "Latitude": pd.to_numeric(sub["Latitude"]).to_numpy(float),
                         "Longitude": pd.to_numeric(sub["Longitude"]).to_numpy(float),
                         "MW": _mw(sub), "until": until.astype(float)}).sort_values("cell").reset_index(drop=True)


def _grid_for(rows: pd.DataFrame, region: pd.Series, code: str, cells: pd.DataFrame, pspec: fp.PlacementSpec):
    """build -> grid points (cell, Latitude, Longitude, weight) of the region: its cells weighted by
    the density of its real farms in operation at the end of the build year (uniform without
    farms); without cells, the farms' own boxes; without both, the capital."""
    def grid(build: int) -> pd.DataFrame:
        farms = _farms_on(rows, region, code, build)
        c = cells[cells["Region"] == code] if len(cells) else cells
        if len(c):
            w = fp.density_weights(c, farms["Latitude"], farms["Longitude"], farms["MW"], pspec.sigma_km)
            return pd.DataFrame({"cell": fp.GRID_PREFIX + c["cell"].astype(str).to_numpy(),
                                 "Latitude": c["Latitude"].to_numpy(float), "Longitude": c["Longitude"].to_numpy(float),
                                 "weight": w})
        if len(farms):
            fc = fp.farm_cells(farms["Latitude"], farms["Longitude"], farms["MW"], pspec.grid_deg)
            return pd.DataFrame({"cell": fp.GRID_PREFIX + fc["cell"].astype(str), "Latitude": fc["Latitude"],
                                 "Longitude": fc["Longitude"], "weight": fc["population"] / fc["population"].sum()})
        if code in regions_mod.CAPITALS:
            la, lo = regions_mod.CAPITALS[code]
            return pd.DataFrame({"cell": [f"{CAPITAL_CELL}:{code}"], "Latitude": [la], "Longitude": [lo], "weight": [1.0]})
        return pd.DataFrame(columns=["cell", "Latitude", "Longitude", "weight"])
    return grid


def national_or_region_cells(cells: pd.DataFrame | None, rows: pd.DataFrame, spec: WindScalingSpec,
                             regional: bool) -> pd.DataFrame:
    """The grid cells of the overflow with their Region: by region (farm_placement.region_cells)
    where the targets are regional, else every cell of the country with Region = the national area
    (step 7: a country scaled to national targets spreads its overflow over the country, weighted
    by its farm density, instead of piling it into the farms' own boxes). No cells: empty."""
    if cells is None or not len(cells):
        return pd.DataFrame(columns=fp.CELL_COLUMNS + ["Region"])
    if regional:
        return fp.region_cells(cells, rows, spec.country)
    return cells.reset_index(drop=True).assign(Region=spec.area)


def place_on_farms(rows: pd.DataFrame, region: pd.Series, code: str, pairs: pd.DataFrame, spec: WindScalingSpec,
                   pspec: fp.PlacementSpec, cells: pd.DataFrame) -> pd.DataFrame:
    """The region's cohorts at its real farms with the per-farm cap, the rest on grid points
    (farm_placement.place_capped)."""
    years = range(spec.first_year, spec.last_year + 1)
    if len(pairs):
        years = range(min(spec.first_year, int(pairs["build"].min())), spec.last_year + 1)
    return fp.place_capped(pairs, lambda b: _farms_on(rows, region, code, b), _grid_for(rows, region, code, cells, pspec),
                           years, spec.quantum_mw, pspec.cap_ratio, start_months)


def estimate_rows(alloc: pd.DataFrame, spec: WindScalingSpec, code: str, attrs: pd.DataFrame | None = None) -> pd.DataFrame:
    """The standard wind rows of one region's estimate pieces."""
    if alloc.empty:
        return pd.DataFrame(columns=["Country/Area", ID_COL])
    a = alloc.reset_index(drop=True)
    removed = a["removal"].notna()
    rem = a["removal"].map(lambda v: "open" if pd.isna(v) else str(int(v)))
    ids = (spec.id_prefix + code + ":" + a["cell"].astype(str) + ":" + a["build"].astype(str) + ":"
           + a["month"].map(lambda m: f"{int(m):02d}") + ":" + rem)
    start = pd.to_datetime(a["build"].astype(str) + "-" + a["month"].map(lambda m: f"{int(m):02d}") + "-01")
    end = pd.to_datetime(a["removal"].map(lambda v: f"{int(v)}-{REMOVAL_DAY}" if pd.notna(v) else None))
    name = regions_mod.name(spec.country, code) if code != spec.area else spec.country
    hub = rotor = np.full(len(a), np.nan)
    if attrs is not None and len(attrs):
        hub = attrs.reindex(a["build"])["Hub height (m)"].to_numpy()
        rotor = attrs.reindex(a["build"])["Rotor diameter (m)"].to_numpy()
    return pd.DataFrame({
        "Country/Area": spec.country,
        "Project Name": f"{PROJECT} ({name})",
        "Phase Name": a["build"].astype(str) + "-" + rem,
        "Capacity (MW)": a["MW"].astype(float),
        "Status": np.where(removed, "retired", "operating"),
        "Start year": a["build"].astype(float),
        "Retired year": a["removal"].astype(float),
        "Latitude": a["Latitude"].astype(float),
        "Longitude": a["Longitude"].astype(float),
        "Installation Type": "Onshore",
        ID_COL: ids,
        "Start date": start,
        "End date": end,
        "Hub height (m)": hub,
        "Rotor diameter (m)": rotor,
        "Turbine model": None,
        "Number of turbines": np.nan,
        "Source": spec.label,
        "Source ID": ids,
        "State/Province": name,
        ESTIMATE_COL: True,
        REGION_COL: code,
        "Wind scaling location": a["cell"].astype(str),
    })


# ------------------------------------------------------------------------------------ the country

@dataclass
class CountryReport:
    spec: WindScalingSpec
    regional: bool
    targets: pd.DataFrame
    national: pd.DataFrame
    fleet: pd.DataFrame            # years x regions, before
    added: pd.DataFrame            # years x regions, A_r(y) at every year
    pairs: pd.DataFrame            # Region, build, removal, MW
    rows: int = 0
    note: str = ""
    region_mw_unassigned: float = 0.0
    placement: fp.PlacementSpec | None = None
    imputed: pd.DataFrame = field(default_factory=pd.DataFrame)   # one row per undated farm (impute_undated)
    synthetic: pd.DataFrame = field(default_factory=pd.DataFrame)  # years x regions: A_r(y) - imputed
    updated: pd.DataFrame = field(default_factory=pd.DataFrame)    # the farm rows whose start was imputed


def scale_country(rows: pd.DataFrame, official: pd.DataFrame, spec: WindScalingSpec,
                  verbose: bool = True, placement: fp.PlacementSpec | None = None,
                  cells: pd.DataFrame | None = None) -> tuple[pd.DataFrame, CountryReport]:
    """(estimate rows, report) for one country's farm rows (estimate rows of other methods are left
    out of the fleet and the placement). placement (step 6b): undated farms first, the cap per
    farm and grid points (module docstring); cells: the country's grid cells
    (farm_placement.CELL_COLUMNS), None for the farms' own boxes."""
    import synthetic_history

    rows = rows[~estimate_mask(rows)]
    tgt, national = targets(official, spec)
    regional = bool(len(tgt)) and set(tgt["Region"]) != {spec.area}
    if tgt.empty:
        rep = CountryReport(spec, False, tgt, national, pd.DataFrame(), pd.DataFrame(), pd.DataFrame(),
                            note="no official value from the listed sources: nothing added")
        if verbose:
            print(f"wind scaling {spec.country}: {rep.note}", flush=True)
        return pd.DataFrame(columns=["Country/Area", ID_COL]), rep
    region = region_of(rows, spec, regional)
    unassigned = float(_mw(rows)[region.isna().to_numpy() & _onshore(rows)].sum())
    years = sorted(set(tgt["Year"]))
    fleet = fleet_year_end(rows, region, range(min(years), spec.last_year + 1))
    offshore = fleet_year_end(rows, region, range(min(years), spec.last_year + 1), offshore=True)
    tgt, national = without_listed_offshore(tgt, national, offshore, spec.area)
    added = yearly(added_capacity(tgt, national, fleet), spec.last_year)
    synth, imp_report, updated = added, pd.DataFrame(), pd.DataFrame()
    if placement is not None and placement.impute_undated and len(added):
        starts, imp_report = impute_undated(rows, region, added)
        if starts:
            rows = fp.mark_imputed(rows, starts)
            updated = rows.loc[list(starts), ["Start year", "Start date", fp.IMPUTED_COL, "Source"]]
            imp = fp.imputed_mask(rows)
            imp_fleet = fleet_year_end(rows[imp], region[imp], added.index)
            imp_fleet = imp_fleet.reindex(index=added.index, columns=added.columns).fillna(0.0)
            synth = (added - imp_fleet).clip(lower=0.0)
    cells_r = national_or_region_cells(cells, rows, spec, regional) if placement is not None else (
        pd.DataFrame(columns=fp.CELL_COLUMNS + ["Region"]))
    attrs = synthetic_history.turbine_attributes(rows, sorted(added.index)) if len(added) else None
    parts, pair_rows = [], []
    for code in synth.columns:
        pairs = cohorts(synth[code])
        if pairs.empty:
            continue
        pair_rows.append(pairs.assign(Region=code))
        if placement is not None:
            alloc = place_on_farms(rows, region, code, pairs, spec, placement, cells_r)
        else:
            alloc = place(rows, region, code, pairs, spec.quantum_mw)
        parts.append(estimate_rows(alloc, spec, code, attrs))
    out = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["Country/Area", ID_COL])
    rep = CountryReport(spec, regional, tgt, national, fleet, added,
                        pd.concat(pair_rows, ignore_index=True) if pair_rows else pd.DataFrame(),
                        rows=len(out), region_mw_unassigned=unassigned, placement=placement,
                        imputed=imp_report, synthetic=synth, updated=updated)
    if verbose:
        last = added.loc[spec.last_year].sum() if spec.last_year in added.index else 0.0
        print(f"wind scaling {spec.country}: {len(out)} estimate rows; added {last:.1f} MW in operation at the end "
              f"of {spec.last_year} ({'regional' if regional else 'national'} targets: {', '.join(spec.sources)})",
              flush=True)
        if len(imp_report):
            ok = imp_report["Imputed year"].notna()
            print(f"wind scaling {spec.country}: undated farms brought in {int(ok.sum())} "
                  f"({imp_report.loc[ok, 'MW'].sum():.1f} MW), left out {int((~ok).sum())} "
                  f"({imp_report.loc[~ok, 'MW'].sum():.1f} MW)", flush=True)
    return out, rep


def apply(df: pd.DataFrame, official: pd.DataFrame | None, config_entries: Mapping[str, Mapping] | None,
          codes: Mapping[str, str], verbose: bool = True, placement: Mapping[str, Mapping] | None = None,
          cells: Mapping[str, pd.DataFrame] | None = None) -> pd.DataFrame:
    """df (standard wind table, all countries) with each configured country's estimate rows
    appended and a fresh RangeIndex; the reports in df.attrs["wind_scaling"]. A country not in
    config_entries is untouched; with no entry, df is returned unchanged (same object).
    placement: country -> farm_placement entry (config.WIND_PLACEMENT; step 6b) for the scaled
    countries that place on real farms: their undated farms get imputed starts in df (a copy;
    farm_placement.IMPUTED_COL). cells: country -> grid cells (farm_placement.CELL_COLUMNS)."""
    if not config_entries:
        return df
    if official is None:
        raise ValueError("wind regional scaling needs the official wind table")
    import fleet_sources

    placement = placement or {}
    unknown = sorted(set(placement) - set(config_entries))
    if unknown:
        raise ValueError(f"config.WIND_PLACEMENT lists countries without wind regional scaling: {unknown}")
    reports: dict[str, CountryReport] = {}
    base = df
    parts = []
    for country, entry in config_entries.items():
        spec = spec_from_config(country, entry, codes)
        pspec = fp.spec_from_config(country, placement.get(country), "WIND_PLACEMENT")
        rows, rep = scale_country(df[df["Country/Area"] == country], official, spec, verbose, pspec,
                                  (cells or {}).get(country))
        reports[country] = rep
        if len(rep.updated):
            if base is df:
                base = df.copy()
            if fp.IMPUTED_COL not in base.columns:
                base[fp.IMPUTED_COL] = False
            base["Start date"] = pd.to_datetime(base["Start date"], errors="coerce")
            for col in rep.updated.columns:
                base.loc[rep.updated.index, col] = rep.updated[col].to_numpy()
        if len(rows):
            parts.append(fleet_sources.standardize(rows, fleet_sources.WIND, source=spec.label, numeric=True))
    parts = [base] + parts
    if len(parts) == 1:
        out = base.reset_index(drop=True)
    else:
        out = pd.concat(parts, ignore_index=True)
        if ESTIMATE_COL in out.columns:
            out[ESTIMATE_COL] = out[ESTIMATE_COL].fillna(False).astype(bool)
        fleet_sources.check_unique_ids(out, "wind fleet after regional scaling")
    if fp.IMPUTED_COL in out.columns:
        out[fp.IMPUTED_COL] = fp.imputed_mask(out)
    out.attrs["wind_scaling"] = reports
    return out


def get_reports(df: pd.DataFrame) -> dict[str, CountryReport]:
    r = df.attrs.get("wind_scaling")
    return r if isinstance(r, dict) else {}


# ------------------------------------------------------------------------------------ statistics (6b)

STATS_COLUMNS = ["Year", "Region", "Real dated (MW)", "Real imputed (MW)", "Synthetic at farms (MW)",
                 "Synthetic on grid (MW)", "Total onshore (MW)", "Largest multiplier", "Farm with largest multiplier"]


def _location_is_farm(loc: pd.Series) -> np.ndarray:
    s = loc.astype(str)
    return ~(s.str.startswith(fp.GRID_PREFIX) | s.str.startswith(CAPITAL_CELL + ":")).to_numpy()


def _country_regions(rows: pd.DataFrame, country: str) -> pd.Series:
    est = estimate_mask(rows)
    reg = pd.Series(None, index=rows.index, dtype=object)
    if regions_mod.has_regions(country):
        reg[~est] = regions_mod.assign(rows[~est], country)
    if est.any() and REGION_COL in rows.columns:
        reg[est] = rows.loc[est, REGION_COL]
    return reg


def _per_farm_year(df: pd.DataFrame, country: str, years) -> tuple[pd.DataFrame, pd.DataFrame, pd.Series]:
    """(real onshore farm rows of country, added MW at each farm on 31 December: farms x years,
    region per row)."""
    import wind_fleet

    rows = df[df["Country/Area"] == country]
    reg = _country_regions(rows, country)
    est = estimate_mask(rows)
    real = rows[~est & _real_mask(rows)]
    e = rows[est]
    loc = e[LOCATION_COL].astype(str) if LOCATION_COL in e.columns else pd.Series("", index=e.index)
    at_farm = _location_is_farm(loc) if len(e) else np.zeros(0, dtype=bool)
    added = {}
    mw_e = _mw(e)
    for y in years:
        on = wind_fleet.operating_on(e, f"{int(y)}-12-31") & at_farm if len(e) else np.zeros(0, dtype=bool)
        added[int(y)] = pd.Series(mw_e[on]).groupby(loc.to_numpy()[on]).sum() if on.any() else pd.Series(dtype=float)
    added = pd.DataFrame(added).reindex(real[ID_COL].astype(str)).fillna(0.0)
    return real, added, reg


def placement_stats(df: pd.DataFrame, country: str, years) -> pd.DataFrame:
    """Per year (31 December) and region: the onshore capacity of real dated farms, real farms with
    an imputed start, estimate rows at farms and on grid points (or a capital), and the largest
    multiplier (own + added) / own over the farms that carry or count capacity (a farm outside the
    fleet that holds estimate capacity, as undated farms did in step 6, counts its own MW as 0)."""
    import wind_fleet

    rows = df[df["Country/Area"] == country]
    if rows.empty:
        return pd.DataFrame(columns=STATS_COLUMNS)
    real, added, reg = _per_farm_year(df, country, years)
    est = estimate_mask(rows)
    imp = fp.imputed_mask(rows)
    on_mask = _onshore(rows)
    e = rows[est]
    loc = e[LOCATION_COL].astype(str) if LOCATION_COL in e.columns else pd.Series("", index=e.index)
    at_farm = _location_is_farm(loc) if len(e) else np.zeros(0, dtype=bool)
    mw = _mw(rows)
    reg_all = reg.to_numpy(dtype=object)
    reg_real = reg.loc[real.index].to_numpy(dtype=object)
    own = _mw(real)
    ids = real[ID_COL].astype(str).to_numpy()
    out = []
    for y in years:
        day = f"{int(y)}-12-31"
        on = wind_fleet.operating_on(rows, day) & on_mask
        on_real = wind_fleet.operating_on(real, day)
        a = added[int(y)].to_numpy(float)
        counted = np.where(on_real, own, 0.0)
        with np.errstate(divide="ignore", invalid="ignore"):
            mult = np.where((own > 0) & (on_real | (a > 0)), (counted + a) / own, np.nan)
        for code in sorted(set(reg_all[on]) - {None}, key=str):
            r = reg_all == code
            on_e = on[est] & (reg_all[est] == code)
            m_r = np.where(reg_real == code, mult, np.nan)
            best = int(np.nanargmax(m_r)) if np.isfinite(m_r).any() else -1
            out.append({"Year": int(y), "Region": code,
                        "Real dated (MW)": float(mw[on & r & ~est & ~imp].sum()),
                        "Real imputed (MW)": float(mw[on & r & ~est & imp].sum()),
                        "Synthetic at farms (MW)": float(mw[est][on_e & at_farm].sum()),
                        "Synthetic on grid (MW)": float(mw[est][on_e & ~at_farm].sum()),
                        "Total onshore (MW)": float(mw[on & r].sum()),
                        "Largest multiplier": float(m_r[best]) if best >= 0 else np.nan,
                        "Farm with largest multiplier": ids[best] if best >= 0 else ""})
    return pd.DataFrame(out, columns=STATS_COLUMNS)


CHECK_COLUMNS = ["Region", ID_COL, "Project Name", "Phase Name", "Capacity (MW)", fp.IMPUTED_COL, "Start year",
                 "Largest added (MW)", "Largest multiplier", "Year of largest", "Cap", "Within cap", "Note"]


def farm_check(df: pd.DataFrame, country: str, years, max_scale: float) -> pd.DataFrame:
    """One row per real onshore farm of country that is in operation or holds estimate capacity in
    some year: the largest added MW and multiplier on 31 December, and whether it is within
    max_scale (Note says why where not: a farm outside the fleet holding estimate capacity)."""
    import wind_fleet

    real, added, reg = _per_farm_year(df, country, years)
    if real.empty:
        return pd.DataFrame(columns=CHECK_COLUMNS)
    own = _mw(real)
    mult = np.full((len(real), len(added.columns)), np.nan)
    for j, y in enumerate(added.columns):
        on = wind_fleet.operating_on(real, f"{int(y)}-12-31")
        a = added[y].to_numpy(float)
        mult[:, j] = np.where(on | (a > 0), (np.where(on, own, 0.0) + a) / own, np.nan)
    keep = np.isfinite(mult).any(axis=1)
    j = np.where(keep, np.nanargmax(np.where(np.isfinite(mult), mult, -np.inf), axis=1), 0)
    best = mult[np.arange(len(real)), j]
    imp = fp.imputed_mask(real)
    out = pd.DataFrame({"Region": reg.loc[real.index].to_numpy(), ID_COL: real[ID_COL].to_numpy(),
                        "Project Name": real["Project Name"].to_numpy() if "Project Name" in real.columns else None,
                        "Phase Name": real["Phase Name"].to_numpy() if "Phase Name" in real.columns else None,
                        "Capacity (MW)": own, fp.IMPUTED_COL: imp, "Start year": real["Start year"].to_numpy(),
                        "Largest added (MW)": added.max(axis=1).to_numpy(), "Largest multiplier": best,
                        "Year of largest": np.array(added.columns)[j], "Cap": max_scale})
    out["Within cap"] = out["Largest multiplier"] <= max_scale + 1e-6
    ever = wind_fleet.ever_in_operation(real)
    out["Note"] = np.where(out["Within cap"], "", np.where(ever, "above the cap", "not in the fleet, holds estimate capacity"))
    return out[keep].reset_index(drop=True)[CHECK_COLUMNS]
