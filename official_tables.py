"""Which official capacity tables the pipeline and the QA read (step 9).

Two tables per kind (wind, PV):

- the FULL table, every row, also those whose sources' terms forbid redistribution
  (Redistributable = no: Terna, ENTSO-E NGC, MAVIR, SEAI). Kept outside git, in a dated folder
  <config.OFFICIAL_CAPACITY_FULL_DIR>/<YYYY-MM-DD>/official_{wind,pv}_capacity_full.csv written by
  scripts/fetch_official_capacity.py; the environment variable config.OFFICIAL_CAPACITY_FULL_ENV
  overrides the folder (a root of dated folders, or one dated folder).
- the FILTERED table, only the rows with Redistributable = yes: data/official_{wind,pv}_capacity.csv
  in the repository (config.OFFICIAL_WIND_CAPACITY_CSV, config.OFFICIAL_PV_CAPACITY_CSV).

resolve() picks one pair for the whole process: the full pair when both full tables exist in the
chosen folder, else the filtered pair, with a FilteredTablesWarning (also printed to stderr) that
names the countries whose targets or QA change. Without any full table the filtered pair is also used
when config.OFFICIAL_CAPACITY_FULL_DATE pins a date. A folder with only one of the two full tables is
an error, so the two kinds never mix, and so is a pinned date missing beside other dated tables.
Every reader of the tables goes through wind_csv() / pv_csv() / read_wind() / read_pv();
tests/test_official_tables.py checks that no other module reads config.OFFICIAL_*_CAPACITY_CSV
directly.
"""
from __future__ import annotations

import os
import re
import sys
import warnings
from dataclasses import dataclass
from pathlib import Path

import config

WIND, PV = "wind", "pv"
FULL_NAMES = {WIND: "official_wind_capacity_full.csv", PV: "official_pv_capacity_full.csv"}
REDISTRIBUTABLE_COL = "Redistributable"
FULL, FILTERED = "full", "filtered"
# the sources whose rows are Redistributable = no (fetch_official_capacity.NOT_REDISTRIBUTABLE; tested)
WITHHELD_SOURCES = ("Terna", "ENTSO-E NGC", "MAVIR", "SEAI")
_DATED = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# What changes without the withheld rows (checked against the full tables by
# tests/test_official_tables.py when they are available):
# - targets (wind regional scaling, distributed-PV residual): country -> what changes
TARGETS_WITHOUT_WITHHELD = {
    "Italy": "wind targets per region (Terna) fall back to Eurostat's national series, Italy one region, "
             "2025 held at 2024 (wind fleet changes in every year); distributed PV (Terna's all-PV series) "
             "falls back to Eurostat to 2024 (2016-2025 change)",
    "Hungary": "the official PV series ends at Eurostat's 2024 instead of MAVIR's 2025: the utility-PV timing "
               "(official shape) changes in 2008-2024 and the 2025 distributed-PV residual is held at 2024",
    "Ireland": "2025 distributed-PV residual (SEAI) held at Eurostat's 2024",
}
# - the totals QA: countries whose preferred official row (source or value) changes in some year,
#   measured on 7 December 2026 by running scripts/fleet_totals_qa.py with both pairs of tables
#   (ENTSO-E NGC is never a target, but it is a preferred QA source where nothing better exists)
QA_WITHOUT_WITHHELD = {
    WIND: ("Albania", "Bosnia and Herzegovina", "Italy", "Montenegro", "North Macedonia", "Romania", "Serbia",
           "Slovenia", "Ukraine"),
    PV: ("Bosnia and Herzegovina", "Croatia", "Estonia", "Hungary", "Ireland", "Italy", "Latvia", "Lithuania",
         "Luxembourg", "Montenegro", "Netherlands", "North Macedonia", "Norway", "Poland", "Romania", "Serbia",
         "Spain", "Ukraine"),
}


class FilteredTablesWarning(UserWarning):
    """The full official tables are not available; the filtered tables are used."""


@dataclass(frozen=True)
class Tables:
    mode: str          # FULL or FILTERED
    wind: Path
    pv: Path
    folder: Path | None  # the dated folder of the full tables


_RESOLVED: Tables | None = None


def full_root() -> Path:
    """The folder of the full tables: the environment variable, else config.OFFICIAL_CAPACITY_FULL_DIR."""
    env = os.environ.get(config.OFFICIAL_CAPACITY_FULL_ENV, "").strip()
    return Path(env) if env else Path(config.OFFICIAL_CAPACITY_FULL_DIR)


def _has_any(folder: Path) -> bool:
    return any((folder / n).is_file() for n in FULL_NAMES.values())


