"""Values of withheld official-capacity rows in text (steps 8 and 9).

The values of rows marked Redistributable = no must not reach the release, nor (step 9) any file in
git, by another route (the README once printed MAVIR's and SEAI's end-2025 PV). find_withheld()
collects them from the full tables (the value columns, and the numbers of four or more significant
digits in their Note) with their
roundings to one decimal and to an integer (_variants), leaving out years (integers 1900-2100),
values with fewer than MIN_DIGITS significant digits (trailing zeros of an integer do not count:
10 000 has one), and every value that a published row (Redistributable = yes) also gives in its value
columns, or a rounding of one: such a number is public. (A number in a published row's Note is not
taken as public: a Note quoting a withheld figure is a leak.)

Two tiers, because a short or whole number matches a withheld value by chance far too often (the
tables hold about 3 000 integer forms of four digits):

- ANYWHERE: a value with a decimal part and at least MIN_ANYWHERE_DIGITS significant digits
  ("1 234.5", "1234.5", "1,234.5", "1 234,5", with plain, no-break or thin spaces): found in any text.
- CONTEXT: every other form (an integer value, the integer rounding of a decimal one, three-digit
  values): found only within CONTEXT_CHARS characters of a cue of its source (SOURCE_CUES: the
  source's name, or the country it covers), e.g. "ENTSO-E NGC: ... (1 234)" or "Italy ... 12 345 MW".

Numbers inside URLs, ENTSO-E EIC codes, UUIDs, base64 blobs, identifiers written with leading zeros
("RE-005090") or after an identifier prefix (ID_PREFIXES: "registry 1234", "EPSG:3035") are not
values. A hit inside one of the phrases of ALLOWED_CONTEXTS is allowed (checked by hand: another
source's figure that equals a withheld value by chance; the phrases do not say which row). An entry
of ALLOWED_IN_FILE allows one value inside one phrase in files of one name only.

Used by scripts/build_release_archives.py (copy_release_data), scripts/fetch_official_capacity.py
(--check-release) and scripts/check_withheld.py (every file git would commit). Standard library only.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

REDISTRIBUTABLE_COL = "Redistributable"
VALUE_COLUMNS = ("Onshore (MW)", "Offshore (MW)", "Total (MW)")
MIN_DIGITS = 3
MIN_ANYWHERE_DIGITS = 4
CONTEXT_CHARS = 300
# how a source is named in text, and the country it covers (a value quoted as "Italy's official
# wind" is Terna's); a source not listed is found by its own name
SOURCE_CUES = {
    "Terna": ("Terna", "Ital", "IT-"),
    "ENTSO-E NGC": ("NGC", "ENTSO-E", "ENTSOE", "Net Generating", "net generating", "Power Statistics",
                    "power statistics", "power-stats"),
    "MAVIR": ("MAVIR", "Hungar"),
    "SEAI": ("SEAI", "Ireland", "Irish"),
}
# a number right after one of these is an identifier, not a value
ID_PREFIXES = ("registry ", "JCYL:", "EPSG:", "TZ: ", "REPD ", "Ref ID ", "GEM ID ", "#")
# phrase -> where the figure comes from: a hit inside the phrase is allowed (checked by hand)
ALLOWED_CONTEXTS = {
    "the Finnish association's 1 001": "Finnish Wind Power Association, Finland's wind at the end of 2015 "
                                       "(data/official_capacity_README.md)",
    "1024 * 1024": "bytes (MiB)",
    "ODRÉ 167.1": "ODRÉ's park capacity of Sud Marne (docs/fleet_sources.md, France)",
    "126.0, 167.1)": "ODRÉ's park capacity of Sud Marne (tests/test_georisques.py)",
    # GEM's own Italian figures (docs/fleet_sources.md, CHANGELOG.md, Italy)
    "| 2005 | 841 | Eurostat": "GEM's Italian onshore wind at the end of 2005",
    "2005: 841 + 794": "GEM's Italian onshore wind at the end of 2005",
    "| Toscana (IT-52) | 127 |": "GEM's onshore wind in Toscana, end of 2025",
    "| 376 | 0.49 |": "GEM's undated wind rows in Puglia (MW)",
    "| 274 | 0.53 |": "GEM's undated wind rows in Basilicata (MW)",
    "1 062 utility PV rows": "count of GEM's undated Italian utility-PV rows",
    "all 1 062": "count of GEM's undated Italian utility-PV rows",
    # other counts and fleet values
    "372 passed": "test count",
    "utility 2015 2 204": "Czech utility PV of the fleet before the TZ timing (CHANGELOG)",
    "(106 TZ rows": "count of Denmark's TransitionZero rows",
    "NO3 2018 345 → 638": "NVE fleet of NO3 at the end of 2018 (CHANGELOG)",
    "2014 821 → 851": "NVE fleet of Norway at the end of 2014 (CHANGELOG)",
    "| 2014 | 821 | 851 |": "NVE fleet of Norway at the end of 2014 (docs)",
    "| 2016 | 4 626 |": "GEM's Romanian wind at the end of 2016 (docs)",
}
# (file name, value, phrase) -> where the figure comes from: allowed only in a file of that name, only
# for that value and only inside that phrase (checked by hand). For a CSV the phrase is a whole row,
# its cells one per line as read_text gives them.
ALLOWED_IN_FILE = {
    # step 19: Eurostat nrg_bal_peh, Kosovo's PV gross generation 2016, written in MWh in the eurostat_mwh
    # cell of the row Kosovo (XK), PV, 2016 of data/entsoe_coverage.csv; it equals a withheld value by
    # chance and lies within reach of the cue of that value's source (the rows above it)
    ("entsoe_coverage.csv", 127.0, "Kosovo (XK)\nPV\n2016\n0\n0\n8784\n0\n\nXK\n\n0\n127\n\nno_entsoe"):
        "Eurostat nrg_bal_peh: Kosovo's PV in 2016, in MWh (data/entsoe_coverage.csv)",
}
# CSV file name -> columns that count hours and so hold no capacity: read_text leaves them out
COUNT_COLUMNS = {"factor_qa_annual.csv": ("hours", "entsoe_hours")}
_SPACES = " " + chr(0xA0) + chr(0x202F) + chr(0x2009)   # plain, no-break, narrow no-break, thin
_GROUPED_RE = re.compile(r"(?<![\d.,])\d{1,3}(?:[" + _SPACES + r",]\d{3})+(?:[.,]\d+)?(?![\d])")
_PLAIN_RE = re.compile(r"(?<![\d.,])\d+(?:[.,]\d+)?(?![\d])")
_CODE_RE = re.compile(
    r"https?://[^\s\"'<>)\]]+"                                              # URLs
    r"|(?<![A-Za-z0-9])10[A-Z0-9][A-Z0-9-]{13}(?![A-Za-z0-9])"             # ENTSO-E EIC codes
    r"|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"   # UUIDs
    r"|[A-Za-z0-9+/]{60,}={0,2}"                                            # base64 (images in notebooks)
)


def _number_values(token: str) -> set[float]:
    """The values a number token can mean: grouped thousands (space, no-break or thin space, comma)
    and a decimal point or comma; '1,240' can be 1240 or 1.24."""
    t = re.sub("[" + _SPACES + "]", "", token)
    out = set()
    if "," in t and "." in t:   # 7,421.3
        cands = [t.replace(",", "")]
    elif "," in t:              # 7421,3 or 1,240
        cands = [t.replace(",", "."), t.replace(",", "")]
    else:
        cands = [t]
    for c in cands:
        try:
            out.add(round(float(c), 3))
        except ValueError:
            pass
    return out


def _masked(text: str) -> str:
    """text with URLs, EIC codes, UUIDs and base64 blobs blanked, offsets kept."""
    return _CODE_RE.sub(lambda m: " " * len(m.group(0)), text)


def number_tokens(text: str):
    """(start, end, values) of every number written in text (grouped thousands and plain) that is a
    value: not in a URL or code (_masked), not right after a letter, not written with a leading zero
    (an identifier such as RE-005090), not after an identifier prefix (ID_PREFIXES)."""
    masked = _masked(text)
    grouped = [(m.start(), m.end()) for m in _GROUPED_RE.finditer(masked)]
    inside = set()
    for s, e in grouped:
        inside.update(range(s, e))
    for rx in (_GROUPED_RE, _PLAIN_RE):
        for m in rx.finditer(masked):
            s, e, tok = m.start(), m.end(), m.group(0)
            if rx is _PLAIN_RE and s in inside:   # a part of "8 216" is not "216"
                continue
            if s > 0 and masked[s - 1].isalpha():   # part of a code or name: sha256, T001081, 10Y1001A
                continue
            if len(tok) > 1 and tok[0] == "0" and tok[1].isdigit():
                continue
            if any(text.endswith(p, 0, s) for p in ID_PREFIXES):
                continue
            yield s, e, _number_values(tok)


def numbers_in(text: str) -> set[float]:
    """Every value written in text (grouped thousands joined first)."""
    vals: set[float] = set()
    for _, _, v in number_tokens(text):
        vals |= v
    return vals


def _significant_digits(v: float) -> int:
    """Significant digits; an integer's trailing zeros do not count (10 000 has one)."""
    s = f"{abs(v):.3f}".rstrip("0").rstrip(".")
    if "." in s:
        return len(s.replace(".", "").lstrip("0"))
    return len(s.lstrip("0").rstrip("0"))


