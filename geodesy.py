"""Coordinate transforms for the national registers, with numpy only.

pyproj is not installed in the CERFRES environment on cyclone1 (checked 2026-12-05), so the
projections the registers use are implemented here:

- Transverse Mercator, forward and inverse, by Krüger's series to n^3 (Karney 2011, eqs. 35-36;
  mm accuracy within a few degrees of the central meridian): tm_forward, tm_inverse.
- ETRS89 / UTM (EPSG:258zz) and SWEREF 99 TM (EPSG:3006): GRS80, ETRS89 taken as WGS84 (the two
  differ by well under 1 m for this use): utm_to_wgs84, sweref99tm_to_wgs84.
- British National Grid (OSGB36, EPSG:27700): TM on Airy 1830, then OSGB36 -> WGS84 by the
  Ordnance Survey's 7-parameter Helmert transformation (accuracy about 5 m; OSTN15 would give
  0.1 m, but is not needed for farm positions): osgb_to_wgs84.

Every function takes and returns numpy arrays (or scalars) and propagates NaN.
"""
from __future__ import annotations

import numpy as np

GRS80 = (6378137.0, 1 / 298.257222101)
WGS84 = (6378137.0, 1 / 298.257223563)
AIRY1830 = (6377563.396, 1 / 299.3249646)

# OSGB36 -> WGS84 (the inverse of the Ordnance Survey's WGS84/ETRS89 -> OSGB36 parameters):
# translations in m, rotations in arc seconds, scale in ppm (position-vector convention).
OSGB36_TO_WGS84 = dict(tx=446.448, ty=-125.157, tz=542.060, rx=0.1502, ry=0.2470, rz=0.8421, s=-20.4894)

# National Grid: true origin 49N 2W, scale 0.9996012717, false origin 400 km W, 100 km N.
BNG = dict(lat0=49.0, lon0=-2.0, k0=0.9996012717, fe=400000.0, fn=-100000.0)
SWEREF99TM = dict(lat0=0.0, lon0=15.0, k0=0.9996, fe=500000.0, fn=0.0)


def _series(a: float, f: float):
    n = f / (2 - f)
    big_a = a / (1 + n) * (1 + n ** 2 / 4 + n ** 4 / 64)
    alpha = (n / 2 - 2 * n ** 2 / 3 + 5 * n ** 3 / 16, 13 * n ** 2 / 48 - 3 * n ** 3 / 5, 61 * n ** 3 / 240)
    beta = (n / 2 - 2 * n ** 2 / 3 + 37 * n ** 3 / 96, n ** 2 / 48 + n ** 3 / 15, 17 * n ** 3 / 480)
    delta = (2 * n - 2 * n ** 2 / 3 - 2 * n ** 3, 7 * n ** 2 / 3 - 8 * n ** 3 / 5, 56 * n ** 3 / 15)
    return n, big_a, alpha, beta, delta


def _conformal(phi: np.ndarray, n: float) -> np.ndarray:
    """tan of the conformal latitude, from the geodetic latitude (radians)."""
    c = 2 * np.sqrt(n) / (1 + n)
    return np.sinh(np.arctanh(np.sin(phi)) - c * np.arctanh(c * np.sin(phi)))


def _xi(phi: np.ndarray, dlam: np.ndarray, n: float, alpha) -> tuple[np.ndarray, np.ndarray]:
    t = _conformal(phi, n)
    xi_p = np.arctan2(t, np.cos(dlam))
    eta_p = np.arctanh(np.sin(dlam) / np.sqrt(1 + t ** 2))
    xi, eta = xi_p.copy(), eta_p.copy()
    for j, a_j in enumerate(alpha, start=1):
        xi = xi + a_j * np.sin(2 * j * xi_p) * np.cosh(2 * j * eta_p)
        eta = eta + a_j * np.cos(2 * j * xi_p) * np.sinh(2 * j * eta_p)
    return xi, eta


def tm_forward(lat, lon, *, lat0: float = 0.0, lon0: float, k0: float, fe: float, fn: float,
               ellipsoid=GRS80):
    """(easting, northing) in m from latitude and longitude in degrees."""
    a, f = ellipsoid
    n, big_a, alpha, _, _ = _series(a, f)
    phi = np.deg2rad(np.asarray(lat, dtype=float))
    dlam = np.deg2rad(np.asarray(lon, dtype=float) - lon0)
    xi, eta = _xi(phi, dlam, n, alpha)
    xi0, _ = _xi(np.deg2rad(np.asarray(lat0, dtype=float)), np.zeros(1), n, alpha)
    return fe + k0 * big_a * eta, fn + k0 * big_a * (xi - xi0[0])


