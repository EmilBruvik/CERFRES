"""As-built grid (step 25, scripts/build_asbuilt_grid.py) on small synthetic files: the wind loss is
never applied twice, restricted farms are spread over published cells with fixed weights and never at
their own cells, thin published cells are refused, the grid sums close on the country series,
distributed PV follows the area ratio with population spreading where the 2025 output is zero, and
internal files never enter a release zip. Every number is made up."""
from __future__ import annotations

import json
import shutil
import sys
import zipfile
from pathlib import Path

import h5py
import netCDF4
import numpy as np
import pandas as pd
import pytest
import xarray as xr

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build_asbuilt_grid as bag
import build_release_archives as bra
import fleet_sources
import wind_losses as wl

NY = NX = 6
T = 48
TIME = np.datetime64("2025-12-01T01:00", "ns") + np.arange(T) * np.timedelta64(1, "h")
SNAPSHOTS = {"ens": "2026-12-05", "gem_wind_tracker": "w.csv", "official_capacity_full": "any"}
COMMIT = "abc123"
P = fleet_sources.restricted_prefixes()[0]   # a restricted source's id prefix (ENS)
LOSS = {"other_losses": "x 0.9 (wind_other_losses 0.1)"}
GLOBAL = {**wl.loss_attrs(0.1, "src"), "cerfres_git_commit": COMMIT, "cerfres_snapshots": json.dumps(SNAPSHOTS)}


def latlon():
    yy, xx = np.meshgrid(np.arange(NY), np.arange(NX), indexing="ij")
    return 55.0 + 0.05 * yy, 10.0 + 0.05 * xx


def cell_ll(y, x):
    lat, lon = latlon()
    return float(lat[y, x]), float(lon[y, x])


def hours(scale=1.0, shift=0.0):
    t = np.arange(T, dtype=np.float64)
    return scale * (1.5 + np.sin(t / 5.0 + shift))


# --------------------------------------------------------------------------- fixture

BASE_KEYS = ("id", "capacity", "y", "x", "gy", "gx", "restricted", "fleet_2025", "area", "bucket", "farm")
D = np.datetime64
NAT = np.datetime64("NaT", "D")


def with_step26_keys(t: pd.DataFrame) -> pd.DataFrame:
    """The table with sites (one per restricted farm), the run's cells (= the published ones) and
    operating periods: every row in operation since 2000 unless set otherwise."""
    t = t.copy()
    t["site"] = np.where(t["restricted"], t["farm"], "")
    t["gy_run"], t["gx_run"] = t["gy"], t["gx"]
    if "first" not in t:
        t["first"] = D("2000-01-01", "D")
        t["last"] = NAT
    t["counted"] = True
    return t[list(bag.TABLE_KEYS)]


TABLE = with_step26_keys(pd.DataFrame([
    # id, capacity, y, x, gy, gx, restricted, fleet_2025, area, bucket, farm
    ("G1", 2.0, 1, 1, 1, 1, False, True, "Germany (DE)", "onshore", "A"),
    ("G2", 1.0, 1, 2, 1, 2, False, True, "Germany (DE)", "onshore", "A"),
    ("G3", 3.0, 4, 4, 4, 4, False, True, "Germany (DE)", "offshore", "B"),
    (P + "1", 1.0, 0, 5, 2, 2, True, True, "Z1", "onshore", "C"),
    (P + "2", 1.0, 0, 5, 2, 2, True, True, "Z1", "onshore", "D"),
    (P + "3", 1.0, 0, 4, 2, 2, True, True, "Z1", "onshore", "H"),
    (P + "4", 2.0, 5, 0, 3, 3, True, True, "Z1", "onshore", "E"),
    (P + "5", 2.0, 5, 0, 3, 3, True, True, "Z1", "onshore", "I"),
    (P + "6", 2.0, 5, 1, 3, 3, True, True, "Z1", "onshore", "J"),
    (P + "7", 4.0, 0, 3, 0, 3, True, False, "Z1", "offshore", "F"),   # retired: no 2025 restricted offshore
    ("G4", 5.0, 3, 0, 3, 0, False, True, "Z1", "offshore", "G"),
], columns=BASE_KEYS))
TABLE.loc[TABLE["id"] == P + "7", "last"] = D("2025-12-31", "D")   # in operation in the month, not in 2025
AREA_CELLS = {   # flat cell -> population weight; cell (5, 5) is shared
    "Germany (DE)": (np.array([0 * NX + 0, 0 * NX + 1, 5 * NX + 5]), np.array([0.5, 0.3, 0.2])),
    "Z1": (np.array([5 * NX + 4, 5 * NX + 5]), np.array([0.6, 0.4])),
}
AREAS = ["Germany (DE)", "Z1"]
UTILITY_CELLS = {"Germany (DE)": (np.array([2 * NX + 4]), np.array([1.0]))}   # 2025 utility of DE, cell (2, 4)
U25 = 7.0                                                                    # its output, MW

# farms of the month: A (open, 2 rows), B (open offshore), C (restricted onshore), F (restricted
# offshore, retired since: no restricted 2025 capacity offshore in Z1)
FARMS = [
    dict(ids="G1;G2", cap=3.0, area="Germany (DE)", it="onshore", y=1, x=1, p=hours(2.0)),
    dict(ids="G3", cap=3.0, area="Germany (DE)", it="offshore", y=4, x=4, p=hours(3.0, 1.0)),
    dict(ids=P + "1", cap=1.0, area="Z1", it="onshore", y=0, x=5, p=hours(1.0, 2.0)),
    dict(ids=P + "7", cap=4.0, area="Z1", it="offshore", y=0, x=3, p=hours(4.0, 3.0)),
]


def fixed_distributed():
    """(T, NY, NX): the fixed grid's distributed PV; DE zero in hours 0-5, Z1 zero throughout."""
    g = np.zeros((T, NY * NX))
    prof = hours(1.0, 0.5)
    prof[:6] = 0.0
    c, w = AREA_CELLS["Germany (DE)"]
    g[:, c] = prof[:, None] * w[None, :] * 10.0
    return g.reshape(T, NY, NX)


