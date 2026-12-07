"""Tests of the Romanian source code: fetch_ro_registers (ANRE records, OSM tables) and the
Eurostat rows of fetch_official_capacity."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_official_capacity as foc
import fetch_ro_registers as fro
import fetch_util
import wind_fleet as wf


@pytest.mark.parametrize("value, mw", [
    ("2 MW", 2.0), ("2000 kW", 2.0), ("2.3", 2.3), ("1,5 MW", 1.5), ("600 MW", 600.0), ("850 kWp", 0.85),
    ("2500000 W", 2.5), ("yes", None), (None, None),
])
def test_num_mw(value, mw):
    got = fro._num_mw(value)
    assert got == (None if mw is None else pytest.approx(mw))


OVERPASS = {"elements": [
    {"type": "node", "id": 1, "lat": 44.6, "lon": 28.5,
     "tags": {"generator:source": "wind", "power": "generator", "generator:output:electricity": "2.5 MW"}},
    {"type": "node", "id": 2, "lat": 44.61, "lon": 28.51, "tags": {"generator:source": "wind", "power": "generator"}},
    {"type": "relation", "id": 3, "center": {"lat": 44.61, "lon": 28.56},
     "tags": {"power": "plant", "plant:source": "wind", "name": "Parcul eolian Fântânele-Cogealac",
              "plant:output:electricity": "600 MW", "start_date": "2010-06", "operator": "ČEZ"}},
    {"type": "way", "id": 4, "center": {"lat": 45.0, "lon": 27.0},
     "tags": {"power": "plant", "plant:source": "wind", "plant:output:electricity": "yes"}},
]}


def test_osm_tables():
    turbines, plants = fro.osm_tables(OVERPASS)
    assert turbines["osm_id"].tolist() == [1, 2]
    assert turbines["output_mw"].iloc[0] == 2.5 and pd.isna(turbines["output_mw"].iloc[1])
    assert plants["osm_id"].tolist() == [3, 4]
    p = plants.set_index("osm_id")
    assert p.at[3, "output_mw"] == 600.0 and p.at[3, "start_date"] == "2010-06" and p.at[3, "lat"] == 44.61
    assert pd.isna(p.at[4, "output_mw"]) and p.at[4, "output_tag"] == "yes"


def test_convert_osm(tmp_path):
    (tmp_path / fro.OSM_FILE).write_text(json.dumps(OVERPASS), encoding="utf-8")
    t, p = fro.convert_osm(tmp_path)
    assert len(pd.read_csv(t)) == 2 and len(pd.read_csv(p)) == 2


def test_record_anre(tmp_path):
    name = fro.anre_filename(fro.ANRE_FILES[0][0])
    f = tmp_path / name
    f.write_bytes(b"%PDF-1.4 test")
    os.utime(f, (1_800_000_000, 1_800_000_000))
    entries = fro.record_anre(tmp_path)
    assert [e["file"] for e in entries] == [name]
    e = fetch_util.manifest_entry(tmp_path, name)
    assert e["licence"] == fro.ANRE_LICENCE and "citation" in e["licence"] and "not redistributed" in e["licence"]
    assert e["url"] == fro.ANRE_BASE + fro.ANRE_FILES[0][0]
    assert e["retrieved"].startswith("2027-01-15") and "curl on Windows" in e["note"]
    assert e["sha256"] == fetch_util.sha256_of(f)
    # A second run keeps the entry; a changed file gets a new one.
    assert fro.record_anre(tmp_path) == [e]
    f.write_bytes(b"%PDF-1.4 changed")
    assert fro.record_anre(tmp_path)[0]["sha256"] != e["sha256"]


def test_fetch_osm_skips_an_incomplete_answer(tmp_path, monkeypatch):
    """A mirror that answers HTTP 200 with an error page is dropped (file and entry), the next is used."""
    answers = iter(["<html>busy</html>", json.dumps({"elements": []})])

    def fake_fetch(url, directory, filename, licence, licence_url=None, note=None, **kw):
        path = Path(directory) / filename
        path.write_text(next(answers), encoding="utf-8")
        entry = {"file": filename, "url": url, "retrieved": "x", "sha256": fetch_util.sha256_of(path),
                 "bytes": path.stat().st_size, "licence": licence, "licence_url": licence_url, "note": note}
        fetch_util.record(directory, entry)
        return path, entry, True

    monkeypatch.setattr(fro.fetch_util, "fetch", fake_fetch)
    directory = fro.fetch_osm("2026-12-05", tmp_path)
    data = json.loads((directory / fro.OSM_FILE).read_text(encoding="utf-8"))
    assert data == {"elements": []}
    entries = fetch_util.read_manifest(directory)
    assert len(entries) == 1 and fro.OVERPASS_URLS[1] in entries[0]["url"]


def _eurostat_json():
    """JSON-stat 2.0 like Eurostat's: sparse values, dims siec x plant_tec x time."""
    siec, tec, time = ["RA300", "RA310", "RA320", "RA420"], ["CAP_NET_ELC", "CAP_NET_ELC_AC"], ["2009", "2010", "2023", "2024"]
    values = {
        "RA300": [15.0, 389.0, 0.0, 3095.4], "RA310": [0.0, 0.0, 0.0, 3095.4], "RA320": [0.0, 0.0, 0.0, 0.0],
        "RA420": [0.0, 0.0, 0.0, 4257.4],
    }
    flat = {}
    for i, s in enumerate(siec):
        for k, v in enumerate(values[s]):
            flat[str((i * len(tec) + 0) * len(time) + k)] = v           # CAP_NET_ELC
        flat[str((i * len(tec) + 1) * len(time) + 3)] = 1.0             # AC: ignored
    dim = lambda codes: {"category": {"index": {c: n for n, c in enumerate(codes)}, "label": {c: c for c in codes}}}
    return {"version": "2.0", "class": "dataset", "id": ["freq", "siec", "plant_tec", "unit", "geo", "time"],
            "size": [1, 4, 2, 1, 1, 4], "value": flat,
            "dimension": {"freq": dim(["A"]), "siec": dim(siec), "plant_tec": dim(tec), "unit": dim(["MW"]),
                          "geo": dim(["RO"]), "time": dim(time)}}


