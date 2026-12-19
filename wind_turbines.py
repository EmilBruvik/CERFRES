"""Hub height and specific power of each wind farm row (step 12).

The wind model (wind_model.py) takes a reference turbine and its power curve from the start year and
installation type (functions.map_turbine_model). Since step 12 each row also has its own hub height
and specific power (rated power per swept rotor area, W/m2), and the reference curve's wind axis is
scaled to that specific power. Before, the hub height came from the start year alone, and the
specific power was the reference turbine's: in Germany 292 W/m2 on average where MaStR says 398.

Register values
---------------
A row has a register hub height where its "Hub height (m)" is in (HUB_MIN, HUB_MAX], and a register
specific power where Capacity (MW) / Number of turbines / (pi (Rotor diameter (m) / 2)^2) is in
(SP_MIN, SP_MAX). Limits, checked against the registers (December 2026 snapshots): below 20 m are
about 10 MW of small Danish turbines of the 1980s (real, but negligible) and a few entry errors;
above 200 m are about 290 MW of Géorisques rows with 200-430 m (errors: the tallest hub in MaStR is
199 m). Outside 150-900 W/m2 are 0.5-1.6 % of each register's MW (a rotor in the wrong unit, a
capacity per farm entered per turbine, household turbines of a few kW).

Not register values:
- rows whose rotor was set from the mapping itself ("Rotor source" = MAPPED_ROTOR_SOURCE: REPD, the
  United Kingdom; REPD has no rotor diameter), so their specific power is the typical value. Their
  hub height is derived from REPD's tip height where it and the turbine's rated power are known:
  rotor = sqrt(4 P / (pi sp)) with the typical specific power of the row's class, hub = tip -
  rotor / 2, if the tip is in TIP_RANGE and the hub is accepted as above ("tip height");
- synthetic retired farms (ID prefix SYNTHETIC_ID_PREFIX; their hub and rotor are register means);
- CERFRES estimate rows (wind_regional_scaling.py).

Typical values
--------------
Per bucket (onshore; offshore, floating included) and build-year class (the classes of
functions.map_turbine_model: YEAR_CLASSES), the capacity-weighted mean of the register values of
the rows of the modelled European countries that have them and that ever operate. A class needs at
least MIN_ROWS rows, MIN_COUNTRIES countries and MIN_MW behind each of its two values, and no row
may hold more than MAX_ROW_SHARE of either value's MW; a class that fails is merged with its
neighbour (the one with less MW). So no farm's or operator's values can be read off the table; the
Danish rows (ENS, per-farm data not redistributable) enter only these pooled means. The build year
of a row is its start year, or the fleet's median start year where it has none (as in the model).

scripts/build_turbine_typical.py writes the table to config.WIND_TURBINE_TYPICAL_CSV and prints
the leave-one-country-out check (leave_one_out).

pandas and numpy only.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

SP_MIN, SP_MAX = 150.0, 900.0       # W/m2, both excluded
HUB_MIN, HUB_MAX = 20.0, 200.0      # m: > HUB_MIN, <= HUB_MAX
TIP_RANGE = (30.0, 300.0)           # m, REPD tip heights used (REPD has 5.9-403 m; above 300 are errors)
MAPPED_ROTOR_SOURCE = "functions.map_turbine_model (start year)"
SYNTHETIC_ID_PREFIX = "SYNTH"
ID_COL = "GEM phase ID"

ONSHORE, OFFSHORE = "onshore", "offshore"
BUCKETS = (ONSHORE, OFFSHORE)
#build-year classes (first, last; None = open), those of functions.map_turbine_model
YEAR_CLASSES: dict[str, list[tuple[int | None, int | None]]] = {
    ONSHORE: [(None, 2000), (2001, 2005), (2006, 2010), (2011, 2015), (2016, 2018), (2019, 2021), (2022, None)],
    OFFSHORE: [(None, 2005), (2006, 2010), (2011, 2015), (2016, 2019), (2020, None)],
}
MIN_ROWS = 10
MIN_COUNTRIES = 3
MIN_MW = 200.0
MAX_ROW_SHARE = 0.5

#ISO codes of the countries that can enter the pool (modelled, with register turbine data)
POOL_COUNTRY_CODES = {"Germany": "DE", "Denmark": "DK", "France": "FR", "Sweden": "SE", "Norway": "NO"}

REGISTER, TIP_HEIGHT, TYPICAL = "register", "tip height", "typical"

TABLE_COLUMNS = ["Bucket", "First year", "Last year", "Specific power (W/m2)", "Hub height (m)",
                 "MW (specific power)", "MW (hub height)", "Rows (specific power)", "Rows (hub height)",
                 "Countries", "Largest row share"]
#step 13 addendum: the typical turbine rating of the class, the capacity-weighted mean of
#capacity / number of turbines over the rows behind the specific power (so the same rows and pooling
#limits); the turbine count of a row without count or rating is its capacity / this rating
#(wind_farms.row_turbines). Optional when reading: a table without it gives the reference turbine's.
RATING_COL = "Rating (kW)"


def bucket(installation_type) -> np.ndarray:
    """ONSHORE or OFFSHORE per value ("offshore" in the text, case ignored; else onshore)."""
    s = pd.Series(np.asarray(installation_type, dtype=object)).astype(str).str.lower()
    return np.where(s.str.contains("offshore", regex=False), OFFSHORE, ONSHORE).astype(object)


def _num(df: pd.DataFrame, col: str) -> np.ndarray:
    if col not in df.columns:
        return np.full(len(df), np.nan)
    return pd.to_numeric(df[col], errors="coerce").to_numpy(dtype=float)


def model_start_year(df: pd.DataFrame, ref_year: int) -> np.ndarray:
    """The build year the model uses: floor(Start year), else ref_year (int array)."""
    sy = _num(df, "Start year")
    return np.where(np.isfinite(sy), np.floor(sy), float(ref_year)).astype(int)


def not_register_mask(df: pd.DataFrame) -> np.ndarray:
    """Rows whose turbine columns are not register values (see the module docstring)."""
    out = np.zeros(len(df), dtype=bool)
    if "Rotor source" in df.columns:
        out |= (df["Rotor source"].astype(object).fillna("").astype(str) == MAPPED_ROTOR_SOURCE).to_numpy()
    if ID_COL in df.columns:
        out |= df[ID_COL].astype(str).str.startswith(SYNTHETIC_ID_PREFIX).to_numpy()
    if "CERFRES estimate" in df.columns:
        est = df["CERFRES estimate"]
        out |= est.where(est.notna(), False).astype(bool).to_numpy()
    return out


def register_values(df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """(hub height m, specific power W/m2) per row from its register columns; NaN where not accepted."""
    cap = _num(df, "Capacity (MW)")
    nt = _num(df, "Number of turbines")
    rot = _num(df, "Rotor diameter (m)")
    hub = _num(df, "Hub height (m)")
    with np.errstate(divide="ignore", invalid="ignore"):
        sp = 1e6 * cap / nt / (np.pi * (rot / 2.0) ** 2)
    bad = not_register_mask(df)
    hub = np.where(~bad & np.isfinite(hub) & (hub > HUB_MIN) & (hub <= HUB_MAX), hub, np.nan)
    sp = np.where(~bad & np.isfinite(sp) & (sp > SP_MIN) & (sp < SP_MAX), sp, np.nan)
    return hub, sp


def tip_height_hub(df: pd.DataFrame, sp: np.ndarray) -> np.ndarray:
    """Hub height from a tip height and the turbine's rated power, with specific power sp (W/m2):
    tip - sqrt(4 P / (pi sp)) / 2; NaN where the tip is missing or outside TIP_RANGE, the turbine's
    power is unknown, or the hub is not accepted (HUB_MIN, HUB_MAX)."""
    tip = _num(df, "Tip height (m)")
    tmw = _num(df, "Turbine capacity (MW)")
    per = _num(df, "Capacity (MW)") / _num(df, "Number of turbines")
    tmw = np.where(np.isfinite(tmw) & (tmw > 0), tmw, per)
    with np.errstate(divide="ignore", invalid="ignore"):
        rotor = np.sqrt(4.0 * tmw * 1e6 / (np.pi * sp))
        hub = tip - rotor / 2.0
    ok = (np.isfinite(tip) & (tip >= TIP_RANGE[0]) & (tip <= TIP_RANGE[1]) & np.isfinite(hub)
          & (hub > HUB_MIN) & (hub <= HUB_MAX))
    return np.where(ok, hub, np.nan)


# ------------------------------------------------------------------------------------ typical values

@dataclass(frozen=True)
class TypicalTable:
    table: pd.DataFrame   # TABLE_COLUMNS

    @classmethod
    def read(cls, path: str | Path) -> "TypicalTable":
        t = pd.read_csv(path, dtype={"Bucket": str, "Countries": str})
        missing = [c for c in TABLE_COLUMNS if c not in t.columns]
        if missing:
            raise ValueError(f"{path}: missing columns {missing}")
        for b in BUCKETS:
            if not (t["Bucket"] == b).any():
                raise ValueError(f"{path}: no class for bucket {b}")
        return cls(t)

    def lookup(self, buckets: np.ndarray, years: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(specific power, hub height) of the class of each (bucket, build year)."""
        sp = np.full(len(years), np.nan)
        hub = np.full(len(years), np.nan)
        for _, r in self.table.iterrows():
            lo = -np.inf if pd.isna(r["First year"]) else float(r["First year"])
            hi = np.inf if pd.isna(r["Last year"]) else float(r["Last year"])
            m = (buckets == r["Bucket"]) & (years >= lo) & (years <= hi)
            sp[m] = float(r["Specific power (W/m2)"])
            hub[m] = float(r["Hub height (m)"])
        if np.isnan(sp).any():
            raise ValueError(f"{int(np.isnan(sp).sum())} rows fall in no class of the typical table")
        return sp, hub

    def lookup_rating(self, buckets: np.ndarray, years: np.ndarray) -> np.ndarray | None:
        """The typical rating (kW, RATING_COL) of the class of each (bucket, build year); None if the
        table has no rating column (tables before the step 13 addendum)."""
        if RATING_COL not in self.table.columns:
            return None
        out = np.full(len(years), np.nan)
        for _, r in self.table.iterrows():
            lo = -np.inf if pd.isna(r["First year"]) else float(r["First year"])
            hi = np.inf if pd.isna(r["Last year"]) else float(r["Last year"])
            out[(buckets == r["Bucket"]) & (years >= lo) & (years <= hi)] = float(r[RATING_COL])
        if np.isnan(out).any():
            raise ValueError(f"{int(np.isnan(out).sum())} rows fall in no class of the typical table")
        return out


