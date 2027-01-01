"""The release folder gets the official capacity tables and their README (step 5c); only rows that
may be redistributed are in git and in the release (steps 6c, 8 and 9). Runs without release data;
the checks against the real full tables (outside git) skip when they are not available. Every
number in the fixtures below is made up."""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build_release_archives as bra
import config
import official_tables

WITHHELD_SOURCES = {"Terna", "ENTSO-E NGC", "MAVIR", "SEAI"}   # MAVIR, SEAI: step 7, PV 2025 only
DATA_TABLES = (config.OFFICIAL_WIND_CAPACITY_CSV, config.OFFICIAL_PV_CAPACITY_CSV)


def _read(path):
    import pandas as pd

    return pd.read_csv(path, keep_default_na=False, dtype=str)


def test_archive_holds_the_grid_under_its_name(tmp_path, monkeypatch):
    """Step 24: the grid file in the yearly zip is {year}_grid_uncalibrated.nc (up to 1.2.0
    {year}_per_farm_uncalibrated.nc); the zip holds the three files and nothing else."""
    import zipfile

    def write(_inputs, out, **_kw):
        Path(out).write_text(Path(out).name, encoding="utf-8")

    monkeypatch.setattr(bra, "release_inputs", lambda root, year: (["s"], ["g"], ["f"]))
    monkeypatch.setattr(bra, "check_wind_split", lambda series, factors: [])
    monkeypatch.setattr(bra, "restricted_merge", lambda root, grids, merge_root=None: None)   # step 26
    monkeypatch.setattr(bra, "check_restricted_series", lambda root, series: [])
    for name in ("combine_netcdf", "combine_grids", "combine_csv"):
        monkeypatch.setattr(bra, name, write)
    out = tmp_path / "out"
    out.mkdir()
    year, _, _ = bra.build_year((2015, tmp_path, out, "9.9.9", tmp_path))
    with zipfile.ZipFile(out / "CERFRES_Europe_hourly_2015_v9.9.9.zip") as zf:
        names = sorted(zf.namelist())
        assert zf.read("2015_grid_uncalibrated.nc") == b"2015_grid_uncalibrated.nc"
    assert year == 2015
    assert names == ["2015_correction_factors_uncalibrated.csv", "2015_country_aggregated_uncalibrated.nc",
                     "2015_grid_uncalibrated.nc"]
    assert not any("per_farm" in n for n in names)


def test_yearly_series_name_no_month_and_no_server_path(tmp_path):
    import numpy as np
    import xarray as xr

    files = []
    for m in (1, 2):
        attrs = {"year": "2015", "month_number": f"{m:02d}", "month_name": "jan", "note": "kept",
                 "restricted_series_source": f"{m:02d}.nc", "wind_other_losses_source_root": "/server/user/root"}
        ds = xr.Dataset({"wind_power_mw": ("time", np.arange(24.0) + m)}, attrs=attrs,
                        coords={"time": np.datetime64(f"2015-{m:02d}-01T01", "ns") + np.arange(24) * np.timedelta64(1, "h")})
        files.append(tmp_path / f"{m:02d}.nc")
        ds.to_netcdf(files[-1], engine="h5netcdf")
    bra.combine_netcdf(files, tmp_path / "year.nc")
    with xr.open_dataset(tmp_path / "year.nc") as ds:
        assert dict(ds.attrs) == {"year": "2015", "note": "kept"}
        assert ds.wind_power_mw.values.tolist() == [*(np.arange(24.0) + 1), *(np.arange(24.0) + 2)]
    assert b"/server/user" not in (tmp_path / "year.nc").read_bytes()


def _full_tables():
    paths = official_tables.full_paths()
    if paths is None:
        pytest.skip("full official tables not available (outside git; official_tables.full_paths())")
    return paths


def test_release_file_list_contains_the_tables():
    files = set(bra.RELEASE_DATA_FILES)
    assert {"data/official_wind_capacity.csv", "data/official_pv_capacity.csv",
            "data/official_capacity_README.md"} <= files
    assert (ROOT / "data/official_wind_capacity.csv") == config.OFFICIAL_WIND_CAPACITY_CSV
    assert (ROOT / "data/official_pv_capacity.csv") == config.OFFICIAL_PV_CAPACITY_CSV
    for rel in files:
        assert (ROOT / rel).is_file(), rel


