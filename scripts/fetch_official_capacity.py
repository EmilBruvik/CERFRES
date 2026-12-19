#!/usr/bin/env python3
"""Fetch official installed wind and PV capacity and build the official capacity tables.

Two tables per kind (step 9): the FULL tables, every row, written outside git to
<config.OFFICIAL_CAPACITY_FULL_DIR>/<date>/official_{wind,pv}_capacity_full.csv (a new dated folder,
never overwritten; the pipeline and the QA read them through official_tables.py), and the FILTERED
tables, only the rows with Redistributable = yes, written to data/official_{wind,pv}_capacity.csv in
the repository and published with the release.

Sources (docs/fleet_sources.md):

- Energy-Charts API (Fraunhofer ISE, CC BY 4.0): /installed_power?country=xx&time_step=yearly.
  Values in GW; per the API documentation each year labels the installed power at the END of that
  year. The current year holds the latest value so far and is not used. Raw JSON is saved under
  <FLEET_REGISTER_DIR>/official_capacity/energy_charts/<date>/.
- ENTSO-E Power Statistics, "Net Generating Capacity" CSV per year (2019-2025 exist under the same
  URL pattern; 2015-2018 return 404), read as 1 January of the labelled year; 2010-2018 from the
  two xlsx archives (ENTSOE_ARCHIVES), read as 31 December. Saved under
  official_capacity/entsoe_ngc/<date>/.
- National end-2025 figures entered by hand (NATIONAL_WIND below), with their source and URL;
  for SE, DK, UK and LT the yearly series is parsed from the downloaded file (CHECKED_SERIES).
- Eurostat nrg_inf_epcrw (CC BY 4.0), Romania only (EUROSTAT_COUNTRIES): year-end wind and PV,
  ranked last (wind_fleet.SOURCE_RANK); saved under official_capacity/eurostat/<date>/. PV (RA420)
  also for every other modelled country Eurostat covers (EUROSTAT_PV_COUNTRIES, step 5b), from the
  snapshot official_capacity/eurostat/<EUROSTAT_PV_DATE>/ (--only eurostat_pv to fetch it).
- Zones: Norway from NVE's plant list (config.NVE_WIND_PLANTS_CSV); Sweden per elområde from
  Energimyndigheten's PxWeb table EN0105_2 (SE_TABLES), saved under SE/energimyndigheten/<date>/.
- ENTSO-E Transparency Platform API, installed capacity per production type (A68/A33), per bidding
  zone (ENTSOE_ZONES), 2015-2026, as of 1 January: wind onshore (B19), offshore (B18) and solar
  (B16), Source "ENTSO-E Transparency, A68", Area = the zone (step 5c). Ranked last
  (wind_fleet.SOURCE_RANK), so it never replaces a country value of another source. Raw XML under
  official_capacity/entsoe_api/<date>/; the token comes from ENTSOE_API_TOKEN and is never
  written (fetch_util removes securityToken from the MANIFEST).

Every row has Redistributable = yes or no (step 6c): "no" for sources whose terms forbid
redistribution (NOT_REDISTRIBUTABLE: Terna, ENTSO-E NGC, MAVIR, SEAI). Only the full tables, outside
git, hold those rows; their values never go into a file in git (scripts/check_withheld.py). The
hand-entered MAVIR and SEAI figures are read from config.OFFICIAL_WITHHELD_INPUTS_CSV (outside git).

    python scripts/fetch_official_capacity.py            # fetch what is missing, then build
    python scripts/fetch_official_capacity.py --no-fetch --date 2026-12-05   # build from the snapshots
    python scripts/fetch_official_capacity.py --no-fetch --date 2026-12-05 --tables-date 2026-12-19
    python scripts/fetch_official_capacity.py --fetch-only
    python scripts/fetch_official_capacity.py --fetch-only --only entsoe_api --entsoe-api-date 2026-12-06

Energy-Charts allows about 2 requests a minute: the script sleeps 35 s between calls and honours
Retry-After on HTTP 429.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import fetch_util
import wind_fleet

# Tracker country name -> area code used by the pipeline (countries_codes in weather_energy_monthly)
# and Energy-Charts country code (None: not offered).
COUNTRIES: dict[str, tuple[str, str | None]] = {
    "Albania": ("AL", None),
    "Austria": ("AT", "at"),
    "Belgium": ("BE", "be"),
    "Bosnia and Herzegovina": ("BA", "ba"),
    "Bulgaria": ("BG", "bg"),
    "Croatia": ("HR", "hr"),
    "Cyprus": ("CY", "cy"),
    "Czech Republic": ("CZ", "cz"),
    "Denmark": ("DK", "dk"),
    "Estonia": ("EE", "ee"),
    "Finland": ("FI", "fi"),
    "France": ("FR", "fr"),
    "Germany": ("DE", "de"),
    "Greece": ("GR", "gr"),
    "Hungary": ("HU", "hu"),
    "Ireland": ("IE", "ie"),
    "Italy": ("IT", "it"),
    "Kosovo": ("XK", "xk"),
    "Latvia": ("LV", "lv"),
    "Lithuania": ("LT", "lt"),
    "Luxembourg": ("LU", "lu"),
    "Moldova": ("MD", "md"),
    "Montenegro": ("ME", "me"),
    "Netherlands": ("NL", "nl"),
    "North Macedonia": ("MK", "mk"),
    "Norway": ("NO", "no"),
    "Poland": ("PL", "pl"),
    "Portugal": ("PT", "pt"),
    "Romania": ("RO", "ro"),
    "Serbia": ("RS", "rs"),
    "Slovakia": ("SK", "sk"),
    "Slovenia": ("SI", "si"),
    "Spain": ("ES", "es"),
    "Sweden": ("SE", "se"),
    "Switzerland": ("CH", "ch"),
    "Ukraine": ("UA", "ua"),
    "United Kingdom": ("UK", "uk"),
    "Åland Islands": ("ÅL", None),
}

COLUMNS = [
    "Country", "Area", "Year", "As of", "Onshore (MW)", "Offshore (MW)", "Total (MW)", "AC/DC",
    "Source", "URL", "Retrieved", "Licence", "Redistributable", "Note",
]
# "AC/DC" (step 7): the PV value's basis as the source states it for that year, "AC" (inverter) or
# "DC" (module, MWp); empty where the source does not state it, and for wind. Read per year by
# pv_distributed where a country's config.PV_DISTRIBUTED_SERIES asks for it ("per_year_basis").
BASIS_COL = "AC/DC"
AC, DC = "AC", "DC"
# "Redistributable" (step 6c, Emil's decision of 2026-12-06): "yes" or "no" per row. Step 9 (Emil,
# 2026-12-07): only the "yes" rows go into git (data/, the filtered tables, also published with the
# release); the full tables, for the pipeline (targets, residual, QA), are kept outside git
# (write_tables). A source is "no" when its terms forbid redistribution (NOT_REDISTRIBUTABLE).
REDISTRIBUTABLE_COL = "Redistributable"
YES, NO = "yes", "no"

OFFICIAL_GROUP = "official_capacity"

EC_SOURCE = "Energy-Charts"
EC_DIR = "energy_charts"
EC_URL = "https://api.energy-charts.info/installed_power?country={code}&time_step=yearly"
EC_LICENCE = "CC BY 4.0"
EC_LICENCE_URL = "https://api.energy-charts.info/ (API description, section Data License)"
EC_SLEEP_S = 35.0
LAST_YEAR = 2025

ENTSOE_SOURCE = "ENTSO-E NGC"
ENTSOE_DIR = "entsoe_ngc"
ENTSOE_URL = (
    "https://eepublicdownloads.blob.core.windows.net/public-cdn-container/clean-documents/"
    "Publications/Statistics/{year}/net_generation_capacity_{year}.csv"
)
ENTSOE_YEARS = range(2015, 2026)  # 2015-2018 are tried and return 404 (2026-12-05)
ENTSOE_LICENCE_URL = "https://www.entsoe.eu/about/legal-and-regulatory/disclaimer"
# No licence on the files or on the Power Statistics page; the website's terms (Disclaimer, read
# 2026-12-06) allow download "only for non-commercial, personal use" and forbid to "distribute ...
# reproduce, publish" content without ENTSO-E's written permission. Used in the QA only; not
# redistributed (step 6c).
ENTSOE_LICENCE = ("ENTSO-E website terms (Disclaimer, " + ENTSOE_LICENCE_URL + "): download for non-commercial, "
                  "personal use only; distribution or reproduction needs ENTSO-E's written permission; used in the "
                  "QA only, not redistributed")
# Older years are only in two xlsx archives linked from https://www.entsoe.eu/data/power-stats/.
ENTSOE_ARCHIVES = {
    "NGC_data-2015-2018.xlsx": "https://www.entsoe.eu/publications/data/power-stats//NGC_data-2015-2018.xlsx",
    "NGC_2010-2015.xlsx": "https://www.entsoe.eu/publications/data/power-stats//NGC_2010-2015.xlsx",
}

# Energimyndigheten PxWeb tables (Sweden): installed MW per elområde (EN0105_2) and on/offshore
# (EN0105_5), year-end. The host's certificate chain fails in Python's store, so these are
# fetched with the system curl (fetch_util, use_curl).
SE_PX = ("https://pxexternal.energimyndigheten.se/api/v1/sv/Energimyndighetens_statistikdatabas/"
         "Officiell_energistatistik/Vindkraftsstatistik/{table}.px")
SE_TABLES = ("EN0105_1", "EN0105_2", "EN0105_5")
SE_LICENCE = "not stated in the API (Energimyndigheten statistics database)"

# National files fetched to check the hand-entered figures: (group, source dir, file, url, licence).
NATIONAL_FILES = [
    ("DK", "ens_energistatistik", "energistatistik_2025.xlsx", "https://ens.dk/media/8798/download", "not stated"),
    ("UK", "desnz_et61", "ET_6.1_SEP_26.xlsx",
     "https://assets.publishing.service.gov.uk/media/6aba724dfceb6fb3a65012d2/ET_6.1_SEP_26.xlsx",
     "OGL v3.0 (GOV.UK statistics)"),
    ("LT", "litgrid", "Irengtosios-galios-nuo-2015.xlsx",
     "https://www.litgrid.eu/wp-content/uploads/2026/10/Irengtosios-galios-nuo-2015.xlsx", "not stated"),
    ("PT", "dgeg", "dgeg-arr-q-2025-12.xlsx", "https://www.dgeg.gov.pt/media/ccqjawsm/dgeg-arr-q-2025-12.xlsx",
     "not stated"),
    ("RO", "transelectrica", "TEL_2026-02-26_Pachet-raportare-T4-prelim-2025-ENG.pdf",
     "https://m.bvb.ro/infocont/infocont26/TEL_20260226164007_Pachet-raportare-T4-prelim-2025-ENG.pdf", "not stated"),
    ("IT", "terna", "03_IMPIANTI_DI_GENERAZIONE_2025.pdf",
     "https://download.terna.it/terna/03_IMPIANTI%20DI%20GENERAZIONE_new_8def475d1d0fd18.pdf", "not stated"),
    ("FI", "renewables_finland", "wind-power-stats-fin-2025.pdf",
     "https://suomenuusiutuvat.fi/media/wind-power-stats-fin-2025.pdf", "not stated"),
    ("ES", "ree", "potencia-instalada-viento.html",
     "https://www.sistemaelectrico-ree.es/es/informe-de-energias-renovables/viento/potencia-instalada-viento",
     "not stated"),
    ("FR", "sdes", "tableau-de-bord-eolien-quatrieme-trimestre-2025.html",
     "https://www.statistiques.developpement-durable.gouv.fr/tableau-de-bord-eolien-quatrieme-trimestre-2025",
     "Licence Ouverte / Etalab 2.0 (SDES publications)"),
]

# Eurostat "Renewables and wastes' electricity production capacities" (nrg_inf_epcrw), JSON-stat
# 2.0 from the dissemination API, net maximum capacity (CAP_NET_ELC), year-end, CC BY 4.0. Used
# only where the other sources have no value (wind_fleet.SOURCE_RANK): for Romania, the years
# before ENTSO-E (2008-2009) and the onshore wind values to compare with ENTSO-E's archive.
# Eurostat gives 0 where data are missing (Romania: wind 2023; PV 2005-2019 and 2023), so every
# zero total is kept out of the QA (NOT_FOR_QA).
EUROSTAT_SOURCE = wind_fleet.SOURCE_EUROSTAT
EUROSTAT_DIR = "eurostat"
EUROSTAT_COUNTRIES = {"Romania": "RO"}
# PV only (RA420), every other modelled country Eurostat covers (step 5b: the official-residual
# distributed PV; docs/fleet_sources.md, "Distributed PV"). Wind stays Romania only. Eurostat's geo
# code differs from the pipeline's for Greece (EL). Fetched into its own snapshot (EUROSTAT_PV_DATE,
# --eurostat-pv-date); Romania stays in EUROSTAT_COUNTRIES' snapshot. Eurostat ranks last among the
# official sources (pv_distributed.SOURCE_RANK), so these rows fill gaps unless a country's
# PV_DISTRIBUTED_SERIES names Eurostat.
EUROSTAT_PV_COUNTRIES = {
    "Albania": "AL", "Austria": "AT", "Belgium": "BE", "Bosnia and Herzegovina": "BA", "Bulgaria": "BG",
    "Croatia": "HR", "Cyprus": "CY", "Czech Republic": "CZ", "Denmark": "DK", "Estonia": "EE", "Finland": "FI",
    "France": "FR", "Germany": "DE", "Greece": "EL", "Hungary": "HU", "Ireland": "IE", "Italy": "IT",
    "Kosovo": "XK", "Latvia": "LV", "Lithuania": "LT", "Luxembourg": "LU", "Moldova": "MD", "Montenegro": "ME",
    "Netherlands": "NL", "North Macedonia": "MK", "Norway": "NO", "Poland": "PL", "Portugal": "PT",
    "Serbia": "RS", "Slovakia": "SK", "Slovenia": "SI", "Spain": "ES", "Sweden": "SE", "Ukraine": "UA",
    "United Kingdom": "UK",
}
EUROSTAT_PV_URL = ("https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/nrg_inf_epcrw"
                   "?format=JSON&lang=EN&geo={geo}&siec=RA420")
EUROSTAT_PV_DATE = "2026-12-06"
EUROSTAT_URL = ("https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/nrg_inf_epcrw"
                "?format=JSON&lang=EN&geo={geo}&siec=RA300&siec=RA310&siec=RA320&siec=RA420")
EUROSTAT_LICENCE = "CC BY 4.0 (Eurostat copyright notice)"
EUROSTAT_LICENCE_URL = "https://ec.europa.eu/eurostat/about-us/policies/copyright"
EUROSTAT_FIRST_YEAR = 2008
# Wind (RA300 total, RA310 onshore, RA320 offshore) of every other modelled country Eurostat covers
# (step 7): a full open (CC BY 4.0) year-end series 2000-2024 that includes all plant sizes, for the
# wind regional scaling's targets of the countries without a usable national series (Ireland, whose
# Energy-Charts and ENTSO-E values cover transmission-connected wind only; the Netherlands, where
# Eurostat's values are CBS's) and the years before Energy-Charts. Romania and Italy keep their own
# Eurostat snapshots (EUROSTAT_COUNTRIES, EUROSTAT_IT_FILE). Fetched into its own snapshot folder
# (official_capacity/eurostat_wind/<EUROSTAT_WIND_DATE>/). Ranked last among the official sources.
EUROSTAT_WIND_DIR = "eurostat_wind"
EUROSTAT_WIND_DATE = "2026-12-06"
EUROSTAT_WIND_FIRST_YEAR = 2000
EUROSTAT_WIND_URL = ("https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/nrg_inf_epcrw"
                     "?format=JSON&lang=EN&geo={geo}&siec=RA300&siec=RA310&siec=RA320")
EUROSTAT_WIND_COUNTRIES = {c: g for c, g in EUROSTAT_PV_COUNTRIES.items() if c not in ("Italy", "Romania")}

# AGEE-Stat (UBA): "Zeitreihen zur Entwicklung der erneuerbaren Energien in Deutschland", Table 4
# (installed capacity, year-end), for Germany's onshore wind before Energy-Charts' first year
# (2002). Its 2002 value (11 976 MW) equals Energy-Charts'. The file states no licence of its own;
# UBA's terms of use (Datenschutz, Haftung und Urheberrecht, C.) allow data use under § 12a EGovG
# for any purpose, with "Umweltbundesamt" in the source credit and changes marked; UBA's own texts
# and graphics are CC BY-NC-ND 4.0, which does not cover the data. Used for the German synthetic
# history (synthetic_history.py, fleet_mastr.history) and the totals QA.
AGEE_GROUP, AGEE_DIR, AGEE_FILE = "DE", "agee_stat", "zeitreihen-ee-deutschland.xlsx"
AGEE_URL = ("https://www.umweltbundesamt.de/system/files/document/"
            "zeitreihen-zur-entwicklung-der-erneuerbaren-energien-in-deutschland-excel_uba_deu_0_0.xlsx")
AGEE_PAGE = "https://www.umweltbundesamt.de/dokument/zeitreihen-zur-entwicklung-der-erneuerbaren"
# Emil's decision of 2026-12-06: the AGEE-Stat values are used under CC BY 4.0 with the attribution
# below (values unchanged).
AGEE_ATTRIBUTION = "Umweltbundesamt (UBA), AGEE-Stat, CC BY 4.0"
AGEE_LICENCE = f"CC BY 4.0; attribution: {AGEE_ATTRIBUTION}"
AGEE_LICENCE_URL = "https://creativecommons.org/licenses/by/4.0/"
AGEE_SOURCE = "AGEE-Stat (UBA)"
# Year -> (onshore, offshore) MW, Table 4 of the edition "Stand: September 2026" (retrieved 2026-12-05).
# Step 15: 1990-1999 added (the synthetic history is fitted to them as well).
AGEE_WIND_DE = {1990: (55.0, 0.0), 1991: (106.0, 0.0), 1992: (174.0, 0.0), 1993: (326.0, 0.0),
                1994: (618.0, 0.0), 1995: (1121.0, 0.0), 1996: (1549.0, 0.0), 1997: (2089.0, 0.0),
                1998: (2877.0, 0.0), 1999: (4435.0, 0.0), 2000: (6097.0, 0.0), 2001: (8738.0, 0.0)}

# Licence text of a hand-entered national figure whose source states no licence. Emil decided on
# 2026-12-06 that the official-totals tables may be published: each such row is one published
# aggregate figure, given with its source and URL.
NOT_STATED_LICENCE = ("not stated by the source; a single published aggregate figure, reproduced with its source "
                      "and URL (publication of the table decided 2026-12-06)")
DERIVED_MARK, GIVEN_MARK = "computed by CERFRES", "given by the source"
DERIVED_TOTAL = f"Total = onshore + offshore ({DERIVED_MARK})"
GIVEN_TOTAL = f"Total {GIVEN_MARK}"

# ENTSO-E Transparency Platform REST API: installed capacity per production type (Transparency
# Regulation 543/2013, art. 14.1.a; documentType A68, processType A33 "year ahead"), one request
# per bidding zone and year, all production types; B16 solar, B18 wind offshore and B19 wind
# onshore are kept. Saved raw under official_capacity/entsoe_api/<date>/ (step 5c).
#
# The year: ENTSO-E's Detailed Data Descriptions (v3r4, 14.1.A) define the value as the net
# capacity "effectively installed on January 1st" of the year, published a week before the year
# starts and usually not updated, from production units of 1 MW and more. The API gives it as a one-year period from 1 January (local time); a value labelled Y
# is therefore As of Y-01-01 and is compared with the fleet on 31 December Y-1
# (wind_fleet.fleet_date). What each TSO includes below 1 MW (rooftop PV) is not documented.
ENTSOE_API_SOURCE = wind_fleet.SOURCE_ENTSOE_A68
ENTSOE_API_DIR = "entsoe_api"
ENTSOE_API_URL = "https://web-api.tp.entsoe.eu/api"
ENTSOE_API_DATE = "2026-12-06"
ENTSOE_API_YEARS = range(2015, 2027)
ENTSOE_API_ENV = "ENTSOE_API_TOKEN"
ENTSOE_API_SLEEP_S = 0.4
ENTSOE_API_PSR = {"B16": "solar", "B18": "offshore", "B19": "onshore"}
# ENTSO-E Transparency Platform Terms and Conditions of use (approved by the Market Committee on
# 8 November 2018), clause 5. ENTSO-E's list of data available for free reuse was not reachable
# (2026-12-06), so whether 14.1.A is on it is not confirmed.
ENTSOE_API_LICENCE = ("ENTSO-E Transparency Platform terms (2018), clause 5: reuse in good faith with the ENTSO-E "
                      "Transparency Platform named as the source and no implied endorsement; copyright of the primary "
                      "data owners (TSOs; here owners of production units and DSOs) is respected; ENTSO-E's list of "
                      "freely reusable data not checked for 14.1.A (not reachable 2026-12-06)")
ENTSOE_API_LICENCE_URL = ("https://eepublicdownloads.entsoe.eu/clean-documents/mc-documents/transparency-platform/"
                          "ENTSOE_Transparency_Terms_Conditions.pdf")
# label -> (EIC code, tracker country, note). Label = the official table's Area: the country code
# where zone and country coincide (so the row is also a country value, ranked last), else the zone.
ENTSOE_ZONES: dict[str, tuple[str, str, str]] = {
    "AL": ("10YAL-KESH-----5", "Albania", ""),
    "AT": ("10YAT-APG------L", "Austria", "zone from October 2018 (before: DE-AT-LU)"),
    "BA": ("10YBA-JPCC-----D", "Bosnia and Herzegovina", ""),
    "BE": ("10YBE----------2", "Belgium", ""),
    "BG": ("10YCA-BULGARIA-R", "Bulgaria", ""),
    "CH": ("10YCH-SWISSGRIDZ", "Switzerland", ""),
    "CY": ("10YCY-1001A0003J", "Cyprus", ""),
    "CZ": ("10YCZ-CEPS-----N", "Czech Republic", ""),
    "DE-LU": ("10Y1001A1001A82H", "Germany", "Germany and Luxembourg (zone from October 2018)"),
    "DE-AT-LU": ("10Y1001A1001A63L", "Germany", "Germany, Austria and Luxembourg (zone until September 2018)"),
    "DK1": ("10YDK-1--------W", "Denmark", "West Denmark"),
    "DK2": ("10YDK-2--------M", "Denmark", "East Denmark"),
    "EE": ("10Y1001A1001A39I", "Estonia", ""),
    "ES": ("10YES-REE------0", "Spain", ""),
    "FI": ("10YFI-1--------U", "Finland", ""),
    "FR": ("10YFR-RTE------C", "France", ""),
    "GB": ("10YGB----------A", "United Kingdom", "Great Britain (without Northern Ireland)"),
    "GR": ("10YGR-HTSO-----Y", "Greece", ""),
    "HR": ("10YHR-HEP------M", "Croatia", ""),
    "HU": ("10YHU-MAVIR----U", "Hungary", ""),
    "IE-SEM": ("10Y1001A1001A59C", "Ireland", "Ireland and Northern Ireland (single electricity market)"),
    "IT-North": ("10Y1001A1001A73I", "Italy", ""),
    "IT-Centre-North": ("10Y1001A1001A70O", "Italy", ""),
    "IT-Centre-South": ("10Y1001A1001A71M", "Italy", ""),
    "IT-South": ("10Y1001A1001A788", "Italy", "includes Calabria before 2021"),
    "IT-Sicily": ("10Y1001A1001A75E", "Italy", ""),
    "IT-Sardinia": ("10Y1001A1001A74G", "Italy", ""),
    "IT-Calabria": ("10Y1001C--00096J", "Italy", "zone from 2021"),
    # The Italian zones above answer "no data" for every year (2026-12-06); Terna publishes A68 for
    # Italy as a whole only, so the country is asked too.
    "IT": ("10YIT-GRTN-----B", "Italy", "Italy as a whole (the zones give no A68 data)"),
    "LT": ("10YLT-1001A0008Q", "Lithuania", ""),
    "LV": ("10YLV-1001A00074", "Latvia", ""),
    "MD": ("10Y1001A1001A990", "Moldova", ""),
    "ME": ("10YCS-CG-TSO---S", "Montenegro", ""),
    "MK": ("10YMK-MEPSO----8", "North Macedonia", ""),
    "NL": ("10YNL----------L", "Netherlands", ""),
    "NO1": ("10YNO-1--------2", "Norway", ""),
    "NO2": ("10YNO-2--------T", "Norway", ""),
    "NO3": ("10YNO-3--------J", "Norway", ""),
    "NO4": ("10YNO-4--------9", "Norway", ""),
    "NO5": ("10Y1001A1001A48H", "Norway", ""),
    "PL": ("10YPL-AREA-----S", "Poland", ""),
    "PT": ("10YPT-REN------W", "Portugal", ""),
    "RO": ("10YRO-TEL------P", "Romania", ""),
    "RS": ("10YCS-SERBIATSOV", "Serbia", ""),
    "SE1": ("10Y1001A1001A44P", "Sweden", ""),
    "SE2": ("10Y1001A1001A45N", "Sweden", ""),
    "SE3": ("10Y1001A1001A46L", "Sweden", ""),
    "SE4": ("10Y1001A1001A47J", "Sweden", ""),
    "SI": ("10YSI-ELES-----O", "Slovenia", ""),
    "SK": ("10YSK-SEPS-----K", "Slovakia", ""),
    "XK": ("10Y1001C--00100H", "Kosovo", ""),
    "UA-IPS": ("10Y1001C--000182", "Ukraine", "Ukraine's integrated power system"),
    "UA-BEI": ("10YUA-WEPS-----0", "Ukraine", "Burshtyn energy island"),
}


# ----------------------------------------------------------------------------------------- fetch

def fetch_energy_charts(date: str, sleep_s: float = EC_SLEEP_S, root=None, use_curl: bool = False) -> Path:
    directory = fetch_util.snapshot_dir(OFFICIAL_GROUP, EC_DIR, date, root)
    session = requests.Session()
    first = True
    for country, (area, code) in COUNTRIES.items():
        if code is None:
            continue
        filename = f"installed_power_{code}_yearly.json"
        entry = fetch_util.manifest_entry(directory, filename)
        if entry is not None and (directory / filename).is_file():
            continue
        if not first:
            time.sleep(sleep_s)
        first = False
        url = EC_URL.format(code=code)
        try:
            path, entry, _ = fetch_util.fetch(
                url, directory, filename, EC_LICENCE, EC_LICENCE_URL,
                note=f"{country}; GW; yearly values are installed power at the end of the labelled year",
                session=session, use_curl=use_curl,
            )
            json.loads(path.read_text(encoding="utf-8"))  # must parse
            print(f"Energy-Charts {code}: {entry['bytes']} bytes", flush=True)
        except Exception as exc:  # keep going; the build reports missing countries
            print(f"Energy-Charts {code}: FAILED {exc}", flush=True)
    return directory


def fetch_entsoe(date: str, root=None, use_curl: bool = False) -> Path:
    directory = fetch_util.snapshot_dir(OFFICIAL_GROUP, ENTSOE_DIR, date, root)
    for year in ENTSOE_YEARS:
        _try_fetch(f"ENTSO-E NGC {year}", ENTSOE_URL.format(year=year), directory,
                   f"net_generation_capacity_{year}.csv", ENTSOE_LICENCE, ENTSOE_LICENCE_URL,
                   note=f"ENTSO-E Power Statistics, Net Generating Capacity, year {year}", use_curl=use_curl)
    return directory


def _try_fetch(label, *args, **kwargs):
    try:
        path, entry, downloaded = fetch_util.fetch(*args, **kwargs)
        print(f"{label}: {'downloaded' if downloaded else 'present'}, {entry['bytes']} bytes", flush=True)
        return path
    except Exception as exc:
        print(f"{label}: FAILED {exc}", flush=True)
        return None


def fetch_entsoe_archives(date: str, root=None, use_curl: bool = False) -> Path:
    directory = fetch_util.snapshot_dir(OFFICIAL_GROUP, ENTSOE_DIR, date, root)
    for filename, url in ENTSOE_ARCHIVES.items():
        _try_fetch(f"ENTSO-E {filename}", url, directory, filename, ENTSOE_LICENCE, ENTSOE_LICENCE_URL,
                   note="ENTSO-E Power Statistics, Net Generating Capacity archive", use_curl=use_curl)
    return directory


def fetch_sweden(date: str, root=None, use_curl: bool = True) -> Path:
    directory = fetch_util.snapshot_dir("SE", "energimyndigheten", date, root)
    for table in SE_TABLES:
        query = {"query": [], "response": {"format": "json-stat2"}}
        _try_fetch(f"Energimyndigheten {table}", SE_PX.format(table=table), directory, f"{table}.json",
                   SE_LICENCE, "https://pxexternal.energimyndigheten.se/", note="PxWeb, all values, json-stat2",
                   post_json=query, use_curl=use_curl)
    return directory


def fetch_national(date: str, root=None, use_curl: bool = False) -> None:
    for group, source, filename, url, licence in NATIONAL_FILES:
        directory = fetch_util.snapshot_dir(group, source, date, root)
        _try_fetch(f"{group} {source}", url, directory, filename, licence,
                   note="checks the hand-entered end-2025 figure in fetch_official_capacity.NATIONAL_WIND",
                   use_curl=use_curl)
    fetch_agee(date, root, use_curl)


def fetch_eurostat(date: str, root=None, use_curl: bool = False) -> Path:
    directory = fetch_util.snapshot_dir(OFFICIAL_GROUP, EUROSTAT_DIR, date, root)
    for country, geo in EUROSTAT_COUNTRIES.items():
        _try_fetch(f"Eurostat {geo}", EUROSTAT_URL.format(geo=geo), directory, f"nrg_inf_epcrw_{geo}.json",
                   EUROSTAT_LICENCE, EUROSTAT_LICENCE_URL,
                   note=f"{country}; nrg_inf_epcrw, JSON-stat 2.0; RA300 wind, RA310 onshore, RA320 offshore, "
                        "RA420 solar photovoltaic; MW at year-end", use_curl=use_curl)
    return directory


def fetch_eurostat_pv(date: str, root=None, use_curl: bool = False) -> Path:
    """Eurostat PV (RA420) of EUROSTAT_PV_COUNTRIES into official_capacity/eurostat/<date>/."""
    directory = fetch_util.snapshot_dir(OFFICIAL_GROUP, EUROSTAT_DIR, date, root)
    for country, geo in EUROSTAT_PV_COUNTRIES.items():
        _try_fetch(f"Eurostat PV {geo}", EUROSTAT_PV_URL.format(geo=geo), directory, f"nrg_inf_epcrw_pv_{geo}.json",
                   EUROSTAT_LICENCE, EUROSTAT_LICENCE_URL,
                   note=f"{country}; nrg_inf_epcrw, JSON-stat 2.0; RA420 solar photovoltaic (CAP_NET_ELC and its "
                        "AC / DC parts); MW at year-end", use_curl=use_curl)
        time.sleep(1.0)
    return directory


def fetch_eurostat_wind(date: str, root=None, use_curl: bool = False) -> Path:
    """Eurostat wind (RA300, RA310, RA320) of EUROSTAT_WIND_COUNTRIES into
    official_capacity/eurostat_wind/<date>/ (step 7)."""
    directory = fetch_util.snapshot_dir(OFFICIAL_GROUP, EUROSTAT_WIND_DIR, date, root)
    for country, geo in EUROSTAT_WIND_COUNTRIES.items():
        _try_fetch(f"Eurostat wind {geo}", EUROSTAT_WIND_URL.format(geo=geo), directory,
                   f"nrg_inf_epcrw_wind_{geo}.json", EUROSTAT_LICENCE, EUROSTAT_LICENCE_URL,
                   note=f"{country}; nrg_inf_epcrw, JSON-stat 2.0; RA300 wind, RA310 onshore, RA320 offshore; "
                        "MW at year-end", use_curl=use_curl)
        time.sleep(1.0)
    return directory


def eurostat_wind_rows(directory: Path, countries: dict | None = None,
                       first_year: int = EUROSTAT_WIND_FIRST_YEAR) -> list:
    """Wind rows (RA300 total; RA310 onshore and RA320 offshore where they add up to it) of
    EUROSTAT_WIND_COUNTRIES, year-end, first_year to LAST_YEAR. Zero totals are NOT_FOR_QA (Eurostat
    gives 0 for missing data as well as for none; a country without wind keeps its zeros out of the
    targets, which then add nothing)."""
    out = []
    for country, geo in (countries or EUROSTAT_WIND_COUNTRIES).items():
        filename = f"nrg_inf_epcrw_wind_{geo}.json"
        path = directory / filename
        if not path.is_file():
            print(f"Eurostat wind {geo}: no file", flush=True)
            continue
        t = _jsonstat_sparse(path)
        if t.empty:
            continue
        for dim, keep in (("unit", "MW"), ("plant_tec", "CAP_NET_ELC")):
            if dim in t.columns:
                t = t[t[dim] == keep]
        series = {s: {int(y): v for y, v in zip(g["time"], g["value"])} for s, g in t.groupby("siec")}
        url, got = EUROSTAT_WIND_URL.format(geo=geo), _retrieved(directory, filename)
        base = "nrg_inf_epcrw, net maximum capacity (CAP_NET_ELC), year-end"
        for year in range(first_year, LAST_YEAR + 1):
            tot = series.get("RA300", {}).get(year)
            if tot is None:
                continue
            on = series.get("RA310", {}).get(year)
            off = series.get("RA320", {}).get(year)
            if on is not None and off is not None and abs(on + off - tot) > 0.5:
                on = off = None  # no real split given (e.g. zeros before the split was reported)
            missing = f"{wind_fleet.NOT_FOR_QA}: zero (Eurostat gives 0 where data are missing); " if tot == 0 else ""
            note = f"{missing}{base}; RA300 wind" + (
                "" if on is None else " (RA310 onshore, RA320 offshore)") + f"; {GIVEN_TOTAL} (RA300)"
            out.append(_row(country, year, f"{year}-12-31", on, off, tot, EUROSTAT_SOURCE, url, got,
                            EUROSTAT_LICENCE, note))
    return out


def _eurostat_basis(t: pd.DataFrame, year: int) -> str:
    """'AC' or 'DC' where Eurostat's PV total equals its AC or DC part in that year, else 'not stated'."""
    def val(tec):
        s = t[(t["plant_tec"] == tec) & (t["time"].astype(int) == year)]["value"]
        return float(s.iloc[0]) if len(s) else None
    tot, ac, dc = val("CAP_NET_ELC"), val("CAP_NET_ELC_AC"), val("CAP_NET_ELC_DC")
    if tot is None or tot <= 0:
        return "not stated"
    if ac is not None and ac > 0 and abs(ac - tot) <= 0.5:
        return "AC"
    if dc is not None and dc > 0 and abs(dc - tot) <= 0.5:
        return "DC"
    return "not stated"


