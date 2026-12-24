#!/usr/bin/env python3
"""Rewrite the factor files with status columns and corrected fallback values.

Factors do not enter the published series, so no simulation is needed.

- Observed rows keep the exact values of the source set. Since v1.2.0 the source is the set
  written next to the country series (`country-aggregated-production/{year}/correction_factors`),
  because it was calculated from the published series. The set published with v1.1 in
  `correction_factors/` came from an earlier run and does not match the series.
- Fallback rows (all areas before 2015, the UK after May 2021) are recomputed from the observed
  rows of the source set.
- The changes file lists every row whose value differs from the previously published set.
- Step 18 (unless --no-split): the files also get Wind_Onshore_Factor / Wind_Offshore_Factor
  and their statuses (factor_history.RELEASE_FACTOR_FILE_COLUMNS), from the scan's "Wind
  Onshore" / "Wind Offshore" rows (build_factor_qa.py scan of a loss root with the split series):
  the observed period from the recomputed factors (split_factor_rows), the fallback rows as for the
  combined factor (recompute_split_fallback_rows). The PV and combined Wind columns are unchanged.
  The changes file covers PV and the combined Wind (the previous set has no split columns).
- Step 18 (unless --keep-run-wind): the combined Wind values of the observed period are the scan's
  recomputed factors (the series the scan read, i.e. the released loss series), not the source
  set's, so that every released factor can be reproduced from the released series and ENTSO-E.
- PV likewise (unless --keep-run-pv): the 1.3.0 production run read the ENTSO-E files of December
  2025, the scan reads those in config.ACTUAL_GENERATION_DIR (2025 downloaded again in December
  2026). With the same ENTSO-E files the recomputed PV factors equal the run's. A month without
  a modelled PV fleet keeps the run's placeholder.
- Step 19: the statuses use the invalid list in data/invalid_observations.csv (factor_history). An
  invalid_observation month carries the historical fallback of its calendar month (usable months
  only), or 1.0 where the area has none, instead of the calculated factor; the changes file marks
  these rows "invalid_observation". A fallback needs a usable factor in every calendar month
  (factor_history.MIN_FALLBACK_CALENDAR_MONTHS), else no_observation with 1.0.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import factor_history as fh

YEARS = range(1995, 2026)
MONTHS = range(1, 13)
LAYOUTS: dict[str, Callable[[Path, int, int], Path]] = {
    "release": fh.factor_file_path,
    "series": fh.series_factor_file_path,
}


def read_factor_set(root: Path, layout: str) -> pd.DataFrame:
    """All factor rows of one set in long form, keeping each file's area order."""
    path_of = LAYOUTS[layout]
    frames = []
    for year in YEARS:
        for month in MONTHS:
            frame = pd.read_csv(path_of(root, year, month))
            frame["row"] = np.arange(len(frame))
            for technology, (factor_col, _) in fh.TECHNOLOGY_COLUMNS.items():
                frames.append(
                    pd.DataFrame(
                        {
                            "Area": frame["Area"],
                            "Technology": technology,
                            "Year": year,
                            "Month": month,
                            "row": frame["row"],
                            "Factor": frame[factor_col],
                        }
                    )
                )
    return pd.concat(frames, ignore_index=True)


def classify_observed_period(table: pd.DataFrame) -> pd.DataFrame:
    """Status of every non-fallback row. Fallback rows are placeholders until recomputed."""
    statuses = []
    for area, technology, year, month, factor, energy in zip(
        table["Area"], table["Technology"], table["Year"], table["Month"], table["Factor"], table["modelled_asbuilt_mwh"]
    ):
        if fh.requires_fallback(area, year, month):
            statuses.append(fh.STATUS_HISTORICAL_FALLBACK)
        else:
            statuses.append(fh.resolve_status(area, technology, year, month, factor, energy))
    return table.assign(Status=statuses)


def invalid_value(history: fh.FactorHistory, area: str, technology: str, month: int) -> float:
    """Step 19: the value an invalid_observation month carries in the released files: the historical
    fallback of its calendar month (usable months only, at least one full year), else
    fh.NO_HISTORY_FACTOR. A user who ignores the status then never multiplies by the wrong factor."""
    return float(history.fallback(area, technology, int(month)).value)