def test_copy_release_data(tmp_path):
    full = _full_tables()
    out = bra.copy_release_data(tmp_path, full_tables=[full["wind"], full["pv"]])
    assert [name for name, _, _ in out] == [Path(f).name for f in bra.RELEASE_DATA_FILES]
    for name, md5, size in out:
        data = (tmp_path / name).read_bytes()
        assert hashlib.md5(data).hexdigest() == md5 and len(data) == size
    # one path: every file, the tables included, is data/'s file unchanged
    for rel in bra.RELEASE_DATA_FILES:
        assert (tmp_path / Path(rel).name).read_bytes() == (ROOT / rel).read_bytes(), rel
    with pytest.raises(FileNotFoundError):
        bra.copy_release_data(tmp_path, files=("data/no_such_file.csv",), full_tables=[])


def test_the_release_needs_the_full_tables(tmp_path, monkeypatch):
    monkeypatch.setenv(config.OFFICIAL_CAPACITY_FULL_ENV, str(tmp_path / "nowhere"))
    monkeypatch.setattr(config, "OFFICIAL_CAPACITY_FULL_DATE", None)
    with pytest.raises(FileNotFoundError, match="full official capacity tables"):
        bra.copy_release_data(tmp_path)
    assert not any(tmp_path.iterdir())


# ------------------------------------------------------------------ steps 6c and 9: rows not redistributed

def test_data_tables_hold_only_redistributable_rows():
    import fetch_official_capacity as foc
    import wind_fleet

    assert WITHHELD_SOURCES == set(foc.NOT_REDISTRIBUTABLE) == set(official_tables.WITHHELD_SOURCES)
    for path in DATA_TABLES:
        t = _read(path)
        assert list(t.columns) == foc.COLUMNS
        assert len(t) and set(t[foc.REDISTRIBUTABLE_COL]) == {"yes"}, path
        assert not t["Source"].isin(WITHHELD_SOURCES).any()
        assert not t["Licence"].str.contains("Terna").any()
        assert bra.redistributable_counts(path) == (len(t), 0)
        assert official_tables.table_mode(t) == official_tables.FILTERED
        assert not foc.release_problems(wind_fleet.read_official(path))


def test_full_tables_keep_the_withheld_rows_and_data_is_their_yes_rows():
    import fetch_official_capacity as foc
    import wind_fleet

    full = _full_tables()
    for kind, path in ((official_tables.WIND, config.OFFICIAL_WIND_CAPACITY_CSV),
                       (official_tables.PV, config.OFFICIAL_PV_CAPACITY_CSV)):
        t = _read(full[kind])
        assert list(t.columns) == foc.COLUMNS
        assert set(t[foc.REDISTRIBUTABLE_COL]) == {"yes", "no"}, full[kind]
        no = t[t[foc.REDISTRIBUTABLE_COL] == "no"]
        assert set(no["Source"]) <= WITHHELD_SOURCES
        assert (t.loc[t["Source"].isin(WITHHELD_SOURCES), foc.REDISTRIBUTABLE_COL] == "no").all()
        terna = t[t["Source"] == "Terna"]
        assert len(terna) and terna["Licence"].str.startswith(
            "Terna, personal/non-commercial terms; used as a target, not redistributed; permission requested").all()
        assert not foc.release_problems(wind_fleet.read_official(full[kind]))
        # data/ is exactly the full table's yes rows, values unchanged (as text)
        assert bra._yes_rows_text(path) == bra._yes_rows_text(full[kind])
    assert official_tables.require_same_mode(_read(full["wind"]), _read(full["pv"])) == official_tables.FULL


def test_ree_rows_are_redistributable_with_attribution():
    t = _read(config.OFFICIAL_PV_CAPACITY_CSV)
    ree = t[t["Source"] == "REE REData"]
    assert len(ree) == 11 and (ree["Redistributable"] == "yes").all()
    assert ree["Licence"].str.contains(
        "attribution: Red Eléctrica (REE), REData, https://apidatos.ree.es/es/datos/generacion/"
        "potencia-instalada-generacion, updated 20", regex=False).all()
    w = _read(config.OFFICIAL_WIND_CAPACITY_CSV)
    ree_w = w[w["Source"] == "REE"]
    assert len(ree_w) == 1 and ree_w["Redistributable"].iloc[0] == "yes"
    assert "attribution: Red Eléctrica (REE)" in ree_w["Licence"].iloc[0]


