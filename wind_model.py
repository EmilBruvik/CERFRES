"""Wind farm power from CERRA multi-level wind speed, many farms at a time (step 12).

The model is functions.estimate_wind_power as the production run calls it (spatial_interpolation
True, no smoothing of wind speed or power, a farm power curve, wake_loss_factor 1.0), rewritten to
work on arrays of farms: every grid value is read once per month (read_cells), and each power curve
is built once per turbine (and specific power) instead of once per farm.

Per farm:
1. Wind speed at each model level: the 4 grid points nearest to the farm (squared distance in
   degrees) in the 3 x 3 window around its grid cell, weighted by 1 / (distance + 1e-8)
   (functions.interpolate_idw; idw_neighbours), with the longitude difference wrapped to
   [-180, 180] (step 12b; interpolate_idw does not wrap, which is wrong west of Greenwich).
2. At hub height: between the two levels around it with the local shear exponent from those two
   levels; below the lowest level (30 m) or at or above the highest (200 m) from the nearest level
   with the fixed exponent of estimate_wind_power (hub_wind). (estimate_wind_power failed for a hub
   of exactly 200 m and dropped the farm; no hub height of v1.3.0 was above 150 m.)
3. Power: the reference turbine's curve, smoothed with a Gaussian of the wind speed (standard
   deviation 0.6 + 0.1 v; functions.generate_farm_power_curve), interpolated at the hub wind speed,
   times the number of turbines (capacity / rated power). The curve is functions.turbine_power_table
   (step 14): turbine_models' table with negative power set to 0 and, where the table stops at rated
   power before 25 m/s (VestasV47_660kW_47, DOE_GE_1.5MW_77), held at rated power to 25 m/s. The raw
   curve, the smoothing, the wind-axis scaling and the wake Ct all read it (CurveBank.table).

Turbine modes (TURBINE_MODES):
- START_YEAR ("start-year", as v1.3.0): reference turbine and hub height from
  functions.map_turbine_model(start year, installation type). With this mode the result equals
  estimate_wind_power's wherever no longitude wrap is needed (farms whose 3 x 3 window lies east of
  Greenwich; tests/test_wind_model.py); west of Greenwich it uses the nearest cells instead.
- REGISTER ("register", step 12): the same reference turbine, but the row's own hub height and
  specific power (wind_turbines.py). Below cut-out, the wind speeds of the reference curve are
  multiplied by (specific power / reference specific power)^(1/3) (a turbine with more power per
  rotor area reaches its rated power at a higher wind speed); then the same smoothing. Specific
  powers are rounded to SP_STEP W/m2 for the curve cache.

Wakes (step 13; WAKE_MODES, config.WIND_WAKES, --wind-wakes): "jensen" multiplies the smoothed curve
of point 3 by the wake efficiency of the row's farm, eff(v) = farm power / (n x smoothed single-turbine
power), capped at 1, at the row's free-stream hub wind speed; "none" is the model of step 12. The wake
model is copied from the NO-reservoir study (CERFRES_CODE, functions.generate_farm_power_curve and
its helpers _ct_from_power_curve, _square_layout, _overlap_fraction, _wake_geometry_samples, with
which its NVE onshore runs were made; wake_decay_for from its
scripts/build_nve_offshore_timeseries.py): n turbines on a near-square grid spaced WAKE_SPACING_D
rotor diameters apart, a uniform wind rose in 5 degree bins, Jensen/Katic top-hat wakes with decay
k (onshore WAKE_K_ONSHORE; offshore wake_decay_for(n, **OFFSHORE_WAKE_DECAY)), deficits summed in
squares, Ct from the power curve (actuator disc), the power averaged over turbines and directions.
Here the curve is the row's (the reference curve with its wind axis scaled to the row's specific
power), and its rotor is the one of that specific power: Cp and so Ct then depend on the specific
power and the curve shape only, and the layout is in rotor diameters, so the rated power drops out.
n is the farm's turbine count (wind_farms.py), binned (wake_n_bin) and the specific power rounded to
WAKE_SP_STEP for the efficiency cache.

Time axis (step 13): the height-level files are forecasts from inits every 3 h at leads 3-5, so a
month file's valid_time runs from day 1 03:00 to day 1 of the next month 02:00. StitchedWind puts
the wind on the hours 01:00 of day 1 ... 00:00 of the next month (the solar files' axis): the first
two from the previous month's file (its last two steps), the last two of the month's file are left
to the next month (time_plan).

numpy and xarray only; turbine curves from turbine_models (through functions).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

START_YEAR, REGISTER = "start-year", "register"
TURBINE_MODES = (REGISTER, START_YEAR)
SP_STEP = 1.0                       # W/m2: specific powers are rounded to this for the curve cache
FARM_BLOCK = 4096                   # farms per block in hub_wind / power (memory: T x block x 8 bytes)
IDW_NEIGHBOURS = 4
#the farm curve's wind speed grid (functions.generate_farm_power_curve: 0 to 40 m/s, 0.25 m/s)
WS_GRID = np.arange(0.0, 40.0 + 0.25, 0.25)

#wakes (step 13; module docstring)
WAKES_JENSEN, WAKES_NONE = "jensen", "none"
WAKE_MODES = (WAKES_JENSEN, WAKES_NONE)
WAKE_SPACING_D = 8.6                 # rotor diameters (CERFRES_CODE default; NVE onshore runs)
WAKE_K_ONSHORE = 0.075               # Jensen wake decay onshore (CERFRES_CODE default)
OFFSHORE_WAKE_DECAY = dict(k_small=0.04, k_large=0.03, n_small=67, n_large=3000)
WAKE_DIRECTIONS_DEG = np.arange(0, 360, 5)
WAKE_SP_STEP = 10.0                  # W/m2: specific power rounding of the wake efficiency cache
WAKE_N_EXACT = 20                    # turbine counts up to this are used exactly; above, log bins
WAKE_N_BINS_PER_DOUBLING = 8         # bin width 2^(1/8) - 1 = 9 %
RHO = 1.225
CP_ETA = 0.94


# ------------------------------------------------------------------------------------ time axis

def time_plan(target, sources) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Where each target time is read: (source number, step in that source, filled), per target
    time. sources: the valid_time arrays of the sources, in order of preference (the month's file
    first). A target time no source has is filled from the nearest step of all sources (the later
    one at a tie); filled marks those."""
    target = np.asarray(target, dtype="datetime64[ns]")
    src = np.full(len(target), -1, dtype=np.int64)
    step = np.full(len(target), -1, dtype=np.int64)
    for k, times in enumerate(sources):
        if times is None:
            continue
        times = np.asarray(times, dtype="datetime64[ns]")
        pos = np.searchsorted(times, target)
        hit = (pos < len(times)) & (times[np.minimum(pos, len(times) - 1)] == target) & (src < 0)
        src[hit], step[hit] = k, pos[hit]
    filled = src < 0
    if filled.any():
        allt = [(k, j, t) for k, times in enumerate(sources) if times is not None
                for j, t in enumerate(np.asarray(times, dtype="datetime64[ns]"))]
        if not allt:
            raise ValueError("time_plan: no source has any time step")
        tt = np.array([t for _, _, t in allt], dtype="datetime64[ns]").astype(np.int64)
        for i in np.flatnonzero(filled):
            d = np.abs(tt - target[i].astype(np.int64))
            best = np.flatnonzero(d == d.min())
            b = best[np.argmax(tt[best])]
            src[i], step[i] = allt[b][0], allt[b][1]
    return src, step, filled


