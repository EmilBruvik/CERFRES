"""Step 5c: ENTSO-E A68 zone rows (fetch_official_capacity) and the token handling of fetch_util."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import config
import fetch_official_capacity as foc
import fetch_util
import pv_distributed as pvd
import regions
import synthetic_history
import wind_fleet

TOKEN = "0a1b2c3d-SECRET-TOKEN-4e5f"
A68 = wind_fleet.SOURCE_ENTSOE_A68

NS = "urn:iec62325.351:tc57wg16:451-6:generationloaddocument:3:0"


def _ts(eic, psr, start, end, mw):
    return f"""
  <TimeSeries>
    <mRID>1</mRID><businessType>A37</businessType><objectAggregation>A08</objectAggregation>
    <inBiddingZone_Domain.mRID codingScheme="A01">{eic}</inBiddingZone_Domain.mRID>
    <quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>A01</curveType>
    <MktPSRType><psrType>{psr}</psrType></MktPSRType>
    <Period>
      <timeInterval><start>{start}</start><end>{end}</end></timeInterval>
      <resolution>P1Y</resolution>
      <Point><position>1</position><quantity>{mw}</quantity></Point>
    </Period>
  </TimeSeries>"""


def a68_xml(eic, values, start="2024-12-31T23:00Z", end="2025-12-31T23:00Z"):
    series = "".join(_ts(eic, psr, start, end, mw) for psr, mw in values.items())
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<GL_MarketDocument xmlns="{NS}">
  <mRID>x</mRID><revisionNumber>1</revisionNumber><type>A68</type>
  <process.processType>A33</process.processType>
  <time_Period.timeInterval><start>{start}</start><end>{end}</end></time_Period.timeInterval>{series}
</GL_MarketDocument>""".encode()


ACK = b"""<?xml version="1.0" encoding="UTF-8"?>
<Acknowledgement_MarketDocument xmlns="urn:iec62325.351:tc57wg16:451-1:acknowledgementdocument:7:0">
  <mRID>y</mRID><Reason><code>999</code><text>No matching data found</text></Reason>
</Acknowledgement_MarketDocument>"""


# ------------------------------------------------------------------------------ fake HTTP

class FakeResponse:
    def __init__(self, status, body=b"", headers=None):
        self.status_code, self.body, self.headers = status, body, headers or {}

    def iter_content(self, size):
        yield self.body

    def close(self):
        pass


class FakeSession:
    """Answers with the given responses in turn and records the requests' params."""

    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def get(self, url, params=None, **kw):
        self.calls.append((url, dict(params or {})))
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer(url, params) if callable(answer) else answer


def _no_token_anywhere(directory: Path, text: str = ""):
    assert TOKEN not in text
    for f in directory.rglob("*"):
        if f.is_file():
            assert TOKEN.encode() not in f.read_bytes(), f.name


# ------------------------------------------------------------------------------ fetch_util

def test_redact_url():
    url = f"https://web-api.tp.entsoe.eu/api?documentType=A68&securityToken={TOKEN}&in_Domain=10YNO-2--------T"
    red = fetch_util.redact_url(url)
    assert TOKEN not in red and "securityToken" not in red
    assert "documentType=A68" in red and "in_Domain=10YNO-2--------T" in red
    plain = "https://overpass-api.de/api/interpreter?data=%5Bout%3Ajson%5D"
    assert fetch_util.redact_url(plain) == plain                 # unchanged without a secret


