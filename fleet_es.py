"""Spain: the MITECO Electra register and the Castilla y León wind files, for patching GEM's wind rows.

Spain is a **patch** country: GEM stays the farm list, and start years and end dates come from
the national register through data/wind_fleet_corrections.csv (wind_fleet.apply_corrections).
This module holds the rules; scripts/fetch_es_registers.py derives the tables and
scripts/es_registers_qa.py writes the corrections and the report.

Electra (MITECO, CC BY 4.0)
---------------------------
"Registro administrativo de instalaciones de producción de energía eléctrica", sheet "Fases": one
row per installation phase with name (INSTALACION), net and gross power in kW with a decimal comma
(POTENCIANETA, POTENCIABRUTA), commissioning date (FECHAPUESTASERVICIO), registration date
(FECHAALTAINSTALACION), decommissioning date (FECHABAJA), phase number (NumeroFase), registry number
(NumeroRegistro) and autonomous community (Autonomia). There is **no technology field**.

Wind rule (electra_wind_rule), in this order:

1. Registry category. The category of the Spanish remuneration schemes is written into many
   registry numbers ("112/BU/RE/b.2.1/436", "CU-b.2.1-0042"): b.2 (RD 2818/1998: wind) and b.2.1
   (RD 436/2004, RD 661/2007, RD 413/2014: onshore wind), also written b2, b21, b2.1; b.2.2 is
   offshore wind. Any other category (b.1.x solar, b.4/b.5 hydro, b.6-b.8 biomass, a.x
   cogeneration, ...) marks the row as not wind.
2. Name. Wind if the ASCII upper-case name contains EOLIC / EOLIQ / EOLIK (eólico, eólica,
   eòlic, eolikoa), AEROGENERADOR, or begins with the abbreviation "P.E." / "P. E." / "PE " (parque
   eólico). "PARQUE" alone is not enough (parque solar), and neither is "WIND" or "VENT"
   (company and person names).
3. Not wind: the name has a solar, hydro or thermal word (SOLAR, FOTOVOLT, FV, ISF, HSF, HUERTO,
   C.H., HIDRO, COGENERA, BIOMASA, DIESEL, ...) outside parentheses, unless the name starts as a
   wind farm's name (P.E., PARQUE EÓLICO, PARC EÒLIC, AEROGENERADOR). A row with a wind registry
   category and such a name, or a wind name and another registry category (e.g. "PARQUE EOLICO
   CRUZ DE HIERRO" with "HIB b.1.1": PV added to a wind farm), is a conflict: not wind, reported.

Rows the rule does not reach (plain farm names without a category in the registry number, which
is most of Galicia, Aragón, Andalucía, Murcia and Navarra) stay unclassified. The undated GEM
rows are matched to the rule's rows first, then (match_gem) to unclassified rows with the same
name, community and capacity: the GEM row is a wind farm, which supplies the technology.

Matching (match_gem)
--------------------
A GEM row matches an Electra "installation" (same community, same normalised base name, or a
name similarity of at least NAME_MIN) when a subset of its phase rows sums to GEM's capacity within
CAP_TOL (15 %, GEM often rounds to 50 MW) or CAP_TOL_MW: the GEM phase by name or NumeroFase, the
dated rows, or one registry number; of the subsets that pass, the one closest to GEM's capacity
(step 8). The start year is that of the matched plant (registry number) holding the most MW. Several passing installations: an exact name decides, else the
CyL province, else the row is ambiguous and left alone.

Names (normalize_name)
----------------------
ASCII upper case; parentheses removed; "P.E.", "PARQUE EOLICO", "PARC EOLIC", "WIND FARM",
"EOLICO/A", "CENTRAL EOLICA", "PLANTA EOLICA" and punctuation removed; Aragón's long names are cut
before " DE <n> MW" ("MONLORA I DE 49,5 MW DE ... EN LUNA" -> MONLORA, phase 1); a trailing phase
marker (roman I-X, an
arabic number, "FASE n", "nA FASE") is split off as the phase number; AMPLIACION / AMPL. marks an
extension ("A"). The base is what remains, with articles kept.
"""
from __future__ import annotations

import difflib
import re
import unicodedata

import numpy as np
import pandas as pd

COUNTRY = "Spain"
ELECTRA_LABEL = "MITECO Electra"
ELECTRA_ATTRIBUTION = ("Ministerio para la Transición Ecológica y el Reto Demográfico (MITECO), Registro "
                       "administrativo de instalaciones de producción de energía eléctrica, CC BY 4.0")
JCYL_ATTRIBUTION = "Junta de Castilla y León, Ente Regional de la Energía (EREN), Parques eólicos en Castilla y León"

# one row per farm of an openly licensed regional register (scripts/fetch_regional_registers.py,
# match_register): start_precision "day" or "year"; located "turbines", "park line" or "none"
REGISTER_COLUMNS = ["reg_id", "name", "name_base", "name_phase", "community", "province", "municipality", "mw",
                    "turbines", "start", "start_precision", "latitude", "longitude", "located", "registry", "model",
                    "repowering", "note"]

ELECTRA_COLUMNS = ["INSTALACION", "POTENCIANETA", "POTENCIABRUTA", "FECHAPUESTASERVICIO", "FECHAALTAINSTALACION",
                   "FECHABAJA", "FECHAALTAPROVISIONAL", "ALTAREGISTROOPENDATA", "NumeroFase", "NumeroRegistro",
                   "Autonomia"]

# ------------------------------------------------------------------------------------ text


def ascii_upper(text) -> str:
    """Accents removed, upper case, whitespace collapsed; '' for missing."""
    if text is None or (isinstance(text, float) and np.isnan(text)):
        return ""
    t = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii").upper()
    return re.sub(r"\s+", " ", t).strip()


def key(text) -> str:
    """ascii_upper without anything but letters and digits (for community and place names)."""
    return re.sub(r"[^A-Z0-9]", "", ascii_upper(text))


# ------------------------------------------------------------------------------------ wind rule

CATEGORY_RE = re.compile(r"(?<![A-Z0-9])([AB])\s?\.?\s?(\d)(?:\s?\.?\s?(\d))?(?![0-9])")
WIND_CATEGORIES = {"B2", "B21", "B22"}
WIND_NAME_RE = re.compile(r"EOLIC|EOLIQ|EOLIK|AEROGENERADOR|^P\s?\.\s?E\s?\.?(?=\s|$)|^PE\s")
# A name that starts with one of these is a wind farm's name whatever else it says
# ("AEROGENERADOR ANEXO A C.H. ...", "P.E. SIERRA HUERTA").
WIND_NAME_START_RE = re.compile(r"^(P\s?\.\s?E\s?\.?(?=\s|$)|PE\s|PARQUES?\s+EOLIC|PARC\s+EOLIC|AEROGENERADOR)")
NOT_WIND_NAME_RE = re.compile(
    r"SOLAR|FOTOVOLT|FOTOV|PHOTOV|(?<![A-Z])(FV|F\.V\.|ISF|HSF|H\.S\.F\.|CSF|PSF|IFV|PV)(?![A-Z])|HUERTO|HELIO|"
    r"TERMOSOLAR|(?<![A-Z])C\.\s?H\.?(?![A-Z])|HIDRO|HIDRAUL|MINICENTRAL|SALTO|PRESA|COGENER|BIOMASA|BIOGAS|"
    r"DIESEL|TURBINA DE GAS|CICLO COMBINADO|CTCC|VERTEDERO|DEPURADORA|EDAR|RESIDUOS|PURINES")
_PARENS_RE = re.compile(r"\(.*?\)|\(.*$")

RULE_REGISTRY = "registry category b.2/b.2.1"
RULE_NAME = "name"
RULE_BOTH = "registry category and name"
RULE_CONFLICT = "conflict"
RULE_OTHER = "other technology"
RULE_NONE = "unclassified"


