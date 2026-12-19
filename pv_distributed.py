"""Distributed (rooftop) PV per month from official national totals (step 5b).

Decided by Emil on 5 December 2026. Outside Germany a country's distributed PV used to be one
constant scale times the utility fleet (select_pv_fleet), so distributed PV was assumed to grow
with the farms. Where a trusted official PV series exists that includes distributed PV, the
distributed capacity of each month is now

    D(t) = max(0, O(t) - U(t))

O(t): the official total, its year-end values linear in time between them (taken on each month's
last day, as pv_regional_scaling.monthly_target). U(t): the modelled utility fleet in operation in
the month (wind_fleet.in_operation, rows with coordinates, times the TZ-scaling multiplier of the
month), converted to the official series' rating (MWac <-> MWp at the model's DC/AC ratio, 1.25;
"unknown" counts as MWac, as functions.estimate_power_final does).

- Before the first official value: the constant-scale method with the scale of the first official
  month, D(t) = U(t) x D(first) / U(first), so the series is continuous; D = 0 if U(first) = 0.
- After the last official value: D is held at its last value.
- Floor: where U(t) > O(t), D = 0; those months are flagged (utility over-count or units).
- The PV 2025 fleet (the _2025 series and the grid) uses the same rule in December 2025 with the
  fleet's utility U25 (rows in operation in December 2025 plus undated operating rows, with their
  2025 multiplier): D25 = max(0, O(Dec 2025) - U25); held like the as-built value if the official
  series ends earlier.

How it enters the model: distributed power = the area's 2025 utility power x D / U25 (both in
MWac-equivalent: the profile per MW is the 2025 utility fleet's, as before). select_pv_fleet's
capacity scale becomes 1 + D25 / U25 and the as-built series adds fleet_2025 x D(t) / U25
(weather_energy_monthly.distributed_fraction). Zones share D by their 2025 utility (MWac-eq).

config.PV_DISTRIBUTED_METHOD chooses the method per country ("dated_register", "official_residual",
"constant_scale"); config.PV_DISTRIBUTED_SERIES the sources and rating of the official series, and
(step 7) "per_year_basis": True to convert each official value from its own AC/DC basis (the
official tables' "AC/DC" column) to the series' rating first (to_rating), for a series whose basis
changes between years (Eurostat's Italian PV: DC to 2020, AC from 2021).
pandas and numpy only.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from typing import Callable, Mapping

import numpy as np
import pandas as pd

import pv_regional_scaling as prs
import wind_fleet

DATED, RESIDUAL, CONSTANT = "dated_register", "official_residual", "constant_scale"
METHODS = (DATED, RESIDUAL, CONSTANT)
MWAC, MWP = prs.MWAC, prs.MWP
# wind_fleet.PV_SOURCE_RANK (the PV default of the one ranking, wind_fleet.preference_rank, step 7b);
# ENTSO-E's A68 zone table (step 5c) last, so it only fills a year that no other source gives (and
# never enters a country with a PV_DISTRIBUTED_SERIES list without it).
SOURCE_RANK = dict(wind_fleet.PV_SOURCE_RANK)
NOT_FOR_QA = "not used in QA"
# the official tables' per-value AC/DC basis (scripts/fetch_official_capacity.BASIS_COL); year_ends
# carry it as BASIS ("AC", "DC" or "" where the source does not state it)
BASIS_COL, BASIS, AC, DC = "AC/DC", "Basis", "AC", "DC"
FLEET_MONTH = prs.month_index(prs.FLEET_MONTH)


def method_for(country: str, methods: Mapping[str, str] | None) -> str:
    m = (methods or {}).get(country, CONSTANT)
    if m not in METHODS:
        raise ValueError(f"config.PV_DISTRIBUTED_METHOD[{country!r}] = {m!r}: use one of {METHODS}")
    return m


# ------------------------------------------------------------------------------ official series

def official_year_ends(official: pd.DataFrame, area: str, sources=None) -> pd.DataFrame:
    """The official PV total of one area per year end (columns Date, MW, Source, Year): the
    preferred used value per year among sources. sources None: all, national first, then
    Energy-Charts, ENTSO-E, Eurostat; sources given: those only, in the order listed. A positive
    value beats a zero of a preferred source (zeros are placeholders where another source has a
    value); ties: the later As of. Values as of 1 January count for 31 December of the year before
    (wind_fleet.fleet_date); values whose Note starts with "not used in QA" never count."""
    t = official[official["Area"] == area].copy()
    if sources is not None:
        sources = list(sources)
        t = t[t["Source"].isin(sources)]
    t = t[~t["Note"].astype(str).str.startswith(NOT_FOR_QA)]
    t = t[pd.to_numeric(t["Total (MW)"], errors="coerce").notna()]
    if t.empty:
        return pd.DataFrame(columns=["Date", "MW", "Source", "Year"])
    as_of = pd.to_datetime(t["As of"]).dt.normalize()
    jan1 = (as_of.dt.month == 1) & (as_of.dt.day == 1)
    t["Date"] = as_of.where(~jan1, as_of - pd.Timedelta(days=1))
    t["_rank"] = t["Source"].map(lambda s: wind_fleet.preference_rank(s, sources, SOURCE_RANK))
    t["MW"] = pd.to_numeric(t["Total (MW)"], errors="coerce").astype(float)
    t["_zero"] = t["MW"] <= 0
    t["Year"] = t["Date"].dt.year
    t[BASIS] = t[BASIS_COL].fillna("").astype(str).str.strip() if BASIS_COL in t.columns else ""
    t = t.sort_values(["Year", "_zero", "_rank", "As of"], ascending=[True, True, True, False])
    t = t.groupby("Year", as_index=False).head(1)
    return t[["Date", "MW", "Source", "Year", BASIS]].reset_index(drop=True)


def to_rating(year_ends: pd.DataFrame, rating: str) -> pd.DataFrame:
    """Year ends with MW in the series' rating, per value from its own AC/DC basis (the official
    tables' "AC/DC" column; step 7): AC -> MWp at x DC/AC ratio, DC -> MWac at / DC/AC ratio; a value
    without a basis stays as published (it is read in the series' rating). Adds "MW published"."""
    out = year_ends.copy()
    if out.empty:
        return out.assign(**{"MW published": pd.Series(dtype=float)})
    basis = out[BASIS] if BASIS in out.columns else pd.Series("", index=out.index)
    out["MW published"] = out["MW"].astype(float)
    if rating == MWP:
        f = np.where(basis == AC, prs.DC_AC_RATIO, 1.0)
    else:
        f = np.where(basis == DC, 1.0 / prs.DC_AC_RATIO, 1.0)
    out["MW"] = out["MW"].astype(float) * f
    return out


def official_in_rating(official: pd.DataFrame, area: str, rating: str) -> pd.DataFrame:
    """A copy of the official table with the area's values put into rating per value, as to_rating
    does (AC -> MWp x DC/AC ratio, DC -> MWac / DC/AC ratio; no stated basis: unchanged), and a
    note on each converted row. For the totals QA of a per_year_basis series (step 8): the residual
    makes utility + distributed equal the converted value, so the published DC value of France's
    Eurostat 2008-2016 would otherwise show a ratio of 0.80."""
    out = official.copy()
    if BASIS_COL not in out.columns:
        return out
    basis = out[BASIS_COL].fillna("").astype(str).str.strip()
    conv = (out["Area"] == area) & (basis == (AC if rating == MWP else DC))
    if not conv.any():
        return out
    f = prs.DC_AC_RATIO if rating == MWP else 1.0 / prs.DC_AC_RATIO
    for col in ("Onshore (MW)", "Offshore (MW)", "Total (MW)"):
        if col in out.columns:
            out.loc[conv, col] = pd.to_numeric(out.loc[conv, col], errors="coerce") * f
    note = f"compared in {rating}: published {basis[conv].iloc[0]} value converted at DC/AC {prs.DC_AC_RATIO:g}"
    out.loc[conv, "Note"] = out.loc[conv, "Note"].fillna("").astype(str).map(
        lambda n: f"{n}; {note}" if n else note)
    return out


def monthly_official(year_ends: pd.DataFrame) -> np.ndarray:
    """O(t) over pv_regional_scaling.MONTHS: linear between the year-end values (on each month's
    last day); NaN before the first and after the last."""
    if year_ends is None or len(year_ends) == 0:
        return np.full(prs.N_MONTHS, np.nan)
    return prs.monthly_target(year_ends[["Date", "MW"]])


def to_ac(rating: str) -> float:
    """Factor from the official series' rating to MWac-equivalent."""
    return 1.0 / prs.DC_AC_RATIO if rating == MWP else 1.0


# ------------------------------------------------------------------------------ utility per month

def _xy(df: pd.DataFrame) -> np.ndarray:
    return prs._has_xy(df)


def is_solar_thermal(technology) -> np.ndarray | bool:
    """GEM's "Solar Thermal" technology (case and spaces ignored), per value or for an array."""
    if isinstance(technology, (pd.Series, np.ndarray, list)):
        t = pd.Series(technology).astype(str).str.strip().str.lower()
        return t.str.startswith("solar thermal").to_numpy()
    return str(technology).strip().lower().startswith("solar thermal")


def csp_mask(rows: pd.DataFrame) -> np.ndarray:
    """True for GEM's solar-thermal rows when they have the CSP model (config.PV_SOLAR_THERMAL_MODEL
    "csp", the step 14 default); all False otherwise. Official PV series such as REE's "Solar
    fotovoltaica" hold no solar thermal, so these rows are neither in the official residual's U(t)
    (pv_rows) nor in the TZ / regional scaling (pv_regional_scaling.apply hold)."""
    import config
    if getattr(config, "PV_SOLAR_THERMAL_MODEL", "pv") != "csp" or "Technology Type" not in rows.columns:
        return np.zeros(len(rows), dtype=bool)
    return np.asarray(is_solar_thermal(rows["Technology Type"]), dtype=bool)


def pv_rows(rows: pd.DataFrame) -> pd.DataFrame:
    """The rows that count as PV in the official residual's U(t): every row, except GEM's solar
    thermal rows when they have the CSP model (csp_mask)."""
    m = csp_mask(rows)
    return rows[~m] if m.any() else rows


def utility_monthly_ac(rows: pd.DataFrame, statuses, scaling: prs.Scaling | None) -> np.ndarray:
    """U(t) in MWac-equivalent over MONTHS: the rows (one country) with coordinates in operation
    in each month (wind_fleet.in_operation), times the TZ-scaling multiplier of the month."""
    if len(rows) == 0:
        return np.zeros(prs.N_MONTHS)
    w = prs.capacity(rows) * prs.rating_factor(rows["Capacity Rating"], MWAC) * _xy(rows)
    act = prs.active_matrix(rows, statuses).astype(float)  # months x rows
    if scaling is not None and len(scaling.keys):
        idx = scaling._index(rows)
        has = idx >= 0
        if has.any():
            mult = np.ones((prs.N_MONTHS, len(rows)))
            mult[:, has] = scaling.factors[idx[has], :].T
            return (act * mult) @ w
    return act @ w


def utility_2025_ac(rows: pd.DataFrame, statuses, scaling: prs.Scaling | None) -> float:
    """U25 in MWac-equivalent: rows of the PV 2025 fleet with coordinates, with their 2025
    multiplier (as select_pv_fleet's effective 2025 capacity, in MWac-eq)."""
    import wind_fleet

    if len(rows) == 0:
        return 0.0
    in25 = wind_fleet.in_pv_fleet_2025(rows, statuses) & _xy(rows)
    w = prs.capacity(rows) * prs.rating_factor(rows["Capacity Rating"], MWAC)
    mult = prs.multiplier_2025(rows, scaling)
    return float((w * mult)[in25].sum())


# ------------------------------------------------------------------------------ the residual

@dataclass
class Residual:
    """One country's official-residual distributed PV. Monthly arrays over MONTHS, MWac-eq unless
    named otherwise."""
    country: str
    rating: str                     # of the official series
    year_ends: pd.DataFrame         # Date, MW, Source, Year (official rating)
    official: np.ndarray            # O(t), official rating, NaN outside the series
    utility: np.ndarray             # U(t), MWac-eq
    distributed: np.ndarray         # D(t), MWac-eq
    floored: np.ndarray             # bool: U(t) > O(t) within the series
    u25: float                      # U25, MWac-eq
    d25: float                      # D25, MWac-eq
    first: int | None               # month index of the first / last official value
    last: int | None
    note: str = ""

    def fraction(self, year: int, month: int) -> float:
        """D(t) / U25: the as-built distributed power per unit of the 2025 utility power."""
        if self.u25 <= 0:
            return 0.0
        return float(self.distributed[prs.month_index(pd.Period(year=int(year), month=int(month), freq="M"))]) / self.u25

    def distributed_on(self, day) -> float:
        d = pd.Timestamp(day)
        return float(self.distributed[prs.month_index(pd.Period(year=d.year, month=d.month, freq="M"))])

    @property
    def scale_2025(self) -> float:
        return 1.0 + self.d25 / self.u25 if self.u25 > 0 else 1.0

    def floored_years(self) -> list[int]:
        """Years whose December is floored (U > O)."""
        years = prs.MONTHS.year.to_numpy()
        dec = prs.MONTHS.month.to_numpy() == 12
        return sorted(set(int(y) for y in years[dec & self.floored]))


def residual(country: str, year_ends: pd.DataFrame, rating: str, utility_ac: np.ndarray, u25_ac: float) -> Residual:
    """The rule of the module docstring for one country."""
    conv = to_ac(rating)  # official rating -> MWac-eq
    O = monthly_official(year_ends)
    inside = np.isfinite(O)
    U_r = utility_ac / conv  # utility in the official rating
    D = np.zeros(prs.N_MONTHS)
    floored = np.zeros(prs.N_MONTHS, dtype=bool)
    if not inside.any():
        return Residual(country, rating, year_ends, O, utility_ac, D, floored, u25_ac, 0.0, None, None,
                        "no official value: no distributed PV")
    first, last = int(np.argmax(inside)), int(len(inside) - 1 - np.argmax(inside[::-1]))
    raw = np.where(inside, O - U_r, 0.0)
    floored = inside & (raw < -1e-9)
    D[inside] = np.maximum(raw[inside], 0.0) * conv
    # before the series: constant scale taken at the first official month
    if first > 0:
        if utility_ac[first] > 0:
            D[:first] = utility_ac[:first] * (D[first] / utility_ac[first])
        else:
            D[:first] = 0.0
    # after the series: held
    if last < prs.N_MONTHS - 1:
        D[last + 1:] = D[last]
    if FLEET_MONTH <= last:
        d25 = max(0.0, float(O[FLEET_MONTH]) - u25_ac / conv) * conv
    else:
        d25 = float(D[FLEET_MONTH])
    return Residual(country, rating, year_ends, O, utility_ac, D, floored, float(u25_ac), d25, first, last)


# ------------------------------------------------------------------------------ checks (step 8)

class OfficialSeriesWarning(UserWarning):
    """An official PV series that falls, or a country whose official series cannot be used."""


def check_sources(official: pd.DataFrame, area: str, country: str, sources) -> None:
    """Raise ValueError if a source listed for a country (config.PV_DISTRIBUTED_SERIES) has no row
    for its area at all: a misspelt name (e.g. a national 2025 source) would otherwise be skipped
    and 2025 held at 2024 without a word."""
    if sources is None:
        return
    have = set(official.loc[official["Area"] == area, "Source"])
    missing = [s for s in sources if s not in have]
    if missing:
        raise ValueError(f"pv distributed {country}: no official PV row for Area {area} from {missing} "
                         f"(sources there: {sorted(have)})")


def year_end_falls(year_ends: pd.DataFrame, tol: float = 0.0) -> pd.DataFrame:
    """Consecutive year ends (in the series' rating) where the official total falls by more than
    tol: Year, From source, To source, From (MW), To (MW), Change."""
    cols = ["Year", "From source", "To source", "From (MW)", "To (MW)", "Change"]
    ye = year_ends.sort_values("Year").reset_index(drop=True)
    out = []
    for i in range(1, len(ye)):
        a, b = ye.iloc[i - 1], ye.iloc[i]
        if int(b["Year"]) == int(a["Year"]) + 1 and a["MW"] > 0 and b["MW"] < a["MW"] * (1 - tol):
            out.append({"Year": int(b["Year"]), "From source": a["Source"], "To source": b["Source"],
                        "From (MW)": float(a["MW"]), "To (MW)": float(b["MW"]), "Change": b["MW"] / a["MW"] - 1})
    return pd.DataFrame(out, columns=cols)


#falls that are documented (country, year) -> reason; others are warned about (step 8: the falls of
#the configured series in the tables of 5 December 2026, all small and left as they are; France's
#2017 and Austria's 2014 falls are removed by putting Eurostat first, see config.PV_DISTRIBUTED_SERIES)
_EC_FROM_2014 = "change from Eurostat (to 2013) to Energy-Charts (from 2014); Energy-Charts is slightly lower"
DOCUMENTED_FALLS: dict[tuple[str, int], str] = {
    ("Belgium", 2014): _EC_FROM_2014 + " (-1.5 %)",
    ("Czech Republic", 2014): _EC_FROM_2014 + " (-0.1 %)",
    ("Greece", 2014): _EC_FROM_2014 + " (-5.8 %; open: Eurostat first, as for France and Austria, not checked)",
    ("Slovakia", 2014): _EC_FROM_2014 + " (-0.6 %)",
    ("Czech Republic", 2016): "Energy-Charts' own series (2 070 -> 2 030 MW): revisions or decommissioning",
    ("Czech Republic", 2020): "Energy-Charts' own series (2 060 -> 2 050 MW)",
    ("Bulgaria", 2014): "Eurostat's own series (1 039 -> 1 029 MW)",
    ("Serbia", 2017): "Eurostat's own series, rounded to whole MW (11 -> 10 MW)",
    ("North Macedonia", 2016): "Eurostat's own series (16.700 -> 16.699 MW)",
    # step 13 addendum (Kosovo and Moldova on official_residual)
    ("Kosovo", 2022): "Eurostat's own series (14.148 -> 14.031 MW)",
    ("Moldova", 2020): "Eurostat's own series (5.0 -> 4.3 MW)",
}


def warn_falls(country: str, year_ends: pd.DataFrame) -> pd.DataFrame:
    """year_end_falls of one country's series, each not in DOCUMENTED_FALLS as an
    OfficialSeriesWarning (and printed): the residual's distributed PV would fall with it."""
    falls = year_end_falls(year_ends)
    for _, r in falls.iterrows():
        if (country, int(r["Year"])) in DOCUMENTED_FALLS:
            continue
        msg = (f"pv distributed {country}: the official PV total falls from {int(r['Year']) - 1} "
               f"({r['From source']}, {r['From (MW)']:.0f} MW) to {int(r['Year'])} ({r['To source']}, "
               f"{r['To (MW)']:.0f} MW), in the series' rating")
        print(f"Warning: {msg}", flush=True)
        warnings.warn(msg, OfficialSeriesWarning, stacklevel=2)
    return falls


# ------------------------------------------------------------------------------ the model

@dataclass
class DistributedModel:
    """Per-country distributed-PV choices for one pair of farm tables."""
    methods: dict[str, str] = field(default_factory=dict)
    residuals: dict[str, Residual] = field(default_factory=dict)
    pre_tz_scale: dict[str, float] = field(default_factory=dict)   # constant_scale, like-for-like countries
    notes: dict[str, str] = field(default_factory=dict)

    def method(self, country: str) -> str:
        return self.methods.get(country, CONSTANT)


def build(
    df_main: pd.DataFrame,
    df_distributed: pd.DataFrame,
    official: pd.DataFrame | None,
    statuses_of: Callable[[str], tuple],
    country_codes: Mapping[str, str],
    methods: Mapping[str, str] | None,
    series: Mapping[str, dict] | None = None,
    pre_tz: bool = True,
    distributed_2025: Callable[[str], float] | None = None,
    verbose: bool = False,
) -> DistributedModel:
    """The model for every country in methods (residuals) and every like-for-like country on
    constant_scale (pre_tz: the scale from the utility before the TZ drop). country_codes: tracker
    country -> official Area code. distributed_2025(country): GEM's (or the register's) 2025
    distributed MW, for the pre-TZ scale."""
    model = DistributedModel(methods={c: method_for(c, methods) for c in (methods or {})})
    scaling = prs.get_scaling(df_main)
    for country, m in model.methods.items():
        if m != RESIDUAL:
            continue
        statuses = tuple(statuses_of(country))
        code = country_codes.get(country)
        spec = (series or {}).get(country, {})
        if not statuses:   # a country without modelled PV: nothing to distribute (valid)
            model.methods[country] = CONSTANT
            model.notes[country] = "no PV modelled: constant_scale"
            continue
        if code is None or official is None:
            # step 8: loud, not silent; raising would break runs without the official table
            msg = (f"pv distributed {country}: official_residual, but "
                   f"{'no official area code' if code is None else 'no official table'}; constant_scale used")
            print(f"Warning: {msg}", flush=True)
            warnings.warn(msg, OfficialSeriesWarning, stacklevel=2)
            model.methods[country] = CONSTANT
            model.notes[country] = msg
            continue
        check_sources(official, code, country, spec.get("sources"))
        ye = official_year_ends(official, code, spec.get("sources"))
        if spec.get("per_year_basis"):
            ye = to_rating(ye, spec.get("rating", MWAC))
        if ye.empty:   # step 8: was a silent fall-back to constant_scale
            raise ValueError(f"pv distributed {country}: official_residual, but no usable official value for "
                             f"Area {code} from {spec.get('sources') or 'any source'}")
        warn_falls(country, ye)
        rows = pv_rows(df_main[df_main["Country/Area"] == country])
        res = residual(country, ye, spec.get("rating", MWAC), utility_monthly_ac(rows, statuses, scaling),
                       utility_2025_ac(rows, statuses, scaling))
        model.residuals[country] = res
        if verbose:
            print(f"pv distributed {country}: official residual ({spec.get('rating', MWAC)}), "
                  f"D(Dec 2025) {res.d25:.0f} MWac-eq, U25 {res.u25:.0f}", flush=True)
    if pre_tz and scaling is not None and len(scaling.countries):
        info = scaling.countries
        for _, r in info.iterrows():
            c = r["Country"]
            if r.get("Case") != prs.LIKE_FOR_LIKE or model.method(c) != CONSTANT:
                continue
            raw_before = float(r.get("Utility raw MW before", np.nan))
            d = float(distributed_2025(c)) if distributed_2025 is not None else 0.0
            if np.isfinite(raw_before) and raw_before > 0 and d > 0:
                model.pre_tz_scale[c] = 1.0 + d / raw_before
    return model