def test_token_never_in_manifest_or_output(tmp_path, capsys):
    session = FakeSession([FakeResponse(429, headers={"Retry-After": "0"}), FakeResponse(200, a68_xml("Z", {"B19": 5}))])
    params = {**foc.entsoe_api_params("10YNO-2--------T", 2025), "securityToken": TOKEN}
    path, entry, downloaded = fetch_util.fetch(foc.ENTSOE_API_URL, tmp_path, "a.xml", "lic", params=params,
                                               session=session, ok_status=(200, 400))
    out = capsys.readouterr().out
    assert downloaded and "HTTP 429" in out                     # the retry line names the URL without the token
    assert session.calls[0][1]["securityToken"] == TOKEN         # the token is sent ...
    manifest = (tmp_path / fetch_util.MANIFEST).read_text(encoding="utf-8")
    _no_token_anywhere(tmp_path, out + manifest)                  # ... but never written or printed
    assert entry["params"] == foc.entsoe_api_params("10YNO-2--------T", 2025)
    assert entry["secret_params_removed"] == ["securityToken"] and entry["http_status"] == 200
    assert "periodStart=202412312300" in entry["url"] and "securityToken" not in entry["url"]


@pytest.mark.parametrize("answer", [
    FakeResponse(401, b"Unauthorized"),
    FakeResponse(500),
    requests.ConnectionError(f"HTTPSConnectionPool: Max retries exceeded with url: /api?securityToken={TOKEN}"),
    FakeResponse(200, b"<echo>" + TOKEN.encode() + b"</echo>"),
])
def test_token_never_in_errors(tmp_path, capsys, answer):
    params = {"documentType": "A68", "securityToken": TOKEN}
    with pytest.raises(fetch_util.FetchError) as err:
        fetch_util.fetch(foc.ENTSOE_API_URL, tmp_path, "a.xml", "lic", params=params, session=FakeSession([answer]),
                         retries=0)
    assert isinstance(err.value, requests.RequestException)       # callers that catch these still do
    _no_token_anywhere(tmp_path, str(err.value) + capsys.readouterr().out)
    assert not (tmp_path / "a.xml").exists()


def test_curl_refuses_a_secret(tmp_path):
    with pytest.raises(ValueError, match="curl"):
        fetch_util.fetch(foc.ENTSOE_API_URL, tmp_path, "a.xml", "lic", params={"securityToken": TOKEN}, use_curl=True)


def test_fetch_entsoe_api_saves_data_and_no_data(tmp_path, capsys):
    def answer(url, params):
        if params["in_Domain"] == foc.ENTSOE_ZONES["NO2"][0]:
            return FakeResponse(200, a68_xml(params["in_Domain"], {"B19": 1430.6, "B04": 9.0}))
        return FakeResponse(400, ACK)                              # the API's "no data" answer

    zones = {k: foc.ENTSOE_ZONES[k] for k in ("NO2", "IT-Calabria")}
    d = foc.fetch_entsoe_api("2026-12-06", root=tmp_path, token=TOKEN, years=[2025], zones=zones,
                             session=FakeSession([answer]), sleep_s=0)
    out = capsys.readouterr().out
    assert d == tmp_path / "official_capacity" / "entsoe_api" / "2026-12-06"
    assert "NO2 2025: data" in out and "IT-Calabria 2025: no data" in out
    entries = {e["file"]: e for e in fetch_util.read_manifest(d)}
    assert set(entries) == {"a68_NO2_2025.xml", "a68_IT-Calabria_2025.xml"}
    assert entries["a68_IT-Calabria_2025.xml"]["http_status"] == 400
    assert entries["a68_NO2_2025.xml"]["params"]["in_Domain"] == "10YNO-2--------T"
    _no_token_anywhere(tmp_path, out)


def test_entsoe_token_from_environment():
    assert foc.entsoe_token({foc.ENTSOE_API_ENV: f" {TOKEN}\n"}) == TOKEN


# ------------------------------------------------------------------------------ parser and rows

def test_parse_a68():
    t = foc.parse_a68(a68_xml("10YNO-2--------T", {"B19": "1430.6", "B18": "0", "B16": "12", "B04": "5"}))
    assert t["Year"].tolist() == [2025] * 4                         # 23:00 UTC on 31 Dec = 1 Jan CET
    assert dict(zip(t["psrType"], t["MW"])) == {"B19": 1430.6, "B18": 0.0, "B16": 12.0, "B04": 5.0}
    gb = foc.parse_a68(a68_xml("10YGB----------A", {"B19": 1}, "2020-01-01T00:00Z", "2021-01-01T00:00Z"))
    assert gb["Year"].tolist() == [2020]
    ro = foc.parse_a68(a68_xml("10YRO-TEL------P", {"B19": 1}, "2024-12-31T22:00Z", "2025-12-31T22:00Z"))
    assert ro["Year"].tolist() == [2025]                           # EET
    assert foc.parse_a68(ACK).empty


