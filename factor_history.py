"""Correction-factor status values and the historical fallback.

The fallback for a month without usable ENTSO-E data is a recency-weighted mean of the
*observed* factors of the same area, technology and calendar month. The inputs come from
one fixed, complete factor set, so the result does not depend on the order in which
months are simulated or on which other files happen to be on disk.

Step 18: the released factor files hold separate onshore and offshore wind factors next to the
combined one (RELEASE_FACTOR_FILE_COLUMNS, FACTOR_VARIABLE). Their statuses: observed;
historical_fallback (before 2015, the UK after May 2021); no_modelled_fleet (the area has no
modelled fleet of the type, e.g. no offshore wind); no_observation (ENTSO-E has no wind of the area
in the month, value 1.0); combined_observation (ENTSO-E reports only one type although the model
has both: offshore under onshore or not at all; both types get the combined factor);
few_observations (too few hours for the robust factor); invalid_observation.

Step 19: the invalid observations are data/invalid_observations.csv (invalid_observations()): the
periods derived from the ENTSO-E coverage against Eurostat (entsoe_coverage.py, written by
scripts/build_entsoe_coverage.py) merged with the hand-written MANUAL_INVALID_OBSERVATIONS. A wind
entry applies to the combined, onshore and offshore wind factors alike. An invalid month carries the
historical fallback of its calendar month in the released files (status invalid_observation), or
1.0 where the area has no fallback; the calculated factor is only in the QA table. A fallback needs
a usable factor in every calendar month (MIN_FALLBACK_CALENDAR_MONTHS); otherwise no_observation, 1.0.

This module only depends on numpy and pandas so it can be imported and tested without
the weather and power-model stack.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np
import pandas as pd

STATUS_OBSERVED = "observed"
STATUS_HISTORICAL_FALLBACK = "historical_fallback"
STATUS_NO_OBSERVATION = "no_observation"
STATUS_NO_MODELLED_FLEET = "no_modelled_fleet"
STATUS_INVALID_OBSERVATION = "invalid_observation"
# Step 18, the separate onshore and offshore wind factors only:
# ENTSO-E gives no separate series for one wind type of the area although the model has that fleet
# (offshore reported under onshore, or not at all): both types get the area's combined wind factor.
STATUS_COMBINED_OBSERVATION = "combined_observation"
# MIN_FACTOR_HOURS or fewer hours of the month are kept by functions.get_correction_factor (both
# above 1 MW, ratio within 20 % of the median): the value is computed as for an observed month (the
# function then uses the plain ratio of the sums) but is not used for the historical fallback.
STATUS_FEW_OBSERVATIONS = "few_observations"
ALL_STATUSES = (
    STATUS_OBSERVED,
    STATUS_HISTORICAL_FALLBACK,
    STATUS_NO_OBSERVATION,
    STATUS_NO_MODELLED_FLEET,
    STATUS_INVALID_OBSERVATION,
    STATUS_COMBINED_OBSERVATION,
    STATUS_FEW_OBSERVATIONS,
)

# technology -> (factor column, status column) in the factor files
TECHNOLOGY_COLUMNS = {
    "PV": ("PV_Factor", "PV_Status"),
    "Wind": ("Wind_Factor", "Wind_Status"),
}
FACTOR_FILE_COLUMNS = ["Area", "PV_Factor", "Wind_Factor", "PV_Status", "Wind_Status"]

# Step 18: the released factor files also hold separate onshore and offshore wind factors (from
# ENTSO-E "Wind Onshore" / "Wind Offshore" against the modelled as-built onshore / offshore series
# with the fixed loss). Wind_Factor stays: the combined factor, for the total wind_power_mw.
WIND_ONSHORE, WIND_OFFSHORE = "Wind Onshore", "Wind Offshore"
SPLIT_TECHNOLOGY_COLUMNS = {
    WIND_ONSHORE: ("Wind_Onshore_Factor", "Wind_Onshore_Status"),
    WIND_OFFSHORE: ("Wind_Offshore_Factor", "Wind_Offshore_Status"),
}
RELEASE_TECHNOLOGY_COLUMNS = {**TECHNOLOGY_COLUMNS, **SPLIT_TECHNOLOGY_COLUMNS}
RELEASE_FACTOR_FILE_COLUMNS = [
    "Area", "PV_Factor", "Wind_Onshore_Factor", "Wind_Offshore_Factor", "Wind_Factor",
    "PV_Status", "Wind_Onshore_Status", "Wind_Offshore_Status", "Wind_Status",
]
# the series variable each factor column applies to
FACTOR_VARIABLE = {
    "PV_Factor": "pv_power_mw",
    "Wind_Onshore_Factor": "wind_power_mw_onshore",
    "Wind_Offshore_Factor": "wind_power_mw_offshore",
    "Wind_Factor": "wind_power_mw",
}
# functions.get_correction_factor uses its robust factor only with more than 10 kept hours
MIN_FACTOR_HOURS = 10
# weather_energy_monthly: an ENTSO-E month of 1 MWh or less counts as no observation
NO_OBSERVATION_MWH = 1.0
SPLIT_USABLE_STATUSES = (STATUS_OBSERVED, STATUS_COMBINED_OBSERVATION)

FIRST_OBSERVED_MONTH = (2015, 1)
LAST_OBSERVED_MONTH = (2025, 12)
# ENTSO-E stopped publishing per-type generation for Great Britain after May 2021.
LAST_OBSERVED_MONTH_BY_AREA = {"United Kingdom (UK)": (2021, 5)}

# Placeholder returned when an area has no observed factor for a calendar month.
NO_HISTORY_FACTOR = 1.0
# Step 19: a fallback needs at least one full year of usable factors: a usable factor in every
# calendar month of the area and technology (any years); else no_observation with NO_HISTORY_FACTOR.
MIN_FALLBACK_CALENDAR_MONTHS = 12

_FACTOR_FILE_NAME = re.compile(r"^(\d{2})_(\d{4})_pv_wind_country_factors\.csv$")


@dataclass(frozen=True)
class InvalidObservation:
    """A period where ENTSO-E exists but does not describe the area's generation."""

    area: str
    technology: str
    first_month: tuple[int, int]
    last_month: tuple[int, int]
    reason: str