def eurostat_pv_rows(directory: Path) -> list:
    """PV rows (RA420, CAP_NET_ELC) of EUROSTAT_PV_COUNTRIES, year-end, EUROSTAT_FIRST_YEAR to
    LAST_YEAR, with the AC / DC basis of each year in the Note. Zeros are NOT_FOR_QA (missing)."""
    out = []
    for country, geo in EUROSTAT_PV_COUNTRIES.items():
        filename = f"nrg_inf_epcrw_pv_{geo}.json"
        path = directory / filename
        if not path.is_file():
            print(f"Eurostat PV {geo}: no file", flush=True)
            continue
        t = _jsonstat_sparse(path)
        if t.empty:
            continue
        t = t[t["unit"] == "MW"] if "unit" in t.columns else t
        tot = t[t["plant_tec"] == "CAP_NET_ELC"]
        series = {int(y): v for y, v in zip(tot["time"], tot["value"])}
        url, got = EUROSTAT_PV_URL.format(geo=geo), _retrieved(directory, filename)
        for year in range(EUROSTAT_FIRST_YEAR, LAST_YEAR + 1):
            s = series.get(year)
            if s is None:
                continue
            missing = f"{wind_fleet.NOT_FOR_QA}: zero (Eurostat gives 0 where data are missing); " if s == 0 else ""
            basis = _eurostat_basis(t, year)
            if basis == "not stated" and country in EUROSTAT_PV_BASIS_NOTE:
                basis = EUROSTAT_PV_BASIS_NOTE[country]
            note = (f"{missing}nrg_inf_epcrw, net maximum capacity (CAP_NET_ELC), year-end; RA420 solar photovoltaic; "
                    f"basis {basis}; {wind_fleet.ROOFTOP_INCLUDED}: yes (all PV installations, "
                    "net maximum capacity)")
            out.append(_row(country, year, f"{year}-12-31", None, None, s, EUROSTAT_SOURCE, url, got,
                            EUROSTAT_LICENCE, note))
    return out