def pv2025():
    """(T, areas): the country series' pv_power_mw_2025 = 2025 utility + the fixed distributed PV."""
    fixed = fixed_distributed().astype(np.float32).astype(np.float64).reshape(T, -1)
    out = np.zeros((T, 2))
    c, _ = AREA_CELLS["Germany (DE)"]
    out[:, 0] = U25 + fixed[:, c].sum(axis=1)
    return out


def asbuilt_distributed():
    return np.stack([hours(4.0, 0.5), hours(1.0, 0.1)], axis=1)   # DE, Z1


def pv_rows():
    return [dict(id="S1", y=2, x=4, p=hours(0.5)), dict(id="S2", y=2, x=4, p=hours(0.25)),
            dict(id="S3", y=0, x=0, p=hours(1.0))]


O25 = hours(5.0, 3.0).astype(np.float32)     # Z1's 2025 offshore wind (fixed grid)
N25 = hours(6.0)                             # Z1's 2025 onshore wind


def write_fixed_grid(path: Path, loss=True, dist=None, descriptions=None, fixed_wind=False):
    lat, lon = latlon()
    path.parent.mkdir(parents=True, exist_ok=True)
    with netCDF4.Dataset(path, "w") as ds:
        ds.createDimension("time", T)
        ds.createDimension("y", NY)
        ds.createDimension("x", NX)
        t = ds.createVariable("time", "i8", ("time",))
        t.units = "hours since 2025-12-01T01:00:00"
        t.calendar = "proleptic_gregorian"
        t[:] = np.arange(T)
        ds.createVariable("y", "f8", ("y",))[:] = np.arange(NY)
        ds.createVariable("x", "f8", ("x",))[:] = np.arange(NX)
        ds.createVariable("latitude", "f8", ("y", "x"))[:] = lat
        ds.createVariable("longitude", "f8", ("y", "x"))[:] = lon
        for v in bag.GRID_VARIABLES:
            var = ds.createVariable(v, "f4", ("time", "y", "x"), zlib=True, complevel=4, shuffle=True,
                                    chunksizes=(24, 3, 3))
            var.description = (descriptions or {}).get(v, "fixed 2025 " + v)
            if loss and v in (bag.ONSHORE, bag.OFFSHORE):
                var.setncatts(LOSS)
            var[:] = np.zeros((T, NY, NX), dtype=np.float32)
        ds[bag.DIST][:] = (fixed_distributed() if dist is None else dist).astype(np.float32)
        if fixed_wind:   # the 2025 fleet's offshore wind of Z1 (open row G4 at its own cell)
            off = np.zeros((T, NY, NX), dtype=np.float32)
            off[:, 3, 0] = O25
            ds[bag.OFFSHORE][:] = off
        u = np.zeros((T, NY, NX), dtype=np.float32)
        u[:, 2, 4] = U25
        ds[bag.PV][:] = u
        ds.setncatts(GLOBAL if loss else {"cerfres_git_commit": COMMIT})


def make_root(tmp_path: Path, loss=True, farms=FARMS, table=TABLE, manifest=True, adjusted=True,
              fixed_wind=False) -> tuple[Path, Path]:
    src, out = tmp_path / "src", tmp_path / "out"
    paths = bag.month_paths(src, 2025, 12, series_root=out)   # the adjusted series in the as-built root
    for p in paths.values():
        p.parent.mkdir(parents=True, exist_ok=True)
    if manifest:
        (src / wl.MANIFEST).write_text("{}", encoding="utf-8")
    write_fixed_grid(paths["grid"], loss=loss, fixed_wind=fixed_wind)
    gattrs = GLOBAL if loss else {"cerfres_git_commit": COMMIT, "cerfres_snapshots": json.dumps(SNAPSHOTS)}
    lat = [cell_ll(f["y"], f["x"])[0] for f in farms]
    lon = [cell_ll(f["y"], f["x"])[1] for f in farms]
    power = np.stack([f["p"] for f in farms], axis=1).astype(np.float32)
    w = xr.Dataset(
        {"wind_power_mw": (("time", "farm"), power, LOSS if loss else {}),
         "capacity_mw": (("farm",), np.array([f["cap"] for f in farms], np.float32)),
         "latitude": (("farm",), np.array(lat, np.float32)), "longitude": (("farm",), np.array(lon, np.float32)),
         "area": (("farm",), np.array([f["area"] for f in farms], dtype=str)),
         "installation_type": (("farm",), np.array([f["it"] for f in farms], dtype=str)),
         "register_ids": (("farm",), np.array([f["ids"] for f in farms], dtype=str))},
        coords={"time": TIME, "farm": np.array([f"f{i}" for i in range(len(farms))])}, attrs=gattrs)
    w.to_netcdf(paths["wind"])
    rows = pv_rows()
    pv = xr.Dataset(
        {"pv_power_mw": (("time", "row"), np.stack([r["p"] for r in rows], axis=1).astype(np.float32)),
         "latitude": (("row",), np.array([cell_ll(r["y"], r["x"])[0] for r in rows], np.float32)),
         "longitude": (("row",), np.array([cell_ll(r["y"], r["x"])[1] for r in rows], np.float32)),
         "id": (("row",), np.array([r["id"] for r in rows], dtype=str)),
         "area": (("row",), np.array(["Germany (DE)"] * len(rows), dtype=str)),
         "distributed_pv_power_mw": (("time", "distributed_area"), asbuilt_distributed().astype(np.float32))},
        coords={"time": TIME, "row": np.arange(len(rows)), "distributed_area": np.array(AREAS)},
        attrs={**gattrs, "pv_distributed_profile": "population"})
    pv.to_netcdf(paths["pv"])
    # country series that close on the per-farm files
    on = np.zeros((T, 2))
    off = np.zeros((T, 2))
    for f in farms:
        (off if f["it"] == "offshore" else on)[:, AREAS.index(f["area"])] += f["p"].astype(np.float32)
    solar = asbuilt_distributed().astype(np.float32).astype(np.float64)
    solar[:, 0] += sum(r["p"].astype(np.float32).astype(np.float64) for r in rows)
    w25 = on + off
    w25[:, 1] = N25 + O25.astype(np.float64)
    s = xr.Dataset({"wind_power_mw": (("time", "area"), on + off, LOSS if loss else {}),
                    "wind_power_mw_2025": (("time", "area"), w25, LOSS if loss else {}),
                    bag.ONSHORE: (("time", "area"), on, LOSS if loss else {}),
                    bag.OFFSHORE: (("time", "area"), off, LOSS if loss else {}),
                    bag.PV: (("time", "area"), solar),
                    bag.PV + "_2025": (("time", "area"), pv2025())},
                   coords={"time": TIME, "area": np.array(AREAS)}, attrs=gattrs)
    s.to_netcdf(paths["series_model"])
    if adjusted:   # step 26: the adjusted series (here equal to the model's)
        s.attrs[bag.SERIES_RULE_ATTR] = "rule"
        s.to_netcdf(paths["series"])
    lat2, lon2 = latlon()
    meta = {"snapshots": SNAPSHOTS, "grid_digest": bag.grid_digest(lat2, lon2), "publish_min_rows": 3,
            "builder_commit": "b", "publish_unit": "sites", "publish_unit_run": "rows", "grid_shape": [NY, NX]}
    bag._INPUTS_CACHE.clear()
    bag.save_inputs(out / bag.INTERNAL_DIR, {k: table[k].to_numpy() for k in bag.TABLE_KEYS}, AREA_CELLS, meta,
                    UTILITY_CELLS)
    return src, out


