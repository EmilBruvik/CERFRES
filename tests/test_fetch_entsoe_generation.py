"""scripts/fetch_entsoe_generation.py: reading A75 documents."""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[1] / "scripts")]

import fetch_entsoe_generation as feg

DOC = """<?xml version="1.0"?><GL_MarketDocument xmlns="urn:x"><createdDateTime>2026-12-23T10:00:00Z</createdDateTime>
<TimeSeries><{domain}BiddingZone_Domain.mRID>10YES-REE------0</{domain}BiddingZone_Domain.mRID>
<quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>{curve}</curveType>
<MktPSRType><psrType>B19</psrType></MktPSRType><Period><timeInterval><start>2025-11-01T00:00Z</start>
<end>2025-11-01T01:15Z</end></timeInterval><resolution>PT15M</resolution>
<Point><position>1</position><quantity>5</quantity></Point><Point><position>3</position><quantity>7</quantity></Point>
</Period></TimeSeries></GL_MarketDocument>"""


def test_a03_repeats_the_value_before_a_missing_point():
    d = feg.parse_a75(DOC.format(curve="A03", domain="in").encode())
    assert list(d.mw) == [5, 5, 7, 7, 7]
    assert d.time.iloc[-1] == pd.Timestamp("2025-11-01 01:00")
    assert set(d.kind) == {"Wind Onshore"} and set(d.column) == {feg.GEN}


def test_a01_leaves_a_missing_point_missing():
    d = feg.parse_a75(DOC.format(curve="A01", domain="in").encode())
    assert list(d.mw) == [5, 7]
    assert list(d.time) == [pd.Timestamp("2025-11-01 00:00"), pd.Timestamp("2025-11-01 00:30")]


def test_consumption_and_no_data():
    assert set(feg.parse_a75(DOC.format(curve="A01", domain="out").encode()).column) == {feg.CONS}
    assert feg.parse_a75(b"<Acknowledgement_MarketDocument xmlns='urn:y'/>").empty


def test_other_units_are_refused():
    with pytest.raises(ValueError):
        feg.parse_a75(DOC.replace("MAW", "KWT").format(curve="A01", domain="in").encode())
