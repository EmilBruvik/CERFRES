#!/usr/bin/env python3
"""The input data of a release that may be redistributed, as two zip files. Nothing is uploaded.

    python scripts/build_input_archive.py [--out DIR]          # build, DIR must not exist
    python scripts/build_input_archive.py --check [--out DIR]  # load the fleets from the zips and compare them

input_data.zip holds the farm trackers, the national registers, the population grids and the bidding-zone polygons,
each under its own open license. input_data_transitionzero_CC-BY-NC-4.0.zip holds the rows of GEM's solar tracker that
come from the TransitionZero Solar Asset Mapper (CC BY-NC 4.0), with the script that puts the table together again.
Both have the folders of config.DATA_ROOT under input_data/, so config.DATA_ROOT can be set to the extracted folder.

Germany: the full export of the Marktstammdatenregister has 6.7 million PV units, most of them on private houses. The
archive holds only what the model reads. Wind turbines and the units of ground-mounted plants of at least 1 MWp keep
number, place and technical data. All other PV units are kept without number, name and place, because the model only
uses their capacity per month. Names that point to a private person are masked (MASK).

Not included, because their terms do not allow it or state no license: the Danish register, ANRE, the map service of
Castilla y León, and the official totals of Terna, MAVIR, SEAI and ENTSO-E's power statistics.

--check extracts both zips to a temporary folder, combines the solar tracker, and loads the three farm tables of the
model (wind, utility PV, distributed PV) once from the original files and once from the archive. They have to be
identical apart from masked names. The Danish register and the official totals are read from their own folders in both.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import pickle
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO), str(REPO / "scripts")]

import combine_solar_tracker as cst  # noqa: E402
import config  # noqa: E402

TOP = "input_data"
OPEN_ZIP, TZ_ZIP = "input_data.zip", "input_data_transitionzero_CC-BY-NC-4.0.zip"
SERVER_PATH = b"/Data/gfi"
MASK = "(name withheld)"
PERSON = r"(?i)\b(?:herrn?|frau|familie|fam\.?|eheleute|privat)\b"
LEFT_OUT_NOTE = "Original of the files in derived/, not in this archive. "

#snapshot folder -> (original files, derived files, originals named in the manifest but left out)
REGISTERS = {
    "FR/georisques/2026-12-05": (["eolienne.csv", "parc.csv", "eolienne_4326.gml"],
                                 ["turbines.parquet", "parks.parquet", "summary.md", "DERIVED.json"], []),
    "FR/odre/2026-12-05": (["registre-national-installation-production-stockage-electricite-agrege.csv",
                            "registre-national-installation-production-stockage-electricite-agrege.json"],
                           ["odre_current.parquet", "DERIVED.json"], []),
    "UK/repd/2026-12-05": (["REPD_Publication_Q3_2026.csv"], ["repd.parquet", "summary.md", "DERIVED.json"], []),
    "SE/vbk/2026-12-05": (["ext_foms_val.VBK_miljotillstand_vindkraftverk.zip",
                           "ext_foms_val.VBK_ovr_vindkraftverk.zip"],
                          ["vbk_turbines.parquet", "summary.md", "DERIVED.json"], []),
    "NO/nve/2026-12-05": (["GetWindPowerPlants.json", "GetWindPowerPlantsInOperation.json", "layer*.json"],
                          ["nve_groups.parquet", "nve_turbines.parquet", "summary.md", "DERIVED.json"], []),
    "ES/electra/2026-12-05": ([], ["electra_wind.csv", "summary.md", "DERIVED.json"], ["electra_produccion.xlsx"]),
    "ES/navarra/2026-12-06": (["navarra_parks.json", "navarra_turbines.json"],
                              ["navarra_farms.csv", "summary.md", "DERIVED.json"], []),
    "ES/jcyl_opendata/2026-12-06": (["parques_eolicos.csv"], [], []),
    "RO/osm/2026-12-05": (["osm_wind_RO.json"], ["osm_turbines.csv", "osm_plants.csv"], []),
}
#config names that --check points to the archive
FROM_ARCHIVE = ("SOLAR_TRACKER_CSV", "SOLAR_TRACKER_DISTRIBUTED_CSV", "SOLAR_POPULATION_DIR", "WIND_TRACKER_CSV",
                "WIND_TRACKER_BELOW_CSV", "BIDDING_ZONES_GEOJSON", "MASTR_DIR", "GEORISQUES_DIR", "ODRE_DIR",
                "REPD_DIR", "VBK_DIR", "NVE_DIR")

WIND_COLUMNS = [
    "EinheitMastrNummer", "LokationMaStRNummer", "NameStromerzeugungseinheit", "NameWindpark", "EinheitBetriebsstatus",
    "Inbetriebnahmedatum", "DatumEndgueltigeStilllegung", "DatumBeginnVoruebergehendeStilllegung",
    "DatumWiederaufnahmeBetrieb", "Bruttoleistung", "Breitengrad", "Laengengrad", "WindAnLandOderAufSee", "Lage",
    "Land", "Bundesland", "Hersteller", "Typenbezeichnung", "Nabenhoehe", "Rotordurchmesser"]
OTHER_PV_COLUMNS = [
    "EinheitBetriebsstatus", "Inbetriebnahmedatum", "DatumEndgueltigeStilllegung",
    "DatumBeginnVoruebergehendeStilllegung", "DatumWiederaufnahmeBetrieb", "Bruttoleistung", "Nettonennleistung",
    "ZugeordneteWirkleistungWechselrichter", "Lage", "ArtDerSolaranlage"]

README = """# Input data of CERFRES {version}