class StitchedWind:
    """The wind speed (time, level, y, x) of several files on one time axis (time_plan), read only
    where read_cells asks: each source once, over the steps it gives, in its own chunks."""

    def __init__(self, sources, target, plan=None):
        self.sources = list(sources)                 # xarray DataArrays (valid_time, level, y, x) or None
        self.target = np.asarray(target, dtype="datetime64[ns]")
        times = [None if s is None else s[s.dims[0]].values for s in self.sources]
        self.src, self.step, self.filled = time_plan(self.target, times) if plan is None else plan
        first = next(s for s in self.sources if s is not None)
        self.dims = first.dims
        self.shape = (len(self.target),) + tuple(first.shape[1:])

    def filled_times(self) -> list[tuple[np.datetime64, np.datetime64]]:
        """(target time, valid time it was filled from) of each filled hour."""
        out = []
        for i in np.flatnonzero(self.filled):
            s = self.sources[self.src[i]]
            out.append((self.target[i], s[s.dims[0]].values[self.step[i]]))
        return out

    def read_cells(self, cells: np.ndarray, time_block: int | None = None) -> np.ndarray:
        out = np.empty((len(self.target), self.shape[1], len(cells)), dtype=np.float32)
        for k, s in enumerate(self.sources):
            take = np.flatnonzero(self.src == k)
            if not len(take):
                continue
            lo, hi = int(self.step[take].min()), int(self.step[take].max())
            vals = read_cells(s.isel({s.dims[0]: slice(lo, hi + 1)}), cells,
                              time_block if time_block is not None else _chunk_steps(s))
            out[take] = vals[self.step[take] - lo]
        return out


def _chunk_steps(ws) -> int:
    chunks = getattr(ws, "encoding", {}).get("chunksizes") if hasattr(ws, "encoding") else None
    return int(chunks[0]) if chunks else 124


# ------------------------------------------------------------------------------------ weather

def wrap_lon(dlon: np.ndarray) -> np.ndarray:
    """A longitude difference in degrees, wrapped to [-180, 180]. Unchanged (exactly) where it
    already is within (-180, 180)."""
    dlon = np.asarray(dlon, dtype=np.float64)
    return dlon - 360.0 * np.round(dlon / 360.0)