def _jsonstat_sparse(path: Path) -> pd.DataFrame:
    """JSON-stat 2.0 with 'value' as a list or as a sparse {flat index: value} dict (Eurostat).

    Returns one row per cell that has a value, with one column per dimension (category codes)."""
    d = json.loads(path.read_text(encoding="utf-8"))
    ids, sizes = d["id"], d["size"]
    codes = []
    for dim in ids:
        index = d["dimension"][dim]["category"]["index"]
        codes.append(sorted(index, key=lambda k: index[k]) if isinstance(index, dict) else list(index))
    values = d["value"]
    items = values.items() if isinstance(values, dict) else enumerate(values)
    rows = []
    for flat, v in items:
        if v is None:
            continue
        flat = int(flat)
        pos = []
        for size in reversed(sizes):
            pos.append(flat % size)
            flat //= size
        pos.reverse()
        rows.append([codes[i][p] for i, p in enumerate(pos)] + [float(v)])
    return pd.DataFrame(rows, columns=[*ids, "value"])


def eurostat_rows(directory: Path) -> tuple[list, list]:
    """Wind (RA300 total, RA310 onshore, RA320 offshore) and PV (RA420) rows, year-end, from
    EUROSTAT_FIRST_YEAR to LAST_YEAR. Zero totals are NOT_FOR_QA (missing data)."""
    wind, pv = [], []
    for country, geo in EUROSTAT_COUNTRIES.items():
        filename = f"nrg_inf_epcrw_{geo}.json"
        path = directory / filename
        if not path.is_file():
            print(f"Eurostat {geo}: no file", flush=True)
            continue
        t = _jsonstat_sparse(path)
        # plant_tec also has CAP_NET_ELC_AC / _DC (PV split by inverter side); the total is kept.
        for dim, keep in (("geo", geo), ("unit", "MW"), ("plant_tec", "CAP_NET_ELC")):
            if dim in t.columns:
                t = t[t[dim] == keep]
        series = {s: {int(y): v for y, v in zip(g["time"], g["value"])} for s, g in t.groupby("siec")}
        url, got = EUROSTAT_URL.format(geo=geo), _retrieved(directory, filename)
        base = "nrg_inf_epcrw, net maximum capacity (CAP_NET_ELC), year-end"
        missing = f"{wind_fleet.NOT_FOR_QA}: zero (Eurostat gives 0 where data are missing); "
        for year in range(EUROSTAT_FIRST_YEAR, LAST_YEAR + 1):
            tot = series.get("RA300", {}).get(year)
            if tot is not None:
                on = series.get("RA310", {}).get(year)
                off = series.get("RA320", {}).get(year)
                # RA310/RA320 are 0 before 2017 for Romania (no split given): keep only a real split.
                if on is not None and off is not None and abs(on + off - tot) > 0.5:
                    on = off = None
                note = (missing if tot == 0 else "") + f"{base}; RA300 wind" + (
                    "" if on is None else " (RA310 onshore, RA320 offshore)") + f"; {GIVEN_TOTAL} (RA300)"
                wind.append(_row(country, year, f"{year}-12-31", on, off, tot, EUROSTAT_SOURCE, url, got,
                                 EUROSTAT_LICENCE, note))
            s = series.get("RA420", {}).get(year)
            if s is not None:
                note = (missing if s == 0 else "") + f"{base}; RA420 solar photovoltaic; {ROOFTOP_ASSUMED}"
                pv.append(_row(country, year, f"{year}-12-31", None, None, s, EUROSTAT_SOURCE, url, got,
                               EUROSTAT_LICENCE, note))
    return wind, pv


def fetch_agee(date: str, root=None, use_curl: bool = False) -> Path:
    directory = fetch_util.snapshot_dir(AGEE_GROUP, AGEE_DIR, date, root)
    _try_fetch("DE agee_stat", AGEE_URL, directory, AGEE_FILE, AGEE_LICENCE, AGEE_LICENCE_URL,
               note=f"AGEE-Stat time series (page {AGEE_PAGE}); Table 4 gives the 1990-2001 onshore values "
                    "in fetch_official_capacity.AGEE_WIND_DE", use_curl=use_curl)
    return directory


def agee_table4_wind(path: Path) -> dict[int, tuple[float, float]]:
    """Year -> (onshore, offshore) MW from sheet '4' of the AGEE-Stat file (years are Excel dates
    in the 'Angaben in [MW]' row)."""
    rows = fetch_util.read_xlsx(path, "4")
    header = next(r for r in rows if r and str(r[0]).startswith("Angaben in"))
    years = [None] + [None if v in (None, "") else (pd.Timestamp("1899-12-30") + pd.Timedelta(days=float(v))).year
                      for v in header[1:]]
    def series(label):
        row = next(r for r in rows if r and str(r[0]).startswith(label))
        return {y: float(v) for y, v in zip(years, row) if y is not None and v not in (None, "")}
    on, off = series("Windenergie an Land"), series("Windenergie auf See")
    return {y: (on[y], off.get(y, 0.0)) for y in on}


def agee_rows(root: Path, date: str) -> list:
    """The AGEE-Stat rows of Germany (AGEE_WIND_DE), checked against the downloaded file if present."""
    path = root / AGEE_GROUP / AGEE_DIR / date / AGEE_FILE
    check = "not re-checked (file not downloaded)"
    if path.is_file():
        parsed = agee_table4_wind(path)
        for year, (on, off) in AGEE_WIND_DE.items():
            if abs(parsed[year][0] - on) > 0.5 or abs(parsed[year][1] - off) > 0.5:
                raise ValueError(f"AGEE-Stat {year}: file gives {parsed[year]}, table says {(on, off)}")
        check = f"re-checked against {AGEE_FILE} (Table 4)"
    return [_row("Germany", year, f"{year}-12-31", on, off, on + off, AGEE_SOURCE, AGEE_URL, date, AGEE_LICENCE,
                 f"AGEE-Stat 'Zeitreihen zur Entwicklung der erneuerbaren Energien in Deutschland', Table 4, "
                 f"Stand September 2026; year-end; used where Energy-Charts (from 2002) has no value; {check}; "
                 f"{DERIVED_TOTAL}; source: {AGEE_ATTRIBUTION} (licence recorded 2026-12-06, values unchanged)")
            for year, (on, off) in sorted(AGEE_WIND_DE.items())]


# ------------------------------------------------------------------------- ENTSO-E A68 (API)

def entsoe_token(env: dict | None = None) -> str:
    """The API token from ENTSOE_API_TOKEN, or from ~/.bashrc when this shell did not source it
    (non-interactive ssh). Never printed or logged."""
    import os
    import subprocess

    env = os.environ if env is None else env
    token = env.get(ENTSOE_API_ENV, "").strip()
    if not token:
        res = subprocess.run(["bash", "-ic", f'printf %s "${ENTSOE_API_ENV}"'], capture_output=True, text=True,
                             stdin=subprocess.DEVNULL, timeout=30)
        token = res.stdout.strip()
    if not token:
        raise RuntimeError(f"{ENTSOE_API_ENV} is not set (environment or ~/.bashrc)")
    return token


def entsoe_api_params(eic: str, year: int) -> dict:
    """Query parameters (without the token) of the A68 value labelled year: the year from 1 January
    (periodStart 31 December year-1 23:00 UTC, i.e. midnight CET)."""
    return {"documentType": "A68", "processType": "A33", "in_Domain": eic,
            "periodStart": f"{year - 1}12312300", "periodEnd": f"{year}12312300"}


def entsoe_api_filename(label: str, year: int) -> str:
    return f"a68_{label}_{year}.xml"


def fetch_entsoe_api(date: str, root=None, token: str | None = None, years=ENTSOE_API_YEARS, zones=None,
                     session=None, sleep_s: float = ENTSOE_API_SLEEP_S) -> Path:
    """Every zone (ENTSOE_ZONES) and year: one A68 request, saved as returned (an
    Acknowledgement_MarketDocument where there are no data; HTTP 200 or 400). The MANIFEST names the
    parameters but not the token (fetch_util removes securityToken)."""
    directory = fetch_util.snapshot_dir(OFFICIAL_GROUP, ENTSOE_API_DIR, date, root)
    token = token or entsoe_token()
    session = session or requests.Session()
    for label, (eic, country, _) in (zones or ENTSOE_ZONES).items():
        for year in years:
            filename = entsoe_api_filename(label, year)
            if fetch_util.manifest_entry(directory, filename) is not None and (directory / filename).is_file():
                continue
            params = {**entsoe_api_params(eic, year), "securityToken": token}
            try:
                path, entry, _ = fetch_util.fetch(
                    ENTSOE_API_URL, directory, filename, ENTSOE_API_LICENCE, ENTSOE_API_LICENCE_URL,
                    note=f"{label} ({country}), A68/A33 installed capacity per production type, year {year} "
                         "(as of 1 January); all production types",
                    params=params, ok_status=(200, 400), session=session, timeout=120, retries=4)
                kind = "no data" if b"Acknowledgement_MarketDocument" in path.read_bytes()[:400] else "data"
                print(f"ENTSO-E A68 {label} {year}: {kind}, {entry['bytes']} bytes", flush=True)
            except Exception as exc:  # fetch_util's messages carry no token
                print(f"ENTSO-E A68 {label} {year}: FAILED {exc}", flush=True)
            time.sleep(sleep_s)
    return directory


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_a68(xml: bytes | str) -> pd.DataFrame:
    """Points of an A68 GL_MarketDocument: columns EIC, psrType, Year, MW. The year of a point is
    that of its period start in local time (start + 6 h covers UTC-1 to UTC+5; the API gives
    23:00 UTC for CET zones, 22:00 for EET, 00:00 for GB). An Acknowledgement (no data) gives an
    empty table."""
    import xml.etree.ElementTree as ET

    root = ET.fromstring(xml if isinstance(xml, bytes) else xml.encode("utf-8"))
    rows = []
    if _local(root.tag) != "GL_MarketDocument":
        return pd.DataFrame(rows, columns=["EIC", "psrType", "Year", "MW"])

    def child(el, name):
        return next((c for c in el if _local(c.tag) == name), None)

    for ts in (c for c in root if _local(c.tag) == "TimeSeries"):
        eic = child(ts, "inBiddingZone_Domain.mRID")
        psr = child(ts, "MktPSRType")
        psr = child(psr, "psrType") if psr is not None else None
        unit = child(ts, "quantity_Measure_Unit.name")
        if eic is None or psr is None:
            continue
        if unit is not None and unit.text not in ("MAW", None):
            raise ValueError(f"A68: unit {unit.text}, expected MAW")
        for period in (c for c in ts if _local(c.tag) == "Period"):
            start = pd.Timestamp(child(child(period, "timeInterval"), "start").text)
            res = child(period, "resolution").text
            if res != "P1Y":
                raise ValueError(f"A68: resolution {res}, expected P1Y")
            for pt in (c for c in period if _local(c.tag) == "Point"):
                pos = int(child(pt, "position").text)
                year = (start + pd.Timedelta(hours=6)).year + pos - 1
                rows.append([eic.text.strip(), psr.text.strip(), year, float(child(pt, "quantity").text)])
    return pd.DataFrame(rows, columns=["EIC", "psrType", "Year", "MW"])


