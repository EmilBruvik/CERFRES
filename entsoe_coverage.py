"""ENTSO-E coverage against Eurostat, and the invalid observations derived from it (step 19).

Coverage (per area, technology and year 2015-2025; `coverage_table`)
--------------------------------------------------------------------
- ENTSO-E: the actual generation per production type as the factors read it (the run's loader,
  `ActualGenerationLoader`; PV = "Solar", Wind = "Wind Onshore" + "Wind Offshore"), hourly means.
  The energy of the hours ENTSO-E reports is scaled to the whole year: E = E_reported x hours of the
  year / reported hours (`scaled_energy_mwh`), as in the benchmark. A year in which ENTSO-E reports
  fewer than MIN_REPORTED_SHARE (50 %) of the hours is `no_entsoe` (its scaled ratio is still given):
  one or two reported hours scaled to a year say nothing about the year (Croatia 2018, Finland's PV
  2022, Latvia's PV 2023). For the zones of Denmark, Norway and Sweden the share is that of the
  country (reported hours of all its zones over their hours). The share is given with every value
  (`entsoe_reported_share`, the area's own).
- Eurostat: nrg_bal_peh, gross electricity production (GEP), GWh: RA420 (solar photovoltaic) for PV,
  RA300 (wind) for wind. Eurostat is national and has no onshore/offshore split in this dataset, so
  "Wind", "Wind Onshore" and "Wind Offshore" all get the total-wind value, and the bidding zones of
  Denmark, Norway and Sweden get their country's value: the ratio is the sum of the country's zones
  over Eurostat (`AREA_COUNTRY`). A missing value or a value <= 0 is `no_eurostat`: a Eurostat zero
  is never taken as real generation (Romania's PV of 2023, for example).
- ratio = E / Eurostat; status `low` below 1 - COVERAGE_TOLERANCE, `high` above 1 + COVERAGE_TOLERANCE,
  else `ok` (`coverage_status`). COVERAGE_TOLERANCE (0.20) is the benchmark's usability limit
  (scripts/benchmark_datasets.py uses this constant and this function).

Invalid observations (`derive_invalid_periods`); the rule was fixed before its effect on the
factors was looked at, and is the same for every area and technology
--------------------------------------------------------------------
1. A run of at least MIN_LOW_YEARS (3) consecutive calendar years that are all `low` makes every
   month of those years `invalid_observation` (PV, or wind: then the combined, onshore and offshore
   wind factors alike, as their coverage is the same).
2. The period extends to the directly following years that are `no_eurostat`, one year at a time,
   as long as ENTSO-E gives no sign that its reporting changed: ENTSO-E's energy of that year (at
   least MIN_REPORTED_SHARE of its hours reported) over the last Eurostat value of the run stays
   below 1 - COVERAGE_TOLERANCE. It stops at the first year that is not `no_eurostat` or does not pass.
3. `high` years are only listed (`high_cases`), never marked.
4. Zones share their country's coverage, so all zones of a country get the same periods.
5. The hand-written entries (factor_history.MANUAL_INVALID_OBSERVATIONS) stay; overlapping or
   adjacent periods of the same area and technology are merged (`merge_periods`).

The derived list is data/invalid_observations.csv, written with data/entsoe_coverage.csv by
scripts/build_entsoe_coverage.py; factor_history reads it. Only numpy and pandas are needed.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

COVERAGE_TOLERANCE = 0.20
MIN_LOW_YEARS = 3
MIN_REPORTED_SHARE = 0.5
COVERAGE_YEARS = range(2015, 2026)

COVERAGE_OK = "ok"
COVERAGE_LOW = "low"
COVERAGE_HIGH = "high"
COVERAGE_NO_EUROSTAT = "no_eurostat"
COVERAGE_NO_ENTSOE = "no_entsoe"
COVERAGE_STATUSES = (COVERAGE_OK, COVERAGE_LOW, COVERAGE_HIGH, COVERAGE_NO_EUROSTAT, COVERAGE_NO_ENTSOE)

EUROSTAT_DATASET = "nrg_bal_peh"
EUROSTAT_LICENCE = "CC BY 4.0"
EUROSTAT_DOI = "10.2908/NRG_BAL_PEH"
# technology -> Eurostat SIEC; the three wind technologies use the total (no split in nrg_bal_peh)
EUROSTAT_SIEC = {"PV": "RA420", "Wind": "RA300", "Wind Onshore": "RA300", "Wind Offshore": "RA300"}
# the technology whose coverage a technology uses (the wind types use the total wind's)
COVERAGE_TECHNOLOGY = {"PV": "PV", "Wind": "Wind", "Wind Onshore": "Wind", "Wind Offshore": "Wind"}
# technology of an invalid period -> the factor technologies it applies to
APPLIES_TO = {"PV": ("PV",), "Wind": ("Wind", "Wind Onshore", "Wind Offshore")}

ZONE_COUNTRY = {**{f"NO{i}": "NO" for i in range(1, 6)}, **{f"SE{i}": "SE" for i in range(1, 5)},
                "DK1": "DK", "DK2": "DK"}
# area code -> Eurostat geo code where they differ (Greece EL; the UK is "UK" in Eurostat too)
EUROSTAT_GEO = {"GR": "EL"}
# areas Eurostat does not cover separately (Åland is part of Finland's statistics)
NO_EUROSTAT_AREAS = {"ÅL"}

COVERAGE_COLUMNS = ["Area", "Technology", "Year", "entsoe_mwh_reported", "entsoe_hours_reported", "hours",
                    "entsoe_reported_share", "entsoe_mwh_scaled", "eurostat_country", "entsoe_country_mwh_scaled",
                    "entsoe_country_reported_share", "eurostat_mwh", "coverage_ratio", "coverage"]
INVALID_COLUMNS = ["Area", "Technology", "first_month", "last_month", "source", "years_low", "years_extended",
                   "ratio_min", "ratio_max", "reason"]

_CODE = re.compile(r"\(([^)]+)\)\s*$")


def area_code(area: str) -> str:
    """'Germany (DE)' -> 'DE'; zones ('DK1') as they are."""
    m = _CODE.search(str(area))
    return m.group(1) if m else str(area)


def eurostat_country(area: str) -> str | None:
    """The Eurostat geo code an area is compared with (zones: their country), None where Eurostat has
    no separate value."""
    code = area_code(area)
    if code in NO_EUROSTAT_AREAS:
        return None
    code = ZONE_COUNTRY.get(code, code)
    return EUROSTAT_GEO.get(code, code)


def coverage_status(entsoe_mwh: float, eurostat_mwh: float, tolerance: float = COVERAGE_TOLERANCE) -> tuple[float, str]:
    """(ratio, status) of ENTSO-E energy against Eurostat's. Eurostat missing or <= 0: no_eurostat
    (a zero is never real generation); ENTSO-E missing: no_entsoe; |ratio - 1| > tolerance: low or
    high; else ok. The same comparison as the benchmark's usability rule."""
    if eurostat_mwh is None or not np.isfinite(eurostat_mwh) or eurostat_mwh <= 0:
        return np.nan, COVERAGE_NO_EUROSTAT
    if entsoe_mwh is None or not np.isfinite(entsoe_mwh):
        return np.nan, COVERAGE_NO_ENTSOE
    ratio = float(entsoe_mwh) / float(eurostat_mwh)
    if abs(ratio - 1.0) > tolerance:
        return ratio, COVERAGE_LOW if ratio < 1.0 else COVERAGE_HIGH
    return ratio, COVERAGE_OK


