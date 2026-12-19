import pvlib
import numpy as np
import pandas as pd
import xarray as xr
import turbine_models
from turbine_models.parser import Turbines
from scipy.stats import norm
from scipy.interpolate import PchipInterpolator

def map_turbine_model(start_year: int, installation_type: str):
    """
    Map a wind farm's start year to an appropriate turbine model AND 
    a representative hub height.
    
    Returns:
        tuple: (model_string, hub_height_meters)
    """
    # Handle NaNs or missing types
    if pd.isna(installation_type) or installation_type == "Unknown":
        installation_type = "Onshore"

    if installation_type == "Onshore":
        # Onshore: Trend towards taller towers to capture higher shear
        if start_year <= 2000:
            return "VestasV47_660kW_47", 65.0 
        elif start_year <= 2005:
            return "DOE_GE_1.5MW_77", 80.0
        elif start_year <= 2010:
            return "DOE_GE_1.5MW_77", 90.0 
        elif start_year <= 2015:
            return "2017COE_Market_Average_2.3MW_113", 100.0
        elif start_year <= 2018:
            return "IEA_Reference_3.4MW_130", 125.0
        elif start_year <= 2021:
            return "2020ATB_NREL_Reference_4MW_150", 135.0
        else: 
            return "2023NREL_Bespoke_6MW_170", 150.0

    elif installation_type == "Offshore floating":
        if start_year <= 2020:
            return "2020ATB_NREL_Reference_5.5MW_175", 110.0
        else:
            return "2023NREL_Bespoke_8.3MW_196", 130.0

    else:  
        if start_year <= 2005:
            return "DOE_GE_1.5MW_77", 70.0 # Early offshore proxy using available model
        elif start_year <= 2010:
            return "2017COE_Market_Average_2.3MW_113", 90.0
        elif start_year <= 2015:
            return "2020ATB_NREL_Reference_4MW_150", 100.0
        elif start_year <= 2019:
            return "2020ATB_NREL_Reference_5.5MW_175", 110.0
        else: 
            return "2023NREL_Bespoke_8.3MW_196", 140.0

#Step 14: reference power curves (turbine_models) whose table stops while still at rated power are
#held at rated power up to CURVE_HOLD_TO_MS (the cut-out of the other reference curves). A table
#counts as stopping early when its last point is below CURVE_HOLD_TO_MS and at least
#CURVE_RATED_FRACTION of the rated power. See turbine_power_table.
CURVE_HOLD_TO_MS = 25.0
CURVE_RATED_FRACTION = 0.95


def turbine_power_table(turb_name, turbs=None):
    """(wind speed in m/s, power in kW) of a reference turbine, as every part of the wind model uses
    it: the raw curve, the smoothed farm curve, the wind-axis scaling to a specific power and the
    wake thrust coefficient all read it here (step 14).

    turbine_models' table with two corrections:
    1. Power below 0 is set to 0. DOE_GE_1.5MW_77 lists about -5 kW below cut-in (the turbine's
       own consumption), which made the wind series of some areas slightly negative.
    2. A table that stops while still at rated power (at least CURVE_RATED_FRACTION of it) before
       CURVE_HOLD_TO_MS gets one more point, CURVE_HOLD_TO_MS at rated power. VestasV47_660kW_47
       stops at 17.91 m/s and DOE_GE_1.5MW_77 at 21.45 m/s. These are the ends of the tables, not
       cut-outs, but the last point was treated as cut-out: after smoothing a V47 farm gave 0.49 of
       rated power at 18 m/s and 0.21 at 20 m/s. With the extra point both behave like the reference
       curves that run to 25 m/s.
    The other reference curves of map_turbine_model end at 25 m/s (at rated power or dropping to 0
    there) and are unchanged."""
    if turbs is None:
        turbs = Turbines()
    specs = turbs.specs(turb_name)
    group = specs.get('group', 'onshore').lower()
    table = turbs.table(turb_name, group=group)
    ws = np.asarray(table['wind_speed_ms'], dtype=np.float64)
    kw = np.clip(np.asarray(table['power_kw'], dtype=np.float64), 0.0, None)
    rated = float(specs['rated_power'])
    if ws[-1] < CURVE_HOLD_TO_MS and kw[-1] >= CURVE_RATED_FRACTION * rated:
        ws = np.append(ws, CURVE_HOLD_TO_MS)
        kw = np.append(kw, rated)
    return ws, kw


def multi_turb_curve(turb_name, num_turbs, wind_speed_std_dev=1.5):
    turbs = Turbines()
    specs = turbs.specs(turb_name)

    multi_wind_speeds = np.arange(0, 40, 0.25)
    multi_power = np.zeros_like(multi_wind_speeds)

    def gaussian_filter(n, sigma):
        return (1 / np.sqrt(2*np.pi*sigma))*np.exp(-(n**2)/(2*sigma))

    single_turbine_ws, single_turbine_power = turbine_power_table(turb_name, turbs)

    interp_ws = np.linspace(min(single_turbine_ws), max(single_turbine_ws), 500)
    pchip = PchipInterpolator(single_turbine_ws, single_turbine_power)
    interp_power_pchip = pchip(interp_ws)

    for i, ws_mean in enumerate(multi_wind_speeds):
        # Create a probability distribution for wind speeds around the mean
        probabilities = gaussian_filter(interp_ws - ws_mean, wind_speed_std_dev**2)
        
        # Calculate the expected power by integrating power curve * probability
        # The integral is approximated by a sum over the high-resolution interpolated curve
        bin_width = interp_ws[1] - interp_ws[0]
        expected_power = np.sum(interp_power_pchip * probabilities) * bin_width
        
        multi_power[i] = expected_power

    return {'wind_speed_ms': multi_wind_speeds, 'power_kw': multi_power * num_turbs}

def generate_farm_power_curve(turb_name, n_turbines):
    """
    Generates a smoothed, farm-level power curve from a single-turbine curve.

    This function convolves the single-turbine power curve with a Gaussian
    distribution of wind speeds to represent the spatial variation of wind
    across a large farm. This results in a smoother power curve that is
    more representative of a wind farm's aggregate output.

    Args:
        turbine_power_curve (dict): A dictionary with 'wind_speed_ms' and 'power_kw' keys.
        n_turbines (int): The number of turbines in the farm.
        wind_speed_std_dev (float): The standard deviation of the wind speed
                                    across the farm. This controls the amount
                                    of "smearing" or smoothing. A larger value
                                    results in a smoother curve. Defaults to 1.5 m/s.

    Returns:
        dict: A new power curve dictionary with 'wind_speed_ms' and 'power_kw' for the entire farm.
    """
    turbs = Turbines()

    min_ws = 0.0
    max_ws = 40.0
    ws_step = 0.25
    farm_wind_speeds = np.arange(min_ws, max_ws + ws_step, ws_step)
    farm_power = np.zeros_like(farm_wind_speeds)
    # step 14: the corrected table (no negative power; held at rated power to 25 m/s where the
    # table stops early), the same as wind_model.CurveBank.table
    single_turbine_ws, single_turbine_power = turbine_power_table(turb_name, turbs)
    #Interpolation
    interp_ws = np.linspace(min(single_turbine_ws), max(single_turbine_ws), 500)
    interp_power = np.interp(interp_ws, single_turbine_ws, single_turbine_power)

    for i, ws_mean in enumerate(farm_wind_speeds):
        std_dev = 0.6 + 0.1 * farm_wind_speeds[i] #Increasing std dev with wind speed

        wind_dist = norm(loc=ws_mean, scale=std_dev)

        bin_width = interp_ws[1] - interp_ws[0]
        probabilities = wind_dist.pdf(interp_ws) * bin_width

        expected_power_single_turbine = np.sum(interp_power * probabilities)
        farm_power[i] = expected_power_single_turbine * n_turbines

    return {'wind_speed_ms': farm_wind_speeds, 'power_kw': farm_power}