def registry_key(numero_registro) -> str:
    """A registry number for comparison: ASCII upper case without spaces, leading zeros of numbers
    and trailing dots ("042/BU/RE/b.2.1./413" -> "42/BU/RE/B.2.1/413"); '' for none or 'S/N'."""
    t = re.sub(r"\s+", "", ascii_upper(numero_registro))
    if t in ("", "S/N", "SN", "-", "0", "NAN", "<NA>"):
        return ""
    t = re.sub(r"(?<![0-9.])0+(?=\d)", "", t)
    return re.sub(r"\.(?=/|$)", "", t)


def registry_category(numero_registro) -> str | None:
    """The remuneration category in a registry number, e.g. 'B21' from '112/BU/RE/b.2.1/436', or None.

    Only a/b categories are read; the first one wins."""
    t = ascii_upper(numero_registro)
    if not t:
        return None
    m = CATEGORY_RE.search(t)
    if not m:
        return None
    return m.group(1) + m.group(2) + (m.group(3) or "")


def electra_wind_rule(name, numero_registro) -> tuple[bool, str]:
    """(is_wind, rule) for one Electra row; see the module docstring."""
    n = ascii_upper(name)
    cat = registry_category(numero_registro)
    reg_wind = cat in WIND_CATEGORIES if cat else None
    name_wind = bool(WIND_NAME_RE.search(n))
    # Other-technology words count outside parentheses, and not in a name that starts as a wind
    # farm's name.
    name_other = bool(NOT_WIND_NAME_RE.search(_PARENS_RE.sub(" ", n))) and not WIND_NAME_START_RE.search(n)
    if reg_wind is True:
        if name_other and not name_wind:
            return False, RULE_CONFLICT
        return True, RULE_BOTH if name_wind else RULE_REGISTRY
    if reg_wind is False:
        if name_wind and not name_other:
            return False, RULE_CONFLICT
        return False, RULE_OTHER
    if name_wind:
        if name_other:
            return False, RULE_CONFLICT
        return True, RULE_NAME
    if name_other:
        return False, RULE_OTHER
    return False, RULE_NONE


# ------------------------------------------------------------------------------------ names

ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "X": 10}
_DROP_PATTERNS = [
    r"\(.*?\)", r"\(.*$",                                   # parentheses (also unclosed)
    # Aragón's long names: "MONLORA I DE 49,5 MW DE <company> EN <municipality>"
    r"\s+DE\s+\d[\d.,]*\s*MW\b.*$", r"\s+\d[\d.,]*\s*MW\b.*$",
    r"\bPLANTA\s+EOLICA\b",
    r"\bWIND\s*FARM\b", r"\bWIND\s*PARK\b",
    r"\bPARQUES?\s+EOLICOS?\b", r"\bPARC\s+EOLIC\b", r"\bCENTRAL\s+EOLICA\b", r"\bINSTALACION\s+EOLICA\b",
    r"^\s*P\s?\.\s?E\s?\.\s*", r"^\s*P\s?\.\s?E\s", r"^\s*P\s?\.\s?E$", r"^\s*PE\s", r"\bEOLIC[OA]S?\b", r"\bEOLIC\b",
    r"\bS\.?\s?L\.?U?\.?$", r"\bS\.?\s?A\.?U?\.?$", r"\bUNIFICAD[OA]\b", r"\bFUSION\b",
]
_FASE_RE = re.compile(r"(?:\b(\d{1,2})\s*(?:A|O|ª|º)?\s*FASE\b|\bFASE\s*(\d{1,2}|[IVX]{1,4})\b)")
_AMPL_RE = re.compile(r"\bAMPL(?:IACION|IAC|IA|\.)?\b|\bAMPLIACION\b|\bREPOT\w*|\bREPOWER\w*")
_ARTICLES = {"DE", "DEL", "LA", "EL", "LOS", "LAS", "DO", "DA", "DOS", "DAS", "O", "A", "OS", "AS", "Y", "E", "I", "D", "L"}


def normalize_name(name) -> tuple[str, str | None]:
    """(base, phase) of a farm name. phase: '1', '2', ... from a trailing roman or arabic number or
    'FASE n'; 'A' for an extension (AMPLIACION); None if none. The base keeps the remaining words."""
    t = ascii_upper(name)
    phase = None
    m = _FASE_RE.search(t)
    if m:
        p = m.group(1) or m.group(2)
        phase = str(ROMAN.get(p, p)) if p else None
        t = t[:m.start()] + " " + t[m.end():]
    for pat in _DROP_PATTERNS:
        t = re.sub(pat, " ", t)
    if _AMPL_RE.search(t):
        t = _AMPL_RE.sub(" ", t)
        phase = phase or "A"
    t = re.sub(r"[^A-Z0-9 ]", " ", t)
    words = t.split()
    # Sub-phases: "LAS MAJAS VII A" -> phase "7A"; "SAN LORENZO D" stays (no number before it).
    if phase is None and len(words) > 2 and len(words[-1]) == 1 and words[-1] in "ABCDEF":
        num = words[-2]
        if num in ROMAN or (num.isdigit() and len(num) <= 2):
            phase = str(ROMAN.get(num, num if not num.isdigit() else int(num))) + words[-1]
            words = words[:-2]
    if words and phase is None:
        last = words[-1]
        if last in ROMAN and len(words) > 1:
            phase = str(ROMAN[last])
            words = words[:-1]
        elif last.isdigit() and len(words) > 1 and len(last) <= 2:
            phase = str(int(last))
            words = words[:-1]
    # A phase letter after the number ("2A") or "B" stays in the base only if nothing else is left.
    while words and words[0] in ("DE", "DEL"):
        words = words[1:]
    return " ".join(words), phase


def name_similarity(a: str, b: str) -> float:
    """Similarity of two bases: 1 if equal; else the larger of the character ratio and the share of
    the shorter base's significant words found in the longer one."""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    ratio = difflib.SequenceMatcher(None, a, b).ratio()
    wa = [w for w in a.split() if w not in _ARTICLES]
    wb = [w for w in b.split() if w not in _ARTICLES]
    if not wa or not wb:
        return ratio
    if wa == wb:  # equal up to articles: "ROCHA" and "LA ROCHA"
        return 0.97
    short, long_ = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    share = sum(w in long_ for w in short) / len(short)
    # Word containment only counts if the shorter name is specific (2+ words or 6+ letters).
    if len(short) < 2 and len(short[0]) < 6:
        share = 0.0
    return max(ratio, 0.95 * share)


# ------------------------------------------------------------------------------------ communities