def entsoe_a68_table(directory: Path, zones=None) -> pd.DataFrame:
    """One row per zone label, year and psr type (B16/B18/B19) from the saved A68 files: columns
    Area, Country, Year, psrType, MW, File. A point counts for the year whose file it is in (the
    one-hour overlap of a GB request with the year before is dropped)."""
    zones = zones or ENTSOE_ZONES
    out = []
    for label, (eic, country, _) in zones.items():
        for path in sorted(directory.glob(f"a68_{label}_*.xml")):
            year = int(path.stem.rsplit("_", 1)[1])
            t = parse_a68(path.read_bytes())
            t = t[(t["EIC"] == eic) & (t["Year"] == year) & t["psrType"].isin(list(ENTSOE_API_PSR))]
            for _, r in t.iterrows():
                out.append([label, country, year, r["psrType"], r["MW"], path.name])
    t = pd.DataFrame(out, columns=["Area", "Country", "Year", "psrType", "MW", "File"])
    dup = t[t.duplicated(["Area", "Year", "psrType"], keep=False)]
    if len(dup):
        raise ValueError(f"A68: more than one value for {dup[['Area', 'Year', 'psrType']].values.tolist()[:5]}")
    return t


def entsoe_a68_rows(directory: Path, zones=None) -> tuple[list, list]:
    """Wind and PV rows of the A68 snapshot: As of 1 January, Area = zone label. A zero after a
    positive value of the same zone and type is NOT_FOR_QA (a missing value given as 0)."""
    if not directory.is_dir():
        return [], []
    zones = zones or ENTSOE_ZONES
    t = entsoe_a68_table(directory, zones)
    wind, pv = [], []
    when = ("A68 (14.1.A): net capacity installed on 1 January of the year (ENTSO-E Detailed Data Descriptions "
            "v3r4), compared with the fleet on 31 December of the year before; units of 1 MW and more by "
            "definition")
    seen_positive: dict = {}
    for (label, year), g in t.sort_values(["Area", "Year"]).groupby(["Area", "Year"], sort=False):
        eic, country, zone_note = zones[label]
        v = dict(zip(g["psrType"], g["MW"]))
        files = sorted(set(g["File"]))
        got = _retrieved(directory, files[0])
        url = f"{ENTSOE_API_URL}?" + "&".join(f"{k}={x}" for k, x in entsoe_api_params(eic, year).items())
        where = f"bidding zone {label} ({eic}{'; ' + zone_note if zone_note else ''})"

        def zero_note(kind, value):
            key = (label, kind)
            prev = seen_positive.get(key)
            if value > 0:
                seen_positive[key] = value
                return ""
            return f"{wind_fleet.NOT_FOR_QA}: zero after {prev:.0f} MW in an earlier year; " if prev else ""

        on, off = v.get("B19"), v.get("B18")
        if on is not None or off is not None:
            total = (on or 0.0) + (off or 0.0)
            parts = "+".join(p for p, x in (("B19 onshore", on), ("B18 offshore", off)) if x is not None)
            note = f"{zero_note('wind', total)}{where}; Total = {parts} ({DERIVED_MARK}); {when}"
            row = _row(country, year, f"{year}-01-01", on, off, total, ENTSOE_API_SOURCE, url, got,
                       ENTSOE_API_LICENCE, note)
            row["Area"] = label
            wind.append(row)
        s = v.get("B16")
        if s is not None:
            note = (f"{zero_note('pv', s)}{where}; B16 solar; rooftop share not stated (the definition counts "
                    f"units of 1 MW and more); {when}")
            row = _row(country, year, f"{year}-01-01", None, None, s, ENTSOE_API_SOURCE, url, got,
                       ENTSOE_API_LICENCE, note)
            row["Area"] = label
            pv.append(row)
    return wind, pv


# ----------------------------------------------------------------------------------------- build

# Hand-entered national end-2025 wind figures (research of 2026-12-05). Each: country, onshore,
# offshore, total (MW; None if not given), as of, source, URL, licence, note. "Re-checked" in the
# note means the downloaded file (NATIONAL_FILES) gives the same number. For SE, DK, UK and LT the
# whole yearly series is parsed from the file instead, after checking its 2025 value against
# this table (CHECKED_SERIES).
NOT_RECHECKED = "not re-checked"
# Licence placeholder of REE's single wind figure: replaced by REE's terms and attribution in
# national_rows (REE_LICENCE is defined below).
REE_TERMS = "REE terms"
REE_WIND_URL = "https://www.sistemaelectrico-ree.es/es/informe-de-energias-renovables/viento/potencia-instalada-viento"
REE_WIND_ATTRIBUTION = (f"Red Eléctrica (REE), Informe de energías renovables 2025, potencia instalada viento, "
                        f"{REE_WIND_URL}, updated: no update date on the page (data at 31 December 2025, provisional; "
                        "retrieved 2026-12-05)")
NATIONAL_WIND = [
    ("Germany", 68067, 9740, None, "2025-12-31", "BNetzA; Deutsche WindGuard",
     "https://www.bundesnetzagentur.de/ (press release 08.01.2026); https://www.windguard.de/",
     "not stated", f"onshore: BNetzA press release 08.01.2026; offshore: Deutsche WindGuard; {NOT_RECHECKED}"),
    ("Spain", None, None, 33274, "2025-12-31", "REE",
     "https://www.sistemaelectrico-ree.es/es/informe-de-energias-renovables/viento/potencia-instalada-viento",
     REE_TERMS, "REE 'Energía del viento 2025', provisional; re-checked (page, 'A 31 de diciembre de 2025')"),
    ("France", 24100, 2000, 26100, "2025-12-31", "SDES",
     "https://www.statistiques.developpement-durable.gouv.fr/tableau-de-bord-eolien-quatrieme-trimestre-2025",
     "Licence Ouverte / Etalab 2.0 (SDES; not re-checked for this page)",
     "SDES Q4 2025 dashboard; values rounded to 0.1 GW; re-checked (page)"),
    # Italy: the whole Terna series (national and regional) comes from italy_rows (step 6).
    ("Denmark", 4896.5, 2647.9, 7544.4, "2025-12-31", "ENS", "https://ens.dk/media/8798/download",
     "not stated", "ENS Energistatistik 2025, sheet 'Vindkapacitet'"),
    ("Poland", None, None, 10550, "2025-12-31", "Ministry of Climate (PL)", "https://www.gov.pl/web/klimat",
     "not stated", f"Ministry of Climate 17.02.2026 (the ministry's site; the page's own URL was not recorded); "
                   f"URE's Mapa OZE of 31.12.2025 sums to 10 975.7 MW; {NOT_RECHECKED}"),
    ("United Kingdom", 16430.69, 16649.68, 33080.37, "2025-12-31", "DESNZ",
     "https://assets.publishing.service.gov.uk/media/6aba724dfceb6fb3a65012d2/ET_6.1_SEP_26.xlsx",
     "OGL v3.0", "DESNZ Energy Trends ET 6.1, Sep 2026, sheet Annual"),
    ("Sweden", 17933.9, 192.6, 18126.5, "2025-12-31", "Energimyndigheten",
     "https://pxexternal.energimyndigheten.se/api/v1/sv/Energimyndighetens_statistikdatabas/Officiell_energistatistik/Vindkraftsstatistik/EN0105_5.px",
     SE_LICENCE, "Energimyndigheten EN0105"),
    ("Finland", None, None, 9433, "2025-12-31", "Renewables Finland", "https://suomenuusiutuvat.fi/media/wind-power-stats-fin-2025.pdf",
     "not stated", "Renewables Finland annual statistics 31.12.2025 (about 1 % offshore); re-checked (PDF p. 2)"),
    ("Norway", None, None, 5063, "2025-12-31", "SSB", "https://www.ssb.no/",
     "not stated", f"SSB 05.05.2026; NVE's API gives 5078.8 MW over 65 plants; {NOT_RECHECKED}"),
    ("Netherlands", 7017, 4748, None, "2025-12-31", "CBS", "https://opendata.cbs.nl/statline/#/CBS/nl/dataset/82610NED",
     "not stated", f"CBS StatLine 82610NED; {NOT_RECHECKED}"),
    ("Portugal", 5940, 25, 5965, "2025-12-31", "DGEG", "https://www.dgeg.gov.pt/media/ccqjawsm/dgeg-arr-q-2025-12.xlsx",
     "not stated", "DGEG 'Estatísticas rápidas' No. 253; offshore = WindFloat Atlantic; onshore 'about 5 940' = total - 25; "
                   "re-checked (total 5965 in the xlsx)"),
    ("Ireland", None, None, 5094.9, "2025-12-31", "EirGrid", "https://www.eirgrid.ie/",
     "not stated", f"EirGrid Annual Renewable Constraint and Curtailment Report 2025, Table 1; "
                   f"{NOT_RECHECKED}; the report's yearly values from 2010 were not extracted (no URL to the report)"),
    ("Greece", 5695, None, None, "2025-12-31", "ELETAEN", "https://eletaen.gr/",
     "not stated", f"ELETAEN 21.01.2026; {NOT_RECHECKED}"),
    # step 8: normal plus trial operation (the farms in trial operation are built and generating; the
    # normal-operation figure alone made the 2025 target fall from Eurostat's 1 303.2 MW of 2024)
    ("Croatia", None, None, 1314.15, "2025-12-31", "HOPS", "https://www.hops.hr/",
     "not stated", f"HOPS January 2026 report, taken as end-2025: 1 237.15 MW in normal operation plus 77 MW in "
                   f"trial operation (sum by CERFRES); {NOT_RECHECKED}"),
    ("Romania", None, None, 3136, "2026-01-01", "Transelectrica",
     "https://m.bvb.ro/infocont/infocont26/TEL_20260226164007_Pachet-raportare-T4-prelim-2025-ENG.pdf",
     "not stated", f"Transelectrica, gross, 1 Jan 2026 (3076 net); {NOT_RECHECKED} (PDF downloaded, no text extraction)"),
    ("Lithuania", None, None, 2510, "2025-12-31", "Litgrid",
     "https://www.litgrid.eu/wp-content/uploads/2026/10/Irengtosios-galios-nuo-2015.xlsx",
     "not stated", "Litgrid installed capacity, Q4"),
    ("Estonia", None, None, 712, "2025-12-31", "Statistics Estonia", "https://andmed.stat.ee/ (KE032)",
     "not stated", f"Statistics Estonia KE032; {NOT_RECHECKED}"),
    ("Latvia", None, None, 130, "2025-12-31", "CSP", "https://data.stat.gov.lv/ (ENA040)",
     "not stated", f"CSP ENA040; {NOT_RECHECKED}"),
    ("Bulgaria", None, None, 715, "2025-12-31", "ESO", "https://www.eso.bg/",
     "not stated", f"ESO Statistical Pocketbook 2025; {NOT_RECHECKED}"),
    ("Austria", None, None, 4221, "2025-12-31", "IG Windkraft / WindEurope", "https://www.igwindkraft.at/",
     "not stated", f"IG Windkraft / WindEurope; {NOT_RECHECKED}"),
    ("Belgium", 3590, 2262, None, "2025-12-31", "VREG/CWaPE/Brugel; Belgian Offshore Platform", "https://www.belgianoffshoreplatform.be/",
     "not stated", f"onshore about 3590 (Flanders, Wallonia regulators); offshore Belgian Offshore Platform; {NOT_RECHECKED}"),
    ("Luxembourg", None, None, 231, "2025-12-31", "ILR", "https://web.ilr.lu/",
     "not stated", f"ILR; {NOT_RECHECKED}"),
    # step 7: checked by hand against MK/rke/2026-12-06/rke-godisen-izvestaj-2025.pdf (NATIONAL_PV_FILES)
    ("North Macedonia", None, None, 146.0, "2025-12-31", "RKE",
     "https://www.erc.org.mk/odluki/32026.04.28%20-%20RKE%20GI%202025.pdf",
     "RKE annual report 2025: free use with full citation of the source",
     "RKE annual report 2025 (Energy Regulatory Commission), Table 2.3 and Chart 2.1: 5 wind plants, 146 MW "
     "(Table 2.2: ESM's Bogdanci 36.80 + others 109.20); two new plants of 64 MW in 2025 (section 2.5.1); file "
     "snapshot MK/rke/2026-12-06"),
]
CHECKED_SERIES = {"Sweden", "Denmark", "United Kingdom", "Lithuania"}
# NVE zone values given in the research summary, checked against config.NVE_WIND_PLANTS_CSV.
NVE_ZONES_EXPECTED = {"NO1": 384.7, "NO2": 1430.6, "NO3": 2107.8, "NO4": 1159.2, "NO5": 0.0}

ROOFTOP_ASSUMED = (f"{wind_fleet.ROOFTOP_INCLUDED}: assumed (national total as reported; the source does not "
                   "split utility and rooftop)")
CODE_TO_COUNTRY = {area: country for country, (area, _) in COUNTRIES.items()} | {"GB": "United Kingdom"}


# PV values kept in the table but out of the QA and the official-residual distributed PV (step 5b,
# pv_distributed): (area, source, year) -> reason. Checked against the neighbouring years and the
# other source of the same year.
PV_OUTLIERS = {
    # step 8: the note no longer quotes ENTSO-E NGC's values (not redistributable)
    ("BG", "Energy-Charts", 2014): "outlier: 280 MW, against 1 040 MW in 2015 and about 1 GW in the other sources "
                                   "of 2012-2015",
    **{("SI", "ENTSO-E NGC", y): "zero placeholder: Slovenia had PV well before 2014 (260 MW in 2014 in both sources)"
       for y in (2010, 2011, 2012, 2013)},
}


def _mark_pv_outliers(rows: list, outliers: dict | None = None) -> list:
    for r in rows:
        reason = (PV_OUTLIERS if outliers is None else outliers).get((r["Area"], r["Source"], int(r["Year"])))
        if reason and not str(r["Note"]).startswith(wind_fleet.NOT_FOR_QA):
            r["Note"] = f"{wind_fleet.NOT_FOR_QA}: {reason}; {r['Note']}"
    return rows


