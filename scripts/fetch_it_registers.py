"""Italian official capacity sources (step 6): Terna's statistical yearbook (plant chapters), GSE's
statistical reports and Eurostat's wind and PV for Italy.

Files are saved unchanged under <FLEET_REGISTER_DIR>/IT/<source>/<date>/ with a MANIFEST
(scripts/fetch_util.py). The tables used are then read from the PDFs' text (Ghostscript's
txtwrite device, /usr/bin/gs) into <snapshot>/derived/*.csv, which
scripts/fetch_official_capacity.py turns into rows of the official tables:

- Terna, "Dati statistici - Impianti di generazione", Table "Impianti eolici / fotovoltaici:
  potenza efficiente lorda per regione" (MW, gross, 31 December): each edition gives the
  regional wind and PV capacity of its year and the year before.
- GSE, "Solare Fotovoltaico - Rapporto statistico" (MW DC, potenza nominale) and "Energia da
  fonti rinnovabili in Italia" (2024): national PV and wind and PV by size class. Not used for
  rows (GSE's site licence is CC BY-NC-SA 3.0 IT, docs/fleet_sources.md); kept as the check of
  Terna's figures and of the utility-PV size classes.
- Eurostat nrg_inf_epcrw (CC BY 4.0): Italy's wind (RA300, RA310, RA320) and PV (RA420, with
  its AC and DC parts), 1990-2024.

Licences: Terna's legal notes allow reproduction "esclusivamente per uso personale e non
commerciale" with the source cited, other uses with Terna's prior consent; GSE's site is
CC BY-NC-SA 3.0 IT. Neither is an open licence: their aggregate figures are reproduced
unchanged with source and URL, and the decision is Emil's (docs/fleet_sources.md, "Italy").

    python scripts/fetch_it_registers.py --date 2026-12-06            # fetch, then extract
    python scripts/fetch_it_registers.py --date 2026-12-06 --no-fetch # extract only
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fetch_util  # noqa: E402
import regions  # noqa: E402

GROUP = "IT"
TERNA_DIR, GSE_DIR, EUROSTAT_DIR = "terna", "gse", "eurostat"
TERNA_BASE = "https://download.terna.it/terna/"
TERNA_LICENCE = ("Terna legal notes: reproduction only for personal, non-commercial use with the source cited "
                 "(\"esclusivamente per uso personale e non commerciale\"); other uses need Terna's prior consent "
                 "- not an open licence")
TERNA_LICENCE_URL = "https://www.terna.it/it/note-legali"
GSE_LICENCE = ("CC BY-NC-SA 3.0 IT (gse.it website footer; the PDF itself states no licence) - not an open licence")
GSE_LICENCE_URL = "https://www.gse.it/dati-e-scenari/statistiche"
EUROSTAT_LICENCE = "CC BY 4.0 (Eurostat copyright notice)"
EUROSTAT_LICENCE_URL = "https://ec.europa.eu/eurostat/about-us/policies/copyright"
EUROSTAT_URL = ("https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/nrg_inf_epcrw"
                "?format=JSON&lang=EN&geo=IT&siec=RA300&siec=RA310&siec=RA320&siec=RA420")
EUROSTAT_FILE = "nrg_inf_epcrw_IT.json"

# Terna editions: file name -> (URL path under TERNA_BASE, data years covered, note). An edition
# gives its year and the year before.
TERNA_FILES: dict[str, tuple[str, tuple[int, ...], str]] = {
    "terna_impianti_2025.pdf": ("03_IMPIANTI%20DI%20GENERAZIONE_8df305a81b289bb.pdf", (2024, 2025),
                                "Terna, Dati statistici 2025 - Impianti di generazione"),
    "terna_impianti_2024.pdf": ("03_IMPIANTI%20DI%20GENERAZIONE_8ddfc50c3f3e879.pdf", (2023, 2024),
                                "Terna, Dati statistici 2024 - Impianti di generazione"),
    "terna_impianti_2023.pdf": ("Dati_Statistici_Impianti_di_generazione_2023_8dcdc7f624f8d0e.pdf", (2022, 2023),
                                "Terna, Dati statistici 2023 - Impianti di generazione"),
    "terna_annuario_2021.pdf": ("Terna_Annuario_Statistico_2021_8dafd2a9a68989c.pdf", (2020, 2021),
                                "Terna, Annuario statistico 2021"),
    "terna_annuario_2020.pdf": ("ANNUARIO%20STATISTICO%202020_8d9ced1f1493fb5.pdf", (2019, 2020),
                                "Terna, Annuario statistico 2020"),
    "terna_annuario_2018.pdf": ("Annuario%20Statistico%202018_8d7595e944c2546.pdf", (2017, 2018),
                                "Terna, Annuario statistico 2018"),
    "terna_annuario_2022.pdf": ("ANNUARIO%20STATISTICO%202022_8dbd4774c25facd.pdf", (2021, 2022),
                                "Terna, Annuario statistico 2022"),
    "terna_annuario_2017.pdf": ("0000/1089/88.PDF", (2016, 2017), "Terna, Dati statistici sull'energia elettrica in "
                                "Italia 2017"),
    "terna_impianti_2016.pdf": ("0000/0964/25.PDF", (2015, 2016), "Terna, Dati statistici 2016 - Impianti di "
                                "generazione"),
    "terna_impianti_2014.pdf": ("0000/0642/38.PDF", (2013, 2014), "Terna, Dati statistici 2014 - Impianti di "
                                "generazione"),
    "terna_impianti_2010.pdf": ("0000/0112/92.pdf", (2009, 2010), "Terna, Dati statistici 2010 - Impianti di "
                                "generazione"),
}


def terna_url(filename: str) -> str:
    return TERNA_BASE + TERNA_FILES[filename][0]


def fetch(date: str, root=None, only: set[str] | None = None) -> None:
    def want(name):
        return only is None or name in only
    if want("terna"):
        d = fetch_util.snapshot_dir(GROUP, TERNA_DIR, date, root)
        for filename, (_, years, note) in TERNA_FILES.items():
            try:
                _, entry, got = fetch_util.fetch(terna_url(filename), d, filename, TERNA_LICENCE, TERNA_LICENCE_URL,
                                                 note=f"{note}; regional wind and PV capacity {years[0]}-{years[-1]}")
                print(f"terna {filename}: {'downloaded' if got else 'present'}, {entry['bytes']} bytes", flush=True)
            except Exception as exc:
                print(f"terna {filename}: FAILED {exc}", flush=True)
    if want("eurostat"):
        d = fetch_util.snapshot_dir(GROUP, EUROSTAT_DIR, date, root)
        _, entry, got = fetch_util.fetch(EUROSTAT_URL, d, EUROSTAT_FILE, EUROSTAT_LICENCE, EUROSTAT_LICENCE_URL,
                                         note="Italy; nrg_inf_epcrw, JSON-stat 2.0; RA300 wind, RA310 onshore, RA320 "
                                              "offshore, RA420 solar photovoltaic (CAP_NET_ELC and its AC / DC parts); "
                                              "MW at year-end")
        print(f"eurostat IT: {'downloaded' if got else 'present'}, {entry['bytes']} bytes", flush=True)


# ------------------------------------------------------------------------------------ text

GS = "/usr/bin/gs"
DERIVED = "derived"
TERNA_CSV = "terna_capacity.csv"
CSV_COLUMNS = ["year", "area", "region", "kind", "plants", "mw", "status", "table", "pdf_page", "file", "edition_years"]
# A number as Terna prints it (1.234,5), "-" (none) or ".." (not published: few plants).
_TOKEN = re.compile(r"\.\.|(?<![\d.,])-(?![\d])|\d{1,3}(?:\.\d{3})*(?:,\d+)?")
_REGION_LINE = re.compile(r"^\s*([A-Za-z][A-Za-z'’ ]+?)\s{2,}(\S.*)$")
_YEAR = re.compile(r"al\s+31\s+dicembre\s+(\d{4})")
_NATIONAL = re.compile(r"^\s*(Eolica|Fotovoltaica)(?:\s*\(\d\))?\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s")
MACRO = ("ITALIA SETTENTRIONALE", "ITALIA CENTRALE", "ITALIA MERIDIONALE E INSULARE")


def page_count(path: Path) -> int:
    out = subprocess.run([GS, "-q", "-dNODISPLAY", "-dNOSAFER", "-c",
                          f"({path}) (r) file runpdfbegin pdfpagecount = quit"],
                         capture_output=True, text=True, check=True).stdout
    return int(out.split()[-1])


def pdf_pages(path: Path) -> list[str]:
    """The text of every page (Ghostscript txtwrite, one call per page)."""
    out = []
    for p in range(1, page_count(path) + 1):
        out.append(subprocess.run([GS, "-q", "-dNOPAUSE", "-dBATCH", "-dSAFER", "-sDEVICE=txtwrite",
                                   f"-dFirstPage={p}", f"-dLastPage={p}", "-sOutputFile=-", str(path)],
                                  capture_output=True, text=True, errors="replace", check=True).stdout)
    return out


def number(token: str) -> float | None:
    """Terna's number (thousands '.', decimal ','); '-' is 0, '..' is None (not published)."""
    if token == "..":
        return None
    if token == "-":
        return 0.0
    return float(token.replace(".", "").replace(",", "."))