def build(src, out, placement="rows"):
    bag._INPUTS_CACHE.clear()
    return bag.build_month((2025, 12, src, out, placement))


def read(out, v):
    with h5py.File(bag.output_path(out, 2025, 12), "r") as f:
        return f[v][()].astype(np.float64)


# --------------------------------------------------------------------------- loss

def test_a_root_or_file_without_the_loss_is_refused(tmp_path):
    src, out = make_root(tmp_path, manifest=False)
    with pytest.raises(bag.InputError, match="WIND_LOSSES"):
        build(src, out)
    src, out = make_root(tmp_path / "b", loss=False)
    with pytest.raises(bag.InputError, match="no wind loss"):
        build(src, out)
    assert not bag.output_path(out, 2025, 12).exists()


def test_the_loss_is_not_applied_again(tmp_path):
    src, out = make_root(tmp_path)
    rec = build(src, out)
    assert rec["checks"]["pass"]
    total = read(out, bag.ONSHORE).sum(axis=(1, 2)) + read(out, bag.OFFSHORE).sum(axis=(1, 2))
    farms = sum(f["p"].astype(np.float32).astype(np.float64) for f in FARMS)
    np.testing.assert_allclose(total, farms, rtol=1e-6)        # not x 0.9 once more
    with h5py.File(bag.output_path(out, 2025, 12), "r") as f:
        assert f.attrs[wl.ATTR_FACTOR] in ("0.9", b"0.9")
        assert "other_losses" in f[bag.ONSHORE].attrs


# --------------------------------------------------------------------------- wind placement

def test_rows_split_by_capacity_and_centroid_puts_the_farm_in_one_cell(tmp_path):
    src, out = make_root(tmp_path)
    build(src, out, "rows")
    g = read(out, bag.ONSHORE)
    p = FARMS[0]["p"].astype(np.float32)
    np.testing.assert_allclose(g[:, 1, 1], p * 2 / 3, rtol=1e-6)
    np.testing.assert_allclose(g[:, 1, 2], p * 1 / 3, rtol=1e-6)
    src2, out2 = make_root(tmp_path / "c")
    build(src2, out2, "centroid")
    g = read(out2, bag.ONSHORE)
    np.testing.assert_allclose(g[:, 1, 1], p, rtol=1e-6)
    assert np.all(g[:, 1, 2] == 0)


def test_unknown_register_ids_or_other_capacity_are_refused(tmp_path):
    farms = [dict(FARMS[0], ids="G1;G9")] + FARMS[1:]
    src, out = make_root(tmp_path, farms=farms)
    with pytest.raises(bag.InputError, match="not in the fleet table"):
        build(src, out)
    farms = [dict(FARMS[0], cap=5.0)] + FARMS[1:]
    src, out = make_root(tmp_path / "b", farms=farms)
    with pytest.raises(bag.InputError, match="capacity"):
        build(src, out)


# --------------------------------------------------------------------------- restricted sources

def test_restricted_farms_are_spread_over_published_cells_with_fixed_weights(tmp_path):
    src, out = make_root(tmp_path)
    rec = build(src, out)
    g = read(out, bag.ONSHORE)
    p = FARMS[2]["p"].astype(np.float32)
    # restricted 2025 onshore capacity of Z1: 3 MW in cell (2, 2), 6 MW in cell (3, 3)
    np.testing.assert_allclose(g[:, 2, 2], p / 3, rtol=1e-6)
    np.testing.assert_allclose(g[:, 3, 3], p * 2 / 3, rtol=1e-6)
    for y, x in ((0, 5), (0, 4), (5, 0), (5, 1)):     # own cells of restricted rows: nothing
        assert np.all(g[:, y, x] == 0)
    assert rec["wind"]["pools"]["Z1/onshore"]["rule"] == "restricted_2025"


def test_a_pool_without_restricted_2025_capacity_takes_the_zone_fleet(tmp_path):
    src, out = make_root(tmp_path)
    rec = build(src, out)
    g = read(out, bag.OFFSHORE)
    p = FARMS[3]["p"].astype(np.float32)
    np.testing.assert_allclose(g[:, 3, 0], p, rtol=1e-6)     # Z1's only 2025 offshore capacity (open)
    assert np.all(g[:, 0, 3] == 0)                             # never at the restricted farm's own cell
    assert rec["wind"]["pools"]["Z1/offshore"]["rule"] == "fleet_2025"