def scaled_energy_mwh(reported_mwh: float, reported_hours: float, hours: float) -> float:
    """Energy of the reported hours scaled to all hours (NaN without a reported hour)."""
    if not reported_hours > 0:
        return np.nan
    return float(reported_mwh) * float(hours) / float(reported_hours)


# ---------------------------------------------------------------------------------------- Eurostat

def read_jsonstat(path: Path) -> pd.DataFrame:
    """Eurostat JSON-stat (nrg_bal_peh) to rows geo (Eurostat's code), siec, year, gwh. Only values
    that are present are returned; a geo/year/siec without a value is missing."""
    j = json.loads(Path(path).read_text())
    ids, sizes = j["id"], j["size"]
    cats = {d: sorted(j["dimension"][d]["category"]["index"].items(), key=lambda kv: kv[1]) for d in ids}
    rows = []
    for k, v in j["value"].items():
        k = int(k)
        idx = {}
        for d, s in zip(reversed(ids), reversed(sizes)):
            idx[d] = cats[d][k % s][0]
            k //= s
        rows.append({"geo": idx["geo"], "siec": idx["siec"], "year": int(idx["time"]),
                     "gwh": float(v) if v is not None else np.nan})
    return pd.DataFrame(rows, columns=["geo", "siec", "year", "gwh"])