def _status(token: str) -> str:
    return {"..": "not published (few plants)", "-": "no plants"}.get(token, "value")


def _area(name: str) -> str | None:
    if regions.key(name) == "ITALIA":
        return "IT"
    return regions.code_for("Italy", name)


def regional_table(pages: list[str]) -> tuple[int, int, list[dict]] | None:
    """(data year, PDF page, rows) of Tabella 22 'Potenza efficiente lorda degli impianti da fonti
    rinnovabili ... secondo regione e fonte': wind from the page with the region names (hydro n,
    MW, wind n, MW), PV from the facing page (PV n, MW first), by name where the page repeats the
    names, else by position."""
    for i, text in enumerate(pages):
        if not (re.search(r"regione\s+e\s+fonte", text, re.I) and "Piemonte" in text and "Tabella 22" in text):
            continue
        year = _YEAR.search(re.sub(r"\s+", " ", text))
        if not year:
            continue
        names, wind = [], []
        for line in text.splitlines():
            m = _REGION_LINE.match(line)
            if not m:
                continue
            name, tokens = m.group(1).strip(), _TOKEN.findall(m.group(2))
            if (_area(name) is None and regions.key(name) not in {regions.key(x) for x in MACRO}) or len(tokens) < 4:
                continue
            names.append(name)
            wind.append(tokens[2:4])
        if len(names) < 21:
            continue
        pv = _pv_page(pages[i + 1] if i + 1 < len(pages) else "", names)
        if pv is None:
            raise ValueError(f"PDF page {i + 2}: no PV columns of Tabella 22")
        rows = []
        for name, (n, mw) in zip(names, wind):
            rows.append({"name": name, "kind": "wind", "plants": number(n), "mw_token": mw})
        for name, tok in (pv or {}).items():
            rows.append({"name": name, "kind": "pv", "plants": number(tok[0]), "mw_token": tok[1]})
        return int(year.group(1)), i + 1, rows
    return None


