#!/usr/bin/env python3
"""Upload a release to a draft on Zenodo. The script never publishes: that is done on the draft's web page.

    python scripts/publish_zenodo.py plan     --record main     files, sizes and the storage to assign (no network)
    python scripts/publish_zenodo.py create   --record main     the draft and its reserved DOI
    python scripts/publish_zenodo.py upload   --record main     all files (repeat to continue after an interruption)
    python scripts/publish_zenodo.py metadata --record main     version, date, description and links
    python scripts/publish_zenodo.py check    --record main     draft against the local list, before publishing

Records, all from the one release folder (--files, scripts/build_release_archives.py), where nothing is moved:
  main     new version of the existing dataset: everything except the as-built grid, and validation.zip
  asbuilt  a dataset of its own: the zips of the as-built grid. Its first version is a new record; for later ones,
           give the record of the latest version with --previous
  full     new version of the existing dataset with all files, instead of main and asbuilt

A record holds 50 GB. More must be assigned to the draft on its web page ("Manage storage") between create and
upload. The access token (scopes deposit:write and deposit:actions) is read from ZENODO_TOKEN.

create starts from the latest published version, whose files Zenodo copies into the draft. upload removes from the
draft, and only there, every file that is not in the local list, and replaces a file with another checksum. Zenodo
computes a checksum of what it received, which must equal the one in MD5SUMS.txt of the release folder. Each record
gets its own MD5SUMS.txt. The folder --work (default zenodo-upload-v{version}) holds validation.zip
(scripts/build_validation_zip.py), these lists and drafts.json with the drafts and DOIs.

Descriptions: docs/zenodo_description_v{version}.html and ..._asbuilt_grid.html. {DOI_MAIN} and {DOI_ASBUILT} are
filled in, so with two records both drafts must exist before metadata. Text between <!-- separate --> marks is used
with two records, text between <!-- full --> marks with one.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import quote

import requests

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import config

API = "https://zenodo.org/api"
PREVIOUS_RECORD = 24364875      # any published version of the dataset; create goes on from the latest one
RECORDS = ("main", "asbuilt", "full")
DOI_PREFIX = "10.5281"
ASBUILT = "_asbuilt_grid_"
SUMS, VALIDATION = "MD5SUMS.txt", "validation.zip"
DEFAULT_GB, MAX_GB, MAX_FILES = 50, 200, 100
TITLE_ASBUILT = "CERFRES: Hourly European Wind and Solar Generation on a 5.5 km Grid (As-Built Fleet)"
COPIED_METADATA = ("upload_type", "access_right", "license", "creators", "keywords", "language")
ATTEMPTS, RETRY_WAIT_S = 6, 30


class ZenodoError(Exception):
    """An answer of Zenodo that a repetition does not change."""


# ---- local files

def read_sums(path: Path) -> dict[str, str]:
    """File name -> md5 of an md5sum list."""
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        md5, name = line.split(maxsplit=1)
        out[name.lstrip("*")] = md5
    return out


def local_files(record: str, release: Path, work: Path) -> dict[str, tuple[Path, str]]:
    """Name -> (file, md5) of the record's files, without its MD5SUMS.txt. Stops at anything unexpected."""
    sums = read_sums(release / SUMS)
    present = {f.name for f in release.iterdir() if f.is_file()} - {SUMS}
    if present != set(sums):
        raise SystemExit(f"{release}: files and {SUMS} differ: {sorted(present ^ set(sums))[:5]}")
    keep = {"main": lambda n: ASBUILT not in n, "asbuilt": lambda n: ASBUILT in n, "full": lambda n: True}[record]
    out = {n: (release / n, md5) for n, md5 in sums.items() if keep(n)}
    if record != "asbuilt":
        zipped = work / VALIDATION
        if not zipped.is_file():
            raise SystemExit(f"{zipped} is missing: run scripts/build_validation_zip.py first")
        out[VALIDATION] = (zipped, read_sums(work / f"{VALIDATION}.md5")[VALIDATION])
    if not out or len(out) + 1 > MAX_FILES:
        raise SystemExit(f"{len(out) + 1} files, Zenodo takes at most {MAX_FILES}")
    return out


