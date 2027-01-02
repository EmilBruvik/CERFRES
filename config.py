"""
set DATA_ROOT to the root of your local data directory.
All dataset paths are derived from DATA_ROOT.
"""

from pathlib import Path

#set this to the directory that contains your CERRA, Solar_data, Wind_data,
DATA_ROOT = Path("/Data/gfi/vindenergi/nab015")

#the CERFRES version the code makes, recorded in every month file (provenance.py; step 14)
CERFRES_VERSION: str = "1.3.0"

#input: CERRA weather reanalysis
CERRA_MULTI_LEVEL_DIR  = DATA_ROOT / "CERRA_multi_level"   # {year}/cerra_{year}_multi_level_{month}.nc
CERRA_SINGLE_LEVEL_DIR = DATA_ROOT / "CERRA_single_level"  # {year}/reanalysis-cerra-single-levels-{month}-{year}-time{n}.nc

#input: Global Energy Monitor asset trackers
SOLAR_TRACKER_CSV             = DATA_ROOT / "Solar_data" / "Global-Solar-Power-Tracker-February-2026.csv"
SOLAR_TRACKER_DISTRIBUTED_CSV = DATA_ROOT / "Solar_data" / "Global-Solar-Power-Tracker-February-2026-Distributed.csv"
SOLAR_POPULATION_DIR          = DATA_ROOT / "Solar_data" / "population_distribution"
WIND_TRACKER_CSV       = DATA_ROOT / "Wind_data" / "Global-Wind-Power-Tracker-February-2026.csv"
WIND_TRACKER_BELOW_CSV = DATA_ROOT / "Wind_data" / "Global-Wind-Power-Tracker-February-2026-Below_Threshold.csv"

#input: ENTSO-E actual generation. 2025 was downloaded again on 23 December 2026 (scripts/fetch_entsoe_generation.py):
#the files of December 2025 lacked data in October-December, and ENTSO-E has revised values since. The other years
#are links to the files in AggregatedGenerationPerType, which the 1.3.0 production run read
ACTUAL_GENERATION_DIR = DATA_ROOT / "Actual_Generation" / "AggregatedGenerationPerType_2026-12-23"

#input: bidding-zone polygons from entsoe-py 0.6.18 (field zoneName: NO_1 ... SE_4)
BIDDING_ZONES_GEOJSON = (
    DATA_ROOT / "pypsa-eur" / "data" / "bidding_zones_entsoepy" / "archive" / "v0.6.18"
    / "bidding_zones_entsoepy.geojson"
)

#input: NVE's list of Norwegian wind power plants in operation (';', latin1, decimal commas);
#used only by tests and QA, never by the simulation
NVE_WIND_PLANTS_CSV = DATA_ROOT / "pypsa-eur" / "data" / "NVE_data" / "wind_power_plants_in_operation.csv"

#repository data: wind tracker rows removed as tracker errors, and corrections of start year and
#status applied before that (see wind_fleet.py)
WIND_FLEET_EXCLUSIONS_CSV = Path(__file__).resolve().parent / "data" / "wind_fleet_exclusions.csv"
WIND_FLEET_CORRECTIONS_CSV = Path(__file__).resolve().parent / "data" / "wind_fleet_corrections.csv"
#repository data: farms an openly licensed register lists and GEM lacks (step 7b: Castilla y León and
#Navarra), appended to a GEM country's fleet before the regional scaling (wind_fleet.read_additions)
WIND_FLEET_ADDITIONS_CSV = Path(__file__).resolve().parent / "data" / "wind_fleet_additions.csv"

#farm list per country: country (tracker name) -> registered source name (fleet_sources.WIND_LOADERS,
#fleet_sources.PV_LOADERS). A country that is not listed uses GEM. See docs/fleet_sources.md.
WIND_FLEET_SOURCES: dict[str, str] = {"Germany": "mastr", "France": "georisques", "United Kingdom": "repd",
                                      "Sweden": "vbk", "Denmark": "ens", "Norway": "nve"}