def _is_year(v: float) -> bool:
    return float(v).is_integer() and 1900 <= v <= 2100


def _variants(v: float) -> set[float]:
    """v and its roundings to one decimal and to an integer (a value quoted rounded, e.g. 12 345.67
    MW as "12 345 MW", still identifies the row)."""
    return {round(v, 3), round(v, 1), float(round(v))}


def _anywhere(v: float) -> bool:
    return not float(v).is_integer() and _significant_digits(v) >= MIN_ANYWHERE_DIGITS


@dataclass
class Withheld:
    """The withheld values of a pair of tables: value -> (source, 'Source Area Year')."""
    anywhere: dict[float, tuple[str, str]] = field(default_factory=dict)
    context: dict[float, tuple[str, str]] = field(default_factory=dict)

    def row(self, v: float) -> str:
        return (self.anywhere.get(v) or self.context[v])[1]

    def __len__(self) -> int:
        return len(self.anywhere) + len(self.context)


def _rows(tables: list[Path]):
    for path in tables:
        with Path(path).open("r", newline="", encoding="utf-8") as fin:
            yield from csv.DictReader(fin)


def find_withheld(tables: list[Path]) -> Withheld:
    """The withheld values (see the module docstring) of the full tables."""
    withheld: dict[float, tuple[str, str]] = {}
    published: set[float] = set()
    for r in _rows(tables):
        vals = set()
        for col in VALUE_COLUMNS:
            if (r.get(col) or "").strip():
                vals |= _number_values(r[col].strip())
        if (r.get(REDISTRIBUTABLE_COL) or "").strip() == "no":
            # with a withheld row's Note numbers from MIN_ANYWHERE_DIGITS significant digits (the
            # parts of a total; not a table or page number such as "Table 3.14")
            vals |= {x for x in numbers_in(r.get("Note", "") or "")
                     if _significant_digits(x) >= MIN_ANYWHERE_DIGITS}
            src = r.get("Source", "")
            for v in {x for val in vals for x in _variants(val)}:
                if v > 0 and not _is_year(v) and _significant_digits(v) >= MIN_DIGITS:
                    withheld.setdefault(v, (src, f"{src} {r.get('Area', '')} {r.get('Year', '')}"))
        else:
            # a published row's values are public; its Note is not a source of public values (a
            # Note quoting a withheld figure is exactly the leak to find)
            published |= {x for val in vals for x in _variants(val)}
    out = Withheld()
    for v, d in withheld.items():
        if v not in published:
            (out.anywhere if _anywhere(v) else out.context)[v] = d
    return out


