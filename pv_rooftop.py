"""Distributed (rooftop) PV placed and shaped by population (step 13 addendum).

Before, an area's distributed PV was its 2025 utility fleet's power times D / U25
(pv_distributed): rooftop PV had the profile of the utility farms, trackers included, wherever they
happen to be (Switzerland: about 90 MW of farms carried 7 GW of rooftop PV), and an area without
utility PV had none (Kosovo, Moldova, NO3-NO5). The grid already spread that series by population
(WorldPop 2026, CC BY 4.0), so series and grid disagreed on where the rooftop PV is.

With config.PV_DISTRIBUTED_PROFILE = "population" the distributed PV of an area is

    D_area(t) x p_area(t)

D_area: the distributed capacity in MWac-equivalent (weather_energy_monthly.distributed_area_ac;
the same totals as before, except that the zones of Denmark, Norway and Sweden now share their
country's D by population, zone_shares, instead of by their utility PV). p_area: output per MWac of
a fixed system facing the equator (tilt config.PV_ROOFTOP_TILT_DEG, 35 degrees since step 14, Emil's
decision; |lat| - 5 as the utility fixed-tilt farms before; functions.estimate_power_final with
mounting "fixed" and surface_tilt) at the population-weighted centroid of each
box of PV_DISTRIBUTED_PROFILE_DEG degrees, weighted by the box's population. The tilt is an
assumption: no open dataset of rooftop tilts in Europe was found. The grid gives each
populated cell its own box's profile: cell(t) = D(t) x w_cell x P_box(t) / p(t) per unit of the
area's distributed series, so the cells sum to the series.

numpy and pandas only (bidding_zones for the zones).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

import bidding_zones

POPULATION, UTILITY = "population", "utility"
PROFILES = (POPULATION, UTILITY)
MOUNTING = "fixed"           # functions.estimate_power_final: no tracking, tilt tilt(), facing the equator
TECH_TYPE = "rooftop (CERFRES distributed PV profile)"
# the system size the profile is computed at (MWac; the result is divided by it): below 1 MW,
# functions.estimate_power_final takes the close-mount cell temperature model, as for small systems
UNIT_MW = 0.1


def tilt() -> float | None:
    """The rooftop system's tilt in degrees (config.PV_ROOFTOP_TILT_DEG; step 14: 35), facing the
    equator; None: |lat| - 5 (functions.estimate_power_final's default)."""
    import config
    t = getattr(config, "PV_ROOFTOP_TILT_DEG", None)
    if t is None:
        return None
    t = float(t)
    if not 0.0 <= t <= 90.0:
        raise ValueError(f"config.PV_ROOFTOP_TILT_DEG = {t}: a tilt between 0 and 90 degrees, or None")
    return t


def tilt_label() -> str:
    """tilt() for the output attributes."""
    t = tilt()
    return ("|lat| - 5 (as the fixed utility farms), facing the equator" if t is None
            else f"{t:g} degrees, facing the equator (an assumption: no open dataset of rooftop tilts was found)")


@dataclass(frozen=True)
class AreaRooftop:
    """An area's populated grid cells and their profile boxes."""
    country: str
    area: str
    cell_y: np.ndarray          # grid cell indices of the area's populated cells
    cell_x: np.ndarray
    cell_w: np.ndarray          # population weight per cell, sums to 1 over the area
    cell_box: np.ndarray        # box index per cell
    box_lat: np.ndarray         # population-weighted centroid per box
    box_lon: np.ndarray
    box_w: np.ndarray           # population weight per box, sums to 1
    deg: float

    @property
    def n_boxes(self) -> int:
        return int(len(self.box_w))

    def area_profile(self, P: np.ndarray) -> np.ndarray:
        """p(t) = sum_b W_b P_b(t): the area's output per MWac. P: (boxes, time)."""
        return self.box_w @ np.asarray(P, dtype=np.float64)

    def cell_series(self, distributed: np.ndarray, P: np.ndarray) -> np.ndarray:
        """(time, cells): the area's distributed series D(t) x p(t) split over its cells, each cell
        with its box's profile; sums over the cells to distributed (where p > 0; where p = 0 the
        series is split by population)."""
        P = np.asarray(P, dtype=np.float64)
        p = self.area_profile(P)
        Pc = P[self.cell_box, :].T                                # (time, cells)
        ratio = np.divide(Pc, p[:, None], out=np.ones_like(Pc), where=p[:, None] > 0)
        return np.asarray(distributed, dtype=np.float64)[:, None] * self.cell_w[None, :] * ratio


def _wrap_lon(lon: np.ndarray) -> np.ndarray:
    return (np.asarray(lon, dtype=np.float64) + 180.0) % 360.0 - 180.0


def cell_zones(country: str, lat: np.ndarray, lon: np.ndarray) -> np.ndarray | None:
    """Bidding zone of each cell centre (bidding_zones.locate: inside a polygon, else the nearest
    zone); None for a country without zones in the pipeline."""
    if country not in bidding_zones.COUNTRY_ZONES:
        return None
    return bidding_zones.locate(np.asarray(lat, float), _wrap_lon(lon), country).zone


def boxes(lat: np.ndarray, lon: np.ndarray, w: np.ndarray, deg: float):
    """Group points into boxes of deg degrees: (box index per point, centroid lat, centroid lon,
    weight per box), the centroid weighted by w."""
    lat = np.asarray(lat, dtype=np.float64)
    lon = _wrap_lon(lon)
    w = np.asarray(w, dtype=np.float64)
    key = pd.MultiIndex.from_arrays([np.floor(lat / deg).astype(np.int64), np.floor(lon / deg).astype(np.int64)])
    codes, _ = pd.factorize(key)
    n = int(codes.max()) + 1 if len(codes) else 0
    bw = np.bincount(codes, weights=w, minlength=n)
    safe = np.where(bw > 0, bw, 1.0)
    blat = np.bincount(codes, weights=w * lat, minlength=n) / safe
    blon = np.bincount(codes, weights=w * lon, minlength=n) / safe
    return codes.astype(np.int64), blat, blon, bw


def area_rooftop(country: str, area: str, y: np.ndarray, x: np.ndarray, w: np.ndarray, lat: np.ndarray,
                 lon: np.ndarray, deg: float, zones: np.ndarray | None = None) -> AreaRooftop | None:
    """The area's AreaRooftop from the country's populated cells (y, x, weight w, cell-centre lat
    and lon). An area that is a zone keeps the cells of that zone (zones: cell_zones, computed here
    if not given). None if the area has no populated cell."""
    y = np.asarray(y, dtype=np.int64)
    x = np.asarray(x, dtype=np.int64)
    w = np.asarray(w, dtype=np.float64)
    keep = w > 0
    if country in bidding_zones.COUNTRY_ZONES and area in bidding_zones.COUNTRY_ZONES[country]:
        if zones is None:
            zones = cell_zones(country, lat, lon)
        keep &= np.asarray(zones, dtype=object) == area
    if not keep.any():
        return None
    y, x, w = y[keep], x[keep], w[keep]
    lat, lon = np.asarray(lat, float)[keep], np.asarray(lon, float)[keep]
    w = w / w.sum()
    box, blat, blon, bw = boxes(lat, lon, w, deg)
    return AreaRooftop(country, area, y, x, w, box, blat, blon, bw / bw.sum(), float(deg))


def zone_shares(country: str, lat: np.ndarray, lon: np.ndarray, w: np.ndarray) -> dict[str, float]:
    """Zone -> its share of the country's population (points lat, lon with population w, e.g.
    WorldPop cells), by bidding_zones.locate. {} for a country without zones."""
    zones = cell_zones(country, lat, lon)
    if zones is None:
        return {}
    w = np.asarray(w, dtype=np.float64)
    total = float(w.sum())
    if total <= 0:
        return {}
    s = pd.Series(w).groupby(pd.Series(zones, dtype=object)).sum() / total
    return {z: float(s.get(z, 0.0)) for z in bidding_zones.COUNTRY_ZONES[country]}
