#!/usr/bin/env python3
"""Download the WorldPop population rasters the distributed-PV grid needs (step 5b).

The gridded distributed PV of each country is spread by population
(weather_energy_monthly.MonthlyRunner._country_population_cell_weights), from WorldPop's 2026
constrained, UN-adjusted 1 km rasters (release R2025A), one GeoTIFF per country in
config.SOLAR_POPULATION_DIR. Before step 5b only the 19 countries with a row in GEM's distributed
tracker had one; a country whose distributed PV now comes from its official total (Belgium,
Bulgaria, ...) would otherwise fall back to its farms' cells. This script downloads the missing
rasters of every country in weather_energy_monthly.POP_COUNTRY_TO_ISO3; files already present are
left alone (never overwritten), and each download is recorded in the folder's MANIFEST.json
(scripts/fetch_util.py).

WorldPop, CC BY 4.0 (https://www.worldpop.org/; "WorldPop (www.worldpop.org - School of Geography
and Environmental Science, University of Southampton)").

    python scripts/fetch_worldpop.py [--dir DIR] [--dry-run]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import fetch_util

URL = ("https://data.worldpop.org/GIS/Population/Global_2015_2030/R2025A/2026/{ISO3}/v1/1km_ua/constrained/"
       "{iso3}_pop_2026_CN_1km_R2025A_UA_v1.tif")
LICENCE = "CC BY 4.0"
LICENCE_URL = "https://www.worldpop.org/methods/populations (data licence: CC BY 4.0)"


def filename(iso3: str) -> str:
    return f"{iso3}_pop_2026_CN_1km_R2025A_UA_v1.tif"


def missing(directory: Path, codes) -> list[str]:
    return sorted(c for c in set(codes) if not (directory / filename(c)).is_file())


def main(argv: list[str] | None = None) -> None:
    import weather_energy_monthly as wem

    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dir", type=Path, default=config.SOLAR_POPULATION_DIR)
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    todo = missing(args.dir, wem.POP_COUNTRY_TO_ISO3.values())
    print(f"{len(todo)} rasters missing in {args.dir}: {', '.join(todo) or 'none'}", flush=True)
    if args.dry_run:
        return
    for iso3 in todo:
        url = URL.format(ISO3=iso3.upper(), iso3=iso3)
        try:
            path, _, _ = fetch_util.fetch(url, args.dir, filename(iso3), LICENCE, LICENCE_URL,
                                          note="WorldPop Global2 R2025A, 2026, constrained, UN-adjusted, 1 km")
            print(f"{iso3}: {path.stat().st_size} bytes", flush=True)
        except Exception as e:  # a country WorldPop does not offer under this code
            print(f"{iso3}: not downloaded ({e})", flush=True)


if __name__ == "__main__":
    main()
