# Official installed wind and PV capacity (CERFRES)

Two tables of official installed capacity, published with CERFRES from release 1.3.0 (without the
rows of sources that may not be redistributed: see "Rows withheld from the published tables"):

- `official_wind_capacity.csv`: wind, onshore and offshore;
- `official_pv_capacity.csv`: solar photovoltaics.

They hold published aggregate figures (national statistics, TSO and statistical-office totals),
per country, bidding zone and year. They contain no per-farm or per-turbine data. They are built by
`scripts/fetch_official_capacity.py` from dated snapshots of the sources (each with a MANIFEST of
URL, retrieval time, checksum and licence), and are not edited by hand except for the end-2025
national figures listed in `NATIONAL_WIND` (wind) and `NATIONAL_PV` (PV) in that script (MAVIR's
and SEAI's figures, which may not be redistributed, are read from a small inputs file outside git:
below); each hand-entered figure was checked against the downloaded file named in its row.

## Rows withheld from the published tables

**Some rows that CERFRES uses as targets or in its checks are withheld from the published tables
and from the git repository, because their sources' terms do not allow redistribution.** There
are two tables per kind (step 9, 7 December 2026):

- the **full tables**, every row: `official_wind_capacity_full.csv` and
  `official_pv_capacity_full.csv`, written outside git to a new dated folder
  `<config.OFFICIAL_CAPACITY_FULL_DIR>/<YYYY-MM-DD>/` (default
  `/Data/gfi/vindenergi/nab015/fleet_registers/official_capacity/tables/`; the environment variable
  `CERFRES_OFFICIAL_FULL_DIR` overrides it, `config.OFFICIAL_CAPACITY_FULL_DATE` pins a date, else
  the latest dated folder is used). `.gitignore` ignores `*_full.csv`.
- the **filtered tables** in this folder, only the rows with `Redistributable` = yes: the files in
  git and in the release (`scripts/build_release_archives.py` copies them; its leak check fails on
  any value of a withheld row).

The pipeline, the scaling, the distributed-PV residual and the QA read the full tables through
`official_tables.py` when they are available. Without them they fall back to the filtered tables,
also when `config.OFFICIAL_CAPACITY_FULL_DATE` pins a date (since 1.3.1; 1.3.0 stops instead),
with a loud warning (`FilteredTablesWarning`) that names the countries whose targets change
(Italy, Hungary, Ireland) and those whose QA changes; the two are never mixed. Rebuild the full
tables on a fresh clone, from the snapshots on the drive and the inputs file
`<OFFICIAL_CAPACITY_FULL_DIR>/inputs/national_pv_withheld.csv` (MAVIR's and SEAI's figures;
`config.OFFICIAL_WITHHELD_INPUTS_CSV`):

    python scripts/fetch_official_capacity.py --no-fetch --date 2026-12-05

(add `--tables-date YYYY-MM-DD` if today's folder already exists; an existing folder is never
overwritten). `scripts/check_withheld.py` scans every file git would commit for the values of the
current full tables and fails on any (usable as a pre-commit hook).

The withheld rows are:

