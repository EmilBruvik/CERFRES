# Benchmark against PECD 4.2, EMHIRES and Renewables.ninja (steps 16–18)

`scripts/benchmark_datasets.py` compares CERFRES 1.3.0 (two rows: uncorrected, and calibrated with the test year excluded) with PECD 4.2, EMHIRES and Renewables.ninja against ENTSO-E's observed generation. It covers onshore wind, offshore wind and solar PV, per country and averaged over countries. It replaces the comparison in `notebooks/comparison.ipynb` (the paper's Tables `tab:wind_comparison` and `tab:pv_comparison`). `scripts/fetch_pecd.py` downloads the PECD 4.2 input.

The rules were fixed before any score was looked at, from the observations and the official statistics alone. Nothing was chosen by which dataset scores best. Every run writes its full rules to `RULES.md` in the output folder, together with the excluded countries, the lag check and the adjustment statement.

## Downloading PECD 4.2

```
/tmp/nab015_pecd/venv/bin/python -I scripts/fetch_pecd.py --years 2015 2020
```

- **Source:** Copernicus Climate Data Store, `sis-energy-pecd`, PECD 4.2, CC BY 4.0, DOI 10.24381/cds.f323c5ec. The download needs `cdsapi` and a CDS key in `~/.cdsapirc`, with the licence accepted.
- **Location:** files go into a new dated folder, `/Data/gfi/vindenergi/nab015/PECD4.2/<date>/`.
- **Contents:**
  - onshore wind (technology 30, `resource_grade_b`, PEON zones);
  - offshore wind (technology 20, PEOF zones);
  - PV types 60–63 (NUTS 0);
  - the region masks, downloaded once.
- **Metadata:** each zip has a `.json` sidecar (request, date, licence, citation, sha256). The folder also gets `catalogue.json` and `README.txt`.
- **Re-runs:** a file already in any dated folder, with a matching checksum, is skipped. Nothing is overwritten.
- **Options:** `--dry-run` shows the requests, `--only won wof pv masks` limits them.

## What the benchmark does

- **Observations:** ENTSO-E Actual Generation per Production Type (16.1.B&C), country areas.
  - 15-min and 30-min values are averaged to hours.
  - The capacity factor is observed power divided by the official installed capacity, interpolated linearly between the year ends.
  - Official capacity (step 17): Eurostat's electricity capacity (`nrg_inf_epcrw`) first, wherever it has the year end; otherwise the source CERFRES prefers (step 16 rule). The same order holds for PV, onshore and offshore wind. This applies to the benchmark only, not to the model's fleet. `official_capacity_sources.csv` lists the source of every year end and every place where Eurostat and the best other source differ by more than 15 %. `--capacity-step16` gives the old order, only to show the change.
  - Great Britain is ENTSO-E's "United Kingdom" area. Its wind uses the GB series. Its PV uses the UK series (no GB series exists; Northern Ireland is about 1–2 % of UK PV).
- **CERFRES:** per-farm series of the run. Power is divided by the modelled capacity in operation that month. Onshore and offshore are taken separately. Solar thermal (CSP) is left out. Northern Ireland is left out of GB wind.
  - Wind carries the fixed 10 % other losses (`wind_losses.WIND_OTHER_LOSSES`, step 17). A root written by `scripts/apply_wind_losses.py` already has them. A run root without them (the run's own root) gets x 0.90 on reading. The file attributes decide, so the loss is never applied twice.
  - **CERFRES (uncorrected):** the series as they are (with the loss), no factor.
  - **CERFRES (calibrated, test year excluded):** one factor per country, technology (onshore, offshore, PV) and calendar month: sum of observed over sum of modelled capacity factor, taken over the same month of every other year with usable observations (2015–2025 without the test year), over the hours valid in both, with the same usability rule. The factor is applied to the test year. There is no cap, no smoothing and no choice by score. The training years per country are in `calibration_factors.csv` and `RULES.md`. The run stops with a message if a training month is missing (`--training-years` with other years is allowed only with `--preliminary`). `--calibration-root` reads the training years from another root. The observations include curtailment, so the calibrated row also absorbs average curtailment.
- **PV basis:** all PV capacity factors are per DC capacity.
  - PECD states DC (PUG Sect. 2.9.2.3).
  - EMHIRES and Ninja are taken as DC.
  - Official DC capacity (step 18), per country and year end, in this order (`official_pv_dc_basis`):
    1. a value whose source states DC; among several, Eurostat, then the national source, then Energy-Charts;
    2. Eurostat's AC value times the country's own DC/AC ratio, from the nearest year (the later on a tie) with official AC and DC for the same fleet: same year end, both with rooftop PV, the same source first; the ratio must lie in 1.0–1.6 (`PV_RATIO_RANGE`), and rejected pairs go to `official_pv_ratios_rejected.csv`;
    3. Eurostat's AC value times 1.25 (CERFRES's DC/AC ratio, `PV_DEFAULT_RATIO`);
    4. the other sources, in the source order of step 17, with the same treatment (DC as it is, AC times the country ratio, else times 1.25).
  - A value without a stated basis is read in the country's CERFRES rating (`config.PV_DISTRIBUTED_SERIES`; DC where none).
  - Energy-Charts' "Solar AC" is a series name, not a stated basis (Austria's values match Eurostat's DC; `scripts/fetch_official_capacity.pv_basis`). It counts as AC only where its Note also gives "Solar DC" (Germany, 2002–2025), and then the DC value is a rule-1 row of its own.
  - Jumps from a change of basis: where the two year ends of a year come from different bases (stated DC against AC converted at 1.25) without a country ratio, the year's PV observation is not used (usability reason "PV capacity basis changes …"). With a country ratio both ends are on the same footing. Every change of source or basis is in `official_pv_basis_switches.csv`, with the growth of the used values against the growth of one source over both ends.
  - Country ratios found (official table of 19 December 2026): Germany, Energy-Charts DC/AC, 1.040 (2002) to 1.095 (2025); Italy, Terna DC / Eurostat AC, 1.014–1.044 (2021–2024). No pair was rejected. DC capacity against step 17 (all AC × 1.25): Germany 2020 +1.6 %, 2022–2024 −11 to −12 %, 2025 +9.5 %; Italy 2021–2024 −16.5 to −18.9 %; every other country unchanged. The observed capacity factor of 2023 rises by 13.0 % in Germany and 21.7 % in Italy (2015: Germany +0.1 %). `official_pv_basis_effect.csv` gives it per country for the benchmark year.
  - `--pv-rule step17` gives the step 17 rule (AC × 1.25 everywhere), only to show the change.
  - Wind is not affected.