def idw_neighbours(lat2d: np.ndarray, lon2d: np.ndarray, y_idx, x_idx, lat, lon,
                   neighbors: int = IDW_NEIGHBOURS) -> tuple[np.ndarray, np.ndarray]:
    """(flat cell index (n, k), weight (n, k)) of each farm's IDW neighbours, in the order and with
    the arithmetic of functions.interpolate_idw (squared degrees, no cos(latitude), 3 x 3 window),
    except that the longitude difference is wrapped to [-180, 180] (step 12b). CERRA's longitudes
    are 0-360 and the farms' -180..180; interpolate_idw does not wrap, so west of Greenwich every
    cell was about 360 degrees away and it took the westernmost cells of the window with almost
    equal weights. Where no wrap is needed the result is bit for bit interpolate_idw's."""
    lat2d = np.asarray(lat2d, dtype=np.float64)
    lon2d = np.asarray(lon2d, dtype=np.float64)
    ny, nx = lat2d.shape
    y_idx = np.asarray(y_idx, dtype=np.int64)
    x_idx = np.asarray(x_idx, dtype=np.int64)
    lat = np.asarray(lat, dtype=np.float64)
    lon = np.asarray(lon, dtype=np.float64)
    oy, ox = (a.ravel() for a in np.meshgrid(np.arange(-1, 2), np.arange(-1, 2), indexing="ij"))
    Y = y_idx[:, None] + oy[None, :]
    X = x_idx[:, None] + ox[None, :]
    valid = (Y >= 0) & (Y < ny) & (X >= 0) & (X < nx)
    Yc, Xc = np.clip(Y, 0, ny - 1), np.clip(X, 0, nx - 1)
    d = (lat2d[Yc, Xc] - lat[:, None]) ** 2 + wrap_lon(lon2d[Yc, Xc] - lon[:, None]) ** 2
    d = np.where(valid, d, np.inf)
    if (valid.sum(1) < neighbors).any():
        raise ValueError("a farm's window has fewer than the needed grid points")
    order = np.argsort(d, axis=1)[:, :neighbors]
    dn = np.take_along_axis(d, order, axis=1)
    w = 1 / (dn + 1e-8)
    w /= w.sum(axis=1, keepdims=True)
    cells = np.take_along_axis(Yc, order, axis=1) * nx + np.take_along_axis(Xc, order, axis=1)
    return cells, w


def read_cells(ws, cells: np.ndarray, time_block: int | None = None) -> np.ndarray:
    """ws at the given flat grid cells: (time, level, cell) float32. ws: (valid_time,
    heightAboveGround, y, x) as an xarray DataArray (read lazily, one level and time block at a
    time, so a month is never in memory whole) or a numpy array."""
    cells = np.asarray(cells, dtype=np.int64)
    if isinstance(ws, StitchedWind):
        return ws.read_cells(cells, time_block)
    nt, nl = ws.shape[0], ws.shape[1]
    if time_block is None:
        time_block = _chunk_steps(ws)
    out = np.empty((nt, nl, len(cells)), dtype=np.float32)
    for lev in range(nl):
        for a in range(0, nt, time_block):
            b = min(nt, a + time_block)
            if hasattr(ws, "isel"):
                block = ws.isel({ws.dims[0]: slice(a, b), ws.dims[1]: lev}).values
            else:
                block = np.asarray(ws[a:b, lev])
            out[a:b, lev, :] = block.reshape(b - a, -1)[:, cells]
    return out


def hub_wind(levels: np.ndarray, heights: np.ndarray, pos: np.ndarray, w: np.ndarray, hub: np.ndarray,
             alpha_fixed: np.ndarray) -> np.ndarray:
    """Hub-height wind speed (time, farm) float64.

    levels: (time, level, cell) from read_cells; pos (farm, k): column of each neighbour in levels;
    w (farm, k): IDW weights; hub (farm,) m; alpha_fixed (farm,): the exponent outside the levels."""
    heights = np.asarray(heights, dtype=np.float64)
    hub = np.asarray(hub, dtype=np.float64)
    nt = levels.shape[0]
    n = len(hub)
    out = np.empty((nt, n), dtype=np.float64)
    outside = (hub < heights.min()) | (hub >= heights.max())
    ref = np.abs(heights[None, :] - hub[:, None]).argmin(axis=1)
    lower = np.clip(np.searchsorted(heights, hub, side="right") - 1, 0, len(heights) - 2)
    for a in range(0, n, FARM_BLOCK):
        s = slice(a, min(n, a + FARM_BLOCK))
        idx = np.arange(s.start, s.stop)
        o = outside[idx]
        if o.any():
            j = idx[o]
            lev = ref[j]
            ws_ref = _idw_levels(levels, lev, pos[j], w[j])
            factor = (hub[j] / heights[lev]) ** alpha_fixed[j]
            out[:, j] = ws_ref * factor
        if (~o).any():
            j = idx[~o]
            lo = lower[j]
            w_lower = _idw_levels(levels, lo, pos[j], w[j])
            w_upper = _idw_levels(levels, lo + 1, pos[j], w[j])
            with np.errstate(divide="ignore", invalid="ignore"):
                speed_ratio = np.where(w_lower > 0, w_upper / w_lower, 1.0)
                alpha_local = np.log(np.clip(speed_ratio, 1e-6, None)) / np.log(heights[lo + 1] / heights[lo])
            out[:, j] = w_lower * (hub[j] / heights[lo]) ** alpha_local
    return out