# Wind values kept in the table but out of the QA and the targets (step 7), as PV_OUTLIERS:
# (area, source, year) -> reason, checked against the neighbouring years and the other sources.
WIND_OUTLIERS: dict[tuple, str] = {
    # step 9: the notes no longer quote ENTSO-E NGC's values (not redistributable)
    ("BG", "Energy-Charts", 2014): "outlier: 360 MW between 683 (2013, Eurostat) and 700 MW (2015); Eurostat 699 MW "
                                   "for 2014, ENTSO-E NGC within 1 % of it",
    ("BG", wind_fleet.SOURCE_ENTSOE_A68, 2015): "outlier: 358 MW as of 1 January 2015, about half of Eurostat's 699 MW "
                                     "(and of ENTSO-E NGC's value) at the end of 2014",
    # Litgrid's year sheets 2015-2023 end with the capacity of the year before: each equals Eurostat's
    # previous year-end within 3 MW (2015 287.8 = 2014 288, ..., 2023 946.5 = 2022 946); 2024 and 2025
    # are year-end values (2024 1 832 = Eurostat 2024)
    **{("LT", "Litgrid", y): f"lags one year: equals Eurostat's value for the end of {y - 1} (2015-2023 sheets)"
       for y in range(2015, 2024)},
}


def _mark_wind_outliers(rows: list) -> list:
    return _mark_pv_outliers(rows, WIND_OUTLIERS)


REE_SOURCE = "REE REData"
REE_URL = ("https://apidatos.ree.es/es/datos/generacion/potencia-instalada-generacion"
           "?time_trunc=year (national, Solar fotovoltaica)")
REE_DATA_URL = "https://apidatos.ree.es/es/datos/generacion/potencia-instalada-generacion"
# Emil's decision of 2026-12-06 (step 6c): REE is kept as Spain's PV series and its rows are
# redistributed, unchanged, with REE named and the date of REE's last update (its terms of use).
REE_LICENCE = ("REE terms of use (Aviso legal, section 5, https://www.ree.es/es/aviso-legal): data may be published "
               "in academic material provided Red Eléctrica is named as the source, the data are not altered and the "
               "date of the last update is stated; not an open licence; redistributed unchanged (decision 2026-12-06)")


def ree_licence(attribution: str) -> str:
    return f"{REE_LICENCE}; attribution: {attribution}"


def ree_attribution(last_update: str) -> str:
    return f"Red Eléctrica (REE), REData, {REE_DATA_URL}, updated {last_update}"


def spain_pv_rows(root: Path, date: str) -> list:
    """Spain's national PV including self-consumption, REE REData 2015-2025 (year-end), unchanged,
    from the snapshot of scripts/fetch_pv_regional.py (derived/ree_pv.csv, region "Spain"). National
    and the only Spanish series that includes self-consumption (Energy-Charts' and ENTSO-E's Spanish
    PV equal REE's without it from 2019), so it is preferred; used by the official-residual
    distributed PV (step 5b)."""
    d = root / "ES" / "ree_redata" / date
    path = d / "derived" / "ree_pv.csv"
    if not path.is_file():
        return []
    import build_pv_targets

    t = pd.read_csv(path)
    t = t[(t["region"] == "Spain") & t["mw_incl_self"].notna()]
    last_update = build_pv_targets.ree_dates(d)["redata"]
    got = _retrieved(d, "redata_national_2020_2024.json")
    licence = ree_licence(ree_attribution(last_update))
    return [_row("Spain", int(y), f"{int(y)}-12-31", None, None, float(v), REE_SOURCE, REE_URL, got, licence,
                 f"REE REData potencia instalada, Solar fotovoltaica, national, incl. self-consumption; unchanged; "
                 f"REE last update {last_update}; {wind_fleet.ROOFTOP_INCLUDED}: yes (self-consumption included); "
                 "year-end")
            for y, v in zip(t["year"], t["mw_incl_self"])]


# Spain's wind per autonomous community (step 7): REE REData "Eólica", national and per community
# (Area = ISO 3166-2:ES, regions.py), 31 December 2015-2025, from the snapshot of
# scripts/fetch_pv_regional.py (the same answers hold every technology). REE's terms as for its PV
# (decision of 2026-12-06: published unchanged, REE named, date of the last update). On- and offshore
# are not split (Spain's offshore is a few MW of prototypes). Used as the regional targets of Spain's
# wind (config.WIND_REGIONAL_SCALING).
REE_WIND_TYPE = "Eólica"
REE_WIND_REDATA_URL = ("https://apidatos.ree.es/es/datos/generacion/potencia-instalada-generacion"
                       "?time_trunc=year{geo} (Eólica)")
ES_REGION_CODES = {
    "Andalucía": "ES-AN", "Aragón": "ES-AR", "Principado de Asturias": "ES-AS", "Baleares": "ES-IB",
    "Canarias": "ES-CN", "Cantabria": "ES-CB", "Castilla-La Mancha": "ES-CM", "Castilla y León": "ES-CL",
    "Cataluña": "ES-CT", "Ceuta": "ES-CE", "Comunidad Valenciana": "ES-VC", "Extremadura": "ES-EX",
    "Galicia": "ES-GA", "Comunidad de Madrid": "ES-MD", "Melilla": "ES-ML", "Región de Murcia": "ES-MC",
    "Navarra": "ES-NC", "País Vasco": "ES-PV", "La Rioja": "ES-RI",
}


def _redata_type_values(path: Path, kind: str) -> dict[int, float]:
    """{year: MW} of one technology (REData 'included' type) in one answer ({} if none)."""
    d = json.loads(path.read_text(encoding="utf-8"))
    for inc in d.get("included", []):
        if inc.get("type") == kind:
            return {int(v["datetime"][:4]): float(v["value"]) for v in inc["attributes"]["values"]}
    return {}


def spain_wind_rows(root: Path, date: str) -> list:
    """Spain's wind, REE REData, national (Area ES) and per community (ES-xx), 2015-2025."""
    import build_pv_targets
    import fetch_pv_regional

    d = root / "ES" / "ree_redata" / date
    if not d.is_dir():
        return []
    last_update = build_pv_targets.ree_dates(d)["redata"]
    licence = ree_licence(ree_attribution(last_update))
    note = (f"REE REData potencia instalada, {REE_WIND_TYPE} (on- and offshore not split); unchanged; REE last update "
            f"{last_update}; year-end")
    out = []

    def add(area: str, files: list[tuple[str, str]], label: str):
        vals: dict[int, tuple[float, str, str]] = {}
        for fn, geo in files:
            p = d / fn
            if p.is_file():
                got = _retrieved(d, fn)
                for y, v in _redata_type_values(p, REE_WIND_TYPE).items():
                    vals.setdefault(y, (v, geo, got))
        for y in sorted(vals):
            v, geo, got = vals[y]
            r = _row("Spain", y, f"{y}-12-31", None, None, v, REE_SOURCE, REE_WIND_REDATA_URL.format(geo=geo),
                     got, licence, note if area == "ES" else f"{note}; {label}")
            r["Area"] = area
            out.append(r)

    chunks = fetch_pv_regional.REE_CHUNKS
    add("ES", [(f"redata_national_{a}_{b}.json", "") for a, b in chunks], "national")
    for name, ids in fetch_pv_regional.REE_CCAA.items():
        files = [(f"redata_ccaa_{gid}_{a}_{b}.json", f"&geo_limit=ccaa&geo_ids={gid}") for gid in ids for a, b in chunks]
        add(ES_REGION_CODES[name], files, f"community {name}")
    return out


# ----------------------------------------------------------------------------------------- Italy
# Step 6. Terna's statistical yearbook (scripts/fetch_it_registers.py: Tabella 21, national, and
# Tabella 22, per region; gross capacity, "potenza efficiente lorda", 31 December) gives Italy's
# wind and PV, rooftop PV included; Eurostat (CC BY 4.0, net) gives the wind years Terna's fetched
# editions lack (2000-2008, 2011-2012). Regional rows have Area = the ISO 3166-2 code (regions.py),
# so they never count as the country value. Italy's Energy-Charts, ENTSO-E NGC (yearly files) and
# ENTSO-E A68 PV follow plants of 1 MW and more only (ITALY_PV_PARTIAL).
IT_DATE = "2026-12-06"
SOURCE_TERNA = "Terna"
# Emil's decision of 2026-12-06 (step 6c): Terna's legal notes (https://www.terna.it/it/note-legali)
# allow reproduction only for personal, non-commercial use; Terna stays the source of Italy's targets
# but its rows are not redistributed (Redistributable = no; left out of the release copies).
TERNA_LEGAL_URL = "https://www.terna.it/it/note-legali"
TERNA_LICENCE = ("Terna, personal/non-commercial terms; used as a target, not redistributed; permission requested "
                 f"(Terna legal notes, {TERNA_LEGAL_URL})")
TERNA_PV_BASIS = ("basis DC: Terna's gross PV capacity is GSE's nominal (DC) capacity; Eurostat's CAP_NET_ELC_DC "
                  "equals it in 2021-2024")
# Terna revised its 2007-2015 PV figures (Dati storici, yearbook 2020: GAUDÌ aligned with GSE's
# records); the printed values of those years differ from Eurostat's revised series (2010: about 3 %
# below Eurostat's), so they stay out of the QA and the distributed PV.
TERNA_PV_REVISED_LAST = 2015
# step 8: rounded to GW, so the note does not reproduce Terna's figure (not redistributable)
ITALY_PV_PARTIAL = ("rooftop PV not included: Italy's value follows plants of 1 MW and more (Terna/GSE count "
                    "about 37 GW of PV in all at the end of 2024, of which about 10 GW in plants above 1 MW)")
EUROSTAT_IT_FILE = "nrg_inf_epcrw_IT.json"
EUROSTAT_IT_URL = ("https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/nrg_inf_epcrw"
                   "?format=JSON&lang=EN&geo=IT&siec=RA300&siec=RA310&siec=RA320&siec=RA420")
EUROSTAT_IT_FIRST_YEAR = 2000
# Eurostat's Italian PV (CAP_NET_ELC) is DC up to 2020 (equal to Terna's gross value 2016-2020)
# and AC from 2021, where Eurostat gives both parts.
EUROSTAT_PV_BASIS_NOTE = {"Italy": "DC up to 2020: equals Terna's gross (GSE nominal) value in 2016-2020"}


def italy_rows(root: Path, date: str = IT_DATE) -> tuple[list, list]:
    """Wind and PV rows of Italy: Terna national and regional (all editions in the snapshot, the
    latest edition's value of each year) and Eurostat's wind 2000-2024."""
    import fetch_it_registers

    d = root / "IT" / "terna" / date
    path = d / "derived" / fetch_it_registers.TERNA_CSV
    wind, pv = [], []
    if path.is_file():
        t = pd.read_csv(path)
        t["_edition"] = t["edition_years"].str.split("-").str[-1].astype(int)
        t = t.sort_values("_edition", ascending=False)
        for (area, kind, year), g in t.groupby(["area", "kind", "year"], sort=True):
            r = g.iloc[0]
            if r["status"] == "not published (few plants)" or pd.isna(r["mw"]):
                continue
            others = g.iloc[1:]
            differs = others[(others["mw"] - r["mw"]).abs() > 0.05]
            year = int(year)
            what = ("national" if area == "IT" else f"region {r['region']}")
            note = (f"Terna, {r['table']} ({'national' if area == 'IT' else 'per region'}), edition "
                    f"{r['edition_years']} ({r['file']}, PDF p. {int(r['pdf_page'])}); {what}; potenza efficiente "
                    f"lorda (gross), 31 December")
            if len(differs):
                note += "; earlier edition: " + ", ".join(f"{v:.1f} MW ({f})" for v, f in zip(differs["mw"], differs["file"]))
            if r["status"] == "no plants":
                note += "; '-' in the table (no plants)"
            url = fetch_it_registers.terna_url(r["file"])
            got = _retrieved(d, r["file"])
            if kind == "wind":
                note += f"; wind on- and offshore together (offshore: Beleolico, Taranto, 30 MW from 2022); {GIVEN_TOTAL}"
                row = _row("Italy", year, f"{year}-12-31", None, None, float(r["mw"]), SOURCE_TERNA, url, got,
                           TERNA_LICENCE, note)
                row["Area"] = area
                wind.append(row)
            else:
                note += f"; {TERNA_PV_BASIS}; {wind_fleet.ROOFTOP_INCLUDED}: yes (all PV plants)"
                if year <= TERNA_PV_REVISED_LAST:
                    note = (f"{wind_fleet.NOT_FOR_QA}: printed value; Terna revised its 2007-2015 PV figures later "
                            f"(yearbook 2020, Dati storici), Eurostat gives the revised series; {note}")
                row = _row("Italy", year, f"{year}-12-31", None, None, float(r["mw"]), SOURCE_TERNA, url, got,
                           TERNA_LICENCE, note)
                row["Area"] = area
                pv.append(row)
    else:
        print(f"Italy: no {path}", flush=True)
    es = root / "IT" / "eurostat" / date / EUROSTAT_IT_FILE
    if es.is_file():
        t = _jsonstat_sparse(es)
        for dim, keep in (("geo", "IT"), ("unit", "MW"), ("plant_tec", "CAP_NET_ELC")):
            if dim in t.columns:
                t = t[t[dim] == keep]
        series = {s: {int(y): v for y, v in zip(g["time"], g["value"])} for s, g in t.groupby("siec")}
        got = _retrieved(es.parent, EUROSTAT_IT_FILE)
        for year in range(EUROSTAT_IT_FIRST_YEAR, LAST_YEAR + 1):
            tot = series.get("RA300", {}).get(year)
            if tot is None:
                continue
            on, off = series.get("RA310", {}).get(year), series.get("RA320", {}).get(year)
            if on is not None and off is not None and abs(on + off - tot) > 0.5:
                on = off = None
            note = ("nrg_inf_epcrw, net maximum capacity (CAP_NET_ELC), year-end; RA300 wind (RA310 onshore, RA320 "
                    f"offshore); {GIVEN_TOTAL} (RA300); net, so slightly below Terna's gross value (2021: Terna's "
                    "Tabella 21 gives this net value and a gross value 0.3 % higher)")
            if year == 2022:
                note += "; offshore 0 although Beleolico (30 MW) started in 2022"
            if tot == 0:
                note = f"{wind_fleet.NOT_FOR_QA}: zero (Eurostat gives 0 where data are missing); {note}"
            wind.append(_row("Italy", year, f"{year}-12-31", on, off, tot, EUROSTAT_SOURCE, EUROSTAT_IT_URL, got,
                             EUROSTAT_LICENCE, note))
    else:
        print(f"Italy: no {es}", flush=True)
    return wind, pv


def _mark_italy_partial_pv(rows: list) -> list:
    """Italy's Energy-Charts, ENTSO-E NGC yearly-file and A68 PV: rooftop PV not included."""
    for r in rows:
        if r["Country"] != "Italy" or r["Area"] != "IT":
            continue
        partial = (r["Source"] in (EC_SOURCE, ENTSOE_API_SOURCE)
                   or (r["Source"] == ENTSOE_SOURCE and str(r["URL"]).endswith(".csv")))
        if partial:
            note = str(r["Note"]).replace(ROOFTOP_ASSUMED, ITALY_PV_PARTIAL)
            note = note.replace("rooftop share not stated (the definition counts units of 1 MW and more)",
                                ITALY_PV_PARTIAL)
            if ITALY_PV_PARTIAL not in note:
                note += f"; {ITALY_PV_PARTIAL}"
            r["Note"] = note
    return rows