def interpolate_idw(xrds, lat, lon, var, y_idx, x_idx, ref_height_idx, neighbors=4):
    """
    Performs Inverse Distance Weighting (IDW) interpolation for a variable 
    at a specific lat/lon using a window around the nearest grid point.
    """
    y_min = max(0, y_idx - 1)
    y_max = min(len(xrds['y']), y_idx + 2)
    x_min = max(0, x_idx - 1)
    x_max = min(len(xrds['x']), x_idx + 2)

    sub_lats = xrds['latitude'].isel(y=slice(y_min, y_max), x=slice(x_min, x_max)).values
    sub_lons = xrds['longitude'].isel(y=slice(y_min, y_max), x=slice(x_min, x_max)).values

    # Step 13: the longitude difference is wrapped to [-180, 180] (as wind_model.idw_neighbours, step
    # 12b). The grid's longitudes are 0-360 (CERRA) and the farm's -180..180; without the wrap every
    # cell west of Greenwich was about 360 degrees away, so the "nearest" four were the westernmost
    # cells of the window, with nearly equal weights. Where no wrap is needed the result is bit for
    # bit the old one. Solar (estimate_power_final) changes west of Greenwich; the wind model does not
    # use this function (only estimate_wind_power, the reference of the tests).
    dlon = sub_lons - lon
    dlon = dlon - 360.0 * np.round(dlon / 360.0)
    dists_sq = (sub_lats - lat)**2 + dlon**2
    flat_dists = dists_sq.flatten()

    k = min(neighbors, len(flat_dists))
    idx_nearest = np.argsort(flat_dists)[:k]
    
    dists_nearest = flat_dists[idx_nearest]
    weights = 1 / (dists_nearest + 1e-8) 
    weights /= weights.sum()

    interpolated_series = 0
    window_shape = sub_lats.shape
    
    for i, flat_idx in enumerate(idx_nearest):
        wy, wx = np.unravel_index(flat_idx, window_shape)
        gy = y_min + wy
        gx = x_min + wx
        if ref_height_idx is not None:
            interpolated_series += xrds[var].isel(heightAboveGround=ref_height_idx, y=gy, x=gx) * weights[i]
        else:
            interpolated_series += xrds[var].isel(y=gy, x=gx) * weights[i]

    return interpolated_series

def estimate_wind_power(country, lat, lon, capacity, startyear, prod_year, status, installation_type, xrds, 
                        y_idx, x_idx, wts_smoothing=False, power_smoothing=True, 
                        spatial_interpolation=False, wake_loss_factor=None, 
                        single_turb_curve=False, enforce_start_year=False, verbose=True,
                        turbine_model_overwrite=None, hub_height_overwrite=None,
                        ignore_status_check=False): 
    
    if not ignore_status_check and status not in operating_farms(country, "wind"):
        return None
    if enforce_start_year and (isinstance(startyear, (int, float)) and startyear > prod_year):
        return None
    
    try:
        turbs = Turbines()
        if turbine_model_overwrite is not None:
            turbine_model = turbine_model_overwrite
            mapped_hub_height = hub_height_overwrite
        else:
            turbine_model, mapped_hub_height = map_turbine_model(startyear, installation_type)
            
        specs = turbs.specs(turbine_model)
        hub_height = mapped_hub_height if mapped_hub_height else specs['hub_height']
        rated_power_kw = specs['rated_power']

        available_heights = xrds['heightAboveGround'].values

        alpha_fixed = 1/7 if (installation_type == 'offshore' or installation_type == 'unknown') else 0.22
        
        if hub_height < available_heights.min() or hub_height > available_heights.max():  
            ref_height_idx = np.abs(available_heights - hub_height).argmin()
            ref_height = available_heights[ref_height_idx]
            
            if spatial_interpolation:
                wind_ts_ref = interpolate_idw(xrds, lat, lon, 'ws', y_idx, x_idx, ref_height_idx=ref_height_idx, neighbors=4).values
            else:
                wind_ts_ref = xrds['ws'].isel(heightAboveGround=ref_height_idx, y=y_idx, x=x_idx).values
                
            wind_ts_hub_height = wind_ts_ref * (hub_height / ref_height)**alpha_fixed
            
        else:
            lower_idx = np.searchsorted(available_heights, hub_height, side='right') - 1
            upper_idx = lower_idx + 1
            z_lower = available_heights[lower_idx]
            z_upper = available_heights[upper_idx]

            if spatial_interpolation:
                w_lower = interpolate_idw(xrds, lat, lon, 'ws', y_idx, x_idx,
                                          ref_height_idx=lower_idx, neighbors=4).values
                w_upper = interpolate_idw(xrds, lat, lon, 'ws', y_idx, x_idx,
                                          ref_height_idx=upper_idx, neighbors=4).values
            else:
                w_lower = xrds['ws'].isel(heightAboveGround=lower_idx, y=y_idx, x=x_idx).values
                w_upper = xrds['ws'].isel(heightAboveGround=upper_idx, y=y_idx, x=x_idx).values

            with np.errstate(divide='ignore', invalid='ignore'):
                speed_ratio = np.where(w_lower > 0, w_upper / w_lower, 1.0)
                alpha_local = np.log(np.clip(speed_ratio, 1e-6, None)) / np.log(z_upper / z_lower)

            wind_ts_hub_height = w_lower * (hub_height / z_lower) ** alpha_local

        wind_ts_series = pd.Series(wind_ts_hub_height)
        if wts_smoothing:
            wind_ts = wind_ts_series.rolling(window=3, center=True, min_periods=1).mean().values
        else:   
            wind_ts = wind_ts_series.values
        num_turbines = capacity / (rated_power_kw / 1000)

        if single_turb_curve:
            table_ws, table_kw = turbine_power_table(turbine_model, turbs)
            single_turbine_kw = np.interp(
                wind_ts,
                table_ws,
                table_kw,
                left=0, right=rated_power_kw
            )
            total_farm_power_mw = (single_turbine_kw * num_turbines) / 1e3
        else:
            farm_power_curve = generate_farm_power_curve(turbine_model, num_turbines)
            total_farm_power_mw = np.interp(
                wind_ts, 
                farm_power_curve['wind_speed_ms'], 
                farm_power_curve['power_kw'] / 1e3
        )
        if power_smoothing:
            total_farm_power_mw = pd.Series(total_farm_power_mw).rolling(
                window=6, center=True, min_periods=1
            ).mean().values
            
        if wake_loss_factor is not None:
            total_farm_power_mw *= wake_loss_factor

        return total_farm_power_mw
    except Exception as e:
        if verbose:
            print(f"Could not process farm at ({lat}, {lon}). Error: {e}")
        return None

