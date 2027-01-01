"""scripts/publish_zenodo.py against a small copy of Zenodo's deposit API, and scripts/build_validation_zip.py."""
import hashlib
import json
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import build_validation_zip as bv
import publish_zenodo as pz

OLD, NEW = 24364875, 30000001


def md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


class Fake(ThreadingHTTPServer):
    """Published record OLD with two files; drafts as they are made. fail: answers 503 to so many uploads."""

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server_port}/api"
        self.lock, self.log, self.fail, self.corrupt = threading.Lock(), [], 0, False
        self.deposits = {OLD: {"submitted": True, "files": {"old.zip": b"old", "validation.zip": b"old validation"},
                               "metadata": {"title": "CERFRES", "version": "1.2.0", "license": "cc-by-4.0",
                                            "creators": [{"name": "A"}], "upload_type": "dataset", "keywords": ["Europe"],
                                            "description": "old", "doi": f"10.5281/zenodo.{OLD}"}}}

    def view(self, n):
        d = self.deposits[n]
        base = f"{self.url}/deposit/depositions/{n}"
        return {"id": n, "submitted": d["submitted"],
                "metadata": {**d["metadata"], "prereserve_doi": {"doi": f"10.5281/zenodo.{n}"}},
                "links": {"html": f"http://page/{n}", "bucket": f"{self.url}/files/{n}", "latest_draft": f"{self.url}/deposit/depositions/{NEW}"},
                "files": [{"filename": k, "checksum": md5(v), "links": {"self": f"{base}/files/{k}"}} for k, v in d["files"].items()]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, code, body=None):
        data = b"" if body is None else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self):
        s, method = self.server, self.command
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        parts = self.path.split("/")[2:]
        with s.lock:
            s.log.append((method, self.path))
            if self.headers.get("Authorization") != "Bearer secret":
                return self.answer(401, {"message": "no"})
            if parts[0] == "records":
                return self.answer(200, {"id": str(OLD)})
            if parts[0] == "files":
                if s.fail:
                    s.fail -= 1
                    return self.answer(503)
                s.deposits[int(parts[1])]["files"][parts[2]] = body
                return self.answer(201, {"checksum": "md5:" + ("0" if s.corrupt else md5(body))})
            if method == "POST" and len(parts) == 2:
                s.deposits[NEW + 1] = {"submitted": False, "files": {}, "metadata": {}}
                return self.answer(201, s.view(NEW + 1))
            n = int(parts[2])
            if method == "POST":
                assert parts[3:] == ["actions", "newversion"], "nothing else may be posted, above all no publish"
                old = s.deposits[OLD]
                s.deposits.setdefault(NEW, {"submitted": False, "files": dict(old["files"]), "metadata": dict(old["metadata"])})
                return self.answer(201, s.view(OLD))
            if method in ("PUT", "DELETE") and s.deposits[n]["submitted"]:
                return self.answer(403)
            if method == "DELETE":
                del s.deposits[n]["files"][parts[4]]
                return self.answer(204)
            if method == "PUT":
                s.deposits[n]["metadata"] = json.loads(body)["metadata"]
            return self.answer(200, s.view(n))

    do_GET = do_POST = do_PUT = do_DELETE = handle_any


@pytest.fixture
def zenodo(monkeypatch):
    server = Fake()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("ZENODO_TOKEN", "secret")
    monkeypatch.setattr(pz, "RETRY_WAIT_S", 0)
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def folders(tmp_path):
    release, work = tmp_path / "release", tmp_path / "work"
    release.mkdir(), work.mkdir()
    content = {"CERFRES_Europe_hourly_1995_v1.3.0.zip": b"a" * 5000, "invalid_observations.csv": b"b",
               "CERFRES_Europe_hourly_asbuilt_grid_1995_v1.3.0.zip": b"c" * 100}
    for name, data in content.items():
        (release / name).write_bytes(data)
    (release / "MD5SUMS.txt").write_text("".join(f"{md5(d)}  {n}\n" for n, d in content.items()))
    (work / "validation.zip").write_bytes(b"new validation")
    (work / "validation.zip.md5").write_text(f"{md5(b'new validation')}  validation.zip\n")
    return release, work


def run(zenodo, folders, command, record, *more):
    return pz.main([command, "--record", record, "--version", "1.3.0", "--files", str(folders[0]), "--work", str(folders[1]),
                    "--api", zenodo.url, *more])