def test_a_farm_mixing_restricted_and_open_rows_goes_whole_into_the_pool(tmp_path):
    table = TABLE.copy()
    table.loc[len(table)] = ("G5", 1.0, 4, 1, 4, 1, False, True, "Z1", "onshore", "C", "", 4, 1,
                             D("2000-01-01", "D"), NAT, True)
    farms = FARMS[:2] + [dict(FARMS[2], ids=P + "1;G5", cap=2.0)] + FARMS[3:]
    src, out = make_root(tmp_path, farms=farms, table=table)
    rec = build(src, out)
    g = read(out, bag.ONSHORE)
    assert np.all(g[:, 4, 1] == 0)
    assert rec["wind"]["farms_mixed"] == 1 and rec["checks"]["pass"]


def test_thin_published_cells_are_refused(tmp_path):
    table = TABLE.copy()
    table.loc[table["id"] == P + "6", ["gy", "gx"]] = (4, 3)    # cell (3, 3) keeps 2 rows, (4, 3) gets 1
    assert bag.thin_published_cells({k: table[k].to_numpy() for k in bag.TABLE_KEYS}, NX, 3) == 2
    src, out = make_root(tmp_path, table=table)
    with pytest.raises(bag.InputError, match="fewer than 3"):
        build(src, out)


def test_restricted_solar_rows_are_refused(tmp_path, monkeypatch):
    src, out = make_root(tmp_path)
    monkeypatch.setattr(bag, "read_pv_rows", lambda path, _orig=bag.read_pv_rows: dict(_orig(path), id=np.array([P + "9"] * 3, dtype=object)))
    with pytest.raises(bag.InputError, match="restricted solar"):
        build(src, out)


# --------------------------------------------------------------------------- solar and sums

def test_utility_rows_at_their_cells_without_another_multiplier(tmp_path):
    src, out = make_root(tmp_path)
    build(src, out)
    g = read(out, bag.PV)
    r = pv_rows()
    np.testing.assert_allclose(g[:, 2, 4], (r[0]["p"].astype(np.float32) + r[1]["p"].astype(np.float32)), rtol=1e-6)
    np.testing.assert_allclose(g[:, 0, 0], r[2]["p"].astype(np.float32), rtol=1e-6)


def test_sums_close_on_the_country_series_and_no_nan_or_negative(tmp_path):
    src, out = make_root(tmp_path)
    rec = build(src, out)
    c = rec["checks"]
    assert c["pass"] and c["nan"] == 0 and c["negative"] == 0
    for v in (bag.ONSHORE, bag.OFFSHORE, "solar", bag.PV, bag.DIST):
        assert c[v]["pass"] and c[v]["max_error_mw"] < 1e-3
    saved = json.loads(bag.checks_path(out, 2025, 12).read_text())
    assert saved["checks"]["pass"]


def test_verify_release_checks_the_asbuilt_grid(tmp_path):
    import verify_release

    src, out = make_root(tmp_path)
    build(src, out)
    t = verify_release.verify_asbuilt([2025], [12], src, out, 1)
    assert bool(t["pass"].all()) and int(t["nan"].sum()) == 0
    with h5py.File(bag.output_path(out, 2025, 12), "r+") as f:     # a broken file fails
        f[bag.ONSHORE][0, 0, 0] = 1000.0
    assert not bool(verify_release.verify_asbuilt([2025], [12], src, out, 1)["pass"].all())
    missing = verify_release.verify_asbuilt([2025], [11], src, out, 1)        # a month not built fails
    assert not bool(missing["pass"].any()) and bool(missing["missing"].all())


def test_an_existing_month_is_kept(tmp_path):
    src, out = make_root(tmp_path)
    build(src, out)
    before = bag.output_path(out, 2025, 12).stat().st_mtime_ns
    assert build(src, out)["status"] == "exists"
    assert bag.output_path(out, 2025, 12).stat().st_mtime_ns == before
    assert not list(bag.output_path(out, 2025, 12).parent.glob(".tmp_*"))


def test_metadata_describes_the_asbuilt_fleet(tmp_path):
    src, out = make_root(tmp_path)
    build(src, out)
    with netCDF4.Dataset(bag.output_path(out, 2025, 12)) as ds:
        for v in bag.GRID_VARIABLES:
            assert "as-built fleet of the month" in ds[v].description and ds[v].fleet == bag.FLEET_LABEL
        assert ds.fleet == bag.FLEET_LABEL
        for a in ("asbuilt_grid_method", "asbuilt_grid_restricted_rule", "asbuilt_grid_approximations",
                  "asbuilt_grid_wind_placement", "asbuilt_grid_builder_commit", "cerfres_git_commit"):
            assert a in ds.ncattrs()
        assert ds[bag.DIST].chunking() == [24, 3, 3] and ds[bag.DIST].filters()["zlib"]


# --------------------------------------------------------------------------- distributed PV

def test_distributed_follows_the_area_ratio_and_spreads_by_population_where_2025_is_zero(tmp_path):
    src, out = make_root(tmp_path)
    rec = build(src, out)
    g = read(out, bag.DIST).reshape(T, -1)
    asb = asbuilt_distributed()
    fixed = fixed_distributed().reshape(T, -1)
    c, w = AREA_CELLS["Germany (DE)"]
    # hours with 2025 output: the cells of one area get fixed x (as-built / 2025) of the area
    d25 = fixed[:, c].sum(axis=1)
    h = slice(6, T)
    np.testing.assert_allclose(g[h, c[0]], fixed[h, c[0]] * asb[h, 0] / d25[h], rtol=1e-5)
    # hours 0-5 (no 2025 output in DE) and Z1 (none in 2025 at all): spread by population
    np.testing.assert_allclose(g[:6, c[0]], asb[:6, 0] * 0.5, rtol=1e-5)
    k, wk = AREA_CELLS["Z1"]
    np.testing.assert_allclose(g[:, k[0]], asb[:, 1] * wk[0], rtol=1e-5)
    # every hour sums to the as-built distributed total of both areas
    np.testing.assert_allclose(g.sum(axis=1), asb.sum(axis=1), rtol=1e-5)
    assert rec["distributed"]["fallback_mwh"] > 0