def get_correction_factor(calc_series, act_series):
    """
    Calculates a robust correction factor to scale estimated power to actual power,
    filtering out anomalous periods where the relationship deviates significantly.

    Parameters:
    -----------
    calc_series : pd.Series
        Time series of estimated/calculated power generation.
    act_series : pd.Series
        Time series of actual power generation.

    Returns:
    --------
    float
        The calculated correction factor.
    """
    valid_hours = (calc_series > 10) & (act_series > 10)
    if valid_hours.sum() < 10:
        return 1.0  # No valid data to calculate factor
    
    calc_sum = calc_series[valid_hours]
    calc_act = act_series[valid_hours]
    factor = calc_act.sum() / calc_sum.sum()
    # ratios = act_series[valid_hours] / calc_series[valid_hours]

    # median_ratio = ratios.median()

    # factor_mask = (ratios > median_ratio * 0.7) & (ratios < median_ratio * 1.3)
    # if factor_mask.sum() > 10:
    #     clean_calc = calc_series[valid_hours][factor_mask]
    #     clean_actual = act_series[valid_hours][factor_mask]
        
    #     factor = clean_actual.sum() / clean_calc.sum()
    # else:
    #     factor = act_series.sum() / calc_series.sum()

    return factor


#Step 14: what estimate_power_final does with a GHI above 0 and below min_irr. "zero" (the paper:
#values below 10 W/m2 are filtered out) sets it to 0; "raise" (to step 13) raised it to min_irr.
MIN_IRR_ZERO, MIN_IRR_RAISE = "zero", "raise"
MIN_IRR_RULES = (MIN_IRR_ZERO, MIN_IRR_RAISE)
#Step 14: the default mounting rule ("> 50 MW and start year >= 2019: single-axis tracking"); a farm
#is a tracker under it only south of tracking_max_lat when that is given (estimate_power_final)
TRACKING_MIN_MW = 50.0
TRACKING_FROM_YEAR = 2019


def default_tracking(capacity_mw, start_year, tech_type, lat, tracking_max_lat=None) -> bool:
    """The default mounting rule of estimate_power_final: single-axis tracking for a farm of more
    than TRACKING_MIN_MW with a start year from TRACKING_FROM_YEAR, or whose technology names
    tracking ("track"). tracking_max_lat (step 14, an option; None as before): the size and year
    rule applies only at latitudes (absolute) below it; a farm the register lists as tracking stays
    a tracker."""
    if 'track' in str(tech_type).lower():
        return True
    is_large = capacity_mw > TRACKING_MIN_MW
    is_modern = start_year is not None and isinstance(start_year, (int, float)) and start_year >= TRACKING_FROM_YEAR
    if tracking_max_lat is not None and abs(float(lat)) >= float(tracking_max_lat):
        return False
    return bool(is_large and is_modern)