def _row(country, year, as_of, onshore, offshore, total, source, url, retrieved, licence, note, basis=""):
    def mw(v):
        return None if v is None or (isinstance(v, float) and not np.isfinite(v)) else round(float(v), 3)
    return {
        "Country": country, "Area": COUNTRIES[country][0] if country in COUNTRIES else country, "Year": int(year),
        "As of": as_of, "Onshore (MW)": mw(onshore), "Offshore (MW)": mw(offshore), "Total (MW)": mw(total),
        BASIS_COL: basis, "Source": source, "URL": url, "Retrieved": retrieved, "Licence": licence,
        REDISTRIBUTABLE_COL: NO if source in NOT_REDISTRIBUTABLE else YES, "Note": note,
    }


# Sources whose PV basis is stated for the whole series (docs/fleet_sources.md, "Official totals").
SOURCE_BASIS = {"DESNZ": DC, "REE REData": AC}


def pv_basis(row: dict) -> str:
    """The AC/DC basis of one PV row: the row's own value, else the basis its Note states
    ("basis AC" / "basis DC": Eurostat per year from its AC and DC parts, Terna), else the basis of
    its source (SOURCE_BASIS), else "" (not stated: Energy-Charts' "Solar AC" is a series name, and
    Austria's Energy-Charts values match Eurostat's DC values)."""
    if row.get(BASIS_COL):
        return row[BASIS_COL]
    note = str(row.get("Note", ""))
    m = re.search(r"\bbasis (AC|DC)\b", note)
    if m:
        return m.group(1)
    return SOURCE_BASIS.get(row.get("Source"), "")


def mark_basis(rows: list) -> list:
    """PV rows with BASIS_COL filled by pv_basis."""
    for r in rows:
        r[BASIS_COL] = pv_basis(r)
    return rows


def _retrieved(directory: Path, filename: str) -> str:
    entry = fetch_util.manifest_entry(directory, filename)
    return entry["retrieved"][:10] if entry else ""


def energy_charts_rows(directory: Path) -> tuple[list, list]:
    wind, pv = [], []
    for country, (area, code) in COUNTRIES.items():
        if code is None:
            continue
        filename = f"installed_power_{code}_yearly.json"
        path = directory / filename
        if not path.is_file():
            print(f"Energy-Charts {code}: no file", flush=True)
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        series = {p["name"]: dict(zip(data["time"], p["data"])) for p in data["production_types"]}
        url = EC_URL.format(code=code)
        got = _retrieved(directory, filename)
        on, off = series.get("Wind onshore", {}), series.get("Wind offshore", {})
        solar_name = "Solar AC" if "Solar AC" in series else ("Solar DC" if "Solar DC" in series else None)
        solar = series.get(solar_name, {}) if solar_name else {}
        for year_s in data["time"]:
            year = int(year_s)
            if year > LAST_YEAR:
                continue
            o, f = on.get(year_s), off.get(year_s)
            if o is not None or f is not None:
                total = (o or 0.0) + (f or 0.0)
                note = ("yearly value = installed power at the end of the year (API documentation); GW with 2-3 "
                        f"decimals, converted to MW; {DERIVED_TOTAL}")
                if country == "Ireland":
                    note = f"{wind_fleet.NOT_FOR_QA}: transmission-connected wind only (about 1.9 GW, constant); {note}"
                wind.append(_row(country, year, f"{year}-12-31", None if o is None else o * 1000,
                                 None if f is None else f * 1000, total * 1000, EC_SOURCE, url, got, EC_LICENCE, note))
            s = solar.get(year_s)
            if s is not None:
                if country == "Germany":
                    rooftop = f"{wind_fleet.ROOFTOP_INCLUDED}: yes (all PV, MaStR/BNetzA)"
                    dc = series.get("Solar DC", {}).get(year_s)
                    extra = f"; Solar DC {dc * 1000:.0f} MW" if dc is not None else ""
                else:
                    rooftop, extra = ROOFTOP_ASSUMED, ""
                pv.append(_row(country, year, f"{year}-12-31", None, None, s * 1000, EC_SOURCE, url, got, EC_LICENCE,
                               f"{solar_name}{extra}; {rooftop}; end of year"))
    return wind, pv


def _read_entsoe_csv(path: Path) -> pd.DataFrame:
    # The files use tab, ';' or ',' as separator depending on the year.
    head = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()[0]
    sep = "\t" if "\t" in head else (";" if ";" in head else ",")
    table = pd.read_csv(path, sep=sep, dtype=str, keep_default_na=False, na_values=[""], encoding="utf-8-sig")
    table["ProvidedValue"] = pd.to_numeric(table["ProvidedValue"], errors="coerce")
    return table


def _xlsx_frame(path: Path) -> pd.DataFrame:
    rows = fetch_util.read_xlsx(path)
    header = rows[0]
    return pd.DataFrame([r + [None] * (len(header) - len(r)) for r in rows[1:] if any(v is not None for v in r)],
                        columns=header)


def entsoe_rows(directory: Path) -> tuple[list, list]:
    """Wind and PV rows from the yearly CSVs (as of 1 January) and the two archives (31 December)."""
    long_parts = []
    for year in ENTSOE_YEARS:
        path = directory / f"net_generation_capacity_{year}.csv"
        if path.is_file():
            t = _read_entsoe_csv(path)
            t["_file"], t["_as_of"] = path.name, "jan1"
            long_parts.append(t[["Country", "Year", "Category", "ProvidedValue", "_file", "_as_of"]])
    arch = directory / "NGC_data-2015-2018.xlsx"
    if arch.is_file():
        t = _xlsx_frame(arch)
        t["ProvidedValue"] = pd.to_numeric(t["ProvidedValue"], errors="coerce")
        t["Category"] = t["Category"].replace({"Wind_onshore": "Wind Onshore", "Wind_offshore": "Wind Offshore", "Solar_PV": "Solar"})
        t["Year"] = pd.to_numeric(t["Year"], errors="coerce").astype("Int64").astype(str)
        t["_file"], t["_as_of"] = arch.name, "dec31"
        long_parts.append(t[["Country", "Year", "Category", "ProvidedValue", "_file", "_as_of"]])
    long = pd.concat(long_parts, ignore_index=True)
    long = long[long["Category"].isin(["Wind Onshore", "Wind Offshore", "Solar"])].dropna(subset=["ProvidedValue"])
    long["Year"] = long["Year"].astype(int)
    wide = long.pivot_table(index=["Country", "Year", "_file", "_as_of"], columns="Category",
                            values="ProvidedValue", aggfunc="first").reset_index()
    old = directory / "NGC_2010-2015.xlsx"
    if old.is_file():
        t = _xlsx_frame(old)
        t = t.rename(columns={"year": "Year", "of which wind": "Wind Total", "of which solar": "Solar"})
        t["Year"] = pd.to_numeric(t["Year"], errors="coerce").astype(int)
        have = set(zip(wide["Country"], wide["Year"]))
        t = t[[(c, y) not in have for c, y in zip(t["Country"], t["Year"])]]  # 2014-2015: the split archive wins
        t["_file"], t["_as_of"] = old.name, "dec31"
        wide = pd.concat([wide, t[["Country", "Year", "_file", "_as_of", "Wind Total", "Solar"]]], ignore_index=True)

    wind, pv = [], []
    wide = wide.sort_values(["Country", "Year"])
    for code, g in wide.groupby("Country"):
        country = CODE_TO_COUNTRY.get(code)
        if country is None:
            continue
        prev_solar = None
        for _, r in g.iterrows():
            year, as_of = int(r["Year"]), (f"{int(r['Year'])}-01-01" if r["_as_of"] == "jan1" else f"{int(r['Year'])}-12-31")
            url = (ENTSOE_URL.format(year=year) if r["_file"].endswith(".csv")
                   else ENTSOE_ARCHIVES[r["_file"]])
            got = _retrieved(directory, r["_file"])
            if r["_as_of"] == "jan1":
                when = ("reference date not stated; taken as 1 January of the year (values match the previous "
                        "year-end better, e.g. DE onshore 2025: within 1 % of Energy-Charts' end-2024 value, about 7 % "
                        "below its end-2025 value)")
            else:
                when = ("archive; reference date not stated; taken as 31 December of the year (DE onshore matches "
                        "Energy-Charts' year-end within 1 %)")
            on, off, tot = r.get("Wind Onshore"), r.get("Wind Offshore"), r.get("Wind Total")
            on = None if pd.isna(on) else float(on)
            off = None if pd.isna(off) else float(off)
            tot = None if pd.isna(tot) else float(tot)
            if on is not None or off is not None or tot is not None:
                total_note = GIVEN_TOTAL
                if tot is None:
                    tot = (on or 0.0) + (off or 0.0)
                    total_note = DERIVED_TOTAL
                note = f"{r['_file']}; {total_note}; {when}"
                if country == "Ireland":
                    note = f"{wind_fleet.NOT_FOR_QA}: transmission-connected wind only (about 1.9 GW in every year); {note}"
                elif on is not None and off is not None and on == off and on > 0:
                    note = f"{wind_fleet.NOT_FOR_QA}: onshore equals offshore (archive error); {note}"
                wind.append(_row(country, year, as_of, on, off, tot, ENTSOE_SOURCE, url, got, ENTSOE_LICENCE, note))
            s = r.get("Solar")
            if s is not None and not pd.isna(s):
                note = f"{r['_file']}; {ROOFTOP_ASSUMED}; {when}"
                if float(s) == 0 and prev_solar is not None and prev_solar > 100:
                    note = f"{wind_fleet.NOT_FOR_QA}: zero after {prev_solar:.0f} MW the year before; {note}"
                pv.append(_row(country, year, as_of, None, None, float(s), ENTSOE_SOURCE, url, got, ENTSOE_LICENCE, note))
                prev_solar = float(s)
    return wind, pv


def _jsonstat(path: Path) -> pd.DataFrame:
    d = json.loads(path.read_text(encoding="utf-8"))
    labels = []
    for dim in d["id"]:
        cat = d["dimension"][dim]["category"]
        index = cat["index"]
        order = sorted(index, key=lambda k: index[k]) if isinstance(index, dict) else index
        labels.append([cat["label"][k] for k in order])
    import itertools
    rows = [(*combo, v) for combo, v in zip(itertools.product(*labels), d["value"])]
    return pd.DataFrame(rows, columns=[*d["id"], "value"])


def sweden_rows(directory: Path) -> list:
    """Yearly SE totals (on/offshore, EN0105_5) and SE1-SE4 (EN0105_2), year-end."""
    rows = []
    t5 = _jsonstat(directory / "EN0105_5.json")
    t2 = _jsonstat(directory / "EN0105_2.json")
    year_col5, kind_col, cat5 = t5.columns[1], t5.columns[2], t5.columns[3]
    year_col2, zone_col, cat2 = t2.columns[1], t2.columns[2], t2.columns[3]
    t5 = t5[t5[cat5].str.startswith("Installerad effekt")]
    t2 = t2[t2[cat2].str.startswith("Installerad effekt")]
    got5, got2 = _retrieved(directory, "EN0105_5.json"), _retrieved(directory, "EN0105_2.json")
    for year, g in t5.groupby(year_col5):
        vals = {k: float(v) for k, v in zip(g[kind_col], g["value"]) if pd.notna(v)}
        on, off = vals.get("Landbaserad"), vals.get("Havsbaserad")
        # Capacity without an on/offshore split (none so far; the table uses it for production).
        extra = sum(v for k, v in vals.items() if k.startswith("Kompletterande"))
        if on is None and off is None:
            continue
        rows.append(_row("Sweden", int(year), f"{year}-12-31", on, off, (on or 0) + (off or 0) + extra,
                         "Energimyndigheten", SE_PX.format(table="EN0105_5"), got5, SE_LICENCE,
                         f"EN0105_5, installed MW at year-end, on- and offshore; {DERIVED_TOTAL}"))
    for (year, zone), g in t2.groupby([year_col2, zone_col]):
        if not str(zone).startswith("SE") or g["value"].isna().all():
            continue
        row = _row("Sweden", int(year), f"{year}-12-31", None, None, float(g["value"].iloc[0]), "Energimyndigheten",
                   SE_PX.format(table="EN0105_2"), got2, SE_LICENCE, "EN0105_2, installed MW per elområde at year-end")
        row["Area"] = zone
        rows.append(row)
    return rows


def denmark_rows(path: Path) -> list:
    rows = fetch_util.read_xlsx(path, "Vindkapacitet")
    t = pd.DataFrame(rows[1:], columns=rows[0][:len(rows[1])])
    t["aar"] = pd.to_numeric(t["aar"], errors="coerce")
    t["vindkraftkapacitet_MW"] = pd.to_numeric(t["vindkraftkapacitet_MW"], errors="coerce")
    p = t.pivot_table(index="aar", columns="placering", values="vindkraftkapacitet_MW", aggfunc="sum").fillna(0.0)
    got = _retrieved(path.parent, path.name)
    return [_row("Denmark", int(y), f"{int(y)}-12-31", r.get("Land", 0.0), r.get("Hav", 0.0),
                 r.get("Land", 0.0) + r.get("Hav", 0.0), "ENS", "https://ens.dk/media/8798/download", got,
                 NOT_STATED_LICENCE,
                 "ENS Energistatistik 2025 (national statistics), sheet Vindkapacitet, summed per year and "
                 f"placering (Land/Hav), year-end; {DERIVED_TOTAL}")
            for y, r in p.iterrows() if y >= 1990]


def uk_rows(path: Path) -> list:
    rows = fetch_util.read_xlsx(path, "Annual")

    def year_of(v):
        if isinstance(v, float) and v.is_integer() and 1990 <= v <= 2035:
            return int(v)
        m = re.match(r"^\s*(19[9]\d|20[0-3]\d)\b", v) if isinstance(v, str) else None
        return int(m.group(1)) if m else None

    header = next(r for r in rows if sum(year_of(v) is not None for v in r) >= 5)
    years = [year_of(v) for v in header]
    def series(label):
        r = next(r for r in rows if r and isinstance(r[0], str) and r[0].strip().startswith(label))
        return {y: v for y, v in zip(years, r) if y is not None and isinstance(v, float)}
    on, seabed, floating = series("Onshore wind"), series("Offshore wind - seabed"), series("Offshore wind - floating")
    got = _retrieved(path.parent, path.name)
    out = []
    for y in sorted(on):
        off = seabed.get(y, 0.0) + floating.get(y, 0.0)
        out.append(_row("United Kingdom", y, f"{y}-12-31", on[y], off, on[y] + off, "DESNZ",
                        "https://assets.publishing.service.gov.uk/media/6aba724dfceb6fb3a65012d2/ET_6.1_SEP_26.xlsx",
                        got, "OGL v3.0", "DESNZ ET 6.1 Sep 2026, sheet Annual; offshore = seabed + floating; "
                        f"{DERIVED_TOTAL}; year-end"))
    return out


def uk_pv_rows(path: Path) -> list:
    """UK solar photovoltaics capacity, ET 6.1 sheet Annual (all sizes, so rooftop included),
    year-end. National, so preferred over Energy-Charts, whose UK PV values for 2014-2016
    (1 740 / 3 950 / 8 570 MW) are far below DESNZ's (5 528 / 9 601 / 11 914 MW)."""
    rows = fetch_util.read_xlsx(path, "Annual")
    header = next(r for r in rows if r and isinstance(r[0], str) and r[0].strip().startswith("CUMULATIVE"))
    solar = next(r for r in rows if r and isinstance(r[0], str) and r[0].strip().startswith("Solar photovoltaics"))
    got = _retrieved(path.parent, path.name)
    out = []
    for y, v in zip(header[1:], solar[1:]):
        if y is None or not isinstance(v, float):
            continue
        y = int(float(y))
        out.append(_row("United Kingdom", y, f"{y}-12-31", None, None, v, "DESNZ",
                        "https://assets.publishing.service.gov.uk/media/6aba724dfceb6fb3a65012d2/ET_6.1_SEP_26.xlsx",
                        got, "OGL v3.0",
                        f"DESNZ ET 6.1 Sep 2026, sheet Annual, Solar photovoltaics; {wind_fleet.ROOFTOP_INCLUDED}: yes "
                        "(all installations); year-end"))
    return out