def full_folder(root: Path | None = None, date: str | None = None) -> Path | None:
    """The dated folder holding the full tables: root itself if it holds them, else root/date
    (date: argument, else config.OFFICIAL_CAPACITY_FULL_DATE), else the latest dated subfolder that
    holds one; None if there is none, also with a date set (the code is used without the tables that
    may not be redistributed). A date that is missing beside other dated tables is an error."""
    root = full_root() if root is None else Path(root)
    if _has_any(root):
        return root
    date = config.OFFICIAL_CAPACITY_FULL_DATE if date is None else date
    if date and _has_any(root / date):
        return root / date
    if not root.is_dir():
        return None
    dated = sorted(p for p in root.iterdir() if p.is_dir() and _DATED.match(p.name) and _has_any(p))
    if date and dated:
        raise FileNotFoundError(f"no full official tables in {root / date} (config.OFFICIAL_CAPACITY_FULL_DATE), "
                                f"but in {', '.join(p.name for p in dated)}")
    return dated[-1] if dated else None


def full_paths(root: Path | None = None, date: str | None = None) -> dict[str, Path] | None:
    """{wind: path, pv: path} of the full tables, or None. Raises if the folder holds only one."""
    folder = full_folder(root, date)
    if folder is None:
        return None
    paths = {k: folder / n for k, n in FULL_NAMES.items()}
    missing = [str(p) for p in paths.values() if not p.is_file()]
    if missing:
        raise FileNotFoundError(f"incomplete full official tables in {folder}: missing {missing}; the wind and PV "
                                "tables are never mixed from different builds or with the filtered tables")
    return paths


def filtered_paths() -> dict[str, Path]:
    return {WIND: Path(config.OFFICIAL_WIND_CAPACITY_CSV), PV: Path(config.OFFICIAL_PV_CAPACITY_CSV)}


def fallback_message() -> str:
    targets = "; ".join(f"{c}: {w}" for c, w in TARGETS_WITHOUT_WITHHELD.items())
    return (f"FULL OFFICIAL CAPACITY TABLES NOT FOUND (looked in {full_root()}; set "
            f"{config.OFFICIAL_CAPACITY_FULL_ENV} or config.OFFICIAL_CAPACITY_FULL_DIR, or build them with "
            "scripts/fetch_official_capacity.py). Using the FILTERED tables in data/ (rows with Redistributable = "
            "yes only), without Terna, ENTSO-E NGC, MAVIR and SEAI. Targets change in "
            f"{', '.join(TARGETS_WITHOUT_WITHHELD)} ({targets}). The totals QA's preferred official value also "
            f"changes for wind in {', '.join(QA_WITHOUT_WITHHELD[WIND])} and for PV in "
            f"{', '.join(QA_WITHOUT_WITHHELD[PV])}. Results are NOT those of the release.")


def resolve(refresh: bool = False) -> Tables:
    """The pair of tables of this process (cached; refresh=True looks again)."""
    global _RESOLVED
    if _RESOLVED is not None and not refresh:
        return _RESOLVED
    full = full_paths()
    if full is not None:
        _RESOLVED = Tables(FULL, full[WIND], full[PV], full[WIND].parent)
    else:
        msg = fallback_message()
        print(f"\n{'!' * 100}\nWARNING: {msg}\n{'!' * 100}\n", file=sys.stderr, flush=True)
        warnings.warn(msg, FilteredTablesWarning, stacklevel=2)
        f = filtered_paths()
        _RESOLVED = Tables(FILTERED, f[WIND], f[PV], None)
    return _RESOLVED


def wind_csv() -> Path:
    return resolve().wind


def pv_csv() -> Path:
    return resolve().pv


def read_wind():
    import wind_fleet

    return wind_fleet.read_official(wind_csv())


def read_pv():
    import wind_fleet

    return wind_fleet.read_official(pv_csv())


def config_entries(entries: dict) -> dict:
    """config.WIND_REGIONAL_SCALING / PV_DISTRIBUTED_SERIES as the tables of this process allow:
    unchanged with the full tables; with the filtered tables each country's "sources" without the
    withheld sources (WITHHELD_SOURCES), so Italy, Hungary and Ireland fall back to their next
    source (Eurostat) instead of failing on a source that has no row."""
    if resolve().mode == FULL:
        return entries
    return {c: ({**e, "sources": [s for s in e["sources"] if s not in WITHHELD_SOURCES]} if "sources" in e else e)
            for c, e in entries.items()}


def table_mode(table) -> str:
    """FULL if the table has a row with Redistributable = no, else FILTERED."""
    if REDISTRIBUTABLE_COL not in table.columns:
        raise ValueError(f"no {REDISTRIBUTABLE_COL} column")
    return FULL if (table[REDISTRIBUTABLE_COL].astype(str).str.strip() == "no").any() else FILTERED


def require_same_mode(wind, pv) -> str:
    """The common mode of a wind and a PV table; raises if one is full and the other filtered."""
    mw, mp = table_mode(wind), table_mode(pv)
    if mw != mp:
        raise ValueError(f"official tables mixed: wind is {mw}, PV is {mp}; use both full or both filtered")
    return mw