def estimate_power_final(country, lat, lon, capacity_mw, capacity_rating, status, tech_type, xrds,
                         y_idx, x_idx, Spatial_interpolation, min_irr, twilight_zenith_limit,
                         smoothing_window_hours=None, performance_ratio=0.85,
                         start_year=None, prod_year=None, enforce_start_year=False, mounting_type='default',
                         ignore_status_check=False, surface_tilt=None, min_irr_rule=MIN_IRR_ZERO,
                         tracking_max_lat=None):
    """PV output in W (pandas Series on the weather times) of one farm.

    Time label (step 14): CERRA's GHI at valid time t is the mean over (t - 1 h, t]; the solar
    position is taken at t - 30 min, the middle of that hour, and the result is shifted by one step
    (shift(-1)), so the value labelled t is the mean over [t, t + 1 h), as ENTSO-E's hours (labelled
    by their start). The last label of a month has no next step and is 0 (always night in Europe).

    surface_tilt (step 14): the tilt in degrees of a fixed (not tracking) system, facing the
    equator; None: |lat| - 5 (the utility farms). min_irr_rule: what is done with 0 < GHI < min_irr
    (MIN_IRR_RULES; default "zero"). tracking_max_lat: see default_tracking."""

    # 0. Initial Status Checks. The pipeline decides which rows count from their dates
    # (wind_fleet.in_operation) and skips this check; the status does not enter the model.
    if not ignore_status_check and status not in operating_farms(country, "solar"):
        return None
    if enforce_start_year and isinstance(start_year, (int, float)) and start_year > prod_year:
        return None

    try:
        # 1. Weather Data Extraction
        if Spatial_interpolation:
            ssrd = interpolate_idw(xrds, lat, lon, 'irradiance', y_idx, x_idx, ref_height_idx=None, neighbors=4)
            ws = interpolate_idw(xrds, lat, lon, 'wind_speed', y_idx, x_idx, ref_height_idx=None, neighbors=4)  
            temp = interpolate_idw(xrds, lat, lon, 'temperature', y_idx, x_idx, ref_height_idx=None, neighbors=4)
        else:
            ssrd = xrds['irradiance'].isel(y=y_idx, x=x_idx)
            ws = xrds['wind_speed'].isel(y=y_idx, x=x_idx)
            temp = xrds['temperature'].isel(y=y_idx, x=x_idx)

        al = xrds['albedo'].isel(y=y_idx, x=x_idx)

        # 2. Determine Capacity
        dc_ac_ratio = 1.25
        if capacity_rating == 'MWac':
            ac_capacity_mw = capacity_mw
            dc_capacity_mw = ac_capacity_mw * dc_ac_ratio
        elif capacity_rating == 'MWp/dc':
            dc_capacity_mw = capacity_mw
            ac_capacity_mw = dc_capacity_mw / dc_ac_ratio
        else:
            dc_capacity_mw = capacity_mw * dc_ac_ratio
            ac_capacity_mw = capacity_mw

        # 3. Prepare DataFrame
        if hasattr(ssrd, 'time'):
            time_idx = ssrd['time'].values
            ghi_vals = ssrd.values
        else:
            time_idx = xrds['time'].values
            ghi_vals = ssrd

        weather_df = pd.DataFrame(index=pd.to_datetime(time_idx).tz_localize('UTC'))
        # Safely extract values whether they are xarray, series, or numpy
        weather_df['ghi'] = ghi_vals if isinstance(ghi_vals, np.ndarray) else ghi_vals.values
        weather_df['temp_air'] = (temp.values if hasattr(temp, 'values') else temp) - 273.15
        weather_df['wind_speed'] = ws.values if hasattr(ws, 'values') else ws
        weather_df['albedo'] = al.values if hasattr(al, 'values') else al
        
        # Remove duplicates
        weather_df = weather_df[~weather_df.index.duplicated(keep='first')]
        weather_df.fillna(0, inplace=True)

        if min_irr:
            # step 14: the paper filters out values below min_irr (set to 0); until step 13 they were
            # raised to min_irr (min_irr_rule "raise")
            if min_irr_rule not in MIN_IRR_RULES:
                raise ValueError(f"min_irr_rule must be one of {MIN_IRR_RULES}, got {min_irr_rule!r}")
            low_mask = (weather_df['ghi'] > 0) & (weather_df['ghi'] < min_irr)
            weather_df.loc[low_mask, 'ghi'] = 0.0 if min_irr_rule == MIN_IRR_ZERO else min_irr

        # 4. Solar Position Shift (Geometric Alignment)
        # Shift -30 mins (Center of accumulation interval)
        location = pvlib.location.Location(latitude=lat, longitude=lon, tz='UTC')
        solar_time_index = weather_df.index - pd.Timedelta(minutes=30)
        solar_position = location.get_solarposition(times=solar_time_index)
            
        # 5. Decomposition
        # Using .values on inputs forces pvlib to work in Numpy mode
        sol_zenith_vals = solar_position['zenith'].values
        sol_azimuth_vals = solar_position['azimuth'].values
        sol_app_zenith_vals = solar_position['apparent_zenith'].values
        
        zenith_for_decomposition = sol_zenith_vals.copy()
        if twilight_zenith_limit:
            np.clip(zenith_for_decomposition, 0, twilight_zenith_limit, out=zenith_for_decomposition)
        else:
            np.clip(zenith_for_decomposition, 0, 87, out=zenith_for_decomposition)

        erbs_model = pvlib.irradiance.erbs(
            weather_df['ghi'].values, 
            zenith_for_decomposition, 
            weather_df.index
        )
        weather_df['dni'] = erbs_model['dni']
        weather_df['dhi'] = erbs_model['dhi']
        weather_df.fillna(0, inplace=True)

        # 6. Mounting Logic
        use_tracking = False
        if mounting_type == 'single_axis':
            use_tracking = True
        elif mounting_type == 'default':
            use_tracking = default_tracking(capacity_mw, start_year, tech_type, lat, tracking_max_lat)

        if use_tracking:
            tracker_data = pvlib.tracking.singleaxis(
                apparent_zenith=sol_app_zenith_vals,
                solar_azimuth=sol_azimuth_vals,
                axis_tilt=0, axis_azimuth=180, max_angle=60, backtrack=True, gcr=0.4
            )
            # Use np.nan_to_num as these are numpy arrays
            surface_tilt = np.nan_to_num(tracker_data['surface_tilt'], nan=0)
            surface_azimuth = np.nan_to_num(tracker_data['surface_azimuth'], nan=180)
        else:
            surface_tilt = abs(lat) - 5 if surface_tilt is None else float(surface_tilt)
            surface_azimuth = 180 if lat > 0 else 0

        # 7. POA Calculation
        dni_extra = pvlib.irradiance.get_extra_radiation(weather_df.index).values

        poa_irradiance = pvlib.irradiance.get_total_irradiance(
            surface_tilt=surface_tilt,
            surface_azimuth=surface_azimuth,
            solar_zenith=sol_app_zenith_vals,
            solar_azimuth=sol_azimuth_vals,
            dni=weather_df['dni'].values,
            ghi=weather_df['ghi'].values,
            dhi=weather_df['dhi'].values,
            dni_extra=dni_extra,
            albedo=weather_df['albedo'].values,
            model='haydavies'
        )

        # 8. Effective Irradiance
        aoi = pvlib.irradiance.aoi(
            surface_tilt, 
            surface_azimuth, 
            sol_app_zenith_vals, 
            sol_azimuth_vals
        )
        iam = pvlib.iam.ashrae(aoi, b=0.05)
        iam_diffuse = pvlib.iam.ashrae(60, b=0.05)
        
        effective_irradiance = (
            poa_irradiance['poa_direct'] * iam + 
            poa_irradiance['poa_diffuse'] * iam_diffuse
        )

        # 9. Cell Temperature
        if capacity_mw < 1.0:
             temp_model_name = 'close_mount_glass_glass'
        else:
             temp_model_name = 'open_rack_glass_glass'
        
        temperature_model_parameters = pvlib.temperature.TEMPERATURE_MODEL_PARAMETERS['sapm'][temp_model_name]
        
        cell_temperature = pvlib.temperature.sapm_cell(
            poa_irradiance['poa_global'], 
            weather_df['temp_air'].values,
            weather_df['wind_speed'].values,
            **temperature_model_parameters,
        )

        # 10. Power Calculation
        dc_capacity_watts = dc_capacity_mw * 1_000_000
        
        power_dc = pvlib.pvsystem.pvwatts_dc(
            effective_irradiance=effective_irradiance,
            temp_cell=cell_temperature,
            pdc0=dc_capacity_watts,
            gamma_pdc=-0.004,
            temp_ref=25.0
        )

        ac_capacity_watts = ac_capacity_mw * 1_000_000
        
        power_ac_vals = pvlib.inverter.pvwatts(
            pdc=power_dc,
            pdc0=ac_capacity_watts,
            eta_inv_nom=0.96
        )
        
        night_mask = sol_zenith_vals > 85
        power_ac_vals[night_mask] = 0.0

        # 11. Final Packaging
        power_ac = pd.Series(power_ac_vals, index=weather_df.index)
        power_ac = power_ac * performance_ratio
        
        # Shift -1 (hour): the GHI at t is the mean over (t - 1 h, t], so after the shift the value
        # labelled t is the mean over [t, t + 1 h) (interval ending -> interval starting)
        power_ac = power_ac.shift(-1)

        if smoothing_window_hours is not None and smoothing_window_hours > 0:
            power_ac = power_ac.rolling(window=smoothing_window_hours, center=True, win_type='gaussian').mean(std=smoothing_window_hours/3)
        
        return power_ac.fillna(0)

    except Exception as e:
        print(f"Could not process PV farm at ({lat}, {lon}). Error: {e}")
        return None

CSP_TROUGH_NS = "trough_ns"   # parabolic trough (or linear Fresnel), horizontal north-south axis
CSP_TOWER = "tower"           # power tower: two-axis heliostats, no incidence factor
CSP_COLLECTORS = (CSP_TROUGH_NS, CSP_TOWER)


def csp_incidence_factor(zenith_deg, azimuth_deg) -> np.ndarray:
    """cos(theta) of a collector with a horizontal north-south axis that tracks the sun about it
    (step 15): sqrt(1 - (sin(zenith) cos(azimuth))^2); azimuth from north (or south: the square is
    the same). 1 with the sun due east or west, cos(zenith) at solar noon."""
    s = np.sin(np.radians(np.asarray(zenith_deg, dtype=np.float64))) * np.cos(np.radians(np.asarray(azimuth_deg, dtype=np.float64)))
    return np.sqrt(np.clip(1.0 - s * s, 0.0, 1.0))