def with_sums(files: dict[str, tuple[Path, str]], folder: Path) -> dict[str, tuple[Path, str]]:
    """The files and the record's own MD5SUMS.txt, which is written to folder."""
    text = "".join(f"{files[n][1]}  {n}\n" for n in sorted(files)).encode()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / SUMS).write_bytes(text)
    return {SUMS: (folder / SUMS, hashlib.md5(text).hexdigest()), **files}


def size_gb(files: dict[str, tuple[Path, str]]) -> float:
    return sum(p.stat().st_size for p, _ in files.values()) / 1e9


# ---- Zenodo

class Zenodo:
    def __init__(self, api: str, token: str | None):
        self.api, self._token, self._local = api.rstrip("/"), token, threading.local()

    @property
    def session(self) -> requests.Session:
        if not hasattr(self._local, "session"):
            self._local.session = requests.Session()
            if self._token:
                self._local.session.headers["Authorization"] = f"Bearer {self._token}"
        return self._local.session

    def call(self, method: str, url: str, **kwargs) -> dict:
        """One request. ConnectionError for what may pass with time, ZenodoError for the rest."""
        kwargs.setdefault("timeout", (30, 120))
        try:
            r = self.session.request(method, url, **kwargs)
        except requests.RequestException as e:
            raise ConnectionError(f"{method} {url}: {type(e).__name__}") from e
        if r.status_code == 429 or r.status_code >= 500:
            raise ConnectionError(f"{method} {url}: {r.status_code}")
        if not r.ok:
            raise ZenodoError(f"Zenodo returned {r.status_code} for {method} {url}: {r.text[:800]}")
        return r.json() if r.content else {}

    def patient(self, method: str, url: str, **kwargs) -> dict:
        """call, repeated while the connection fails. For requests that may be repeated."""
        return retry(lambda: self.call(method, url, **kwargs), f"{method} {url}")

    def latest(self, record: int) -> int:
        return int(self.patient("GET", f"{self.api}/records/{record}/versions/latest")["id"])

    def draft(self, number: int) -> dict:
        d = self.patient("GET", f"{self.api}/deposit/depositions/{number}")
        if d.get("submitted"):
            raise SystemExit(f"{number} is published already. For a new version, remove its entry in drafts.json.")
        return d

    def remote_files(self, number: int) -> dict[str, dict]:
        return {f["filename"]: f for f in self.draft(number).get("files", [])}


def retry(action, label: str):
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return action()
        except ConnectionError as e:
            if attempt == ATTEMPTS:
                raise SystemExit(f"Gave up after {ATTEMPTS} attempts: {e}")
            print(f"{label}: {e}. Attempt {attempt + 1} in {RETRY_WAIT_S * attempt} s", flush=True)
            time.sleep(RETRY_WAIT_S * attempt)


def remote_md5(item: dict) -> str:
    return str(item.get("checksum") or "").removeprefix("md5:")


def reserved_doi(draft: dict) -> str:
    """The DOI the draft will get. Zenodo builds it from the number of the draft."""
    doi = (draft.get("metadata", {}).get("prereserve_doi") or {}).get("doi")
    return doi or f"{DOI_PREFIX}/zenodo.{draft['id']}"


# ---- commands

def drafts(work: Path) -> dict:
    f = work / "drafts.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def draft_key(record: str) -> str:
    return "asbuilt" if record == "asbuilt" else "main"


def known_draft(record: str, work: Path) -> dict:
    d = drafts(work).get(draft_key(record))
    if not d:
        raise SystemExit(f"No draft for {record} yet: run create first")
    return d


def plan(record: str, files: dict) -> None:
    gb = size_gb(files)
    for name in sorted(files):
        print(f"  {files[name][0].stat().st_size / 1e6:9.1f} MB  {name}")
    print(f"{record}: {len(files) + 1} files with {SUMS}, {gb:.1f} GB")
    if gb > MAX_GB:
        raise SystemExit(f"A record holds at most {MAX_GB} GB")
    if gb > DEFAULT_GB:
        print(f'Assign {gb - DEFAULT_GB:.0f} GB or more to the draft ("Manage storage" on its page) before the upload')