- **Capacities that may not be redistributed:** a wind capacity from Terna, ENTSO-E NGC, MAVIR or SEAI is replaced by Eurostat's total where Eurostat has no onshore/offshore split and the country has no offshore wind (`replace_restricted`). Of the year ends 2014 to 2025, this changes only Bulgaria's onshore capacity at the end of 2014 (−0.3 %). Without it, the published scores would give the restricted value back.
- **PECD wind:** given per zone only.
  - A country's value is the mean over its zones, weighted by CERFRES capacity per zone.
  - Farms are assigned to zones with the PECD region masks.
  - The weights should come from December 2020, PECD's fleet year. Until the final run has reached 2020, a proxy month is used (`--zone-weights-file`).
  - UKNI is left out of GB, as in ENTSO-E.
- **PECD PV:** a fixed mix of the four types.
  - Distributed capacity takes the mean of types 60 and 61.
  - Utility capacity takes type 63 where the CERFRES tracker rule applies, else type 62.
  - The weights are the CERFRES DC capacity of each part.
  - The four types are also scored separately, as a range.
- **Time labels:** everything goes onto ENTSO-E's convention, the mean over [t, t + 1 h).
  - CERFRES and PECD wind are instantaneous: the trapezoid mean of t and t + 1 h.
  - PECD PV is accumulated over the hour ending at the label: shifted 1 h earlier.
  - Ninja documents the hour start; EMHIRES is assumed to use the hour start.
  - The lag of best correlation is reported. A lag other than 0 is reported as a disagreement and never used to shift.
- **Usable observations:** a country and technology is used only if all of these hold:
  - at least 90 % of the hours are valid;
  - the annual ENTSO-E energy is within 20 % of Eurostat's gross production (nrg_bal_peh, GEP). From step 19 the limit and the test are `entsoe_coverage.COVERAGE_TOLERANCE` and `entsoe_coverage.coverage_status`, the same as the `coverage` column of the released factor QA table. The benchmark compares the hours of its own window, not the factor QA's scaled year, and does not read the invalid list (`data/invalid_observations.csv`), so its results are unchanged;
  - the official capacity is at least 50 MW at both year ends;
  - at most 1 % of hours have an observed capacity factor above 1.

  Exclusions are listed with their reasons.
- **Two tables (step 18).** Within a table, every row uses the same countries and, per country, the same hours: those valid in every dataset of the table. Averages are given both unweighted and weighted by capacity.
  - **Main table** (`tables_main.tex`, block `main`): CERFRES (uncorrected, with the loss), PECD 4.2, EMHIRES and Ninja, over the countries and hours common to these only. The calibrated row cannot reduce its country set.
  - **Calibrated table** (`tables_calibrated.tex`, block `calibrated`): the calibrated CERFRES next to all the others, over the countries and hours common to all of them. A country without enough usable training years (for example Great Britain after May 2021) drops out of this table only.
  - The countries of each table and technology are named in the captions, the figure titles, the CSV (`countries` column) and the LaTeX tables. `metrics_per_country.csv` has a `table` column (`main`, `calibrated`, and `available` for each dataset over its own hours, for reference only).