def test_an_area_with_asbuilt_distributed_but_no_cells_is_refused():
    with pytest.raises(bag.InputError, match="no cells"):
        bag.DistributedSpread({"Z1": AREA_CELLS["Z1"]}, ["Germany (DE)", "Z1"], np.ones((T, 2)), NY * NX)


def test_shared_cells_are_split_and_the_total_stays_exact():
    fixed = np.zeros((T, NY * NX))
    cde, wde = AREA_CELLS["Germany (DE)"]
    cdk, wdk = AREA_CELLS["Z1"]
    fixed[:, cde] += hours(2.0)[:, None] * wde
    fixed[:, cdk] += hours(1.0, 1.0)[:, None] * wdk          # cell (5, 5) holds both areas
    asb = np.stack([hours(3.0), hours(0.5, 1.0)], axis=1)
    s = bag.DistributedSpread(AREA_CELLS, AREAS, asb, NY * NX)
    s.first_pass([(0, fixed[:24]), (24, fixed[24:])])
    np.testing.assert_allclose(s.D[:, 0], hours(2.0), rtol=1e-9)    # the areas' 2025 totals recovered
    np.testing.assert_allclose(s.D[:, 1], hours(1.0, 1.0), rtol=1e-9)
    g = np.concatenate([s.slab(0, fixed[:24]), s.slab(24, fixed[24:])])
    np.testing.assert_allclose(g.sum(axis=1), asb.sum(axis=1), rtol=1e-9)
    assert s.stats["shared_cells"] == 1


def test_with_the_2025_area_totals_the_ratio_is_the_runs_ratio():
    """The shared cell (5, 5) holds DE output with another hourly profile than DE's other cells, so a
    split by the area's average misattributes it; fitted to the 2025 area totals, D is exact and an
    area whose as-built is half its 2025 output gets the ratio 0.5 in every hour."""
    fixed = np.zeros((T, NY * NX))
    cde, wde = AREA_CELLS["Germany (DE)"]
    cdk, wdk = AREA_CELLS["Z1"]
    de_other = hours(2.0)
    de_shared = hours(2.0, 2.5)                              # another profile in the border cell
    fixed[:, cde[:2]] += de_other[:, None] * wde[:2] / 0.8
    fixed[:, cde[2]] += de_shared * 0.2
    fixed[:, cdk] += hours(1.0, 1.0)[:, None] * wdk
    d2025 = np.stack([de_other + de_shared * 0.2, hours(1.0, 1.0)], axis=1)
    asb = 0.5 * d2025
    s = bag.DistributedSpread(AREA_CELLS, AREAS, asb, NY * NX, d2025=d2025)
    s.first_pass([(0, fixed[:24]), (24, fixed[24:])])
    np.testing.assert_allclose(s.D, d2025, rtol=1e-9)
    np.testing.assert_allclose(s.r, 0.5, rtol=1e-9)
    assert s.stats["area_total_max_relative_deviation"] < 1e-9
    g = np.concatenate([s.slab(0, fixed[:24]), s.slab(24, fixed[24:])])
    np.testing.assert_allclose(g, 0.5 * fixed, rtol=1e-6, atol=1e-12)


# --------------------------------------------------------------------------- release

def _asbuilt_year(tmp_path) -> Path:
    src, out = make_root(tmp_path)
    build(src, out)
    one = bag.output_path(out, 2025, 12)
    check = bag.checks_path(out, 2025, 12)
    for m in range(1, 12):
        p = bag.output_path(out, 2025, m)
        shutil.copyfile(one, p)
        with netCDF4.Dataset(p, "r+") as ds:
            ds["time"].units = f"hours since 2025-{m:02d}-01T01:00:00"
        shutil.copyfile(check, bag.checks_path(out, 2025, m))
    return out


def test_asbuilt_release_takes_only_checked_months(tmp_path):
    out = _asbuilt_year(tmp_path)
    assert len(bra.asbuilt_inputs(out, 2025)) == 12
    bag.checks_path(out, 2025, 3).unlink()
    with pytest.raises(ValueError, match="no passed check"):
        bra.asbuilt_inputs(out, 2025)


def test_internal_files_never_enter_the_asbuilt_release(tmp_path):
    out = _asbuilt_year(tmp_path)
    p = bag.output_path(out, 2025, 5)
    p.unlink()
    hidden = out / bag.INTERNAL_DIR / "05_2025_asbuilt_grid.nc"
    shutil.copyfile(bag.output_path(out, 2025, 4), hidden)
    p.symlink_to(hidden)
    with pytest.raises(ValueError, match="internal"):
        bra.asbuilt_inputs(out, 2025)
    assert "asbuilt-grid-internal" in bra.INTERNAL_FOLDERS and "per-farm-series" in bra.INTERNAL_FOLDERS


def test_asbuilt_zip_holds_one_file(tmp_path):
    out = _asbuilt_year(tmp_path)
    dest = tmp_path / "release"
    dest.mkdir()
    year, _, _ = bra.build_asbuilt_year((2025, out, dest, "9.9.9", tmp_path))
    with zipfile.ZipFile(dest / "CERFRES_Europe_hourly_asbuilt_grid_2025_v9.9.9.zip") as zf:
        assert zf.namelist() == ["2025_asbuilt_grid_uncalibrated.nc"]
        zf.extractall(tmp_path / "x")
    with netCDF4.Dataset(tmp_path / "x" / "2025_asbuilt_grid_uncalibrated.nc") as ds:
        assert ds.fleet == bag.FLEET_LABEL and ds.year == "2025"
        assert not set(ds.ncattrs()) & {*bra.MONTH_ATTRS, *bra.SERVER_PATH_ATTRS}
        assert ds.dimensions["time"].size == 12 * T


