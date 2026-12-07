"""Bidding zones of Norwegian, Swedish and Danish points, assigned from coordinates."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import bidding_zones as bz
import config

needs_geojson = pytest.mark.skipif(
    not Path(config.BIDDING_ZONES_GEOJSON).is_file(),
    reason=f"bidding-zone GeoJSON not found: {config.BIDDING_ZONES_GEOJSON}",
)

KNOWN_POINTS = [
    # name, country, lat, lon, zone
    ("Oslo", "Norway", 59.9139, 10.7522, "NO1"),
    ("Stavanger", "Norway", 58.9700, 5.7331, "NO2"),
    ("Trondheim", "Norway", 63.4305, 10.3951, "NO3"),
    ("Tromsø", "Norway", 69.6492, 18.9553, "NO4"),
    ("Bergen", "Norway", 60.3913, 5.3221, "NO5"),
    ("offshore of Karmøy", "Norway", 59.3, 5.0, "NO2"),
    ("Luleå", "Sweden", 65.5848, 22.1547, "SE1"),
    ("Sundsvall", "Sweden", 62.3908, 17.3069, "SE2"),
    ("Stockholm", "Sweden", 59.3293, 18.0686, "SE3"),
    ("Malmö", "Sweden", 55.6050, 13.0038, "SE4"),
    # step 8: Denmark by the polygons (was longitude 10.9 E)
    ("Aarhus", "Denmark", 56.1629, 10.2039, "DK1"),
    ("Copenhagen", "Denmark", 55.6761, 12.5683, "DK2"),
    ("Odense", "Denmark", 55.4038, 10.4024, "DK1"),
    ("Anholt offshore wind farm (11.2 E, connected to DK1)", "Denmark", 56.60, 11.21, "DK1"),
    ("Horns Rev 1", "Denmark", 55.48, 7.84, "DK1"),
    ("Kriegers Flak", "Denmark", 55.07, 12.90, "DK2"),
    ("Rødsand 2", "Denmark", 54.55, 11.55, "DK2"),
    ("Bornholm", "Denmark", 55.10, 14.90, "DK2"),
]


@needs_geojson
@pytest.mark.parametrize("name,country,lat,lon,zone", KNOWN_POINTS, ids=[p[0] for p in KNOWN_POINTS])
def test_known_points(name, country, lat, lon, zone):
    assert bz.assign_zones(np.array([lat]), np.array([lon]), country)[0] == zone


@needs_geojson
def test_point_beyond_territorial_sea_gets_nearest_zone():
    # The polygons include the territorial sea, so 59.3 N 5.0 E is inside NO_2. At 4.0 E the
    # point is outside every polygon; NO_2's western edge (4.454 E) is 0.454 degree away.
    result = bz.locate(np.array([59.3]), np.array([4.0]), "Norway")
    assert not result.inside[0]
    assert result.zone[0] == "NO2"
    assert result.distance_km[0] == pytest.approx(
        bz._haversine_rad(59.3, 4.0, 59.3, 4.454272) * bz.EARTH_RADIUS_KM, abs=1.0
    )


@needs_geojson
def test_only_the_countrys_zones_are_candidates():
    # Stockholm is in SE3; asked as Norway it must still get a Norwegian zone.
    assert bz.assign_zones(np.array([59.3293]), np.array([18.0686]), "Norway")[0].startswith("NO")


@needs_geojson
def test_codes_give_zones_of_other_countries():
    # Step 5c zone QA: Italy is not split by the pipeline, but its zones can be asked for.
    it = ("ITNORD", "ITCNOR", "ITCSUD", "ITSUD", "ITSICI", "ITSARD", "ITCALA")
    lat = np.array([45.4642, 43.7696, 41.9028, 41.1171, 37.5079, 39.2238, 38.9098])
    lon = np.array([9.1900, 11.2558, 12.4964, 16.8719, 15.0830, 9.1217, 16.5877])
    zone = bz.assign_zones(lat, lon, "Italy", codes=it)   # Milan, Florence, Rome, Bari, Catania, Cagliari, Catanzaro
    assert list(zone) == ["ITNORD", "ITCNOR", "ITCSUD", "ITSUD", "ITSICI", "ITSARD", "ITCALA"]
    with pytest.raises(ValueError, match="No bidding zones"):
        bz.locate(lat, lon, "Italy")


def test_missing_coordinates_give_none(tmp_path):
    path = _square_geojson(tmp_path)
    zone = bz.assign_zones(np.array([np.nan, 0.5]), np.array([0.5, 0.5]), "Norway", geojson=path)
    assert zone[0] is None and zone[1] == "NO1"


def _square_geojson(tmp_path: Path) -> Path:
    """NO_1: unit square with a hole; NO_2: a tall strip east of it plus a square further east;
    other zones far away."""
    def rect(x0, y0, width, height):
        return [[x0, y0], [x0 + width, y0], [x0 + width, y0 + height], [x0, y0 + height], [x0, y0]]

    def square(x0, y0, size):
        return rect(x0, y0, size, size)

    features = [
        {"type": "Feature", "properties": {"zoneName": "NO_1"},
         "geometry": {"type": "Polygon", "coordinates": [square(0, 0, 1), square(0.4, 0.4, 0.2)[::-1]]}},
        {"type": "Feature", "properties": {"zoneName": "NO_2"},
         "geometry": {"type": "MultiPolygon", "coordinates": [[rect(2, -10, 1, 20)], [square(5, 0, 1)]]}},
    ]
    features += [
        {"type": "Feature", "properties": {"zoneName": f"NO_{k}"},
         "geometry": {"type": "Polygon", "coordinates": [square(40 + 5 * k, 40, 1)]}}
        for k in (3, 4, 5)
    ]
    path = tmp_path / "zones.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}))
    return path


def test_holes_and_multipolygons(tmp_path):
    path = _square_geojson(tmp_path)
    lat = np.array([0.2, 0.5, 0.5, 0.5])
    lon = np.array([0.2, 0.5, 2.5, 5.5])
    result = bz.locate(lat, lon, "Norway", geojson=path)
    assert result.inside.tolist() == [True, False, True, True]
    # The point in the hole is 0.1 degree from the hole's edge, inside NO_1's outer ring.
    assert result.zone.tolist() == ["NO1", "NO1", "NO2", "NO2"]
    assert result.distance_km[1] == pytest.approx(0.1 * np.pi / 180 * bz.EARTH_RADIUS_KM, rel=1e-3)


def test_nearest_zone_uses_segments_not_only_vertices(tmp_path):
    path = _square_geojson(tmp_path)
    # 0.4 degree from NO_2's west edge (lon 2) and 0.6 from NO_1's east edge (lon 1). NO_2's
    # nearest vertex is 10 degrees away and NO_1's 0.78, so vertex distance would pick NO1.
    result = bz.locate(np.array([0.5]), np.array([1.6]), "Norway", geojson=path)
    assert result.zone[0] == "NO2"
    expected = bz._haversine_rad(0.5, 1.6, 0.5, 2.0) * bz.EARTH_RADIUS_KM
    assert result.distance_km[0] == pytest.approx(expected, rel=1e-3)


@needs_geojson
def test_filter_to_area_uses_coordinates():
    pytest.importorskip("pvlib")
    pytest.importorskip("turbine_models")
    import pandas as pd
    import weather_energy_monthly as wem

    df = pd.DataFrame(
        {
            "Country/Area": ["Norway", "Norway", "Norway"],
            "Project Name": ["Okla", "Bergen point", "No coordinates"],
            "Capacity (MW)": [21.0, 1.0, 5.0],
            "Latitude": [62.05, 60.3913, np.nan],
            "Longitude": [5.07, 5.3221, np.nan],
            # Name matching put both Vestland rows in NO5.
            "State/Province": ["Vestland", "Vestland", "Rogaland"],
        }
    )
    assert wem._filter_to_area(df, "NO3", wem.LOCATION_COLS_WIND)["Project Name"].tolist() == ["Okla"]
    assert wem._filter_to_area(df, "NO5", wem.LOCATION_COLS_WIND)["Project Name"].tolist() == ["Bergen point"]
    assert wem._filter_to_area(df, "NO2", wem.LOCATION_COLS_WIND)["Project Name"].tolist() == ["No coordinates"]
    # step 8: Denmark by the zone column too; Anholt (east of 10.9 E) in DK1
    dk = pd.DataFrame({"Country/Area": "Denmark", "Project Name": ["Anholt", "Kriegers Flak", "Aarhus"],
                       "Capacity (MW)": [400.0, 600.0, 1.0], "Latitude": [56.60, 55.07, 56.16],
                       "Longitude": [11.21, 12.90, 10.20], "State/Province": None})
    assert wem._filter_to_area(dk, "DK1", wem.LOCATION_COLS_WIND)["Project Name"].tolist() == ["Anholt", "Aarhus"]
    assert wem._filter_to_area(dk, "DK2", wem.LOCATION_COLS_WIND)["Project Name"].tolist() == ["Kriegers Flak"]


@needs_geojson
def test_matches_geopandas_for_every_tracker_row():
    """numpy assignment equals geopandas within + sjoin_nearest in EPSG:3035."""
    gpd = pytest.importorskip("geopandas")
    import pandas as pd

    frames = []
    for path in (config.WIND_TRACKER_CSV, config.WIND_TRACKER_BELOW_CSV, config.SOLAR_TRACKER_CSV):
        if not Path(path).is_file():
            pytest.skip(f"tracker not found: {path}")
        frames.append(
            pd.read_csv(path, sep=";", decimal=",", encoding="latin1", low_memory=False,
                        usecols=["Country/Area", "Latitude", "Longitude"])
        )
    trackers = pd.concat(frames, ignore_index=True)

    # from_features rather than read_file, so the comparison does not depend on pyogrio.
    with open(config.BIDDING_ZONES_GEOJSON, encoding="utf-8") as fh:
        zones = gpd.GeoDataFrame.from_features(json.load(fh)["features"], crs="EPSG:4326")
    disagreements = []
    compared = 0
    for country, prefix in (("Norway", "NO_"), ("Sweden", "SE_")):
        rows = trackers[trackers["Country/Area"] == country]
        lat = pd.to_numeric(rows["Latitude"], errors="coerce").to_numpy(dtype=float)
        lon = pd.to_numeric(rows["Longitude"], errors="coerce").to_numpy(dtype=float)
        ok = np.isfinite(lat) & np.isfinite(lon)
        lat, lon = lat[ok], lon[ok]

        ours = bz.assign_zones(lat, lon, country)

        cand = zones[zones["zoneName"].str.startswith(prefix)][["zoneName", "geometry"]]
        points = gpd.GeoDataFrame({"i": np.arange(lat.size)}, geometry=gpd.points_from_xy(lon, lat), crs="EPSG:4326")
        within = gpd.sjoin(points, cand, predicate="within", how="left").drop_duplicates("i").set_index("i")
        theirs = within["zoneName"].reindex(np.arange(lat.size)).to_numpy(dtype=object)
        out = pd.isna(theirs)
        if out.any():
            near = gpd.sjoin_nearest(points[out].to_crs("EPSG:3035"), cand.to_crs("EPSG:3035"), how="left")
            near = near.drop_duplicates("i").set_index("i")["zoneName"]
            theirs[np.flatnonzero(out)] = near.reindex(np.flatnonzero(out)).to_numpy(dtype=object)
        theirs = np.array([z.replace("_", "") for z in theirs], dtype=object)
        compared += lat.size
        for j in np.flatnonzero(ours != theirs):
            disagreements.append((country, lat[j], lon[j], ours[j], theirs[j]))
    print(f"geopandas comparison: {compared} Norwegian and Swedish tracker rows, {len(disagreements)} disagreements")
    assert not disagreements, disagreements