def recompute_fallback_rows(table: pd.DataFrame) -> pd.DataFrame:
    history = fh.FactorHistory(table[["Area", "Technology", "Year", "Month", "Factor", "Status"]])
    out = table.copy()
    is_fallback = np.array(
        [fh.requires_fallback(a, y, m) for a, y, m in zip(out["Area"], out["Year"], out["Month"])], dtype=bool
    )
    new_factor = out["Factor"].to_numpy(dtype=np.float64).copy()
    new_status = out["Status"].to_numpy(dtype=object).copy()
    is_invalid = (out["Status"] == fh.STATUS_INVALID_OBSERVATION).to_numpy() & ~is_fallback
    for index in np.flatnonzero(is_invalid):
        row = out.iloc[index]
        new_factor[index] = invalid_value(history, row["Area"], row["Technology"], row["Month"])
    for index in np.flatnonzero(is_fallback):
        row = out.iloc[index]
        if not row["modelled_2025_mwh"] > 0.0:
            # The area has no fleet in any year; the simulation keeps its value in this case.
            new_status[index] = fh.STATUS_NO_MODELLED_FLEET
            continue
        result = history.fallback(row["Area"], row["Technology"], int(row["Month"]))
        new_factor[index] = result.value
        new_status[index] = fh.resolve_status(
            row["Area"], row["Technology"], int(row["Year"]), int(row["Month"]),
            result.value, row["modelled_asbuilt_mwh"], result.status,
        )
    return out.assign(Factor=new_factor, Status=new_status, Is_Fallback=is_fallback, Is_Invalid=is_invalid)


def use_recomputed(table: pd.DataFrame, technology: str) -> pd.DataFrame:
    """The table with the scan's factor_recomputed as the Factor of the technology's observed-period rows.
    PV rows without a modelled as-built fleet keep their value (a placeholder, no_modelled_fleet)."""
    rows = (table["Technology"] == technology) & ~np.array(
        [fh.requires_fallback(a, y, m) for a, y, m in zip(table["Area"], table["Year"], table["Month"])], dtype=bool)
    if technology == "PV":
        rows &= table["modelled_asbuilt_mwh"] > 0.0
    if table.loc[rows, "factor_recomputed"].isna().any():
        raise ValueError(f"The scan has no recomputed {technology} factor for an observed month (ENTSO-E file missing?)")
    dev = (table.loc[rows, "Factor"] / table.loc[rows, "factor_recomputed"]).replace([np.inf, -np.inf], np.nan)
    print(f"{technology}, observed period: run value / recomputed, median {dev.median():.5f}, "
          f"max |dev| {np.nanmax(np.abs(dev - 1)):.4f}, {int((np.abs(dev - 1) > 1e-3).sum())} of {int(rows.sum())} "
          "months differ by more than 0.1 %", flush=True)
    out = table.copy()
    out.loc[rows, "Factor"] = table.loc[rows, "factor_recomputed"].to_numpy(dtype=np.float64)
    return out


SPLIT_TECHNOLOGIES = tuple(fh.SPLIT_TECHNOLOGY_COLUMNS)


