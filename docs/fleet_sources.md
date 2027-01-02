# Fleet sources

Where the wind and PV farm lists come from, under which licence, and what each country's fleet is
checked against. The research behind the per-country plans was done on 5 December 2026 (four
research agents checked national registers against GEM; summary kept outside this repository).
Germany is **implemented** from the Marktstammdatenregister (wind and PV,
`config.WIND_FLEET_SOURCES["Germany"] = config.PV_FLEET_SOURCES["Germany"] = "mastr"`; see
[Germany](#germany-mastr)). France onshore wind is **implemented** from Géorisques
(`config.WIND_FLEET_SOURCES["France"] = "georisques"`, replace + supplement; see
[France](#france-géorisques)). Spain wind is **patched** from Electra through the correction list
(see [Spain](#spain-electra-patch)). PV in Spain and France is assessed, not changed (see
[PV in Spain and France](#pv-in-spain-and-france-assessment)). Wind in the United Kingdom (REPD),
Sweden (Vindbrukskollen, onshore), Denmark (ENS Stamdataregister, **not redistributed**) and Norway
(NVE) is **implemented** (see [United Kingdom](#united-kingdom-repd), [Sweden](#sweden-vindbrukskollen),
[Denmark](#denmark-ens-stamdataregister-not-redistributed), [Norway](#norway-nve)); UK PV from REPD
is registered but off. Every other country below is **planned** and uses GEM.

## How a source is switched on

- `fleet_sources.py` defines the standard farm table (GEM columns plus Start date, End date, Hub
  height (m), Rotor diameter (m), Turbine model, Number of turbines, Source, Source ID; PV also
  Capacity (MWac) and Capacity (MWp)). See its module docstring.
- A loader is registered as a `FleetSource` (name, kind, load function, ID prefix such as
  `MASTR:`, and for wind the installation types it covers). `config.WIND_FLEET_SOURCES`
  (`{"Germany": "mastr", "France": "georisques", "United Kingdom": "repd", "Sweden": "vbk",
  "Denmark": "ens", "Norway": "nve"}`) then replaces that country's GEM rows of the covered types
  with the loader's rows; GEM rows of other types stay. The correction list and the exclusion list
  name GEM rows, so they are applied to GEM **before** the replacement (since the Norway switch:
  Norway's 11 corrections and 2 exclusions would otherwise refer to rows already replaced); a GEM
  supplement then sees corrected rows and never an excluded one. Bidding zones are added after the
  replacement.
- A source whose terms allow use but not redistribution sets `redistributable=False` (Denmark,
  ENS): its rows feed the modelled series, but published per-farm outputs show them only in
  aggregate (`fleet_sources.published_farm_table`, `published_coordinates`; see
  [Denmark](#denmark-ens-stamdataregister-not-redistributed)).
- **Replace + supplement**: a source may also set `FleetSource.supplement`
  (`fleet_sources.GemSupplement`). The replaced GEM rows that are dated and match no source row
  are then kept, with Source "GEM 2026-02 (not in <label>)". A GEM row matches when a set of at
  most 6 source rows within 5 km sums to its capacity within ±30 % (also tested for the summed
  dated rows of its project, so a farm split into phases matches one park). Source rows that ended
  without a start take no part. Source rows that never operated (planned, authorised, under
  construction: no start) match only GEM rows with a Start year of `unbuilt_from_year` (2023) or
  later, which GEM may list before the register shows them built (step 8; before, an unbuilt park
  cancelled any dated GEM farm within 5 km, e.g. La Voie Sacrée, 54 MW, 2007, next to a planned
  park). Used by France and the United Kingdom (offshore radius
  25 km: `offshore_radius_km`). Sweden uses two more options: `before_year` (only GEM rows
  starting before it are candidates) and `presence_km` with `points` (a candidate is matched when
  any of the register's built turbines lies within that distance, no capacity test).
- The correction list (`data/wind_fleet_corrections.csv`) can set Start year, Status, Retired
  year and End date (YYYY-MM-DD). Years and ends are only filled where the row has none; an
  existing value is never overwritten (warning).
- `wind_fleet.in_operation(df, year, month)` decides which rows are in operation, from start and
  end dates where a source has them and from start and retired years otherwise.

## Licence rule

Only registers with an explicit open licence are used. Each register's licence and the page where
it is stated are listed below and recorded in each snapshot's MANIFEST.json. The licence column
of the per-country tables is taken from the 5 December research; it is re-checked at the first
download of each register and the page is recorded then.

**Not used:**

| Source | Why |
|---|---|
| INEGI/APREN e2p (Portugal) | CC BY-NC-ND 3.0. Portugal stays GEM only. |
| Paid sources (e.g. commercial turbine databases) | Not open. |

**Checked by Emil on 5 December 2026** (no licence stated on the source; terms confirmed):

| Source | Country | Terms |
|---|---|---|
| ENS Stamdataregister for vindkraftværker | DK | May be used for farm capacities and for quality checks, as long as the exact data are not redistributed. **Published outputs must not reproduce the register's per-farm or per-turbine data** (no farm list, per-farm metadata or per-farm series built from it). |
| Litgrid capacity tables | LT | Redistributable as aggregated statistics; in the official-totals table. |
| Castilla y León wind files | ES | Suitable for redistribution. |

**Decided by Emil on 6 December 2026** (step 5c):

| Source | Country | Decision |
|---|---|---|
| AGEE-Stat (UBA), "Zeitreihen zur Entwicklung der erneuerbaren Energien in Deutschland" | DE | **CC BY 4.0.** Attribution: "Umweltbundesamt (UBA), AGEE-Stat, CC BY 4.0". Used for Germany's onshore wind at the end of 2000 and 2001 (6 097 and 8 738 MW), and from step 15 of 1990–1999; the values are unchanged. |
| ANRE lists of plants accredited for green certificates (2013–2022) | RO | **Used, cited** (no longer check only). Citation: ANRE, *Lista operatorilor economici acreditați și a centralelor electrice acreditate pentru aplicarea sistemului de promovare prin certificate verzi*, with the list's date and URL (for example the list of 28.08.2013, https://anre.ro/wp-content/uploads/2023/03/13-12-14-01-06-09Lista_Prod_E-SRE__acreditati_centrale__28.08.2013.pdf). anre.ro still states no licence, so the PDFs and the hand transcription are not redistributed. Source of six start years and one capacity ([Romania](#romania-review)). |
| Renewables Finland turbine list | FI | **Stays unused.** (The yearly national total from its PDF stays in the official-totals table as one published figure.) |
| Official-totals tables (`data/official_wind_capacity.csv`, `data/official_pv_capacity.csv`) | all | **May be published**, and are part of the Zenodo release from 1.3.0, with `data/official_capacity_README.md` (columns, conventions, attribution per source). From step 6c without the rows marked `Redistributable` = no (below). |

**Decided by Emil on 6 December 2026** (step 6c):

| Source | Country | Decision |
|---|---|---|
| Terna, "Dati statistici sull'energia elettrica in Italia" (Tabella 21, 22) | IT | **Used internally, not republished.** Terna, personal/non-commercial terms; used as a target, not redistributed; permission requested. Terna stays the source of Italy's wind targets per region (`wind_regional_scaling.py`) and of the all-PV series of Italy's distributed PV; its rows stay in the repository's official tables (`Redistributable` = no) and are left out of the published copies (`scripts/build_release_archives.py`, `write_redistributable`). The README names Terna, its URL and where to get the values. Fallback without Terna: [Italy](#italy-terna-and-gse-step-6), "Without Terna". |
| REE REData, potencia instalada, Solar fotovoltaica (with self-consumption) | ES | **Kept** as the series of Spain's rooftop PV, and redistributed: REE's terms (Aviso legal, section 5) allow academic publication of unchanged data with REE named and the date of its last update. `Redistributable` = yes; the Licence column gives the terms and "Red Eléctrica (REE), REData, https://apidatos.ree.es/es/datos/generacion/potencia-instalada-generacion, updated 2026-12-01". REE's single end-2025 wind figure gets the same terms with its page as attribution. Values derived from REE figures (`data/pv_regional_targets.csv`, Spain 2015–2024 and the months between) keep their "CERFRES estimate from REE figures" label; that file is not part of the release. |
| ENTSO-E Power Statistics, Net Generating Capacity (found in the licence check of step 6c) | all | **Not redistributed** (`Redistributable` = no), under the rule "no" for any source whose terms forbid redistribution. The files and the Power Statistics page state no licence; ENTSO-E's website terms (https://www.entsoe.eu/about/legal-and-regulatory/disclaimer, read 6 December 2026) allow download "only for non-commercial, personal use" and forbid to "distribute, ... reproduce, publish" content without ENTSO-E's written permission. Used in the QA only (no target or residual uses it), so nothing in the fleet changes. |

Every other source of the official tables has `Redistributable` = yes: an open licence (CC BY 4.0, OGL v3.0, NLOD, Licence Ouverte), ENTSO-E Transparency Platform terms (clause 5, reuse with attribution), or no licence stated for a single published aggregate figure or national statistics table (publication with attribution decided 6 December 2026). The Litgrid tables were confirmed redistributable as aggregated statistics (5 December 2026).

**Licence still unclear: not used until confirmed:**

| Source | Country | Note |
|---|---|---|
| Renewables Finland turbine list | FI | Stays unused (Emil, 6 December 2026). The yearly national total (PDF) is used in the official-totals table as one published figure. |
| IG Windkraft map | AT | The national total 4 221 MW is from IG Windkraft / WindEurope, used as a published figure. |
| HOPS monthly wind report | HR | National total used as a published figure. |
| URE Mapa OZE | PL | Wind and PV. |
| ~~ANRE lists of plants accredited for green certificates (2013–2022)~~ | RO | Moved to the decisions of 6 December 2026 above: **used, cited**. No licence stated on anre.ro, so the PDFs and the hand transcription stay in `fleet_registers/RO/anre/2026-12-05/` and are not redistributed. Five exclusions (575 MW, rows on GEM's placeholder point that OpenStreetMap cannot test) rest on ANRE's lists together with the open official totals; see [Romania](#romania-review). |

## GEM

| Tracker | Release used | Licence | Where stated |
|---|---|---|---|
| Global Wind Power Tracker | February 2026 (`Wind_data/Global-Wind-Power-Tracker-February-2026.xlsx`) | CC BY 4.0 | The file's "About" sheet: "Copyright © Global Energy Monitor. Distributed under a Creative Commons Attribution 4.0 International License." The tracker's web page shows no licence text; GEM's licence page is https://globalenergymonitor.org/creative-commons-license/. |
| Global Solar Power Tracker | February 2026 (`Solar_data/Global-Solar-Power-Tracker-February-2026.xlsx`) | CC BY 4.0, **except rows with a TZ ID** | The file's "About" sheet, same text; the tracker page (https://globalenergymonitor.org/projects/global-solar-power-tracker/) says the CC BY 4.0 licence applies. The About sheet adds: records with a "TZ ID" in Other IDs (unit/phase) come partly or fully from TransitionZero's Solar Asset Mapper (August 2025), **CC BY-NC 4.0**. |

Recommended citation (wind): "Global Energy Monitor, Global Wind Power Tracker, February 2026 release".

**TZ rows (PV, also affects v1.2.0): decided.** In the modelled countries, 6 881 utility-PV rows
carry a TZ ID ("TZ: <n>" in Other IDs); they hold 30.6 GW of the 160.4 GW PV 2025 fleet. Largest:
Spain 9.0 GW, Netherlands 3.2, Ukraine 2.7, Czech Republic 2.5, Hungary 2.5, Romania 2.3, Bulgaria
1.9 GW. Emil decided on 5 December 2026 to drop them and restore their capacity by scaling the open
rows: see [PV: TransitionZero rows removed](#pv-transitionzero-rows-removed-capacity-restored-by-scaling).
The distributed tracker has no Other IDs column.

## Download layout

New downloads go under `config.FLEET_REGISTER_DIR`
(`/Data/gfi/vindenergi/nab015/fleet_registers/`):

    fleet_registers/<cc>/<source>/<YYYY-MM-DD>/<files>
    fleet_registers/<cc>/<source>/<YYYY-MM-DD>/MANIFEST.json
    fleet_registers/official_capacity/<source>/<YYYY-MM-DD>/...

`<cc>` is the country code (DE, FR, ...); collections that cover many countries use a group name
(`official_capacity`). The date is the retrieval date. A snapshot is never changed after it is
made; a new retrieval gets a new date folder.

MANIFEST.json holds one entry per file: `file`, `url`, `retrieved` (UTC, ISO 8601), `sha256`,
`bytes`, `licence`, `licence_url`, `note` (and `post_json` for queries sent by POST; `params`,
`secret_params_removed` and `http_status` for API queries).

Credentials (the ENTSO-E API token, `securityToken`) are passed to `fetch()` as a query parameter
named in `fetch_util.SECRET_PARAMS`: they are sent, but never written to the MANIFEST (`url` and
`params` leave them out), printed, or put in an error message (`FetchError` messages carry the
redacted URL), and a response that contains the token is refused. curl is refused for such
requests, since the token would be on its command line.

`scripts/fetch_util.py` does this: `snapshot_dir()` makes the folder (mode 755), `fetch()`
downloads to a temporary name, renames when complete, records the entry, skips files already
present with a matching checksum, and honours `Retry-After` on HTTP 429/503. `use_curl=True`
downloads with the system curl (certificate verification stays on), needed for hosts whose
certificate chain Python's store cannot verify. It also has a standard-library xlsx reader
(`read_xlsx`), because the cyclone1 environment has no openpyxl.

    python scripts/fetch_util.py URL DE mastr FILE --licence "dl-de/by-2-0" --licence-url URL

## Official totals

`data/official_wind_capacity.csv` and `data/official_pv_capacity.csv` (columns Country, Area,
Year, As of, Onshore (MW), Offshore (MW), Total (MW), Source, URL, Retrieved, Licence,
Redistributable, Note) are
built by `scripts/fetch_official_capacity.py` from the snapshots below. `scripts/fleet_totals_qa.py`
compares the fleet with them (see the CHANGELOG and its output folder).

| Source | Snapshot | Licence (where stated) | Use |
|---|---|---|---|
| Energy-Charts API, Fraunhofer ISE (`/installed_power?country=xx&time_step=yearly`) | `official_capacity/energy_charts/2026-12-05/` (36 countries) | CC BY 4.0 (https://api.energy-charts.info/, section Data License) | Wind on/offshore and PV, 2002–2025, end of year (the API documentation: yearly values are installed power at the end of the labelled year). The current year is partial and not used. Ireland's values are transmission-connected wind only: marked "not used in QA". UK values stop in 2020. Norway's values look one year ahead of NVE's (2020 = 5.11 GW). |
| ENTSO-E Power Statistics, Net Generating Capacity | `official_capacity/entsoe_ngc/2026-12-05/`: yearly CSVs 2019–2025, `NGC_data-2015-2018.xlsx`, `NGC_2010-2015.xlsx` | Not stated for the files; ENTSO-E website terms at https://www.entsoe.eu/about/legal-and-regulatory/disclaimer: personal, non-commercial download only, written permission for distribution. **Not redistributed** (step 6c) | Wind on/offshore and solar. CSV values are read as 1 January of the labelled year (DE 2025 onshore within 1 % of Energy-Charts' end-2024 value); the archives as 31 December. The 2015–2018 CSV URLs return 404, so those years come from the archives. Ireland marked "not used in QA" (as Energy-Charts). |
| Energimyndigheten PxWeb EN0105_1/2/5 | `SE/energimyndigheten/2026-12-05/` | Not stated in the API | Sweden on/offshore (EN0105_5) and per elområde SE1–SE4 (EN0105_2), year-end. Fetched with curl from Windows: the host is not reachable from cyclone1. |
| DESNZ Energy Trends ET 6.1, solar photovoltaics | `UK/desnz_et61/2026-12-05/` | OGL v3.0 | UK PV (all sizes), year-end, in `official_pv_capacity.csv` (added with the REPD review). It is national, so it is the preferred UK PV value and the target that GEM's UK PV rows are scaled to after the TZ drop (before: Energy-Charts, which stops in 2020). |
| NVE wind plant list (`config.NVE_WIND_PLANTS_CSV`) | the existing NVE file (2 June 2026) | NLOD | Norway per zone NO1–NO5. |
| ENS Energistatistik 2025 (sheet Vindkapacitet) | `DK/ens_energistatistik/2026-12-05/` | Not stated | Denmark on/offshore from 1990. This is the statistics workbook, not the turbine register. |
| DESNZ Energy Trends ET 6.1 (Annual sheet) | `UK/desnz_et61/2026-12-05/` | OGL v3.0 | UK on/offshore. |
| Litgrid installed capacity since 2015 | `LT/litgrid/2026-12-05/` | Not stated; redistributable as aggregated statistics (Emil, 5 December 2026) | Lithuania, Q4 values. |
| AGEE-Stat (UBA), "Zeitreihen zur Entwicklung der erneuerbaren Energien in Deutschland", Table 4 | `DE/agee_stat/2026-12-05/` (edition September 2026) | CC BY 4.0 (Emil, 6 December 2026); attribution "Umweltbundesamt (UBA), AGEE-Stat, CC BY 4.0" | Germany onshore and offshore at the end of 1990–2001 (before Energy-Charts; 1990–1999 from step 15), for the synthetic history (`AGEE_WIND_DE`, checked against the file). Values unchanged by the licence decision. |
| ENTSO-E Transparency Platform API, installed capacity per production type (14.1.A; documentType A68, processType A33) | `official_capacity/entsoe_api/2026-12-06/` (one XML per zone and year, 2015–2026; "no data" answers kept) | ENTSO-E Transparency Platform Terms and Conditions (2018), clause 5: reuse with the ENTSO-E Transparency Platform named as the source, in good faith, without implying endorsement, respecting the primary owners' copyright; ENTSO-E's list of data free for reuse was not reachable, so whether 14.1.A is on it is **not confirmed** | Wind onshore (B19), offshore (B18) and solar (B16) per bidding zone (`ENTSOE_ZONES`; Area = SE1, NO2, DK1, IT-North, DE-LU, ...; the country code where zone and country coincide). Source "ENTSO-E Transparency, A68". **As of 1 January** of the labelled year (see below). Ranked last, so zone and country rows never replace another source's value. Step 5c; compared with the fleet by `scripts/zone_totals_qa.py`. Coverage (6 December 2026): the seven Italian zones answer "no data" in every year, so Italy is fetched as a whole (Area IT); Switzerland and Moldova give no wind or solar; SE1–SE4 only 2026; GB 2015–2021 and IE-SEM to 2024; NO5 to 2020; the Western Balkans, Kosovo and Ukraine only some years. 413 wind and 318 PV rows. |
| Eurostat nrg_inf_epcrw (net maximum capacity, `CAP_NET_ELC`), dissemination API, JSON-stat | `official_capacity/eurostat/2026-12-05/` (Romania only) | CC BY 4.0 (https://ec.europa.eu/eurostat/about-us/policies/copyright) | Romania's wind (RA300; onshore RA310 from 2017) and PV (RA420), year-end, 2008–2024. Ranked after ENTSO-E (`wind_fleet.SOURCE_RANK`), so it is preferred only where the others have no value (2008–2009). Eurostat gives 0 for missing data (wind 2023; PV 2008–2019 and 2023): every zero is marked "not used in QA". Its wind values for 2013–2015 are well above ENTSO-E's and Energy-Charts' (2014: 3 244 MW, 10–12 % above both). |
| Eurostat nrg_inf_epcrw, PV only (RA420; total and its AC / DC parts) | `official_capacity/eurostat/2026-12-06/` (35 countries: `EUROSTAT_PV_COUNTRIES`) | CC BY 4.0 | PV of every other modelled country Eurostat covers (not Switzerland), year-end 2008–2024 (2020 for Ukraine, 2019 for the UK), all installations (rooftop included); the Note gives the year's basis (AC, DC or not stated). Ranked last; zeros (missing data, e.g. Denmark 2014–2017 and 2019, Luxembourg 2018–2020) are "not used in QA". Step 5b: the official series of the distributed PV ([Distributed PV](#distributed-pv)). |
| REE REData, potencia instalada, Solar fotovoltaica (national, incl. self-consumption) | `ES/ree_redata/2026-12-05/derived/ree_pv.csv` | REE legal notice: academic publication allowed, unaltered, REE named, last update stated (not an open licence). **Kept and redistributed** with attribution "Red Eléctrica (REE), REData, <URL>, updated 2026-12-01" (Emil, 6 December 2026) | Spain's PV 2015–2025 with self-consumption; preferred for Spain (national). Step 5b. |
| Terna, "Dati statistici sull'energia elettrica in Italia" (yearbook; plants chapter), Tabella 21 (national, kW) and Tabella 22 (per region) | `IT/terna/2026-12-06/` (11 editions, data years 2009–2025; `derived/terna_capacity.csv` from `scripts/fetch_it_registers.py`) | **Not open**: Terna's legal notes allow reproduction "esclusivamente per uso personale e non commerciale" with the source cited, other uses with Terna's prior consent. Terna, personal/non-commercial terms; used as a target, not redistributed; permission requested (Emil, 6 December 2026; `Redistributable` = no) | Italy's wind and PV, gross ("potenza efficiente lorda"), 31 December: national 2009–2010 and 2013–2025, per region (Area = ISO 3166-2 code, IT-21 … IT-88) 2010, 2014, 2016–2018, 2020–2025. Step 6. |
| Eurostat nrg_inf_epcrw, Italy (RA300, RA310, RA320, RA420) | `IT/eurostat/2026-12-06/` | CC BY 4.0 | Italy's wind 2000–2024 (net; fills the years Terna's fetched editions lack). Step 6. |
| Other national end-2025 figures | DGEG (PT), Transelectrica (RO), Renewables Finland (FI), REE (ES), SDES (FR) under `<cc>/<source>/2026-12-05/`; the rest only by URL | Mostly not stated; SDES Licence Ouverte / Etalab 2.0 | One row per country, entered by hand in `NATIONAL_WIND`; the Note says whether the figure was re-checked against the downloaded file. |

Official totals are aggregate published figures, not registers. Many national publishers state
no licence; Emil decided on 6 December 2026 that the tables may be published with attribution, and
they are part of the release from 1.3.0 (`scripts/build_release_archives.py`,
`RELEASE_DATA_FILES`), with `data/official_capacity_README.md`. Every row has Source, URL, Retrieved
and Licence; a computed value says so in its Note ("computed by CERFRES": a Total summed from
onshore and offshore, a zone summed from NVE's plant list); `fetch_official_capacity.py
--check-release` fails otherwise. No per-farm data are in the tables: ENS appears only through
its national statistics workbook (Energistatistik), not the turbine register.

**Redistributable (step 6c).** Every row says `Redistributable` = yes or no
(`fetch_official_capacity.NOT_REDISTRIBUTABLE`: "no" for Terna, 218 wind and 235 PV rows, and ENTSO-E
NGC, 510 wind and 445 PV rows; see the decisions of 6 December 2026 under [Licence rule](#licence-rule)).
Published (step 8): 2 071 of 2 799 wind and 1 287 of 1 969 PV rows (withheld: Terna and NGC as
above, plus one MAVIR and one SEAI PV row).

**Withheld values stay out of git (step 9, Emil, 7 December 2026).** The repository is public, so
the "no" rows are not in it either. `fetch_official_capacity.py` writes two tables per kind: the
**full** tables (`official_{wind,pv}_capacity_full.csv`, every row) to a new dated folder outside git,
`config.OFFICIAL_CAPACITY_FULL_DIR/<date>/` (environment variable `CERFRES_OFFICIAL_FULL_DIR`;
`config.OFFICIAL_CAPACITY_FULL_DATE` pins a date, else the latest folder), and the **filtered** tables
(only "yes" rows) to `data/`. MAVIR's and SEAI's hand-entered figures come from
`config.OFFICIAL_WITHHELD_INPUTS_CSV`, next to the full tables. Every reader (pipeline, scaling,
distributed-PV residual, QA) goes through `official_tables.py`: the full tables when they exist,
else the filtered ones with a loud `FilteredTablesWarning` naming the countries whose targets change
(Italy, Hungary, Ireland) and whose preferred QA value changes (`QA_WITHOUT_WITHHELD`, measured by
running the totals QA both ways); a folder with only one full table is an error, so is a pinned date that is missing beside other
dated tables (1.3.0 also stopped when there were no full tables at all), and the totals QA
checks that wind and PV are the same kind. The release copies `data/` as it is
(`copy_release_data`; a "no" row, a difference from the full tables' "yes" rows or a withheld value
in any copied file stops it). In this document, the CHANGELOG and the README, withheld figures are
given as ratios (fleet / official), rounded, or by reference to the source's table;
`scripts/check_withheld.py` (also a pre-commit hook) and `tests/test_official_tables.py` scan every
file git would commit for the values of the current full tables.
Before copying, `withheld_values.check_release_texts` checks the README and every copied file for a
withheld value (step 8); a hit deletes the copies and stops the build, and
`fetch_official_capacity.py --check-release` runs the same check on the repository's README. The README names the withheld sources, their URL and where to get the values. Nothing
else in the release is a table of their figures: the yearly zips hold the country series, the grid and
the correction factors (Area, factors, status; no capacity), all derived from the fleet;
`data/pv_regional_targets.csv` (no Terna value; Italy's rows are Energy-Charts') and the QA folders
are not part of the release. `fetch_official_capacity.py --check-release` also fails where a source of
`NOT_REDISTRIBUTABLE` is marked yes.

**ENTSO-E A68 (step 5c).** ENTSO-E's Detailed Data Descriptions (v3r4, 14.1.A) define the value as
"the sum of installed net generation capacity (MW) per control area for all existing production
units equaling to or exceeding 1 MW", published a week before the year starts, "usually no update",
referring to "the generation capacity which is effectively installed on January 1st of the
following year". The API returns it as a one-year period from 1 January (local time). A value
labelled Y is therefore stored As of Y-01-01 and compared with the fleet on 31 December Y-1
(`wind_fleet.fleet_date`); "As of 2026-01-01" checks the 2025 fleet. The 1 MW threshold is the
definition, but what each TSO actually includes is not documented per zone, so whether a zone's
solar value includes rooftop PV is not stated (the Note says so, and the zone QA shows utility and utility + distributed). A zero after
a positive value of the same zone and type is marked "not used in QA". The zone rows keep the
country rows; they rank last (`wind_fleet.SOURCE_RANK`, `pv_distributed.SOURCE_RANK`) and the
residual PV takes only the sources listed in `config.PV_DISTRIBUTED_SERIES`, so they change no
country total used for scaling (`tests/test_entsoe_a68.py`).

PV totals come from Energy-Charts and ENTSO-E, DESNZ (UK), REE (Spain, with self-consumption),
Terna (Italy) and Eurostat. They are national totals; they include rooftop PV (Energy-Charts states it for Germany,
Eurostat for all; assumed elsewhere, as noted per row; not true for Energy-Charts' Spanish,
Portuguese and Romanian PV, which lack self-consumption or prosumers). Italy's Energy-Charts,
ENTSO-E NGC (yearly files, 2019–2025) and A68 PV follow plants of 1 MW and more and say "rooftop PV
not included" (step 6); Terna's and Eurostat's Italian PV include it. The QA therefore
compares them with utility + distributed PV as modelled: utility × the 2025 scale (constant
scale), utility + the distributed MW in operation on the day (Germany, dated MaStR table), or
utility + D(t) (official residual: equal to the official total wherever D > 0, so the QA shows the
residual countries at 1.00 by construction; step 5b).

## Wind, per country

Method: **replace** = the register becomes the farm list for the covered types (`WIND_FLEET_SOURCES`);
**patch** = GEM stays the farm list and gets start years, statuses or coordinates from the
register through `data/wind_fleet_corrections.csv`; **check only** = GEM, compared with official
totals (optionally scaled, not decided); **GEM** = GEM only.

The official total and 2025 ratio are the preferred value of the 2025 totals QA
(`fleet_totals_qa_2026-12-05`, GEM; Germany also `fleet_totals_qa_DE_2026-12-05`, MaStR).

### Replace

| Country | Planned source, publisher | URL | Licence | Fields used | Matching / grouping | Gaps | Official total (2025 ratio) | Status |
|---|---|---|---|---|---|---|---|---|
| DE | Marktstammdatenregister (MaStR) Gesamtdatenexport, Bundesnetzagentur | https://www.marktstammdatenregister.de/MaStR/Datendownload | dl-de/by-2-0 (https://www.govdata.de/dl-de/by-2-0) | see [Germany](#germany-mastr) | Turbines grouped into farm phases (Lokation, year, end, maker and type); ID prefix `MASTR:` | Turbines shut down before 2019 | BNetzA + Deutsche WindGuard 77 807 MW (MaStR 1.00; GEM was 0.63) | **implemented** (onshore and offshore) |
| FR | Géorisques, éolien terrestre (WFS: turbines and parks), Ministère de la Transition écologique; ODRÉ national register for offshore and gaps | https://www.georisques.gouv.fr/ ; https://odre.opendatasoft.com/ | Licence Ouverte / Etalab 2.0 (https://www.etalab.gouv.fr/licence-ouverte-open-licence/) | turbine points, commissioning and dismantling dates, repowering flag, model, hub height, rotor diameter | Turbines grouped by `id_parc` (deduplicate parks on it). Offshore from ODRÉ or GEM. | About 2 GW of older parks missing: GEM supplement (dated GEM rows with no Géorisques park nearby). | SDES 24 100 MW onshore (0.97 with the supplement; GEM was 0.84) | **implemented** (onshore; GEM offshore) |
| UK | Renewable Energy Planning Database (REPD), DESNZ | https://www.gov.uk/government/publications/renewable-energy-planning-database-monthly-extract | OGL v3.0 (https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/) | operational date, status, OSGB X/Y, turbine MW, number of turbines, height | One REPD row per scheme; ID prefix `REPD:`; GEM supplement (5 km onshore, 25 km offshore). | No decommissioning date, no rotor or model; schemes below 1 MW (150 kW from 2021) missing. | DESNZ ET 6.1 33 080 MW (0.99; GEM was 0.93) | **implemented** (onshore and offshore); see [United Kingdom](#united-kingdom-repd) |
| SE | Vindbrukskollen, Länsstyrelserna (layers miljötillstånd and anmälan och bygglov) | https://vbk.lansstyrelsen.se/ | CC0 1.0 (Geodataportalen metadata of both layers) | erected date (`UPPFORT`), dismantled date, SWEREF99 TM coordinates, maker, model, hub height, rotor diameter, installed MW | Turbines grouped into phases (project area, year, end, model; split above 10 km); onshore (`covers={"onshore"}`); GEM rows before 2008 with no VBK turbine within 2 km kept. | No offshore. | Energimyndigheten 18 127 MW (1.01; GEM was 0.91); zones SE1–SE4 | **implemented** (onshore; GEM offshore); see [Sweden](#sweden-vindbrukskollen) |
| NO | NVE wind power API and Vindkraft2 map service | https://api.nve.no/web/WindPowerplant/ ; https://kart.nve.no/enterprise/rest/services/Vindkraft2/MapServer | NLOD 2.0 (https://data.norge.no/nlod/no/2.0; Geonorge record ac249604-…) | turbine groups incl. out of service, dates in and out of operation, maker, type, kW; turbine points | Turbine groups merged per plant, year, end and model; ID prefix `NVE:`; no GEM supplement. | No per-group hub or rotor (plant averages). | SSB 5 063 MW (1.00); NVE zones NO1–NO5 (1.00 each) | **implemented** (onshore and offshore); see [Norway](#norway-nve) |
| DK | ENS Stamdataregister for vindkraftanlæg ("Vinddata" and "Historiske vinddata") | https://ens.dk/analyser-og-statistik/data-oversigt-over-energisektoren | no licence stated; Emil checked the terms on 5 December 2026: use for capacities and QA allowed, no redistribution of the register's data (see above) | connection and deregistration date, UTM (EPSG:25832; zone 33 on parts of Bornholm), maker, type, hub, rotor, kW, placement | Turbines grouped into phases (park number, else municipality; placement, year, end, model; split above 10 km); ID prefix `ENS:`; no GEM supplement; `redistributable=False`. | Turbines without coordinates (2 472, 29.8 MW, mostly household turbines) left out. | ENS Energistatistik 7 544 MW (0.98; GEM was 0.65) | **implemented, not redistributed**; see [Denmark](#denmark-ens-stamdataregister-not-redistributed) |
| CH | Elektrizitätsproduktionsanlagen, Bundesamt für Energie (BFE) | https://opendata.swiss/de/dataset/elektrizitatsproduktionsanlagen | opendata.swiss "BY" (open use, source must be named) | dates (not verified), EPSG:2056 coordinates, MW | Plant rows. Also PV. | About 100 MW; low priority. | Energy-Charts 109 MW (0.50; 1.00 scaled; BFE 110.76 MW) | planned; **scaled** in step 7 meanwhile |

### Patch

| Country | Planned source, publisher | URL | Licence | Fields used | Matching | Gaps | Official total (2025 ratio) | Status |
|---|---|---|---|---|---|---|---|---|
| ES | Electra (administrative register of production installations), MITECO; Castilla y León wind files | see [Spain](#spain-electra-patch) | CC BY 4.0 (Electra); Castilla y León: suitable for redistribution (Emil, 5 December 2026) | commissioning and decommissioning dates; Castilla y León adds coordinates and turbines for 7.7 GW | Names matched to GEM: 125 of 145 undated GEM rows match. No technology field: wind found by registry category and name. | No coordinates in Electra. | REE 33 274 MW (0.91 patched; 0.81 before; 1.00 with step 7) | **implemented** (start years and one end date); step 7: scaled per community to REE REData ([Step 7](#step-7-the-remaining-countries)) |
| FI | Renewables Finland turbine list | https://suomenuusiutuvat.fi/ | **licence unclear** (permission request being sent) | installation and demolition year, maker, hub, rotor | Farm name + municipality to GEM. | No coordinates. | Renewables Finland 9 433 MW (0.91; 1.00 scaled) | on hold (licence); **scaled** in step 7 |
| IE | SEAI wind farms (coordinates) + ESB Networks DSO connection list (dates) | https://data.gov.ie/ (SEAI) ; https://www.esbnetworks.ie/ | CC BY 4.0 (SEAI); ESB list not stated | coordinates (ITM), connection dates (DSO only) | Name and location to GEM. | No current list of transmission-connected farms. | EirGrid 5 095 MW (0.85; 1.00 scaled) | assessed in step 7 (SEAI CSV has no dates); **scaled** |
| AT | IG Windkraft map (inline JSON) | https://www.igwindkraft.at/ | **licence unclear** | year built, coordinates, model, hub, rotor | Location to GEM. | 2025 additions missing. | IG Windkraft / WindEurope 4 221 MW (0.73; 1.00 scaled) | on hold (licence); **scaled** in step 7 (Lower Austria's WFS, CC BY 4.0, a candidate) |
| HR | HOPS monthly wind report (PDF) | https://www.hops.hr/ | **licence unclear** | year in operation | Name to GEM. | Small. | HOPS 1 314 MW (normal 1 237.15 + trial 77 MW; step 8) (0.75; 1.00 scaled) | on hold (licence); **scaled** in step 7 |
| PL | URE Mapa OZE snapshots 2017–2026 | https://www.ure.gov.pl/ | **licence unclear** | MW per installation; dates from comparing snapshots; municipality | Municipality + MW to GEM. | No coordinates. Also PV. | Ministry of Climate 10 550 MW (0.78; 1.00 scaled) | on hold (licence); **scaled** in step 7 |
| NL | RIVM turbine WFS (yearly from 2022); Rijkswaterstaat offshore | https://www.rivm.nl/ ; https://www.rijkswaterstaat.nl/ | open (licence name to record at download) | coordinates, type, hub, rotor | Location to GEM; dates only from comparing snapshots, or GEM. | No dates. | CBS 11 765 MW (0.92; 1.00 corrected and scaled) | assessed in step 7 (no dates); GEM corrected (16 rows) and 3 rows excluded, then **scaled** |
| BE | Flanders VEKA + Mercator; Belgian Offshore Platform | https://www.vlaanderen.be/ ; https://www.belgianoffshoreplatform.be/ | to be researched | month of commissioning (Flanders), partial coordinates | Location to GEM. | Wallonia only in OpenStreetMap. | regulators + BOP 5 852 MW (0.67; 1.00 scaled) | assessed in step 7 (Flanders permits only); **scaled** |
| LU | data.public.lu turbine GeoJSON | https://data.public.lu/ | CC0 | coordinates | Location to GEM. | No dates. | ILR 231 MW (0.57; 1.00 scaled) | **scaled** in step 7 (the GeoJSON has no dates) |
| GR | Mendeley derivatives of the RAE registry | https://data.mendeley.com/ | CC BY 4.0 | coordinates; dates not verified | Location to GEM. | Gap is small. | ELETAEN 5 695 MW onshore (0.97) | planned |
| RO | GEM reviewed row by row: OpenStreetMap turbines (Overpass), Wikipedia's list of wind farms; ANRE's green-certificate lists as a check only | see [Romania](#romania-review) | ODbL 1.0 (OSM), CC BY-SA 4.0 (Wikipedia); ANRE not stated (check only) | exclusions (never built, duplicates) and start years in the two lists | Name and location (turbines within 3 and 10 km of each row) | No open per-plant register; coordinates cannot be corrected | Transelectrica 3 136 MW, 1 Jan 2026 (0.92 after; 1.55 before) | **implemented** (23 exclusions, 2 055 MW; 4 start years) |

### Check only, or GEM only

| Country | Method | Official total checked against (2025 ratio) | Note |
|---|---|---|---|
| PT | GEM only (e2p is CC BY-NC-ND) | DGEG 5 965 MW (0.97) | |
| IT | **wind regional scaling** (step 6) | Terna (1.00 after; GEM alone 0.61) | No open per-plant source. GEM + CERFRES estimate rows at GEM's farms, per region to Terna's regional totals ([Italy](#italy-terna-and-gse-step-6), `wind_regional_scaling.py`). |
| LT | **scaled** (step 7) | Litgrid 2 510 MW (0.50 → 1.00) | Litgrid 2015–2023 lag one year: not used in QA |
| LV | **scaled** (step 7) | CSP 130 MW (0.77 → 1.00) | |
| EE | check only | Statistics Estonia 712 MW (0.97) | 0.86 / 0.85 of Eurostat in 2015 / 2020, gap below 100 MW: not scaled |
| BG | **scaled** (step 7) | ESO 715 MW (0.85 → 1.00) | |
| RS | **scaled** (step 7) | Energy-Charts 1 110 MW (0.54 → 1.00) | |
| HU | check only | Energy-Charts 330 MW (0.97) | |
| CZ | **scaled** (step 7) | Energy-Charts 380 MW (0.40 → 1.00) | ERÚ 377.9 MW (check) |
| MK, CH | **scaled** (step 7) | RKE 146 MW; Energy-Charts 109 MW | |
| GR, BA, ME, UA | check only (step 7, [below](#step-7-the-remaining-countries)) | ELETAEN; Energy-Charts | Not scaled, with the reason |
| SK, SI, AL, XK, MD, CY, ÅL | GEM | Energy-Charts or ENTSO-E where available | Small or no wind; no register researched. |

## PV, per country

Same structure (`config.PV_FLEET_SOURCES`, standard table with Capacity (MWac) / (MWp)). A loader
gives MWac where the register has it, else MWp, and the Capacity Rating column says which. GEM's
distributed-PV tracker keeps its role (country totals spread on a grid). A PV source may also give
the country's distributed rows (`FleetSource.load_distributed`); they then replace GEM's
distributed row for that country (`fleet_sources.apply_distributed_sources`,
`weather_energy_monthly.load_distributed_pv_tracker`). Only MaStR (Germany) does this now.

| Country | Planned source, publisher | URL | Licence | Notes | Status |
|---|---|---|---|---|---|
| DE | MaStR (same export as wind), Bundesnetzagentur | https://www.marktstammdatenregister.de/MaStR/Datendownload | dl-de/by-2-0 | Utility: ground-mounted plants ≥ 1 MWp; distributed: every other unit, by date. See [Germany](#germany-mastr). | **implemented** |
| FR | ODRÉ national register of production installations | https://odre.opendatasoft.com/ | Licence Ouverte / Etalab 2.0 | Commune, dates; units < 36 kW aggregated. GEM has no TZ row in France. | assessed ([below](#pv-in-spain-and-france-assessment)); GEM kept |
| UK | REPD (same as wind) | see wind | OGL v3.0 | Operational ground-mounted, ground & roof and floating schemes ≥ 1 MW (`fleet_repd.load_pv`, source "repd"). Against DESNZ ET 6.1 (all sizes, with GEM's distributed row) REPD's timing is far off (mean \|1 − ratio\| 0.30 against GEM's 0.03). | registered, **off** (GEM kept); see [United Kingdom](#united-kingdom-repd) |
| ES | Electra, MITECO; REE (REData and renewables report) | see wind; https://www.ree.es/ | CC BY 4.0 (Electra); REE legal notice (academic publication with attribution, unaltered, dated) | PV by registry category b.1.1 or name; community only. 9.0 GW of GEM's Spanish PV were TZ rows. | **implemented**: TZ rows dropped, GEM's other rows scaled per community to REE × Electra timing ([below](#pv-transitionzero-rows-removed-capacity-restored-by-scaling)) |
| NL | CBS StatLine 85005NED, 84783NED | https://opendata.cbs.nl/ | CC BY 4.0 | Total panel capacity (national) × σ = 0.304 (room for GEM's distributed row), shared by province over large-scale PV (> 15 kWp, field + roof), 2019–2025; 84783NED totals and business PV for 2012–2018. | **implemented**: TZ rows dropped, GEM's other rows scaled per province |
| IT | GEM; Energy-Charts (plants of 1 MW and more) as utility target; Terna (all PV) for distributed PV | see [Italy](#italy-terna-and-gse-step-6) | CC BY 4.0 (Energy-Charts); Terna not open | No open per-plant or regional large-plant source. GEM's rows scaled to Energy-Charts' national series, shared by region by GEM's 2025 fleet (undated farms included); distributed PV = Terna's total − utility. | **implemented** (step 6) |
| PL | URE Mapa OZE | see wind | **licence unclear** | 11.6 GW. | on hold (licence) |
| DK | Energi Data Service, Energinet | https://www.energidataservice.dk/ | to be researched | GEM totals checked, unchanged (see [PV totals in SE, DK and NO](#pv-totals-in-sweden-denmark-and-norway)). | planned, to research |
| CH | BFE Elektrizitätsproduktionsanlagen | see wind | opendata.swiss BY | | planned, to research |
| others | GEM | | CC BY 4.0 (TZ ID rows, CC BY-NC 4.0, are dropped) | Countries that lost TZ rows are scaled to the national official total (or only dropped where none is usable). | GEM |

Official PV totals include rooftop PV, but GEM has no distributed-PV row for AL, BA, BE, BG, CY,
EE, HR, IE, LV, MD, ME, MK, NO, RO, RS, SI, SK, UA, XK and ÅL (scale 1). Until step 5b the QA
therefore compared utility PV only with all PV there, and the fleet looked short. Since step 5b
most of these countries take their distributed PV from the official total ([Distributed
PV](#distributed-pv)); RO, UA, XK, MD and ÅL still have none.

## Germany (MaStR)

**Status: implemented** for wind (onshore and offshore) and PV (utility and distributed).
`config.WIND_FLEET_SOURCES["Germany"] = config.PV_FLEET_SOURCES["Germany"] = "mastr"`; every German
GEM row (wind: 2 693 rows, 75 325 MW all statuses; PV: all solar-tracker rows and GEM's distributed
row) is replaced.

| | |
|---|---|
| Source | Marktstammdatenregister, Gesamtdatenexport, Bundesnetzagentur. Page: https://www.marktstammdatenregister.de/MaStR/Datendownload |
| Snapshot | `fleet_registers/DE/mastr/2026-12-05/`: `Gesamtdatenexport_20261205_26.2.zip` (schema 26.2, 3 332 166 475 bytes, sha256 `6d55c604691635cd7f7b3f2d50bb56eaed96a1a4bee35870803f2344460c456c`), downloaded from https://download.marktstammdatenregister.de/Gesamtdatenexport_20261205_26.2.zip; MANIFEST.json; derived tables in `derived/` |
| Licence | Datenlizenz Deutschland – Namensnennung – Version 2.0 (dl-de/by-2-0), https://www.govdata.de/dl-de/by-2-0, stated on the download page for each export |
| Attribution | "© Bundesnetzagentur, Marktstammdatenregister (MaStR), Datenlizenz Deutschland – Namensnennung – Version 2.0" |
| Scripts | `scripts/fetch_mastr.py` (download, conversion), `fleet_mastr.py` (loaders), `scripts/mastr_qa.py` (checks) |
| Snapshot used | the latest `<date>/derived/` with a `DERIVED.json` under `config.MASTR_DIR`, or `config.MASTR_SNAPSHOT` |

**Conversion.** `fetch_mastr.py` streams `EinheitenWind.xml`, the 68 `EinheitenSolar_*.xml`,
`Katalogwerte.xml` and `Katalogkategorien.xml` from the ZIP (UTF-16, `xml.etree.ElementTree.iterparse`)
and decodes catalogue codes. Wind keeps every field (77); PV the fields in `SOLAR_FIELDS`. Capacities
stay in kW as in MaStR. `fields.json` lists the fields seen; `summary.md` the counts below. 321 s with
two processes.

**Fields used.** Both: `EinheitMastrNummer`, `LokationMaStRNummer`, `EinheitBetriebsstatus`,
`Inbetriebnahmedatum`, `DatumEndgueltigeStilllegung`, `DatumBeginnVoruebergehendeStilllegung`,
`DatumWiederaufnahmeBetrieb`, `Bruttoleistung`, `Laengengrad`, `Breitengrad`, `Land`, `Bundesland`.
Wind also `NameWindpark`, `WindAnLandOderAufSee` (onshore/offshore; the field is not called `Lage`
in schema 26.2), `Hersteller`, `Typenbezeichnung`, `Nabenhoehe`, `Rotordurchmesser`. PV also
`ArtDerSolaranlage` (Freiflächen-, Gebäude-, steckerfertige, sonstige Solaranlage), `NameDesSolarparks`,
`Nettonennleistung` (MWac).

**Units in the export** (gross MW; PV MWp):

| Status | Wind units | Wind MW | PV units | PV MWp |
|---|---:|---:|---:|---:|
| In Betrieb | 32 386 | 84 194 | 6 560 338 | 134 250 |
| Endgültig stillgelegt | 3 204 | 3 798 | 97 097 | 454 |
| Vorübergehend stillgelegt | 88 | 45 | 8 523 | 59 |
| In Planung (left out) | 8 790 | 55 070 | 63 145 | 10 090 |

Wind offshore: 1 826 units in operation (11 764 MW) and 83 planned. "In Betrieb" includes units
commissioned in 2026 (wind 1 103 units, 7 204 MW); they are outside the 2025 fleet by their dates.

**Wind decisions** (`fleet_mastr.py` docstring):

- Phases: turbines share a phase when they share the Lokation (else the wind park name, case
  insensitive; else the unit stands alone), onshore/offshore, commissioning month (year before
  step 12, `config.WIND_PHASE_PERIOD`; see [Step 12](#step-12-turbine-data-in-the-wind-model)), end
  (date and kind) and maker and type. Groups wider than 10 km are split by k-means. Capacity = sum of
  Bruttoleistung; coordinates, hub height and rotor diameter capacity-weighted; Start date = earliest
  commissioning; End date = the common end; Turbine model = "Hersteller Typenbezeichnung"; ID
  `MASTR:<first unit>`. 17 083 phases (14 747 in operation at the end of 2025) against GEM's 2 693
  German rows (2 090); 66 % of the phases are single turbines (29 % of the MW).
- Final shutdowns end on `DatumEndgueltigeStilllegung` (status retired); 3 067 units, 3 793 MW.
- **Temporary shutdowns**: a unit temporarily shut down now ends the day before
  `DatumBeginnVoruebergehendeStilllegung` (status mothballed with an End date): 56 units, 44.6 MW,
  most of it ending 2024–2026. Units back in operation after a past shutdown (19 units, 48.5 MW)
  count as operating throughout. `TEMPORARY_SHUTDOWN = "operating"` would keep all of them.
- Dropped: planned units; units without coordinates (wind 1 230 units, 48 MW, mostly small) or with
  coordinates outside Germany's box that a lat/lon swap does not fix (4 units, 9.8 MW); units without
  capacity or commissioning date (none in this snapshot apart from planned units). All units have
  Land = Deutschland.
- (Step 12 groups by month: 20 479 German rows in the loaded wind fleet against 17 378 by year, and
  the model now also uses hub height and rotor diameter.) The power model used only position, capacity, commissioning year and on/offshore, so the phase
  count only costs runtime: the WindCalculator loop goes from 18 148 to 30 828 rows per month in
  December 2025 (×1.70 over all countries; Germany 2 090 → 14 770). A coarser grouping by 0.05° cell,
  commissioning year, end and on/offshore would give 13 403 phases (11 513 in the 2025 fleet), with a
  capacity-weighted distance of a turbine from its phase centre of 0.53 km (now 0.59 km): little
  gain, not adopted.

**PV decisions:**

- GEM's solar tracker has no German row below 1.0 MW (38 026 MW operating, nearly all MWp/dc).
  Utility PV is therefore ground-mounted units (`Freiflächensolaranlage`) grouped into plants by
  Lokation (else `NameDesSolarparks`, else the unit), commissioning year and end, split above 10 km,
  and kept where the **plant** has at least 1 MWp. A threshold on single units would drop parks split
  into units below 1 MW (35 802 instead of 36 621 MWp at the end of 2025).
- Capacity (MW) is MWp (rating "MWp/dc", as GEM's German rows); Capacity (MWac) is
  `Nettonennleistung`. The inverter field `ZugeordneteWirkleistungWechselrichter` is not used: it
  exceeds 3 × the module power for 35 838 operating units (43.5 GW), apparently watts entered as kW.
- Distributed PV is every other unit (rooftop, balcony, other, ground-mounted plants below 1 MWp,
  units without coordinates), as rows per commissioning month, end date and status
  (`FleetSource.load_distributed`). It replaces GEM's distributed row for Germany (69 482 MWac).
  `select_pv_fleet` takes the part in operation in December 2025 as the 2025 distributed total and
  turns it into one scale on the utility farms (3.225; GEM 2.835); the `_2025` series use it.
- **Per-year distributed PV** (the as-built series): see below.
- End of 2025: utility 36 621 MWp / 31 728 MWac (5 867 plants); distributed 81 480 MWp /
  73 222 MWac; total 118 101 MWp / 104 950 MWac. Energy-Charts 107 859 MW: ratio 1.09 in MWp, 0.97
  in MWac. As modelled (utility × scale) 118 111 MW.

**Per-year distributed PV.** Because MaStR's distributed table is dated, the distributed capacity
of each month is the MaStR distributed units in operation in that month (commissioning month to end
date, `wind_fleet.in_operation`). `weather_energy_monthly.asbuilt_pv_with_distributed` builds the
as-built series as utility as-built + the 2025 distributed series × (distributed MW of the month /
distributed MW of December 2025). So the capacity is the register's for the month, and the output
per MW is that of the 2025 distributed series (the one the grid spreads by population). Before,
distributed PV grew with the as-built utility fleet (as-built × scale), which was zero before 2003
and 32 312 MW instead of 39 231 MW at the end of 2015.

- Where it is used: the as-built series `pv_power_mw` and the PV factor computed from it
  (`PVCalculator`), `build_factor_qa.py` (as-built capacity), `fleet_totals_qa.py` (utility +
  distributed on the official value's date) and `scripts/de_history_qa.py`.
- Unchanged: the `_2025` series and the grid. The grid holds the 2025 fleet, so its distributed part
  stays the December 2025 total (`regenerate_distributed_grid.py`, `MonthlyRunner`; the spatial
  weights are still population). Countries whose distributed table is undated (GEM's single value,
  every other country) keep as-built × scale.
- Generic: any PV source whose `load_distributed` rows all have a Start date gets this treatment
  (`weather_energy_monthly.dated_distributed_rows`).
- Utility + distributed against Energy-Charts (31 December, MWp against Energy-Charts' total), before →
  after: 2005 0.15 → 1.07, 2010 0.50 → 1.06, 2015 0.87 → 1.06, 2020 0.85 → 1.07, 2024 1.00 → 1.09,
  2025 1.09 → 1.09. Ratios above 1 come from comparing MWp with Energy-Charts: in MWac MaStR's total
  is 0.97 of Energy-Charts' in 2025. Table B.4 of `qa/fleet_totals_qa_DE_history_2026-12-05/history_DE_qa.md`.
- **Factor.** The PV factor is computed from the as-built series including distributed PV
  (`_factor_from_asbuilt(mw_asbuilt_agg, ...)`), so Germany's PV factor falls. From the modelled
  capacity alone (no weather), mean over the months: 2015 31 483 → 38 558 MW, factor × 0.82
  (−18 %); 2020 41 484 → 52 132 MW, factor × 0.80 (−20 %). The output per MW of the distributed
  part also changes (2025 utility fleet instead of the as-built one), which needs a run with weather.
  Factors before 2015 are fallback values from the fixed factor set and do not change; the as-built
  series before 2015 now holds distributed PV from 2000 (78 MW at the end of 2000).

**Synthetic retired wind farms before 2019.** MaStR lacks most turbines shut down before it started
(2019; every unit in operation on 31 January 2019 had to be registered). Against the official
onshore capacity, MaStR is 2.5–3.1 GW short in 2000–2009 and the gap shrinks to 0.2 GW by 2018.
GEM's German rows retired before 2019 hold only 448 MW. `synthetic_history.py` adds synthetic
retired farms that close the gap; the method is generic (`FleetSource.history`, a
`SyntheticHistory`), so another register (France before 2022) can use it.

- **Gap.** G(y) = official onshore on 31 December − MaStR onshore in operation that day, 2000–2019
  (from step 15 1990–2019, with AGEE-Stat's 1990–1999; the fit and result below are step 8's, the
  step 15 fit is in "German wind 1990–1999").
  Official: Energy-Charts (from 2002; CC BY 4.0), and AGEE-Stat for 2000–2001 (UBA, "Zeitreihen zur
  Entwicklung der erneuerbaren Energien in Deutschland", Table 4, edition September 2026: 6 097 and
  8 738 MW; its 2002 value equals Energy-Charts'). The file states no licence; UBA's terms of use
  (https://www.umweltbundesamt.de/datenschutz-haftung-urheberrecht, section C) allow use of the data
  under § 12a EGovG for any purpose, including changing it and combining it with other data, with
  "Umweltbundesamt" in the source credit and changes marked. UBA's own texts and graphics are
  CC BY-NC-ND 4.0; that does not cover the data. File:
  `fleet_registers/DE/agee_stat/2026-12-05/` (MANIFEST.json); rows in
  `data/official_wind_capacity.csv` (source "AGEE-Stat (UBA)"), from
  `fetch_official_capacity.AGEE_WIND_DE`. **Offshore has no gap** (official − MaStR ≤ 0.3 MW in
  every year 2009–2019).
- **Fit.** Non-increasing least-squares fit (isotonic regression, pool-adjacent-violators) from the
  peak year on. The peak year is the one whose whole model fits G best: **2000** (2 942 MW). G is flat
  within ±130 MW from 2002 to 2009, so its largest value (3 146 MW in 2009) is noise; with 2009 as
  the peak, build would follow MaStR's commissioning up to 2009 and 2002 would be at 0.84.
- **Build and removal.** The 2 942 MW are built in 1983–2000 in proportion to MaStR's onshore
  capacity commissioned per year (all units, also those shut down since): 1995 209, 1996 181, 1997
  229, 1998 348, 1999 798, 2000 1 024 MW (1990–1994 together 152 MW). Removed: F(y−1) − F(y): 2010 84,
  2011 120, 2012 438, 2013 601, 2014 8, 2015 122, 2016 469, 2017 602, 2018 312 MW, and the rest
  (188 MW) in 2019, so no synthetic farm runs after 1 July 2019. Oldest cohorts are removed first.
  Start and end dates are 1 July. Cohorts below 5 MW join the cohort with the same removal year
  and the nearest build year (1983–1990, 5.5 MW, go to 1991).
- **Places.** Cells of 0.25°, weighted by the surviving MaStR onshore capacity (in operation in
  December 2025) commissioned before 2003; a cell's position is the capacity-weighted mean of those
  turbines. Each cohort is cut into pieces of about 10 MW, which are placed by a low-discrepancy
  sequence over the cumulative cell weights. So every cohort is spread over the country, each cell's
  total follows its weight to within about one piece, and the row count stays near total MW / 10.
  Result: 295 rows of 7.9–13.3 MW in 219 of 557 cells (77 % of the weight). MaStR's unit table has
  no repowering field, so placing them at repowered Lokations could not be compared.
- **Attributes.** Hub height and rotor diameter: capacity-weighted means of the MaStR onshore units
  of the build year (32–72 m, 26–61 m). Start year = build year (it selects the turbine); Status
  "retired" with End date and Retired year; Installation Type "Onshore"; Source "Synthetic: MaStR gap
  to Energy-Charts"; `GEM phase ID` `SYNTH_DE:<cell>:<build>:<removal>`, e.g.
  `SYNTH_DE:53.25N7.00E:1999:2016`.
- **Pipeline.** The rows join the German MaStR rows in `fleet_sources.apply_fleet_sources`,
  behind `config.WIND_SYNTHETIC_HISTORY = {"Germany": True}`; `False` (or `history={}` in
  `load_wind_tracker`) gives the MaStR fleet alone. None of them is in the 2025 fleet, so they never
  reach the `_2025` series, the per-farm output or the grid. In the as-built loop they add up to 295
  rows per month (2005), 50 in 2018 and none from 2019.
- **Result** (onshore, 31 December, MaStR alone → with synthetic, against the official value):
  2000 0.585 → 1.068, 2001 0.685 → 1.022, 2002 0.741 → 0.987, 2005 0.833 → 0.995, 2009 0.878 →
  0.992, 2010–2018 1.000. Every year 2002–2018 is within ±2 % (largest deviation 1.3 %, 2002).
  2000–2001 are 7 % and 2 % above AGEE-Stat: the fit has one level for 2000–2009, and the build shape
  (MaStR's commissioning) is younger than the missing turbines.
- **Uncertainty.** The total per year is fixed by the official series; what is assumed is which
  turbines were missing. Build years follow MaStR's commissioning shape, but the removed turbines
  were likely older than that. Removals follow the fitted gap year by year, and the gap also takes
  in register errors (2019–2025 MaStR is still 0.06–0.19 GW below Energy-Charts; this remainder is
  not modelled). Places assume the removed turbines stood where the surviving old ones stand. A
  wrong build year changes the turbine type chosen by start year; a wrong place changes the weather
  at a 0.25° scale.
- Checks: `scripts/de_history_qa.py` (gap, fit, schedule, cohorts, rows, A.6 and B.4 tables, factor
  estimate) in `qa/fleet_totals_qa_DE_history_2026-12-05/`, with `fleet_totals_qa.py`.

**Areas.** Germany is compared with ENTSO-E area 10Y1001A1001A83F (the German control area, not
DE-LU); Luxembourg with 10YLU-CEGEDEL-NQ and keeps its GEM rows (wind 13 rows, 219 MW; PV 45 rows,
101 MW). Every German row gets area "Germany (DE)" and no MaStR row is within 2 km of a Luxembourg
row, so nothing is counted twice.

**Totals check** (`qa/fleet_totals_qa_DE_2026-12-05/`, `mastr_DE_qa.md`): German wind is within 1 %
of Energy-Charts and BNetzA from 2016 to 2025 (2025: 77 763 MW against 77 807 MW, ratio 1.00; GEM
0.63).

**Known gaps:**

- **Before 2019.** MaStR alone is short (2002 0.74, 2005 0.83, 2010 0.89, 2015 0.96 of the official
  onshore value); closed by the synthetic retired farms above (flag
  `config.WIND_SYNTHETIC_HISTORY`), which are estimates of totals, not individual turbines.
- Units without coordinates (wind 48 MW; PV 46 352 MWp, nearly all small rooftop units, which go to
  distributed PV).
- Temporary shutdowns as above; gaps between a past shutdown and resumption are not modelled.
- Distributed PV in the as-built series follows MaStR's dates, but its output per MW is that of the
  2025 distributed series (the 2025 utility fleet's), not of the rooftops of that year.

## Spain (Electra, patch)

**Status: implemented as a patch.** GEM stays Spain's farm list. 116 start years and 1 end date
from Electra are in `data/wind_fleet_corrections.csv` (Source "MITECO Electra 2026-12-05"; the Note
gives the Electra name, registry number, kW and date). Nothing else changes.

| | |
|---|---|
| Electra | Registro administrativo de instalaciones de producción de energía eléctrica, MITECO. Catalogue: https://catalogo.datosabiertos.miteco.gob.es/catalogo/dataset/99675f6c-d6ed-4aba-9de3-72a925d418bc (licence "Creative Commons Attribution 4.0" on the page and in `package_show.json`). Files: https://energia.serviciosmin.gob.es/Electra/descargarExcelProduccion.aspx (`electra_produccion.xlsx`, 5 266 348 bytes, sha256 `601b7df37550091f…`), …/descargarCSVProduccion.aspx (`electra_produccion.csv`). |
| Castilla y León | Junta de Castilla y León, parques eólicos: https://energia.jcyl.es/web/es/energias-renovables-ordenacion-energetica/parques-eolicos-castilla-leon.html. `parques_eolicos_en_funcionamiento_20251231.xlsx` (287 farms, 7 746 MW at 31/12/2025), `en_servicio_PE_20251104.zip` (shapefile of 4 793 turbines, EPSG:25830). No licence on the page; redistribution confirmed by Emil on 5 December 2026. |
| Snapshots | `fleet_registers/ES/electra/2026-12-05/`, `fleet_registers/ES/jcyl/2026-12-05/` (MANIFEST.json each; derived tables in `derived/`). The MITECO catalogue's certificate chain cannot be verified on cyclone1: the catalogue page and `package_show.json` were fetched with curl on Windows and recorded with `fetch_util.record`. |
| Attribution | "Fuente: Ministerio para la Transición Ecológica y el Reto Demográfico, Registro administrativo de instalaciones de producción de energía eléctrica (Electra), CC BY 4.0"; "Junta de Castilla y León, Parques eólicos en funcionamiento". |
| Scripts | `scripts/fetch_es_registers.py` (download, conversion; its own dBase/shapefile reader and UTM inversion), `fleet_es.py` (rules), `scripts/es_registers_qa.py` (matching, report; `--write-corrections` writes the Electra rows of the correction list) |

**Fields used.** Electra "Fases" sheet (72 554 rows): INSTALACION, POTENCIABRUTA (else
POTENCIANETA), FECHAPUESTASERVICIO, FECHABAJA, NumeroFase, NumeroRegistro, Autonomia. There is no
technology field and no coordinates.

**Wind rule** (`fleet_es.electra_wind_rule`). A row is wind if its registry number carries category
b.2 / b.2.1 / b.2.2 (a.k.a. "b21"), or, without a category, its name has a wind word (EOLIC, EOLIQ,
EOLIK, AEROGENERADOR, a leading "P.E." or "PE"); a name with another technology's word (solar,
FV, ISF, hydro, C.H., cogeneration, biomass, …; outside parentheses, and not in a name that starts
as a wind farm's) is a conflict, never wind. 2 120 rows are wind (48 334 MW, all states); 1 178
rows, 24 365 MW in service at the end of 2025. By rule (MW in service end-2025): name 15 146,
registry and name 4 769, registry only 4 450; conflicts 43 rows, 133 MW. **Precision**, in Castilla
y León (wind only list): of the 6 772 MW the rule calls wind, 5 151 MW have a CyL registry code and
1 609 MW a CyL name; 13 MW (2 rows) neither: about 99.8 %. **Recall** is lower: 24.4 GW in service
against REE's 33.3 GW, because many wind rows have neither a category nor a wind word (67.4 GW in
service is unclassified, all technologies). That is why unmatched GEM rows are also tried against
unclassified rows (below). Borderline names: "PLANTA FOTOVOLTAICA EL ROBLEDO … EÓLICA SL",
"PARQUE EOLICO CASTILLO DE GARCIMUÑOZ" with category b.1.1, CRUZ DE HIERRO and VILLACASTÍN with
"HIB b.1.1" (PV hybridisation of wind farms), "APROVECHAMIENTO HIDROEÓLICO DE EL HIERRO" (11.5 MW).

**Names** (`fleet_es.normalize_name`): accents, case, "P.E.", "PARQUE EÓLICO", "WIND FARM",
company suffixes, parentheses and Aragón's " DE 49,5 MW DE … EN …" tails are dropped; the phase is
read from "FASE n", "nª FASE", a trailing roman or arabic number, "VII A" (→ 7A) and AMPLIACIÓN
(→ A). Registry numbers are compared without spaces, leading zeros and trailing dots
(`registry_key`). Cancelled registrations ("CANCELADO", "ANULADO", …) are left out.

**Matching** (`fleet_es.match_gem`). GEM's State/Province (else province) gives the community;
GEM has it for every undated row but one (Torre Miró), so Natural Earth was not needed. Candidates:
Electra bases of the same community with name similarity ≥ 0.88, among wind rows first, else among
unclassified rows. Per candidate, the phase subsets (GEM phase → Electra phase by name, NumeroFase,
rows without a phase, all phases only where no name carries a phase, dated rows, each registry
number) are tried. Step 8 (`_closest_subset`): of the subsets whose MW is within 15 % or 1.5 MW of
GEM's, the one **closest to GEM's MW** is taken (before, the first that passed), with the subsets
chosen by the GEM phase (by name or NumeroFase) ahead of the generic ones. So one registry number of
exactly GEM's MW beats "all phases" (Iniesta: 5 MW of 2020 and 50 MW of 2024 under two numbers,
GEM 50 MW), and a phase matched by name still beats a registry number that is closer by chance
(Montes de Cierzo II, 30.8 MW, keeps GEM's phase 2; the 2026 repowering of 31.18 MW does not). The
farm's start is the earliest date of the **plant holding most of the matched MW** (`main_plant_start`;
plant = registry number, else name), no longer the earliest of any matched row. One candidate:
confident; several: the exact name, else the one whose CyL farm is in GEM's province; else ambiguous.
Start years changed by step 8 (`data/wind_fleet_corrections.csv`): Iniesta 2020 → 2024 (50 MW was
counted from 2020), La Cerradilla 2007 → 2008 (4 MW on 2007-12-13, 45.5 MW on 2008-03-06), El
Carrascal 2007 → 2008 (4 MW on 2007-12-18, 24 MW on 2008-03-06); no other correction changed. Electra
cells stored as numbers (a "." read as a decimal point, not as thousands) and dates stored as Excel
serial day numbers are read too (`_kw`, `_date`); the current snapshot is text.

**Undated operating GEM rows: 145 rows, 4 074 MW** (one is offshore floating). Confident 125
(3 588 MW), ambiguous 0, unmatched 20 (486 MW). Of the confident: 19 (563 MW) match unclassified
Electra rows; 3 (56 MW) share Electra phases with a dated GEM row (possible duplicates: Campo de
Magallón, Do Vilan, Montes de Cierzo RP2; no correction); 6 (153 MW) match Electra phases without a
date. Corrections: **116 start years (3 379 MW)** and **1 end date**: Aldeavieja's old phase
(G100000912976, 14.5 MW) has FECHABAJA 2025-08-25; its repowered 24 MW phase (…/REP) is undated in
Electra and not in GEM. An End date is written only where every matched phase has a FECHABAJA and a
commissioning date, and no phase of the same base is still in service (Catalan rows re-registered in
2002–2004 carry a FECHABAJA but no commissioning date). Largest unmatched: Lezuza 50 MW (Electra
30 MW), Cerro Pelado 48, Els Pessells 47, El Portillo 2 phase 1 45, Mirasierra 44, La Cuesta 27,
Los Castríos 26, Lanternoso 24, Las Mazorras 22, Torre Miró 4 20.7 (no community), Piletas 16,
La Muga 15, Las Lomas Uniwindet 15, Montargull Ampliación 14, Pena Alta 13 MW
(`es_undated_matches.csv`).

**Dated GEM rows** (report only, nothing changed): 729 of 868 dated operating rows match
confidently (23 317 MW). GEM − Electra start year: equal 428 rows (13 857 MW), ±1 122 rows,
±2 12 rows, ≤ −3 21 rows (597 MW), ≥ +3 13 rows (372 MW); 133 rows (3 896 MW) match Electra
phases without a date. Largest disagreements: Las Atalayas (GEM 2022, Electra 2025), Loma Gorda
(2019 vs 2009), Peña del Gato (2021 vs 2009), Páramo de Poza 1 (2002 vs 2009), Muela de Todolella 2
(2022 vs 2006); the CyL list agrees with Electra on the CyL ones (`es_dated_matches.csv`).

**Castilla y León.** 220 operating GEM rows in the region (6 916 MW); 203 matched to CyL farms
(6 389 MW; 157 by registry code through Electra, 46 by name and capacity). Distance from the GEM
point to the CyL turbine centroid: median 2.5 km, 90th percentile 12.2 km; < 1 km 66 rows, 1–2 km
24, 2–5 km 49, 5–10 km 38, ≥ 10 km 24 (765 MW). GEM puts 8 farms in the wrong province (Manzanal
340 km off, El Cerro 1 328 km, La Peñuca 309 km, El Coterejón 286 km, El Canto 205 km, Andella
186 km, Torozos 2 178 km, Las Pardas 100 km). Start years (GEM after the patch − CyL): equal 146,
±1 38, ≥ 2 years 17. **Regional replacement** (not implemented), end-of-year MW, GEM patched →
CyL turbines plus listed farms without turbines: 2000 116 → 234, 2010 4 276 → 4 639, 2020 5 734 →
6 230, 2025 6 792 → 7 635 (+843 MW). The CyL files list only farms in operation, with original
dates for repowered farms, so early years would be both too early and too low.

**Electra wind installations ≥ 10 MW in service at the end of 2025 with no GEM row** (report
only): 39 installations, 850 MW (15 in Castilla y León, 354 MW, which the CyL shapefile could
place). Largest: Las Viñas-Fuente Blanca 48.4, La Zarzuela 41.8, Alabe-Soan ampliación 41.2, La
Muñeca 40.5, Cabrerizas 40.1, Serra de Outes 33.6 MW (`es_electra_not_in_gem.csv`).

**Totals** (31 December; QA folder `fleet_totals_qa_ES_FR_2026-12-05`, `es_registers_qa.md`):

| Year | GEM before | GEM patched | Official (preferred) | Ratio |
|---|---:|---:|---:|---:|
| 2000 | 1 861 | 1 906 | – | |
| 2005 | 9 150 | 9 448 | – | |
| 2010 | 17 852 | 19 407 | ENTSO-E NGC (not redistributed) | 0.98 |
| 2015 | 20 001 | 21 686 | Energy-Charts 22 770 | 0.95 |
| 2020 | 22 802 | 25 652 | Energy-Charts 26 660 | 0.96 |
| 2024 | 26 403 | 29 713 | Energy-Charts 30 930 | 0.96 |
| 2025 | 26 941 | 30 305 | REE 33 274 (Energy-Charts 32 450) | 0.91 |

No official Spanish value before 2010 is in the table. **Remaining 2025 gap: −2 969 MW** against
REE (−2 145 MW against Energy-Charts): the 20 unmatched undated rows (486 MW), the 850 MW of
Electra farms missing from GEM, and capacity differences.

## France (Géorisques)

**Status: implemented** for onshore wind (`config.WIND_FLEET_SOURCES["France"] = "georisques"`,
`covers={"onshore"}`, with the GEM supplement). Offshore stays GEM (480 MW 2022, 1 995 MW
2024–2025).

| | |
|---|---|
| Géorisques | Base "Éolien terrestre" (OREOL), Ministère de la Transition écologique / BRGM. Page: https://www.georisques.gouv.fr/donnees/bases-de-donnees/eolien-terrestre. WFS https://mapsref.brgm.fr/wxs/georisques/georisques_dl: `eolienne_wfs` as CSV (`eolienne.csv`, 13 727 turbines, sha256 `51d6034ae8823b4b…`) and as GML in EPSG:4326 (`eolienne_4326.gml`), `parc_wfs` as CSV (`parc.csv`, one row per park and commune; sha256 `5eb98608b6d6625b…`) |
| ODRÉ | Registre national des installations de production et de stockage d'électricité (agrégé), RTE / Enedis / EDF SEI / ELD, https://odre.opendatasoft.com/: current export (title "au 30/09/2026", 143 712 records) and year-end snapshots …-311217 to …-311225 (CSV and metadata JSON) |
| Communes | geo.api.gouv.fr communes with centre (IGN Admin Express), https://geo.api.gouv.fr/decoupage-administratif (spot checks and PV assessment) |
| Licence | Licence Ouverte / Etalab 2.0 (https://www.etalab.gouv.fr/licence-ouverte-open-licence/) for all three |
| Attribution | "Géorisques, base Éolien terrestre (OREOL), Ministère de la Transition écologique / BRGM, Licence Ouverte / Etalab 2.0"; "ODRÉ, Registre national des installations de production et de stockage d'électricité, RTE, Licence Ouverte / Etalab 2.0" |
| Snapshots | `fleet_registers/FR/georisques/2026-12-05/`, `FR/odre/2026-12-05/`, `FR/geo_api_communes/2026-12-05/` (MANIFEST.json each; derived tables in `derived/`) |
| Scripts | `scripts/fetch_fr_registers.py` (download, conversion; Lambert-93 inversion for the CSV check), `fleet_georisques.py` (loader), `scripts/fr_registers_qa.py` (report) |

**Fields used.** Turbines: id_parc, puissance_mw, constructeur, reference_modele,
hauteur_mat_nacelle, diametre_rotor, the GML point. Parks: id_parc, nom_usuel, puissance_parc_mw,
etat_parc, date_mise_en_service, date_debut_demantelement, renouvellement, code_reg, communes.
The GML points and the CSV's Lambert-93 x/y agree within 0.3 m; all turbines are in EPSG:2154.

**Parks** (`fleet_georisques.park_phases`): one phase per id_parc (parc.csv deduplicated; 2 581
parks), at the capacity-weighted turbine centroid, capacity = turbine sum after the capacity rule,
Start date = date_mise_en_service, Status from etat_parc (En exploitation → operating, En
construction → construction, En attente de construction → pre-construction, En démantèlement →
retired with End date = date_debut_demantelement), capacity-weighted hub height and rotor, the model
with most MW, number of turbines, ID `GEORISQUES:<id_parc>`. Dropped: 478 parks without etat_parc
(applications under review, 8 928 MW) and 2 without turbines. Kept: operating 1 650 parks (21 891 MW;
38 commissioned in 2026), construction 69 (1 356 MW), pre-construction 358 (6 201 MW), retired 24
(309 MW).

**Capacity rule.** (1) A turbine above 8 MW, or more than twice (or less than half) its model's
rating, gets the rating (the most common MW of that maker + model over ≥ 3 turbines): 34 turbines
(turbine MW 30 238 → 29 719). (2) Where park MW and turbine sum differ by more than 20 % (13
parks), the value closer to ODRÉ's MW in the park's communes within a year of the commissioning
date is taken if it is within 20 % of it, else the one within 20 % of turbine count × model
rating, else the turbine sum. Result: turbine sum for 12 parks (Les Raffauds 2: 86.6 → 6.9 MW; Parc
de Calanhel 95.5 → 9.35; Theil Rabier 72 → 12; Rumont Beau Regard 197 → 36.4, …), park MW for Sud
Marne (163.8 MW; ODRÉ 167.1, turbines 126). Operating MW: 22 169.5 as registered → 21 890.9 (−279 MW).

**Repowering.** 127 parks are flagged renouvellement Notable (58) or Substantiel (69); 108 of them
are in the fleet (the others are applications). 21 are being
dismantled (old turbines end on the dismantling date; 287.6 MW), 10 have a dismantled park within
2 km that probably holds the old turbines (99.8 MW: history kept), and 77 (1 277 MW) have lost the
history: they count from their (new) commissioning date with their current turbines, and the old
farm is missing before that. 8 dismantled parks (115.9 MW: Omissy 2, Lislet 1, Plaine du Moulin,
Brachy, Montbéliard, Rivesaltes, Bornes de Cerqueux, Blancfosse) carry a commissioning date after
their dismantling date (overwritten by the new park): they get no start and never count.

**GEM supplement.** France's GEM onshore rows: 1 830; candidates (dated, with coordinates) 1 181
(20 272 MW); matched by row 1 053, by project 13; **kept as "GEM 2026-02 (not in Géorisques)": 115
rows, 2 068 MW** (in operation on 31 December: 2000 12 MW, 2005 67, 2010 653, 2015 919, 2020
1 497, 2025 2 068 MW). **Step 8** (unbuilt parks match only GEM rows from 2023 on): **138 rows,
2 431 MW** (2005 109, 2010 935, 2015 1 243, 2020 1 859, 2025 2 431 MW): 23 dated GEM farms that only
a never-built Géorisques park had cancelled are kept (e.g. Derval/Lusanger 16 MW 2007, Haut Chemin
20 MW 2014, Tenbonrev 15 MW 2016, Portes de Bretagne 12 MW 2006). France's wind against the
preferred official value (Eurostat to 2024, SDES 2025) goes from 0.68 to 0.74 (2005), 0.87 → 0.91
(2010), 0.91 → 0.94 (2015), 0.97 → 0.99 (2020), 1.01 → 1.02 (2024), 0.97 → 0.98 (2025); 2016, 2017
and 2023 move from check to ok, 2009 from gap to check. The UK (REPD) is unchanged: its three
supplement rows stay. Undated GEM rows are not kept (e.g. Village du Richebourg, Fontenelle-Montby,
Melle, all three in Géorisques). Largest: Choqueuse-les-Bénards 141 MW (5 Géorisques parks with
71 MW within 5 km), Hauts-Pays 78, Portes de la Côte-d'Or 54, Chemin d'Avesnes-à-Iwuy 51.6, Haut
Vannier 42, La Meuse 42, Madon et Moselle 39.6, Deux Rivières 38, Épine 36, Liéramont 35.1, Moulins
du Bois 32.4, Lomont 30, Le Langrois 28.8, Le Born et Pelouse 28.8, Pâtis-aux-Chevaux 25.2 MW. Half
of them have no Géorisques park within 5 km (farms missing from Géorisques, or GEM coordinates off);
the others have some Géorisques capacity nearby but too little for ±30 %, so part of their MW is
counted twice (upper bound in `fr_registers_qa.md`). ODRÉ spot checks: around Choqueuse ODRÉ lists
~10 MW installations at Catheux, Lavacquerie, Hétomesnil and Sommereux (2006–2021), so GEM's 141 MW
lumps a cluster; around Hauts-Pays and Portes de la Côte-d'Or ODRÉ has 38 MW (2020) and 25 MW (2015)
within 10 km against GEM's 78 and 54 MW.

**Spot checks.** Village du Richebourg: Géorisques 92.4 MW, 22 × Vestas V150-4.2MW, 2022-05-01, at
48.645 N 4.058 E (communes Salon, Villiers-Herbisse; plus Richebourg II 16.8 MW); GEM has both
phases undated at 50.58 N 2.75 E, 235 km off; ODRÉ lists the PDLs in Salon commissioned in late
2021. Fontenelle-Montby: Géorisques "Energies du Plateau Central" 35.8 MW (13 × GE 2.75-120,
2017-04-01) and "… 2" 44.0 MW (16 × GE 2.75-120, 2017-03-01); GEM one undated 56 MW row 1.9 km
away; ODRÉ lists 11.1 MW and 8.3 MW delivery points 2016–2017. Melle: Géorisques has five operating
parks in Melle and neighbours (La Tourette 13.8, Lusseray-Paizay le Tort 14.0, Le Teillat 9.4, St
Martin lès Melle 12.0, La Tourette 2 9.4 MW; 2009–2018) plus Les Raffauds 2 (6.9 MW) = 65.5 MW;
GEM has one undated 54.3 MW row.

**Totals**, onshore, 31 December (`fr_registers_qa.md`):

| Year | GEM | Géorisques only | Géorisques + supplement | Official | ODRÉ snapshot | Ratio |
|---|---:|---:|---:|---:|---:|---:|
| 2000 | 23 | 9 | 21 | – | – | |
| 2005 | 598 | 404 | 471 | – | – | |
| 2010 | 5 744 | 4 462 | 5 115 | ENTSO-E NGC (total) | – | 0.91 |
| 2015 | 9 830 | 8 481 | 9 400 | EC 11 760; ENTSO-E NGC | – | 0.80 / 0.91 |
| 2017 | 13 220 | 11 524 | 12 590 | EC 12 520; ENTSO-E NGC | 5 798 | 1.01 / 0.93 |
| 2020 | 16 776 | 15 441 | 16 938 | EC 17 220 | 16 662 | 0.98 |
| 2022 | 18 626 | 18 119 | 19 889 | EC 20 840 | 21 286 | 0.95 |
| 2024 | 19 999 | 20 466 | 22 461 | EC 22 910 | 23 666 | 0.98 |
| 2025 | 20 214 | 21 208 | 23 276 | SDES 24 100 | 24 329 | 0.97 |

Offshore (GEM): 2022 480 MW (EC 490, ODRÉ 484); 2023 480 (ODRÉ 1 476, ENTSO-E NGC about the same); 2024 1 995
(ODRÉ 1 508, EC 1 030); 2025 1 995 (SDES 2 000, ODRÉ 2 008). GEM dates Fécamp a year late and
Yeu-Noirmoutier a year early; the totals agree at the end of 2025. Remaining 2025 gaps: onshore
**−824 MW** against SDES, offshore −5 MW. Energy-Charts' French onshore values for 2014–2016 are
above ENTSO-E's and its own 2017 value; the ratio uses Energy-Charts (preferred), so it looks low
in those years.

**Before OREOL** (`fr_before_oreol.csv`). Géorisques starts in 2022 and lists the dismantled parks
only from then. Onshore MW of each ODRÉ year-end snapshot that the current register no longer lists
(commune balance, capped by department): 2019 225 MW, 2020 319, 2021 828, 2022 876, 2023 802, 2024
719 MW; the fleet counts 155 MW of Géorisques dismantled parks in those years. The ODRÉ snapshots
before 2020 are incomplete (2017 5.8 GW of 12.5–13.5 GW), and nothing before 2017 exists. So the
shortfall from dismantled and repowered parks is about 0.1–0.7 GW in 2019–2024 (vanished MW minus
the 155 MW the fleet keeps; 0.6–0.7 GW from 2021), plus the 1 277 MW of repowered parks whose old farm is lost, which counts in the
years before their new date. **Proposed fix (not implemented):** (1) for the 77 "history lost"
repowered parks, add the old farm as a retired phase at the park's centroid, from the GEM row or
the earliest ODRÉ snapshot that lists the old installation (capacity and date), ending the day
before the new commissioning date; (2) add the ODRÉ snapshot installations that vanish later as
retired phases at their commune centre, from their commissioning date to the last snapshot that
lists them; (3) before 2017, compare with ENTSO-E (total) and leave the gap documented.

**Known gaps.** Géorisques misses about 2 GW of parks in operation (operating 21.9 GW vs SDES
24.1 GW), which the GEM supplement fills only where GEM dates them; capacity of GEM supplement rows
that partly overlap Géorisques parks is counted twice; 38 parks commissioned in 2026 are correctly
outside 2025.

## PV in Spain and France (assessment)

Nothing implemented; `scripts/pv_es_fr_assessment.py` (output `pv_es_fr_assessment.md` in the QA
folder).

**GEM rows with a TZ ID (CC BY-NC 4.0).** Spain: 1 920 rows, 8 979 MW (MWac), all in the PV 2025
fleet: 25 % of Spain's 36 231 MW. By start year: 2017 3 794 MW (771 rows: TransitionZero's first
imagery year, so "2017 or earlier"), 2018 121, 2019 254, 2020 371, 2021 556, 2022 505, 2023 2 213,
2024 913, 2025 253 MW. **France: none.**

**Open replacements.**

| Route | MW placed (in service end-2025) | Location | Dates | Accuracy of the placement |
|---|---:|---|---|---|
| Spain: Electra PV (category b.1.1, or a solar name), ≥ 1 MW | 21 321 (943 rows) | autonomous community | yes | community centroid: capacity-weighted median 72 km, p90 140 km from the true place (GEM non-TZ points) |
| Spain: Electra PV, all sizes | 23 759 (35 630 rows) | community | yes | as above |
| France: ODRÉ PV ≥ 1 MW | 13 421 (2 613 rows) | commune (INSEE code; centres from geo.api.gouv.fr, Etalab 2.0) | yes | commune centre: median 1.2 km, p90 3.1 km (lower bound) |
| France: ODRÉ PV ≥ 36 kW | 25 430 (86 271 rows) | commune | yes | as above |

Electra's PV rule misses rows with neither category nor a solar word, as for wind; the 23.8 GW are
below Energy-Charts' 41.4 GW (all PV, incl. rooftop) and GEM's 36.2 GW. ODRÉ's units below 36 kW
are aggregated per commune with no regime or date and are not counted above.

**Recommendation.** France: no action for the licence (no TZ row); ODRÉ ≥ 1 MW with commune
centres (~1–3 km, dated) is a good candidate to replace GEM's French utility PV (12.9 GW in the 2025
fleet) later. Spain: Electra cannot place PV better than its community (tens of km), so it should
not replace the TZ rows' coordinates. If the TZ rows must go, the better route is to keep GEM's
non-TZ rows and scale them per community to Electra's dated totals (the TZ rows' MW moved onto the
open farms of the same community, with Electra's commissioning years); otherwise keep the TZ rows
if Emil decides that the non-commercial clause is compatible with the dataset licence.

Superseded for Spain by the decision below: the TZ rows are dropped and the open rows scaled.

## PV: TransitionZero rows removed, capacity restored by scaling

Decided by Emil on 5 December 2026: GEM solar rows with a TZ ID (CC BY-NC 4.0, see [GEM](#gem))
are dropped, and their capacity is restored by scaling the remaining open rows: to dated regional
totals in Spain and the Netherlands, like for like elsewhere (step 4c, also decided on 5 December
2026, replacing a scaling to official national totals). The TZ rows enter only as one aggregate
per country (their MW in the 2025 fleet), never row by row. Code: `pv_regional_scaling.py`, called
from `weather_energy_monthly.load_pv_tracker`. QA:
`uncalibrated-v1.2/qa/fleet_totals_qa_PV_TZ_fix_2026-12-05/` (`pv_tz_qa.md`, `pv_targets.md`,
`fleet_totals_qa.md`, CSVs); the earlier scaling is in `fleet_totals_qa_PV_TZ_2026-12-05/`
(superseded; its REE columns carry the old labels).

**Switch.** `config.PV_DROP_TZ = True` (default) drops every PV row whose Other IDs (unit/phase)
holds a TZ ID ("TZ: 388264"), in every country, and prints rows and MW per country; `False` gives
the v1.2.0 fleet unchanged. `config.PV_TZ_SCALING` (country → "regional", "like_for_like" or
"dropped") overrides the case of a country; `config.PV_REGIONAL_TARGETS_CSV` is the target table
(`data/pv_regional_targets.csv`, columns Country, Region, Date, MW, Rating, Source; built by
`scripts/build_pv_targets.py`).

**Method, regional case.** Within a region, the target of each month (linear in time between the target dates,
taken at the month's last day) is shared over the remaining rows in operation in that month
(`wind_fleet.in_operation`) in proportion to their capacity, converted to the target's rating
(MWac ↔ MWp at the model's DC/AC ratio of 1.25): k(region, month) = target / capacity. Before the
first and after the last target date k is held. The PV 2025 fleet (which includes undated rows) gets
its own k from the December 2025 target, or, without one, the as-built effective capacity of
December 2025.

- **A multiplier, not a capacity.** k enters as a per-row, per-month multiplier on the output of the
  unchanged power model (as-built series, `_2025` series, per-farm output and grid; the distributed
  scale of `select_pv_fleet` uses the effective 2025 capacity). Capacity (MW) is not changed: the
  model chooses single-axis tracking (> 50 MW, from 2019) and the roof-mount temperature model
  (< 1 MW) from it, so a scaled capacity would change the mounting of a farm, and it would need a
  different value in every month. The model is linear in capacity for a fixed mounting, so the
  multiplier equals scaling the capacity. Consumers: `PVCalculator`, `select_pv_fleet`,
  `regenerate_distributed_grid.py`, `fleet_totals_qa.py`, `build_factor_qa.py`.
- **Fallback.** Where a region has target MW but no remaining row in operation, the MW go to copies
  of the region's rows of the nearest later month with rows (status "retired" with an end, IDs
  `PVSCALE:...`), else to one row at the region's capital (a population proxy; also `PVSCALE:`).
- **Regions** come from GEM's State/Province: Spain's autonomous community (`fleet_es.community`),
  a Dutch province (name map, with GEM's English and misspelt names). A row whose name does not map
  takes the region of the nearest mapped row. No polygons are used: GISCO's NUTS boundaries were
  considered, but their licence could not be confirmed (Eurostat's copyright notice allows reuse but
  excludes third-party material, and the EuroGeographics clause for administrative boundaries could
  not be checked), so GISCO is not used.
- **Cases.** *Regional*: the country has regional targets (Spain, Netherlands). *Like for like*:
  every other country with TZ rows. One constant per country, m = (U_rem + U_tz) / U_rem, with
  U_rem and U_tz the remaining (non-TZ) and the TZ utility capacity of the PV 2025 fleet (in
  operation in December 2025, `wind_fleet.in_pv_fleet_2025`, rows with coordinates as
  `select_pv_fleet` counts them), in MWac-equivalent (MWp/dc rows at MWp / 1.25: every TZ row is
  rated MWac, the remaining rows partly MWp/dc, and MWac-eq is what the power model produces energy
  from). The country's utility capacity in every month is m times its remaining rows in operation
  (until step 11, m multiplied those rows themselves; now it is placed, below): the 2025 utility
  capacity (MWac-eq) equals that of v1.2.0 with the TZ rows, and the timing follows the remaining rows.
  Official totals are not used, so no country's rooftop PV is put on its farms. In raw MW
  (Capacity (MW) whatever its rating) the 2025 utility capacity is up to 15 % higher where the
  remaining rows are MWp/dc, and the distributed scale of `select_pv_fleet` (per raw MW) moves with
  it. *Dropped*: no remaining utility row in the 2025 fleet (Kosovo, Moldova).
- **Superseded (step 4).** The first version scaled the remaining rows to the official national
  total × σ, σ = 1 − D / (ρ g). In countries without modelled distributed PV this put the whole
  official total, rooftop PV included, on a few farms (Belgium 874 → 11 680 MWac, Slovenia
  94 → 1 580, Slovakia 883 → 2 937, Bulgaria 3 362 → 7 160), and countries with a few TZ rows were
  rescaled as a whole.

**Spain** (regional, MWac). Targets per autonomous community from REE with Electra's timing.

- Electra PV rule (`fleet_es.electra_pv`): registry category b.1.1, or no category and a solar
  name without a solar-thermal word (TERMOSOL, CILINDRO, CSP, ...) and not wind by the wind rule;
  cancelled rows left out. Borderline: solar-thermal names 18 rows / 724 MW (not PV); b.1.1 with a
  wind name 37 / 71 MW (PV); solar name with another category 32 / 120 MW (not PV). **All Electra PV
  counts as utility**: an installation-size rule fails because the 2008-era farms were registered in
  pieces of about 100 kW (Electra PV ≥ 1 MW: 724 MW in 2013, against about 3.4 GW of dated GEM
  non-TZ rows). Electra holds almost no self-consumption, which stays in GEM's distributed row
  (8 700 MW): the utility / distributed split is unchanged.
- REE (`fleet_registers/ES/ree_redata/2026-12-05/`, `scripts/fetch_pv_regional.py`): REData
  (widget `generacion/potencia-instalada-generacion`; the old `potencia-instalada` answers 404),
  per community and national, 2015–2025 only, **including self-consumption** (2025: 50 561 MW); and
  the 2025 renewables report, **without self-consumption** (national 2021–2025, per community
  31.12.2025: 41 561 MW). Licence: REE's legal notice allows publication in academic material when
  REE is named as the source, the data are not altered and the date of the last update is given.
  Update dates: REData "last-update" 2026-12-01 (every series in the snapshot); the report page
  gives no update date (data at 31.12.2025; retrieved 2026-12-05).
- PV without self-consumption per community: 2025 from the report (REE's values, unchanged);
  2015–2024 are **CERFRES estimates from REE figures**, not REE data: REData − the community's 2025
  share of self-consumption × the national self-consumption (REData − report for 2021–2024;
  linear from 0 at the end of 2018 to the 2021 value; 0 before 2019).
- **Labels.** In `data/pv_regional_targets.csv` only the values at 31 December 2025 name REE as the
  source ("REE (Red Eléctrica), renewables report 2025 ... unchanged", with the dates above); every
  other Spanish value (the 2015–2024 year ends, every month in between, the years before 2015) is
  "CERFRES estimate from REE figures (...)" with REE's update dates. `pv_targets.md`,
  `pv_targets_es_*.csv` and `pv_tz_qa.md` label their columns the same way. The superseded QA
  folder `fleet_totals_qa_PV_TZ_2026-12-05/` still has the old column names ("REE excl."): it was
  not overwritten, and should not be published as it is.
- Electra against PV without self-consumption (2015–2024 CERFRES estimates from REE figures, 2025
  REE), nationally: 2015 0.62, 2018 0.62, 2019 0.72, 2020 0.68, 2021 0.71, 2022 0.69, 2023 0.67,
  2024 0.64, 2025 0.56 (Electra 23 234 MW, REE 41 559 MW, the sum of the communities). Never within
  ±5 %, so target(c, month) = Electra(c, month) × s(c, month), s = (PV without self-consumption) /
  Electra at the year ends, linear in between, held before 2015. Communities with no Electra PV at a
  year end (Ceuta, Melilla) take the year-end values.
- Fallback: Canarias has no remaining row (332 MW in December 2025 at Las Palmas), Asturias 1.7 MW;
  copies of later rows before each community's first remaining row (at most 368 MW in a month).

**Netherlands** (regional, MWp). CBS StatLine, CC BY 4.0 (`fleet_registers/NL/cbs/2026-12-05/`,
already downloaded; 85005NED splits panel capacity into ≤ 15 kWp and > 15 kWp, the latter into
field and roof). At the end of 2025: total 29 185 MWp (25 966 MW inverter), ≤ 15 kWp 12 742, > 15 kWp
16 444 (field 6 247, roof 10 197).

- **Overlap.** The model's Dutch distributed PV is GEM's distributed row, 19 725 MW (rated MWac),
  added per raw utility MW (`select_pv_fleet`): 20 314 MWp-equivalent with the remaining Dutch
  rows (raw / MWp 0.971). That is far above CBS's small class (12 742 MWp) and close to small +
  large rooftop PV (22 939 MWp; 20 627 MW inverter): GEM's distributed row already holds most large
  rooftop systems. CBS large-scale + the distributed row would be 36 758 MWp against CBS's total of
  29 185 MWp (7.6 GW counted twice). So large-scale including rooftops cannot be the utility level.
- **Target.** Utility(y) = CBS total(y) × σ, σ = 1 − 20 314 / 29 185 = 0.304, so that utility +
  distributed as modelled equals CBS's total at every year end 2012–2025 (2025: 8 872 MWp of
  utility, between field-only 6 247 and large-scale 16 444); shared by province over CBS large-scale
  PV (> 15 kWp, field + roof), since GEM's Dutch utility rows include large rooftop systems. Totals:
  85005NED 2019–2025, 84783NED 2012–2018; province shares before 2019: the 2019 large-scale value ×
  the province's business PV (84783NED) relative to 2019. Rows rated MWac count at × 1.25.
  `scripts/build_pv_targets.py` reads D and the rows' rating mix from the trackers, so the targets
  must be rebuilt if GEM's distributed row or the Dutch rows change.
- Replaces the first target, CBS "groot op veld" alone, under which the Dutch total fell to 0.72 of
  Energy-Charts (MWac-eq) in 2025.

**Like for like** (every other country with TZ rows). m per country (`pv_tz_qa.md` has the 2025
utility capacity before and after and the years 2010–2025):

| Country | TZ MW, 2025 fleet | m | Utility 2025, MWac-eq (before = after) | Utility 2025, raw MW, before → after | Utility + distributed 2025, MWac-eq, before → after |
|---|---:|---:|---:|---|---|
| Albania | 60.3 | 1.241 | 311.0 | 354.2 → 364.6 | 311 → 311 |
| Austria | 586.9 | 3.633 | 809.8 | 858.4 → 986.5 | 7 641 → 6 754 |
| Belgium | 634.8 | 3.650 | 874.3 | 905.1 → 986.6 | 874 → 874 |
| Bosnia and Herzegovina | 213.0 | 1.728 | 505.5 | 539.5 → 564.3 | 506 → 506 |
| Bulgaria | 1 875.5 | 2.258 | 3 361.6 | 3 529.0 → 3 733.2 | 3 362 → 3 362 |
| Croatia | 269.8 | 150.889 | 271.6 | 271.6 → 271.6 | 272 → 272 |
| Cyprus | 370.1 | 15.345 | 395.9 | 395.9 → 395.9 | 396 → 396 |
| Czech Republic | 2 547.5 | 11.453 | 2 791.2 | 2 813.8 → 3 050.0 | 5 657 → 5 435 |
| Denmark | 389.4 | 1.148 | 3 020.3 | 3 383.9 → 3 437.7 | 4 313 → 4 292 |
| Estonia | 656.9 | 2.776 | 1 026.8 | 1 045.6 → 1 078.9 | 1 027 → 1 027 |
| Greece | 31.3 | 1.007 | 4 799.8 | 5 978.2 → 5 985.9 | 9 654 → 9 648 |
| Hungary | 2 543.7 | 2.926 | 3 864.4 | 4 061.1 → 4 439.9 | 7 234 → 6 946 |
| Ireland | 24.1 | 1.030 | 828.1 | 927.1 → 930.1 | 828 → 828 |
| Italy | 412.5 | 1.101 | 4 492.7 | 5 404.4 → 5 496.6 | 29 603 → 29 182 |
| Latvia | 346.3 | 2.449 | 585.3 | 585.3 → 585.3 | 585 → 585 |
| Lithuania | 530.8 | 2.741 | 835.6 | 871.6 → 934.3 | 2 687 → 2 563 |
| Montenegro | 7.9 | 1.878 | 16.9 | 16.9 → 16.9 | 17 → 17 |
| North Macedonia | 368.2 | 6.114 | 440.2 | 440.2 → 440.2 | 440 → 440 |
| Norway | 12.8 | 1.687 | 31.4 | 35.8 → 38.8 | 31 → 31 |
| Poland | 29.9 | 1.003 | 8 674.7 | 8 926.5 → 8 927.4 | 19 638 → 19 637 |
| Portugal | 100.7 | 1.035 | 2 978.6 | 3 550.9 → 3 570.9 | 4 764 → 4 754 |
| Romania | 2 256.9 | 2.890 | 3 450.8 | 3 613.0 → 3 919.6 | 3 451 → 3 451 |
| Serbia | 172.2 | 7.378 | 199.2 | 199.2 → 199.2 | 199 → 199 |
| Slovakia | 824.6 | 15.024 | 883.4 | 890.4 → 988.6 | 883 → 883 |
| Slovenia | 84.7 | 10.517 | 93.6 | 93.6 → 93.6 | 94 → 94 |
| Switzerland | 4.8 | 1.052 | 96.7 | 96.7 → 96.7 | 7 485 → 7 485 |
| Ukraine | 2 726.9 | 2.102 | 5 202.1 | 5 687.7 → 6 222.6 | 5 202 → 5 202 |
| United Kingdom | 234.1 | 1.023 | 10 548.3 | 11 076.3 → 11 088.3 | 18 150 → 18 142 |

Dropped (no remaining utility row in the 2025 fleet): Kosovo 16.9 MW, Moldova 165.7 MW.

**Distributed PV moves with raw MW.** `select_pv_fleet` adds distributed PV as a scale
(utility + distributed) / utility per raw MW, so it enters in MWac-eq as D × (utility MWac-eq /
utility raw MW). Where m raises raw MW more than MWac-eq (remaining rows rated MWp/dc), the
distributed part in MWac-eq falls although D is unchanged: 2025 utility + distributed −887 MWac-eq
in Austria, −421 Italy, −288 Hungary, −222 Czech Republic, −124 Lithuania, −20 Denmark, ≤ 10
elsewhere. The utility capacity itself is unchanged in MWac-eq. Not changed here
(`select_pv_fleet` is shared by every country).

Italy (34 TZ rows, 413 MW, against 4 080 MWac of remaining farms; m = 1.101) is like for like: the
factor needs no official value, so its low official values no longer matter. Ireland and Montenegro,
dropped before for lack of an official value, are like for like too; Kosovo and Moldova have no
remaining row and stay dropped. **Large factors**: where most of a country's farms are TZ rows, a
few remaining farms carry the whole utility capacity, so their places and dates stand for all
(Croatia: 1.8 MW of remaining farms carry 272 MWac, m = 151; Slovakia 15.0, Cyprus 15.3, Czech
Republic 11.5, Slovenia 10.5, Serbia 7.4, North Macedonia 6.1); and before the remaining rows start
the country has no utility PV, however early the TZ farms started. Examples against the official
totals (raw MW, `pv_tz_qa.md`): Latvia 0 until 2024 (official 300 MW in 2023), Slovakia 146 MW
2018–2023 (official 530–1 100), Estonia 3 MW 2020–2022 (official 160–510), Austria 221 MW
2019–2021 (official 1 330–2 500), Croatia 0 until 2023; the other way, the Czech Republic has
4 550 MW in 2010 (official 1 959) because its few remaining farms date from 2010.

**Distributed-PV gaps** (not a TZ effect; not changed). Latest official PV far above utility +
distributed as modelled after the change (raw ratio below 0.85; gap = official − modelled, raw GW):
Poland 2025 16.3 GW (ratio 0.21), Belgium 10.7 (0.08), Bulgaria 3.4 (0.52), United Kingdom
3.3 (0.85), Switzerland 2.0 (0.79), Italy 1.9 (0.84), Austria 1.5 (0.84), Greece 1.5
(0.85), Slovenia 1.5 (0.06), Slovakia 2024 1.0 (0.22), Cyprus 0.6 (0.39), Latvia 0.6 (0.51),
Croatia 0.3 (0.44). These countries have no or a small row in GEM's distributed tracker; the
rooftop PV is missing from the model, not from the farms. Luxembourg (no TZ row) has no PV at all
in the model against 770 MW. `fleet_totals_qa.py` (same folder), 2025 PV: 4 ok, 7 check, 19 gap
(step 4: 8 ok, 14 check, 7 gap).

**Error check** (internal; TZ rows used under CC BY-NC 4.0 for non-commercial research, aggregates
only; `scripts/pv_tz_error_check.py`). There are no per-farm PV outputs, so each farm takes the 2024
specific yield of its cell in the v1.2.0 gridded per-farm production (`pv_power_mw`, the 2025
fleet; no CERRA read). Capacity-weighted yield of the remaining farms (as the scaling weights them)
against the TZ farms, error = remaining / TZ − 1: Spain +3.1 % with regional scaling (+4.1 % with
national weights; by community −1.9 % to +10.9 %, Madrid highest), Netherlands +0.7 % (−0.4 % to
+4.7 %), Ukraine +6.8 %: the substituted capacity produces more than the TZ farms did. Most cells
hold one farm, so the figure includes the model's mounting choice (tracking, temperature model) as
well as location; it was not split between the two.

**OpenStreetMap** (assessed because Spain's and Ukraine's errors exceed 1 %; **not adopted**).
Overpass, power=plant + plant:source=solar (`fleet_registers/{ES,UA}/osm/2026-12-05/`, ODbL 1.0):
Spain 3 662 plants (749 with a capacity tag), Ukraine 457 (139). 71 % of Spain's TZ capacity has an
OSM plant within 2 km (Ukraine 12 %); placing that capacity at the OSM plants would bring Spain's
error to about 1.0 % (Ukraine 6.2 %), if OSM's capacity matched (it is mostly untagged). **ODbL
implications**: a fleet table built with OSM rows is a Derivative Database; if it is published or
publicly used, it must be offered under ODbL (share-alike) with attribution ("© OpenStreetMap
contributors"), so it could not be released under CC BY 4.0. Series and grids computed from it are
Produced Works: they need only the attribution notice, but whoever receives the database used to
make them may ask for it under ODbL. Adopting OSM would therefore tie at least the PV farm list to
ODbL.

**Caveat.** In every scaled country, per-farm PV output (and the PV grid) is an estimate: a
remaining farm carries part of its region's (Spain, Netherlands) or country's (like for like)
capacity, not only its own (at most 3 times its own since step 11), and grid points carry the rest.
In the regional case the regional totals follow the targets; in the like-for-like case only the
2025 national utility capacity is fixed, and the years before follow the remaining farms (or, since
step 5b, the official total: below). Plant-level values are not observed values.

### No extreme per-farm multipliers (step 11)

**The problem.** The scaling put a country's whole utility capacity on the farms that remained after
the TZ drop: like for like with m, official shape with a factor per month (and copies of the
earliest later farms before the first one), regional with k per region and month. Where few farms
remain this concentrated all of a country's utility PV on a few MW of farms (Croatia: m = 151 in
every month; Estonia 387 in December 2022 under the official shape; Hungary 145; the Netherlands
103 and Spain 35 on the regional path). Totals were right, the placement was not: the weather of a
handful of sites stood for the country. Step 6b had fixed the same for Italy.

**The fix (`config.PV_PLACEMENT["*"]`, `farm_placement.ALL`).** Every PV country scaled after the TZ
drop now goes through step 6b's placement with Italy's cap (3). The path itself (regional, like for
like, official shape) is computed as before, and the capacity it gives the power model, per region
(the country where it has no region map: every like-for-like country) and month, and in the PV
2025 fleet, carriers included (`pv_regional_scaling.effective_targets`), is then placed
(`scale_country_placed` with those totals): undated real farms first (imputed start month, flagged
`Start year imputed (CERFRES)`), then every real farm of the region at k = min(capacity / W, 3),
then the rest on one grid row per populated 0.25° cell of the region, weighted by population
(`PVSCALE:grid:...`, flagged as carriers like Italy's). Spain's and the Netherlands' cells take the
region of the nearest farm row or region point (`row_region_cells`), as their PV regions are names,
not `regions.py` codes. A region with no cell takes its region point; a country with neither would
take its farms' own 0.25° boxes (none in the current fleet). A grid row is in operation from the
first month with capacity on the grid; where the grid holds nothing in the 2025 fleet (Estonia,
Hungary, Lithuania, Bulgaria, Latvia: their factors exceed 3 only in earlier months) it ends after its last
such month, so it does not sit in the 2025 fleet and its outputs with factor 0 (Italy's two such
regions too). Undated farms that fit nowhere stay in
the 2025 fleet with the region's 2025 factor, as the path had them (Italy gives them 0). Italy,
listed by name, keeps the direct placement of its targets. `{}` switches the placement off.

**Totals.** Every national total of every month 1980–2025 and of the PV 2025 fleet is the path's:
largest relative difference 3·10⁻¹⁵ over all countries (`scripts/placement_audit_qa.py --compare`).
Bidding zones: only Denmark's split moves (DK1/DK2, at most 13 MW in an as-built month: undated farms
imputed by largest-first fit, one region for the country); its 2025 fleet is unchanged. Norway has no
grid point and no imputed farm, so its zones are unchanged.

**Audit** (`scripts/placement_audit_qa.py`: the largest capacity at a real farm over its own, in any
month 1995–2025 or in the 2025 fleet; a carrier copy counts at its farm's site). Before → after,
utility PV:

| Country | Path | Largest multiplier | Grid MWac-eq, largest month | Grid MWac-eq, 2025 fleet | Of the 2025 fleet |
|---|---|---:|---:|---:|---:|
| Estonia | official shape (m 2.78) | 387 → 3.00 | 510 | 0 | 0 % |
| Croatia | official shape (m 151) | 151 → 3.00 | 266 | 266 | 98 % |
| Hungary | official shape (m 2.93) | 145 → 3.00 | 291 | 0 | 0 % |
| Netherlands | regional | 103 → 3.00 | 1 734 | 1 463 | 21 % |
| Slovakia | official shape (m 15.0) | 69 → 3.00 | 707 | 707 | 80 % |
| Lithuania | official shape (m 2.74) | 39 → 3.00 | 148 | 0 | 0 % |
| Spain | regional | 35 → 3.00 | 2 485 | 2 485 | 6 % |
| Austria | official shape (m 3.63) | 32 → 3.00 | 351 | 141 | 17 % |
| Slovenia | official shape (m 10.5) | 23 → 3.00 | 72 | 67 | 71 % |
| Czech Republic | official shape (m 11.5) | 22 → 3.00 | 2 060 | 2 060 | 74 % |
| Cyprus | official shape (m 15.3) | 15 → 3.00 | 319 | 319 | 80 % |
| Serbia | official shape (m 7.38) | 7.4 → 3.00 | 139 | 118 | 59 % |
| North Macedonia | official shape (m 6.11) | 6.1 → 3.00 | 224 | 224 | 51 % |
| Belgium | official shape (m 3.65) | 5.8 → 3.00 | 211 | 156 | 18 % |
| Bulgaria | official shape (m 2.26) | 3.3 → 3.00 | 143 | 0 | 0 % |

Before, the carriers were copies of later farms and region points (Spain 368 MW, the Netherlands 519
MW at most); after, grid points only. Every other scaled country was within the cap already (Italy
2.91, Romania 2.89, Latvia 2.45, Ukraine 2.10, the like-for-like countries with m < 2); it is routed
the same way and changes only where an undated farm fits under its capacity (Spain 68 rows, 3 045
MWac-eq; the UK 8, Portugal 10, Hungary, Slovakia, Ukraine, Denmark, Ireland, Greece, Poland a few).
Wind needs no change: every scaled country holds the cap 2 (step 7; largest 2.00), and Germany's
synthetic retired farms sit at 0.25° cells, not at farms.

## Distributed PV

Decided by Emil on 5 December 2026 (step 5b; `pv_distributed.py`, `config.PV_DISTRIBUTED_METHOD`,
`config.PV_DISTRIBUTED_SERIES`). Until v1.2.0 a country's distributed (rooftop) PV was one
constant scale times its utility fleet, so rooftop PV grew with the farms and was missing where GEM
has no distributed row (Belgium, Poland, ...). Where an openly licensed official PV series includes
rooftop PV, the distributed capacity of each month is now

    D(t) = max(0, O(t) − U(t))

O(t): the official total, the year-end values linear in time between them (on each month's last
day). U(t): the modelled utility PV in operation in the month (dated rows with coordinates, times
the step-4c TZ multiplier), converted to the series' rating. Rules:

- **Units.** The model's DC/AC ratio is 1.25 (`functions.estimate_power_final`); MWp/dc rows count
  as MWp / 1.25, "unknown" as MWac. D is computed in the series' rating and stored in
  MWac-equivalent. Each series' rating is in the table below; where it is uncertain, that is said.
- **Before the first official value**: the constant scale taken at the first official month,
  D(t) = U(t) × D(first) / U(first), so the series has no jump (0 where U(first) = 0).
- **After the last official value**: D is held at its last value (most Eurostat series end in
  2024, so D(2025) = D(2024) while utility PV still grows in 2025).
- **Floor**: where U(t) > O(t), D = 0 and the month is flagged (utility over-count or units).
- **The 2025 fleet** (the `_2025` series and the grid): the same rule at December 2025 with the
  fleet's utility U25 (including undated operating rows): D25 = max(0, O(Dec 2025) − U25), or the
  held value. `select_pv_fleet`'s scale becomes 1 + D25 / U25 (MWac-eq), the same in every zone of
  a country (zones share D by their 2025 utility; since the step 13 addendum by population, and D
  takes a population profile, not the utility fleet's). The as-built series add fleet_2025 × D(t) / U25
  (`distributed_fraction`), as Germany's dated table does (step 2b), so the as-built and `_2025`
  totals agree in December 2025 up to undated utility rows (in the 2025 fleet, never as built).
- **Grid**: distributed PV is spread by population (WorldPop 2026, 1 km, constrained, UN-adjusted,
  release R2025A, CC BY 4.0). `scripts/fetch_worldpop.py` downloaded the 20 rasters missing for
  countries that had no distributed row before (Belgium, Bulgaria, Norway, ...); Åland is left out
  (its raster has the global extent, and Åland has no distributed PV).
- **Methods**: `official_residual` (above); `dated_register` (Germany, MaStR, unchanged); and
  `constant_scale` (v1.2.0: utility × (1 + GEM's distributed MW / utility MW)). A constant-scale
  country scaled like for like after the TZ drop takes its scale from the utility **before** the
  drop (`PV_CONSTANT_SCALE_PRE_TZ`), so its distributed MWac-eq stays as before the drop (step 4c
  had lowered it where raw MW rose).
- **TZ timing** (`PV_TZ_OFFICIAL_SHAPE`, on): a like-for-like country with m > 2
  (`PV_TZ_SHAPE_MIN_M`) and an official_residual series takes its utility timing from the
  official total: U(t) = U25 × O(t) / O(Dec 2025) (`pv_regional_scaling.apply`, timing
  `official_shape`; since step 11 placed with the cap per farm and grid points, not as a per-month
  multiplier on the remaining rows). Others keep the remaining rows' own timing (`remaining_rows`).
  `PV_TZ_TIMING` overrides per country. The distributed part is computed after this scaling.

**Official series.** `scripts/fetch_official_capacity.py` now also reads Eurostat nrg_inf_epcrw
(RA420, net maximum capacity, CC BY 4.0) for every modelled country Eurostat covers
(`EUROSTAT_PV_COUNTRIES`, snapshot `official_capacity/eurostat/2026-12-06/`, 35 files). Eurostat
counts all PV installations (rooftop included) and states for most years whether its total is the
AC or the DC side (`CAP_NET_ELC_AC` / `_DC`; the Note records the basis). It ranks last among the
official sources, so it fills gaps in the QA (Sweden 2016–2022, Cyprus 2021–2023) and is chosen
explicitly per country below. Two values are kept out ("not used in QA"): Bulgaria 2014 in
Energy-Charts (280 MW between about 1.0 GW in 2013 and 2015) and ENTSO-E's zero placeholders for Slovenia
2010–2013. For Spain, REE's national PV including self-consumption (REData, 2015–2025) is added
under REE's terms (below). ENTSO-E's net generating capacity is used for no country's
distributed PV: its PV lacks rooftop PV in several countries and has zero placeholders. Per
country the sources are listed in order of preference; a positive value beats a zero.

| Country | Method | Series (order of preference) | Rating | Why |
|---|---|---|---|---|
| Germany | dated_register | MaStR distributed units | MWp | unchanged (step 2b) |
| Austria | official_residual | Eurostat, Energy-Charts (2025 only); per-year basis | MWp/dc | Eurostat states DC for every year. Energy-Charts is 75–94 % of Eurostat in 2014–2022 (114 % in 2023), so with Energy-Charts first the series fell at the change in 2014 (626 → 590 MW). Step 8: Eurostat first; Energy-Charts (basis not stated, read as DC) adds 2025 (9 770 MW against Eurostat's 8 895 MW in 2024; likely low, since Energy-Charts was 7 % below Eurostat in 2024) |
| Belgium | official_residual | Energy-Charts, Eurostat | MWac | Eurostat AC; the two agree within 10 % |
| Bulgaria | official_residual | Energy-Charts, Eurostat | MWp/dc (**uncertain**) | Energy-Charts matches Eurostat's DC-basis values in 2010–2021; from 2022 Eurostat switches to AC and falls well below Energy-Charts (2024: 4 560 against 6 100 MW) |
| Croatia | official_residual | Eurostat | MWac | Energy-Charts is half of Eurostat from 2023 (2024: 450 against 902 MW): Energy-Charts misses prosumers |
| Cyprus | official_residual | Eurostat | MWac | Energy-Charts has gaps (2015, 2021–2023) and falls to 400 MW in 2024 between Eurostat's 581 and 751 |
| Czech Republic | official_residual | Energy-Charts, Eurostat | MWac | agree within 10 % |
| Denmark | official_residual | Eurostat | MWac | Energy-Charts falls after 2023 (3 730 → 3 120 MW; ENTSO-E the same), Eurostat rises (3 529 → 3 945 MW in 2024); Eurostat's zeros (2014–2017, 2019: missing) are interpolated |
| Estonia | official_residual | Energy-Charts, Eurostat | MWac | agree |
| Finland | official_residual | Eurostat | MWp/dc | Energy-Charts' Finnish PV is 10–50 MW until 2024, then 1 510 MW in 2025 (a break); Eurostat states DC |
| France | official_residual | Eurostat, Energy-Charts (2025 only); per-year basis | MWac (**uncertain**) | Eurostat states DC to 2016 and AC from 2017; Energy-Charts is 88–103 % of Eurostat. Before step 8 Energy-Charts came first, and its own series falls in 2017 (7 660 → 7 170 MW). Step 8: Eurostat first, each year converted to AC from its own basis (DC / 1.25 to 2016: 2016 6 162 MW AC), then Energy-Charts 28 250 MW for 2025 (basis not stated, read as AC). Open: the step at the basis change (2016 6 162 → 2017 7 656 MW AC, +24 %) is larger than any source shows for 2017, so Eurostat's DC label for 2008–2016 may be wrong |
| Greece | official_residual | Energy-Charts, Eurostat | MWac | agree |
| Hungary | official_residual | Eurostat | MWac | Energy-Charts is far below Eurostat until 2023 (2014: 10 against 89 MW; 2023: 4 030 against 5 910) and then jumps to 8 280 MW in 2024: a coverage break |
| Ireland | official_residual | Eurostat | MWac | no other series; was constant_scale |
| Latvia | official_residual | Energy-Charts, Eurostat | MWac | |
| Lithuania | official_residual | Energy-Charts, Eurostat | MWac | |
| Norway | official_residual | Eurostat (2018–2024) | MWac | Energy-Charts (10–40 MW) has no rooftop PV; Eurostat's 767 MW (2024) matches NVE's overview. NVE's own overview is only in Power BI, with no named open licence, so it is not used |
| Poland | official_residual | Energy-Charts, Eurostat | MWac (**uncertain**) | Eurostat is 10–20 % above Energy-Charts in 2021–2024 (DC basis in 2021–2023) |
| Portugal | official_residual | Eurostat | MWac | Energy-Charts (2 590 MW in 2024) has no self-consumption; Eurostat 5 639 MW. DGEG's own statistics state no open licence. Was constant_scale (fleet 1.7–1.8 × Energy-Charts) |
| Serbia | official_residual | Eurostat | MWac | Energy-Charts gives 0 until 2022 and less than half of Eurostat after |
| Slovakia | official_residual | Energy-Charts, Eurostat | MWac | Energy-Charts ends in 2024 (held); Eurostat is flat at 530–730 MW while Energy-Charts rises to 1 340 MW |
| Slovenia | official_residual | Energy-Charts, Eurostat (2010–2013) | MWac | |
| Spain | official_residual | REE REData (incl. self-consumption), 2015–2025 | MWac | the only series with self-consumption; Eurostat's Spanish PV does not follow it consistently (2024: 35.8 against REE's 39.0 GW; 2022: 23.9 against 21.8 GW), so it is not used. REE's legal notice allows publication of its data in academic material, unchanged, with REE named and the last update stated; **not an open licence**: Emil to confirm (Spain → constant_scale reverts) |
| Sweden | official_residual | Eurostat | MWac | fills 2016–2022 (no other value); Energy-Charts gives 3 200 and 5 000 MW for 2023–2025 (rounded, 2025 = 2024) |
| Switzerland | official_residual | Energy-Charts | MWp/dc | not in Eurostat; Swiss statistics report DC |
| United Kingdom | official_residual | DESNZ ET 6.1 | MWp/dc | DESNZ reports DC |
| Albania, Bosnia and Herzegovina, Montenegro, North Macedonia | official_residual | Eurostat | MWac | Eurostat states AC from 2022; small |
| Italy | official_residual (step 6) | Terna (2016–2025), Eurostat (2008–2015) | MWp/dc | Terna's gross PV is GSE's nominal (DC) capacity, rooftop included; Eurostat's Italian PV equals it in 2016–2020 (DC up to 2020). Terna's printed 2009–2015 values were revised later ("not used in QA"). Energy-Charts' and ENTSO-E's Italian PV follow plants of 1 MW and more. Terna's terms are not open (decision for Emil, [Italy](#italy-terna-and-gse-step-6)). Was constant_scale |
| Kosovo, Moldova | official_residual (step 13 addendum) | Eurostat | MWac | before: constant_scale, since no utility PV is modelled (U25 = 0) to carry D. With the population profile ([Step 13 addendum](#step-13-addendum-pv-known-issues-per-row-pv-series-turbine-counts)) D needs no utility PV. Kosovo from 2016, Moldova from 2014 (Eurostat's earlier zeros are "not used in QA") |
| Luxembourg | official_residual (step 13 addendum) | ILR (2025), Eurostat | MWac | before: constant_scale, and the as-built series was zero (the 45 farms have no start year). Eurostat's zeros of 2018–2020 are "not used in QA", so those years are linear between 2017 (128 MW) and 2021 (277 MW); ILR's end-2025 figure (746 MW; basis not stated, read as AC) |
| Netherlands | constant_scale | – | – | the CBS regional targets already leave room for GEM's distributed row (σ = 0.304, step 4c) |
| Romania | constant_scale | – | – | Eurostat has 2020–2022 and 2024 only (2023 and earlier zeros); Energy-Charts has no prosumers |
| Ukraine | constant_scale | – | – | Eurostat ends in 2020; no value after 2021 |

**Results** (`uncalibrated-v1.2/qa/fleet_totals_qa_PV_distributed_2026-12-06/`: `pv_distributed_qa.md`
and its CSVs, `fleet_totals_qa.md`, `asbuilt_capacity.csv`; MW only, no weather read). Utility +
distributed on 31 December, MWac-eq, before → after (official, its rating):

| Country | 2015 | 2020 | 2025 |
|---|---|---|---|
| Belgium | 140 → 2 950 (2 950) | 544 → 4 790 (4 790) | 874 → 11 680 (11 680) |
| Poland | 0 → 80 (80) | 135 → 3 470 (3 470) | 3 875 → 20 730 (20 730) |
| Austria | 0 → 576 (720 MWp) | 221 → 1 480 (1 850 MWp) | 6 754 → 7 816 (9 770 MWp) |
| Sweden | 14 → 104 (104) | 369 → 1 107 (1 107) | 4 231 → 5 035 (2024: 4 829) |
| Switzerland | 6 214 → 1 115 (1 394 MWp) | 7 387 → 2 378 (2 973 MWp) | 7 485 → 7 599 (9 499 MWp) |
| United Kingdom | 9 669 → 7 681 (9 601 MWp) | 14 831 → 11 018 (13 772 MWp) | 17 707 → 17 532 (21 915 MWp) |
| Czech Republic | 4 291 → 2 070 (2 070) | 4 373 → 2 050 (2 050) | 5 435 → 5 330 (5 330) |
| France | 6 008 → 6 770 (6 770) | 11 563 → 10 210 (10 210) | 27 722 → 28 250 (28 250) |
| Spain | 5 545 → 4 688 (4 688) | 13 824 → 12 175 (12 175) | 49 151 → 50 561 (50 561) |
| Portugal | 364 → 447 (447) | 911 → 1 100 (1 100) | 4 678 → 6 080 (2024: 5 639) |
| Greece | 0 → 2 440 (2 440) | 62 → 3 060 (3 060) | 6 650 → 9 800 (9 800) |
| Norway | 0 → 0 | 0 → 124 (124) | 31 → 787 (2024: 767) |

- The 2025 fleet's distributed PV (the `_2025` series and the grid), all modelled countries:
  182 395 → 208 097 MWac-eq. Over 20 %: Denmark +23 %, Lithuania +27 %, Portugal +77 %, Sweden
  +22 %, and every country without a GEM distributed row (Belgium 0 → 10 806, Bulgaria 2 366,
  Slovenia 1 486, Norway 756, Ireland 653, Croatia 630, Estonia 203, ...). Austria +18 %, Spain
  +19 %, Finland −16 %, UK −8 %, Italy +1.7 % (pre-TZ scale).
- Floored: Serbia in every year (Eurostat 181 MW in 2024 against 199 MWac-eq of modelled utility),
  Denmark 2008–2011 (231 MW of GEM rows dated before Danish PV grew), Albania 2018, 2019, 2021.
- Expected factor change, MW only (before / after over the 12 months, 2015 / 2020): Switzerland
  6.26 / 3.35, Czech Republic 2.08 / 2.13, UK 1.52 / 1.37, Spain 1.18 / 1.14, France 0.92 / 1.17,
  Portugal 0.84 / 0.90, Denmark 0.79 / 1.03, Bulgaria 0.53 / 0.53, Sweden 0.16 / 0.40, Belgium
  0.05 / 0.12, Poland – / 0.05 (– : no modelled PV before, factor undefined), Italy 0.986.
- `fleet_totals_qa.py`, 2025 PV against the preferred value of every source: 17 ok, 3 check, 10 gap
  (step 4c: 4 ok, 7 check, 19 gap). Residual countries are 1.00 against their own series by
  construction; the gaps left are Eurostat countries against Energy-Charts' 2025 values without
  rooftop PV or with a break (Portugal, Norway, North Macedonia, Bosnia and Herzegovina, Denmark,
  Croatia, Cyprus, Hungary), Luxembourg and Romania.
- Denmark: no PV row is restricted, so the Danish wind register's publication handling does not
  touch PV. UK: utility + distributed = DESNZ ET 6.1 in every year (before: 1.26 in 2015, 1.35 in
  2020, 1.01 in 2025, DC-equivalent).

## Romania (review)

GEM's dated operating Romanian wind rows held 4 873 MW at the end of 2025, against 3 136 MW from
Transelectrica (1 January 2026) and 3 070 MW from Energy-Charts. Romania has no open per-plant
register, so GEM stays the farm list and is fixed row by row through the two lists
(`ro_review.py`, `scripts/ro_review_qa.py`; output `ro_review.md` and `ro_review_rows.csv` in
`fleet_totals_qa_RO_2026-12-05`). Nothing is scaled.

**Sources** (all under `fleet_registers/RO/<source>/2026-12-05/`, fetched by
`scripts/fetch_ro_registers.py` with a MANIFEST):

| Source | Licence | Use |
|---|---|---|
| OpenStreetMap via Overpass (`osm/`: 1 611 wind turbines, 53 wind plants in Romania's box; derived CSVs) | ODbL 1.0 | Turbines within 3 and 10 km of each row; start dates of Fântânele-Cogealac (2010-06), Peștera (2010), Ventus Nord II (2012) |
| Wikipedia, "List of wind farms in Romania" (`wikipedia/`, raw wikitext) | CC BY-SA 4.0 | Project statuses of about 2010–2013: the Eólica Dobrogea / Iberdrola projects (Beidaud, Cogealac, Săcele, Istria) are "Approved", not built |
| ANRE green-certificate lists, 12 PDFs 2013–2022 (`anre/`; fetched with curl on Windows, anre.ro does not answer cyclone1) | not stated; **used with citation** (Emil, 6 December 2026); PDFs not redistributed | Which farms were accredited, with what MW. The 2022 list (image PDF) has 92 wind plants, 2 959.98 MW at 31.12.2022; its wind section was transcribed by hand (`anre/.../derived/anre_2022_wind.csv`) and matched to GEM (`gem_anre_wind_match.csv`). Since step 5c the source of six start years and one capacity (below). |
| Eurostat nrg_inf_epcrw | CC BY 4.0 | Official totals (see above) |
| Transelectrica, Q4 2025 report | not stated | 2025 official total |

transelectrica.ro (yearly series) does not answer from either machine; data.gov.ro and OPCOM have
no per-plant list; gem.wiki refuses automated requests.

**Fixes.** Exclusions (`data/wind_fleet_exclusions.csv`), 23 rows, 2 055 MW: 21 never built
(1 885 MW; the Iberdrola / Eólica Dobrogea projects at Cogealac, Săcele, Piatra, Beidaud and Istria,
Banca, Fălciu, CWP Independența, Monsson Șerbotești, Windkraft Sfânta Elena, Auseu-Borod, Peștera
Sorgenia, Gebeleșis Enel, and Monsson Orșova, which exists only as a 1.8 MW plant) and 2 duplicates
(Valea Nucarilor 70 MW next to Agighiol; Casimcea Verbund phase 2, 100 MW, over phase 1). Where GEM
gives a real location, the evidence is open (no OSM turbine within 10 km, or the point is another
farm's); for five rows on GEM's placeholder point (Banca, Fălciu 1 & 2 and 3, Peștera Sorgenia,
Gebeleșis Enel: 575 MW) OSM cannot test the row, and the exclusion rests on ANRE's lists and the open
totals. Corrections (`data/wind_fleet_corrections.csv`), 4 start years from OSM: Fântânele phases 1
and 2 (347 MW) and Peștera (90 MW) 2012/2013 → 2010, and Ventus Nord 2 (69 MW, undated) → 2012.
The three replacements use the new optional column `Replaces` (`wind_fleet.read_corrections`): the
year is overwritten only while GEM still has exactly the year named there.

**Result** (MW at 31 December; preferred official value; ratio = fleet / official):

| Year | Before | After | Official | Source | Ratio before | Ratio after |
|---|---:|---:|---:|---|---:|---:|
| 2010 | 190 | 499 | not redistributed | ENTSO-E NGC | 0.40 | 1.04 |
| 2011 | 635 | 874 | not redistributed | ENTSO-E NGC | 0.63 | 0.87 |
| 2012 | 2 831 | 1 785 | not redistributed | ENTSO-E NGC | 1.61 | 1.02 |
| 2013 | 4 206 | 2 220 | not redistributed | ENTSO-E NGC | 1.72 | 0.91 |
| 2014 | 4 449 | 2 463 | 2 900 | Energy-Charts | 1.53 | 0.85 |
| 2015 | 4 641 | 2 655 | 2 940 | Energy-Charts | 1.58 | 0.90 |
| 2016 | 4 626 | 2 640 | 2 980 | Energy-Charts | 1.55 | 0.89 |
| 2017 | 4 707 | 2 721 | 2 990 | Energy-Charts | 1.57 | 0.91 |
| 2018–2023 | 4 717 | 2 731 | 2 960–2 970 | Energy-Charts | 1.59 | 0.92 |
| 2024 | 4 825 | 2 839 | 3 030 | Energy-Charts | 1.59 | 0.94 |
| 2025 | 4 873 | 2 887 | 3 136 | Transelectrica | 1.55 | 0.92 |

2025 is within the ±10 % target (0.92; 0.94 against Energy-Charts' 3 070 MW). From 2013 the fleet
stays 190–440 MW below the official values. (Step 5b; for step 5c see below.)

**Step 5c: ANRE corrections** (Emil, 6 December 2026: ANRE's lists are used, with citation). ANRE's
lists give no accreditation dates; the earliest list, of 28.08.2013, already has the five farms
below, so their start year becomes 2013. Seven rows in `data/wind_fleet_corrections.csv`, each with
`Replaces` (the value GEM has now; the correction turns itself off if GEM changes it) and the source
"ANRE, Lista operatorilor economici acreditați și a centralelor electrice acreditate pentru aplicarea
sistemului de promovare prin certificate verzi, centralizator la 28.08.2013, <URL> (retrieved
2026-12-05)":

| GEM phase ID | Farm | Field | GEM | ANRE |
|---|---|---|---:|---:|
| G100000918260 | Alpha Wind Nord, phase 1 | Start year | 2017 | 2013 |
| G100000916970 | Alpha Wind Nord, phase 2 | Start year | 2017 | 2013 |
| G100000918177 | Gemenele | Start year | 2024 | 2013 |
| G100000910717 | Mireasa, phase 2 | Start year | 2018 | 2013 |
| G100000917985 | Dorobanțu | Start year | 2014 | 2013 |
| G100000910896 | Topliceni | Start year | 2014 | 2013 |
| G100000919388 | Casimcea Verbund, phase 1 | Capacity (MW) | 100 | 75.9 |

Casimcea Verbund phase 1: ANRE's 2022 list
(https://anre.ro/wp-content/uploads/2023/03/Lista_producatori_si_centrale_acreditate_2022.pdf) and
the 2013 list give 75.9 MW, so the capacity is corrected (a new correctable field, `Capacity (MW)`,
which always needs `Replaces`). Cernavodă-Peștera 1/2 (GEM 2011) and Babadag I (GEM 2012) are in
the list of 28.08.2013, which only says they existed by then; it does not settle OSM's 2010 against
GEM's year, so they are unchanged (still in `ro_review.DOUBTFUL`). Wind in operation on 31 December (preferred official value as before):

| Year | Before 5c | After 5c | Official | Source | Ratio before | Ratio after |
|---|---:|---:|---:|---|---:|---:|
| 2010 | 499 | 499 | not redistributed | ENTSO-E NGC | 1.04 | 1.04 |
| 2011 | 874 | 874 | not redistributed | ENTSO-E NGC | 0.87 | 0.87 |
| 2012 | 1 785 | 1 761 | not redistributed | ENTSO-E NGC | 1.02 | 1.00 |
| 2013 | 2 220 | 2 390 | not redistributed | ENTSO-E NGC | 0.91 | 0.98 |
| 2014 | 2 463 | 2 578 | 2 900 | Energy-Charts | 0.85 | 0.89 |
| 2015 | 2 655 | 2 770 | 2 940 | Energy-Charts | 0.90 | 0.94 |
| 2016 | 2 640 | 2 755 | 2 980 | Energy-Charts | 0.89 | 0.92 |
| 2017 | 2 721 | 2 755 | 2 990 | Energy-Charts | 0.91 | 0.92 |
| 2018–2019 | 2 731 | 2 755 | 2 970 | Energy-Charts | 0.92 | 0.93 |
| 2020–2023 | 2 731 | 2 755 | 2 960 | Energy-Charts | 0.92 | 0.93 |
| 2024 | 2 839 | 2 815 | 3 030 | Energy-Charts | 0.94 | 0.93 |
| 2025 | 2 887 | 2 863 | 3 136 | Transelectrica | 0.92 | 0.91 |

The remaining gap: five undated rows (58 MW) in no fleet (Cudalbi and Nicolae Bălcescu are in ANRE's
2013 list, so they could get 2013 in a later step), and about 180 MW of small plants GEM does not
list (40 plants of the 2022 ANRE list, most below 10 MW). 14 doubtful rows stay in
`ro_review.DOUBTFUL`, unchanged (wrong points of Stejaru and Gebeleșis Erg, the undated Adamdel
484 MW on the placeholder point, Cernavodă, Babadag). Scaling is not proposed.

**PV** (no fix). GEM's 475 operating rows hold 3 613 MW at the end of 2025 against Energy-Charts'
2 790 MW (1.29). Of these, 443 rows (2 257 MW) carry a TZ ID (CC BY-NC 4.0), and 266 rows
(1 484 MW) have start year 2017, TransitionZero's first imagery year: most Romanian PV was built in
2013–2014, so the ratio is 0.36–0.41 in 2013–2016 and 1.6–2.0 in 2017–2024. No PV row is a clear
duplicate or clearly never built (the name matches are numbered TransitionZero sites with different
MW); nothing was changed, and there is no PV exclusion list.

## United Kingdom (REPD)

**Status: implemented** for wind, onshore and offshore (`config.WIND_FLEET_SOURCES["United Kingdom"]
= "repd"`, with the GEM supplement). UK PV from REPD is registered (`fleet_sources.PV_LOADERS["repd"]`)
but **off**: GEM stays.

| | |
|---|---|
| Source | Renewable Energy Planning Database, quarterly extract, DESNZ: `REPD_Publication_Q3_2026.csv` |
| Licence | Open Government Licence v3.0; attribution "Contains public sector information licensed under the Open Government Licence v3.0" (`fleet_repd.ATTRIBUTION`) |
| Snapshot | `fleet_registers/UK/repd/2026-12-05/` (MANIFEST.json; `derived/repd.parquet`) |
| Scripts | `scripts/fetch_uk_registers.py`, `fleet_repd.py`, `scripts/register_review_qa.py --country UK` (`review_UK.md`) |

**Rows.** One phase per REPD wind row: Operational → operating (Start date = Operational date),
Decommissioned → retired, Under / Awaiting Construction → construction / pre-construction (never
counted; from step 8 they stop the supplement from keeping only GEM rows with a start of 2023 or
later, which GEM may list before REPD shows them operational; the step-8 totals QA shows no change in
the UK fleet in any year). REPD has no decommissioning date: the end is the day before a later
operational scheme of the same type within 2 km (repowering), else the record's last update (an
upper bound; 8 schemes). The repowering rule needs the decommissioned row's own Operational date
(step 8; before, a row without one took any older neighbour as its successor and could end before
it started). OSGB X/Y converted
with `geodesy.osgb_to_wgs84` (Helmert, about 5 m; pyproj is not installed). REPD has no rotor or
model: the rotor is the one the GEM path would choose (`functions.map_turbine_model`), the hub
height = tip height − rotor / 2. REPD wind rows used: 1 275 (operating 834, pre-construction 389,
construction 44, retired 8); in the 2025 fleet 830 phases, 31 410 MW (GEM before: 819 rows,
30 764 MW).

**Offshore.** GEM's and REPD's operating offshore farms share points and capacities (0.0 km) except
Moray West (GEM's point 16 km from REPD's), hence an offshore supplement radius of 25 km. REPD adds
Moray East (950 MW, 2022) and Neart na Gaoithe (450 MW, 2025), which GEM lacks or lists as under
construction. Dogger Bank A & B (REPD 2541, 2 400 MW under construction) is left out for GEM's
Dogger Bank A (1 200 MW in operation from 2023), which the supplement keeps.

**GEM supplement**: 3 rows, 1 223 MW (Dogger Bank A 1 200 MW; Black Law 1b 15 MW; Lambs Hill 8 MW).

**Totals** (31 December, MW; DESNZ ET 6.1):

| Year | GEM | REPD + supplement | DESNZ | Ratio before | Ratio after |
|---|---:|---:|---:|---:|---:|
| 2010 | 5 304 | 5 355 | 5 421 | 0.98 | 0.99 |
| 2015 | 13 852 | 13 816 | 14 306 | 0.97 | 0.97 |
| 2020 | 24 082 | 23 925 | 24 458 | 0.98 | 0.98 |
| 2023 | 29 243 | 30 384 | 30 267 | 0.97 | 1.00 |
| 2024 | 29 781 | 31 040 | 32 339 | 0.92 | 0.96 |
| 2025 | 30 764 | 32 633 | 33 080 | 0.93 | 0.99 |

Mean |1 − ratio| 2009–2025: 0.048 before, 0.039 after (slightly worse in 2018–2020: REPD dates some
offshore farms a few months later than GEM's years). Onshore stays about 1 GW below ET 6.1 in
2022–2025: schemes below REPD's threshold. Northern Ireland (83 schemes) is in the single UK area,
as with GEM; REPD's NI onshore is 0.80–0.87 of ET 6.1's from 2016.

**PV, off.** REPD operational ground-mounted / ground & roof / floating schemes ≥ 1 MW, with GEM's
distributed row on top, against DESNZ ET 6.1 (all sizes): mean |1 − ratio| 0.30 (2011–2013 at
0.23–0.50; 2025 0.83), against 0.03 for GEM scaled to DESNZ. REPD's PV dates and MW basis do not
fit the national series, so GEM stays (`config.PV_FLEET_SOURCES`).

## Sweden (Vindbrukskollen)

**Status: implemented** for onshore wind (`config.WIND_FLEET_SOURCES["Sweden"] = "vbk"`,
`covers={"onshore"}`). Offshore stays GEM.

| | |
|---|---|
| Source | Vindbrukskollen, Länsstyrelserna: the two turbine layers, `ext_foms_val.VBK_miljotillstand_vindkraftverk` (environmental permits) and `ext_foms_val.VBK_ovr_vindkraftverk` (notifications and building permits, the smaller and older turbines), GeoPackage downloads from the Geodataportalen ATOM feeds (metadata `ed5814b2-…`, `1aef8607-…`) |
| Licence | CC0 1.0 (stated in both metadata records) |
| Snapshot | `fleet_registers/SE/vbk/2026-12-05/` (MANIFEST.json; `derived/vbk_turbines.parquet`, 22 440 turbines). Downloaded from cyclone1; no Windows fallback was needed. |
| Scripts | `scripts/fetch_se_registers.py` (GeoPackage read with sqlite3, SWEREF99 TM to WGS84 with `geodesy.py`), `fleet_vbk.py`, `scripts/register_review_qa.py --country SE` |

**Turbines.** Status Uppförd (erected) and Nedmonterad (dismantled) are used; Aktuell, Ej aktuell
and empty (planned, dropped; 16 399 turbines) are not. Start = UPPFORT; dismantled turbines end on
their dismantling date (NEDMONTERAD_AR), 3 without one are left out. Left out also: 41 turbines with
the placeholder date 1900-01-01, 12 without a date, 36 without capacity, and Vindpark Vänern (10
turbines, 30 MW), which GEM lists as an offshore farm (lake) and keeps. The miljötillstånd layer
alone was 1.9 GW short of Energimyndigheten: the second layer closes the gap. Used: 5 939 turbines,
18 366 MW.

**Phases**: turbines grouped by project area (ParentGUID, else OMRID) and layer, year erected,
dismantling date and model, split above 10 km (`fleet_mastr.assign_phases`). 1 471 phases
(1 351 operating, 120 retired); in the 2025 fleet 1 349 phases, 18 156 MW (GEM: 278 rows,
16 299 MW).

**GEM supplement.** VBK is taken as complete from 2008. GEM onshore rows starting before 2008 are
kept only when no erected VBK turbine lies within 2 km (`GemSupplement(before_year=2008,
presence_km=2.0)`): 10 candidates (1995 11 MW, 2004 11, 2005 25, 2006 11, 2007 48 MW), **0 kept**
(each has VBK turbines within 2 km). From 2008 GEM's 271 dated rows (16 214 MW) are replaced
without a test.

**Totals** (31 December, MW; Energimyndigheten EN0105_5, on- and offshore):

| Year | GEM | VBK + GEM offshore | Official | Ratio before | Ratio after |
|---|---:|---:|---:|---:|---:|
| 2003 | 32 | 418 | 416 | 0.08 | 1.00 |
| 2007 | 237 | 829 | 822 | 0.29 | 1.01 |
| 2010 | 960 | 1 999 | 2 018 | 0.48 | 0.99 |
| 2015 | 4 170 | 5 856 | 5 818 | 0.72 | 1.01 |
| 2020 | 8 195 | 10 095 | 10 082 | 0.81 | 1.00 |
| 2024 | 15 286 | 16 801 | 16 819 | 0.91 | 1.00 |
| 2025 | 16 487 | 18 344 | 18 127 | 0.91 | 1.01 |

Mean |1 − ratio| 2003–2025: 0.428 before, 0.013 after. No lag in the latest years: onshore additions
2024 521 MW (official 596), 2025 1 543 MW (official 1 307); VBK's latest erection date is
2026-09-23.

**Zones.** SE1–SE4 from coordinates (entsoe-py polygons), against EN0105_2: mean |1 − ratio| after
SE1 0.095, SE2 0.075, SE3 0.141, SE4 0.100 (before 0.32, 0.25, 0.49, 0.53). In 2025: SE1 0.90, SE2
1.01, SE3 1.14, SE4 0.92. The differences sit in counties that the polygons split (Gävleborg,
Jämtland, Västerbotten, Halland, Kalmar, Kronoberg), where the simplified polygon borders differ from
the grid operators' zone assignment; left as it is (GEM's rows go through the same polygons).

## Denmark (ENS Stamdataregister, not redistributed)

**Status: implemented** for wind, onshore and offshore (`config.WIND_FLEET_SOURCES["Denmark"] =
"ens"`), under the no-redistribution terms. Label "ENS Stamdataregister (not redistributed)",
`FleetSource.redistributable=False`.

| | |
|---|---|
| Source | Energistyrelsen, Stamdataregister for vindkraftanlæg: `vinddata_ultimo_10_2026.xlsx` (turbines in operation and deregistered in the last three years; with Parknummer) and `historiske_vinddata_ultimo_2022.xlsx` (older deregistered turbines), linked from https://ens.dk/analyser-og-statistik/data-oversigt-over-energisektoren |
| Terms | No licence stated. Emil (5 December 2026): may be used for farm capacities and quality checks as long as the exact data are not redistributed; **published outputs must not reproduce the per-turbine or per-farm data**. |
| Snapshot | `fleet_registers/DK/ens/2026-12-05/` (MANIFEST.json; `derived/ens_turbines.parquet`, 10 786 turbines; `DERIVED.json` has `"redistributable": false`). Not in the repository and not in the published dataset. |
| Scripts | `scripts/fetch_dk_registers.py`, `fleet_ens.py`, `scripts/register_review_qa.py --country DK` (aggregates only) |

**Conversion.** In the current file the headers "Kommune" and "Type af placering" are swapped
(assigned by content). Decimal commas and ISO dates (current) and numbers with Excel serial dates
(historical). UTM zone 32 (EPSG:25832), checked with Horns Rev 1 (80 turbines, 160 MW at 55.486 N,
7.841 E); eastings below 700 000 on Bornholm read as zone 33. The point (500 000, 6 250 000) with
"Kommune Ukendt" is a placeholder (no coordinates). Rotor and hub of 0.1 mean unknown. A GSRN in
both files (9) is taken from the current file.

**Phases**: turbines grouped by park number (else municipality), placement (LAND / HAV), connection
month (year before step 12, `config.WIND_PHASE_PERIOD`), deregistration date and model, split above
10 km. Left out: 2 472 turbines without
coordinates (29.8 MW, nearly all household turbines), 17 without capacity, 2 without a connection
date. 4 062 phases by connection year (2 249 retired), 4 478 by connection month; in the 2025 fleet
1 815 phases by year, 7 401 MW (onshore 4 764,
offshore 2 637; GEM: 126 rows, 4 878 MW). No GEM supplement: the register lists every
grid-connected turbine.

**Totals** (31 December, MW; ENS Energistatistik):

| Year | GEM | ENS | Official | Ratio before | Ratio after |
|---|---:|---:|---:|---:|---:|
| 2000 | 211 | 2 389 | 2 391 | 0.09 | 1.00 |
| 2005 | 679 | 3 125 | 3 128 | 0.22 | 1.00 |
| 2010 | 1 366 | 3 800 | 3 805 | 0.36 | 1.00 |
| 2015 | 2 524 | 5 070 | 5 086 | 0.50 | 1.00 |
| 2020 | 3 782 | 6 229 | 6 268 | 0.60 | 0.99 |
| 2025 | 4 878 | 7 399 | 7 544 | 0.65 | 0.98 |

Mean |1 − ratio| 2000–2025: 0.595 before, 0.005 after. ENS's statistics come from the same register,
so this checks the conversion and grouping rather than coverage. DK1/DK2 (step 8): from the zone
polygons (`bidding_zones.COUNTRY_ZONES["Denmark"]`, as for Norway and Sweden) instead of the
longitude rule (10.9° E), which put Anholt (about 11.2° E, connected to DK1) in DK2. Offshore farms
lie outside both polygons and take the nearer zone (Anholt 21 km from DK1; Horns Rev, Rødsand,
Kriegers Flak as expected); Bornholm, missing from the simplified DK2 polygon, takes DK2 (a warning
at 140–150 km). Against ENTSO-E A68 at the end of 2024 (zone QA): offshore DK1 1 188 → 1 592 MW
(A68 1 615; 0.74 → 0.99), DK2 1 449 → 1 045 MW (A68 1 024; 1.42 → 1.02); DK2's share of Danish wind
29.7 % → 24.2 % (A68 24.9 %). Onshore stays above A68 in both zones (1.53 and 1.96), as the national
statistics are (A68's Danish values are below ENS's).

**What the published files contain for Denmark** (the least intrusive option that keeps the
modelled series exact):

| Output | Denmark |
|---|---|
| Country-aggregated series (`*_pv_wind_country_timeseries.nc`) | DK1 and DK2 wind modelled from the ENS phases at their own coordinates, as for every country. Aggregates only. |
| Gridded output (`*_pv_wind_grid.nc`, "per-farm-production") | Each ENS phase's power is written to the grid cell at the centre of its 0.25° box (`fleet_sources.published_coordinates`, `weather_energy_monthly.add_grid_cells`), not to its own cell; the power is still modelled at the phase's own cell. Step 8: no published cell is built from fewer than k = 3 restricted rows (`config.PUBLISH_MIN_RESTRICTED_ROWS`; any `redistributable=False` source). A box with 1 or 2 rows of the published (2025) fleet is merged, with all its rows, into the nearest box of the same country, bidding zone and bucket (onshore and offshore are separate grid variables) whose merged count is 0 or at least k (`fleet_sources.published_cells`, computed once in `load_wind_tracker` as `Publish latitude` / `Publish longitude`); `add_grid_cells` stops the run if a cell would still hold 1 to k−1 restricted rows. Before step 8, 31 of the 165 boxes of the 2025 fleet (per bucket) held one or two phases (44 phases, 1 254 MW; e.g. single offshore farms of 227, 160 and 135 MW). Now 36 phases (894 MW) of 27 boxes are written to a neighbouring box, at most 109 km away (the 2015 as-built fleet, for comparison: 33 thin boxes, 38 phases, 388 MW moved, at most 115 km). The 1 815 phases of the 2025 fleet sit in 138 published boxes, each with at least 3. Grid totals still equal the country series (`verify_release`). |
| Correction factors | One factor per area, as before. |
| QA tables with farm rows (`fleet_qa.py`: `wind_fleet_qa.csv`, `*_2025_changes.csv`) | ENS rows replaced by aggregate rows per country, installation type and reason / status (`fleet_sources.published_farm_table`): no names, IDs, dates or coordinates; MW and number of rows only. |
| Register reviews and totals QA (`review_DK.md`, `dk_*.csv`, `fleet_totals_qa`) | Yearly and per-zone totals only. |
| Repository | No ENS data: the files and the derived table stay under `fleet_registers/DK/ens/`. |

Options not taken: dropping Denmark from the gridded output (loses the spatial pattern that the
0.25° boxes keep), or using ENS only to scale GEM's 126 rows (keeps GEM's 0.65 coverage of the
spatial distribution and the history before 2010).

## Norway (NVE)

**Status: implemented** for wind, onshore and offshore (`config.WIND_FLEET_SOURCES["Norway"] = "nve"`,
no GEM supplement).

| | |
|---|---|
| Source | NVE wind power API (https://api.nve.no/web/WindPowerplant/GetWindPowerPlants: every plant NVE lists, in and out of operation, with its turbine groups; `GetWindPowerPlantsInOperation`) and the Vindkraft2 map service (https://kart.nve.no/enterprise/rest/services/Vindkraft2/MapServer: turbine points, layer 4; plant points, layers 0–2 and 5–7; EPSG:25833) |
| Licence | NLOD 2.0 (Geonorge record ac249604-cd82-490c-83cc-9cd24fe18088, "Åpne data"); attribution "Norges vassdrags- og energidirektorat (NVE), Vindkraftverk, NLOD 2.0" |
| Snapshot | `fleet_registers/NO/nve/2026-12-05/` (MANIFEST.json; `derived/nve_groups.parquet`, 425 turbine groups; `nve_turbines.parquet`, 1 384 turbine points). Downloaded from cyclone1. |
| Scripts | `scripts/fetch_no_registers.py`, `fleet_nve.py`, `scripts/register_review_qa.py --country NO` |

**Phases.** 72 plants (65 in operation), 425 turbine groups (number, kW, maker, type, date in and
out of operation). Groups of a plant are merged when they share the year in operation, the date out
of operation and maker + type + kW: 120 phases (94 operating, 26 retired; the plants and groups out
of service are retired phases with their dates). Coordinates: the centroid of the plant's turbine
points (393 groups), else its plant point (28), else a map plant with the same first name word
(Lindesnes → "Lindesnes vindkraftverk - reetablering"; Valsneset testpark → Valsneset). Left out:
Fjeldskår (5 × 750 kW, 1998–2019) and Kvalnes (400 kW, 1991–2018), which have no point. Hub height
and rotor are the plant averages (NVE gives none per group). Zephyros (Hywind Demo at Karmøy, 2.3 MW
from 2009; 3.6 MW 2021–2026) is "Offshore floating". In the 2025 fleet: 95 phases, 5 082 MW (GEM with
the corrections: 67 rows, 5 078 MW).

**No GEM supplement.** NVE licenses every grid-connected plant and the official totals are built
from its list. The default rule (5 km, ±30 %) would keep 9 GEM rows (417 MW): Tonstad (208 MW) and
Hennøy (50 MW), which GEM places 8–10 km from NVE's turbines; two Hundhammerfjellet rows that lump
NVE's 17 groups differently; and five offshore test areas (Karmøy, Kvitsøy, Rennesøy, MET Centre ×2;
10 MW "operating" each in GEM) that are unbuilt apart from Zephyros.

**The existing corrections and exclusions.** The 11 Norwegian rows of
`data/wind_fleet_corrections.csv` and the 2 exclusions (Pohjoinen, a duplicate of Sørfjord;
Hywind Tampen, off-grid) now apply to GEM before the replacement (see
[How a source is switched on](#how-a-source-is-switched-on)), so they keep working for the GEM path
and for the "before" fleet; NVE gives the same years from the register itself (`review_NO.md` lists
each one with the NVE phases within 10 km). `tests/test_wind_fleet.py` checks GEM's Norwegian rows
against NVE's list with config's sources minus Norway, and the configured fleet (NVE) against the
same list and zones.

**Totals** (31 December, MW):

| Year | GEM (corrected) | NVE | Energy-Charts | Ratio to ENTSO-E NGC, before / after |
|---|---:|---:|---:|---|
| 2010 | 456 | 419 | – | 1.01 / 0.93 |
| 2014 | 821 | 851 | 630 | 0.96 / 0.99 |
| 2016 | 834 | 865 | 900 | 0.96 / 1.00 |
| 2018 | 1 427 | 1 686 | 2 260 | 0.82 / 0.96 |
| 2020 | 3 674 | 3 972 | 5 110 | 0.95 / 1.03 |
| 2022 | 4 678 | 5 072 | 5 130 | 0.92 / 0.99 |
| 2025 | 5 078 | 5 082 | 5 140 | 0.99 / 0.99 |

(ENTSO-E NGC's own values are not redistributed: step 9; they are in the full official table.)

SSB 2025: 5 063 MW (1.00 before and after). Mean |1 − ratio| against ENTSO-E NGC 2010–2025: 0.068
before, 0.042 after; against the preferred value per year (SSB, Energy-Charts, NGC): 0.137 before,
0.122 after. Energy-Charts' Norwegian series runs about a year ahead of ENTSO-E's and of NVE's
commissioning dates in 2017–2020 (its 2019 value 3 870 MW is within 0.1 % of NGC's 2020 value), which
makes both fleets look short in those years. Offshore: NVE 5.9 MW in 2025 (NGC the same); GEM had
50 MW (the test areas).

**Zones** (end of 2025, against NVE's list): NO1 385 / 385, NO2 1 431 / 1 431, NO3 2 108 / 2 108, NO4
1 159 / 1 159 MW (ratio 1.00 each; GEM before 0.98, 1.02, 0.99, 0.99). The zone from coordinates
agrees with NVE's own elspotområde field for every phase in operation.

## PV totals in Sweden, Denmark and Norway

*Superseded by step 5b ([Distributed PV](#distributed-pv)): all three now take their distributed PV
from Eurostat's totals (official residual). The check below is kept as the record.*

Checked, not changed (`pv_totals_qa.csv` of `fleet_totals_qa_UK_SE_DK_NO_2026-12-05`). PV stays GEM
in all three. Fleet = utility (× the TZ scaling multiplier) × the country's distributed scale, on 31
December, against the preferred official value (national totals, rooftop included; ENTSO-E NGC's
values are not redistributed, step 9, so only their ratio is shown):

| Year | SE fleet | SE official | ratio | DK fleet | DK official | ratio | NO fleet | NO official | ratio |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2012 | 0 | NGC | 0.00 | 508 | NGC | 1.25 | 0 | 0 | |
| 2014 | 7 | NGC | 0.09 | 731 | 600 (EC) | 1.22 | – | – | |
| 2015 | 14 | NGC | 0.13 | 711 | 600 (EC) | 1.18 | – | – | |
| 2018 | – | – | | 1 136 | 1 010 (EC) | 1.12 | 45 | NGC | 1.00 |
| 2020 | – | – | | 1 480 | 1 300 (EC) | 1.14 | – | – | |
| 2022 | – | – | | 2 662 | 2 320 (EC) | 1.15 | – | – | |
| 2023 | 1 467 | 3 200 (EC) | 0.46 | 4 310 | 3 730 (EC) | 1.16 | 12 | 10 (EC) | 1.21 |
| 2024 | 2 922 | 5 000 (EC) | 0.58 | 3 674 | 3 230 (EC) | 1.14 | 24 | 20 (EC) | 1.21 |
| 2025 | 4 516 | 5 000 (EC) | 0.90 | 3 545 | 3 120 (EC) | 1.14 | 49 | 40 (EC) | 1.23 |

- **Sweden**: close in 2025 (0.90), far below before: GEM's Swedish utility PV is recent (215 MW in
  2023, 663 MW in 2025), and distributed PV is taken as utility × the 2025 scale (6.8), so the
  as-built series assumes that rooftop PV grew with the farms. 0.13 in 2015, 0.46 in 2023. The
  official table has no Swedish PV value for 2016–2022. This is the known limit of the undated
  distributed method (Germany is dated from MaStR); a dated distributed series for Sweden
  (Energimyndigheten's yearly grid-connected PV statistics) would fix it. Not changed here.
- **Denmark**: 1.12–1.25 in every year: the fleet is in MWp (DC) and Energy-Charts gives AC, so a
  ratio of about 1.15 is the DC/AC ratio. Both official series fall after 2023 (Energy-Charts 3 730
  → 3 120 MW; ENTSO-E NGC similarly, to about 3.2 GW on 1 January 2025). This looks like a revision in the
  sources, not a fleet error. The table above is the superseded step-4 fleet (scaled to the official
  values); with the like-for-like TZ replacement (106 TZ rows, 389 MW; m = 1.148) Denmark's fleet
  keeps GEM's own growth and does not follow the official values down: 1.54 in 2025 (raw; 4 794
  against 3 120 MW), as v1.2.0 with the TZ rows (1.52).
- **Norway**: GEM has no Norwegian distributed row (scale 1), so only utility PV is modelled. After
  the TZ drop (7 TZ rows, 13 MW) the remaining rows are scaled like for like (m = 1.687): 39 MW raw
  (31 MWac-eq) in 2025, as before the drop; the table above shows the superseded step-4 values
  (scaled to the official ones). Sweden has no TZ row and is not scaled. The Norwegian official
  values are small and inconsistent (ENTSO-E NGC under 50 MW for 2018, Energy-Charts 10 MW for 2023).
  Norway's total PV including rooftop systems is not in the official table.

## Italy (Terna and GSE, step 6)

Step 6 fixes Italy's official rows, scales Italy's wind to Terna's regional totals, scales utility PV
to Energy-Charts' series of plants of 1 MW and more, and takes distributed PV from Terna's all-PV total.
QA: `uncalibrated-v1.2/qa/fleet_totals_qa_IT_2026-12-06/` (`fleet_totals_qa.md`, `zone_totals_qa.md`,
`it_qa.md` and its CSV tables; `scripts/it_qa.py`). Latest, with step 6b and the PV cap of 3 (step 6c):
`uncalibrated-v1.2/qa/fleet_totals_qa_IT_licence_2026-12-06/`.

### Sources

| Source | Coverage | Per-plant data | Licence / terms | Used |
|---|---|---|---|---|
| Terna, "Dati statistici sull'energia elettrica in Italia", chapter on plants (Tabella 21 national, kW; Tabella 22 per region, MW); 11 editions, `IT/terna/2026-12-06/` | Wind and PV, gross capacity ("potenza efficiente lorda") and number of plants, 31 December: national 2009–2010 and 2013–2025, per region 2010, 2014, 2016–2018, 2020–2025 | No (aggregates only). Terna's API needs registration and was not used | Legal notes (https://www.terna.it/it/note-legali): reproduction "esclusivamente per uso personale e non commerciale" with the source cited; other uses need Terna's prior consent. **Not an open licence.** Terna, personal/non-commercial terms; used as a target, not redistributed; permission requested | Yes, internally (Emil, 6 December 2026): wind targets, PV distributed residual, QA; in the repository's official tables with `Redistributable` = no, left out of the published tables |
| GSE, Rapporto statistico Solare Fotovoltaico 2025 and Energia da FER 2024, `IT/gse/2026-12-06/` | PV by size class and region (MW DC, nominal); FER by source | No. Atlaimpianti (per-plant map) forbids download in its terms | gse.it footer: CC BY-NC-SA 3.0 IT; the PDFs state none. **Not an open licence** | Check only (PV above 1 MW: 9 607 MWp in 2024, 13 286 MWp in 2025); no value in any table |
| Eurostat nrg_inf_epcrw, `IT/eurostat/2026-12-06/` | Wind 2000–2024 (RA300, RA310, RA320), PV 2008–2024 (RA420, with AC and DC parts), net, year-end | No | CC BY 4.0 | Yes: wind 2000–2024 (25 rows; targets for 2000–2008, 2011–2012), PV (already in the table from step 5b) |
| ISPRA | National figures taken from Terna | No | CC BY 4.0 | No (adds nothing to Terna) |
| JRC-PPDB-OPEN | Large plants | Yes | CC BY 4.0 | No: covers only a small part of Italian wind |
| Other per-plant lists (PoliMi data on Zenodo, regional portals) | — | Partly | Derived from non-open sources, or locations and permit applications only | No |

**No openly licensed per-plant register exists for Italian wind or PV**, so GEM stays the farm list
and the gap is filled by estimate rows. Terna's tables are the only regional series. **Decided by
Emil on 6 December 2026 (step 6c): Terna is used internally, not republished.** It stays the source
of Italy's targets (regional wind totals, the national all-PV series of the distributed residual);
nothing in the fleet changes. Its rows are marked `Redistributable` = no and left out of the
published tables; the README says where to get them. The regional split of utility PV does not use
Terna: it follows GEM's 2025 utility fleet (`pv_regional_scaling.split_national`); Terna's regional PV
appears only in the QA (`it_qa.py`, column "Terna all PV").

### Official tables

Before, Italy had one Terna figure for the end of 2025 in `NATIONAL_WIND`, and its PV rows were
Energy-Charts', ENTSO-E's and Eurostat's. Energy-Charts' and ENTSO-E's Italian PV (A68, NGC
2019–2025) follow plants of 1 MW and more (Energy-Charts 2025: 11 870 MW; ENTSO-E A68 on 1 January
2026: 11 872 MW; Terna's all-PV total is about 3.7 times as much), so "the broken PV series" was a series without rooftop
PV taken for a total: utility + distributed was compared with, and the old notes said "includes
rooftop PV" of, a value that has none. Fixed (`scripts/fetch_official_capacity.py`, `italy_rows`):

- Terna, national (Area `IT`) and per region (Area `IT-21` … `IT-88`, ISO 3166-2), wind and PV,
  the latest edition per year (218 wind and 235 PV rows; national 15 each). Terna's wind is on- and offshore together
  (offshore: Beleolico, Taranto, 30 MW from 2022). Terna's PV is GSE's nominal (DC) capacity, all
  sizes, rooftop included (Note "includes rooftop PV: yes"; AC/DC: DC). Terna's printed PV values for
  2009–2015 were revised later (2010: about 3 % below Eurostat's revised 3 592 MW) and are "not used
  in QA"; Eurostat covers those years.
- Eurostat wind 2000–2024 (25 rows; net, slightly below Terna's gross value).
- Italy's Energy-Charts and ENTSO-E PV rows are marked "rooftop PV not included" (they follow plants of
  1 MW and more); Eurostat's Italian PV is noted as DC up to 2020 (equal to Terna's value in
  2016–2020) and AC from 2021.
- The regional rows do not change the national value: the national value is the row with Area `IT`
  (`compare_to_official` and `pv_distributed.official_year_ends` select by Area).

Terna's values are not reproduced here (step 9: Terna's terms forbid redistribution); they are in
Terna's yearbook, "Dati statistici sull'energia elettrica in Italia", chapter "Impianti di
generazione", Tabella 21 (national, kW) and Tabella 22 (per region, MW), and in the full official
tables outside git (`official_tables.py`). In round figures: national wind grows from about 6 GW
(2010) to about 14 GW (2025); national PV (DC, all sizes) from about 19 GW (2016) to about 44 GW
(2025), most of it after 2022.

### Wind: diagnosis

GEM's Italian onshore fleet against the official total on 31 December (ratio before):

| Year | GEM onshore | Official source | Ratio GEM / official | Energy-Charts (≥ 1 MW) |
|---|---:|---|---:|---:|
| 2005 | 841 | Eurostat (1 635) | 0.51 | – |
| 2010 | 3 757 | Terna | 0.65 | – |
| 2015 | 6 109 | Terna | 0.67 | 8 740 |
| 2020 | 7 148 | Terna | 0.66 | 10 300 |
| 2024 | 8 162 (+30 offshore) | Terna | 0.63 | 12 230 |
| 2025 | 8 216 (+30 offshore) | Terna | 0.61 | 12 880 |

The gap grows from 0.8 GW (2005) to about 5 GW (2025). Causes, from GEM against Terna:

- **Small plants**: GEM has no Italian wind row below 5 MW; Terna counts more than 6 000 wind plants
  in 2025 against GEM's 271 rows. Plants below 1 MW alone are about 600 MW (Terna − Energy-Charts).
- **Undated operating rows**: 82 rows (2 195 MW) have no start year and are in no fleet (step 3).
- **No history**: one retired row and no repowering in GEM, so the fleet only grows.

Offshore: Beleolico (Taranto, 30 MW, 2022) is Italy's only offshore farm; GEM has it.

### Wind: method

`wind_regional_scaling.py` (configuration `config.WIND_REGIONAL_SCALING`, Italy only; generic for
the next countries): per region and year, the official onshore capacity (Terna's regional values,
the listed offshore taken off where the source gives no split) minus GEM's onshore capacity in
operation; the national gap caps the sum. Years with a national value only (Terna 2009, 2013, 2015,
2019; Eurostat 2000–2008, 2011–2012) share it by the regions of the nearest Terna year; Friuli-Venezia
Giulia's wind is not published ("..") in most years and takes the residual. The added capacity is
built in cohorts (removed oldest first where the gap falls) and cut into pieces of about 10 MW,
placed at GEM's farms of the region in proportion to their capacity (undated operating rows
included: they are real farms; a region without a farm gets its capital; replaced by step 6b, below). The rows are flagged
`CERFRES estimate` = True, Source "CERFRES estimate (wind regional scaling to Terna, Eurostat
nrg_inf_epcrw)", IDs `WSCALE_IT:...`, and never appear as farms in the published farm table (one
aggregate per region and year). 938 estimate rows.

Italy, wind on 31 December (MW):

| Year | GEM onshore | Offshore | Target source | Ratio before | Ratio after |
|---|---:|---:|---|---:|---:|
| 2010 | 3 757 | 0 | Terna | 0.646 | 1.000 |
| 2011 | 4 845 | 0 | Eurostat (6 918) | 0.700 | 1.000 |
| 2012 | 5 542 | 0 | Eurostat (8 102) | 0.684 | 1.000 |
| 2013 | 5 805 | 0 | Terna | 0.678 | 1.000 |
| 2014 | 5 894 | 0 | Terna | 0.677 | 1.000 |
| 2015 | 6 109 | 0 | Terna | 0.667 | 1.000 |
| 2016 | 6 205 | 0 | Terna | 0.659 | 1.000 |
| 2017 | 6 414 | 0 | Terna | 0.657 | 1.000 |
| 2018 | 6 632 | 0 | Terna | 0.646 | 1.000 |
| 2019 | 7 148 | 0 | Terna | 0.667 | 1.000 |
| 2020 | 7 148 | 0 | Terna | 0.655 | 1.000 |
| 2021 | 7 266 | 0 | Terna | 0.644 | 1.000 |
| 2022 | 7 633 | 30 | Terna | 0.646 | 1.000 |
| 2023 | 7 857 | 30 | Terna | 0.639 | 1.000 |
| 2024 | 8 162 | 30 | Terna | 0.631 | 1.000 |
| 2025 | 8 216 | 30 | Terna | 0.610 | 1.000 |

Ratio = (GEM onshore + offshore) / official before, (GEM + added estimate) / official after; the
added capacity (estimate rows) is the difference. The totals after scaling equal the official
values, so they are not listed for Terna's years (step 9). 2005: 841 + 794 = 1 635 (Eurostat;
0.51 → 1.00). Every year 2005–2025 is at 1.00 after.

Per region, end of 2025 (target onshore = Terna, Puglia minus Beleolico's 30 MW; MW of GEM, ratios
to Terna's regional value):

| Region | GEM onshore (MW) | GEM undated, no fleet (MW) | Ratio before | Ratio after |
|---|---:|---:|---:|---:|
| Piemonte (IT-21) | 0 | 12 | 0.00 | 1.00 |
| Valle d'Aosta (IT-23) | 0 | 0 | 0.00 | 1.00 |
| Lombardia (IT-25) | 0 | 0 | 0.00 | 1.00 |
| Trentino-Alto Adige (IT-32) | 0 | 0 | 0.00 | 1.00 |
| Veneto (IT-34) | 0 | 0 | 0.00 | 1.00 |
| Friuli-Venezia Giulia (IT-36) | 0 | 0 | – (".." in Terna's table; residual 0) | – |
| Liguria (IT-42) | 0 | 0 | 0.00 | 1.00 |
| Emilia-Romagna (IT-45) | 23 | 0 | 0.51 | 1.00 |
| Toscana (IT-52) | 127 | 0 | 0.88 | 1.00 |
| Umbria (IT-55) | 0 | 0 | 0.00 | 1.00 |
| Marche (IT-57) | 0 | 0 | 0.00 | 1.00 |
| Lazio (IT-62) | 52 | 0 | 0.67 | 1.00 |
| Abruzzo (IT-65) | 195 | 69 | 0.90 | 1.00 |
| Molise (IT-67) | 294 | 62 | 0.72 | 1.00 |
| Campania (IT-72) | 1 255 | 501 | 0.57 | 1.00 |
| Puglia (IT-75) | 1 801 (+30 offshore) | 376 | 0.49 | 1.00 |
| Basilicata (IT-77) | 835 | 274 | 0.53 | 1.00 |
| Calabria (IT-78) | 917 | 40 | 0.73 | 1.00 |
| Sicilia (IT-82) | 1 603 | 758 | 0.64 | 1.00 |
| Sardegna (IT-88) | 1 113 | 103 | 0.94 | 1.00 |
| **Italy** | **8 216 (+30)** | **2 195** | **0.61** | **1.00** |

Zones (ENTSO-E A68 has Italy as a whole only): the fleet after scaling (= Terna) is 1.05 times A68's
12 905 MW on 1 January 2026 (A68 is net and covers units of 1 MW and more).

The placement above is step 6's. Step 6b (below) keeps every total and changes where the estimate
rows sit, and brings the undated farms into the fleet.

### PV

**Utility PV.** No official series of large plants per region exists. Energy-Charts' Italian PV
(CC BY 4.0, MWac, 2014–2025) follows plants of 1 MW and more (ENTSO-E A68 gives the same: 11 872 MW
on 1 January 2026; GSE's plants above 1 MW, 13 286 MWp at the end of 2025, agree within the DC/AC
ratio), so it is the utility target (`data/pv_regional_targets.csv`, `italy_targets` in
`scripts/build_pv_targets.py`). Italy changes from like-for-like TZ scaling (m = 1.101) to scaling
to that series. 71 % of GEM's Italian utility PV in the 2025 fleet is undated (2 913 of 4 078
MWac-eq) and so not in the as-built fleet; one national factor (11 870 / 1 165 = 10.2 on the dated
rows) put 4.6 GW of utility PV in Lazio, more than Terna's 4.1 GWp of PV in all there, and none in
Lombardia. The national target is therefore shared by region in proportion to GEM's 2025 utility
fleet with its undated rows (`pv_regional_scaling.split_national`); a region without dated rows gets
a carrier row at its capital (Lombardia, Trentino-Alto Adige, Liguria, Toscana, Umbria, Marche,
Molise, Basilicata), and before 2014 the national level follows the dated rows. The 2025 fleet
(`_2025` series, grid) scales all GEM rows by one factor (11 870 / 4 078 = 2.91). A region with very few
dated rows still has its share on them (Calabria: 316 MWac-eq on one 1 MW farm; Emilia-Romagna 842
on 14 MW). Step 6b (below) fixes this.

**Distributed PV**: official residual (`config.PV_DISTRIBUTED_METHOD`), with Terna's all-PV series
(2016–2025; Eurostat 2008–2015, DC up to 2020), MWp/dc: D = max(0, O / 1.25 − U). 2025 has Terna's
value, so nothing is held.

Italy in December, MWac-equivalent (official = all PV / 1.25):

| Year | Utility before | Utility after | Energy-Charts ≥ 1 MW | Distributed before | Distributed after | Total before | Official (Eurostat years) | Ratio before | Ratio after | Source |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 2010 | 158 | 2 001 | – | 884 | 872 | 1 042 | 2 874 | 0.36 | 1.00 | Eurostat |
| 2011 | 327 | 4 142 | – | 1 830 | 6 362 | 2 157 | 10 505 | 0.21 | 1.00 | Eurostat |
| 2012 | 364 | 4 611 | – | 2 037 | 8 817 | 2 401 | 13 428 | 0.18 | 1.00 | Eurostat |
| 2013 | 392 | 4 966 | – | 2 194 | 9 582 | 2 586 | 14 548 | 0.18 | 1.00 | Eurostat |
| 2014 | 394 | 4 980 | 4 980 | 2 200 | 9 895 | 2 593 | 14 875 | 0.17 | 1.00 | Eurostat |
| 2015 | 411 | 4 770 | 4 770 | 2 298 | 10 351 | 2 710 | 15 121 | 0.18 | 1.00 | Eurostat |
| 2016 | 411 | 4 660 | 4 660 | 2 298 | 10 767 | 2 710 | – | 0.18 | 1.00 | Terna |
| 2017 | 411 | 4 720 | 4 720 | 2 298 | 11 026 | 2 710 | – | 0.17 | 1.00 | Terna |
| 2018 | 434 | 4 720 | 4 720 | 2 426 | 11 366 | 2 860 | – | 0.18 | 1.00 | Terna |
| 2019 | 434 | 4 870 | 4 870 | 2 426 | 11 822 | 2 860 | – | 0.17 | 1.00 | Terna |
| 2020 | 687 | 4 980 | 4 980 | 3 842 | 12 340 | 4 529 | – | 0.26 | 1.00 | Terna |
| 2021 | 713 | 5 140 | 5 140 | 3 985 | 12 935 | 4 698 | – | 0.26 | 1.00 | Terna |
| 2022 | 751 | 5 430 | 5 430 | 4 200 | 14 621 | 4 951 | – | 0.25 | 1.00 | Terna |
| 2023 | 870 | 5 930 | 5 930 | 4 862 | 18 326 | 5 732 | – | 0.24 | 1.00 | Terna |
| 2024 | 1 132 | 8 920 | 8 920 | 6 325 | 20 682 | 7 457 | – | 0.25 | 1.00 | Terna |
| 2025 | 1 283 | 11 870 | 11 870 | 7 170 | 23 080 | 8 452 | – | 0.24 | 1.00 | Terna |

(Terna's values are not redistributed, step 9; ratio = total / official.)

"Before" is step 5c: like-for-like utility, distributed on the constant scale (6.589). The 2025
fleet: utility 4 493 → 11 870 MWac-eq, distributed 25 111 → 23 080 MWac-eq (scale 6.589 → 2.944;
GEM's distributed row is 30 206 MW). The as-built total was 0.17–0.36 of the official value in every
year; it is 1.00 after.

Utility PV per region, December 2025 (MWac-eq; GEM without the like-for-like factor of step 5c;
for scale, "after" as a share of Terna's regional all-PV value / 1.25):

| Region | GEM dated | After | GEM 2025 fleet (with undated) | After / Terna all PV |
|---|---:|---:|---:|---:|
| Piemonte | 70 | 859 | 295 | 0.29 |
| Lombardia | 0 | 432 (capital) | 148 | 0.09 |
| Veneto | 94 | 658 | 226 | 0.19 |
| Friuli-Venezia Giulia | 19 | 288 | 99 | 0.25 |
| Emilia-Romagna | 14 | 842 | 289 | 0.26 |
| Toscana | 0 | 222 (capital) | 76 | 0.16 |
| Marche | 0 | 358 (capital) | 123 | 0.26 |
| Lazio | 453 | 2 474 | 850 | 0.75 |
| Abruzzo | 16 | 378 | 130 | 0.37 |
| Campania | 45 | 642 | 221 | 0.44 |
| Puglia | 241 | 1 710 | 588 | 0.52 |
| Calabria | 1 | 316 | 109 | 0.41 |
| Sicilia | 92 | 1 287 | 442 | 0.44 |
| Sardegna | 120 | 1 017 | 349 | 0.61 |
| Others (Valle d'Aosta, Trentino-Alto Adige, Liguria, Umbria, Molise, Basilicata) | 0 | 387 | 133 | 0.16 |
| **Italy** | **1 165** | **11 870** | **4 078** | **0.34** |

### Placement on real farms (step 6b)

**Step 6 added a region's missing capacity at its dated GEM farms only, in proportion to their
capacity, while real farms without a start date stayed out of every fleet**: 82 Italian wind rows
(2 195 MW) and 1 062 utility PV rows (2 915 MWac-eq, 71 % of GEM's Italian utility PV). The added
capacity piled up on a few dated farms: Calabria 316 MWac-eq of PV on one 1 MW farm (multiplier 316),
Emilia-Romagna 62×, Puglia's wind 4×. Step 6b (`farm_placement.py`, `config.WIND_PLACEMENT` and
`config.PV_PLACEMENT`, Italy only; generic for any country by configuration) changes only where the
capacity sits and when the undated real farms start. Every regional and national total is that of
step 6 (largest difference 7·10⁻¹³ MW per region and year; `fleet_totals_qa.py` and `zone_totals_qa.py`
give the same values as step 6 to 10⁻¹¹ MW). QA: `uncalibrated-v1.2/qa/fleet_totals_qa_IT_placement_2026-12-06/`
(`it_qa.md`, section "Step 6b", and `it_placement_*`, `it_imputed_*`, `it_farm_check_*` CSVs).

1. **Undated real farms first.** In each region, the room for real farms is what step 6 added there
   (wind: A_r(y) on 31 December; PV: the region's monthly target minus its dated rows in operation).
   The undated operating farms get a start one at a time, largest first, at the earliest year (wind)
   or month (PV) from which they fit under that room in every later year or month (a farm never
   retires); so the fleet follows the target as closely as possible and never exceeds it. GEM's own
   hints come first: a phase numbered n starts no earlier than a dated phase < n of the same project
   (GEM location ID, else project name) and after an undated one; a repowering phase ("RP") not before
   the old phase ended. GEM has no announced or construction year, and its phase IDs follow when GEM
   added a row, not when it was built, so they are not used. Wind farms start on 1 July of the
   imputed year (step 6's estimate pieces are removed on 30 June, so a farm replaces them without a
   gap); PV rows on the first day of the month. They keep their capacity and location and are flagged
   `Start year imputed (CERFRES)` = True, with "; start year imputed (CERFRES)" appended to Source. A
   farm that fits nowhere stays undated and in no fleet (PV: its multiplier is 0, also in the 2025
   fleet) and is listed in `it_imputed_*.csv`.
2. **Then the rest, with a cap per farm.** The remaining gap is spread over the region's real farms
   (dated and imputed) in proportion to capacity, with at most `max_scale` − 1 times a farm's own
   capacity added (default `max_scale` = 2: at most doubled; Italy's utility PV 3 from step 6c, see
   below). The overflow goes to the farms with room left. As the cap is proportional to capacity, PV
   takes k = min(target / W, max_scale) for every real row of the region and month; wind cuts each
   cohort into pieces of about 10 MW and gives a piece to farms
   drawn by capacity, each taking at most its remaining room in the piece's years.
3. **Overflow beyond every cap (the rule chosen): grid points inside the region.** The grid is the
   country's populated 0.25° cells of the WorldPop 2026 raster that the distributed-PV grid already
   uses, at their population-weighted centroid; a cell belongs to the region of its nearest anchor (a
   GEM row whose place names map to a region, or a regional capital; there are no region polygons,
   see `regions.py`). PV: one carrier row per cell, weighted by population (as distributed PV), IDs
   `PVSCALE:grid:...`. Wind: pieces drawn over the region's cells weighted by the density of its real
   farms in operation (Gaussian kernel, σ = 20 km), uniform over its cells where it has none
   (Liguria, Veneto, Marche, ...); `Wind scaling location` = `grid:<cell>`. A region without any cell
   would keep step 6's capital.

**Undated farms brought in.** Wind: 78 of 82 rows, 2 093 MW, imputed 2000–2024 (half in 2009–2012);
left out 4 rows, 102 MW, where the room is smaller than the farm: Cocullo (31 MW) and Marsica 2 (28 MW)
in Abruzzo (Terna leaves 21 MW above the dated farms), Bortigiadas (18 MW) and Guardionara (25 MW) in
Sardegna (77 MW of room, 60 MW taken by Anglona and Siamanna). Hints used: Alcamo phase 2 after phase 1
(2011; imputed 2021), Camporeale's repowering after the old phase ended (2023). Utility PV: all 1 062
rows (2 915 MWac-eq), imputed 2009–2011 (47, 343, 672 rows): before 2014 the national target follows
the dated rows times Energy-Charts' first value (step 6), which leaves room for them as soon as each
region's target is defined. This agrees with Italy's PV build-up (Conto Energia, 2010–2011), but it is
an assumption, not a date.

**Per-farm check** (`it_farm_check_*.csv`): no farm above the cap (wind 349 farms, PV 1 252 rows); in
step 6, 45 wind farms and 1 106 PV rows were above 2×.

Wind per region, 31 December 2025 (MW; step 6 → 6b; regions without farms put everything on the
grid in both, step 6 at the capital):

| Region | Real dated | Real imputed (6b) | Estimate at farms | Estimate on grid | Total | Largest multiplier |
|---|---:|---:|---:|---:|---:|---:|
| Piemonte | 0 | 12 | 19 → 5 | 0 → 1 | 19 | 1.57 → 1.45 |
| Emilia-Romagna | 23 | 0 | 22 → 22 | 0 | 45 | 1.98 → 1.96 |
| Toscana | 127 | 0 | 17 → 17 | 0 | 144 | 1.42 → 1.32 |
| Lazio | 52 | 0 | 26 → 22 | 0 → 4 | 78 | 1.96 → 1.49 |
| Abruzzo | 195 | 10 | 21 → 11 | 0 | 216 | 1.45 → 1.38 |
| Molise | 294 | 62 | 113 → 51 | 0 | 407 | 2.05 → 1.64 |
| Campania | 1 255 | 501 | 955 → 454 | 0 | 2 210 | 2.84 → 2.00 |
| Puglia | 1 801 | 376 | 1 876 → 1 500 | 0 | 3 677 | 4.00 → 2.00 |
| Basilicata | 835 | 274 | 731 → 457 | 0 | 1 566 | 2.84 → 2.00 |
| Calabria | 917 | 40 | 333 → 293 | 0 | 1 250 | 1.92 → 2.00 |
| Sicilia | 1 603 | 758 | 908 → 151 | 0 | 2 511 | 2.22 → 1.81 |
| Sardegna | 1 113 | 60 | 77 → 17 | 0 | 1 190 | 1.51 → 1.24 |
| No farm (Valle d'Aosta, Veneto, Liguria, Umbria, Marche, Lombardia, Trentino) | 0 | 0 | 0 | 181 → 181 | 181 | – |
| **Italy** | **8 216** | **2 093** | **5 098 → 3 000** | **181 → 187** | **13 495** (+30 offshore) | **4.00 → 2.00** |

Estimate rows: 938 → 816. Calabria's largest multiplier rises (1.92 → 2.00): pieces of about 10 MW,
drawn by capacity, can still fill one small farm up to the cap; the cap is a limit, not the share
(Calabria adds 0.32× on average).

**Italy's utility PV cap is 3 (step 6c, Emil, 6 December 2026); wind stays at 2.** With the cap of
2, 31 % of Italy's 2025 utility PV (3 710 MWac-eq) went to population-weighted grid points: the target
(11 870 MWac-eq) is 2.9 times GEM's whole utility fleet with its undated rows (4 078), shares by region
follow that fleet, so every region needs 2.9× and the cap of 2× left 0.9× for the grid. Population is
a poor proxy for utility PV, so `config.PV_PLACEMENT["Italy"]["max_scale"]` is 3. QA:
`uncalibrated-v1.2/qa/fleet_totals_qa_IT_licence_2026-12-06/` (`it_qa.md`, `fleet_totals_qa.md`,
`zone_totals_qa.md`).

Utility PV per region, December 2025 (MWac-eq; step 6 → 6b with cap 2 → cap 3; "carriers" are step 6's
capital or copy carriers and 6b's grid points):

| Region | Real dated | Real imputed (6b) | Added at farms | Carriers | Total | Largest multiplier |
|---|---:|---:|---:|---:|---:|---:|
| Piemonte | 70 | 225 | 789 → 295 → 564 | 0 → 269 → 0 | 859 | 12.3 → 2.00 → 2.91 |
| Lombardia | 0 | 148 | 0 → 148 → 283 | 432 → 135 → 0 | 432 | – → 2.00 → 2.91 |
| Trentino-Alto Adige | 0 | 14 | 0 → 14 → 27 | 42 → 13 → 0 | 42 | – → 2.00 → 2.91 |
| Veneto | 94 | 132 | 564 → 226 → 432 | 0 → 206 → 0 | 658 | 7.0 → 2.00 → 2.91 |
| Friuli-Venezia Giulia | 19 | 80 | 270 → 99 → 189 | 0 → 90 → 0 | 288 | 15.3 → 2.00 → 2.91 |
| Liguria | 0 | 4 | 0 → 4 → 7 | 11 → 4 → 0 | 11 | – → 2.00 → 2.91 |
| Emilia-Romagna | 14 | 276 | 828 → 289 → 553 | 0 → 263 → 0 | 842 | 61.9 → 2.00 → 2.91 |
| Toscana | 0 | 76 | 0 → 76 → 145 | 222 → 69 → 0 | 222 | – → 2.00 → 2.91 |
| Umbria | 0 | 61 | 0 → 61 → 116 | 177 → 55 → 0 | 177 | – → 2.00 → 2.91 |
| Marche | 0 | 123 | 0 → 123 → 235 | 358 → 112 → 0 | 358 | – → 2.00 → 2.91 |
| Lazio | 453 | 397 | 2 020 → 850 → 1 623 | 0 → 773 → 0 | 2 474 | 5.5 → 2.00 → 2.91 |
| Abruzzo | 16 | 114 | 362 → 130 → 248 | 0 → 118 → 0 | 378 | 23.6 → 2.00 → 2.91 |
| Molise | 0 | 38 | 0 → 38 → 72 | 110 → 34 → 0 | 110 | – → 2.00 → 2.91 |
| Campania | 45 | 176 | 598 → 221 → 422 | 0 → 201 → 0 | 642 | 14.4 → 2.00 → 2.91 |
| Puglia | 241 | 346 | 1 469 → 588 → 1 122 | 0 → 535 → 0 | 1 710 | 7.1 → 2.00 → 2.91 |
| Basilicata | 0 | 16 | 0 → 16 → 31 | 47 → 15 → 0 | 47 | – → 2.00 → 2.91 |
| Calabria | 1 | 108 | 315 → 109 → 207 | 0 → 99 → 0 | 316 | 316 → 2.00 → 2.91 |
| Sicilia | 92 | 350 | 1 195 → 442 → 844 | 0 → 402 → 0 | 1 287 | 14.0 → 2.00 → 2.91 |
| Sardegna | 120 | 230 | 897 → 349 → 667 | 0 → 318 → 0 | 1 017 | 8.5 → 2.00 → 2.91 |
| **Italy** | **1 165** | **2 915** | **9 307 → 4 080 → 7 790** | **1 398 → 3 710 → 0** | **11 870** | **316 → 2.00 → 2.91** |

**With the cap of 3, no utility PV is on grid points in any region or year** (December 2010–2025:
carriers 0 MWac-eq). In 2025 every real row of every region carries k = 11 870 / 4 078 = 2.91 (the
regional shares follow the 2025 fleet, so the factor is the same everywhere); the largest multiplier
per year is 1.3–2.1 in 2010–2023, 2.70 in 2024 and 2.91 in 2025. Per-farm check: 1 252 rows, none
above 3. Totals per region and year are unchanged (largest difference 5·10⁻¹³ MWac-eq). Utility PV
rows in Italy: 1 271 (step 6, 19 carriers) → 1 963 (cap 2, 711 grid carriers) → 1 285 (cap 3, 33 grid
carriers in Liguria and Basilicata, which have no dated row: together at most 2.5 MW, in 2009 only,
before their imputed farms start; since step 11 they end after their last month with capacity, so
they are no longer in the 2025 fleet with factor 0). `fleet_totals_qa.py` and `zone_totals_qa.py` give the values of
the cap-2 run (wind identical, PV within 1.5·10⁻¹¹ MW). The power
model is unchanged, but its inputs change: imputed rows have a start year (the model's single-axis
tracking applies from 2019 above 50 MW; imputed rows start in 2009–2011).

### Without Terna (fallback, step 6c)

Removing "Terna" from `config.WIND_REGIONAL_SCALING["Italy"]` and `config.PV_DISTRIBUTED_SERIES["Italy"]`
gives a valid fleet from Eurostat alone (`tests/test_terna_fallback.py`; the numbers below from the
real fleet, MW only, no weather). Wind: Eurostat's national onshore series (2000–2024, net); Eurostat
has no regional rows, so Italy is one region (`IT`), the 82 undated farms are imputed under the national
room (all 82, 2 195 MW; none left out) and 285 estimate rows sit at farms anywhere in Italy (none on
grid points; 353 farms, none above the cap of 2). The
added capacity A(y) is held at its 2024 value after 2024, so 2025 = Eurostat's 2024 value + what GEM's
dated farms add in 2025 (54 MW). PV: utility unchanged (Energy-Charts targets); distributed PV is
the residual of Eurostat's series (2008–2024), held at December 2024 after it.

Italy on 31 December, wind (MW, on- and offshore) and PV (MWac-eq, utility + distributed):

| Year | Wind, Eurostat case | Eurostat onshore | Wind ratio Eurostat / Terna case | PV, Eurostat case | Eurostat PV / 1.25 | PV ratio Eurostat / Terna case |
|---|---:|---:|---:|---:|---:|---:|
| 2010 | 5 794 | 5 794 | 0.997 | 2 874 | 2 874 | 1.000 |
| 2011 | 6 918 | 6 918 | 1.000 | 10 505 | 10 505 | 1.000 |
| 2012 | 8 102 | 8 102 | 1.000 | 13 428 | 13 428 | 1.000 |
| 2013 | 8 542 | 8 542 | 0.998 | 14 548 | 14 548 | 1.000 |
| 2014 | 8 683 | 8 683 | 0.998 | 14 875 | 14 875 | 1.000 |
| 2015 | 9 137 | 9 137 | 0.997 | 15 121 | 15 121 | 1.000 |
| 2016 | 9 384 | 9 384 | 0.997 | 15 426 | 15 426 | 1.000 |
| 2017 | 9 737 | 9 737 | 0.997 | 15 746 | 15 746 | 1.000 |
| 2018 | 10 230 | 10 230 | 0.997 | 16 086 | 16 086 | 1.000 |
| 2019 | 10 680 | 10 680 | 0.997 | 16 692 | 16 692 | 1.000 |
| 2020 | 10 871 | 10 871 | 0.997 | 17 320 | 17 320 | 1.000 |
| 2021 | 11 254 | 11 254 | 0.997 | 17 825 | 17 825 | 0.986 |
| 2022 | 11 850 | 11 821 | 0.999 | 19 644 | 19 644 | 0.980 |
| 2023 | 12 306 | 12 276 | 0.998 | 23 481 | 23 481 | 0.968 |
| 2024 | 12 959 | 12 929 | 0.998 | 28 350 | 28 350 | 0.958 |
| 2025 | 13 013 | – (held) | 0.962 | 31 300 | – (held) | 0.896 |

(The Terna case equals Terna's values by construction; they are not redistributed, step 9.)

Wind from 2022 includes Beleolico (30 MW offshore; Eurostat gives 0 offshore in 2022, 31 MW from
2023). Wind is 0.2–0.4 % below the Terna case (net against gross) in 2010–2024 and 3.8 % below in 2025
(no 2025 value). PV is equal up to 2020 (Eurostat's DC values equal Terna's) and lower from 2021:
Eurostat's Italian PV is AC from 2021, but the series is read in one rating (MWp/dc, as Terna's), so
2021–2024 are divided by 1.25 once too often (2024: 35 437 MW AC → 28 350 MWac-eq, 0.958 of the
Terna case); 2025 holds the 2024 distributed PV (31 300 MWac-eq, 0.896 of the Terna case). A fallback for use
would need a per-year rating for Eurostat's Italian PV (DC to 2020, AC from 2021): done in step 7
(`per_year_basis`, [Step 7](#step-7-the-remaining-countries)); the figures above are from before it.

### Decisions for Emil

- **GSE's terms** (CC BY-NC-SA 3.0 IT): GSE is used only as a check; nothing of it is in the tables.
- (Decided 6 December 2026, step 6c: Terna used internally, not republished (above); Italy's utility PV
  cap raised to 3 (below), wind stays at 2.)

## Step 7: the remaining countries

Step 7 takes every modelled country not finished in steps 1–6 (finished: DE, FR, ES PV, DK, UK, SE,
NO, RO, IT) whose 2025 wind or utility PV was more than 10 % and more than 100 MW off the best
official value, or more than 10 % off in 2015 or 2020. QA: `uncalibrated-v1.2/qa/fleet_totals_qa_step7_2026-12-06/`
(`fleet_totals_qa.py`, `zone_totals_qa.py`, and `step7_country_summary.md` / `.csv`,
`step7_wind_split_2025.csv`: method, ratios 2015 / 2020 / 2025 before and after against the QA's
preferred value and against Eurostat, the 2025 split). Before = `fleet_totals_qa_IT_licence_2026-12-06`.

### Wind: method

No openly licensed national per-plant register with dates was found for any of these countries
(below), so GEM stays the farm list and the missing onshore capacity is added by
`wind_regional_scaling.py` with step 6b's placement (`farm_placement.py`): undated real farms
first (imputed start year, largest first), then CERFRES estimate rows at real farms up to twice a
farm's capacity (`max_scale` 2), the rest on grid points weighted by farm density. Everything is
configuration (`config.WIND_REGIONAL_SCALING`, `config.WIND_PLACEMENT`); the code change is
`national_or_region_cells`: a country scaled as one region spreads its overflow over all its
density cells.

**Targets.** Per country the national end-2025 figure where one exists (`NATIONAL_WIND`), then
**Eurostat** (nrg_inf_epcrw, onshore, 2000–2024), then Energy-Charts. Eurostat comes before
Energy-Charts because **Energy-Charts' yearly values run ahead of the year end in several
countries**: Belgium's offshore shows Nobelwind (commissioned 2017) in 2016 and Rentel (2018) in
2017; the Netherlands' offshore shows Gemini and Borssele a year early (2019: 2 460 MW, Eurostat
957); Finland 2015: 1 080 MW against Eurostat's 1 005 and the Finnish wind association's 1 001.
In step 7 the QA kept its order (Energy-Charts before Eurostat), so in these countries its 2015 and
2020 ratios were against the earlier-running values (Belgium 2015 1.11, Latvia 1.36, Lithuania 1.18,
Luxembourg 0.53; 1.00 against Eurostat). Step 7b gives the QA and the targets one ranking
([Step 7b](#step-7b-follow-ups)). Spain: REE REData per autonomous community (wind,
2015–2025, `regions.REGIONS["Spain"]`, 19 ISO codes; aliases from `fleet_es`), so Spain is scaled
per community.

**Official-table fixes found on the way** (`WIND_OUTLIERS`, "not used in QA"): Litgrid's
Lithuanian wind 2015–2023 lags one year (each equals Eurostat's value for the end of the year
before); Bulgaria's Energy-Charts 2014 (360 MW) and A68 2015 (358 MW), below the years around them.

### Wind: per country

2025 ratio before → after against the QA's preferred value (2015 and 2020 against Eurostat in
brackets where Energy-Charts runs ahead); split of the 2025 fleet: real dated / real imputed /
synthetic at farms / synthetic on the grid (MW).

| Country | Target sources (licence) | Registers assessed | 2015 | 2020 | 2025 | 2025 split |
|---|---|---|---|---|---|---|
| Spain | REE REData per community (REE terms, attribution) > Eurostat > Energy-Charts | Electra (CC BY 4.0, patch, step 2); Castilla y León and Navarra (CC BY 4.0) regional candidates | 0.95 → 1.00 | 0.96 → 1.00 | 0.91 → 1.00 | 30 305 / 600 / 2 397 / 18 (3 undated rows, 95 MW, left out) |
| Poland | Ministry of Climate (single figure) > Eurostat | URE Mapa OZE (licence unclear) | 0.80 → 0.89 (1.00) | 0.78 → 0.96 (1.00) | 0.78 → 1.00 | 8 244 / 718 / 1 588 / 0 |
| Belgium | VREG/CWaPE/Brugel + BOP > Eurostat | Flanders permits (no commissioning dates), Wallonia none | 0.71 → 1.11 (1.00) | 0.70 → 0.96 (1.00) | 0.67 → 1.00 | 3 895 / 71 / 1 710 / 170 |
| Lithuania | Litgrid > Eurostat | INSPIRE points (no dates) | 1.02 → 1.18 (1.00) | 0.77 → 1.00 | 0.50 → 1.00 | 1 258 / 50 / 1 198 / 4 |
| Austria | IG Windkraft / WindEurope > Eurostat | IG Windkraft map (licence unclear); Lower Austria WFS (CC BY 4.0, commissioning field undefined) | 0.82 → 1.00 | 0.82 → 1.01 | 0.73 → 1.00 | 3 090 / 0 / 1 131 / 0 |
| Ireland | EirGrid > Eurostat (Energy-Charts transmission only) | SEAI wind farms CSV (CC BY 4.0, no dates) | – → 1.01 | – → 1.01 | 0.85 → 1.00 | 4 315 / 66 / 714 / 0 |
| Netherlands | CBS > Eurostat | RIVM turbines (no dates) | 0.47 → 0.80 (1.00) | 0.68 → 0.77 (0.89) | 0.92 → 1.00 | 9 622 / 1 145 / 977 / 0 |
| Serbia | Eurostat > Energy-Charts | Serbian register (partial) | – | 0.92 → 0.93 (1.00) | 0.54 → 1.00 | 594 / 10 / 506 / 0 |
| Croatia | HOPS > Eurostat | HOPS PDF (licence unclear) | 0.65 → 0.85 (1.00) | 0.67 → 1.00 | 0.80 → 1.00 (step 8: HOPS normal + trial operation, 1 314 MW) | 990 / 105 / 142 / 0 (step 7, against 1 237 MW) |
| Czech Republic | Eurostat > Energy-Charts (ERÚ 377.9 MW checks) | ERÚ XML (licence unclear) | 0.35 → 1.00 | 0.41 → 1.00 | 0.40 → 1.00 | 151 / 0 / 136 / 93 |
| Bulgaria | ESO > Eurostat | none | 0.87 → 1.00 | 0.87 → 1.00 | 0.85 → 1.00 | 608 / 0 / 107 / 0 |
| Finland | Renewables Finland (single figure) > Eurostat | Renewables Finland list (no answer on the licence: unused) | 0.75 → 0.93 (1.00) | 0.97 → 1.06 (0.99) | 0.91 → 1.00 | 8 558 / 0 / 875 / 0 |
| Latvia | CSP > Eurostat | none | 0.82 → 1.36 (1.00) | 0.51 → 0.98 (1.00) | 0.77 → 1.00 | 100 / 0 / 30 / 0 |
| Luxembourg | ILR > Eurostat | data.public.lu GeoJSON (CC0, no dates) | 0.21 → 0.53 (1.00) | 0.58 → 0.90 (1.00) | 0.57 → 1.00 | 132 / 0 / 99 / 0 |
| North Macedonia | RKE (146 MW, free use with citation) > Eurostat > Energy-Charts | none | 0.93 → 0.93 (1.01) | 0.93 → 0.93 (1.01) | 0.61 (Energy-Charts 120) → 1.00 (RKE 146) | 73 / 0 / 73 / 0 |
| Switzerland | Energy-Charts (BFE 110.76 MW checks) | BFE plants (opendata.swiss BY; planned) | 0.27 → 1.00 | 0.47 → 1.00 | 0.50 → 1.00 | 55 / 0 / 37 / 17 |

**Targets that fall at a change of source** (step 8). Croatia's target fell from Eurostat's 1 303.2
MW (2024) to HOPS's 1 237.15 MW (2025), which counts only plants in normal operation; the same HOPS
report lists 77 MW in trial operation, so 96 MW of estimate rows went in mid-2025 while Energy-Charts
grew from 1 240 to 1 310 MW. The HOPS row is now normal plus trial operation, 1 314.15 MW (sum by
CERFRES; Energy-Charts 1 310, A68 1 309 for 1 January 2026). `wind_regional_scaling.targets` warns
(`TargetFallWarning`) where a scaled country's target falls by more than 2 %
(`SOURCE_CHANGE_FALL_TOL`) at a change of source. With the current tables no country does: Latvia
(Eurostat 2024 131.24 → CSP 2025 130 MW, −0.9 %) and Spain 2015 (−0.03 %) stay below the threshold
and are left.

No undated farm was left out outside Spain (Italy: 4 rows, 102 MW, step 6b). Every
synthetic row is a `CERFRES estimate` row; per-farm output in these countries is therefore partly
an estimate, as in Italy.

**Netherlands, corrections first** (`data/wind_fleet_corrections.csv`, 16 rows;
`data/wind_fleet_exclusions.csv`, 3 rows). GEM had 6 836 MW offshore at the end of 2025 against
CBS's 4 748 MW (670 turbines, all in the North Sea) and 4 041 MW onshore against CBS's 7 017: four
IJsselmeer farms were typed offshore and placed in the North Sea, and the offshore list had
duplicates. Installation Type → Onshore for Irene Vorrink ("Dronten offshore", 17 MW, retired 2022),
Westermeerwind (144 MW), NOP Agrowind and Fryslân (CBS counts inland waters on land; RVO counts
Fryslân in the province's onshore capacity) and Windplanblauw's lake part (132 MW); coordinates moved
from the North Sea to the IJsselmeer for Dronten, Westermeerwind and Windplanblauw, and Borssele III
& IV from off IJmuiden to the Borssele zone. Excluded: Amazon Shell HKN (759 MW, duplicate of
Hollandse Kust Noord), Eneco Luchterduinen (129 MW, duplicate) and Beaufort (350 MW, permitted 2009,
never built). Offshore after: 4 748 MW (CBS). `wind_fleet` gained corrections of Installation Type
and of Latitude / Longitude, each with a mandatory `Replaces` (the tracker's current value). In
2020 the Netherlands stayed at 0.89 of Eurostat: offshore 1 709 against 2 460 MW. (Step 7 put this
down to Borssele I & II; that was wrong: GEM already dates Borssele I & II 2020. The 740 MW
missing at the end of 2020 were Borssele III & IV, which GEM dated 2021; corrected in step 7b,
with Gemini and Prinses Amalia.)

**Not scaled** (2025 within 10 % or below 100 MW, or no usable official value):

- Greece: above Energy-Charts in 2015 and 2020 (1.18, 1.11) but 1.06 and 1.02 of Eurostat; the
  difference is the islands (Energy-Charts follows the interconnected system); 2025 0.97 of
  ELETAEN. Not changed (no evidence of rows to remove).
- Montenegro: the ministry's 2025 balance gives 118 MW (Krnovo 72, Možura 46) = the fleet;
  Energy-Charts (170) and A68 (173) include about 55 MW more, which the ministry's figure does not.
  Gap 52 MW, below 100 MW.
- Bosnia and Herzegovina: DERK gives 219 MW for 2024 (= Eurostat, fleet 1.00) and 272.5 MW for 2025
  (fleet 244, 0.90; 28 MW); Energy-Charts' 320 is not confirmed.
- Estonia: 0.86 / 0.85 of Eurostat in 2015 / 2020, gaps below 100 MW; 2025 0.97.
- Ukraine: no official value after 2021 (A68 to 1 January 2023), war and occupation of the southern
  wind regions; the fleet is 0.30 of Eurostat in 2020. Decision for Emil (below).
- Slovenia (no farm), Slovakia (3 MW in A68), Cyprus (0.92 of Energy-Charts, 14 MW), Hungary (0.97).

### PV: utility and distributed

**Utility PV.** No country in the list has an official value for utility PV alone (the official
totals include rooftop PV, and A68 / Energy-Charts' plants of 1 MW and more exist only where they
already serve: Italy, Spain); step 7 adds no utility-PV rows. Where the totals QA flags PV, the
cause is the official series or the distributed part, not the farm list.

**Distributed PV, national 2025 figures** (`fetch_official_capacity.NATIONAL_PV`, files under
`<cc>/<source>/2026-12-06/` with MANIFEST; each figure checked against its file): the
Eurostat-only countries had their 2025 distributed PV held at 2024. The national figure now comes
first in `config.PV_DISTRIBUTED_SERIES` (Eurostat for the earlier years):

| Country | 2025 MW (basis) | Source | Licence / terms | Eurostat 2024 | 2025 PV ratio before → after |
|---|---:|---|---|---:|---|
| Bosnia and Herzegovina | 914.39 | DERK annual report 2025, Annex D (305.59 transmission + 608.80 small) | cite the source; site "all rights reserved" | 607.64 (= DERK's 2024) | 2.11 → 1.00 |
| Denmark | 5 046 | ENS, Solcelleudbygningen Q4 2025 | reference with source credited | 3 945 | 1.46 (vs Energy-Charts) → 1.00 |
| Finland | 1 600 (rounded, "over") | Energiavirasto, National Report 2025, Table 2 | not stated | 1 247 (DC) | 0.89 → 1.00 |
| Hungary | withheld | MAVIR PV statistics (2026-03-01) | **no redistribution** (withheld) | 7 166 | 0.80 → 1.00 |
| Ireland | withheld (AC) | SEAI, Energy in Ireland 2026 part 3, Table 3.14 | **no reproduction without permission** (withheld) | 1 323 (= SEAI's 2024) | – → 1.00 |
| Montenegro | 110 (rounded) | Ministry of Energy and Mining, 2025 energy balance, p. 4 | not stated | 63.7 | – → 1.00 |
| North Macedonia | 995.6 | RKE annual report 2025: 962.6 plants + 33 prosumers | free use with citation | 869 | 5.43 → 1.00 |
| Norway | 918 | SSB table 10431 | CC BY 4.0 | 767 | 19.7 → 1.00 |
| Portugal | 6 816 | DGEG renováveis no. 253 (Dec 2025, provisional), incl. UPAC | not stated (as DGEG's wind figure) | 5 639 | 1.88 → 1.00 |
| Luxembourg | 746.35 | ILR Chiffres clés 2025, Fig. 12 | CC BY 4.0 | 548 (ILR's 2024: 550) | 0 → 0 (constant scale: no utility PV to carry it) |

Not added: **Sweden** (Energimyndigheten EN0123_1: the PxWeb host failed certificate verification
from cyclone with requests and curl, so no figure could be checked; Eurostat to 2024, held);
Croatia, Cyprus, Romania, Serbia, Slovakia, Albania (no official 2025 all-PV figure found). The
2024 value equals Eurostat's in the same publication for Bosnia and Herzegovina, Ireland and
Luxembourg; for the others the jump from Eurostat 2024 to the national 2025 figure also contains
any difference of definition.

**AC/DC per year.** Eurostat documents only a general rule (the total is the basis reported, the
smaller where both are; the split exists from about the 2022 data year). `pv_distributed.to_rating`
with `per_year_basis` reads each official value in its own basis (the table's AC/DC column) and
converts it to the series' rating; on for Italy (Eurostat DC to 2020, AC from 2021, in front of
Terna's DC), which fixes the fallback's divide-by-1.25 of 2021–2024 noted above. Step 8 turns it on
for France and Austria too, with Eurostat first (table above). December values, official / utility /
distributed (MWac-eq), before → after: France 2013 5 277 / 1 540 / 3 737 → 4 222 / 1 540 / 2 682,
2016 7 660 / 2 928 / 4 732 → 6 162 / 2 928 / 3 233, 2017 7 170 / 3 464 / 3 706 → 7 656 / 3 464 /
4 192, 2024 22 860 / 11 065 / 11 795 → 25 299 / 11 065 / 14 234, 2025 unchanged (28 250 / 12 024 /
16 226); Austria (official in MWp) 2013 626 / 52 / 449 unchanged, 2014 590 / 49 / 423 → 785 / 65 /
563, 2023 7 290 / 604 / 5 228 → 6 386 / 529 / 4 579, 2025 unchanged (9 770 / 810 / 7 006). Neither
series falls any more (all years: `step8_pv_series.csv` in the step-8 QA folder). The totals QA
compares these two countries' official values in the series' rating (`official_in_rating`), so the
published DC value is not set against the AC fleet.

**Checks (step 8).** `pv_distributed.build` raises where a listed source has no row for the area (a
misspelt national 2025 source would otherwise hold 2024 silently) and where an official_residual
country has no usable value (it fell back to constant_scale before); a missing area code or official
table warns (`OfficialSeriesWarning`) and uses constant_scale. A December-to-December fall of a
configured series warns unless `pv_distributed.DOCUMENTED_FALLS` gives its reason: nine small falls
are listed (Belgium, Czech Republic, Greece, Slovakia 2014 at the change to Energy-Charts, −0.1 to
−5.8 %; Energy-Charts' or Eurostat's own small dips in the Czech Republic, Bulgaria, Serbia and North
Macedonia). `pv_regional_scaling.is_tz` raises if the TZ column is missing from a table with GEM
rows (a renamed GEM column would otherwise keep the CC BY-NC rows).

**Series that end in 2024** (Croatia, Cyprus, Serbia, Slovakia; like for like, official-shape
timing). Before step 8 the 2025 utility level was pinned to December 2024, so the 2025 builds came a
year early and utility was flat through 2025. Now December 2024 stands for the share of the 2025
level already in operation then (`active_share` of the remaining and TZ rows together, one aggregate
number as for m; the remaining rows alone are unrepresentative: Serbia's 27 MW are all dated 2025).
Shares: Croatia 0.99, Cyprus 0.99, Serbia 0.70, Slovakia 0.92. December 2024 → 2025, utility (MWac-eq),
before → after: Serbia 199 → 199 / 139 → 199, Slovakia 883 → 883 / 812 → 883; the distributed residual
rises by the same amount in 2024 and is held in 2025. Serbia is no longer floored (2014–2024 at
Eurostat, 1.10 → 1.00), and its December 2025 total is 241 MW (Eurostat 2024 181 + the 2025 builds)
against Energy-Charts' 190. That shows as a gap (1.27), but Energy-Charts' Serbian series is less than
half of Eurostat's (2024: 70 against 181 MW) and close to A68 (185 MW for 1 January 2026): it most
likely counts utility plants only. The model's utility alone is 199 MW (1.05).

**PV flags left in 2025** (step 8 adds Serbia 1.27 against Energy-Charts, above; Slovakia's A68
ratio 0.61, Croatia 1.46, Cyprus 0.74): Croatia 1.45 (the model follows Eurostat's 902 MW for 2024, held;
Energy-Charts' 620 for 2025 is below Eurostat's 2024 all-PV value), Cyprus 0.74 (Eurostat
751 held against Energy-Charts' 1 020; no 2025 national figure), Slovakia 0.66 (A68 1 336 MW as of
1 January 2025 against Eurostat's all-PV 2024 below it), Luxembourg 0 (no PV modelled), Romania
1.40 (constant scale, step 5), Germany 1.09 (check).

### Totals QA, 2025, before → after

| | Wind ok / check / gap | PV ok / check / gap |
|---|---|---|
| `fleet_totals_qa.py` (countries) | 13 / 6 / 15 → 29 / 2 / 3 | 18 / 2 / 11 → 27 / 1 / 5 |
| `zone_totals_qa.py` (A68 areas, wind total) | 9 / 9 / 18 → 20 / 7 / 9 | |

Wind gaps left: Bosnia and Herzegovina and Montenegro (against Energy-Charts), Slovakia (3 MW);
checks Cyprus and Romania. In the zone QA: DK1/DK2 and SE1–SE3 above A68 (A68 below the national
statistics, step 5), BA and ME, SI (4 MW), and North Macedonia 1.20: A68 gives 122 MW on 1 January
2024, 2025 and 2026 alike (Energy-Charts 120 in 2024 and 2025), while Eurostat has 72.8 MW at the end
of 2024 and RKE 146 MW at the end of 2025 after two new plants of 64 MW; RKE, the regulator, is the
target.

### Decisions for Emil

- **MAVIR** (Hungary) and **SEAI** (Ireland): used as 2025 PV targets, `Redistributable` = no,
  withheld from the published tables, as Terna.
- **DERK** (all rights reserved on the site, citation asked in the report), **DGEG** PV (no licence
  stated), **RKE** (free use with citation), Montenegro's ministry and Energiavirasto (not
  stated): published as single cited figures, as the other national figures. Reverse to "no" if
  preferred.
- **REE REData wind per community**: kept and redistributed with attribution under the same REE
  terms as the PV rows (step 6c decision extended).
- The QA's ranking prefers Energy-Charts before Eurostat; Energy-Charts runs ahead in BE, NL, FI,
  LT, LV, LU. (Done in step 7b: one ranking for QA and targets, Eurostat before Energy-Charts for
  wind.)
- Regional registers with open licences that could later patch GEM: Castilla y León and Navarra
  (Spain, CC BY 4.0, with dates; used in step 7b), Lower Austria (CC BY 4.0, no usable
  commissioning field; assessed in step 7b and left unused).
- Ukraine: scale 2010–2021 to Eurostat and hold after 2021, or leave as is (now).

## Step 7b: follow-ups

QA: `uncalibrated-v1.2/qa/fleet_totals_qa_step7b_2026-12-06/`, with `fleet_totals_qa.py` and
`zone_totals_qa.py` output, `step7b_country_summary.md` / `.csv` (step 7 → step 7b per country,
and the ranking change on its own), `nl_offshore_2015_2025.md` / `.csv`, `es_regional_registers/`
(`scripts/es_regional_registers_qa.py`: matches, register status, proposed corrections and
additions, placement before / after) and `scripts/` (the summary scripts used:
`step7b_summary.py`, `nl_offshore.py`, `ec_ahead.py`). Before =
`fleet_totals_qa_step7_2026-12-06`.

### Dutch offshore start years

The step-7 premise that GEM dates Borssele I & II in 2021 was wrong: GEM already has 2020 for
both phases. RVO's table of operational offshore wind farms ("In use since";
`NL/rvo/2026-12-06/operational_wind_farms.html`) and CBS 82610NED (CC BY 4.0, installed capacity
at year end; `NL/cbs/2026-12-06/`) agree on three other farms, now corrected with `Replaces` in
`data/wind_fleet_corrections.csv`:

| Farm | GEM phase ID | MW | GEM → corrected | Evidence |
|---|---|---:|---|---|
| Prinses Amalia | G100000911928 | 120 | 2007 → 2008 | RVO: in use 2008; CBS offshore 108 → 228 MW in 2008 |
| Gemini | G100000920042 | 600 | 2017 → 2016 | RVO: 2016; CBS 357 → 957 MW in 2016 |
| Borssele III & IV (2 phases) | G100001001502, G100001001503 | 740 | 2021 → 2020 | RVO: 2020; CBS 957 → 2 460 MW in 2020 |

Borssele V (19 MW, RVO: February 2021) stays 2021. Dutch offshore at 31 December against CBS:

| | 2015 | 2016 | 2017–2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 |
|---|---|---|---|---|---|---|---|---|---|
| CBS (MW) | 357 | 957 | 957 | 2 460 | 2 460 | 2 570 | 4 110 | 4 748 | 4 748 |
| before | 1.00 | 0.37 | 1.00 | 0.69 | 1.00 | 0.96 | 1.15 | 1.00 | 1.00 |
| after | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 0.96 | 1.15 | 1.00 | 1.00 |

The differences left are definitions, not dates: CBS counts Hollandse Kust Zuid in part in 2022
and Hollandse Kust Noord in 2024, where RVO and GEM give December 2023 for HKN; Egmond aan Zee was
erected at the end of 2006 and went into operation on 1 January 2007. Belgium's offshore matches
Eurostat in every year, and Denmark's offshore comes from the ENS register with dates: no
corrections there.

### One source ranking for the QA and the targets

`wind_fleet.preference_rank(source, preferred, default)` is now the only ranking:
`fleet_totals_qa.py` (through `compare_to_official(..., preference=...)`),
`wind_regional_scaling.series` (the wind targets) and `pv_distributed.official_year_ends` (the PV
residual series) all call it. With a per-country list (a scaled country's
`config.WIND_REGIONAL_SCALING` sources, PV's `config.PV_DISTRIBUTED_SERIES` sources,
`config.WIND_SOURCE_PREFERENCE`), the listed sources come first in that order, then the others in
the default order. The defaults are `wind_fleet.SOURCE_RANK` (wind: national, Eurostat,
Energy-Charts, ENTSO-E NGC, A68; changed from national, Energy-Charts, NGC, Eurostat) and
`PV_SOURCE_RANK` (PV: national, Energy-Charts, NGC, Eurostat, A68; unchanged). Romania keeps its
review's order (Transelectrica, Energy-Charts, NGC, Eurostat) through `config.WIND_SOURCE_PREFERENCE`,
because Eurostat's Romanian wind of 2013–2015 is too high. A scaled country is therefore judged
against its own target and shows 1.00 wherever the target is met. The other sources stay visible:
the column "Other sources (ratio)" of the QA tables and one "Ratio <source>" column per source in
`wind_totals_qa_preferred.csv` / `pv_totals_qa_preferred.csv`. `synthetic_history.official_series`
(Germany's history, prefix matching) is unchanged.

Energy-Charts' wind total runs ahead of Eurostat's (more than 3 % and 20 MW above Eurostat's year
end, and closer to Eurostat's next year end; `scripts/ec_ahead.py` on `wind_totals_qa.csv`) in: NL 2015, 2017,
2019, 2020, 2022, 2023; BE 2016–2020; HR 2014–2016, 2018, 2019; EE 2014–2016, 2018; LU 2014, 2015,
2018, 2021; PL 2015, 2016, 2021, 2022; FR 2014–2016; RS 2018, 2022, 2023; NO 2019, 2020; DK 2017,
2023; BA 2018, 2020; AT 2023, LV 2022, ME 2018, SE 2019, UA 2019, XK 2021. It is above Eurostat
without matching the next year in a few more (e.g. NO 2018, FI 2015, Serbian and Kosovar years where
Eurostat stays flat). Romania's 2013–2015 Eurostat values are the anomaly the other way. Norway
2015–2024 is now judged against Eurostat (2017–2020: 0.98, 0.99, 0.84, 0.99, where Energy-Charts gave
0.96, 0.75, 0.63, 0.78 and NGC 1.09, 0.96, 0.75, 0.63; 2015: 0.99, Energy-Charts 1.25); 2019 is the
one year in which the fleet falls short of Eurostat, which counts farms the fleet dates in 2020.

Countries, ok / check / gap (`step7b_country_summary.md`; "old ranking" = the step 7b fleet judged
with step 7's order, so the step from there to the last column is the ranking alone):

| | step 7 | step 7b, old ranking | step 7b |
|---|---|---|---|
| wind 2015 | 17 / 7 / 12 | 17 / 7 / 12 | 26 / 4 / 6 |
| wind 2020 | 23 / 7 / 6 | 23 / 8 / 5 | 29 / 3 / 4 |
| wind 2025 | 29 / 2 / 3 | 29 / 2 / 3 | 29 / 2 / 3 |
| PV 2015 | 22 / 2 / 8 | 22 / 2 / 8 | 25 / 3 / 4 |
| PV 2020 | 25 / 3 / 9 | 25 / 3 / 9 | 30 / 3 / 4 |
| PV 2025 | 27 / 1 / 5 | 27 / 1 / 5 | 27 / 1 / 5 |

(Wind 2020, step 7 → old ranking: the Netherlands, gap → check, from the offshore start years.)
2025 is unchanged: every 2025 target is a national figure, which both orders put first. The zone
QA (A68) is unchanged.

### Spain: the registers of Navarra and Castilla y León

**Sources (CC BY 4.0)**, downloaded by `scripts/fetch_regional_registers.py` (snapshots
`ES/navarra/2026-12-06`, `ES/jcyl_opendata/2026-12-06`, with MANIFEST and the licence pages):

- Navarra: Gobierno de Navarra, IDENA, "Parques eólicos en servicio" (WFS layer
  `IDENA:ENERGI_Lin_Peolico`: name, POT_MW, NUMAEROS, PUESTSERV = year in service, RAIPEE) and
  "Aerogeneradores en servicio" (`IDENA:ENERGI_Sym_AeroGen`, one point per turbine). Licence:
  Navarra's terms of use (CC BY 4.0 unless stated otherwise). **Attribution: "Fuente de los datos:
  Gobierno de Navarra"**, with the date of the last update (2026-06-01); modified data must be
  marked as such. 65 parks, 1 775.2 MW.
- Castilla y León: Junta de Castilla y León, Datos abiertos de Castilla y León, "Parques eólicos en
  funcionamiento" (CC BY 4.0, "Creative Commons Reconocimiento 4.0"): name, municipality, province,
  kW, turbines, technology, date in service. **Attribution: "Junta de Castilla y León, Datos
  abiertos de Castilla y León, Parques eólicos en funcionamiento, CC BY 4.0"**. No coordinates: the
  farms are placed at their turbines in the energia.jcyl.es shapefile (EREN; `ES/jcyl/2026-12-05`,
  redistribution confirmed by Emil on 5 December 2026). 286 farms, 7 746.0 MW. The portal's export
  swaps day and month where the day is 12 or less (157 of 286 dates; four such dates are right as
  published; the year is never affected), so the date of the energia.jcyl.es farm list is used
  (all 286 farms join it; one differs in kW), and the portal's date, put back, only for a farm
  without one.

Every correction and addition carries its register's attribution in Note and "CC BY 4.0" in
Source, and says what CERFRES modified (matched to GEM; Navarra: placed at the mean of its turbine
points, PUESTSERV read as the year in service; CyL: rows summed per farm, dates from the farm
list).

**Matching** (`fleet_es.match_register`; GEM rows of the community, any status but cancelled):
1. name and capacity (`match_gem` on the register: name similarity ≥ 0.88, phase subsets,
   capacity within 15 % or 1.5 MW; ties to an exact name, then to the one candidate within 15 km,
   then to the one within 2 % / 0.5 MW of GEM's capacity). A match farther than 15 km from GEM's
   point stands only for names equal up to articles (GEM's point is then wrong and is corrected);
2. GEM phases summed against one register farm;
3. name and location (same name, compatible phase, within 15 km, capacity different);
4. location and capacity (within 3 km and 5 % / 1 MW, each the other's only candidate).
A register farm matched by two GEM rows stays with the better name, then the closer capacity; the
other row gets a second try among the free farms. Register-only farms are **blocked** (not added)
when they may be a GEM row the passes could not pair: a similar name among the community's
unmatched GEM rows, an unmatched GEM farm within 3 km, an unmatched GEM farm of the same capacity
(2 %) and year (±1), or a similar name and capacity in another community's GEM rows (GEM's
province is sometimes wrong: San Martín de Unx, a Navarra farm, is a GEM row of Castilla y León).
Step 8 adds a cross-border test (`fleet_es.ELSEWHERE_KM` = 10 km): a GEM project of another
community with a similar name within 10 km blocks the farm if the project's **summed** capacity
passes the capacity test, or whatever its capacity if the names match exactly (score ≥ 0.97). It was
added for Sos del Rey Católico: the Navarra register's 41.2 MW (22 G52 + 15 AW77 turbines) are GEM's
two Aragón phases of 19 MW (2001) and 30 MW (2007), 3.5 and 5.0 km away; neither phase alone passed
the old row-by-row capacity test, so the farm was counted twice. No other addition drops out.

**Corrections** (`scripts/es_regional_registers_qa.py --write`; 166 rows): Start year from the
register (fill, or `Replaces` where GEM differs; only fills for a farm shared by several GEM
phases; never where Electra already corrected the field); Status "operating" for GEM rows of
construction / pre-construction status that the register lists in service by 2025; Capacity (MW)
with `Replaces` for one-to-one matches more than 0.5 MW off (not next to an unmatched GEM row);
Latitude / Longitude with `Replaces` where GEM's point is more than 15 km from the register farm's
turbines. A register start after 2025 (Montes de Cierzo's repowering, 2026) only moves the start
year. **Additions**: `data/wind_fleet_additions.csv` (new; `wind_fleet.read_additions` /
`addition_rows`, appended by `weather_energy_monthly.load_wind_tracker` before the regional
scaling): the register-only farms that are not blocked, located, in service by 2025 and not
repowerings. A Navarra farm's start is its year (`Start date` "YYYY": Start year only, counted from
1 January like a GEM row; from step 15 from 1 July).

| | Navarra | Castilla y León |
|---|---|---|
| register farms (MW) | 65 (1 775.2) | 286 (7 746.0) |
| matched | 45 (1 509.1) | 217 (6 936.3) |
| register only | 20 (266.1) | 69 (809.8) |
| … added | 11 (57.6; 12, 98.8 before step 8) | 53 (356.0) |
| … blocked | 9 (208.6; 8, 167.4 before step 8: Sos del Rey Católico) | 13 (389.6) |
| … not added otherwise | – (the 2026 repowering is also blocked) | 3 (64.2; 2025 farms not in the shapefile) |
| GEM rows matched (operating) | 50 (45, 1 371 MW) | 219 (209, 6 553 MW) |
| GEM only, operating | 6 (137 MW) | 11 (363 MW) |
| corrections | 41: Start year 18, Capacity 10, Lat/Lon 5+5, Status 3 | 125: Start year 66, Capacity 15, Lat/Lon 17+17, Status 10 |
| start year GEM vs register (dated, operating, matched) | 27 same, 17 differ (9 by 1 year) | 128 same, 57 differ (40 by 1 year) |

Start years changed by more than 3 years (the register's date is used; listed for review in
`es_regional_registers_qa.md`): El Valle-Valdenavarro 2020 → 2012, Ibargoiti 2002 → 2006; Ávila,
La Cruz de Hierro, Ojos Albos 2004 → 2000, El Tablado 2003 → 1999, Encinedo 2007 → 2020, Encinillas
2020 → 2003, Peña del Gato 2021 → 2009.

**Placement, 31 December 2025** (`wind_regional_scaling.placement_stats`, onshore MW: real dated /
real imputed / synthetic at farms / synthetic on the grid; REE's value in brackets):

| | before | after |
|---|---|---|
| Navarra (1 635.2) | 1 477 / 44 / 107 / 0 = 1 628 | 1 635 / 0 / 0 / 0 = 1 635 (step 7b: 1 676) |
| Castilla y León (7 750.7) | 6 858 / 109 / 742 / 0 = 7 709 | 7 648 / 57 / 39 / 0 = 7 744 |
| Spain | 30 285 / 600 / 2 397 / 18 | 31 234 / 504 / 1 553 / 9 (step 7b: 31 275 / 504 / 1 518 / 3) |

The estimate rows of both communities are (almost) gone; Spain's national total stays on REE's.
After step 8 Navarra's real farms equal REE's value (1.00). In step 7b they exceeded it by 41 MW
(1.03); that was Sos del Rey Católico counted twice (above), not Montes de Cierzo. Montes de Cierzo
was reviewed in step 8 and left as it is: GEM's repowering phase RP1 (35 MW, 2022) stays next to the
original farms, which the register still lists in service with its repowerings I and II (31.18 and
33.29 MW) dated 2026; GEM's RP1 point is 40 km off. With Navarra on REE's total once Sos del Rey is
gone, the evidence does not show that RP1 double counts the originals, so nothing is corrected.

**Blocked farms** (left for review, with the reason in `es_regional_registers_qa.md`; they may be
GEM rows in the wrong province or under another name). Navarra: Tirapu (GEM "Tirapun", 13.2 MW, no
community; "Tirupan", 13 MW), Las Llanas de Codés 1ª fase – Azuelo (GEM's "Las Llanas De Codes"
phase 2, 43 MW, 2005, unmatched), Experimental Sierra de Alaiz (GEM "Experimental Las Balsas-Sierra
De Alaiz"), San Martín de Unx (a GEM row of Castilla y León), San Marcos II (GEM "Alfanar San
Marcos"), Ariz 1ª and 2ª fase (GEM "Leitza/Beruete", 19 MW), Repotenciación Montes de Cierzo II
(2026), Sos del Rey Católico (step 8: GEM's Aragón farm across the border). Castilla y León: Canalejas and Grado (GEM rows of the same name and capacity in Comunidad
Valenciana), Los Castríos (Murcia), La Muñeca (Castilla-La Mancha), La Cotera (Cantabria), La
Zarzuela (Andalucía), Rea Unificado fase 2 (GEM, no community), Los Llanos (GEM's Las Viñas, 38 MW,
or Andalusian farms of the same capacity), Ampliación Cruz de Hierro and Aldeavieja's repowering
(GEM's Aldeavieja, unmatched), Las Viñas-Fuente Blanca (GEM's Las Viñas), Torozos C (GEM's Torozos
3, too far), La Huesa (GEM's Herrera La Huesa). GEM rows left for review: San Gregorio and Serralta
(GEM retired, the register in service), Pinta (100 MW, GEM only, next to the register's "Pinta y
Guindalera" of 103.5 MW that GEM's Guindalera matches), Orbaneja (capacity not corrected next to
Herrera La Huesa), Buniel (no date in the register).

### Lower Austria: assessed, not used

Land Niederösterreich, "Windkraftanlagen in Niederösterreich" (WFS `OGD:RRU_WINDKRAFTANLAGEN`, CC BY
4.0, "Datenquelle: Land Niederösterreich - data.noe.gv.at"; snapshot `AT/noe/2026-12-06`): 814
built turbines (STATUS Errichtet, 2 214 MW to 2026; 67 of them repowering projects), and only two
marked dismantled, so the turbines that repowering replaced are not ended. The only date is
DAT_MELD, the completion report. Against GEM's operating rows within 1 km (449 turbines),
DAT_MELD's year is a median 2–5 years after GEM's start year for the farms of 2011–2018 and within
±1 year for only a quarter of the turbines (115 of 449); DAT_MELD comes 0–12 years after the permit
(DAT_BESCH). It is a filing date, not a commissioning date, so it gives no defensible start year:
the register is not used. 411 of the 814 turbines (1 135 MW) lie within 1 km of a GEM row of Lower
Austria, 726 (2 029 MW) within 5 km; the farthest are recent farms such as Engelhartstetten (42 MW,
DAT_MELD 2025, 10 km from a GEM row) and Gnadendorf (21 MW, 2026).

## Step 12: turbine data in the wind model

Until step 12 the wind model knew a farm only by position, capacity, start year and onshore /
offshore: `functions.map_turbine_model` picked a reference turbine per start-year class, and the
hub height and specific power (rated power per swept rotor area) were that turbine's. The
registers say otherwise: in Germany the onshore fleet has 351 W/m² on average (2025 fleet, capacity
weighted), the mapping gave 272. A lower specific power means a turbine reaches rated power at
lower wind speeds, so the mapping overstated output. Step 12 gives every row its own hub height and
specific power (`wind_turbines.py`) and scales the curve (`wind_model.py`). It does not tune
anything to observed generation.

### Hub height and specific power per row

- **Register value** where the row has one: hub height in (20, 200] m; specific power =
  capacity / number of turbines / (π (rotor / 2)²) in (150, 900) W/m². Limits checked against the
  registers: below 20 m are about 10 MW of small Danish turbines of the 1980s (real, negligible);
  above 200 m about 290 MW of Géorisques rows with 200–430 m (errors; the tallest MaStR hub is
  199 m); outside 150–900 W/m² 0.5–1.6 % of each register's MW (rotor in the wrong unit, farm
  capacity entered per turbine, household turbines).
- **Not register values**: UK REPD rows, whose rotor is "functions.map_turbine_model (start year)"
  (REPD has no rotor diameter); synthetic retired farms (their hub and rotor are register means);
  CERFRES estimate rows (steps 6 and 7).
- **UK (REPD)**: the specific power is the typical value. The hub height comes from REPD's tip height
  where it (30–300 m) and the turbine capacity are known: rotor = √(4 P / (π · sp)) with the
  typical specific power of the row's class, hub = tip − rotor / 2, if the hub is accepted as
  above. That covers 23 % of UK onshore and 28 % of UK offshore MW in the 2025 fleet; the rest is
  typical.
- **Otherwise the typical value** of the row's bucket (onshore; offshore, floating included) and
  build-year class (those of `map_turbine_model`). The build year is the start year, or the
  fleet's median start year (2013) where there is none, as in the model.

**Typical values** (`data/wind_turbine_typical.csv`, rebuilt with `scripts/build_turbine_typical.py`):
capacity-weighted means of the register values of the rows of Germany (MaStR), Denmark (ENS),
France (Géorisques), Sweden (Vindbrukskollen) and Norway (NVE) that ever operate. A class needs at
least 10 rows, 3 countries and 200 MW behind each value, and no row may hold more than half of a
value's MW; a class that fails is merged with its neighbour with less MW. The Danish per-farm data
(not redistributable) enter only these pooled means; no farm's or operator's values can be read
off the table (largest row share 4 %).

| Bucket | Build years | Specific power (W/m²) | Hub height (m) | MW behind (sp / hub) | Rows (sp) | Countries |
|---|---|---:|---:|---:|---:|---|
| onshore | ≤ 2000 | 409 | 55.7 | 6 043 / 6 021 | 7 038 | DE DK FR NO SE |
| onshore | 2001–2005 | 412 | 82.2 | 12 940 / 12 856 | 4 789 | DE DK FR NO SE |
| onshore | 2006–2010 | 397 | 91.1 | 14 604 / 14 599 | 3 269 | DE DK FR NO SE |
| onshore | 2011–2015 | 360 | 109.0 | 24 969 / 24 960 | 4 468 | DE DK FR NO SE |
| onshore | 2016–2018 | 311 | 117.2 | 19 904 / 19 979 | 3 068 | DE DK FR NO SE |
| onshore | 2019–2021 | 292 | 117.2 | 16 175 / 16 160 | 1 163 | DE DK FR NO SE |
| onshore | ≥ 2022 | 300 | 134.1 | 31 919 / 31 821 | 3 107 | DE DK FR NO SE |
| offshore | ≤ 2019 | 380 | 93.9 | 9 359 / 9 359 | 237 | DE DK NO |
| offshore | ≥ 2020 | 367 | 130.3 | 6 120 / 5 863 | 128 | DE DK NO |

The offshore classes of `map_turbine_model` (≤ 2005, 2006–2010, 2011–2015, 2016–2019) had too few
countries each and are merged into one.

**Leave one country out** (`build_turbine_typical.py --loo-out`): each country's register values
against the typical values of a table built without it (a class then needs one country fewer).
Bias of the capacity-weighted mean, and mean absolute error per row (capacity weighted):

| Left out | MW | Specific power: bias (MAE) | Hub height: bias (MAE) |
|---|---:|---|---|
| DE | 87 525 | −2.8 % (13.9 %) | −20.5 % (22.7 %) |
| FR | 21 816 | +1.1 % (19.4 %) | +29.5 % (33.4 %) |
| SE | 18 074 | +8.3 % (14.5 %) | +1.5 % (13.8 %) |
| DK | 9 443 | +0.5 % (9.4 %) | +22.9 % (35.6 %); onshore +35.9 % |

Specific power transfers between countries within a few per cent (Sweden's lower values, 301 W/m²,
are the largest miss). Hub height does not: it follows national practice (tall towers in inland
Germany, short ones in Denmark and France). For the countries without a register (Spain, Italy,
the UK without tip height, Poland, ...) the hub height is therefore uncertain by about ±20–30 %,
which changes the wind speed at the hub by about ±4–6 % through the shear exponent.

**2025 fleet, modelled countries**: register hub height for 128 GW, tip height for 8 GW, typical for
147 GW; register specific power for 129 GW, typical for 155 GW. Capacity-weighted means, before
(mapping) → after:

| Country | Bucket | GW | Hub (m) | Specific power (W/m²) | Source |
|---|---|---:|---|---|---|
| Germany | onshore | 68.1 | 111.9 → 117.1 | 272 → 351 | register 99 % |
| Germany | offshore | 9.7 | 112.8 → 102.0 | 238 → 383 | register 97–100 % |
| France | onshore | 23.6 | 119.5 → 94.1 | 263 → 331 | register 89 % |
| Sweden | onshore | 18.2 | 127.1 → 116.3 | 252 → 300 | register 99 % |
| Denmark | onshore | 4.8 | 93.5 → 68.6 | 304 → 376 | register 99.5 % |
| Denmark | offshore | 2.6 | 109.8 → 89.7 | 259 → 374 | register |
| Norway | onshore | 5.1 | 128.0 → 96.4 | 241 → 335 | register |
| United Kingdom | onshore | 15.4 | 110.2 → 97.8 | 265 → 347 | tip height 23 %, typical |
| United Kingdom | offshore | 17.2 | 119.1 → 107.8 | 250 → 374 | tip height 28 %, typical |
| Spain | onshore | 33.3 | 104.0 → 99.7 | 294 → 366 | typical |
| Italy | onshore | 13.5 | 108.8 → 106.4 | 274.1 → 355.2 | typical |
| Poland | onshore | 10.6 | 122.2 → 117.2 | 252 → 331 | typical |
| Netherlands | offshore | 4.7 | 132.7 → 122.9 | 266 → 370 | typical |

All countries: `/tmp/nab015_step12/attrs_by_country.csv` (QA, not in the repository).

### Power curve

`map_turbine_model` still picks the reference turbine. Its curve's wind axis below cut-out is
multiplied by (specific power of the row / specific power of the reference turbine)^(1/3) (equal
power at a wind speed scaled so that P ∝ A v³ stays the same); cut-out is unchanged; then the
existing smoothing (`functions.generate_farm_power_curve`: Gaussian, sd 0.6 + 0.1 v) is applied.
Hub-height wind: the same IDW of the four nearest CERRA cells as before, and the same profile: the
local shear exponent between the two CERRA levels (30, 50, 75, 100, 150, 200 m) around the hub,
α = 0.22 from the nearest level below 30 m and from 200 m up; now at the row's hub height.

`config.WIND_TURBINES` (`--wind-turbines`): `"register"` (default) or `"start-year"`, the old
behaviour. In `start-year` mode `wind_model.py` reproduces `functions.estimate_wind_power` east of
Greenwich (largest relative difference 4.4·10⁻¹⁶ per farm on real CERRA for 800 farms of January
2015; the difference comes from scaling the curve after interpolation). Two differences from the
old loop: a hub of exactly 200 m raised an IndexError and dropped the farm, it is now extrapolated
as above 200 m; and west of Greenwich the IDW uses the four nearest cells (step 12b, below), in
both modes.

**Speed**: each curve is built once per (turbine, specific power rounded to 1 W/m²), and the hub
wind of all farms of a month is interpolated together from the CERRA cells they need (one level and
one time block at a time). 400 farms: 83–86 s before, 1.7–1.8 s after.

### Step 12b: longitude wrap in the wind interpolation

`functions.interpolate_idw` compares the farm's longitude (−180…180) with CERRA's (0…360) without
wrapping the difference. West of Greenwich every cell is then about 360° away, so the four cells
used were the westernmost of the 3 × 3 window around the nearest cell, with nearly equal weights,
instead of the four nearest. `wind_model.idw_neighbours` now wraps the longitude difference to
[−180, 180] (`wind_model.wrap_lon`), in both turbine modes; nothing else in the distance changes
(squared degrees, no cos(latitude), four of the 3 × 3 window). Where no wrap is needed (every farm
east of Greenwich whose window does not reach west of 0°) the result is bit for bit the old one.

Rows the model runs in January 2015 (in operation then or in the 2025 fleet) west of Greenwich:
France 401 of 1 767 (5.7 of 25.7 GW), Ireland 273 of 273 (5.6 GW), Portugal 365 of 365 (5.8 GW),
Spain 1 274 of 1 363 (32.3 of 33.8 GW), United Kingdom 761 of 836 (22.5 of 32.6 GW): 3 074 rows,
71.9 GW. Every one of them gets other neighbours. Their 100 m wind of January 2015 (monthly mean,
capacity weighted) changes by +1.1 % (mean |change| 3.5 %, largest 54 %, a farm at a coast or a
ridge); the mean cube by +3.5 % (mean |change| 9.6 %). Per country (mean wind): Portugal +3.8 %,
Spain +1.8 %, France −0.2 %, Ireland −0.4 %, UK −0.0 %. East of Greenwich 3 rows (near 0°) change,
by at most 1.2 %. The wind check of the other place- and distance-code (cell mapping
`GridIndexer`: it wraps, a KD-tree with copies at ±360°; the haversine distances of the fleet
sources, placement and publication: periodic in longitude; `published_cells` boxes and MaStR's
phase splitting: in −180…180 throughout) found no other case of this error.

**cos(latitude), for information (not changed)**: weighting the longitude term by cos(latitude),
so that the distance is closer to a true distance, would give 46 % of the rows another set of four
neighbours, but their January 2015 mean 100 m wind would change by only +0.01 % capacity weighted
(mean |change| 0.17 %, largest 8 %; mean cube +0.03 %, mean |change| 0.5 %). QA:
`/tmp/nab015_step12/wrap_qa.csv` and `west_rows.csv` on cyclone2.

**Solar kept the error until step 13**: `estimate_power_final` (PV) called
`functions.interpolate_idw` unchanged, so that solar stayed bit for bit equal to `uncalibrated-v1.3`
for the wind-only rerun (`--pv-from`). Step 13 wraps the longitude there too
([Step 13](#solar-de-accumulation-per-forecast-and-the-idw-wrap)); a run with `--pv-from` still
takes the old solar over.

### German and Danish start dates (offshore and onshore)

MaStR and ENS phases were grouped by commissioning year, and a phase counted from its earliest
turbine. Offshore turbines of one farm are commissioned over many months (Global Tech I: 2014-09 to
2015-07), so whole farms counted from their first turbine: in January 2015 the model had 1 962 MW of
German offshore where ENTSO-E's generation peaked at 683 MW. Phases are now grouped by
commissioning (ENS: connection) month (`fleet_mastr.group_keys(period="month")`,
`config.WIND_PHASE_PERIOD`), onshore and offshore alike, so each turbine counts from its own month.
PV keeps the year grouping. German rows 17 378 → 20 479, Danish 4 062 → 4 478. Year-end capacity is
unchanged in every year 1995–2025 (Germany and Denmark, onshore and offshore: difference 0 MW);
the fleet median start year stays 2013.

Offshore capacity in operation, MW (before → after; ENTSO-E: largest hourly German offshore
generation of the month, for orientation):

| Month | DE before | DE after | ENTSO-E max | DK before | DK after |
|---|---:|---:|---:|---:|---:|
| 2013-01 | 372 | 317 | | 1 162 | 929 |
| 2013-05 | 416 | 383 | | 1 264 | 1 191 |
| 2013-06 | 416 | 405 | | 1 264 | 1 264 |
| 2013-12 | 548 | 548 | | 1 264 | 1 264 |
| 2014-02 | 662 | 654 | | 1 264 | 1 264 |
| 2014-09 | 954 | 767 | | 1 264 | 1 264 |
| 2014-10 | 954 | 832 | | 1 264 | 1 264 |
| 2014-11 | 966 | 906 | | 1 264 | 1 264 |
| 2014-12 | 1 049 | 1 049 | | 1 264 | 1 264 |
| 2015-01 | 1 962 | 1 153 | 683 | 1 264 | 1 264 |
| 2015-02 | 2 466 | 1 397 | 820 | 1 264 | 1 264 |
| 2015-03 | 2 777 | 1 698 | 1 185 | 1 264 | 1 264 |
| 2015-04 | 3 253 | 2 045 | 1 299 | 1 264 | 1 264 |
| 2015-05 | 3 382 | 2 399 | 1 578 | 1 264 | 1 264 |
| 2015-06 | 3 382 | 2 869 | 1 949 | 1 264 | 1 264 |
| 2015-07 | 3 382 | 3 191 | 2 328 | 1 264 | 1 264 |
| 2015-08 | 3 382 | 3 314 | 2 431 | 1 264 | 1 264 |
| 2015-09 | 3 382 | 3 352 | 2 413 | 1 264 | 1 264 |
| 2015-10 | 3 382 | 3 382 | 2 923 | 1 264 | 1 264 |
| 2016-02 | 3 645 | 3 463 | 2 978 | 1 264 | 1 264 |
| 2016-03 | 3 645 | 3 488 | 2 930 | 1 264 | 1 264 |
| 2016-05 | 3 833 | 3 607 | 2 965 | 1 264 | 1 264 |
| 2016-06 | 3 990 | 3 651 | 2 623 | 1 264 | 1 264 |
| 2016-07 | 3 990 | 3 933 | 3 112 | 1 264 | 1 264 |
| 2016-09 | 4 166 | 4 053 | 3 160 | 1 264 | 1 264 |
| 2016-10 | 4 237 | 4 137 | 3 767 | 1 264 | 1 264 |
| 2016-11 | 4 237 | 4 191 | 3 811 | 1 264 | 1 264 |

Months not listed are equal before and after. All months 1995–2025:
`/tmp/nab015_step12/partb_monthly.csv` (QA).

**Still too much in early 2015.** About 500 MW remain above what ENTSO-E's peaks allow in January–May
2015: turbines MaStR lists as commissioned while their farm's grid link was not yet in service
(Meerwind Süd|Ost, Global Tech I, Nordsee Ost, DanTysk; likely the HVDC links HelWin1, SylWin1 and
BorWin2). No dates were changed: there is no documented, openly licensed source for the link
dates in the repository yet, the corrections file applies only to GEM rows, and observed generation
is not used to set dates. A follow-up could add MaStR-row corrections from the transmission system
operator's commissioning notices if their terms allow.

### Result

Trial months 2015-01 and 2015-07, both changes of step 12 together, solar taken over from
`uncalibrated-v1.3` with `--pv-from` (output `uncalibrated-v1.3-step12-test`; 26 min and 6.4 GiB per
month). As-built wind against ENTSO-E 16.1.B/C (the local files the pipeline reads), summed over
the hours with an observation; ratio model / observed:

| Area | Jan before | Jan after | Jul before | Jul after |
|---|---:|---:|---:|---:|
| Germany | 1.57 | 1.36 | 1.70 | 1.39 |
| United Kingdom | 1.92 | 1.72 | 1.83 | 1.44 |
| France | 1.38 | 1.16 | 1.40 | 1.06 |
| Spain | 1.04 | 0.91 | 1.08 | 0.89 |
| Italy | 1.17 | 0.99 | 1.29 | 0.98 |
| Poland | 1.79 | 1.55 | 1.72 | 1.32 |
| DK1 / DK2 | 1.32 / 1.36 | 1.17 / 1.23 | 1.52 / 1.69 | 1.22 / 1.40 |
| SE3 / SE4 | 1.19 / 1.12 | 1.06 / 0.97 | 1.24 / 1.25 | 1.04 / 1.00 |
| Ireland | 1.61 | 1.45 | 1.56 | 1.28 |
| Belgium | 1.60 | 1.41 | 1.86 | 1.50 |
| Portugal | 0.80 | 0.68 | 0.80 | 0.62 |
| All observed areas (31 / 32) | 1.46 | 1.27 | 1.52 | 1.22 |
| Median over areas | 1.39 | 1.20 | 1.39 | 1.05 |

TWh, all observed areas: January 45.10 → 39.31 (observed 30.85), July 29.10 → 23.31 (19.17). The
Netherlands (9.8 → 8.9, 6.2 → 5.1) is left out of the discussion: ENTSO-E's Dutch wind of 2015 is
about a tenth of any plausible output, most likely incomplete. The 2025-fleet grids fall by 11 %
(onshore) and 8 % (offshore) in January, 18 % and 16 % in July.

**Remaining excess, stated openly**: most of northern and central Europe is still 20–55 % above the
observations (Germany, the UK, Poland, Ireland, Belgium, the Baltic states), while Spain, Portugal,
Romania, Norway and SE1/SE2 are now below them. Not modelled: wake losses (`wake_loss_factor=1.0`),
availability, curtailment and the grid-link delays above; the hub heights of countries without a
register are uncertain (leave one out). Germany's change mixes both parts of step 12 (start dates
and turbine data); a separate `--wind-turbines start-year` trial would split them. Nothing was tuned
to these numbers. Per-area tables: `/tmp/nab015_step12/trial_observed.csv` on cyclone2 (QA).

## Step 13: wind time axis, wakes, UK turbines, per-farm series, solar fixes

QA scripts and per-row tables of this step are in `/Data/gfi/vindenergi/nab015/nab015_step13_scratch/`
on cyclone2 (not in the repository: they hold ENS-derived per-row values and Elexon data).

### Wind time axis

The CERRA height-level file of a month runs from 03:00 of day 1 to 02:00 of the next month
(`valid_time`, leads 3–5 h of the 00/06/12/18 UTC forecasts); the solar axis (single-level files)
from 01:00 of day 1 to 00:00 of the next month. Up to step 12 the wind values were written on the
solar axis in file order, so each carried a label 2 h before its valid time (the factors were not
affected: they used `valid_time`). Now `WindMonth` (`weather_energy_monthly.py`) and
`wind_model.StitchedWind` put wind on the solar axis by valid time: 01:00 and 02:00 of day 1 are the
last two steps of the previous month's file, and the month's own last two steps go to the next
month, so no hour is used twice or dropped. For 1995-01 (no earlier file) 01:00 and 02:00 repeat
03:00, recorded in the attributes `wind_filled_hours` and `wind_filled_reason` and printed in the
log. `run_month` stops if the wind axis differs from the solar series' or grid's. The comparison
with ENTSO-E keeps its rule: the instantaneous wind at valid time t against ENTSO-E's hour labelled
t − 1 h (the hour ending at t; `WIND_ENTSOE_OFFSET`). Every file gets `wind_time` (what a timestamp
means).

Check on real data: 2015-01 with step 12's model (no wakes, no rating relations, the two UK
duplicates of the next section back in) on the new axis against the step 12b trial file: for all
47 areas new(t) = old(t − 2 h) exactly (largest relative difference 0 as built, 1·10⁻¹⁶ for the
2025 fleet); 01:00 and 02:00 of 1 January come from the December 2014 file (Germany 13 093 and
13 188 MW, then 14 271 MW at 03:00 = old 01:00). Against the step 12 (not 12b) file only the
areas west of Greenwich differ (the 12b wrap). Test: `tests/test_wind_time.py`.

Hourly correlation with ENTSO-E, in the files' own labels (label t against ENTSO-E's hour labelled
t − 1 h, the factor rule), median over the observed areas: 2015-01 0.909 (step 12 file) → 0.942
(step 13), 2015-07 0.881 → 0.938; 2023-01 0.905 (`uncalibrated-v1.3`) → 0.935, 2023-07 0.856 →
0.910. Germany 2015-07 0.963 → 0.985, Spain 0.839 → 0.939, Poland 0.927 → 0.977. At the right lag
(valid time against ENTSO-E's hour ending at it) the correlation is the same before and after
(median 2015-07 0.936 → 0.938): the gain is the labels, not the model. The best lag stays at
0–1 h.

### Wakes

`--wind-wakes jensen` (default, `config.WIND_WAKES`) multiplies each row's smoothed curve by its
farm's wake efficiency eff(v) ≤ 1; `none` is step 12. The model is copied from the NO-reservoir
study (`CERFRES_CODE/functions.py`, `generate_farm_power_curve` and its helpers; the source is
noted in `wind_model.py`): Ct from the raw power curve by actuator-disc theory (Cp / η, η = 0.94,
ρ = 1.225), n turbines on a near-square grid 8.6 rotor diameters apart, Jensen/Katic top-hat
wakes with decay k, deficits summed in squares, averaged over a uniform wind rose in 5° steps;
eff = farm power / (n × single-turbine power). k = 0.075 onshore; offshore
`wake_decay_for(n, 0.04, 0.03, 67, 3000)` (0.04 up to 67 turbines, falling log-linearly to 0.03
at 3 000). Each row uses its own reference turbine, rotor and specific-power curve (step 12), so
with a curve per unit and a rotor from the specific power, Ct depends only on the specific power
and the curve shape. `tests/test_wakes.py` checks `CurveBank.efficiency` against a copy of the
study's algorithm (relative 10⁻⁹) for three turbines.

**Speed.** Efficiencies are cached per (turbine, curve specific power, wake specific power rounded
to 10 W/m², n, k): n exact up to 20 turbines, above that 8 log bins per doubling (bin width 9 %);
offshore k rounded to 10⁻⁴. The efficiencies of a month take 2–11 s (11 s for the first month,
which fills the cache); the hub wind is read once and used for both fleet states. A wind-only
month took 18–20 min (2023-01 1 100 s, 2023-07 1 171 s, 6.6–6.7 GiB; cyclone2, 4 threads, with
four other jobs of the account running), against 26 min for step 12 (cyclone1, 2 threads).

**Farms** (`wind_farms.farm_groups`). Rows are grouped into farms by their register ids: MaStR
Lokation, Géorisques park (Source ID), Vindbrukskollen project area, NVE plant number (else
name), JCYL/Navarra Source ID, the REPD row, GEM location ID. Rows sharing an id but more than
10 km apart are split by single linkage at 10 km. Rows without an id (ENS; MaStR rows without
Lokation, 9 % of MaStR) are linked among themselves by single linkage at 1.5 km onshore and 3 km
offshore, and each such cluster joins the nearest identified farm within that distance, so it
can never bridge two register farms (the first version did: 281 turbines over 42 km in the
Uckermark). Aggregate rows (`SYNTH`, wind-scaling grid rows) stand alone with the
capacity-weighted median farm size of their country and bucket; wind-scaling rows at a farm join
it but add no turbines. Turbines per row: the register count, else capacity / rating, else
capacity / the reference turbine's rating (since the step 13 addendum: capacity / the typical
rating of the row's build-year class, below). A farm's n is counted per fleet state: as built in the
month (the as-built series and the per-farm series) and in the 2025 fleet (the `_2025` series and
the grids).

The distances come from the registers: nearest row of the same MaStR Lokation q50 0.41 km, q90
0.95 km, q95 1.33 km (offshore q90 2.65, q95 3.23 km); nearest row of another Lokation q50
0.43 km; ENS onshore nearest row q50 0.42, q75 1.3, q90 2.4 km. So 1.5 km keeps about 95 % of a
register farm's rows together onshore; 3 km offshore.

Farm sizes, 2025 fleet of the modelled countries (17 846 farms; 136 aggregate rows, 0.5 GW,
not counted):

| Turbines | Onshore farms | Onshore GW | Offshore farms | Offshore GW |
|---|---:|---:|---:|---:|
| 1 | 6 407 | 12.1 | 5 | 0.0 |
| 2–5 | 6 013 | 46.9 | 19 | 0.4 |
| 6–20 | 4 132 | 106.9 | 35 | 2.2 |
| 21–50 | 877 | 56.5 | 39 | 7.0 |
| 51–100 | 105 | 16.8 | 49 | 20.0 |
| > 100 | 17 | 5.1 | 12 | 9.3 |

MW-weighted farm size (turbines), onshore q10/q50/q90 3/12/47 (the largest is Zeewolde, below),
offshore 27/75/145. Per country, onshore q50 (q90): Germany 5 (20), Denmark 6 (21), France 6 (15), Italy 18
(47), Spain 22 (50), Sweden 22 (90), Poland 16 (34), UK 17 (76); offshore: UK 102 (174), Germany
56 (80), Netherlands 91 (109), Denmark 25 (90). Where the register gives no turbine count (GEM
rows), n is capacity / the reference turbine's rating, which overstates n where the farm's real
turbines are larger: Zeewolde (Netherlands, GEM, start years imputed) gets 274 against about 83
real turbines, Fântânele (Romania) 231 against about 139. Their wake loss is then too high by a few
per cent; not corrected (no open count source wired in).

**Wake loss, 2015** (as built in each month, hub wind read once, power with and without wakes;
the 29 country-buckets above 0.5 TWh): **2.68 % of the annual energy** (345.2 → 335.9 TWh), onshore
2.60 %, offshore 3.17 %; by month 1.9 % (January, December) to 3.5 % (June, August): strong winds
lie more often above rated speed, where wakes cost nothing.

| Country | Onshore | Offshore | | Country | Onshore | Offshore |
|---|---:|---:|---|---|---:|---:|
| Germany | 1.97 % | 2.58 % | | Poland | 2.90 % | |
| Spain | 3.84 % | | | Sweden | 2.10 % | 3.01 % |
| United Kingdom | 2.33 % | 3.52 % | | Netherlands | 3.21 % | 2.89 % |
| France | 2.09 % | | | Portugal | 4.25 % | |
| Italy | 3.48 % | | | Romania | 4.31 % | |
| Denmark | 1.56 % | 3.28 % | | Ireland | 2.53 % | |
| Belgium | 2.42 % | 3.24 % | | Austria | 3.07 % | |

By farm size (turbines as built): onshore 1: 0 %, 2–5: 1.11 %, 6–20: 2.45 %, 21–50: 3.72 %,
51–100: 4.58 %, > 100: 4.78 %; offshore 2–5: 0.88 %, 6–20: 1.94 %, 21–50: 2.88 %, 51–100: 3.25 %,
> 100: 4.01 %.

These losses are at the low end of published values (large offshore farms are usually put at
10–15 %): the study's 8.6 D spacing is wider than most offshore layouts (5–8 D), the wind rose is
uniform and the top-hat model with the sum of squares is mild. The parameters are the study's, not
tuned: Emil kept the NVE approach as it is (step 13 addendum), so the low offshore losses are a
known limitation of 1.3.0.

### UK turbines from REPD (rating relations)

REPD gives the turbine rating and tip height but no rotor, so in step 12 UK rows had the typical
specific power and a hub from tip − rotor(typical SP)/2. Step 13 fits, on the register rows of
DE, DK, FR, SE and NO with a rating, a rotor giving a register specific power and a register hub
(26 788 rows, 141 GW), capacity-weighted least squares in logs with one intercept per class of the
typical table and one slope per bucket: rotor = f(rating, class, bucket) (slope 0.459 onshore,
0.485 offshore) and hub = g(rotor, class, bucket) (slope 0.769 onshore, 0.764 offshore).
`data/wind_turbine_relations.csv` holds only these aggregate coefficients (rows, MW, countries and
residual per class), written by `scripts/build_turbine_typical.py` with the typical table, which is
unchanged.

Leave one country out (relation / typical value of the class, mean absolute error per row and bias,
capacity weighted): specific power DE 13.5 / 13.9 % (bias −3.8 / −2.8 %), FR 17.6 / 19.4 %, SE 13.5 /
14.5 %, DK 9.1 / 9.3 %; hub DE 20.2 / 22.7 % (−18.0 / −20.5 %), FR 20.6 / 33.2 %, SE 13.3 / 13.6 %,
DK 22.6 / 35.5 % (+17.6 / +22.9 %; DK offshore 7.5 / 22.4 %). The relation is better than the
typical value everywhere, most for hub heights.

For rows with no register specific power but a rating (REPD's turbine capacity, else capacity /
number of turbines), not synthetic and not estimate rows: rotor = f(rating), specific power =
rating / swept area (kept if in (150, 900) W/m²; "rating relation"); hub = tip − rotor/2 where the
tip is in 30–300 m and the hub in (20, 200] m and below the tip ("repd tip height"), else g(rotor)
("rating relation"), else step 12's rule or the typical value. Example: a 2.05 MW onshore turbine
of 2011–15 gets a rotor of about 87 m, 343 W/m² and a 98 m hub.

United Kingdom, rows ever in operation: specific power from the relation for 790 onshore rows
(15.6 GW) and 50 offshore (16.0 GW; one offshore row, 1.2 GW, has no rating and stays typical);
hub from REPD's tip for 106 onshore (3.6 GW) and 9 offshore rows (4.8 GW), from the relation for
684 (11.9 GW) and 41 (11.2 GW). All 840 relation rows are plausible: specific power 206–447 W/m²
(capacity-weighted 353), hub 25–151 m (97 m), every hub below its tip. Capacity-weighted UK onshore
337 W/m² and 93 m, offshore 370 W/m² and 103 m.

Other countries' register rows with a rating but no usable rotor or hub (ever in operation) also
use the relations: Denmark 334 rows without specific power (56 MW) and 508 without hub (61 MW),
Germany 204 (455 MW) and 374 (1 049 MW), Spain 64 (414 MW, JCYL/Navarra), Sweden 81 (293 MW) and 66
(145 MW), France 20 (231 MW) and 15 (196 MW), Norway 9 and 8 (12 and 10 MW). All modelled countries,
rows ever in operation: specific power register 142.0 GW, relation 33.0 GW, typical 135.2 GW; hub
register 141.6, relation 24.1, REPD tip 8.4, typical 136.1 GW. OpenStreetMap turbine tags were not
used (ODbL; not a run input without Emil's decision).

**Elexon check** (2023-01 and 2023-07, 14 large farms, as in step 12: model ÷ metered generation
plus accepted bid volumes, i.e. uncurtailed; Contains BMRS data © Elexon Limited copyright and
database right 2023). "Step 12" = no wakes, no relations, the two duplicates in; "relations" =
step 13's fleet and relations, no wakes; "step 13" = with wakes.

| Farm | Jan step 12 | Jan relations | Jan step 13 | Jul step 12 | Jul relations | Jul step 13 |
|---|---:|---:|---:|---:|---:|---:|
| Whitelee | 1.59 | 1.62 | 1.57 | 1.55 | 1.60 | 1.52 |
| Clyde | 1.08 | 1.08 | 1.04 | 1.32 | 1.32 | 1.26 |
| Griffin | 0.86 | 0.88 | 0.86 | 0.84 | 0.87 | 0.84 |
| Fallago Rig | 1.19 | 1.22 | 1.19 | 1.36 | 1.39 | 1.35 |
| Black Law | 1.74 | 1.61 | 1.56 | 1.77 | 1.60 | 1.52 |
| Crystal Rig II+III | 1.97 | 2.01 | 1.97 | 1.97 | 2.03 | 1.95 |
| Arecleoch | 9.00 | 8.81 | 8.60 | 1.54 | 1.50 | 1.45 |
| London Array | 1.12 | 1.12 | 1.09 | 1.23 | 1.22 | 1.16 |
| Sheringham Shoal | 1.24 | 1.23 | 1.21 | 1.66 | 1.65 | 1.58 |
| Greater Gabbard | 1.32 | 1.32 | 1.29 | 1.35 | 1.35 | 1.29 |
| Thanet | 1.26 | 1.26 | 1.22 | 1.48 | 1.46 | 1.39 |
| Westermost Rough | 1.00 | 1.01 | 0.99 | 1.20 | 1.22 | 1.17 |
| Humber Gateway | 1.10 | 1.08 | 1.06 | 1.33 | 1.31 | 1.25 |
| Gwynt y Môr | 1.26 | 1.26 | 1.22 | 1.43 | 1.42 | 1.35 |
| All 14 | 1.27 | 1.27 | 1.23 | 1.39 | 1.39 | 1.32 |

The relations change the UK curves little (capacity-weighted specific power of these farms 370–380
W/m² either way; hubs offshore 77–99 m instead of 94 m), so the UK excess of step 12 was not
mainly a turbine-data error. Wakes take 2–5 % off. Black Law falls by the duplicate's 15 MW
(−8 %). Arecleoch in January (8.6) is an observation problem (metered output near zero for most
of the month), as in step 12. Hourly correlation with the uncurtailed series changes by at most
±0.013 (offshore farms gain most with wakes: Thanet January 0.916 → 0.931, Gwynt y Môr 0.906 →
0.918). Table: `uk4_step13.csv` (scratch).

### Duplicate REPD/GEM rows (UK)

Two GEM rows kept by the UK GEM supplement duplicate REPD rows and are now excluded
(`data/wind_fleet_exclusions.csv`): Black Law wind farm phase 1b (G100000912996, 15 MW; GEM's own
"Other IDs" says REPD 4580, but its point is in Somerset, 510 km from the farm, so the supplement
kept it) and Lambs Hill (G100000926035, 8 MW, 2017; REPD 4390, same name, capacity and year, 9.1 km
apart). The third UK supplement row, Dogger Bank A, is kept on purpose (REPD 2541). Other REPD
duplicate candidates (same name or site, both rows in REPD) are pre-construction pairs that never
count: Port of Immingham 13637/16391, Tacher A/B/C 8134/17132/17133, Terrydoo Road 7920/7935, The
Kids Road 9595/9713, Tick Fen 16105/18979; not removed.

### Per-farm wind series (internal)

`per-farm-series/{year}/{mm}_{year}_wind_farms.nc` (default on; `--no-farm-series`,
`--out-dir-farm-series`): the as-built power of every farm in operation in the month (dimension
farm × time, float32, zlib), with farm id (the smallest GEM phase ID of its rows), country, area
(bidding zone or country code), onshore/offshore, capacity, capacity-weighted coordinates, sources
and register ids, and the wind attributes. **They contain ENS-derived per-farm values (Denmark) and
must not be released**: `build_release_archives.py` reads only the released folders
(`RELEASED_FOLDERS`) and stops if any input lies in `per-farm-series` or is named `*_wind_farms*`
(`release_inputs`, `tests/test_step13.py`). The driver's `--dry-run`, resume and temporary-file
cleaning know the folder. Size: 2023-01 51 MB (16 770 farms), 2015-01 39 MB; from the farm counts
per year about 6 MB a month in 1995 and 54 MB in 2025, about 11 GB for 1995–2025 (372 months).

### Solar: de-accumulation per forecast and the IDW wrap

CERRA's `ssrd` is accumulated from the start of each forecast (00/06/12/18 UTC, leads 1–6).
Up to step 13 the hourly value was the difference to the previous valid time, and the raw value
where that was negative: at each lead 1 (07, 13, 19 and 01 UTC) the previous forecast's 6-hour total
was subtracted unless that went negative. It went wrong where the first hour of a forecast was
brighter than the previous forecast's whole 6 h, in practice 07 UTC after dawn (05–06 UTC light
was taken off the 07 UTC hour). `deaccumulate_by_init` now takes lead 1 raw and each later lead as
the difference to the previous lead of the same forecast; a missing step spreads the difference
evenly over the hours between; negatives are set to 0. `functions.interpolate_idw` now wraps the
longitude difference (as `wind_model.idw_neighbours` since 12b), so PV farms west of Greenwich use
their four nearest cells. Tests: `tests/test_step13.py`.

In the files (one cell in central Europe, grid y 500, x 600, 1 July 2015): the accumulation at 06 UTC is 1 260 288 J/m², at
07 UTC (lead 1 of the 06 UTC forecast) 1 506 497 J/m², so the 07 UTC hour has 418 W/m²; the old rule
gave 246 209 J/m² (68 W/m²). The PV model labels hours by their beginning (shift −1 h) and smooths
over 3 h, so in the series this shows at 05–07 UTC.

**Effect** (trial 2015-01 and 2015-07 without `--pv-from`, against `uncalibrated-v1.3`): as-built PV
of all areas +0.41 % in January (3 983 → 4 000 GWh) and +2.20 % in July (13 801 → 14 104 GWh); the
2025 fleet +0.31 % and +2.06 %. July: Germany +2.63 %, Italy +2.54 %, France +0.66 %, Spain 0.00 %,
UK +0.19 %, Greece +5.72 %, Belgium +2.56 %, Czech Republic +3.42 %, Austria +4.30 %, Bulgaria
+3.99 % (median area +2.26 %, largest +6.14 %). January: UK +2.30 % and Belgium +1.83 % (the
wrap; little light at 07 UTC in winter), Germany +0.69 %, the rest below 0.5 %. The hourly shape
changes much more: all areas, July, 05 UTC +40 %, 06 UTC +32 %, 07 UTC +10 %, other hours within
0.2 %. The monthly level is absorbed by the observed factors where ENTSO-E has data; the morning
shape and the fallback months are not.

**Is a full PV rerun needed?** For the hourly shape (morning ramps, wind–solar complementarity) yes;
for monthly energies the change is 0.4–2.2 % (up to 6 %). A full month took 36–37 min here (2015-01
2 214 s, 2015-07 2 147 s, 46.9 GiB, 4 threads, `--n-jobs-pv 2`, cyclone2 shared with other jobs),
of which PV about 18 min (a wind-only month is 18–20 min); step 10 measured 103 min for a full month
(cyclone1, 2 threads). 372 months: about 9.5 days of one month process at this speed (up to 26 days
at step 10's), at 47 GiB each, so two at a time per node at most; wind only: about 5 days of one
process at 6.7 GiB, three or four at a time per node within the 16-core quota.

**Faster PV path (estimate, not implemented).** Most PV time is the per-farm loop
(`estimate_power_final`: IDW, pvlib solar position, Erbs, POA, temperature and inverter per farm,
joblib over farms). A vectorised path like `wind_model.py` would interpolate all farms' cells at once
from the cells they need, compute solar position once per grid cell (or per 0.1° box) and run
Erbs/POA/PVWatts on (time, farm) arrays, grouped by mounting (fixed tilt by latitude, single axis).
Effort: about 3–5 days (1–2 to write, 2–3 to check against `estimate_power_final` farm by farm to
rounding error, including the −1 h shift, the smoothing, `min_irr`, the twilight limit and the night
mask). Expected PV time a few minutes per month; memory would fall well below 47 GiB if the
irradiance is read at the farms' cells only.

### Result

Trial `uncalibrated-v1.3-step13-test`: 2015-01 and 2015-07 in full (solar computed, no
`--pv-from`), 2023-01 and 2023-07 wind only (`--pv-from uncalibrated-v1.3`); all of step 13
together (time axis, wakes, relations, the two exclusions, solar fixes). As-built wind against
ENTSO-E 16.1.B/C over the observed hours (same rule as step 12), model / observed:

| Area | 2015-01 step 12 | 2015-01 step 13 | 2015-07 step 12 | 2015-07 step 13 |
|---|---:|---:|---:|---:|
| Germany | 1.36 | 1.35 | 1.39 | 1.36 |
| United Kingdom | 1.71 | 1.67 | 1.44 | 1.37 |
| France | 1.16 | 1.14 | 1.06 | 1.04 |
| Spain | 0.91 | 0.90 | 0.89 | 0.86 |
| Italy | 0.98 | 0.95 | 0.98 | 0.94 |
| Poland | 1.55 | 1.52 | 1.32 | 1.28 |
| DK1 / DK2 | 1.17 / 1.23 | 1.16 / 1.21 | 1.22 / 1.40 | 1.19 / 1.36 |
| SE3 / SE4 | 1.06 / 0.97 | 1.04 / 0.95 | 1.04 / 0.99 | 1.02 / 0.98 |
| Ireland | 1.45 | 1.42 | 1.28 | 1.25 |
| Belgium | 1.41 | 1.38 | 1.51 | 1.46 |
| Portugal | 0.68 | 0.71 | 0.62 | 0.71 |
| All observed areas (31 / 32) | 1.27 | 1.25 | 1.22 | 1.18 |
| Median over areas | 1.20 | 1.17 | 1.05 | 1.03 |

(Step 12 here is `uncalibrated-v1.3-step12-test`, before the 12b wrap; Portugal's and Spain's
changes include it: 12b alone gave Portugal 0.68 → 0.73 and Spain 0.91 → 0.93 in January.) The
wakes take 1.5–3 % off the totals; the overestimate in northern and central Europe remains.

2023 (wind only; against `uncalibrated-v1.3`, i.e. v1.3.0's model with start-year turbines, no
step 12 or 13): all observed areas 1.52 → 1.31 (January) and 1.70 → 1.37 (July); Germany 1.58 →
1.41 and 1.83 → 1.50, France 1.59 → 1.29 and 1.75 → 1.28, Spain 1.26 → 1.11 and 1.48 → 1.21, Italy
1.27 → 1.06 and 1.40 → 1.09, Poland 1.41 → 1.19 and 1.58 → 1.17 (the UK has no ENTSO-E series after
May 2021). Hourly correlation: above (wind time axis).

Times: wind-only month 18–20 min and 6.6–6.7 GiB; full month 36–37 min and 46.9 GiB (cyclone2,
4 threads, with other jobs running). Checks: `check_withheld.py --strict` clean; full test suite
passes (cyclone2). Tables: `entsoe_2015.csv`, `entsoe_2023.csv`, `pv_step13_vs_v13.csv`,
`wake_loss_2015_*.parquet` (per row, internal), `uk4_step13.csv` in the scratch folder.

## Step 13 addendum: PV known issues, per-row PV series, turbine counts

Decided by Emil after step 13: the 1.3.0 run recomputes wind **and** solar (no `--pv-from`), so the
de-accumulation and IDW fixes of step 13 are defaults, and the PV known issues are fixed where open
data allow it without guesswork.

### PV known issues: fixed or not

| Issue (where listed) | Now |
|---|---|
| Distributed PV with the utility profile (Switzerland: about 90 MW of farms carried 7.5 GW of rooftop PV; trackers in the profile) | **Fixed**: population profile (below) |
| Zones share their country's population weights in the grid (CHANGELOG 1.2.0, README) | **Fixed**: each zone's distributed PV is spread over its own populated cells |
| Zones share D by utility PV, so NO3–NO5 had no rooftop PV, SE1 8 MW, DK1/DK2 74/26 % | **Fixed**: zones share D by population (NO3 134, NO4 79, NO5 83 MW; SE1 139, SE2 297 MW; DK1/DK2 54/46 % in the 2025 fleet) |
| Countries without distributed PV (README, CHANGELOG 1.2.0: 21 countries) | Mostly fixed in step 5b; **Kosovo and Moldova fixed** (Eurostat, official_residual: the population profile needs no utility PV). Left: **Romania** (Eurostat has 2020–2022 and 2024, with 2023 and earlier as zero placeholders; Energy-Charts and A68 have no prosumers; on official_residual, `PV_TZ_OFFICIAL_SHAPE` would also give Romania's utility, scaled like for like with m = 2.89, the timing of that all-PV series, which needs a decision), **Ukraine** (Eurostat ends in 2020, Energy-Charts is flat at 5 360 MW for 2019–2021, nothing after the invasion: holding a value through 2025 would be a guess), **Åland** (no data) and **Georgia** (no PV modelled) |
| Luxembourg: 45 undated farms, as-built PV zero (README, CHANGELOG 1.2.0, Still open) | **Fixed**: official_residual on ILR (2025) and Eurostat (2012–2024; the zero placeholders of 2018–2020 are not used, so those years are linear). The farms stay undated (data.public.lu has no dates; imputing them would be a guess), so as built all of Luxembourg's PV is distributed PV with the population profile; the 2025 fleet keeps the farms |
| Kosovo farms duplicated under Serbia (README, CHANGELOG 1.2.0) | **Gone from the data**: GEM 2026-02 lists no operating Kosovo farm, and no Serbian farm lies in Kosovo (checked against Kosovo's WorldPop raster: only four 1 MW grid-point carriers of Serbia's regional PV scaling lie within 1 km of the border, placed by Serbian population, which is zero in Kosovo). Kosovo's PV now follows Eurostat |
| Solar west of Greenwich, de-accumulation (README, Still open) | **Fixed** (step 13), in the data with the full solar run |
| Cell sums per country (README, CHANGELOG 1.2.0) | **Not changed**: a border cell holds both countries' farms and population; only per-country grid variables would remove it (a format change). Use the country series |
| Uncertain ratings of Bulgaria, France, Poland (Still open, step 5b) | Not changed: no source states the basis |
| D held after 2024 in Sweden, Croatia, Cyprus, Serbia, Slovakia, Albania (step 5b/7) | Not changed: Eurostat's 2025 values are not published yet, and step 7 found no open national 2025 figure (Sweden's PxWeb host failed certificate verification) |
| Denmark floored 2008–2011 (GEM rows dated before Danish PV grew) | Not changed: needs dated Danish PV rows (ENS has no open PV unit list wired in) |
| Serbia's 2025 against Energy-Charts; France's step at Eurostat's basis change; Austria's 2025 from Energy-Charts; Greece's 2014 fall; Cyprus and Croatia 2025; Slovakia's A68 above Eurostat; Ukraine's 2015 (step 8, Still open) | Not changed: each needs a second open source or a statement of basis that does not exist |
| Italy (step 6): GSE terms, estimate rows' places and timing, utility before 2014, imputed starts | Not changed (decisions of step 6) |

### Distributed PV with a population profile

`config.PV_DISTRIBUTED_PROFILE = "population"` (`pv_rooftop.py`; `"utility"` gives the profile of
v1.2.0 to step 13 and is kept for tests). An area's distributed PV is D_area(t) × p_area(t):

- **D_area** in MWac-eq: the same capacities as before (`distributed_area_ac`: official residual,
  MaStR's dated table, or the constant scale), except that a zone of DK, NO or SE takes its
  country's D times its share of the country's population (`distributed_zone_share`: WorldPop 2026
  summed at 0.05°, zone by the bidding-zone polygons, nearest zone outside them). Checked without
  weather for every area and for 2015-01, 2015-07, 2023-07 and 2025-12: identical to the utility
  path except for these zones and the three countries above.
- **p_area**: output per MWac of a fixed system facing the equator at tilt |lat| − 5° (the
  utility fixed-tilt farms' geometry; no tracking), with the close-mount cell temperature model
  that `estimate_power_final` gives systems below 1 MW (computed at 0.1 MWac), the farms' other
  settings (Erbs, Hay-Davies, performance ratio 0.9, 3-h smoothing, the same time labels), at the
  population-weighted centroid of each populated box of 0.5° (`PV_DISTRIBUTED_PROFILE_DEG`),
  weighted by the box's population. The 45 areas with a raster have 4 441 boxes (Ukraine 374,
  France 328, Finland 317, Spain 297, Germany 233; Luxembourg 7); at 0.03 s per box a month's
  profiles take about 2 min on one thread (`--n-jobs-pv` threads share them).
- **Grid**: each populated cell (the same WorldPop weights as before, but per zone) gets its
  box's profile: cell(t) = D(t) × w_cell × P_box(t) / p(t), so the cells of an area sum to its
  distributed series (checked: 10⁻¹² MW). `pv_power_mw + pv_power_mw_distributed =
  pv_power_mw_2025` per area as before.
- Without a population raster (Åland, Georgia: neither has distributed PV) the utility profile and
  the farm-capacity weights are used, as before. `scripts/regenerate_distributed_grid.py` refuses
  to run under the population profile (the grid no longer follows from the series alone).

Smoke test, 2015-07 (as-built, model month): Switzerland 37 boxes, capacity factor of the profile
0.238, as-built energy −6 % against the utility profile; DK2 +28 % (population share 46 % instead
of utility 26 %); Luxembourg −4 %; Kosovo and NO3: 0 as built in 2015 (official PV starts later),
4.6 and 14.5 GWh in the 2025 fleet where they had none.

Full trials 2015-01 and 2015-07 (`uncalibrated-v1.3-step13b-test`, wind and solar, against step 13's
`uncalibrated-v1.3-step13-test` and the 1.3.0 data; `compare_pv3.py` in the scratch folder):

| | 2015-01 | 2015-07 |
|---|---|---|
| All areas as built, GWh: 1.3.0 / step 13 / addendum | 3 983 / 4 000 / 3 983 | 13 801 / 14 104 / 13 322 |
| 2025 fleet, GWh | 19 526 / 19 586 / 19 567 | 68 175 / 69 580 / 65 727 |
| Germany model/observed | 1.303 / 1.312 / 1.370 | 1.055 / 1.083 / 1.005 |
| Median \|ln(model/observed)\|, observed areas | 0.293 / 0.309 / 0.404 | 0.122 / 0.171 / 0.117 |
| Median hourly r | 0.909 / 0.909 / 0.914 | 0.977 / 0.984 / 0.982 |

Step 13 (de-accumulation and the IDW wrap) raised PV by 0.4 % in January and 2.2 % in July. The
addendum's population profile lowers July and raises January. Its fixed tilt of |lat| − 5° (46° in
Germany) gives more winter and less summer output than the old profile, which followed the 2025 utility
fleet with its single-axis trackers. That worsens January's level against observations (models
without snow cover tend to be high in winter anyway). Tilt sensitivity of the profile, capacity
factor January / July 2015:

| Area | \|lat\| − 5° | 35° | 30° | 20° |
|---|---|---|---|---|
| Germany | 0.034 / 0.212 (0.162) | 0.033 / 0.223 (0.149) | 0.032 / 0.226 (0.143) | 0.030 / 0.230 (0.132) |
| DK2 | 0.022 / 0.213 (0.105) | 0.021 / 0.228 (0.091) | 0.020 / 0.231 (0.087) | 0.018 / 0.232 (0.079) |
| Belgium | 0.032 / 0.180 (0.179) | 0.031 / 0.189 (0.165) | 0.030 / 0.192 (0.158) | 0.028 / 0.196 (0.145) |
| France | 0.063 / 0.229 (0.275) | 0.061 / 0.237 (0.258) | 0.059 / 0.241 (0.245) | 0.054 / 0.246 (0.219) |
| Italy | 0.112 / 0.252 (0.445) | 0.110 / 0.256 (0.431) | 0.106 / 0.262 (0.407) | 0.096 / 0.269 (0.358) |

Denmark: the population split moves distributed PV from DK1 to DK2 (Denmark's sum unchanged).
The July model/observed ratio goes from 1.45 to 1.20 in DK1 and from 1.04 to 1.33 in DK2, so DK2's
share of Danish distributed PV is below its population share (46 %). A dated Danish PV unit list
would settle it (Still open). Sweden and Norway have no observed PV factor to check against.

A tilt of 30° would cut Germany's January/July ratio by 12 %, about the rise against step 13
(+12.5 %). The addendum kept the farms' rule (|lat| − 5°, facing the equator), because no open
source in the inputs gives rooftop tilts or azimuths per country. A rooftop tilt is a decision for
the maintainers, not a fix (`pv_rooftop.py`, `functions.estimate_power_final`). (Step 14: Emil
decided on 35°, an assumption; see [Step 14](#step-14-curves-rooftop-tilt-time-labels-provenance-coordinates-solar-thermal-trackers).)

### Per-row PV series (internal)

With the per-farm series on (default; `--no-farm-series` turns both off), a month that computes
solar writes `per-farm-series/{year}/{mm}_{year}_pv_farms.nc`: the as-built power of every utility
PV row in operation (float32, MW, the row's TZ-scaling multiplier applied and stored), with GEM
phase and location id (rows of a project share the location id), name, country, area, capacity,
rating, MWac-equivalent, technology, start year and date, coordinates, source and source id, and
each area's as-built distributed PV (`distributed_pv_power_mw`, dimension `distributed_area`).
For the referee's checks: Danish PV across seasons, Belgium and the Netherlands by technology
(utility rows against `distributed_pv_power_mw`), ENTSO-E's per-unit PV of 100 MW and more.
Internal like the wind file (`build_release_archives.INTERNAL_NAMES`). Size (compressed): 2015-01
11.8 MB and 2015-07 17.5 MB for 7 700 rows in operation. Dated rows of the modelled countries grow
from 8 190 (2015) to 18 346 (2025), 171 000 row-years over 1995–2025 (21 times 2015), so about
4–5 GB for 1995–2025 (the wind file: about 11 GB).

### Turbine counts from the typical rating (item 7)

Rows without a register count or rating used capacity / the rating of the reference turbine of
their start year (0.66–8.3 MW), which put 274 turbines in Zeewolde. Now n = capacity / the
**typical rating of the row's build-year class**: the capacity-weighted mean of capacity / number of
turbines over the register rows behind the class's specific power (same rows, countries and
pooling limits; `wind_turbines.RATING_COL`, written by `scripts/build_turbine_typical.py` into
`data/wind_turbine_typical.csv`; the other columns and the relations are unchanged, byte for
byte). Onshore: ≤ 2000 847 kW, 2001–2005 1 636, 2006–2010 2 116, 2011–2015 2 654, 2016–2018
2 987, 2019–2021 3 769, ≥ 2022 5 163; offshore ≤ 2019 5 323, ≥ 2020 11 946 kW. A table without the
column falls back to the reference turbine.

2025 fleet of the modelled countries: 3 139 farms (122 GW) have rows without count or rating;
turbines 110 326 → 103 584. Largest changes (GEM farms): Fântânele (Romania, 347 MW) 231 → 164
(about 139 real), Zeewolde 274 → 222 (about 83 real: its undated GEM phases have imputed start
years 2000–2003, so the model gives them the ≤ 2000 class, 0.85 MW; a dated open source for the
repowered farm would fix both), Dogger Bank (a GEM row of 1 200 MW) 145 → 100 (about 95 real), Belwind (165 MW) 72 → 31 (55
real: the pooled offshore class ≤ 2019 is dominated by later, larger turbines), Ventominho 147 →
109, Prinses Amalia 52 → 23 (60 real; same reason), Hollandse Kust Zuid/Noord and Borssele about
91 → 63. Largest increases: new onshore farms of 2023–2025 (reference 6 MW, typical 5.2 MW), e.g.
Mutkalampi 67 → 78. By country (fallback farms, n before → after): Spain 17 956 → 14 977, Italy
6 943 → 5 758, Poland 3 234 → 2 907, Portugal 3 250 → 2 586, Netherlands onshore 2 385 → 2 229 and
offshore 695 → 495, Finland 1 868 → 2 023.

Wake loss 2015 (same QA as step 13, `wake_loss_2015b_*.parquet`, as-built, 345 TWh without wakes):
2.68 % → 2.59 % (onshore 2.60 → 2.51, offshore 3.17 → 3.11). Fewer turbines per farm means fewer
wake pairs. Unchanged where every row has a register count or rating (Germany, Denmark, Norway,
Swedish onshore; the United Kingdom through REPD and the rating relations). Largest changes
(country, bucket, ≥ 0.5 TWh): Swedish offshore 3.01 → 2.19, Dutch offshore 2.89 → 2.37, Hungary
3.57 → 3.17, Belgian offshore 3.24 → 2.87, Portugal 4.25 → 3.94, Czech Republic 2.92 → 2.63, Italy
3.48 → 3.21, Bulgaria 3.46 → 3.19, Spain 3.84 → 3.59, France 2.09 → 2.04.

## Step 14: curves, rooftop tilt, time labels, provenance, coordinates, solar thermal, trackers

The last fixes before the full 1.3.0 run. Tests: `tests/test_step14.py`, plus new cases in
`tests/test_ens.py`, `tests/test_pv_regional_scaling.py`, `tests/test_ro_review.py` and
`tests/test_wind_fleet.py`.

### Power curves held at rated power to 25 m/s (A1, A2)

Two turbine_models tables of `functions.map_turbine_model` end before cut-out: Vestas V47 at
17.91 m/s and GE 1.5 MW at 21.45 m/s, both at rated power. The raw curve, the smoothing and the
wind-axis scaling took the end of the table as cut-out, so the smoothed farm curve fell early:
V47 0.486 of rated at 18 m/s and 0.212 at 20 m/s, GE 0.716 at 20 m/s and 0.300 at 23 m/s. GE's
table also has negative values (−0.23 % of rated, about −3.5 kW), and the step-13b country series
had 123 negative wind values in 2015-01 (as low as −0.89 MW).

`functions.turbine_power_table` is now the one place that reads a table. It clips power at 0, and
a table that ends below 25 m/s (`CURVE_HOLD_TO_MS`) at 95 % of rated or more gets the point
(25 m/s, rated). The raw curve (`estimate_wind_power`), the smoothing (`generate_farm_power_curve`,
`multi_turb_curve`), the register mode's wind-axis scaling and the wake Ct (`wind_model.CurveBank`)
all read it. Of the eight curves `map_turbine_model` returns, only V47 and GE change: the IEA 3.4,
NREL 6 and 8.3 MW tables already end at 25 m/s at rated power, and the 2.3, 4 and 5.5 MW tables
drop to 0 at 25 m/s. After the fix, V47 gives 0.995 of rated at 18 m/s, 0.971 at 20 and 0.755 at 23;
GE gives 0.991, 0.967 and 0.752. Every curve now falls only from the smoothing near the 25 m/s
cut-out (all of them 0.74–0.76 at 23 m/s). Not changed: V47's table starts at 4.17 m/s with
11.8 kW and IEA 3.4 MW's at 3.0 m/s with 51.6 kW (no zero point below cut-in).

The start-year equality test compares the start-year mode with the same tables on both sides. The
wake test (`tests/test_wakes.py`) reads `turbine_power_table` on both sides and runs on the 2.3 MW
curve, which the fix does not change.

### Rooftop tilt 35° (A3, an assumption)

Emil's decision: distributed (rooftop) PV uses a fixed system facing the equator at a tilt of 35°
(`config.PV_ROOFTOP_TILT_DEG`; `None` gives |lat| − 5°, the fixed utility farms' rule, as in step
13). `functions.estimate_power_final` has an optional `surface_tilt`. Utility farms are unchanged
(|lat| − 5°, or trackers). **35° is an assumption**: no open source in the inputs gives rooftop
tilts or azimuths per country. The value is in the attribute `rooftop_tilt_deg` of
`pv_power_mw_distributed` and in the recorded settings (`pv_rooftop_tilt_deg`).

Effect on the distributed energy, as built, against |lat| − 5° (all areas): January 2015 −1.8 %
(Germany −3.3 %, France −2.8 %, Italy −1.6 %, Spain +0.4 %, Netherlands −4.9 %, Poland −3.5 %, DK2
−6.9 %, SE3 −5.7 %; range −9.0 to +5.4 %), July 2015 +3.5 % (Germany +5.2 %, France +3.5 %, Italy
+1.5 %, Spain −0.4 %, UK +6.0 %, Netherlands +5.9 %, Poland +5.6 %, SE3 +9.2 %; range −3.2 to
+12.2 %). This replaces the step-13 addendum's "the model keeps the farms' rule".

### Solar time labels (A4; comments and docs only)

The value labelled t is the mean over the hour [t, t + 1 h) for solar (CERRA's radiation at valid
time t is the mean over (t − 1 h, t]; the PV model shifts it by −1 h), and the instantaneous value at
valid time t for wind. This is what the code did. Step 13's attribute `wind_time` (`WIND_TIME_NOTE`)
said that solar carries "the valid time of the hourly accumulation", which is the end of the hour,
and the comment block above it said the same. Both are corrected, and the docstrings of
`estimate_power_final` and `estimate_csp_power_final` now state the label. The data do not change. A test (`_changed_labels`) checks that halving the
radiation at valid time 13:00 changes only the value labelled 12:00, for PV and CSP.

### Global horizontal irradiance below 10 W/m² (A5)

The paper says values below 10 W/m² are filtered out, but the code raised every value between 0 and
10 W/m² to 10 W/m². Now they are set to 0 (`config.PV_MIN_IRR_RULE = "zero"`; `"raise"` gives step 13). Effect, against "raise":
rooftop energy −0.27 % in January 2015 and −0.02 % in July; a sample of 1 219 utility rows −0.17 % in
January (by area 0 to −2.9 %, Finland the largest) and −0.01 % in July.

### Provenance and the resume check (A6)

Every month file (country series, grid, per-farm series) has the attributes
`cerfres_version` (`config.CERFRES_VERSION`, 1.3.0), `cerfres_git_commit` (`provenance.git_commit`:
the 12-character HEAD, with `+changes.<hash>` when the tree differs from HEAD; "unknown (no git)"
or "unknown (not a git repository)" otherwise, never an error), `cerfres_snapshots` (the dates of
the register snapshots and the GEM tracker files) and `cerfres_settings` (JSON: wind turbines,
wakes, turbine relations, phase period, fleet sources, synthetic history, regional scaling, PV
fleet sources, TZ drop, distributed profile and box size, rooftop tilt, the low-irradiance rule, the
solar-thermal model, the tracker latitude, `--pv-from`; from step 15 also the CSP towers and the
year-only start and end days), plus some of them one by one. The snapshots
are pinned in `config.py` (MaStR, Géorisques, ODRE, REPD, VBK, ENS and NVE 2026-12-05; the full
official tables 2026-12-07, from step 15 2026-12-19), so a rerun does not take a newer download by accident.

`run_pipeline.py` prints the fingerprint at the start and refuses (exit 3) to resume a root whose
finished months have another commit, version, snapshot or setting; a month without the attributes
counts as different. `--allow-mixed` overrides it.

### Coordinate errors (A7)

The ENS row "265 - Roskilde" (a 2025 phase) lies in the North Sea, 87 km off Jutland's west coast,
far from Roskilde. An audit of every register row that counts (in operation in some month, or in
the 2025 fleet) looked for points outside their country, points far from the other rows of their
admin unit, and points shared by three or more projects.

- **ENS** (`fleet_ens.fix_coordinates`, in `prepare`): an onshore turbine more than 50 km from the
  capacity-weighted median of its municipality's onshore turbines (municipalities with at least 3)
  and more than 20 km from every other onshore turbine (the municipality's other far-off turbines
  do not count) is moved to that median; the turbine report has `coord_fix`. Four turbines,
  3.6 MW: the two Roskilde turbines (0.45 MW, now in DK2), one 2026 turbine of Ringkøbing-Skjern
  placed at sea south of Rømø, and a Lolland turbine of 1986–2003 placed in the Kattegat. Kept: the
  test field at Østerild, where turbines registered to the makers' municipalities (Ikast-Brande,
  Aarhus) stand among others. Bornholm's turbines lie outside the simplified DK2 polygon, so they get a warning but are placed in DK2, the nearest zone (correct).
- **GEM placeholders** (`data/wind_fleet_corrections.csv`, Latitude and Longitude with Replaces;
  each row moved to the capacity-weighted median of the GEM farms of its own admin unit that have
  a point of their own, since the real site is not known):
  - Romania, 851.9 MW: nine operating rows at Romania's centre (45.99 N 24.69 E, where GEM puts 22
    projects; `ro_review.CENTROIDS`) to the median of their county, Tulcea or Constanța: Adamdel
    (484 MW, undated), Alpha Wind Nord 1 and 2, Baia Holrom, Casimcea Verbund, Casimcea, Cee
    Nicolae Bălcescu, Corugea, Sălbatica 2. Stejaru (34 MW), which `ro_review` notes as placed in
    Teleorman, far from its county, goes to Tulcea's median. The Romanian review had left them because the
    corrections had no coordinate field then; years, MW and status stay as reviewed.
  - Italy, 0.37 GW: eight Sicilian farms at Italy's centre (42.64 N 12.67 E) to Sicily's median, four
    Daunia farms (Faeto, Troia, Carluva, Ciponte) placed near Lecce to Apulia's, three Fortore farms
    (Baselice, Foiano, Montefalcone) placed in Naples to Campania's.
  - Netherlands, 285 MW: Westermeerwind phase 2 (the dyke turbines of Windpark Noordoostpolder) had
    the North Sea point that phase 1 had before step 7, and now gets phase 1's corrected point.
- **Left as they are** (the error is clear, the right point is not): Poland, Gniew, Wielowieś and
  Dolice (136 MW) at one point in West Pomerania; Czech Republic, three farms (42 MW) at the country
  centre; Ukraine, four farms (156 MW) at Mykolaiv; Italy, Lucus Power and Parco La Rocca (30 MW,
  no admin unit); Romania, Ventus Nord-2 (69 MW, no admin unit) and Gebelesis Erg (70 MW, about
  45 km off). Rows on the Canaries, Madeira and Greek islands lie outside the simplified polygons but
  are correct.

### Solar thermal (B8, Emil's decision: CSP by default)

GEM's "Solar Thermal" rows (58 rows in operation in December 2025, 2 436 MWac: Spain 53 rows,
2 410 MW; Italy 10 MW, France 9.9 MW, Denmark 5.5 MW, all small plants) are modelled
with `functions.estimate_csp_power_final` by default (`config.PV_SOLAR_THERMAL_MODEL = "csp"`;
`"pv"` gives the PV model, as up to step 13): power = min(DNI / 900 W/m² × capacity, capacity), DNI
from the same Erbs decomposition, 0 when the sun is more than 85° from the zenith. Solar position,
zenith cap, the low-irradiance rule, the time label (shift −1 h) and the 3-h smoothing are the same
as for PV (tested). The capacity is the row's MWac times its rating factor, as for PV.

**What the model leaves out**: thermal storage (most Spanish plants have several hours), so there is
no output after sunset; also the collectors' optical and incidence-angle losses, so winter output is
too high (2015-01 below). (Step 15 adds the incidence angle of a north-south trough.) The rows stay in `pv_power_mw` (country series, grid, per-row series), and
the variables' attributes `solar_thermal` and `description` say so.

Official PV series (REE's "Solar fotovoltaica", Eurostat's PV) hold no solar thermal, so with the
CSP model these rows are left out of the PV totals the model matches: out of the official residual's
U(t) (`pv_distributed.pv_rows` and `csp_mask`), so distributed PV is the official PV minus the
utility PV rows only, and out of the TZ / regional scaling (`pv_regional_scaling.apply(hold=...)`).
Before this fix (found in the step-14 trials) the Spanish CSP rows carried the regional PV
multipliers (0.53 to 3.0) and took part in the regional sums. Now their multiplier is 1, and Spain's PV rows
alone are scaled to REE's PV targets. Spain's distributed PV does not change (0 in 2015, 3 251 MWac in July 2023,
9 002 MWac in December 2025): the PV rows now carry the part of REE's PV total that the
solar-thermal rows carried before, and the solar-thermal plants come on top. Under the PV option, U(t) and the scaling include them as
before.

### Trackers only south of 47 N (B9, Emil's decision; 47 N is an assumption)

The default mounting rule made a farm of more than 50 MW started from 2019 a single-axis tracker
everywhere. It now applies only south of `config.PV_TRACKING_MAX_LAT = 47.0` (degrees N; `None` gives
the old rule); further north such farms are fixed-tilt unless the register itself says tracking.
**47 N is an assumption**: there is no register of mounting types for most countries. The
latitude is in the recorded settings and in the attribute `mounting`.

July 2023, farms switched to fixed tilt and their energy change (MWac × multiplier, GWh), at 47 N /
at 50 N: Germany 1 335 MW, −48.1 / 1 269 MW, −45.6; Ukraine 1 639 MW, −75.6 / none; Poland 1 019 MW,
−37.5 / the same; Hungary 930 MW, −40.0 / none; Denmark 728 MW, −23.8 / the same; Netherlands
386 MW, −12.7 / the same; Ireland 280 MW, −8.5; Belgium 240 MW, −8.3; France 234 MW, −8.9 / none;
Lithuania 195 MW, −7.7; UK 116 MW, −3.9. Unchanged: Spain (8 089 MW of trackers), Italy, Portugal,
Greece, Bulgaria, Romania, North Macedonia, Albania. The line cuts through France, Hungary and
Ukraine, where large farms on both sides of it are common. No country's fleet clearly contradicts
47 N with the data at hand, so it is kept as decided. A register of mounting types (Hungary's
and Ukraine's large farms in particular) would settle it.

### Trials (C10, C11)

Eight full months with the final defaults, one after the other, by `scripts/run_pipeline.py` from a
frozen clone (`/tmp/nab015_step14/frozen_trial2`: HEAD 33e25c44025e with the working tree copied
over it; recorded commit `33e25c44025e+changes.ad9c4f3f82`) into the new root
`uncalibrated-v1.3-step14-test`, with `--threads 2 --n-jobs-pv 2 --nice 12`, on cyclone2 next to
another job of the account (about 6 cores). The trials are also the frozen-copy check (C11): the
clone held the untracked files the run reads (`data/wind_turbine_relations.csv`,
`data/wind_turbine_typical.csv`, `provenance.py`, `pv_rooftop.py`, `wind_farms.py`, `wind_model.py`,
`wind_turbines.py`), and nothing was read from the working tree.

| Month | Run time (min) | Peak (GiB) | Hours | PV (GWh) | of which CSP | Wind (GWh) | PV CF min / median / max | Wind CF min / median / max |
|---|---|---|---|---|---|---|---|---|
| 2015-01 | 33.6 | 46.75 | 744 | 4 253 | 320 | 39 963 | 0.011 / 0.062 / 0.181 | 0.179 / 0.379 / 0.620 |
| 2015-07 | 32.5 | 46.79 | 744 | 14 273 | 666 | 22 938 | 0.189 / 0.232 / 0.314 | 0.097 / 0.155 / 0.348 |
| 2023-07 | 30.7 | 46.84 | 744 | 40 025 | 692 | 51 564 | 0.162 / 0.221 / 0.344 | 0.119 / 0.197 / 0.497 |
| 2025-12 | 31.6 | 46.94 | 744 | 15 443 | 157 | 83 356 | 0.001 / 0.039 / 0.129 | 0.122 / 0.356 / 0.644 |
| 1995-01 | 30.9 | 46.64 | 744 | 0.4 | 0 | 312 | – | 0.390 / 0.394 / 0.408 |
| 1996-02 | 30.3 | 43.98 | 696 | 0.8 | 0 | 393 | – | 0.263 / 0.290 / 0.365 |
| 2005-01 | 31.7 | 46.64 | 744 | 44 | 0 | 11 089 | 0.037 / 0.045 / 0.053 | 0.129 / 0.447 / 0.602 |
| 2012-06 | 34.3 | 45.32 | 720 | 8 980 | 522 | 14 236 | 0.170 / 0.213 / 0.307 | 0.062 / 0.180 / 0.302 |

Capacity factors are per country with more than 50 MW; energy is the as-built series, all areas.

**Checks, every month.** Exit code 0 at the first attempt (2015-01 has an earlier attempt in
`status.tsv`, exit −15: stopped by hand after 18 min, before the solar-thermal scaling fix of B8 was
made; no file of it was kept). No NaN and no negative value in the country series, the per-farm
series or the grid. The hours are the month's (01:00 of day 1 to 00:00 of the next month). Utility
PV rows plus distributed PV equal the area series to 0.002 MW; the grid sums equal the 2025-fleet
series to 4.4 × 10⁻⁹ of the peak. The wind farm series equal the area series to 10⁻⁴ MW, except
between SE2 and SE3 (2023-07 up to 71 MW, 2025-12 up to 97 MW, Sweden's total equal): a farm whose
register rows lie on both sides of the border (Vindbrukskollen project TIO877, 286 MW, about 30 % of
its output in SE2; TIO566, 30 MW) carries the zone of its largest row in the farm series, while the
area series splits it by row. Steps 13 and 13b give the same; the farm series is internal (README).

**Logs.** Only zone-polygon warnings (the ENS turbines and two solar projects on Bornholm, outside
the simplified DK2 polygon, given DK2, which is correct; planned Swedish offshore farms and Hywind
Tampen, given the nearest zone) and "no actual production data" for areas ENTSO-E does not cover. No
traceback, no memory retry.

**Capacity against the official totals** (year-end values interpolated by month; national, then
Eurostat, Energy-Charts, ENTSO-E; values marked "not used in QA" left out; PV without solar thermal,
MWac, compared as AC, or as DC with × 1.25 where the table says DC). Outside ±15 %:

- 2015-01: wind Croatia 1.22, Finland 1.53, Lithuania 1.24, North Macedonia 2.00, Poland 1.33,
  Ukraine 0.38; PV Netherlands 0.82 (1.03 as DC), Slovenia 1.16, Ukraine 2.32, UK 1.20 (DESNZ, DC;
  0.96 as AC). All as in step 13b.
- 2015-07: wind Finland 1.18, Ukraine 0.37; PV Denmark 1.18 (Energy-Charts), Netherlands 0.82,
  Poland 0.72 (51 against 70 MW), Ukraine 2.29.
- 2023-07: wind Kosovo 1.98 (Eurostat 68 MW; ENTSO-E and Energy-Charts 136–140 MW, the model
  135 MW), Moldova 0 (Eurostat 116 MW: GEM has no Moldovan wind farm in operation, only two cancelled
  ones), North Macedonia 1.26; PV Bulgaria 1.30, Italy 0.82 (1.03 as DC), Slovakia 1.72 (Eurostat
  0.58 GW, Energy-Charts 0.84–1.10 GW).
- 2025-12 (for most countries only Energy-Charts and ENTSO-E give 2025): wind Bosnia and
  Herzegovina 0.76 (244 against 320 MW) and Montenegro 0.69 (118 against 170 MW): GEM's February 2026
  edition lacks the newest farms; PV Italy 2.94, Croatia 1.46, Albania 1.40, Serbia 1.27, Romania
  1.24, against Energy-Charts or ENTSO-E PV totals far below Eurostat's (Italy at the end of 2024:
  Eurostat 35.4 GW, Energy-Charts 8.9 GW; the model 35.0 GW). Against Eurostat's end of 2024: Italy
  0.99, Croatia 1.00, Albania 1.11.
- 2005-01: wind Austria 1.22, Greece 1.25, Ireland 1.21, Italy 1.32, Poland 1.30, Portugal 1.45,
  Spain 1.20, UK 1.21, Ukraine 0.60. Mostly the rule that a row with only a start year counts from
  1 January, so January holds the whole year's new farms while the official value is the year before's
  end (Spain: 10.1 GW in the model in January 2005, about 10.0 GW official at the end of 2005). Fixed
  in step 15 (such rows start on 1 July).
- 2012-06: wind Croatia 1.17, Latvia 1.20, Romania 1.25, Ukraine 0.26; PV Netherlands 0 (official
  218 MW; also 0 in v1.3: Dutch PV is 0 up to November 2012), Ukraine 2.11.
- 1995-01 and 1996-02: none; the official tables give no value before 2000 for Germany, the UK,
  Spain and Sweden. Germany has 355 MW in January 1995 and 828 MW in February 1996; the synthetic
  retired farms are fitted from 2000 on and follow MaStR's commissioning shape, so the 1990s are
  probably too low (not checked against a source in the repository). Step 15 adds AGEE-Stat's
  1990–1999 values and fits them: 635 MW in January 1995.

Capacity factors outside the expected ranges: Albania PV July 2023 0.344 (Karavasta, 112 MWac, a
single-axis tracker at 40.9 N, 0.36: plausible) and Finland PV December 2025 0.001 (below).

**Effect of step 14 by country** (as-built energy against step 13b, same months; 2025-12 and the
older months have no step-13b file):

| | 2015-01 | 2015-07 | 2023-07 |
|---|---|---|---|
| PV, all | +6.8 % | +7.1 % | +3.5 % |
| Wind, all | +1.2 % | +0.4 % | +0.2 % |
| PV Spain | +51.2 % | +68.0 % | +12.2 % |
| PV Germany | −3.1 % | +3.8 % | +3.3 % |
| PV Sweden / Finland / Norway | −7.7 / −2.1 / – | +8.7 / +10.6 / – | +8.2 / +9.5 / +9.5 |
| PV Ireland | −9.2 % | +6.2 % | −10.3 % |
| PV Ukraine / Hungary / Denmark | −0.1 / −1.9 / −4.0 | 0.0 / +2.0 / +3.2 | −7.8 / −2.5 / −1.9 |
| PV other countries | −4.2 to +1.3 % | −1.5 to +5.6 % | −1.5 to +4.9 % |
| Wind Romania | +8.3 % | +9.7 % | +11.8 % |
| Wind Italy | +2.6 % | +5.5 % | +2.2 % |
| Wind Denmark | +4.6 % | +0.3 % | +0.1 % |
| Wind other countries | −0.4 to +2.0 % | 0.0 to +0.9 % | −0.4 to +0.3 % |

PV: Spain from the solar-thermal rows (B8); elsewhere the 35° rooftop tilt (less in winter, more in
summer, most in the north, where |lat| − 5° was steeper) and, in July 2023, the trackers north of
47 N set to fixed tilt (Ireland, Ukraine, Hungary, Denmark). Wind: Romania and Italy from the moved
placeholder points, Denmark (January) and the rest from the V47 and GE curves at high wind speed.
Against ENTSO-E, the median |ln(model / observed)| over the observed areas: PV 0.487 → 0.476
(2015-01), 0.157 → 0.124 (2015-07), 0.435 → 0.418 (2023-07); wind 0.194 → 0.227, 0.209 → 0.207,
0.229 → 0.222. The wind rise in 2015-01 is the median moving from DK1 to SE1: Danish wind, already
too high, rose by 4–5 % (DK1 1.16 → 1.22, DK2 1.21 → 1.26), while the hourly correlation rose (DK1
0.967 → 0.977, DK2 0.956 → 0.975); Romania 0.87 → 0.94.

**Spain against ENTSO-E** (solar; ENTSO-E's Spanish solar includes solar thermal). "Before" is the
same code with `PV_SOLAR_THERMAL_MODEL = "pv"` (the solar-thermal rows as PV, in U(t) and in the
scaling, as up to step 13), so it isolates the decision; "after" is the trial:

| Month | ENTSO-E (GWh) | Before: GWh, ratio, hourly r | After: GWh, ratio, hourly r |
|---|---|---|---|
| 2015-01 | 663 | 621, 0.937, 0.964 | 939, 1.407, 0.971 |
| 2015-07 | 1 743 | 973, 0.558, 0.961 | 1 634, 0.937, 0.976 |
| 2023-07 | 5 202 | 6 113, 1.175, 0.974 | 6 863, 1.319, 0.978 |
| 2025-12 | 2 237 | 3 587, 1.603, 0.984 | 3 720, 1.663, 0.984 |

Spain's distributed PV is the same before and after (0 in 2015, 3 251 MWac in July 2023, 9 002 MWac
in December 2025): before, the solar-thermal rows carried part of REE's PV total; now the PV rows
alone are scaled to it and the solar-thermal plants (2.3–2.4 GW) come on top. The correlation is the
same or better in all four months. The energy is much better in July 2015 and worse in the winter
months and in July 2023: the CSP model has no collector losses (too high in winter), and Spain's PV
was already too high in 2023 and 2025 before step 14.

**New findings in the trials, not changed:**

- PV and CSP are 0 when the sun is more than 85° from the zenith (the night mask of
  `functions.estimate_power_final` and `estimate_csp_power_final`). Around the winter solstice the
  sun stays below 5° north of about 61.6 N and rises above it only briefly at 60 N. Northern
  December PV is too low: December 2025 Finland 0.24 of ENTSO-E (capacity factor 0.001; v1.3 0.09),
  Estonia 0.46. Small in energy. (Step 15: the cut-off is only a minor part of Finland's low
  value; see "The 85° cut-off and Finnish December PV".)
- Dutch PV is 0 up to November 2012 (also in v1.3; official about 0.1–0.2 GW). Step 15: from
  December 2008 on, Eurostat's totals.
- Moldova has no wind in the model (GEM lists no Moldovan farm in operation; Eurostat 116 MW in
  2023).
- The SE2/SE3 farms of the internal farm series, above.

## Step 15: mid-year start, CSP incidence angle, Dutch PV before 2012, German wind 1990–1999

Four fixes before the full 1.3.0 run, all decided by Emil (19 December 2026). Nothing was tuned
against ENTSO-E production.

### Rows with only a start year start on 1 July (fix 1)

A wind or PV row without a Start date now starts on **1 July** of its Start year
(`config.FLEET_YEAR_ONLY_START = "07-01"`; `wind_fleet.operating_period`, `_year_day`,
`year_only_days`). To step 14 it started on 1 January, so each January held the whole year's new
farms. Rows with a Start date are unchanged; a row with only a Retired year still ends on
31 December (`config.FLEET_YEAR_ONLY_END = "12-31"`). Both values are in the attributes'
`cerfres_settings` (`fleet_year_only_start`, `fleet_year_only_end`), so the resume check refuses a
root of the old rule. Rows with only a start year, in the tables as loaded (every country and
status): wind 15 913, PV 47 091. No row has both a year-only start and a year-only retirement in the
same year, so no row gets an empty period under either end option.

What used the old rule, checked one by one:

- The fleet on 31 December (QA, `fleet_date`, `wind_regional_scaling` targets, synthetic history,
  `in_fleet_2025`, `in_pv_fleet_2025`) does not change: a year-only row is in operation on
  31 December of its start year under both rules. Wind and PV year-end fleets, every official
  comparison 1990–2025 (840 wind, 604 PV values): identical (tested in
  `test_year_only_start_keeps_year_end_fleets`). The December 2025 fleet is the same.
- `wind_regional_scaling`: its estimate rows have explicit Start dates and are compared at year
  ends: unchanged.
- PV regional multipliers and the distributed residual are monthly (`active_matrix`,
  `utility_monthly_ac`): the targets and the official series are unchanged, so the country totals
  stay on them; within a year the capacity moves between the real rows and the fallback copies.
  Fallback copies of the nearest later rows now end on 30 June where the next real row starts on
  1 July; grid carrier rows keep their total (capacity × multiplier) but their nominal capacity
  (the most they carry in any month) changes.
- Wake grouping: monthly, from the rows in operation, so it follows.
- Corrections (`data/wind_fleet_corrections.csv`): the start years set for timing (Prinses Amalia
  2008, G100000920042 2016, Borssele III and IV 2020) still fit; none changed.
- Additions (`data/wind_fleet_additions.csv`): a "YYYY" start now starts on 1 July, like a GEM row.

**Result** (all countries but Germany, Denmark, the UK, Sweden and Norway, whose registers give
dates; mean capacity of the year, from the 15th of each month, against the mean of the official
values at the end of the year before and of the year; country-years with official above 50 MW;
MAE = sum of |model − official| / sum of official):

| Wind | 2001–2008 | 2009–2014 | 2015–2020 | 2021–2025 |
|---|---|---|---|---|
| 1 January (to step 14): sum ratio / MAE | 1.081 / 10.3 % | 1.026 / 5.4 % | 1.012 / 3.7 % | 1.020 / 3.1 % |
| 1 July: sum ratio / MAE | 0.984 / 2.4 % | 0.987 / 2.0 % | 0.988 / 1.7 % | 0.996 / 1.0 % |

| PV | 2009–2014 | 2015–2020 | 2021–2025 |
|---|---|---|---|
| 1 January | 1.048 / 5.4 % | 1.026 / 8.9 % | 1.010 / 4.7 % |
| 1 July | 1.031 / 3.6 % | 1.019 / 8.4 % | 1.007 / 4.6 % |

PV gains less: most of its capacity follows monthly targets or official series that do not depend
on the rule. Largest changes (year mean / official): wind Cyprus 2011 1.24 → 0.62, Romania 2010
2.02 → 1.07, Austria 2003 1.57 → 1.00, Serbia 2019 1.53 → 1.00, Bulgaria 2010 1.40 → 1.00, Estonia
2024 1.33 → 0.99; PV Romania 2013 2.30 → 1.15, Ukraine 2019 1.58 → 1.06. (Scripts:
`/tmp/nab015_step15/s15_cap.py` and `s15_capan.py`, not in the repository.)

**Retired year on 30 June, measured only.** With `FLEET_YEAR_ONLY_END = "06-30"` the wind sums and
MAE are the same to the third decimal (2021–2025 sum 0.996 → 0.997); 296 wind rows and 9 893 PV
rows (every country) have only a retired year. It moves six wind year-end values (Portugal
2013 −292 MW, 2014 −34, 2017 −23; Romania 2015 −27; Sweden 2016 −10, 2018 −11), because the rows
would no longer be in the fleet on 31 December of their last year, and no PV value. The default
stays 31 December.

### CSP: the angle of incidence on a north-south trough (fix 2)

`functions.estimate_csp_power_final` now takes the DNI on the aperture of a parabolic trough with a
horizontal north-south axis, DNI × cos θ with cos θ = √(1 − (sin z · cos A)²) (z zenith, A
azimuth; `csp_incidence_factor`), before the division by 900 W/m²; no other loss factor. GEM gives
no receiver type (every row is "Solar Thermal"; no column names towers), so Spain's three power
towers are named in `config.CSP_TOWER_IDS` by GEM phase ID and get no factor (two-axis
heliostats): PS10 (G100000828037, 11 MW), PS20 (G100000828038, 20 MW) and Gemasolar
(G100000827735, 19.9 MW). Every other solar-thermal row gets the factor, also the few linear Fresnel
plants (Puerto Errado 1 and 2, Rende, the Sicilian MS-LFR plants), whose mirror lines also run
north-south. The tower list is in `cerfres_settings` (`csp_towers`). cos θ is 1 with the sun due
east or west and cos z at solar noon, so the factor cuts winter output most.

**Result** (trial months, step 14 → step 15; Spain's PV includes the CSP rows, as ENTSO-E's Spanish
"Solar" does):

| Month | CSP energy, all rows (GWh) | Spain PV (GWh) | ENTSO-E (GWh) | Ratio | Hourly correlation |
|---|---|---|---|---|---|
| 2015-01 | 319.9 → 198.5 (−38 %) | 938.9 → 819.4 | 662.9 | 1.407 → 1.228 | 0.971 → 0.971 |
| 2015-07 | 666.2 → 652.1 (−2 %) | 1 634.0 → 1 619.4 | 1 743.3 | 0.937 → 0.929 | 0.976 → 0.977 |
| 2025-12 | 157.2 → 91.9 (−42 %) | 3 720.4 → 3 658.7 | 2 237.5 | 1.663 → 1.635 | 0.984 → 0.985 |

Winter output falls by about 40 %, summer output hardly changes; Spain's January PV is still too
high (no storage and no other collector loss; Spain's PV was already too high in December 2025
before step 14).

### Dutch PV before 2012 (fix 3)

Dutch PV was 0 until November 2012: `data/pv_regional_targets.csv` began on 31 December 2012
(CBS's provincial tables), and no remaining Dutch row was in operation before, so the held
multiplier had nothing to scale. Eurostat gives 59, 69, 90 and 149 MW at the ends of 2008–2011;
its 2012 value (287 MW) equals CBS's (287.5 MWp), so the series join. `scripts/build_pv_targets.py`
now extends the national total back with Eurostat's values from the official PV table
(`early_national_totals`), times the same sigma (0.3040: CBS total less the model's distributed
PV) and shared by province as CBS's 2012 shares; the distributed row is treated as before (the
model adds it per raw utility MW). The file gains 48 rows (2008–2011, 12 provinces), source
"Eurostat nrg_inf_epcrw total PV x sigma 0.3040 ..., shared by province as CBS 2012"; every other
row is unchanged. Where no real row is in operation yet, the fallback places the target at copies
of the next rows or at the province point (step 4 of `pv_regional_scaling`).

**Before the first official value** (31 December 2008) there is still no target, so Dutch PV is 0
up to November 2008 and rises with the targets from December 2008. Eurostat's file has Dutch PV
back to 1990 (2 MW in 1995, 13 in 2000, 54 in 2007), but the official table keeps Eurostat from
2008 (`EUROSTAT_FIRST_YEAR`), so these are not used.

**Other countries with the same gap.** A country whose official series begins with a value at the
end of a year and that has no utility row in operation before it has 0 PV in the months before
that value (the residual's D(t) before the series is U(t) × D/U of the first month). In the model
(months with ≤ 0.5 MW while the official value is above 5 MW, 1 July rule): Italy January–November
2008 (Eurostat 110 MW at the end of 2007, 483 at the end of 2008), Belgium January–November 2009
(386 MW at the end of 2009; Eurostat has no earlier value), Austria, Czech Republic, Finland,
Greece, Luxembourg, Sweden, Slovakia and Switzerland in the first year of their series (6–40 MW),
France January–June 2008 (64 MW), the UK 2008–2009 (23–27 MW), and Lithuania 2012, Serbia 2014,
Romania 2012–2013, Norway 2017–2018 and Bosnia and Herzegovina 2017 (official 6–68 MW, first farms
later in the year). None is changed in step 15; Eurostat's earlier years would close Italy's,
France's and the UK's (a change of `EUROSTAT_FIRST_YEAR`, which reaches every Eurostat country).

### German wind 1990–1999 (fix 4)

AGEE-Stat's onshore values for the ends of 1990–1999 (Table 4: 55, 106, 174, 326, 618, 1 121,
1 549, 2 089, 2 877, 4 435 MW; checked against the file) are added to
`fetch_official_capacity.AGEE_WIND_DE`, and the full tables are written to a new folder,
`official_capacity/tables/2026-12-19/` (wind 2 809 rows; PV identical to 2026-12-07, which is kept);
`config.OFFICIAL_CAPACITY_FULL_DATE` now pins 2026-12-19, and `data/official_wind_capacity.csv`
gains the ten rows (2 081 rows).

The synthetic history fits the years before the peak to the gap as well
(`SyntheticHistory.pre_peak = "gap"`, `fleet_mastr.history()`): before the peak, a
non-decreasing least-squares fit of G(y) (clipped to 0 and to F(peak)); the builds are its steps
(the first year's level spread over the years before by MaStR's commissioning shape), and the peak
year builds the rest of F(peak). From the peak on nothing changes (non-increasing fit, oldest first).
The peak year is chosen by the fit as before and is now **2009** (3 146 MW; it was 2000 with
2 942 MW): with the gap followed before the peak, 2009's level fits best. 316 rows, 3 146 MW built
from 1989, removed 2010–2019 as before.

Onshore on 31 December, with synthetic / official: 1990–2001 1.000 (to step 14: 1995 0.715, 1999
0.957, 2000 1.068, 2001 1.022), 2002 0.990 (0.987), 2003 1.006, 2005 0.998 (0.995), 2008 1.003,
2009–2018 1.000. Every year from 2000 is within ±2 % (largest 1.0 %, 2002; before 1.3 % and
2000 +7 %). Mean of the year (MW; mean of the two official year ends in brackets): 1995 858 (870),
1997 1 794 (1 819), 1999 3 516 (3 656), 2000 5 162 (5 266); to step 14 0.56, 1.43, 3.22 and 5.27 GW.

### The 85° cut-off and Finnish December PV (docs correction)

The step 14 trials put Finland's December 2025 PV at 0.24 of ENTSO-E and blamed the 85° night
mask. That is only a minor part. Under clear sky (pvlib Ineichen, hourly, the sun at mid-hour as in
the model) the mask removes 17 % of December irradiation in Helsinki, 18 % in Turku, 53 % in
Tampere, 98 % in Vaasa and all of it in Oulu (the sun never rises more than 3° there). The other
parts:

- CERRA's December radiation is low: the mean GHI of December 2025 is 3.5 W/m² in Helsinki, a third
  of clear sky (10.1 W/m²); 2.0 in Tampere, 0.3 in Oulu. Whether CERRA is too low against
  measurements was not checked (no Finnish radiation measurements in the repository).
- The 10 W/m² rule (0 < GHI < 10 set to 0): in December 2025 it removes 13 % of CERRA's
  irradiation in Helsinki, 24 % in Tampere and 80 % in Oulu (275 of Helsinki's 348 hours with sun
  are below 10 W/m²); together with the mask 26 % in Helsinki and 68 % in Tampere.
- ENTSO-E's Finnish solar is probably Fingrid's estimate rather than metered output (most Finnish
  PV is behind the meter), but this could not be confirmed from the repository or without web
  access in step 15.

The cut-off is not changed. (Script: `/tmp/nab015_step15/s15_fi.py`.)

### Trials

Seven full months from a frozen clone (`/tmp/nab015_step15/frozen_trial`: HEAD 33e25c44025e with
the working tree copied over it; recorded commit `33e25c44025e+changes.ddc1b11f23`) into the new
root `uncalibrated-v1.3-step15-test`, by `scripts/run_pipeline.py` with `--threads 2
--n-jobs-pv 1 --nice 12 --mem-cap-gb 94 --min-free-gb 45`, two drivers at once on cyclone2
(1995-01, 2005-01, 2015-01 and 2025-12 in one, 1999-07, 2011-06 and 2015-07 in the other). Every
month ran in one attempt; `--n-jobs-pv 1` does not lower the peak (46.9 GiB, as with 2).

| Month | Run time (min) | Peak (GiB) | Hours | PV (GWh) | of which CSP | Wind (GWh) | PV CF min / median / max | Wind CF min / median / max |
|---|---|---|---|---|---|---|---|---|
| 1995-01 | 32.6 | 46.64 | 744 | 0 | 0 | 389 | – | 0.382 / 0.394 / 0.408 |
| 1999-07 | 32.7 | 46.63 | 744 | 5 | 0 | 693 | – | 0.077 / 0.139 / 0.350 |
| 2005-01 | 32.3 | 46.63 | 744 | 44 | 0 | 10 600 | 0.037 / 0.045 / 0.053 | 0.131 / 0.435 / 0.598 |
| 2011-06 | 32.4 | 45.30 | 720 | 5 582 | 169 | 11 291 | 0.202 / 0.219 / 0.288 | 0.141 / 0.206 / 0.279 |
| 2015-01 | 32.3 | 46.77 | 744 | 4 072 | 199 | 38 766 | 0.011 / 0.062 / 0.177 | 0.181 / 0.377 / 0.620 |
| 2015-07 | 32.4 | 46.80 | 744 | 14 258 | 652 | 22 967 | 0.189 / 0.232 / 0.311 | 0.097 / 0.155 / 0.348 |
| 2025-12 | 31.6 | 46.93 | 744 | 15 380 | 92 | 83 356 | 0.001 / 0.039 / 0.129 | 0.122 / 0.356 / 0.644 |

The same checks as in step 14 (hours, status, farm and row sums against the area series, grid
against the 2025 fleet, capacity against official, capacity factors): no problem except the
2025-12 wind farm sum (97 MW, the farm across SE2/SE3, as in step 14) and Finland's December PV
(capacity factor 0.001, above).

- **Regression, 2025-12 against the step 14 trial.** Wind: identical in every file (country
  series, grid, per-farm series). PV: the country series differ only in the four areas with
  solar-thermal rows (Spain −61.7 GWh, France −0.5, Italy −0.3, DK1 −0.01); the distributed grid is
  identical. In the per-row file, 1 671 of 16 647 rows differ: the 55 solar-thermal rows, and 1 616 others in
  their nominal capacity, multiplier, ID or start but not in capacity × multiplier: grid carrier rows (their nominal capacity is the most they carry in
  any month, which the earlier months now set) and 84 fallback rows whose ID carries their first
  month (Netherlands 75, Spain 9). One real row changes its energy: G100000828077 (Spain, 83 MW,
  undated), whose imputed start (step 11: the first month with room in its community) moves from
  2019-05 to 2008-06, so the default mounting rule makes it fixed-tilt instead of a tracker; its
  December 2025 energy is 12.9 instead of 10.1 GWh (+2.7 GWh, 0.1 % of Spain's PV).
- **2015-01 and 2005-01 against step 14**: wind −3.0 % and −4.4 % (the year's farms no longer from
  January), PV 2015-01 −4.3 % (CSP −121 GWh; the rest is the start rule). 2015-07: wind +0.1 %, PV
  −0.1 %. 1995-01: wind +25 % (Germany 355 → 635 MW; AGEE-Stat interpolated to January, 660 MW,
  0.96); 1999-07 Germany 3 812 MW against 3 786 (1.01).
- **Capacity outside ±15 % of the official value of the month**: 2005-01 wind Portugal 0.80,
  Ukraine 0.60, UK 1.21 (step 14: Portugal 1.45, UK 1.21, Spain 1.20, Italy 1.32, Poland 1.30,
  Austria 1.22, Greece 1.25, Ireland 1.21); 2011-06 wind Cyprus 0 (its first farm, a year-only
  2011 row, starts in July), Estonia 0.65, Hungary 0.72, Poland 0.76, Romania 0.73, Ukraine 0.33, PV
  Denmark 19 (231 MW of GEM rows dated before Danish PV grew, as in step 14) and Ukraine 0.11;
  2015-01 wind Romania 0.80, Ukraine 0.31, PV Netherlands 0.82, Slovenia 1.16, Ukraine 2.27; 2015-07
  wind Finland 1.18, Ukraine 0.37, PV Denmark 1.18, Netherlands 0.82, Poland 0.72, Ukraine 2.29;
  2025-12 as in step 14. With the mid-year start, a June value sits below a linearly interpolated
  official value where most of a year's farms have only a start year, as January sat above it before.
- Dutch PV: 98 MW in June 2011 (0 in step 14), 0 in January 2005 (before the first target).

### Capacity per country and year 1995–2025

Final code, mean of the fleet on the 15th of each month against the mean of the official values at
the end of the year before and of the year (the QA's preferred source per year; years with both),
countries only: wind 793 country-years, 134 outside ±15 % (35 with an official mean of 100 MW or
more); PV 562 country-years, 54 outside (34 of 100 MW or more). (`/tmp/nab015_step15/s15_task6.py`;
table `task6_outside15.csv`.) The cases and their reasons:

| Kind | Country | Years | Ratio (year mean) | Reason |
|---|---|---|---|---|
| Wind | France | 2002–2008 | 0.68–0.85 | Parks dismantled or repowered before OREOL are missing (France, above) |
| Wind | Ukraine | 2006–2022 | 0.23–0.53 | GEM's Ukrainian fleet is far below Eurostat (0.30 in 2020); scaling it to Eurostat is still a decision for Emil (Ukraine, above) |
| Wind | Portugal | 2001, 2005 | 0.83–0.84 | GEM's Portuguese start years later than the official growth (year end 2005 0.81) |
| Wind | Estonia | 2003–2012, 2016–2020 | 0–0.85 | GEM lacks about 50 MW of small Estonian farms (2016–2020 flat at 259 MW against 310) |
| Wind | Hungary | 2002–2010 | 0–0.73 | GEM's Hungarian farms start later than Eurostat's capacity |
| Wind | Moldova | 2014–2024 | 0 | GEM lists no Moldovan farm in operation |
| Wind | Montenegro, Bosnia and Herzegovina, North Macedonia, Cyprus, Kosovo, Serbia | first years of each series; Montenegro 2025 | 0–2.65 | The first one or two farms: their year (and, with the 1 July rule, half of it) decides the ratio; Montenegro 2025: GEM's 2026 edition lacks the newest farm |
| Wind | Norway 2001–2002, Poland 2003–2004, Romania 2009 | | 0.64–1.35 | Under 60 MW official: the timing of one or two farms |
| Wind | Slovakia, Slovenia | 2004–2025 | 0 | 3–5 MW of old turbines not in GEM |
| PV | Netherlands | 2009, 2011–2012, 2014–2021, 2023 | 0.60–3.02 | The preferred source changes: ENTSO-E NGC 2011–2012 (far below Eurostat) and Energy-Charts from 2014 (up to 1.6 × Eurostat and CBS); against Eurostat 0.83–1.09 in every year 2009–2024 |
| PV | Spain | 2015–2021 | 1.18–1.49 | The fleet includes the 2.3 GW of CSP rows, which REE's PV totals do not; without them Spain is on REE's values (the PV rows are scaled to them) |
| PV | Romania | 2012, 2014, 2023–2025 | 0–1.55 | No distributed PV modelled; GEM's utility PV above Energy-Charts in 2023–2025 (step 14); 2012 the first farm |
| PV | Ukraine | 2012–2018 | 1.55–2.86 | GEM's Ukrainian PV (like-for-like TZ scaling, m = 2.10) is above Eurostat; open since step 8 (Ukraine's 2015, not changed) |
| PV | Slovakia | 2025 | 0.56 | Only ENTSO-E A68 (1 336 MW on 1 January 2026); the model holds Eurostat's 2024 distributed PV |
| PV | Croatia 2025, Serbia 2025, Luxembourg 2019 | | 1.15–1.20 | Against Energy-Charts: Croatia is 1.00 of Eurostat's 2024 value, Serbia's Energy-Charts value is likely utility only (step 8); Luxembourg 2019 not investigated |
| PV | Denmark | 2009–2012, 2015–2016 | 1.17–57.9 | 231 MW of GEM rows dated before Danish PV grew (Eurostat 4–17 MW); 2015–2016 against Energy-Charts' flat 600 MW |
| PV | Italy 2008, Belgium 2009 and the other first years | | | Not in the table (no official value for the year before); 0 PV before the first official value where no row is in operation (fix 3, above) |
| PV | Albania, Estonia, Norway, UK, Lithuania, North Macedonia, Poland, Croatia 2012, Serbia 2014 | single years | 0.09–9.4 | Official below 40 MW: the first farms' timing |

## Still open

- Solar: the longitude wrap and the per-forecast de-accumulation are fixed in the code (step 13)
  and reach the data with the full 1.3.0 run, which recomputes solar; a rerun with `--pv-from`
  would keep the old solar. The PV items not fixed are in the step 13 addendum table above.
- Wind: German offshore grid-link dates of 2014–2015 (step 12) and the remaining overestimate in
  northern and central Europe (availability, curtailment and electrical losses are not modelled;
  step 13 adds wakes only). Modelled wake losses stay below published offshore losses (wake
  spacing and wind rose not tuned). Turbine counts of rows without a count now use the typical
  rating of the build-year class (step 13 addendum); farms whose imputed start puts them in a
  class with smaller turbines (Zeewolde) still get too many.

- Step 7b: the blocked register farms and GEM rows listed above (Spain); Montes de Cierzo RP1
  (reviewed in step 8, left: Navarra is on REE's total);
  the three Castilla y León farms of 2025 not in the turbine shapefile (Valdehierro, Monte
  Becerril, Miravete, 64 MW); a source for Lower Austria's commissioning dates.
- The licences marked unclear above.
- TZ removal, like for like: the timing where few farms remain, the distributed MWac-eq that fell
  where raw MW rose, and the distributed-PV gaps (Poland, Belgium, ...) are addressed by step 5b
  ([Distributed PV](#distributed-pv)). Still open: Ukraine after 2021 (no official value);
  Romania (no
  complete open series with prosumers); Kosovo and Moldova (official PV but no utility PV to carry
  it).
- Step 5b: the uncertain ratings of Bulgaria, France and Poland; the held D after 2024
  in the Eurostat countries without a national 2025 figure (step 7 added nine; still held: Sweden,
  whose PxWeb host failed certificate verification, Croatia, Cyprus, Serbia, Slovakia, Albania);
  (Serbia's flooring is gone in step 8: its utility now follows the official shape with the share in
  operation in 2024); Denmark floored 2008–2011 (GEM rows dated before Danish PV grew).
- Step 8: Serbia's 2025 PV against Energy-Charts (1.27; Energy-Charts likely utility only, its
  rooftop flag is an assumption); France's PV step at Eurostat's basis change (2016 6 162 → 2017
  7 656 MWac, +24 %: the DC label of 2008–2016 may be wrong); Austria's 2025 from Energy-Charts (7 %
  below Eurostat in 2024, so likely low); Greece's 2014 fall at the change to Energy-Charts (−5.8 %,
  documented, not changed); a missing correction or exclusion list still only warns (the additions
  file is now an error).
- France: the pre-OREOL history of repowered and dismantled parks (proposed fix above).
- Spain: the 850 MW of Electra wind farms missing from GEM (354 MW could be placed from the CyL
  shapefile), and a Castilla y León regional replacement (+843 MW at the end of 2025).
- (Decided 6 December 2026: the official totals may be published; AGEE-Stat is CC BY 4.0; ANRE is
  used with citation. Done in step 5c: ENTSO-E A68 per bidding zone, 2015–2026. Step 6c: REE kept
  and redistributed with attribution; Terna used internally, not republished; ENTSO-E NGC not
  redistributed.)
- Terna: permission to redistribute requested; if granted, set its rows to `Redistributable` = yes
  (`fetch_official_capacity.NOT_REDISTRIBUTABLE`) and update the README. ENTSO-E NGC: its rows could
  be published only with ENTSO-E's written permission (Emil to decide whether to ask).
- The repository on GitHub: the full official tables (with the rows marked "no") and the Italian
  tables in this document reproduce Terna's figures; the decision covers the Zenodo release only.
- ENTSO-E's list of data available for free reuse: whether 14.1.A (A68) is on it (the list was not
  reachable on 6 December 2026). Until then the A68 rows rest on clause 5 of the 2018 terms.
- The zones outside ±15 % in the zone QA (`fleet_totals_qa_zones_2026-12-06/zone_totals_qa.md`):
  wind short in SI, CZ, LT, RS, MK, IT, BE, ME, LV, AT, HR, BA, PL (the GEM fleet's known gaps;
  after step 7 only BA, ME and SI);
  DK1/DK2 and SE1–SE3 above A68, whose Danish and Swedish values are below the national statistics
  (5.6 against 7.5 GW; 14.3 against 18.1 GW); Dutch offshore 1.44 against both A68 and CBS.
- ENTSO-E A68 for the Italian zones (none published; only Italy as a whole), Switzerland and Moldova
  (no wind or solar), and Sweden before 2026.
- Whether to scale MW to official totals where the farm list stays short: done for Italy in step 6
  and for 16 more countries in step 7 (`wind_regional_scaling.py`, CERFRES estimate rows).
- Step 7: the Netherlands' offshore in 2020 (GEM dates Borssele I & II 2021, Eurostat counts them at
  the end of 2020; offshore is not scaled); Ukraine (decision); Montenegro's and Bosnia's 2025 wind
  against Energy-Charts / A68 (national figures lower); Estonia 2015/2020 (below 100 MW); the open
  regional registers (Castilla y León, Navarra, Lower Austria) that could replace estimate rows by
  real farms; Luxembourg's PV (official 746 MW, no utility row to carry it); Cyprus and Croatia
  2025 PV; Slovakia's A68 PV above Eurostat; Ukraine's PV 2015 (2.83 of Eurostat, GEM's dates with the
  step-4c multiplier); per-year AC/DC only for Italy (Eurostat documents no per-country history).
- Italy (step 6): GSE's terms are not open (check only); the estimate rows sit at GEM's farms, so
  their timing within a region and their places are estimates; utility PV before 2014 is held at
  Energy-Charts' first ratio; the imputed start years of undated farms are assumptions
  ([Italy](#italy-terna-and-gse-step-6)). (Step 7: the Eurostat fallback now reads Italy's PV
  per year in its own basis.)
- (Done in step 5b: Sweden's as-built distributed PV now follows Eurostat's yearly totals, and
  Norway's rooftop PV is modelled from Eurostat.)
- Sweden: SE1/SE3/SE4 zone differences of 8–14 % in 2025 along the simplified zone polygons.
- (Done in step 8: Denmark's DK1/DK2 come from the zone polygons; Anholt is in DK1. The register
  additions file is no longer git-ignored, `!data/wind_fleet_additions.csv`; no other data file the
  pipeline reads is ignored.) (Done in step 14: the ENS turbines of "265 - Roskilde" placed in the
  North Sea, and three other isolated turbines far from their municipality, are moved to their
  municipality's median by `fleet_ens.fix_coordinates`; Roskilde's are now in DK2.) Bornholm lies
  outside the simplified DK2 polygon: its rows get a warning and the nearest zone, DK2 (correct).
- Step 14: GEM rows left on placeholder points (Poland, Gniew, Wielowieś and Dolice, 136 MW; Czech
  Republic, three farms, 42 MW; Ukraine, four farms, 156 MW; Italy, Lucus Power and Parco La Rocca,
  30 MW; Romania, Ventus Nord-2, 69 MW, and Gebelesis Erg, 70 MW): their sites are not known. The
  rows moved in step 14 sit at their admin unit's median, not at their own site.
- Step 14: the CSP model has no thermal storage and no collector losses (too high in winter, too
  low after sunset in summer); per-plant storage hours (most Spanish plants have them) would let it
  shift output into the evening. The tracker latitude (47 N) and the rooftop tilt (35°) are
  assumptions; a register of mounting types (Hungary, Ukraine, France) would settle the first.
- Step 14 trials: northern December PV is too low (Finland 0.24 of ENTSO-E in December 2025,
  Estonia 0.46; the 85° cut-off is a minor part, step 15); Moldova has no wind (GEM lists no
  Moldovan farm in operation); GEM's February 2026 edition lacks the newest farms of Bosnia and
  Herzegovina and Montenegro (0.76 and 0.69 of Energy-Charts in December 2025); in the internal
  farm series a farm across SE2/SE3 carries the zone of its largest row. (Dutch PV before 2012 and
  German wind in the 1990s: fixed in step 15.)
- Step 15: PV is 0 before the first official value where no utility row is in operation (Italy
  January–November 2008, Belgium January–November 2009, Dutch PV before December 2008 and smaller
  cases; Eurostat's years before 2008 would close most of them); the CSP model still has no storage
  and is too high in winter (Spain January 2015 1.23 of ENTSO-E); the CSP rows count in the Spanish
  PV fleet that the totals QA compares with REE's PV-only values (1.18–1.49 in 2015–2021); the
  capacity cases outside ±15 % in "Capacity per country and year 1995–2025".
- UK: the onshore schemes below REPD's threshold (about 1 GW against ET 6.1).
- Romania: GEM coordinates that a correction cannot fix, and the undated rows (Cudalbi and Nicolae
  Bălcescu are in ANRE's 2013 list). (ANRE's lists are now used with citation: step 5c.) (The TransitionZero PV rows are now dropped and
  Romania's remaining PV rows scaled like for like, m = 2.890: the 2025 utility capacity is kept,
  and no official total is used.)