def _idw_levels(levels: np.ndarray, lev: np.ndarray, pos: np.ndarray, w: np.ndarray) -> np.ndarray:
    """Sum over neighbours of levels[:, lev_f, pos_f,k] * w_f,k for each farm f, in neighbour order,
    each term float64 (as interpolate_idw: float32 values times float64 weights)."""
    acc = None
    for k in range(pos.shape[1]):
        term = levels[:, lev, pos[:, k]] * w[:, k]
        acc = term if acc is None else acc + term
    return acc


# ------------------------------------------------------------------------------------ curves

def smooth_curve(v: np.ndarray, p: np.ndarray) -> np.ndarray:
    """The curve (v, p) smoothed as functions.generate_farm_power_curve does, on WS_GRID (one
    turbine): the expected power for a Gaussian distribution of wind speeds around each grid speed
    with standard deviation 0.6 + 0.1 v, over 500 points from the curve's first to last speed."""
    v = np.asarray(v, dtype=np.float64)
    iv = np.linspace(v.min(), v.max(), 500)
    ip = np.interp(iv, v, np.asarray(p, dtype=np.float64))
    bin_width = iv[1] - iv[0]
    m = WS_GRID[:, None]
    s = 0.6 + 0.1 * m
    z = (iv[None, :] - m) / s
    pdf = np.exp(-z ** 2 / 2.0) / np.sqrt(2 * np.pi) / s
    return np.sum(ip[None, :] * (pdf * bin_width), axis=1)


def scale_wind_axis(v: np.ndarray, p: np.ndarray, ratio: float) -> np.ndarray:
    """The curve's wind speeds below cut-out (the last speed with power) times ratio, kept below
    cut-out and increasing; speeds at and above cut-out unchanged."""
    v = np.asarray(v, dtype=np.float64)
    cut = v[np.asarray(p) > 0].max()
    return np.where(v < cut, np.minimum(v * ratio, cut - 1e-3 + v * 1e-6), v)


# ------------------------------------------------------------------------------------ wakes
# Copied from CERFRES_CODE functions.py (NO-reservoir study, uncommitted version of December 2026):
# _ct_from_power_curve, _square_layout, _overlap_fraction, _wake_geometry_samples and the wake part
# of generate_farm_power_curve; wake_decay_for from its scripts/build_nve_offshore_timeseries.py.
# Changes: names without the underscore; the curve is per unit of rated power with the specific
# power giving the rotor area (ct_per_unit); identical geometric factors are merged with their
# weights summed (wake_geometry), which changes nothing but the rounding of the sum.

def ct_from_power_curve(ws, power_kw, rotor_d, eta=CP_ETA, rho=RHO):
    """Thrust coefficient from the power curve via actuator-disc theory
    (Cp = 4a(1-a)^2, Ct = 4a(1-a))."""
    area = np.pi * rotor_d ** 2 / 4
    with np.errstate(divide="ignore", invalid="ignore"):
        cp = power_kw * 1e3 / (eta * 0.5 * rho * area * ws ** 3)
    cp = np.clip(np.nan_to_num(cp, nan=0.0, posinf=0.0), 0.0, 16 / 27 - 1e-6)
    a_grid = np.linspace(0.0, 1 / 3, 1000)
    a = np.interp(cp, 4 * a_grid * (1 - a_grid) ** 2, a_grid)
    return 4 * a * (1 - a)


def ct_per_unit(ws, p_unit, specific_power):
    """ct_from_power_curve for a curve per unit of rated power and a specific power (W/m2): the
    rotor of rated power P has area P / specific power, so Cp = sp x p_unit / (eta rho v^3 / 2)."""
    rated_kw = 1000.0
    rotor = np.sqrt(4.0 * rated_kw * 1e3 / (np.pi * float(specific_power)))
    return ct_from_power_curve(ws, np.asarray(p_unit) * rated_kw, rotor)


