"""Where estimated capacity goes (step 6b): undated real farms first, a cap per farm, then grid points.

Shared by wind_regional_scaling.py and pv_regional_scaling.py. Configured per country and technology
(config.WIND_PLACEMENT: every country with wind regional scaling, cap 2; config.PV_PLACEMENT: Italy
by name and, through the "*" entry (ALL, step 11), every other country whose PV is scaled after the
TZ drop, cap 3); a country that is not covered keeps the step-6 placement. pandas and numpy only.

Step 11: PV's like-for-like and official-shape paths and the regional path of Spain and the
Netherlands multiplied their remaining farms by up to 387 (Estonia; Croatia 151). They now give only
the capacity per region and month, which is placed as below (pv_regional_scaling, step 5); every
total stays that of the path.

Why: step 6 added a region's missing capacity at its dated farms only, in proportion to their
capacity. Real farms without a start date stayed out of every fleet (Italy: 82 wind rows, 2 195 MW;
71 % of GEM's utility PV), so the added capacity piled up on a few dated farms (Calabria: 316 MW of
PV on one 1 MW farm). The regional and national totals stay exactly those of step 6; only where the
capacity sits, and when the undated real farms start, change.

1. Undated real farms first (impute). Within a region, the room for real farms at step t is
   R(t) = what step 6 added there (wind: A_r(y) at 31 December; PV: target(t) minus the dated
   rows in operation, per month). The region's undated operating farms (with coordinates and
   capacity) get a start, one at a time, largest first: the earliest step s such that the farms
   already imputed plus this one fit under R(t) at every step t >= s (a farm never retires, so the
   whole suffix must fit). A farm that fits at no step is left out (reported) and stays undated,
   outside every fleet. GEM's own hints come first (start_hints): a phase numbered n cannot start
   before a dated phase < n of the same project (same GEM location ID, else project name) and not
   before an undated one (which is then imputed first); a repowering phase ("RP...") not before
   its project's old phase ended (else started). GEM has no announced or construction year. The
   start is 1 July of the year (wind: the step-6 removals are on 30 June, so a farm replaces
   estimate capacity without a gap) or the first day of the month (PV, monthly targets). The rows
   keep their capacity and location and get IMPUTED_COL = True and "; start year imputed (CERFRES)"
   appended to Source.
2. Then the remaining gap, spread over the region's real farms (dated and imputed) in proportion to
   their capacity, with a cap per farm: the added capacity at a farm is at most (max_scale - 1)
   times its own capacity (default max_scale 2: at most doubled). Overflow goes to the other farms
   of the region that still have room. Because the cap is proportional to capacity, a proportional
   share hits every farm's cap at the same time; so PV (a multiplier per region and month) takes
   k = min(target / W, max_scale) for every farm, and wind (pieces of about 10 MW) takes a piece
   only up to a farm's remaining room and draws the rest from farms with room left.
3. Overflow beyond every farm's cap (the rule chosen): grid points inside the region. The grid is
   the country's populated cells of grid_deg (0.25 degrees; WorldPop 2026, the rasters used for the
   distributed PV grid) at their population-weighted centroid; a cell belongs to the region of its
   nearest anchor (a farm row whose place names map to a region, or a region capital: regions.py
   has no polygons, as GISCO's were not adopted). Weights: PV by population (as distributed PV);
   wind by the density of the region's real farms in operation (a Gaussian kernel of sigma_km over
   their capacity), uniform over the region's cells where it has no farm in operation. A region with
   no cell takes its capital (step 6's rule). Without cells (tests, a country without a raster) the
   cells of the region's own farms (0.25 degree boxes, capacity-weighted) stand in.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping

import numpy as np
import pandas as pd

IMPUTED_COL = "Start year imputed (CERFRES)"
IMPUTED_NOTE = "start year imputed (CERFRES)"
GRID_PREFIX = "grid:"
ALL = "*"   # config.PV_PLACEMENT: the entry of every scaled country without its own (step 11)
KNOWN_KEYS = {"impute_undated", "max_scale", "grid_deg", "sigma_km"}
GOLDEN = (np.sqrt(5.0) - 1.0) / 2.0
EPS = 1e-6


@dataclass(frozen=True)
class PlacementSpec:
    """impute_undated: bring in undated real farms first; max_scale: largest (own + added) / own
    capacity at a farm; grid_deg: grid cell size for the overflow; sigma_km: wind farm-density
    kernel."""
    impute_undated: bool = True
    max_scale: float = 2.0
    grid_deg: float = 0.25
    sigma_km: float = 20.0

    @property
    def cap_ratio(self) -> float:
        return self.max_scale - 1.0


def entry_for(placement: Mapping | None, country: str) -> Mapping | None:
    """The placement entry of country: its own, else the ALL ("*") entry, else None."""
    if not placement:
        return None
    return placement.get(country, placement.get(ALL))


def spec_from_config(country: str, entry: Mapping | None, what: str = "placement") -> PlacementSpec | None:
    """A spec from a config entry ({} gives the defaults); None stays None (step-6 placement)."""
    if entry is None:
        return None
    extra = sorted(set(entry) - KNOWN_KEYS)
    if extra:
        raise ValueError(f"config {what}[{country!r}]: unknown keys {extra}")
    spec = PlacementSpec(impute_undated=bool(entry.get("impute_undated", True)),
                         max_scale=float(entry.get("max_scale", 2.0)),
                         grid_deg=float(entry.get("grid_deg", 0.25)),
                         sigma_km=float(entry.get("sigma_km", 20.0)))
    if not spec.max_scale >= 1.0:
        raise ValueError(f"config {what}[{country!r}]: max_scale must be at least 1")
    return spec


# ------------------------------------------------------------------------------------ hints

def _year(df: pd.DataFrame, date_col: str, year_col: str) -> np.ndarray:
    d = pd.to_datetime(df[date_col], errors="coerce") if date_col in df.columns else pd.Series(pd.NaT, index=df.index)
    y = pd.to_numeric(df[year_col], errors="coerce") if year_col in df.columns else pd.Series(np.nan, index=df.index)
    return np.where(d.notna(), d.dt.year.astype(float), y.to_numpy(dtype=float))


def phase_key(name) -> tuple[str, int | None, bool]:
    """(prefix, number, repowering) of a GEM phase name: "Nord 2" -> ("NORD", 2, False),
    "2" -> ("", 2, False), "RP1" -> ("RP", 1, True), "--" -> ("", None, False)."""
    s = "" if name is None or (isinstance(name, float) and np.isnan(name)) else str(name).strip()
    if s in ("", "--", "nan"):
        return "", None, False
    rp = bool(re.match(r"(?i)^(rp|repower)", s))
    m = re.search(r"\d+", s)
    num = int(m.group()) if m else None
    prefix = "RP" if rp else re.sub(r"\s+", " ", re.sub(r"\d+", " ", s)).strip().upper()
    return prefix, num, rp


HINT_COLUMNS = ["lower", "pred", "hint"]


def start_hints(rows: pd.DataFrame, undated: np.ndarray) -> pd.DataFrame:
    """Per undated row (index labels of rows[undated]): lower (earliest start year, NaN if none),
    pred (label of an undated phase of the same project that must start first, else None) and hint
    (text). Projects: same GEM location ID, else same Project Name, within one country."""
    undated = np.asarray(undated, dtype=bool)
    out = pd.DataFrame(index=rows.index[undated], columns=HINT_COLUMNS, dtype=object)
    out["lower"] = np.nan
    out["pred"] = None
    out["hint"] = ""
    if not undated.any():
        return out
    loc = rows["GEM location ID"] if "GEM location ID" in rows.columns else pd.Series(None, index=rows.index)
    proj = rows["Project Name"] if "Project Name" in rows.columns else pd.Series("", index=rows.index)
    country = rows["Country/Area"] if "Country/Area" in rows.columns else pd.Series("", index=rows.index)
    group = [f"{c}|L|{l}" if isinstance(l, str) and l.strip() else f"{c}|P|{p}" for c, l, p in zip(country, loc, proj)]
    group = pd.Series(group, index=rows.index)
    start = pd.Series(_year(rows, "Start date", "Start year"), index=rows.index)
    end = pd.Series(_year(rows, "End date", "Retired year"), index=rows.index)
    phase = rows["Phase Name"] if "Phase Name" in rows.columns else pd.Series("--", index=rows.index)
    keys = {i: phase_key(p) for i, p in zip(rows.index, phase)}
    und = set(rows.index[undated])
    for g, idx in group[group.isin(set(group[undated]))].groupby(group).groups.items():
        members = list(idx)
        for u in [i for i in members if i in und]:
            pre, num, rp = keys[u]
            lower, pred, hint = np.nan, None, []
            others = [i for i in members if i != u]
            if rp:
                old = [i for i in others if not keys[i][2] and np.isfinite(start[i])]
                if old:
                    vals = [end[i] if np.isfinite(end[i]) else start[i] for i in old]
                    lower = float(max(vals))
                    hint.append(f"repowering: not before {int(lower)} (old phase ended or started)")
            elif num is not None:
                earlier = [i for i in others if keys[i][0] == pre and keys[i][1] is not None and keys[i][1] < num
                           and not keys[i][2]]
                dated = [i for i in earlier if np.isfinite(start[i])]
                if dated:
                    lower = float(max(start[i] for i in dated))
                    hint.append(f"phase {num}: not before phase(s) {sorted(keys[i][1] for i in dated)} ({int(lower)})")
                open_ = [i for i in earlier if i in und]
                if open_:
                    pred = max(open_, key=lambda i: (keys[i][1], str(i)))
                    hint.append(f"phase {num}: after undated phase {keys[pred][1]}")
            out.at[u, "lower"] = lower
            out.at[u, "pred"] = pred
            out.at[u, "hint"] = "; ".join(hint)
    out["lower"] = pd.to_numeric(out["lower"], errors="coerce")
    return out


# ------------------------------------------------------------------------------------ imputation

def impute(cap: pd.Series, room: np.ndarray, lower: pd.Series | None = None, pred: pd.Series | None = None,
           tol: float = EPS) -> tuple[pd.Series, np.ndarray]:
    """Earliest-fit starts on a discrete time axis (module docstring, step 1).

    cap: MW per candidate (index labels); room: what the real undated farms may fill at each step
    (NaN: not allowed, e.g. before the first target); lower: earliest step per label (default 0);
    pred: label that must be placed first (its step is a lower bound). Largest first (label order on
    ties), predecessors before their successors. Returns (start step per label, -1 where it fits
    nowhere; the capacity placed per step)."""
    room = np.asarray(room, dtype=float)
    n = len(room)
    free = np.where(np.isfinite(room), room, -np.inf)
    used = np.zeros(n)
    start = pd.Series(-1, index=cap.index, dtype=int)
    done: set = set()
    lower = pd.Series(0, index=cap.index) if lower is None else lower.reindex(cap.index).fillna(0)
    pred = pd.Series(None, index=cap.index, dtype=object) if pred is None else pred.reindex(cap.index)

    def place(label, stack=()):
        if label in done or label in stack:
            return
        p = pred.get(label)
        lo = int(max(0, lower.get(label, 0)))
        if p is not None and isinstance(p, (str, int, np.integer)) and p in cap.index:
            place(p, stack + (label,))
            if start[p] >= 0:
                lo = max(lo, int(start[p]))
        c = float(cap[label])
        left = free - used
        # suffix minimum: the farm fits from step s if it fits at every later step
        smin = np.minimum.accumulate(left[::-1])[::-1]
        ok = np.where((np.arange(n) >= lo) & (smin >= c - tol))[0]
        if len(ok):
            s = int(ok[0])
            start[label] = s
            used[s:] += c
        done.add(label)

    order = sorted(cap.index, key=lambda i: (-float(cap[i]), str(i)))
    for label in order:
        place(label)
    return start, used


def mark_imputed(rows: pd.DataFrame, starts: Mapping, note: str = IMPUTED_NOTE) -> pd.DataFrame:
    """A copy of rows with Start date / Start year set for the labels in starts (label ->
    Timestamp), IMPUTED_COL True there (False elsewhere) and note appended to their Source."""
    out = rows.copy()
    if IMPUTED_COL not in out.columns:
        out[IMPUTED_COL] = False
    out[IMPUTED_COL] = out[IMPUTED_COL].astype(object).where(out[IMPUTED_COL].notna(), False).astype(bool)
    if not starts:
        return out
    labels = list(starts)
    days = pd.to_datetime(pd.Series([starts[k] for k in labels], index=labels))
    if "Start date" not in out.columns:
        out["Start date"] = pd.Series(pd.NaT, index=out.index, dtype="datetime64[ns]")
    out["Start date"] = pd.to_datetime(out["Start date"], errors="coerce")
    out.loc[labels, "Start date"] = days.to_numpy()
    out.loc[labels, "Start year"] = days.dt.year.astype(float).to_numpy()
    out.loc[labels, IMPUTED_COL] = True
    if "Source" in out.columns:
        src = out.loc[labels, "Source"].astype(object)
        out.loc[labels, "Source"] = [f"{s}; {note}" if isinstance(s, str) and s else note for s in src]
    return out


def imputed_mask(df: pd.DataFrame) -> np.ndarray:
    if IMPUTED_COL not in df.columns:
        return np.zeros(len(df), dtype=bool)
    return df[IMPUTED_COL].astype(object).where(df[IMPUTED_COL].notna(), False).astype(bool).to_numpy()


# ------------------------------------------------------------------------------------ grid

def haversine_km(lat1, lon1, lat2, lon2) -> np.ndarray:
    lat1, lon1, lat2, lon2 = (np.radians(np.asarray(v, dtype=float)) for v in (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))


def cell_key(lat, lon, deg: float) -> np.ndarray:
    la = np.floor(np.asarray(lat, float) / deg) * deg
    lo = np.floor(np.asarray(lon, float) / deg) * deg
    return np.array([f"{abs(a):.2f}{'N' if a >= 0 else 'S'}{abs(b):.2f}{'E' if b >= 0 else 'W'}" for a, b in zip(la, lo)],
                    dtype=object)


CELL_COLUMNS = ["cell", "Latitude", "Longitude", "population"]


def aggregate_cells(lat, lon, weight, deg: float) -> pd.DataFrame:
    """Points (e.g. 1 km population pixels) summed into deg cells: cell, Latitude, Longitude (the
    weighted centroid), population (the summed weight)."""
    lat, lon, w = (np.asarray(v, dtype=float) for v in (lat, lon, weight))
    ok = np.isfinite(lat) & np.isfinite(lon) & np.isfinite(w) & (w > 0)
    if not ok.any():
        return pd.DataFrame(columns=CELL_COLUMNS)
    t = pd.DataFrame({"cell": cell_key(lat[ok], lon[ok], deg), "w": w[ok], "wl": w[ok] * lat[ok], "wo": w[ok] * lon[ok]})
    g = t.groupby("cell", sort=True).sum()
    return pd.DataFrame({"cell": g.index, "Latitude": g["wl"] / g["w"], "Longitude": g["wo"] / g["w"],
                         "population": g["w"]}).reset_index(drop=True)


def region_of_cells(cells: pd.DataFrame, anchors: pd.DataFrame) -> pd.Series:
    """Region of each cell: that of its nearest anchor (Latitude, Longitude, Region)."""
    a = anchors.dropna(subset=["Latitude", "Longitude", "Region"])
    if cells.empty or a.empty:
        return pd.Series(None, index=cells.index, dtype=object)
    alat, alon = a["Latitude"].to_numpy(float), a["Longitude"].to_numpy(float)
    reg = a["Region"].to_numpy(dtype=object)
    out = []
    for la, lo in zip(cells["Latitude"].to_numpy(float), cells["Longitude"].to_numpy(float)):
        out.append(reg[int(np.argmin(haversine_km(la, lo, alat, alon)))])
    return pd.Series(out, index=cells.index, dtype=object)


def anchors(rows: pd.DataFrame, country: str) -> pd.DataFrame:
    """Latitude, Longitude, Region: the rows whose place names map to a region (no nearest-row
    filling), plus the region capitals."""
    import regions as regions_mod

    cols = [rows[c] if c in rows.columns else pd.Series(None, index=rows.index, dtype=object)
            for c in regions_mod.NAME_COLUMNS]
    reg = [regions_mod.code_for(country, *names) for names in zip(*cols)]
    a = pd.DataFrame({"Latitude": pd.to_numeric(rows["Latitude"], errors="coerce").to_numpy(),
                      "Longitude": pd.to_numeric(rows["Longitude"], errors="coerce").to_numpy(), "Region": reg})
    caps = [(la, lo, c) for c, (la, lo) in regions_mod.CAPITALS.items() if c in regions_mod.REGIONS.get(country, {})]
    if caps:
        a = pd.concat([a, pd.DataFrame(caps, columns=["Latitude", "Longitude", "Region"])], ignore_index=True)
    return a.dropna(subset=["Latitude", "Longitude", "Region"])


def region_cells(cells: pd.DataFrame | None, rows: pd.DataFrame, country: str) -> pd.DataFrame:
    """cells (CELL_COLUMNS) with Region from the anchors of rows (region_of_cells, anchors)."""
    if cells is None or not len(cells):
        return pd.DataFrame(columns=CELL_COLUMNS + ["Region"])
    out = cells.reset_index(drop=True).copy()
    out["Region"] = region_of_cells(out, anchors(rows, country)).to_numpy()
    return out


def farm_cells(lat, lon, mw, deg: float) -> pd.DataFrame:
    """Stand-in grid where no cells are given: the farms' own deg boxes, capacity-weighted."""
    c = aggregate_cells(lat, lon, mw, deg)
    return c