def estimate_csp_power_final(lat, lon, capacity_mw, xrds, y_idx, x_idx, Spatial_interpolation, min_irr,
                             twilight_zenith_limit, smoothing_window_hours=None, dni_ref=900.0,
                             min_irr_rule=MIN_IRR_ZERO, collector=CSP_TROUGH_NS):
    """Solar-thermal (CSP) output in W of one plant (step 14, an option: config.PV_SOLAR_THERMAL_MODEL
    "csp"), on the time axis and with the time label of estimate_power_final (the value labelled t
    is the mean over [t, t + 1 h)).

    The model of estimate_csp_power (Fig. 1 of the paper): power = DNI / dni_ref x capacity, capped
    at the capacity, DNI from GHI by the Erbs decomposition. As for PV: the GHI near the plant (IDW
    of the 4 nearest cells with Spatial_interpolation), the same low-irradiance rule, the solar
    position at the middle of the accumulation hour (t - 30 min), the zenith capped at
    twilight_zenith_limit (87 if not given) for the decomposition, nothing with the sun more than
    85 degrees from the zenith, the same shift and smoothing. No storage and no performance ratio.

    collector (step 15): CSP_TROUGH_NS (default) multiplies the DNI by csp_incidence_factor before
    the division by dni_ref; CSP_TOWER takes the DNI as it is."""
    if collector not in CSP_COLLECTORS:
        raise ValueError(f"collector must be one of {CSP_COLLECTORS}, got {collector!r}")
    try:
        if Spatial_interpolation:
            ssrd = interpolate_idw(xrds, lat, lon, 'irradiance', y_idx, x_idx, ref_height_idx=None, neighbors=4)
        else:
            ssrd = xrds['irradiance'].isel(y=y_idx, x=x_idx)
        time_idx = ssrd['time'].values if hasattr(ssrd, 'time') else xrds['time'].values
        weather_df = pd.DataFrame(index=pd.to_datetime(time_idx).tz_localize('UTC'))
        weather_df['ghi'] = np.asarray(ssrd.values if hasattr(ssrd, 'values') else ssrd, dtype=np.float64)
        weather_df = weather_df[~weather_df.index.duplicated(keep='first')]
        weather_df.fillna(0, inplace=True)
        if min_irr:
            low_mask = (weather_df['ghi'] > 0) & (weather_df['ghi'] < min_irr)
            weather_df.loc[low_mask, 'ghi'] = 0.0 if min_irr_rule == MIN_IRR_ZERO else min_irr

        location = pvlib.location.Location(latitude=lat, longitude=lon, tz='UTC')
        solar_position = location.get_solarposition(times=weather_df.index - pd.Timedelta(minutes=30))
        zenith = solar_position['zenith'].values
        zenith_dec = np.clip(zenith.copy(), 0, twilight_zenith_limit if twilight_zenith_limit else 87)
        dni = np.nan_to_num(np.asarray(pvlib.irradiance.erbs(weather_df['ghi'].values, zenith_dec,
                                                             weather_df.index)['dni'], dtype=np.float64))
        if collector == CSP_TROUGH_NS:
            dni = dni * csp_incidence_factor(zenith, solar_position['azimuth'].values)
        cap_w = float(capacity_mw) * 1_000_000
        power = np.minimum(np.maximum(dni, 0.0) / float(dni_ref) * cap_w, cap_w)
        power[zenith > 85] = 0.0
        power_ac = pd.Series(power, index=weather_df.index).shift(-1)
        if smoothing_window_hours is not None and smoothing_window_hours > 0:
            power_ac = power_ac.rolling(window=smoothing_window_hours, center=True, win_type='gaussian').mean(
                std=smoothing_window_hours / 3)
        return power_ac.fillna(0)
    except Exception as e:
        print(f"Could not process CSP plant at ({lat}, {lon}). Error: {e}")
        return None


def estimate_csp_power(lat, lon, capacity_mw, status, ssrd, ws, temp, al, dni_ref=900):
    """
    Estimates Concentrated Solar Power (CSP) farm power production using a simplified model.

    This model scales power output based on Direct Normal Irradiance (DNI) relative
    to a reference DNI for rated capacity.

    Args:
        lat (float): Latitude of the solar farm.
        lon (float): Longitude of the solar farm.
        capacity_mw (float): Total AC capacity of the farm in MW.
        status (str): The operational status of the farm.
        ssrd (xarray.DataArray): Time series of surface solar radiation downards (GHI).
        ws (xarray.DataArray): Time series of 10m wind speed (not used in this simple model).
        temp (xarray.DataArray): Time series of 2m temperature (not used in this simple model).
        al (xarray.DataArray): Time series of albedo (not used in this simple model).
        dni_ref (float, optional): Reference DNI at which the plant reaches its rated capacity (W/m^2).
                                 Defaults to 900 W/m^2.

    Returns:
        pandas.Series: Time series of estimated AC power in watts, or None if not operational.
    """
    try:
        # 1. Prepare weather DataFrame
        time_idx = ssrd.time.values
        weather_df = pd.DataFrame(index=pd.to_datetime(time_idx).tz_localize('UTC'))
        weather_df['ghi'] = ssrd.values
        weather_df.fillna(0, inplace=True)

        # 2. Get solar position and DNI
        location = pvlib.location.Location(latitude=lat, longitude=lon, tz='UTC')
        solar_position = location.get_solarposition(times=weather_df.index)
        
        # Use ERBS model to estimate DNI from GHI
        erbs_model = pvlib.irradiance.erbs(weather_df['ghi'], solar_position['zenith'], weather_df.index)
        dni = erbs_model['dni'].fillna(0)

        # 3. Calculate power based on DNI
        # Simple linear scaling of power with DNI up to the reference level
        ac_capacity_watts = capacity_mw * 1_000_000
        
        # Power is proportional to DNI, capped at the plant's AC capacity
        power_ac = (dni / dni_ref) * ac_capacity_watts
        power_ac[power_ac > ac_capacity_watts] = ac_capacity_watts
        power_ac[dni <= 0] = 0 # No power if there's no DNI

        return power_ac.fillna(0)

    except Exception as e:
        print(f"Could not process CSP farm at ({lat}, {lon}). Error: {e}")
        return None
    
# Countries whose wind tracker rows are modelled. Georgia is in weather_energy_monthly's country
# list but has never had wind modelled; it stays out so that the GE series do not change.
WIND_COUNTRIES = frozenset({
    "Sweden", "Norway", "Finland", "Denmark", "Netherlands", "Germany", "United Kingdom",
    "Belgium", "France", "Austria", "Switzerland", "Italy", "Spain", "Portugal", "Greece",
    "Ireland", "Croatia", "Slovenia", "Czech Republic", "Slovakia", "Serbia", "Moldova",
    "Romania", "Bulgaria", "Hungary", "Poland", "Lithuania", "Latvia", "Estonia", "Luxembourg",
    "Bosnia and Herzegovina", "Cyprus", "Montenegro", "North Macedonia", "Kosovo", "Ukraine",
    "Albania", "Åland Islands",
})


