#!/usr/bin/env python3
"""Rebuild the typical hub height and specific power per build-year class (step 12) and the rating
relations (step 13).

Loads the wind fleet as the production run does (weather_energy_monthly.load_wind_tracker), pools
the register values of the modelled European countries that have them (wind_turbines.pool_inputs)
and writes the table to config.WIND_TURBINE_TYPICAL_CSV (or --out). From the pool rows that also
have a turbine rating and a rotor (wind_turbines.relation_inputs) it fits the rating relations
(rotor from rating, hub from rotor, per bucket with the typical table's classes;
wind_turbines.fit_relations) and writes them to config.WIND_TURBINE_RELATIONS_CSV (or
--relations-out). Prints both and the leave-one-country-out checks (wind_turbines.leave_one_out,
relations_leave_one_out), which --loo-out / --relations-loo-out also write (keep them out of the
repository: they are QA tables).

    python scripts/build_turbine_typical.py [--out data/wind_turbine_typical.csv] [--loo-out /tmp/x.csv]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import pandas as pd  # noqa: E402

import config  # noqa: E402
import wind_turbines as wt  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", type=Path, default=Path(config.WIND_TURBINE_TYPICAL_CSV))
    p.add_argument("--relations-out", type=Path, default=Path(config.WIND_TURBINE_RELATIONS_CSV))
    p.add_argument("--loo-out", type=Path, default=None, help="also write the leave-one-out check here")
    p.add_argument("--relations-loo-out", type=Path, default=None,
                   help="also write the relations' leave-one-out check here")
    p.add_argument("--leave-out", default="DE,FR,SE,DK", help="countries of the leave-one-out check")
    args = p.parse_args(argv)

    import weather_energy_monthly as wem
    df, _ = wem.load_wind_tracker(verbose=False)
    ref = int(pd.to_numeric(df["Start year"], errors="coerce").median())
    pool = wt.pool_inputs(df, ref, countries=set(wem.countries_tracker))
    table = wt.table_from_pool(pool)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(args.out, index=False)
    codes = tuple(c.strip() for c in args.leave_out.split(",") if c.strip())
    rin = wt.relation_inputs(df, ref, countries=set(wem.countries_tracker))
    rel = wt.fit_relations(rin, table)
    args.relations_out.parent.mkdir(parents=True, exist_ok=True)
    rel.to_csv(args.relations_out, index=False)
    with pd.option_context("display.width", 220, "display.max_columns", 20):
        print(f"fleet median start year {ref}; pool: {len(pool.cap)} rows, {pool.cap.sum():.0f} MW, "
              f"countries {sorted(set(pool.country))}")
        print(table.to_string(index=False))
        print(f"written: {args.out}")
        loo = wt.leave_one_out(pool, codes)
        print("\nleave one country out (capacity-weighted means of the country's register rows):")
        print(loo.round(1).to_string(index=False))
        print(f"\nrating relations: {len(rin.cap)} rows, {rin.cap.sum():.0f} MW")
        print(rel.to_string(index=False))
        print(f"written: {args.relations_out}")
        rloo = wt.relations_leave_one_out(rin, table, pool=pool, codes=codes)
        print("\nrating relations, leave one country out (rows with rating, rotor and hub; typical: the class "
              "values of the table built without the country):")
        print(rloo.round(1).to_string(index=False))
    if args.loo_out:
        loo.to_csv(args.loo_out, index=False)
    if args.relations_loo_out:
        rloo.to_csv(args.relations_loo_out, index=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