def test_a68_rows(tmp_path):
    d = tmp_path
    eic = foc.ENTSOE_ZONES["DK1"][0]
    (d / "a68_DK1_2024.xml").write_bytes(a68_xml(eic, {"B19": 4000, "B18": 1500, "B16": 2000},
                                                 "2023-12-31T23:00Z", "2024-12-31T23:00Z"))
    (d / "a68_DK1_2025.xml").write_bytes(a68_xml(eic, {"B19": 4100, "B18": 1500, "B16": 0}))
    fetch_util.record(d, {"file": "a68_DK1_2024.xml", "retrieved": "2026-12-06T10:00:00+00:00", "sha256": "", "url": ""})
    fetch_util.record(d, {"file": "a68_DK1_2025.xml", "retrieved": "2026-12-06T10:00:01+00:00", "sha256": "", "url": ""})
    (d / "a68_AT_2025.xml").write_bytes(ACK)
    wind, pv = foc.entsoe_a68_rows(d, {k: foc.ENTSOE_ZONES[k] for k in ("DK1", "AT")})
    w = pd.DataFrame(wind).set_index("Year")
    assert list(w["Area"]) == ["DK1", "DK1"] and set(w["Country"]) == {"Denmark"}
    assert w.at[2025, "As of"] == "2025-01-01" and w.at[2025, "Total (MW)"] == 5600.0
    assert w.at[2025, "Onshore (MW)"] == 4100.0 and w.at[2025, "Offshore (MW)"] == 1500.0
    assert set(w["Source"]) == {A68} and set(w["Retrieved"]) == {"2026-12-06"}
    assert all(foc.DERIVED_MARK in n and "1 January" in n for n in w["Note"])
    assert "securityToken" not in w.at[2025, "URL"] and "in_Domain=10YDK-1--------W" in w.at[2025, "URL"]
    p = pd.DataFrame(pv).set_index("Year")
    assert p.at[2025, "Note"].startswith(wind_fleet.NOT_FOR_QA)    # 0 after 2000 MW: a missing value
    assert not p.at[2024, "Note"].startswith(wind_fleet.NOT_FOR_QA)
    assert wind_fleet.ROOFTOP_INCLUDED not in " ".join(p["Note"])   # compared with the utility fleet by default
    assert not foc.release_problems(pd.DataFrame(wind + pv, columns=foc.COLUMNS))


def test_zone_labels_and_codes():
    assert len({eic for eic, _, _ in foc.ENTSOE_ZONES.values()}) == len(foc.ENTSOE_ZONES)
    assert all(c in foc.COUNTRIES for _, c, _ in foc.ENTSOE_ZONES.values())
    # A zone label never equals a country code of another country (GB is not UK, IE-SEM is not IE).
    codes = {a: c for c, (a, _) in foc.COUNTRIES.items()}
    for label, (_, country, _) in foc.ENTSOE_ZONES.items():
        if label in codes:
            assert codes[label] == country


# ------------------------------------------------------------------------------ scaling unchanged

def _with_fake_a68(table: pd.DataFrame) -> pd.DataFrame:
    """table plus a huge A68 value for every area and year 2014-2026 (As of 1 January), so any use
    of A68 in place of another source would show."""
    areas = set(table["Area"]) | {a for a, _ in foc.COUNTRIES.values()} | set(foc.ENTSOE_ZONES)
    rows = [{"Country": "x", "Area": a, "Year": y, "As of": pd.Timestamp(f"{y}-01-01"), "Onshore (MW)": 9e5,
             "Offshore (MW)": 9e4, "Total (MW)": 9.9e5, "Source": A68, "URL": "u", "Retrieved": "r", "Licence": "l",
             "Note": "fake"} for a in sorted(areas) for y in range(2014, 2027)]
    base = table[table["Source"] != A68]
    return pd.concat([base, pd.DataFrame(rows)], ignore_index=True)


