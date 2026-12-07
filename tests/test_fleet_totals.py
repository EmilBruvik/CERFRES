"""Matching and flag logic of the official-totals QA (wind_fleet.compare_to_official), on synthetic data."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import wind_fleet as wf
import fetch_util

FLEET = pd.DataFrame(
    [
        # country A: 100 onshore from 2010, 50 offshore from mid-2015, 20 onshore retired end of 2012
        ("A", "a1", "onshore", 100.0, "operating", 2010, None, None, None),
        ("A", "a2", "offshore", 50.0, "operating", 2015, None, "2015-07-01", None),
        ("A", "a3", "onshore", 20.0, "retired", 2005, 2012, None, None),
        # country B: 10 MW from 2020; a 5 MW plant only announced
        ("B", "b1", "onshore", 10.0, "operating", 2020, None, None, None),
        ("B", "b2", "onshore", 5.0, "announced", 2020, None, None, None),
    ],
    columns=["Country/Area", "GEM phase ID", "Installation Type", "Capacity (MW)", "Status",
             "Start year", "Retired year", "Start date", "End date"],
)
MASKS = {"A": (FLEET["Country/Area"] == "A").to_numpy(), "B": (FLEET["Country/Area"] == "B").to_numpy()}


def official(rows):
    cols = ["Country", "Area", "Year", "As of", "Onshore (MW)", "Offshore (MW)", "Total (MW)", "Source", "Note"]
    t = pd.DataFrame(rows, columns=cols)
    t["As of"] = pd.to_datetime(t["As of"])
    for c in ("Onshore (MW)", "Offshore (MW)", "Total (MW)"):
        t[c] = pd.to_numeric(t[c])
    t["Note"] = t["Note"].fillna("")
    return t


def test_flag_bands():
    assert wf.flag(1.0) == wf.FLAG_OK
    assert wf.flag(0.95) == wf.FLAG_OK and wf.flag(1.05) == wf.FLAG_OK
    assert wf.flag(0.94) == wf.FLAG_CHECK and wf.flag(1.15) == wf.FLAG_CHECK
    assert wf.flag(0.849) == wf.FLAG_GAP and wf.flag(1.2) == wf.FLAG_GAP
    assert wf.flag(np.nan) == wf.FLAG_NONE and wf.flag(np.inf) == wf.FLAG_NONE


def test_fleet_date_reads_1_january_as_end_of_previous_year():
    assert wf.fleet_date("2025-01-01") == pd.Timestamp("2024-12-31")
    assert wf.fleet_date("2025-12-31") == pd.Timestamp("2025-12-31")
    assert wf.fleet_date("2025-06-30 13:00") == pd.Timestamp("2025-06-30")


def test_components_and_matching_dates():
    off = official([
        ("A", "A", 2015, "2015-12-31", 100, 50, None, "Energy-Charts", None),   # total derived = 150
        ("A", "A", 2015, "2015-06-30", None, None, 120, "ENTSO-E NGC", None),  # offshore not yet built
        ("A", "A", 2012, "2012-12-31", None, None, 120, "Energy-Charts", None),  # a3 still in on its last day
        ("A", "A", 2013, "2013-01-01", None, None, 120, "ENTSO-E NGC", None),   # fleet on 2012-12-31
    ])
    c = wf.compare_to_official(FLEET, off, MASKS, years=range(2010, 2016))
    ec15 = c[(c["Year"] == 2015) & (c["Source"] == "Energy-Charts")].set_index("Component")
    assert set(ec15.index) == {"onshore", "offshore", "total"}
    assert ec15.loc["total", "Official (MW)"] == 150
    assert ec15.loc["total", "Fleet (MW)"] == 150 and ec15.loc["offshore", "Fleet (MW)"] == 50
    assert ec15.loc["total", "Flag"] == wf.FLAG_OK
    mid = c[(c["Year"] == 2015) & (c["Source"] == "ENTSO-E NGC")].iloc[0]
    assert mid["Fleet (MW)"] == 100 and mid["Difference (MW)"] == -20
    assert mid["Ratio"] == pytest.approx(100 / 120) and mid["Flag"] == wf.FLAG_GAP
    assert c[c["Year"] == 2012].iloc[0]["Fleet (MW)"] == 120
    jan = c[c["Year"] == 2013].iloc[0]
    assert jan["Fleet date"] == "2012-12-31" and jan["Fleet (MW)"] == 120


def test_preferred_source_order_and_not_for_qa():
    off = official([
        ("A", "A", 2020, "2020-12-31", None, None, 150, "ENTSO-E NGC", None),
        ("A", "A", 2020, "2020-12-31", None, None, 140, "Energy-Charts", None),
        ("A", "A", 2020, "2020-12-31", None, None, 300, "National stats", "not used in QA: partial"),
        ("A", "A", 2021, "2021-12-31", None, None, 150, "ENTSO-E NGC", None),
        ("A", "A", 2021, "2021-12-31", None, None, 140, "Energy-Charts", None),
        ("A", "A", 2021, "2021-12-31", 100, 50, None, "National stats", None),
        ("A", "A", 2022, "2022-01-01", None, None, 150, "ENTSO-E NGC", None),
        ("A", "A", 2022, "2022-12-31", None, None, 150, "ENTSO-E NGC", None),
    ])
    c = wf.compare_to_official(FLEET, off, MASKS, years=[2020, 2021, 2022])
    pref = wf.preferred_table(c).set_index("Year")
    assert pref.loc[2020, "Source"] == "Energy-Charts"          # national value is NOT_FOR_QA
    assert not c[c["Source"] == "National stats"].query("Year == 2020")["Used"].any()
    assert pref.loc[2021, "Source"] == "National stats" and pref.loc[2021, "Component"] == "total"
    assert pref.loc[2022, "As of"] == "2022-12-31"               # same source: the later date
    assert c.groupby(["Area", "Year"])["Preferred"].sum().eq(1).all()


def test_zero_official_and_areas():
    off = official([
        ("B", "B", 2015, "2015-12-31", None, None, 0, "Energy-Charts", None),
        ("B", "B", 2020, "2020-12-31", None, None, 0, "Energy-Charts", None),
        ("B", "B", 2020, "2020-12-31", None, None, 10, "ENTSO-E NGC", None),
        ("C", "C", 2020, "2020-12-31", None, None, 10, "ENTSO-E NGC", None),  # no mask: skipped
        ("B", "B", 1990, "1990-12-31", None, None, 10, "ENTSO-E NGC", None),  # outside years: skipped
    ])
    c = wf.compare_to_official(FLEET, off, MASKS, years=range(2000, 2026))
    assert set(c["Area"]) == {"B"} and set(c["Year"]) == {2015, 2020}
    zero15 = c[(c["Year"] == 2015)].iloc[0]
    assert np.isnan(zero15["Ratio"]) and zero15["Flag"] == wf.FLAG_OK
    zero20 = c[(c["Year"] == 2020) & (c["Source"] == "Energy-Charts")].iloc[0]
    assert zero20["Flag"] == wf.FLAG_GAP                         # announced 5 MW not counted, 10 MW are
    assert c[(c["Year"] == 2020) & (c["Source"] == "ENTSO-E NGC")].iloc[0]["Fleet (MW)"] == 10


def test_pv_rooftop_uses_scaled_fleet():
    pv = FLEET[FLEET["Country/Area"] == "B"].assign(**{"Installation Type": None})
    masks = {"B": np.ones(len(pv), dtype=bool)}
    off = official([
        ("B", "B", 2020, "2020-12-31", None, None, 25, "Energy-Charts", "includes rooftop PV"),
        ("B", "B", 2020, "2020-12-31", None, None, 10, "ENTSO-E NGC", None),
    ])
    c = wf.compare_to_official(pv, off, masks, years=[2020], scale={"B": 2.5}, kind="pv")
    roof = c[c["Source"] == "Energy-Charts"].iloc[0]
    assert roof["Fleet (MW)"] == 10 and roof["Fleet incl. distributed (MW)"] == 25
    assert roof["Compared fleet (MW)"] == 25 and roof["Flag"] == wf.FLAG_OK
    util = c[c["Source"] == "ENTSO-E NGC"].iloc[0]
    assert util["Compared fleet (MW)"] == 10 and util["Fleet incl. distributed (MW)"] == 25


def test_pv_rooftop_with_a_dated_distributed_table_adds_the_day_value():
    pv = FLEET[FLEET["Country/Area"] == "B"].assign(**{"Installation Type": None})
    masks = {"B": np.ones(len(pv), dtype=bool)}
    off = official([
        ("B", "B", 2020, "2020-12-31", None, None, 25, "Energy-Charts", "includes rooftop PV"),
        ("B", "B", 2021, "2022-01-01", None, None, 30, "Energy-Charts", "includes rooftop PV"),
    ])
    days = []

    def dist(day):
        days.append(day)
        return {2020: 14.0, 2021: 19.0}[day.year]

    c = wf.compare_to_official(pv, off, masks, years=[2020, 2021], scale={"B": 2.5}, kind="pv",
                               distributed_on={"B": dist})
    r = c.set_index("Year")
    assert r.loc[2020, "Fleet incl. distributed (MW)"] == 24.0          # 10 utility + 14, not 10 x 2.5
    assert r.loc[2021, "Compared fleet (MW)"] == 29.0                   # 1 January read as 31 December
    assert pd.Timestamp("2021-12-31") in days


def test_empty_comparison_has_columns():
    off = official([("C", "C", 2020, "2020-12-31", None, None, 10, "ENTSO-E NGC", None)])
    c = wf.compare_to_official(FLEET, off, MASKS)
    assert c.empty and list(c.columns) == wf.COMPARISON_COLUMNS


def _comparison(rows):
    cols = ["Country", "Area", "Year", "As of", "Source", "Component", "Official (MW)", "Ratio", "Used"]
    return pd.DataFrame(rows, columns=cols)


def test_ratio_drift_source_choice_threshold_and_order():
    rows = []
    for y, r in ((2010, 0.5), (2015, 0.8), (2025, 1.0)):
        rows.append(("A", "A", y, f"{y}-12-31", "ENTSO-E NGC", "total", 1000.0, r, True))
    rows.append(("A", "A", 2025, "2025-12-31", "National stats", "total", 1000.0, 0.2, True))  # one year only
    rows.append(("A", "A", 2012, "2012-12-31", "ENTSO-E NGC", "total", 1000.0, 9.0, False))  # not used
    for y, r in ((2010, 0.0), (2012, 1.5), (2025, 0.9)):
        rows.append(("B", "B", y, f"{y}-12-31", "Energy-Charts", "total", 50.0 if y < 2012 else 300.0, r, True))
    rows.append(("D", "D", 2025, "2025-12-31", "Energy-Charts", "total", 1000.0, 1.0, True))   # one year: dropped
    d = wf.ratio_drift(_comparison(rows), 2010, 2025)
    assert list(d["Area"]) == ["B", "A"]  # |-0.6| > |+0.5|
    a = d.set_index("Area").loc["A"]
    assert a["Source"] == "ENTSO-E NGC" and a["Years"] == 3 and a["Max ratio"] == 1.0
    b = d.set_index("Area").loc["B"]
    assert b["First year"] == 2012 and b["Change"] == pytest.approx(-0.6)  # 2010 below 200 MW
    assert wf.ratio_drift(_comparison(rows), areas={"A"})["Area"].tolist() == ["A"]
    assert len(wf.ratio_drift(_comparison(rows), min_official_mw=0)) == 2


def test_read_official_checks_key(tmp_path):
    header = ",".join(wf.OFFICIAL_COLUMNS)
    row = "Austria,AT,2025,2025-12-31,4000,,4000,Energy-Charts,u,2026-12-05,CC BY 4.0,"
    p = tmp_path / "o.csv"
    p.write_text(f"{header}\n{row}\n", encoding="utf-8")
    t = wf.read_official(p)
    assert t["As of"].iloc[0] == pd.Timestamp("2025-12-31") and t["Note"].iloc[0] == ""
    p.write_text(f"{header}\n{row}\n{row}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicated"):
        wf.read_official(p)


def test_manifest_and_snapshot_dir(tmp_path):
    d = fetch_util.snapshot_dir("XX", "src", "2026-12-05", root=tmp_path)
    assert d == tmp_path / "XX" / "src" / "2026-12-05" and d.is_dir()
    f = d / "a.txt"
    f.write_text("hello", encoding="utf-8")
    fetch_util.record(d, {"file": "a.txt", "sha256": fetch_util.sha256_of(f)})
    fetch_util.record(d, {"file": "0.txt", "sha256": "x"})
    fetch_util.record(d, {"file": "a.txt", "sha256": "y"})
    assert [e["file"] for e in fetch_util.read_manifest(d)] == ["0.txt", "a.txt"]
    assert fetch_util.manifest_entry(d, "a.txt")["sha256"] == "y"


def test_read_xlsx(tmp_path):
    import zipfile
    p = tmp_path / "t.xlsx"
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" ' \
         'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns}><sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", f'<sst {ns}><si><t>Wind</t></si></sst>')
        z.writestr("xl/worksheets/sheet1.xml",
                   f'<worksheet {ns}><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1"><v>12.5</v></c></row>'
                   f'<row r="3"><c r="B3" t="inlineStr"><is><t>x</t></is></c></row></sheetData></worksheet>')
    assert fetch_util.xlsx_sheet_names(p) == ["S"]
    assert fetch_util.read_xlsx(p, "S") == [["Wind", None, 12.5], [], [None, "x"]]


# ------------------------------------------------------------------ one ranking (step 7b)

def _ranked_case():
    """Country C (code CC): Energy-Charts a year ahead of Eurostat; national values in 2025 only."""
    rows = []
    for y, ec, es in ((2019, 300, 200), (2020, 400, 300), (2021, 400, 400)):
        rows.append(("C", "CC", y, f"{y}-12-31", ec, None, None, "Energy-Charts", None))
        rows.append(("C", "CC", y, f"{y}-12-31", es, None, None, wf.SOURCE_EUROSTAT, None))
    rows.append(("C", "CC", 2025, "2025-12-31", 500, None, None, "Energy-Charts", None))
    rows.append(("C", "CC", 2025, "2025-12-31", 520, None, None, "National office", None))
    rows.append(("C", "CC", 2025, "2025-12-31", 510, None, None, "Another national figure", None))
    off = official(rows)
    off["URL"] = off["Retrieved"] = off["Licence"] = "x"
    return off


def _one_farm(mw: float) -> pd.DataFrame:
    return pd.DataFrame({"Country/Area": ["C"], "GEM phase ID": ["c1"], "Installation Type": ["Onshore"],
                         "Capacity (MW)": [mw], "Status": ["operating"], "Start year": [2000], "Retired year": [None]})


def test_qa_and_targets_use_one_ranking():
    """The scaling target and the QA's preferred value are the same source in every year, so a fleet at
    the target shows 1.00; the other sources stay in the comparison."""
    import wind_regional_scaling as wrs
    import fleet_totals_qa as ftq

    off = _ranked_case()
    sources = ["National office", wf.SOURCE_EUROSTAT, "Energy-Charts"]
    target = wrs.series(off, "CC", sources, 2015, 2025).set_index("Year")
    assert target["Source"].to_dict() == {2019: wf.SOURCE_EUROSTAT, 2020: wf.SOURCE_EUROSTAT,
                                          2021: wf.SOURCE_EUROSTAT, 2025: "National office"}
    pref = ftq.wind_preference({"C": "CC"}, {"C": {"sources": sources}}, {})
    assert pref == {"CC": sources}
    for year, mw in target["MW"].items():
        comp = wf.compare_to_official(_one_farm(mw), off[off["Year"] == year], {"CC": np.ones(1, dtype=bool)},
                                      years=[year], preference=pref)
        p = wf.preferred_table(comp).iloc[0]
        assert p["Source"] == target.at[year, "Source"] and p["Ratio"] == pytest.approx(1.0)
        assert len(comp) > 1                                   # the other sources are still compared
        other = wf.preferred_with_others(comp).iloc[0]
        assert "Energy-Charts" in other[wf.OTHER_SOURCES_COL] and "Ratio Energy-Charts" in other.index


def test_default_ranking_prefers_eurostat_for_wind_and_energy_charts_for_pv():
    off = _ranked_case()
    mask = {"CC": np.ones(1, dtype=bool)}
    wind = wf.preferred_table(wf.compare_to_official(_one_farm(300.0), off, mask, years=[2020, 2025])).set_index("Year")
    assert wind.at[2020, "Source"] == wf.SOURCE_EUROSTAT and wind.at[2020, "Ratio"] == pytest.approx(1.0)
    assert wind.at[2025, "Source"] in ("National office", "Another national figure")   # national first
    pv = wf.preferred_table(wf.compare_to_official(_one_farm(300.0), off, mask, years=[2020], kind="pv"))
    assert pv.iloc[0]["Source"] == "Energy-Charts"
    # an unlisted source ranks after every listed one; a listed one by its position
    assert wf.preference_rank("Energy-Charts", ["National office"]) > wf.preference_rank("National office", ["National office"])
    assert wf.preference_rank("X national", ["A", "B"]) > wf.preference_rank("B", ["A", "B"])
    assert wf.preferred_source(["Energy-Charts", wf.SOURCE_EUROSTAT]) == wf.SOURCE_EUROSTAT


def test_pv_series_and_qa_share_the_ranking():
    import pv_distributed as pvd
    import fleet_totals_qa as ftq

    off = _ranked_case()
    off["Total (MW)"] = off["Onshore (MW)"]
    off["Onshore (MW)"] = np.nan
    pref = ftq.pv_preference({"C": "CC"}, {"C": {"sources": [wf.SOURCE_EUROSTAT, "Energy-Charts"]}},
                             {"C": pvd.RESIDUAL})
    ye = pvd.official_year_ends(off, "CC", pref["CC"]).set_index("Year")
    assert ye.at[2020, "Source"] == wf.SOURCE_EUROSTAT and ye.at[2025, "Source"] == "Energy-Charts"
    fleet = _one_farm(300.0).drop(columns="Installation Type")
    comp = wf.compare_to_official(fleet, off, {"CC": np.ones(1, dtype=bool)}, years=[2019, 2020, 2021, 2025],
                                  kind="pv", preference=pref)
    got = wf.preferred_table(comp).set_index("Year")["Source"].to_dict()
    assert got == ye["Source"].to_dict()
