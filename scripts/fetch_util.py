#!/usr/bin/env python3
"""Download a URL into the fleet-register layout and record it in the snapshot's MANIFEST.json.

Layout (docs/fleet_sources.md):

    <root>/<group>/<source>/<YYYY-MM-DD>/<file>
    <root>/<group>/<source>/<YYYY-MM-DD>/MANIFEST.json

root is config.FLEET_REGISTER_DIR; group is a country code (DE, FR, ...) or a collection such as
"official_capacity"; the date is the retrieval date. MANIFEST.json holds one entry per file:
file, url, retrieved (UTC, ISO 8601), sha256, bytes, licence, licence_url, note.

A file that is already in the manifest with a matching sha256 is not downloaded again, so a run
can be resumed. Files are written to a temporary name and renamed when complete. HTTP 429 and
503 are retried after the server's Retry-After (or 60 s).

    python scripts/fetch_util.py URL GROUP SOURCE FILENAME --licence "CC BY 4.0" [--licence-url URL]
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config

MANIFEST = "MANIFEST.json"
USER_AGENT = "CERFRES-fleet-fetch/1.0 (research; python-requests)"
FILE_MODE = 0o644
DIR_MODE = 0o755


def today() -> str:
    return dt.date.today().isoformat()


def snapshot_dir(group: str, source: str, date: str | None = None, root: str | Path | None = None,
                 create: bool = True) -> Path:
    """<root>/<group>/<source>/<date>/, created with mode 755 if create."""
    root = Path(config.FLEET_REGISTER_DIR if root is None else root)
    path = root / group / source / (date or today())
    if create:
        # One level at a time, so each new directory gets mode 755 whatever the umask.
        current = root
        for part in path.relative_to(root).parts:
            current = current / part
            if not current.is_dir():
                current.mkdir()
                os.chmod(current, DIR_MODE)
    return path


def sha256_of(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def read_manifest(directory: str | Path) -> list[dict]:
    path = Path(directory) / MANIFEST
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def write_manifest(directory: str | Path, entries: list[dict]) -> Path:
    path = Path(directory) / MANIFEST
    tmp = path.with_suffix(".json.part")
    tmp.write_text(json.dumps(entries, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(tmp, FILE_MODE)
    tmp.replace(path)
    return path


def manifest_entry(directory: str | Path, filename: str) -> dict | None:
    for entry in read_manifest(directory):
        if entry["file"] == filename:
            return entry
    return None


def record(directory: str | Path, entry: dict) -> None:
    """Add or replace the manifest entry for entry['file']."""
    entries = [e for e in read_manifest(directory) if e["file"] != entry["file"]]
    entries.append(entry)
    entries.sort(key=lambda e: e["file"])
    write_manifest(directory, entries)


# Query parameters that are credentials: never printed, logged, raised or written to a MANIFEST.
SECRET_PARAMS = ("securityToken",)
REDACTED = "REDACTED"


class FetchError(requests.RequestException):
    """A download failed. The message names the URL with its secret parameters removed. A
    RequestException, so callers that catch those still do; it carries no request or response."""


def redact_url(url: str, secret_params=SECRET_PARAMS) -> str:
    """url without the values of its secret query parameters (the parameter itself is dropped)."""
    parts = urllib.parse.urlsplit(url)
    pairs = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    if not any(k in secret_params for k, _ in pairs):
        return url                                   # unchanged, byte for byte
    keep = [(k, v) for k, v in pairs if k not in secret_params]
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(keep, safe=":-")))


def redact_text(text: str, secrets) -> str:
    """text with every secret value replaced by REDACTED."""
    for s in secrets:
        if s:
            text = text.replace(str(s), REDACTED)
            text = text.replace(urllib.parse.quote(str(s), safe=""), REDACTED)
    return text


def _download_requests(url, tmp, timeout, retries, session, post_json, params=None, ok_status=None,
                       secrets=(), shown_url=None):
    http = session or requests.Session()
    shown = shown_url or url
    for attempt in range(retries + 1):
        try:
            if post_json is None:
                resp = http.get(url, params=params, timeout=timeout, stream=True, headers={"User-Agent": USER_AGENT})
            else:
                resp = http.post(url, params=params, json=post_json, timeout=timeout, stream=True,
                                 headers={"User-Agent": USER_AGENT})
        except requests.RequestException as err:
            # The exception text can carry the full URL with its query string.
            raise FetchError(f"request to {shown} failed: {redact_text(type(err).__name__ + ': ' + str(err), secrets)}") from None
        if resp.status_code in (429, 503) and attempt < retries:
            wait = float(resp.headers.get("Retry-After", 60))
            print(f"  HTTP {resp.status_code} for {shown}; waiting {wait:.0f} s", flush=True)
            resp.close()
            time.sleep(wait)
            continue
        if not (resp.status_code < 400 if ok_status is None else resp.status_code in ok_status):
            status = resp.status_code
            resp.close()
            raise FetchError(f"HTTP {status} for {shown}")
        with open(tmp, "wb") as f:
            for chunk in resp.iter_content(1 << 20):
                f.write(chunk)
        return resp.status_code


def _download_curl(url, tmp, timeout, retries, post_json):
    """System curl, for hosts whose certificate chain Python's store cannot verify (curl on
    Windows uses the system store). Verification stays on."""
    cmd = ["curl", "-sSL", "--fail", "-m", str(int(timeout)), "--retry", str(retries), "-A", USER_AGENT, "-o", str(tmp)]
    if post_json is not None:
        cmd += ["-H", "Content-Type: application/json", "--data-binary", json.dumps(post_json)]
    subprocess.run(cmd + [url], check=True)


def fetch(
    url: str,
    directory: str | Path,
    filename: str,
    licence: str,
    licence_url: str | None = None,
    note: str | None = None,
    timeout: float = 120.0,
    retries: int = 4,
    session: requests.Session | None = None,
    post_json: dict | None = None,
    use_curl: bool = False,
    params: dict | None = None,
    secret_params: tuple[str, ...] = SECRET_PARAMS,
    ok_status: tuple[int, ...] | None = None,
) -> tuple[Path, dict, bool]:
    """Download url to directory/filename and record it. Returns (path, entry, downloaded).

    downloaded is False when the file was already in the manifest with the same sha256.
    post_json: send this JSON body with POST (e.g. a PxWeb query); it is recorded in the
    manifest. use_curl: download with the system curl instead of requests.

    params: query parameters, sent with the request. Those named in secret_params (an API
    token) are sent but never recorded, printed or put in an error message: the MANIFEST's
    url and params leave them out, and the saved file is checked not to contain them.
    ok_status: HTTP statuses whose body is saved (default: any below 400). An API that
    answers "no data" with 400 and an XML body can be saved with ok_status=(200, 400); the
    status is then recorded.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / filename
    old = manifest_entry(directory, filename)
    if old is not None and path.is_file() and sha256_of(path) == old["sha256"]:
        return path, old, False

    params = dict(params or {})
    secrets = [str(v) for k, v in params.items() if k in secret_params and v]
    secrets += [v for k, v in urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query) if k in secret_params and v]
    public_params = {k: v for k, v in params.items() if k not in secret_params}
    shown_url = redact_url(url, secret_params)
    if public_params:
        shown_url += ("&" if "?" in shown_url else "?") + urllib.parse.urlencode(public_params, safe=":-")

    tmp = path.with_name(path.name + ".part")
    status = None
    if use_curl:
        if secrets:
            raise ValueError("use_curl would put a secret parameter on curl's command line")
        if params:
            url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        _download_curl(url, tmp, timeout, retries, post_json)
    else:
        status = _download_requests(url, tmp, timeout, retries, session, post_json, params, ok_status, secrets,
                                    shown_url)
    if secrets:
        body = tmp.read_bytes()
        if any(s.encode() in body for s in secrets):
            tmp.unlink()
            raise FetchError(f"the answer from {shown_url} contains a secret parameter; not saved")
    try:
        os.chmod(tmp, FILE_MODE)
    except PermissionError:
        pass
    tmp.replace(path)

    entry = {
        "file": filename,
        "url": shown_url,
        "retrieved": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "sha256": sha256_of(path),
        "bytes": path.stat().st_size,
        "licence": licence,
        "licence_url": licence_url,
        "note": note,
    }
    if params:
        entry["params"] = public_params
        if secrets:
            entry["secret_params_removed"] = sorted(k for k in params if k in secret_params)
    if status is not None and ok_status is not None:
        entry["http_status"] = status
    if post_json is not None:
        entry["post_json"] = post_json
    record(directory, entry)
    return path, entry, True