def _class_stats(cap, val, country, rows) -> dict:
    ok = rows & np.isfinite(val) & (cap > 0)
    mw = float(cap[ok].sum())
    return {
        "value": float(np.sum(val[ok] * cap[ok]) / mw) if mw > 0 else np.nan,
        "mw": mw, "rows": int(ok.sum()),
        "countries": sorted(set(country[ok])),
        "share": float(cap[ok].max() / mw) if mw > 0 else 1.0,
    }


def _passes(s: dict, min_countries: int = MIN_COUNTRIES) -> bool:
    return (s["rows"] >= MIN_ROWS and len(s["countries"]) >= min_countries and s["mw"] >= MIN_MW
            and s["share"] <= MAX_ROW_SHARE)


def build_table(cap: np.ndarray, hub: np.ndarray, sp: np.ndarray, buckets: np.ndarray, years: np.ndarray,
                country: np.ndarray, classes: dict | None = None, min_countries: int = MIN_COUNTRIES,
                rating: np.ndarray | None = None) -> pd.DataFrame:
    """The typical-value table (TABLE_COLUMNS) from pool rows: capacity cap, register hub and sp
    (NaN where none), bucket, build year and country code per row. Classes that fail the limits
    (MIN_ROWS, min_countries, MIN_MW, MAX_ROW_SHARE) are merged with the neighbour with less MW.
    Raises ValueError if a bucket's merged single class still fails. (min_countries below
    MIN_COUNTRIES only for the leave-one-out check, which is not published.) rating: the rows'
    turbine rating (kW; NaN where none) for RATING_COL, whose rows must pass the same limits."""
    classes = YEAR_CLASSES if classes is None else classes
    _ok = lambda s: _passes(s, min_countries)  # noqa: E731
    cap = np.asarray(cap, float)
    country = np.asarray(country, dtype=object)
    out = []
    for b in BUCKETS:
        cls = [list(c) for c in classes[b]]
        while True:
            def rows_of(c):
                lo = -np.inf if c[0] is None else c[0]
                hi = np.inf if c[1] is None else c[1]
                return (buckets == b) & (years >= lo) & (years <= hi)
            stats = [(_class_stats(cap, sp, country, rows_of(c)), _class_stats(cap, hub, country, rows_of(c)))
                     for c in cls]
            bad = [i for i, (s, h) in enumerate(stats) if not (_ok(s) and _ok(h))]
            if not bad:
                break
            if len(cls) == 1:
                raise ValueError(f"{b}: even one class for all years fails the pooling limits: {stats[0]}")
            i = bad[0]
            if i == 0:
                j = 1
            elif i == len(cls) - 1:
                j = i - 1
            else:
                mw = lambda k: stats[k][0]["mw"] + stats[k][1]["mw"]  # noqa: E731
                j = i - 1 if mw(i - 1) <= mw(i + 1) else i + 1
            a, z = min(i, j), max(i, j)
            cls[a:z + 1] = [[cls[a][0], cls[z][1]]]
        for c, (s, h) in zip(cls, stats):
            row = {
                "Bucket": b, "First year": c[0], "Last year": c[1],
                "Specific power (W/m2)": round(s["value"]), "Hub height (m)": round(h["value"], 1),
                "MW (specific power)": round(s["mw"]), "MW (hub height)": round(h["mw"]),
                "Rows (specific power)": s["rows"], "Rows (hub height)": h["rows"],
                "Countries": " ".join(sorted(set(s["countries"]) | set(h["countries"]))),
                "Largest row share": round(max(s["share"], h["share"]), 2),
            }
            if rating is not None:
                r = _class_stats(cap, np.asarray(rating, float), country, rows_of(c))
                if not _ok(r):
                    raise ValueError(f"{b} {c}: the turbine ratings fail the pooling limits: {r}")
                row[RATING_COL] = round(r["value"])
            out.append(row)
    t = pd.DataFrame(out, columns=TABLE_COLUMNS + ([RATING_COL] if rating is not None else []))
    t["First year"] = t["First year"].astype("Int64")
    t["Last year"] = t["Last year"].astype("Int64")
    return t