def operating_farms(country, power_type):
    """
    Returns the tracker statuses that count as operating for a country.

    Wind: exactly "operating" for every modelled country (WIND_COUNTRIES), and nothing for other
    countries. Until v1.2.0 some countries also accepted construction, pre-construction or shelved
    rows; see wind_fleet.V120_EXTRA_WIND_STATUSES. The 2025 wind fleet also needs a start year
    (wind_fleet.fleet_2025_reason).

    Args:
        country (str): The tracker's Country/Area name (e.g. 'Norway').
        power_type (str): 'wind' or 'solar'.

    Returns:
        list: A list of operational statuses.
    """

    if power_type == 'wind':
        return ["operating"] if country in WIND_COUNTRIES else []
    elif power_type == 'solar':
        operating_dict = {
            "Sweden": ["operating"],
            "Norway": ["operating"],
            "Finland": ["operating"],
            "Denmark": ["operating"],
            "Netherlands": ["operating"],
            "Germany": ["operating"],
            "United Kingdom": ["operating"],
            "Belgium": ["operating"],
            "France": ["operating"],
            "Austria": ["operating"],
            "Switzerland": ["operating"],
            "Italy": ["operating"],
            "Spain": ["operating"],
            "Portugal": ["operating"],
            "Greece": ["operating"],
            "Ireland": ["operating"],
            "Croatia": ["operating"],
            "Slovenia": ["operating"],
            "Czech Republic": ["operating"],
            "Slovakia": ["operating"],
            "Serbia": ["operating"],
            "Moldova": ["operating"],
            "Romania": ["operating"],
            "Bulgaria": ["operating"],
            "Hungary": ["operating"],
            "Poland": ["operating"],
            "Lithuania": ["operating"],
            "Latvia": ["operating"],
            "Estonia": ["operating"],
            "Luxembourg": ["operating"],
            "Iceland": ["operating"],
            "Bosnia and Herzegovina": ["operating"],
            "Cyprus": ["operating"],
            "Montenegro": ["operating"],
            "North Macedonia": ["operating"],
            "Kosovo": ["operating"],
            "Ukraine": ["operating"],
            "Albania": ["operating"],
            "Åland Islands": ["operating"]
        }
    else:
        raise ValueError("power_type must be either 'wind' or 'solar'")

    return operating_dict.get(country, [])

def process_data(data_array):
    """
    Processes the ssrd data array to calculate differential values,
    replicating the MATLAB script's logic.
    """
    datadiff = data_array.diff(dim='valid_time')
    

    time_coords = data_array.coords['valid_time']
    
    max_leadtime = 6
    results = []
    for i in range(0, len(time_coords), max_leadtime):
        chunk = data_array.isel(valid_time=slice(i, i + max_leadtime))
        # First value is as-is
        first_step = chunk.isel(valid_time=0)
        # Subsequent values are differences
        diff_steps = chunk.diff(dim='valid_time')
        
        # Combine them
        processed_chunk = xr.concat([first_step.expand_dims('valid_time'), diff_steps], dim='valid_time')
        results.append(processed_chunk)

    final_data_array = xr.concat(results, dim='valid_time')
    
    datadiff_values = final_data_array.values
    
    num_times = data_array.shape[2]
    datadiff_np = np.zeros_like(data_array.values)
    ser_time_diff_np = []
    
    count = 1
    count2 = 0
    for i in range(num_times):
        if count2 >= len(data_array['valid_time']):
            break # Avoid index error
            
        if count == 1:
            datadiff_np[i, :, :] = data_array.isel(valid_time=count2).values
        else:
            # Ensure we don't go out of bounds on the previous step
            if count2 > 0:
                datadiff_np[i, :, :] = data_array.isel(valid_time=count2).values - data_array.isel(valid_time=count2 - 1).values
        
        ser_time_diff_np.append(data_array.coords['valid_time'].values.flatten()[count2])
        
        count += 1
        if count > max_leadtime:
            count = 1
        count2 += 1
        
    return np.array(ser_time_diff_np), datadiff_np