The farm lists and other open input data that version {version} of CERFRES (https://github.com/EmilBruvik/CERFRES) was
made with. The sources are updated continuously, so the snapshots are archived here. Each source keeps its own license.
There is no common license for the whole record.

| File | Content | License |
|---|---|---|
| `{open_zip}` | All sources in the table below, except the rows named in the next line | See the table below |
| `{tz_zip}` | The {tz_rows} rows of the Global Solar Power Tracker that hold an ID of the TransitionZero Solar Asset Mapper, and a script that puts the tracker together again | CC BY-NC 4.0, no commercial use |

## Use

Extract both files into the same folder and run

    python input_data/Solar_data/combine_solar_tracker.py

which writes the solar tracker as CERFRES reads it. Then set `DATA_ROOT` in `config.py` of CERFRES {version} to the
folder `input_data`. CERFRES does not simulate the rows of TransitionZero. It uses their total capacity per country to
scale the other solar farms, so the PV results cannot be reproduced without them.

## Sources

| Folder | Source | License and credit |
|---|---|---|
| `Wind_data/` | Global Wind Power Tracker, February 2026, both tables | CC BY 4.0. Global Energy Monitor |
| `Solar_data/Global-Solar-*` | Global Solar Power Tracker, February 2026, both tables | CC BY 4.0. Global Energy Monitor. The rows of TransitionZero are in the other file |
| `Solar_data/population_distribution/` | Population 2026 on a 1 km grid (Global2, R2025A, constrained, UN-adjusted) | CC BY 4.0. WorldPop, University of Southampton |
| `pypsa-eur/data/bidding_zones_entsoepy/` | Bidding-zone polygons of entsoe-py 0.6.18 | MIT. Copyright EnergieID and Frank Boerman-Lima. The license text is in the folder |
| `fleet_registers/DE/mastr/` | Marktstammdatenregister, export of 5 December 2026, **changed**, see below | dl-de/by-2-0 (https://www.govdata.de/dl-de/by-2-0). © Bundesnetzagentur, Marktstammdatenregister (MaStR), Datenlizenz Deutschland – Namensnennung – Version 2.0 |
| `fleet_registers/FR/georisques/` | Éolien terrestre (OREOL) | Licence Ouverte 2.0. Géorisques, Ministère de la Transition écologique / BRGM |
| `fleet_registers/FR/odre/` | Registre national des installations de production et de stockage d'électricité | Licence Ouverte 2.0. ODRÉ, RTE |
| `fleet_registers/UK/repd/` | Renewable Energy Planning Database, Q3 2026 | OGL v3.0. Department for Energy Security and Net Zero. Contains public sector information licensed under the Open Government Licence v3.0 |
| `fleet_registers/SE/vbk/` | Vindbrukskollen | CC0 1.0. Länsstyrelserna |
| `fleet_registers/NO/nve/` | Wind power plants, API and map service | NLOD 2.0. Norges vassdrags- og energidirektorat (NVE) |
| `fleet_registers/ES/electra/` | Registro administrativo de instalaciones de producción de energía eléctrica (Electra), only the rows classified as wind | CC BY 4.0. Ministerio para la Transición Ecológica y el Reto Demográfico |
| `fleet_registers/ES/navarra/` | Parques eólicos en servicio (IDENA) | CC BY 4.0. Fuente de los datos: Gobierno de Navarra |
| `fleet_registers/ES/jcyl_opendata/` | Parques eólicos | CC BY 4.0. Junta de Castilla y León |
| `fleet_registers/RO/osm/` | Wind turbines and plants in Romania | ODbL 1.0. © OpenStreetMap contributors, https://www.openstreetmap.org/copyright |

`MANIFEST.json` in a folder gives the address, download time and SHA-256 checksum of the original files. The files in
`derived/` are tables that the scripts `scripts/fetch_*.py` of CERFRES made from the originals. The Spanish and
Romanian files were used to check and correct the farm lists. The corrections are part of the code
(`data/wind_fleet_*.csv`).

## Changes to the Marktstammdatenregister

The full export has {solar_units} PV units and {wind_units} wind units. Only units that the model uses are included:

- `wind_units.parquet`: {wind_kept} wind units with a commissioning date, a capacity and a position. Only the columns
  the model reads are kept. Addresses, land parcels and operator numbers are left out. Unit names are left out where
  the wind farm has a name or a location number.
- `solar_units/part-plants.parquet`: {plant_units} units of ground-mounted plants of at least 1 MWp.
- `solar_units/part-other.parquet`: the other {other_units} units, mostly on roofs, without unit number, name and
  place. The model only uses their capacity per month.
- {masked} names that point to a private person are replaced by "{mask}".

The farm tables that CERFRES makes from these files are identical to those made from the full export, apart from the
masked names. `fleet_registers/DE/mastr/2026-12-05/derived/DERIVED.json` names the original file and its checksum.

## Not included

| Data | Reason | Where to get it |
|---|---|---|
| CERRA reanalysis | Size (about 6.5 TB) | Copernicus Climate Data Store |
| Danish wind turbine register (Energistyrelsen) | No license stated | https://ens.dk, `scripts/fetch_dk_registers.py` in the code. Without it, set Denmark to "GEM" in `WIND_FLEET_SOURCES` of `config.py`. The results for Danish wind power then differ |
| Lists of accredited power plants in Romania (ANRE) | No license stated | https://anre.ro. Only used for corrections, which are in the code |
| Turbine map and farm list of Castilla y León | No license stated | https://energia.jcyl.es. Only used for corrections, which are in the code |
| Official capacity of Terna, MAVIR, SEAI and the ENTSO-E power statistics | The terms do not allow redistribution | See `data/official_capacity_README.md` in the code. The results for Italy, Hungary and Ireland cannot be reproduced exactly without them |
| Observed generation (ENTSO-E, NVE, Energinet) | Not input to the model | `validation.zip` of the output dataset, https://doi.org/10.5281/zenodo.25864703 |

Code: https://doi.org/10.5281/zenodo.25878597
"""

TZ_README = """# TransitionZero rows of the Global Solar Power Tracker

The rows in this zip file come from the TransitionZero Solar Asset Mapper through Global Energy Monitor's Global Solar
Power Tracker, February 2026. They are unchanged.

License: CC BY-NC 4.0 (https://creativecommons.org/licenses/by-nc/4.0/), no commercial use.
Credit: TransitionZero and Global Energy Monitor.

README.md in `{open_zip}` describes their use.
"""

#LICENSE.md of entsoe-py
ENTSOE_PY_LICENSE = """MIT License

Copyright (c) EnergieID and Frank Boerman-Lima

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""


def digest(path: Path, kind: str = "sha256") -> str:
    h = hashlib.new(kind)
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 24), b""):
            h.update(block)
    return h.hexdigest()


def json_bytes(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def register_members(root: Path) -> dict[str, Path | bytes]:
    """Name in the archive -> file or content, for REGISTERS. Originals are checked against their manifest."""
    out: dict[str, Path | bytes] = {}
    for folder, (originals, derived, left_out) in REGISTERS.items():
        src, rel = root / folder, f"fleet_registers/{folder}"
        files = []
        for pattern in originals:
            found = sorted(src.glob(pattern))
            if not found:
                raise SystemExit(f"{src / pattern} is missing")
            files += found
        entries = {e["file"]: e for e in json.loads((src / "MANIFEST.json").read_text(encoding="utf-8"))}
        kept = []
        for f in files:
            if f.name not in entries or digest(f) != entries[f.name]["sha256"]:
                raise SystemExit(f"{f} differs from its manifest")
            kept.append(entries[f.name])
            out[f"{rel}/{f.name}"] = f
        for name in left_out:
            kept.append({**entries[name], "note": LEFT_OUT_NOTE + (entries[name].get("note") or "")})
        out[f"{rel}/MANIFEST.json"] = json_bytes(kept)
        for name in derived:
            f = src / "derived" / name
            if name == "DERIVED.json":
                d = json.loads(f.read_text(encoding="utf-8"))
                if isinstance(d.get("source"), str):   # Electra's holds the path on the server
                    d["source"] = d["source"].rsplit("/", 1)[-1]
                out[f"{rel}/derived/{name}"] = json_bytes(d)
            else:
                out[f"{rel}/derived/{name}"] = f
    return out


def mask_names(df, columns: list[str]) -> int:
    """Replace names that point to a private person in place, and return how many different ones there were."""
    hits = set()
    for c in columns:
        if c in df.columns:
            s = df[c].astype("string")
            bad = s.str.contains(PERSON, regex=True).fillna(False).to_numpy(dtype=bool)
            hits |= set(s[bad])
            df.loc[bad, c] = MASK
    return len(hits)


def mastr_subset(snapshot: Path, out: Path) -> dict:
    """Write the units of a MaStR snapshot that the model reads to out/derived, and return the counts."""
    import fleet_mastr as fm
    derived = out / "derived"
    (derived / "solar_units").mkdir(parents=True)

    raw = fm.read_wind_units(snapshot)
    used, _ = fm.prepare_units(raw)
    wind = raw.loc[used.index, [c for c in WIND_COLUMNS if c in raw.columns]].copy()
    wind.loc[(used["park"].notna() | used["lokation"].notna()).to_numpy(), "NameStromerzeugungseinheit"] = None
    masked = mask_names(wind, ["NameStromerzeugungseinheit", "NameWindpark"])
    wind.to_parquet(derived / "wind_units.parquet", index=False)
    info = {"wind_units": len(raw), "wind_kept": len(wind)}

    raw = fm.read_solar_units(snapshot)
    units, _ = fm.solar_units(raw)
    plant = fm.split_pv(units)
    at_plant = plant.notna()
    plants = raw.loc[units.index[at_plant]].copy()
    named = units.loc[at_plant, "park"].notna().groupby(plant[at_plant]).transform("any")   # the plant has a name
    plants.loc[named.to_numpy(dtype=bool), "NameStromerzeugungseinheit"] = None
    masked += mask_names(plants, ["NameStromerzeugungseinheit", "NameDesSolarparks"])
    other = raw.loc[units.index[~at_plant], [c for c in OTHER_PV_COLUMNS if c in raw.columns]]
    #the units keep their order within each file, so that sums are equal to the last digit
    plants.to_parquet(derived / "solar_units" / "part-plants.parquet", index=False)
    other.to_parquet(derived / "solar_units" / "part-other.parquet", index=False, compression="zstd")
    info.update(solar_units=len(raw), plant_units=len(plants), other_units=len(other), masked=masked)
    meta = fm.snapshot_meta(snapshot)
    meta["changes"] = ("Subset made by scripts/build_input_archive.py of CERFRES: only units and columns the model "
                       "reads, PV units outside ground-mounted plants of at least 1 MWp without number, name and "
                       f"place, {masked} names that point to a private person masked")
    meta["rows_in_this_archive"] = {k: info[k] for k in ("wind_kept", "plant_units", "other_units")}
    (derived / fm.MARKER).write_bytes(json_bytes(meta))
    return info


def write_zip(path: Path, members: dict[str, Path | bytes]) -> None:
    """Write the members under TOP, then read every one back and compare it."""
    sums = {}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for name, item in sorted(members.items()):
            data = item if isinstance(item, bytes) else item.read_bytes()
            if SERVER_PATH in data:
                raise SystemExit(f"{name} contains a path of the server")
            if "/DK/" in name or not data:
                raise SystemExit(f"{name} is empty or must not be in the archive")
            info = zipfile.ZipInfo(f"{TOP}/{name}", time.localtime()[:6])
            info.external_attr, info.compress_type = 0o644 << 16, zipfile.ZIP_DEFLATED
            z.writestr(info, data)
            sums[info.filename] = hashlib.md5(data).hexdigest()
    with zipfile.ZipFile(path) as z:
        if sorted(z.namelist()) != sorted(sums):
            raise SystemExit(f"{path}: the members differ from the list")
        for name, md5 in sums.items():
            if hashlib.md5(z.read(name)).hexdigest() != md5:
                raise SystemExit(f"{path}: {name} differs from its source")
    print(f"{path.name}: {len(sums)} files, {path.stat().st_size / 1e6:.1f} MB, all read back and equal", flush=True)


def build(out: Path) -> None:
    if out.exists():
        raise SystemExit(f"{out} exists. Give a new folder with --out.")
    root = config.DATA_ROOT

    def rel(p: Path) -> str:
        return Path(p).relative_to(root).as_posix()

    members: dict[str, Path | bytes] = register_members(config.FLEET_REGISTER_DIR)
    for p in (config.WIND_TRACKER_CSV, config.WIND_TRACKER_BELOW_CSV, config.SOLAR_TRACKER_DISTRIBUTED_CSV,
              config.BIDDING_ZONES_GEOJSON, *sorted(config.SOLAR_POPULATION_DIR.glob("*.tif")),
              config.SOLAR_POPULATION_DIR / "MANIFEST.json"):
        members[rel(p)] = p
    members[rel(config.BIDDING_ZONES_GEOJSON.parent / "LICENSE.md")] = ENTSOE_PY_LICENSE.encode()

    solar = config.SOLAR_TRACKER_CSV
    data, folder, stem = solar.read_bytes(), rel(solar.parent), solar.stem
    open_part, tz_part, rows = cst.split(data)
    if cst.combine(open_part, tz_part, rows) != data or cst.split(open_part)[2]:
        raise SystemExit("The solar tracker cannot be put together again from its two parts")
    members[f"{folder}/{stem}{cst.OPEN}"] = open_part
    tz: dict[str, Path | bytes] = {
        "README_TransitionZero.md": TZ_README.format(open_zip=OPEN_ZIP).encode("utf-8"),
        f"{folder}/{stem}{cst.TZ}": tz_part,
        f"{folder}/{stem}{cst.ROWS}": json_bytes({"file": solar.name, "md5": hashlib.md5(data).hexdigest(),
                                                 "rows": rows}),
        f"{folder}/combine_solar_tracker.py": Path(cst.__file__)}

    with tempfile.TemporaryDirectory() as tmp:
        snapshot = config.MASTR_DIR / config.MASTR_SNAPSHOT
        info = mastr_subset(snapshot, Path(tmp))
        folder = rel(snapshot)
        members.update({f"{folder}/{p.relative_to(tmp).as_posix()}": p for p in Path(tmp).rglob("*") if p.is_file()})
        entries = json.loads((snapshot / "MANIFEST.json").read_text(encoding="utf-8"))
        members[f"{folder}/MANIFEST.json"] = json_bytes(
            [{**e, "note": LEFT_OUT_NOTE + (e.get("note") or "")} for e in entries])
        readme = README.format(version=config.CERFRES_VERSION, open_zip=OPEN_ZIP, tz_zip=TZ_ZIP, mask=MASK,
                               tz_rows=f"{len(rows):,}", **{k: f"{v:,}" for k, v in info.items()}).encode("utf-8")
        members["README.md"] = readme
        out.mkdir(parents=True)
        write_zip(out / OPEN_ZIP, members)
        write_zip(out / TZ_ZIP, tz)
    (out / "README.md").write_bytes(readme)
    (out / "MD5SUMS.txt").write_text(
        "".join(f"{digest(out / n, 'md5')}  {n}\n" for n in (OPEN_ZIP, TZ_ZIP, "README.md")), encoding="utf-8")
    print(f"{info}, TransitionZero rows {len(rows)}\nWritten to {out}", flush=True)


def load_tables(target: Path, data_root: Path | None) -> None:
    """Pickle the farm tables of the model, read from data_root (default: the original files)."""
    if data_root is not None:
        for name in FROM_ARCHIVE:
            setattr(config, name, data_root / Path(getattr(config, name)).relative_to(config.DATA_ROOT))
    import weather_energy_monthly as w
    kept, excluded = w.load_wind_tracker(verbose=False)
    pv = w.load_pv_tracker(verbose=False)
    distributed = w.load_distributed_pv_tracker(verbose=False)
    scaling = pv.attrs.get("pv_scaling")
    for t in (kept, excluded, pv, distributed):
        t.attrs = {}
    with target.open("wb") as f:
        pickle.dump({"wind": kept, "wind, excluded": excluded, "utility PV": pv, "distributed PV": distributed,
                     "scaling of utility PV": scaling}, f)


def difference(a, b) -> str | None:
    """None if the tables are identical apart from masked names, else what differs."""
    import numpy as np
    import pandas as pd
    if dataclasses.is_dataclass(a) and type(a) is type(b):
        a, b = vars(a), vars(b)
    if isinstance(a, dict) and isinstance(b, dict):
        if list(a) != list(b):
            return "other keys"
        return next((f"{k}: {d}" for k in a if (d := difference(a[k], b[k])) is not None), None)
    if isinstance(a, (pd.Series, np.ndarray)):
        a, b = pd.DataFrame(a), pd.DataFrame(b)
    if not isinstance(a, pd.DataFrame):
        return None if a == b or (a != a and b != b) else f"{a} and {b}"
    a = a.copy()
    if "Project Name" in a and a.shape == b.shape:
        german = a["GEM phase ID"].astype(str).str.startswith("MASTR:").to_numpy()
        a.loc[german & (b["Project Name"] == MASK).to_numpy(), "Project Name"] = MASK
    try:
        pd.testing.assert_frame_equal(a, b, check_exact=True)
    except AssertionError as e:
        return str(e)
    return None


def check(out: Path) -> int:
    for line in (out / "MD5SUMS.txt").read_text(encoding="utf-8").splitlines():
        md5, name = line.split("  ")
        if digest(out / name, "md5") != md5:
            raise SystemExit(f"{name} differs from MD5SUMS.txt")
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        for name in (OPEN_ZIP, TZ_ZIP):
            with zipfile.ZipFile(out / name) as z:
                z.extractall(tmp)
        subprocess.run([sys.executable, str(tmp / TOP / "Solar_data/combine_solar_tracker.py")], check=True)
        jobs = [subprocess.Popen([sys.executable, __file__, "--load", str(tmp / f"{k}.pkl"), *extra])
                for k, extra in (("original", []), ("archive", ["--root", str(tmp / TOP)]))]
        if any([j.wait() for j in jobs]):
            raise SystemExit("Loading the farm tables failed")
        original, archive = (pickle.loads((tmp / f"{k}.pkl").read_bytes()) for k in ("original", "archive"))
    bad = 0
    for name, table in original.items():
        d = difference(table, archive[name])
        names = archive[name]["Project Name"] if name in ("wind", "utility PV") else []
        masked = f", {sum(n == MASK for n in names)} with a masked name" if len(names) else ""
        size = f"{len(table)} rows" if hasattr(table, "columns") else type(table).__name__
        print(f"{name}: {size}{masked}, " + (f"DIFFERENT: {d}" if d else "identical"), flush=True)
        bad += d is not None
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", type=Path, default=config.DATA_ROOT / "highres-renewable-dataset"
                   / f"zenodo-input-data-v{config.CERFRES_VERSION}")
    p.add_argument("--check", action="store_true", help="compare the farm tables made from the archive with the originals")
    p.add_argument("--load", type=Path, help=argparse.SUPPRESS)
    p.add_argument("--root", type=Path, help=argparse.SUPPRESS)
    a = p.parse_args(argv)
    if a.load:
        load_tables(a.load, a.root)
        return 0
    if a.check:
        return check(a.out)
    build(a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