- **Metrics:** bias, normalised bias, MAE, RMSE and Pearson r. Each is computed on hourly values and on daily means; PV also over daylight hours.
- **Adjustment to observed generation:**
  - CERFRES (uncorrected) is not adjusted. Its 10 % wind loss is fixed, the same for every country, and not fitted.
  - CERFRES (calibrated) is fitted to the observations of the other years.
  - Ninja is bias-corrected to national generation, with a fixed "current" fleet for every year.
  - PECD is not bias-corrected, but its wind losses and turbine settings were set per country "to better fit measured data". It uses the December 2020 fleet for every year (PUG v1.2, Sect. 2.9.1, Table 2.6 and Sect. 2.9.1.6).
  - Observations include curtailment and outages, which CERFRES does not model.

`--paper-check` reproduces the published tables with the old method. `--steps` then applies the corrections one at a time (`steps.csv`):

- country codes;
- hourly means;
- CERFRES 1.3.0;
- onshore only;
- true capacity factors;
- uncorrected CERFRES, without the 10 % loss (shown once);
- the 10 % other losses (wind);
- time labels;
- usable countries and common hours;
- PECD added;
- calibrated CERFRES (test year excluded) added.

## Outputs

| File | Contents |
|---|---|
| `metrics_per_country.csv`, `metrics_averages.csv` | All metrics, with the table (`table` / `block`: `main`, `calibrated`) and its countries. |
| `official_pv_basis.csv`, `official_pv_dc_ac_ratios.csv`, `official_pv_ratios_rejected.csv`, `official_pv_basis_switches.csv`, `official_pv_basis_effect.csv` | PV DC capacity per country and year end with its rule and source; the country ratios used and rejected; changes of source or basis; the change of the observed capacity factor against step 17. |
| `calibration_factors.csv`, `calibration_training_usability.csv` | Calibration factors (country, technology, month, training years, hours) and the usability check of the training years. |
| `official_capacity_sources.csv` | Source of each official year end; Eurostat against the best other source, with the differences above 15 %. |
| `tables_main.tex`, `tables_calibrated.tex` | LaTeX tables, one file per table. |
| `averages_<table>_<year>.png`, `countries_<table>_<tech>_<year>.png` | Figures, per table. |
| `observations_usability.csv`, `excluded_countries.csv` | The usability check and the exclusions. |
| `official_capacity_used.csv`, `cerfres_capacity_mw.csv`, `cerfres_pv_parts_dc_mw.csv` | Capacities used. |
| `pecd_zone_weights.csv`, `pecd_pv_types.csv` | PECD zone weights and the PV type range. |
| `lags.csv` | Lag check. |
| `paper_check.csv`, `steps.csv` | Old method and the steps. |
| `RULES.md`, `run.log` | Rules and log. |

The script refuses an output folder that is not empty. Results stay outside the repository: they contain per-country values from ENS-based fleets.

## Final tables

Run these once 2015–2025 are finished in the final run. First write the root with the wind loss (`scripts/apply_wind_losses.py`, see the README; it needs the per-farm series for the onshore/offshore split of the country series), then the two benchmarks on it. The calibration uses all of 2015–2025 except the test year, so every training month must be in the loss root. Without `--zone-weights-file`, the zone weights are read from the root's `12_2020` file.

```
cd /Data/gfi/vindenergi/nab015/CERFRES_v1.2_work
PYTHONDONTWRITEBYTECODE=1 nice -n 15 /Data/gfi/vindenergi/nab015/CERFRES_v1.2_env/bin/python scripts/apply_wind_losses.py \
  --source /Data/gfi/vindenergi/nab015/highres-renewable-dataset/uncalibrated-v1.3-final \
  --dest /Data/gfi/vindenergi/nab015/highres-renewable-dataset/uncalibrated-v1.3-final-losses10 --years 2015 2025 --jobs 4
PYTHONDONTWRITEBYTECODE=1 nice -n 15 /Data/gfi/vindenergi/nab015/CERFRES_v1.2_env/bin/python scripts/benchmark_datasets.py \
  --year 2015 --cerfres-root /Data/gfi/vindenergi/nab015/highres-renewable-dataset/uncalibrated-v1.3-final-losses10 \
  --cerfres-code /Data/gfi/vindenergi/nab015/CERFRES_v1.3_final_clone \
  --out-dir /Data/gfi/vindenergi/nab015/validation/benchmark_1.3.0_2026-12-25/2015 --paper-check --steps
PYTHONDONTWRITEBYTECODE=1 nice -n 15 /Data/gfi/vindenergi/nab015/CERFRES_v1.2_env/bin/python scripts/benchmark_datasets.py \
  --year 2020 --cerfres-root /Data/gfi/vindenergi/nab015/highres-renewable-dataset/uncalibrated-v1.3-final-losses10 \
  --cerfres-code /Data/gfi/vindenergi/nab015/CERFRES_v1.3_final_clone \
  --out-dir /Data/gfi/vindenergi/nab015/validation/benchmark_1.3.0_2026-12-25/2020
```

EMHIRES ends in 2015, so it is not in the 2020 tables. Tests: `tests/test_benchmark_datasets.py`.
