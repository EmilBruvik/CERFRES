"""Spain: Electra's wind rule, name normalisation and the GEM matching (fleet_es.py)."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import fleet_es as fe


@pytest.mark.parametrize("name, registro, wind, rule", [
    ("P.E. SIERRA DE LA OLIVA", "112/BU/RE/b.2.1/436", True, fe.RULE_BOTH),
    ("MONTE ALTO", "112/BU/RE/b.2.1/436", True, fe.RULE_REGISTRY),
    ("PARQUE EOLICO LOS LLANOS", None, True, fe.RULE_NAME),
    ("P.E. SIERRA HUERTA", None, True, fe.RULE_NAME),                         # HUERTA is not HUERTO
    ("AEROGENERADOR ANEXO A C.H. SALTO", None, True, fe.RULE_NAME),           # starts as a wind name
    ("EOLICA DEL NORTE (MINICENTRALES HIDRAULICAS)", None, True, fe.RULE_NAME),  # parentheses ignored
    ("PLANTA FOTOVOLTAICA EL ROBLEDO EOLICA SL", None, False, fe.RULE_CONFLICT),
    ("HUERTO SOLAR LA VEGA", "1/CR/RE/b.1.1/2", False, fe.RULE_OTHER),
    ("PARQUE EOLICO X", "1/CR/RE/b.1.1/2", False, fe.RULE_CONFLICT),          # wind name, PV category
    ("MINICENTRAL EL MOLINO", None, False, fe.RULE_OTHER),
    ("DOMIKO", None, False, fe.RULE_NONE),
])
def test_electra_wind_rule(name, registro, wind, rule):
    assert fe.electra_wind_rule(name, registro) == (wind, rule)


def test_registry_key_and_category():
    assert fe.registry_key("042/BU/RE/b.2.1./413") == "42/BU/RE/B.2.1/413"
    assert fe.registry_key(" 42 / bu/RE/b.2.1/413") == "42/BU/RE/B.2.1/413"
    assert fe.registry_key("S/N") == fe.registry_key(None) == ""
    assert fe.registry_category("112/BU/RE/b.2.1/436") == "B21"
    assert fe.registry_category("RE-b 2-123") == "B2"
    assert fe.registry_category("sin categoría") is None


@pytest.mark.parametrize("name, base, phase", [
    ("P.E. LAS MAJAS VII A", "LAS MAJAS", "7A"),
    ("PARQUE EOLICO MONLORA I DE 49,5 MW DE EOLICA SL EN ZUERA", "MONLORA", "1"),
    ("P.E.LA LORA II", "LA LORA", "2"),
    ("P.E. EL PORTILLO 2ª FASE", "EL PORTILLO", "2"),
    ("PARQUE EOLICO DE MONTARGULL AMPLIACION", "MONTARGULL", "A"),
    ("Parque Eólico Sierra de la Oliva (fusión)", "SIERRA DE LA OLIVA", None),
    ("PE SAN LORENZO D", "SAN LORENZO D", None),
])
def test_normalize_name(name, base, phase):
    assert fe.normalize_name(name) == (base, phase)


def test_name_similarity_and_gem_phase():
    assert fe.name_similarity("LA ROCHA", "LA ROCHA") == 1.0
    assert fe.name_similarity("ROCHA", "LA ROCHA") == pytest.approx(0.97)
    assert fe.name_similarity("SIERRA DE LA OLIVA", "SIERRA OLIVA NORTE") >= 0.88
    assert fe.name_similarity("PENA", "PENA ALTA") < 0.88     # a short single word is not specific
    assert fe.gem_phase("--") is None and fe.gem_phase("2") == "2" and fe.gem_phase("II") == "2"
    assert fe.gem_phase("RP1") == "RP" and fe.gem_phase("Ampliación") == "A"
    assert fe.community("Castile and León", None) == "Castilla y León"
    assert fe.community(None, "Burgos") == "Castilla y León" and fe.community("Atlantis", None) is None


def _electra(rows):
    """rows: (name, kW, start dd/mm/yyyy or None, end or None, phase no, registry, community)."""
    header = fe.ELECTRA_COLUMNS
    data = [header]
    for name, kw, start, end, no, reg, comm in rows:
        r = dict.fromkeys(header)
        r.update({"INSTALACION": name, "POTENCIANETA": kw, "POTENCIABRUTA": kw,
                  "FECHAPUESTASERVICIO": f"{start} 0:00:00" if start else None,
                  "FECHABAJA": f"{end} 0:00:00" if end else None, "NumeroFase": no, "NumeroRegistro": reg,
                  "Autonomia": comm})
        data.append([r[c] for c in header])
    return fe.parse_electra(data)


def test_parse_electra_and_in_service():
    e = _electra([("P.E. A I", "24.000,000", "01/03/2005", None, 1, "1/BU/RE/b.2.1/1", "CASTILLA Y LEON"),
                  ("P.E. A II", "12.000,000", "01/03/2007", "25/08/2025", 2, "1/BU/RE/b.2.1/2", "CASTILLA Y LEON")])
    assert e["mw"].tolist() == [24.0, 12.0] and e["community"].tolist() == ["Castilla y León"] * 2
    assert e["name_base"].tolist() == ["A", "A"] and e["name_phase"].tolist() == ["1", "2"]
    assert e["is_wind"].all() and e["start"].iloc[0] == pd.Timestamp("2005-03-01")
    assert fe.in_service_on(e, "2025-08-24").tolist() == [True, True]
    assert fe.in_service_on(e, "2025-08-25").tolist() == [True, False]
    assert fe.is_cancelled_name("P.E LA LUNA (CANCELADO 20/10/04)") and not fe.is_cancelled_name("P.E. LUNA")


def test_match_gem_phases_and_communities():
    e = _electra([
        ("P.E. LOS LLANOS I", "30.000,000", "01/06/2004", None, 1, "1/AB/RE/b.2.1/10", "CASTILLA-LA MANCHA"),
        ("P.E. LOS LLANOS II", "20.000,000", "01/06/2006", None, 2, "1/AB/RE/b.2.1/11", "CASTILLA-LA MANCHA"),
        ("P.E. LOS LLANOS", "49.500,000", "01/01/2010", None, 1, "1/HU/RE/b.2.1/12", "ARAGON"),  # other community
        ("P.E. LA LUNA (CANCELADO 2004)", "50.000,000", None, None, 1, None, "CASTILLA-LA MANCHA"),
        ("P.E. LA LUNA", "50.000,000", "15/05/2003", None, 1, None, "CASTILLA-LA MANCHA"),
        ("P.E. VIEJO", "10.000,000", "01/01/1999", "25/08/2025", 1, None, "GALICIA"),
    ])
    gem = pd.DataFrame({
        "Project Name": ["Los Llanos wind farm", "Los Llanos wind farm", "Los Llanos wind farm", "La Luna wind farm",
                         "Viejo wind farm", "Nowhere wind farm"],
        "Phase Name": ["1", "2", "--", "--", "--", "--"],
        "Capacity (MW)": [30.0, 20.0, 50.0, 50.0, 10.0, 40.0],
        "State/Province": ["Castilla-La Mancha", "Castilla-La Mancha", "Aragon", "Castilla-La Mancha", "Galicia",
                           "Galicia"],
        "Major area (prefecture, district)": None,
        "GEM phase ID": [f"G{k}" for k in range(6)],
    })
    m = fe.match_gem(gem, e).set_index("GEM phase ID")
    assert m.loc["G0", "match"] == fe.CONFIDENT and m.loc["G0", "start"] == pd.Timestamp("2004-06-01")
    assert m.loc["G1", "match"] == fe.CONFIDENT and m.loc["G1", "start"] == pd.Timestamp("2006-06-01")
    assert m.loc["G2", "match"] == fe.CONFIDENT and m.loc["G2", "community"] == "Aragón"
    assert m.loc["G2", "start"] == pd.Timestamp("2010-01-01")
    # The cancelled registration is not added to the farm.
    assert m.loc["G3", "match"] == fe.CONFIDENT and m.loc["G3", "electra_mw"] == pytest.approx(50.0)
    assert m.loc["G4", "end"] == pd.Timestamp("2025-08-25")
    assert m.loc["G5", "match"] == fe.UNMATCHED


def _gem_one(name, phase, mw, comm="Castilla-La Mancha"):
    return pd.DataFrame({"Project Name": [name], "Phase Name": [phase], "Capacity (MW)": [mw],
                         "State/Province": [comm], "Major area (prefecture, district)": [None], "GEM phase ID": ["G0"]})


def test_match_gem_prefers_the_subset_closest_to_gem():
    """Step 8: INIESTA, 5 MW (2020) and 50 MW (2024) under two registry numbers, against GEM's 50 MW:
    the one registry number of exactly 50 MW beats 'all phases', so the start is 2024."""
    e = _electra([("INIESTA", "5.000,000", "27/03/2020", None, 1, "CU-b.2.1-5328", "CASTILLA-LA MANCHA"),
                  ("INIESTA", "50.000,000", "10/07/2024", None, 1, "CU-b.2.1-5378", "CASTILLA-LA MANCHA")])
    m = fe.match_gem(_gem_one("Iniesta wind farm", "--", 50.0), e).set_index("GEM phase ID")
    assert m.loc["G0", "electra_mw"] == pytest.approx(50.0)
    assert m.loc["G0", "start"] == pd.Timestamp("2024-07-10")


def test_match_gem_takes_the_start_of_the_main_plant():
    """LA CERRADILLA: 4 MW on 2007-12-13 and 45.5 MW on 2008-03-06 (two registry numbers) against
    GEM's 49.5 MW: both are matched, the start is the larger plant's."""
    e = _electra([("P.E. LA CERRADILLA", "4.000,000", "13/12/2007", None, 1, "0042/04/AL", "ANDALUCIA"),
                  ("P.E. LA CERRADILLA", "45.500,000", "06/03/2008", None, 2, "RGRE/042/04/AL", "ANDALUCIA")])
    m = fe.match_gem(_gem_one("La Cerradilla wind farm", "--", 49.5, "Andalucía"), e).set_index("GEM phase ID")
    assert m.loc["G0", "electra_mw"] == pytest.approx(49.5)
    assert m.loc["G0", "start"] == pd.Timestamp("2008-03-06")
    live = pd.DataFrame({"registry": ["A", "B", "B", None], "name": ["x", "y", "y", "z"],
                         "mw": [10.0, 6.0, 6.0, 12.0], "start": pd.to_datetime(["2001-01-01", "2003-01-01",
                                                                                 "2002-01-01", None])})
    assert fe.main_plant_start(live) == pd.Timestamp("2002-01-01")    # B: 12 MW, dated; z undated
    assert fe.main_plant_start(live.iloc[:1].assign(mw=[0.0])) == pd.Timestamp("2001-01-01")
    assert pd.isna(fe.main_plant_start(live.iloc[3:]))


def test_closest_subset_keeps_a_phase_matched_by_name():
    """A subset chosen by the GEM phase (by name or NumeroFase) beats a closer generic subset."""
    e = _electra([("P.E. MONTES DE CIERZO II", "30.800,000", "01/06/2000", None, 2, "R1", "NAVARRA"),
                  ("P.E. MONTES DE CIERZO I", "30.000,000", "01/06/1999", None, 1, "R2", "NAVARRA"),
                  ("P.E. MONTES DE CIERZO", "31.180,000", "01/06/2026", None, 1, "R3", "NAVARRA")])
    e = fe._installations(e)
    pick = fe._closest_subset(e, "2", 31.0)
    assert pick is not None and pick[1]["mw"].tolist() == [30.8]
    pick = fe._closest_subset(e, None, 31.0)                          # no phase: the closest wins
    assert pick is not None and pick[2] == pytest.approx(31.18)


def test_parse_electra_numeric_cells_and_serial_dates():
    """Step 8: a kW cell stored as a number is not read as text with '.' thousands; a date stored as
    an Excel serial day number or as a datetime is read."""
    assert fe._kw(pd.Series([1234.5, "1.234,500", 50000, None, "x"], dtype=object)).tolist()[:3] == [
        1234.5, 1234.5, 50000.0]
    d = fe._date(pd.Series([45483.0, "10/07/2024 0:00:00", pd.Timestamp("2024-07-10"), None, 0.0], dtype=object))
    assert d.iloc[0] == pd.Timestamp("2024-07-10") and d.iloc[1] == pd.Timestamp("2024-07-10")
    assert d.iloc[2] == pd.Timestamp("2024-07-10") and d.iloc[3:].isna().all()
    e = _electra([("P.E. A", 24000.0, None, None, 1, "1/BU/RE/b.2.1/1", "CASTILLA Y LEON")])
    assert e["mw"].tolist() == [24.0]


# ------------------------------------------------------------------------------------ regional registers (step 7b)

def _gem_rows(rows):
    cols = ["GEM phase ID", "Project Name", "Phase Name", "Capacity (MW)", "Status", "Start year", "State/Province",
            "Major area (prefecture, district)", "Latitude", "Longitude"]
    df = pd.DataFrame([dict(zip(cols, r)) for r in rows], columns=cols)
    return df.set_index("GEM phase ID", drop=False)


def _register(rows):
    out = []
    for rid, name, mw, start, lat, lon, prec in rows:
        base, phase = fe.normalize_name(name)
        out.append({"reg_id": rid, "name": name, "name_base": base, "name_phase": phase, "community": "Navarra",
                    "province": "NAVARRA", "municipality": None, "mw": mw, "turbines": 10.0,
                    "start": pd.Timestamp(start), "start_precision": prec, "latitude": lat, "longitude": lon,
                    "located": "turbines", "registry": None, "model": None,
                    "repowering": bool(fe.REPOWER_RE.search(fe.ascii_upper(name))), "note": None})
    return pd.DataFrame(out, columns=fe.REGISTER_COLUMNS)


def _register_case():
    gem = _gem_rows([
        ("GA", "Alto wind farm", "--", 30.0, "operating", 2005.0, "Navarra", None, 42.00, -2.00),
        ("GB1", "Bajo wind farm", "1", 20.0, "operating", 2003.0, "Navarra", None, 42.30, -1.80),
        ("GB2", "Bajo wind farm", "2", 20.0, "operating", np.nan, "Navarra", None, 42.31, -1.80),
        ("GC", "Cerro wind farm", "--", 22.0, "operating", np.nan, "Navarra", None, 42.50, -1.50),
        ("GD", "Distinto wind farm", "--", 15.0, "operating", 2010.0, "Navarra", None, 42.70, -1.20),
        ("GE", "Exacto wind farm", "--", 50.0, "operating", 2012.0, "Navarra", None, 39.00, -6.00),
        ("GF", "Futuro wind farm", "--", 40.0, "pre-construction", np.nan, "Navarra", None, 42.10, -1.10),
        ("GL", "Leitza/Beruete wind farm", "--", 19.0, "operating", 1996.0, "Navarra", None, 43.07, -1.86),
    ])
    reg = _register([
        ("NAV:ALTO", "ALTO", 30.2, "2004-01-01", 42.01, -2.00, "year"),
        ("NAV:BAJO", "BAJO", 40.0, "2003-01-01", 42.30, -1.81, "year"),
        ("NAV:CERRO", "CERRO", 28.4, "2001-01-01", 42.52, -1.50, "year"),
        ("NAV:OTRO", "OTRO NOMBRE", 15.2, "2010-01-01", 42.703, -1.20, "year"),
        ("NAV:EXACTO", "EXACTO", 50.0, "2012-01-01", 42.20, -2.20, "year"),
        ("NAV:FUTURO", "FUTURO", 40.0, "2024-01-01", 42.11, -1.10, "year"),
        ("NAV:NUEVO", "NUEVO", 5.0, "2008-01-01", 41.00, -1.00, "year"),
        ("NAV:ARIZ1", "ARIZ 1ª FASE (LEITZA)", 9.0, "1996-01-01", 43.066, -1.88, "year"),
        ("NAV:GEMELO", "GEMELO", 18.0, "2006-01-01", 42.40, -1.30, "year"),
    ])
    elsewhere = _gem_rows([("GX", "Gemelo wind farm", "--", 18.0, "operating", 2006.0, "Aragón", None, 41.6, -0.9)])
    return gem, reg, elsewhere


def test_match_register_passes_and_blocks():
    gem, reg, elsewhere = _register_case()
    m, r = fe.match_register(gem, reg, elsewhere=elsewhere)
    assert m.loc["GA", "match"] == fe.REG_NAME and m.loc["GA", "reg_ids"] == "NAV:ALTO"
    assert m.loc["GA", "distance_km"] == pytest.approx(1.11, abs=0.01)
    assert m.loc["GB1", "match"] == m.loc["GB2", "match"] == fe.REG_SUMMED       # 20 + 20 MW = BAJO 40 MW
    assert m.loc["GB1", "n_gem_sharing"] == 2
    assert m.loc["GC", "match"] == fe.REG_NAME_LOCATION and m.loc["GC", "reg_mw"] == pytest.approx(28.4)
    assert m.loc["GD", "match"] == fe.REG_LOCATION and m.loc["GD", "reg_ids"] == "NAV:OTRO"
    # An exact name at 400 km: GEM's point is wrong, the match is kept (and reported).
    assert m.loc["GE", "match"] == fe.REG_NAME and m.loc["GE", "distance_km"] > 300
    assert m.loc["GF", "match"] == fe.REG_NAME and m.loc["GL", "match"] == fe.REG_UNMATCHED
    st = r.set_index("reg_id")
    assert (st.loc[["NAV:NUEVO", "NAV:ARIZ1", "NAV:GEMELO"], "status"] == "register only").all()
    assert pd.isna(st.loc["NAV:NUEVO", "blocked"])
    assert "unmatched GEM row within" in st.loc["NAV:ARIZ1", "blocked"]          # Leitza/Beruete, 1.5 km
    assert "elsewhere" in st.loc["NAV:GEMELO", "blocked"]                        # GEM's row in another community
    assert st.loc["NAV:ALTO", "gem_ids"] == "GA" and st.loc["NAV:BAJO", "gem_ids"] == "GB1;GB2"


def test_register_farm_across_a_community_border_is_not_added():
    """Step 8 (Sos del Rey Católico): the Navarra register's 41.2 MW are GEM's Aragón phases of 19 and
    30 MW a few km away. Neither phase alone passes the capacity test; their sum does."""
    gem = _gem_rows([("GA", "Alto wind farm", "--", 30.0, "operating", 2005.0, "Navarra", None, 42.00, -2.00)])
    reg = _register([("NAV:SOS", "SOS DEL REY CATOLICO", 41.2, "2001-01-01", 42.50, -1.20, "year"),
                     ("NAV:FAR", "LEJANO", 41.2, "2001-01-01", 42.50, -1.60, "year"),
                     ("NAV:EXACT", "EXACTO NORTE", 12.0, "2004-01-01", 42.80, -1.30, "year")])
    elsewhere = _gem_rows([
        ("GS1", "Sos del Rey Católico wind farm", "1", 19.0, "operating", 2001.0, "Aragón", None, 42.47, -1.18),
        ("GS2", "Sos del Rey Católico wind farm", "2", 30.0, "operating", 2007.0, "Aragón", None, 42.53, -1.16),
        ("GL", "Lejano wind farm", "--", 10.0, "operating", 2001.0, "Aragón", None, 41.60, -0.90),   # 120 km
        ("GX", "Exacto Norte wind farm", "--", 40.0, "operating", 2004.0, "Aragón", None, 42.82, -1.28)])
    _, r = fe.match_register(gem, reg, elsewhere=elsewhere)
    st = r.set_index("reg_id")
    assert "across a community border" in st.loc["NAV:SOS", "blocked"]
    assert "2 rows, 49 MW" in st.loc["NAV:SOS", "blocked"]
    assert pd.isna(st.loc["NAV:FAR", "blocked"])                       # similar name, but far and unlike
    assert "across a community border" in st.loc["NAV:EXACT", "blocked"]   # exact name: capacity ignored
    # without the other communities' rows the farm would be added
    _, r0 = fe.match_register(gem, reg)
    assert pd.isna(r0.set_index("reg_id").loc["NAV:SOS", "blocked"])


def test_match_register_counts_and_ties():
    """matched / register only / GEM only add up; a tie between two farms goes to GEM's capacity."""
    gem, reg, elsewhere = _register_case()
    m, r = fe.match_register(gem, reg, elsewhere=elsewhere)
    assert int((r["status"] == "matched").sum()) + int((r["status"] == "register only").sum()) == len(reg)
    assert set(m["match"]) <= set(fe.REG_MATCHED) | {fe.REG_UNMATCHED}
    g = _gem_rows([("T1", "Torozos wind farm", "1", 42.0, "operating", 2019.0, "Navarra", None, 42.0, -1.0),
                   ("T3", "Torozos wind farm", "3", 40.0, "operating", 2019.0, "Navarra", None, 42.0, -1.0)])
    t = _register([("NAV:TA", "TOROZOS A", 41.8, "2019-11-05", 42.01, -1.0, "day"),
                   ("NAV:TC", "TOROZOS C", 39.6, "2019-11-05", 42.02, -1.0, "day")])
    mt, _ = fe.match_register(g, t)
    assert mt.loc["T1", "reg_ids"] == "NAV:TA" and mt.loc["T3", "reg_ids"] == "NAV:TC"