COMMUNITIES = {
    "ANDALUCIA": "Andalucía", "ARAGON": "Aragón", "ASTURIAS": "Principado de Asturias",
    "PRINCIPADODEASTURIAS": "Principado de Asturias", "BALEARES": "Baleares", "ILLESBALEARS": "Baleares",
    "ISLASBALEARES": "Baleares", "CANARIAS": "Canarias", "CANTABRIA": "Cantabria",
    "CASTILLALAMANCHA": "Castilla-La Mancha", "CASTILLAYLEON": "Castilla y León", "CASTILEANDLEON": "Castilla y León",
    "CATALUNA": "Cataluña", "CATALUNYA": "Cataluña", "CATALONIA": "Cataluña",
    "COMUNIDADVALENCIANA": "Comunidad Valenciana", "VALENCIA": "Comunidad Valenciana",
    "EXTREMADURA": "Extremadura", "GALICIA": "Galicia", "COMUNIDADDEMADRID": "Comunidad de Madrid",
    "MADRID": "Comunidad de Madrid", "REGIONDEMURCIA": "Región de Murcia", "MURCIA": "Región de Murcia",
    "NAVARRA": "Navarra", "COMUNIDADFORALDENAVARRA": "Navarra", "PAISVASCO": "País Vasco", "EUSKADI": "País Vasco",
    "BASQUECOUNTRY": "País Vasco", "LARIOJA": "La Rioja", "CEUTA": "Ceuta", "MELILLA": "Melilla",
}
PROVINCES = {
    "ALMERIA": "Andalucía", "CADIZ": "Andalucía", "CORDOBA": "Andalucía", "GRANADA": "Andalucía",
    "HUELVA": "Andalucía", "JAEN": "Andalucía", "MALAGA": "Andalucía", "SEVILLA": "Andalucía",
    "HUESCA": "Aragón", "TERUEL": "Aragón", "ZARAGOZA": "Aragón", "ASTURIAS": "Principado de Asturias",
    "BALEARES": "Baleares", "LASPALMAS": "Canarias", "SANTACRUZDETENERIFE": "Canarias", "CANTABRIA": "Cantabria",
    "ALBACETE": "Castilla-La Mancha", "CIUDADREAL": "Castilla-La Mancha", "CUENCA": "Castilla-La Mancha",
    "GUADALAJARA": "Castilla-La Mancha", "TOLEDO": "Castilla-La Mancha", "AVILA": "Castilla y León",
    "BURGOS": "Castilla y León", "LEON": "Castilla y León", "PALENCIA": "Castilla y León",
    "SALAMANCA": "Castilla y León", "SEGOVIA": "Castilla y León", "SORIA": "Castilla y León",
    "VALLADOLID": "Castilla y León", "ZAMORA": "Castilla y León", "BARCELONA": "Cataluña", "GIRONA": "Cataluña",
    "GERONA": "Cataluña", "LLEIDA": "Cataluña", "LERIDA": "Cataluña", "TARRAGONA": "Cataluña",
    "ALICANTE": "Comunidad Valenciana", "CASTELLON": "Comunidad Valenciana", "VALENCIA": "Comunidad Valenciana",
    "BADAJOZ": "Extremadura", "CACERES": "Extremadura", "ACORUNA": "Galicia", "LACORUNA": "Galicia",
    "CORUNA": "Galicia", "LUGO": "Galicia", "OURENSE": "Galicia", "ORENSE": "Galicia", "PONTEVEDRA": "Galicia",
    "MADRID": "Comunidad de Madrid", "MURCIA": "Región de Murcia", "NAVARRA": "Navarra", "ALAVA": "País Vasco",
    "ARABA": "País Vasco", "BIZKAIA": "País Vasco", "VIZCAYA": "País Vasco", "GIPUZKOA": "País Vasco",
    "GUIPUZCOA": "País Vasco", "LARIOJA": "La Rioja",
}


def community(state=None, province=None) -> str | None:
    """Electra's community name from a GEM State/Province (else a province name), or None."""
    for value, table in ((state, COMMUNITIES), (province, PROVINCES)):
        k = key(value)
        if k in table:
            return table[k]
    return None


# ------------------------------------------------------------------------------------ Electra

def _is_number(v) -> bool:
    return isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool)


def _kw(values: pd.Series) -> pd.Series:
    """'1.234,500' -> 1234.5 (kW): text with a decimal comma and '.' thousands. A cell the sheet
    stores as a number is taken as it is (step 8: its '.' is a decimal point, not a thousands
    separator, so 1234.5 must not become 12345)."""
    num = values.map(lambda v: float(v) if _is_number(v) else np.nan).astype(float)
    t = values.map(lambda v: None if _is_number(v) or v is None else str(v)).astype("string")
    t = t.str.strip().str.replace(".", "", regex=False).str.replace(",", ".", regex=False)
    return num.where(num.notna(), pd.to_numeric(t, errors="coerce").astype(float))


EXCEL_EPOCH = pd.Timestamp("1899-12-30")


def _date(values: pd.Series) -> pd.Series:
    """'dd/mm/YYYY HH:MM:SS' text; also (step 8) a cell stored as a date, or as an Excel serial
    day number (days since 1899-12-30), which the text parser would turn into NaT."""
    is_text = values.map(lambda v: isinstance(v, str)).to_numpy(dtype=bool)
    out = pd.Series(pd.NaT, index=values.index, dtype="datetime64[ns]")
    if is_text.any():
        out[is_text] = pd.to_datetime(values[is_text].astype(str).str.strip(), format="%d/%m/%Y %H:%M:%S",
                                      errors="coerce")
    for i in np.flatnonzero(~is_text):
        v = values.iloc[i]
        if _is_number(v):
            if np.isfinite(float(v)) and 1 <= float(v) < 2958466:
                out.iloc[i] = EXCEL_EPOCH + pd.to_timedelta(float(v), unit="D")
        elif v is not None and hasattr(v, "year"):
            out.iloc[i] = pd.Timestamp(v)
    return out


def parse_electra(rows: list[list]) -> pd.DataFrame:
    """The "Fases" sheet (rows of read_xlsx; first row the header) as a table: kW columns as float,
    dates as datetime64, plus row (0-based data row), name_base, name_phase, category, is_wind,
    wind_rule, community and mw (gross MW; net where gross is missing)."""
    header = [str(h).strip() if h is not None else "" for h in rows[0]]
    missing = [c for c in ELECTRA_COLUMNS if c not in header]
    if missing:
        raise ValueError(f"Electra 'Fases': missing columns {missing}")
    width = len(header)
    data = [list(r) + [None] * (width - len(r)) for r in rows[1:] if any(v is not None for v in r)]
    df = pd.DataFrame([r[:width] for r in data], columns=header)
    out = pd.DataFrame({"row": np.arange(len(df))})
    out["name"] = df["INSTALACION"].astype("string").str.strip().astype(object)
    out["kw_net"] = _kw(df["POTENCIANETA"])
    out["kw_gross"] = _kw(df["POTENCIABRUTA"])
    out["start"] = _date(df["FECHAPUESTASERVICIO"])
    out["registered"] = _date(df["FECHAALTAINSTALACION"])
    out["end"] = _date(df["FECHABAJA"])
    out["provisional"] = _date(df["FECHAALTAPROVISIONAL"])
    out["phase_no"] = pd.to_numeric(df["NumeroFase"], errors="coerce")
    out["registry"] = df["NumeroRegistro"].astype("string").str.strip().astype(object)
    out["registry"] = out["registry"].where(out["registry"].notna() & (out["registry"] != ""), None)
    out["community"] = df["Autonomia"].map(lambda v: COMMUNITIES.get(key(v), v if isinstance(v, str) else None))
    kw = out["kw_gross"].where(out["kw_gross"] > 0, out["kw_net"])
    out["mw"] = kw / 1000.0
    norm = out["name"].map(normalize_name)
    out["name_base"] = norm.map(lambda x: x[0])
    out["name_phase"] = norm.map(lambda x: x[1])
    out["category"] = out["registry"].map(registry_category)
    rule = [electra_wind_rule(n, r) for n, r in zip(out["name"], out["registry"])]
    out["is_wind"] = [r[0] for r in rule]
    out["wind_rule"] = [r[1] for r in rule]
    return out


# ------------------------------------------------------------------------------------ PV rule

PV_CATEGORY = "B11"  # b.1.1: solar photovoltaic (b.1.2 is solar thermal)
SOLAR_NAME_RE = re.compile(r"SOLAR|FOTOVOLT|\bFV\b|\bISF\b|\bHSF\b|\bPSF\b|HUERTO|\bPV\b|HELIO")
# Solar thermal (CSP) names, which the solar words above would also catch ("TERMOSOLAR ...").
SOLAR_THERMAL_NAME_RE = re.compile(r"TERMOSOL|TERMOELEC|TERMICA|TERMICO|CILINDRO|PARABOLIC|\bCSP\b|\bCCP\b|"
                                   r"\bTORRE\s+SOLAR|SOLAR\s+TOWER")