def jsonstat_version(path: Path) -> str:
    """The dataset's 'updated' date as Eurostat gives it."""
    return str(json.loads(Path(path).read_text()).get("updated", ""))


def latest_snapshot(root: Path) -> Path | None:
    """The newest existing snapshot root/eurostat/nrg_bal_peh/<date>/nrg_bal_peh_GEP.json (None if none)."""
    base = Path(root) / "eurostat" / "nrg_bal_peh"
    have = sorted(base.glob("*/nrg_bal_peh_GEP.json")) if base.exists() else []
    return have[-1] if have else None


# ---------------------------------------------------------------------------------------- coverage

def coverage_table(months: pd.DataFrame, eurostat: pd.DataFrame, years=COVERAGE_YEARS) -> pd.DataFrame:
    """months: per Area, Technology (PV, Wind; Wind Onshore / Wind Offshore are ignored, they take
    Wind's), Year, Month the ENTSO-E energy entsoe_mwh (sum of hourly means), entsoe_hours_reported
    and hours (hours of the month). eurostat: read_jsonstat rows. Returns one row per Area,
    Technology (PV, Wind, Wind Onshore, Wind Offshore) and Year of `years` (COVERAGE_COLUMNS)."""
    m = months[months["Technology"].isin(["PV", "Wind"]) & months["Year"].isin(list(years))].copy()
    m["entsoe_mwh"] = pd.to_numeric(m["entsoe_mwh"], errors="coerce").fillna(0.0)
    m["entsoe_hours_reported"] = pd.to_numeric(m["entsoe_hours_reported"], errors="coerce").fillna(0)
    a = m.groupby(["Area", "Technology", "Year"], sort=False).agg(
        entsoe_mwh_reported=("entsoe_mwh", "sum"), entsoe_hours_reported=("entsoe_hours_reported", "sum"),
        hours=("hours", "sum")).reset_index()
    a["entsoe_reported_share"] = a["entsoe_hours_reported"] / a["hours"].where(a["hours"] > 0)
    a["entsoe_mwh_scaled"] = [scaled_energy_mwh(e, r, h) for e, r, h in
                              zip(a["entsoe_mwh_reported"], a["entsoe_hours_reported"], a["hours"])]
    a["eurostat_country"] = [eurostat_country(x) for x in a["Area"]]
    # zones: the country's ENTSO-E is the sum of its zones (a zone without reported hours adds nothing)
    a["entsoe_country_mwh_scaled"] = a.groupby(["eurostat_country", "Technology", "Year"], dropna=False)[
        "entsoe_mwh_scaled"].transform(lambda s: s.sum(min_count=1))
    a.loc[a["eurostat_country"].isna(), "entsoe_country_mwh_scaled"] = a["entsoe_mwh_scaled"]
    grp = a.groupby(["eurostat_country", "Technology", "Year"], dropna=False)
    a["entsoe_country_reported_share"] = grp["entsoe_hours_reported"].transform("sum") / grp["hours"].transform("sum")
    a.loc[a["eurostat_country"].isna(), "entsoe_country_reported_share"] = a["entsoe_reported_share"]
    e = eurostat.copy()
    e["mwh"] = pd.to_numeric(e["gwh"], errors="coerce") * 1000.0
    euro = {(g, s, int(y)): v for g, s, y, v in zip(e["geo"], e["siec"], e["year"], e["mwh"])}
    a["eurostat_mwh"] = [euro.get((c, EUROSTAT_SIEC[t], int(y)), np.nan) if c is not None else np.nan
                         for c, t, y in zip(a["eurostat_country"], a["Technology"], a["Year"])]
    rs = [coverage_status(x, u) for x, u in zip(a["entsoe_country_mwh_scaled"], a["eurostat_mwh"])]
    a["coverage_ratio"] = [r for r, _ in rs]
    a["coverage"] = [s for _, s in rs]
    few = (a["entsoe_country_reported_share"].fillna(0.0) < MIN_REPORTED_SHARE) & (a["coverage"] != COVERAGE_NO_EUROSTAT)
    a.loc[few, "coverage"] = COVERAGE_NO_ENTSOE
    wind = a[a["Technology"] == "Wind"]
    out = pd.concat([a] + [wind.assign(Technology=t) for t in ("Wind Onshore", "Wind Offshore")], ignore_index=True)
    return out[COVERAGE_COLUMNS].sort_values(["Area", "Technology", "Year"]).reset_index(drop=True)