@dataclass
class PoolInputs:
    cap: np.ndarray
    hub: np.ndarray
    sp: np.ndarray
    bucket: np.ndarray
    year: np.ndarray
    country: np.ndarray       # ISO code
    rating: np.ndarray | None = None   # kW, capacity / number of turbines where sp is a register value


def pool_inputs(df: pd.DataFrame, ref_year: int, countries=None, operating=None) -> PoolInputs:
    """The pool rows of df: rows of POOL_COUNTRY_CODES (and of countries, if given: the modelled
    country names) that ever operate (operating: mask, default wind_fleet.ever_in_operation) and
    have a register hub height or specific power."""
    import wind_fleet
    names = df["Country/Area"].astype(str).to_numpy()
    allowed = set(POOL_COUNTRY_CODES) if countries is None else set(POOL_COUNTRY_CODES) & set(countries)
    ever = wind_fleet.ever_in_operation(df) if operating is None else np.asarray(operating, bool)
    hub, sp = register_values(df)
    keep = np.isin(names, list(allowed)) & ever & (np.isfinite(hub) | np.isfinite(sp))
    sub = df[keep]
    with np.errstate(divide="ignore", invalid="ignore"):
        rating = np.where(np.isfinite(sp[keep]), 1000.0 * _num(sub, "Capacity (MW)") / _num(sub, "Number of turbines"),
                          np.nan)
    return PoolInputs(
        cap=_num(sub, "Capacity (MW)"), hub=hub[keep], sp=sp[keep],
        bucket=bucket(sub["Installation Type"]), year=model_start_year(sub, ref_year),
        country=np.array([POOL_COUNTRY_CODES[c] for c in names[keep]], dtype=object),
        rating=rating,
    )