def create(z: Zenodo, record: str, work: Path, previous: int | None) -> None:
    state, key = drafts(work), draft_key(record)
    if key in state:
        draft = z.draft(state[key]["id"])
        print("The draft exists already")
    else:
        if previous is None and key == "main":
            previous = PREVIOUS_RECORD
        if previous is None:
            draft = z.call("POST", f"{z.api}/deposit/depositions", json={})
        else:
            latest = z.latest(previous)
            made = z.patient("POST", f"{z.api}/deposit/depositions/{latest}/actions/newversion")
            draft = z.draft(z.patient("GET", made["links"]["latest_draft"])["id"])
            print(f"New version of record {latest}")
        state[key] = {"id": draft["id"], "doi": reserved_doi(draft), "page": draft["links"]["html"]}
        work.mkdir(parents=True, exist_ok=True)
        (work / "drafts.json").write_text(json.dumps(state, indent=1) + "\n", encoding="utf-8")
    d = state[key]
    print(f"Draft {d['id']}: {d['page']}\nReserved DOI: {d['doi']}")


def upload_file(z: Zenodo, number: int, bucket: str, name: str, path: Path, md5: str) -> str:
    def attempt():
        there = z.remote_files(number).get(name)
        if there and remote_md5(there) == md5:
            return "already there"
        if there:
            z.call("DELETE", there["links"]["self"])
        with path.open("rb") as fin:
            answer = z.call("PUT", f"{bucket}/{quote(name)}", data=fin, timeout=(30, 1800))
        if remote_md5(answer) != md5:
            raise ZenodoError(f"{name}: Zenodo received {remote_md5(answer)}, {SUMS} says {md5}")
        return "uploaded"
    return retry(attempt, name)


def upload(z: Zenodo, record: str, files: dict, work: Path, jobs: int) -> None:
    number = known_draft(record, work)["id"]
    draft = z.draft(number)
    for name, item in z.remote_files(number).items():
        if name not in files:
            z.patient("DELETE", item["links"]["self"])
            print(f"Removed from the draft: {name}", flush=True)
    bucket, total, done, start = draft["links"]["bucket"], size_gb(files), 0.0, time.time()
    order = sorted(files, key=lambda n: files[n][0].stat().st_size)
    with ThreadPoolExecutor(jobs) as pool:
        waiting = {pool.submit(upload_file, z, number, bucket, n, *files[n]): n for n in order}
        try:
            for future in as_completed(waiting):
                name = waiting[future]
                result = future.result()
                done += files[name][0].stat().st_size / 1e9
                print(f"{time.time() - start:7.0f} s  {done:6.1f} of {total:.1f} GB  {name}: {result}", flush=True)
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            print("Stopping. Uploads under way end first, then run the same command again to continue.", flush=True)
            raise
    print("All files are in the draft")


def description(record: str, version: str, state: dict, docs: Path) -> str:
    """The record's HTML with the DOIs filled in and only the text that fits one or two records."""
    asbuilt = record == "asbuilt"
    text = (docs / f"zenodo_description_v{version}{'_asbuilt_grid' if asbuilt else ''}.html").read_text(encoding="utf-8")
    drop, keep = ("separate", "full") if record == "full" else ("full", "separate")
    text = re.sub(rf"(?s)<!-- {drop} -->.*?<!-- /{drop} -->\n?", "", text)
    text = re.sub(rf"<!-- /?{keep} -->\n?", "", text)
    for mark, key in (("{DOI_MAIN}", "main"), ("{DOI_ASBUILT}", "asbuilt")):
        if mark in text:
            if key not in state:
                raise SystemExit(f"The description links to the {key} record: run create --record {key} first")
            text = text.replace(mark, state[key]["doi"])
    left = re.findall(r"\{[A-Z_]+\}|<!--.*?-->", text)
    if left:
        raise SystemExit(f"Not filled in: {left}")
    return text


def new_metadata(record: str, old: dict, main: dict, version: str, date: str, text: str, state: dict) -> dict:
    """Metadata for the draft. old: its own, main: those of the main draft, from which a new record takes authors etc."""
    m = {k: v for k, v in old.items() if k not in ("doi", "prereserve_doi")}
    links = [r for r in m.get("related_identifiers", []) if r["identifier"] not in {d["doi"] for d in state.values()}]
    if record == "asbuilt":
        m |= {k: main[k] for k in COPIED_METADATA if k in main}
        m["title"] = TITLE_ASBUILT
        links.append({"identifier": state["main"]["doi"], "relation": "isSupplementTo", "resource_type": "dataset"})
    elif record == "main":
        links.append({"identifier": state["asbuilt"]["doi"], "relation": "isSupplementedBy", "resource_type": "dataset"})
    m |= {"version": version, "publication_date": date, "description": text}
    m.pop("related_identifiers", None)
    return m | ({"related_identifiers": links} if links else {})


