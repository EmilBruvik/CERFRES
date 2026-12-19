"""Which farm rows are in operation when, the fixed 2025 fleet, and the official-totals check.

Operating period (in_operation, operating_on)
---------------------------------------------
Rows are in the standard farm table of fleet_sources.py. A row operates on a day when:

- Start: on or after its Start date where that is known; else from config.FLEET_YEAR_ONLY_START
  of its Start year (step 15: 1 July, the middle of the year; to step 14 1 January, so that every
  year held the whole year's new farms from January). A row with neither (or a start year before
  1800) never operates.
- End: up to and including its End date where that is known; else through
  config.FLEET_YEAR_ONLY_END of its Retired year (31 December) where that is known; else it is
  still operating.
- Status: "operating" rows count within that period. "retired" and "mothballed" rows count only
  if they have an End date or Retired year, and only up to it. No other status ever counts.

in_operation(df, year, month) is true for a row that operates on any day of that month (or of
the year, without a month). The as-built fleet of a production month is in_operation(df,
prod_year, month). The fixed 2025 fleet is in_operation(df, 2025, 12): in operation in December
2025. For PV (in_pv_fleet_2025) operating rows without a start year also stay in the 2025 fleet,
as before; PV statuses come from functions.operating_farms(country, "solar").

The rule before v1.3 (legacy_asbuilt_mask) is kept for the before/after QA: status "operating"
and a start year no later than the production year, with no end; v1.2.0 dropped every retired
row from all years.

Correction and exclusion lists
------------------------------
When the tracker tables are loaded, first the correction CSV (config.WIND_FLEET_CORRECTIONS_CSV)
fills missing start years and ends (Retired year, End date) and fixes statuses from national
registers, then rows listed in the
exclusion CSV (config.WIND_FLEET_EXCLUSIONS_CSV) are removed as tracker errors. Both happen
before any fleet is formed. Existing values are never overwritten, except a start year, a
capacity, an installation type or a coordinate by a correction that names the tracker value it
replaces (column Replaces; Romania, the Netherlands): it applies only while the tracker still has
exactly that value.

Official totals
---------------
compare_to_official() compares the fleet's MW in operation with official capacity values
(data/official_*_capacity.csv) on each value's "As of" date; see its docstring.

pandas and numpy only, so the rules can be tested without the weather stack.
"""
from __future__ import annotations

import warnings
from pathlib import Path

import numpy as np
import pandas as pd

FLEET_YEAR = 2025
FLEET_MONTH = 12
OPERATING = "operating"
# Statuses that count only up to a known end (End date or Retired year).
ENDED_STATUSES = ("retired", "mothballed")
MIN_VALID_START_YEAR = 1800

ID_COL = "GEM phase ID"

REASON_EXCLUDED = "exclusion list"
REASON_STATUS = "status"
REASON_NO_START_YEAR = "no start year"
REASON_START_AFTER = f"start year after {FLEET_YEAR}"
REASON_RETIRED = "retired"
# In order of precedence: a row gets the first reason that applies.
REASONS = (REASON_EXCLUDED, REASON_STATUS, REASON_NO_START_YEAR, REASON_START_AFTER, REASON_RETIRED)

# Statuses besides "operating" that v1.2.0 counted as operating, per country (functions.
# operating_farms before this rule). Kept only so the QA list can show the rows that v1.2.0
# included and this rule removes; the simulation does not use them.
V120_EXTRA_WIND_STATUSES: dict[str, tuple[str, ...]] = {
    "Sweden": ("construction",),
    "Germany": ("shelved", "shelved - inferred 2 y"),
    "Austria": ("construction", "pre-construction", "shelved", "shelved - inferred 2 y"),
    "Croatia": ("shelved", "shelved - inferred 2 y"),
    "Luxembourg": ("construction", "pre-construction", "shelved", "shelved - inferred 2 y"),
    "Cyprus": ("construction",),
}

EXCLUSION_COLUMNS = ["GEM phase ID", "Project", "Country", "Capacity (MW)", "Reason", "Source"]
CORRECTION_COLUMNS = ["GEM phase ID", "Project", "Country", "Field", "Value", "Source", "Note"]
# Optional column: the tracker value a correction replaces. For Field "Start year" and
# "Capacity (MW)": the value is then overwritten, but only if the tracker still has exactly this
# value (a guard against tracker updates). Empty: the field is only filled where missing
# (FILL_ONLY_FIELDS). "Capacity (MW)" needs Replaces (REPLACES_REQUIRED): capacities are always
# filled, so a capacity correction is always a replacement. "Installation Type" (step 7: a farm the
# tracker marks offshore that the national statistics count onshore, e.g. the Dutch IJsselmeer and
# dyke farms) also needs Replaces, the tracker's exact text; so do "Latitude" and "Longitude" (a farm
# the tracker places far from where it stands, e.g. a lake farm put in the North Sea).
REPLACES_COL = "Replaces"
COORDINATE_FIELDS = ("Latitude", "Longitude")
REPLACEABLE_FIELDS = ("Start year", "Capacity (MW)", "Installation Type") + COORDINATE_FIELDS
REPLACES_REQUIRED = ("Capacity (MW)", "Installation Type") + COORDINATE_FIELDS
CORRECTABLE_FIELDS = ("Start year", "Status", "Retired year", "End date", "Capacity (MW)", "Installation Type") + COORDINATE_FIELDS
INSTALLATION_TYPES = ("Onshore", "Offshore hard mount", "Offshore floating", "Offshore mount unknown")
# Fields that are only filled where the row has no value (never overwritten without Replaces).
FILL_ONLY_FIELDS = ("Start year", "Retired year", "End date")

QA_COLUMNS = [
    "Country", "Area", "Project", "Phase", "Capacity (MW)", "Status", "Start year", "Retired year",
    "GEM phase ID", "Reason", "Note",
]


def _numeric(df: pd.DataFrame, col: str) -> np.ndarray:
    if col not in df.columns:
        return np.full(len(df), np.nan)
    return pd.to_numeric(df[col], errors="coerce").to_numpy(dtype=float)


def _dates(df: pd.DataFrame, col: str) -> np.ndarray:
    if col not in df.columns:
        return np.full(len(df), np.datetime64("NaT", "D"), dtype="datetime64[D]")
    return pd.to_datetime(df[col], errors="coerce").to_numpy(dtype="datetime64[D]")


def _year_bound(years: np.ndarray, last_day: bool) -> np.ndarray:
    """1 January (or 31 December) of each finite year as datetime64[D]; NaT elsewhere.

    numpy dates, so a typo such as 2925 stays a date (pandas' nanosecond range ends in 2262).
    """
    out = np.full(len(years), np.datetime64("NaT", "D"), dtype="datetime64[D]")
    ok = np.isfinite(years)
    if ok.any():
        y = np.floor(years[ok]).astype(np.int64) - 1970 + (1 if last_day else 0)
        day = y.astype("datetime64[Y]").astype("datetime64[D]")
        out[ok] = day - np.timedelta64(1, "D") if last_day else day
    return out


YEAR_ONLY_START_DEFAULT = "07-01"
YEAR_ONLY_END_DEFAULT = "12-31"