def density_weights(cells: pd.DataFrame, lat, lon, mw, sigma_km: float) -> np.ndarray:
    """Weights (sum 1) of cells by a Gaussian kernel of sigma_km over farm capacity; uniform where
    there is no farm."""
    n = len(cells)
    if n == 0:
        return np.zeros(0)
    lat, lon, mw = (np.asarray(v, dtype=float) for v in (lat, lon, mw))
    ok = np.isfinite(lat) & np.isfinite(lon) & (mw > 0)
    if not ok.any():
        return np.full(n, 1.0 / n)
    w = np.zeros(n)
    for la, lo, m in zip(lat[ok], lon[ok], mw[ok]):
        d = haversine_km(la, lo, cells["Latitude"].to_numpy(float), cells["Longitude"].to_numpy(float))
        w += m * np.exp(-0.5 * (d / sigma_km) ** 2)
    if w.sum() <= 0:
        return np.full(n, 1.0 / n)
    return w / w.sum()


# ------------------------------------------------------------------------------------ capped pieces

PIECE_COLUMNS = ["cell", "Latitude", "Longitude", "build", "month", "removal", "MW", "kind"]


class LowDiscrepancy:
    """u_k = frac((k + 0.5) x golden ratio), k = 0, 1, ... (synthetic_history.GOLDEN)."""

    def __init__(self, k0: int = 0):
        self.k = k0

    def next(self) -> float:
        u = float(np.mod((self.k + 0.5) * GOLDEN, 1.0))
        self.k += 1
        return u