def tm_inverse(easting, northing, *, lat0: float = 0.0, lon0: float, k0: float, fe: float, fn: float,
               ellipsoid=GRS80):
    """(latitude, longitude) in degrees from (easting, northing) in m."""
    a, f = ellipsoid
    n, big_a, alpha, beta, delta = _series(a, f)
    xi0, _ = _xi(np.deg2rad(np.asarray(lat0, dtype=float)), np.zeros(1), n, alpha)
    xi = (np.asarray(northing, dtype=float) - fn) / (k0 * big_a) + xi0[0]
    eta = (np.asarray(easting, dtype=float) - fe) / (k0 * big_a)
    xi_p, eta_p = xi.copy(), eta.copy()
    for j, b in enumerate(beta, start=1):
        xi_p = xi_p - b * np.sin(2 * j * xi) * np.cosh(2 * j * eta)
        eta_p = eta_p - b * np.cos(2 * j * xi) * np.sinh(2 * j * eta)
    chi = np.arcsin(np.sin(xi_p) / np.cosh(eta_p))
    phi = chi.copy()
    for j, d in enumerate(delta, start=1):
        phi = phi + d * np.sin(2 * j * chi)
    lam = np.deg2rad(lon0) + np.arctan2(np.sinh(eta_p), np.cos(xi_p))
    return np.rad2deg(phi), np.rad2deg(lam)


def utm_to_wgs84(easting, northing, zone: int):
    """ETRS89 / UTM zone N (EPSG:25800 + zone), northern hemisphere -> (lat, lon)."""
    return tm_inverse(easting, northing, lon0=zone * 6 - 183, k0=0.9996, fe=500000.0, fn=0.0)


def wgs84_to_utm(lat, lon, zone: int):
    return tm_forward(lat, lon, lon0=zone * 6 - 183, k0=0.9996, fe=500000.0, fn=0.0)


def sweref99tm_to_wgs84(easting, northing):
    """SWEREF 99 TM (EPSG:3006) -> (lat, lon)."""
    return tm_inverse(easting, northing, **SWEREF99TM)


def wgs84_to_sweref99tm(lat, lon):
    return tm_forward(lat, lon, **SWEREF99TM)


# ------------------------------------------------------------------------------------ datum shift

def _to_cartesian(lat, lon, ellipsoid, h=0.0):
    a, f = ellipsoid
    e2 = f * (2 - f)
    phi, lam = np.deg2rad(lat), np.deg2rad(lon)
    nu = a / np.sqrt(1 - e2 * np.sin(phi) ** 2)
    return ((nu + h) * np.cos(phi) * np.cos(lam), (nu + h) * np.cos(phi) * np.sin(lam),
            (nu * (1 - e2) + h) * np.sin(phi))


def _from_cartesian(x, y, z, ellipsoid):
    a, f = ellipsoid
    e2 = f * (2 - f)
    p = np.sqrt(x ** 2 + y ** 2)
    phi = np.arctan2(z, p * (1 - e2))
    for _ in range(10):
        nu = a / np.sqrt(1 - e2 * np.sin(phi) ** 2)
        phi = np.arctan2(z + e2 * nu * np.sin(phi), p)
    return np.rad2deg(phi), np.rad2deg(np.arctan2(y, x))


def helmert(lat, lon, params: dict, source=AIRY1830, target=WGS84):
    """(lat, lon) on target from (lat, lon) on source by a 7-parameter Helmert transformation
    (position-vector convention, heights taken as 0)."""
    x, y, z = _to_cartesian(np.asarray(lat, float), np.asarray(lon, float), source)
    sec = np.pi / (180 * 3600)
    rx, ry, rz = params["rx"] * sec, params["ry"] * sec, params["rz"] * sec
    s1 = 1 + params["s"] * 1e-6
    x2 = params["tx"] + s1 * x - rz * y + ry * z
    y2 = params["ty"] + rz * x + s1 * y - rx * z
    z2 = params["tz"] - ry * x + rx * y + s1 * z
    return _from_cartesian(x2, y2, z2, target)


def osgb_to_wgs84(easting, northing):
    """British National Grid (OSGB36, EPSG:27700) -> WGS84 (lat, lon), about 5 m accuracy."""
    lat, lon = tm_inverse(easting, northing, ellipsoid=AIRY1830, **BNG)
    return helmert(lat, lon, OSGB36_TO_WGS84)


def wgs84_to_osgb(lat, lon):
    """WGS84 -> British National Grid (inverse of osgb_to_wgs84; for tests and checks)."""
    inv = {k: -v for k, v in OSGB36_TO_WGS84.items()}
    la, lo = helmert(lat, lon, inv, source=WGS84, target=AIRY1830)
    return tm_forward(la, lo, ellipsoid=AIRY1830, **BNG)