def table_from_pool(p: PoolInputs, leave_out: str | None = None) -> pd.DataFrame:
    """The table from the pool; leave_out: a country code left out (then a class needs one country
    fewer)."""
    m = np.ones(len(p.cap), bool) if leave_out is None else p.country != leave_out
    return build_table(p.cap[m], p.hub[m], p.sp[m], p.bucket[m], p.year[m], p.country[m],
                       min_countries=MIN_COUNTRIES - (leave_out is not None),
                       rating=None if p.rating is None else p.rating[m])


def leave_one_out(p: PoolInputs, codes=("DE", "FR", "SE", "DK")) -> pd.DataFrame:
    """Per left-out country, bucket and variable: the capacity-weighted means of its register values
    and of the typical values predicted for the same rows by the table built without it, the bias,
    and the capacity-weighted mean absolute error per row (%)."""
    out = []
    for code in codes:
        t = TypicalTable(table_from_pool(p, leave_out=code))
        m = p.country == code
        sp_pred, hub_pred = t.lookup(p.bucket[m], p.year[m])
        variables = (("specific power (W/m2)", p.sp[m], sp_pred), ("hub height (m)", p.hub[m], hub_pred))
        for (var, real, pred), b in ((v, b) for v in variables for b in ("all",) + BUCKETS):
            ok = np.isfinite(real) & ((p.bucket[m] == b) if b != "all" else True)
            if not ok.any():
                continue
            w = p.cap[m][ok]
            reg, prd = real[ok], pred[ok]
            out.append({
                "Left out": code, "Bucket": b, "Variable": var, "MW": round(float(w.sum())),
                "Register mean": float(np.average(reg, weights=w)),
                "Predicted mean": float(np.average(prd, weights=w)),
                "Bias (%)": 100.0 * (np.average(prd, weights=w) / np.average(reg, weights=w) - 1.0),
                "Mean abs. error (%)": 100.0 * float(np.average(np.abs(prd - reg) / reg, weights=w)),
            })
    return pd.DataFrame(out)