def year_only_days() -> tuple[str, str]:
    """("MM-DD" on which a row with only a start year starts, "MM-DD" on which a row with only a
    retired year ends): config.FLEET_YEAR_ONLY_START and FLEET_YEAR_ONLY_END (step 15)."""
    import config
    return (str(getattr(config, "FLEET_YEAR_ONLY_START", YEAR_ONLY_START_DEFAULT)),
            str(getattr(config, "FLEET_YEAR_ONLY_END", YEAR_ONLY_END_DEFAULT)))


def _year_day(years: np.ndarray, month_day: str) -> np.ndarray:
    """The day month_day ("MM-DD") of each finite year as datetime64[D]; NaT elsewhere (numpy
    dates, as _year_bound)."""
    try:
        month, day = (int(v) for v in str(month_day).split("-"))
        np.datetime64(f"2001-{month:02d}-{day:02d}")      # a valid day in every year (not 29 February)
    except (ValueError, TypeError):
        raise ValueError(f"month_day must be 'MM-DD' (not 02-29), got {month_day!r}") from None
    out = np.full(len(years), np.datetime64("NaT", "D"), dtype="datetime64[D]")
    ok = np.isfinite(years)
    if ok.any():
        y = np.floor(years[ok]).astype(np.int64) - 1970
        first_of_month = y.astype("datetime64[Y]").astype("datetime64[M]") + np.timedelta64(month - 1, "M")
        out[ok] = first_of_month.astype("datetime64[D]") + np.timedelta64(day - 1, "D")
    return out