@pytest.fixture(scope="module")
def official_tables():
    """The tables the pipeline reads (step 9: the full ones outside git, else the filtered ones in
    data/, with the configuration's withheld sources dropped by official_tables.config_entries)."""
    import official_tables as otab

    return otab.read_wind(), otab.read_pv()


def test_zone_rows_do_not_change_pv_scaling(official_tables):
    import official_tables as otab
    import weather_energy_monthly as wem

    _, pv = official_tables
    without = pv[pv["Source"] != A68]
    with_a68 = _with_fake_a68(pv)
    codes = wem.country_area_codes()
    series = otab.config_entries(config.PV_DISTRIBUTED_SERIES)
    for country, method in config.PV_DISTRIBUTED_METHOD.items():
        if method != pvd.RESIDUAL:
            continue
        sources = series[country]["sources"]
        assert A68 not in sources
        a = pvd.official_year_ends(without, codes[country], sources)
        b = pvd.official_year_ends(with_a68, codes[country], sources)
        pd.testing.assert_frame_equal(a, b, obj=country)
    sa, sb = wem.official_shape_series(without), wem.official_shape_series(with_a68)
    assert sa.keys() == sb.keys()
    for country in sa:
        pd.testing.assert_frame_equal(sa[country], sb[country], obj=country)


def test_zone_rows_do_not_change_wind_history(official_tables):
    import fleet_mastr

    wind, _ = official_tables
    spec = fleet_mastr.history()
    a = synthetic_history.official_series(wind[wind["Source"] != A68], spec.area, spec.official_sources)
    b = synthetic_history.official_series(_with_fake_a68(wind), spec.area, spec.official_sources)
    pd.testing.assert_frame_equal(a, b)


def test_a68_ranks_last_in_the_country_comparison():
    fleet = pd.DataFrame({"GEM phase ID": ["G1"], "Country/Area": ["Austria"], "Capacity (MW)": [100.0],
                          "Status": ["operating"], "Start year": [2010.0], "Retired year": [np.nan],
                          "Installation Type": ["Onshore"]})
    rows = [("AT", 2024, "2024-12-31", "Energy-Charts", 110.0), ("AT", 2024, "2024-01-01", A68, 500.0),
            ("AT", 2025, "2025-01-01", A68, 105.0)]
    official = pd.DataFrame([{"Country": "Austria", "Area": a, "Year": y, "As of": pd.Timestamp(d),
                              "Onshore (MW)": np.nan, "Offshore (MW)": np.nan, "Total (MW)": v, "Source": s,
                              "URL": "u", "Retrieved": "r", "Licence": "l", "Note": ""} for a, y, d, s, v in rows])
    comp = wind_fleet.compare_to_official(fleet, official, {"AT": np.ones(1, dtype=bool)}, years=[2024, 2025])
    pref = wind_fleet.preferred_table(comp).set_index("Year")["Source"].to_dict()
    assert pref == {2024: "Energy-Charts", 2025: A68}               # A68 only where nothing else is given


def test_official_tables_are_complete_for_release(official_tables):
    for table in official_tables:
        assert foc.release_problems(table) == []
        # No per-farm data of the Danish turbine register (ENS Stamdataregister): ENS appears only
        # through its national statistics workbook (wind) and its quarterly solar statistics (PV, 2025).
        text = (table["URL"].astype(str) + " " + table["Note"].astype(str)).str.lower()
        assert not text.str.contains("stamdata").any()
        ens = table[table["Source"] == "ENS"]
        assert ens["Note"].str.contains("Energistatistik|Solcelleudbygningen").all()
        assert table["Area"].isin(set(foc.ENTSOE_ZONES) | {a for a, _ in foc.COUNTRIES.values()}
                                  | {"NO", "SE", "DK"}
                                  | {c for codes in regions.REGIONS.values() for c in codes}).all()