# ------------------------------------------------------------------------------------ rating relations (step 13)
#
# Rows with a turbine rating but no rotor or hub (REPD: the United Kingdom) get both from relations
# fitted on the pool rows that have rating, rotor and hub (the same countries and rows as the typical
# table): per bucket, with one intercept per build-year class of the typical table and one slope,
# capacity-weighted least squares in logs:
#   ln rotor = a_class + b ln rating (kW)        ln hub = c_class + d ln rotor (m)
# scripts/build_turbine_typical.py writes them to config.WIND_TURBINE_RELATIONS_CSV and prints the
# leave-one-country-out check (relations_leave_one_out). Only aggregate coefficients are written:
# no row's values can be read off them.

RELATION, REPD_TIP = "rating relation", "repd tip height"
RELATION_COLUMNS = ["Bucket", "Target", "Predictor", "First year", "Last year", "Intercept", "Slope",
                    "Rows", "MW", "Countries", "Residual sd (log)"]
ROTOR, HUB = "rotor diameter (m)", "hub height (m)"
RATING_KW, ROTOR_M = "rating (kW)", "rotor diameter (m)"


@dataclass
class RelationInputs:
    cap: np.ndarray
    rating_kw: np.ndarray
    rotor: np.ndarray
    hub: np.ndarray
    bucket: np.ndarray
    year: np.ndarray
    country: np.ndarray


def relation_inputs(df: pd.DataFrame, ref_year: int, countries=None, operating=None) -> RelationInputs:
    """The pool rows (pool_inputs' rule) that have a rating (capacity / turbines), a rotor giving a
    register specific power, and a register hub height."""
    import wind_fleet
    names = df["Country/Area"].astype(str).to_numpy()
    allowed = set(POOL_COUNTRY_CODES) if countries is None else set(POOL_COUNTRY_CODES) & set(countries)
    ever = wind_fleet.ever_in_operation(df) if operating is None else np.asarray(operating, bool)
    hub, sp = register_values(df)
    with np.errstate(divide="ignore", invalid="ignore"):
        rating = 1000.0 * _num(df, "Capacity (MW)") / _num(df, "Number of turbines")
    rot = _num(df, "Rotor diameter (m)")
    keep = np.isin(names, list(allowed)) & ever & np.isfinite(hub) & np.isfinite(sp) & (rating > 0) & (rot > 0)
    sub = df[keep]
    return RelationInputs(cap=_num(sub, "Capacity (MW)"), rating_kw=rating[keep], rotor=rot[keep], hub=hub[keep],
                          bucket=bucket(sub["Installation Type"]), year=model_start_year(sub, ref_year),
                          country=np.array([POOL_COUNTRY_CODES[c] for c in names[keep]], dtype=object))