def split_factor_rows(scan: pd.DataFrame, rows: pd.DataFrame) -> pd.DataFrame:
    """The separate onshore and offshore wind factors (step 18) of the observed period, from the
    scan's "Wind Onshore" / "Wind Offshore" rows (factors recomputed from the loss root's split
    series against ENTSO-E per type) and its "Wind" rows (the combined factor, for
    combined_observation). rows: Area, Year, Month, row (the file order of the areas). Fallback rows
    get the placeholder 1.0 and status historical_fallback until recompute_split_fallback_rows.
    Returns Area, Technology, Year, Month, row, Factor, Status, modelled_asbuilt_mwh, Kind."""
    keys = ["Area", "Year", "Month"]
    need = {"factor_hours_kept"} - set(scan.columns)
    if need:
        raise ValueError(f"the scan lacks {sorted(need)}: rerun build_factor_qa.py scan (step 18)")
    by = {t: scan[scan["Technology"] == t].set_index(keys) for t in (*SPLIT_TECHNOLOGIES, "Wind")}
    out = []
    for technology in SPLIT_TECHNOLOGIES:
        part = rows[keys + ["row"]].merge(by[technology].reset_index()[keys + [
            "modelled_asbuilt_mwh", "entsoe_mwh", "factor_recomputed", "factor_hours_kept"]], on=keys, how="left",
            validate="one_to_one")
        if part["modelled_asbuilt_mwh"].isna().any():
            raise ValueError(f"the scan has no {technology} row for every factor row (a loss root with the split "
                             "series is needed)")
        on = by[fh.WIND_ONSHORE].reindex(pd.MultiIndex.from_frame(part[keys]))
        off = by[fh.WIND_OFFSHORE].reindex(pd.MultiIndex.from_frame(part[keys]))
        wind = by["Wind"].reindex(pd.MultiIndex.from_frame(part[keys]))
        factors, statuses, kinds = [], [], []
        for i, r in enumerate(part.itertuples(index=False)):
            if fh.requires_fallback(r.Area, int(r.Year), int(r.Month)):
                factors.append(fh.NO_HISTORY_FACTOR)
                statuses.append(fh.STATUS_HISTORICAL_FALLBACK)
                kinds.append("fallback")
                continue
            kind = fh.split_observation_kind(technology, on["modelled_asbuilt_mwh"].iloc[i],
                                             off["modelled_asbuilt_mwh"].iloc[i], on["entsoe_mwh"].iloc[i],
                                             off["entsoe_mwh"].iloc[i])
            if kind == "combined":
                value, kept = float(wind["factor_recomputed"].iloc[i]), int(wind["factor_hours_kept"].iloc[i])
            elif kind == "none":
                value, kept = fh.NO_HISTORY_FACTOR, 0
            else:
                value, kept = float(r.factor_recomputed), int(r.factor_hours_kept)
            status = fh.resolve_split_status(r.Area, technology, int(r.Year), int(r.Month), value,
                                             float(r.modelled_asbuilt_mwh), kind, kept)
            if status == fh.STATUS_NO_MODELLED_FLEET:
                value = fh.NO_HISTORY_FACTOR      # placeholder: there is no series to correct
            factors.append(value)
            statuses.append(status)
            kinds.append(kind)
        out.append(part.assign(Technology=technology, Factor=factors, Status=statuses, Kind=kinds))
    cols = ["Area", "Technology", "Year", "Month", "row", "Factor", "Status", "modelled_asbuilt_mwh", "Kind"]
    return pd.concat(out, ignore_index=True)[cols]


def recompute_split_fallback_rows(split: pd.DataFrame, has_fleet: dict) -> pd.DataFrame:
    """The fallback rows of the separate wind factors: the recency-weighted mean of the same area,
    type and calendar month over the observed and combined_observation rows (FactorHistory with
    fh.SPLIT_USABLE_STATUSES). has_fleet {(area, technology): bool}: whether the area models the type
    at all (its as-built energy of 2025 > 0; the 2025-fleet series is not split), else
    no_modelled_fleet. Where this differs from the combined rule (recompute_fallback_rows): the
    combined_observation rows count, and the fleet test uses the as-built 2025 energy of the type."""
    history = fh.FactorHistory(split[["Area", "Technology", "Year", "Month", "Factor", "Status"]],
                               usable_statuses=fh.SPLIT_USABLE_STATUSES)
    out = split.copy()
    is_fallback = np.array([fh.requires_fallback(a, y, m) for a, y, m in zip(out["Area"], out["Year"], out["Month"])],
                           dtype=bool)
    new_factor = out["Factor"].to_numpy(dtype=np.float64).copy()
    new_status = out["Status"].to_numpy(dtype=object).copy()
    is_invalid = (out["Status"] == fh.STATUS_INVALID_OBSERVATION).to_numpy() & ~is_fallback
    for index in np.flatnonzero(is_invalid):
        row = out.iloc[index]
        new_factor[index] = invalid_value(history, row["Area"], row["Technology"], row["Month"])
    for index in np.flatnonzero(is_fallback):
        row = out.iloc[index]
        if not has_fleet.get((row["Area"], row["Technology"]), False):
            new_factor[index], new_status[index] = fh.NO_HISTORY_FACTOR, fh.STATUS_NO_MODELLED_FLEET
            continue
        result = history.fallback(row["Area"], row["Technology"], int(row["Month"]))
        new_factor[index] = result.value
        new_status[index] = fh.resolve_status(row["Area"], row["Technology"], int(row["Year"]), int(row["Month"]),
                                              result.value, row["modelled_asbuilt_mwh"], result.status)
    return out.assign(Factor=new_factor, Status=new_status, Is_Fallback=is_fallback, Is_Invalid=is_invalid)