# The hand-written entries (to step 18). Evidence for each is in CHANGELOG.md and in the factor QA
# table. Step 19: the list in use (invalid_observations()) is data/invalid_observations.csv, derived
# from the ENTSO-E coverage against Eurostat by scripts/build_entsoe_coverage.py (rule in
# entsoe_coverage.py) and merged with these entries.
MANUAL_INVALID_OBSERVATIONS: tuple[InvalidObservation, ...] = (
    InvalidObservation(
        "Netherlands (NL)", "PV", (2018, 10), (2025, 12),
        "ENTSO-E reports about 0.5 TWh per year on up to 29 GW of its own installed capacity (0.1-0.4 %).",
    ),
    InvalidObservation(
        "Switzerland (CH)", "PV", (2015, 1), (2019, 12),
        "ENTSO-E generation rises 5.7 times from 2019 to 2020, starting in January 2020.",
    ),
    InvalidObservation(
        "Austria (AT)", "PV", (2019, 1), (2023, 12),
        "ENTSO-E generation halves in 2019 on flat capacity (4.5-6.9 % in 2019-2022) and steps up in "
        "April 2023 and January 2024.",
    ),
)


class IncompleteFactorSetError(RuntimeError):
    """The factor set cannot be used because files, areas or status columns are missing."""


@dataclass(frozen=True)
class FallbackFactor:
    value: float
    status: str


def last_observed_month(area: str) -> tuple[int, int]:
    return LAST_OBSERVED_MONTH_BY_AREA.get(area, LAST_OBSERVED_MONTH)


def requires_fallback(area: str, year: int, month: int) -> bool:
    """True when a month must use the fallback instead of ENTSO-E.

    Months after December 2025 are not fallback months by default: they can be calibrated
    directly once ENTSO-E data exist. The fallback window itself stays fixed.
    """
    if (year, month) < FIRST_OBSERVED_MONTH:
        return True
    cutoff = LAST_OBSERVED_MONTH_BY_AREA.get(area)
    return cutoff is not None and (year, month) > cutoff


INVALID_OBSERVATIONS_CSV = Path(__file__).resolve().parent / "data" / "invalid_observations.csv"
# technology of an entry -> the factor technologies it applies to: a wind entry makes the combined,
# onshore and offshore wind factors invalid alike (Eurostat, the evidence, has total wind only)
INVALID_APPLIES_TO = {"PV": ("PV",), "Wind": ("Wind", WIND_ONSHORE, WIND_OFFSHORE)}
_INVALID_CACHE: dict[str, tuple[InvalidObservation, ...]] = {}


