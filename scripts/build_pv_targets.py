#!/usr/bin/env python3
"""Dated regional utility-PV targets for pv_regional_scaling.py: data/pv_regional_targets.csv
(Country, Region, Date, MW, Rating, Source).

Spain (autonomous communities), MWac
------------------------------------
- Electra PV rows (fleet_es.electra_pv: registry category b.1.1, or no category and a solar
  word, not a solar-thermal word), counted per community and month with wind_fleet.in_operation
  (commissioning date to decommissioning date). **All Electra PV counts as utility**: Electra is
  the register of production installations and holds almost no self-consumption (its PV below
  1 MW grows by 0.3 GW from 2019 to 2025), while the 2008-2012 ground-mounted plants were
  registered in pieces of about 100 kW (installations >= 1 MW hold only 1.25 GW in 2013, against
  about 3.4 GW of dated GEM rows). Self-consumption stays in GEM's distributed row (Spain
  8 700 MWac), so the existing utility / distributed split is kept.
- PV without self-consumption per community and year (REE_x): 2025 from REE's renewables
  report page (per community; REE's values, unchanged); 2015-2024 are CERFRES estimates from REE
  figures: REData per community (which includes self-consumption) minus the community's share of
  the national self-consumption: national self-consumption = REData - report for 2021-2024,
  linear from 0 at the end of 2018 to the 2021 value; each community's share is its 2025 share
  (REData - report, 2025). REData has no values before 2015.
- Electra's national PV is compared with REE per year. Electra is far below REE (0.57 in 2025:
  the PV rule misses rows with neither a category nor a solar word), so REE decides the totals
  and Electra the timing: target(c, month) = Electra(c, month) x s(c, month), s(c, 31 Dec y) =
  REE_x(c, y) / Electra(c, 31 Dec y), linear between year ends and held before 2015. A
  community whose Electra PV is 0 at some year end 2015-2025 gets REE_x at the year ends instead.
- Labels (REE's terms allow publication only of unchanged data, with REE named and the update
  date given): only the 31 December 2025 values are REE's own and keep REE as the source; every
  other Spanish value is labelled "CERFRES estimate from REE figures". The update dates are
  REData's "last-update" (read from the snapshot) and, for the report page, which states none,
  its data date (31.12.2025) and retrieval date.

Netherlands (provinces), MWp
----------------------------
- GEM's Dutch utility rows include large rooftop systems, so the province split follows CBS
  85005NED "Paneelvermogen: groot (meer dan 15 kWp)" (large-scale PV, on the ground or water and
  on roofs), 2019-2025 at the end of each year; 2012-2018: the 2019 value times the province's
  business PV (84783NED, A-U all economic activities) of the year over that of 2019.
- Overlap: GEM's distributed row for the Netherlands (19 725 MWac, which the model adds to the
  utility fleet) is far above CBS's PV of 15 kWp or less, so it already holds most large rooftop
  systems; CBS large-scale + the distributed row would count them twice. The national level is
  therefore CBS's total PV (all classes; 85005NED 2019-2025, 84783NED 2012-2018) less the model's
  distributed PV: U(y) = sigma x total(y), sigma = 1 - Deq / total(2025), Deq = D / r, with D the
  distributed row (MW) and r the raw / MWp-equivalent capacity of the remaining Dutch rows of the
  2025 fleet, weighted by the 2025 province shares. The model adds D per raw utility MW
  (select_pv_fleet), so utility + distributed equals CBS's total in MWp-equivalent at every year
  end 2012-2025. target(p, y) = U(y) x large(p, y) / sum of large(q, y).
- Step 15: 2008-2011, before CBS's provincial tables, the national total is Eurostat's
  (nrg_inf_epcrw, the official PV table: 59, 69, 90 and 149 MW; Eurostat's 2012 value, 287 MW,
  equals CBS's 287.5 MWp), with the same sigma and the province shares of 2012
  (early_national_totals). To step 14 the targets began on 31 December 2012, and Dutch PV was
  zero until November 2012 (no remaining row in operation and no target). Before 31 December
  2008 (the first official value in the table) there is still no target: Dutch PV is zero there.

Italy (national), MWac (step 6)
-------------------------------
- No open regional series of large PV plants exists (GSE's size classes are national, and GSE's
  site licence is CC BY-NC-SA 3.0 IT). Energy-Charts' Italian PV (CC BY 4.0; from Terna via
  ENTSO-E) follows plants of 1 MW and more (4 980 MW in 2014, 11 870 MW in 2025; about GSE's > 1 MW
  class: 9 607 MWp in 2024, 13 287 MWp in 2025), so it
  is Italy's utility target: one region, "Italy", year ends 2014-2025 (italy_targets).

    python scripts/build_pv_targets.py [--out data/pv_regional_targets.csv] [--report-dir DIR]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import official_tables
import fleet_es
import pv_regional_scaling as prs
import wind_fleet

REPO = Path(__file__).resolve().parents[1]
DEFAULT_OUT = REPO / "data" / "pv_regional_targets.csv"
YEARS_ES = range(2000, 2026)
REE_YEARS = range(2015, 2026)
SC_ZERO_YEAR = 2018  # RD 244/2019: self-consumption from 2019
CBS_TOTAL = "E007161"     # all economic activities and dwellings
CBS_SMALL = "A050176"     # <= 15 kWp
CBS_LARGE = "A050177"     # > 15 kWp (field + roof)
CBS_FIELD = "A050178"     # > 15 kWp, on the ground or water
CBS_ROOF = "A050179"      # > 15 kWp, on roofs, buildings, carports
CBS_BUSINESS = "T001081"
CBS_CLASSES = {CBS_TOTAL: "total", CBS_SMALL: "small (<= 15 kWp)", CBS_LARGE: "large (> 15 kWp)",
               CBS_FIELD: "large, field", CBS_ROOF: "large, roof"}

# REE labels: REE's terms allow publication of unchanged data only, with REE named and the update
# date given. Only values taken unchanged keep REE as the source.
REE_ESTIMATE = "CERFRES estimate from REE figures"
REE_REPORT_DATE = "data at 31.12.2025; the page gives no update date; retrieved {retrieved}"


def ree_dates(r_dir: Path) -> dict:
    """REData's last-update date(s) (from the snapshot's JSON files) and the report page's dates."""
    dates = set()

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k == "last-update" and isinstance(v, str):
                    dates.add(v[:10])
                else:
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    for f in sorted(r_dir.glob("redata_*.json")):
        walk(json.loads(f.read_text(encoding="utf-8")))
    retrieved = r_dir.name
    manifest = r_dir / "MANIFEST.json"
    if manifest.is_file():
        for e in json.loads(manifest.read_text(encoding="utf-8")):
            if str(e.get("file", "")).startswith("renovables_"):
                retrieved = str(e.get("retrieved", retrieved))[:10]
    redata = ", ".join(sorted(dates)) if dates else "not given"
    return {"redata": redata, "report": REE_REPORT_DATE.format(retrieved=retrieved)}