PV_RULE_CATEGORY = "category b.1.1"
PV_RULE_NAME = "solar name"


def electra_pv(electra: pd.DataFrame) -> pd.DataFrame:
    """Electra's PV rows (a copy of parse_electra's rows, with column pv_rule).

    A row is PV if its registry number carries category b.1.1, or it has no category and its name
    has a solar word (SOLAR_NAME_RE) and no solar-thermal word (SOLAR_THERMAL_NAME_RE), and the wind
    rule does not call it wind. Rows whose name says they were cancelled are left out. As for wind,
    rows with neither a category nor a solar word stay unclassified, so the rule misses part of the
    PV (scripts/build_pv_targets.py scales it to REE's totals)."""
    name = electra["name"].fillna("").map(ascii_upper)
    by_cat = (electra["category"] == PV_CATEGORY).to_numpy()
    by_name = (electra["category"].isna() & name.str.contains(SOLAR_NAME_RE)
               & ~name.str.contains(SOLAR_THERMAL_NAME_RE) & ~electra["is_wind"].astype(bool)).to_numpy()
    keep = (by_cat | by_name) & ~electra["name"].map(is_cancelled_name).to_numpy(dtype=bool)
    out = electra[keep].copy()
    out["pv_rule"] = np.where(by_cat[keep], PV_RULE_CATEGORY, PV_RULE_NAME)
    return out


