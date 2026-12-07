"""Bidding zone of a point, from the ENTSO-E bidding-zone polygons.

The polygons are the entsoe-py 0.6.18 GeoJSON (``config.BIDDING_ZONES_GEOJSON``, field
``zoneName`` with values such as ``NO_1``). Only json and numpy are used, so the CERFRES
environment needs no geopandas, shapely or pyproj.

- A point inside a zone polygon gets that zone. The test is ray casting with the even-odd
  rule over all rings of a polygon, in longitude/latitude, so holes are handled.
- A point outside every polygon of its country (coast, offshore, small islands) gets the
  zone whose boundary is nearest. The distance is the great-circle distance on a sphere of
  radius 6371 km to the boundary segments (cross-track distance where the foot of the
  perpendicular lies on the segment, otherwise the distance to the nearer end).

Zone codes are returned in the repository's form, ``NO1`` rather than ``NO_1``.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

COUNTRY_ZONES: dict[str, tuple[str, ...]] = {
    "Norway": ("NO1", "NO2", "NO3", "NO4", "NO5"),
    "Sweden": ("SE1", "SE2", "SE3", "SE4"),
    # step 8: by the polygons, not longitude 10.9 E (which put Anholt, connected to DK1, in DK2).
    # Offshore farms lie outside both polygons and take the nearer zone (Anholt, Horns Rev: DK1;
    # Kriegers Flak, Rødsand: DK2); Bornholm, missing from the simplified DK2 polygon, takes DK2.
    "Denmark": ("DK1", "DK2"),
}
NEAREST_WARNING_KM = 50.0
EARTH_RADIUS_KM = 6371.0
# Upper limit on points x segments handled in one array operation.
_BLOCK = 2_000_000

Ring = np.ndarray  # (n, 2) closed ring of longitude, latitude
Polygon = list[Ring]  # outer ring first, then holes


@dataclass(frozen=True)
class ZoneAssignment:
    zone: np.ndarray  # zone code per point
    inside: np.ndarray  # True where the point lies inside the zone polygon
    distance_km: np.ndarray  # distance to the zone boundary; 0 inside


def _default_geojson() -> Path:
    import config

    return Path(config.BIDDING_ZONES_GEOJSON)


def _close(ring: list) -> Ring:
    arr = np.asarray(ring, dtype=np.float64)[:, :2]
    if not np.array_equal(arr[0], arr[-1]):
        arr = np.vstack([arr, arr[:1]])
    return arr


@lru_cache(maxsize=None)
def load_zones(geojson: str | Path | None = None) -> dict[str, list[Polygon]]:
    """Zone code -> list of polygons, each a list of closed rings (outer ring first)."""
    path = Path(geojson) if geojson is not None else _default_geojson()
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    zones: dict[str, list[Polygon]] = {}
    for feature in data["features"]:
        name = (feature.get("properties") or {}).get("zoneName")
        geometry = feature.get("geometry")
        if not name or geometry is None:
            continue
        if geometry["type"] == "Polygon":
            parts = [geometry["coordinates"]]
        elif geometry["type"] == "MultiPolygon":
            parts = geometry["coordinates"]
        else:
            continue
        code = name.replace("_", "")
        zones.setdefault(code, []).extend([[_close(r) for r in part] for part in parts])
    return zones


def _point_in_polygon(lon: np.ndarray, lat: np.ndarray, polygon: Polygon) -> np.ndarray:
    """Even-odd ray casting over all rings of one polygon."""
    outer = polygon[0]
    inside = np.zeros(lon.shape, dtype=bool)
    in_box = (
        (lon >= outer[:, 0].min()) & (lon <= outer[:, 0].max())
        & (lat >= outer[:, 1].min()) & (lat <= outer[:, 1].max())
    )
    idx = np.flatnonzero(in_box)
    if idx.size == 0:
        return inside
    parity = np.zeros(idx.size, dtype=bool)
    for ring in polygon:
        x1, y1 = ring[:-1, 0], ring[:-1, 1]
        x2, y2 = ring[1:, 0], ring[1:, 1]
        step = max(1, _BLOCK // len(x1))
        for start in range(0, idx.size, step):
            sel = idx[start:start + step]
            px = lon[sel][:, None]
            py = lat[sel][:, None]
            straddles = (y1 > py) != (y2 > py)
            with np.errstate(divide="ignore", invalid="ignore"):
                x_cross = x1 + (py - y1) * (x2 - x1) / (y2 - y1)
            crossings = np.count_nonzero(straddles & (px < x_cross), axis=1)
            parity[start:start + step] ^= (crossings % 2).astype(bool)
    inside[idx] = parity
    return inside


def _unit_vectors(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    phi = np.radians(lat)
    lam = np.radians(lon)
    return np.stack([np.cos(phi) * np.cos(lam), np.cos(phi) * np.sin(lam), np.sin(phi)], axis=-1)


def _haversine_rad(lat1, lon1, lat2, lon2) -> np.ndarray:
    phi1, phi2 = np.radians(lat1), np.radians(lat2)
    dphi = phi2 - phi1
    dlam = np.radians(lon2 - lon1)
    h = np.sin(dphi / 2) ** 2 + np.cos(phi1) * np.cos(phi2) * np.sin(dlam / 2) ** 2
    return 2 * np.arcsin(np.sqrt(np.clip(h, 0.0, 1.0)))


def _distance_to_ring_km(lat: np.ndarray, lon: np.ndarray, ring: Ring) -> np.ndarray:
    """Great-circle distance from each point to the nearest segment of a ring."""
    a_lon, a_lat = ring[:-1, 0], ring[:-1, 1]
    b_lon, b_lat = ring[1:, 0], ring[1:, 1]
    a = _unit_vectors(a_lat, a_lon)
    b = _unit_vectors(b_lat, b_lon)
    normal = np.cross(a, b)
    norm = np.linalg.norm(normal, axis=1)
    proper = norm > 1e-15  # zero-length segments use only their end points
    n_hat = np.where(proper[:, None], normal / np.where(proper, norm, 1.0)[:, None], 0.0)
    side_a = np.cross(n_hat, a)  # P . (n x A) >= 0: P is beyond A towards B
    side_b = np.cross(b, n_hat)  # P . (B x n) >= 0: P is before B
    p_all = _unit_vectors(lat, lon)

    out = np.empty(lat.shape, dtype=np.float64)
    step = max(1, _BLOCK // len(a_lon))
    for start in range(0, lat.size, step):
        sl = slice(start, start + step)
        p = p_all[sl]
        end_dist = np.minimum(
            _haversine_rad(lat[sl][:, None], lon[sl][:, None], a_lat, a_lon),
            _haversine_rad(lat[sl][:, None], lon[sl][:, None], b_lat, b_lon),
        )
        cross_track = np.arcsin(np.clip(np.abs(p @ n_hat.T), 0.0, 1.0))
        between = proper & (p @ side_a.T >= 0) & (p @ side_b.T >= 0) & (p @ (a + b).T > 0)
        out[sl] = np.where(between, cross_track, end_dist).min(axis=1)
    return out * EARTH_RADIUS_KM


def locate(
    lat: np.ndarray,
    lon: np.ndarray,
    country: str,
    geojson: str | Path | None = None,
    codes: tuple[str, ...] | None = None,
) -> ZoneAssignment:
    """Zone, inside flag and boundary distance for every point. Coordinates must be finite.

    codes: the candidate zones (GeoJSON codes, e.g. ITNORD, ITCALA) instead of COUNTRY_ZONES[country];
    used by the zone QA (scripts/zone_totals_qa.py) for countries the pipeline does not split."""
    if codes is None and country not in COUNTRY_ZONES:
        raise ValueError(f"No bidding zones defined for {country!r}; expected one of {sorted(COUNTRY_ZONES)}.")
    lat = np.asarray(lat, dtype=np.float64).ravel()
    lon = np.asarray(lon, dtype=np.float64).ravel()
    if not (np.all(np.isfinite(lat)) and np.all(np.isfinite(lon))):
        raise ValueError("locate() needs finite coordinates.")

    all_zones = load_zones(geojson)
    codes = COUNTRY_ZONES[country] if codes is None else tuple(codes)
    missing = [c for c in codes if c not in all_zones]
    if missing:
        raise ValueError(f"Zones {missing} not found in the bidding-zone GeoJSON.")

    inside = np.zeros((lat.size, len(codes)), dtype=bool)
    for k, code in enumerate(codes):
        for polygon in all_zones[code]:
            inside[:, k] |= _point_in_polygon(lon, lat, polygon)

    zone = np.empty(lat.size, dtype=object)
    distance = np.zeros(lat.size, dtype=np.float64)
    is_inside = inside.any(axis=1)
    # A point on a shared border can fall in two polygons; the first zone in order wins.
    zone[is_inside] = np.asarray(codes, dtype=object)[inside[is_inside].argmax(axis=1)]

    outside = np.flatnonzero(~is_inside)
    if outside.size:
        dist = np.full((outside.size, len(codes)), np.inf)
        for k, code in enumerate(codes):
            for polygon in all_zones[code]:
                for ring in polygon:
                    dist[:, k] = np.minimum(dist[:, k], _distance_to_ring_km(lat[outside], lon[outside], ring))
        nearest = dist.argmin(axis=1)
        zone[outside] = np.asarray(codes, dtype=object)[nearest]
        distance[outside] = dist[np.arange(outside.size), nearest]
    return ZoneAssignment(zone=zone, inside=is_inside, distance_km=distance)


def assign_zones(
    lat: np.ndarray,
    lon: np.ndarray,
    country: str,
    geojson: str | Path | None = None,
    labels: np.ndarray | None = None,
    codes: tuple[str, ...] | None = None,
) -> np.ndarray:
    """Bidding-zone code (e.g. ``NO2``) of every point; None where a coordinate is missing.

    Only the zones of ``country`` (or ``codes``, see locate) are candidates. Points outside
    every polygon get the nearest zone, and a warning is printed for each one more than 50 km
    from it. ``labels`` (e.g. project names) are only used in that warning.
    """
    lat = np.asarray(lat, dtype=np.float64).ravel()
    lon = np.asarray(lon, dtype=np.float64).ravel()
    valid = np.isfinite(lat) & np.isfinite(lon) & (np.abs(lat) <= 90) & (np.abs(lon) <= 180)
    zone = np.full(lat.size, None, dtype=object)
    if not valid.any():
        return zone
    result = locate(lat[valid], lon[valid], country, geojson, codes)
    zone[valid] = result.zone

    far = np.flatnonzero(result.distance_km > NEAREST_WARNING_KM)
    valid_idx = np.flatnonzero(valid)
    for j in far:
        i = valid_idx[j]
        label = f" ({labels[i]})" if labels is not None else ""
        print(
            f"Warning: {country} point{label} at {lat[i]:.4f} N, {lon[i]:.4f} E is outside every "
            f"bidding-zone polygon; nearest zone {result.zone[j]} is {result.distance_km[j]:.0f} km away.",
            flush=True,
        )
    return zone
