# CERFRES — physics-based modeling framework for farm-level renewable energy generation in Europe

CERFRES is a framework for simulating high-resolution, hourly timeseries of Solar PV, Onshore Wind, and Offshore Wind power generation across Europe. The model maps individual power plant locations to a high-resolution weather grid, calculates physical power output from local weather conditions, and derives monthly correction factors against historical generation data. The published series are uncalibrated.

The output dataset is on Zenodo. Version 1.2.0 is [10.5281/zenodo.24364875](https://doi.org/10.5281/zenodo.24364875), and [10.5281/zenodo.19537306](https://doi.org/10.5281/zenodo.19537306) always resolves to the latest version.

## Installation

### Requirements

Python 3.10 or later is recommended. Install all dependencies with:

```bash
pip install -r requirements.txt
```

Packages: `numpy`, `pandas`, `xarray`, `scipy`, `pvlib`, `turbine_models`, `rasterio`, `h5netcdf`, `joblib`, `tqdm`.

## Data Requirements

The scripts use three external datasets that must be downloaded separately. All paths are configured in `config.py` (see [Configuration](#configuration) below).

| Dataset | Description | Download |
|---------|-------------|----------|
| CERRA single-level | Hourly surface variables (irradiance, 10 m wind, temperature, albedo) | [CDS](https://cds.climate.copernicus.eu/datasets/reanalysis-cerra-single-levels) |
| CERRA multi-level | Hourly wind at height levels (100 m wind speed) | [CDS](https://cds.climate.copernicus.eu/datasets/reanalysis-cerra-height-levels) |
| GEM Solar Power Tracker | Asset-level solar PV database | [GEM](https://globalenergymonitor.org/projects/global-solar-power-tracker/download-data/) |
| GEM Wind Power Tracker | Asset-level wind farm database | [GEM](https://globalenergymonitor.org/projects/global-wind-power-tracker/download-data/) |
| ENTSO-E generation | Actual hourly aggregated generation per production type | [ENTSO-E Transparency](https://transparency.entsoe.eu/) |


## Configuration

Open `config.py` and set `DATA_ROOT` to the root of your local data directory:

```python
DATA_ROOT = Path("/path/to/your/data")
```

All other paths (input datasets and output directories) are derived automatically from `DATA_ROOT`. The expected subdirectory layout is:

```
DATA_ROOT/
├── CERRA_single_level/{year}/reanalysis-cerra-single-levels-{month}-{year}-time{n}.nc
├── CERRA_multi_level/{year}/cerra_{year}_multi_level_{month}.nc
├── Solar_data/
│   ├── Global-Solar-Power-Tracker-February-2026.csv
│   ├── Global-Solar-Power-Tracker-February-2026-Distributed.csv
│   └── population_distribution/          # GeoTIFF population rasters per country
├── Wind_data/
│   ├── Global-Wind-Power-Tracker-February-2026.csv
│   └── Global-Wind-Power-Tracker-February-2026-Below_Threshold.csv
├── Actual_Generation/AggregatedGenerationPerType/{year}/{year}_{mm}_AggregatedGenerationPerType_16.1.B_C_r3.csv
└── highres-renewable-dataset/uncalibrated-v1.2/   # Output root (created automatically)
    ├── country-aggregated-production/
    ├── per-farm-production/
    └── correction_factors/
```

## Usage

### Run one month

```bash
python -u scripts/weather_energy_monthly.py --year 2024 --month 09 --n-jobs-pv 2
```

Produces `{out-dir}/{year}/{mm}_{year}_pv_wind_country_timeseries.nc`.

### Run a full year

```bash
for m in $(seq -w 1 12); do
  python -u scripts/weather_energy_monthly.py --year 2024 --month "$m" --n-jobs-pv 2
done
```

### CLI options

| Option | Default | Description |
|--------|---------|-------------|
| `--year` | *(required)* | Year to process |
| `--month` | *(required)* | Month number (01–12) |
| `--n-jobs-pv` | `8` | Parallel jobs for PV calculation |
| `--out-dir` | `config.OUTPUT_DIR` | Output directory for aggregated country results |
| `--out-dir-farm` | `config.OUTPUT_DIR_FARM` | Output directory for gridded spatial results |
| `--out-dir-factors` | `config.FACTOR_OUTPUT_DIR` | Output directory for correction factors |
| `--factor-set` | `config.FACTOR_SET_DIR` | Complete factor set read for fallback months (before 2015, UK after May 2021). The run stops with an error if it is incomplete. |
| `--figures-dir` | `config.FIGURES_DIR` | Root of the comparison plots (`{figures-dir}/{pv,wind}_power_comparison/new_data/{year}/{mm}/`) |
| `--wind-turbines` | `config.WIND_TURBINES` (`register`) | `register`: each wind farm's own hub height and specific power (register value, else the typical value of its build-year class, `data/wind_turbine_typical.csv`); `start-year`: hub height and curve from the start year alone, as up to 1.3.0 |
| `--pv-from` | | A finished run root whose solar output is taken over unchanged (see below) |
| `--wind-wakes` | `config.WIND_WAKES` (`jensen`) | `jensen`: wake losses per wind farm (Jensen/Katic, `wind_model.py`, farms from `wind_farms.py`); `none`: no wake losses, as up to step 12. Recorded in the file attribute `wind_wakes` |
| `--out-dir-farm-series` | `{out-dir}/../per-farm-series` | Folder of the internal per-farm wind and per-row PV series (below) |
| `--no-farm-series` | | Do not write the per-farm wind series |

The defaults write into `config.OUTPUT_ROOT`, the published v1.2 output, and a month's existing files are deleted before they are written again. For a new dataset use the driver below, which never writes there.

### Production run (1.3.0): `scripts/run_pipeline.py`

The driver runs `weather_energy_monthly.py` month by month into a new output root and can be stopped and started again at any time.

```bash
cd /Data/gfi/vindenergi/nab015/CERFRES_v1.2_work
ROOT=/Data/gfi/vindenergi/nab015/highres-renewable-dataset/uncalibrated-v1.3
mkdir -p $ROOT/logs/pipeline
setsid nohup /Data/gfi/vindenergi/nab015/CERFRES_v1.2_env/bin/python scripts/run_pipeline.py \
  --output-root $ROOT > $ROOT/logs/pipeline/driver_$(hostname -s).out 2>&1 < /dev/null &
```

By default it runs 2025 down to 1995 (January to December within a year), so the observed period 2015–2025 comes first, with `--n-jobs-pv 2`, two threads per month (`OMP_NUM_THREADS` and the like), `nice 10` and the v1.2 factor set, which it only reads, for the fallback months.

| Option | Default | Description |
|--------|---------|-------------|
| `--output-root` | *(required)* | New output folder. `uncalibrated-v1.2`, the older `uncalibrated`, anything inside them and the dataset folder itself are refused. |
| `--years`, `--months` | `2025-1995`, `1-12` | Lists or ranges, run in the order given, e.g. `--years 2018,2017 --months 1-3` |
| `--factor-set` | `config.FACTOR_SET_DIR` (v1.2) | Complete factor set read for fallback months |
| `--n-jobs-pv` | `2` | PV jobs on a month's first attempt; retries after running out of memory use 1 |
| `--max-retries` | `3` | Retries of a month after running out of memory |
| `--min-free-gb` | `70` | Free memory (GiB) this account needs on the node before a month starts |
| `--mem-cap-gb` | the user slice's limit (120) | Per-user memory cap of the node |
| `--retry-wait-min`, `--max-wait-min` | `5`, `60` | Wait before a retry, doubled per retry, at most 60 minutes |
| `--max-consecutive-errors` | `2` | Stop after this many non-memory failures in a row |
| `--stale-lock-minutes` | `15` | A lock of another node without a heartbeat for this long is taken over |
| `--pv-from` | | Take solar over from this finished root and compute only wind (below) |
| `--wind-turbines` | `config.WIND_TURBINES` | `register` or `start-year` (table above) |
| `--wind-wakes` | `config.WIND_WAKES` | `jensen` or `none` (table above) |
| `--no-farm-series` | | Do not write `per-farm-series/` |
| `--threads`, `--nice` | `2`, `10` | Threads (`OMP_NUM_THREADS` and the like) and nice level of the month runs |
| `--allow-mixed` | | Resume a root whose finished months were made with another commit, version, snapshot or setting (refused by default, below) |
| `--dry-run` | | List the months still to run and their commands |

Layout under the output root: `country-aggregated-production/{year}/`, `per-farm-production/{year}/`, `correction_factors_run/{year}/` (the factors as the run computes them), `per-farm-series/{year}/`, `figures/` and `logs/pipeline/`.

- **Per-farm wind series (`per-farm-series/`, internal, never released).** From step 13 each month also writes `per-farm-series/{year}/{mm}_{year}_wind_farms.nc`: the as-built wind power (MW, float32, compressed) of every farm in operation in the month (`wind_farms.farm_groups`), with farm id, country, area, onshore/offshore, capacity, coordinates, sources and register ids. A farm whose register rows lie in two bidding zones carries the zone of its largest row, while the area series splits it by row; so in Sweden the farm sums of SE2 and SE3 differ from the area series by up to about 100 MW in a month (Vindbrukskollen project TIO877, 286 MW, and a few smaller ones across the SE2/SE3 border; Sweden's total is the same). From the step 13 addendum, a month that computes solar also writes `{mm}_{year}_pv_farms.nc`: the as-built utility PV of every tracker row in operation (MW, float32; times its TZ-scaling multiplier, which is stored), with GEM phase and location ids, name, country, area, capacity and rating, technology, start, coordinates and source, plus each area's as-built distributed PV (`distributed_pv_power_mw`, dimension `distributed_area`). Use it for validation per farm, technology or region. **These files contain per-farm values derived from registers whose per-farm data may not be redistributed (ENS, Denmark)**, so they are for internal use only: `scripts/build_release_archives.py` never reads them and stops if one turns up among the released files. They are not needed for resuming a run.

- **Resume.** A month is done when its gridded file `per-farm-production/{year}/{mm}_{year}_pv_wind_grid.nc` exists; it is written last and renamed into place, so it is never half written. Done months are skipped, so the same command resumes where the run stopped. Before a month runs, its leftover temporary files (`.tmp_{mm}_{year}_*.nc`) are removed.
- **Provenance (step 14).** Every month file records `cerfres_version`, `cerfres_git_commit` (the 12-character commit, with `+changes.<hash>` when the working tree differs from it; "unknown (...)" without git or outside a repository), `cerfres_snapshots` (the register snapshot dates, pinned in `config.py`, and the GEM tracker files) and `cerfres_settings` (JSON: the wind and PV settings that change the values, including `--wind-turbines`, `--wind-wakes` and `--pv-from`). The driver prints them at the start and refuses (exit 3) to resume a root whose finished months differ in any of them, or have none of them, unless `--allow-mixed`. Run a production root from a frozen clone (below) so that the commit stays the same for the whole run.
- **Running out of memory.** A month killed by signal 9 (exit 137, the kernel's cgroup OOM killer; the kill is also looked up in `dmesg`), or whose log shows `MemoryError`, "Unable to allocate" or "Cannot allocate memory", is retried with `--n-jobs-pv 1` after a growing wait, once this account has `--min-free-gb` free on the node (the smaller of `MemAvailable` and the cap minus the account's total RSS). After `--max-retries` it is recorded as failed and the run goes on. A month process killed by hand with `kill -9` also counts as out of memory.
- **Other failures** are recorded and the run goes on, but it stops after two in a row (an ok month resets the count), which points to a bug rather than memory.
- **At the end** the driver tries the failed months once more, then prints a summary: months done, months not done with their cause and log, and where the logs are. Exit code 0: every month done; 1: months failed or still running on another node; 2: stopped after consecutive failures; 3: refused arguments; 4: stopped.
- **Logs** in `logs/pipeline/`: `{year}_{mm}.log` per month (every attempt, with the command and `/usr/bin/time -v`), `status.tsv` (one row per attempt: year, month, attempt, exit code, cause, runtime, peak RSS, node, PV jobs, start, free memory at the start, detail, log), and `driver_<host>.out` from the launch line.
- **Memory and time.** With wind-speed-only loading, a month of wind and solar takes about 30–45 min and peaks at about 47 GiB (step 14 trials on cyclone2, one driver, `--threads 2 --n-jobs-pv 2`, next to a 6-core job of the account: eight months 30.3–34.3 min, median 31.6 min, peak 44.0–46.9 GiB; step 13 addendum trials, two drivers at once, `--threads 4 --n-jobs-pv 2`: 2015-01 45.0 min, 2015-07 35.8 min, 2023-07 36.8 min, peak 46.8 GiB each). Solar accounts for about 17 min of that: 2023-07 took 19.5 min with `--pv-from`, and the per-row PV loop alone takes 10 min. So 1995–2025 (372 months) takes about 4 days with three drivers (two on one node, one on another) and 5–6 days with two. The per-user cap is about 120 GiB per node, shared with the account's other jobs: one driver per node is the safe setting; a second driver on the same node fits (two months use about 93 GiB) only when nothing else of the account runs there.
- **Two nodes.** Start the same command on cyclone1 and cyclone2 with the same output root. A month is claimed with a lock directory (`logs/pipeline/locks/{year}_{mm}.lock`, created atomically with `mkdir`), so no month runs twice; the other driver goes on to the next month. A lock is taken over when its owner is dead: on the same node when neither the driver's PID nor its month process runs any more, on another node when it has given no heartbeat (every minute) for `--stale-lock-minutes`.

- **Wind only (`--pv-from ROOT`).** Solar is taken from ROOT where ROOT has finished the month (country
  series, gridded file and a factor file with every area), and only wind is computed: the country
  series' `pv_power_mw` and `pv_power_mw_2025`, the grid's `pv_power_mw` and
  `pv_power_mw_distributed`, and `PV_Factor` and `PV_Status` are bit for bit ROOT's
  (`tests/test_pv_from.py`). The new root gets complete files in the same layout. Such a month takes
  about 26 min and 6.4 GiB (2015-01 and 2015-07, 2 threads; step 13 with wakes: 18–20 min and 6.7 GiB with 4 threads), against about 37 min to 2 h and 47 GiB in full. A month ROOT has
  not finished is computed in full. ROOT is only read: it may not contain the output root or lie
  inside it, and its locks, `status.tsv` and `STOP` files have no effect on the new run.

Watch and stop:

```bash
tail -f $ROOT/logs/pipeline/driver_*.out                    # progress
column -t -s $'\t' $ROOT/logs/pipeline/status.tsv | tail     # attempts
touch $ROOT/logs/pipeline/STOP                               # stop after the current month (all nodes)
touch $ROOT/logs/pipeline/STOP.$(hostname -s)                # ... on this node only
pkill -TERM -f "run_pipeline.py --output-root $ROOT"         # stop now; the current month is rerun next time
```

Run from a frozen copy, so that edits in the working tree cannot change a running production. The copy needs the uncommitted files too until they are committed (`data/wind_turbine_relations.csv` and `data/wind_turbine_typical.csv` are read by every month):

```bash
SRC=/Data/gfi/vindenergi/nab015/CERFRES_v1.2_work
FROZEN=/tmp/cerfres_frozen_$(date +%Y%m%d)
git clone -q "$SRC" "$FROZEN"                      # HEAD; after the commit nothing else is needed
cd "$SRC" && git ls-files -z -c -o --exclude-standard | \
  while IFS= read -r -d '' f; do mkdir -p "$FROZEN/$(dirname "$f")"; cp -p "$f" "$FROZEN/$f"; done   # only while uncommitted
mkdir -p $ROOT/logs/pipeline
cd "$FROZEN" && setsid nohup /Data/gfi/vindenergi/nab015/CERFRES_v1.2_env/bin/python scripts/run_pipeline.py \
  --output-root $ROOT > $ROOT/logs/pipeline/driver_$(hostname -s).out 2>&1 < /dev/null &
```

Remove the `STOP` file before starting again (the driver refuses to start while it exists). After the run, make the published factor set from the run's factors: `scripts/build_factor_qa.py scan --series-root $ROOT/country-aggregated-production --out <scan.csv>`, then `scripts/regenerate_factors.py --source $ROOT/correction_factors_run --source-layout release --previous <v1.2 correction_factors> --scan <scan.csv> --out $ROOT/correction_factors --changes <changes.csv>`.

## Project Structure

```
CERFRES/
├── config.py                              # Data path configuration (edit DATA_ROOT here)
├── functions.py                           # Shared utility functions (turbine mapping, wind/PV physics)
├── wind_model.py                          # From 1.3.0: wind power of many farms at once (curves built once, scaled to specific power)
├── wind_turbines.py                       # From 1.3.0: hub height and specific power per farm; typical values (data/wind_turbine_typical.csv) and rating relations (data/wind_turbine_relations.csv), both from scripts/build_turbine_typical.py
├── wind_farms.py                          # From 1.3.0: rows grouped into wind farms (register ids, else distance) and their turbine counts, for the wake model
├── pv_rooftop.py                          # From 1.3.0: distributed PV placed and shaped by population (profile boxes, zone shares)
├── factor_history.py                      # Factor status values and the historical fallback
├── requirements.txt                       # Python dependencies
├── CHANGELOG.md                           # Changes and known issues per release
├── scripts/
│   ├── weather_energy_monthly.py          # Main script: runs the model for one month
│   ├── run_pipeline.py                    # From 1.3.0: restartable run over many months (resume, out-of-memory retries, two nodes)
│   ├── validate_offshore_wind_output.py   # Validates offshore wind output files
│   ├── build_factor_qa.py                 # QA tables of the factors, from series and ENTSO-E files
│   ├── regenerate_factors.py              # Rewrites factor files without simulating
│   ├── regenerate_distributed_grid.py     # Rewrites grid files without simulating (only with the utility profile, config.PV_DISTRIBUTED_PROFILE = "utility")
│   ├── verify_release.py                  # Compares a new dataset with the previous one
│   ├── rule1_checksums.py                 # Checksums of the protected grid variables
│   ├── build_release_archives.py          # Builds the yearly zips; from 1.3.0 also copies the official capacity tables and their README (data/official_capacity_README.md)
│   └── publish_zenodo.py                  # Creates a new Zenodo version
├── notebooks/
│   ├── complementarity_analysis.ipynb     # Analysis of wind/solar complementarity across Europe
│   └── validation.ipynb                   # Model validation against ENTSO-E actual generation
├── docs/
│   ├── fleet_sources.md                   # From 1.3.0: farm-list sources per country, licences, scaling to official totals (e.g. Italy's CERFRES estimate wind rows) and their checks
│   └── zenodo_description_v1.2.0.html     # Dataset description for the Zenodo record
└── tests/                                 # Run with: python -m pytest tests
```

## Output Format

### Country series

`{mm}_{year}_pv_wind_country_timeseries.nc` has dimensions `(time, area)`. All variables are in MW and **uncalibrated**: no correction factor has been applied to them.

| Variable | Fleet |
|---|---|
| `pv_power_mw` | As-built, including distributed PV and solar-thermal plants (almost all in Spain) |
| `pv_power_mw_2025` | Fixed 2025 fleet, including distributed PV and solar-thermal plants (almost all in Spain) |
| `wind_power_mw` | As-built |
| `wind_power_mw_2025` | Fixed 2025 fleet |

**Time labels (UTC).** Wind at label t is the instantaneous CERRA wind at valid time t. Solar at label t is the mean over the hour [t, t + 1 h), so the label is the start of the hour, as in ENTSO-E's data (CERRA's radiation at valid time t covers the hour ending at t; the model shifts it by one hour). The attribute `wind_time` says the same.

**Solar thermal (from 1.3.0, step 14).** GEM's "Solar Thermal" rows (2.44 GW in operation in December 2025: Spain 2 410 MW, Italy 10 MW, France 9.9 MW, Denmark 5.5 MW) are modelled as concentrating solar power: DNI / 900 W/m² × capacity, capped at the capacity, with the DNI on the aperture of a north-south parabolic trough (DNI × cos θ, step 15; the towers PS10, PS20 and Gemasolar take the DNI as it is) (`config.PV_SOLAR_THERMAL_MODEL = "csp"`; `"pv"` models them as PV, as up to step 13). The model has **no thermal storage**, so it gives no output after sunset, and no collector losses besides the incidence angle, so it is still too high in winter. They count in `pv_power_mw` but not in the official PV totals the model matches (official PV series hold no solar thermal). ENTSO-E's Spanish "Solar" includes solar thermal.

### Grid files

`{mm}_{year}_pv_wind_grid.nc` has dimensions `(time, y, x)`. All variables are in MW and describe the **fixed 2025 fleet** in every year, so differences between years come from the weather.

| Variable | Content |
|---|---|
| `wind_power_mw_onshore` | Onshore wind |
| `wind_power_mw_offshore` | Offshore wind |
| `pv_power_mw` | Geo-located PV farms |
| `pv_power_mw_distributed` | Distributed PV |

For each area and hour, `pv_power_mw` plus `pv_power_mw_distributed` adds up to `pv_power_mw_2025`. Grid-wide this holds within 5 MW or 0.01 %, whichever is larger; the difference comes from float32 storage. Cells near a border can hold output from both countries, so it cannot be checked cell by cell for one country.

Distributed (rooftop) PV (from 1.3.0, step 13 addendum) is placed by population (WorldPop 2026) and has its own profile: a fixed system facing the equator at the population-weighted centre of each 0.5° box, so each populated cell carries its box's profile. Its tilt is 35° (step 14, `config.PV_ROOFTOP_TILT_DEG`; in the step 13 addendum |latitude| − 5°). **The tilt is an assumption**: no open source gives rooftop tilts per country. It is recorded in the attribute `rooftop_tilt_deg`. Up to 1.3.0's step 13 it carried the profile of the country's utility farms. The zones of Denmark, Norway and Sweden take their share of the country's distributed PV by population and spread it over their own cells; before, Danish and Swedish zones were spread over the whole country.

There is no as-built distributed grid. Use the country series for the as-built fleet.

### Correction factors

`correction_factors/{year}/{mm}_{year}_pv_wind_country_factors.csv` has the columns `Area`, `PV_Factor`, `Wind_Factor`, `PV_Status` and `Wind_Status`. In the yearly zips, the months are joined in order without a month column, with 47 rows per month.

| Status | Meaning | Value |
|---|---|---|
| `observed` | Calculated from ENTSO-E generation and the as-built series | The factor |
| `historical_fallback` | No usable ENTSO-E data for this month; recency-weighted mean of the area's `observed` factors for the same calendar month | The fallback |
| `no_observation` | ENTSO-E has too little data for this month, and for fallback months no `observed` factor exists | Placeholder 1.0; do not treat it as "no bias" |
| `no_modelled_fleet` | The modelled as-built fleet is empty | Placeholder 0.0 or 1.0; do not apply it, because 0.0 gives zero generation |
| `invalid_observation` | ENTSO-E data exist but do not describe the area's generation | Calculated factor; do not use it |

Observation windows run from January 2015 to December 2025, except for the UK. ENTSO-E has no complete per-type UK generation after May 2021, so all UK factors from June 2021 are `historical_fallback`, built from January 2015 to May 2021.

### Using the factors

- **Factors belong to the as-built fleet.** They are calibrated on the as-built series and do not transfer to the `_2025` fleet.
- **Factors absorb capacity gaps as well as bias.** A factor near 1 does not mean the output per MW is right. It can be a capacity gap cancelling a per-MW bias.
- **Uncalibrated series divided by capacity are not observed capacity factors.** For 2024:

| Wind, 2024 | Modelled as-built output over modelled capacity | ENTSO-E generation over ENTSO-E capacity |
|---|---|---|
| Germany | 43 % | 23 % |
| Netherlands | 59 % | 22 % |

- **Wake losses (from 1.3.0, step 13).** With `--wind-wakes jensen` (the default) each farm's power curve is multiplied by its wake efficiency (Jensen/Katic, its turbines on a square grid 8.6 rotor diameters apart, uniform wind rose; `wind_model.py`). The files' attribute `wind_wakes` says which was used. A farm's turbine count is the register's, else capacity / the register's turbine rating, else capacity / the typical rating of the row's build-year class (`data/wind_turbine_typical.csv`, step 13 addendum). The modelled losses are lower than published offshore wake losses (a known limitation of the uniform rose and fixed spacing; not tuned). Availability, electrical losses and curtailment are still not modelled, and `wake_loss_factor` stays 1.0.
- **Observed factors reproduce ENTSO-E monthly energy.** Multiplying an area's as-built series by an `observed` factor gives ENTSO-E generation for that month. The QA column `published_over_series_factor` compares each factor with one recomputed from the series, and is 1 except for Croatia wind in February 2025 (0.15 %). The v1.1 factors came from an earlier run and do not have this property; see [CHANGELOG.md](CHANGELOG.md).
- **Check the QA table before using a factor.** `qa/factor_qa_annual.csv` lists factor, modelled energy, ENTSO-E energy and as-built capacity per area, technology and year, with implausible values flagged.

## Known Issues

Details are in [CHANGELOG.md](CHANGELOG.md).

- **Rows with only a start year (up to 1.3.0 before step 15; fixed).** A wind or PV farm whose register gives only its start year counted from 1 January of that year, so every January held the whole year's new farms (mean wind capacity of a year 8 % above official in 2001–2008). From step 15 such farms start on 1 July (`config.FLEET_YEAR_ONLY_START`); the fleets on 31 December are unchanged. A farm with only a retired year still runs to 31 December.
- **Early years (1.3.0, step 15).** German wind before 2000 now follows AGEE-Stat (1990–1999). PV is 0 before a country's first official value where no farm is in operation yet: Dutch PV before December 2008, Italy January–November 2008, Belgium January–November 2009, and smaller cases (`docs/fleet_sources.md`, "Step 15").
- **Northern December PV.** Finland's December PV is about a quarter of ENTSO-E's. The 85° sun cut-off is a minor part of that (about 17 % of clear-sky December irradiation in Helsinki); CERRA's low winter radiation and the 10 W/m² rule weigh as much or more.

- **Wind time axis (up to 1.2.0; fixed in 1.3.0).** In 1.2.0 and earlier, each wind value carries a label 2 hours before its CERRA valid time. From 1.3.0 (step 13) wind is on its valid time, the same axis as PV (01:00 of day 1 to 00:00 of the next month). Hours 01:00 and 02:00 of day 1 come from the previous month's height-level file; for January 1995 (no earlier file) they repeat 03:00, which is recorded in the attributes `wind_filled_hours` and `wind_filled_reason`.
- **Missing distributed PV (up to 1.2.0; mostly fixed).** In 1.2.0, 21 modelled countries had no distributed PV. From 1.3.0 most take it from official totals (step 5b), and Kosovo, Moldova, Luxembourg and NO3–NO5 have it too (step 13 addendum). Still without distributed PV: Romania and Ukraine (no complete open series that includes prosumers), the Åland Islands (no data), and Georgia (no PV modelled). Their factors absorb the gap.
- **Luxembourg and Kosovo PV metadata (up to 1.2.0; fixed in 1.3.0).** In 1.2.0 Luxembourg's as-built PV was zero (its 45 farms have no start year), and three Kosovo farms were also listed under Serbia. From 1.3.0 Luxembourg's PV follows Eurostat and ILR, all of it in the distributed part with the population profile, because the farms are still undated. GEM's 2026-02 fleet has no operating Kosovo farm and no Serbian farm inside Kosovo, and Kosovo's PV follows Eurostat.
- **Solar west of Greenwich and solar de-accumulation (up to 1.2.0 and 1.3.0 before step 13; fixed).** `functions.interpolate_idw` now wraps the longitude difference, and CERRA's accumulated radiation is de-accumulated per forecast (lead 1 raw, later leads as differences). The 1.3.0 run recomputes solar. A rerun with `--pv-from` would take solar over from an older root and keep both old errors. See [CHANGELOG.md](CHANGELOG.md).
- **Assumptions of the PV model (1.3.0, step 14).** Rooftop PV has a tilt of 35° facing the equator. Utility farms of more than 50 MW started from 2019 are single-axis trackers only south of 47 N (`config.PV_TRACKING_MAX_LAT`); further north they are fixed-tilt unless the register says tracking. Neither is from a register. Solar-thermal plants have no storage in the model (above). All three are recorded in each file's `cerfres_settings`.
- **Power curves that end early (up to 1.3.0 before step 14; fixed).** The Vestas V47 and GE 1.5 MW tables end at rated power at 17.91 and 21.45 m/s; the model took that as cut-out, so their output fell from about 17 m/s, and GE's table went slightly negative. From step 14 such tables are held at rated power to 25 m/s and clipped at 0.
- **Coordinates (fixed in 1.3.0, step 14, where clear).** About 1.5 GW of GEM wind rows on placeholder points (Romania's and Italy's centres, a North Sea point for Westermeerwind phase 2) and four Danish register turbines placed at sea are moved; see `docs/fleet_sources.md`, "Step 14", which also lists the rows left as they are (Poland 136 MW, Czech Republic 42 MW, Ukraine 156 MW, and others).
- **German offshore in early 2015.** Even with each turbine counted from its own commissioning month (1.3.0), about 500 MW of German offshore turbines count from MaStR's commissioning date while their grid link was likely not yet in service (January–May 2015). No documented open source for the link dates is used yet; see `docs/fleet_sources.md`, "Step 12".
- **Cell sums per country.** Border cells also hold a neighbour's output, so a sum over one country's cells can exceed its series (24 % at most in Luxembourg in 1.2.0). This is inherent to one grid shared by all countries; only per-country grid variables would remove it. Use the country series for national totals.

## License

This project is licensed under the MIT License — see [LICENSE](LICENSE) for details.
