#!/usr/bin/env python3
"""Regional PV totals for the TZ-row replacement (pv_regional_scaling.py): REE (Spain) and CBS
(Netherlands), into fleet_registers/<cc>/<source>/<YYYY-MM-DD>/ with a MANIFEST.json
(scripts/fetch_util.py), plus derived tables.

Spain, Red Eléctrica (REE)
--------------------------
- REData API, widget generacion/potencia-instalada-generacion (the old potencia-instalada widget
  answers 404), installed capacity per technology at 31 December, per autonomous community
  (geo_limit=ccaa) and national, 2015-2025 (the API gives nothing earlier and at most 5 years per
  request). Its "Solar fotovoltaica" **includes self-consumption** (2025: 50 561 MW national).
- The 2025 renewables report page (sistemaelectrico-ree.es, solar PV installed capacity): PV per
  community at 31.12.2025 and national 2021-2025, **without self-consumption** (2025: 41 561 MW).
- REE's legal notice (ree.es/es/aviso-legal): users may publish the data in academic material if
  REE is named as the source, the data are not distorted and the date of the last update is given.

    ES/ree_redata/<date>/   redata_ccaa_<id>_<y0>_<y1>.json, redata_national_<y0>_<y1>.json,
                            renovables_2025_solar_fv.html, aviso_legal.html, derived/ree_pv.csv

derived/ree_pv.csv: community, year, MW incl. self-consumption (REData), MW excl. self-consumption
(report; 2025 only per community), source.

Netherlands, CBS StatLine (CC BY 4.0)
-------------------------------------
- 85005NED "Zonnestroom; vermogen en vermogensklasse, bedrijven en woningen, regio", 2019-2025
  (and 2026 to Q2): panel kWp per province and class; the class "Paneelvermogen: groot op veld"
  (> 15 kWp, on the ground or on water) is the utility part.
- 84783NED "Zonnestroom; vermogen bedrijven en woningen, regio (indeling 2019)", 2012-2019: panel kW
  per province, businesses (A-U) and dwellings.

    NL/cbs/<date>/  85005NED_typed.json, 85005NED_info.json, 84783NED_typed.json, 84783NED_info.json,
                    derived/cbs_pv_province.csv

    python scripts/fetch_pv_regional.py [--date YYYY-MM-DD] [--skip-ree] [--skip-cbs]
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fetch_util

REDATA = ("https://apidatos.ree.es/es/datos/generacion/potencia-instalada-generacion"
          "?start_date={y0}-01-01T00:00&end_date={y1}-12-31T23:59&time_trunc=year{geo}")
REE_REPORT = ("https://www.sistemaelectrico-ree.es/es/informe-de-energias-renovables/sol/potencia-instalada/"
              "solar-fotovoltaica-solpotencia")
REE_LEGAL = "https://www.ree.es/es/aviso-legal"
REE_LICENCE = ("REE terms of use (Aviso legal, section 5): data may be published in academic material "
               "provided Red Eléctrica is named as the source, the data are not altered or distorted, and "
               "the date of the last update is stated; no logos")
REE_FIRST_YEAR = 2015  # REData gives no capacity before 2015
REE_CHUNKS = ((2015, 2019), (2020, 2024), (2025, 2025))
# REData community IDs, as the 2025 report page lists them (comunidadValor40). Islands, Ceuta and
# Melilla have other IDs in the API documentation; both are tried.
REE_CCAA = {
    "Andalucía": (4,), "Aragón": (5,), "Principado de Asturias": (11,), "Baleares": (18, 8743),
    "Canarias": (19, 8742), "Cantabria": (6,), "Castilla-La Mancha": (7,), "Castilla y León": (8,),
    "Cataluña": (9,), "Ceuta": (12, 8744), "Comunidad Valenciana": (15,), "Extremadura": (16,),
    "Galicia": (17,), "Comunidad de Madrid": (13,), "Melilla": (8746, 8745), "Región de Murcia": (21,),
    "Navarra": (14,), "País Vasco": (10,), "La Rioja": (20,),
}
REE_REPORT_NAMES = {  # the report page's names -> fleet_es community names
    "Andalucía": "Andalucía", "Aragón": "Aragón", "Asturias": "Principado de Asturias", "Baleares": "Baleares",
    "Canarias": "Canarias", "Cantabria": "Cantabria", "Castilla La Mancha": "Castilla-La Mancha",
    "Castilla y León": "Castilla y León", "Cataluña": "Cataluña", "Ceuta": "Ceuta",
    "Comunidad Valenciana": "Comunidad Valenciana", "Extremadura": "Extremadura", "Galicia": "Galicia",
    "Madrid": "Comunidad de Madrid", "Melilla": "Melilla", "Murcia": "Región de Murcia", "Navarra": "Navarra",
    "País Vasco": "País Vasco", "La Rioja": "La Rioja",
}
PV_TYPE = "Solar fotovoltaica"

CBS_LICENCE = "CC BY 4.0"
CBS_LICENCE_URL = "https://www.cbs.nl/nl-nl/over-ons/website/copyright"
CBS_ODATA = "https://opendata.cbs.nl/ODataApi/odata/{table}/{part}?$format=json{filt}"
CBS_PROVINCES = {
    "PV20": "Groningen", "PV21": "Fryslân", "PV22": "Drenthe", "PV23": "Overijssel", "PV24": "Flevoland",
    "PV25": "Gelderland", "PV26": "Utrecht", "PV27": "Noord-Holland", "PV28": "Zuid-Holland", "PV29": "Zeeland",
    "PV30": "Noord-Brabant", "PV31": "Limburg", "NL01": "Nederland",
}
CBS_FIELD = "A050178"  # Paneelvermogen: groot op veld


# ------------------------------------------------------------------------------------------ REE

def _redata_values(path: Path) -> dict[int, float]:
    """{year: MW} of Solar fotovoltaica in one REData answer ({} if the answer has none)."""
    d = json.loads(path.read_text(encoding="utf-8"))
    for inc in d.get("included", []):
        if inc.get("type") == PV_TYPE:
            return {int(v["datetime"][:4]): float(v["value"]) for v in inc["attributes"]["values"]}
    return {}


def fetch_ree(date: str | None) -> Path:
    d = fetch_util.snapshot_dir("ES", "ree_redata", date)
    note = "REData potencia-instalada-generacion; Solar fotovoltaica includes self-consumption"
    for y0, y1 in REE_CHUNKS:
        fetch_util.fetch(REDATA.format(y0=y0, y1=y1, geo=""), d, f"redata_national_{y0}_{y1}.json",
                         REE_LICENCE, REE_LEGAL, note)
        for name, ids in REE_CCAA.items():
            for gid in ids:
                fn = f"redata_ccaa_{gid}_{y0}_{y1}.json"
                try:
                    path, _, new = fetch_util.fetch(REDATA.format(y0=y0, y1=y1, geo=f"&geo_limit=ccaa&geo_ids={gid}"), d, fn,
                                                    REE_LICENCE, REE_LEGAL, f"{note}; {name}")
                except Exception as exc:  # an ID the API does not know answers 4xx
                    print(f"  REData {name} id {gid} {y0}-{y1}: {exc}", flush=True)
                    continue
                if new:
                    time.sleep(1.0)
                if _redata_values(path):
                    break
    fetch_util.fetch(REE_REPORT, d, "renovables_2025_solar_fv.html", REE_LICENCE, REE_LEGAL,
                     "REE, Informe de energías renovables 2025, solar PV installed capacity page: per community at "
                     "31.12.2025 and national 2021-2025, without self-consumption (embedded chart data)")
    fetch_util.fetch(REE_LEGAL, d, "aviso_legal.html", REE_LICENCE, REE_LEGAL, "REE legal notice (terms of reuse)")
    return d


def parse_ree_report(path: Path) -> tuple[dict[str, float], dict[int, float]]:
    """({community: MW at 31.12.2025}, {year: national MW}) from the report page, both without
    self-consumption."""
    t = path.read_text(encoding="utf-8", errors="replace")
    m = re.search(r'"comunidadValor40":(\[\[.*?\]\])', t)
    if not m:
        raise ValueError(f"{path}: no comunidadValor40")
    comm = {REE_REPORT_NAMES[html.unescape(n)]: float(v) for v, _, n in json.loads(m.group(1))}
    m2 = re.search(r'"GraficoPotenciaInstaladaSolarFotovoltaica":\{"nacional":\{.*?"Acumulado":(\[[^\]]*\])', t)
    m3 = re.search(r'"GraficoPotenciaInstaladaSolarFotovoltaica_categories":(\[[^\]]*\])', t)
    if not (m2 and m3):
        raise ValueError(f"{path}: no national series")
    national = {int(y): float(v) for y, v in zip(json.loads(m3.group(1)), json.loads(m2.group(1)))}
    return comm, national


def derive_ree(d: Path) -> pd.DataFrame:
    rows = []
    for name, ids in [("Spain", None)] + list(REE_CCAA.items()):
        for y0, y1 in REE_CHUNKS:
            vals = {}
            if ids is None:
                vals = _redata_values(d / f"redata_national_{y0}_{y1}.json")
            else:
                for gid in ids:
                    p = d / f"redata_ccaa_{gid}_{y0}_{y1}.json"
                    if p.is_file():
                        vals = _redata_values(p)
                        if vals:
                            break
            for y, v in vals.items():
                rows.append({"region": name, "year": y, "mw_incl_self": v})
    out = pd.DataFrame(rows)
    comm, national = parse_ree_report(d / "renovables_2025_solar_fv.html")
    excl = [{"region": c, "year": 2025, "mw_excl_self": v} for c, v in comm.items()]
    excl += [{"region": "Spain", "year": y, "mw_excl_self": v} for y, v in national.items()]
    out = out.merge(pd.DataFrame(excl), on=["region", "year"], how="outer").sort_values(["region", "year"])
    out["source"] = "REE REData (incl. self-consumption); REE renewables report 2025 (excl. self-consumption)"
    (d / "derived").mkdir(exist_ok=True)
    out.to_csv(d / "derived" / "ree_pv.csv", index=False)
    return out


# ------------------------------------------------------------------------------------------ CBS

def fetch_cbs(date: str | None) -> Path:
    d = fetch_util.snapshot_dir("NL", "cbs", date)
    regio = "%20or%20".join(f"RegioS%20eq%20%27{k:<6}%27".replace(" ", "%20") for k in CBS_PROVINCES)
    for table, note in (("85005NED", "Zonnestroom; vermogen en vermogensklasse, bedrijven en woningen, regio"),
                        ("84783NED", "Zonnestroom; vermogen bedrijven en woningen, regio (indeling 2019)")):
        fetch_util.fetch(CBS_ODATA.format(table=table, part="TypedDataSet", filt=f"&$filter={regio}"), d,
                         f"{table}_typed.json", CBS_LICENCE, CBS_LICENCE_URL, f"{note}; provinces and the Netherlands")
        fetch_util.fetch(CBS_ODATA.format(table=table, part="TableInfos", filt=""), d, f"{table}_info.json",
                         CBS_LICENCE, CBS_LICENCE_URL, f"{note}; table description")
        for dim in ("SectorEnVermogensklasse", "BedrijfstakkenWoningen"):
            if (table, dim) in (("85005NED", "SectorEnVermogensklasse"), ("84783NED", "BedrijfstakkenWoningen")):
                fetch_util.fetch(CBS_ODATA.format(table=table, part=dim, filt=""), d, f"{table}_{dim}.json",
                                 CBS_LICENCE, CBS_LICENCE_URL, f"{note}; dimension {dim}")
    fetch_util.fetch(CBS_LICENCE_URL, d, "cbs_copyright.html", CBS_LICENCE, CBS_LICENCE_URL, "CBS copyright page")
    return d


def derive_cbs(d: Path) -> pd.DataFrame:
    rows = []
    v = json.loads((d / "85005NED_typed.json").read_text(encoding="utf-8"))["value"]
    for x in v:
        per = x["Perioden"]
        if not per.endswith("JJ00"):
            continue
        rows.append({"table": "85005NED", "province": CBS_PROVINCES[x["RegioS"].strip()], "year": int(per[:4]),
                     "class": x["SectorEnVermogensklasse"].strip(), "kwp": x["OpgesteldVermogenVanZonnepanelen_2"],
                     "kw_inverter": x["OpgesteldVermogenOmvormers_3"]})
    v = json.loads((d / "84783NED_typed.json").read_text(encoding="utf-8"))["value"]
    for x in v:
        per = x["Perioden"]
        if not per.endswith("JJ00"):
            continue
        rows.append({"table": "84783NED", "province": CBS_PROVINCES[x["RegioS"].strip()], "year": int(per[:4]),
                     "class": x["BedrijfstakkenWoningen"].strip(), "kwp": x["OpgesteldVermogenVanZonnepanelen_2"],
                     "kw_inverter": None})
    out = pd.DataFrame(rows).sort_values(["table", "province", "class", "year"])
    (d / "derived").mkdir(exist_ok=True)
    out.to_csv(d / "derived" / "cbs_pv_province.csv", index=False)
    return out


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--date", default=None, help="snapshot date (default today)")
    parser.add_argument("--skip-ree", action="store_true")
    parser.add_argument("--skip-cbs", action="store_true")
    args = parser.parse_args(argv)
    if not args.skip_ree:
        d = fetch_ree(args.date)
        t = derive_ree(d)
        print(t.pivot_table(index="region", columns="year", values="mw_incl_self").round(0).to_string())
        print(t.dropna(subset=["mw_excl_self"]).to_string())
    if not args.skip_cbs:
        d = fetch_cbs(args.date)
        t = derive_cbs(d)
        print(t[t["class"].isin([CBS_FIELD, "E007161", "T001081"])].pivot_table(
            index=["province", "class"], columns="year", values="kwp").round(-3).to_string())


if __name__ == "__main__":
    main()
