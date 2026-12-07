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
| `--dry-run` | | List the months still to run and their commands |

Layout under the output root: `country-aggregated-production/{year}/`, `per-farm-production/{year}/`, `correction_factors_run/{year}/` (the factors as the run computes them), `figures/` and `logs/pipeline/`.

- **Resume.** A month is done when its gridded file `per-farm-production/{year}/{mm}_{year}_pv_wind_grid.nc` exists; it is written last and renamed into place, so it is never half written. Done months are skipped, so the same command resumes where the run stopped. Before a month runs, its leftover temporary files (`.tmp_{mm}_{year}_*.nc`) are removed.
- **Running out of memory.** A month killed by signal 9 (exit 137, the kernel's cgroup OOM killer; the kill is also looked up in `dmesg`), or whose log shows `MemoryError`, "Unable to allocate" or "Cannot allocate memory", is retried with `--n-jobs-pv 1` after a growing wait, once this account has `--min-free-gb` free on the node (the smaller of `MemAvailable` and the cap minus the account's total RSS). After `--max-retries` it is recorded as failed and the run goes on. A month process killed by hand with `kill -9` also counts as out of memory.
- **Other failures** are recorded and the run goes on, but it stops after two in a row (an ok month resets the count), which points to a bug rather than memory.
- **At the end** the driver tries the failed months once more, then prints a summary: months done, months not done with their cause and log, and where the logs are. Exit code 0: every month done; 1: months failed or still running on another node; 2: stopped after consecutive failures; 3: refused arguments; 4: stopped.
- **Logs** in `logs/pipeline/`: `{year}_{mm}.log` per month (every attempt, with the command and `/usr/bin/time -v`), `status.tsv` (one row per attempt: year, month, attempt, exit code, cause, runtime, peak RSS, node, PV jobs, start, free memory at the start, detail, log), and `driver_<host>.out` from the launch line.
- **Memory and time.** A month takes about 1.3–1.7 h and peaks at about 47 GiB (2017-01 and 2018-01: 103 min, 46.6 GiB, `--n-jobs-pv 2`), so 1995–2025 (372 months) takes about 20–26 days on one node and 10–13 days on two. The per-user cap is about 120 GiB per node, shared with the account's other jobs: one driver per node is the safe setting; a second driver on the same node fits (two months use about 93 GiB) only when nothing else of the account runs there.
- **Two nodes.** Start the same command on cyclone1 and cyclone2 with the same output root. A month is claimed with a lock directory (`logs/pipeline/locks/{year}_{mm}.lock`, created atomically with `mkdir`), so no month runs twice; the other driver goes on to the next month. A lock is taken over when its owner is dead: on the same node when neither the driver's PID nor its month process runs any more, on another node when it has given no heartbeat (every minute) for `--stale-lock-minutes`.

Watch and stop:

```bash
tail -f $ROOT/logs/pipeline/driver_*.out                    # progress
column -t -s $'\t' $ROOT/logs/pipeline/status.tsv | tail     # attempts
touch $ROOT/logs/pipeline/STOP                               # stop after the current month (all nodes)
touch $ROOT/logs/pipeline/STOP.$(hostname -s)                # ... on this node only
pkill -TERM -f "run_pipeline.py --output-root $ROOT"         # stop now; the current month is rerun next time
```

Remove the `STOP` file before starting again (the driver refuses to start while it exists). After the run, make the published factor set from the run's factors: `scripts/build_factor_qa.py scan --series-root $ROOT/country-aggregated-production --out <scan.csv>`, then `scripts/regenerate_factors.py --source $ROOT/correction_factors_run --source-layout release --previous <v1.2 correction_factors> --scan <scan.csv> --out $ROOT/correction_factors --changes <changes.csv>`.

## Project Structure

```
CERFRES/
├── config.py                              # Data path configuration (edit DATA_ROOT here)
├── functions.py                           # Shared utility functions (turbine mapping, wind/PV physics)
├── factor_history.py                      # Factor status values and the historical fallback
├── requirements.txt                       # Python dependencies
├── CHANGELOG.md                           # Changes and known issues per release
├── scripts/
│   ├── weather_energy_monthly.py          # Main script: runs the model for one month
│   ├── run_pipeline.py                    # From 1.3.0: restartable run over many months (resume, out-of-memory retries, two nodes)
│   ├── validate_offshore_wind_output.py   # Validates offshore wind output files
│   ├── build_factor_qa.py                 # QA tables of the factors, from series and ENTSO-E files
│   ├── regenerate_factors.py              # Rewrites factor files without simulating
│   ├── regenerate_distributed_grid.py     # Rewrites grid files without simulating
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
| `pv_power_mw` | As-built, including distributed PV |
| `pv_power_mw_2025` | Fixed 2025 fleet, including distributed PV |
| `wind_power_mw` | As-built |
| `wind_power_mw_2025` | Fixed 2025 fleet |

### Grid files

`{mm}_{year}_pv_wind_grid.nc` has dimensions `(time, y, x)`. All variables are in MW and describe the **fixed 2025 fleet** in every year, so differences between years come from the weather.

| Variable | Content |
|---|---|
| `wind_power_mw_onshore` | Onshore wind |
| `wind_power_mw_offshore` | Offshore wind |
| `pv_power_mw` | Geo-located PV farms |
| `pv_power_mw_distributed` | Distributed PV |

For each area and hour, `pv_power_mw` plus `pv_power_mw_distributed` adds up to `pv_power_mw_2025`. Grid-wide this holds within 5 MW or 0.01 %, whichever is larger; the difference comes from float32 storage. It cannot be checked cell by cell for a single zone:

- Zones in Denmark and Sweden share their country's population weights, so a zone's distributed output is spread over the whole country.
- Cells near a border can hold output from both countries.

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

- **No wake loss through `wake_loss_factor`.** The wind model sets `wake_loss_factor=1.0`, a multiplier on farm power, so no wake loss is applied through that factor.
- **Observed factors reproduce ENTSO-E monthly energy.** Multiplying an area's as-built series by an `observed` factor gives ENTSO-E generation for that month. The QA column `published_over_series_factor` compares each factor with one recomputed from the series, and is 1 except for Croatia wind in February 2025 (0.15 %). The v1.1 factors came from an earlier run and do not have this property; see [CHANGELOG.md](CHANGELOG.md).
- **Check the QA table before using a factor.** `qa/factor_qa_annual.csv` lists factor, modelled energy, ENTSO-E energy and as-built capacity per area, technology and year, with implausible values flagged.

## Known Issues

Details are in [CHANGELOG.md](CHANGELOG.md).

- **Wind time axis.** CERRA wind `valid_time` is 2 hours after the file's `time` coordinate, and wind series correlate best with ENTSO-E when shifted later by 1–2 hours. PV is not affected.
- **Missing distributed PV.** 21 modelled countries have no row in the GEM distributed tracker, including Belgium, Ireland, Norway and Romania. Their distributed output is zero and their factors absorb the gap.
- **Luxembourg and Kosovo PV metadata.** Their time series cannot be reproduced correctly from the tracker. All 45 Luxembourg farms have no start year, so the as-built series is zero. All three operating Kosovo farms (16.9 MW) are also listed under Serbia, so they are counted in both countries and twice in the grid.
- **Cell sums per country.** Border cells also hold a neighbour's output, so a sum over one country's cells can exceed its series (24 % at most in Luxembourg). Use the country series for national totals.

## License

This project is licensed under the MIT License — see [LICENSE](LICENSE) for details.
