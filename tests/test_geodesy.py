"""Coordinate transforms (geodesy.py) against published points and round trips."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import geodesy as g


def test_osgb_projection_matches_ordnance_survey_example():
    # Ordnance Survey, "A guide to coordinate systems in Great Britain", worked example C.1/C.2:
    # E 651409.903, N 313177.270 <-> OSGB36 52°39'27.2531"N, 1°43'4.5177"E.
    lat, lon = g.tm_inverse(651409.903, 313177.270, ellipsoid=g.AIRY1830, **g.BNG)
    assert lat == pytest.approx(52 + 39 / 60 + 27.2531 / 3600, abs=1e-7)
    assert lon == pytest.approx(1 + 43 / 60 + 4.5177 / 3600, abs=1e-7)
    e, n = g.tm_forward(lat, lon, ellipsoid=g.AIRY1830, **g.BNG)
    assert e == pytest.approx(651409.903, abs=0.002) and n == pytest.approx(313177.270, abs=0.002)


def test_osgb_to_wgs84_datum_shift():
    # The same point in WGS84 is about 52°39'28.72"N 1°42'57.79"E (Helmert, ~5 m).
    lat, lon = g.osgb_to_wgs84(651409.903, 313177.270)
    assert lat == pytest.approx(52.65798, abs=1e-4) and lon == pytest.approx(1.71605, abs=1e-4)
    e, n = g.wgs84_to_osgb(lat, lon)
    assert e == pytest.approx(651409.903, abs=0.05) and n == pytest.approx(313177.270, abs=0.05)
    # Northern Ireland lies on the British National Grid too (Belfast ~54.60N 5.93W).
    la, lo = g.osgb_to_wgs84(*g.wgs84_to_osgb(54.597, -5.930))
    assert la == pytest.approx(54.597, abs=1e-6) and lo == pytest.approx(-5.930, abs=1e-6)


@pytest.mark.parametrize("zone,lat,lon", [(32, 55.4867, 7.8411), (32, 57.7, 10.6), (33, 59.9, 10.75), (33, 69.65, 18.95)])
def test_utm_round_trip(zone, lat, lon):
    e, n = g.wgs84_to_utm(lat, lon, zone)
    la, lo = g.utm_to_wgs84(e, n, zone)
    assert la == pytest.approx(lat, abs=1e-8) and lo == pytest.approx(lon, abs=1e-8)


def test_utm_known_point():
    # Horns Rev 1 (55.4867N, 7.8411E) lies about 426.8 km E, 6149.6 km N in UTM 32N.
    e, n = g.wgs84_to_utm(55.4867, 7.8411, 32)
    assert e == pytest.approx(426769, abs=5) and n == pytest.approx(6149563, abs=5)
    # On the central meridian the easting is the false easting.
    e, _ = g.wgs84_to_utm(60.0, 9.0, 32)
    assert e == pytest.approx(500000.0, abs=1e-6)


def test_sweref99tm():
    lat, lon = np.array([55.4, 59.33, 67.86]), np.array([13.0, 18.07, 20.22])
    e, n = g.wgs84_to_sweref99tm(lat, lon)
    la, lo = g.sweref99tm_to_wgs84(e, n)
    np.testing.assert_allclose(la, lat, atol=1e-8)
    np.testing.assert_allclose(lo, lon, atol=1e-8)
    e, _ = g.wgs84_to_sweref99tm(62.0, 15.0)
    assert e == pytest.approx(500000.0, abs=1e-6)


def test_nan_propagates():
    la, lo = g.osgb_to_wgs84(np.array([np.nan, 400000.0]), np.array([np.nan, 500000.0]))
    assert np.isnan(la[0]) and np.isfinite(la[1])