def _pv_page(text: str, names: list[str]) -> dict[str, list[str]] | None:
    """name -> [PV n, PV MW] from the facing page."""
    if "FOTOVOLT" not in text.upper():
        return None
    by_name, plain = {}, []
    for line in text.splitlines():
        m = _REGION_LINE.match(line)
        if m and (_area(m.group(1).strip()) or regions.key(m.group(1)) in {regions.key(x) for x in MACRO}):
            tokens = _TOKEN.findall(m.group(2))
            if len(tokens) >= 8:
                by_name[m.group(1).strip()] = tokens[:2]
            continue
        tokens = _TOKEN.findall(line)
        if len(tokens) >= 8 and not re.search(r"[A-Za-z]{3,}", line):
            plain.append(tokens[:2])
    if len(by_name) >= len(names) - 1:
        return {n: by_name[n] for n in names if n in by_name}
    if len(plain) == len(names):
        return dict(zip(names, plain))
    raise ValueError(f"PV page: {len(by_name)} named and {len(plain)} unnamed rows for {len(names)} regions")


def national_table(pages: list[str]) -> list[tuple[str, float, float, int]]:
    """(kind, MW year before, MW year, PDF page) from Tabella 21 (kW, two year-ends)."""
    for i, text in enumerate(pages):
        found = {}
        for line in text.splitlines():
            m = _NATIONAL.match(line)
            if m and m.group(1) not in found:
                found[m.group(1)] = (number(m.group(3)) / 1000.0, number(m.group(5)) / 1000.0)
        if "Eolica" in found:
            return [("wind" if k == "Eolica" else "pv", a, b, i + 1) for k, (a, b) in found.items()]
    return []


