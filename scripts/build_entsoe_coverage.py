#!/usr/bin/env python3
"""ENTSO-E coverage against Eurostat, and the invalid observations derived from it (step 19).

Reads the ENTSO-E monthly files as the factors read them (build_factor_qa.entsoe_month_rows: the
run's loader, no series and no weather) and Eurostat's nrg_bal_peh snapshot, and writes to --out-dir:

- entsoe_coverage.csv: per area, technology and year 2015-2025 the ratio ENTSO-E / Eurostat and its
  status (entsoe_coverage.coverage_table; ok, low, high, no_eurostat, no_entsoe);
- invalid_observations.csv: the periods of the rule in entsoe_coverage.py, merged with the
  hand-written entries (factor_history.MANUAL_INVALID_OBSERVATIONS); factor_history reads this file;
- entsoe_coverage_high.csv: the `high` cases (listed, not marked);
- entsoe_coverage.json: inputs (Eurostat file, sha256, version, licence; ENTSO-E folder), the rule's
  constants and the counts.

The repository's copies are data/entsoe_coverage.csv, data/invalid_observations.csv,
data/entsoe_coverage_high.csv and data/entsoe_coverage.json. --months-csv reuses (or writes) the
monthly ENTSO-E rows, so the list can be re-derived without reading ENTSO-E again. An existing
output file is never overwritten unless --replace is given.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import entsoe_coverage as ec  # noqa: E402

OUT_FILES = ("entsoe_coverage.csv", "invalid_observations.csv", "entsoe_coverage_high.csv", "entsoe_coverage.json")
DEFAULT_EUROSTAT_ROOT = Path("/Data/gfi/vindenergi/nab015/validation/benchmark_inputs")


def _month(task):
    import build_factor_qa as bfq
    year, month = task
    return bfq.entsoe_month_rows(year, month)


def read_months(years, workers: int) -> pd.DataFrame:
    tasks = [(y, m) for y in years for m in range(1, 13)]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        frames = list(pool.map(_month, tasks))
    return pd.concat(frames, ignore_index=True)


def manual_table() -> pd.DataFrame:
    import factor_history as fh
    rows = [{"Area": e.area, "Technology": e.technology,
             "first_month": f"{e.first_month[0]}-{e.first_month[1]:02d}",
             "last_month": f"{e.last_month[0]}-{e.last_month[1]:02d}", "source": "manual",
             "years_low": "", "years_extended": "", "ratio_min": float("nan"), "ratio_max": float("nan"),
             "reason": e.reason} for e in fh.MANUAL_INVALID_OBSERVATIONS]
    return pd.DataFrame(rows, columns=ec.INVALID_COLUMNS)


def build(months: pd.DataFrame, eurostat_path: Path) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    cov = ec.coverage_table(months, ec.read_jsonstat(eurostat_path))
    derived = ec.derive_invalid_periods(cov)
    invalid = ec.merge_periods(manual_table(), derived)
    return cov, invalid, ec.high_cases(cov)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    h.update(Path(path).read_bytes())
    return h.hexdigest()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--eurostat", type=Path, default=None,
                    help=f"nrg_bal_peh GEP snapshot (default: the newest under {DEFAULT_EUROSTAT_ROOT})")
    ap.add_argument("--years", type=int, nargs=2, default=(ec.COVERAGE_YEARS[0], ec.COVERAGE_YEARS[-1]))
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--months-csv", type=Path, default=None,
                    help="monthly ENTSO-E rows: read if the file exists, else written after reading ENTSO-E")
    ap.add_argument("--replace", action="store_true", help="overwrite existing output files")
    a = ap.parse_args(argv)

    eurostat = a.eurostat or ec.latest_snapshot(DEFAULT_EUROSTAT_ROOT)
    if eurostat is None or not Path(eurostat).is_file():
        raise SystemExit(f"no Eurostat snapshot ({eurostat}); --eurostat")
    out = {name: a.out_dir / name for name in OUT_FILES}
    exist = [str(p) for p in out.values() if p.exists()]
    if exist and not a.replace:
        raise SystemExit(f"refused: {exist} exist (--replace to overwrite)")
    years = range(a.years[0], a.years[1] + 1)
    if a.months_csv is not None and a.months_csv.is_file():
        months = pd.read_csv(a.months_csv)
        source = f"monthly rows from {a.months_csv}"
    else:
        months = read_months(years, a.workers)
        source = "ENTSO-E monthly files (build_factor_qa.entsoe_month_rows)"
        if a.months_csv is not None:
            a.months_csv.parent.mkdir(parents=True, exist_ok=True)
            months.to_csv(a.months_csv, index=False)
    cov, invalid, high = build(months, Path(eurostat))
    a.out_dir.mkdir(parents=True, exist_ok=True)
    cov.to_csv(out["entsoe_coverage.csv"], index=False, lineterminator="\n", float_format="%.6g")
    invalid.to_csv(out["invalid_observations.csv"], index=False, lineterminator="\n")
    high.to_csv(out["entsoe_coverage_high.csv"], index=False, lineterminator="\n", float_format="%.4f")
    import config
    meta = {
        "script": "scripts/build_entsoe_coverage.py",
        "written": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "entsoe": {"source": source, "folder": str(config.ACTUAL_GENERATION_DIR),
                   "dataset": "ENTSO-E Transparency Platform, Actual Generation per Production Type (16.1.B&C)",
                   "years": [years[0], years[-1]]},
        "eurostat": {"file": str(eurostat), "sha256": sha256(Path(eurostat)),
                     "dataset": f"{ec.EUROSTAT_DATASET}, gross electricity production (GEP), GWh; "
                                "RA420 solar photovoltaic, RA300 wind",
                     "updated": ec.jsonstat_version(Path(eurostat)), "doi": ec.EUROSTAT_DOI,
                     "licence": ec.EUROSTAT_LICENCE},
        "rule": {"tolerance": ec.COVERAGE_TOLERANCE, "min_low_years": ec.MIN_LOW_YEARS,
                 "zones": "DK1/DK2, NO1-NO5, SE1-SE4: the country's sum over Eurostat",
                 "wind": "Wind, Wind Onshore, Wind Offshore: total wind (no split in nrg_bal_peh)",
                 "partial_years": (f"energy of the reported hours scaled to the year; fewer than "
                                   f"{ec.MIN_REPORTED_SHARE:.0%} of the hours reported (zones: the country's) "
                                   "-> no_entsoe"),
                 "eurostat_zero": "missing (no_eurostat)"},
        "counts": {"coverage": {f"{t} {s}": int(n) for (t, s), n in
                                cov[cov["Technology"].isin(["PV", "Wind"])].groupby(["Technology", "coverage"])
                                .size().items()},
                   "invalid_periods": int(len(invalid)), "high_cases": int(len(high))},
    }
    out["entsoe_coverage.json"].write_text(json.dumps(meta, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    pd.set_option("display.width", 250)
    pd.set_option("display.max_rows", 500)
    pd.set_option("display.max_colwidth", 120)
    print(invalid.drop(columns=["reason"]).to_string(index=False))
    print(f"high cases: {len(high)}")
    print(high.to_string(index=False))
    print("wrote", ", ".join(str(p) for p in out.values()), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