def _ym(text: str) -> tuple[int, int]:
    year, month = str(text).split("-")
    return int(year), int(month)


def read_invalid_observations(path: Path = INVALID_OBSERVATIONS_CSV) -> tuple[InvalidObservation, ...]:
    """The entries of an invalid-observation CSV (columns Area, Technology, first_month, last_month
    'YYYY-MM', reason, ...; scripts/build_entsoe_coverage.py)."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"{p}: the invalid-observation list is missing; write it with "
                                "scripts/build_entsoe_coverage.py")
    table = pd.read_csv(p, dtype=str, keep_default_na=False)
    bad = sorted(set(table["Technology"]) - set(INVALID_APPLIES_TO))
    if bad:
        raise ValueError(f"{p}: unknown technologies {bad}")
    return tuple(InvalidObservation(r.Area, r.Technology, _ym(r.first_month), _ym(r.last_month), r.reason)
                 for r in table.itertuples(index=False))


def invalid_observations() -> tuple[InvalidObservation, ...]:
    """The list in use: data/invalid_observations.csv (read once). It must contain every hand-written
    entry (MANUAL_INVALID_OBSERVATIONS), each inside one of its periods."""
    key = str(INVALID_OBSERVATIONS_CSV)
    if key not in _INVALID_CACHE:
        entries = read_invalid_observations(INVALID_OBSERVATIONS_CSV)
        for m in MANUAL_INVALID_OBSERVATIONS:
            if not any(e.area == m.area and e.technology == m.technology and e.first_month <= m.first_month
                       and m.last_month <= e.last_month for e in entries):
                raise ValueError(f"{INVALID_OBSERVATIONS_CSV} does not contain the hand-written entry {m.area} "
                                 f"{m.technology} {m.first_month}-{m.last_month}: rerun scripts/build_entsoe_coverage.py")
        _INVALID_CACHE[key] = entries
    return _INVALID_CACHE[key]


def is_invalid_observation(area: str, technology: str, year: int, month: int) -> bool:
    return any(
        entry.area == area
        and technology in INVALID_APPLIES_TO[entry.technology]
        and entry.first_month <= (year, month) <= entry.last_month
        for entry in invalid_observations()
    )


def resolve_status(
    area: str,
    technology: str,
    year: int,
    month: int,
    factor: float,
    modelled_energy: float,
    fallback_status: str | None = None,
) -> str:
    """Status of one factor. `modelled_energy` refers to the as-built fleet.

    A fallback month keeps `historical_fallback` even when the as-built fleet of that year
    is empty, because the value still describes the area's later fleet. The exact value 1.0
    only arises as a placeholder in the factor calculation, so it marks a missing observation.
    """
    no_fleet = not modelled_energy > 0.0
    if requires_fallback(area, year, month):
        if fallback_status == STATUS_HISTORICAL_FALLBACK:
            return STATUS_HISTORICAL_FALLBACK
        return STATUS_NO_MODELLED_FLEET if no_fleet else STATUS_NO_OBSERVATION
    if no_fleet:
        return STATUS_NO_MODELLED_FLEET
    if is_invalid_observation(area, technology, year, month):
        return STATUS_INVALID_OBSERVATION
    if factor == NO_HISTORY_FACTOR:
        return STATUS_NO_OBSERVATION
    return STATUS_OBSERVED


def split_observation_kind(technology: str, modelled_onshore_mwh: float, modelled_offshore_mwh: float,
                           entsoe_onshore_mwh: float, entsoe_offshore_mwh: float) -> str:
    """How ENTSO-E observes one wind type of an area in a month (step 18): "none" (total ENTSO-E wind
    of 1 MWh or less), "combined" (the model has both onshore and offshore wind but ENTSO-E reports
    one type only: offshore under onshore, or not at all) or "separate"."""
    if technology not in SPLIT_TECHNOLOGY_COLUMNS:
        raise ValueError(f"not a split wind technology: {technology}")
    e_on = float(np.nan_to_num(entsoe_onshore_mwh))
    e_off = float(np.nan_to_num(entsoe_offshore_mwh))
    if not e_on + e_off > NO_OBSERVATION_MWH:
        return "none"
    both_modelled = modelled_onshore_mwh > 0.0 and modelled_offshore_mwh > 0.0
    if both_modelled and (e_on <= NO_OBSERVATION_MWH or e_off <= NO_OBSERVATION_MWH):
        return "combined"
    return "separate"


def resolve_split_status(
    area: str,
    technology: str,
    year: int,
    month: int,
    factor: float,
    modelled_energy: float,
    kind: str,
    kept_hours: int,
    fallback_status: str | None = None,
) -> str:
    """Status of a separate onshore or offshore wind factor (step 18). The rules of resolve_status
    (fallback months, no modelled fleet of the type, invalid observations, the placeholder 1.0 for no
    observation), and then: "few_observations" where MIN_FACTOR_HOURS hours or fewer were kept,
    "combined_observation" where ENTSO-E does not report the type separately (kind "combined")."""
    if requires_fallback(area, year, month) or not modelled_energy > 0.0 \
            or is_invalid_observation(area, technology, year, month):
        return resolve_status(area, technology, year, month, factor, modelled_energy, fallback_status)
    if kind == "none" or factor == NO_HISTORY_FACTOR:
        return STATUS_NO_OBSERVATION
    if not kept_hours > MIN_FACTOR_HOURS:
        return STATUS_FEW_OBSERVATIONS
    if kind == "combined":
        return STATUS_COMBINED_OBSERVATION
    return STATUS_OBSERVED


def recency_weighted_factor(dates: Sequence[pd.Timestamp], values: Sequence[float]) -> float:
    """Weight each value by days since the earliest record, plus one."""
    if len(dates) != len(values):
        raise ValueError("dates and values must have the same length")
    if len(values) == 0:
        raise ValueError("at least one record is required")
    order = np.argsort(pd.to_datetime(list(dates)).to_numpy())
    when = pd.to_datetime(list(dates))[order]
    vals = np.asarray(values, dtype=np.float64)[order]
    weights = (when - when.min()).days.to_numpy(dtype=np.float64) + 1.0
    return float(np.dot(vals, weights) / weights.sum())


def observed_months() -> list[tuple[int, int]]:
    first_year, first_month = FIRST_OBSERVED_MONTH
    last_year, last_month = LAST_OBSERVED_MONTH
    months = []
    for year in range(first_year, last_year + 1):
        for month in range(1, 13):
            if (first_year, first_month) <= (year, month) <= (last_year, last_month):
                months.append((year, month))
    return months


def factor_file_path(root: Path, year: int, month: int) -> Path:
    return Path(root) / str(year) / f"{month:02d}_{year}_pv_wind_country_factors.csv"


def series_factor_file_path(series_root: Path, year: int, month: int) -> Path:
    """Factor file written next to the country series by the run that produced them.

    `series_root` is a `country-aggregated-production` folder. Since v1.2.0 these files are
    the source of the observed factors, because they were calculated from the published series.
    """
    return Path(series_root) / str(year) / "correction_factors" / f"{month:02d}_{year}_pv_wind_country_factors.csv"


class FactorHistory:
    """Observed factors of one complete factor set."""

    def __init__(self, table: pd.DataFrame, usable_statuses: Sequence[str] = (STATUS_OBSERVED,)):
        """`table` has columns Area, Technology, Year, Month, Factor, Status. usable_statuses: the
        statuses the fallback is computed from (observed; the split wind factors also use
        combined_observation, SPLIT_USABLE_STATUSES)."""
        required = {"Area", "Technology", "Year", "Month", "Factor", "Status"}
        missing = required - set(table.columns)
        if missing:
            raise IncompleteFactorSetError(f"Factor table lacks columns: {sorted(missing)}")
        unknown = set(table["Status"]) - set(ALL_STATUSES)
        if unknown:
            raise IncompleteFactorSetError(f"Unknown status values: {sorted(unknown)}")
        self._usable_statuses = tuple(usable_statuses)
        self._usable = self._select_usable_rows(table, self._usable_statuses)
        self._cache: dict[tuple[str, str, int], FallbackFactor] = {}

    @staticmethod
    def _select_usable_rows(table: pd.DataFrame, statuses: Sequence[str] = (STATUS_OBSERVED,)) -> pd.DataFrame:
        """Only rows of the usable statuses inside each area's own observation window are usable."""
        usable = table[table["Status"].isin(list(statuses))]
        usable = usable[np.isfinite(pd.to_numeric(usable["Factor"], errors="coerce"))]
        keep = [
            FIRST_OBSERVED_MONTH <= (year, month) <= last_observed_month(area)
            for area, year, month in zip(usable["Area"], usable["Year"], usable["Month"])
        ]
        return usable[np.asarray(keep, dtype=bool)].copy()

    @classmethod
    def from_files(cls, paths: Iterable[Path], areas: Sequence[str]) -> "FactorHistory":
        """Build from explicit monthly factor files. Raises if the set is not complete."""
        seen: dict[tuple[int, int], Path] = {}
        for raw_path in paths:
            path = Path(raw_path)
            match = _FACTOR_FILE_NAME.match(path.name)
            if match is None:
                raise IncompleteFactorSetError(f"Unexpected factor file name: {path}")
            key = (int(match.group(2)), int(match.group(1)))
            if key in seen:
                raise IncompleteFactorSetError(f"Duplicate factor files for {key}: {seen[key]}, {path}")
            seen[key] = path

        missing_months = [key for key in observed_months() if key not in seen]
        if missing_months:
            raise IncompleteFactorSetError(
                f"Factor set lacks {len(missing_months)} months, first: {missing_months[:5]}"
            )

        frames = []
        for (year, month) in observed_months():
            path = seen[(year, month)]
            frame = pd.read_csv(path)
            absent_columns = set(FACTOR_FILE_COLUMNS) - set(frame.columns)
            if absent_columns:
                raise IncompleteFactorSetError(f"{path} lacks columns {sorted(absent_columns)}")
            absent_areas = set(areas) - set(frame["Area"])
            if absent_areas:
                raise IncompleteFactorSetError(f"{path} lacks areas {sorted(absent_areas)}")
            for technology, (factor_col, status_col) in TECHNOLOGY_COLUMNS.items():
                frames.append(
                    pd.DataFrame(
                        {
                            "Area": frame["Area"],
                            "Technology": technology,
                            "Year": year,
                            "Month": month,
                            "Factor": frame[factor_col],
                            "Status": frame[status_col],
                        }
                    )
                )
        return cls(pd.concat(frames, ignore_index=True))

    @classmethod
    def from_directory(cls, root: Path, areas: Sequence[str]) -> "FactorHistory":
        """Read {root}/{year}/{mm}_{year}_pv_wind_country_factors.csv, for 2015 onward only."""
        root = Path(root)
        if not root.is_dir():
            raise IncompleteFactorSetError(f"Factor set folder does not exist: {root}")
        paths = [factor_file_path(root, year, month) for (year, month) in observed_months()]
        absent = [path for path in paths if not path.is_file()]
        if absent:
            raise IncompleteFactorSetError(
                f"Factor set {root} lacks {len(absent)} files, first: {absent[0]}"
            )
        return cls.from_files(paths, areas)

    def usable_calendar_months(self, area: str, technology: str) -> int:
        """How many of the 12 calendar months have at least one usable factor."""
        rows = self._usable[(self._usable["Area"] == area) & (self._usable["Technology"] == technology)]
        return int(rows["Month"].nunique())

    def fallback(self, area: str, technology: str, month: int) -> FallbackFactor:
        """Recency-weighted mean of the usable factors of the same area, technology and calendar month.
        Step 19: only where every calendar month has a usable factor (MIN_FALLBACK_CALENDAR_MONTHS,
        at least one full year); otherwise every month gets NO_HISTORY_FACTOR with no_observation."""
        key = (area, technology, month)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        rows = self._usable[
            (self._usable["Area"] == area)
            & (self._usable["Technology"] == technology)
            & (self._usable["Month"] == month)
        ]
        if rows.empty or self.usable_calendar_months(area, technology) < MIN_FALLBACK_CALENDAR_MONTHS:
            result = FallbackFactor(NO_HISTORY_FACTOR, STATUS_NO_OBSERVATION)
        else:
            dates = pd.to_datetime(dict(year=rows["Year"], month=rows["Month"], day=1))
            result = FallbackFactor(
                recency_weighted_factor(list(dates), rows["Factor"].to_numpy(dtype=np.float64)),
                STATUS_HISTORICAL_FALLBACK,
            )
        self._cache[key] = result
        return result