def national_pv_rows(root: Path, date: str) -> list:
    path = root / "UK" / "desnz_et61" / date / "ET_6.1_SEP_26.xlsx"
    return uk_pv_rows(path) if path.is_file() else []


# National end-2025 PV figures (step 7) for the countries whose official-residual series ends in
# 2024 (Eurostat), so that 2025's distributed PV is no longer held at 2024: one published figure per
# country, all PV (rooftop included), with its basis (AC/DC) as the publisher states it. Each file is
# downloaded into <cc>/<source>/<NATIONAL_PV_DATE>/ (NATIONAL_PV_FILES, fetch_national_pv) and the
# figure re-checked against it where the file is machine-readable (the Note says so).
# (country, MW, as of, AC/DC, source, url, licence, note)
NATIONAL_PV_DATE = "2026-12-06"
_ILR_PV = "https://www.ilr.lu/wp-content/uploads/statistiques/ilr-stat-30062026-Chiffres-cles-electricite-2025.pdf"
_RKE_PV = "https://www.erc.org.mk/odluki/32026.04.28%20-%20RKE%20GI%202025.pdf"
_DERK_PV = "https://www.derk.ba/DocumentsPDFs/DERK-Izvjestaj-o-radu-2025-b.pdf"
_ME_PV = "https://wapi.gov.me/download/ec51a16e-be1f-43bc-a8a9-970a75512ed7?version=1.0"
_MAVIR_PV = ("https://www.mavir.hu/documents/10258/337780125/PV+STATISZTIKA_HU_20260301_ig_v1.pdf/"
             "84f78715-bbb5-6470-844a-d6ae17bcd304?t=1773396074688")
_ENS_PV = "https://ens.dk/media/7734/download"
_EV_PV = ("https://energiavirasto.fi/documents/11120570/13026619/National%20Report%20on%20electricity%20and%20gas"
          "%20markets%20in%202025%20in%20Finland.pdf/c85a2482-a84c-2d70-b239-d27e5d2075a4?t=1786968790478")
_SEAI_PV = "https://www.seai.ie/sites/default/files/publications/Energy-in-Ireland-2026-Part-3.pdf"
_SSB_PV = ("https://data.ssb.no/api/pxwebapi/v2/tables/10431/data?lang=en&outputFormat=csv"
           "&valueCodes[Krafttype]=04&valueCodes[ContentsCode]=Yting&valueCodes[Tid]=*")
_DGEG_PV = "https://www.dgeg.gov.pt/media/ccqjawsm/dgeg-arr-q-2025-12.xlsx"
_SE_PV = ("https://pxexternal.energimyndigheten.se/api/v1/sv/Energimyndighetens_statistikdatabas/"
          "Officiell_energistatistik/Natanslutna_solcellsanlaggningar/EN0123_1.px")
MAVIR_LICENCE = ("MAVIR legal notice (https://www.mavir.hu/web/mavir/jogi-nyilatkozat): content other than news "
                 "may not be reproduced or distributed without MAVIR's permission; used as a target, not redistributed")
SEAI_LICENCE = ("SEAI legal notice (https://www.seai.ie/legal-and-privacy): reproducing site content elsewhere needs "
                "SEAI's prior written permission; used as a target, not redistributed")
NATIONAL_PV: list[tuple] = [
    ("Luxembourg", 746.35, "2025-12-31", "", "ILR", _ILR_PV, "CC BY 4.0",
     "ILR, Chiffres clés électricité 2025, Fig. 12: photovoltaic capacity of all grid connections (33 304 "
     "installations), from the suppliers' and grid operators' yearly returns; 2024: 550 MW (Eurostat 548)"),
    ("North Macedonia", 995.6, "2025-12-31", "", "RKE", _RKE_PV,
     "RKE annual report 2025: free use with full citation of the source",
     "RKE annual report 2025 (Energy Regulatory Commission), Table 2.3 (and Table 2.2, 30.20 + 932.40): 962.6 MW of "
     "PV plants (1 458) plus, section 2.5.1, 33 MW of prosumers (1 990 metering points, counted apart from the "
     "plants), summed by CERFRES"),
    ("Bosnia and Herzegovina", 914.39, "2025-12-31", "", "DERK", _DERK_PV,
     "DERK annual report 2025: users must cite the source (website: all rights reserved)",
     "DERK (State Electricity Regulatory Commission) annual report 2025, Annex D: 305.59 MW on the transmission "
     "grid + 608.80 MW of small solar plants on the distribution grid; Annex D's 2024 value (607.64) equals Eurostat's"),
    ("Montenegro", 110.0, "2025-12-31", "", "Ministry of Energy and Mining (ME)", _ME_PV, "not stated",
     "Ministry of Energy and Mining, report on the 2025 energy balance, p. 4: about 110 MW of solar, of which about "
     "80 MW prosumers (EPCG programme) and 30 MW commercial plants (rounded by the source)"),
    ("Denmark", 5046.0, "2025-12-31", "", "ENS", _ENS_PV, "ENS: may be referenced freely with the source credited",
     "Energistyrelsen, Solcelleudbygningen i Danmark pr. 4. kvartal 2025 (register extract of 5 January 2026): "
     "grid-connected PV, 167 734 plants, all support and self-consumption schemes"),
    ("Finland", 1600.0, "2025-12-31", "", "Energiavirasto", _EV_PV, "not stated",
     "Energy Authority, National Report 2025, Table 2 and pp. 20-21: 'over 1 600 MW' of grid-connected solar, mainly "
     "small-scale (plants above 1 MW almost 330 MW); rounded by the source"),
    ("Norway", 918.0, "2025-12-31", "", "SSB", _SSB_PV, "CC BY 4.0 (Statistics Norway)",
     "SSB table 10431, power stations by type, solar, installed capacity at the end of 2025 (NVE's Elhub figure: "
     "876 MW, grid-connected)"),
    ("Portugal", 6816.0, "2025-12-31", "", "DGEG", _DGEG_PV, "not stated",
     "DGEG Estatísticas rápidas das renováveis no. 253 (December 2025, provisional): conventional 3 709 + UPAC "
     "(self-consumption) 2 436 + UPP 486 + micro/mini 168 + concentrating 17 MW"),
    # Sweden (Energimyndigheten EN0123_1, _SE_PV) is not listed: its PxWeb host failed certificate
    # verification from cyclone (requests and curl, 2026-12-06), so no figure could be checked
]
# Step 9: the national figures whose sources forbid redistribution (MAVIR: Hungary; SEAI: Ireland) are
# not in git. Their row metadata is here, (country, as of, AC/DC, source, url, licence); the MW and
# the Note (with the parts the source gives) are read from config.OFFICIAL_WITHHELD_INPUTS_CSV
# (WITHHELD_INPUT_COLUMNS), kept outside git next to the full tables and checked by hand against the
# files of NATIONAL_PV_FILES (HU/mavir, IE/seai). MAVIR: PV statistics (edition 2026-03-01), HMKE below
# 50 kW, industrial PV and other plants. SEAI: Energy in Ireland 2026 part 3, Table 3.14 "Installed
# solar PV capacity (AC) at year end", rooftop and grid-scale.
NATIONAL_PV_WITHHELD: list[tuple] = [
    ("Hungary", "2025-12-31", "", "MAVIR", _MAVIR_PV, MAVIR_LICENCE),
    ("Ireland", "2025-12-31", AC, "SEAI", _SEAI_PV, SEAI_LICENCE),
]
WITHHELD_INPUT_COLUMNS = ["Country", "Source", "Total (MW)", "Note"]
# (group, source dir, file, url, licence[, fetch_util.fetch keyword arguments]) of the files behind
# NATIONAL_PV; Portugal's is DGEG's monthly file of the wind figures (PT/dgeg/2026-12-05, NATIONAL_FILES)
NATIONAL_PV_FILES: list[tuple] = [
    ("LU", "ilr", "ilr-chiffres-cles-electricite-2025.pdf", _ILR_PV, "CC BY 4.0"),
    ("MK", "rke", "rke-godisen-izvestaj-2025.pdf", _RKE_PV, "free use with citation"),
    ("BA", "derk", "derk-izvjestaj-o-radu-2025.pdf", _DERK_PV, "cite the source"),
    ("ME", "ministry_energy", "energy-balance-2025-report.pdf", _ME_PV, "not stated"),
    ("HU", "mavir", "pv-statisztika-20260301.pdf", _MAVIR_PV, MAVIR_LICENCE),
    ("DK", "ens_solar", "solcelleudbygningen-q4-2025.pdf", _ENS_PV, "referenced freely with the source credited"),
    ("FI", "energiavirasto", "national-report-2025.pdf", _EV_PV, "not stated"),
    ("IE", "seai", "Energy-in-Ireland-2026-Part-3.pdf", _SEAI_PV, SEAI_LICENCE),
    ("NO", "ssb", "ssb_10431_solar.csv", _SSB_PV, "CC BY 4.0"),
]
NOT_REDISTRIBUTABLE_PV = {"MAVIR": MAVIR_LICENCE, "SEAI": SEAI_LICENCE}


def fetch_national_pv(date: str, root=None, use_curl: bool = False) -> None:
    for group, source, filename, url, licence, *kw in NATIONAL_PV_FILES:
        directory = fetch_util.snapshot_dir(group, source, date, root)
        _try_fetch(f"{group} {source}", url, directory, filename, licence,
                   note="checks the hand-entered end-2025 PV figure in fetch_official_capacity.NATIONAL_PV",
                   use_curl=use_curl, **(kw[0] if kw else {}))


def read_withheld_inputs(path: Path | None = None) -> dict[tuple[str, str], tuple[float, str]]:
    """(country, source) -> (MW, Note) of the NATIONAL_PV_WITHHELD figures, from the inputs file
    outside git (config.OFFICIAL_WITHHELD_INPUTS_CSV). Fails if the file or a figure is missing: the
    full tables are never built without them."""
    path = Path(config.OFFICIAL_WITHHELD_INPUTS_CSV if path is None else path)
    if not path.is_file():
        raise FileNotFoundError(f"{path}: the withheld national PV figures (MAVIR, SEAI) are kept outside git in "
                                f"this file (columns {WITHHELD_INPUT_COLUMNS}); see data/official_capacity_README.md")
    t = pd.read_csv(path, dtype=str, keep_default_na=False)
    if list(t.columns) != WITHHELD_INPUT_COLUMNS:
        raise ValueError(f"{path}: columns {list(t.columns)}, expected {WITHHELD_INPUT_COLUMNS}")
    out = {(r["Country"], r["Source"]): (float(r["Total (MW)"]), r["Note"]) for _, r in t.iterrows()}
    missing = [(c, s) for c, _, _, s, _, _ in NATIONAL_PV_WITHHELD if (c, s) not in out]
    if missing:
        raise ValueError(f"{path}: no figure for {missing}")
    return out


def national_pv_entries(inputs: Path | None = None) -> list[tuple]:
    """NATIONAL_PV and the NATIONAL_PV_WITHHELD figures (read_withheld_inputs), in NATIONAL_PV's form."""
    values = read_withheld_inputs(inputs)
    withheld = [(c, *values[(c, s)][:1], as_of, basis, s, url, licence, values[(c, s)][1])
                for c, as_of, basis, s, url, licence in NATIONAL_PV_WITHHELD]
    return list(NATIONAL_PV) + withheld


def national_pv_2025_rows(date: str = NATIONAL_PV_DATE, inputs: Path | None = None) -> list:
    """One row per NATIONAL_PV entry and NATIONAL_PV_WITHHELD figure (rooftop PV included; basis as
    stated)."""
    out = []
    for country, mw, as_of, basis, source, url, licence, note in national_pv_entries(inputs):
        if licence == "not stated":
            licence = NOT_STATED_LICENCE
        out.append(_row(country, LAST_YEAR, as_of, None, None, mw, source, url, date, licence,
                        f"{note}; {wind_fleet.ROOFTOP_INCLUDED}: yes", basis))
    return out


def lithuania_rows(path: Path) -> list:
    out = []
    got = _retrieved(path.parent, path.name)
    for name in fetch_util.xlsx_sheet_names(path):
        if not name.isdigit() or int(name) > LAST_YEAR:
            continue
        for r in fetch_util.read_xlsx(path, name):
            labels = [v for v in r if isinstance(v, str)]
            if labels and labels[0].strip().rstrip(":") == "Vėjo elektrinės":
                nums = [v for v in r if isinstance(v, float)]
                if nums:
                    out.append(_row("Lithuania", int(name), f"{name}-12-31", None, None, nums[-1], "Litgrid",
                                    "https://www.litgrid.eu/wp-content/uploads/2026/10/Irengtosios-galios-nuo-2015.xlsx",
                                    got, NOT_STATED_LICENCE,
                                    "Litgrid installed capacity, last quarter given in the year's sheet"))
                break
    return out


def norway_zone_rows(path: Path) -> list:
    nve = pd.read_csv(path, sep=";", encoding="latin1", decimal=",")
    zone = "NO" + nve["ElspotomraadeNummer"].astype(int).astype(str)
    mw = nve.groupby(zone)["InstallertEffekt_MW"].sum()
    modified = dt.date.fromtimestamp(path.stat().st_mtime).isoformat()
    out = []
    for z in ("NO1", "NO2", "NO3", "NO4", "NO5"):
        value = float(mw.get(z, 0.0))
        expected = NVE_ZONES_EXPECTED[z]
        # The research values are rounded to 0.1 MW.
        check = "re-checked" if abs(value - expected) <= 0.051 else f"research summary said {expected}"
        row = _row("Norway", 2025, "2025-12-31", None, None, value, "NVE", "https://www.nve.no/ (config.NVE_WIND_PLANTS_CSV)",
                   modified, "NLOD",
                   f"NVE list of wind power plants in operation, file modified {modified}, taken as end-2025; "
                   f"{len(nve)} plants, {mw.sum():.1f} MW in all zones; {check}; zone total = sum of the "
                   f"listed plants' InstallertEffekt_MW by ElspotomraadeNummer ({DERIVED_MARK})")
        row["Area"] = z
        out.append(row)
    return out