def ree_labels(dates: dict) -> dict:
    return {
        "unchanged": ("REE (Red Eléctrica), renewables report 2025: PV without self-consumption per community "
                      f"at 31.12.2025, unchanged ({dates['report']})"),
        "estimate": (f"{REE_ESTIMATE} (REData per community incl. self-consumption, REE last update "
                     f"{dates['redata']}; REE renewables report 2025, national without self-consumption, "
                     f"{dates['report']})"),
    }


def latest(cc: str, source: str, marker: str) -> Path:
    root = Path(config.FLEET_REGISTER_DIR) / cc / source
    dirs = sorted(p for p in root.glob("????-??-??") if (p / marker).is_file())
    if not dirs:
        raise FileNotFoundError(f"no snapshot with {marker} under {root}")
    return dirs[-1]


def month_ends(years) -> pd.DatetimeIndex:
    return pd.date_range(f"{min(years)}-01-31", f"{max(years)}-12-31", freq="ME")


# ------------------------------------------------------------------------------------ Spain

def electra_table(electra: pd.DataFrame) -> pd.DataFrame:
    """Electra PV rows as a fleet table for wind_fleet.in_operation."""
    pv = fleet_es.electra_pv(electra)
    reg = pv["registry"].map(fleet_es.registry_key)
    inst = np.where(reg != "", pv["community"].fillna("?") + "|R|" + reg, pv["community"].fillna("?") + "|N|" + pv["name_base"])
    pv = pv.assign(**{"Start date": pv["start"], "End date": pv["end"], "Status": "operating",
                      "Capacity (MW)": pv["mw"].fillna(0.0), "inst": inst})
    pv["inst_mw"] = pv.groupby("inst")["Capacity (MW)"].transform("sum")
    return pv


