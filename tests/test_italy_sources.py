"""Step 6: Italy's official rows (Terna's yearbook tables, Eurostat), the PV notes of the series
without rooftop PV, and the national utility-PV targets, on synthetic data."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_it_registers as fir
import fetch_official_capacity as foc
import fleet_sources
import pv_regional_scaling as prs
import regions
import wind_fleet

TERNA_NAMES = ["Piemonte", "Valle d'Aosta", "Lombardia", "Trentino Alto Adige", "Veneto", "Friuli Venezia Giulia",
               "Liguria", "Emilia Romagna", "Italia Settentrionale", "Toscana", "Umbria", "Marche", "Lazio",
               "Italia Centrale", "Abruzzi", "Molise", "Campania", "Puglia", "Basilicata", "Calabria", "Sicilia",
               "Sardegna", "Italia Meridionale e Insulare", "ITALIA"]


def _num(v: float) -> str:
    s = f"{v:,.1f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def terna_pages(named_pv: bool = True) -> list[str]:
    wind = {n: 10.0 * (i + 1) for i, n in enumerate(TERNA_NAMES) if not n.startswith(("Italia ", "ITALIA"))}
    wind["Lombardia"] = None            # '..': not published
    wind["Friuli Venezia Giulia"] = 0.0  # '-': no plants
    pv = {n: 100.0 * (i + 1) for i, n in enumerate(TERNA_NAMES) if not n.startswith(("Italia ", "ITALIA"))}
    tw = sum(v for v in wind.values() if v) + 5.0          # 5 MW in the unpublished region
    tp = sum(pv.values())
    page1 = ["Potenza efficiente lorda degli impianti da fonti rinnovabili", "in Italia al 31 dicembre 2025",
             "Secondo regione e fonte", "Tabella 22", "    Idrica      Eolica", "    n.  MW   n.  MW"]
    page2 = ["      FOTOVOLTAICA   GEOTERMICA   BIOENERGIE(*)   TOTALE", "   N.   MW  N.  MW  N.  MW  N.  MW"]
    for n in TERNA_NAMES:
        if n == "ITALIA":
            w, p = tw, tp
        elif n.startswith("Italia "):
            w, p = 1.0, 1.0
        else:
            w, p = wind[n], pv[n]
        wt = ".." if w is None else ("-" if w == 0 else _num(w))
        wn = "-" if w == 0 else "3"
        page1.append(f"      {n:<36s}  12   1.234,5      {wn:>5s}   {wt:>9s}")
        row = f"1.234   {_num(p)}     -     -    12   3,4   1.250   {_num(p + 3.4)}"
        page2.append(f"      {n:<36s}  {row}" if named_pv else f"                        {row}")
    nat = ["Tabella 21", "            n.   kW   n.   kW   %", "            2024        2025   2025/2024",
           f"   Eolica       6.081   {int(tw * 900):,}   6.126   {int(tw * 1000):,}   4,1%".replace(",", "."),
           f"   Fotovoltaica (2)   1.875.870   {int(tp * 800):,}   2.090.496   {int(tp * 1000):,}   18,1%".replace(",", ".")]
    return ["cover", "\n".join(nat), "\n".join(page1), "\n".join(page2)]


@pytest.mark.parametrize("named_pv", [True, False])
def test_terna_regional_table_parses(named_pv):
    year, page, rows = fir.regional_table(terna_pages(named_pv))
    assert (year, page) == (2025, 3)
    t = pd.DataFrame(rows)
    wind = t[t["kind"] == "wind"].set_index("name")
    pv = t[t["kind"] == "pv"].set_index("name")
    assert len(wind) == len(pv) == len(TERNA_NAMES)
    assert fir.number(wind.loc["Puglia", "mw_token"]) == pytest.approx(10.0 * (TERNA_NAMES.index("Puglia") + 1))
    assert wind.loc["Lombardia", "mw_token"] == ".." and fir.number("..") is None
    assert fir.number(wind.loc["Friuli Venezia Giulia", "mw_token"]) == 0.0
    assert fir.number(pv.loc["Sardegna", "mw_token"]) == pytest.approx(100.0 * (TERNA_NAMES.index("Sardegna") + 1))
    assert fir.number("1.234,5") == 1234.5


def test_terna_national_table_and_region_codes():
    nat = fir.national_table(terna_pages())
    kinds = {k: (a, b) for k, a, b, _ in nat}
    assert set(kinds) == {"wind", "pv"}
    assert kinds["wind"][1] == pytest.approx(kinds["wind"][0] / 0.9)
    assert fir._area("ITALIA") == "IT" and fir._area("Abruzzi") == "IT-65" and fir._area("Valle d'Aosta") == "IT-23"
    assert fir._area("Trentino Alto Adige") == "IT-32" and fir._area("Emilia Romagna") == "IT-45"
    assert fir._area("Italia Centrale") is None


def derived(tmp_path: Path) -> Path:
    d = tmp_path / "IT" / "terna" / "2026-12-06" / "derived"
    d.mkdir(parents=True)
    rows = [
        # year, area, region, kind, plants, mw, status, table, page, file, edition
        (2025, "IT", "ITALIA", "wind", None, 11111.1, "value", "Tabella 21 (kW)", 32, "terna_impianti_2025.pdf", "2024-2025"),
        (2024, "IT", "ITALIA", "wind", None, 10101.1, "value", "Tabella 21 (kW)", 32, "terna_impianti_2025.pdf", "2024-2025"),
        (2024, "IT", "ITALIA", "wind", None, 10101.1, "value", "Tabella 21 (kW)", 32, "terna_impianti_2024.pdf", "2023-2024"),
        (2025, "IT-75", "Puglia", "wind", 321, 2222.2, "value", "Tabella 22", 34, "terna_impianti_2025.pdf", "2024-2025"),
        (2025, "IT-36", "Friuli Venezia Giulia", "wind", 4, None, "not published (few plants)", "Tabella 22", 34,
         "terna_impianti_2025.pdf", "2024-2025"),
        (2025, "IT", "ITALIA", "pv", None, 33333.3, "value", "Tabella 21 (kW)", 32, "terna_impianti_2025.pdf", "2024-2025"),
        (2014, "IT", "ITALIA", "pv", None, 14444.4, "value", "Tabella 21 (kW)", 31, "terna_impianti_2014.pdf", "2013-2014"),
        (2025, "IT-75", "Puglia", "pv", 54321, 5555.5, "value", "Tabella 22", 35, "terna_impianti_2025.pdf", "2024-2025"),
    ]
    pd.DataFrame(rows, columns=fir.CSV_COLUMNS).to_csv(d / fir.TERNA_CSV, index=False)
    return tmp_path


def test_italy_rows_national_regional_and_revised_pv(tmp_path):
    wind, pv = foc.italy_rows(derived(tmp_path), "2026-12-06")
    w = pd.DataFrame(wind).set_index(["Area", "Year"])
    p = pd.DataFrame(pv).set_index(["Area", "Year"])
    assert w.loc[("IT", 2025), "Total (MW)"] == 11111.1 and w.loc[("IT", 2025), "Source"] == "Terna"
    assert w.loc[("IT-75", 2025), "Total (MW)"] == 2222.2 and w.loc[("IT-75", 2025), "Country"] == "Italy"
    assert ("IT-36", 2025) not in w.index                     # '..' is not published: no row
    assert len(w.loc[[("IT", 2024)]]) == 1                    # one row per year (the latest edition)
    assert pd.isna(w.loc[("IT", 2025), "Onshore (MW)"])       # Terna gives no on/offshore split
    assert w.loc[("IT", 2025), "Licence"].startswith(
        "Terna, personal/non-commercial terms; used as a target, not redistributed; permission requested")
    assert wind_fleet.ROOFTOP_INCLUDED in p.loc[("IT", 2025), "Note"]
    assert "basis DC" in p.loc[("IT", 2025), "Note"]
    assert p.loc[("IT", 2014), "Note"].startswith(wind_fleet.NOT_FOR_QA)    # printed value, revised later
    assert not p.loc[("IT", 2025), "Note"].startswith(wind_fleet.NOT_FOR_QA)
    # The national value used for scaling ignores the regional rows.
    t = pd.DataFrame(pv)
    t["As of"] = pd.to_datetime(t["As of"])
    import pv_distributed as pvd

    ye = pvd.official_year_ends(t, "IT", ["Terna"])
    assert dict(zip(ye["Year"], ye["MW"])) == {2025: 33333.3}


def test_official_tables_have_italy_rows_and_parse():
    """The full tables (outside git; step 9): Terna's rows, national and per region. No Terna value
    is written here: the checks compare the table with itself and with Eurostat."""
    import official_tables

    if official_tables.full_paths() is None:
        pytest.skip("full official tables not available (official_tables)")
    w, p = official_tables.read_wind(), official_tables.read_pv()
    terna_w = w[(w["Source"] == "Terna") & (w["Country"] == "Italy")]
    assert set(terna_w["Area"]) == {"IT"} | set(regions.REGIONS["Italy"])
    nat = terna_w[terna_w["Area"] == "IT"].set_index("Year")["Total (MW)"]
    es = w[(w["Area"] == "IT") & (w["Source"] == foc.EUROSTAT_SOURCE)]
    es_tot = es.set_index("Year")["Total (MW)"]
    # Terna's gross national wind is a little above Eurostat's net value, and grows into 2025
    assert 1.0 <= nat[2024] / es_tot[2024] < 1.05 and nat[2025] > nat[2024]
    terna_p = p[(p["Source"] == "Terna") & (p["Area"] == "IT")].set_index("Year")
    assert terna_p.loc[2025, "Total (MW)"] > terna_p.loc[2024, "Total (MW)"] > 0
    assert es["Year"].min() == 2000 and es["Year"].max() == 2024
    assert not foc.release_problems(w) and not foc.release_problems(p)
    # Italy's >= 1 MW PV series are no longer taken for all PV.
    ec = p[(p["Area"] == "IT") & (p["Source"] == "Energy-Charts")]
    assert len(ec) and not ec["Note"].str.contains(wind_fleet.ROOFTOP_INCLUDED, regex=False).any()


def test_italian_partial_pv_notes_never_say_rooftop_included():
    rows = [foc._row("Italy", 2025, "2025-12-31", None, None, 11870.0, foc.EC_SOURCE, "u", "r", "l",
                     f"Solar AC; {foc.ROOFTOP_ASSUMED}; end of year"),
            foc._row("Italy", 2024, "2024-01-01", None, None, 5927.0, foc.ENTSOE_SOURCE, "x.csv", "r", "l",
                     f"f.csv; {foc.ROOFTOP_ASSUMED}; when"),
            foc._row("Italy", 2016, "2016-12-31", None, None, 12345.6, foc.ENTSOE_SOURCE, "x.xlsx", "r", "l",
                     f"f.xlsx; {foc.ROOFTOP_ASSUMED}; when"),
            foc._row("Spain", 2025, "2025-12-31", None, None, 1.0, foc.EC_SOURCE, "u", "r", "l",
                     f"Solar AC; {foc.ROOFTOP_ASSUMED}")]
    out = foc._mark_italy_partial_pv(rows)
    assert foc.ITALY_PV_PARTIAL in out[0]["Note"] and wind_fleet.ROOFTOP_INCLUDED not in out[0]["Note"]
    assert foc.ITALY_PV_PARTIAL in out[1]["Note"] and wind_fleet.ROOFTOP_INCLUDED not in out[1]["Note"]
    assert wind_fleet.ROOFTOP_INCLUDED in out[2]["Note"]      # the NGC archive holds all PV
    assert wind_fleet.ROOFTOP_INCLUDED in out[3]["Note"]      # other countries unchanged


def _pv_rows(rows):
    base = {"Project Name": "p", "Phase Name": "--", "Technology Type": "PV", "Status": "operating",
            "Retired year": np.nan, "Capacity Rating": "MWac", "Country/Area": "Italy"}
    raw = pd.DataFrame([{**base, **r} for r in rows])
    raw["GEM phase ID"] = [f"G{i:03d}" for i in range(len(raw))]
    return fleet_sources.standardize(raw, fleet_sources.PV, source="GEM test")


def test_national_utility_targets_scale_italy_by_region():
    pv = _pv_rows([
        {"Capacity (MW)": 10.0, "Start year": 2012, "Latitude": 41.0, "Longitude": 16.0, "State/Province": "Puglia",
         "Other IDs (unit/phase)": np.nan},
        {"Capacity (MW)": 30.0, "Start year": 2012, "Latitude": 37.5, "Longitude": 14.0, "State/Province": "Sicilia",
         "Other IDs (unit/phase)": np.nan},
        {"Capacity (MW)": 40.0, "Start year": 2013, "Latitude": 40.0, "Longitude": 17.0, "State/Province": "Puglia",
         "Other IDs (unit/phase)": "TZ: 77"},
    ])
    targets = pd.DataFrame({"Country": "Italy", "Region": "Italy", "Date": pd.to_datetime(["2014-12-31", "2025-12-31"]),
                            "MW": [200.0, 400.0], "Rating": "MWac", "Source": "test"})
    out = prs.apply(pv, targets, lambda c: ("operating",), verbose=False)
    sc = prs.get_scaling(out)
    rec = sc.countries.set_index("Country").loc["Italy"]
    assert rec["Case"] == prs.REGIONAL and rec["Target regions"] == prs.SHARED_BY_REGION
    assert set(out[prs.REGION_COL].dropna()) == {"IT-75", "IT-82"}
    rows = out[~out["GEM phase ID"].astype(str).str.startswith(prs.CARRIER_PREFIX)]
    cap = prs.capacity(rows)
    for y, target in ((2014, 200.0), (2025, 400.0)):
        m = prs.multiplier(rows, y, 12, sc)
        on = wind_fleet.in_operation(rows, y, 12)
        assert float((cap * m)[on].sum()) == pytest.approx(target)
    assert prs.assign_regions(pv.iloc[:2], "Italy", prs.REGIONAL).tolist() == ["IT-75", "IT-82"]


def test_national_targets_shared_by_the_2025_fleet_including_undated_rows():
    """Undated rows (2025 fleet only) set their region's share; with no dated row in the region the
    share goes to a carrier at the regional capital, so the dated rows elsewhere are not inflated."""
    pv = _pv_rows([
        {"Capacity (MW)": 10.0, "Start year": 2012, "Latitude": 41.0, "Longitude": 16.0, "State/Province": "Puglia",
         "Other IDs (unit/phase)": np.nan},
        {"Capacity (MW)": 30.0, "Start year": 2012, "Latitude": 37.5, "Longitude": 14.0, "State/Province": "Sicilia",
         "Other IDs (unit/phase)": np.nan},
        {"Capacity (MW)": 40.0, "Start year": np.nan, "Latitude": 45.5, "Longitude": 9.2, "State/Province": "Lombardia",
         "Other IDs (unit/phase)": np.nan},
        {"Capacity (MW)": 5.0, "Start year": 2013, "Latitude": 45.0, "Longitude": 9.0, "State/Province": "Lombardia",
         "Other IDs (unit/phase)": "TZ: 1"},
    ])
    targets = pd.DataFrame({"Country": "Italy", "Region": "Italy", "Date": pd.to_datetime(["2014-12-31", "2025-12-31"]),
                            "MW": [200.0, 400.0], "Rating": "MWac", "Source": "test"})
    split = prs.split_national(pv[~prs.is_tz(pv)], "Italy", targets, ("operating",))
    by = split[split["Date"] == "2025-12-31"].set_index("Region")["MW"]
    assert by.to_dict() == pytest.approx({"IT-75": 50.0, "IT-82": 150.0, "IT-25": 200.0})
    out = prs.apply(pv, targets, lambda c: ("operating",), verbose=False)
    sc = prs.get_scaling(out)
    cap = prs.capacity(out)
    # 2013: before the first target, the national level follows the dated rows (held back).
    for y, target in ((2013, 200.0), (2014, 200.0), (2025, 400.0)):
        m = prs.multiplier(out, y, 12, sc)
        on = wind_fleet.in_operation(out, y, 12)
        assert float((cap * m)[on].sum()) == pytest.approx(target)
        reg = out[prs.REGION_COL].to_numpy()
        assert float((cap * m)[on & (reg == "IT-75")].sum()) == pytest.approx(target / 8)
        lomb = out[on & (reg == "IT-25")]
        assert len(lomb) == 1 and lomb["GEM phase ID"].iloc[0].startswith(prs.CARRIER_PREFIX)
        assert (float(lomb["Latitude"].iloc[0]), float(lomb["Longitude"].iloc[0])) == regions.CAPITALS["IT-25"]
    in25 = wind_fleet.in_pv_fleet_2025(out, ("operating",))
    m25 = prs.multiplier_2025(out, sc)
    assert float((cap * m25)[in25].sum()) == pytest.approx(400.0)   # no double count at the carrier