def national_rows(root: Path, date: str) -> list:
    parsed: dict[str, list] = {}
    se_dir = root / "SE" / "energimyndigheten" / date
    if (se_dir / "EN0105_5.json").is_file():
        parsed["Sweden"] = sweden_rows(se_dir)
    for country, (group, source, filename), parser in (
        ("Denmark", ("DK", "ens_energistatistik", "energistatistik_2025.xlsx"), denmark_rows),
        ("United Kingdom", ("UK", "desnz_et61", "ET_6.1_SEP_26.xlsx"), uk_rows),
        ("Lithuania", ("LT", "litgrid", "Irengtosios-galios-nuo-2015.xlsx"), lithuania_rows),
    ):
        path = root / group / source / date / filename
        if path.is_file():
            parsed[country] = parser(path)
    out = []
    for country, on, off, tot, as_of, source, url, licence, note in NATIONAL_WIND:
        year = LAST_YEAR
        if country in parsed:
            series = [r for r in parsed[country] if r["Area"] == COUNTRIES[country][0]]
            r25 = next((r for r in series if r["Year"] == year), None)
            if r25 is None:
                raise ValueError(f"{country}: parsed series has no {year} value")
            given = tot if tot is not None else (on or 0) + (off or 0)
            if abs(r25["Total (MW)"] - given) > 0.5:
                raise ValueError(f"{country}: file gives {r25['Total (MW)']} MW for {year}, table says {given}")
            for r in parsed[country]:
                r["Note"] += f"; {year} value re-checked against the research table ({given} MW)" if (
                    r["Year"] == year and r["Area"] == COUNTRIES[country][0]) else ""
            out.extend(parsed[country])
            continue
        if licence == "not stated":
            licence = NOT_STATED_LICENCE
        elif licence == REE_TERMS:
            licence = ree_licence(REE_WIND_ATTRIBUTION)
        if tot is not None and (on is not None or off is not None):
            note = f"{note}; {GIVEN_TOTAL}"
        out.append(_row(country, year, as_of, on, off, tot, source, url, date, licence, note))
    return out


def build(date: str, root: Path | None = None, nve_csv: Path | None = None,
          eurostat_pv_date: str | None = None, entsoe_api_date: str | None = None,
          it_date: str | None = None, eurostat_wind_date: str | None = None,
          national_pv_date: str | None = None,
          withheld_inputs: Path | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Both tables. entsoe_api_date: the A68 snapshot (default ENTSOE_API_DATE; "" for none);
    it_date: the Italian snapshot (Terna, Eurostat IT; default IT_DATE); eurostat_wind_date: the
    all-country Eurostat wind snapshot (default EUROSTAT_WIND_DATE; "" for none); national_pv_date:
    the retrieval date of the NATIONAL_PV figures (default NATIONAL_PV_DATE); withheld_inputs: the
    NATIONAL_PV_WITHHELD figures (default config.OFFICIAL_WITHHELD_INPUTS_CSV)."""
    root = Path(config.FLEET_REGISTER_DIR if root is None else root)
    ec_wind, ec_pv = energy_charts_rows(root / OFFICIAL_GROUP / EC_DIR / date)
    en_wind, en_pv = entsoe_rows(root / OFFICIAL_GROUP / ENTSOE_DIR / date)
    es_wind, es_pv = eurostat_rows(root / OFFICIAL_GROUP / EUROSTAT_DIR / date)
    wind_date = EUROSTAT_WIND_DATE if eurostat_wind_date is None else eurostat_wind_date
    es_wind_all = eurostat_wind_rows(root / OFFICIAL_GROUP / EUROSTAT_WIND_DIR / wind_date) if wind_date else []
    api_date = ENTSOE_API_DATE if entsoe_api_date is None else entsoe_api_date
    a68_wind, a68_pv = entsoe_a68_rows(root / OFFICIAL_GROUP / ENTSOE_API_DIR / api_date) if api_date else ([], [])
    nat = national_rows(root, date) + agee_rows(root, date) + spain_wind_rows(root, date)
    it_wind, it_pv = italy_rows(root, it_date or IT_DATE)
    nve_csv = Path(config.NVE_WIND_PLANTS_CSV if nve_csv is None else nve_csv)
    zones = norway_zone_rows(nve_csv) if nve_csv.is_file() else []
    key = ["Country", "Area", "Year", "Source", "As of"]
    wind = pd.DataFrame(_mark_wind_outliers(nat + it_wind + zones + ec_wind + en_wind + es_wind + es_wind_all
                                            + a68_wind),
                        columns=COLUMNS).sort_values(key).reset_index(drop=True)
    wind[BASIS_COL] = ""
    es_pv_all = eurostat_pv_rows(root / OFFICIAL_GROUP / EUROSTAT_DIR / (eurostat_pv_date or EUROSTAT_PV_DATE))
    pv_rows = _mark_pv_outliers(national_pv_rows(root, date) + spain_pv_rows(root, date) + it_pv + ec_pv + en_pv
                                + es_pv + es_pv_all + a68_pv + national_pv_2025_rows(national_pv_date or NATIONAL_PV_DATE, withheld_inputs))
    pv_rows = mark_basis(_mark_italy_partial_pv(pv_rows))
    pv = pd.DataFrame(pv_rows, columns=COLUMNS).sort_values(key).reset_index(drop=True)
    return mark_redistributable(wind), mark_redistributable(pv)


# Sources whose terms forbid redistribution (step 6c, 2026-12-06): their rows are only in the full
# tables outside git (targets, residual, QA), never in data/ or the release (step 9). Terna: personal,
# non-commercial use only (Emil's decision). ENTSO-E NGC: the ENTSO-E website terms allow download for
# personal, non-commercial use only and need written permission for any distribution (no licence on
# the files or the Power Statistics page). Every other source's licence or terms allow publication
# with attribution, or state none (single published aggregate figures; Emil's decision of 2026-12-06).
NOT_REDISTRIBUTABLE = {
    SOURCE_TERNA: "Terna's legal notes: personal, non-commercial use only",
    ENTSOE_SOURCE: "ENTSO-E website terms: personal, non-commercial download only; written permission for distribution",
    **NOT_REDISTRIBUTABLE_PV,   # step 7: Hungary's and Ireland's end-2025 PV (targets only)
}


def mark_redistributable(table: pd.DataFrame) -> pd.DataFrame:
    """Set the Redistributable column: "no" for the sources in NOT_REDISTRIBUTABLE, else "yes"."""
    table = table.copy()
    table[REDISTRIBUTABLE_COL] = np.where(table["Source"].isin(list(NOT_REDISTRIBUTABLE)), NO, YES)
    return table[COLUMNS]


def redistributable_rows(table: pd.DataFrame) -> pd.DataFrame:
    """The rows that may be published (Redistributable = yes). Fails on a missing column or a value
    other than yes / no, so a table without the decision is never published."""
    if REDISTRIBUTABLE_COL not in table.columns:
        raise ValueError(f"no {REDISTRIBUTABLE_COL} column")
    v = table[REDISTRIBUTABLE_COL].astype(str).str.strip()
    bad = ~v.isin([YES, NO])
    if bad.any():
        raise ValueError(f"{REDISTRIBUTABLE_COL} must be yes or no: {sorted(set(v[bad]))[:5]}")
    return table[v == YES]


RELEASE_REQUIRED = ("Source", "URL", "Retrieved", "Licence", REDISTRIBUTABLE_COL)


def release_problems(table: pd.DataFrame) -> list[str]:
    """Rows that cannot be published as they are: an empty Source, URL, Retrieved, Licence or
    Redistributable, a Redistributable other than yes / no, a source of NOT_REDISTRIBUTABLE marked
    yes, or a derived value without a Note (a Total computed from onshore and offshore)."""
    out = []
    for col in RELEASE_REQUIRED:
        if col not in table.columns:
            out.append(f"no {col} column")
            continue
        bad = table[table[col].isna() | (table[col].astype(str).str.strip() == "")]
        out += [f"{r['Area']} {r['Year']} {r['Source']}: empty {col}" for _, r in bad.iterrows()]
    if REDISTRIBUTABLE_COL in table.columns:
        v = table[REDISTRIBUTABLE_COL].astype(str).str.strip()
        bad = table[~v.isin([YES, NO]) & table[REDISTRIBUTABLE_COL].notna()]
        out += [f"{r['Area']} {r['Year']} {r['Source']}: {REDISTRIBUTABLE_COL} not yes/no" for _, r in bad.iterrows()]
        bad = table[table["Source"].isin(list(NOT_REDISTRIBUTABLE)) & (v != NO)]
        out += [f"{r['Area']} {r['Year']} {r['Source']}: may not be redistributed" for _, r in bad.iterrows()]
    note = table["Note"].fillna("").astype(str)
    split = table["Onshore (MW)"].notna() | table["Offshore (MW)"].notna()
    bad = table[split & table["Total (MW)"].notna() & ~note.str.contains(f"{DERIVED_MARK}|{GIVEN_MARK}", regex=True)]
    out += [f"{r['Area']} {r['Year']} {r['Source']}: Total not marked as given or computed" for _, r in bad.iterrows()]
    return out


README_PATH = Path(__file__).resolve().parents[1] / "data" / "official_capacity_README.md"


def withheld_value_problems(wind: pd.DataFrame, pv: pd.DataFrame, readme: Path | None = README_PATH) -> list[str]:
    """Values of rows marked Redistributable = no that the release would still contain (step 8): in
    the README (data/official_capacity_README.md, copied unchanged into the release) or in the
    published copies of the tables (their redistributable rows, e.g. in a Note). See
    scripts/withheld_values.py."""
    import tempfile

    import withheld_values

    with tempfile.TemporaryDirectory() as tmp:
        full, texts = [], []
        for name, table in (("official_wind_capacity.csv", wind), ("official_pv_capacity.csv", pv)):
            fp = Path(tmp) / f"full_{name}"
            table.to_csv(fp, index=False, encoding="utf-8", lineterminator="\n")
            full.append(fp)
            pub = Path(tmp) / name
            redistributable_rows(table).to_csv(pub, index=False, encoding="utf-8", lineterminator="\n")
            texts.append(pub)
        if readme is not None and Path(readme).is_file():
            texts.append(Path(readme))
        return withheld_values.check_release_texts(texts, full)


def write_csv(table: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(path, index=False, encoding="utf-8", lineterminator="\n")
    wind_fleet.read_official(path)  # validates columns, dates and keys
    print(f"Wrote {len(table)} rows to {path}", flush=True)


def full_tables_folder(tables_date: str, full_out: Path | None = None) -> Path:
    """The new dated folder of the full tables: full_out, else <official_tables.full_root()>/<tables_date>.
    Refuses a folder that already holds a full table (never overwritten)."""
    import official_tables

    folder = Path(full_out) if full_out is not None else official_tables.full_root() / tables_date
    existing = [n for n in official_tables.FULL_NAMES.values() if (folder / n).exists()]
    if existing:
        raise SystemExit(f"{folder} already holds {existing}: the full tables are never overwritten; pass another "
                         "--tables-date or --full-out")
    return folder


def write_tables(wind: pd.DataFrame, pv: pd.DataFrame, folder: Path, wind_out: Path, pv_out: Path) -> None:
    """The full tables to folder (outside git) and the filtered ones (Redistributable = yes) to
    wind_out / pv_out (data/ in the repository)."""
    import official_tables

    for kind, table in ((official_tables.WIND, wind), (official_tables.PV, pv)):
        write_csv(table, folder / official_tables.FULL_NAMES[kind])
    for table, out in ((wind, wind_out), (pv, pv_out)):
        write_csv(redistributable_rows(table), Path(out))


FETCHERS = ("entsoe", "entsoe_archives", "energy_charts", "sweden", "national", "eurostat", "eurostat_pv",
            "entsoe_api", "eurostat_wind", "national_pv")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--date", default=fetch_util.today(), help="snapshot date (default: today)")
    parser.add_argument("--root", type=Path, default=None, help="register root (default: config.FLEET_REGISTER_DIR)")
    parser.add_argument("--fetch-only", action="store_true")
    parser.add_argument("--no-fetch", action="store_true")
    parser.add_argument("--only", nargs="+", choices=FETCHERS, help="fetch only these groups")
    parser.add_argument("--curl", action="store_true", help="download with the system curl")
    parser.add_argument("--nve", type=Path, default=None, help="NVE plant list (default: config.NVE_WIND_PLANTS_CSV)")
    parser.add_argument("--wind-out", type=Path, default=config.OFFICIAL_WIND_CAPACITY_CSV,
                        help="filtered wind table, rows with Redistributable = yes (default: data/ in the repository)")
    parser.add_argument("--pv-out", type=Path, default=config.OFFICIAL_PV_CAPACITY_CSV,
                        help="filtered PV table, rows with Redistributable = yes (default: data/ in the repository)")
    parser.add_argument("--tables-date", default=fetch_util.today(),
                        help="dated folder of the full tables under config.OFFICIAL_CAPACITY_FULL_DIR (or "
                             f"${config.OFFICIAL_CAPACITY_FULL_ENV}); default: today. Never overwritten")
    parser.add_argument("--full-out", type=Path, default=None,
                        help="write the full tables to this new folder instead (outside git)")
    parser.add_argument("--withheld-inputs", type=Path, default=None,
                        help="the withheld national PV figures (default: config.OFFICIAL_WITHHELD_INPUTS_CSV)")
    parser.add_argument("--eurostat-pv-date", default=EUROSTAT_PV_DATE,
                        help=f"snapshot of the all-country Eurostat PV files (default: {EUROSTAT_PV_DATE})")
    parser.add_argument("--entsoe-api-date", default=ENTSOE_API_DATE,
                        help=f"snapshot of the ENTSO-E A68 files (default: {ENTSOE_API_DATE}); token from "
                             f"{ENTSOE_API_ENV}")
    parser.add_argument("--eurostat-wind-date", default=EUROSTAT_WIND_DATE,
                        help=f"snapshot of the all-country Eurostat wind files (default: {EUROSTAT_WIND_DATE})")
    parser.add_argument("--national-pv-date", default=NATIONAL_PV_DATE,
                        help=f"snapshot date of the national end-2025 PV files (default: {NATIONAL_PV_DATE})")
    parser.add_argument("--it-date", default=IT_DATE,
                        help=f"snapshot of the Italian files (scripts/fetch_it_registers.py; default: {IT_DATE})")
    parser.add_argument("--check-release", action="store_true",
                        help="fail if a row lacks Source, URL, Retrieved, Licence or Redistributable (yes/no), "
                             "or a computed Total its Note, or if the README or a published copy of the tables "
                             "contains a value of a row marked Redistributable = no")
    args = parser.parse_args(argv)
    if not args.no_fetch:
        todo = set(args.only or FETCHERS)
        if "entsoe" in todo:
            fetch_entsoe(args.date, args.root, args.curl)
        if "entsoe_archives" in todo:
            fetch_entsoe_archives(args.date, args.root, args.curl)
        if "sweden" in todo:
            fetch_sweden(args.date, args.root)
        if "national" in todo:
            fetch_national(args.date, args.root, args.curl)
        if "eurostat" in todo:
            fetch_eurostat(args.date, args.root, args.curl)
        if "eurostat_pv" in todo:
            fetch_eurostat_pv(args.eurostat_pv_date, args.root, args.curl)
        if "entsoe_api" in todo:
            fetch_entsoe_api(args.entsoe_api_date, args.root)
        if "eurostat_wind" in todo:
            fetch_eurostat_wind(args.eurostat_wind_date, args.root, args.curl)
        if "national_pv" in todo:
            fetch_national_pv(args.national_pv_date, args.root, args.curl)
        if "energy_charts" in todo:
            fetch_energy_charts(args.date, root=args.root, use_curl=args.curl)
    if args.fetch_only:
        return
    folder = full_tables_folder(args.tables_date, args.full_out)
    wind, pv = build(args.date, args.root, args.nve, args.eurostat_pv_date, args.entsoe_api_date, args.it_date,
                     eurostat_wind_date=args.eurostat_wind_date, national_pv_date=args.national_pv_date,
                     withheld_inputs=args.withheld_inputs)
    problems = release_problems(wind) + release_problems(pv) + withheld_value_problems(wind, pv)
    for p in problems[:20]:
        print(f"release check: {p}", flush=True)
    if problems and args.check_release:
        raise SystemExit(f"{len(problems)} rows fail the release check")
    write_tables(wind, pv, folder, args.wind_out, args.pv_out)


if __name__ == "__main__":
    main()