#commissioning period by which register turbines are grouped into wind phases (MaStR, ENS;
#fleet_mastr.assign_phases): "month" (step 12: each turbine counts from its own commissioning month)
#or "year" (v1.3.0: a farm's turbines of one year all counted from the first one's date)
WIND_PHASE_PERIOD: str = "month"
#turbine model of the wind power calculation (wind_model.py; step 12): "register" (each row's hub
#height and specific power, from its register where it has real values, else the typical value of
#its build-year class, data/wind_turbine_typical.csv) or "start-year" (v1.3.0: reference turbine
#and hub height from functions.map_turbine_model alone). weather_energy_monthly.py --wind-turbines
#overrides it.
WIND_TURBINES: str = "register"
#typical hub height and specific power per build-year class and onshore / offshore, pooled from the
#register rows of the modelled European countries (scripts/build_turbine_typical.py)
WIND_TURBINE_TYPICAL_CSV = Path(__file__).resolve().parent / "data" / "wind_turbine_typical.csv"
#rotor from turbine rating and hub from rotor, per build-year class and onshore / offshore, fitted on
#the same register rows (step 13; scripts/build_turbine_typical.py): for rows with a turbine rating
#but no rotor (REPD, the United Kingdom). None or a missing file: step 12's rule (typical values)
WIND_TURBINE_RELATIONS_CSV = Path(__file__).resolve().parent / "data" / "wind_turbine_relations.csv"
#wake losses in the wind model (wind_model.py, wind_farms.py; step 13): "jensen" (Jensen/Katic wakes
#per farm, as the NVE runs of the NO-reservoir study) or "none" (step 12). weather_energy_monthly.py
#--wind-wakes overrides it.
WIND_WAKES: str = "jensen"
#per-farm wind series per month (internal, not released: they hold register-derived per-farm values,
#ENS among them, that must not be redistributed): {output root}/per-farm-series/{year}/
#{mm}_{year}_wind_farms.nc (step 13). weather_energy_monthly.py --no-farm-series turns it off.
WIND_FARM_SERIES: bool = True
#(REPD is used for UK wind; "repd" as the UK's PV source is registered but off: GEM scaled to DESNZ
#is closer; see the docs)
PV_FLEET_SOURCES: dict[str, str] = {"Germany": "mastr"}

#rows of sources whose per-farm data may not be redistributed (FleetSource.redistributable=False:
#ENS, Denmark) are written to the published grid at the centre of their 0.25 degree box; a box with
#fewer than this many of them in the published fleet is merged into the nearest box of the same
#country, bidding zone and bucket (onshore / offshore) that has enough (fleet_sources.published_cells;
#step 8), so no published cell is built from fewer. Step 26: the count is of sites
#(PUBLISH_RESTRICTED_UNIT; fleet_sources.restricted_sites: a farm or register site counts once,
#however many register rows it has); "rows" is the rule of steps 8-25 (PUBLISH_MIN_RESTRICTED_ROWS
#then). Runs up to the 1.3.0 production run counted rows; build_release_archives.py merges their
#grids to this rule (docs/asbuilt_grid.md)
PUBLISH_MIN_RESTRICTED_SITES: int = 3
PUBLISH_RESTRICTED_UNIT: str = "sites"

#synthetic retired wind farms for the years before a register started (synthetic_history.py):
#country -> on/off. Applies only where the country's wind source defines a history
#(fleet_sources.FleetSource.history; MaStR for Germany). False gives the register fleet alone.
WIND_SYNTHETIC_HISTORY: dict[str, bool] = {"Germany": True}