def _class_index(table: pd.DataFrame, b: str, years: np.ndarray) -> np.ndarray:
    rows = table[table["Bucket"] == b].reset_index(drop=True)
    out = np.full(len(years), -1)
    for k, r in rows.iterrows():
        lo = -np.inf if pd.isna(r["First year"]) else float(r["First year"])
        hi = np.inf if pd.isna(r["Last year"]) else float(r["Last year"])
        out[(years >= lo) & (years <= hi)] = k
    return out


def fit_relations(p: RelationInputs, classes: pd.DataFrame) -> pd.DataFrame:
    """RELATION_COLUMNS: per bucket and target, one row per class of `classes` (the typical table:
    Bucket, First year, Last year). Capacity-weighted least squares in logs, one slope per bucket and
    target, an intercept per class. A class without rows takes the bucket's mean intercept."""
    out = []
    for b in BUCKETS:
        cls = classes[classes["Bucket"] == b].reset_index(drop=True)
        m = p.bucket == b
        ci = _class_index(classes, b, p.year[m])
        w = p.cap[m]
        for target, pred_name, y, x in ((ROTOR, RATING_KW, np.log(p.rotor[m]), np.log(p.rating_kw[m])),
                                        (HUB, ROTOR_M, np.log(p.hub[m]), np.log(p.rotor[m]))):
            ok = (ci >= 0) & np.isfinite(y) & np.isfinite(x) & (w > 0)
            k = len(cls)
            X = np.zeros((ok.sum(), k + 1))
            X[np.arange(ok.sum()), ci[ok]] = 1.0
            X[:, k] = x[ok]
            sw = np.sqrt(w[ok])
            present = X[:, :k].sum(axis=0) > 0
            cols = np.r_[np.flatnonzero(present), k]
            coef, *_ = np.linalg.lstsq(X[:, cols] * sw[:, None], y[ok] * sw, rcond=None)
            beta = np.full(k + 1, np.nan)
            beta[cols] = coef
            mean_icpt = float(np.average(beta[:k][present], weights=[w[ok][ci[ok] == j].sum() for j in np.flatnonzero(present)]))
            resid = y[ok] - X[:, cols] @ coef
            for j, r in cls.iterrows():
                sel = ok & (ci == j)
                out.append({
                    "Bucket": b, "Target": target, "Predictor": pred_name,
                    "First year": r["First year"], "Last year": r["Last year"],
                    "Intercept": round(float(beta[j]) if present[j] else mean_icpt, 6),
                    "Slope": round(float(beta[k]), 6),
                    "Rows": int(sel.sum()), "MW": round(float(w[sel].sum())),
                    "Countries": " ".join(sorted(set(p.country[m][sel]))),
                    "Residual sd (log)": round(float(np.sqrt(np.average(resid[ci[ok] == j] ** 2, weights=w[ok][ci[ok] == j])))
                                               if present[j] else np.nan, 4),
                })
    t = pd.DataFrame(out, columns=RELATION_COLUMNS)
    t["First year"] = t["First year"].astype("Int64")
    t["Last year"] = t["Last year"].astype("Int64")
    return t


@dataclass(frozen=True)
class RelationTable:
    table: pd.DataFrame   # RELATION_COLUMNS

    @classmethod
    def read(cls, path: str | Path) -> "RelationTable":
        t = pd.read_csv(path, dtype={"Bucket": str, "Target": str, "Countries": str})
        missing = [c for c in RELATION_COLUMNS if c not in t.columns]
        if missing:
            raise ValueError(f"{path}: missing columns {missing}")
        for b in BUCKETS:
            for target in (ROTOR, HUB):
                if not ((t["Bucket"] == b) & (t["Target"] == target)).any():
                    raise ValueError(f"{path}: no relation for {b} {target}")
        return cls(t)

    def predict(self, target: str, buckets: np.ndarray, years: np.ndarray, x: np.ndarray) -> np.ndarray:
        """exp(intercept of the class + slope ln x); NaN where x is not positive."""
        out = np.full(len(years), np.nan)
        lx = np.log(np.where(np.asarray(x, float) > 0, x, np.nan))
        for _, r in self.table[self.table["Target"] == target].iterrows():
            lo = -np.inf if pd.isna(r["First year"]) else float(r["First year"])
            hi = np.inf if pd.isna(r["Last year"]) else float(r["Last year"])
            m = (buckets == r["Bucket"]) & (years >= lo) & (years <= hi)
            out[m] = np.exp(float(r["Intercept"]) + float(r["Slope"]) * lx[m])
        return out

    def rotor(self, buckets, years, rating_kw) -> np.ndarray:
        return self.predict(ROTOR, buckets, years, rating_kw)

    def hub(self, buckets, years, rotor_m) -> np.ndarray:
        return self.predict(HUB, buckets, years, rotor_m)


