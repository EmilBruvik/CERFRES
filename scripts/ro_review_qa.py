#!/usr/bin/env python3
"""Romania review QA: GEM's Romanian wind and PV rows against the official totals, with flags
and the decisions of the exclusion and correction lists (docs/fleet_sources.md, section Romania).

Wind "before" is GEM's Romanian rows as in the tracker; "after" applies the repository's
correction list and then its exclusion list (Romania has no national fleet source, so this is the
fleet the pipeline uses). Both are taken in operation on 31 December of each year
(wind_fleet.compare_to_official) and compared with the preferred official value (national, then
Energy-Charts, then ENTSO-E, then Eurostat). PV has no fixes: before = after.

Reads the trackers, the lists, data/official_*_capacity.csv and the OpenStreetMap turbine table
of the register snapshot (fetch_ro_registers.py; optional). No weather data.

    python scripts/ro_review_qa.py OUTDIR [--osm-dir DIR]

Writes OUTDIR/ro_review.md, OUTDIR/ro_review_rows.csv (every Romanian wind row: flags, OSM
turbines nearby, decision with reason and source) and OUTDIR/ro_review_years.csv.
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
import official_tables
import fleet_sources
import functions
import ro_review
import wind_fleet
import weather_energy_monthly as wem

COUNTRY, AREA = "Romania", "RO"
YEARS = range(2008, wind_fleet.FLEET_YEAR + 1)
TABLE_FIRST = 2010
OSM_DATE = "2026-12-05"

SOURCES_MD = [
    "| Source | What | Licence | Use |",
    "|---|---|---|---|",
    "| GEM Wind and Solar Power Trackers (Feb 2026) | the fleet | CC BY 4.0 | fleet |",
    "| Energy-Charts (Fraunhofer ISE) | wind and PV, year-end 2014–2025 | CC BY 4.0 | official totals (QA) |",
    "| ENTSO-E Net Generating Capacity | wind and PV, 2010–2018 | not stated for the files (ENTSO-E terms) | official totals (QA) |",
    "| Eurostat nrg_inf_epcrw | wind 2008–2024, PV 2020–2024 (zeros = missing) | CC BY 4.0 | official totals (QA), last rank |",
    "| Transelectrica, Q4 2025 report (PDF) | wind 3 136 MW gross on 1 Jan 2026 | not stated | official total 2025 (QA) |",
    "| OpenStreetMap via Overpass, 2026-12-05 | 1 611 wind turbines, 53 wind plants in Romania's box | ODbL 1.0 | check (built or not), sources of 3 start years |",
    "| Wikipedia, List of wind farms in Romania (2026-12-05) | project statuses of about 2010–2013 | CC BY-SA 4.0 | check |",
    "| ANRE green-certificate lists (12 PDFs, 2013–2022) | accredited plants with MW (2022 list) | **not stated: used with citation (2026-12-06), PDFs not redistributed** | check; source of 6 start years and 1 capacity (step 5c) |",
]

NOT_WORKING = [
    "transelectrica.ro does not answer from cyclone1 or Windows; its yearly series (2008–2024) could not be "
    "fetched. Only the Q4 2025 report (via bvb.ro) is used.",
    "ANRE's lists (anre.ro) state no licence; anre.ro answers only from Windows (curl, fetch_util's User-Agent), "
    "not from cyclone1. Since 2026-12-06 they are used with citation (ANRE, list, date, URL); the PDFs stay in "
    "the register snapshot, not in the repository.",
    "The 2022 ANRE list is an image PDF; its wind section was transcribed by hand (sum checked: 2 959.98 MW). "
    "The 2014 list is a scan and was used only for its totals and a few names.",
    "No ANRE list gives commissioning years; where it suggests a farm existed years before GEM's start year, "
    "the year is not changed (no open source).",
    "data.gov.ro and OPCOM have no per-plant capacity list; gem.wiki answers 403 to automated requests.",
    "Coordinates cannot be corrected through the lists (no correction field); wrong points are reported only.",
]


def raw_gem_wind() -> pd.DataFrame:
    gem = pd.concat([wem._read_tracker_csv(config.WIND_TRACKER_CSV), wem._read_tracker_csv(config.WIND_TRACKER_BELOW_CSV)],
                    ignore_index=True)
    std = fleet_sources.standardize(gem, fleet_sources.WIND, source=fleet_sources.gem_source_label(config.WIND_TRACKER_CSV))
    return std[std["Country/Area"] == COUNTRY].copy()


def after_fleet(before: pd.DataFrame, corrections: pd.DataFrame, exclusions: pd.DataFrame):
    """(kept, excluded, correction log) with the Romanian rows of the lists."""
    corr = corrections[corrections["Country"] == COUNTRY]
    excl = exclusions[exclusions["Country"] == COUNTRY]
    corrected, log = wind_fleet.apply_corrections(before, corr, verbose=False)
    kept, excluded = wind_fleet.apply_exclusions(corrected, excl)
    return kept, excluded, log


def yearly(fleet: pd.DataFrame, official: pd.DataFrame, kind: str = "wind") -> pd.DataFrame:
    """Preferred official value per year and the fleet on its date."""
    mask = {AREA: np.ones(len(fleet), dtype=bool)}
    statuses = (wind_fleet.OPERATING,) if kind == "wind" else tuple(functions.operating_farms(COUNTRY, "solar"))
    comp = wind_fleet.compare_to_official(fleet, official[official["Area"] == AREA], mask, YEARS,
                                          operating=statuses, kind=kind)
    pref = wind_fleet.preferred_table(comp)
    return pref.set_index("Year")[["Compared fleet (MW)", "Official (MW)", "Ratio", "Flag", "Source", "As of"]]


def year_end_mw(fleet: pd.DataFrame, year: int, kind: str = "wind") -> float:
    statuses = (wind_fleet.OPERATING,) if kind == "wind" else tuple(functions.operating_farms(COUNTRY, "solar"))
    m = wind_fleet.operating_on(fleet, f"{year}-12-31", statuses)
    return float(pd.to_numeric(fleet.loc[m, "Capacity (MW)"], errors="coerce").fillna(0).sum())


def official_by_source(official: pd.DataFrame) -> pd.DataFrame:
    """Year x source table of the used Romanian totals (1 January values shown on the year before)."""
    o = official[(official["Area"] == AREA) & ~official["Note"].str.startswith(wind_fleet.NOT_FOR_QA)].copy()
    o["Year shown"] = [wind_fleet.fleet_date(d).year for d in o["As of"]]
    return o.pivot_table(index="Year shown", columns="Source", values="Total (MW)", aggfunc="first")


def _f(v, d=0):
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return "–"
    return f"{v:,.{d}f}".replace(",", " ")


def years_table(wind_before, wind_after, pv_fleet, wind_off, pv_off) -> pd.DataFrame:
    yb, ya, yp = yearly(wind_before, wind_off), yearly(wind_after, wind_off), yearly(pv_fleet, pv_off, "pv")
    rows = []
    for y in YEARS:
        r = {"Year": y,
             "Wind before (MW)": year_end_mw(wind_before, y), "Wind after (MW)": year_end_mw(wind_after, y),
             "Wind official (MW)": ya["Official (MW)"].get(y, np.nan), "Wind official source": ya["Source"].get(y, ""),
             "Wind official as of": ya["As of"].get(y, ""),
             "Wind ratio before": yb["Ratio"].get(y, np.nan), "Wind ratio after": ya["Ratio"].get(y, np.nan),
             "Wind flag after": ya["Flag"].get(y, ""),
             "PV fleet (MW)": year_end_mw(pv_fleet, y, "pv"),
             "PV official (MW)": yp["Official (MW)"].get(y, np.nan), "PV official source": yp["Source"].get(y, ""),
             "PV ratio": yp["Ratio"].get(y, np.nan), "PV flag": yp["Flag"].get(y, "")}
        rows.append(r)
    return pd.DataFrame(rows)


def rows_table(before, kept, excluded, log, exclusions, corrections, turbines) -> pd.DataFrame:
    flagged = ro_review.flag_rows(before, COUNTRY)
    if turbines is not None:
        for km in (3, 10):
            n, mw = ro_review.osm_counts(flagged, turbines, km)
            flagged[f"OSM turbines {km} km"] = n
            flagged[f"OSM MW {km} km"] = np.round(mw, 1)
    excl = exclusions[exclusions["Country"] == COUNTRY]
    flagged["Decision"] = ro_review.decisions(flagged, excl, log)
    by_id_ex = excl.set_index("GEM phase ID")
    corr = corrections[corrections["Country"] == COUNTRY].set_index("GEM phase ID")
    after_year = kept.set_index("GEM phase ID")["Start year"]
    src, note = [], []
    for gem_id in flagged["GEM phase ID"].astype(str):
        if gem_id in by_id_ex.index:
            src.append(by_id_ex.at[gem_id, "Source"]); note.append("")
        elif gem_id in corr.index:
            src.append(corr.at[gem_id, "Source"]); note.append(corr.at[gem_id, "Note"])
        else:
            src.append(""); note.append(ro_review.DOUBTFUL.get(gem_id, ro_review.CHECKED.get(gem_id, "")))
    flagged["Decision source"] = src
    flagged["Note"] = note
    flagged["Start year after"] = flagged["GEM phase ID"].map(after_year)
    cols = ["GEM phase ID", "Project Name", "Phase Name", "Capacity (MW)", "Status", "Start year", "Start year after",
            "Latitude", "Longitude", "Location accuracy", "Owner", "Flags", "Flag details",
            *[c for c in flagged.columns if c.startswith("OSM ")], "Decision", "Decision source", "Note"]
    out = flagged[[c for c in cols if c in flagged.columns]].copy()
    out["_mw"] = pd.to_numeric(out["Capacity (MW)"], errors="coerce")
    return out.sort_values(["Status", "_mw"], ascending=[False, False]).drop(columns="_mw").reset_index(drop=True)


def flag_summary(rows: pd.DataFrame) -> list[str]:
    lines = ["| Flag | Rows | MW | Rows operating | MW operating |", "|---|---:|---:|---:|---:|"]
    mw = pd.to_numeric(rows["Capacity (MW)"], errors="coerce")
    op = rows["Status"] == wind_fleet.OPERATING
    for f in ro_review.FLAGS:
        m = rows["Flags"].str.contains(f, regex=False)
        lines.append(f"| {f} | {int(m.sum())} | {_f(mw[m].sum())} | {int((m & op).sum())} | {_f(mw[m & op].sum())} |")
    return lines


def fix_summary(rows: pd.DataFrame, before: pd.DataFrame) -> list[str]:
    mw = pd.to_numeric(rows["Capacity (MW)"], errors="coerce")
    dec = rows["Decision"]
    groups = [
        ("Exclusion: never built", dec.str.startswith("excluded: never built")),
        ("Exclusion: duplicate", dec.str.startswith("excluded: duplicate")),
        ("Correction: start year replaced", dec.str.startswith("corrected") & rows["Start year"].notna()),
        ("Correction: start year filled", dec.str.startswith("corrected") & rows["Start year"].isna()),
        ("Doubtful, unchanged", dec.str.startswith("doubtful")),
    ]
    lines = ["| Fix | Rows | MW |", "|---|---:|---:|"]
    for label, m in groups:
        lines.append(f"| {label} | {int(m.sum())} | {_f(mw[m].sum())} |")
    return lines


def table_lines(years: pd.DataFrame) -> list[str]:
    lines = ["| Year | Wind before | Wind after | Wind official | Source | Ratio before | Ratio after | "
             "PV fleet | PV official | Source | PV ratio |",
             "|---|---:|---:|---:|---|---:|---:|---:|---:|---|---:|"]
    for _, r in years[years["Year"] >= TABLE_FIRST].iterrows():
        lines.append(
            f"| {r['Year']} | {_f(r['Wind before (MW)'])} | {_f(r['Wind after (MW)'])} | {_f(r['Wind official (MW)'])} | "
            f"{r['Wind official source']} | {_f(r['Wind ratio before'], 2)} | {_f(r['Wind ratio after'], 2)} | "
            f"{_f(r['PV fleet (MW)'])} | {_f(r['PV official (MW)'])} | {r['PV official source']} | {_f(r['PV ratio'], 2)} |")
    return lines


def official_lines(table: pd.DataFrame) -> list[str]:
    cols = list(table.columns)
    lines = ["| Year | " + " | ".join(cols) + " |", "|---|" + "---:|" * len(cols)]
    for y, r in table.iterrows():
        if y < 2008:
            continue
        lines.append(f"| {y} | " + " | ".join(_f(r[c]) for c in cols) + " |")
    return lines


def pv_section(pv_raw: pd.DataFrame, pv_years: pd.DataFrame) -> list[str]:
    op = pv_raw[pv_raw["Status"] == "operating"].copy()
    op["MW"] = pd.to_numeric(op["Capacity (MW)"], errors="coerce")
    other = op.get("Other IDs (unit/phase)", pd.Series("", index=op.index)).astype(str)
    tz = other.str.contains(r"\bTZ:", regex=True)
    by_year = op.groupby(pd.to_numeric(op["Start year"], errors="coerce").fillna(0).astype(int))["MW"].agg(["size", "sum"])
    tz2017 = op[tz & (pd.to_numeric(op["Start year"], errors="coerce") == 2017)]
    flagged = ro_review.flag_rows(op, COUNTRY)
    dup = flagged["Flags"].str.contains(ro_review.FLAG_DUPLICATE, regex=False)
    phases = flagged["Flags"].str.contains(ro_review.FLAG_PHASES, regex=False)
    r25 = pv_years[pv_years["Year"] == wind_fleet.FLEET_YEAR].iloc[0]
    lines = [
        f"GEM has {len(op)} operating Romanian PV rows, {_f(op['MW'].sum())} MW, all dated and located (none on the "
        f"placeholder point); the 2025 fleet is {_f(r25['PV fleet (MW)'])} MW against {_f(r25['PV official (MW)'])} MW "
        f"({r25['PV official source']}), ratio {_f(r25['PV ratio'], 2)}. Romania has no row in GEM's distributed tracker "
        "(scale 1), so the fleet is utility PV only, while the official values are assumed to include rooftop PV.",
        "",
        f"TransitionZero rows (a 'TZ:' ID in Other IDs; TransitionZero's data are CC BY-NC 4.0): {int(tz.sum())} rows, "
        f"{_f(op.loc[tz, 'MW'].sum())} MW of the operating rows. Of these, {len(tz2017)} rows ({_f(tz2017['MW'].sum())} MW) "
        "have start year 2017, which looks like the date of the satellite detection rather than of commissioning: "
        "most Romanian PV was built in 2013–2014 under the green-certificate scheme (official PV: about 1.1 GW at end-2014, "
        "ENTSO-E NGC). Hence the PV ratio is far below 1 until 2016 and jumps in 2017.",
        "",
        f"Duplicate check (the same flags as wind): {int(dup.sum())} rows share a name word with a row within "
        f"{ro_review.DUP_KM:g} km and {int(phases.sum())} are whole rows next to their phases. The name matches are "
        "numbered TransitionZero sites of one county ('Prahova solar project I', '... VII', different MW), and the "
        "rows at one point (Glodeni 1 and 2, Satu Mare 1 and 2) are phases with different MW: none is a clear "
        "duplicate, and none is clearly never built. No PV row was changed; there is no PV exclusion list either.",
        "",
        "Operating PV rows by start year:",
        "",
        "| Start year | Rows | MW |", "|---|---:|---:|",
        *[f"| {y} | {int(r['size'])} | {_f(r['sum'], 1)} |" for y, r in by_year.iterrows()],
    ]
    return lines


def doubtful_lines(rows: pd.DataFrame) -> list[str]:
    d = rows[rows["Decision"] == "doubtful, unchanged"]
    lines = ["| GEM phase ID | Project | MW | Start year | Note |", "|---|---|---:|---:|---|"]
    for _, r in d.iterrows():
        y = "" if pd.isna(r["Start year"]) else f"{r['Start year']:.0f}"
        lines.append(f"| {r['GEM phase ID']} | {r['Project Name']} {'' if str(r['Phase Name']) in ('1', '--', 'nan') else r['Phase Name']} "
                     f"| {_f(pd.to_numeric(r['Capacity (MW)']))} | {y} | {r['Note']} |")
    return lines


def largest_fixes(rows: pd.DataFrame, n: int = 15) -> list[str]:
    fixed = rows[rows["Decision"].str.startswith(("excluded", "corrected"))].copy()
    fixed["_mw"] = pd.to_numeric(fixed["Capacity (MW)"], errors="coerce")
    fixed = fixed.sort_values("_mw", ascending=False).head(n)
    lines = ["| GEM phase ID | Project | MW | GEM start | Decision |", "|---|---|---:|---:|---|"]
    for _, r in fixed.iterrows():
        y = "" if pd.isna(r["Start year"]) else f"{r['Start year']:.0f}"
        lines.append(f"| {r['GEM phase ID']} | {r['Project Name']} {'' if str(r['Phase Name']) in ('1', '--', 'nan') else r['Phase Name']} "
                     f"| {_f(r['_mw'])} | {y} | {r['Decision']} |")
    return lines


def markdown(rows, years, off_wind_tab, off_pv_tab, pv_raw, out_dir) -> str:
    r25 = years[years["Year"] == wind_fleet.FLEET_YEAR].iloc[0]
    mw = pd.to_numeric(rows["Capacity (MW)"], errors="coerce")
    excl = rows["Decision"].str.startswith("excluded")
    corr = rows["Decision"].str.startswith("corrected")
    moved, filled = corr & rows["Start year"].notna(), corr & rows["Start year"].isna()
    excl_mw = mw[excl].sum()
    lines = [
        "# Romania review: GEM wind and PV against the official totals",
        "",
        f"Written by `scripts/ro_review_qa.py` to `{out_dir}`. Rows: `ro_review_rows.csv` (every Romanian GEM wind "
        "row with flags, OSM turbines nearby, decision, reason and source); years: `ro_review_years.csv`. The fixes "
        "are rows of `data/wind_fleet_exclusions.csv` and `data/wind_fleet_corrections.csv` (Country = Romania); "
        "nothing is scaled.",
        "",
        "## Result",
        "",
        f"Wind, end-2025: before {_f(r25['Wind before (MW)'])} MW, after {_f(r25['Wind after (MW)'])} MW, official "
        f"{_f(r25['Wind official (MW)'])} MW ({r25['Wind official source']}, as of {r25['Wind official as of']}); ratio "
        f"{_f(r25['Wind ratio before'], 2)} -> {_f(r25['Wind ratio after'], 2)}. {int(excl.sum())} exclusions remove "
        f"{_f(excl_mw)} MW; {int(moved.sum())} start-year corrections move {_f(mw[moved].sum())} MW to an earlier year "
        f"and {int(filled.sum())} fills a missing start year ({_f(mw[filled].sum())} MW).",
        "",
        "What is left: from 2013 to 2025 the fleet stays about 190–440 MW (6–15 %) below the official values (largest in "
        "2014). Three causes, "
        "none fixable from an open source: (1) farms that existed by 2013 but carry later GEM start years (Alpha Wind "
        "Nord 81 MW from 2017, Mireasa 2 10 MW from 2018, Gemenele 48 MW from 2024; Dorobanțu and Topliceni 55 MW from "
        "2014), listed as doubtful in step 5b and moved to 2013 from ANRE's list of 28.08.2013 in step 5c; (2) operating rows without a start year, which are in no fleet (Cerna, "
        "Cudalbi, Insurăței, Nicolae Bălcescu, Casimcea 2: 58 MW); (3) small plants GEM does not list: 40 plants of "
        "ANRE's 2022 list, 181 MW, 171 MW of them below 10 MW. The search for whole rows next to their "
        "phases found none by name and MW; Casimcea Verbund phase 2 was excluded on the owner's farm list instead.",
        "",
        "## Sources and licences",
        "",
        *SOURCES_MD,
        "",
        "Nothing from ANRE enters the fleet: its lists have no stated licence, so they were used only to check rows "
        "(which farms were accredited, with what MW) and are cited in the reasons; the files and the transcription "
        "stay outside the repository and the dataset. The start-year corrections rest on OSM alone. Of the "
        "exclusions, 18 have open evidence (no OSM turbine within 10 km, a point that is another farm's, Wikipedia's "
        "'Approved' status, or the owner's farm list); five rows on GEM's placeholder point (Banca, Fălciu 1 & 2 and "
        "3, Peștera Sorgenia, Gebeleșis Enel: 575 MW), which OSM cannot test, rest on ANRE's lists together with the "
        "open totals (the 1.8 GW excess).",
        "",
        "## Official series used (MW, year-end; values as of 1 January shown on the year before)",
        "",
        "Wind:",
        "",
        *official_lines(off_wind_tab),
        "",
        "PV:",
        "",
        *official_lines(off_pv_tab),
        "",
        "## Per-year totals, 2010–2025 (MW at 31 December; preferred official value)",
        "",
        *table_lines(years),
        "",
        "## Flags (all Romanian GEM wind rows)",
        "",
        *flag_summary(rows),
        "",
        "## Fixes by type",
        "",
        *fix_summary(rows, None),
        "",
        "## Largest fixes",
        "",
        *largest_fixes(rows),
        "",
        "## Doubtful rows, left unchanged",
        "",
        *doubtful_lines(rows),
        "",
        "## PV",
        "",
        *pv_section(pv_raw, years),
        "",
        "## What did not work",
        "",
        *[f"- {t}" for t in NOT_WORKING],
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--osm-dir", type=Path,
                        default=Path(config.FLEET_REGISTER_DIR) / "RO" / "osm" / OSM_DATE / "derived")
    parser.add_argument("--wind-official", type=Path, default=None,
                        help="official wind table (default: official_tables, the full table outside git)")
    parser.add_argument("--pv-official", type=Path, default=None,
                        help="official PV table (default: official_tables, the full table outside git)")
    args = parser.parse_args(argv)

    exclusions = wind_fleet.read_exclusions(config.WIND_FLEET_EXCLUSIONS_CSV)
    corrections = wind_fleet.read_corrections(config.WIND_FLEET_CORRECTIONS_CSV)
    before = raw_gem_wind()
    kept, excluded, log = after_fleet(before, corrections, exclusions)
    turbines_path = args.osm_dir / "osm_turbines.csv"
    turbines = pd.read_csv(turbines_path) if turbines_path.is_file() else None
    if turbines is None:
        print(f"No OSM turbine table at {turbines_path}; OSM columns left out", flush=True)

    wind_off = wind_fleet.read_official(args.wind_official or official_tables.wind_csv())
    pv_off = wind_fleet.read_official(args.pv_official or official_tables.pv_csv())
    official_tables.require_same_mode(wind_off, pv_off)
    pv_all = wem.load_pv_tracker(verbose=False)
    pv = pv_all[pv_all["Country/Area"] == COUNTRY].copy()
    pv_raw = wem._read_tracker_csv(config.SOLAR_TRACKER_CSV)
    pv_raw = pv_raw[pv_raw["Country/Area"] == COUNTRY]

    years = years_table(before, kept, pv, wind_off, pv_off)
    rows = rows_table(before, kept, excluded, log, exclusions, corrections, turbines)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    rows.to_csv(args.out_dir / "ro_review_rows.csv", index=False, lineterminator="\n")
    years.to_csv(args.out_dir / "ro_review_years.csv", index=False, lineterminator="\n", float_format="%.3f")
    md = markdown(rows, years, official_by_source(wind_off), official_by_source(pv_off), pv_raw, args.out_dir)
    (args.out_dir / "ro_review.md").write_text(md, encoding="utf-8")
    print(md)
    print(f"Wrote {len(rows)} rows and {len(years)} years to {args.out_dir}")


if __name__ == "__main__":
    main()
