#!/usr/bin/env python3
"""Yearly totals check: the fleet's MW in operation against official installed capacity.

For each modelled country, each zone with official zone values (NO1-NO5, SE1-SE4) and each year
2000-2025, the fleet's MW in operation on each official value's "As of" date (onshore, offshore,
total; wind_fleet.operating_on, with 1 January read as 31 December of the year before) is
compared with every official value of that year (data/official_wind_capacity.csv,
data/official_pv_capacity.csv): difference and ratio fleet / official, flagged "ok" (±5 %),
"check" (±15 %) or "gap". The preferred official value per area and year follows
wind_fleet.preference_rank, the ranking the scaling targets use (step 7b): a scaled country's own
target sources first (config.WIND_REGIONAL_SCALING; PV: config.PV_DISTRIBUTED_SERIES of the
official-residual countries; config.WIND_SOURCE_PREFERENCE), then wind: national, Eurostat,
Energy-Charts, ENTSO-E NGC, ENTSO-E A68; PV: national, Energy-Charts, ENTSO-E NGC, Eurostat, A68. The
A68 zone values (DK1, DE-LU, IT-North, ...) are compared by scripts/zone_totals_qa.py.

PV: the utility fleet is the geo-located farms (GEM's, or a national source's). Official PV
totals usually include rooftop PV, which the farm list does not; where a value's note says so, it
is compared with utility + distributed as the model's as-built series use it: where the
distributed table is dated (Germany, MaStR), utility + the distributed MW in operation on the day;
where the distributed PV is the official residual (pv_distributed, config.PV_DISTRIBUTED_METHOD),
utility and the month's distributed MW, both in the official series' rating (for a series read
with a per-year AC/DC basis, France and Austria, the official values with a stated basis are
converted to that rating too: pv_distributed.official_in_rating); elsewhere utility x
the distributed scale of select_pv_fleet, computed from the 2025 fleet, so in earlier years
distributed PV is assumed to grow with the utility fleet.

Reads the farm tables (GEM, with the national sources of config.WIND_FLEET_SOURCES /
PV_FLEET_SOURCES) with the correction and exclusion lists; no weather data.

    python scripts/fleet_totals_qa.py OUTDIR

Writes OUTDIR/wind_totals_qa.csv, OUTDIR/pv_totals_qa.csv (every source), OUTDIR/wind_totals_qa_preferred.csv,
OUTDIR/pv_totals_qa_preferred.csv (the preferred value per area and year with one ratio column per
source) and OUTDIR/fleet_totals_qa.md.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import official_tables
import functions
import pv_distributed
import pv_regional_scaling
import wind_fleet
import weather_energy_monthly as wem

YEARS = range(2000, wind_fleet.FLEET_YEAR + 1)
DRIFT_FIRST, DRIFT_LAST = 2010, wind_fleet.FLEET_YEAR
ZONE_AREAS = ("NO1", "NO2", "NO3", "NO4", "NO5", "SE1", "SE2", "SE3", "SE4")


def country_codes() -> dict[str, str]:
    """Tracker country -> code, from the pipeline's area labels ("Germany (DE)" -> DE)."""
    codes = {}
    for country, label in zip(wem.countries_tracker, wem.countries_codes):
        m = re.search(r"\(([^)]+)\)$", label)
        if m:
            codes[country] = m.group(1)
    codes.update({"Denmark": "DK", "Norway": "NO", "Sweden": "SE"})  # zones only in the pipeline
    return codes


def area_masks(fleet: pd.DataFrame, countries, zones: bool) -> dict[str, np.ndarray]:
    codes = country_codes()
    masks = {codes[c]: (fleet["Country/Area"] == c).to_numpy() for c in countries if c in codes}
    if zones and wem.BIDDING_ZONE_COL in fleet.columns:
        for z in ZONE_AREAS:
            masks[z] = (fleet[wem.BIDDING_ZONE_COL] == z).to_numpy()
    return masks


