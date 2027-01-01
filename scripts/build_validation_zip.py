#!/usr/bin/env python3
"""validation.zip of a release: the observations and the CERFRES series and scores behind the paper's validation.

    python scripts/build_validation_zip.py [--out DIR]

Writes validation.zip and validation.zip.md5 to DIR (default: the upload folder of scripts/publish_zenodo.py). An
existing validation.zip is refused. Contents, all under validation/:

  README.md              files, sources and terms
  ENTSO-E/{year}/        monthly generation per production type, 2015-2025, the files the release was made with
                         (config.ACTUAL_GENERATION_DIR; links are followed, its xml/ and logs/ are left out)
  NVE/                   production per Norwegian wind farm
  EnergiDataService_DK/  generation per Danish region
  GEM/                   the tracker tables published with 1.2.0 (wind; distributed solar). The table of solar farms is
                         not among them: it holds rows of the TransitionZero Solar Asset Mapper (CC BY-NC 4.0)
  cerfres/               the folder written by scripts/export_validation_archive.py: simulated Norwegian farms and
                         benchmark scores, already checked there for capacities that may not be redistributed

Every member is read back from the finished zip and compared by size and checksum before the zip gets its name.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config

YEARS = range(2015, 2026)
SERVER_PATH = b"/Data/gfi/"

README = """# Validation data of CERFRES {version}

| Folder | Content | Source and terms |
|---|---|---|
| `ENTSO-E/` | Hourly or quarter-hourly generation per production type, one file per month, 2015-2025. The files of 2025 were downloaded on 23 December 2026, the others in 2025 | ENTSO-E Transparency Platform. No standard open license, the terms of the platform apply |
| `NVE/` | Production per Norwegian wind farm, 2002-2025 (UTC+1). The paper uses 2015-2025 | Norwegian Water Resources and Energy Directorate (NVE). No standard open license. NVE allows the use of the data if NVE is named as the source and the content is presented without changes ([terms](https://www.nve.no/energi/energisystem/vindkraft-paa-land/data-for-utbygde-vindkraftverk-i-norge/)) |
| `EnergiDataService_DK/` | Hourly solar and wind generation per Danish region, 2021-2025 (UTC). The paper uses solar in 2023 | Energinet, Energi Data Service, CC BY 4.0 |
| `GEM/` | Global Wind Power Tracker and the distributed part of the Global Solar Power Tracker, February 2026 | Global Energy Monitor, CC BY 4.0 |
| `cerfres/` | Simulated series of the Norwegian wind farms, and the scores and official capacities of the benchmark. See `cerfres/README.md` | CERFRES, CC BY 4.0. Terms of the sources in `cerfres/README.md` |

The files of ENTSO-E, NVE, Energinet and Global Energy Monitor are copies of sources that are updated continuously.
"""


def members(entsoe: Path, nve: Path, dk: Path, gem: Path, cerfres: Path) -> list[tuple[str, Path]]:
    """(name in the zip, file) of every member but the README; stops if a file is missing or unexpected."""
    out = []
    for year in YEARS:
        for month in range(1, 13):
            name = f"{year}_{month:02d}_AggregatedGenerationPerType_16.1.B_C_r3.csv"
            out.append((f"ENTSO-E/{year}/{name}", entsoe / str(year) / name))
    out.append((f"NVE/{nve.name}", nve))
    for folder, source in (("EnergiDataService_DK", dk), ("GEM", gem)):
        files = sorted(source.glob("*.csv"))
        if not files:
            raise SystemExit(f"No CSV files in {source}")
        out += [(f"{folder}/{f.name}", f) for f in files]
    inner = sorted(f for f in cerfres.rglob("*") if f.is_file())
    if cerfres / "README.md" not in inner:
        raise SystemExit(f"{cerfres} is not a folder of scripts/export_validation_archive.py")
    for f in inner:
        if SERVER_PATH in f.read_bytes():
            raise SystemExit(f"{f} contains a path of the server")
    out += [(f"cerfres/{f.relative_to(cerfres).as_posix()}", f) for f in inner]
    missing = [str(f) for _, f in out if not f.is_file() or not f.stat().st_size]
    if missing:
        raise SystemExit("Missing or empty: " + ", ".join(missing[:5]) + f" ({len(missing)} in all)")
    return out


def digest(stream) -> tuple[int, str]:
    h, n = hashlib.md5(), 0
    for block in iter(lambda: stream.read(1 << 24), b""):
        h.update(block)
        n += len(block)
    return n, h.hexdigest()


def build(files: list[tuple[str, Path]], readme: str, out: Path) -> str:
    """Write the zip and its .md5 file, and return the checksum."""
    if out.exists():
        raise SystemExit(f"{out} exists. Move it away to build a new one.")
    out.parent.mkdir(parents=True, exist_ok=True)
    part, start = out.with_name(out.name + ".part"), time.time()
    sums = {}
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, allowZip64=True, compresslevel=6) as z:
        z.writestr("validation/README.md", readme)
        for i, (name, path) in enumerate(files, 1):
            h, n = hashlib.md5(), 0
            info = zipfile.ZipInfo.from_file(path, f"validation/{name}")
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            with path.open("rb") as fin, z.open(info, "w") as fout:
                for block in iter(lambda: fin.read(1 << 24), b""):
                    h.update(block)
                    n += len(block)
                    fout.write(block)
            sums[info.filename] = (n, h.hexdigest())
            if i % 24 == 0 or i == len(files):
                print(f"{i} of {len(files)} files, {time.time() - start:.0f} s", flush=True)
    with zipfile.ZipFile(part) as z:
        if sorted(z.namelist()) != sorted([*sums, "validation/README.md"]):
            raise SystemExit(f"{part}: the members differ from the list")
        for name, expected in sums.items():
            with z.open(name) as f:
                if digest(f) != expected:
                    raise SystemExit(f"{part}: {name} differs from its source")
    with part.open("rb") as f:
        size, md5 = digest(f)
    part.rename(out)
    out.with_name(out.name + ".md5").write_text(f"{md5}  {out.name}\n", encoding="utf-8")
    print(f"{out}: {len(sums) + 1} files, {size / 1e6:.1f} MB, md5 {md5}, all read back and equal")
    return md5


def main(argv: list[str] | None = None) -> int:
    version, root = config.CERFRES_VERSION, config.DATA_ROOT
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", type=Path, default=root / "highres-renewable-dataset" / f"zenodo-upload-v{version}")
    p.add_argument("--entsoe", type=Path, default=config.ACTUAL_GENERATION_DIR)
    p.add_argument("--nve", type=Path,
                   default=root / "Wind_data/farm_production/vindprod2002-2025_kraftverk_utcplus1.csv")
    p.add_argument("--dk", type=Path, default=root / "Actual_Generation/EnergiDataService_DK")
    p.add_argument("--gem", type=Path, default=root / "validation/GEM")
    p.add_argument("--cerfres", type=Path, default=root / "validation" / f"archive_{version}")
    a = p.parse_args(argv)
    build(members(a.entsoe, a.nve, a.dk, a.gem, a.cerfres), README.format(version=version), a.out / "validation.zip")
    return 0


if __name__ == "__main__":
    sys.exit(main())