def test_a_table_without_the_decision_is_refused(tmp_path):
    src = tmp_path / "t.csv"
    src.write_text("Source,Total (MW)\nA,1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no Redistributable"):
        bra.redistributable_counts(src)
    src.write_text("Source,Redistributable\nA,yes\nB,maybe\n", encoding="utf-8")
    with pytest.raises(ValueError, match="yes or no"):
        bra.redistributable_counts(src)
    src.write_text('Source,Note,Redistributable\nA,"x, y",yes\nB,z,no\n', encoding="utf-8")
    assert bra.redistributable_counts(src) == (1, 1)


def test_readme_names_the_withheld_rows_and_where_to_get_them():
    readme = (ROOT / "data/official_capacity_README.md").read_text(encoding="utf-8")
    assert "Redistributable" in readme and "withheld" in readme
    assert "https://www.terna.it/it/sistema-elettrico/statistiche/pubblicazioni-statistiche" in readme
    assert "https://www.entsoe.eu/data/power-stats/" in readme
    # step 9: where the full tables are and how to rebuild them
    for s in ("official_wind_capacity_full.csv", config.OFFICIAL_CAPACITY_FULL_ENV,
              "scripts/fetch_official_capacity.py --no-fetch", "scripts/check_withheld.py"):
        assert s in readme, s


# ------------------------------------------------------------------ steps 8 and 9: withheld values in text

TABLE = ("Source,Area,Year,Total (MW),Note,Redistributable\n"
         "Pub,X,2024,1500.5,published,yes\n"
         "Hidden,X,2025,7421.3,\"of which 1 234.5 MW rooftop\",no\n"
         "Hidden,Y,2025,1500.5,same value as a published row,no\n"
         "Hidden,Z,2025,77,too short to identify,no\n"
         "Hidden,W,2025,652,three digits,no\n")


def _yes_rows(table: str) -> str:
    lines = table.splitlines(keepends=True)
    return lines[0] + "".join(l for l in lines[1:] if l.rstrip("\n").endswith(",yes"))


def test_withheld_values_found_in_any_spelling(tmp_path):
    import withheld_values as wv

    t = tmp_path / "t_full.csv"
    t.write_text(TABLE, encoding="utf-8")
    w = wv.find_withheld([t])
    assert 7421.3 in w.anywhere and 1234.5 in w.anywhere                      # value, Note number
    assert 7421.0 in w.context and 652.0 in w.context                         # rounding; a whole number
    for v in (1500.5, 1500.0, 77.0, 2025.0):                                  # published, short, a year
        assert v not in w.anywhere and v not in w.context
    nbsp, thin = chr(0xA0), chr(0x2009)
    for text in ("7 421.3 MW", f"7{nbsp}421.3", f"7{thin}421,3", "7,421.3", "7421.3", "1 234.5"):
        assert wv.release_leaks({"README.md": text}, w), text                 # anywhere, no cue needed
    # an integer form counts near a cue of its source only (here the source's name)
    assert wv.release_leaks({"README.md": "Hidden: about 7 421 MW"}, w)
    assert wv.release_leaks({"README.md": "Hidden gives 652 MW"}, w)
    assert not wv.release_leaks({"README.md": "about 7 421 MW; 652 rows"}, w)
    assert not wv.release_leaks({"README.md": "1 500.5 MW in 2024, 77 MW, year 2025"}, w)
    # identifiers and allowed phrases are not values
    assert not wv.release_leaks({"README.md": "Hidden: https://x.org/7421.3, registry 652, sha7421.3"}, w)


def test_hour_counts_of_the_qa_table_are_not_capacities(tmp_path):
    import withheld_values as wv

    t = tmp_path / "t_full.csv"
    t.write_text(TABLE, encoding="utf-8")
    text = "Area,entsoe_hours,entsoe_mwh\nHidden,{},{}\n"
    for name, hours, mwh, leaks in (("factor_qa_annual.csv", 652, 1, 0), ("factor_qa_annual.csv", 1, 652, 1),
                                    ("other.csv", 652, 1, 1)):
        p = tmp_path / name
        p.write_text(text.format(hours, mwh), encoding="utf-8")
        assert len(wv.check_release_texts([p], [t])) == leaks