def wind_preference(codes: dict[str, str] | None = None, scaling: dict | None = None,
                    extra: dict | None = None) -> dict[str, list[str]]:
    """Area -> its official source list for wind (wind_fleet.preference_rank, step 7b): a scaled
    country's target sources (config.WIND_REGIONAL_SCALING), else config.WIND_SOURCE_PREFERENCE; the
    QA then prefers the value the country's scaling targets."""
    codes = country_codes() if codes is None else codes
    scaling = official_tables.config_entries(config.WIND_REGIONAL_SCALING) if scaling is None else scaling
    extra = config.WIND_SOURCE_PREFERENCE if extra is None else extra
    out = {codes[c]: list(v) for c, v in extra.items() if c in codes}
    out.update({codes[c]: list(e["sources"]) for c, e in scaling.items() if c in codes})
    return out


def pv_preference(codes: dict[str, str] | None = None, series: dict | None = None,
                  methods: dict | None = None) -> dict[str, list[str]]:
    """Area -> its official source list for PV: the all-PV series of each official_residual country
    (config.PV_DISTRIBUTED_SERIES), the series its distributed PV is the residual of."""
    codes = country_codes() if codes is None else codes
    series = official_tables.config_entries(config.PV_DISTRIBUTED_SERIES) if series is None else series
    methods = config.PV_DISTRIBUTED_METHOD if methods is None else methods
    return {codes[c]: list(e["sources"]) for c, e in series.items()
            if c in codes and methods.get(c) == pv_distributed.RESIDUAL}


def wind_comparison(official: pd.DataFrame, kept: pd.DataFrame | None = None) -> pd.DataFrame:
    if kept is None:
        kept, _ = wem.load_wind_tracker(verbose=False)
    countries = sorted(functions.WIND_COUNTRIES)
    return wind_fleet.compare_to_official(kept, official, area_masks(kept, countries, zones=True), YEARS,
                                          preference=wind_preference())