def metadata(z: Zenodo, record: str, work: Path, version: str, date: str, docs: Path) -> None:
    number, state = known_draft(record, work)["id"], drafts(work)
    if record != "full" and len(state) < 2:
        raise SystemExit("main and asbuilt link to each other: create both drafts first (or use --record full)")
    text = description(record, version, state, docs)
    draft, main = z.draft(number), z.draft(state["main"]["id"])
    new = new_metadata(record, draft["metadata"], main["metadata"], version, date, text, state)
    z.patient("PUT", f"{z.api}/deposit/depositions/{number}", json={"metadata": new})
    print(f"Metadata set: {new['title']}, version {version}, {date}")


def check(z: Zenodo, record: str, files: dict, work: Path, version: str, docs: Path) -> bool:
    d = known_draft(record, work)
    draft, there = z.draft(d["id"]), z.remote_files(d["id"])
    m, problems = draft["metadata"], []
    problems += [f"missing: {n}" for n in sorted(set(files) - set(there))]
    problems += [f"not in the local list: {n}" for n in sorted(set(there) - set(files))]
    problems += [f"other checksum: {n}" for n in sorted(set(files) & set(there)) if remote_md5(there[n]) != files[n][1]]
    if m.get("version") != version:
        problems.append(f"version is {m.get('version')!r}, not {version!r}")
    if f"v{version}" not in str(m.get("description")):
        problems.append(f"the description does not name v{version}: run metadata")
    if reserved_doi(draft) != d["doi"]:
        problems.append(f"the reserved DOI is now {reserved_doi(draft)}, drafts.json has {d['doi']}")
    for p in problems:
        print("  " + p)
    if problems:
        print(f"{record}: {len(problems)} problems")
    else:
        print(f"{record}: {len(files)} files, {size_gb(files):.1f} GB, all checksums equal, version {version}, "
              f"date {m.get('publication_date')}, DOI {d['doi']}\nReview and publish: {d['page']}")
    return not problems


def main(argv: list[str] | None = None) -> int:
    version, data = config.CERFRES_VERSION, config.DATA_ROOT / "highres-renewable-dataset"
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=("plan", "create", "upload", "metadata", "check"))
    p.add_argument("--record", choices=RECORDS, required=True)
    p.add_argument("--version", default=version)
    p.add_argument("--files", type=Path, help="release folder (default: uncalibrated-yearly-archives/v{version})")
    p.add_argument("--work", type=Path, help="upload folder (default: zenodo-upload-v{version})")
    p.add_argument("--docs", type=Path, default=REPO / "docs", help="folder of the descriptions")
    p.add_argument("--previous", type=int, help="create: a published version of the record to continue")
    p.add_argument("--publication-date", default=dt.date.today().isoformat(), help="metadata (default: today)")
    p.add_argument("--jobs", type=int, default=3, help="upload: files at a time")
    p.add_argument("--api", default=API, help="for a trial: https://sandbox.zenodo.org/api, with a token from there")
    a = p.parse_args(argv)
    dt.date.fromisoformat(a.publication_date)
    release = a.files or data / "uncalibrated-yearly-archives" / f"v{a.version}"
    work = a.work or data / f"zenodo-upload-v{a.version}"

    files = local_files(a.record, release, work) if a.command in ("plan", "upload", "check") else {}
    if a.command == "plan":
        plan(a.record, files)
        return 0
    token = os.environ.get("ZENODO_TOKEN")
    if not token:
        raise SystemExit("Set the ZENODO_TOKEN environment variable first")
    z = Zenodo(a.api, token)
    try:
        if a.command == "create":
            create(z, a.record, work, a.previous)
        elif a.command == "metadata":
            metadata(z, a.record, work, a.version, a.publication_date, a.docs)
        else:
            files = with_sums(files, work / a.record)
            if a.command == "upload":
                upload(z, a.record, files, work, a.jobs)
            else:
                return 0 if check(z, a.record, files, work, a.version, a.docs) else 1
    except (ZenodoError, ConnectionError) as e:
        raise SystemExit(str(e))
    return 0


if __name__ == "__main__":
    sys.exit(main())