def test_a_published_note_does_not_make_a_withheld_value_public(tmp_path):
    import withheld_values as wv

    t = tmp_path / "t_full.csv"
    t.write_text(TABLE.replace("published,yes", "\"Hidden gives 7 421.3 MW\",yes"), encoding="utf-8")
    assert 7421.3 in wv.find_withheld([t]).anywhere


def _fake_repo(tmp_path, readme_text, table=TABLE):
    """A repository whose data/t.csv is the filtered table, and the full table outside it."""
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    (repo / "data/t.csv").write_text(_yes_rows(table), encoding="utf-8")
    (repo / "data/README.md").write_text(readme_text, encoding="utf-8")
    full = tmp_path / "tables" / "t_full.csv"
    full.parent.mkdir()
    full.write_text(table, encoding="utf-8")
    return repo, full


FILES, FILTERED = ("data/t.csv", "data/README.md"), ("data/t.csv",)


def test_copy_release_data_refuses_a_withheld_value_in_the_readme(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    ok, full = _fake_repo(tmp_path / "a", "Hidden: value withheld; see the source.\n")
    assert len(bra.copy_release_data(out, repo=ok, files=FILES, filtered=FILTERED, full_tables=[full])) == 2
    for f in out.iterdir():
        f.unlink()
    bad, full = _fake_repo(tmp_path / "b", "Hidden reports 7 421.3 MW at the end of 2025.\n")
    with pytest.raises(ValueError, match="withheld values"):
        bra.copy_release_data(out, repo=bad, files=FILES, filtered=FILTERED, full_tables=[full])
    assert not any(out.iterdir())                                            # copies removed


def test_copy_release_data_refuses_a_withheld_value_in_a_published_note(tmp_path):
    repo, full = _fake_repo(tmp_path, "nothing\n", TABLE.replace("published,yes", "\"Hidden gives 1 234.5 MW\",yes"))
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(ValueError, match="1234.5"):
        bra.copy_release_data(out, repo=repo, files=FILES, filtered=FILTERED, full_tables=[full])
    assert not any(out.iterdir())


def test_copy_release_data_refuses_a_full_table_in_data(tmp_path):
    repo, full = _fake_repo(tmp_path, "nothing\n")
    (repo / "data/t.csv").write_text(TABLE, encoding="utf-8")               # the full table in git
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(ValueError, match="Redistributable = no"):
        bra.copy_release_data(out, repo=repo, files=FILES, filtered=FILTERED, full_tables=[full])
    assert not any(out.iterdir())


def test_copy_release_data_refuses_filtered_and_full_tables_from_different_builds(tmp_path):
    repo, full = _fake_repo(tmp_path, "nothing\n")
    full.write_text(TABLE.replace("Pub,X,2024,1500.5", "Pub,X,2024,1600.5"), encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(ValueError, match="differs"):
        bra.copy_release_data(out, repo=repo, files=FILES, filtered=FILTERED, full_tables=[full])


def test_repository_release_files_hold_no_withheld_value(tmp_path):
    import fetch_official_capacity as foc

    full = _full_tables()
    assert official_tables.resolve(refresh=True).mode == official_tables.FULL
    wind, pv = official_tables.read_wind(), official_tables.read_pv()
    assert foc.withheld_value_problems(wind, pv) == []
    no = pv[pv["Redistributable"] == "no"]
    v = float(no.loc[no["Source"] == "SEAI", "Total (MW)"].iloc[0])
    bad = tmp_path / "README.md"
    bad.write_text(f"SEAI end 2025: {v:,.2f} MW\n".replace(",", " "), encoding="utf-8")   # as a README would
    assert foc.withheld_value_problems(wind, pv, readme=bad)
    assert full["pv"].is_file()


def test_readme_names_every_source_of_the_tables():
    import pandas as pd

    readme = (ROOT / "data/official_capacity_README.md").read_text(encoding="utf-8")
    sources = set()
    paths = official_tables.full_paths() or {"wind": DATA_TABLES[0], "pv": DATA_TABLES[1]}
    for path in paths.values():
        sources |= set(pd.read_csv(path, usecols=["Source"])["Source"])
    missing = sorted(s for s in sources if s not in readme)
    assert not missing, f"README lacks an attribution for {missing}"