def electra_monthly(pv: pd.DataFrame, months: pd.DatetimeIndex, mask: np.ndarray | None = None) -> pd.DataFrame:
    """MW in operation per community (columns) and month end (index)."""
    mw = pv["Capacity (MW)"].to_numpy(dtype=float) * (np.ones(len(pv), bool) if mask is None else mask)
    comm = pv["community"].fillna("(none)").to_numpy()
    out = {}
    for m in months:
        on = wind_fleet.in_operation(pv, m.year, m.month)
        out[m] = pd.Series(mw * on).groupby(comm).sum()
    return pd.DataFrame(out).T.fillna(0.0)


def ree_excl(ree: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(REE PV without self-consumption per community (columns) and year (index), the national
    numbers behind it)."""
    inc = ree.pivot_table(index="year", columns="region", values="mw_incl_self")
    exc = ree.pivot_table(index="year", columns="region", values="mw_excl_self")
    nat_inc = inc["Spain"]
    nat_exc = exc["Spain"].dropna()
    sc = pd.Series(0.0, index=inc.index)
    for y in nat_exc.index:
        sc[y] = nat_inc[y] - nat_exc[y]
    first = int(nat_exc.index.min())
    for y in inc.index:
        if SC_ZERO_YEAR < y < first:
            sc[y] = sc[first] * (y - SC_ZERO_YEAR) / (first - SC_ZERO_YEAR)
    comm = [c for c in inc.columns if c != "Spain"]
    sc25 = (inc.loc[2025, comm] - exc.loc[2025, comm]).clip(lower=0.0)
    share = sc25 / sc25.sum()
    out = (inc[comm] - np.outer(sc.to_numpy(), share.to_numpy())).clip(lower=0.0)
    out.loc[2025] = exc.loc[2025, comm]
    national = pd.DataFrame({
        "REE REData incl. self-consumption (REE, unchanged)": nat_inc,
        "REE report excl. self-consumption (REE, unchanged)": exc["Spain"],
        f"self-consumption, national ({REE_ESTIMATE})": sc,
        EXCL_SUM: out.sum(axis=1)})
    return out, national


# National sum of the communities without self-consumption: CERFRES estimates for 2015-2024, the sum
# of REE's unchanged community values for 2025.
EXCL_SUM = f"excl. self-consumption, sum of communities (2015-2024 {REE_ESTIMATE}; 2025 REE)"
EXCL_COMMUNITY = f"Excl. self-consumption MW (2015-2024 {REE_ESTIMATE}; 2025 REE)"
ELECTRA_RATIO = "Electra / excl. self-consumption (communities)"


def value_label(year: int) -> str:
    return "REE (unchanged)" if year == max(REE_YEARS) else REE_ESTIMATE


def spain_targets(electra: pd.DataFrame, ree: pd.DataFrame, labels: dict | None = None) -> tuple[pd.DataFrame, dict]:
    """Targets per community and month end. labels: ree_labels(); the 31 December 2025 values are
    REE's (unchanged), every other value a CERFRES estimate from REE figures."""
    labels = labels or ree_labels({"redata": "not given", "report": "not given"})
    pv = electra_table(electra)
    months = month_ends(YEARS_ES)
    e_all = electra_monthly(pv, months)
    e_big = electra_monthly(pv, months, (pv["inst_mw"] >= 1.0).to_numpy())
    rx, national = ree_excl(ree)
    last = pd.Timestamp(f"{max(REE_YEARS)}-12-31")
    rows, scale_rows = [], []
    for c in rx.columns:
        e = e_all[c] if c in e_all.columns else pd.Series(0.0, index=months)
        dec = {y: float(e[pd.Timestamp(f"{y}-12-31")]) for y in REE_YEARS}
        if all(dec[y] > 0 for y in REE_YEARS):
            s_pts = pd.Series({pd.Timestamp(f"{y}-12-31"): rx.loc[y, c] / dec[y] for y in REE_YEARS})
            x = s_pts.index.to_numpy(dtype="datetime64[D]").astype(np.int64)
            s = np.interp(months.to_numpy(dtype="datetime64[D]").astype(np.int64), x, s_pts.to_numpy())
            mw = e.to_numpy() * s
            for m, v in zip(months, mw):
                if m == last:  # Electra x REE / Electra: REE's own value
                    v, src = float(rx.loc[max(REE_YEARS), c]), labels["unchanged"]
                else:
                    src = labels["estimate"] + " x Electra timing"
                rows.append({"Country": "Spain", "Region": c, "Date": m.date().isoformat(), "MW": round(float(v), 3),
                             "Rating": prs.MWAC, "Source": src})
            for y in REE_YEARS:
                scale_rows.append({"Region": c, "Year": y, "Electra MW": dec[y], EXCL_COMMUNITY: rx.loc[y, c],
                                   "Value": value_label(y), "s": rx.loc[y, c] / dec[y], "method": "Electra timing"})
        else:
            for y in REE_YEARS:
                src = labels["unchanged"] if y == max(REE_YEARS) else labels["estimate"] + " (year ends)"
                rows.append({"Country": "Spain", "Region": c, "Date": f"{y}-12-31", "MW": round(float(rx.loc[y, c]), 3),
                             "Rating": prs.MWAC, "Source": src})
                scale_rows.append({"Region": c, "Year": y, "Electra MW": dec[y], EXCL_COMMUNITY: rx.loc[y, c],
                                   "Value": value_label(y), "s": np.nan, "method": "REE year ends (Electra 0 at a year end)"})
    years = pd.DataFrame({
        "Electra PV (all)": [e_all.loc[pd.Timestamp(f"{y}-12-31")].sum() for y in YEARS_ES],
        "Electra PV, installations >= 1 MW": [e_big.loc[pd.Timestamp(f"{y}-12-31")].sum() for y in YEARS_ES],
    }, index=list(YEARS_ES)).join(national, how="left")
    years[ELECTRA_RATIO] = years["Electra PV (all)"] / years[EXCL_SUM]
    borderline = fleet_es.electra_pv_borderline(electra)
    info = {"years": years, "scale": pd.DataFrame(scale_rows), "pv": pv, "e_all": e_all, "e_big": e_big,
            "borderline": borderline, "no_community_mw_2025": float(
                pv.loc[pv["community"].isna() & fleet_es.in_service_on(pv, "2025-12-31"), "Capacity (MW)"].sum())}
    return pd.DataFrame(rows), info


# ------------------------------------------------------------------------------------ Netherlands

NL = "Nederland"
NL_LAST_YEAR = 2025


def cbs_series(cbs: pd.DataFrame, table: str, cls: str, column: str = "kwp") -> pd.DataFrame:
    """MW (kW / 1000) per year (index) and province or 'Nederland' (columns)."""
    a = cbs[(cbs["table"] == table) & (cbs["class"] == cls) & (cbs["year"] <= NL_LAST_YEAR)]
    return a.pivot_table(index="year", columns="province", values=column, aggfunc="first") / 1000.0


def nl_fleet_ratios(pv: pd.DataFrame, statuses: tuple | None = None) -> pd.Series:
    """Per province: raw / MWp-equivalent capacity of the remaining (non-TZ) Dutch rows of the PV
    2025 fleet with coordinates, as pv_regional_scaling weighs them for the 2025 factor.
    statuses: the Dutch PV statuses (default weather_energy_monthly.pv_statuses)."""
    nl = pv[(pv["Country/Area"] == "Netherlands") & ~prs.is_tz(pv)]
    if statuses is None:
        import weather_energy_monthly as wem
        statuses = wem.pv_statuses("Netherlands")
    region = prs.assign_regions(nl, "Netherlands", prs.REGIONAL)
    in25 = wind_fleet.in_pv_fleet_2025(nl, statuses) & prs._has_xy(nl)
    raw = prs.capacity(nl) * in25
    mwp = raw * prs.rating_factor(nl["Capacity Rating"], prs.MWP)
    g = pd.DataFrame({"region": region.to_numpy(), "raw": raw, "mwp": mwp}).groupby("region").sum()
    g = g[g["mwp"] > 0]
    return g["raw"] / g["mwp"]


EARLY_SOURCE = wind_fleet.SOURCE_EUROSTAT   # step 15: the Dutch national totals before CBS's tables


def early_national_totals(official: pd.DataFrame, before_year: int, area: str = "NL",
                          source: str = EARLY_SOURCE) -> pd.Series:
    """MW at the end of each year before before_year: the official PV table's values of one source
    for one area (step 15: Eurostat's Dutch PV 2008-2011), year-end values only."""
    o = official[(official["Area"] == area) & (official["Source"] == source)].copy()
    o["As of"] = pd.to_datetime(o["As of"])
    o = o[(o["As of"].dt.month == 12) & (o["As of"].dt.day == 31) & (o["Year"].astype(int) < before_year)]
    s = pd.to_numeric(o["Total (MW)"], errors="coerce")
    s.index = o["Year"].astype(int)
    return s.dropna().sort_index()


def netherlands_targets(cbs: pd.DataFrame, distributed_mw: float, ratios: pd.Series | None = None,
                        source_note: str = "", early: pd.Series | None = None,
                        early_label: str = EARLY_SOURCE) -> tuple[pd.DataFrame, dict]:
    """Province targets (MWp) at the year ends 2012-2025 (module docstring): the CBS total less
    the model's distributed PV, shared by province over CBS large-scale PV (> 15 kWp, field + roof).
    ratios: nl_fleet_ratios (raw / MWp-eq per province; a province without rows counts 1, as its
    carrier row is rated MWp). early (step 15): national totals (MW, by year) before CBS's first
    year (early_national_totals), with the same sigma and CBS's first-year province shares;
    early_label names their source."""
    ratios = pd.Series(dtype=float) if ratios is None else ratios
    large = cbs_series(cbs, "85005NED", CBS_LARGE)
    total = pd.concat([cbs_series(cbs, "84783NED", CBS_TOTAL)[NL].loc[lambda s: s.index < 2019],
                       cbs_series(cbs, "85005NED", CBS_TOTAL)[NL]]).sort_index()
    first_total = int(total.index.min())
    early = pd.Series(dtype=float) if early is None else early[early.index < first_total].astype(float)
    if len(early) and (np.diff(np.r_[early.to_numpy(), total[first_total]]) < 0).any():
        raise ValueError(f"Netherlands: the early totals fall before CBS's first year: {early.to_dict()}")
    bus = cbs_series(cbs, "84783NED", CBS_BUSINESS)
    provinces = sorted(c for c in large.columns if c != NL)
    first = int(large.index.min())
    weights = {}
    for y in total.index:
        if y >= first:
            weights[y] = large.loc[y, provinces]
        else:
            w = pd.Series({p: (large.loc[first, p] * bus.loc[y, p] / bus.loc[first, p])
                           if (y in bus.index and first in bus.index and bus.loc[first, p] > 0) else 0.0
                           for p in provinces})
            weights[y] = w
    shares = pd.DataFrame(weights).T
    shares = shares.div(shares.sum(axis=1), axis=0)
    for y in early.index:   # step 15: CBS's first-year shares
        shares.loc[int(y)] = shares.loc[first_total]
    shares = shares.sort_index()
    total = pd.concat([early, total]).sort_index()
    s25 = shares.loc[NL_LAST_YEAR]
    r_eff = float(sum(s25[p] * float(ratios.get(p, 1.0)) for p in provinces))
    d_eq = distributed_mw / r_eff if r_eff > 0 else distributed_mw
    sigma = 1.0 - d_eq / float(total[NL_LAST_YEAR])
    if sigma <= 0:
        raise ValueError(f"Netherlands: the distributed PV ({d_eq:.0f} MWp-eq) reaches CBS's total "
                         f"({total[NL_LAST_YEAR]:.0f} MWp): no utility target")
    utility = sigma * total
    src_new = (f"CBS 85005NED total PV x sigma {sigma:.4f} (total less the model's distributed PV), shared by "
               f"province over large-scale PV > 15 kWp (field + roof)")
    src_old = (f"CBS 84783NED total PV x sigma {sigma:.4f} (total less the model's distributed PV), shared by "
               f"province over 85005NED {first} large-scale PV x 84783NED business PV timing")
    src_early = (f"{early_label} total PV x sigma {sigma:.4f} (total less the model's distributed PV), shared by "
                 f"province as CBS {first_total}")
    rows = []
    for y in utility.index:
        src = src_new if y >= first else (src_old if y >= first_total else src_early)
        for p in provinces:
            rows.append({"Country": "Netherlands", "Region": p, "Date": f"{y}-12-31",
                         "MW": round(float(utility[y] * shares.loc[y, p]), 3), "Rating": prs.MWP,
                         "Source": src + source_note})
    def national(cls: str, column: str = "kwp") -> pd.Series:
        t = cbs_series(cbs, "85005NED", cls, column)
        return t[NL] if NL in t.columns else pd.Series(dtype=float)

    classes = {name: national(cls) for cls, name in CBS_CLASSES.items()}
    inverter = {name: national(cls, "kw_inverter") for cls, name in CBS_CLASSES.items()}
    years = pd.DataFrame({"CBS total (MWp)": total, "Utility target (MWp)": utility,
                          "CBS large-scale (MWp)": classes["large (> 15 kWp)"],
                          "Utility target / CBS large-scale": utility / classes["large (> 15 kWp)"]})
    info = {"sigma": sigma, "distributed_mw": distributed_mw, "r_eff": r_eff, "distributed_mwp_eq": d_eq,
            "total_2025": float(total[NL_LAST_YEAR]), "years": years, "shares": shares,
            "classes": pd.DataFrame(classes), "inverter": pd.DataFrame(inverter), "ratios": ratios}
    return pd.DataFrame(rows), info


def _fmt(v, d=0):
    return "" if v is None or not np.isfinite(v) else f"{v:,.{d}f}".replace(",", " ")


def report(info: dict, nl: pd.DataFrame, nl_info: dict, out_dir: Path, dates: dict | None = None) -> str:
    y = info["years"]
    dates = dates or {"redata": "not given", "report": "not given"}
    cols = list(y.columns)
    inc, rep = cols[2], cols[3]  # REData incl., report excl. (ree_excl)
    L = ["# PV regional targets", "", "Written by `scripts/build_pv_targets.py`.", "",
         "## Spain: Electra against REE (MW at 31 December)", "",
         f"Source labels. **REE** (Red Eléctrica; values unchanged): REData per community and national, including "
         f"self-consumption, last update {dates['redata']}; REE's renewables report 2025, without self-consumption, "
         f"national 2021–2025 and per community at 31.12.2025 ({dates['report']}). **{REE_ESTIMATE}**: the values "
         "without self-consumption per community for 2015–2024 (REData less an estimate of self-consumption) and every "
         "target between the year ends; these are not REE data.", "",
         "| Year | Electra PV (all) | Electra ≥ 1 MW installations | REData incl. self-consumption (REE) | Report excl. "
         f"self-consumption (REE) | Excl. self-consumption, communities ({REE_ESTIMATE}; 2025 REE) | Electra / excl. |",
         "|---|---:|---:|---:|---:|---:|---:|"]
    for yr, r in y.iterrows():
        if yr < 2005:
            continue
        L.append(f"| {yr} | {_fmt(r['Electra PV (all)'])} | {_fmt(r['Electra PV, installations >= 1 MW'])} | "
                 f"{_fmt(r.get(inc))} | {_fmt(r.get(rep))} | {_fmt(r.get(EXCL_SUM))} | {_fmt(r[ELECTRA_RATIO], 2)} |")
    L += ["", f"Electra PV rows in service at the end of 2025 without a community: {_fmt(info['no_community_mw_2025'], 1)} MW.",
          "", "### PV rule: borderline rows (all states)", "", "| Case | Rows | MW |", "|---|---:|---:|"]
    for k, v in info["borderline"].items():
        L.append(f"| {k} | {len(v)} | {_fmt(v['mw'].sum(), 1)} |")
    pv = info["pv"]
    L += ["", "By rule (rows, MW, all states): " + "; ".join(
        f"{k} {len(g)} rows, {_fmt(g['Capacity (MW)'].sum())} MW" for k, g in pv.groupby("pv_rule")), "",
          f"### Scale s = excl. self-consumption ({REE_ESTIMATE}; 2025 REE) / Electra per community", ""]
    s = info["scale"].pivot_table(index="Region", columns="Year", values="s")
    L += ["| Community | " + " | ".join(str(c) for c in s.columns) + " |", "|---|" + "---:|" * len(s.columns)]
    for c, r in s.iterrows():
        L.append(f"| {c} | " + " | ".join(_fmt(v, 2) for v in r) + " |")

    # Netherlands
    cl, inv = nl_info["classes"], nl_info["inverter"]
    L += ["", "## Netherlands: CBS total PV less the model's distributed PV, by large-scale PV (MWp, 31 December)", "",
          "CBS StatLine 85005NED and 84783NED (CC BY 4.0). Classes at the end of each year, MWp (inverter MW in "
          "brackets where CBS gives it):", "",
          "| Year | " + " | ".join(cl.columns) + " |", "|---|" + "---:|" * len(cl.columns)]
    for yr, r in cl.iterrows():
        L.append(f"| {yr} | " + " | ".join(
            _fmt(v) + (f" ({_fmt(inv.loc[yr, c])})" if yr in inv.index and np.isfinite(inv.loc[yr, c]) else "")
            for c, v in r.items()) + " |")
    c25, i25 = cl.loc[NL_LAST_YEAR], inv.loc[NL_LAST_YEAR]
    D, deq = nl_info["distributed_mw"], nl_info["distributed_mwp_eq"]
    L += ["", "**Overlap with the model's distributed PV.** The model's Dutch distributed PV is GEM's distributed "
          f"row, {_fmt(D)} MW (rated MWac; GEM's aggregate of PV outside its farm list), added per raw utility MW "
          f"(`select_pv_fleet`): {_fmt(deq)} MWp-equivalent with the remaining Dutch rows' raw / MWp ratio "
          f"r = {nl_info['r_eff']:.3f}. CBS's small PV (≤ 15 kWp) is {_fmt(c25['small (<= 15 kWp)'])} MWp "
          f"({_fmt(i25['small (<= 15 kWp)'])} MW inverter); small + large on roofs is "
          f"{_fmt(c25['small (<= 15 kWp)'] + c25['large, roof'])} MWp "
          f"({_fmt(i25['small (<= 15 kWp)'] + i25['large, roof'])} MW inverter). The distributed row is far above "
          "the small class and close to small + large rooftop PV, so it already holds most large rooftop systems. "
          f"CBS large-scale ({_fmt(c25['large (> 15 kWp)'])} MWp) + the distributed PV ({_fmt(deq)} MWp-eq) = "
          f"{_fmt(c25['large (> 15 kWp)'] + deq)} MWp, against CBS's total of {_fmt(nl_info['total_2025'])} MWp: "
          f"{_fmt(c25['large (> 15 kWp)'] + deq - nl_info['total_2025'])} MWp would be counted twice.", "",
          f"**Split used.** Utility = CBS total × σ, σ = 1 − {_fmt(deq)} / {_fmt(nl_info['total_2025'])} = "
          f"{nl_info['sigma']:.4f}, so that utility + distributed as modelled equals CBS's total at every year end; "
          "shared by province over CBS large-scale PV (> 15 kWp, field + roof; before 2019 the 2019 shares moved "
          "with business PV).", "",
          "| Year | CBS total (MWp) | Utility target (MWp) | CBS large-scale (MWp) | Utility / large-scale |",
          "|---|---:|---:|---:|---:|"]
    for yr, r in nl_info["years"].iterrows():
        L.append(f"| {yr} | {_fmt(r['CBS total (MWp)'])} | {_fmt(r['Utility target (MWp)'])} | "
                 f"{_fmt(r['CBS large-scale (MWp)'])} | {_fmt(r['Utility target / CBS large-scale'], 2)} |")
    L += ["", "Raw / MWp-equivalent capacity of the remaining Dutch rows (2025 fleet) per province: " + "; ".join(
        f"{p} {v:.3f}" for p, v in nl_info["ratios"].items()) + ".", "", "Targets per province (MWp):", ""]
    p = nl.pivot_table(index="Region", columns=pd.to_datetime(nl["Date"]).dt.year, values="MW")
    L += ["| Province | " + " | ".join(str(c) for c in p.columns) + " |", "|---|" + "---:|" * len(p.columns)]
    for c, r in p.iterrows():
        L.append(f"| {c} | " + " | ".join(_fmt(v) for v in r) + " |")
    L.append(f"| total | " + " | ".join(_fmt(v) for v in p.sum()) + " |")
    text = "\n".join(L) + "\n"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "pv_targets.md").write_text(text, encoding="utf-8")
    info["years"].to_csv(out_dir / "pv_targets_es_years.csv")
    info["scale"].to_csv(out_dir / "pv_targets_es_scale.csv", index=False)
    nl_info["years"].to_csv(out_dir / "pv_targets_nl_years.csv")
    return text