def test_two_records(zenodo, folders, capsys):
    published = json.dumps(zenodo.view(OLD))
    for record in ("main", "asbuilt"):
        run(zenodo, folders, "create", record)
    zenodo.fail = 2
    for record in ("main", "asbuilt"):
        run(zenodo, folders, "upload", record)
        run(zenodo, folders, "metadata", record, "--publication-date", "2026-12-29")
        assert run(zenodo, folders, "check", record) == 0
    main, asbuilt = zenodo.deposits[NEW], zenodo.deposits[NEW + 1]
    assert set(main["files"]) == {"CERFRES_Europe_hourly_1995_v1.3.0.zip", "invalid_observations.csv", "validation.zip", "MD5SUMS.txt"}
    assert main["files"]["validation.zip"] == b"new validation"
    assert set(asbuilt["files"]) == {"CERFRES_Europe_hourly_asbuilt_grid_1995_v1.3.0.zip", "MD5SUMS.txt"}
    assert b"asbuilt" not in main["files"]["MD5SUMS.txt"] and b"validation.zip" in main["files"]["MD5SUMS.txt"]
    m, a = main["metadata"], asbuilt["metadata"]
    assert (m["title"], m["version"], m["publication_date"]) == ("CERFRES", "1.3.0", "2026-12-29") and "doi" not in m
    assert a["creators"] == m["creators"] and a["title"] == pz.TITLE_ASBUILT and a["license"] == "cc-by-4.0"
    assert m["related_identifiers"][0]["identifier"] == f"10.5281/zenodo.{NEW + 1}" in m["description"]
    assert a["related_identifiers"][0]["identifier"] == f"10.5281/zenodo.{NEW}" in a["description"]
    # a second run of metadata does not add the link again, and a second upload sends nothing
    run(zenodo, folders, "metadata", "main")
    assert len(main["metadata"]["related_identifiers"]) == 1
    zenodo.log.clear()
    run(zenodo, folders, "upload", "main")
    assert not [x for x in zenodo.log if x[0] != "GET"]
    assert json.dumps(zenodo.view(OLD)) == published
    assert "secret" not in capsys.readouterr().out


def test_one_record_and_errors(zenodo, folders):
    with pytest.raises(SystemExit, match="run create first"):
        run(zenodo, folders, "upload", "full")
    run(zenodo, folders, "create", "full")
    run(zenodo, folders, "create", "full")                     # the same draft again
    assert len([x for x in zenodo.log if x[0] == "POST"]) == 1
    with pytest.raises(SystemExit, match="create both"):
        run(zenodo, folders, "metadata", "main")
    zenodo.corrupt = True
    with pytest.raises(SystemExit, match="Zenodo received"):
        run(zenodo, folders, "upload", "full")
    zenodo.corrupt = False
    zenodo.deposits[NEW]["files"]["MD5SUMS.txt"] = b"damaged"   # another checksum: replaced
    run(zenodo, folders, "upload", "full")
    assert run(zenodo, folders, "check", "full") == 1            # metadata still those of 1.2.0
    run(zenodo, folders, "metadata", "full")
    assert run(zenodo, folders, "check", "full") == 0
    assert "related_identifiers" not in zenodo.deposits[NEW]["metadata"]
    zenodo.deposits[NEW]["submitted"] = True
    with pytest.raises(SystemExit, match="published already"):
        run(zenodo, folders, "upload", "full")


def test_local_list(folders):
    release, work = folders
    (release / "stray.txt").write_text("x")
    with pytest.raises(SystemExit, match="stray"):
        pz.local_files("main", release, work)
    (release / "stray.txt").unlink()
    (work / "validation.zip").unlink()
    with pytest.raises(SystemExit, match="build_validation_zip"):
        pz.local_files("main", release, work)
    assert len(pz.local_files("asbuilt", release, work)) == 1


@pytest.mark.parametrize("record", pz.RECORDS)
def test_descriptions(record):
    state = {"main": {"doi": "10.5281/zenodo.1"}, "asbuilt": {"doi": "10.5281/zenodo.2"}}
    text = pz.description(record, "1.3.0", state, REPO / "docs")
    assert "v1.3.0" in text and "<!--" not in text and "{DOI" not in text
    for tag in ("p", "ul", "li", "h3", "strong", "code", "a"):
        assert text.count(f"<{tag}>") + text.count(f"<{tag} ") == text.count(f"</{tag}>"), tag
    assert ("zenodo.2" in text) == (record == "main") and ("zenodo.1" in text) == (record == "asbuilt")


def test_validation_zip(tmp_path):
    entsoe, dk, gem, cerfres = (tmp_path / n for n in ("entsoe", "dk", "gem", "cerfres"))
    for y in bv.YEARS:
        (entsoe / str(y)).mkdir(parents=True)
        for m in range(1, 13):
            (entsoe / str(y) / f"{y}_{m:02d}_AggregatedGenerationPerType_16.1.B_C_r3.csv").write_text(f"{y} {m}")
    (entsoe / "logs").mkdir()
    (entsoe / "logs" / "fetch.log").write_text("internal")
    for d in (dk, gem, cerfres / "benchmark"):
        d.mkdir(parents=True)
    (dk / "2023.csv").write_text("dk"), (gem / "wind.csv").write_text("gem"), (tmp_path / "nve.csv").write_text("nve")
    (cerfres / "README.md").write_text("read"), (cerfres / "benchmark/scores.csv").write_text("1")
    args = (entsoe, tmp_path / "nve.csv", dk, gem, cerfres)
    out = tmp_path / "work/validation.zip"
    total = bv.build(bv.members(*args), bv.README.format(version="1.3.0"), out)
    assert md5(out.read_bytes()) == total == pz.read_sums(out.with_name("validation.zip.md5"))["validation.zip"]
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert len(names) == 1 + 132 + 5 and not [n for n in names if "logs" in n]
        assert z.read("validation/cerfres/benchmark/scores.csv") == b"1"
    with pytest.raises(SystemExit, match="exists"):
        bv.build([], "", out)
    (cerfres / "benchmark/scores.csv").write_text("/Data/gfi/someone")
    with pytest.raises(SystemExit, match="path of the server"):
        bv.members(*args)
    (cerfres / "benchmark/scores.csv").write_text("1")
    (entsoe / "2020/2020_05_AggregatedGenerationPerType_16.1.B_C_r3.csv").unlink()
    with pytest.raises(SystemExit, match="Missing"):
        bv.members(*args)