def get_bidding_zone_mapping(zone):
    """
    Returns a list of place names for a given bidding zone.

    For NO1-NO5, SE1-SE4 and (step 8) DK1-DK2 this is a fallback only: zones are assigned from
    coordinates (bidding_zones.assign_zones), and these names are used for tracker rows without
    valid coordinates. Zone borders do not follow counties, so names alone misplace farms (every
    Vestland wind farm would go to NO5).
    """
    zone_dict = {
        'NO1': [ 'Viken', 'Innland', 'Innlandet', 'Oslo', 'Vestfold', 'Østfold', 'Akershus', 'Buskerud', 'Hedmark', 'Oppland'],
        'NO2': [ 'Agder', 'Adger', 'Rogaland', 'Telemark', 'Vest-Agder', 'Aust-Agder', 'Stavanger'],
        'NO3': [ 'Møre og Romsdal', 'More og Romsdal', 'Trøndelag', 'Trondelag', 'Sør-Trøndelag', 'Nord-Trøndelag', 'Selbu', 'Osen'],
        'NO4': [ 'Nordland', 'Troms og Finnmark', 'Troms', 'Finnmark', 'Lebesby', 'Bo'],
        'NO5': [ 'Vestland', 'Hordaland', 'Sogn og Fjordane'],
        'SE1': [ 'Norrbotten County', 'Norrbottens län', 'Norbotten', 'Piteå', 'Boden', 'Luleå', 'Gällivare', 'Kiruna', 'Jokkmokk', 'Haparanda', 'Kalix', 'Älvsbyn', 'Arjeplog', 'Arvidsjaur', 'Överkalix', 'Övertorneå', 'Pajala'],
        'SE2': [ 'Västerbotten County', 'Västerbottens län', 'Jämtland County', 'Jämtlands län', 'Västernorrland County', 'Västernorrland',
                 'Skellefteå', 'Lycksele', 'Umeå', 'Sundsvall', 'Härnösand', 'Ånge', 'Östersund', 'Åre', 'Strömsund', 'Västernorrlands län', 'Krokom', 'Berg', 'Bräcke', 'Ragunda', 'Sollefteå', 'Kramfors', 'Timrå', 'Åsele', 'Dorotea', 'Vilhelmina', 'Storuman', 'Sorsele', 'Malå', 'Norsjö', 'Robertsfors', 'Vindeln', 'Vännäs', 'Bjurholm', 'Nordmaling'],
        'SE3': ['Gävleborg County', 'Gävleborg', 'Dalarna County', 'Dalecarlia', 'Uppsala County', 'Västmanland County',
                'Värmland County', 'Örebro County', 'Stockholm County', 'Södermanland County', 'Gotland County', 'Gotland',
                'Västra Götaland County', 'Västra Götaland', 'Västra Götalands län', 'Östergötland County', 'Östergötlands län', 'Jönköping County', 'Jönköping',
                'Gävle', 'Sandviken', 'Hudiksvall', 'Falun', 'Borlänge', 'Karlstad', 'Västerås', 'Örebro', 'Uppsala', 'Stockholm', 'Norrtälje', 'Göteborg', 'Mariestad',
                'Södermanlands län', 'Uppsala län', 'Värmlands län', 'Örebro län', 'Västmanlands län', 'Dalarnas län', 'Gävleborgs län', 'Stockholms län', 'Södertälje', 'Nacka', 'Eskilstuna', 'Linköping', 'Norrköping', 'Motala', 'Mjölby', 'Finspång', 'Valdemarsvik', 'Söderköping', 'Åtvidaberg', 'Kinda', 'Ydre', 'Boxholm', 'Ödeshög', 'Vadstena'],
        'SE4': ['Halland County', 'Halland', 'Kronoberg County', 'Kalmar County', 'Kalmar', 'Blekinge County', 'Blekinge', 'Skåne County', 'Skane',
                'Malmö', 'Helsingborg', 'Lund', 'Karlskrona', 'Växjö', 'Halmstad', 'Falkenberg', 'Varberg',
                'Skåne län', 'Blekinge län', 'Kronobergs län', 'Hallands län', 'Kalmar län', 'Kristianstad', 'Landskrona', 'Trelleborg', 'Ängelholm', 'Hässleholm', 'Eslöv', 'Ystad', 'Simrishamn', 'Tomelilla', 'Sjöbo', 'Skurup', 'Svedala', 'Vellinge', 'Lomma', 'Burlöv', 'Staffanstorp', 'Kävlinge', 'Höör', 'Hörby', 'Bromölla', 'Osby', 'Östra Göinge', 'Perstorp', 'Klippan', 'Åstorp', 'Bjuv', 'Svalöv', 'Båstad', 'Laholm', 'Hylte', 'Ljungby', 'Markaryd', 'Älmhult', 'Alvesta', 'Lessebo', 'Tingsryd', 'Uppvidinge', 'Nybro', 'Emmaboda', 'Torsås', 'Mörbylånga', 'Borgholm', 'Oskarshamn', 'Mönsterås', 'Högsby', 'Hultsfred', 'Vimmerby', 'Västervik'],
        'DK1': [
            # Regions
            'North Denmark Region', 'Central Denmark Region', 'Region of Southern Denmark', 
            # Specific Areas/Islands
            'Kattegat', 'Ringkobing', 'Samsø Municipality', 'Jutland', 'Langeland', 'Sønderland', 'Jammerbugt', 'North Jutland', 'North Denmark', 'Anholt',
            # Cities/Locations found in CSV
            'Aabenraa', 'Aarhus', 'Assens', 'Herning', 'Hjørring', 'Horsens', 'Ikast-Brande', 'Kolding', 'Lemvig', 'Læsø', 
            'Mariagerfjord', 'Middelfart', 'Norddjurs', 'Nordfyns', 'Odense', 'Randers', 'Ringkøbing-Skjern', 'Silkeborg', 
            'Svendborg', 'Sønderborg', 'Varde', 'Vejle', 'Viborg', 'Frederikshavn', 'Brønderslev', 'Skive', 'Holstebro', 'Thisted',
            'Karlby', 'Hvide Sande', 'Thyboron', 'Thyborøn', 'Hanstholm', 'Oksby', 'Vejers', 'Esbjerg', 'Søndervig', 
            'Grenaa', 'Logstor', 'Vestervig', 'Harboøre', 'Klitmøller', 'Venner',
            # Projects
            'Aalborg CSP-Brønderslev CSP with ORC project', 'Dronninglund A solar project', 'Agersted solar farm', 'Arla solar farm'
        ],
        'DK2': [
            # Regions
            'Region Zealand', 'Capital Region of Denmark', 'Zealand', 'Sjælland', 'Hovedstaden',
            # Specific Areas/Islands
            'Bornholm', 'Lolland', 'Falster', 'Møn', 'Sprogø', 'Hesselø',
            # Cities/Locations found in CSV
            'Rødby', 'Rødbyhavn', 'Ballerup', 'Faxe', 'Guldborgsund', 'Holbæk', 'Hvidovre', 'Ishøj', 'Tårnby', 'Vordingborg', 'Kalundborg',
            'Amager', 'Avedøre', 'Højerup', 'Gedser', 'Store Heddinge', 'Klintholm Havn', 'Rågeleje', 'Magleskov Huse', 'Hyllekrog', 'Borre'
        ],
    }
    if zone not in zone_dict:
        raise ValueError(f"Bidding zone '{zone}' not found.")
    return zone_dict[zone]

def get_area_code_mapping():
    """
    Returns a dictionary mapping country codes to their respective area codes.
    """
    mapping = {
            "Denmark": ["10YDK-1--------W", "10YDK-2--------M"], 
            "Denmark (DK)": ["10YDK-1--------W", "10YDK-2--------M"],
            "DK1": ["10YDK-1--------W"],
            "DK2": ["10YDK-2--------M"],
            "NO1": ["10YNO-1--------2"],
            "NO2": ["10YNO-2--------T"],
            "NO3": ["10YNO-3--------J"],
            "NO4": ["10YNO-4--------9"],
            "NO5": ["10Y1001A1001A48H"],
            "SE1": ["10Y1001A1001A44P"],
            "SE2": ["10Y1001A1001A45N"],
            "SE3": ["10Y1001A1001A46L"],
            "SE4": ["10Y1001A1001A47J"],
            "Austria (AT)": ["10YAT-APG------L"],
            "Bosnia and Herz. (BA)": ["10YBA-JPCC-----D"],
            "Belgium (BE)": ["10YBE----------2"],
            "Bulgaria (BG)": ["10YCA-BULGARIA-R"],
            "Switzerland (CH)": ["10YCH-SWISSGRIDZ"],
            "Cyprus (CY)": ["10YCY-1001A0003J"],
            "Czech Republic (CZ)": ["10YCZ-CEPS-----N"],
            "Germany (DE)": ["10Y1001A1001A83F"], 
            "Estonia (EE)": ["10Y1001A1001A39I"],
            "Spain (ES)": ["10YES-REE------0"],
            "Finland (FI)": ["10YFI-1--------U"],
            "France (FR)": ["10YFR-RTE------C"],
            # Updated UK mappings:
            "United Kingdom (UK)": ["10Y1001A1001A92E"],
            "Great Britain (GB)": ["10YGB----------A"],
            "Northern Ireland (UK)": ["10Y1001A1001A59C"], # Added this
            "Georgia (GE)": [], 
            "Greece (GR)": ["10YGR-HTSO-----Y"],
            "Croatia (HR)": ["10YHR-HEP------M"],
            "Hungary (HU)": ["10YHU-MAVIR----U"],
            "Ireland (IE)": ["10YIE-1001A00010"],
            "Italy (IT)": ["10YIT-GRTN-----B"],
            "Lithuania (LT)": ["10YLT-1001A0008Q"],
            "Luxembourg (LU)": ["10YLU-CEGEDEL-NQ"],
            "Latvia (LV)": ["10YLV-1001A00074"],
            "Moldova (MD)": ["10Y1001A1001A990"],
            "Montenegro (ME)": ["10YCS-CG-TSO---S"],
            "North Macedonia (MK)": ["10YMK-MEPSO----8"],
            "Netherlands (NL)": ["10YNL----------L"],
            "Norway (NO)": ["10YNO-0--------C"], 
            "Poland (PL)": ["10YPL-AREA-----S"],
            "Portugal (PT)": ["10YPT-REN------W"],
            "Romania (RO)": ["10YRO-TEL------P"],
            "Serbia (RS)": ["10YCS-SERBIATSOV"],
            "Sweden (SE)": ["10YSE-1--------K"], 
            "Slovenia (SI)": ["10YSI-ELES-----O"],
            "Slovakia (SK)": ["10YSK-SEPS-----K"],
            "Kosovo (XK)": ["10Y1001C--00100H"],
        }
    return mapping