# ---------------------------------------------------------------------------------------- xlsx

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
       "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}


def _col_index(ref: str) -> int:
    letters = "".join(ch for ch in ref if ch.isalpha())
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch.upper()) - 64
    return n - 1


def xlsx_sheet_names(path: str | Path) -> list[str]:
    with zipfile.ZipFile(path) as z:
        wb = ET.fromstring(z.read("xl/workbook.xml"))
    return [s.get("name") for s in wb.find("m:sheets", _NS)]


def read_xlsx(path: str | Path, sheet: str | int = 0) -> list[list]:
    """Cell values of one sheet as rows of lists (numbers as float, text as str, empty None).

    Standard library only (the cyclone1 environment has no openpyxl). Formulas give their
    cached value; dates stay serial numbers.
    """
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        shared = []
        if "xl/sharedStrings.xml" in names:
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", _NS):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t")))
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        sheets = wb.find("m:sheets", _NS)
        entries = list(sheets)
        target_sheet = entries[sheet] if isinstance(sheet, int) else next(s for s in entries if s.get("name") == sheet)
        rid = target_sheet.get(f"{{{_NS['r']}}}id")
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        target = next(r.get("Target") for r in rels if r.get("Id") == rid)
        target = target.lstrip("/")
        if not target.startswith("xl/"):
            target = "xl/" + target
        root = ET.fromstring(z.read(target))
    rows: list[list] = []
    for row in root.iter(f"{{{_NS['m']}}}row"):
        r = int(row.get("r")) - 1
        while len(rows) <= r:
            rows.append([])
        values = rows[r]
        for c in row.findall("m:c", _NS):
            col = _col_index(c.get("r"))
            kind = c.get("t")
            v = c.find("m:v", _NS)
            if kind == "inlineStr":
                val = "".join(t.text or "" for t in c.iter(f"{{{_NS['m']}}}t"))
            elif v is None:
                val = None
            elif kind == "s":
                val = shared[int(v.text)]
            elif kind in ("str", "e"):
                val = v.text
            elif kind == "b":
                val = v.text == "1"
            else:
                try:
                    val = float(v.text)
                except (TypeError, ValueError):
                    val = v.text
            while len(values) <= col:
                values.append(None)
            values[col] = val
    return rows


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url")
    parser.add_argument("group", help="country code or collection, e.g. DE or official_capacity")
    parser.add_argument("source", help="source name, e.g. mastr")
    parser.add_argument("filename")
    parser.add_argument("--licence", required=True)
    parser.add_argument("--licence-url")
    parser.add_argument("--note")
    parser.add_argument("--date", help="snapshot date (default: today)")
    parser.add_argument("--root", type=Path, help="default: config.FLEET_REGISTER_DIR")
    args = parser.parse_args(argv)
    directory = snapshot_dir(args.group, args.source, args.date, args.root)
    path, entry, downloaded = fetch(args.url, directory, args.filename, args.licence, args.licence_url, args.note)
    print(f"{'Downloaded' if downloaded else 'Already present'}: {path} ({entry['bytes']} bytes, sha256 {entry['sha256']})")


if __name__ == "__main__":
    main()