def coverage_for(coverage: pd.DataFrame, area: str, technology: str, year: int) -> tuple[float, str]:
    row = coverage[(coverage["Area"] == area) & (coverage["Technology"] == technology) & (coverage["Year"] == year)]
    if row.empty:
        return np.nan, COVERAGE_NO_ENTSOE
    return float(row["coverage_ratio"].iloc[0]), str(row["coverage"].iloc[0])


# ---------------------------------------------------------------------------------------- invalid periods

def _runs(years: list[int]) -> list[list[int]]:
    runs, cur = [], []
    for y in sorted(years):
        if cur and y == cur[-1] + 1:
            cur.append(y)
        else:
            if cur:
                runs.append(cur)
            cur = [y]
    if cur:
        runs.append(cur)
    return runs


def derive_invalid_periods(coverage: pd.DataFrame, min_low_years: int = MIN_LOW_YEARS,
                           tolerance: float = COVERAGE_TOLERANCE) -> pd.DataFrame:
    """The rule of the module docstring (1, 2, 4) on a coverage_table: one row per period
    (INVALID_COLUMNS, source "entsoe_coverage"), for the technologies PV and Wind."""
    rows = []
    cov = coverage[coverage["Technology"].isin(["PV", "Wind"])]
    for (area, tech), g in cov.groupby(["Area", "Technology"], sort=True):
        g = g.set_index("Year").sort_index()
        low = [int(y) for y, s in g["coverage"].items() if s == COVERAGE_LOW]
        for run in _runs(low):
            if len(run) < min_low_years:
                continue
            last_euro = float(g.loc[run[-1], "eurostat_mwh"])
            extended = []
            y = run[-1] + 1
            while y in g.index and g.loc[y, "coverage"] == COVERAGE_NO_EUROSTAT:
                ent = g.loc[y, "entsoe_country_mwh_scaled"]
                share = g.loc[y, "entsoe_country_reported_share"] if "entsoe_country_reported_share" in g else 1.0
                if not (np.isfinite(ent) and share >= MIN_REPORTED_SHARE and last_euro > 0
                        and ent / last_euro < 1.0 - tolerance):
                    break
                extended.append(y)
                y += 1
            ratios = g.loc[run, "coverage_ratio"].astype(float)
            est = ", ".join("%.2f" % (float(g.loc[e, "entsoe_country_mwh_scaled"]) / last_euro) for e in extended)
            ext = (f"; extended to {', '.join(map(str, extended))} (no Eurostat value; ENTSO-E over the last "
                   f"Eurostat value {est})" if extended else "")
            rows.append({
                "Area": area, "Technology": tech,
                "first_month": f"{run[0]}-01", "last_month": f"{(extended or run)[-1]}-12",
                "source": "entsoe_coverage", "years_low": " ".join(map(str, run)),
                "years_extended": " ".join(map(str, extended)),
                "ratio_min": round(float(ratios.min()), 4), "ratio_max": round(float(ratios.max()), 4),
                "reason": (f"ENTSO-E / Eurostat {ratios.min():.2f}-{ratios.max():.2f} (low, below "
                           f"{1 - tolerance:.1f}) in {run[0]}-{run[-1]}" + ext),
            })
    return pd.DataFrame(rows, columns=INVALID_COLUMNS)


