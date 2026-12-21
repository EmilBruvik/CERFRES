#!/usr/bin/env python3
"""Fail if a file that git would commit contains a withheld official-capacity value (step 9).

Scans every tracked file and every untracked file that .gitignore does not ignore (git ls-files
--cached --others --exclude-standard) for the values of the rows marked Redistributable = no in
the current full tables (official_tables.full_paths(): Terna, ENTSO-E NGC, MAVIR, SEAI), in every
spelling of the thousands and decimals ("1 234.5", "1234.5", "1,234.5", "1 234,5") and rounded to
one decimal or an integer. Decimal values of four or more significant digits are found anywhere;
whole numbers and three-digit values only near a cue of their source (its name or its country):
see scripts/withheld_values.py. CSV files are read cell by cell.

    python scripts/check_withheld.py            # exit 1 on a leak, 0 if clean or skipped
    python scripts/check_withheld.py --strict   # exit 2 if the full tables are not available

As a git pre-commit hook (.git/hooks/pre-commit):

    #!/bin/sh
    exec python scripts/check_withheld.py

Without the full tables (a fresh clone without the drive) it prints that it skipped and exits 0,
unless --strict. The values it prints are not written anywhere.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import official_tables  # noqa: E402
import withheld_values as wv  # noqa: E402

MAX_BYTES = 50 << 20
SKIPPED, CLEAN, LEAKS = "skipped", "clean", "leaks"


def repo_files(repo: Path = REPO) -> list[str]:
    """Paths (relative, '/') git would commit: tracked, and untracked but not ignored."""
    res = subprocess.run(["git", "-C", str(repo), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                         capture_output=True, check=True)
    return sorted({p for p in res.stdout.decode("utf-8", "surrogateescape").split("\0") if p})


def file_text(path: Path) -> str | None:
    """The text to scan, or None for a binary, unreadable or very large file."""
    try:
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data[:8192]:
        return None
    if path.suffix.lower() == ".csv":
        try:
            return wv.read_text(path)
        except (UnicodeDecodeError, Exception):   # a malformed CSV: scan it as plain text
            pass
    return data.decode("utf-8", errors="replace")


def scan(repo: Path = REPO, tables: list[Path] | None = None, files: list[str] | None = None
         ) -> tuple[str, list[str]]:
    """(SKIPPED | CLEAN | LEAKS, lines '<path>:<line>: <value> (<row>)')."""
    if tables is None:
        full = official_tables.full_paths()
        if full is None:
            return SKIPPED, [f"full official tables not found under {official_tables.full_root()}"]
        tables = list(full.values())
    withheld = wv.find_withheld(tables)
    out = []
    for rel in (repo_files(repo) if files is None else files):
        text = file_text(repo / rel)
        if not text:
            continue
        for offset, v, row in wv.find_leaks(text, withheld, Path(rel).name):
            line = text.count("\n", 0, offset) + 1
            out.append(f"{rel}:{line}: {v:g} ({row}, Redistributable = no)")
    return (LEAKS if out else CLEAN), out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--strict", action="store_true", help="fail (exit 2) if the full tables are not available")
    args = parser.parse_args(argv)
    status, lines = scan()
    if status == SKIPPED:
        print(f"check_withheld: SKIPPED ({lines[0]})", file=sys.stderr)
        return 2 if args.strict else 0
    if status == LEAKS:
        print(f"check_withheld: {len(lines)} withheld values in files git would commit:", file=sys.stderr)
        for line in lines:
            print(f"  {line}", file=sys.stderr)
        return 1
    print("check_withheld: clean (no withheld value in any tracked or committable file)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
