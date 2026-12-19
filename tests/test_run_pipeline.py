"""The production driver (scripts/run_pipeline.py) with a fake month command: resume, retry after
running out of memory with one PV job, stop after two ordinary failures, the final pass over failed
months, the lock between two drivers, stale locks and temporaries, and refusal of the v1.2 root.
No CERRA is read."""
from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import config  # noqa: E402
import run_pipeline as rp  # noqa: E402

DRIVER = ROOT / "scripts" / "run_pipeline.py"
FAKE = ROOT / "tests" / "fake_month.py"
linux_only = pytest.mark.skipif(not Path("/proc/meminfo").exists(), reason="needs Linux /proc")


@pytest.fixture
def run(tmp_path):
    """run(spec, years=..., months=..., extra=[...]) -> (exit code, output, calls, status rows)."""
    root = tmp_path / "root"
    spec_file = tmp_path / "spec.json"
    calls_file = tmp_path / "calls.jsonl"

    def cmd(spec, years="2025", months="1-3", extra=()):
        spec_file.write_text(json.dumps(spec))
        month_cmd = (f"{{python}} {FAKE} --year {{year}} --month {{month}} --n-jobs-pv {{n_jobs_pv}} "
                     f"--out-dir {{out_dir}} --out-dir-farm {{out_dir_farm}} --spec {spec_file} --calls {calls_file}")
        return [sys.executable, str(DRIVER), "--output-root", str(root), "--years", years, "--months", months,
                "--month-cmd", month_cmd, "--min-free-gb", "0", "--retry-wait-min", "0", "--poll-seconds", "0.2",
                "--n-jobs-pv", "4", "--allow-mixed", *extra]   # the fake month files carry no provenance

    def go(spec, years="2025", months="1-3", extra=()):
        p = subprocess.run(cmd(spec, years, months, extra), capture_output=True, text=True, timeout=300)
        return p.returncode, p.stdout + p.stderr, calls(), status()

    def calls():
        if not calls_file.exists():
            return []
        return [json.loads(line) for line in calls_file.read_text().splitlines() if line]

    def status():
        path = root / "logs" / "pipeline" / "status.tsv"
        if not path.exists():
            return []
        with open(path) as f:
            return list(csv.DictReader(f, delimiter="\t"))

    go.cmd, go.root, go.calls, go.status = cmd, root, calls, status
    return go


def keys(calls):
    return [c["key"] for c in calls]


# ---------------------------------------------------------------- refusal and arguments


def test_the_v12_root_is_refused():
    v12 = Path(config.DATA_ROOT) / "highres-renewable-dataset" / "uncalibrated-v1.2"
    for bad in (v12, v12 / "sub", Path(config.OUTPUT_ROOT), Path("/elsewhere/uncalibrated-v1.2/x"),
                Path(config.DATA_ROOT) / "highres-renewable-dataset", Path(config.DATA_ROOT),
                Path(config.DATA_ROOT) / "highres-renewable-dataset" / "uncalibrated"):
        assert rp.refuse_reason(bad), bad
    for good in (Path(config.DATA_ROOT) / "highres-renewable-dataset" / "uncalibrated-v1.3",
                 Path(config.DATA_ROOT) / "highres-renewable-dataset" / "uncalibrated-v1.3-timing"):
        assert rp.refuse_reason(good) is None, good


def test_the_driver_refuses_the_v12_root_before_writing(run, tmp_path):
    v12 = Path(config.DATA_ROOT) / "highres-renewable-dataset" / "uncalibrated-v1.2"
    cmd = run.cmd({"default": ["ok"]})
    cmd[cmd.index("--output-root") + 1] = str(v12)
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert p.returncode == 3 and "refused" in p.stderr
    assert run.calls() == []
    assert not (v12 / "logs" / "pipeline").exists() and not (v12 / "correction_factors_run").exists()


