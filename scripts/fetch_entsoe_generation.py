#!/usr/bin/env python3
"""ENTSO-E actual generation per production type (16.1.B&C, API document A75), as monthly files with the columns of
ENTSO-E's own AggregatedGenerationPerType files, for months whose downloaded file was incomplete.

    python scripts/fetch_entsoe_generation.py fetch OUTDIR YEAR MONTH      # OUTDIR/xml/<year>_<mm>/, with MANIFEST
    python scripts/fetch_entsoe_generation.py build OUTDIR YEAR MONTH      # OUTDIR/<year>/<year>_<mm>_...csv
    python scripts/fetch_entsoe_generation.py link OUTDIR                  # links to config.ACTUAL_GENERATION_DIR's others
    python scripts/fetch_entsoe_generation.py compare OUTDIR YEAR MONTH    # new against old, solar and wind

OUTDIR is a new folder with the layout of config.ACTUAL_GENERATION_DIR, which is only read. The areas are those of
the old file of the month. A finished request is not repeated, so "fetch" can be run again after a failure.

In a curve of type A03 a point that repeats the value before it is left out, so it is filled in; in the other types
(A01) a missing point is missing. UpdateTime(UTC) is the time ENTSO-E created the answer. The API token comes from
fetch_official_capacity.entsoe_token and is never printed or written (fetch_util).
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import config
import fetch_official_capacity as foc
import fetch_util

PSR = {"B01": "Biomass", "B02": "Fossil Brown coal/Lignite", "B03": "Fossil Coal-derived gas", "B04": "Fossil Gas",
       "B05": "Fossil Hard coal", "B06": "Fossil Oil", "B07": "Fossil Oil shale", "B08": "Fossil Peat",
       "B09": "Geothermal", "B10": "Hydro Pumped Storage", "B11": "Hydro Run-of-river and poundage",
       "B12": "Hydro Water Reservoir", "B13": "Marine", "B14": "Nuclear", "B15": "Other renewable", "B16": "Solar",
       "B17": "Waste", "B18": "Wind Offshore", "B19": "Wind Onshore", "B20": "Other", "B25": "Energy storage"}
RESOLUTION = {"PT15M": 15, "PT30M": 30, "PT60M": 60}
GEN, CONS = "ActualGenerationOutput[MW]", "ActualConsumption[MW]"
COLUMNS = ["DateTime(UTC)", "ResolutionCode", "AreaCode", "AreaDisplayName", "AreaTypeCode", "AreaMapCode",
           "ProductionType", GEN, CONS, "UpdateTime(UTC)"]
AREA = COLUMNS[2:6]
THREADS = 2


def month_file(root: Path, year: int, month: int) -> Path:
    return root / str(year) / f"{year}_{month:02d}_AggregatedGenerationPerType_16.1.B_C_r3.csv"


def areas(year: int, month: int) -> pd.DataFrame:
    d = pd.read_csv(month_file(config.ACTUAL_GENERATION_DIR, year, month), sep="\t", usecols=AREA)
    return d.drop_duplicates().sort_values("AreaCode").reset_index(drop=True)


def month_range(year: int, month: int) -> tuple[pd.Timestamp, pd.Timestamp]:
    start = pd.Timestamp(year=year, month=month, day=1)
    return start, start + pd.offsets.MonthBegin(1)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find(el, *names):
    for name in names:
        el = next((c for c in el if _local(c.tag) == name), None)
        if el is None:
            return None
    return el


def parse_a75(xml: bytes) -> pd.DataFrame:
    """Points of an A75 GL_MarketDocument: time, res, kind, column (generation or consumption), mw, update. An
    acknowledgement (no data) gives an empty table."""
    root = ET.fromstring(xml)
    names = ["time", "res", "kind", "column", "mw", "update"]
    if _local(root.tag) != "GL_MarketDocument":
        return pd.DataFrame(columns=names)
    update = pd.Timestamp(_find(root, "createdDateTime").text).tz_localize(None)
    parts = []
    for ts in (c for c in root if _local(c.tag) == "TimeSeries"):
        unit = _find(ts, "quantity_Measure_Unit.name").text
        if unit != "MAW":
            raise ValueError(f"A75: unit {unit}, expected MAW")
        column = CONS if _find(ts, "outBiddingZone_Domain.mRID") is not None else GEN
        kind = PSR[_find(ts, "MktPSRType", "psrType").text]
        curve = _find(ts, "curveType")
        for period in (c for c in ts if _local(c.tag) == "Period"):
            start = pd.Timestamp(_find(period, "timeInterval", "start").text).tz_localize(None)
            end = pd.Timestamp(_find(period, "timeInterval", "end").text).tz_localize(None)
            res = _find(period, "resolution").text
            step = pd.Timedelta(minutes=RESOLUTION[res])
            mw = np.full(int((end - start) / step), np.nan)
            for pt in (c for c in period if _local(c.tag) == "Point"):
                mw[int(_find(pt, "position").text) - 1] = float(_find(pt, "quantity").text)
            s = pd.Series(mw, index=start + step * np.arange(len(mw)))
            s = s.ffill() if curve is not None and curve.text == "A03" else s.dropna()
            parts.append(pd.DataFrame({"time": s.index, "res": res, "kind": kind, "column": column, "mw": s.values,
                                       "update": update}))
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=names)


def fetch(args) -> int:
    lock, record = threading.Lock(), fetch_util.record

    def locked(*a, **k):
        with lock:
            return record(*a, **k)
    fetch_util.record = locked      # the threads share one MANIFEST
    token = foc.entsoe_token()
    directory = args.outdir / "xml" / f"{args.year}_{args.month:02d}"
    start, end = month_range(args.year, args.month)

    def one(code: str) -> str | None:
        name = f"a75_{code}.xml"
        if (directory / name).is_file() and fetch_util.manifest_entry(directory, name) is not None:
            return None
        params = {"documentType": "A75", "processType": "A16", "in_Domain": code, "securityToken": token,
                  "periodStart": f"{start:%Y%m%d%H%M}", "periodEnd": f"{end:%Y%m%d%H%M}"}
        for attempt in range(4):
            try:
                path, entry, _ = fetch_util.fetch(
                    foc.ENTSOE_API_URL, directory, name, foc.ENTSOE_API_LICENCE, foc.ENTSOE_API_LICENCE_URL,
                    note=f"A75/A16 actual generation per production type, {start:%Y-%m}", params=params,
                    ok_status=(200, 400), timeout=120)
                kind = "no data" if b"Acknowledgement_MarketDocument" in path.read_bytes()[:400] else "data"
                print(f"{start:%Y-%m} {code}: {kind}, {entry['bytes']} bytes", flush=True)
                return None
            except Exception as err:       # fetch_util's messages carry no token
                message = str(err) if isinstance(err, fetch_util.FetchError) else type(err).__name__
                time.sleep(10 * (attempt + 1))
        print(f"{start:%Y-%m} {code}: FAILED {message}", flush=True)
        return code
    with ThreadPoolExecutor(THREADS) as pool:
        failed = [c for c in pool.map(one, areas(args.year, args.month).AreaCode) if c]
    print(f"{start:%Y-%m}: {len(failed)} failed {failed}", flush=True)
    return 1 if failed else 0


def build(args) -> int:
    out = month_file(args.outdir, args.year, args.month)
    if out.exists():
        raise SystemExit(f"{out} exists")
    start, end = month_range(args.year, args.month)
    parts = []
    for a in areas(args.year, args.month).itertuples(index=False):
        d = parse_a75((args.outdir / "xml" / f"{args.year}_{args.month:02d}" / f"a75_{a.AreaCode}.xml").read_bytes())
        d = d[(d.time >= start) & (d.time < end)]
        if d.empty:
            print(f"{start:%Y-%m} {a.AreaDisplayName}: no data")
            continue
        keys = ["time", "res", "kind", "update"]
        if d.duplicated(keys + ["column"]).any():
            raise ValueError(f"{a.AreaDisplayName}: a time occurs twice")
        d = d.set_index(keys + ["column"]).mw.unstack("column").reindex(columns=[GEN, CONS]).reset_index()
        parts.append(d.assign(**dict(zip(AREA, a))))
    d = pd.concat(parts, ignore_index=True).rename(columns={
        "time": "DateTime(UTC)", "res": "ResolutionCode", "kind": "ProductionType", "update": "UpdateTime(UTC)"})
    out.parent.mkdir(parents=True, exist_ok=True)
    d.sort_values(["AreaDisplayName", "AreaCode", "ProductionType", "DateTime(UTC)"])[COLUMNS].to_csv(
        out, sep="\t", index=False, date_format="%Y-%m-%d %H:%M:%S", lineterminator="\n")
    print(f"{out}: {len(d)} rows")
    return 0


def link(args) -> int:
    for f in sorted(config.ACTUAL_GENERATION_DIR.glob("*/*_AggregatedGenerationPerType_16.1.B_C_r3.csv")):
        new = args.outdir / f.parent.name / f.name
        if not new.exists():
            new.parent.mkdir(parents=True, exist_ok=True)
            new.symlink_to(f)
    return 0


def compare(args) -> int:
    old, new = (pd.read_csv(month_file(r, args.year, args.month), sep="\t", low_memory=False)
                for r in (config.ACTUAL_GENERATION_DIR, args.outdir))
    keys = ["AreaDisplayName", "ProductionType"]
    t = []
    for name, d in (("old", old), ("new", new)):
        d = d[d.ProductionType.isin(["Solar", "Wind Onshore", "Wind Offshore"])]
        t.append(d.assign(hours=d.ResolutionCode.map(RESOLUTION) / 60).drop_duplicates(keys + ["DateTime(UTC)"])
                 .set_index(keys + ["DateTime(UTC)"])[[GEN, "hours"]].add_prefix(name + "_"))
    d = t[0].join(t[1], how="outer").rename(columns={f"old_{GEN}": "old", f"new_{GEN}": "new"})
    both = d.old.notna() & d.new.notna()
    g = pd.DataFrame({"old_h": d.old_hours.where(d.old.notna()).groupby(level=[0, 1]).sum(),
                      "new_h": d.new_hours.where(d.new.notna()).groupby(level=[0, 1]).sum(),
                      "old_mean_common": d.old[both].groupby(level=[0, 1]).mean(),
                      "new_mean_common": d.new[both].groupby(level=[0, 1]).mean(),
                      "max_abs_diff": (d.new - d.old)[both].abs().groupby(level=[0, 1]).max()})
    g["mean_change"] = g.new_mean_common / g.old_mean_common - 1
    pd.set_option("display.width", 200, "display.max_rows", 300)
    changed = (g.old_h - g.new_h).abs().gt(0.01) | g.mean_change.abs().gt(0.001) | g.new_h.isna()
    print(f"{args.year}-{args.month:02d}: {len(g)} series, {int((~changed).sum())} unchanged; the others:")
    print(g[changed].round(4).to_string())
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(required=True)
    for run in (fetch, build, link, compare):
        q = sub.add_parser(run.__name__)
        q.add_argument("outdir", type=Path)
        if run is not link:
            q.add_argument("year", type=int)
            q.add_argument("month", type=int)
        q.set_defaults(run=run)
    args = p.parse_args()
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