def _pick(weights: np.ndarray, u: float) -> int:
    cum = np.cumsum(weights)
    cum = cum / cum[-1]
    return int(min(np.searchsorted(cum, u, side="right"), len(cum) - 1))


def place_capped(pairs: pd.DataFrame, farms_for, grid_for, years, quantum_mw: float, cap_ratio: float,
                 start_months) -> pd.DataFrame:
    """Pieces of the cohorts (build, removal, MW) at farms with a cap, the rest on grid points.

    farms_for(build) -> DataFrame cell, Latitude, Longitude, MW (own capacity), until (last year
    in operation on 31 December, NaN if open): the real farms in operation at the end of the build
    year. grid_for(build) -> DataFrame cell, Latitude, Longitude, weight. years: the year axis of
    the cap (31 December). Each cohort is cut into n = max(1, round(MW / quantum)) pieces with
    start_months(n); a piece goes to farms drawn in proportion to their capacity among those with
    room for the whole of its active years (room = cap_ratio x own MW minus what pieces already
    placed there hold in any of those years), each draw taking at most the farm's room; what no
    farm can take goes to one grid point drawn by weight; with no grid point it raises ValueError
    (step 8; the capacity was dropped before). Returns PIECE_COLUMNS (kind "farm" or "grid"),
    pieces of one place, cohort and month summed."""
    years = np.asarray(sorted(int(y) for y in years))
    y0 = int(years[0]) if len(years) else 0
    ny = len(years)
    used: dict[str, np.ndarray] = {}
    out = []
    draws, gdraws = LowDiscrepancy(), LowDiscrepancy()
    for build, g in pairs.sort_values(["build", "removal"], na_position="last").groupby("build", sort=True):
        farms = farms_for(int(build))
        grid = None
        for _, p in g.iterrows():
            mw = float(p["MW"])
            if mw <= EPS:
                continue
            n = max(1, int(round(mw / quantum_mw)))
            months = start_months(n)
            piece = mw / n
            rem_year = p["removal"]
            a = max(0, int(build) - y0)
            b = ny if pd.isna(rem_year) else max(a, min(ny, int(rem_year) - y0))
            for j in range(n):
                rest = piece
                while rest > EPS and len(farms) and b > a:
                    room = np.zeros(len(farms))
                    for i, (cell, own, until) in enumerate(zip(farms["cell"], farms["MW"], farms["until"])):
                        if np.isfinite(until) and (y0 + b - 1) > until:
                            continue          # the farm ends before the piece does
                        u = used.get(cell)
                        held = 0.0 if u is None else float(u[a:b].max())
                        room[i] = max(0.0, cap_ratio * float(own) - held)
                    ok = room > EPS
                    if not ok.any():
                        break
                    w = np.where(ok, farms["MW"].to_numpy(float), 0.0)
                    i = _pick(w, draws.next())
                    take = min(rest, room[i])
                    cell = farms["cell"].iloc[i]
                    used.setdefault(cell, np.zeros(ny))[a:b] += take
                    out.append({"cell": cell, "Latitude": float(farms["Latitude"].iloc[i]),
                                "Longitude": float(farms["Longitude"].iloc[i]), "build": int(build),
                                "month": int(months[j]), "removal": rem_year, "MW": take, "kind": "farm"})
                    rest -= take
                if rest > EPS:
                    if grid is None:
                        grid = grid_for(int(build))
                    if grid is None or not len(grid):
                        # step 8: the capacity used to be dropped here without a word
                        raise ValueError(
                            f"place_capped: {rest:.3f} MW of the cohort built {int(build)} fit no farm (cap "
                            f"{cap_ratio:g} x own MW, {len(farms)} farms) and there is no grid to put it on "
                            "(population cells missing?)")
                    i = _pick(grid["weight"].to_numpy(float), gdraws.next())
                    out.append({"cell": grid["cell"].iloc[i], "Latitude": float(grid["Latitude"].iloc[i]),
                                "Longitude": float(grid["Longitude"].iloc[i]), "build": int(build),
                                "month": int(months[j]), "removal": rem_year, "MW": rest, "kind": "grid"})
    if not out:
        return pd.DataFrame(columns=PIECE_COLUMNS)
    t = pd.DataFrame(out)
    t["removal_key"] = t["removal"].map(lambda v: -1 if pd.isna(v) else int(v))
    agg = t.groupby(["cell", "build", "month", "removal_key", "kind"], as_index=False, sort=True).agg(
        Latitude=("Latitude", "first"), Longitude=("Longitude", "first"), MW=("MW", "sum"))
    agg["removal"] = agg["removal_key"].map(lambda v: np.nan if v < 0 else float(v))
    return agg[PIECE_COLUMNS]