def split_has_fleet(scan: pd.DataFrame, year: int = 2025) -> dict:
    """{(area, technology): as-built energy of the type in the year > 0} (the fleet test of the
    split fallback rows)."""
    s = scan[scan["Technology"].isin(SPLIT_TECHNOLOGIES) & (scan["Year"] == year)]
    e = s.groupby(["Area", "Technology"])["modelled_asbuilt_mwh"].sum()
    return {k: bool(v > 0) for k, v in e.items()}


def write_factor_files(table: pd.DataFrame, out_root: Path) -> None:
    """One file per month; the columns of fh.RELEASE_FACTOR_FILE_COLUMNS where the table has the
    separate wind types (step 18), else fh.FACTOR_FILE_COLUMNS."""
    wide = table.pivot(index=["Year", "Month", "row", "Area"], columns="Technology", values=["Factor", "Status"])
    names = {t: dict(zip(("Factor", "Status"), cols)) for t, cols in fh.RELEASE_TECHNOLOGY_COLUMNS.items()}
    wide.columns = [names[tech][kind] for kind, tech in wide.columns]
    wide = wide.reset_index().sort_values(["Year", "Month", "row"])
    split = set(SPLIT_TECHNOLOGIES) <= set(table["Technology"])
    columns = fh.RELEASE_FACTOR_FILE_COLUMNS if split else fh.FACTOR_FILE_COLUMNS
    for (year, month), group in wide.groupby(["Year", "Month"]):
        path = fh.factor_file_path(out_root, int(year), int(month))
        path.parent.mkdir(parents=True, exist_ok=True)
        frame = group[columns].copy()
        for c in columns:
            if c.endswith("_Factor"):
                frame[c] = frame[c].astype(np.float64)
        frame.to_csv(path, index=False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Factor set whose observed values are kept")
    parser.add_argument("--source-layout", choices=sorted(LAYOUTS), default="series")
    parser.add_argument("--previous", type=Path, required=True, help="Previously published correction_factors folder")
    parser.add_argument("--scan", type=Path, required=True, help="Output of build_factor_qa.py scan")
    parser.add_argument("--out", type=Path, required=True, help="New correction_factors folder")
    parser.add_argument("--changes", type=Path, required=True, help="CSV of rows that differ from the previous set")
    parser.add_argument("--no-split", action="store_true",
                        help="write PV and the combined Wind only (the layout before step 18)")
    parser.add_argument("--keep-run-wind", action="store_true",
                        help="keep the source set's combined wind values of the observed period (default: "
                             "recomputed from the series the scan read, step 18)")
    parser.add_argument("--keep-run-pv", action="store_true",
                        help="keep the source set's PV values of the observed period (default: recomputed from "
                             "the series and the ENTSO-E files the scan read)")
    parser.add_argument("--allow-unadjusted", action="store_true",
                        help="accept a scan of series without the step-26 adjustment, or --keep-run-wind "
                             "(the run's wind factors come from the model's series); not for a release")
    args = parser.parse_args()
    scan_meta = Path(str(args.scan) + ".meta.json")
    adjusted = (scan_meta.is_file() and json.loads(scan_meta.read_text(encoding="utf-8")).get("series_adjusted")
                and not args.keep_run_wind)
    if not adjusted and not args.allow_unadjusted:
        raise SystemExit("step 26: the released wind factors must come from the adjusted series: a scan "
                         "(build_factor_qa.py scan) of country-aggregated-production-adjusted/ and no "
                         "--keep-run-wind (--allow-unadjusted for other uses)")

    if args.out.resolve() in (args.source.resolve(), args.previous.resolve()):
        raise ValueError("--out must differ from --source and --previous")

    source = read_factor_set(args.source, args.source_layout)
    previous = read_factor_set(args.previous, "release")
    keys = ["Area", "Technology", "Year", "Month", "row"]
    if not source[keys].equals(previous[keys]):
        raise ValueError("The source and previous sets do not list the same areas in the same order")

    scan_full = pd.read_csv(args.scan)
    scan = scan_full[["Area", "Technology", "Year", "Month", "modelled_asbuilt_mwh", "modelled_2025_mwh",
                      "factor_recomputed"]]
    table = source.merge(scan, on=["Area", "Technology", "Year", "Month"], how="left", validate="one_to_one")
    if table["modelled_asbuilt_mwh"].isna().any():
        raise ValueError("The scan does not cover every factor row")
    if not args.keep_run_wind:
        # step 18: the combined wind factor of the observed period recomputed from the released
        # (loss) series, as the separate factors are, so every released factor is reproducible from
        # the released files; the run's own value / 0.90 differs where the 1 MW threshold of the
        # factor calculation falls differently (95 % of the months within 0.5 %)
        table = use_recomputed(table, "Wind")
    if not args.keep_run_pv:
        table = use_recomputed(table, "PV")
    source = source.assign(Factor=table["Factor"].to_numpy())   # the values the observed rows must keep
    table = table.drop(columns="factor_recomputed")

    regenerated = recompute_fallback_rows(classify_observed_period(table))
    written = regenerated
    if not args.no_split:
        # step 18: the separate onshore and offshore wind factors from the scan's split rows
        rows = source[source["Technology"] == "PV"][["Area", "Year", "Month", "row"]]
        split = recompute_split_fallback_rows(split_factor_rows(scan_full, rows), split_has_fleet(scan_full))
        cols = ["Area", "Technology", "Year", "Month", "row", "Factor", "Status"]
        written = pd.concat([regenerated[cols], split[cols]], ignore_index=True)
        print(split.groupby(["Technology", "Status"]).size().to_string())
    write_factor_files(written, args.out)
    # step 26: build_release_archives.py releases factors only from the adjusted series
    (args.out / "FACTORS_SOURCE.json").write_text(json.dumps(
        {"scan": str(args.scan), "series_adjusted": bool(adjusted), "keep_run_wind": bool(args.keep_run_wind),
         "keep_run_pv": bool(args.keep_run_pv)}, indent=1), encoding="utf-8")

    observed = regenerated[~regenerated["Is_Fallback"] & ~regenerated["Is_Invalid"]]
    if not np.array_equal(
        observed["Factor"].to_numpy(dtype=np.float64),
        source.loc[observed.index, "Factor"].to_numpy(dtype=np.float64),
    ):
        raise RuntimeError("A non-fallback, non-invalid factor differs from the source set")

    changes = regenerated.assign(
        Previous=previous["Factor"].to_numpy(),
        Source=source["Factor"].to_numpy(),
        Kind=np.select([regenerated["Is_Fallback"], regenerated["Is_Invalid"]], ["fallback", "invalid_observation"],
                       "observed_period"),
    )
    changes = changes[~np.isclose(changes["Factor"], changes["Previous"], rtol=1e-12, atol=0.0)]
    changes = changes[["Area", "Technology", "Year", "Month", "Kind", "Previous", "Factor", "Status"]].rename(
        columns={"Factor": "New"}
    )
    args.changes.parent.mkdir(parents=True, exist_ok=True)
    changes.to_csv(args.changes, index=False)

    print(regenerated.groupby(["Technology", "Status"]).size().to_string())
    print(changes.groupby("Kind").size().to_string())
    print("Non-fallback values equal the scan's (or, with --keep-run-..., the source set's).", flush=True)


if __name__ == "__main__":
    main()
