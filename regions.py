"""First-level regions of a country, for regional targets of the farm lists (step 6: Italy; step 7:
Spain's wind).

Region codes are ISO 3166-2 subdivision codes (Italy: the 20 regioni, "IT-21" Piemonte ... "IT-88"
Sardegna; Spain: the 19 autonomous communities and cities, "ES-AN" Andalucía ... "ES-RI" La Rioja).
They are the Area of the regional rows in data/official_wind_capacity.csv and
data/official_pv_capacity.csv, so they never clash with a country code ("IT") or a bidding zone
("IT-South", "IT-Sicily", ...).

assign(df, country) gives each farm row its region from GEM's place names (State/Province, then
Major area (prefecture, district): regions and provinces, in Italian or English, with the spellings
the trackers use); a row whose names map to no region takes the region of the nearest mapped row
(great-circle distance), as pv_regional_scaling does for Spain and the Netherlands. No polygons are
used: GISCO's NUTS boundaries were not adopted (licence not confirmed; docs/fleet_sources.md).

pandas and numpy only.
"""
from __future__ import annotations

import re
import unicodedata

import numpy as np
import pandas as pd

# ISO 3166-2:IT region code -> region name (Italian, as Terna and GSE name them)
REGIONS: dict[str, dict[str, str]] = {
    "Italy": {
        "IT-21": "Piemonte", "IT-23": "Valle d'Aosta", "IT-25": "Lombardia", "IT-32": "Trentino-Alto Adige",
        "IT-34": "Veneto", "IT-36": "Friuli-Venezia Giulia", "IT-42": "Liguria", "IT-45": "Emilia-Romagna",
        "IT-52": "Toscana", "IT-55": "Umbria", "IT-57": "Marche", "IT-62": "Lazio", "IT-65": "Abruzzo",
        "IT-67": "Molise", "IT-72": "Campania", "IT-75": "Puglia", "IT-77": "Basilicata", "IT-78": "Calabria",
        "IT-82": "Sicilia", "IT-88": "Sardegna",
    },
    # step 7: Spain's 17 autonomous communities and 2 autonomous cities (ISO 3166-2:ES), named as REE
    # names them (fleet_es.COMMUNITIES; the Area of REE's regional wind rows). pv_regional_scaling
    # keeps its own community names for Spain's PV (fleet_es.community), so this map is wind only.
    "Spain": {
        "ES-AN": "Andalucía", "ES-AR": "Aragón", "ES-AS": "Principado de Asturias", "ES-IB": "Baleares",
        "ES-CN": "Canarias", "ES-CB": "Cantabria", "ES-CM": "Castilla-La Mancha", "ES-CL": "Castilla y León",
        "ES-CT": "Cataluña", "ES-CE": "Ceuta", "ES-VC": "Comunidad Valenciana", "ES-EX": "Extremadura",
        "ES-GA": "Galicia", "ES-MD": "Comunidad de Madrid", "ES-ML": "Melilla", "ES-MC": "Región de Murcia",
        "ES-NC": "Navarra", "ES-PV": "País Vasco", "ES-RI": "La Rioja",
    },
}

# Region capitals (WGS84), a population proxy for a carrier row where a region has no farm.
CAPITALS: dict[str, tuple[float, float]] = {
    "IT-21": (45.070, 7.687), "IT-23": (45.737, 7.320), "IT-25": (45.464, 9.190), "IT-32": (46.067, 11.121),
    "IT-34": (45.438, 12.327), "IT-36": (45.650, 13.777), "IT-42": (44.405, 8.946), "IT-45": (44.494, 11.343),
    "IT-52": (43.770, 11.256), "IT-55": (43.112, 12.389), "IT-57": (43.616, 13.519), "IT-62": (41.903, 12.496),
    "IT-65": (42.350, 13.399), "IT-67": (41.561, 14.668), "IT-72": (40.852, 14.268), "IT-75": (41.117, 16.872),
    "IT-77": (40.640, 15.806), "IT-78": (38.910, 16.587), "IT-82": (38.116, 13.361), "IT-88": (39.223, 9.122),
    # Spain: the capitals of pv_regional_scaling.REGION_POINTS
    "ES-AN": (37.389, -5.984), "ES-AR": (41.649, -0.889), "ES-AS": (43.362, -5.849), "ES-IB": (39.570, 2.650),
    "ES-CN": (28.124, -15.430), "ES-CB": (43.462, -3.810), "ES-CM": (39.863, -4.027), "ES-CL": (41.652, -4.724),
    "ES-CT": (41.385, 2.173), "ES-CE": (35.889, -5.319), "ES-VC": (39.470, -0.376), "ES-EX": (38.916, -6.344),
    "ES-GA": (42.878, -8.544), "ES-MD": (40.417, -3.704), "ES-ML": (35.292, -2.938), "ES-MC": (37.992, -1.131),
    "ES-NC": (42.812, -1.646), "ES-PV": (42.846, -2.672), "ES-RI": (42.465, -2.445),
}


def key(text) -> str:
    """Upper-case ASCII letters and digits only ("Valle d'Aosta" -> "VALLEDAOSTA")."""
    if text is None or (isinstance(text, float) and np.isnan(text)):
        return ""
    t = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii").upper()
    return re.sub(r"[^A-Z0-9]", "", t)


