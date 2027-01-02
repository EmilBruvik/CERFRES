"""scripts/build_input_archive.py and scripts/combine_solar_tracker.py on small tables."""
import hashlib
import json
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO), str(REPO / "scripts")]

import build_input_archive as ba  # noqa: E402
import combine_solar_tracker as cst  # noqa: E402
import fleet_mastr as fm  # noqa: E402
import pv_regional_scaling as prs  # noqa: E402

HEAD = "Project Name;Other IDs (location);Other IDs (unit/phase);Wiki URL\r\n"
TABLE = (HEAD + "A;;;u\r\nB;;TZ: 12;u\r\n\"C\r\nsecond; line\";;WKSL: 1, TZ: 3;u\r\nTZ: name only;;;u\r\n"
         "D\xe9;TZ: 7;;u\r\nE;;;u").encode("latin-1")


def test_split_and_combine(tmp_path):
    open_part, tz_part, rows = cst.split(TABLE)
    assert rows == [2, 3, 5]
    assert cst.combine(open_part, tz_part, rows) == TABLE
    assert b"TZ: name only" in open_part and cst.split(open_part)[2] == []
    (tmp_path / ("x" + cst.OPEN)).write_bytes(open_part)
    (tmp_path / ("x" + cst.ROWS)).write_text(json.dumps(
        {"file": "x.csv", "md5": hashlib.md5(TABLE).hexdigest(), "rows": rows}))
    with pytest.raises(SystemExit, match="missing"):
        cst.main([str(tmp_path)])
    (tmp_path / ("x" + cst.TZ)).write_bytes(tz_part)
    assert cst.main([str(tmp_path)]) == 0
    assert (tmp_path / "x.csv").read_bytes() == TABLE
    with pytest.raises(SystemExit, match="exists"):
        cst.main([str(tmp_path)])


def _snapshot(path):
    (path / "derived" / "solar_units").mkdir(parents=True)
    base = {"EinheitBetriebsstatus": "In Betrieb", "Inbetriebnahmedatum": "2020-03-05", "Land": "Deutschland",
            "Breitengrad": 52.0, "Laengengrad": 10.0, "Bundesland": "Hessen", "Strasse": "Weg"}
    land = "Windenergie an Land"
    wind = [dict(base, EinheitMastrNummer="S1", LokationMaStRNummer="L1", NameWindpark="Park", Bruttoleistung=3000.0,
                 NameStromerzeugungseinheit="WEA 1", WindAnLandOderAufSee=land),
            dict(base, EinheitMastrNummer="S2", LokationMaStRNummer="L2", NameWindpark="WEA von Herrn X",
                 NameStromerzeugungseinheit="WEA 2", Bruttoleistung=2000.0, WindAnLandOderAufSee=land),
            dict(base, EinheitMastrNummer="S3", LokationMaStRNummer="L3", NameWindpark="P", Bruttoleistung=2000.0,
                 NameStromerzeugungseinheit="n", WindAnLandOderAufSee=land, EinheitBetriebsstatus="In Planung")]
    pd.DataFrame(wind).to_parquet(path / "derived" / "wind_units.parquet")
    sun = [dict(base, EinheitMastrNummer="P1", LokationMaStRNummer="M1", NameStromerzeugungseinheit="Solarpark",
                Bruttoleistung=5000.0, Nettonennleistung=4000.0, ArtDerSolaranlage="Freiflächensolaranlage"),
           dict(base, EinheitMastrNummer="P2", LokationMaStRNummer="M2", NameStromerzeugungseinheit="Dach Familie Y",
                Bruttoleistung=9.0, Nettonennleistung=8.0, ArtDerSolaranlage="Gebäudesolaranlage"),
           dict(base, EinheitMastrNummer="P3", LokationMaStRNummer="M3", NameStromerzeugungseinheit="klein",
                Bruttoleistung=90.0, Nettonennleistung=80.0, ArtDerSolaranlage="Freiflächensolaranlage")]
    pd.DataFrame(sun).to_parquet(path / "derived" / "solar_units" / "part-0000.parquet")
    (path / "derived" / fm.MARKER).write_text(json.dumps({"snapshot": path.name}))


def test_mastr_subset(tmp_path):
    src, out = tmp_path / "a" / "2026-12-05", tmp_path / "b" / "2026-12-05"
    _snapshot(src)
    info = ba.mastr_subset(src, out)
    assert info == {"wind_units": 3, "wind_kept": 2, "solar_units": 3, "plant_units": 1, "other_units": 2, "masked": 1}
    other = pd.read_parquet(out / "derived" / "solar_units" / "part-other.parquet")
    assert not {"EinheitMastrNummer", "NameStromerzeugungseinheit", "Breitengrad", "Bundesland"} & set(other.columns)
    wind = pd.read_parquet(out / "derived" / "wind_units.parquet")
    assert "Strasse" not in wind and list(wind["NameWindpark"]) == ["Park", ba.MASK]
    assert wind["NameStromerzeugungseinheit"].isna().all()
    for table in (0, 1):
        assert ba.difference(fm._pv(str(src))[table], fm._pv(str(out))[table]) is None
    assert ba.difference(fm._wind(str(src))[0], fm._wind(str(out))[0]) is None
    changed = fm._wind(str(out))[0].assign(**{"Capacity (MW)": 1.0})
    assert ba.difference(fm._wind(str(src))[0], changed) is not None


def test_difference_of_the_pv_scaling():
    def scaling(x):
        return prs.Scaling(keys=["a"], factors=np.array([[1.0, x]]), countries=pd.DataFrame({"m": [x]}))
    assert ba.difference(scaling(np.nan), scaling(np.nan)) is None
    assert ba.difference(None, None) is None
    assert ba.difference(scaling(1.0), scaling(1.0 + 1e-15)).startswith("factors")
    assert ba.difference(scaling(1.0), None) is not None


def test_register_members(tmp_path, monkeypatch):
    d = tmp_path / "XX/reg/2026-12-05"
    (d / "derived").mkdir(parents=True)
    (d / "a.csv").write_text("1")
    (d / "page.html").write_text("page")
    (d / "derived" / "DERIVED.json").write_text(json.dumps({"source": "/some/server/path/a.csv"}))
    sha = hashlib.sha256(b"1").hexdigest()
    (d / "MANIFEST.json").write_text(json.dumps([{"file": "a.csv", "sha256": sha}, {"file": "page.html", "sha256": "x"}]))
    monkeypatch.setattr(ba, "REGISTERS", {"XX/reg/2026-12-05": (["a.csv"], ["DERIVED.json"], [])})
    m = ba.register_members(tmp_path)
    rel = "fleet_registers/XX/reg/2026-12-05"
    assert set(m) == {f"{rel}/a.csv", f"{rel}/MANIFEST.json", f"{rel}/derived/DERIVED.json"}
    assert [e["file"] for e in json.loads(m[f"{rel}/MANIFEST.json"])] == ["a.csv"]
    assert json.loads(m[f"{rel}/derived/DERIVED.json"])["source"] == "a.csv"
    (d / "a.csv").write_text("2")
    with pytest.raises(SystemExit, match="manifest"):
        ba.register_members(tmp_path)


def test_write_zip(tmp_path):
    ba.write_zip(tmp_path / "a.zip", {"x/a.txt": b"text"})
    assert zipfile.ZipFile(tmp_path / "a.zip").read("input_data/x/a.txt") == b"text"
    for members in ({"a": ba.SERVER_PATH}, {"fleet_registers/DK/ens/a": b"1"}, {"a": b""}):
        with pytest.raises(SystemExit):
            ba.write_zip(tmp_path / "b.zip", members)