def test_jsonstat_sparse(tmp_path):
    path = tmp_path / "e.json"
    path.write_text(json.dumps(_eurostat_json()), encoding="utf-8")
    t = foc._jsonstat_sparse(path)
    assert len(t) == 4 * 4 + 4
    row = t[(t["siec"] == "RA300") & (t["plant_tec"] == "CAP_NET_ELC") & (t["time"] == "2010")]
    assert row["value"].tolist() == [389.0]


def test_eurostat_rows(tmp_path):
    (tmp_path / "nrg_inf_epcrw_RO.json").write_text(json.dumps(_eurostat_json()), encoding="utf-8")
    wind, pv = foc.eurostat_rows(tmp_path)
    w = {r["Year"]: r for r in wind}
    assert sorted(w) == [2009, 2010, 2023, 2024]
    assert w[2010]["Total (MW)"] == 389.0 and w[2010]["Onshore (MW)"] is None   # RA310 = 0 is no split
    assert w[2024]["Onshore (MW)"] == 3095.4 and w[2024]["Offshore (MW)"] == 0.0
    assert w[2023]["Note"].startswith(wf.NOT_FOR_QA) and not w[2010]["Note"].startswith(wf.NOT_FOR_QA)
    assert all(r["Source"] == wf.SOURCE_EUROSTAT and r["Area"] == "RO" for r in wind + pv)
    p = {r["Year"]: r for r in pv}
    assert p[2024]["Total (MW)"] == 4257.4 and wf.ROOFTOP_INCLUDED in p[2024]["Note"]
    assert p[2010]["Note"].startswith(wf.NOT_FOR_QA)


def test_eurostat_is_ranked_last_for_romania():
    # Step 7b: Eurostat comes before Energy-Charts by default, but Romania keeps its review's order
    # (config.WIND_SOURCE_PREFERENCE): Eurostat's Romanian wind of 2013-2015 is too high.
    import config

    pref = config.WIND_SOURCE_PREFERENCE["Romania"]
    rank = lambda s: wf.preference_rank(s, pref)  # noqa: E731
    assert rank("Transelectrica") < rank(wf.SOURCE_ENERGY_CHARTS) < rank(wf.SOURCE_ENTSOE) < rank(wf.SOURCE_EUROSTAT)
    assert rank(wf.SOURCE_EUROSTAT) < rank(wf.SOURCE_ENTSOE_A68)
    assert wf.source_rank("Transelectrica") == wf.NATIONAL_RANK
    assert wf.source_rank(wf.SOURCE_EUROSTAT) < wf.source_rank(wf.SOURCE_ENERGY_CHARTS)   # the default
