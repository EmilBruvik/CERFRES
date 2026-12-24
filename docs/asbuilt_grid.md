# As-built 5.5 km grid (step 25)

The released grid (`per-farm-production/{y}/{mm}_{y}_pv_wind_grid.nc`, yearly `{year}_grid_uncalibrated.nc`) holds the
**fixed 2025 fleet** in every month. `scripts/build_asbuilt_grid.py` writes a second grid with the **as-built fleet of the
month**: `asbuilt-grid/{y}/{mm}_{y}_asbuilt_grid.nc`, released as `CERFRES_Europe_hourly_asbuilt_grid_{year}_v{version}.zip`
(one file, `{year}_asbuilt_grid_uncalibrated.nc`). The grid, time axis, variables, units, chunking (24 × 34 × 67) and
compression (zlib 4, shuffle) are those of the fixed grid; the file is built from its skeleton
(`regenerate_distributed_grid.create_skeleton`).

## Inputs

- The run's internal per-farm files of a root with the fixed wind loss (`scripts/apply_wind_losses.py`):
  `per-farm-series/{y}/{mm}_{y}_wind_farms.nc` (as-built series per farm, `wind_farms.farm_groups`) and
  `{mm}_{y}_pv_farms.nc` (as-built series per utility row, times its TZ-scaling multiplier; as-built distributed PV per
  area). They are never released (`build_release_archives.INTERNAL_FOLDERS`).
- The fixed grid and the country series of the same root.
- `inputs` (once): the run's wind fleet table (`load_wind_tracker()`, as `WindCalculator` loads it), with each row's own
  cell and published cell, the distributed-PV cells of each area as the run computes them (WorldPop rasters,
  `pv_rooftop.area_rooftop`) and the 2025 utility-PV cells of each area (`load_pv_tracker`, `select_pv_fleet`,
  `in_pv_fleet_2025`). Written to `asbuilt-grid-internal/` (internal, never released).

Checks, each refusing the month: the root has `WIND_LOSSES.json`; the per-farm wind file, the fixed grid and the series
carry `wind_other_losses_factor` and `other_losses` on their wind variables, with one factor (the loss is **never
applied** here, so it cannot be applied twice); the per-farm files and the fixed grid come from one run
(`cerfres_git_commit`) and read the register snapshots of the fleet table; every farm's `register_ids` are rows of the
table and their capacity is the farm's; the grid coordinates are the table's; time axes are equal; no NaN or negative
input; no restricted solar row; distributed PV on the population profile.

## Method

| Variable | As-built content |
|---|---|
| `wind_power_mw_onshore`, `wind_power_mw_offshore` | Each farm's as-built series split over its rows' own cells by row capacity; type and area of the farm (as the country series' split) |
| `pv_power_mw` | Each utility row in operation in the month at its own cell, as stored (multiplier already in) |
| `pv_power_mw_distributed` | Fixed grid's cell value × (area's as-built / 2025 distributed PV) in each hour |

**Wind placement.** Rule fixed before computing: the placement with the smaller hourly
Σ|as-built − fixed| / Σ fixed over the cells without restricted rows (onshore and offshore) in December 2025, when
the as-built fleet is the fixed fleet, wins. Rows: onshore 0.72 %, offshore 0.17 %; centroid: 12.3 % and 25.3 %. Rows
is the default (`--wind-placement rows`). What remains is the split by capacity: the rows of one farm share its
average weather and wakes.

**Distributed PV.** The 2025 distributed PV of an area is the run's own residual, `pv_power_mw_2025` minus the area's
2025 utility (from the fixed grid's cells of the area's 2025 rows), at least 0. A cell of one area keeps the fixed
grid's profile, scaled by the area's ratio. A cell shared by two areas (border cells: 3 664 cells, 2.5 % of the fixed
distributed energy in December 2025) is split between them: first by population weight × the area's output per weight
in its other cells, then fitted (30 IPF iterations) so that each area's parts add up to its 2025 total and each cell's
to the fixed value. Where an area's 2025 distributed PV is zero in an hour (or always, for an area with as-built but no
2025 distributed PV), its as-built distributed PV is spread by population weight. Each area's cells therefore sum to
its as-built distributed PV in every hour.

**The ratio as-built / 2025 is constant in time.** In January 2015, July 2015 and December 2025 its relative range over
the hours (with 2025 output above 1 % of the area's peak) is at most 0.05 % in every area (`distributed.ratio` in
`asbuilt-grid-internal/checks/`). The grid therefore keeps each cell's rooftop profile and scales it. An earlier
version estimated the 2025 area totals from the grid alone (border cells split by population). With that estimate the
ratio varied by up to 20 % (Luxembourg), 14 % (Netherlands) and 12 % (Austria), so the exact totals are used.

In December 2025 the as-built and fixed fleets differ only in solar: the fixed 2025 fleet also keeps operating
utility rows without a date, the as-built fleet does not. As-built utility solar is 4.1 % below the fixed grid's and
distributed PV 3.8 % above (`pv_power_mw` + `pv_power_mw_distributed`: −0.04 %). This is the run's definition, not
the grid's.

## Restricted sources

Rows of sources whose per-farm data may not be redistributed (`fleet_sources.restricted_mask`; in 1.3.0 the ENS
register, Denmark) are never placed at their own cells, and no released file may show the output of one or two such
farms on its own.