def test_yearly_fixed_grid_says_fixed_2025_fleet(tmp_path):
    """Step 25: the yearly file of the fixed grid labels pv_power_mw and both wind variables as the
    fixed 2025 fleet, whatever the monthly files say; the distributed variable keeps its text."""
    files = []
    wrong = {"pv_power_mw": "As-built utility solar power of the geolocated farms (PV and solar thermal)",
             bag.ONSHORE: "Onshore wind power only", bag.OFFSHORE: "Offshore wind power only"}
    for m in (1, 2):
        p = tmp_path / f"{m:02d}_2025_pv_wind_grid.nc"
        write_fixed_grid(p, descriptions=wrong)
        with netCDF4.Dataset(p, "r+") as ds:
            ds["time"].units = f"hours since 2025-{m:02d}-01T01:00:00"
        files.append(p)
    out = tmp_path / "2025_grid_uncalibrated.nc"
    bra.combine_grids(files, out, descriptions=bra.FIXED_GRID_DESCRIPTIONS)
    with netCDF4.Dataset(out) as ds:
        for v in ("pv_power_mw", bag.ONSHORE, bag.OFFSHORE):
            assert "fixed 2025 fleet" in ds[v].description and "As-built" not in ds[v].description
        assert ds[bag.DIST].description == "fixed 2025 " + bag.DIST
        np.testing.assert_allclose(ds[bag.DIST][:T], fixed_distributed(), rtol=1e-6)


def test_build_year_passes_the_fixed_fleet_labels(tmp_path, monkeypatch):
    seen = {}

    def write(_inputs, out, **kw):
        seen.update(kw)
        Path(out).write_text(Path(out).name, encoding="utf-8")

    monkeypatch.setattr(bra, "release_inputs", lambda root, year: (["s"], ["g"], ["f"]))
    monkeypatch.setattr(bra, "check_wind_split", lambda series, factors: [])
    monkeypatch.setattr(bra, "restricted_merge", lambda root, grids, merge_root=None: None)
    monkeypatch.setattr(bra, "check_restricted_series", lambda root, series: [])
    monkeypatch.setattr(bra, "combine_netcdf", write)
    monkeypatch.setattr(bra, "combine_grids", write)
    monkeypatch.setattr(bra, "combine_csv", write)
    out = tmp_path / "out"
    out.mkdir()
    bra.build_year((2015, tmp_path, out, "9.9.9", tmp_path))
    assert seen["descriptions"] == bra.FIXED_GRID_DESCRIPTIONS
    assert bra.MERGE_ATTR in seen["global_attrs"] and seen["moves"] is None


# --------------------------------------------------------------------------- step 26: sites and merge

def _table(t: pd.DataFrame) -> dict:
    return {k: t[k].to_numpy() for k in bag.TABLE_KEYS}


def test_published_cells_count_sites_and_inputs_before_step_26_are_refused(tmp_path):
    t = TABLE.copy()
    t.loc[t["id"] == P + "3", "site"] = "D"           # P2 and P3 are one site: cell (2, 2) holds 2 sites
    assert bag.thin_published_cells(_table(t), NX, 3) == 1
    src, out = make_root(tmp_path, table=t)
    with pytest.raises(bag.InputError, match="fewer than 3 restricted sites"):
        build(src, out)
    src, out = make_root(tmp_path / "b")
    meta = json.loads((out / bag.INTERNAL_DIR / bag.INPUTS_JSON).read_text())
    meta.pop("publish_unit")
    (out / bag.INTERNAL_DIR / bag.INPUTS_JSON).write_text(json.dumps(meta))
    with pytest.raises(bag.InputError, match="before step 26"):
        build(src, out)


def test_merge_map_moves_whole_cells_and_refuses_split_or_shared_cells():
    t = TABLE.copy()
    # the run's cells: P6 alone at (4, 3); the site rule merged it into (3, 3)
    t.loc[t["id"] == P + "6", ["gy_run", "gx_run"]] = (4, 3)
    moves = bag.merge_map(_table(t), NX, {"onshore": set(), "offshore": set()})
    assert moves == [("onshore", 4 * NX + 3, 3 * NX + 3)]
    # a restricted row outside the 2025 fleet (not in the fixed grid) in that run cell may stay elsewhere
    t2 = t.copy()
    t2.loc[len(t2)] = (P + "8", 1.0, 4, 3, 4, 2, True, False, "Z2", "onshore", "L", "L", 4, 3,
                       D("2000-01-01", "D"), D("2010-12-31", "D"), True)
    assert bag.merge_map(_table(t2), NX, {"onshore": set(), "offshore": set()}) == moves
    with pytest.raises(bag.InputError, match="open rows"):
        bag.merge_map(_table(t), NX, {"onshore": {4 * NX + 3}, "offshore": set()})
    t.loc[t["id"] == P + "5", ["gy_run", "gx_run"]] = (4, 3)
    t.loc[t["id"] == P + "5", ["gy", "gx"]] = (2, 2)    # one run cell into two cells
    with pytest.raises(bag.InputError, match="merged into 2 cells"):
        bag.merge_map(_table(t), NX, {"onshore": set(), "offshore": set()})


def _fixed_months(tmp_path, wind=True, settings=None):
    files = []
    for m in (1, 2):
        p = tmp_path / f"{m:02d}_2025_pv_wind_grid.nc"
        write_fixed_grid(p)
        with netCDF4.Dataset(p, "r+") as ds:
            ds["time"].units = f"hours since 2025-{m:02d}-01T01:00:00"
            if wind:
                on = np.zeros((T, NY, NX), dtype=np.float32)
                on[:, 4, 3] = hours(1.0)          # a thin run cell
                on[:, 3, 3] = hours(2.0, 1.0)     # its target
                on[:, 1, 1] = hours(3.0, 2.0)     # an open cell
                ds[bag.ONSHORE][:] = on
            if settings is not None:
                ds.setncattr("cerfres_settings", json.dumps(settings))
        files.append(p)
    return files