# Place name (key()) -> region code: region names in Italian and English, the tracker's spellings,
# and the provinces that the trackers put in State/Province or Major area.
_IT_ALIASES = {
    "PIEMONTE": "IT-21", "PIEDMONT": "IT-21", "VALLEDAOSTA": "IT-23", "AOSTAVALLEY": "IT-23",
    "VALLEEDAOSTE": "IT-23", "LOMBARDIA": "IT-25", "LOMBARDY": "IT-25", "TRENTINOALTOADIGE": "IT-32",
    "TRENTINOSUDTIROL": "IT-32", "TRENTINOALTOADIGESUDTIROL": "IT-32", "TRENTINOSOUTHTYROL": "IT-32",
    "VENETO": "IT-34", "FRIULIVENEZIAGIULIA": "IT-36", "LIGURIA": "IT-42", "EMILIAROMAGNA": "IT-45",
    "TOSCANA": "IT-52", "TUSCANY": "IT-52", "UMBRIA": "IT-55", "MARCHE": "IT-57", "THEMARCHES": "IT-57",
    "LAZIO": "IT-62", "LATIUM": "IT-62", "ABRUZZO": "IT-65", "ABRUZZI": "IT-65", "MOLISE": "IT-67",
    "CAMPANIA": "IT-72", "PUGLIA": "IT-75", "APULIA": "IT-75", "BASILICATA": "IT-77", "CALABRIA": "IT-78",
    "SICILIA": "IT-82", "SICILY": "IT-82", "SICILIY": "IT-82", "SARDEGNA": "IT-88", "SARDINIA": "IT-88",
    "SARDINA": "IT-88",
    # provinces found in the trackers' State/Province or Major area columns
    "AVELLINO": "IT-72", "BENEVENTO": "IT-72", "SALERNO": "IT-72", "CASERTA": "IT-72", "NAPOLI": "IT-72",
    "FOGGIA": "IT-75", "TARANTO": "IT-75", "BARI": "IT-75", "BRINDISI": "IT-75", "LECCE": "IT-75",
    "BARLETTAANDRIATRANI": "IT-75", "AGRIGENTO": "IT-82", "MESSINA": "IT-82", "PALERMO": "IT-82",
    "TRAPANI": "IT-82", "CATANIA": "IT-82", "ENNA": "IT-82", "CALTANISSETTA": "IT-82", "RAGUSA": "IT-82",
    "SIRACUSA": "IT-82", "VITERBO": "IT-62", "POTENZA": "IT-77", "MATERA": "IT-77", "CATANZARO": "IT-78",
    "CROTONE": "IT-78", "COSENZA": "IT-78", "VIBOVALENTIA": "IT-78", "REGGIOCALABRIA": "IT-78",
    "CAMPOBASSO": "IT-67", "ISERNIA": "IT-67", "SASSARI": "IT-88", "CAGLIARI": "IT-88", "NUORO": "IT-88",
    "ORISTANO": "IT-88", "CHIETI": "IT-65", "LAQUILA": "IT-65",
}


def _es_aliases() -> dict[str, str]:
    """Spain: fleet_es's community and province names (key()) -> ISO code. Communities take
    precedence over provinces of the same key (e.g. "MADRID", "MURCIA": the same region)."""
    import fleet_es

    code_of = {v: k for k, v in REGIONS["Spain"].items()}
    out = {k: code_of[v] for k, v in fleet_es.PROVINCES.items()}
    out.update({k: code_of[v] for k, v in fleet_es.COMMUNITIES.items()})
    return out


ALIASES: dict[str, dict[str, str]] = {"Italy": _IT_ALIASES, "Spain": _es_aliases()}

NAME_COLUMNS = ("State/Province", "Major area (prefecture, district)")


def has_regions(country: str) -> bool:
    return country in REGIONS


def name(country: str, code: str) -> str:
    return REGIONS.get(country, {}).get(code, code)


def code_for(country: str, *names) -> str | None:
    """The region code of the first name that maps (aliases or the region's own name), else None."""
    aliases = ALIASES.get(country, {})
    own = {key(v): k for k, v in REGIONS.get(country, {}).items()}
    for n in names:
        k = key(n)
        if not k:
            continue
        hit = aliases.get(k) or own.get(k)
        if hit:
            return hit
    return None


def _haversine_km(lat1, lon1, lat2, lon2) -> np.ndarray:
    lat1, lon1, lat2, lon2 = (np.radians(np.asarray(v, dtype=float)) for v in (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))


def assign(df: pd.DataFrame, country: str) -> pd.Series:
    """Region code of each row of one country (module docstring); None where a row has neither a
    mapped name nor coordinates (or no row of the country maps at all)."""
    cols = [df[c] if c in df.columns else pd.Series(None, index=df.index, dtype=object) for c in NAME_COLUMNS]
    reg = pd.Series([code_for(country, *names) for names in zip(*cols)], index=df.index, dtype=object)
    missing = reg.isna().to_numpy()
    if missing.any() and (~missing).any() and "Latitude" in df.columns:
        lat = pd.to_numeric(df["Latitude"], errors="coerce").to_numpy(dtype=float)
        lon = pd.to_numeric(df["Longitude"], errors="coerce").to_numpy(dtype=float)
        known = np.where(~missing & np.isfinite(lat) & np.isfinite(lon))[0]
        if len(known):
            for i in np.where(missing & np.isfinite(lat) & np.isfinite(lon))[0]:
                d = _haversine_km(lat[i], lon[i], lat[known], lon[known])
                reg.iloc[i] = reg.iloc[known[int(np.argmin(d))]]
    return reg