def operating_period(
    df: pd.DataFrame, operating: tuple[str, ...] | list[str] | set[str] = (OPERATING,)
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(first day, last day, counted) of each row, per the rule in the module docstring.

    first is NaT for rows that never start; last is NaT for rows without an end (open). counted
    is false for rows whose status never counts. operating: the statuses that count without an
    end ("operating"; for PV, functions.operating_farms(country, "solar"), which may be empty).
    """
    status = df["Status"].to_numpy(dtype=object) if "Status" in df.columns else np.full(len(df), None, dtype=object)
    start_year = _numeric(df, "Start year")
    start_year = np.where(start_year >= MIN_VALID_START_YEAR, start_year, np.nan)
    retired_year = _numeric(df, "Retired year")
    retired_year = np.where(retired_year >= MIN_VALID_START_YEAR, retired_year, np.nan)

    start_day, end_day = year_only_days()
    first = _dates(df, "Start date")
    no_date = np.isnat(first)
    first[no_date] = _year_day(start_year[no_date], start_day)

    last = _dates(df, "End date")
    no_end = np.isnat(last)
    last[no_end] = _year_day(retired_year[no_end], end_day)

    operating = set(operating)
    is_operating = np.array([s in operating for s in status], dtype=bool)
    is_ended = np.isin(status, list(ENDED_STATUSES)) & bool(operating)
    counted = is_operating | (is_ended & ~np.isnat(last))
    return first, last, counted


def _active_between(first, last, counted, lo: np.datetime64, hi: np.datetime64) -> np.ndarray:
    """Rows that operate on at least one day of [lo, hi]."""
    starts = ~np.isnat(first) & (first <= hi)
    not_ended = np.isnat(last) | (last >= lo)
    return counted & starts & not_ended


def _month_bounds(year: int, month: int | None) -> tuple[np.datetime64, np.datetime64]:
    if month is None:
        return np.datetime64(f"{year:04d}-01-01"), np.datetime64(f"{year:04d}-12-31")
    if not 1 <= int(month) <= 12:
        raise ValueError(f"month must be 1-12, got {month}")
    lo = np.datetime64(f"{year:04d}-{int(month):02d}-01")
    hi = (lo.astype("datetime64[M]") + np.timedelta64(1, "M")).astype("datetime64[D]") - np.timedelta64(1, "D")
    return lo, hi


def in_operation(
    df: pd.DataFrame, year: int, month: int | None = None, operating=(OPERATING,)
) -> np.ndarray:
    """Rows in operation on any day of the month (or of the year if month is None)."""
    lo, hi = _month_bounds(int(year), month)
    return _active_between(*operating_period(df, operating), lo, hi)


def operating_on(df: pd.DataFrame, date, operating=(OPERATING,)) -> np.ndarray:
    """Rows in operation on one day."""
    day = np.datetime64(pd.Timestamp(date).date(), "D")
    return _active_between(*operating_period(df, operating), day, day)


def ever_in_operation(df: pd.DataFrame, operating=(OPERATING,)) -> np.ndarray:
    """Rows that operate on some day: counted status and a start."""
    first, _, counted = operating_period(df, operating)
    return counted & ~np.isnat(first)


def legacy_asbuilt_mask(df: pd.DataFrame, year: int, operating=(OPERATING,)) -> np.ndarray:
    """The as-built rule before v1.3: status counted and a start year in [1800, year]; no end."""
    status = df["Status"].to_numpy(dtype=object)
    start = _numeric(df, "Start year")
    ok = np.isfinite(start) & (start >= MIN_VALID_START_YEAR) & (start <= year)
    return ok & np.isin(status, list(operating))


def legacy_fleet_2025_mask(df: pd.DataFrame) -> np.ndarray:
    """The 2025 wind fleet rule before the date rule: status "operating", start year in
    [1800, 2025], no Retired year of 2025 or earlier."""
    retired = _numeric(df, "Retired year")
    return legacy_asbuilt_mask(df, FLEET_YEAR) & ~(np.isfinite(retired) & (retired <= FLEET_YEAR))


def fleet_2025_reason(df: pd.DataFrame) -> pd.Series:
    """Why each row is outside the 2025 fleet (in operation in December 2025), or None.

    Reasons in order of precedence: status (never counts: not operating, or retired/mothballed
    without an end), no start year, start after 2025, retired (ended before December 2025).
    The exclusion list is applied at load time.
    """
    first, last, counted = operating_period(df)
    lo, hi = _month_bounds(FLEET_YEAR, FLEET_MONTH)
    reason = np.full(len(df), None, dtype=object)
    unset = np.ones(len(df), dtype=bool)
    conditions = (
        (REASON_STATUS, ~counted),
        (REASON_NO_START_YEAR, np.isnat(first)),
        (REASON_START_AFTER, ~np.isnat(first) & (first > hi)),
        (REASON_RETIRED, ~np.isnat(last) & (last < lo)),
    )
    for name, cond in conditions:
        hit = unset & cond
        reason[hit] = name
        unset &= ~hit
    return pd.Series(reason, index=df.index, dtype=object)


def in_fleet_2025(df: pd.DataFrame) -> np.ndarray:
    """Rows of the fixed 2025 wind fleet: in operation in December 2025."""
    return in_operation(df, FLEET_YEAR, FLEET_MONTH)


def in_pv_fleet_2025(df: pd.DataFrame, operating=(OPERATING,)) -> np.ndarray:
    """Rows of the fixed 2025 PV fleet: in operation in December 2025, plus undated rows of a
    counted status without an end (the PV 2025 fleet has always included undated farms)."""
    first, last, counted = operating_period(df, operating)
    undated = np.isnat(first) & np.isnat(last) & np.isin(df["Status"].to_numpy(dtype=object), list(operating))
    return in_operation(df, FLEET_YEAR, FLEET_MONTH, operating) | undated


def read_exclusions(path: str | Path) -> pd.DataFrame:
    """Read the exclusion CSV. A missing file means no exclusions."""
    path = Path(path)
    if not path.is_file():
        warnings.warn(f"Wind fleet exclusion list not found: {path}; no rows are excluded.", stacklevel=2)
        return pd.DataFrame(columns=EXCLUSION_COLUMNS)
    table = pd.read_csv(path, dtype={ID_COL: str}, encoding="utf-8")
    missing = [c for c in EXCLUSION_COLUMNS if c not in table.columns]
    if missing:
        raise ValueError(f"{path}: missing columns {missing}")
    table[ID_COL] = table[ID_COL].str.strip()
    duplicated = table[ID_COL][table[ID_COL].duplicated()]
    if len(duplicated):
        raise ValueError(f"{path}: duplicated {ID_COL} {sorted(duplicated)}")
    return table


def apply_exclusions(df: pd.DataFrame, exclusions: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Split a tracker table into (kept, excluded) rows by GEM phase ID.

    The excluded rows get a column "Exclusion reason". An ID that is not in the table, or whose
    country or capacity differs from the list, gives a warning: the tracker may have changed.
    """
    if exclusions is None or exclusions.empty:
        return df, df.iloc[0:0].assign(**{"Exclusion reason": pd.Series(dtype=object)})

    ids = df[ID_COL].astype(str).str.strip()
    by_id = exclusions.set_index(ID_COL)
    hit = ids.isin(by_id.index)

    for gem_id, row in by_id.iterrows():
        match = df[ids == gem_id]
        if match.empty:
            warnings.warn(f"Wind fleet exclusion {gem_id} ({row['Project']}) is not in the tracker.", stacklevel=2)
            continue
        tracker = match.iloc[0]
        cap = pd.to_numeric(pd.Series([tracker.get("Capacity (MW)")]), errors="coerce").iloc[0]
        if tracker.get("Country/Area") != row["Country"] or not np.isclose(cap, float(row["Capacity (MW)"])):
            warnings.warn(
                f"Wind fleet exclusion {gem_id}: list says {row['Country']} {row['Capacity (MW)']} MW, "
                f"tracker says {tracker.get('Country/Area')} {cap} MW.",
                stacklevel=2,
            )

    excluded = df[hit].copy()
    excluded["Exclusion reason"] = ids[hit].map(by_id["Reason"]).to_numpy()
    return df[~hit], excluded


def _show(value) -> str:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return "missing"
    if isinstance(value, (float, np.floating)):
        return f"{float(value):g}"
    return f"'{value}'"


def read_corrections(path: str | Path) -> pd.DataFrame:
    """Read the correction CSV. A missing file means no corrections."""
    path = Path(path)
    if not path.is_file():
        warnings.warn(f"Wind fleet correction list not found: {path}; no rows are corrected.", stacklevel=2)
        return pd.DataFrame(columns=CORRECTION_COLUMNS)
    table = pd.read_csv(path, dtype=str, encoding="utf-8", keep_default_na=False)
    missing = [c for c in CORRECTION_COLUMNS if c not in table.columns]
    if missing:
        raise ValueError(f"{path}: missing columns {missing}")
    if REPLACES_COL not in table.columns:
        table[REPLACES_COL] = ""
    for col in ("GEM phase ID", "Field", "Value", REPLACES_COL):
        table[col] = table[col].str.strip()
    bad = sorted(set(table["Field"]) - set(CORRECTABLE_FIELDS))
    if bad:
        raise ValueError(f"{path}: Field must be one of {CORRECTABLE_FIELDS}, got {bad}")
    replacing = table[REPLACES_COL] != ""
    wrong = sorted(set(table.loc[replacing, "Field"]) - set(REPLACEABLE_FIELDS))
    if wrong:
        raise ValueError(f"{path}: {REPLACES_COL} is only allowed for {REPLACEABLE_FIELDS}, got {wrong}")
    needs = table["Field"].isin(REPLACES_REQUIRED) & ~replacing
    if needs.any():
        raise ValueError(f"{path}: {REPLACES_COL} is required for {REPLACES_REQUIRED}, missing for "
                         f"{table.loc[needs, 'GEM phase ID'].tolist()}")
    year_rep = replacing & (table["Field"] == "Start year")
    old_years = pd.to_numeric(table.loc[year_rep, REPLACES_COL], errors="coerce")
    if old_years.isna().any() or (old_years < MIN_VALID_START_YEAR).any() or (old_years != np.floor(old_years)).any():
        raise ValueError(f"{path}: {REPLACES_COL} values must be years, got {table.loc[year_rep, REPLACES_COL].tolist()}")
    cap = table["Field"] == "Capacity (MW)"
    for col in ("Value", REPLACES_COL):
        mw = pd.to_numeric(table.loc[cap, col], errors="coerce")
        if mw.isna().any() or (mw <= 0).any():
            raise ValueError(f"{path}: Capacity (MW) {col} must be positive numbers, got {table.loc[cap, col].tolist()}")
    duplicated = table[table.duplicated(["GEM phase ID", "Field"], keep=False)]
    if len(duplicated):
        raise ValueError(f"{path}: more than one correction for {duplicated[['GEM phase ID', 'Field']].values.tolist()}")
    for field in ("Start year", "Retired year"):
        years = pd.to_numeric(table.loc[table["Field"] == field, "Value"], errors="coerce")
        if years.isna().any() or (years < MIN_VALID_START_YEAR).any() or (years != np.floor(years)).any():
            raise ValueError(f"{path}: {field} values must be years, got {years.tolist()}")
    for field, limit in (("Latitude", 90.0), ("Longitude", 180.0)):
        sel = table["Field"] == field
        for col in ("Value", REPLACES_COL):
            v = pd.to_numeric(table.loc[sel, col], errors="coerce")
            if v.isna().any() or (v.abs() > limit).any():
                raise ValueError(f"{path}: {field} {col} must be degrees, got {table.loc[sel, col].tolist()}")
    types = table.loc[table["Field"] == "Installation Type", "Value"]
    if (~types.isin(INSTALLATION_TYPES)).any():
        raise ValueError(f"{path}: Installation Type values must be one of {INSTALLATION_TYPES}, "
                         f"got {types[~types.isin(INSTALLATION_TYPES)].tolist()}")
    dates = table.loc[table["Field"] == "End date", "Value"]
    parsed = pd.to_datetime(dates, format="%Y-%m-%d", errors="coerce")
    if parsed.isna().any():
        raise ValueError(f"{path}: End date values must be YYYY-MM-DD, got {dates[parsed.isna()].tolist()}")
    return table


def _existing_end(out: pd.DataFrame, row) -> tuple[pd.Timestamp | None, float | None]:
    """(End date, Retired year) of a row; None where missing or invalid."""
    end = pd.to_datetime(out.at[row, "End date"], errors="coerce") if "End date" in out.columns else pd.NaT
    ret = pd.to_numeric(pd.Series([out.at[row, "Retired year"] if "Retired year" in out.columns else None]),
                        errors="coerce").iloc[0]
    return (None if pd.isna(end) else end), (float(ret) if np.isfinite(ret) and ret >= MIN_VALID_START_YEAR else None)


def apply_corrections(
    df: pd.DataFrame, corrections: pd.DataFrame, verbose: bool = True
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (corrected copy of df, log of what was done with each correction).

    Start year: filled only where the row has no valid start year. A row that already has a
    start year is never overwritten: if it differs from the correction, warn and skip; if it is
    equal, the correction is skipped as redundant. Exception: a correction with a Replaces year
    (column REPLACES_COL) overwrites the start year, but only if the row's start year is exactly
    that year; otherwise (a different or missing year) it warns and is skipped.
    Capacity (MW), Latitude, Longitude: always with Replaces; overwritten only if the row's value
    is the replaced value (within 1e-6; else warn and skip).
    Installation Type: always with Replaces, the tracker's exact text (stripped); the value is one
    of INSTALLATION_TYPES.
    Status: replaces the row's status, which is the point of the correction (e.g. 'mothballed'
    -> 'operating' for a plant the national register lists in operation). A row that already has
    the corrected status is skipped as redundant, with a warning.
    Retired year / End date (YYYY-MM-DD): the end of a farm that a register lists as
    decommissioned. Filled only where the row has no end: a row with an End date or a Retired year
    is never changed (warn and skip; redundant if equal), except that an End date is filled where
    the Retired year is the same year. An End date also fills an empty Retired year with its year.
    The status is not changed: an "operating" row with an end counts up to it (in_operation).
    An ID that is not in the table, or whose country differs, gives a warning and is skipped.
    The log has the correction columns, Replaces, Old and Action ('applied', 'applied (replaced)',
    'skipped: ...').
    """
    out = df.copy()
    log = []
    log_columns = CORRECTION_COLUMNS + [REPLACES_COL, "Old", "Action"]
    if corrections is None or corrections.empty:
        return out, pd.DataFrame(columns=log_columns)
    if REPLACES_COL not in corrections.columns:
        corrections = corrections.assign(**{REPLACES_COL: ""})

    ids = out[ID_COL].astype(str).str.strip()
    for _, corr in corrections.iterrows():
        gem_id, field, value = corr["GEM phase ID"], corr["Field"], corr["Value"]
        rows = out.index[ids == gem_id]
        label = f"{gem_id} {corr['Project']} ({corr['Country']})"
        entry = dict(corr) | {"Old": None}
        if len(rows) != 1:
            entry["Action"] = "skipped: not in tracker"
            warnings.warn(f"Wind fleet correction {label}: {len(rows)} tracker rows with this ID; skipped.", stacklevel=2)
            log.append(entry)
            continue
        row = rows[0]
        if out.at[row, "Country/Area"] != corr["Country"]:
            entry["Action"] = "skipped: country differs"
            warnings.warn(
                f"Wind fleet correction {label}: tracker country is {out.at[row, 'Country/Area']}; skipped.", stacklevel=2
            )
            log.append(entry)
            continue
        old = out.at[row, field] if field in out.columns else None
        entry["Old"] = old
        if field in ("Retired year", "End date"):
            end, ret = _existing_end(out, row)
            if field == "Retired year":
                new = float(value)
                if ret is not None or end is not None:
                    have = ret if ret is not None else float(end.year)
                    if have == new:
                        entry["Action"] = "skipped: tracker already has this end"
                        warnings.warn(f"Wind fleet correction {label}: Retired year is already {have:g}; redundant.",
                                      stacklevel=2)
                    else:
                        entry["Action"] = "skipped: tracker has a different end"
                        warnings.warn(
                            f"Wind fleet correction {label}: tracker ends in {have:g}, correction says Retired year "
                            f"{new:g}; existing ends are never overwritten, skipped.", stacklevel=2)
                    log.append(entry)
                    continue
                out.at[row, field] = new
            else:
                new = pd.Timestamp(value)
                if end is not None or (ret is not None and ret != new.year):
                    if end is not None and end == new:
                        entry["Action"] = "skipped: tracker already has this end"
                        warnings.warn(f"Wind fleet correction {label}: End date is already {end:%Y-%m-%d}; redundant.",
                                      stacklevel=2)
                    else:
                        have = f"{end:%Y-%m-%d}" if end is not None else f"Retired year {ret:g}"
                        entry["Action"] = "skipped: tracker has a different end"
                        warnings.warn(
                            f"Wind fleet correction {label}: tracker ends {have}, correction says End date "
                            f"{new:%Y-%m-%d}; existing ends are never overwritten, skipped.", stacklevel=2)
                    log.append(entry)
                    continue
                if "End date" not in out.columns:
                    out["End date"] = pd.Series(pd.NaT, index=out.index, dtype="datetime64[ns]")
                out["End date"] = pd.to_datetime(out["End date"], errors="coerce")
                out.at[row, "End date"] = new
                if ret is None and "Retired year" in out.columns:
                    out.at[row, "Retired year"] = float(new.year)
            entry["Action"] = "applied"
            log.append(entry)
            if verbose:
                shown = f"{new:%Y-%m-%d}" if field == "End date" else f"{new:g}"
                print(f"Wind tracker correction {label}: {field} {_show(old)} -> {shown} ({corr['Source']})", flush=True)
            continue
        replaces = corr[REPLACES_COL]
        replaces = "" if replaces is None or (isinstance(replaces, float) and np.isnan(replaces)) else str(replaces).strip()
        if field == "Capacity (MW)" or field in COORDINATE_FIELDS:
            new = float(value)
            old_num = pd.to_numeric(pd.Series([old]), errors="coerce").iloc[0]
            if not replaces or not (np.isfinite(old_num) and abs(old_num - float(replaces)) <= 1e-6):
                entry["Action"] = ("skipped: tracker capacity is not the one replaced" if field == "Capacity (MW)"
                                   else f"skipped: tracker {field.lower()} is not the one replaced")
                warnings.warn(
                    f"Wind fleet correction {label}: replaces {field} {replaces or 'missing'}, but the tracker "
                    f"has {_show(old)}; skipped.", stacklevel=2)
                log.append(entry)
                continue
            out.at[row, field] = new
            entry["Action"] = "applied (replaced)"
            log.append(entry)
            if verbose:
                print(f"Wind tracker correction {label}: {field} {_show(old)} -> {new:g} (replaced; {corr['Source']})",
                      flush=True)
            continue
        if field == "Installation Type":
            have = "" if old is None or (isinstance(old, float) and np.isnan(old)) else str(old).strip()
            if have != replaces:
                entry["Action"] = "skipped: tracker installation type is not the one replaced"
                warnings.warn(
                    f"Wind fleet correction {label}: replaces Installation Type {replaces!r}, but the tracker has "
                    f"{have!r}; skipped.", stacklevel=2)
                log.append(entry)
                continue
            out.at[row, field] = value
            entry["Action"] = "applied (replaced)"
            log.append(entry)
            if verbose:
                print(f"Wind tracker correction {label}: {field} {have!r} -> {value!r} (replaced; {corr['Source']})",
                      flush=True)
            continue
        if field == "Start year" and replaces:
            new = float(value)
            old_num = pd.to_numeric(pd.Series([old]), errors="coerce").iloc[0]
            if not (np.isfinite(old_num) and old_num == float(replaces)):
                entry["Action"] = "skipped: tracker start year is not the one replaced"
                warnings.warn(
                    f"Wind fleet correction {label}: replaces Start year {float(replaces):g}, but the tracker has "
                    f"{_show(old)}; skipped.", stacklevel=2)
                log.append(entry)
                continue
            out.at[row, field] = new
            entry["Action"] = "applied (replaced)"
            log.append(entry)
            if verbose:
                print(f"Wind tracker correction {label}: {field} {_show(old)} -> {new:g} (replaced; {corr['Source']})",
                      flush=True)
            continue
        if field == "Start year":
            new = float(value)
            old_num = pd.to_numeric(pd.Series([old]), errors="coerce").iloc[0]
            if np.isfinite(old_num) and old_num >= MIN_VALID_START_YEAR:
                if old_num == new:
                    entry["Action"] = "skipped: tracker already has this start year"
                    warnings.warn(f"Wind fleet correction {label}: Start year is already {old_num:g}; redundant.", stacklevel=2)
                else:
                    entry["Action"] = "skipped: tracker has a different start year"
                    warnings.warn(
                        f"Wind fleet correction {label}: tracker Start year is {old_num:g}, correction says {new:g}; "
                        "existing start years are never overwritten, skipped.",
                        stacklevel=2,
                    )
                log.append(entry)
                continue
        else:
            new = value
            if old == new:
                entry["Action"] = "skipped: tracker already has this status"
                warnings.warn(f"Wind fleet correction {label}: Status is already '{new}'; redundant.", stacklevel=2)
                log.append(entry)
                continue
        out.at[row, field] = new
        entry["Action"] = "applied"
        log.append(entry)
        if verbose:
            print(
                f"Wind tracker correction {label}: {field} {_show(old)} -> {_show(new)} ({corr['Source']})", flush=True
            )
    return out, pd.DataFrame(log, columns=log_columns)


# ------------------------------------------------------------------------------ register additions

# Farms that an openly licensed register lists and the farm list (GEM) lacks (step 7b): one row
# per farm in data/wind_fleet_additions.csv, appended to the fleet of a country whose farm list
# stays GEM (weather_energy_monthly.load_wind_tracker), before the regional scaling, so the
# CERFRES estimate rows shrink by what they add. ID: "<register prefix>:<register ID>" (never a GEM
# phase ID); Source names the register and its licence; Note says why the farm is not a GEM row.
ADDITION_COLUMNS = ["ID", "Project", "Country", "State/Province", "Capacity (MW)", "Start date", "End date",
                    "Latitude", "Longitude", "Installation Type", "Number of turbines", "Turbine model", "Source",
                    "Note"]


def _addition_start(values: pd.Series) -> pd.Series:
    """Start dates of additions: YYYY-MM-DD, or YYYY (read as 1 January, for the order checks)."""
    v = values.astype(str).str.strip()
    year_only = v.str.fullmatch(r"\d{4}")
    out = pd.to_datetime(v.where(~year_only), format="%Y-%m-%d", errors="coerce")
    out[year_only] = pd.to_datetime(v[year_only] + "-01-01", format="%Y-%m-%d")
    return out


def read_additions(path: str | Path, missing_ok: bool = False) -> pd.DataFrame:
    """Read and check the additions CSV (ADDITION_COLUMNS). A missing file is an error (step 8: a
    fresh clone without data/wind_fleet_additions.csv would silently lose the register farms);
    missing_ok=True reads it as no additions. "No additions" on purpose is additions_path=""
    (weather_energy_monthly.load_wind_tracker). Checks: unique IDs with a register prefix
    ("PREFIX:..."), positive capacity, Start date as YYYY-MM-DD or, for a register that gives only
    the year (Navarra), YYYY; End date where given as YYYY-MM-DD, after the start; coordinates in
    degrees, an Installation Type of INSTALLATION_TYPES, a Source."""
    path = Path(path)
    if not path.is_file():
        if missing_ok:
            return pd.DataFrame(columns=ADDITION_COLUMNS)
        raise FileNotFoundError(f"wind fleet additions file missing: {path} (pass additions_path='' for none)")
    t = pd.read_csv(path, dtype=str, encoding="utf-8", keep_default_na=False)
    missing = [c for c in ADDITION_COLUMNS if c not in t.columns]
    if missing:
        raise ValueError(f"{path}: missing columns {missing}")
    for c in ADDITION_COLUMNS:
        t[c] = t[c].str.strip()
    bad_id = t[~t["ID"].str.match(r"^[A-Z][A-Z0-9_]*:\S+$")]
    if len(bad_id):
        raise ValueError(f"{path}: ID must be '<REGISTER>:<id>', got {bad_id['ID'].tolist()[:5]}")
    dup = t[t["ID"].duplicated(keep=False)]
    if len(dup):
        raise ValueError(f"{path}: duplicated ID {sorted(set(dup['ID']))[:5]}")
    mw = pd.to_numeric(t["Capacity (MW)"], errors="coerce")
    if mw.isna().any() or (mw <= 0).any():
        raise ValueError(f"{path}: Capacity (MW) must be positive, got {t.loc[mw.isna() | (mw <= 0), 'Capacity (MW)'].tolist()}")
    start = _addition_start(t["Start date"])
    if start.isna().any():
        raise ValueError(f"{path}: Start date must be YYYY-MM-DD or YYYY, got {t.loc[start.isna(), 'Start date'].tolist()}")
    has_end = t["End date"] != ""
    end = pd.to_datetime(t["End date"].where(has_end), format="%Y-%m-%d", errors="coerce")
    if (has_end & end.isna()).any() or (has_end & (end < start)).any():
        raise ValueError(f"{path}: End date must be YYYY-MM-DD after the Start date")
    for col, limit in (("Latitude", 90.0), ("Longitude", 180.0)):
        v = pd.to_numeric(t[col], errors="coerce")
        if v.isna().any() or (v.abs() > limit).any():
            raise ValueError(f"{path}: {col} must be degrees, got {t.loc[v.isna() | (v.abs() > limit), col].tolist()}")
    if (~t["Installation Type"].isin(INSTALLATION_TYPES)).any():
        raise ValueError(f"{path}: Installation Type must be one of {INSTALLATION_TYPES}")
    if (t["Source"] == "").any():
        raise ValueError(f"{path}: every addition needs a Source")
    return t


def addition_rows(additions: pd.DataFrame) -> pd.DataFrame:
    """The additions as farm rows (GEM's wind columns plus the standard ones): Status "operating"
    (or "retired" where an End date is given), Start year from the Start date (a year-only start
    gives the Start year and no Start date, so it starts on config.FLEET_YEAR_ONLY_START like a GEM row), Phase
    Name "--", GEM phase ID and Source ID = ID."""
    a = additions.reset_index(drop=True)
    start = _addition_start(a["Start date"])
    year_only = a["Start date"].astype(str).str.strip().str.fullmatch(r"\d{4}").to_numpy()
    end = pd.to_datetime(a["End date"].where(a["End date"] != ""), format="%Y-%m-%d", errors="coerce")
    return pd.DataFrame({
        "Country/Area": a["Country"], "Project Name": a["Project"], "Phase Name": "--",
        "Capacity (MW)": pd.to_numeric(a["Capacity (MW)"]).astype(float),
        "Status": np.where(end.notna(), "retired", OPERATING),
        "Start year": start.dt.year.astype(float), "Retired year": end.dt.year.astype(float),
        "Latitude": pd.to_numeric(a["Latitude"]).astype(float), "Longitude": pd.to_numeric(a["Longitude"]).astype(float),
        "Installation Type": a["Installation Type"], ID_COL: a["ID"], "Start date": start.where(~year_only),
        "End date": end,
        "Number of turbines": pd.to_numeric(a["Number of turbines"], errors="coerce"),
        "Turbine model": a["Turbine model"].replace("", None), "Source": a["Source"], "Source ID": a["ID"],
        "State/Province": a["State/Province"].replace("", None),
    })


def qa_table(
    kept: pd.DataFrame,
    excluded: pd.DataFrame,
    area: pd.Series | None = None,
    countries: set[str] | None = None,
) -> pd.DataFrame:
    """The rows the pipeline drops from the 2025 fleet, with a reason each.

    Lists every excluded row, and the kept rows that v1.2.0 treated as operating: status
    "operating", or a status in V120_EXTRA_WIND_STATUSES for the row's country. Statuses no
    version counted (announced, cancelled, ...) are not listed. area maps the row index of kept
    and excluded to an area code; countries limits the table to the modelled countries.
    """
    def v120_operating(df: pd.DataFrame) -> np.ndarray:
        status = df["Status"]
        extra = df["Country/Area"].map(lambda c: V120_EXTRA_WIND_STATUSES.get(c, ()))
        return ((status == OPERATING) | pd.Series(
            [s in e for s, e in zip(status, extra)], index=df.index, dtype=bool
        )).to_numpy()

    parts = []
    if excluded is not None and len(excluded):
        ex = excluded.copy()
        ex["Reason"] = REASON_EXCLUDED
        ex["Note"] = ex["Exclusion reason"]
        parts.append(ex)
    reason = fleet_2025_reason(kept)
    dropped = kept[reason.notna().to_numpy() & v120_operating(kept)].copy()
    dropped["Reason"] = reason[dropped.index]
    dropped["Note"] = None
    parts.append(dropped)

    rows = pd.concat(parts)
    if countries is not None:
        rows = rows[rows["Country/Area"].isin(countries)]
    out = pd.DataFrame(
        {
            "Country": rows["Country/Area"],
            "Area": area.reindex(rows.index) if area is not None else None,
            "Project": rows["Project Name"],
            "Phase": rows["Phase Name"] if "Phase Name" in rows.columns else None,
            "Capacity (MW)": pd.to_numeric(rows["Capacity (MW)"], errors="coerce"),
            "Status": rows["Status"],
            "Start year": pd.to_numeric(rows["Start year"], errors="coerce"),
            "Retired year": _numeric(rows, "Retired year"),
            "GEM phase ID": rows[ID_COL],
            "Reason": rows["Reason"],
            "Note": rows["Note"],
        },
        columns=QA_COLUMNS,
    )
    order = {r: k for k, r in enumerate(REASONS)}
    out = out.assign(_r=out["Reason"].map(order)).sort_values(
        ["Country", "_r", "Capacity (MW)"], ascending=[True, True, False]
    )
    return out.drop(columns="_r").reset_index(drop=True)


def summary_by_country(qa: pd.DataFrame) -> pd.DataFrame:
    """MW dropped per country (rows) and reason (columns, in REASONS order)."""
    table = qa.pivot_table(index="Country", columns="Reason", values="Capacity (MW)", aggfunc="sum", fill_value=0.0)
    return table.reindex(columns=[r for r in REASONS if r in table.columns])


def summary_lines(qa: pd.DataFrame) -> list[str]:
    """One line per country with MW dropped per reason."""
    lines = []
    for country, row in summary_by_country(qa).iterrows():
        parts = [f"{mw:.1f} MW {reason}" for reason, mw in row.items() if mw > 0]
        if parts:
            lines.append(f"Wind {FLEET_YEAR} fleet, {country}: dropped " + ", ".join(parts))
    return lines


# ------------------------------------------------------------------------------ official totals

OFFICIAL_COLUMNS = [
    "Country", "Area", "Year", "As of", "Onshore (MW)", "Offshore (MW)", "Total (MW)",
    "Source", "URL", "Retrieved", "Licence", "Note",
]
SOURCE_ENERGY_CHARTS = "Energy-Charts"
SOURCE_ENTSOE = "ENTSO-E NGC"
SOURCE_EUROSTAT = "Eurostat nrg_inf_epcrw"
# ENTSO-E Transparency Platform, installed capacity per production type (14.1.A; document type
# A68, process type A33), per bidding zone, as of 1 January of the year (step 5c). Its Area is the
# bidding zone (SE1, DE-LU, IT-North, ...; the country code where zone and country coincide).
SOURCE_ENTSOE_A68 = "ENTSO-E Transparency, A68"
# Preferred official value per area and year (one ranking for the totals QA and the scaling
# targets, step 7b: preference_rank). Wind: national (any source not named here) first, then
# Eurostat (the national statistics at the year end), then Energy-Charts, ENTSO-E NGC and ENTSO-E A68.
# Eurostat comes before Energy-Charts because Energy-Charts' yearly wind values run ahead of the year
# end in many countries (offshore farms a year early in BE and NL; NL 2015-2023, BE 2016-2020, HR
# 2014-2019, FR 2014-2016, PL, RS, NO 2019-2020; docs/fleet_sources.md, step 7b). A68 stays last, so
# its rows never replace a country value that another source gives (step 5c). Before step 7b the
# order was Energy-Charts, ENTSO-E NGC, Eurostat (PV_SOURCE_RANK, kept for PV).
SOURCE_RANK = {SOURCE_EUROSTAT: 1, SOURCE_ENERGY_CHARTS: 2, SOURCE_ENTSOE: 3, SOURCE_ENTSOE_A68: 4}
# PV: national, Energy-Charts, ENTSO-E NGC, Eurostat, A68 (Eurostat's PV is the all-PV series that
# official_residual countries list explicitly in config.PV_DISTRIBUTED_SERIES).
PV_SOURCE_RANK = {SOURCE_ENERGY_CHARTS: 1, SOURCE_ENTSOE: 2, SOURCE_EUROSTAT: 3, SOURCE_ENTSOE_A68: 4}
NATIONAL_RANK = 0
# a source outside an area's preference list ranks after every listed one (preference_rank)
UNLISTED_OFFSET = 100
# A Note starting with this keeps the value in the table but out of the comparison.
NOT_FOR_QA = "not used in QA"
# A PV value whose Note contains this covers rooftop PV; it is compared with utility + distributed.
ROOFTOP_INCLUDED = "includes rooftop PV"
COMPONENTS = ("onshore", "offshore", "total")
FLAG_OK, FLAG_CHECK, FLAG_GAP, FLAG_NONE = "ok", "check", "gap", "no ratio"
OK_TOLERANCE = 0.05
CHECK_TOLERANCE = 0.15

COMPARISON_COLUMNS = [
    "Country", "Area", "Year", "As of", "Fleet date", "Source", "Component", "Fleet (MW)",
    "Fleet incl. distributed (MW)", "Compared fleet (MW)", "Official (MW)", "Difference (MW)", "Ratio",
    "Flag", "Used", "Preferred", "Note",
]


def read_official(path: str | Path) -> pd.DataFrame:
    """Read an official capacity CSV (OFFICIAL_COLUMNS); As of becomes a datetime."""
    table = pd.read_csv(path, encoding="utf-8", keep_default_na=False, na_values=[""])
    missing = [c for c in OFFICIAL_COLUMNS if c not in table.columns]
    if missing:
        raise ValueError(f"{path}: missing columns {missing}")
    table["As of"] = pd.to_datetime(table["As of"], errors="raise")
    for col in ("Onshore (MW)", "Offshore (MW)", "Total (MW)"):
        table[col] = pd.to_numeric(table[col], errors="raise")
    table["Note"] = table["Note"].astype(object).where(table["Note"].notna(), "").astype(str)
    key = ["Area", "Year", "Source", "As of"]
    dup = table[table.duplicated(key, keep=False)]
    if len(dup):
        raise ValueError(f"{path}: duplicated {key}: {dup[key].values.tolist()[:5]}")
    return table


def flag(ratio: float) -> str:
    """ok within ±5 %, check within ±15 %, else gap; 'no ratio' where the ratio is undefined."""
    if ratio is None or not np.isfinite(ratio):
        return FLAG_NONE
    dev = abs(ratio - 1.0)
    if dev <= OK_TOLERANCE + 1e-12:
        return FLAG_OK
    if dev <= CHECK_TOLERANCE + 1e-12:
        return FLAG_CHECK
    return FLAG_GAP


def fleet_date(as_of) -> pd.Timestamp:
    """The day the fleet is taken on for an official value.

    A value as of 1 January is compared with the fleet on 31 December of the year before (a
    value of the year's start; to step 14 the fleet on 1 January also held the whole year's rows
    with only a start year).
    """
    day = pd.Timestamp(as_of).normalize()
    if day.month == 1 and day.day == 1:
        return day - pd.Timedelta(days=1)
    return day


def source_rank(source: str, default: dict[str, int] | None = None) -> int:
    """The default rank of an official source (lower is preferred): default (SOURCE_RANK for wind,
    PV_SOURCE_RANK for PV), NATIONAL_RANK for any source it does not name."""
    return (SOURCE_RANK if default is None else default).get(source, NATIONAL_RANK)


def preference_rank(source: str, preferred=None, default: dict[str, int] | None = None) -> int:
    """The rank of an official source for one area (lower is preferred). The one ranking of the
    scaling targets (wind_regional_scaling.series, pv_distributed.official_year_ends) and the totals
    QA (compare_to_official), step 7b.

    preferred: the area's own source list, in order of preference (a scaled country's target
    sources: config.WIND_REGIONAL_SCALING[country]["sources"], config.PV_DISTRIBUTED_SERIES[country]
    ["sources"], or config.WIND_SOURCE_PREFERENCE): a listed source ranks by its position; any other
    after all listed ones, by source_rank (the targets never take it, the QA only where no listed
    source has a value). preferred None or empty: source_rank alone."""
    if preferred:
        pref = list(preferred)
        if source in pref:
            return pref.index(source)
        return UNLISTED_OFFSET + source_rank(source, default)
    return source_rank(source, default)


def preferred_source(sources, preferred=None, default: dict[str, int] | None = None):
    """The best of sources by preference_rank (first on ties), or None for none."""
    sources = list(sources)
    if not sources:
        return None
    return min(sources, key=lambda s: preference_rank(s, preferred, default))


def _official_components(row) -> dict[str, float]:
    vals = {
        "onshore": row["Onshore (MW)"], "offshore": row["Offshore (MW)"], "total": row["Total (MW)"],
    }
    vals = {k: float(v) for k, v in vals.items() if v is not None and np.isfinite(v)}
    if "total" not in vals and "onshore" in vals and "offshore" in vals:
        vals["total"] = vals["onshore"] + vals["offshore"]
    return vals


def summary_component(components) -> str:
    """The component a row is judged on: total if given, else onshore, else offshore."""
    for comp in ("total", "onshore", "offshore"):
        if comp in components:
            return comp
    raise ValueError("no component")


def compare_to_official(
    fleet: pd.DataFrame,
    official: pd.DataFrame,
    area_rows: dict[str, np.ndarray],
    years=range(2000, FLEET_YEAR + 1),
    operating=(OPERATING,),
    scale: dict[str, float] | None = None,
    kind: str = "wind",
    distributed_on=None,
    capacity_on=None,
    preference: dict | None = None,
) -> pd.DataFrame:
    """Fleet MW in operation against every official value of the given areas and years.

    fleet: standard farm table. area_rows maps an official Area (country code or zone) to a
    boolean mask over fleet. For each official row, the fleet is taken on fleet_date(As of) with
    operating_on(); onshore/offshore split by Installation Type (wind). Each given component
    (onshore, offshore, total; total = onshore + offshore where only those are given) gets a
    row with the difference (fleet - official) and the ratio (fleet / official) and its flag.

    PV (kind="pv"): scale maps an area to the distributed-capacity scale of select_pv_fleet, so
    "Fleet incl. distributed" = utility fleet x scale, as the model uses it. A PV value whose Note
    contains ROOFTOP_INCLUDED is compared with that; others with the utility fleet.
    distributed_on (PV, optional) maps an area to a function of the fleet date that gives its
    distributed MW on that day (a dated distributed table, e.g. MaStR); for those areas
    "Fleet incl. distributed" = utility fleet + that value instead of utility x scale.
    capacity_on (optional): a function of the fleet date that gives each row's MW on that day
    (e.g. Capacity (MW) times the PV scaling multiplier of pv_regional_scaling); default the
    Capacity (MW) column.

    Used is false for values whose Note starts with NOT_FOR_QA. Preferred marks, per area and
    year, the judged component of the used value with the best preference_rank (ties: the later As
    of): preference maps an area to its own source list (a scaled country's target sources, so the
    QA judges it against the value its scaling targets; step 7b); other areas take the default order
    (wind: national, Eurostat, Energy-Charts, ENTSO-E NGC, A68; PV: national, Energy-Charts, ENTSO-E
    NGC, Eurostat, A68). Every other source stays in the table (Preferred false).
    """
    default = PV_SOURCE_RANK if kind == "pv" else SOURCE_RANK
    preference = preference or {}
    first, last, counted = operating_period(fleet, operating)
    mw = pd.to_numeric(fleet["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    if kind == "wind" and "Installation Type" in fleet.columns:
        offshore = fleet["Installation Type"].astype(str).str.lower().str.contains("offshore", regex=False).to_numpy(dtype=bool)
    else:
        offshore = np.zeros(len(fleet), dtype=bool)
    years = set(int(y) for y in years)
    rows = []
    cache: dict = {}
    for _, off in official.iterrows():
        area = off["Area"]
        if int(off["Year"]) not in years or area not in area_rows:
            continue
        day = fleet_date(off["As of"])
        key = (area, day)
        if key not in cache:
            d = np.datetime64(day.date(), "D")
            active = _active_between(first, last, counted, d, d) & area_rows[area]
            if capacity_on is not None:
                mw = np.asarray(capacity_on(day), dtype=float)
            cache[key] = {
                "onshore": float(mw[active & ~offshore].sum()),
                "offshore": float(mw[active & offshore].sum()),
                "total": float(mw[active].sum()),
            }
        fleet_mw = cache[key]
        used = not str(off["Note"]).startswith(NOT_FOR_QA)
        comps = _official_components(off)
        s = (scale or {}).get(area)
        dist_fn = (distributed_on or {}).get(area)
        has_dist = kind == "pv" and (s is not None or dist_fn is not None)
        dist_day = float(dist_fn(day)) if (kind == "pv" and dist_fn is not None) else None
        for comp, value in comps.items():
            fmw = fleet_mw[comp]
            if not has_dist:
                with_dist = np.nan
            elif dist_day is not None:
                with_dist = fmw + dist_day
            else:
                with_dist = fmw * s
            compared = with_dist if (has_dist and ROOFTOP_INCLUDED in off["Note"]) else fmw
            if value > 0:
                ratio = compared / value
                flagged = flag(ratio)
            else:  # official zero: agreement only if the fleet has nothing either
                ratio = np.nan
                flagged = FLAG_OK if compared == 0 else FLAG_GAP
            rows.append({
                "Country": off["Country"], "Area": area, "Year": int(off["Year"]),
                "As of": pd.Timestamp(off["As of"]).date().isoformat(), "Fleet date": day.date().isoformat(),
                "Source": off["Source"], "Component": comp, "Fleet (MW)": fmw,
                "Fleet incl. distributed (MW)": with_dist, "Compared fleet (MW)": compared,
                "Official (MW)": value, "Difference (MW)": compared - value, "Ratio": ratio,
                "Flag": flagged,
                "Used": used, "Preferred": False, "Note": off["Note"],
                "_rank": preference_rank(off["Source"], preference.get(area), default),
                "_judged": comp == summary_component(comps),
            })
    out = pd.DataFrame(rows)
    if out.empty:
        return pd.DataFrame(columns=COMPARISON_COLUMNS)
    cand = out[out["Used"] & out["_judged"]].sort_values(["Area", "Year", "_rank", "As of"],
                                                          ascending=[True, True, True, False])
    out.loc[cand.groupby(["Area", "Year"]).head(1).index, "Preferred"] = True
    out = out.sort_values(["Area", "Year", "_rank", "Source", "As of", "Component"]).reset_index(drop=True)
    return out[COMPARISON_COLUMNS]


def preferred_table(comparison: pd.DataFrame, year: int | None = None) -> pd.DataFrame:
    """The preferred comparison row per area and year (optionally one year)."""
    out = comparison[comparison["Preferred"]]
    if year is not None:
        out = out[out["Year"] == year]
    return out.reset_index(drop=True)


OTHER_SOURCES_COL = "Other sources (ratio)"


def preferred_with_others(comparison: pd.DataFrame, year: int | None = None) -> pd.DataFrame:
    """preferred_table with the other sources of the same area and year beside it (step 7b): one
    column "Ratio <source>" per source (its judged component, used values only; the latest As of),
    and OTHER_SOURCES_COL, e.g. "Energy-Charts 0.95; ENTSO-E NGC 0.97", in the default order."""
    pref = preferred_table(comparison, year)
    if pref.empty:
        return pref.assign(**{OTHER_SOURCES_COL: pd.Series(dtype=object)})
    c = comparison[comparison["Used"]]
    if year is not None:
        c = c[c["Year"] == year]
    judged = c.groupby(["Area", "Source", "Year", "As of"])["Component"].transform(lambda s: summary_component(set(s)))
    c = c[c["Component"] == judged].sort_values("As of").drop_duplicates(["Area", "Year", "Source"], keep="last")
    wide = c.pivot_table(index=["Area", "Year"], columns="Source", values="Ratio", aggfunc="first")
    order = sorted(wide.columns, key=lambda s: (source_rank(s), s))
    wide = wide[order]
    out = pref.join(wide.add_prefix("Ratio "), on=["Area", "Year"])
    texts = []
    for _, r in out.iterrows():
        parts = [f"{s} {r['Ratio ' + s]:.2f}" for s in order
                 if s != r["Source"] and np.isfinite(r.get("Ratio " + s, np.nan))]
        texts.append("; ".join(parts))
    out[OTHER_SOURCES_COL] = texts
    return out


DRIFT_MIN_OFFICIAL_MW = 200.0


def ratio_drift(comparison: pd.DataFrame, first: int = 2010, last: int = FLEET_YEAR,
                areas: set[str] | None = None, min_official_mw: float = DRIFT_MIN_OFFICIAL_MW) -> pd.DataFrame:
    """How much each area's fleet/official ratio moves over [first, last], within one source.

    Years whose official value is below min_official_mw are left out: a small fleet's ratio
    swings with a single farm (0 -> 2 for a country going from 0 to 30 MW) and would fill the list.
    For each area the source with the most used years in the window is taken (ties: source rank),
    judged component only. Columns: Area, Country, Source, Component, First year, Last year,
    First ratio, Last ratio, Change (last - first), Min ratio, Max ratio, Years. Sorted by |Change|.
    """
    c = comparison[comparison["Used"] & comparison["Year"].between(first, last)
                   & np.isfinite(comparison["Ratio"].astype(float))
                   & (comparison["Official (MW)"].astype(float) >= min_official_mw)]
    if areas is not None:
        c = c[c["Area"].isin(areas)]
    judged = c.groupby(["Area", "Source", "Year"])["Component"].transform(
        lambda s: summary_component(set(s)))
    c = c[c["Component"] == judged]
    rows = []
    for area, g in c.groupby("Area"):
        counts = g.groupby("Source")["Year"].nunique()
        best = sorted(counts.index, key=lambda s: (-counts[s], source_rank(s)))[0]
        s = g[g["Source"] == best].sort_values(["Year", "As of"]).drop_duplicates("Year", keep="last")
        if len(s) < 2:
            continue
        rows.append({
            "Area": area, "Country": s["Country"].iloc[0], "Source": best, "Component": s["Component"].iloc[0],
            "First year": int(s["Year"].iloc[0]), "Last year": int(s["Year"].iloc[-1]),
            "First ratio": float(s["Ratio"].iloc[0]), "Last ratio": float(s["Ratio"].iloc[-1]),
            "Change": float(s["Ratio"].iloc[-1] - s["Ratio"].iloc[0]),
            "Min ratio": float(s["Ratio"].min()), "Max ratio": float(s["Ratio"].max()), "Years": len(s),
        })
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    return out.reindex(out["Change"].abs().sort_values(ascending=False).index).reset_index(drop=True)
