"""Synthetic retired wind farms for the years before a national register started.

A register such as MaStR (Germany, 2019) lists the turbines in operation when it started and
everything built since; turbines shut down before then are mostly missing, so the register's
fleet is short of the official installed capacity in earlier years. This module adds synthetic
retired farms that close that gap. It needs only the source's standard farm table
(fleet_sources.py) and the official capacity table (data/official_wind_capacity.csv), so any
wind source can use it: FleetSource.history holds a SyntheticHistory, and
fleet_sources.apply_fleet_sources() appends the rows where config.WIND_SYNTHETIC_HISTORY is on
for the country.

Method (build_history)
----------------------
1. Gap. G(y) = official onshore capacity on 31 December of y minus the source's onshore capacity
   in operation that day (wind_fleet.operating_on), for every year from the first official year
   to last_year (the register's start). Official values: Area == area, year-end values (1 January
   read as 31 December of the year before), onshore; per year the first source of
   official_sources that has one.
2. Fit. F = least-squares non-increasing fit of G (isotonic regression, pool-adjacent-violators)
   from the peak year p on, clipped at 0. p is peak_year if set; otherwise the official year
   whose model (steps 3-4) fits G best (least squares over all official years). Taking the
   largest G as the peak would follow noise when G is flat (Germany: 2002-2009 within ±130 MW).
3. Build. F(p) MW are built in or before p. With pre_peak = "weights", they are split over the
   build years in proportion to the source's onshore capacity commissioned in each year (every
   row with a start, including rows ended since), so the synthetic capacity in year y <= p is
   F(p) x (share commissioned by y). With pre_peak = "gap" (step 15, Germany), the synthetic
   capacity on 31 December of each official year before p is a least-squares non-decreasing fit
   of G over those years (clipped to [0, F(p)]): the builds are its year-to-year steps, the rest
   up to F(p) is built in p, and what stands at the first official year is split over the
   earlier build years by the commissioning shape.
4. Removal. R(y) = F(y-1) - F(y) for p < y < last_year; what is left, F(last_year - 1), is
   removed in last_year, so no synthetic farm runs after 1 July of last_year and none is in
   the 2025 fleet. Removals take the oldest build cohorts first. Start and end dates are 1 July.
5. Space. The cells (cell_deg degrees) are weighted by the source's onshore capacity that
   survives (in operation in December of wind_fleet.FLEET_YEAR) and was commissioned before
   location_before; a cell's position is the capacity-weighted mean of those rows. Cohorts
   (build year, removal year) below quantum_mw / 2 first join the cohort of the same removal year
   with the nearest build year. Each cohort is then cut into pieces of about quantum_mw, and the
   pieces are placed by a low-discrepancy sequence over the cumulative cell weights (allocate):
   every cohort is spread over the country, each cell's total follows its weight to within about
   one piece, and the row count stays near total MW / quantum_mw (a few hundred). Splitting every
   cohort over every cell instead would give one row per cell and cohort (thousands of rows of a
   few MW or less).
6. Attributes. Hub height and rotor diameter: capacity-weighted means of the source's onshore
   rows commissioned in the build year (nearest year with data otherwise). Start year = build
   year (it selects the turbine); Status "retired" with End date and Retired year; Installation
   Type "Onshore"; Source = label; GEM phase ID "<id_prefix><cell>:<build>:<removal>".

pandas and numpy only.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

ID_COL = "GEM phase ID"
STATUS = "retired"
MID_YEAR = "07-01"


@dataclass(frozen=True)
class SyntheticHistory:
    """How to build synthetic retired farms for one country (see the module docstring).

    area: the Area of the official values (e.g. "DE"); official_sources: Source prefixes in
    order of preference per year. id_prefix (e.g. "SYNTH_DE:") and label (Source) mark the rows.
    """
    country: str
    area: str
    id_prefix: str
    label: str
    official_sources: tuple[str, ...] = ("Energy-Charts",)
    last_year: int = 2019
    peak_year: int | None = None
    cell_deg: float = 0.25
    location_before: int = 2003
    quantum_mw: float = 10.0
    project_name: str = "Synthetic retired wind farms"
    pre_peak: str = "weights"   # "weights" or "gap" (module docstring, step 3)


@dataclass
class Schedule:
    """The fitted history. Series are indexed by year.

    gap: G over the official years; fit: F from the peak year on; build: MW built per year;
    removal: MW removed per year; pairs: DataFrame (build, removal, MW); synthetic: synthetic MW
    in operation on 31 December of each year; peak_year; sse: misfit per candidate peak year.
    """
    gap: pd.Series
    fit: pd.Series
    build: pd.Series
    removal: pd.Series
    pairs: pd.DataFrame
    synthetic: pd.Series
    peak_year: int
    sse: pd.Series = field(default_factory=lambda: pd.Series(dtype=float))


# ------------------------------------------------------------------------------------ fit

def isotonic_nonincreasing(y, w=None) -> np.ndarray:
    """Least-squares non-increasing fit of y (weights w), by pool-adjacent-violators."""
    y = np.asarray(y, dtype=float)
    w = np.ones_like(y) if w is None else np.asarray(w, dtype=float)
    means: list[float] = []
    weights: list[float] = []
    counts: list[int] = []
    for yi, wi in zip(y, w):
        means.append(float(yi))
        weights.append(float(wi))
        counts.append(1)
        while len(means) > 1 and means[-2] < means[-1]:
            m2, w2, c2 = means.pop(), weights.pop(), counts.pop()
            m1, w1, c1 = means.pop(), weights.pop(), counts.pop()
            means.append((m1 * w1 + m2 * w2) / (w1 + w2))
            weights.append(w1 + w2)
            counts.append(c1 + c2)
    return np.repeat(np.array(means, dtype=float), counts)


# ------------------------------------------------------------------------------------ schedule

PRE_PEAK_MODES = ("weights", "gap")


def isotonic_nondecreasing(y, w=None) -> np.ndarray:
    """Least-squares non-decreasing fit of y (weights w)."""
    return -isotonic_nonincreasing(-np.asarray(y, dtype=float), w)


def _pre_peak_cum(gap: pd.Series, peak: int, peak_mw: float) -> pd.Series | None:
    """pre_peak = "gap": synthetic MW on 31 December of each year from the first official year to
    peak - 1 (non-decreasing fit of G, clipped to [0, peak_mw]; years without a value keep the
    previous year's); None if no official year lies before the peak."""
    pre = gap[gap.index < peak]
    if pre.empty:
        return None
    cum = pd.Series(np.clip(isotonic_nondecreasing(pre.to_numpy()), 0.0, max(peak_mw, 0.0)), index=pre.index)
    return cum.reindex(range(int(pre.index.min()), peak)).ffill()


def _model(gap: pd.Series, weights: pd.Series, last_year: int, peak: int,
           pre_peak: str = "weights") -> tuple[pd.Series, pd.Series]:
    """(fit F from peak on, synthetic MW on 31 December of every gap year) for one peak year."""
    if pre_peak not in PRE_PEAK_MODES:
        raise ValueError(f"pre_peak must be one of {PRE_PEAK_MODES}, got {pre_peak!r}")
    after = gap[gap.index >= peak]
    fit = pd.Series(np.clip(isotonic_nonincreasing(after.to_numpy()), 0.0, None), index=after.index)
    # Years without an official value keep the previous year's fit (still non-increasing).
    fit = fit.reindex(range(peak, int(after.index.max()) + 1)).ffill()
    w = weights[weights.index <= peak]
    total = float(w.sum())
    cum = _pre_peak_cum(gap, peak, float(fit.iloc[0])) if pre_peak == "gap" else None
    synth = pd.Series(0.0, index=gap.index)
    for y in gap.index:
        if y < peak:
            if cum is not None:
                synth[y] = float(cum[y])
            else:
                synth[y] = float(fit.iloc[0]) * float(w[w.index <= y].sum()) / total if total > 0 else 0.0
        elif y < last_year:
            synth[y] = float(fit[y])
    return fit, synth


def choose_peak(gap: pd.Series, weights: pd.Series, last_year: int,
                pre_peak: str = "weights") -> tuple[int, pd.Series]:
    """(peak year with the smallest squared misfit of the model to the gap, misfit per candidate)."""
    sse = {}
    for p in gap.index:
        if p >= last_year or float(weights[weights.index <= p].sum()) <= 0:
            continue
        _, synth = _model(gap, weights, last_year, int(p), pre_peak)
        sse[int(p)] = float(((synth - gap) ** 2).sum())
    if not sse:
        raise ValueError("no candidate peak year: no build weights before last_year")
    sse = pd.Series(sse)
    return int(sse.idxmin()), sse


def schedule(gap: pd.Series, build_weights: pd.Series, last_year: int, peak_year: int | None = None,
             pre_peak: str = "weights") -> Schedule:
    """Fit, build, removal and cohort pairs (oldest removed first) from the gap series.

    gap: G per year (official years up to last_year, ascending). build_weights: capacity
    commissioned per year (any years; only those up to the peak are used). pre_peak: how the
    build before the peak is shaped (module docstring, step 3).
    """
    gap = gap.sort_index().astype(float)
    gap.index = gap.index.astype(int)
    weights = build_weights.sort_index().astype(float)
    weights.index = weights.index.astype(int)
    weights = weights[weights > 0]
    if peak_year is None:
        peak, sse = choose_peak(gap, weights, last_year, pre_peak)
    else:
        peak, sse = int(peak_year), pd.Series(dtype=float)
    fit, synth = _model(gap, weights, last_year, peak, pre_peak)
    peak_mw = float(fit.iloc[0])
    w = weights[weights.index <= peak]
    build = (w / w.sum() * peak_mw) if w.sum() > 0 else w * 0.0
    cum = _pre_peak_cum(gap, peak, peak_mw) if pre_peak == "gap" else None
    if cum is not None:
        # Before the first official year y0: what stands at y0, by the commissioning shape; then
        # the steps of the fit; the rest up to F(peak) in the peak year.
        y0 = int(cum.index.min())
        w0 = w[w.index <= y0]
        steps = {}
        if float(w0.sum()) > 0:
            steps.update((w0 / w0.sum() * float(cum[y0])).to_dict())
        else:
            steps[y0] = float(cum[y0])
        for y in range(y0 + 1, peak):
            steps[y] = steps.get(y, 0.0) + float(cum[y] - cum[y - 1])
        steps[peak] = steps.get(peak, 0.0) + peak_mw - float(cum.iloc[-1])
        build = pd.Series(steps, dtype=float).sort_index()
        build = build[build > 1e-9]

    full = fit.reindex(range(peak, last_year + 1)).ffill()
    removal = {}
    for y in range(peak + 1, last_year + 1):
        prev = float(full[y - 1])
        removal[y] = prev - float(full[y]) if y < last_year else prev
    removal = pd.Series(removal, dtype=float)

    remaining = build.copy()
    pairs = []
    for y, need in removal.items():
        last = y == last_year
        for b in remaining.index:
            if remaining[b] <= 1e-9:
                continue
            take = remaining[b] if last else min(remaining[b], need)
            if take <= 1e-9:
                break
            pairs.append({"build": int(b), "removal": int(y), "MW": float(take)})
            remaining[b] -= take
            need -= take
            if not last and need <= 1e-9:
                break
    pairs = pd.DataFrame(pairs, columns=["build", "removal", "MW"])
    if len(pairs):
        pairs = pairs.groupby(["build", "removal"], as_index=False)["MW"].sum()
    return Schedule(gap=gap, fit=fit, build=build, removal=removal, pairs=pairs, synthetic=synth,
                    peak_year=peak, sse=sse)


def in_operation_year_end(pairs: pd.DataFrame, years) -> pd.Series:
    """Synthetic MW in operation on 31 December of each year (built by y, removed after y)."""
    return pd.Series({int(y): float(pairs.loc[(pairs["build"] <= y) & (pairs["removal"] > y), "MW"].sum())
                      for y in years})


# ------------------------------------------------------------------------------------ inputs

def _onshore(rows: pd.DataFrame) -> np.ndarray:
    if "Installation Type" not in rows.columns:
        return np.ones(len(rows), dtype=bool)
    return ~rows["Installation Type"].astype(str).str.lower().str.contains("offshore", regex=False).to_numpy()


def official_series(official: pd.DataFrame, area: str, sources, component: str = "onshore",
                    last_year: int | None = None) -> pd.DataFrame:
    """Year-end official values of one area: Year, Official (MW), Source (first of sources per year)."""
    import wind_fleet

    col = {"onshore": "Onshore (MW)", "offshore": "Offshore (MW)", "total": "Total (MW)"}[component]
    o = official[official["Area"] == area].copy()
    if o.empty:
        return pd.DataFrame(columns=["Year", "Official (MW)", "Source"])
    day = o["As of"].map(wind_fleet.fleet_date)
    o = o[(day.dt.month == 12).to_numpy() & (day.dt.day == 31).to_numpy()].assign(Year=day.dt.year)
    out = []
    for year, g in o.groupby("Year"):
        if last_year is not None and year > last_year:
            continue
        for src in sources:
            hit = g[g["Source"].astype(str).str.startswith(src)]
            vals = pd.to_numeric(hit[col], errors="coerce").dropna()
            if len(vals):
                out.append({"Year": int(year), "Official (MW)": float(vals.iloc[0]), "Source": str(hit["Source"].iloc[0])})
                break
    return pd.DataFrame(out, columns=["Year", "Official (MW)", "Source"])


def fleet_year_end(rows: pd.DataFrame, years, onshore: bool = True) -> pd.Series:
    """The rows' onshore (or offshore) MW in operation on 31 December of each year."""
    import wind_fleet

    part = _onshore(rows) if onshore else ~_onshore(rows)
    mw = pd.to_numeric(rows["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy()
    return pd.Series({int(y): float(mw[wind_fleet.operating_on(rows, f"{int(y)}-12-31") & part].sum()) for y in years})


def gap_table(rows: pd.DataFrame, official: pd.DataFrame, spec: SyntheticHistory, component: str = "onshore") -> pd.DataFrame:
    """Year, Official (MW), Source, Fleet (MW), Gap (MW) for the official years up to last_year."""
    off = official_series(official, spec.area, spec.official_sources, component, spec.last_year)
    off["Fleet (MW)"] = fleet_year_end(rows, off["Year"], onshore=component == "onshore").to_numpy() if len(off) else []
    off["Gap (MW)"] = off["Official (MW)"] - off["Fleet (MW)"]
    return off


def build_weights(rows: pd.DataFrame) -> pd.Series:
    """Onshore capacity commissioned per start year, every row that ever operates."""
    import wind_fleet

    first, _, counted = wind_fleet.operating_period(rows)
    ok = _onshore(rows) & counted & ~np.isnat(first)
    years = first[ok].astype("datetime64[Y]").astype(int) + 1970
    mw = pd.to_numeric(rows["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy()[ok]
    return pd.Series(mw).groupby(years).sum().sort_index()


def cell_key(lat, lon, cell_deg: float) -> np.ndarray:
    """'54.25N9.00E': the south-west corner of each point's cell."""
    la = np.floor(np.asarray(lat, float) / cell_deg) * cell_deg
    lo = np.floor(np.asarray(lon, float) / cell_deg) * cell_deg
    return np.array([f"{abs(a):.2f}{'N' if a >= 0 else 'S'}{abs(b):.2f}{'E' if b >= 0 else 'W'}" for a, b in zip(la, lo)],
                    dtype=object)


def cell_weights(rows: pd.DataFrame, cell_deg: float, before_year: int) -> pd.DataFrame:
    """cell, Latitude, Longitude (capacity-weighted mean), weight (sums to 1): surviving onshore
    capacity (in operation in December of wind_fleet.FLEET_YEAR) commissioned before before_year."""
    import wind_fleet

    first, _, _ = wind_fleet.operating_period(rows)
    lat = pd.to_numeric(rows["Latitude"], errors="coerce").to_numpy(dtype=float)
    lon = pd.to_numeric(rows["Longitude"], errors="coerce").to_numpy(dtype=float)
    mw = pd.to_numeric(rows["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy()
    ok = (_onshore(rows) & wind_fleet.in_fleet_2025(rows) & ~np.isnat(first)
          & (first < np.datetime64(f"{before_year:04d}-01-01")) & np.isfinite(lat) & np.isfinite(lon) & (mw > 0))
    if not ok.any():
        raise ValueError(f"no surviving onshore capacity commissioned before {before_year} to place synthetic farms")
    t = pd.DataFrame({"cell": cell_key(lat[ok], lon[ok], cell_deg), "w": mw[ok], "wlat": mw[ok] * lat[ok],
                      "wlon": mw[ok] * lon[ok]})
    g = t.groupby("cell", sort=True).sum()
    return pd.DataFrame({"cell": g.index, "Latitude": g["wlat"] / g["w"], "Longitude": g["wlon"] / g["w"],
                         "weight": g["w"] / g["w"].sum()}).reset_index(drop=True)


GOLDEN = (np.sqrt(5.0) - 1.0) / 2.0


def merge_small_pairs(pairs: pd.DataFrame, min_mw: float) -> pd.DataFrame:
    """Cohorts below min_mw join the cohort with the same removal year and the nearest build year
    (the earlier on ties) that is at least min_mw, where there is one. Removal years, and so the
    totals from the first removal on, are unchanged; only the build year of small cohorts moves."""
    out = pairs.copy()
    for y, g in pairs.groupby("removal"):
        big = g[g["MW"] >= min_mw]
        if big.empty:
            continue
        for i in g.index[g["MW"] < min_mw]:
            j = big.index[int(np.argmin(np.abs(big["build"].to_numpy() - g.at[i, "build"])))]
            out.at[j, "MW"] += out.at[i, "MW"]
            out = out.drop(index=i)
    return out.groupby(["build", "removal"], as_index=False)["MW"].sum()


def allocate(pairs: pd.DataFrame, cells: pd.DataFrame, quantum_mw: float) -> pd.DataFrame:
    """One row per cell and cohort: cell, Latitude, Longitude, build, removal, MW.

    Each cohort is cut into n = max(1, round(MW / quantum_mw)) equal pieces. Piece k of all
    cohorts (in order) goes to the cell at u_k = frac((k + 0.5) x golden ratio) of the cumulative
    cell weights (cells in key order): a low-discrepancy sequence, so every cohort is spread over
    the country and each cell's total follows its weight to within about one piece. The MW of
    every cohort is kept exactly; pieces of one cohort in one cell are summed.
    """
    cum = np.cumsum(cells["weight"].to_numpy(dtype=float))
    cum /= cum[-1]
    out = []
    k = 0
    for _, p in pairs.iterrows():
        n = max(1, int(round(p["MW"] / quantum_mw)))
        u = np.mod((np.arange(k, k + n) + 0.5) * GOLDEN, 1.0)
        k += n
        idx, counts = np.unique(np.minimum(np.searchsorted(cum, u, side="right"), len(cum) - 1), return_counts=True)
        for i, c in zip(idx, counts):
            out.append({"cell": cells["cell"].iloc[i], "Latitude": float(cells["Latitude"].iloc[i]),
                        "Longitude": float(cells["Longitude"].iloc[i]), "build": int(p["build"]),
                        "removal": int(p["removal"]), "MW": float(p["MW"]) * c / n})
    return pd.DataFrame(out, columns=["cell", "Latitude", "Longitude", "build", "removal", "MW"])


def turbine_attributes(rows: pd.DataFrame, years) -> pd.DataFrame:
    """Hub height and rotor diameter per build year: capacity-weighted means of the onshore rows
    commissioned that year (every row with a start); years without data take the nearest year's."""
    import wind_fleet

    first, _, _ = wind_fleet.operating_period(rows)
    ok = _onshore(rows) & ~np.isnat(first)
    t = pd.DataFrame({"year": first[ok].astype("datetime64[Y]").astype(int) + 1970,
                      "mw": pd.to_numeric(rows["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy()[ok]})
    out = pd.DataFrame(index=pd.Index([int(y) for y in years], name="year"))
    for col in ("Hub height (m)", "Rotor diameter (m)"):
        v = pd.to_numeric(rows[col], errors="coerce").to_numpy()[ok] if col in rows.columns else np.full(int(ok.sum()), np.nan)
        good = np.isfinite(v) & (t["mw"].to_numpy() > 0)
        sub = t[good].assign(v=v[good])
        means = (sub["v"] * sub["mw"]).groupby(sub["year"]).sum() / sub["mw"].groupby(sub["year"]).sum()
        vals = []
        for y in out.index:
            if not len(means):
                vals.append(np.nan)
            else:
                k = means.index.to_numpy()
                vals.append(float(means.iloc[int(np.argmin(np.abs(k - y)))]))  # ties: the earlier year
        out[col] = vals
    return out


# ------------------------------------------------------------------------------------ rows

def synthetic_rows(alloc: pd.DataFrame, attrs: pd.DataFrame, spec: SyntheticHistory) -> pd.DataFrame:
    """The standard wind table of the synthetic farms."""
    if alloc.empty:
        return pd.DataFrame(columns=["Country/Area", ID_COL])
    a = alloc.reset_index(drop=True)
    ids = spec.id_prefix + a["cell"] + ":" + a["build"].astype(str) + ":" + a["removal"].astype(str)
    return pd.DataFrame({
        "Country/Area": spec.country,
        "Project Name": spec.project_name + " " + a["cell"],
        "Phase Name": a["build"].astype(str) + "-" + a["removal"].astype(str),
        "Capacity (MW)": a["MW"].astype(float),
        "Status": STATUS,
        "Start year": a["build"].astype(float),
        "Retired year": a["removal"].astype(float),
        "Latitude": a["Latitude"].astype(float),
        "Longitude": a["Longitude"].astype(float),
        "Installation Type": "Onshore",
        ID_COL: ids,
        "Start date": pd.to_datetime(a["build"].astype(str) + "-" + MID_YEAR),
        "End date": pd.to_datetime(a["removal"].astype(str) + "-" + MID_YEAR),
        "Hub height (m)": attrs.loc[a["build"], "Hub height (m)"].to_numpy(),
        "Rotor diameter (m)": attrs.loc[a["build"], "Rotor diameter (m)"].to_numpy(),
        "Turbine model": None,
        "Number of turbines": np.nan,
        "Source": spec.label,
        "Source ID": ids,
    })


@dataclass
class HistoryReport:
    gap: pd.DataFrame
    offshore_gap: pd.DataFrame
    schedule: Schedule
    cells: pd.DataFrame
    pairs: pd.DataFrame        # the cohorts after merge_small_pairs (what the rows hold)
    allocation: pd.DataFrame


def build_history(rows: pd.DataFrame, official: pd.DataFrame, spec: SyntheticHistory) -> tuple[pd.DataFrame, HistoryReport]:
    """(synthetic standard rows, report) for one country's source rows (standardized)."""
    rows = rows[rows["Country/Area"] == spec.country] if "Country/Area" in rows.columns else rows
    gaps = gap_table(rows, official, spec, "onshore")
    if gaps.empty:
        raise ValueError(f"{spec.country}: no official onshore values for area {spec.area} "
                         f"from {list(spec.official_sources)} up to {spec.last_year}")
    sched = schedule(gaps.set_index("Year")["Gap (MW)"], build_weights(rows), spec.last_year, spec.peak_year,
                     spec.pre_peak)
    cells = cell_weights(rows, spec.cell_deg, spec.location_before)
    pairs = merge_small_pairs(sched.pairs, spec.quantum_mw / 2) if len(sched.pairs) else sched.pairs
    alloc = allocate(pairs, cells, spec.quantum_mw)
    attrs = turbine_attributes(rows, sorted(set(sched.pairs["build"])) if len(sched.pairs) else [])
    out = synthetic_rows(alloc, attrs, spec)
    report = HistoryReport(gap=gaps, offshore_gap=gap_table(rows, official, spec, "offshore"), schedule=sched,
                           cells=cells, pairs=pairs, allocation=alloc)
    return out, report