IT_SOURCE = "Energy-Charts"


def italy_targets(official: pd.DataFrame) -> pd.DataFrame:
    """Italy's utility PV (step 6): one national region, the year-end values of Energy-Charts' PV
    for Italy (data/official_pv_capacity.csv), which follow plants of 1 MW and more (about GSE's
    > 1 MW class; fetch_official_capacity.ITALY_PV_PARTIAL). MWac where the row says "Solar AC",
    else MWp/dc. CC BY 4.0. Rows marked "not used in QA" are skipped."""
    t = official[(official["Area"] == "IT") & (official["Source"] == IT_SOURCE)].copy()
    t = t[~t["Note"].astype(str).str.startswith(wind_fleet.NOT_FOR_QA)]
    t["_date"] = pd.to_datetime(t["As of"]).map(wind_fleet.fleet_date)
    t = t[(t["_date"].dt.month == 12) & (t["_date"].dt.day == 31)].sort_values("_date")
    rating = np.where(t["Note"].astype(str).str.startswith("Solar AC"), prs.MWAC, prs.MWP)
    return pd.DataFrame({
        "Country": "Italy", "Region": "Italy", "Date": t["_date"].dt.strftime("%Y-%m-%d").to_numpy(),
        "MW": t["Total (MW)"].astype(float).to_numpy(), "Rating": rating,
        "Source": ("Energy-Charts installed power, Italy, solar (plants of about 1 MW and more; CC BY 4.0), "
                   "year-end; national (no open regional series of large plants)")})