def withheld_values(tables: list[Path]) -> dict[float, str]:
    """value -> 'Source Area Year' of every withheld value (both tiers)."""
    w = find_withheld(tables)
    return {v: d for v, (_, d) in {**w.context, **w.anywhere}.items()}


def _inside(text: str, start: int, end: int, phrase: str) -> bool:
    i = text.find(phrase, max(0, end - len(phrase)), start + len(phrase))
    return i != -1 and i <= start and i + len(phrase) >= end


def _allowed(text: str, start: int, end: int, value: float | None = None, file_name: str | None = None) -> bool:
    if any(_inside(text, start, end, phrase) for phrase in ALLOWED_CONTEXTS):
        return True
    return file_name is not None and any(
        name == file_name and v == value and _inside(text, start, end, phrase)
        for name, v, phrase in ALLOWED_IN_FILE)


def _near_cue(text: str, start: int, end: int, source: str) -> bool:
    window = text[max(0, start - CONTEXT_CHARS):end + CONTEXT_CHARS]
    return any(cue in window for cue in SOURCE_CUES.get(source, (source,)))


def find_leaks(text: str, withheld: Withheld, file_name: str | None = None) -> list[tuple[int, float, str]]:
    """(offset, value, 'Source Area Year') of every withheld value written in text; file_name (the
    file's name without folders) enables its ALLOWED_IN_FILE entries."""
    out, seen = [], set()
    for start, end, vals in number_tokens(text):
        for v in vals:
            if v in withheld.anywhere:
                row = withheld.anywhere[v][1]
            elif v in withheld.context and _near_cue(text, start, end, withheld.context[v][0]):
                row = withheld.context[v][1]
            else:
                continue
            if (start, v) in seen or _allowed(text, start, end, v, file_name):
                continue
            seen.add((start, v))
            out.append((start, v, row))
    return sorted(out)


def release_leaks(texts: dict[str, str], withheld: Withheld) -> list[str]:
    """'<file>: <value> (<row>)' for each withheld value written in one of the texts."""
    out = []
    for name, text in texts.items():
        for v in sorted({v for _, v, _ in find_leaks(text, withheld, Path(name).name)}):
            out.append(f"{name}: {v:g} ({withheld.row(v)}, Redistributable = no)")
    return out


def read_text(path: Path) -> str:
    """A file's text for the scan: a CSV cell by cell, one per line (so the commas between cells are
    not read as thousands separators) and without its COUNT_COLUMNS, any other file as it is."""
    path = Path(path)
    if path.suffix.lower() == ".csv":
        with path.open("r", newline="", encoding="utf-8") as fin:
            rows = list(csv.reader(fin))
        skip = {i for i, c in enumerate(rows[0] if rows else []) if c in COUNT_COLUMNS.get(path.name, ())}
        return "\n".join(cell for row in rows for i, cell in enumerate(row) if i not in skip)
    return path.read_text(encoding="utf-8")


def check_release_texts(paths: list[Path], tables: list[Path]) -> list[str]:
    """release_leaks over the files paths (read_text), against the withheld values of the full tables."""
    texts = {Path(p).name: read_text(p) for p in paths}
    return release_leaks(texts, find_withheld(tables))