def get_timezone_mapping():
    """
    Returns a dictionary mapping country names/codes to their respective timezones.
    """
    # Default to CET/CEST for most of Europe
    cet_timezone = 'Europe/Copenhagen' # Representative for CET
    eet_timezone = 'Europe/Helsinki'   # Representative for EET
    wet_timezone = 'Europe/Lisbon'     # Representative for WET (Portugal)
    uk_timezone = 'Europe/London'      # UK/Ireland

    mapping = {
        # Western European Time (WET) / UTC
        'Portugal (PT)': wet_timezone,
        'Ireland (IE)': uk_timezone,
        'IE(SEM)': uk_timezone,
        'NIE': uk_timezone,
        'United Kingdom (UK)': uk_timezone,
        
        # Eastern European Time (EET) / UTC+2
        'Bulgaria (BG)': eet_timezone,
        'Cyprus (CY)': eet_timezone,
        'Estonia (EE)': eet_timezone,
        'Finland (FI)': eet_timezone,
        'Greece (GR)': eet_timezone,
        'Lithuania (LT)': eet_timezone,
        'Latvia (LV)': eet_timezone,
        'Moldova (MD)': eet_timezone,
        'Romania (RO)': eet_timezone,
        'Ukraine (UA)': eet_timezone,
        
        # Central European Time (CET) / UTC+1
        # (Explicitly listing some, but could be default)
        'Austria (AT)': cet_timezone,
        'Belgium (BE)': cet_timezone,
        'Switzerland (CH)': cet_timezone,
        'Czech Republic (CZ)': cet_timezone,
        'Germany (DE)': cet_timezone,
        'Denmark (DK)': cet_timezone,
        'Spain (ES)': cet_timezone,
        'France (FR)': cet_timezone,
        'Croatia (HR)': cet_timezone,
        'Hungary (HU)': cet_timezone,
        'Italy (IT)': cet_timezone,
        'Luxembourg (LU)': cet_timezone,
        'Netherlands (NL)': cet_timezone,
        'Norway (NO)': cet_timezone,
        'Poland (PL)': cet_timezone,
        'Sweden (SE)': cet_timezone,
        'Slovenia (SI)': cet_timezone,
        'Slovakia (SK)': cet_timezone,
        
        # Bidding Zones (inherit from country)
        'NO1': cet_timezone, 'NO2': cet_timezone, 'NO3': cet_timezone, 'NO4': cet_timezone, 'NO5': cet_timezone,
        'SE1': cet_timezone, 'SE2': cet_timezone, 'SE3': cet_timezone, 'SE4': cet_timezone,
        'DK1': cet_timezone, 'DK2': cet_timezone,
    }
    return mapping

def get_correction_factor(calc_series, act_series):
    """
    Calculates a robust correction factor to scale estimated power to actual power,
    filtering out anomalous periods where the relationship deviates significantly.

    The function calculates the hourly ratio (Actual / Estimated), finds the median
    ratio to represent the "typical" scaling, and then computes the final factor
    using only hours where the ratio is within +/- 20% of this median. This prevents
    outliers (e.g., extreme weather events or data errors) from skewing the calibration.

    Parameters:
    -----------
    calc_series : pd.Series
        Time series of estimated/calculated power generation.
    act_series : pd.Series
        Time series of actual power generation.

    Returns:
    --------
    float
        The calculated correction factor.
    """
    valid_hours = (calc_series > 1) & (act_series > 1)
    ratios = act_series[valid_hours] / calc_series[valid_hours]

    if len(ratios) == 0:
        return 1.0

    # 2. Find the "typical" ratio (median)
    median_ratio = ratios.median()

    # 3. Create a mask for ratios that are within 20% of the median
    # This keeps the "stable" days and removes the outliers (days 4-7)
    factor_mask = (ratios > median_ratio * 0.8) & (ratios < median_ratio * 1.2)
    
    if factor_mask.sum() > 10:
        # Apply mask to the subset of valid_hours
        clean_calc = calc_series[valid_hours][factor_mask]
        clean_actual = act_series[valid_hours][factor_mask]
        
        # Calculate factor from the clean data
        factor = clean_actual.sum() / clean_calc.sum()
    else:
        # Fallback
        factor = act_series.sum() / calc_series.sum()
        
    return factor

# def timeseries_plot(actual_series, calculated_series, output_dir, renewable_type, factor, r_squared):
#     fig, ax = plt.subplots(figsize=(16, 7))
#     ax.plot(calculated_series.index, calculated_series.values, "x-", label=f"Estimated {renewable_type} Power (MW) as-built", color="red")
#     ax.plot(actual_series.index, actual_series.values, label=f"Actual {renewable_type} Power (MW)", alpha=0.7, linestyle="--", color="black")
#     ax.text(0.15, 0.95, fr"$\alpha = $ {factor:.4f}", transform=ax.transAxes, fontsize=16, va="top")
#     if not pd.isna(r_squared):
#         ax.text(0.15, 0.90, fr"$R^2 = $ {r_squared:.4f}", transform=ax.transAxes, fontsize=16, va="top")

#     ax.set_xlabel("Time")
#     ax.set_ylabel("Power (MW)")
#     ax.set_title(f"{renewable_type} Power Generation for {COUNTRY_CODE} - {month_number}-{YEAR}")
#     ax.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
#     ax.grid(True)
#     ax.legend(loc="upper right")

#     out_svg = fig_dir / f"{renewable_type.lower()}_power_comparison_{month_number}_{YEAR}_{COUNTRY_CODE}.svg"
#     plt.savefig(out_svg, bbox_inches="tight", dpi=300)
#     plt.close(fig)
#     print(f"Figure saved to {out_svg}", flush=True)
