"""Published grid cells of restricted rows (step 8, finding 1): fleet_sources.published_cells,
add_publish_coordinates and the guard in weather_energy_monthly.add_grid_cells. No published cell
may be built from 1 to k-1 restricted (redistributable=False) rows in any published fleet."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import fleet_sources as fs

K = 3


def _rows(spec):
    """spec: (lat, lon, n, zone, installation type[, MW]); n restricted rows at each point."""
    out, j = [], 0
    for s in spec:
        lat, lon, n, zone, it = s[:5]
        mw = s[5] if len(s) > 5 else 2.0
        for _ in range(n):
            out.append({"Country/Area": "Denmark", "Project Name": f"p{j}", "Capacity (MW)": mw,
                        "Latitude": lat, "Longitude": lon, "Installation Type": it,
                        "GEM phase ID": f"ENS:{j}", "Bidding zone": zone})
            j += 1
    return pd.DataFrame(out)


def _counts(df, pc, state=None):
    """Restricted rows per published (lat, lon, bucket) within state."""
    m = fs.restricted_mask(df).copy()
    if state is not None:
        m &= np.asarray(state, dtype=bool)
    b = fs._buckets(df, fs.WIND)
    return pd.Series(1, index=np.flatnonzero(m)).groupby(
        [np.round(pc.lat[m], 6), np.round(pc.lon[m], 6), b[m]]).sum()


def _thin(counts):
    return counts[(counts > 0) & (counts < K)]


def test_no_published_cell_holds_fewer_than_k_restricted_rows():
    df = _rows([(56.10, 9.10, 3, "DK1", "Onshore"),       # cell A: 3 rows, stays
                (56.10, 9.40, 1, "DK1", "Onshore"),       # cell B: 1 row, next to A
                (56.60, 9.10, 2, "DK1", "Onshore"),       # cell C: 2 rows
                (57.60, 10.10, 4, "DK1", "Onshore")])     # cell D: 4 rows, far away
    pc = fs.published_cells(df, k=K)
    assert len(_thin(_counts(df, pc))) == 0
    rep = pc.report
    assert sorted(rep["index"]) == [3, 4, 5]                                  # B's and C's rows moved
    a = (fs._box_centre(np.array([56.10]), 0.25)[0], fs._box_centre(np.array([9.10]), 0.25)[0])
    assert set(zip(rep["to_lat"], rep["to_lon"])) == {a}                       # into the nearest cell, A
    assert rep["km"].max() < 60 and rep["MW"].sum() == pytest.approx(6.0)
    d = df.index[df["Latitude"] == 57.60]
    assert np.allclose(pc.lat[d], fs._box_centre(np.array([57.60]), 0.25))    # D untouched
    # the moved rows still lie in the country; modelled coordinates are not changed
    assert (df["Latitude"].to_numpy()[3:6] == [56.10, 56.60, 56.60]).all()


def test_every_published_state_is_checked():
    df = _rows([(56.10, 9.10, 3, "DK1", "Onshore"), (57.60, 10.10, 4, "DK1", "Onshore")])
    # in the second fleet only one row of the far cell exists: the cell must merge
    state2 = np.array([True, True, True, True, False, False, False])
    pc = fs.published_cells(df, k=K, states=[np.ones(len(df), bool), state2])
    for s in (np.ones(len(df), bool), state2):
        assert len(_thin(_counts(df, pc, s))) == 0
    assert len(pc.report) == 4                                                # the whole far cell moved
    # with one state it would have stayed
    assert len(fs.published_cells(df, k=K).report) == 0


def test_cells_merge_within_zone_and_bucket_first():
    df = _rows([(55.60, 12.10, 3, "DK2", "Onshore"),
                (55.60, 11.40, 1, "DK1", "Onshore"),      # DK1 row nearer to the DK2 cell ...
                (56.10, 9.10, 3, "DK1", "Onshore"),       # ... merges into its own zone's cell
                (55.60, 12.40, 1, "DK2", "Offshore hard mount"),
                (55.10, 12.10, 2, "DK2", "Offshore hard mount")])
    pc = fs.published_cells(df, k=K)
    assert len(_thin(_counts(df, pc))) == 0
    i_dk1 = df.index[df["Longitude"] == 11.40][0]
    assert pc.lon[i_dk1] == pytest.approx(fs._box_centre(np.array([9.10]), 0.25)[0])
    off = df["Installation Type"].str.startswith("Offshore").to_numpy()
    on_cells = set(zip(pc.lat[~off], pc.lon[~off]))
    assert not (set(zip(pc.lat[off], pc.lon[off])) & on_cells)               # offshore kept apart


def test_zone_without_k_rows_merges_across_zones_and_country_without_k_raises():
    df = _rows([(56.10, 9.10, 4, "DK1", "Onshore"), (55.10, 14.90, 1, "DK2", "Onshore")])
    pc = fs.published_cells(df, k=K)
    assert len(_thin(_counts(df, pc))) == 0 and len(pc.report) == 1
    with pytest.raises(ValueError, match="fewer than 3"):
        fs.published_cells(_rows([(56.10, 9.10, 2, "DK1", "Onshore")]), k=K)


def test_unrestricted_rows_keep_their_coordinates_and_k_comes_from_config(monkeypatch):
    df = _rows([(56.10, 9.10, 3, "DK1", "Onshore")])
    df = pd.concat([df, pd.DataFrame([{"Country/Area": "Denmark", "Project Name": "g", "Capacity (MW)": 5.0,
                                       "Latitude": 56.613, "Longitude": 8.421, "Installation Type": "Onshore",
                                       "GEM phase ID": "G1", "Bidding zone": "DK1"}])], ignore_index=True)
    pc = fs.published_cells(df, k=K)
    assert (pc.lat[-1], pc.lon[-1]) == (56.613, 8.421)
    import config
    monkeypatch.setattr(config, "PUBLISH_MIN_RESTRICTED_SITES", 4)
    assert fs.publish_min_rows() == 4
    with pytest.raises(ValueError):
        fs.published_cells(df)                                                # 3 rows < k = 4


def test_add_publish_coordinates_feeds_published_coordinates():
    df = _rows([(56.10, 9.10, 3, "DK1", "Onshore"), (56.10, 9.40, 1, "DK1", "Onshore")])
    fs.add_publish_coordinates(df, k=K, verbose=False, unit="rows")   # rows at one point are one site
    lat, lon = fs.published_coordinates(df)
    assert len(set(zip(lat, lon))) == 1


def test_add_grid_cells_merges_and_refuses_thin_cells(monkeypatch):
    pytest.importorskip("pvlib")
    pytest.importorskip("turbine_models")
    import config
    import weather_energy_monthly as wem

    monkeypatch.setattr(config, "PUBLISH_RESTRICTED_UNIT", "rows")   # the rule of steps 8-25

    class Indexer:
        def map_points(self, lat, lon):
            return np.round(np.asarray(lat) * 100).astype(int), np.round(np.asarray(lon) * 100).astype(int)

    df = _rows([(56.10, 9.10, 3, "DK1", "Onshore"), (56.10, 9.40, 1, "DK1", "Onshore"),
                (57.60, 10.10, 3, "DK1", "Onshore")])
    df["y_idx"], df["x_idx"] = Indexer().map_points(df["Latitude"], df["Longitude"])
    out = wem.add_grid_cells(df.copy(), Indexer())
    counts = fs.restricted_cell_counts(out, wem.GRID_Y, wem.GRID_X)
    assert counts.min() >= K
    assert (out["y_idx"] == df["y_idx"]).all()                                # the modelled cell is unchanged
    # only the published fleet counts: a row outside it may stay alone
    fleet = np.array([True] * 6 + [False])
    out = wem.add_grid_cells(df.iloc[:7].copy(), Indexer(), fleet_mask=fleet)
    assert fs.restricted_cell_counts(out, wem.GRID_Y, wem.GRID_X, fleet).min() >= K
    # stale publish coordinates (one row alone in a cell) stop the run
    bad = df.copy()
    bad[fs.PUBLISH_LAT] = fs._box_centre(bad["Latitude"].to_numpy(), 0.25)
    bad[fs.PUBLISH_LON] = fs._box_centre(bad["Longitude"].to_numpy(), 0.25)
    with pytest.raises(ValueError, match="fewer than 3 restricted rows"):
        wem.add_grid_cells(bad, Indexer())


# ---------------------------------------------------------------- step 26: sites, not register rows

def _site_rows(spec):
    """spec: (lat, lon, site key or None[, zone, type]); one restricted row each."""
    out = []
    for j, s in enumerate(spec):
        lat, lon, key = s[:3]
        zone = s[3] if len(s) > 3 else "Z1"
        it = s[4] if len(s) > 4 else "Onshore"
        out.append({"Country/Area": "Denmark", "Project Name": f"p{j}", "Capacity (MW)": 2.0,
                    "Latitude": lat, "Longitude": lon, "Installation Type": it,
                    "GEM phase ID": f"ENS:{j}", "Bidding zone": zone, fs.SITE_KEY_COL: key})
    return pd.DataFrame(out)


def _indexer():
    class Indexer:
        def map_points(self, lat, lon):
            return np.round(np.asarray(lat) * 100).astype(int), np.round(np.asarray(lon) * 100).astype(int)
    return Indexer()


def test_restricted_sites_join_farms_and_park_keys():
    df = _site_rows([(56.10, 9.10, "PARK:1"), (56.10, 9.12, "PARK:2"),      # one farm (1.2 km), two parks
                     (56.60, 9.60, "PARK:2"),                               # far away, park 2: same site
                     (57.10, 10.10, "KOMMUNE:5"), (57.30, 10.40, "KOMMUNE:5"),   # municipality keys never join
                     (57.60, 10.60, None)])
    df = pd.concat([df, pd.DataFrame([{"Country/Area": "Denmark", "Project Name": "g", "Capacity (MW)": 5.0,
                                       "Latitude": 56.10, "Longitude": 9.11, "Installation Type": "Onshore",
                                       "GEM phase ID": "G1", "Bidding zone": "Z1"}])], ignore_index=True)
    s = fs.restricted_sites(df)
    assert s[0] == s[1] == s[2]
    assert len({s[0], s[3], s[4], s[5]}) == 4
    assert s[6] is None                                                     # open rows have no site
    # the coarser of farm and register site: farms that split a park are joined by it
    s2 = fs.restricted_sites(df, farm=np.array(["a", "b", "c", "d", "e", "f", "g"]))
    assert s2[1] == s2[2] and s2[0] != s2[1]


def test_published_cells_count_sites_not_rows():
    # cell A: three rows of one site; cell B: three sites
    df = _site_rows([(56.10, 9.10, "PARK:1"), (56.11, 9.10, "PARK:1"), (56.12, 9.10, "PARK:1"),
                     (56.10, 9.60, "PARK:2"), (56.15, 9.70, "PARK:3"), (56.20, 9.65, "PARK:4")])
    rows = fs.published_cells(df, k=K)
    assert len(rows.report) == 0                                            # rows: 3 in each cell
    sites = fs.published_cells(df, k=K, units=fs.restricted_sites(df))
    assert sorted(sites.report["index"]) == [0, 1, 2]                       # A's one site moves to B
    assert len(set(zip(sites.lat, sites.lon))) == 1
    with pytest.raises(ValueError):                                         # two sites in the country
        fs.published_cells(df.iloc[:4], k=K, units=fs.restricted_sites(df.iloc[:4]))


def test_start_cells_are_merged_whole_and_reported_from_their_start():
    df = _site_rows([(56.10, 9.10, "PARK:1"), (56.60, 9.60, "PARK:1"),      # one site in two boxes
                     (57.10, 10.10, "PARK:2"), (57.12, 10.15, "PARK:3"), (57.14, 10.12, "PARK:4")])
    # the earlier rule had put rows 0 and 1 into one cell, the box of row 1
    c1 = (fs._box_centre(np.array([56.60]), 0.25)[0], fs._box_centre(np.array([9.60]), 0.25)[0])
    slat = fs._box_centre(df["Latitude"].to_numpy(), 0.25)
    slon = fs._box_centre(df["Longitude"].to_numpy(), 0.25)
    slat[0], slon[0] = c1
    pc = fs.published_cells(df, k=K, units=fs.restricted_sites(df), start=(slat, slon))
    assert pc.lat[0] == pc.lat[1] and pc.lon[0] == pc.lon[1]                # merged whole
    assert len(set(zip(pc.lat, pc.lon))) == 1
    assert set(zip(pc.report["from_lat"], pc.report["from_lon"])) == {c1}
    with pytest.raises(ValueError, match="start"):
        fs.published_cells(df, k=K, start=(np.full(5, np.nan), slon))


def test_sites_are_the_default_unit_and_counted_in_the_guard(monkeypatch):
    pytest.importorskip("pvlib")
    pytest.importorskip("turbine_models")
    import config
    import weather_energy_monthly as wem

    assert config.PUBLISH_RESTRICTED_UNIT == "sites" and fs.publish_unit() == "sites"
    monkeypatch.setattr(config, "PUBLISH_RESTRICTED_UNIT", "farms")
    with pytest.raises(ValueError):
        fs.publish_unit()
    monkeypatch.setattr(config, "PUBLISH_RESTRICTED_UNIT", "sites")
    df = _site_rows([(56.10, 9.10, "PARK:1"), (56.11, 9.10, "PARK:1"), (56.12, 9.10, "PARK:1"),
                     (56.10, 9.60, "PARK:2"), (56.15, 9.70, "PARK:3"), (56.20, 9.65, "PARK:4")])
    df["y_idx"], df["x_idx"] = _indexer().map_points(df["Latitude"], df["Longitude"])
    out = wem.add_grid_cells(df.copy(), _indexer())
    assert fs.PUBLISH_SITE in out.columns
    assert fs.restricted_cell_counts(out, wem.GRID_Y, wem.GRID_X).tolist() == [4]   # four sites, six rows
    # coordinates of the row rule: cell A holds one site, which the guard refuses
    bad = df.copy()
    fs.add_publish_coordinates(bad, k=K, unit="rows", verbose=False)
    assert fs.PUBLISH_SITE not in bad.columns
    with pytest.raises(ValueError, match="fewer than 3 restricted sites"):
        wem.add_grid_cells(bad, _indexer())