#wind capacity missing from the farm list, added as CERFRES estimate rows at the country's existing
#farms (wind_regional_scaling.py; step 6, decided for Italy). country -> {"sources": [official Source
#names in the official wind table (official_tables.py), in order of preference], "regional": use the regional rows
#(Area = regions.py codes) where they exist, "first_year", "last_year", "quantum_mw" (optional)}.
#Per region and year the onshore gap to the official value on 31 December is added (never more than
#the gap, nor more than the national gap), with the official series' timing. A country not listed
#is untouched; {} switches the method off. Why per country: docs/fleet_sources.md, "Wind regional
#scaling". Italy: Terna's yearbook (national and per region, gross), Eurostat (net) for the years
#Terna's fetched editions lack (2000-2008, 2011-2012). Terna's terms are personal/non-commercial:
#used as a target, not redistributed (step 6c). Fallback without Terna: remove "Terna" here and in
#PV_DISTRIBUTED_SERIES["Italy"]: Eurostat's national series (to 2024, held for 2025), Italy one region.
#Step 7: the other countries whose GEM fleet stays short of the official values (no open per-plant
#register to patch it), national targets except Spain (REE per autonomous community). Sources per
#year in the order listed: the national 2025 figure, Eurostat (2000-2024: the national statistics at
#the year end), Energy-Charts (2025 where no national figure). Energy-Charts' yearly values run a
#year ahead of the year end in several countries (Belgian and Dutch offshore farms a year before
#their commissioning; they equal ENTSO-E's A68 values as of 1 January of the next year), so they are
#used only where Eurostat has nothing. ENTSO-E NGC is never a target (not redistributable). Not
#scaled, with the reason in the docs: Ukraine (no official value after 2021; occupied territory),
#Montenegro and Bosnia and Herzegovina (the national regulator's 2025 value is at or near GEM's;
#Energy-Charts higher), Slovenia (no farm, 3 MW), Greece and Estonia (within the national statistics).
_EU_EC = ["Eurostat nrg_inf_epcrw", "Energy-Charts"]
WIND_REGIONAL_SCALING: dict[str, dict] = {
    "Italy": {"sources": ["Terna", "Eurostat nrg_inf_epcrw"], "regional": True},
    "Spain": {"sources": ["REE REData"] + _EU_EC, "regional": True},
    "Poland": {"sources": ["Ministry of Climate (PL)"] + _EU_EC, "regional": False},
    "Belgium": {"sources": ["VREG/CWaPE/Brugel; Belgian Offshore Platform"] + _EU_EC, "regional": False},
    "Lithuania": {"sources": ["Litgrid"] + _EU_EC, "regional": False},
    "Austria": {"sources": ["IG Windkraft / WindEurope"] + _EU_EC, "regional": False},
    "Ireland": {"sources": ["EirGrid", "Eurostat nrg_inf_epcrw"], "regional": False},
    "Netherlands": {"sources": ["CBS"] + _EU_EC, "regional": False},
    "Serbia": {"sources": _EU_EC, "regional": False},
    "Croatia": {"sources": ["HOPS"] + _EU_EC, "regional": False},
    "Czech Republic": {"sources": _EU_EC, "regional": False},
    "Bulgaria": {"sources": ["ESO"] + _EU_EC, "regional": False},
    "Finland": {"sources": ["Renewables Finland"] + _EU_EC, "regional": False},
    "Latvia": {"sources": ["CSP"] + _EU_EC, "regional": False},
    "Luxembourg": {"sources": ["ILR"] + _EU_EC, "regional": False},
    "North Macedonia": {"sources": ["RKE"] + _EU_EC, "regional": False},
    "Switzerland": {"sources": ["Energy-Charts"], "regional": False},
}

#which official wind value is preferred per country and year (step 7b): one ranking for the totals QA
#and the scaling targets (wind_fleet.preference_rank). A country in WIND_REGIONAL_SCALING ranks its
#"sources" first, in that order, so the QA judges it against its own target; a country listed here
#ranks this list first; every other source (and every other country) follows the default order,
#national, Eurostat, Energy-Charts, ENTSO-E NGC, ENTSO-E A68 (wind_fleet.SOURCE_RANK). Eurostat comes
#before Energy-Charts because Energy-Charts' year values run ahead of the year end in many countries
#(docs/fleet_sources.md, step 7b). Romania keeps the order of its review (step 5): Eurostat's Romanian
#wind of 2013-2015 is well above ENTSO-E's and Energy-Charts' (2014: 3 244 MW, 10-12 % above both).
WIND_SOURCE_PREFERENCE: dict[str, list[str]] = {
    "Romania": ["Transelectrica", "Energy-Charts", "ENTSO-E NGC", "Eurostat nrg_inf_epcrw"],
}