def square_layout(n_turbines, spacing_D):
    """Near-square grid, coordinates in rotor diameters."""
    n_cols = int(np.ceil(np.sqrt(n_turbines)))
    idx = np.arange(n_turbines)
    return np.column_stack([idx % n_cols, idx // n_cols]).astype(float) * spacing_D


def overlap_fraction(d, r_wake, r_rot=0.5):
    """Fraction of a rotor disc (radius r_rot) inside a wake disc (radius r_wake)."""
    frac = np.zeros_like(d)
    full = d <= (r_wake - r_rot)
    part = (~full) & (d < r_wake + r_rot)
    frac[full] = 1.0
    dp, R, r = d[part], r_wake[part], r_rot
    c1 = np.clip((dp ** 2 + r ** 2 - R ** 2) / (2 * dp * r), -1, 1)
    c2 = np.clip((dp ** 2 + R ** 2 - r ** 2) / (2 * dp * R), -1, 1)
    lens = (r ** 2 * np.arccos(c1) + R ** 2 * np.arccos(c2)
            - 0.5 * np.sqrt(np.clip((-dp + r + R) * (dp + r - R) * (dp - r + R) * (dp + r + R), 0, None)))
    frac[part] = lens / (np.pi * r ** 2)
    return frac


def wake_geometry_samples(n_turbines, spacing_D, k, directions_deg=None, dir_weights=None):
    """Per-turbine, per-direction geometric wake factor G (Jensen, sum of squares), so that
    dU/U = (1 - sqrt(1 - Ct)) * G. Returns samples G and their weights."""
    if directions_deg is None:
        directions_deg = WAKE_DIRECTIONS_DEG
    if dir_weights is None:
        dir_weights = np.ones(len(directions_deg))
    dir_weights = np.asarray(dir_weights, float) / np.sum(dir_weights)
    xy = square_layout(n_turbines, spacing_D)
    dxy = xy[:, None, :] - xy[None, :, :]          # receiver i minus source j
    G, W = [], []
    for th, w in zip(np.deg2rad(directions_deg), dir_weights):
        e = np.array([np.cos(th), np.sin(th)])     # direction the wind blows towards
        x = dxy @ e                                # downstream distance [D]
        r = np.abs(dxy @ np.array([-e[1], e[0]]))  # lateral offset [D]
        down = x > 1e-9
        x = np.where(down, x, 0.0)
        r_w = 0.5 + k * x                          # wake radius [D]
        g = (0.5 / r_w) ** 2 * overlap_fraction(r, r_w) * down
        G.append(np.sqrt((g ** 2).sum(axis=1)))
        W.append(np.full(n_turbines, w / n_turbines))
    return np.concatenate(G), np.concatenate(W)


def wake_decay_for(n, k_small, k_large, n_small, n_large):
    """Jensen k for a farm of n turbines: k_small up to n_small, k_large from n_large,
    linear in ln(n) in between."""
    frac = np.clip(np.log(np.asarray(n, dtype=np.float64) / n_small) / np.log(n_large / n_small), 0.0, 1.0)
    return k_small - (k_small - k_large) * frac


def wake_n_bin(n) -> np.ndarray:
    """The turbine count the wake efficiency is computed for: n rounded to a whole number up to
    WAKE_N_EXACT, above that the centre of its log bin (WAKE_N_BINS_PER_DOUBLING per doubling),
    rounded; at least 1."""
    n = np.asarray(n, dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        binned = np.round(2.0 ** (np.round(np.log2(np.maximum(n, 1.0)) * WAKE_N_BINS_PER_DOUBLING)
                                  / WAKE_N_BINS_PER_DOUBLING))
    return np.where(n <= WAKE_N_EXACT, np.maximum(np.round(n), 1.0), binned).astype(np.int64)


def wake_decay(n_bin, offshore) -> np.ndarray:
    """k per farm: WAKE_K_ONSHORE onshore, wake_decay_for(n) offshore; rounded to 1e-4 (cache)."""
    k = np.where(np.asarray(offshore, bool), wake_decay_for(np.maximum(n_bin, 1), **OFFSHORE_WAKE_DECAY),
                 WAKE_K_ONSHORE)
    return np.round(k, 4)


def wake_geometry(n_turbines: int, spacing_D: float, k: float) -> tuple[np.ndarray, np.ndarray]:
    """wake_geometry_samples with identical G values merged (weights summed)."""
    G, W = wake_geometry_samples(int(n_turbines), spacing_D, k)
    u, inv = np.unique(G, return_inverse=True)
    return u, np.bincount(inv.ravel(), weights=W, minlength=len(u))


def wake_efficiency(v_raw, p_raw_unit, p_smooth, specific_power, G, W) -> np.ndarray:
    """eff(v) on WS_GRID: farm power / (n x smoothed single-turbine power), capped at 1 (the wake
    part of CERFRES_CODE's generate_farm_power_curve). v_raw, p_raw_unit: the unsmoothed curve per
    unit (for Ct); p_smooth: the smoothed one on WS_GRID."""
    ct = ct_per_unit(WS_GRID, np.interp(WS_GRID, v_raw, p_raw_unit, left=0, right=0), specific_power)
    deficit0 = 1 - np.sqrt(1 - ct)
    u_eff = np.clip(WS_GRID[:, None] * (1 - deficit0[:, None] * G[None, :]), 0, None)
    p_eff = np.interp(u_eff, WS_GRID, p_smooth)
    farm = (p_eff * W[None, :]).sum(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        eff = np.where(p_smooth > 0, farm / p_smooth, 1.0)
    return np.minimum(eff, 1.0)


@dataclass
class CurveBank:
    """Turbine specs and farm curves, each built once."""
    _turbines: object = None
    _specs: dict = field(default_factory=dict)
    _tables: dict = field(default_factory=dict)
    _legacy: dict = field(default_factory=dict)
    _scaled: dict = field(default_factory=dict)
    _raw: dict = field(default_factory=dict)
    _geometry: dict = field(default_factory=dict)
    _eff: dict = field(default_factory=dict)
    _waked: dict = field(default_factory=dict)

    def turbines(self):
        if self._turbines is None:
            from turbine_models.parser import Turbines
            self._turbines = Turbines()
        return self._turbines

    def specs(self, name: str) -> dict:
        if name not in self._specs:
            self._specs[name] = self.turbines().specs(name)
        return self._specs[name]

    def rated_kw(self, name: str) -> float:
        return float(self.specs(name)["rated_power"])

    def reference_specific_power(self, name: str) -> float:
        """Rated power per swept area of the reference turbine, W/m2."""
        s = self.specs(name)
        return 1000.0 * float(s["rated_power"]) / (np.pi * (float(s["rotor_diameter"]) / 2.0) ** 2)

    def table(self, name: str) -> tuple[np.ndarray, np.ndarray]:
        """(wind speeds, kW) of the reference curve: functions.turbine_power_table (step 14: no
        negative power; held at rated power to 25 m/s where the table stops early), the one table
        of the raw curve, the smoothing, the wind-axis scaling and the wake Ct."""
        if name not in self._tables:
            import functions
            self._tables[name] = functions.turbine_power_table(name, self.turbines())
        v, p = self._tables[name]
        return v.copy(), p.copy()

    def legacy_kw(self, name: str) -> tuple[np.ndarray, np.ndarray]:
        """(wind speeds, kW of one turbine): functions.generate_farm_power_curve(name, 1)."""
        if name not in self._legacy:
            import functions
            c = functions.generate_farm_power_curve(name, 1)
            self._legacy[name] = (np.asarray(c["wind_speed_ms"], float), np.asarray(c["power_kw"], float))
        return self._legacy[name]

    def scaled_per_unit(self, name: str, sp: float) -> np.ndarray:
        """Smoothed curve per unit of rated power on WS_GRID, wind axis scaled to specific power sp."""
        key = (name, float(sp))
        if key not in self._scaled:
            v, p = self.table(name)
            p = p / self.rated_kw(name)
            ratio = (float(sp) / self.reference_specific_power(name)) ** (1.0 / 3.0)
            self._scaled[key] = smooth_curve(scale_wind_axis(v, p, ratio), p)
        return self._scaled[key]

    def raw_per_unit(self, name: str, sp: float) -> tuple[np.ndarray, np.ndarray]:
        """The unsmoothed curve per unit, wind axis scaled to specific power sp (Ct of the wakes)."""
        key = (name, float(sp))
        if key not in self._raw:
            v, p = self.table(name)
            p = p / self.rated_kw(name)
            ratio = (float(sp) / self.reference_specific_power(name)) ** (1.0 / 3.0)
            self._raw[key] = (scale_wind_axis(v, p, ratio), p)
        return self._raw[key]

    def geometry(self, n: int, k: float, spacing: float) -> tuple[np.ndarray, np.ndarray]:
        key = (int(n), float(k), float(spacing))
        if key not in self._geometry:
            self._geometry[key] = wake_geometry(int(n), float(spacing), float(k))
        return self._geometry[key]

    def efficiency(self, name: str, sp: float, n: int, k: float, spacing: float = WAKE_SPACING_D) -> np.ndarray:
        """eff(v) on WS_GRID of a farm of n turbines (wake_efficiency) with the curve of turbine name
        at specific power sp; 1 for fewer than 2 turbines."""
        key = (name, float(sp), int(n), float(k), float(spacing))
        if key not in self._eff:
            if n < 2:
                self._eff[key] = np.ones_like(WS_GRID)
            else:
                v, p = self.raw_per_unit(name, sp)
                G, W = self.geometry(n, k, spacing)
                self._eff[key] = wake_efficiency(v, p, self.scaled_per_unit(name, sp), sp, G, W)
        return self._eff[key]

    def unit_curve(self, name: str, sp: float | None) -> np.ndarray:
        """The smoothed curve per unit on WS_GRID: the reference curve (sp None: START_YEAR mode,
        functions.generate_farm_power_curve) or the one scaled to sp."""
        if sp is None:
            grid, kw = self.legacy_kw(name)
            return kw / self.rated_kw(name)
        return self.scaled_per_unit(name, sp)

    def waked(self, name: str, sp: float | None, sp_wake: float, n: int, k: float,
              spacing: float = WAKE_SPACING_D) -> np.ndarray:
        """unit_curve x efficiency (at the rounded specific power sp_wake)."""
        key = (name, sp, float(sp_wake), int(n), float(k), float(spacing))
        if key not in self._waked:
            self._waked[key] = self.unit_curve(name, sp) * self.efficiency(name, sp_wake, n, k, spacing)
        return self._waked[key]


# ------------------------------------------------------------------------------------ farms

@dataclass
class FarmSet:
    """The farms of one calculation: turbine, hub height, exponent, capacity, specific power."""
    turbine: np.ndarray           # reference turbine name per farm
    hub: np.ndarray               # m
    alpha_fixed: np.ndarray       # shear exponent outside the model levels
    capacity: np.ndarray          # MW
    specific_power: np.ndarray | None = None   # W/m2 (REGISTER mode)
    mode: str = START_YEAR
    offshore: np.ndarray | None = None          # bool per farm (wake decay)
    n_farm: np.ndarray | None = None            # turbines of each row's farm (wakes); None: no wakes
    wakes: str = WAKES_NONE
    spacing_D: float = WAKE_SPACING_D

    def with_farm_turbines(self, n_farm, wakes: str = WAKES_JENSEN) -> "FarmSet":
        """The same rows with their farms' turbine counts (one fleet state) and the wake mode."""
        if wakes not in WAKE_MODES:
            raise ValueError(f"wakes must be one of {WAKE_MODES}, got {wakes!r}")
        return FarmSet(self.turbine, self.hub, self.alpha_fixed, self.capacity, self.specific_power, self.mode,
                       self.offshore, None if n_farm is None else np.asarray(n_farm, dtype=np.float64), wakes,
                       self.spacing_D)


def alpha_fixed(installation_type) -> np.ndarray:
    """estimate_wind_power's exponent: 1/7 where the type is exactly 'offshore' or 'unknown', else
    0.22 (the fleet's types are capitalised, "Offshore hard mount" etc., so in effect 0.22)."""
    t = np.asarray(installation_type, dtype=object)
    return np.where(np.isin(t, ["offshore", "unknown"]), 1 / 7, 0.22).astype(np.float64)


def farm_set(start_year, installation_type, capacity, mode: str = START_YEAR, hub=None,
             specific_power=None) -> FarmSet:
    """Reference turbines (functions.map_turbine_model per start year and type); hub height from the
    mapping (START_YEAR) or the given hub (REGISTER, with specific_power)."""
    import functions
    if mode not in TURBINE_MODES:
        raise ValueError(f"mode must be one of {TURBINE_MODES}, got {mode!r}")
    start_year = np.asarray(start_year)
    itype = np.asarray(installation_type, dtype=object)
    cache: dict = {}
    names, mapped = [], []
    for y, t in zip(start_year.tolist(), itype.tolist()):
        key = (int(y), t if isinstance(t, str) else None)
        if key not in cache:
            cache[key] = functions.map_turbine_model(int(y), t if isinstance(t, str) else np.nan)
        names.append(cache[key][0])
        mapped.append(cache[key][1])
    names = np.array(names, dtype=object)
    if mode == START_YEAR:
        hub_m = np.array(mapped, dtype=np.float64)
        sp = None
    else:
        if hub is None or specific_power is None:
            raise ValueError("REGISTER mode needs hub and specific_power")
        hub_m = np.asarray(hub, dtype=np.float64)
        sp = np.asarray(specific_power, dtype=np.float64)
    offshore = pd_offshore(itype)
    return FarmSet(names, hub_m, alpha_fixed(itype), np.asarray(capacity, dtype=np.float64), sp, mode, offshore)


def pd_offshore(installation_type) -> np.ndarray:
    """'offshore' in the installation type, case ignored (floating included)."""
    t = np.asarray(installation_type, dtype=object)
    return np.array(["offshore" in str(v).lower() for v in t.tolist()], dtype=bool)


def curve_keys(farms: FarmSet) -> np.ndarray:
    """Curve of each farm: the turbine (START_YEAR) or turbine and rounded specific power."""
    if farms.mode == START_YEAR:
        return farms.turbine.astype(object)
    sp = np.round(farms.specific_power / SP_STEP) * SP_STEP
    return np.array(list(zip(farms.turbine.tolist(), sp.tolist())), dtype=object)


def power(ws_hub: np.ndarray, farms: FarmSet, bank: CurveBank | None = None) -> np.ndarray:
    """Farm power (time, farm) in MW from hub-height wind speed (time, farm), interpolated on all
    farms with the same curve at once."""
    bank = CurveBank() if bank is None else bank
    out = np.empty_like(ws_hub, dtype=np.float64)
    if farms.wakes == WAKES_JENSEN and farms.n_farm is not None:
        return _power_waked(ws_hub, farms, bank, out)
    if farms.mode == START_YEAR:
        groups: dict = {}
        for i, t in enumerate(farms.turbine.tolist()):
            groups.setdefault(t, []).append(i)
        for t, ix in groups.items():
            ix = np.asarray(ix)
            grid, kw = bank.legacy_kw(t)
            n_turbines = farms.capacity[ix] / (bank.rated_kw(t) / 1000)
            out[:, ix] = np.interp(ws_hub[:, ix], grid, kw) * (n_turbines / 1e3)[None, :]
        return out
    sp = np.round(farms.specific_power / SP_STEP) * SP_STEP
    groups = {}
    for i, key in enumerate(zip(farms.turbine.tolist(), sp.tolist())):
        groups.setdefault(key, []).append(i)
    for (t, s), ix in groups.items():
        ix = np.asarray(ix)
        out[:, ix] = np.interp(ws_hub[:, ix], WS_GRID, bank.scaled_per_unit(t, s)) * farms.capacity[ix][None, :]
    return out


def wake_keys(farms: FarmSet, bank: CurveBank) -> list[tuple]:
    """Per row: (turbine, specific power of its curve (None in START_YEAR mode), specific power of
    its wake efficiency, binned farm turbine count, wake decay k)."""
    if farms.mode == START_YEAR:
        sp_curve = [None] * len(farms.turbine)
        sp_real = np.array([bank.reference_specific_power(t) for t in farms.turbine.tolist()])
    else:
        sp_real = np.asarray(farms.specific_power, dtype=np.float64)
        sp_curve = (np.round(sp_real / SP_STEP) * SP_STEP).tolist()
    sp_wake = (np.round(sp_real / WAKE_SP_STEP) * WAKE_SP_STEP).tolist()
    nb = wake_n_bin(farms.n_farm)
    off = farms.offshore if farms.offshore is not None else np.zeros(len(nb), dtype=bool)
    k = wake_decay(nb, off)
    return list(zip(farms.turbine.tolist(), sp_curve, sp_wake, nb.tolist(), k.tolist()))


def _power_waked(ws_hub: np.ndarray, farms: FarmSet, bank: CurveBank, out: np.ndarray) -> np.ndarray:
    groups: dict = {}
    for i, key in enumerate(wake_keys(farms, bank)):
        groups.setdefault(key, []).append(i)
    for (t, sp, spw, n, k), ix in groups.items():
        ix = np.asarray(ix)
        curve = bank.waked(t, sp, spw, n, k, farms.spacing_D)
        out[:, ix] = np.interp(ws_hub[:, ix], WS_GRID, curve) * farms.capacity[ix][None, :]
    return out


def farm_power_mw(ws, lat2d, lon2d, heights, y_idx, x_idx, lat, lon, farms: FarmSet,
                  bank: CurveBank | None = None, levels: np.ndarray | None = None,
                  cells: np.ndarray | None = None) -> np.ndarray:
    """Power (time, farm) MW of the farms at (lat, lon) in grid cells (y_idx, x_idx). ws: the month's
    (valid_time, heightAboveGround, y, x) wind speed (a DataArray, or a StitchedWind); or levels /
    cells: values already read for the flat cells (read_cells), which must include every neighbour."""
    ws_hub = hub_speed(ws, lat2d, lon2d, heights, y_idx, x_idx, lat, lon, farms, levels, cells)
    return power(ws_hub, farms, bank)


def hub_speed(ws, lat2d, lon2d, heights, y_idx, x_idx, lat, lon, farms: FarmSet,
              levels: np.ndarray | None = None, cells: np.ndarray | None = None) -> np.ndarray:
    """Hub-height wind speed (time, farm) of farm_power_mw."""
    nb, w = idw_neighbours(lat2d, lon2d, y_idx, x_idx, lat, lon)
    if levels is None:
        cells, inv = np.unique(nb.ravel(), return_inverse=True)
        levels = read_cells(ws, cells)
        pos = inv.reshape(nb.shape)
    else:
        order = np.argsort(cells)
        found = order[np.searchsorted(cells, nb.ravel(), sorter=order)]
        if not np.array_equal(cells[found], nb.ravel()):
            raise ValueError("levels lack a neighbour cell of a farm")
        pos = found.reshape(nb.shape)
    return hub_wind(levels, heights, pos, w, farms.hub, farms.alpha_fixed)