**Counting unit: the site.** Rules on restricted farms count *sites*. A site joins the farm of the model
(`wind_farms.farm_groups`) with every other farm that shares a register site key (for ENS the park number), so one
site is never counted twice, even where the register's phases of one site form separate farms of the model
(`fleet_sources.restricted_sites`).

**Fixed 2025 grid.** Every published cell must hold at least k = 3 (`config.PUBLISH_MIN_RESTRICTED_SITES`) restricted
sites of the 2025 fleet per installation type. A cell below that is merged into the nearest published cell of the
same zone and type that has at least k. A zone and type with fewer than k sites in all are merged across the
country's zones, and a country and type with fewer than k sites stops the build (`fleet_sources.published_cells`,
unit "sites"). The runs up to the 1.3.0 production run counted rows (register phases). Their monthly files are not
rewritten: when `build_release_archives.py` joins a year, it moves the whole value of each such cell into its target
cell, in the wind variables only (`restricted_merge`). The energy per zone, type and hour is unchanged. The yearly file
records the rule in its attributes, and a release without the merge, or with a merge map of another fleet table, is
refused. Runs with the new rule need no merge.

**As-built grid.** A farm with any restricted row goes **whole** into the pool of its zone and installation type.
Each pool's hourly output is spread over the merged published cells with weights **fixed in time**: the cell's share
of the pool's restricted 2025 capacity. A zone and type with as-built restricted output but no restricted 2025
capacity (farms retired before 2025) is spread over the zone's whole 2025 fleet of that type by capacity; with no
2025 capacity of that type in the zone, the build stops. Restricted solar rows would stop the build.

**Zone series.** The as-built and 2025-fleet series cover the same hours, so their difference is the output of
the farms not yet built or already retired. In a month where, for a zone and type (onshore, offshore), that
difference would consist of one or two restricted sites and no open farm, those sites count as in operation: the
zone's as-built value of that type equals its 2025-fleet value in that month, in both directions (not yet built,
already retired). The cases are found at build time from the fleet table (`scripts/adjust_restricted_series.py`);
no list of them is kept in the repository or the release. The adjusted series are written to a derived folder, the
model's series stay as they are, and the files record the rule (not the cases) in their attributes. Correction
factors, the factor QA table and the as-built grid's pools are computed from the adjusted series, and the release
build refuses unadjusted series. The Danish as-built series are therefore slightly approximate in a few months
(commissioning or retirement shifted by up to a few months). Where the adjustment would change a zone's as-built wind
energy in a month by more than 2 %, it is not applied, and the release build stops until a rule for such months is
chosen.

### Can the grids, the series and the open registers reveal a restricted farm?

- **As-built grid.** In every cell of a pool the restricted output is the same series R(t) times a constant. The grid
  therefore adds only R(t), the zone's hourly restricted output by type (in a zone where every wind row is
  restricted, this is the zone's released as-built series by type), and the weights. The weights are fixed in time
  (so they carry no dates), and each covers at least k sites.
- **Fixed grid.** Each published cell holds at least k restricted sites, so no cell is the output of one or two
  farms.
- **As-built minus fixed grid.** Cell by cell, this mixes the 2025 output of a cell's sites with the zone total. It
  does not isolate a farm.
- **Zone series, their onshore/offshore split, and the 2025 fleet by type from the fixed grid.** After the
  adjustment, their difference never consists of one or two restricted sites alone. Correction factors and the QA
  table are computed from the adjusted series, so observed / modelled output does not give the original back.
- **Open registers.** For restricted sources they hold no rows of the fleet. Registers that publish their own data
  (ENS does) make capacity, location and dates public at the source; what our terms forbid is redistributing the
  register's per-farm data, including per-farm series built from it.

## Verification

Per month and hour (`verify`, also run after each build and by `verify_release.py --asbuilt-root`): the grid sum of
`wind_power_mw_onshore`, `wind_power_mw_offshore` and `pv_power_mw` + `pv_power_mw_distributed` equals the sum over
areas of the adjusted as-built country series (`country-aggregated-production-adjusted/`, step 26). `pv_power_mw` and `pv_power_mw_distributed` also equal the per-row and per-area
sums of the per-farm PV file. Tolerance: max(5 MW, 10⁻⁴ × the value) per hour (float32), as `verify_release`. No NaN and
no negative value. The result is written to `asbuilt-grid-internal/checks/{y}/{mm}_{y}_checks.json`;
`build_release_archives.py --asbuilt-grid` releases a year only if every month passed and all months come from one
build.

## Order of steps after a run (step 26)

1. `apply_wind_losses.py`: the loss root.
2. `build_asbuilt_grid.py inputs`: the fleet table with sites, the run's and the merged published cells, and the
   merge map (internal).
3. `adjust_restricted_series.py`: the adjusted country series, from the model's series and the fleet table.
4. `build_factor_qa.py scan` of the adjusted series, `regenerate_factors.py`, `build_factor_qa.py annual`: factors
   and the factor QA table from the adjusted series.
5. `build_asbuilt_grid.py build`: the as-built grid, summing to the adjusted series.
6. `verify_release.py`, then `build_release_archives.py`, which merges the yearly fixed grid and refuses
   unadjusted series, factors not computed from them, and grids without the merge.

Validation and the benchmark read the model's series (`country-aggregated-production/`) and the internal per-farm
files, which are not released.