#where the estimated capacity goes (farm_placement.py; step 6b), per country and technology:
#country -> {"impute_undated": bring in the region's undated operating farms first, with an imputed
#start year (flagged "Start year imputed (CERFRES)"), "max_scale": the largest (own + added) / own
#capacity at a farm (2.0: the added capacity at a farm is at most its own), "grid_deg": the grid of
#the overflow (cells inside the region; WorldPop), "sigma_km": the wind farm-density kernel}. Overflow
#beyond every farm's cap goes to grid points of the region: wind weighted by the density of its farms
#(uniform without farms), PV by population. National and regional totals are those of the scaling.
#WIND_PLACEMENT applies to countries in WIND_REGIONAL_SCALING; PV_PLACEMENT to countries scaled after
#the TZ drop (pv_regional_scaling). A country listed by name with regional targets (Italy) places its
#targets directly; the "*" entry (farm_placement.ALL, step 11) covers every other scaled country:
#the capacity its own scaling path gives (regional, like for like, official shape), region by region
#and month by month, is re-placed the same way, so its totals are unchanged. A country not covered
#keeps step 6's placement; {} switches 6b off.
#Italy's utility PV cap is 3 (step 6c, Emil, 6 December 2026): every region's target is about 2.9 x
#GEM's utility fleet, so a cap of 2 put 31 % of the 2025 utility PV on population-weighted grid points.
#Step 7: every scaled wind country places on real farms with the cap 2 (Italy's); a country scaled
#to national targets spreads its overflow over the country's cells (wind_regional_scaling.
#national_or_region_cells), weighted by its farm density.
#Step 11: the like-for-like and official-shape countries multiplied their few remaining farms up to
#387 times (Estonia; Croatia 151, Hungary 145, the Netherlands 103 and Spain 35 on the regional path),
#so every scaled PV country now uses the cap 3 (Italy's) and population-weighted grid points.
WIND_PLACEMENT: dict[str, dict] = {c: {"impute_undated": True, "max_scale": 2.0} for c in WIND_REGIONAL_SCALING}
PV_PLACEMENT: dict[str, dict] = {"Italy": {"impute_undated": True, "max_scale": 3.0},
                                 "*": {"impute_undated": True, "max_scale": 3.0}}

#GEM solar rows with a TransitionZero ID ("TZ: ..." in Other IDs (unit/phase)) are CC BY-NC 4.0.
#True drops them in every country and restores the capacity by scaling the remaining rows to
#dated regional targets (PV_REGIONAL_TARGETS_CSV: Spain, Netherlands) or, elsewhere, like for like
#(one factor per country that restores the TZ rows' 2025 utility capacity); see
#pv_regional_scaling.py. False gives the GEM fleet with them.
PV_DROP_TZ: bool = True
#repository data: dated utility-PV targets per region (scripts/build_pv_targets.py)
PV_REGIONAL_TARGETS_CSV = Path(__file__).resolve().parent / "data" / "pv_regional_targets.csv"
#country -> "regional", "like_for_like" or "dropped", overriding the automatic choice for a country
#that lost TZ rows (regional where PV_REGIONAL_TARGETS_CSV has it, else like_for_like; a country
#with no remaining utility row in the 2025 fleet is dropped)
PV_TZ_SCALING: dict[str, str] = {}

#like-for-like countries (PV_TZ_SCALING) whose few remaining rows carry a large factor m: take the
#timing from the official total instead of the remaining rows (decided by Emil on 5 December 2026,
#step 5b): utility(t) = the 2025 utility level x official(t) / official(December 2025), as a
#per-month multiplier on the remaining rows (copies of the earliest later rows where none is in
#operation). Applies where m > PV_TZ_SHAPE_MIN_M and the country's PV_DISTRIBUTED_METHOD is
#"official_residual" (a usable official series). False keeps the remaining-row timing everywhere.
PV_TZ_OFFICIAL_SHAPE: bool = True
PV_TZ_SHAPE_MIN_M: float = 2.0
#country -> "official_shape" or "remaining_rows", overriding the automatic choice above
PV_TZ_TIMING: dict[str, str] = {}