def test_register_corrections_and_additions():
    import es_regional_registers_qa as erq
    import wind_fleet as wf

    gem, reg, elsewhere = _register_case()
    m, r = fe.match_register(gem, reg, elsewhere=elsewhere)
    spec = dict(erq.REGISTERS["Navarra"])
    snap = Path("/x/2026-12-06")
    existing = pd.DataFrame(columns=wf.CORRECTION_COLUMNS + [wf.REPLACES_COL])
    corr, notes = erq.corrections_for(m, gem, existing, spec, snap)
    c = {(i, f): (v, rep) for i, f, v, rep in zip(corr["GEM phase ID"], corr["Field"], corr["Value"], corr[wf.REPLACES_COL])}
    assert c[("GA", "Start year")] == ("2004", "2005")                          # a different year: Replaces
    assert c[("GB2", "Start year")] == ("2003", "")                             # shared farm: fill only
    assert ("GB1", "Start year") not in c                                       # same year
    assert c[("GC", "Start year")] == ("2001", "") and c[("GC", "Capacity (MW)")] == ("28.4", "22.0")
    assert c[("GF", "Status")] == ("operating", "") and c[("GF", "Start year")] == ("2024", "")
    assert c[("GE", "Latitude")][1] == "39.0" and float(c[("GE", "Latitude")][0]) == pytest.approx(42.2)
    assert all(s.startswith(spec["label"]) for s in corr["Source"])
    assert all("Fuente de los datos: Gobierno de Navarra" in n for n in corr["Note"])
    # An Electra correction of the same field wins.
    electra = pd.DataFrame([{"GEM phase ID": "GA", "Project": "Alto", "Country": "Spain", "Field": "Start year",
                             "Value": "2005", "Source": "MITECO Electra", "Note": "", wf.REPLACES_COL: ""}])
    corr2, notes2 = erq.corrections_for(m, gem, electra, spec, snap)
    assert ("GA", "Start year") not in set(zip(corr2["GEM phase ID"], corr2["Field"]))
    assert "Electra" in notes2.set_index("GEM phase ID").loc["GA", "not corrected"]
    adds, skipped = erq.additions_for(r, "Navarra", spec, snap)
    assert adds["ID"].tolist() == ["NAV:NUEVO"] and adds["Start date"].tolist() == ["2008"]
    assert set(skipped["reg_id"]) == {"NAV:ARIZ1", "NAV:GEMELO"}
    rows = wf.addition_rows(adds)
    assert rows["Start year"].tolist() == [2008.0] and rows["Start date"].isna().all()
