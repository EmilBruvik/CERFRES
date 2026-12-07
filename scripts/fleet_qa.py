#!/usr/bin/env python3
"""List the wind tracker rows that the pipeline drops from the fixed 2025 fleet, and why.

Reasons: exclusion list, status that never counts, no start year, start year after 2025, retired
before December 2025. Reads only the farm tables (GEM, or the sources in config.WIND_FLEET_SOURCES)
and the correction and exclusion lists, which are applied first; no weather data.

    python scripts/fleet_qa.py wind_fleet_qa.csv
    python scripts/fleet_qa.py wind_fleet_qa.csv --asbuilt-effect asbuilt_effect.csv

--asbuilt-effect also writes the as-built MW per country (December of 2000, 2010, 2015, 2020 and
2025) under the rule before the date rule (wind_fleet.legacy_asbuilt_mask) and now
(wind_fleet.in_operation), for wind and utility PV, and the rows whose 2025-fleet membership
changes (OUT with suffix _2025_changes.csv).

Rows of a source whose data may not be redistributed (fleet_sources.FleetSource.redistributable;
Denmark's ENS register) are not listed: both per-row files hold one aggregate row per country,
installation type and reason or status instead (fleet_sources.published_farm_table).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import fleet_sources
import functions
import wind_fleet
import weather_energy_monthly as wem

EFFECT_YEARS = (2000, 2010, 2015, 2020, 2025)
EFFECT_THRESHOLD = 0.02


def asbuilt_effect(wind: pd.DataFrame, pv: pd.DataFrame, years=EFFECT_YEARS) -> pd.DataFrame:
    """As-built MW per technology, country and year (December), before and after the date rule."""
    rows = []
    for tech, df in (("Wind", wind), ("PV", pv)):
        for country in sorted(set(wem.countries_tracker)):
            statuses = tuple(functions.operating_farms(country, "wind" if tech == "Wind" else "solar"))
            if not statuses:
                continue
            sub = df[df["Country/Area"] == country]
            if tech == "PV":  # the pipeline needs coordinates for PV farms
                sub = sub[pd.to_numeric(sub["Latitude"], errors="coerce").notna()
                          & pd.to_numeric(sub["Longitude"], errors="coerce").notna()]
            mw = pd.to_numeric(sub["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy()
            for year in years:
                before = mw[wind_fleet.legacy_asbuilt_mask(sub, year, statuses)].sum()
                after = mw[wind_fleet.in_operation(sub, year, 12, statuses)].sum()
                rows.append({
                    "Technology": tech, "Country": country, "Year": year, "Before (MW)": round(before, 3),
                    "After (MW)": round(after, 3), "Change (MW)": round(after - before, 3),
                    "Change (%)": round(100 * (after - before) / before, 3) if before > 0 else np.nan,
                })
    return pd.DataFrame(rows)


def fleet_2025_changes(wind: pd.DataFrame, pv: pd.DataFrame) -> pd.DataFrame:
    """Rows whose 2025-fleet membership differs between the previous rule and the date rule."""
    parts = []
    w = wind[wind["Country/Area"].isin(functions.WIND_COUNTRIES)]
    old, new = wind_fleet.legacy_fleet_2025_mask(w), wind_fleet.in_fleet_2025(w)
    parts.append(w[old != new].assign(Technology="Wind", Before=old[old != new], After=new[old != new]))
    for country in sorted(set(wem.countries_tracker)):
        statuses = tuple(functions.operating_farms(country, "solar"))
        p = pv[pv["Country/Area"] == country]
        p = p[pd.to_numeric(p["Latitude"], errors="coerce").notna() & pd.to_numeric(p["Longitude"], errors="coerce").notna()]
        if not statuses or p.empty:
            continue
        old = p["Status"].isin(statuses).to_numpy()  # v1.2.0: every PV row of a counted status
        new = wind_fleet.in_pv_fleet_2025(p, statuses)
        parts.append(p[old != new].assign(Technology="PV", Before=old[old != new], After=new[old != new]))
    out = pd.concat(parts, ignore_index=True)
    cols = ["Technology", "Country/Area", "Project Name", "Phase Name", "Capacity (MW)", "Status", "Start year",
            "Retired year", "GEM phase ID", "Before", "After"]
    return out[cols].sort_values(["Technology", "Country/Area", "Capacity (MW)"], ascending=[True, True, False])


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path, help="CSV file to write")
    parser.add_argument(
        "--exclusions",
        type=Path,
        default=None,
        help="exclusion list (default: config.WIND_FLEET_EXCLUSIONS_CSV)",
    )
    parser.add_argument(
        "--corrections",
        type=Path,
        default=None,
        help="correction list (default: config.WIND_FLEET_CORRECTIONS_CSV)",
    )
    parser.add_argument("--asbuilt-effect", type=Path, default=None,
                        help="also write the before/after as-built table here")
    args = parser.parse_args(argv)

    kept, excluded = wem.load_wind_tracker(args.exclusions, args.corrections)
    # Rows of sources that may not be redistributed (Denmark, ENS) are aggregated, not listed.
    qa = fleet_sources.published_farm_table(wem.wind_fleet_qa(kept, excluded))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    qa.to_csv(args.out, index=False)
    for line in wind_fleet.summary_lines(qa):
        print(line)
    print(f"Wrote {len(qa)} rows ({qa['Capacity (MW)'].sum():.1f} MW) to {args.out}")

    if args.asbuilt_effect is not None:
        pv = wem.load_pv_tracker(verbose=False)
        effect = asbuilt_effect(kept, pv)
        args.asbuilt_effect.parent.mkdir(parents=True, exist_ok=True)
        effect.to_csv(args.asbuilt_effect, index=False)
        changes = fleet_sources.published_farm_table(fleet_2025_changes(kept, pv), keys=("Technology", "Status",
                                                                                          "Before", "After"))
        changes_path = args.asbuilt_effect.with_name(args.asbuilt_effect.stem + "_2025_changes.csv")
        changes.to_csv(changes_path, index=False)
        big = effect[effect["Change (%)"].abs() > 100 * EFFECT_THRESHOLD]
        print(f"As-built changes above {EFFECT_THRESHOLD:.0%}:")
        print(big.to_string(index=False) if len(big) else "  none")
        print(f"Wrote {args.asbuilt_effect} and {changes_path} ({len(changes)} rows change 2025-fleet membership)")


if __name__ == "__main__":
    main()