#distributed (rooftop) PV per country (pv_distributed.py; decided by Emil on 5 December 2026, step 5b):
#  "dated_register":    the source's dated distributed table (MaStR, Germany)
#  "official_residual": distributed(t) = max(0, official total(t) - utility(t)), the official year-end
#                       values linear in between, in the official series' rating (PV_DISTRIBUTED_SERIES)
#  "constant_scale":    one scale per country from GEM's distributed row (utility x scale; v1.2.0)
#A country that is not listed uses "constant_scale" (a dated distributed table, if its source gives
#one, is still used). Why each country has its method: docs/fleet_sources.md, "Distributed PV".
PV_DISTRIBUTED_METHOD: dict[str, str] = {
    "Germany": "dated_register",
    "Austria": "official_residual", "Belgium": "official_residual", "Bulgaria": "official_residual",
    "Croatia": "official_residual", "Cyprus": "official_residual", "Czech Republic": "official_residual",
    "Denmark": "official_residual", "Estonia": "official_residual", "Finland": "official_residual",
    "France": "official_residual", "Greece": "official_residual", "Hungary": "official_residual",
    "Ireland": "official_residual", "Latvia": "official_residual", "Lithuania": "official_residual",
    "Norway": "official_residual", "Poland": "official_residual", "Portugal": "official_residual",
    "Serbia": "official_residual", "Slovakia": "official_residual", "Slovenia": "official_residual",
    "Spain": "official_residual", "Sweden": "official_residual", "Switzerland": "official_residual",
    "United Kingdom": "official_residual",
    "Albania": "official_residual", "Bosnia and Herzegovina": "official_residual",
    "Montenegro": "official_residual", "North Macedonia": "official_residual",
    # step 6: Terna's all-PV series (rooftop included) replaces the series without rooftop PV
    "Italy": "official_residual",
    # step 13 addendum: with the population profile (PV_DISTRIBUTED_PROFILE) distributed PV no longer
    # needs utility PV to carry it. Kosovo and Moldova (no utility PV in operation) and Luxembourg (45
    # undated farms, so no utility PV in any month) take their PV from Eurostat (and ILR for 2025).
    "Kosovo": "official_residual", "Luxembourg": "official_residual", "Moldova": "official_residual",
    # constant_scale, with the reason (docs): official series without rooftop PV, too short or broken
    "Netherlands": "constant_scale", "Romania": "constant_scale",
    "Ukraine": "constant_scale", "Åland Islands": "constant_scale",
}
#official series per "official_residual" country: the sources taken from the official PV table
#(official_tables.py; without the full tables the withheld sources are dropped: config_entries),
#preferred per year in the order listed (a positive value beats a zero; values marked "not used in
#QA" never count), and the rating of its MW ("MWac" or "MWp/dc"; converted at the model's DC/AC
#ratio of 1.25). A country that is not listed takes the preferred value of every source (national,
#Energy-Charts, ENTSO-E, Eurostat, ENTSO-E A68 last), as MWac. ENTSO-E's net generating capacity is left out
#everywhere: its PV misses rooftop PV in several countries and has zero placeholders.
_EC_ES = ["Energy-Charts", "Eurostat nrg_inf_epcrw"]   # Energy-Charts, Eurostat where it has no value
_ES = ["Eurostat nrg_inf_epcrw"]                        # Eurostat only (Energy-Charts breaks or lacks rooftop)
#step 7: Eurostat ends in 2024; a national end-2025 all-PV figure (fetch_official_capacity.NATIONAL_PV)
#comes first, so 2025's distributed PV is no longer held at 2024 (Eurostat for the years before)
def _nat(source: str) -> list[str]:
    return [source] + _ES