def high_cases(coverage: pd.DataFrame) -> pd.DataFrame:
    """Every area, technology (PV, Wind) and year with `high` coverage (listed, never marked)."""
    h = coverage[coverage["Technology"].isin(["PV", "Wind"]) & (coverage["coverage"] == COVERAGE_HIGH)]
    cols = [c for c in ("Area", "Technology", "Year", "coverage_ratio", "entsoe_reported_share") if c in h.columns]
    return h[cols].reset_index(drop=True)


def _month(s: str) -> tuple[int, int]:
    y, m = str(s).split("-")
    return int(y), int(m)


def _next(ym: tuple[int, int]) -> tuple[int, int]:
    y, m = ym
    return (y + 1, 1) if m == 12 else (y, m + 1)


def merge_periods(manual: pd.DataFrame, derived: pd.DataFrame) -> pd.DataFrame:
    """Hand-written and derived periods together; overlapping or adjacent periods of the same area and
    technology become one, with the sources and reasons joined and the ratio range of the derived ones."""
    both = pd.concat([manual, derived], ignore_index=True)
    rows = []
    for (area, tech), g in both.groupby(["Area", "Technology"], sort=True):
        g = g.assign(_f=[_month(x) for x in g["first_month"]], _l=[_month(x) for x in g["last_month"]])
        g = g.sort_values(["_f", "_l"])
        cur = None
        for r in g.to_dict("records"):
            if cur is not None and r["_f"] <= _next(cur["_l"]):
                cur["_l"] = max(cur["_l"], r["_l"])
                cur["parts"].append(r)
                continue
            if cur is not None:
                rows.append(cur)
            cur = {"Area": area, "Technology": tech, "_f": r["_f"], "_l": r["_l"], "parts": [r]}
        rows.append(cur)
    out = []
    for c in rows:
        parts = c["parts"]
        d = [p for p in parts if p["source"] == "entsoe_coverage"]
        rmin = min((p["ratio_min"] for p in d), default=np.nan)
        rmax = max((p["ratio_max"] for p in d), default=np.nan)
        out.append({
            "Area": c["Area"], "Technology": c["Technology"],
            "first_month": f"{c['_f'][0]}-{c['_f'][1]:02d}", "last_month": f"{c['_l'][0]}-{c['_l'][1]:02d}",
            "source": "+".join(sorted({p["source"] for p in parts})),
            "years_low": " ".join(p["years_low"] for p in d if isinstance(p["years_low"], str) and p["years_low"]),
            "years_extended": " ".join(p["years_extended"] for p in d
                                       if isinstance(p["years_extended"], str) and p["years_extended"]),
            "ratio_min": rmin, "ratio_max": rmax,
            "reason": " | ".join(f"{p['source']}: {p['reason']}" for p in parts),
        })
    return pd.DataFrame(out, columns=INVALID_COLUMNS)


def read_invalid_csv(path: Path) -> pd.DataFrame:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"{p}: the invalid-observation list is missing (scripts/build_entsoe_coverage.py)")
    t = pd.read_csv(p, dtype={"first_month": str, "last_month": str, "years_low": str, "years_extended": str},
                    keep_default_na=False, na_values={"ratio_min": [""], "ratio_max": [""]})
    missing = set(INVALID_COLUMNS) - set(t.columns)
    if missing:
        raise ValueError(f"{p} lacks columns {sorted(missing)}")
    return t[INVALID_COLUMNS]