def _merge_doc(root, moves, snapshots=SNAPSHOTS):
    lat, lon = latlon()
    doc = {"rule": bag.MERGE_RULE.format(k=3), "unit": "sites", "unit_run": "rows", "k": 3, "snapshots": snapshots,
           "grid_digest": bag.grid_digest(lat, lon), "grid_shape": [NY, NX],
           "moves": [{"bucket": "onshore", "variable": bag.ONSHORE, "from": f, "to": t} for f, t in moves]}
    (root / bra.MERGE_FILE).parent.mkdir(parents=True, exist_ok=True)
    (root / bra.MERGE_FILE).write_text(json.dumps(doc))
    return doc


def test_release_merges_the_fixed_grid_and_keeps_every_hour_s_sum(tmp_path):
    files = _fixed_months(tmp_path)
    root = tmp_path / "root"
    with pytest.raises(ValueError, match="restricted merge is missing"):
        bra.restricted_merge(root, files)
    doc = _merge_doc(root, [(4 * NX + 3, 3 * NX + 3)])
    got = bra.restricted_merge(root, files)
    out = tmp_path / "2025_grid_uncalibrated.nc"
    bra.combine_grids(files, out, descriptions=bra.FIXED_GRID_DESCRIPTIONS, global_attrs=bra.grid_attrs_for(got),
                      moves=got["moves"])
    with h5py.File(files[0], "r") as f:
        before = f[bag.ONSHORE][()].astype(np.float64)
    with netCDF4.Dataset(out) as ds:
        after = np.asarray(ds[bag.ONSHORE][:T], dtype=np.float64)
        assert "merged" in ds.getncattr(bra.MERGE_ATTR)
        assert np.all(np.asarray(ds[bag.PV][:T])[:, 2, 4] == U25)          # solar untouched
    assert np.all(after[:, 4, 3] == 0)
    np.testing.assert_allclose(after[:, 3, 3], before[:, 3, 3] + before[:, 4, 3], rtol=1e-6)
    np.testing.assert_allclose(after[:, 1, 1], before[:, 1, 1])
    np.testing.assert_allclose(after.sum(axis=(1, 2)), before.sum(axis=(1, 2)), rtol=1e-6)   # energy kept
    # a map of another fleet table or grid is refused; grids of the site rule need none
    _merge_doc(root, [(4 * NX + 3, 3 * NX + 3)], snapshots={**SNAPSHOTS, "ens": "2027-01-01"})
    with pytest.raises(ValueError, match="snapshots"):
        bra.restricted_merge(root, files)
    sites = _fixed_months(tmp_path / "s", settings={"publish_restricted_unit": "sites"})
    assert bra.restricted_merge(tmp_path / "nothing", sites) is None
    assert doc["moves"][0]["variable"] == bag.ONSHORE


def test_build_year_refuses_grids_without_the_merge(tmp_path, monkeypatch):
    files = _fixed_months(tmp_path)
    monkeypatch.setattr(bra, "release_inputs", lambda root, year: (["s"], files, ["f"]))
    monkeypatch.setattr(bra, "check_wind_split", lambda series, factors: [])
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(ValueError, match="restricted merge is missing"):
        bra.build_year((2025, tmp_path / "root", out, "9.9.9", tmp_path))
    assert not list(out.iterdir())


# --------------------------------------------------------------------------- step 26: zone series

import adjust_restricted_series as ars  # noqa: E402


def _cases(t, y, m):
    return {(c["area"], c["bucket"]): c for c in ars.month_cases(_table(t), y, m)}


def test_cases_cover_both_directions_and_open_farms_hide_them():
    t = TABLE.copy()
    # 2025-12: P7 (in operation, not in the 2025 fleet) alone differs offshore: one site, retired
    c = _cases(t, 2025, 12)
    assert c[("Z1", "offshore")]["case"] and c[("Z1", "offshore")]["sites"] == 1
    assert ("Z1", "onshore") not in c and ("Germany (DE)", "onshore") not in c   # open zones are not checked
    # not yet built: two onshore sites start after the month
    t.loc[t["id"].isin([P + "2", P + "4"]), "first"] = D("2019-09-01", "D")
    c = _cases(t, 2019, 6)
    assert c[("Z1", "onshore")]["case"] and c[("Z1", "onshore")]["sites"] == 2
    # a third site: no case
    t.loc[t["id"] == P + "5", "first"] = D("2019-09-01", "D")
    assert not _cases(t, 2019, 6)[("Z1", "onshore")]["case"]
    # an open farm of the zone and type in the difference hides two sites
    t.loc[t["id"] == P + "5", "first"] = D("2000-01-01", "D")
    t.loc[len(t)] = ("G6", 1.0, 4, 4, 4, 4, False, True, "Z1", "onshore", "K", "", 4, 4, D("2019-08-01", "D"), NAT, True)
    assert not _cases(t, 2019, 6)[("Z1", "onshore")]["case"]
    # rows of one site count once
    t = TABLE.copy()
    t.loc[t["id"].isin([P + "2", P + "3"]), "first"] = D("2019-09-01", "D")
    t.loc[t["id"] == P + "2", "site"] = "H"
    assert _cases(t, 2019, 6)[("Z1", "onshore")]["sites"] == 1


def _adjust(src, out, max_pct=ars.MAX_CHANGE_PCT):
    bag._INPUTS_CACHE.clear()
    return ars.adjust_month((2025, 12, src, out / bag.INTERNAL_DIR, out, max_pct))