#step 8: France and Austria take Eurostat first (its AC/DC basis is stated per year) and Energy-Charts
#only for 2025, each value read in its own basis (per_year_basis; Energy-Charts' basis is not stated,
#so its value is read in the series' rating). Before, Energy-Charts came first and Eurostat's DC years
#were read as the series' rating: France's 2008-2013 DC values as MWac (about 1 GW high in 2013), and
#Austria's total fell from December 2013 (Eurostat DC, 626 MW) to December 2014 (Energy-Charts, 590
#MW, which runs 6-25 % below Eurostat's DC values in 2014-2022).
_ES_EC = ["Eurostat nrg_inf_epcrw", "Energy-Charts"]   # Eurostat, Energy-Charts where it has no value (2025)
PV_DISTRIBUTED_SERIES: dict[str, dict] = {
    "Austria": {"sources": _ES_EC, "rating": "MWp/dc", "per_year_basis": True},
    "Belgium": {"sources": _EC_ES, "rating": "MWac"},
    "Bulgaria": {"sources": _EC_ES, "rating": "MWp/dc"},
    "Croatia": {"sources": _ES, "rating": "MWac"},
    "Cyprus": {"sources": _ES, "rating": "MWac"},
    "Czech Republic": {"sources": _EC_ES, "rating": "MWac"},
    "Denmark": {"sources": _nat("ENS"), "rating": "MWac"},
    "Estonia": {"sources": _EC_ES, "rating": "MWac"},
    "Finland": {"sources": _nat("Energiavirasto"), "rating": "MWp/dc"},
    "France": {"sources": _ES_EC, "rating": "MWac", "per_year_basis": True},
    "Greece": {"sources": _EC_ES, "rating": "MWac"},
    "Hungary": {"sources": _nat("MAVIR"), "rating": "MWac"},
    # Terna's gross PV = GSE's nominal (DC) capacity, 2016-2025 (its printed 2009-2015 values were
    # revised later and are not used); Eurostat before, DC up to 2020 (equal to Terna's 2016-2020)
    # step 7: per_year_basis reads each value in its own AC/DC basis (the official table's AC/DC
    # column), so the Eurostat fallback (DC to 2020, AC from 2021) is converted to MWp year by year
    "Italy": {"sources": ["Terna", "Eurostat nrg_inf_epcrw"], "rating": "MWp/dc", "per_year_basis": True},
    "Ireland": {"sources": _nat("SEAI"), "rating": "MWac"},
    "Latvia": {"sources": _EC_ES, "rating": "MWac"},
    "Lithuania": {"sources": _EC_ES, "rating": "MWac"},
    "Norway": {"sources": _nat("SSB"), "rating": "MWac"},
    "Poland": {"sources": _EC_ES, "rating": "MWac"},
    "Portugal": {"sources": _nat("DGEG"), "rating": "MWac"},
    "Serbia": {"sources": _ES, "rating": "MWac"},
    "Slovakia": {"sources": _EC_ES, "rating": "MWac"},
    "Slovenia": {"sources": _EC_ES, "rating": "MWac"},
    "Spain": {"sources": ["REE REData"], "rating": "MWac"},
    "Sweden": {"sources": _ES, "rating": "MWac"},
    "Switzerland": {"sources": ["Energy-Charts"], "rating": "MWp/dc"},
    "United Kingdom": {"sources": ["DESNZ"], "rating": "MWp/dc"},
    "Albania": {"sources": _ES, "rating": "MWac"},
    "Bosnia and Herzegovina": {"sources": _nat("DERK"), "rating": "MWac"},
    "Montenegro": {"sources": _nat("Ministry of Energy and Mining (ME)"), "rating": "MWac"},
    "North Macedonia": {"sources": _nat("RKE"), "rating": "MWac"},
    # step 13 addendum (Eurostat's zeros of 2018-2020 for Luxembourg are marked "not used in QA", so
    # those years are linear between 2017 and 2021; ILR's end-2025 figure, basis not stated, as MWac)
    "Luxembourg": {"sources": ["ILR"] + _ES, "rating": "MWac"},
    "Kosovo": {"sources": _ES, "rating": "MWac"},
    "Moldova": {"sources": _ES, "rating": "MWac"},
}
#constant_scale countries scaled like for like after the TZ drop: compute the distributed scale from
#the utility capacity before the drop (raw MW), so that their distributed PV in MWac-equivalent stays
#at its value before the drop (step 5b). False: the scale from the scaled raw MW (step 4c).
PV_CONSTANT_SCALE_PRE_TZ: bool = True
#step 13 addendum: the profile and place of distributed PV (pv_rooftop.py). "population": a fixed
#south-facing system at the population-weighted centroids of boxes of PV_DISTRIBUTED_PROFILE_DEG
#degrees (WorldPop 2026), the same population weights as the grid; the zones of DK, NO and SE share
#their country's distributed PV by population. "utility": the 2025 utility fleet's profile and the
#zones' utility shares (v1.2.0 to step 13; for tests and comparisons).
PV_DISTRIBUTED_PROFILE: str = "population"
PV_DISTRIBUTED_PROFILE_DEG: float = 0.5
#step 14 (Emil's decision): the tilt of the distributed (rooftop) PV system, in degrees, facing the
#equator (pv_rooftop; functions.estimate_power_final surface_tilt). An ASSUMPTION: no open dataset of
#rooftop tilts in Europe was found. None: |lat| - 5, the tilt of the fixed utility farms (step 13).
PV_ROOFTOP_TILT_DEG: float | None = 35.0
#step 14: global horizontal irradiance above 0 and below 10 W/m2 is set to 0 ("zero", as the paper
#says: values below 10 W/m2 are filtered out); "raise" raises it to 10 W/m2 (to step 13)
PV_MIN_IRR_RULE: str = "zero"
#step 14 (Emil's decision): the model of GEM's "Solar Thermal" rows (58 rows, 2.44 GW in operation in
#December 2025: Spain 2 410 MW, Italy 10, France 9.9, Denmark 5.5).
#"csp" (default): functions.estimate_csp_power_final (DNI / 900 W/m2 x capacity, the paper's Fig. 1),
#and the rows leave the utility PV U(t) of the official residual (official PV series such as REE's
#"Solar fotovoltaica" have no solar thermal). The model has NO thermal storage: no output after
#sunset, while most Spanish plants have several hours of storage. "pv": the PV model, like every
#other row (to step 13)
PV_SOLAR_THERMAL_MODEL: str = "csp"
#step 15 (Emil's decision): the CSP model takes the DNI on the aperture of a parabolic trough with a
#horizontal north-south axis, DNI x cos(theta) with cos(theta) = sqrt(1 - (sin(zenith) cos(azimuth))^2),
#before dividing by 900 W/m2; no other loss factor. GEM gives no receiver type ("Solar Thermal" for
#every row), so the power towers are named here by GEM phase ID and get no factor (their heliostats
#track in two axes): PS10 G100000828037, PS20 G100000828038, Gemasolar G100000827735 (Spain's only
#towers). Every other solar-thermal row (troughs, and the few linear Fresnel plants, whose mirror
#lines also run north-south) gets the factor
CSP_TOWER_IDS: tuple[str, ...] = ("G100000828037", "G100000828038", "G100000827735")
#step 14 (Emil's decision): the default mounting rule makes a farm of more than 50 MW started from 2019
#a single-axis tracker only south of this latitude (degrees N); further north such farms are fixed-tilt
#unless the register itself lists tracking. 47 N is an ASSUMPTION (no register of mounting types for
#most countries). None: everywhere (to step 13). Tried: 47 and 50 (docs/fleet_sources.md, step 14)
PV_TRACKING_MAX_LAT: float | None = 47.0
#step 15 (Emil's decision): the day ("MM-DD") on which a wind or PV row with only a start year (no
#Start date) starts; to step 14 "01-01", which put each year's new farms in from January. Rows with a
#full start date are unchanged, and so are the year-end fleets and the fleet of December 2025
#(wind_fleet.operating_period)
FLEET_YEAR_ONLY_START: str = "07-01"
#step 15: the last day of a row with only a retired year (no End date); "06-30" was measured and is
#reported in docs/fleet_sources.md (step 15); the default stays the end of the year
FLEET_YEAR_ONLY_END: str = "12-31"