def specific_power_of(rating_kw, rotor_m) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        return 1000.0 * np.asarray(rating_kw, float) / (np.pi * (np.asarray(rotor_m, float) / 2.0) ** 2)


def relations_leave_one_out(p: RelationInputs, classes: pd.DataFrame, typical: TypicalTable | None = None,
                            pool: PoolInputs | None = None, codes=("DE", "FR", "SE", "DK")) -> pd.DataFrame:
    """Per left-out country and bucket: specific power (rating / swept area of the predicted rotor)
    and hub height (from the predicted rotor) of its rows, with relations fitted without it, against
    the register values; and, for the same rows, the class-only typical values of a typical table
    built without it (pool given) or of `typical`. Capacity-weighted bias of the mean and mean
    absolute error per row (%)."""
    out = []
    for code in codes:
        keep = p.country != code
        sub = RelationInputs(*(getattr(p, f)[keep] for f in ("cap", "rating_kw", "rotor", "hub", "bucket", "year", "country")))
        rel = RelationTable(fit_relations(sub, classes))
        typ = TypicalTable(table_from_pool(pool, leave_out=code)) if pool is not None else typical
        m = p.country == code
        rot = rel.rotor(p.bucket[m], p.year[m], p.rating_kw[m])
        sp_pred = specific_power_of(p.rating_kw[m], rot)
        hub_pred = rel.hub(p.bucket[m], p.year[m], rot)
        sp_reg = specific_power_of(p.rating_kw[m], p.rotor[m])
        sp_typ, hub_typ = typ.lookup(p.bucket[m], p.year[m]) if typ is not None else (np.full(m.sum(), np.nan),) * 2
        for b in ("all",) + BUCKETS:
            sel = (p.bucket[m] == b) if b != "all" else np.ones(m.sum(), bool)
            if not sel.any():
                continue
            w = p.cap[m][sel]
            for var, reg, rel_v, typ_v in (("specific power (W/m2)", sp_reg[sel], sp_pred[sel], sp_typ[sel]),
                                           ("hub height (m)", p.hub[m][sel], hub_pred[sel], hub_typ[sel])):
                rec = {"Left out": code, "Bucket": b, "Variable": var, "MW": round(float(w.sum())),
                       "Register mean": float(np.average(reg, weights=w))}
                for lab, pred in (("relation", rel_v), ("typical", typ_v)):
                    rec[f"Bias {lab} (%)"] = 100.0 * (np.average(pred, weights=w) / np.average(reg, weights=w) - 1.0)
                    rec[f"MAE {lab} (%)"] = 100.0 * float(np.average(np.abs(pred - reg) / reg, weights=w))
                out.append(rec)
    return pd.DataFrame(out)


# ------------------------------------------------------------------------------------ per row

@dataclass
class TurbineAttributes:
    hub_m: np.ndarray
    specific_power: np.ndarray
    hub_source: np.ndarray        # REGISTER, TIP_HEIGHT, REPD_TIP, RELATION or TYPICAL
    sp_source: np.ndarray         # REGISTER, RELATION or TYPICAL


def turbine_rating_kw(df: pd.DataFrame) -> np.ndarray:
    """The turbine rating of rows that give one but no register specific power: "Turbine capacity
    (MW)" (REPD), else capacity / number of turbines; kW, NaN where unknown."""
    tmw = _num(df, "Turbine capacity (MW)")
    with np.errstate(divide="ignore", invalid="ignore"):
        per = _num(df, "Capacity (MW)") / _num(df, "Number of turbines")
    return 1000.0 * np.where(np.isfinite(tmw) & (tmw > 0), tmw, np.where(per > 0, per, np.nan))