def _series(path, v):
    with h5py.File(path, "r") as f:
        return f[v][()].astype(np.float64), dict(f.attrs)


def test_series_adjustment_sets_the_case_to_the_2025_fleet_and_keeps_the_model_series(tmp_path):
    src, out = make_root(tmp_path, adjusted=False, fixed_wind=True)
    paths = bag.month_paths(src, 2025, 12, series_root=out)
    rec = _adjust(src, out, max_pct=100.0)
    (c,) = rec["cases"]
    assert (c["area"], c["bucket"], c["status"]) == ("Z1", "offshore", "applied")
    off, attrs = _series(paths["series"], bag.OFFSHORE)
    on, _ = _series(paths["series"], bag.ONSHORE)
    tot, _ = _series(paths["series"], "wind_power_mw")
    off0, _ = _series(paths["series_model"], bag.OFFSHORE)
    on0, _ = _series(paths["series_model"], bag.ONSHORE)
    np.testing.assert_allclose(off[:, 1], O25, rtol=1e-6)          # = the 2025 fleet: no case left
    np.testing.assert_allclose(on[:, 1], on0[:, 1])                  # the other type unchanged
    np.testing.assert_allclose(tot, on + off)                        # total = sum of the types
    np.testing.assert_allclose(off[:, 0], off0[:, 0])                # the open zone unchanged
    np.testing.assert_allclose(off0[:, 1], FARMS[3]["p"].astype(np.float32), rtol=1e-6)   # the model's kept
    assert ars.ATTR in attrs


def test_a_change_above_the_limit_is_held_and_the_release_refuses(tmp_path):
    src, out = make_root(tmp_path, adjusted=False, fixed_wind=True)
    paths = bag.month_paths(src, 2025, 12, series_root=out)
    rec = _adjust(src, out)
    (c,) = rec["cases"]
    assert c["status"] == "held" and abs(c["zone_change_pct"]) > ars.MAX_CHANGE_PCT
    off, _ = _series(paths["series"], bag.OFFSHORE)
    off0, _ = _series(paths["series_model"], bag.OFFSHORE)
    np.testing.assert_allclose(off, off0)
    ars.write_cases(out / bag.INTERNAL_DIR, [rec], ars.MAX_CHANGE_PCT)
    probs = ars.check_adjusted(out, [paths["series"]])
    assert any("held" in p for p in probs)
    probs = ars.check_adjusted(tmp_path / "none", [paths["series_model"]])
    assert any("not an adjusted series" in p for p in probs) and any("missing" in p for p in probs)


def test_asbuilt_grid_sums_to_the_adjusted_series_through_the_pool(tmp_path):
    src, out = make_root(tmp_path, adjusted=False, fixed_wind=True)
    with pytest.raises(bag.InputError, match="missing inputs"):
        build(src, out)
    _adjust(src, out, max_pct=100.0)
    rec = build(src, out)
    assert rec["checks"]["pass"] and rec["wind"]["pools_adjusted"] == 1
    g = read(out, bag.OFFSHORE)
    np.testing.assert_allclose(g[:, 3, 0], O25, rtol=1e-5)          # the pool (zone fleet cells) holds it
    assert np.all(g[:, 0, 3] == 0)
    with h5py.File(bag.output_path(out, 2025, 12), "r") as f:
        assert bag.SERIES_RULE_ATTR in f.attrs


def test_release_refuses_factors_not_from_the_adjusted_series(tmp_path, monkeypatch):
    root = tmp_path / "root"
    monkeypatch.setattr(ars, "check_adjusted", lambda r, s: [])
    probs = bra.check_restricted_series(root, [])
    assert any(bra.FACTORS_MANIFEST in p for p in probs)
    (root / bra.RELEASED_FOLDERS[2]).mkdir(parents=True)
    (root / bra.RELEASED_FOLDERS[2] / bra.FACTORS_MANIFEST).write_text(json.dumps({"series_adjusted": False}))
    assert bra.check_restricted_series(root, [])
    (root / bra.RELEASED_FOLDERS[2] / bra.FACTORS_MANIFEST).write_text(json.dumps({"series_adjusted": True}))
    assert bra.check_restricted_series(root, []) == []
    assert bra.RELEASED_FOLDERS[0] == ars.OUT_DIR == bag.ADJUSTED_SERIES_DIR and ars.ATTR == bag.SERIES_RULE_ATTR


def test_factor_scan_and_regeneration_refuse_unadjusted_series(tmp_path, monkeypatch):
    import argparse
    import build_factor_qa as bfq
    import regenerate_factors as rf
    for m in range(1, 13):
        p = tmp_path / "s" / "2025" / f"{m:02d}_2025_pv_wind_country_timeseries.nc"
        p.parent.mkdir(parents=True, exist_ok=True)
        with h5py.File(p, "w") as f:
            if m != 5:
                f.attrs[ars.ATTR] = "rule"
    tasks = [(tmp_path / "s", 2025, m) for m in range(1, 13)]
    assert not bfq.series_adjusted(tmp_path / "s", tasks)
    args = argparse.Namespace(series_root=tmp_path / "s", years=(2025, 2025), workers=1, out=tmp_path / "scan.csv",
                              allow_unadjusted=False)
    with pytest.raises(SystemExit, match="adjusted"):
        bfq.run_scan(args)
    scan = tmp_path / "scan.csv"
    argv = ["regenerate_factors.py", "--source", str(tmp_path), "--previous", str(tmp_path), "--scan", str(scan),
            "--out", str(tmp_path / "f"), "--changes", str(tmp_path / "c.csv")]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit, match="adjusted"):
        rf.main()                                                     # no scan sidecar
    Path(str(scan) + bfq.SCAN_META_SUFFIX).write_text(json.dumps({"series_adjusted": True}))
    monkeypatch.setattr(sys, "argv", argv + ["--keep-run-wind"])
    with pytest.raises(SystemExit, match="adjusted"):
        rf.main()                                                     # the run's wind factors: model series