#downloaded national registers and official totals: <country code or group>/<source>/<YYYY-MM-DD>/
#with a MANIFEST.json (scripts/fetch_util.py); see docs/fleet_sources.md
FLEET_REGISTER_DIR = DATA_ROOT / "fleet_registers"

#Step 14: every *_SNAPSHOT below is pinned to the snapshot the 1.3.0 run uses, so a new download during
#the run cannot change the fleet half way (None reads the latest snapshot). The dates read are
#recorded in every month file (provenance.py, attribute cerfres_snapshots).
#Marktstammdatenregister snapshots (scripts/fetch_mastr.py). fleet_mastr.py reads the latest
#<YYYY-MM-DD>/derived/ with a DERIVED.json, or MASTR_SNAPSHOT if set (e.g. "2026-12-05").
MASTR_DIR = FLEET_REGISTER_DIR / "DE" / "mastr"
MASTR_SNAPSHOT: str | None = "2026-12-05"

#France: Géorisques éolien terrestre and the ODRÉ register (scripts/fetch_fr_registers.py).
#fleet_georisques.py reads the latest converted snapshot of each, or the date if set.
GEORISQUES_DIR = FLEET_REGISTER_DIR / "FR" / "georisques"
GEORISQUES_SNAPSHOT: str | None = "2026-12-05"
ODRE_DIR = FLEET_REGISTER_DIR / "FR" / "odre"
ODRE_SNAPSHOT: str | None = "2026-12-05"