def main(argv: list[str] | None = None) -> None:
    import weather_energy_monthly as wem

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--report-dir", type=Path, default=None)
    args = parser.parse_args(argv)
    e_dir = latest("ES", "electra", "derived/DERIVED.json")
    r_dir = latest("ES", "ree_redata", "derived/ree_pv.csv")
    c_dir = latest("NL", "cbs", "derived/cbs_pv_province.csv")
    electra = pd.read_parquet(e_dir / "derived" / "electra_phases.parquet")
    dates = ree_dates(r_dir)
    es, info = spain_targets(electra, pd.read_csv(r_dir / "derived" / "ree_pv.csv"), ree_labels(dates))
    # Spanish estimates use Electra's timing; REE's own values need no Electra note.
    estimate = ~es["Source"].str.startswith("REE ")
    es.loc[estimate, "Source"] = es.loc[estimate, "Source"] + f" (Electra {e_dir.name}, REE snapshot {r_dir.name})"
    es.loc[~estimate, "Source"] = es.loc[~estimate, "Source"] + f" (REE snapshot {r_dir.name})"
    # Only the Dutch rows matter here: load the Netherlands' own PV source (GEM unless configured),
    # not the other countries' registers (MaStR takes most of the loading time).
    nl_sources = {k: v for k, v in config.PV_FLEET_SOURCES.items() if k == "Netherlands"}
    distributed = wem.distributed_2025_mw(wem.load_distributed_pv_tracker(sources=nl_sources, verbose=False),
                                          "Netherlands")
    ratios = nl_fleet_ratios(wem.load_pv_tracker(sources=nl_sources, verbose=False, drop_tz=False))
    official_pv = official_tables.read_pv()
    cbs = pd.read_csv(c_dir / "derived" / "cbs_pv_province.csv")
    early = early_national_totals(official_pv, int(cbs["year"].min()))
    nl, nl_info = netherlands_targets(cbs, distributed, ratios,
                                      source_note=f" (CBS {c_dir.name}; distributed PV {distributed:.0f} MW, GEM)",
                                      early=early)
    it = italy_targets(official_pv)
    out = pd.concat([es, nl, it], ignore_index=True)[prs.TARGET_COLUMNS]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(args.out, index=False, lineterminator="\n")
    print(f"Wrote {len(out)} rows to {args.out}")
    print(f"REE update dates: REData {dates['redata']}; report {dates['report']}")
    print(f"Netherlands: distributed {distributed:.1f} MW, r {nl_info['r_eff']:.4f}, sigma {nl_info['sigma']:.4f}")
    if args.report_dir is not None:
        print(report(info, nl, nl_info, args.report_dir, dates))


if __name__ == "__main__":
    main()
