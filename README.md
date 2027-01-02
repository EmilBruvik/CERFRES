# CERFRES — physics-based modeling framework for farm-level renewable energy generation in Europe

CERFRES is a framework for simulating high-resolution, hourly timeseries of Solar PV, Onshore Wind, and Offshore Wind power generation across Europe. The model maps individual power plant locations to a high-resolution weather grid, calculates physical power output from local weather conditions, and derives monthly correction factors against historical generation data. The published series are uncalibrated.

The output dataset is on Zenodo. Version 1.3.0 has two records: the main dataset, [10.5281/zenodo.25864703](https://doi.org/10.5281/zenodo.25864703), and the grid for the as-built fleet, [10.5281/zenodo.25865420](https://doi.org/10.5281/zenodo.25865420). [10.5281/zenodo.19537306](https://doi.org/10.5281/zenodo.19537306) always resolves to the latest version of the main dataset. The input data that may be redistributed are archived in [10.5281/zenodo.25894107](https://doi.org/10.5281/zenodo.25894107) (see [Data Requirements](#data-requirements)).

## Installation

### Requirements

Python 3.10 or later is recommended. Install all dependencies with:

```bash
pip install -r requirements.txt
```

Packages: `numpy`, `pandas`, `xarray`, `scipy`, `pvlib`, `turbine_models`, `rasterio`, `h5netcdf`, `joblib`, `tqdm`.

## Data Requirements

The farm lists, national registers, population rasters and bidding-zone polygons that version 1.3.0 was made with are archived on Zenodo: [10.5281/zenodo.25894107](https://doi.org/10.5281/zenodo.25894107). Each source keeps its own license, listed in the README of the record. To use them:

1. Download `input_data.zip` and `input_data_transitionzero_CC-BY-NC-4.0.zip` and extract both into the same folder. The second file holds the rows of the GEM solar tracker that come from TransitionZero and may not be used commercially. The model does not simulate them, but uses their total capacity per country to scale the other solar farms.
2. Run `python input_data/Solar_data/combine_solar_tracker.py`. It puts the solar tracker together again and checks that it equals the original file.
3. Change these settings in `config.py`:
   - `DATA_ROOT = Path("/path/to/input_data")`
   - `OFFICIAL_CAPACITY_FULL_DATE = None`, only needed with version 1.3.0, which otherwise stops. Later versions give a warning instead. In both cases the model uses the official capacities in `data/`. They lack the values of Terna, MAVIR, SEAI and the ENTSO-E power statistics, which may not be redistributed. The results for Italy, Hungary and Ireland then differ from the release.
   - `"Denmark": "GEM"` in `WIND_FLEET_SOURCES`, or download the Danish register with `scripts/fetch_dk_registers.py`. The register states no license and is not in the archive. With GEM, the results for Danish wind power differ from the release.
4. Put the CERRA files into the same folder (see [Configuration](#configuration) below). ENTSO-E generation is only needed for the correction factors, and the files used are in `validation.zip` of the [main dataset](https://doi.org/10.5281/zenodo.25864703).

The original sources are:

| Dataset | Description | Download |
|---------|-------------|----------|
| CERRA single-level | Hourly surface variables (irradiance, 10 m wind, temperature, albedo) | [CDS](https://cds.climate.copernicus.eu/datasets/reanalysis-cerra-single-levels) |
| CERRA multi-level | Hourly wind at height levels (30–200 m wind speed) | [CDS](https://cds.climate.copernicus.eu/datasets/reanalysis-cerra-height-levels) |
| GEM Solar Power Tracker | Asset-level solar PV database | [GEM](https://globalenergymonitor.org/projects/global-solar-power-tracker/download-data/) |
| GEM Wind Power Tracker | Asset-level wind farm database | [GEM](https://globalenergymonitor.org/projects/global-wind-power-tracker/download-data/) |
| National registers | Wind farms in Germany, France, the United Kingdom, Sweden, Denmark and Norway, and solar PV in Germany | [docs/fleet_sources.md](docs/fleet_sources.md) |
| WorldPop | Population 2026 on a 1 km grid | [WorldPop](https://www.worldpop.org) |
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
├── fleet_registers/{country}/{source}/{date}/         # National registers
├── pypsa-eur/data/bidding_zones_entsoepy/archive/v0.6.18/bidding_zones_entsoepy.geojson
├── Actual_Generation/AggregatedGenerationPerType_2026-12-23/{year}/{year}_{mm}_AggregatedGenerationPerType_16.1.B_C_r3.csv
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

- **Per-farm wind series (`per-farm-series/`, internal, never released).** From step 13 each month also writes `per-farm-series/{year}/{mm}_{year}_wind_farms.nc`: the as-built wind power (MW, float32, compressed) of every farm in operation in the month (`wind_farms.farm_groups`), with farm id, country, area, onshore/offshore, capacity, coordinates, sources and register ids. A farm whose register rows lie in two bidding zones carries the zone of its largest row, while the area series splits it by row; so in Sweden the farm sums of SE2 and SE3 differ from the area series by up to about 100 MW in a month (Vindbrukskollen project TIO877, 286 MW, and a few smaller ones across the SE2/SE3 border; Sweden's total is the same). From the step 13 addendum, a month that computes solar also writes `{mm}_{year}_pv_farms.nc`: the as-built utility PV of every tracker row in operation (MW, float32; times its TZ-scaling multiplier, which is stored), with GEM phase and location ids, name, country, area, capacity and rating, technology, start, coordinates and source, plus each area's as-built distributed PV (`distributed_pv_power_mw`, dimension `distributed_area`). Use it for validation per farm, technology or region. **These files contain per-farm values derived from registers whose per-farm data may not be redistributed (ENS, Denmark)**, so they are for internal use only: `scripts/build_release_archives.py` never reads them and stops if one turns up among the released files. They are not needed for resuming a run. Only the Norwegian onshore farms are published, in a file of their own in the validation archive (`scripts/export_validation_archive.py`; NVE's data are open, NLOD 2.0).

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

Remove the `STOP` file before starting again (the driver refuses to start while it exists). After the run, make the published factor set from the run's factors: `scripts/build_factor_qa.py scan --series-root $ROOT/country-aggregated-production --out <scan.csv>`, then `scripts/regenerate_factors.py --source $ROOT/correction_factors_run --source-layout release --previous <v1.2 correction_factors> --scan <scan.csv> --out $ROOT/correction_factors --changes <changes.csv>`. For the release, do this on the root with the wind loss (next section), whose country series carry the onshore/offshore split: the scan then also writes `Wind Onshore` and `Wind Offshore` rows, and `regenerate_factors.py` adds the separate wind factors (step 18; `--no-split` leaves them out).

### Wind losses after the run: `scripts/apply_wind_losses.py` (step 17)

The run has wake losses in its power curves but no other losses. The fixed loss for unavailability and electrical losses, 10 % for every country, onshore and offshore and every year (`wind_losses.WIND_OTHER_LOSSES`, the only place the value is set; PECD 4.2's average), is applied to a finished run root. The result is a new root:

```bash
python scripts/apply_wind_losses.py --source $ROOT --dest $ROOT-losses10 --years 2015 2025 --jobs 4
```

- **Multiplied by 0.90:** every wind variable (country series, both fleets; grid onshore and offshore; per-farm series).
- **Unchanged:** PV variables (the PV per-farm file is copied byte for byte), chunking, compression and dtype.
- **Onshore/offshore split of the country series (step 18):** the as-built series gets `wind_power_mw_onshore` and `wind_power_mw_offshore`. Offshore is the sum of the area's offshore farms in the month's per-farm file; onshore is the area's total minus offshore, so the two add up to `wind_power_mw` (checked on writing, tolerance 10⁻⁶ of the maximum, neither negative). The 2025-fleet series is not split: the per-farm files hold the as-built fleet only, and the grid cells mix areas. In Sweden the per-farm files put about 97 MW of SE2/SE3 border farms in the other zone (see the per-farm series above); these are onshore, so offshore is unaffected and the mismatch is only reported. A series month without its per-farm file is a problem, not skipped.
- **`--parts`** (default all: `series grid wind_farms pv_farms factors`) writes only the parts named, for a test root.
- **Factor files:** `Wind_Factor` / 0.90 for `observed` and `historical_fallback`, so corrected series (model × factor) are unchanged; placeholders stay. The separate onshore and offshore factors are not made here: they come from `regenerate_factors.py` on the scan of the loss root.
- **Attributes:** every file gets `wind_other_losses`; the root gets `WIND_LOSSES.json`.
- **Guards:**
  - A file or root that already has the loss is refused.
  - `--dest` must be new and outside `--source`; the source is only read.
  - Months the run is still writing are skipped.
  - Every written file is compared with its source; one that differs is renamed `*.FAILED`.
  - A restart keeps the finished files.
- **Not copied:** figures and logs (the run's figures show the wind without the loss).
- **Cost:** about 1.5 min per month with `--jobs 4` (7 months: 10.5 min, under 1 GB per worker) and about 5 GB per year (grid 4.0 GB, per-farm series 0.8–1.0 GB).
- **Why not `config.py`:** the value is not in `config.py`, so a running or resumed run and its `cerfres_settings` are not affected.

**Release steps:** run them on the new root (`$ROOT-losses10`):

1. `build_factor_qa.py scan` (writes the split rows, the kept hours per factor and, from step 19, the hours ENTSO-E reports);
2. `regenerate_factors.py` (adds the onshore and offshore factors; the combined `Wind_Factor` of observed months is recomputed from the loss root's series, `--keep-run-wind` keeps the run's / 0.90; PV of observed months is recomputed too, from the ENTSO-E files in `config.ACTUAL_GENERATION_DIR`, because the run read the older 2025 files, `--keep-run-pv` keeps the run's; step 19: invalid months get the fallback value, `data/invalid_observations.csv`);
3. `build_factor_qa.py annual --scan <scan.csv> --factor-set $ROOT/correction_factors --out $ROOT/qa/factor_qa_annual.csv` (step 19: adds the ENTSO-E coverage columns; needs the Eurostat snapshot, by default the newest under `benchmark_inputs/eurostat/nrg_bal_peh/`, else `--eurostat`, and stops on a scan without the reported hours);
4. `build_release_archives.py` (stops if a series has no split or a factor file has no split columns, `--allow-no-split` for an old root; from step 19 it also stops without `$ROOT/qa/factor_qa_annual.csv` with the coverage columns, `--qa-table`, and copies it into the release).

A scan of the loss root compared with factors of the run's root flags every wind row with `factor_differs_from_series` (ratio 0.90), so the two cannot be mixed unnoticed. `rule1_checksums.py` and `verify_release.py` treat the wind grid variables as fixed between releases, so they report the 10 % as a change. Compare the loss root with its source through `WIND_LOSSES.json` instead.

### As-built grid: `scripts/build_asbuilt_grid.py` (step 25)

A second 5.5 km grid with the **as-built fleet of the month**, built after the run from the loss root's internal per-farm files. It has the fixed grid's grid, time axis, variables, units, chunking and compression. Method, restricted-source rule and the leakage argument: [docs/asbuilt_grid.md](docs/asbuilt_grid.md). It is released as a separate yearly zip, `CERFRES_Europe_hourly_asbuilt_grid_{year}_v{version}.zip` (one file, `{year}_asbuilt_grid_uncalibrated.nc`), so the other zips do not grow. The per-farm files and `asbuilt-grid-internal/` never enter a zip.

Order after a run (step 26; `$L` is the loss root, which also holds the as-built grid and the adjusted series):

```bash
L=$ROOT-losses10
python scripts/apply_wind_losses.py ...                                              # the loss root (README above)
python scripts/build_asbuilt_grid.py inputs --source-root $L --out-root $L           # fleet table, area cells, merge map: about 3.5 min, 9 GB
python scripts/adjust_restricted_series.py --root $L --workers 2                     # adjusted country series: about 90 s for 132 months
python scripts/build_factor_qa.py scan --series-root $L/country-aggregated-production-adjusted --out $L/qa/factor_scan.csv
python scripts/regenerate_factors.py --source ... --scan $L/qa/factor_scan.csv --out $L/correction_factors ...
python scripts/build_factor_qa.py annual --scan $L/qa/factor_scan.csv --factor-set $L/correction_factors --out $L/qa/factor_qa_annual.csv ...
python scripts/build_asbuilt_grid.py build  --source-root $L --out-root $L --workers 4   # 3-6 min and 1.3 GB per month and worker
python scripts/verify_release.py --source-root $L --target-root $L --asbuilt-root $L --asbuilt-only --out-prefix $L/qa/asbuilt_verify
python scripts/build_release_archives.py --root $L --out $RELEASE --version $VERSION --asbuilt-grid
```

- **Refused:** a root without `WIND_LOSSES.json`, or an input file whose wind lacks the loss (the loss is never applied here). Also refused: per-farm files from another run or other register snapshots than the fleet table; a farm whose rows are not in the table with its capacity; NaN or negative input.
- **Wind:** each farm's series split over its rows' cells by capacity (`--wind-placement rows`, the default; `centroid` puts the farm at its centroid). In December 2025, where both fleets are the same, the hourly Σ|as-built − fixed| / Σ fixed over the cells without restricted rows is 0.72 % onshore and 0.17 % offshore with rows, and 12.3 % and 25.3 % with centroid.
- **Restricted rows (ENS):** never at their own cells. Each zone's restricted output by type is spread over the published cells with weights fixed in time (docs/asbuilt_grid.md).
- **Step 26, restricted sources:** published cells hold at least 3 restricted *sites* (farms or register sites, each counted once) per cell and type. The runs up to the 1.3.0 production run counted register rows; `inputs` writes the merge to the site rule (internal `asbuilt-grid-internal/restricted_merge.json`), the as-built grid uses the merged cells, and `build_release_archives.py` merges the yearly fixed grid's wind variables (sums per zone, type and hour unchanged) and refuses a year without the merge. `scripts/adjust_restricted_series.py` writes the released country series (`country-aggregated-production-adjusted/`): where a zone's as-built minus 2025-fleet wind of one type would consist of one or two restricted sites and no open farm, those sites count as in operation in that month. The factors, the factor QA table and the as-built grid are computed from these series; the release refuses unadjusted series and factors not computed from them. The model's series stay in `country-aggregated-production/` for validation and the benchmark. The Danish as-built series are therefore slightly approximate in a few months.
- **Resumable:** a month that exists is kept. Each file is written to a temporary file and renamed. Months run in parallel (`--workers`, at most 4).
- **Checks:** after each month, the grid sum per hour and variable is compared with the areas' as-built country series, within max(5 MW, 10⁻⁴ × value); no NaN, no negative value. The checks go to `asbuilt-grid-internal/checks/`, and `build_release_archives.py --asbuilt-grid` releases only years whose months all passed.
- **Cost (step 25 test):** 2.5–5 min and about 1.3 GB per month and worker; about 220 MB per month for 2025.

### Benchmark against other datasets: `scripts/benchmark_datasets.py`

This script compares CERFRES with PECD 4.2, EMHIRES and Renewables.ninja against ENTSO-E's observed generation, as true capacity factors under fixed rules. CERFRES has two rows: uncorrected (with the 10 % wind loss), and calibrated per country, technology and calendar month on the other years 2015–2025 (test year excluded). From step 18 there are two tables: the main table (uncorrected CERFRES, PECD, EMHIRES, Ninja, over their common countries and hours) and the calibrated table (all rows, the calibrated one included, over their common countries and hours); PV capacity factors use official DC capacity by the step 18 rule. These benchmark factors are not the released ones (those are per year and month, from the same month). It writes CSV and LaTeX tables, figures and a `RULES.md` to an output folder outside the repository. `scripts/fetch_pecd.py` downloads the PECD 4.2 input. Rules, outputs and the commands for the final tables: `docs/benchmark.md`.

```bash
python scripts/benchmark_datasets.py --year 2015 --cerfres-root <run root> --out-dir <new folder> --paper-check --steps
```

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
├── entsoe_coverage.py                     # Step 19: ENTSO-E coverage against Eurostat and the derived invalid periods
├── wind_losses.py                         # Steps 17-18: the fixed 10 % wind loss (WIND_OTHER_LOSSES), its attributes, and the onshore/offshore split
├── requirements.txt                       # Python dependencies
├── CHANGELOG.md                           # Changes and known issues per release
├── scripts/
│   ├── weather_energy_monthly.py          # Main script: runs the model for one month
│   ├── run_pipeline.py                    # From 1.3.0: restartable run over many months (resume, out-of-memory retries, two nodes)
│   ├── validate_offshore_wind_output.py   # Validates offshore wind output files
│   ├── build_factor_qa.py                 # QA tables of the factors, from series and ENTSO-E files
│   ├── build_entsoe_coverage.py           # Step 19: data/entsoe_coverage*.csv/json and data/invalid_observations.csv
│   ├── regenerate_factors.py              # Rewrites factor files without simulating
│   ├── regenerate_distributed_grid.py     # Rewrites grid files without simulating (only with the utility profile, config.PV_DISTRIBUTED_PROFILE = "utility")
│   ├── verify_release.py                  # Compares a new dataset with the previous one
│   ├── rule1_checksums.py                 # Checksums of the protected grid variables
│   ├── apply_wind_losses.py               # Steps 17-18: new root with the 10 % wind loss applied to a finished run, and the onshore/offshore split of the country series
│   ├── benchmark_datasets.py              # Steps 16-18: benchmark against PECD 4.2, EMHIRES and Ninja (docs/benchmark.md)
│   ├── export_validation_archive.py       # Validation archive: simulated Norwegian farm series and benchmark scores, without restricted capacities
│   ├── fetch_pecd.py                      # Step 16: downloads PECD 4.2 from the CDS
│   ├── build_release_archives.py          # Builds the yearly zips; from 1.3.0 also copies the official capacity tables and their README (data/official_capacity_README.md); from step 19 the coverage files and qa/factor_qa_annual.csv
│   ├── build_validation_zip.py            # validation.zip of a release: observations, simulated Norwegian farms and benchmark scores
│   ├── build_input_archive.py             # Input data that may be redistributed (trackers, registers, population, zones) as two zips; --check compares the farm tables made from them with the originals
│   ├── combine_solar_tracker.py           # Puts GEM's solar tracker together again from the two parts in those zips
│   └── publish_zenodo.py                  # Uploads a release to drafts on Zenodo (see "Publishing a release"); never publishes
├── notebooks/
│   ├── complementarity_analysis.ipynb     # Analysis of wind/solar complementarity across Europe
│   └── validation.ipynb                   # Model validation against ENTSO-E actual generation
├── docs/
│   ├── benchmark.md                       # Steps 16-18: benchmark rules, outputs and the commands for the final tables
│   ├── fleet_sources.md                   # From 1.3.0: farm-list sources per country, licences, scaling to official totals (e.g. Italy's CERFRES estimate wind rows) and their checks
│   └── zenodo_description_v*.html         # Dataset descriptions for the Zenodo records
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
| `wind_power_mw_onshore`, `wind_power_mw_offshore` | As-built onshore and offshore wind; they add up to `wind_power_mw` (from 1.3.0, step 18; written by `scripts/apply_wind_losses.py`, so only in a root with the wind loss and in the release) |
| `wind_power_mw_2025` | Fixed 2025 fleet |

**Time labels (UTC).** Wind at label t is the instantaneous CERRA wind at valid time t. Solar at label t is the mean over the hour [t, t + 1 h), so the label is the start of the hour, as in ENTSO-E's data (CERRA's radiation at valid time t covers the hour ending at t; the model shifts it by one hour). The attribute `wind_time` says the same.

**Solar thermal (from 1.3.0, step 14).** GEM's "Solar Thermal" rows (2.44 GW in operation in December 2025: Spain 2 410 MW, Italy 10 MW, France 9.9 MW, Denmark 5.5 MW) are modelled as concentrating solar power: DNI / 900 W/m² × capacity, capped at the capacity, with the DNI on the aperture of a north-south parabolic trough (DNI × cos θ, step 15; the towers PS10, PS20 and Gemasolar take the DNI as it is) (`config.PV_SOLAR_THERMAL_MODEL = "csp"`; `"pv"` models them as PV, as up to step 13). The model has **no thermal storage**, so it gives no output after sunset, and no collector losses besides the incidence angle, so it is still too high in winter. They count in `pv_power_mw` but not in the official PV totals the model matches (official PV series hold no solar thermal). ENTSO-E's Spanish "Solar" includes solar thermal.

### Grid files

`{mm}_{year}_pv_wind_grid.nc` has dimensions `(time, y, x)`. All variables are in MW and describe the **fixed 2025 fleet** in every year, so differences between years come from the weather. In the yearly release zips the months of a year are joined into `{year}_grid_uncalibrated.nc` (up to 1.2.0 named `{year}_per_farm_uncalibrated.nc`; it never held series of individual farms).

| Variable | Content |
|---|---|
| `wind_power_mw_onshore` | Onshore wind |
| `wind_power_mw_offshore` | Offshore wind |
| `pv_power_mw` | Geo-located PV farms |
| `pv_power_mw_distributed` | Distributed PV |

For each area and hour, `pv_power_mw` plus `pv_power_mw_distributed` adds up to `pv_power_mw_2025`. Grid-wide this holds within 5 MW or 0.01 %, whichever is larger; the difference comes from float32 storage. Cells near a border can hold output from both countries, so it cannot be checked cell by cell for one country.

Distributed (rooftop) PV (from 1.3.0, step 13 addendum) is placed by population (WorldPop 2026) and has its own profile: a fixed system facing the equator at the population-weighted centre of each 0.5° box, so each populated cell carries its box's profile. Its tilt is 35° (step 14, `config.PV_ROOFTOP_TILT_DEG`; in the step 13 addendum |latitude| − 5°). **The tilt is an assumption**: no open source gives rooftop tilts per country. It is recorded in the attribute `rooftop_tilt_deg`. Up to 1.3.0's step 13 it carried the profile of the country's utility farms. The zones of Denmark, Norway and Sweden take their share of the country's distributed PV by population and spread it over their own cells; before, Danish and Swedish zones were spread over the whole country.

The as-built fleet has its own grid, released as a separate zip per year (see `docs/asbuilt_grid.md`).

### Correction factors

`correction_factors/{year}/{mm}_{year}_pv_wind_country_factors.csv` has the columns `Area`, `PV_Factor`, `Wind_Onshore_Factor`, `Wind_Offshore_Factor`, `Wind_Factor`, `PV_Status`, `Wind_Onshore_Status`, `Wind_Offshore_Status` and `Wind_Status` (from 1.3.0, step 18; before: `Area`, `PV_Factor`, `Wind_Factor`, `PV_Status`, `Wind_Status`). In the yearly zips, the months are joined in order without a month column, with 47 rows per month.

| Column | Applies to | Computed from |
|---|---|---|
| `PV_Factor` | `pv_power_mw` | ENTSO-E "Solar" |
| `Wind_Onshore_Factor` | `wind_power_mw_onshore` | ENTSO-E "Wind Onshore" |
| `Wind_Offshore_Factor` | `wind_power_mw_offshore` | ENTSO-E "Wind Offshore" |
| `Wind_Factor` | `wind_power_mw` (total) | ENTSO-E onshore + offshore |

Every factor is per area, technology and month of each year: the ratio of observed to modelled energy over the month's hours where both exceed 1 MW and the hourly ratio is within ±20 % of the month's median ratio (`functions.get_correction_factor`; with 10 kept hours or fewer, the plain ratio of the sums). Wind is compared with the ENTSO-E hour ending at the series time. The modelled series is the as-built series with the loss, PV including distributed PV.

**Correcting total wind:** `Wind_Onshore_Factor × wind_power_mw_onshore + Wind_Offshore_Factor × wind_power_mw_offshore`, or `Wind_Factor × wind_power_mw`. The two agree closely but not exactly where the onshore and offshore factors differ (2021–2025 test: the corrected monthly total within 2 % in every area). Apply a status's rule (below) to each part.

| Status | Meaning | Value |
|---|---|---|
| `observed` | Calculated from ENTSO-E generation and the as-built series | The factor |
| `historical_fallback` | No usable ENTSO-E data for this month (1995–2014; the UK from June 2021); recency-weighted mean of the area's usable factors for the same calendar month | The fallback |
| `combined_observation` | Onshore/offshore only: the area has both modelled onshore and offshore wind, but ENTSO-E reports one type only (offshore under onshore, or not at all) | The combined `Wind_Factor` of the month, for both parts |
| `few_observations` | Onshore/offshore only: 10 hours or fewer kept by the ±20 % rule | The plain ratio of the month's sums; not used for the fallback |
| `no_observation` | ENTSO-E has too little data for this month; for fallback months: the area has no usable factor in at least one calendar month (from 1.3.0, step 19: a fallback needs at least one full year) | Placeholder 1.0; do not treat it as "no bias" |
| `no_modelled_fleet` | The modelled as-built fleet of the type is empty (for offshore: areas without offshore wind) | Placeholder 0.0 or 1.0; do not apply it, because 0.0 gives zero generation |
| `invalid_observation` | ENTSO-E data exist but do not describe the area's generation: `data/invalid_observations.csv` (from 1.3.0, step 19; PV and wind, see "ENTSO-E coverage" below) | The fallback of the calendar month (from usable months), else 1.0; not the calculated factor. Do not treat it as observed |

The fallback uses `observed` months; for the onshore and offshore factors also `combined_observation` months. `invalid_observation` months never count. Its weights rise linearly with the date. From 1.3.0 (step 19) a fallback is made only where every calendar month has at least one usable factor (`factor_history.MIN_FALLBACK_CALENDAR_MONTHS` = 12, i.e. at least one full year). Otherwise every fallback month of the area and technology is 1.0 with `no_observation`, never a silent 1.0. This applies to Netherlands PV and wind, Romania, Hungary, Moldova and SE1–SE4 PV, and Bosnia and Herzegovina wind (every month invalid or nearly so). It also applies to Cyprus PV, NO1 PV and Ukraine (fewer than 12 calendar months observed). The onshore and offshore fallback follows the combined one with one difference: `no_modelled_fleet` for a type is decided by that type's 2025 as-built energy, so an area without offshore wind gets `no_modelled_fleet` for offshore in every year. The factors are reproducible from the released files: `build_factor_qa.py scan` on the released series and the ENTSO-E files, then `regenerate_factors.py`.

**The value of an invalid month.** An `invalid_observation` month carries the fallback of its calendar month, the same value a 1995–2014 month of that area gets, or 1.0 where there is no fallback. It never carries the factor calculated from the incomplete ENTSO-E data, which would be about 0.3 for Austria and close to 0 for Dutch PV. A user who ignores the status therefore applies a plausible factor, never one that removes most of the generation. The calculated factor is kept in `qa/factor_qa_annual.csv` (`factor_calculated_median`).

Observation windows run from January 2015 to December 2025, except for the UK. ENTSO-E has no complete per-type UK generation after May 2021, so all UK factors from June 2021 are `historical_fallback`, built from January 2015 to May 2021.

### Using the factors

- **Factors belong to the as-built fleet.** They are calibrated on the as-built series and do not transfer to the `_2025` fleet.
- **Factors absorb capacity gaps as well as bias.** A factor near 1 does not mean the output per MW is right. It can be a capacity gap cancelling a per-MW bias.
- **Uncalibrated series divided by capacity are not observed capacity factors.** For 2024:

| Wind, 2024 | Modelled as-built output over modelled capacity | ENTSO-E generation over ENTSO-E capacity |
|---|---|---|
| Germany | 43 % | 23 % |
| Netherlands | 59 % | 22 % |

- **Wake losses (from 1.3.0, step 13).** With `--wind-wakes jensen` (the default) each farm's power curve is multiplied by its wake efficiency (Jensen/Katic, its turbines on a square grid 8.6 rotor diameters apart, uniform wind rose; `wind_model.py`). The files' attribute `wind_wakes` says which was used. A farm's turbine count is the register's, else capacity / the register's turbine rating, else capacity / the typical rating of the row's build-year class (`data/wind_turbine_typical.csv`, step 13 addendum). The modelled losses are lower than published offshore wake losses (a known limitation of the uniform rose and fixed spacing; not tuned). Curtailment is not modelled, and `wake_loss_factor` stays 1.0 in the run. Availability and electrical losses are a fixed 10 % applied after the run (step 17, `scripts/apply_wind_losses.py`). A root written by that script has the attribute `wind_other_losses`, and its wind factors are the run's / 0.90.
- **Observed factors reproduce ENTSO-E monthly energy closely, not exactly.** Multiplying an area's as-built series by an `observed` factor gives about the ENTSO-E generation of that month; hours outside ±20 % of the month's median ratio (outages, curtailment, reporting gaps) do not enter the factor. The QA column `published_over_series_factor` compares each factor with one recomputed from the series, and is 1 except for Croatia wind in February 2025 (0.15 %). The v1.1 factors came from an earlier run and do not have this property; see [CHANGELOG.md](CHANGELOG.md).
- **Check the QA table before using a factor.** `qa/factor_qa_annual.csv` lists factor, modelled energy, ENTSO-E energy and as-built capacity per area, technology and year, with implausible values flagged. From 1.3.0 (step 19) it is part of the release and has the ENTSO-E coverage columns described below. The released copy leaves out `asbuilt_capacity_mw`, `modelled_cf` and `entsoe_cf_on_modelled_capacity`. The as-built capacity follows official totals, some of which may not be redistributed (Terna, ENTSO-E NGC), and the two capacity factors would give it back.

### ENTSO-E coverage (step 19)

ENTSO-E does not report all generation in every country. A factor calibrated on incomplete data multiplies the series down by the missing share. The coverage compares ENTSO-E's annual generation with Eurostat's.

- **Columns** (`qa/factor_qa_annual.csv`, 2015–2025; `data/entsoe_coverage.csv` per area, technology and year): `coverage` is `ok`, `low`, `high`, `no_eurostat` or `no_entsoe`, and `coverage_ratio` is ENTSO-E / Eurostat. `low` and `high` mean outside 1 ± 0.2 (`entsoe_coverage.COVERAGE_TOLERANCE`). This is the same limit and the same function as the benchmark's usability rule for calibrated rows.
- **Eurostat:** `nrg_bal_peh` (gross electricity production by plant type), indicator GEP. Wind is RA300, PV is RA420 and solar thermal is RA410. The snapshot of 2026-12-20 was updated by Eurostat on 2026-12-17 (doi:10.2908/NRG_BAL_PEH, CC BY 4.0); its path and SHA-256 are in `data/entsoe_coverage.json`. Eurostat is national and has total wind only (the API gives no onshore/offshore split). So the zones of Denmark, Norway and Sweden get the country's ratio (the sum of the zones over Eurostat), and `Wind`, `Wind Onshore` and `Wind Offshore` all get the total-wind ratio. A missing Eurostat value or a 0 gives `no_eurostat`: a Eurostat 0 is never taken as real generation. Åland has no Eurostat value.
- **Hours:** ENTSO-E's energy is summed over the hours it reports and scaled to the full year (energy × hours of the year / reported hours). The column `entsoe_reported_share` gives the reported share. With fewer than half the hours reported (zones: the country's share) the year is `no_entsoe`, because scaling a few hours to a year says nothing about coverage (Croatia wind 2018: 0.01 % of the hours).
- **Invalid rule** (fixed before its effect on the factors was looked at; `entsoe_coverage.derive_invalid_periods`, applied the same way to every area and technology). `low` in 3 or more consecutive years makes those years invalid. Any year that is not `low` (`ok`, `high`, `no_eurostat`, `no_entsoe`) breaks the run. The period is extended to the following years without Eurostat data only while ENTSO-E still reports at least half the hours and its scaled energy stays below 0.8 × the last Eurostat value, i.e. ENTSO-E shows no sign that the reporting changed. `high` years are listed in `data/entsoe_coverage_high.csv` and are never marked. The three hand entries (Netherlands PV from October 2018, Switzerland PV 2015–2019, Austria PV 2019–2023) are merged with the derived periods. The result is `data/invalid_observations.csv`, with the source, the low years, the extension and the ratio range of each entry. A `Wind` entry applies to `Wind_Factor`, `Wind_Onshore_Factor` and `Wind_Offshore_Factor`.
- **Rebuild:** `python scripts/build_entsoe_coverage.py --out-dir DIR` (ENTSO-E files, the Eurostat snapshot under `benchmark_inputs/eurostat/nrg_bal_peh/`). Copy the four outputs into `data/` to change the list.

## Publishing a release

After `scripts/build_release_archives.py` and `scripts/export_validation_archive.py`, on the machine that holds the release folder:

```bash
python scripts/build_validation_zip.py                    # validation.zip in zenodo-upload-v{version}/
python scripts/publish_zenodo.py plan --record main       # files and sizes, and the same for asbuilt

read -rs ZENODO_TOKEN && export ZENODO_TOKEN              # scopes deposit:write and deposit:actions
python scripts/publish_zenodo.py create --record main     # new version of the dataset, prints page and reserved DOI
python scripts/publish_zenodo.py create --record asbuilt  # record of the as-built grid
# On each draft's page: "Manage storage", assign what plan asks for
python scripts/publish_zenodo.py upload --record main     # repeat to continue after an interruption
python scripts/publish_zenodo.py upload --record asbuilt
python scripts/publish_zenodo.py metadata --record main
python scripts/publish_zenodo.py metadata --record asbuilt
python scripts/publish_zenodo.py check --record main
python scripts/publish_zenodo.py check --record asbuilt
```

Then review the drafts and publish them on their web pages. `--record full` puts everything into one record instead. The script never publishes, and it changes nothing in published versions.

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
