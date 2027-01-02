#!/usr/bin/env python3
"""Put the two parts of Global Energy Monitor's solar tracker in the CERFRES input archive together again.

    python combine_solar_tracker.py [FOLDER]

The rows that the tracker takes from the TransitionZero Solar Asset Mapper are licensed under CC BY-NC 4.0 and are
therefore archived apart from the other rows (CC BY 4.0). FOLDER (default: the folder of this file) has to hold both
parts and the .json file with the row numbers. The result is written next to them under the original file name and is
byte for byte the file that CERFRES reads, which is checked. An existing file is not overwritten. Only the standard
library is needed.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import sys
from pathlib import Path

ID_COLUMNS = ("Other IDs (location)", "Other IDs (unit/phase)")
TZ_ID = re.compile(r"(?:^|[\s,;])TZ\s*:")
OPEN, TZ, ROWS = "_open-part.csv", "_transitionzero-part.csv", "_transitionzero-rows.json"


def records(data: bytes) -> list[bytes]:
    """The records of a CSV file as they are, line ends included. A quoted field may contain line breaks."""
    out, pending = [], b""
    for line in io.BytesIO(data):
        pending += line
        if pending.count(b'"') % 2 == 0:
            out.append(pending)
            pending = b""
    return out + ([pending] if pending else [])


def split(data: bytes) -> tuple[bytes, bytes, list[int]]:
    """(part without TransitionZero IDs, part with them, their record numbers). Both parts start with the header,
    which is record 0."""
    recs = records(data)

    def fields(rec: bytes) -> list[str]:
        return next(csv.reader(io.StringIO(rec.decode("latin-1"), newline=""), delimiter=";"), [])

    header = fields(recs[0])
    cols = [header.index(c) for c in ID_COLUMNS]
    rows = []
    for i, rec in enumerate(recs[1:], 1):
        if b"TZ" in rec:
            f = fields(rec)
            if any(c < len(f) and TZ_ID.search(f[c]) for c in cols):
                rows.append(i)
    chosen = set(rows)
    return (b"".join(r for i, r in enumerate(recs) if i not in chosen),
            recs[0] + b"".join(recs[i] for i in rows), rows)


def combine(open_part: bytes, tz_part: bytes, rows: list[int]) -> bytes:
    """The inverse of split()."""
    rest, tz, chosen = records(open_part), iter(records(tz_part)[1:]), set(rows)
    total, rest = len(rest) + len(rows), iter(rest)
    return b"".join(next(tz) if i in chosen else next(rest) for i in range(total))


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    folder = Path(args[0]) if args else Path(__file__).resolve().parent
    found = sorted(folder.glob("*" + ROWS))
    if len(found) != 1:
        raise SystemExit(f"Expected one *{ROWS} in {folder}, found {len(found)}")
    info = json.loads(found[0].read_text(encoding="utf-8"))
    stem, out = found[0].name[: -len(ROWS)], folder / info["file"]
    if out.exists():
        raise SystemExit(f"{out} exists already")
    parts = [folder / (stem + OPEN), folder / (stem + TZ)]
    for p in parts:
        if not p.is_file():
            raise SystemExit(f"{p} is missing. Extract both zip files of the archive into the same folder.")
    data = combine(parts[0].read_bytes(), parts[1].read_bytes(), info["rows"])
    if hashlib.md5(data).hexdigest() != info["md5"]:
        raise SystemExit(f"The combined table differs from the original {info['file']}")
    out.write_bytes(data)
    print(f"{out}: {len(data)} bytes, equal to the original", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