| Source | Rows withheld | Terms | Used by CERFRES for | Where to get the values |
|---|---|---|---|---|
| Terna (Terna S.p.A., Italy's TSO) | Italy's wind and PV, national (Area `IT`) and per region (`IT-21` … `IT-88`), 31 December, 2009–2025 (wind 218, PV 235 rows) | Terna's legal notes (https://www.terna.it/it/note-legali) allow reproduction only for personal, non-commercial use. Terna, personal/non-commercial terms; used as a target, not redistributed; permission requested. | Italy's wind targets per region, the all-PV series of Italy's distributed PV, and the QA | Terna, "Dati statistici sull'energia elettrica in Italia", chapter "Impianti di generazione", Tabella 21 (national, kW) and Tabella 22 (per region, MW), gross capacity ("potenza efficiente lorda") at 31 December: https://www.terna.it/it/sistema-elettrico/statistiche/pubblicazioni-statistiche and Terna's data portal https://dati.terna.it/generazione/dati-statistici. The PDF of each edition is listed in `scripts/fetch_it_registers.py` (`TERNA_FILES`). |
| ENTSO-E NGC (ENTSO-E Power Statistics, Net Generating Capacity) | Wind and PV per country, 2010–2025 (wind 510, PV 445 rows) | No licence on the files; ENTSO-E's website terms (https://www.entsoe.eu/about/legal-and-regulatory/disclaimer) allow download for personal, non-commercial use only and need ENTSO-E's written permission for distribution. | The QA only | https://www.entsoe.eu/data/power-stats/ (yearly files and the 2010–2015 and 2015–2018 archives). |
| MAVIR (Hungary's TSO) | Hungary's PV at the end of 2025 (1 row) | MAVIR's legal notice (https://www.mavir.hu/web/mavir/jogi-nyilatkozat): content other than news may not be reproduced or distributed without MAVIR's permission. Used as a target, not redistributed. | Hungary's 2025 distributed-PV residual, and the QA | MAVIR, "PV statisztika" (edition of 1 March 2026), https://www.mavir.hu (Adatok, PV statistics), the installed PV total at the end of 2025 (HMKE below 50 kW, industrial and other plants). |
| SEAI (Sustainable Energy Authority of Ireland) | Ireland's PV at the end of 2025 (1 row) | SEAI's legal notice (https://www.seai.ie/legal-and-privacy): reproducing site content elsewhere needs SEAI's prior written permission. Used as a target, not redistributed. | Ireland's 2025 distributed-PV residual, and the QA | SEAI, "Energy in Ireland 2026", part 3, Table 3.14, installed solar PV capacity (AC) at the end of 2025 (rooftop and grid-scale). |

In the published copies, Italy's official values are therefore Eurostat's (national wind 2000–2024,
PV 2008–2024), Energy-Charts' and ENTSO-E A68's (the last two: plants of 1 MW and more); Hungary's
and Ireland's end-2025 PV is absent from the published copies (their earlier years are Eurostat's).
The attribution list below names Terna, ENTSO-E NGC, MAVIR and SEAI too, because CERFRES uses them
(through the full tables). CERFRES's gridded and per-country outputs are derived from the fleet and
contain no table of these values; where the fleet is scaled to a withheld total (Italy's wind per
region, the distributed PV of Italy, Hungary and Ireland), the fleet's total equals it by
construction.

## Columns

| Column | Meaning |
|---|---|
| Country | Country, as named in the Global Energy Monitor trackers (e.g. "Czech Republic", "United Kingdom"). |
| Area | The area the value covers: a country code (`DE`, `UK`, ...; `GR` for Greece), or a bidding zone (`NO1`–`NO5`, `SE1`–`SE4`, `DK1`, `DK2`, `DE-LU`, `DE-AT-LU`, `IT-North`, `IT-Centre-North`, `IT-Centre-South`, `IT-South`, `IT-Sicily`, `IT-Sardinia`, `IT-Calabria`, `GB` (Great Britain, without Northern Ireland), `IE-SEM` (Ireland and Northern Ireland), `UA-IPS`, `UA-BEI`), or a region (ISO 3166-2: Italy's regions `IT-21` … `IT-88`, from Terna; Spain's autonomous communities `ES-AN` … `ES-RI`, wind, from REE REData). Where a bidding zone equals a country, the country code is used. A regional or zonal row never changes the national value: the national value is the row with the country code. |
| Year | The year the source labels the value with. |
| As of | The day the value refers to (YYYY-MM-DD): see below. |
| Onshore (MW), Offshore (MW) | Wind only, where the source splits them; empty otherwise. |
| Total (MW) | The total. Where the source gives only onshore and offshore, CERFRES computed it as their sum, and the Note says "computed by CERFRES"; where the source gives it, the Note says "Total given by the source" if a split is also given. |
| Source | The publisher (e.g. "Energy-Charts", "ENTSO-E NGC", "ENTSO-E Transparency, A68", "Eurostat nrg_inf_epcrw", "DESNZ"). |
| URL | Where the value was taken from (an API query, a file or a page). For the ENTSO-E API the URL lists the query parameters; the API also needs a personal token, which is not part of the URL. |
| Retrieved | The retrieval date (YYYY-MM-DD). |
| Licence | The source's licence or terms as recorded (see the attribution list). |
| AC/DC | PV only: "AC" or "DC" where the row's basis is known (Eurostat's per-year basis, Energy-Charts' series, DESNZ, REE, Terna, SEAI), empty where it is not stated. Wind rows leave it empty. Read by `pv_distributed` where a country's series mixes bases (`per_year_basis`, Italy). |
| Redistributable | "yes" or "no": whether the source's terms allow the row to be redistributed. Rows marked "no" (Terna, ENTSO-E NGC, MAVIR, SEAI) are in the full tables outside git only; the tables in this folder and in the release hold "yes" only (see "Rows withheld from the published tables"). |
| Note | How the value was read: table or series, reference date, AC/DC basis for PV, whether rooftop PV is included, and any computation. A Note starting with "not used in QA" marks a value kept for completeness but not used (e.g. a zero that stands for missing data, or Ireland's transmission-connected wind only). |

Units: MW (megawatt) of installed capacity, as published. Values from Energy-Charts are published
in GW and converted to MW.

## The "As of" convention

- **Year-end values** (Energy-Charts, Eurostat, national statistics, ENTSO-E's 2010–2018 archives):
  As of = 31 December of Year.
- **Values as of 1 January**: ENTSO-E Net Generating Capacity yearly CSVs (2019–2025), and ENTSO-E
  Transparency Platform A68 (installed capacity per production type, Transparency Regulation
  543/2013 art. 14.1.a). ENTSO-E defines A68 as the net capacity "effectively installed on January
  1st" of the year, published a week before the year starts; As of = 1 January of Year. Such a value
  is compared with the fleet on 31 December of the year before: "ENTSO-E Transparency, A68, Year 2026,
  As of 2026-01-01" describes the fleet at the end of 2025.
- **Single figures**: As of = the day the publisher states (e.g. Transelectrica, gross capacity on
  1 January 2026; NVE's plant list, taken as end-2025).

## AC and DC (PV)

PV capacity is published either as inverter (AC) capacity or as module (DC, MWp) capacity. The
Note gives the basis where it is known:

- Energy-Charts: the series name, "Solar AC" or "Solar DC" (Germany gives both).
- Eurostat nrg_inf_epcrw: per year, "basis AC", "basis DC" or "basis not stated", from whether
  Eurostat's total equals its AC or DC part.
- DESNZ (UK) and Switzerland (Energy-Charts): DC (MWp).
- REE (Spain): AC.
- Terna (Italy): DC. Terna's gross PV capacity is GSE's nominal (module) capacity; Eurostat's
  Italian total equals it up to 2020 (DC) and is AC from 2021.
- ENTSO-E (NGC and A68): net capacity, basis not stated.
- The end-2025 national PV figures (`NATIONAL_PV`): SEAI (Ireland) AC; the others (ILR, RKE, DERK,
  Montenegro's ministry, MAVIR, ENS, Energiavirasto, SSB, DGEG) do not state the basis.

Eurostat documents only a general rule for its AC/DC split (the total is the basis reported, the
smaller of the two where both are; the split exists from about the 2022 data year), not a per-country
history. Where a country's Eurostat total switched basis (Italy: equal to Terna's DC values
2016–2020, AC from 2021), the AC/DC column shows it per year.

The basis CERFRES assumes per country for its distributed-PV model (`config.PV_DISTRIBUTED_SERIES`):
DC (MWp) for Austria, Bulgaria (uncertain), Finland, Italy, Switzerland and the United Kingdom; AC for
every other country modelled with an official series (France and Poland uncertain). The model
converts DC to AC at a DC/AC ratio of 1.25. For Italy each value is read in its own basis (the
AC/DC column, `per_year_basis`), so Eurostat's AC years are converted to MWp before Terna's DC
series takes over.

Whether a PV value includes rooftop PV: Energy-Charts states it for Germany; Eurostat includes all
installations; DESNZ includes all sizes; REE's series includes self-consumption; ENTSO-E's A68 is
defined for units of 1 MW and more (what each TSO includes below that is not documented). Italy's
PV in Energy-Charts and in ENTSO-E (NGC 2019–2025 and A68) follows plants of 1 MW and more; those
rows say "rooftop PV not included", and Terna's rows (all plants) are the national value. The Note
says "includes rooftop PV: yes", "assumed" or "not stated".

## How CERFRES uses the tables

1. **Scaling targets.** The wind farm list (GEM, national registers) is scaled to these totals in
   the countries of `config.WIND_REGIONAL_SCALING` (Italy per region, Spain per autonomous
   community from REE REData, and, as one region each, Austria, Belgium, Bulgaria, Croatia, the
   Czech Republic, Finland, Ireland, Latvia, Lithuania, Luxembourg, the Netherlands, North
   Macedonia, Poland, Serbia and Switzerland: the national figure for 2025 where one exists (for
   North Macedonia RKE's, 146 MW, against Energy-Charts' 120), then
   Eurostat, then Energy-Charts; see below). Elsewhere it is not scaled. Where GEM's TransitionZero PV rows are dropped for licensing, the remaining rows are
   scaled (`pv_regional_scaling`); in several countries the timing of that scaling follows the
   official PV total (docs/fleet_sources.md, "PV: TransitionZero rows removed"). The synthetic German
   wind history before 2019 is fitted to Energy-Charts (2002–2018) and AGEE-Stat (1990–2001; the
   years before 2000 from CERFRES 1.3.0's step 15).
   Italy's wind is scaled per region to Terna's regional totals (`wind_regional_scaling`, Terna
   and, for 2000–2008, Eurostat): the missing onshore capacity is added as rows marked
   "CERFRES estimate" at existing farm locations. Italy's utility PV is scaled to Energy-Charts'
   series (plants of 1 MW and more).
2. **Distributed (rooftop) PV residual.** For the countries in `config.PV_DISTRIBUTED_SERIES`,
   distributed PV per month = max(0, official total − modelled utility PV), from the sources listed
   for that country only (Energy-Charts, Eurostat, REE, DESNZ, Terna, and the end-2025 national
   figures of Bosnia and Herzegovina, Denmark, Finland, Hungary, Ireland, Montenegro, North
   Macedonia, Norway and Portugal, so that 2025 is no longer held at Eurostat's 2024).
3. **QA.** `scripts/fleet_totals_qa.py` compares the fleet in operation with every value per
   country and zone (the preferred value: national first, then Energy-Charts, ENTSO-E NGC, Eurostat,
   and ENTSO-E A68 last); `scripts/zone_totals_qa.py` compares each bidding zone with ENTSO-E A68.

ENTSO-E A68 rows are used only in the QA: they rank last, so they never replace a value of another
source, and no scaling or residual uses them.

**Energy-Charts runs ahead of the year end in some countries.** Its yearly wind values for Belgium
(offshore: Nobelwind in 2017, Rentel in 2018), the Netherlands (Gemini, Borssele) and Finland (2015:
1 080 MW against Eurostat's 1 005 and the Finnish association's 1 001) include farms commissioned
in the following year. CERFRES's wind targets therefore take Eurostat before Energy-Charts for 2000–2024. The QA
keeps its general order (Energy-Charts before Eurostat), so its 2015 and 2020 ratios in these
countries are measured against the earlier-running Energy-Charts values; the per-country step-7
summary in the QA folder gives both.

**Values marked "not used in QA"** besides missing-data zeros and Ireland's transmission-only
wind: Litgrid's Lithuanian wind 2015–2023 (each equals Eurostat's value for the end of the year
before: the sheets lag one year), Bulgaria's wind 2014 (Energy-Charts) and 2015 (A68), both below
the years around them.

## Attribution per source

Cite the source named in each row's Source column, with its URL and retrieval date. In particular:

| Source (Source column) | Attribution / licence |
|---|---|
| Energy-Charts | Fraunhofer ISE, Energy-Charts (https://www.energy-charts.info), CC BY 4.0. |
| ENTSO-E NGC | ENTSO-E Power Statistics, Net Generating Capacity (https://www.entsoe.eu/data/power-stats/). No licence stated for the files; ENTSO-E's website terms (Disclaimer) allow download for personal, non-commercial use only and need ENTSO-E's written permission for distribution. **Not redistributed**: withheld from the published tables, used in the QA only. |
| ENTSO-E Transparency, A68 | Source: ENTSO-E Transparency Platform (https://transparency.entsoe.eu/), installed capacity per production type (14.1.A). Reused under the Transparency Platform Terms and Conditions (2018), clause 5: in good faith, with the ENTSO-E Transparency Platform named as the source, without implying endorsement, respecting the copyright of the primary data owners (TSOs; owners of production units and DSOs). Whether 14.1.A is on ENTSO-E's list of data free for reuse was not confirmed. |
| Eurostat nrg_inf_epcrw | Eurostat, "Electricity production capacities for renewables and wastes" (nrg_inf_epcrw), CC BY 4.0 (Eurostat copyright notice). |
| AGEE-Stat (UBA) | Umweltbundesamt (UBA), AGEE-Stat, CC BY 4.0. "Zeitreihen zur Entwicklung der erneuerbaren Energien in Deutschland", Table 4. |
| DESNZ | Department for Energy Security and Net Zero, Energy Trends ET 6.1; Open Government Licence v3.0. |
| REE REData | "Red Eléctrica (REE), REData, https://apidatos.ree.es/es/datos/generacion/potencia-instalada-generacion, updated 2026-12-01" (potencia instalada, Solar fotovoltaica, national, including self-consumption). Published unaltered with REE named as the source and the date of REE's last update, as REE's terms of use allow for academic publications (Aviso legal, section 5, https://www.ree.es/es/aviso-legal; not an open licence). Decided by the CERFRES authors on 6 December 2026. |
| Energimyndigheten | Swedish Energy Agency, statistics database, tables EN0105_2 and EN0105_5. No licence stated in the API. |
| NVE | Norwegian Water Resources and Energy Directorate (NVE), wind power plants in operation; NLOD. |
| ENS | Danish Energy Agency (Energistyrelsen), Energistatistik 2025, sheet Vindkapacitet (national statistics, not the turbine register). No licence stated. |
| Terna | Terna S.p.A., "Dati statistici sull'energia elettrica in Italia" (yearly statistics; chapter on plants, Tabella 21 national and Tabella 22 per region), gross capacity (potenza efficiente lorda), 31 December; the edition and PDF page are in each Note. Terna, personal/non-commercial terms; used as a target, not redistributed; permission requested (Terna's legal notes, https://www.terna.it/it/note-legali: reproduction for personal, non-commercial use with the source cited; other uses need Terna's prior consent). **Withheld from the published tables** (decided by the CERFRES authors on 6 December 2026). |
| Litgrid | Litgrid, installed capacity since 2015. Redistributable as aggregated statistics. |
| SDES | SDES, Tableau de bord éolien, Q4 2025; Licence Ouverte / Etalab 2.0. |
| Transelectrica | Transelectrica, Q4 2025 reporting package. No licence stated. |
| REE REData (wind) | Spain's wind per autonomous community and national, 2015–2025 (REData, potencia instalada, Eólica, by community), attributed as REE REData above with the URL and update date in each row. Same REE terms of use (step 7; listed for the authors' decision). |
| ILR | Institut Luxembourgeois de Régulation, "Chiffres clés électricité 2025", CC BY 4.0 (wind: one figure; PV: Fig. 12, 746.35 MW, all grid connections). |
| RKE | Energy Regulatory Commission of North Macedonia (Регулаторна комисија за енергетика), annual report 2025, Table 2.3 and section 2.5.1: PV plants 962.6 MW + prosumers 33 MW; wind 146 MW (5 plants). Free use with full citation of the source. |
| DERK | State Electricity Regulatory Commission of Bosnia and Herzegovina, annual report 2025, Annex D: 305.59 MW on the transmission grid + 608.80 MW of small plants on the distribution grid. Users must cite the source; the website says "all rights reserved"; reproduced as a single cited figure. |
| Ministry of Energy and Mining (ME) | Montenegro's Ministry of Energy and Mining, report on the 2025 energy balance, p. 4: about 110 MW of solar (about 80 MW prosumers, 30 MW commercial plants; rounded by the source). No licence stated. |
| Energiavirasto | Finnish Energy Authority, National Report 2025, Table 2: "over 1 600 MW" of grid-connected solar (rounded by the source). No licence stated. |
| SSB | Statistics Norway: wind, one figure; PV, table 10431, solar installed capacity at the end of 2025 (918 MW). CC BY 4.0. |
| DGEG (PV) | Direção-Geral de Energia e Geologia, Estatísticas rápidas das renováveis no. 253 (December 2025, provisional): all PV including self-consumption (UPAC), 6 816 MW. No licence stated (the website: all rights reserved); reproduced as a single cited figure, as DGEG's wind figure. |
| ENS (PV) | Energistyrelsen, "Solcelleudbygningen i Danmark pr. 4. kvartal 2025": 5 046 MW of grid-connected PV (aggregate statistics; ENS allows reference with the source credited). |
| MAVIR | See "Rows withheld". **Not redistributed.** |
| SEAI | See "Rows withheld". **Not redistributed.** |
| REE | One figure: Spain's wind at the end of 2025, "Red Eléctrica (REE), Informe de energías renovables 2025, potencia instalada viento, https://www.sistemaelectrico-ree.es/es/informe-de-energias-renovables/viento/potencia-instalada-viento" (provisional; the page gives no update date). REE's terms of use, as for REE REData above. |
| BNetzA; Deutsche WindGuard, CBS, CSP, DGEG, ELETAEN, EirGrid, ESO, HOPS, IG Windkraft / WindEurope, ILR, Ministry of Climate (PL), Renewables Finland, SSB, Statistics Estonia, VREG/CWaPE/Brugel; Belgian Offshore Platform | One published end-2025 national figure each, with the URL in the row. No licence stated by the publisher; reproduced as a single cited figure. |

The rows of sources that state no licence are single published aggregate figures; the decision
to publish the tables with attribution was taken by the CERFRES authors on 6 December 2026. No
per-farm data of any register (e.g. the Danish turbine register) are included.