def test_year_and_month_lists():
    assert rp.parse_int_list("2025-2023", 1900, 2100, "year") == [2025, 2024, 2023]
    assert rp.parse_int_list("2017,2018", 1900, 2100, "year") == [2017, 2018]
    assert rp.parse_int_list("1-3,2,12", 1, 12, "month") == [1, 2, 3, 12]
    with pytest.raises(ValueError):
        rp.parse_int_list("13", 1, 12, "month")


def test_dry_run_command(tmp_path, capsys):
    root = tmp_path / "v13"
    assert rp.main(["--output-root", str(root), "--years", "2018", "--months", "1", "--factor-set", str(tmp_path),
                    "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "weather_energy_monthly.py --year 2018 --month 01 --n-jobs-pv 2" in out
    for arg, path in (("--out-dir", "country-aggregated-production"), ("--out-dir-farm", "per-farm-production"),
                      ("--out-dir-factors", "correction_factors_run"), ("--figures-dir", "figures")):
        assert f"{arg} {root / path}" in out
    assert f"--factor-set {tmp_path}" in out
    assert not root.exists()


def test_default_factor_set_is_the_v12_set():
    args = rp.build_parser().parse_args(["--output-root", "x"])
    assert args.factor_set == Path(config.FACTOR_SET_DIR)
    assert args.years == "2025-1995"


def test_classify():
    assert rp.classify(0, "", "", [], True, False)[0] == "ok"
    assert rp.classify(0, "", "", [], False, False)[0] == "error"
    assert rp.classify(137, "Command terminated by signal 9", "", [], False, False)[0] == "oom"
    assert rp.classify(-9, "", "", [], False, False)[0] == "oom"
    assert rp.classify(1, "", "x\nnumpy.core._exceptions._ArrayMemoryError: Unable to allocate 3 GiB\n", [],
                       False, False) == ("oom", "log: numpy.core._exceptions._ArrayMemoryError: Unable to allocate 3 GiB")
    assert rp.classify(1, "", "OSError: [Errno 12] Cannot allocate memory", [], False, False)[0] == "oom"
    assert rp.classify(1, "", "", ["[1.0] Memory cgroup out of memory: Killed process 5 (python)"], False,
                       False)[0] == "oom"
    assert rp.classify(1, "", "Traceback\nValueError: boom\n", [], False, False) == ("error", "ValueError: boom")
    assert rp.classify(143, "", "", [], False, True)[0] == "stopped"


# ---------------------------------------------------------------- runs with the fake command


@linux_only
def test_resume_skips_done_months(run):
    grid = run.root / "per-farm-production" / "2025" / "01_2025_pv_wind_grid.nc"
    grid.parent.mkdir(parents=True)
    grid.write_text("done already")
    code, out, calls, status = run({"default": ["ok"]})
    assert code == 0, out
    assert keys(calls) == ["2025-02", "2025-03"]
    assert [r["cause"] for r in status] == ["ok", "ok"]
    assert grid.read_text() == "done already"
    code, out, calls, status = run({"default": ["ok"]})          # the same command again: nothing to do
    assert code == 0 and len(calls) == 2 and len(status) == 2
    assert (run.root / "logs" / "pipeline" / "2025_02.log").exists()


@linux_only
def test_newest_year_first_by_default_order(run):
    code, out, calls, _ = run({"default": ["ok"]}, years="2025-2024", months="1")
    assert code == 0, out
    assert keys(calls) == ["2025-01", "2024-01"]


@linux_only
def test_oom_is_retried_with_one_pv_job(run):
    code, out, calls, status = run({"2025-01": ["oom", "ok"], "default": ["ok"]}, months="1-2")
    assert code == 0, out
    assert [(c["key"], c["n_jobs_pv"]) for c in calls] == [("2025-01", 4), ("2025-01", 1), ("2025-02", 4)]
    first = status[0]
    assert first["cause"] == "oom" and first["exit_code"] in ("137", "-9") and first["attempt"] == "1"
    assert status[1]["cause"] == "ok" and status[1]["attempt"] == "2" and status[1]["n_jobs_pv"] == "1"
    assert all(r["node"] == rp.host_name() for r in status)
    if rp.TIME_BIN.exists():
        assert all(r["peak_rss_gib"] for r in status)


@linux_only
def test_memory_error_in_the_log_counts_as_oom(run):
    code, out, calls, status = run({"2025-01": ["memoryerror", "ok"]}, months="1")
    assert code == 0, out
    assert [r["cause"] for r in status] == ["oom", "ok"]
    assert "Unable to allocate" in status[0]["detail"]


@linux_only
def test_stop_after_two_ordinary_failures(run):
    code, out, calls, status = run({"2025-01": ["error"], "2025-02": ["error"], "default": ["ok"]})
    assert code == 2, out
    assert keys(calls) == ["2025-01", "2025-02"]          # March is not started
    assert [r["cause"] for r in status] == ["error", "error"]
    assert "ValueError: something is wrong" in status[0]["detail"]
    assert "non-memory failures in a row" in out


@linux_only
def test_an_ok_month_resets_the_error_count_and_the_final_pass_retries(run):
    spec = {"2025-01": ["oom", "oom", "ok"], "2025-02": ["error", "ok"], "2025-03": ["ok"]}
    code, out, calls, status = run(spec, extra=["--max-retries", "1"])
    assert code == 0, out
    assert keys(calls) == ["2025-01", "2025-01", "2025-02", "2025-03", "2025-01", "2025-02"]
    jan = [r for r in status if r["month"] == "01"]
    assert [(r["attempt"], r["cause"], r["n_jobs_pv"]) for r in jan] == [("1", "oom", "4"), ("2", "oom", "1"),
                                                                         ("3", "ok", "4")]
    assert "final pass over 2 failed month(s)" in out


@linux_only
def test_a_month_out_of_memory_every_time_is_recorded_and_the_run_goes_on(run):
    code, out, calls, status = run({"2025-01": ["oom"], "default": ["ok"]}, months="1-2",
                                   extra=["--max-retries", "1"])
    assert code == 1, out
    assert keys(calls) == ["2025-01", "2025-01", "2025-02", "2025-01", "2025-01"]
    assert "not done 2025-01: oom" in out


@linux_only
def test_exit_zero_without_grid_file_is_an_error(run):
    code, out, calls, status = run({"2025-01": ["nogrid"], "default": ["ok"]}, months="1-2")
    assert code == 1, out
    assert [r["cause"] for r in status] == ["error", "ok", "error"]   # January again in the final pass
    assert "no gridded file" in status[0]["detail"]


@linux_only
def test_stale_temporaries_of_the_month_only_are_removed(run):
    farm = run.root / "per-farm-production" / "2025"
    agg = run.root / "country-aggregated-production" / "2025"
    farm.mkdir(parents=True)
    agg.mkdir(parents=True)
    mine = [farm / ".tmp_01_2025_pv_wind_grid_abc.nc", agg / ".tmp_01_2025_pv_wind_country_timeseries_x.nc"]
    other = [farm / ".tmp_02_2025_pv_wind_grid_abc.nc", farm / ".tmp_old.nc"]
    for p in mine + other:
        p.write_text("partial")
    code, out, _, _ = run({"default": ["ok"]}, months="1")
    assert code == 0, out
    assert not any(p.exists() for p in mine)
    assert all(p.exists() for p in other)


@linux_only
def test_two_drivers_never_run_a_month_twice(run):
    spec = {"default": ["sleep:1"]}
    procs = [subprocess.Popen(run.cmd(spec, months="1-6"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True) for _ in range(2)]
    outs = [p.communicate(timeout=300)[0] for p in procs]
    calls = run.calls()
    assert sorted(keys(calls)) == [f"2025-{m:02d}" for m in range(1, 7)], outs
    assert all(p.returncode in (0, 1) for p in procs), outs
    assert all((run.root / "per-farm-production" / "2025" / f"{m:02d}_2025_pv_wind_grid.nc").exists()
               for m in range(1, 7))
    assert not list((run.root / "logs" / "pipeline" / "locks").iterdir())


def _write_lock(path: Path, owner: dict):
    path.mkdir(parents=True)
    (path / "owner.json").write_text(json.dumps(owner))
    (path / "heartbeat").write_text("x")


@linux_only
def test_a_live_lock_is_respected_and_a_dead_one_taken_over(run):
    locks = run.root / "logs" / "pipeline" / "locks"
    me = {"host": rp.host_name(), "pid": os.getpid(), "start": rp.proc_start_time(os.getpid()),
          "boot": rp.boot_id(), "since": "test"}
    _write_lock(locks / "2025_01.lock", me)                               # alive: this test process
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead_start = rp.proc_start_time(dead.pid)
    dead.wait()
    _write_lock(locks / "2025_02.lock", {**me, "pid": dead.pid, "start": dead_start or "0"})
    _write_lock(locks / "2025_03.lock", {**me, "host": "othernode", "pid": 1})     # fresh heartbeat
    code, out, calls, _ = run({"default": ["ok"]})
    assert keys(calls) == ["2025-02"], out
    assert code == 1 and "taken over" in out and "held by othernode:1" in out
    old = time.time() - 3600                                               # othernode went quiet an hour ago
    for f in ("owner.json", "heartbeat"):
        os.utime(locks / "2025_03.lock" / f, (old, old))
    code, out, calls, _ = run({"default": ["ok"]})
    assert keys(calls) == ["2025-02", "2025-03"], out
    assert (locks / "2025_01.lock").exists()                              # still held by the live owner


@linux_only
def test_a_lock_stays_while_its_month_process_runs(run):
    """The driver died but its month process still runs: the lock is not taken over."""
    locks = run.root / "logs" / "pipeline" / "locks"
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead_start = rp.proc_start_time(dead.pid)
    dead.wait()
    orphan = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        _write_lock(locks / "2025_01.lock", {"host": rp.host_name(), "pid": dead.pid, "start": dead_start or "0",
                                             "boot": rp.boot_id(), "since": "test",
                                             "children": {str(orphan.pid): rp.proc_start_time(orphan.pid)}})
        code, out, calls, _ = run({"default": ["ok"]}, months="1")
        assert code == 1 and calls == [], out
    finally:
        orphan.kill()
        orphan.wait()
    code, out, calls, _ = run({"default": ["ok"]}, months="1")
    assert code == 0 and keys(calls) == ["2025-01"], out


@linux_only
def test_sigterm_stops_the_month_and_frees_the_lock(run):
    import signal
    proc = subprocess.Popen(run.cmd({"default": ["sleep:120"]}, months="1-2"), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    deadline = time.time() + 60
    while time.time() < deadline and not run.calls():
        time.sleep(0.2)
    time.sleep(1)
    proc.send_signal(signal.SIGTERM)
    out = proc.communicate(timeout=120)[0]
    assert proc.returncode == 4, out
    assert keys(run.calls()) == ["2025-01"]
    assert [r["cause"] for r in run.status()] == ["stopped"]
    assert not list((run.root / "logs" / "pipeline" / "locks").iterdir())
    fake_pid = run.calls()[0]["pid"]
    assert rp.proc_start_time(fake_pid) is None                       # the month process is gone too


@linux_only
def test_a_stop_file_ends_the_run_after_the_current_month(run):
    proc = subprocess.Popen(run.cmd({"default": ["sleep:3"]}, months="1-3"), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    deadline = time.time() + 60
    while time.time() < deadline and not run.calls():
        time.sleep(0.2)
    (run.root / "logs" / "pipeline" / f"STOP.{rp.host_name()}").write_text("")
    out = proc.communicate(timeout=120)[0]
    assert proc.returncode == 4, out
    assert keys(run.calls()) == ["2025-01"] and [r["cause"] for r in run.status()] == ["ok"]


@linux_only
def test_a_stop_file_refuses_to_start(run):
    stop = run.root / "logs" / "pipeline" / "STOP"
    stop.parent.mkdir(parents=True)
    stop.write_text("")
    code, out, calls, _ = run({"default": ["ok"]})
    assert code == 4 and calls == [] and "stop file" in out


@linux_only
def test_memory_numbers_are_read():
    assert rp.mem_available() > 0
    assert rp.account_rss() > 0
    assert rp.free_for_us(1e6) > 0


# ---------------------------------------------------------------- --pv-from (step 12)


def _old_root(path: Path) -> dict:
    """A run root with finished months, locks, a status file and a STOP file; its file listing."""
    logs = path / "logs" / "pipeline"
    (logs / "locks" / "2025_01.lock").mkdir(parents=True)
    (logs / "locks" / "2025_01.lock" / "owner.json").write_text(json.dumps({"host": "elsewhere", "pid": 1}))
    (logs / "STOP").write_text("")
    (logs / "status.tsv").write_text("\t".join(rp.STATUS_COLUMNS) + "\n2025\t01\t1\t1\terror\n")
    grid = path / "per-farm-production" / "2025" / "02_2025_pv_wind_grid.nc"
    grid.parent.mkdir(parents=True)
    grid.write_text("old")
    return {str(p.relative_to(path)): (p.stat().st_size, p.stat().st_mtime_ns) for p in sorted(path.rglob("*"))}


def test_pv_from_overlapping_the_output_root_is_refused(tmp_path):
    old = tmp_path / "old"
    old.mkdir()
    assert rp.pv_from_reason(old, old)
    assert rp.pv_from_reason(old / "new", old)
    assert rp.pv_from_reason(tmp_path, old)
    assert rp.pv_from_reason(tmp_path / "new", tmp_path / "missing")
    assert rp.pv_from_reason(tmp_path / "new", old) is None
    assert rp.main(["--output-root", str(old / "sub"), "--pv-from", str(old), "--factor-set", str(tmp_path),
                    "--dry-run"]) == 3
    assert not (old / "sub").exists()


def test_pv_from_and_wind_turbines_reach_the_month_command(tmp_path, capsys):
    old = tmp_path / "old"
    old.mkdir()
    assert rp.main(["--output-root", str(tmp_path / "new"), "--years", "2015", "--months", "7",
                    "--factor-set", str(tmp_path), "--pv-from", str(old), "--wind-turbines", "start-year",
                    "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "--wind-turbines start-year " in out and f" --pv-from {old}" in out
    # step 13: wakes and the internal per-farm series reach the command too
    assert "--wind-wakes" not in out and f"--out-dir-farm-series {tmp_path / 'new' / 'per-farm-series'}" in out
    assert rp.main(["--output-root", str(tmp_path / "new"), "--years", "2015", "--months", "7",
                    "--factor-set", str(tmp_path), "--wind-wakes", "none", "--no-farm-series", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "--wind-wakes none " in out and "--no-farm-series" in out and "--out-dir-farm-series" not in out


@linux_only
def test_old_locks_status_and_stop_in_the_pv_from_root_do_not_count(run, tmp_path):
    old = tmp_path / "old"
    before = _old_root(old)
    month_cmd_extra = ["--pv-from", str(old)]
    code, out, calls, status = run({"default": ["ok"]}, months="1-2", extra=month_cmd_extra)
    assert code == 0, out
    assert keys(calls) == ["2025-01", "2025-02"]          # neither the old lock nor the old grid counts
    assert [r["cause"] for r in status] == ["ok", "ok"]   # a fresh status file in the new root
    after = {str(p.relative_to(old)): (p.stat().st_size, p.stat().st_mtime_ns) for p in sorted(old.rglob("*"))}
    assert after == before                                 # nothing written in the root read from