def attributes(df: pd.DataFrame, ref_year: int, table: TypicalTable,
               relations: RelationTable | None = None) -> TurbineAttributes:
    """Hub height and specific power of every row of df (see the module docstring).

    relations (step 13): rows without a register specific power that have a turbine rating
    (turbine_rating_kw; REPD rows, and any other register row with a rating but no usable rotor) and
    are not synthetic or CERFRES estimate rows get rotor = relation(rating), specific power = rating /
    swept area ("rating relation"), if within (SP_MIN, SP_MAX); their hub height, where they have no
    register hub, is tip - rotor / 2 where the tip height is in TIP_RANGE and the hub is accepted and
    below the tip ("repd tip height"), else relation(rotor) ("rating relation"). Without relations, as
    step 12 (typical specific power; tip height with the typical specific power)."""
    hub, sp = register_values(df)
    b = bucket(df["Installation Type"]) if "Installation Type" in df.columns else np.full(len(df), ONSHORE, object)
    years = model_start_year(df, ref_year)
    sp_typ, hub_typ = table.lookup(b, years)
    sp_src = np.where(np.isfinite(sp), REGISTER, TYPICAL).astype(object)
    hub_src = np.where(np.isfinite(hub), REGISTER, TYPICAL).astype(object)
    if relations is None:
        sp = np.where(np.isfinite(sp), sp, sp_typ)
        tip = tip_height_hub(df, sp)
        use_tip = ~np.isfinite(hub) & np.isfinite(tip)
        hub_src[use_tip] = TIP_HEIGHT
        hub = np.where(np.isfinite(hub), hub, np.where(use_tip, tip, hub_typ))
        return TurbineAttributes(hub, sp, hub_src, sp_src)

    rating = turbine_rating_kw(df)
    synthetic = np.zeros(len(df), dtype=bool)
    if ID_COL in df.columns:
        synthetic |= df[ID_COL].astype(str).str.startswith(SYNTHETIC_ID_PREFIX).to_numpy()
    if "CERFRES estimate" in df.columns:
        est = df["CERFRES estimate"]
        synthetic |= est.where(est.notna(), False).astype(bool).to_numpy()
    cand = ~np.isfinite(sp) & np.isfinite(rating) & ~synthetic
    rot = relations.rotor(b, years, rating)
    sp_rel = specific_power_of(rating, rot)
    use_rel = cand & np.isfinite(sp_rel) & (sp_rel > SP_MIN) & (sp_rel < SP_MAX)
    sp_src[use_rel] = RELATION
    sp = np.where(np.isfinite(sp), sp, np.where(use_rel, sp_rel, sp_typ))
    # hub: register, else (relation rows) tip - rotor / 2, else relation(rotor); else step 12's rule
    tip = _num(df, "Tip height (m)")
    with np.errstate(invalid="ignore"):
        hub_tip = tip - rot / 2.0
        ok_tip = (use_rel & ~np.isfinite(hub) & np.isfinite(tip) & (tip >= TIP_RANGE[0]) & (tip <= TIP_RANGE[1])
                  & (hub_tip > HUB_MIN) & (hub_tip <= HUB_MAX) & (hub_tip < tip))
        hub_rel = relations.hub(b, years, rot)
        ok_rel = (use_rel & ~np.isfinite(hub) & ~ok_tip & np.isfinite(hub_rel) & (hub_rel > HUB_MIN)
                  & (hub_rel <= HUB_MAX))
    hub_src[ok_tip] = REPD_TIP
    hub_src[ok_rel] = RELATION
    rest = ~np.isfinite(hub) & ~ok_tip & ~ok_rel
    tip12 = tip_height_hub(df, sp)
    use_tip12 = rest & np.isfinite(tip12)
    hub_src[use_tip12] = TIP_HEIGHT
    hub = np.where(np.isfinite(hub), hub,
                   np.where(ok_tip, hub_tip, np.where(ok_rel, hub_rel, np.where(use_tip12, tip12, hub_typ))))
    return TurbineAttributes(hub, sp, hub_src, sp_src)