def extract_terna(directory: Path) -> pd.DataFrame:
    """Regional (Tabella 22) and national (Tabella 21) wind and PV of every edition in TERNA_FILES."""
    out = []
    for filename, (_, years, _) in TERNA_FILES.items():
        path = directory / filename
        if not path.is_file():
            print(f"terna {filename}: missing", flush=True)
            continue
        pages = pdf_pages(path)
        reg = regional_table(pages)
        if reg is None:
            raise ValueError(f"{filename}: Tabella 22 not found")
        year, page, rows = reg
        if year != years[-1]:
            raise ValueError(f"{filename}: Tabella 22 is for {year}, expected {years[-1]}")
        for r in rows:
            if regions.key(r["name"]) in {regions.key(x) for x in MACRO}:
                continue
            area = _area(r["name"])
            out.append({"year": year, "area": area, "region": r["name"], "kind": r["kind"], "plants": r["plants"],
                        "mw": number(r["mw_token"]), "status": _status(r["mw_token"]), "table": "Tabella 22",
                        "pdf_page": page + (r["kind"] == "pv"), "file": filename,
                        "edition_years": f"{years[0]}-{years[-1]}"})
        nat = national_table(pages)
        if not nat:
            raise ValueError(f"{filename}: Tabella 21 (national, kW) not found")
        for kind, before, now, p in nat:
            for y, v in ((years[0], before), (years[-1], now)):
                out.append({"year": y, "area": "IT", "region": "ITALIA", "kind": kind, "plants": None, "mw": v,
                            "status": "value", "table": "Tabella 21 (kW)", "pdf_page": p, "file": filename,
                            "edition_years": f"{years[0]}-{years[-1]}"})
        print(f"terna {filename}: Tabella 22 {year} (PDF p. {page}), {len(rows)} regional values; "
              f"Tabella 21 {years}", flush=True)
    t = pd.DataFrame(out, columns=CSV_COLUMNS)
    _check(t)
    return t


def _check(t: pd.DataFrame) -> None:
    """Per edition, kind and year: the ITALIA row of Tabella 22 equals Tabella 21's value and the
    sum of the published regions is at most the national value (".." regions are left out)."""
    reg = t[t["table"] == "Tabella 22"]
    for (f, kind, year), g in reg.groupby(["file", "kind", "year"]):
        nat22 = g.loc[g["area"] == "IT", "mw"]
        nat21 = t[(t["file"] == f) & (t["kind"] == kind) & (t["year"] == year) & (t["table"] != "Tabella 22")]["mw"]
        s = g.loc[g["area"] != "IT", "mw"].sum()
        if len(nat22) != 1 or len(g) != 21:
            raise ValueError(f"{f} {kind} {year}: {len(g)} rows (expected 20 regions and ITALIA)")
        if len(nat21) and abs(float(nat21.iloc[0]) - float(nat22.iloc[0])) > 0.15:
            raise ValueError(f"{f} {kind} {year}: Tabella 22 {nat22.iloc[0]} vs Tabella 21 {nat21.iloc[0]}")
        if s > float(nat22.iloc[0]) + 0.5 or (g["status"] == "value").all() and abs(s - float(nat22.iloc[0])) > 1.0:
            raise ValueError(f"{f} {kind} {year}: regions sum to {s:.1f}, ITALIA {nat22.iloc[0]}")


def write_derived(t: pd.DataFrame, directory: Path) -> Path:
    d = directory / DERIVED
    if not d.is_dir():
        d.mkdir()
        d.chmod(fetch_util.DIR_MODE)
    path = d / TERNA_CSV
    t.to_csv(path, index=False, encoding="utf-8", lineterminator="\n")
    path.chmod(fetch_util.FILE_MODE)
    print(f"wrote {len(t)} rows to {path}", flush=True)
    return path


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--date", default=fetch_util.today())
    p.add_argument("--root", type=Path, default=None)
    p.add_argument("--no-fetch", action="store_true")
    p.add_argument("--no-extract", action="store_true")
    p.add_argument("--only", nargs="+", choices=("terna", "eurostat"))
    args = p.parse_args(argv)
    if not args.no_fetch:
        fetch(args.date, args.root, set(args.only) if args.only else None)
    if not args.no_extract:
        d = fetch_util.snapshot_dir(GROUP, TERNA_DIR, args.date, args.root, create=False)
        write_derived(extract_terna(d), d)


if __name__ == "__main__":
    main()