def electra_pv_borderline(electra: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Rows near the PV rule's edges, for the report: solar-thermal names caught by a solar word;
    category b.1.1 rows with a wind name (PV added to a wind farm, 'HIB'); solar names with
    another category; solar names the wind rule calls wind."""
    name = electra["name"].fillna("").map(ascii_upper)
    solar = name.str.contains(SOLAR_NAME_RE)
    cat = electra["category"]
    return {
        "solar-thermal name (not PV)": electra[cat.isna() & solar & name.str.contains(SOLAR_THERMAL_NAME_RE)],
        "category b.1.1 with a wind name (PV)": electra[(cat == PV_CATEGORY) & name.str.contains(WIND_NAME_RE)],
        "solar name, other category (not PV)": electra[cat.notna() & (cat != PV_CATEGORY) & solar],
        "solar name, wind by the wind rule (not PV)": electra[cat.isna() & solar & electra["is_wind"].astype(bool)],
    }


CANCELLED_RE = re.compile(r"CANCELAD|ANULAD|DESISTID|RENUNCIA")
# a repowered farm: its register date may be the original farm's (Castilla y León) or the
# repowering's (Navarra), so its start year is never used to correct GEM (match_register)
REPOWER_RE = re.compile(r"REPOT|REPOWER|(?<![A-Z])REP(?![A-Z])|REPOTENCIA")


def is_cancelled_name(name) -> bool:
    """Names such as 'P.E LA LUNA (CANCELADO 20/10/04)': registrations that were cancelled. They
    are left out of the matching (their capacity would be added to the farm's)."""
    return bool(CANCELLED_RE.search(ascii_upper(name)))


def in_service_on(electra: pd.DataFrame, day) -> np.ndarray:
    """Rows with a commissioning date on or before day and no decommissioning date on or before it."""
    d = pd.Timestamp(day)
    return (electra["start"].notna() & (electra["start"] <= d)
            & ~(electra["end"].notna() & (electra["end"] <= d))).to_numpy()


# ------------------------------------------------------------------------------------ matching

CAP_TOL = 0.15            # GEM vs Electra capacity: within 15 % ...
CAP_TOL_MW = 1.5          # ... or 1.5 MW
NAME_MIN = 0.88           # minimum name similarity for a candidate
CONFIDENT = "confident"
AMBIGUOUS = "ambiguous"
UNMATCHED = "unmatched"


def gem_phase(phase_name) -> str | None:
    """GEM Phase Name -> '1', '2', ..., 'A' (extension), 'RP' (repowering) or None ('--', empty)."""
    t = ascii_upper(phase_name)
    if t in ("", "--", "-", "NAN"):
        return None
    if t.startswith("RP"):
        return "RP"
    if "AMPL" in t:
        return "A"
    m = re.match(r"^(\d{1,2})", t)
    if m:
        return str(int(m.group(1)))
    if t in ROMAN:
        return str(ROMAN[t])
    return None


def gem_base(project_name) -> str:
    """normalize_name of a GEM project name, without GEM's qualifiers ('(Spain)', '(EDPR)')."""
    return normalize_name(project_name)[0]


def _installations(electra: pd.DataFrame) -> pd.DataFrame:
    """Electra rows grouped into installations: same community and base name, and the same registry
    number where both rows have one (rows without one join the base). Adds column inst."""
    e = electra.copy()
    e["reg_key"] = e["registry"].map(registry_key)
    e["inst"] = e["community"].fillna("?") + "|" + e["name_base"]
    return e


def _phase_subsets(rows: pd.DataFrame, phase: str | None) -> list[tuple[str, pd.DataFrame]]:
    """Candidate subsets of one base's rows for a GEM phase: (description, rows). After the
    phase-based subsets: the rows with a commissioning date, then each registry number on its own
    (a farm registered in parts, e.g. two "P.E. SIERRA DE LA OLIVA" rows of 46.9 and 30 MW)."""
    out = _phase_subsets_by_phase(rows, phase)
    dated = rows[rows["start"].notna()]
    if 0 < len(dated) < len(rows):
        out.append(("rows with a commissioning date", dated))
    regs = [r for r in dict.fromkeys(rows["reg_key"]) if r]
    if len(regs) > 1:
        for r in regs:
            out.append((f"registry {r}", rows[rows["reg_key"] == r]))
    return out


def _phase_subsets_by_phase(rows: pd.DataFrame, phase: str | None) -> list[tuple[str, pd.DataFrame]]:
    out = []
    if phase is None:
        out.append(("all phases", rows))
        nophase = rows[rows["name_phase"].isna()]
        if 0 < len(nophase) < len(rows):
            out.append(("rows without a phase in the name", nophase))
        first = rows[rows["name_phase"].isin(["1"])]
        if len(first):
            out.append(("phase 1 by name", pd.concat([nophase, first]) if len(nophase) else first))
    else:
        name_phase = rows["name_phase"].fillna("")
        by_name = rows[(name_phase == phase) | (name_phase.str.match(rf"^{re.escape(phase)}[A-F]$") if phase.isdigit()
                                                else False)]
        if len(by_name):
            out.append((f"phase {phase} by name", by_name))
        if phase.isdigit():
            by_no = rows[(rows["phase_no"] == int(phase)) & rows["name_phase"].isna()]
            if len(by_no):
                out.append((f"NumeroFase {phase}", by_no))
            if phase == "1":
                nophase = rows[rows["name_phase"].isna()]
                if len(nophase):
                    out.append(("rows without a phase in the name", nophase))
        # All phases only where the names carry no phase: else a GEM phase whose number is not
        # among them would match the sum of the others by chance (Las Majas 7 = I + ... + V).
        if not rows["name_phase"].notna().any():
            out.append(("all phases", rows))
    return out


def _cap_ok(gem_mw: float, mw: float) -> bool:
    return np.isfinite(gem_mw) and mw > 0 and abs(mw - gem_mw) <= max(CAP_TOL * gem_mw, CAP_TOL_MW)


def _closest_subset(rows: pd.DataFrame, phase: str | None, gem_mw: float) -> tuple[str, pd.DataFrame, float] | None:
    """(description, rows, MW) of the subset of _phase_subsets whose summed MW (rows with MW > 0)
    passes _cap_ok and is closest to GEM's capacity; the earlier subset on a tie; None if none
    passes. Subsets chosen by the GEM phase (by name or NumeroFase) come first: the closest of them
    if any passes, else the closest of the others (all phases, rows without a phase, dated rows,
    one registry number). Step 8: the first passing subset was taken before, so "all phases"
    (INIESTA, 5 + 50 MW of two registry numbers) beat the one registry number of exactly GEM's
    50 MW; a phase matched by name (MONTES DE CIERZO II, 30.8 MW, for GEM's phase 2 of 31 MW) still
    beats a registry number that is closer by chance (the 2026 repowering, 31.18 MW)."""
    best: dict[int, tuple] = {}
    for how, subset in _phase_subsets(rows, phase):
        mw = float(subset.loc[subset["mw"] > 0, "mw"].sum())
        if not _cap_ok(gem_mw, mw):
            continue
        tier = 0 if ("by name" in how or how.startswith("NumeroFase")) else 1
        if tier not in best or abs(mw - gem_mw) < abs(best[tier][2] - gem_mw) - 1e-9:
            best[tier] = (how, subset, mw)
    return best[min(best)] if best else None


def plant_key(rows: pd.DataFrame) -> pd.Series:
    """The plant of each Electra row: its registry number (registry_key), else its name."""
    reg = rows["reg_key"] if "reg_key" in rows.columns else rows["registry"].map(registry_key)
    reg = reg.fillna("").astype(str)
    return reg.where(reg != "", "name:" + rows["name"].fillna("").astype(str))


def main_plant_start(live: pd.DataFrame):
    """Start of a matched farm (step 8): the earliest commissioning date of the plant (plant_key)
    holding the most MW, rather than of any matched row (LA CERRADILLA: 4 MW on 2007-12-13 and
    45.5 MW on 2008-03-06 under two registry numbers -> 2008-03-06). Plants of equal MW: the
    earlier. Where the largest plant has no date, the next largest dated plant's; NaT if none is
    dated."""
    if not len(live):
        return pd.NaT
    g = pd.DataFrame({"key": plant_key(live).to_numpy(), "mw": live["mw"].astype(float).to_numpy(),
                      "start": pd.to_datetime(live["start"]).to_numpy()})
    plants = g.groupby("key").agg(mw=("mw", "sum"), start=("start", "min")).dropna(subset=["start"])
    if plants.empty:
        return pd.NaT
    plants = plants.sort_values(["mw", "start"], ascending=[False, True], kind="stable")
    return plants["start"].iloc[0]


def match_gem(gem: pd.DataFrame, electra: pd.DataFrame, cyl: pd.DataFrame | None = None,
              wind_only: bool = False) -> pd.DataFrame:
    """Match GEM wind rows of Spain to Electra installations.

    gem: GEM rows (Project Name, Phase Name, Capacity (MW), State/Province, Major area
    (prefecture, district), GEM phase ID, ...). electra: parse_electra(). cyl: optional
    Castilla y León farms (name_base, province, municipality, registry) to break ties.

    Rows whose name says they were cancelled (is_cancelled_name) are left out.
    Per GEM row: candidates are Electra bases in the same community (any community if GEM has
    none) whose name similarity (name_similarity) is at least NAME_MIN, among rows classified as
    wind first; only if there is none, among unclassified rows (wind_rule 'unclassified'), unless
    wind_only. For each candidate base, the phase subsets of _phase_subsets are tried in order
    and, of those whose summed MW (rows with MW > 0) is within CAP_TOL (or CAP_TOL_MW) of GEM's
    capacity, the one closest to it is taken (_closest_subset; step 8). One candidate passes:
    confident. Several: the one with the best name score if it is unique and exact, else the one whose CyL farm lies in GEM's province, else
    ambiguous. None: unmatched (with the best name candidate for the report).

    Returns one row per GEM row: GEM columns, community, match ('confident', 'ambiguous',
    'unmatched'), how, score, electra_rows (row numbers), electra_names, registry, electra_mw,
    start (main_plant_start: the earliest date of the matched plant holding the most MW; step 8),
    all_dated, end (latest
    FECHABAJA if every matched row with MW > 0 has one), any_end, wind_rule, note.
    """
    e = _installations(electra)
    e = e[(e["name_base"] != "") & ~e["name"].map(is_cancelled_name)]
    classified = e[e["is_wind"]]
    unclassified = e[e["wind_rule"] == RULE_NONE]
    bases = {}
    for label, sub in (("wind", classified), ("unclassified", unclassified)):
        bases[label] = {k: g for k, g in sub.groupby("inst", sort=False)}
    results = []
    for idx, g in gem.iterrows():
        comm = community(g.get("State/Province"), g.get("Major area (prefecture, district)"))
        base = gem_base(g["Project Name"])
        phase = gem_phase(g.get("Phase Name"))
        gem_mw = float(pd.to_numeric(pd.Series([g.get("Capacity (MW)")]), errors="coerce").iloc[0])
        rec = {"gem_index": idx, "community": comm, "gem_base": base, "gem_phase": phase}
        found = []
        best_name = (0.0, None)
        for label in (("wind",) if wind_only else ("wind", "unclassified")):
            for inst, rows in bases[label].items():
                c, b = inst.split("|", 1)
                if comm is not None and c != comm:
                    continue
                s = name_similarity(base, b)
                if s > best_name[0]:
                    best_name = (s, inst)
                if s < NAME_MIN:
                    continue
                best = _closest_subset(rows, phase, gem_mw)
                if best is not None:
                    how, subset, mw = best
                    found.append({"inst": inst, "score": s, "how": how, "rows": subset, "mw": mw, "pool": label})
            if found:
                break
        chosen, status, note = None, UNMATCHED, ""
        if len(found) == 1:
            chosen, status = found[0], CONFIDENT
        elif len(found) > 1:
            found.sort(key=lambda f: (-f["score"], abs(f["mw"] - gem_mw)))
            exact = [f for f in found if f["score"] == 1.0]
            if len(exact) == 1:
                chosen, status, note = exact[0], CONFIDENT, f"{len(found)} candidates, one exact name"
            elif cyl is not None and len(cyl):
                prov = key(g.get("Major area (prefecture, district)"))
                hits = []
                for f in found:
                    regs = set(f["rows"]["reg_key"]) - {""}
                    c = cyl[cyl["registry_key"].isin(regs)]
                    if len(c) and prov and (c["province_key"] == prov).any():
                        hits.append(f)
                if len(hits) == 1:
                    chosen, status, note = hits[0], CONFIDENT, "several candidates; CyL province decides"
            if chosen is None and {"latitude", "longitude"} <= set(e.columns):
                # A register with coordinates (match_register): the one candidate near GEM's point.
                near = [f for f in found if _distance_km(g, f["rows"]) <= REG_NAME_KM]
                if len(near) == 1:
                    chosen, status, note = near[0], CONFIDENT, f"{len(found)} candidates; one within {REG_NAME_KM:g} km"
                else:   # then the one whose capacity is (almost) GEM's: Torozos A 41.8 / C 39.6 MW
                    close = [f for f in (near or found) if abs(f["mw"] - gem_mw) <= max(CLOSE_CAP_TOL * gem_mw, CLOSE_CAP_TOL_MW)]
                    if len(close) == 1:
                        chosen, status, note = close[0], CONFIDENT, f"{len(found)} candidates; one of GEM's capacity"
            if chosen is None:
                status = AMBIGUOUS
                note = "; ".join(f"{f['inst']} {f['mw']:.1f} MW ({f['how']})" for f in found[:4])
        if chosen is not None:
            rows = chosen["rows"]
            live = rows[rows["mw"] > 0]
            rec.update({
                "how": f"{chosen['pool']}: {chosen['how']}", "score": chosen["score"],
                "electra_rows": ";".join(str(int(r)) for r in live["row"]),
                "electra_names": " | ".join(dict.fromkeys(live["name"].astype(str))),
                "registry": " | ".join(dict.fromkeys(x for x in live["registry"] if isinstance(x, str))),
                "electra_mw": chosen["mw"],
                "start": main_plant_start(live),
                "all_dated": bool(live["start"].notna().all()),
                "end": live["end"].max() if live["end"].notna().all() else pd.NaT,
                "any_end": bool(live["end"].notna().any()),
                "wind_rule": " | ".join(dict.fromkeys(live["wind_rule"])),
            })
        else:
            rec.update({"how": None, "score": best_name[0], "electra_rows": None,
                        "electra_names": best_name[1], "registry": None, "electra_mw": np.nan,
                        "start": pd.NaT, "all_dated": False, "end": pd.NaT, "any_end": False, "wind_rule": None})
        rec["match"] = status
        rec["note"] = note
        results.append(rec)
    res = pd.DataFrame(results).set_index("gem_index")
    return gem.join(res, how="left")


# ------------------------------------------------------------------------------------ regional registers

# Step 7b: the openly licensed registers of Navarra and Castilla y León (REGISTER_COLUMNS, written by
# scripts/fetch_regional_registers.py) against GEM's rows of the same community.
REG_NAME_KM = 15.0        # a name match farther than this from the register farm needs an exact name
REG_NEAR_KM = 3.0         # matching by location and capacity, without a name
REG_EXACT = 0.97          # name_similarity of names equal up to articles ("SIERRA SELVA", "SIERRA DE SELVA")
LOC_CAP_TOL, LOC_CAP_TOL_MW = 0.05, 1.0   # capacity tolerance of a match by location alone
TWIN_CAP_TOL = 0.02       # an unmatched GEM row of this capacity and start year +-1 blocks an addition
CLOSE_CAP_TOL, CLOSE_CAP_TOL_MW = 0.02, 0.5   # tie-break: the one candidate of (almost) GEM's capacity
ELSEWHERE_KM = 10.0       # a GEM project of another community this close, with a similar name, blocks an addition
REG_NAME = "name and capacity"
REG_SUMMED = "GEM phases summed"
REG_NAME_LOCATION = "name and location"
REG_LOCATION = "location and capacity"
REG_AMBIGUOUS = "ambiguous"
REG_FAR = "name match too far"
REG_DUPLICATE = "register farm already matched"
REG_UNMATCHED = "GEM only"
REG_MATCHED = (REG_NAME, REG_SUMMED, REG_NAME_LOCATION, REG_LOCATION)
# statuses whose unmatched GEM rows block a register addition next to them (a farm that exists)
BLOCKING_STATUSES = ("operating", "construction", "retired", "mothballed")


def haversine_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = (np.radians(np.asarray(x, dtype=float)) for x in (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 6371.0088 * 2 * np.arcsin(np.sqrt(a))


def _centroid(rows: pd.DataFrame) -> tuple[float, float]:
    """Capacity-weighted centre of located register rows; NaN if none is located."""
    ok = rows["latitude"].notna() & rows["longitude"].notna()
    if not ok.any():
        return np.nan, np.nan
    w = pd.to_numeric(rows.loc[ok, "mw"], errors="coerce").fillna(0).clip(lower=1e-3).to_numpy(dtype=float)
    return (float(np.average(rows.loc[ok, "latitude"].astype(float), weights=w)),
            float(np.average(rows.loc[ok, "longitude"].astype(float), weights=w)))


def _point(g) -> tuple[float, float]:
    lat = pd.to_numeric(pd.Series([g.get("Latitude")]), errors="coerce").iloc[0]
    lon = pd.to_numeric(pd.Series([g.get("Longitude")]), errors="coerce").iloc[0]
    return float(lat), float(lon)


def _distance_km(g, rows: pd.DataFrame) -> float:
    """Distance from a GEM row's point to the centre of register rows (inf where unknown)."""
    lat, lon = _centroid(rows)
    glat, glon = _point(g)
    if not all(np.isfinite([lat, lon, glat, glon])):
        return np.inf
    return float(haversine_km(glat, glon, lat, lon))


def _phase_compatible(gem_phase: str | None, reg_phase: str | None) -> bool:
    """A GEM phase and a register farm's name phase that can be the same farm: equal, or one of
    them without a phase and the other without one or phase 1."""
    if gem_phase == reg_phase:
        return True
    return {gem_phase, reg_phase} <= {None, "1"}


def register_pseudo_electra(register: pd.DataFrame) -> pd.DataFrame:
    """A regional register (REGISTER_COLUMNS) in parse_electra's columns plus latitude/longitude,
    so match_gem can match GEM rows to it (every row is a wind farm)."""
    r = register.reset_index(drop=True)
    return pd.DataFrame({
        "row": np.arange(len(r)), "name": r["name"], "mw": pd.to_numeric(r["mw"], errors="coerce"),
        "start": pd.to_datetime(r["start"], errors="coerce"), "end": pd.NaT, "registry": r["registry"],
        "community": r["community"], "name_base": r["name_base"].fillna("").astype(str),
        # a repowering takes GEM's repowering phase ("RP1" -> gem_phase "RP"), not an extension's "A"
        "name_phase": ["RP" if bool(rp) else (None if pd.isna(p) else str(p))
                       for p, rp in zip(r["name_phase"], r["repowering"].astype(str).str.lower().isin(["true", "1"]))],
        "phase_no": np.nan, "is_wind": True, "wind_rule": RULE_REGISTRY,
        "latitude": pd.to_numeric(r["latitude"], errors="coerce"), "longitude": pd.to_numeric(r["longitude"], errors="coerce"),
    })


def match_register(gem: pd.DataFrame, register: pd.DataFrame, name_km: float = REG_NAME_KM,
                   near_km: float = REG_NEAR_KM, elsewhere: pd.DataFrame | None = None
                   ) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Match GEM rows (of the register's communities, any status) to a regional register's farms.

    Passes, each on the GEM rows and register farms the earlier ones left:
    1. Name and capacity: match_gem on register_pseudo_electra (name similarity >= NAME_MIN, phase
       subsets, capacity within CAP_TOL or CAP_TOL_MW; ties broken by an exact name, then by the
       one candidate within name_km of GEM's point). A match more than name_km from GEM's point is
       kept only if the names are equal up to articles (score >= REG_EXACT): GEM's point is then
       taken to be wrong (reported, and corrected by the writer); otherwise "name match too far".
    2. GEM phases summed: the unmatched phases of one GEM project, summed, against one register
       farm of a similar name within name_km, capacity within CAP_TOL.
    3. Name and location: an unmatched GEM row (not ambiguous) and a register farm of the same
       name (score >= REG_EXACT, compatible phase, _phase_compatible) within name_km whose
       capacities differ, where each is the other's only such candidate.
    4. Location and capacity: an unmatched GEM row (not ambiguous) and a register farm within
       near_km whose capacities agree within LOC_CAP_TOL or LOC_CAP_TOL_MW, each the other's only
       such candidate.
    A register farm matched by more than one GEM row in pass 1 stays with the best name score
    (then the nearest); the others are marked "register farm already matched".

    Register farms no GEM row matches are "register only". Of those, a farm is "blocked" (not to
    be added) with a reason when the same farm may be a GEM row the passes could not pair: a GEM
    row of the community with a similar name (>= NAME_MIN) that is itself unmatched, ambiguous,
    too far or a duplicate; an unmatched GEM row of BLOCKING_STATUSES within near_km; or an
    unmatched GEM row of BLOCKING_STATUSES with the same capacity (TWIN_CAP_TOL) and a start year
    within one year; or a row of elsewhere (GEM's rows of other communities, of
    BLOCKING_STATUSES) with a similar name and capacity (_cap_ok): GEM's province is sometimes
    wrong (San Martín de Unx, a Navarra farm, is a GEM row of Castilla y León); or (step 8) a GEM
    project of elsewhere with a similar name within ELSEWHERE_KM whose summed capacity passes
    _cap_ok, or whose name is the same up to articles (score >= REG_EXACT, capacity not compared):
    a farm that straddles a community border, which the register lists in part.

    Returns (gem rows with columns community, match, how, score, reg_ids, reg_names, reg_mw,
    reg_start, reg_precision, reg_repowering, reg_located, reg_lat, reg_lon, n_reg, distance_km,
    note; register rows with gem_ids, status "matched" / "register only" and blocked).
    """
    reg = register.reset_index(drop=True).copy()
    reg["mw"] = pd.to_numeric(reg["mw"], errors="coerce")
    reg["start"] = pd.to_datetime(reg["start"], errors="coerce")
    reg["name_base"] = reg["name_base"].fillna("").astype(str)
    reg["repowering"] = reg["repowering"].astype(str).str.lower().isin(["true", "1"])
    pseudo = register_pseudo_electra(reg)
    reg_phase = [None if pd.isna(p) else str(p) for p in pseudo["name_phase"]]   # (a str column holds NaN)
    out = gem.copy()
    out["community"] = [community(s, p) for s, p in zip(out.get("State/Province"),
                                                        out.get("Major area (prefecture, district)"))]
    for c in ("match", "how", "note"):
        out[c] = None
    out["score"] = np.nan
    out["distance_km"] = np.nan
    rows_of: dict = {}   # GEM index -> matched register rows
    gem_mw = pd.to_numeric(out["Capacity (MW)"], errors="coerce")
    gem_b = {k: gem_base(n) for k, n in out["Project Name"].items()}
    gem_p = {k: gem_phase(p) for k, p in out.get("Phase Name", pd.Series(None, index=out.index)).items()}

    def set_match(k, match, how, score, rows, note=None):
        out.at[k, "match"], out.at[k, "how"], out.at[k, "score"] = match, how, score
        rows_of[k] = rows
        out.at[k, "distance_km"] = _distance_km(out.loc[k], reg.loc[rows])
        out.at[k, "note"] = note

    def used_rows() -> set[int]:
        return {i for k, rows in rows_of.items() if out.at[k, "match"] in REG_MATCHED for i in rows}

    def free_rows(k) -> bool:
        return out.at[k, "match"] is None

    # 1. name and capacity
    def name_pass(rows_gem: pd.DataFrame, candidates: pd.DataFrame) -> None:
        m = match_gem(rows_gem.drop(columns=["community"], errors="ignore"), candidates, wind_only=True)
        for k, r in m.iterrows():
            if r["match"] == CONFIDENT:
                rows = [int(x) for x in str(r["electra_rows"]).split(";")]
                d = _distance_km(gem.loc[k], reg.loc[rows])
                if np.isfinite(d) and d > name_km and r["score"] < REG_EXACT:
                    out.at[k, "match"], out.at[k, "note"], out.at[k, "distance_km"] = (
                        REG_FAR, f"{r['electra_names']} at {d:.1f} km", d)
                    continue
                note = r["note"] or None
                if np.isfinite(d) and d > name_km:
                    note = ((note + "; ") if note else "") + f"GEM's point is {d:.0f} km from the register's farm"
                set_match(k, REG_NAME, r["how"], r["score"], rows, note)
            elif r["match"] == AMBIGUOUS:
                out.at[k, "match"], out.at[k, "note"] = REG_AMBIGUOUS, r["note"]

    def dedupe() -> list:
        """A register farm matched by several GEM rows stays with the best name score, then the
        closest capacity, then the nearest; returns the others."""
        owners: dict[int, list] = {}
        for k in out.index[out["match"] == REG_NAME]:
            for i in rows_of[k]:
                owners.setdefault(i, []).append(k)
        losers = []
        for i, ks in owners.items():
            if len(ks) > 1:
                ks = sorted(ks, key=lambda k: (-out.at[k, "score"], abs(float(reg.loc[rows_of[k], "mw"].sum()) - gem_mw[k]),
                                               out.at[k, "distance_km"]))
                for k in ks[1:]:
                    if out.at[k, "match"] == REG_NAME:
                        out.at[k, "match"] = REG_DUPLICATE
                        out.at[k, "note"] = f"{reg.at[i, 'name']} is matched by {out.at[ks[0], 'GEM phase ID']}"
                        losers.append(k)
        return losers

    name_pass(gem, pseudo)
    losers = dedupe()
    if losers:   # a second try for them among the register farms nobody holds (Torozos 2 -> TOROZOS B)
        for k in losers:
            out.at[k, "match"] = None
            rows_of.pop(k, None)
        held = used_rows()
        name_pass(gem.loc[losers], pseudo[~pseudo["row"].isin(list(held))])
        for k in losers:
            if out.at[k, "match"] is None:
                out.at[k, "match"] = REG_DUPLICATE
        dedupe()

    # 2. GEM phases summed
    free = [k for k in out.index if out.at[k, "match"] in (None, REG_AMBIGUOUS)]
    for project, grp in out.loc[free].groupby("Project Name", sort=False):
        if len(grp) < 2:
            continue
        total = float(gem_mw[grp.index].sum())
        comm = grp["community"].iloc[0]
        used = used_rows()
        cand = []
        for i, f in reg.iterrows():
            if i in used or (comm is not None and f["community"] != comm):
                continue
            s = name_similarity(gem_b[grp.index[0]], f["name_base"])
            if s < NAME_MIN or not _cap_ok(total, float(f["mw"])):
                continue
            d = min(_distance_km(out.loc[k], reg.loc[[i]]) for k in grp.index)
            if np.isfinite(d) and d > name_km:
                continue
            cand.append((s, -d, i))
        exact = [c for c in cand if c[0] == 1.0]
        pick = cand[0] if len(cand) == 1 else (exact[0] if len(exact) == 1 else None)
        if pick is not None:
            s, _, i = pick
            for k in grp.index:
                set_match(k, REG_SUMMED, f"{len(grp)} phases", s, [i],
                          f"GEM phases sum to {total:g} MW, register {float(reg.at[i, 'mw']):g} MW")

    # 3. name and location (capacity differs)
    used = used_rows()
    pairs = []
    for k in [k for k in out.index if free_rows(k)]:
        for i, f in reg.iterrows():
            if i in used or (out.at[k, "community"] is not None and f["community"] != out.at[k, "community"]):
                continue
            if not _phase_compatible(gem_p[k], reg_phase[i]):
                continue
            if name_similarity(gem_b[k], f["name_base"]) < REG_EXACT:
                continue
            d = _distance_km(out.loc[k], reg.loc[[i]])
            if np.isfinite(d) and d <= name_km:
                pairs.append((k, i, d))
    nk = pd.Series([p[0] for p in pairs], dtype=object).value_counts()
    ni = pd.Series([p[1] for p in pairs], dtype=object).value_counts()
    for k, i, d in pairs:
        if nk[k] == 1 and ni[i] == 1:
            set_match(k, REG_NAME_LOCATION, f"{d:.1f} km", name_similarity(gem_b[k], reg.at[i, "name_base"]), [i],
                      f"capacity differs: GEM {float(gem_mw[k]):g} MW, register {float(reg.at[i, 'mw']):g} MW")

    # 4. location and capacity
    used = used_rows()
    free_reg = reg.index[~reg.index.isin(list(used)) & reg["latitude"].notna()]
    pairs = []
    if len(free_reg):
        rlat, rlon = reg.loc[free_reg, "latitude"].to_numpy(float), reg.loc[free_reg, "longitude"].to_numpy(float)
        for k in [k for k in out.index if free_rows(k)]:
            glat, glon = _point(out.loc[k])
            if not (np.isfinite(glat) and np.isfinite(glon)) or not np.isfinite(gem_mw[k]):
                continue
            d = haversine_km(glat, glon, rlat, rlon)
            for j in np.flatnonzero(d <= near_km):
                i = free_reg[j]
                if abs(float(reg.at[i, "mw"]) - gem_mw[k]) <= max(LOC_CAP_TOL * gem_mw[k], LOC_CAP_TOL_MW):
                    pairs.append((k, i, float(d[j])))
    nk = pd.Series([p[0] for p in pairs], dtype=object).value_counts()
    ni = pd.Series([p[1] for p in pairs], dtype=object).value_counts()
    for k, i, d in pairs:
        if nk[k] == 1 and ni[i] == 1:
            set_match(k, REG_LOCATION, f"{d:.1f} km", np.nan, [i],
                      f"GEM {out.at[k, 'Project Name']} {float(gem_mw[k]):g} MW, register {reg.at[i, 'name']} "
                      f"{float(reg.at[i, 'mw']):g} MW")

    out["match"] = out["match"].fillna(REG_UNMATCHED)
    live = out["match"].isin(REG_MATCHED).to_numpy()
    rows_list = [rows_of.get(k) if ok else None for k, ok in zip(out.index, live)]

    def agg(col, how):
        vals = []
        for rows in rows_list:
            if not rows:
                vals.append(np.nan if how in ("sum", "lat", "lon") else (pd.NaT if how == "min" else None))
                continue
            v = reg.loc[rows, col] if col else reg.loc[rows]
            if how == "join":
                vals.append(";".join(str(x) for x in v))
            elif how == "sum":
                vals.append(float(v.sum()))
            elif how == "min":
                vals.append(v.min())
            elif how == "any":
                vals.append(bool(v.astype(bool).any()))
            elif how in ("lat", "lon"):
                vals.append(_centroid(v)[0 if how == "lat" else 1])
            else:
                vals.append(" | ".join(dict.fromkeys(str(x) for x in v)))
        return vals

    out["reg_ids"] = agg("reg_id", "join")
    out["reg_names"] = agg("name", "names")
    out["reg_mw"] = agg("mw", "sum")
    out["reg_start"] = pd.to_datetime(pd.Series(agg("start", "min"), index=out.index))
    out["reg_precision"] = agg("start_precision", "names")
    out["reg_repowering"] = [bool(x) if x is not None else False for x in agg("repowering", "any")]
    out["reg_located"] = agg("located", "names")
    out["reg_lat"] = agg(None, "lat")
    out["reg_lon"] = agg(None, "lon")
    out["n_reg"] = [len(r) if r else 0 for r in rows_list]
    sharing = pd.Series([";".join(map(str, r)) if r else None for r in rows_list], index=out.index)
    out["n_gem_sharing"] = sharing.map(sharing.value_counts()).where(sharing.notna(), 0).astype(int)

    owners = {}
    for k, rows in zip(out.index, rows_list):
        for i in rows or []:
            owners.setdefault(i, []).append(str(out.at[k, "GEM phase ID"]))
    reg["gem_ids"] = [";".join(owners[i]) if i in owners else None for i in reg.index]
    reg["status"] = np.where(reg["gem_ids"].notna(), "matched", "register only")

    # register-only farms that may be a GEM row the passes could not pair
    open_gem = out[~out["match"].isin(REG_MATCHED)]
    blocking = open_gem[open_gem["Status"].isin(BLOCKING_STATUSES)]
    b_lat = pd.to_numeric(blocking["Latitude"], errors="coerce").to_numpy(float)
    b_lon = pd.to_numeric(blocking["Longitude"], errors="coerce").to_numpy(float)
    b_mw = pd.to_numeric(blocking["Capacity (MW)"], errors="coerce").to_numpy(float)
    b_year = pd.to_numeric(blocking["Start year"], errors="coerce").to_numpy(float)
    el_rows = []
    el_projects = []   # (name, community, summed MW, lats, lons, base) per GEM project elsewhere
    if elsewhere is not None and len(elsewhere):
        el = elsewhere[elsewhere["Status"].isin(BLOCKING_STATUSES)]
        el_rows = [(n, s, community(sp, p), float(mw), gem_base(n)) for n, s, sp, p, mw in zip(
            el["Project Name"], el["Status"], el.get("State/Province"), el.get("Major area (prefecture, district)"),
            pd.to_numeric(el["Capacity (MW)"], errors="coerce"))]
        for name, grp in el.groupby("Project Name", sort=False):
            el_projects.append((name, community(grp["State/Province"].iloc[0] if "State/Province" in grp else None,
                                                grp["Major area (prefecture, district)"].iloc[0]
                                                if "Major area (prefecture, district)" in grp else None),
                                float(pd.to_numeric(grp["Capacity (MW)"], errors="coerce").sum()),
                                pd.to_numeric(grp["Latitude"], errors="coerce").to_numpy(float),
                                pd.to_numeric(grp["Longitude"], errors="coerce").to_numpy(float), gem_base(name),
                                len(grp)))
    blocked = []
    for i, f in reg.iterrows():
        if f["status"] != "register only":
            blocked.append(None)
            continue
        why = []
        same = [k for k in open_gem.index if (open_gem.at[k, "community"] in (None, f["community"]))
                and name_similarity(gem_b[k], f["name_base"]) >= NAME_MIN]
        if same:
            why.append("similar name in GEM: " + "; ".join(
                f"{open_gem.at[k, 'Project Name']} {open_gem.at[k, 'Phase Name']} ({open_gem.at[k, 'match']})" for k in same[:3]))
        if np.isfinite(f["latitude"]) and len(blocking):
            d = haversine_km(f["latitude"], f["longitude"], b_lat, b_lon)
            near = np.flatnonzero(d <= near_km)
            if len(near):
                why.append("unmatched GEM row within " + f"{near_km:g} km: " + "; ".join(
                    f"{blocking['Project Name'].iloc[j]} {b_mw[j]:g} MW ({d[j]:.1f} km)" for j in near[:3]))
        if len(blocking) and pd.notna(f["start"]):
            twin = np.flatnonzero((np.abs(b_mw - f["mw"]) <= TWIN_CAP_TOL * f["mw"]) & (np.abs(b_year - f["start"].year) <= 1))
            if len(twin):
                why.append("unmatched GEM row of the same capacity and year: " + "; ".join(
                    f"{blocking['Project Name'].iloc[j]} {b_mw[j]:g} MW {b_year[j]:g}" for j in twin[:3]))
        if elsewhere is not None and len(elsewhere):
            other = [(n, s, c, mw) for n, s, c, mw, b in el_rows
                     if _cap_ok(mw, float(f["mw"])) and name_similarity(b, f["name_base"]) >= NAME_MIN]
            if other:
                why.append("similar name and capacity in GEM elsewhere: " + "; ".join(
                    f"{n} {mw:g} MW ({s}; {c or 'no community'})" for n, s, c, mw in other[:3]))
            # step 8: a farm across a community border (Sos del Rey Católico: the Navarra register's
            # 41.2 MW are GEM's two Aragón phases of 19 + 30 MW, 3.5 and 5.0 km away)
            if np.isfinite(f["latitude"]) and np.isfinite(f["longitude"]):
                across = []
                for n, c, total, plat, plon, b, nrows in el_projects:
                    s = name_similarity(b, f["name_base"])
                    if s < NAME_MIN:
                        continue
                    ok = np.isfinite(plat) & np.isfinite(plon)
                    if not ok.any():
                        continue
                    d = float(haversine_km(f["latitude"], f["longitude"], plat[ok], plon[ok]).min())
                    if d <= ELSEWHERE_KM and (_cap_ok(total, float(f["mw"])) or s >= REG_EXACT):
                        across.append(f"{n} ({nrows} rows, {total:g} MW; {c or 'no community'}) at {d:.1f} km")
                if across:
                    why.append(f"same farm across a community border (similar name within {ELSEWHERE_KM:g} km): "
                               + "; ".join(across[:3]))
        blocked.append(" / ".join(why) if why else None)
    reg["blocked"] = blocked
    return out, reg