#United Kingdom: Renewable Energy Planning Database (scripts/fetch_uk_registers.py), fleet_repd.py
REPD_DIR = FLEET_REGISTER_DIR / "UK" / "repd"
REPD_SNAPSHOT: str | None = "2026-12-05"

#Sweden: Vindbrukskollen turbines (scripts/fetch_se_registers.py), fleet_vbk.py
VBK_DIR = FLEET_REGISTER_DIR / "SE" / "vbk"
VBK_SNAPSHOT: str | None = "2026-12-05"

#Denmark: ENS Stamdataregister for vindkraftanlæg (scripts/fetch_dk_registers.py), fleet_ens.py.
#Used for capacities and checks only: not redistributed (fleet_sources.published_*)
ENS_DIR = FLEET_REGISTER_DIR / "DK" / "ens"
ENS_SNAPSHOT: str | None = "2026-12-05"

#Norway: NVE wind power API and Vindkraft2 map service (scripts/fetch_no_registers.py), fleet_nve.py
NVE_DIR = FLEET_REGISTER_DIR / "NO" / "nve"
NVE_SNAPSHOT: str | None = "2026-12-05"

#repository data: official installed capacity per country (and zone) and year, from
#scripts/fetch_official_capacity.py, FILTERED: only the rows with Redistributable = yes (step 9). The
#pipeline and the QA do not read these directly but through official_tables.py, which takes the
#full tables below when they exist and falls back to these with a warning.
OFFICIAL_WIND_CAPACITY_CSV = Path(__file__).resolve().parent / "data" / "official_wind_capacity.csv"
OFFICIAL_PV_CAPACITY_CSV = Path(__file__).resolve().parent / "data" / "official_pv_capacity.csv"
#full official capacity tables (every row, also those whose sources' terms forbid redistribution:
#Terna, ENTSO-E NGC, MAVIR, SEAI), kept OUTSIDE git (step 9, Emil, 7 December 2026): written by
#scripts/fetch_official_capacity.py to <OFFICIAL_CAPACITY_FULL_DIR>/<YYYY-MM-DD>/
#official_{wind,pv}_capacity_full.csv, a new dated folder each build. official_tables.py reads the
#folder OFFICIAL_CAPACITY_FULL_DATE, or the latest dated folder if None; without any full table it uses
#the filtered tables above, with a warning. The environment variable
#named by OFFICIAL_CAPACITY_FULL_ENV overrides the folder: a root of dated folders, or one dated folder.
OFFICIAL_CAPACITY_FULL_ENV = "CERFRES_OFFICIAL_FULL_DIR"
OFFICIAL_CAPACITY_FULL_DIR = FLEET_REGISTER_DIR / "official_capacity" / "tables"
OFFICIAL_CAPACITY_FULL_DATE: str | None = "2026-12-19"   # step 15: pinned (None: the latest); 2026-12-07
#plus AGEE-Stat's German onshore wind 1990-1999 (the only difference; the 2026-12-07 folder is kept)
#hand-entered values of withheld rows (MAVIR's and SEAI's end-2025 PV, with the parts in their Note),
#outside git like the full tables; read by scripts/fetch_official_capacity.py (NATIONAL_PV_WITHHELD)
OFFICIAL_WITHHELD_INPUTS_CSV = OFFICIAL_CAPACITY_FULL_DIR / "inputs" / "national_pv_withheld.csv"

#output directories
# OUTPUT_DIR     = DATA_ROOT / "highres-renewable-dataset" / "country-aggregated-production"
# OUTPUT_DIR_FARM = DATA_ROOT / "highres-renewable-dataset" / "per-farm-production"
# FIGURES_DIR     = DATA_ROOT / "figures"
OUTPUT_ROOT       = DATA_ROOT / "highres-renewable-dataset" / "uncalibrated-v1.2"
OUTPUT_DIR        = OUTPUT_ROOT / "country-aggregated-production"
OUTPUT_DIR_FARM   = OUTPUT_ROOT / "per-farm-production"
FACTOR_OUTPUT_DIR = OUTPUT_ROOT / "correction_factors"
FIGURES_DIR       = DATA_ROOT / "figures"

#complete factor set read for fallback months (pre-2015, UK after May 2021)
FACTOR_SET_DIR    = OUTPUT_ROOT / "correction_factors"