def pv_comparison(official: pd.DataFrame, drop_tz: bool | None = None,
                  ac_equivalent: bool = False, pv: pd.DataFrame | None = None,
                  distributed: pd.DataFrame | None = None) -> tuple[pd.DataFrame, dict[str, float], list[str]]:
    """(comparison, distributed scale per area, areas compared with a dated distributed table).
    drop_tz: the TZ removal switch (default config.PV_DROP_TZ; scripts/pv_tz_qa.py compares both).
    ac_equivalent: count MWp/dc rows at MWac = MWp / 1.25 (the model's DC/AC ratio) instead of
    summing Capacity (MW) whatever its rating; the distributed scale stays the model's.
    pv, distributed: tables already loaded (load_pv_tracker with that drop_tz,
    load_distributed_pv_tracker), to save loading them again."""
    if pv is None:
        pv = wem.load_pv_tracker(verbose=False, drop_tz=drop_tz)
    if distributed is None:
        distributed = wem.load_distributed_pv_tracker(verbose=False)
    codes = country_codes()
    countries = sorted({c for c in wem.countries_tracker if wem.pv_statuses(c)})
    # The pipeline only uses PV farms with coordinates.
    has_xy = (pd.to_numeric(pv["Latitude"], errors="coerce").notna()
              & pd.to_numeric(pv["Longitude"], errors="coerce").notna()).to_numpy()
    masks = {k: m & has_xy for k, m in area_masks(pv, countries, zones=False).items()}
    scale = {}
    dated = {}
    model = wem.distributed_model(pv, distributed)
    # step 8: a per_year_basis series (France, Austria) is modelled in its rating value by value, so
    # its area's official values are compared in that rating too (pv_distributed.official_in_rating)
    for c, spec in official_tables.config_entries(config.PV_DISTRIBUTED_SERIES).items():
        if spec.get("per_year_basis") and c in model.residuals and c in codes:
            official = pv_distributed.official_in_rating(official, codes[c], model.residuals[c].rating)
    cap = pd.to_numeric(pv["Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy(dtype=float, copy=True)
    if ac_equivalent:
        cap = cap * pv_regional_scaling.rating_factor(pv["Capacity Rating"], pv_regional_scaling.MWAC)
    for c in countries:
        _, s = wem.select_pv_fleet(pv, distributed, c, f"{c} ({codes[c]})")
        scale[codes[c]] = float(s)
        res = model.residuals.get(c)
        if res is not None:
            # Official residual (pv_distributed): utility and distributed in the official series'
            # rating, so utility + distributed equals the official total where it is not floored.
            rows = (pv["Country/Area"] == c).to_numpy()
            raw = pd.to_numeric(pv.loc[rows, "Capacity (MW)"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
            cap[rows] = raw * pv_regional_scaling.rating_factor(pv.loc[rows, "Capacity Rating"], res.rating)
            conv = 1.0 / pv_distributed.to_ac(res.rating)
            dated[codes[c]] = (lambda day, res=res, conv=conv: res.distributed_on(day) * conv)
        elif s > 1.0 and wem.dated_distributed_rows(distributed, c) is not None:
            # A dated distributed table (MaStR): utility + the distributed MW on the day.
            dated[codes[c]] = (lambda day, c=c: wem.distributed_mw(distributed, c, day.year, day=day))
    # Countries scaled after the TZ removal: each row's MW on the day times its multiplier for
    # that month (pv_regional_scaling); 1 elsewhere.
    scaling = pv_regional_scaling.get_scaling(pv)
    converted = ac_equivalent or bool(model.residuals)
    if scaling is not None:
        capacity_on = lambda day: cap * scaling.multiplier_on(pv, day)  # noqa: E731
    else:
        capacity_on = (lambda day: cap) if converted else None
    comparison = wind_fleet.compare_to_official(pv, official, masks, YEARS, scale=scale, kind="pv",
                                                distributed_on=dated, capacity_on=capacity_on,
                                                preference=pv_preference(codes))
    return comparison, scale, sorted(dated)


def _fmt(v, digits=0):
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return ""
    return f"{v:,.{digits}f}".replace(",", " ")


def table_2025(comparison: pd.DataFrame, areas, year: int = wind_fleet.FLEET_YEAR) -> list[str]:
    pref = wind_fleet.preferred_with_others(comparison, year)
    pref = pref[pref["Area"].isin(areas)].sort_values(["Country", "Area"])
    lines = ["| Country | Area | Component | Fleet MW | Official MW | Ratio | Flag | Source | As of | Other sources (ratio) |",
             "|---|---|---|---:|---:|---:|---|---|---|---|"]
    for _, r in pref.iterrows():
        lines.append(f"| {r['Country']} | {r['Area']} | {r['Component']} | {_fmt(r['Compared fleet (MW)'])} | "
                     f"{_fmt(r['Official (MW)'])} | {_fmt(r['Ratio'], 2)} | {r['Flag']} | {r['Source']} | {r['As of']} | "
                     f"{r[wind_fleet.OTHER_SOURCES_COL]} |")
    missing = sorted(set(areas) - set(pref["Area"]))
    if missing:
        lines.append("")
        lines.append(f"No usable official {year} value: {', '.join(missing)}.")
    return lines


def drift_lines(comparison: pd.DataFrame, areas, n: int = 10) -> list[str]:
    drift = wind_fleet.ratio_drift(comparison, DRIFT_FIRST, DRIFT_LAST, set(areas))
    lines = ["| Country | Source | Component | Years | First ratio | Last ratio | Change | Min | Max |",
             "|---|---|---|---|---:|---:|---:|---:|---:|"]
    for _, r in drift.head(n).iterrows():
        lines.append(f"| {r['Country']} | {r['Source']} | {r['Component']} | {r['First year']}–{r['Last year']} "
                     f"({r['Years']}) | {r['First ratio']:.2f} | {r['Last ratio']:.2f} | {r['Change']:+.2f} | "
                     f"{r['Min ratio']:.2f} | {r['Max ratio']:.2f} |")
    return lines


def flag_counts(comparison: pd.DataFrame, year: int = wind_fleet.FLEET_YEAR) -> str:
    pref = wind_fleet.preferred_table(comparison, year)
    counts = pref["Flag"].value_counts()
    return ", ".join(f"{counts.get(f, 0)} {f}" for f in (wind_fleet.FLAG_OK, wind_fleet.FLAG_CHECK, wind_fleet.FLAG_GAP))


COUNT_YEARS = (2015, 2020, wind_fleet.FLEET_YEAR)


def flag_count_lines(comparison: pd.DataFrame) -> list[str]:
    """One line per year of COUNT_YEARS with the preferred values' ok / check / gap counts."""
    return [f"- {y}: {flag_counts(comparison, y)}" for y in COUNT_YEARS]


def sources_text(sources: dict[str, str]) -> str:
    """'Germany: mastr (MaStR 2026-12-05)' per country with a source other than GEM, or 'none'."""
    import fleet_sources

    parts = []
    for country, name in sorted((sources or {}).items()):
        if name == fleet_sources.GEM:
            continue
        label = name
        if name == "mastr":
            import fleet_mastr
            label = f"{name} ({fleet_mastr.source_label(fleet_mastr.snapshot_dir())})"
        elif name == "georisques":
            import fleet_georisques
            label = (f"{name} ({fleet_georisques.source_label(fleet_georisques.snapshot_dir())}, onshore; "
                     f"plus GEM rows not in Géorisques)")
        parts.append(f"{country}: {label}")
    return ", ".join(parts) if parts else "none"


def summary_markdown(wind: pd.DataFrame, pv: pd.DataFrame, scale: dict[str, float], out_dir: Path,
                     dated: list[str] | None = None) -> str:
    codes = country_codes()
    wind_countries = sorted(codes[c] for c in functions.WIND_COUNTRIES if c in codes)
    pv_countries = sorted({codes[c] for c in wem.countries_tracker if wem.pv_statuses(c)})
    no_dist = sorted(a for a, s in scale.items() if s == 1.0)
    lines = [
        "# Fleet totals QA",
        "",
        f"Written by `scripts/fleet_totals_qa.py` to `{out_dir}`. Fleet: GEM wind and solar trackers (February 2026) "
        f"with the correction and exclusion lists; replaced by national sources for: wind {sources_text(config.WIND_FLEET_SOURCES)}, "
        f"PV {sources_text(config.PV_FLEET_SOURCES)}. "
        "Official values: `data/official_wind_capacity.csv`, `data/official_pv_capacity.csv`.",
        "",
        "The fleet is taken in operation on each official value's date (`wind_fleet.operating_on`); a value as of "
        "1 January is compared with the fleet on 31 December of the year before. Ratio = fleet / official. "
        "Flags: ok within ±5 %, check within ±15 %, gap beyond. Preferred source (`wind_fleet.preference_rank`, the "
        "ranking the scaling targets use): a scaled country's own target sources in their order "
        "(`config.WIND_REGIONAL_SCALING`; PV: the official-residual series of `config.PV_DISTRIBUTED_SERIES`), "
        "`config.WIND_SOURCE_PREFERENCE` (Romania), else wind: national, Eurostat, Energy-Charts, ENTSO-E NGC, "
        "ENTSO-E A68; PV: national, Energy-Charts, ENTSO-E NGC, Eurostat, A68 (single-zone countries; the zones are in "
        "`scripts/zone_totals_qa.py`). The other sources' ratios are in the last column and in "
        "`wind_totals_qa_preferred.csv` / `pv_totals_qa_preferred.csv` (one column per source). Values whose note starts with \"not used in QA\" are listed in the CSV but never "
        "preferred (Irish Energy-Charts and ENTSO-E values: transmission-connected wind only; Eurostat zeros: "
        "missing data).",
        "",
        f"## Wind, {wind_fleet.FLEET_YEAR} (preferred official value)",
        "",
        f"Countries: {flag_counts(wind[~wind['Area'].isin(ZONE_AREAS)])}.",
        "",
        *flag_count_lines(wind[~wind['Area'].isin(ZONE_AREAS)]),
        "",
        *table_2025(wind, wind_countries),
        "",
        "### Zones",
        "",
        *table_2025(wind, ZONE_AREAS),
        "",
        f"### Largest drift of the ratio, {DRIFT_FIRST}–{DRIFT_LAST}",
        "",
        "Within one source per country (the one with most years; ties: the default order of `wind_fleet.source_rank`); "
        "change = last ratio − first ratio. Years with an official value below "
        f"{wind_fleet.DRIFT_MIN_OFFICIAL_MW:.0f} MW are left out (one farm moves a small country's ratio by a lot).",
        "",
        *drift_lines(wind, wind_countries),
        "",
        f"## Utility PV, {wind_fleet.FLEET_YEAR}",
        "",
        "Official PV totals (Energy-Charts, ENTSO-E) are national totals that include rooftop PV (stated for "
        "Germany, assumed elsewhere), so they are compared with utility + distributed as modelled (utility fleet × "
        "the distributed scale of `select_pv_fleet`). The utility-only fleet is in the CSV (`Fleet (MW)`).",
        "",
        f"GEM rows with a TransitionZero ID: {'dropped, and the remaining rows scaled (pv_regional_scaling; utility MW on the day include the multiplier of the month)' if config.PV_DROP_TZ else 'kept (config.PV_DROP_TZ False)'}.",
        "",
        f"Countries whose distributed PV is dated (a register's units in operation on the day, or the official "
        f"residual of `pv_distributed` in the official series' rating, as the as-built series model it, instead of "
        f"utility × scale): {', '.join(dated) if dated else 'none'}. For official-residual countries the utility "
        "fleet is counted in the official series' rating (MWac or MWp at the model's DC/AC ratio of 1.25), so utility + "
        "distributed equals the official total wherever it is not floored.",
        "",
        f"Countries whose official PV includes rooftop PV but whose fleet has no distributed PV (no row in GEM's "
        f"distributed tracker, scale 1): {', '.join(no_dist) if no_dist else 'none'}. Their ratios measure utility "
        "PV against all PV.",
        "",
        f"Countries: {flag_counts(pv)}.",
        "",
        *flag_count_lines(pv),
        "",
        *table_2025(pv, pv_countries),
        "",
        f"### Largest drift of the PV ratio, {DRIFT_FIRST}–{DRIFT_LAST}",
        "",
        *drift_lines(pv, pv_countries),
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--wind-official", type=Path, default=None,
                        help="official wind table (default: official_tables, the full table outside git)")
    parser.add_argument("--pv-official", type=Path, default=None,
                        help="official PV table (default: official_tables, the full table outside git)")
    args = parser.parse_args(argv)

    wind_off = wind_fleet.read_official(args.wind_official or official_tables.wind_csv())
    pv_off = wind_fleet.read_official(args.pv_official or official_tables.pv_csv())
    print(f"Official tables: {official_tables.require_same_mode(wind_off, pv_off)}", flush=True)
    wind = wind_comparison(wind_off)
    pv, scale, dated = pv_comparison(pv_off)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    wind.to_csv(args.out_dir / "wind_totals_qa.csv", index=False, lineterminator="\n")
    pv.to_csv(args.out_dir / "pv_totals_qa.csv", index=False, lineterminator="\n")
    for name, comp in (("wind", wind), ("pv", pv)):
        wind_fleet.preferred_with_others(comp).to_csv(args.out_dir / f"{name}_totals_qa_preferred.csv", index=False,
                                                      lineterminator="\n")
    md = summary_markdown(wind, pv, scale, args.out_dir, dated)
    (args.out_dir / "fleet_totals_qa.md").write_text(md, encoding="utf-8")
    print(md)
    print(f"Wrote {len(wind)} wind and {len(pv)} PV rows to {args.out_dir}")


if __name__ == "__main__":
    main()
