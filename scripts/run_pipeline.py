#!/usr/bin/env python3
"""Restartable production run of scripts/weather_energy_monthly.py over many months (step 10).

One month at a time, newest year first by default. Rerunning the same command resumes: a month
is done when its gridded file exists (written last, atomically), and done months are skipped.

- Running out of memory (killed by signal 9 / exit 137, MemoryError, "Cannot allocate memory", or
  the kernel's OOM message in the month's log or in dmesg) is retried: wait (growing) until enough
  memory is free, then rerun the month with --n-jobs-pv 1, up to --max-retries times. After that
  the month is recorded as failed and the run goes on.
- Any other failure is recorded and the run goes on, but it stops after --max-consecutive-errors
  (default 2) such failures in a row: that is probably a bug, not memory.
- At the end, one more pass over the months that failed, then a summary.
- Several drivers (cyclone1 and cyclone2) can share one output root: a month is claimed with an
  atomic lock directory, so no month runs twice. A lock whose process is dead (same host: PID and
  its start time; another host: no heartbeat for --stale-lock-minutes) is taken over.
- Graceful stop: touch {root}/logs/pipeline/STOP (every driver) or STOP.<host> (one node); the
  driver finishes its current month and exits. SIGTERM stops the current month at once.
- Wind only (step 12): --pv-from ROOT passes --pv-from to every month, which takes the solar output
  of the months ROOT has finished unchanged and computes only wind (a month ROOT has not finished is
  computed in full). ROOT is only read; it may neither contain nor lie inside --output-root, and
  its locks, status.tsv and STOP files play no part. --wind-turbines chooses the wind model's
  turbine data (register, the default from config.WIND_TURBINES, or start-year).
- Provenance (step 14): every month file records the commit, the register snapshots and the main
  settings it was written with (provenance.py). At start-up the driver compares those of every
  finished month in the root with its own and refuses to resume a root written with another commit,
  other snapshots or other settings (exit 3), unless --allow-mixed is given; a finished month
  without the attributes (written before step 14) counts as different. Run from a frozen copy of
  the repository (a clone) so the working tree can change during the run: every path the run needs
  is inside the copy (code, data/) or absolute in config.py (DATA_ROOT).

Layout under --output-root (never the published uncalibrated-v1.2, which is refused):
    country-aggregated-production/{year}/   country series
    per-farm-production/{year}/             gridded files (the "done" marker)
    correction_factors_run/{year}/          factors written by the run; the published set is
                                            made afterwards by scripts/regenerate_factors.py
    per-farm-series/{year}/                 per-farm wind series (step 13; internal, never released:
                                            register-derived per-farm values, ENS among them)
    figures/                                comparison plots
    logs/pipeline/                        {year}_{mm}.log per month, status.tsv, locks/

Exit codes: 0 every requested month done; 1 months failed or still held by another node;
2 stopped after consecutive non-OOM failures; 3 refused arguments; 4 stopped (STOP file, SIGTERM).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

import config  # noqa: E402

GIB = 1024 ** 3
MONTH_SCRIPT = REPO_ROOT / "scripts" / "weather_energy_monthly.py"
TIME_BIN = Path("/usr/bin/time")
THREAD_VARS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS",
               "VECLIB_MAXIMUM_THREADS", "BLIS_NUM_THREADS")
DEFAULT_CAP_GIB = 120.0
#published output folders a run must never write into (also refused by folder name, whatever the mount)
PROTECTED_NAMES = ("uncalibrated-v1.2", "uncalibrated")
#text of an out-of-memory failure in a month's log (numpy's _ArrayMemoryError contains "MemoryError")
OOM_PATTERNS = re.compile(
    r"MemoryError|Cannot allocate memory|Unable to allocate|std::bad_alloc|Out of memory|oom-kill|"
    r"Memory cgroup out of memory|Killed process",
    re.IGNORECASE,
)
STATUS_COLUMNS = ["year", "month", "attempt", "exit_code", "cause", "runtime_s", "peak_rss_gib", "node",
                  "n_jobs_pv", "start", "free_gib_at_start", "detail", "log"]
#month command template for tests (--month-cmd); the placeholders are filled per attempt
PLACEHOLDERS = ("year", "month", "n_jobs_pv", "out_dir", "out_dir_farm", "out_dir_factors", "factor_set",
                "figures_dir", "root", "python", "pv_from", "wind_turbines", "wind_wakes", "out_dir_farm_series")


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def say(*parts) -> None:
    print(f"[{now()}]", *parts, flush=True)


def host_name() -> str:
    return socket.gethostname().split(".")[0]


# ---------------------------------------------------------------- arguments


def parse_int_list(text: str, low: int, high: int, what: str) -> list[int]:
    """'2025-1995' (either direction), '2015,2017-2019' or '3' -> the values in the order given."""
    out: list[int] = []
    for part in str(text).split(","):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d+)\s*(?:-|\.\.)\s*(\d+)", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            out.extend(range(a, b + 1) if a <= b else range(a, b - 1, -1))
        elif part.isdigit():
            out.append(int(part))
        else:
            raise ValueError(f"cannot read {what} {part!r}")
    bad = [v for v in out if not low <= v <= high]
    if bad:
        raise ValueError(f"{what} out of range {low}-{high}: {bad}")
    seen: set[int] = set()
    return [v for v in out if not (v in seen or seen.add(v))]


def protected_paths() -> list[Path]:
    hr = Path(config.DATA_ROOT) / "highres-renewable-dataset"
    return [hr / name for name in PROTECTED_NAMES] + [Path(config.OUTPUT_ROOT)]


def refuse_reason(root: Path) -> str | None:
    """Why an output root is refused, or None. The published v1.2 output (config.OUTPUT_ROOT,
    uncalibrated-v1.2) and the older uncalibrated folder, anything inside them, a path through a
    folder of that name, and the dataset folder or DATA_ROOT itself."""
    real = Path(os.path.realpath(root))
    for name in PROTECTED_NAMES:
        if name in Path(root).parts or name in real.parts:
            return f"{root} is in a published output folder ({name})"
    for p in protected_paths():
        pr = Path(os.path.realpath(p))
        if real == pr or pr in real.parents:
            return f"{root} is the published output {p} or inside it"
    for p in (Path(config.DATA_ROOT), Path(config.DATA_ROOT) / "highres-renewable-dataset"):
        if real == Path(os.path.realpath(p)):
            return f"{root} is {p} itself; give a new folder, e.g. {p / 'uncalibrated-v1.3'}"
    return None


def provenance_conflicts(layout: "Layout", current: dict) -> list[str]:
    """Finished months of the root (gridded files) whose provenance attributes differ from current
    (provenance.mismatches), one line each."""
    import provenance
    out = []
    if not layout.farm.is_dir():
        return out
    for f in sorted(layout.farm.glob("[0-9][0-9][0-9][0-9]/[0-1][0-9]_[0-9][0-9][0-9][0-9]_pv_wind_grid.nc")):
        diff = provenance.mismatches(provenance.read_attrs(f), current)
        if diff:
            out.append(f"{f.parent.name}/{f.name}: " + "; ".join(diff))
    return out


def pv_from_reason(root: Path, pv_from: Path | None) -> str | None:
    """Why --pv-from is refused with this output root, or None: it must be an existing folder, and
    neither may be inside the other (the root read from is never written to)."""
    if pv_from is None:
        return None
    if not Path(pv_from).is_dir():
        return f"--pv-from {pv_from} is not a folder"
    a, b = Path(os.path.realpath(root)), Path(os.path.realpath(pv_from))
    if a == b or b in a.parents or a in b.parents:
        return f"--output-root {root} and --pv-from {pv_from} overlap; give a new output root"
    return None


# ---------------------------------------------------------------- layout


@dataclass(frozen=True)
class Layout:
    root: Path

    @property
    def agg(self) -> Path:
        return self.root / "country-aggregated-production"

    @property
    def farm(self) -> Path:
        return self.root / "per-farm-production"

    @property
    def factors(self) -> Path:
        return self.root / "correction_factors_run"

    @property
    def farm_series(self) -> Path:
        """Per-farm wind series (step 13): internal, never released (build_release_archives)."""
        return self.root / "per-farm-series"

    @property
    def figures(self) -> Path:
        return self.root / "figures"

    @property
    def logs(self) -> Path:
        return self.root / "logs" / "pipeline"

    @property
    def locks(self) -> Path:
        return self.logs / "locks"

    @property
    def status(self) -> Path:
        return self.logs / "status.tsv"

    def grid_file(self, year: int, month: int) -> Path:
        return self.farm / str(year) / f"{month:02d}_{year}_pv_wind_grid.nc"

    def month_log(self, year: int, month: int) -> Path:
        return self.logs / f"{year}_{month:02d}.log"

    def tmp_files(self, year: int, month: int) -> list[Path]:
        """The month's temporaries (weather_energy_monthly._write_atomic: .tmp_{mm}_{year}_*.nc)."""
        pattern = f".tmp_{month:02d}_{year}_*.nc"
        return sorted(p for d in (self.agg / str(year), self.farm / str(year), self.farm_series / str(year))
                      if d.is_dir() for p in d.glob(pattern))

    def done(self, year: int, month: int) -> bool:
        return self.grid_file(year, month).is_file()


# ---------------------------------------------------------------- memory


def mem_available() -> int:
    """MemAvailable of the node, bytes."""
    with open("/proc/meminfo") as f:
        for line in f:
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    raise RuntimeError("no MemAvailable in /proc/meminfo")


def account_rss(uid: int | None = None) -> int:
    """Sum of VmRSS of this account's processes on the node, bytes (shared pages count twice:
    an overestimate, which is the safe side)."""
    uid = os.getuid() if uid is None else uid
    total = 0
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/status") as f:
                text = f.read()
        except OSError:
            continue
        m_uid = re.search(r"^Uid:\s+(\d+)", text, re.M)
        m_rss = re.search(r"^VmRSS:\s+(\d+)\s+kB", text, re.M)
        if m_uid and m_rss and int(m_uid.group(1)) == uid:
            total += int(m_rss.group(1)) * 1024
    return total


def detect_cap() -> float | None:
    """The per-user memory limit of this node in GiB (systemd user slice; cgroup v1 or v2), or None."""
    uid = os.getuid()
    for f in (f"/sys/fs/cgroup/memory/user.slice/user-{uid}.slice/memory.limit_in_bytes",
              f"/sys/fs/cgroup/user.slice/user-{uid}.slice/memory.max"):
        try:
            text = Path(f).read_text().strip()
        except OSError:
            continue
        if text.isdigit() and int(text) < 2 ** 60:
            return int(text) / GIB
    return None


def free_for_us(cap_gib: float) -> float:
    """GiB this account can still use on the node: the smaller of MemAvailable and cap minus the
    account's RSS."""
    return min(mem_available() / GIB, cap_gib - account_rss() / GIB)


# ---------------------------------------------------------------- processes


def proc_start_time(pid: int) -> str | None:
    """Start time of a process (clock ticks since boot, /proc/<pid>/stat field 22), None if gone."""
    try:
        text = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    return text.rsplit(")", 1)[1].split()[19]


def boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


def descendants(pid: int) -> set[int]:
    """PIDs of a process's descendants (from /proc)."""
    children: dict[int, list[int]] = {}
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            ppid = int(Path(f"/proc/{d}/stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            continue
        children.setdefault(ppid, []).append(int(d))
    out: set[int] = set()
    todo = [pid]
    while todo:
        for c in children.get(todo.pop(), []):
            if c not in out:
                out.add(c)
                todo.append(c)
    return out


def uptime() -> float:
    try:
        return float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return 0.0


def dmesg_oom_kills(pids: set[int], since_uptime: float = 0.0) -> list[str]:
    """Kernel messages stamped after since_uptime (seconds since boot) that killed one of pids for
    memory ([] if dmesg is not readable)."""
    if not pids:
        return []
    try:
        text = subprocess.run(["dmesg"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    hits = []
    for line in text.splitlines():
        m = re.search(r"Killed process (\d+)", line)
        stamp = re.match(r"\s*\[\s*(\d+\.\d+)\]", line)
        if m and int(m.group(1)) in pids and (stamp is None or float(stamp.group(1)) >= since_uptime - 1):
            hits.append(line.strip())
    return hits


# ---------------------------------------------------------------- locks


class DirLock:
    """An atomic lock directory (mkdir) with an owner file and a heartbeat file, shared over NFS
    by drivers on several hosts. Stale (taken over): same host, the owner process is gone (PID with
    another start time, or another boot); another host, the heartbeat is older than stale_after
    seconds. Takeovers are serialised by a second lock directory, so two drivers never both take
    the same stale lock."""

    def __init__(self, path: Path, stale_after: float):
        self.path = Path(path)
        self.stale_after = stale_after
        self.owner = {"host": host_name(), "pid": os.getpid(), "start": proc_start_time(os.getpid()),
                      "boot": boot_id(), "since": now()}
        self.held = False

    @property
    def owner_file(self) -> Path:
        return self.path / "owner.json"

    @property
    def heartbeat_file(self) -> Path:
        return self.path / "heartbeat"

    def read_owner(self) -> dict | None:
        try:
            return json.loads(self.owner_file.read_text())
        except (OSError, ValueError):
            return None

    def _age(self, p: Path) -> float | None:
        try:
            return time.time() - p.stat().st_mtime
        except OSError:
            return None

    def stale_reason(self) -> str | None:
        owner = self.read_owner()
        if owner is None:  # being created, or its creator died before writing the owner
            age = self._age(self.path)
            return f"no owner for {age:.0f} s" if age is not None and age > self.stale_after else None
        if owner.get("host") == host_name() and owner.get("boot", "") == boot_id():
            pid = int(owner.get("pid", -1))
            procs = {str(pid): owner.get("start")} | dict(owner.get("children") or {})
            for p, start in procs.items():  # the driver, or a month process it left running
                if int(p) > 0 and start is not None and proc_start_time(int(p)) == start:
                    return None
            return f"owner {owner.get('host')}:{pid} is not running"
        if owner.get("host") == host_name():
            return f"owner {owner.get('host')}:{owner.get('pid')} ran before the last reboot"
        age = self._age(self.heartbeat_file)
        if age is None:
            age = self._age(self.owner_file)
        if age is not None and age > self.stale_after:
            return f"owner {owner.get('host')}:{owner.get('pid')} gave no heartbeat for {age / 60:.0f} min"
        return None

    def _write_owner(self) -> None:
        tmp = self.path / f".owner.{os.getpid()}"
        tmp.write_text(json.dumps(self.owner))
        os.replace(tmp, self.owner_file)
        self.heartbeat()

    def acquire(self) -> tuple[bool, str]:
        """(True, note) if this driver now holds the lock; (False, who holds it) otherwise."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.mkdir(self.path)
            self._write_owner()
            self.held = True
            return True, "new"
        except FileExistsError:
            pass
        reason = self.stale_reason()
        if reason is None:
            owner = self.read_owner() or {}
            return False, f"held by {owner.get('host', '?')}:{owner.get('pid', '?')} since {owner.get('since', '?')}"
        guard = Path(str(self.path) + ".takeover")
        try:
            os.mkdir(guard)
        except FileExistsError:
            age = self._age(guard)
            if age is not None and age > 300:  # a taker died inside the takeover (seconds long)
                shutil.rmtree(guard, ignore_errors=True)
            return False, "another driver is taking it over"
        try:
            reason = self.stale_reason()  # again, now that only this driver can take it
            if reason is None:
                return False, "no longer stale"
            grave = self.path.with_name(f"{self.path.name}.stale.{host_name()}.{os.getpid()}.{time.time_ns()}")
            try:
                os.rename(self.path, grave)
            except FileNotFoundError:
                pass
            shutil.rmtree(grave, ignore_errors=True)
            try:
                os.mkdir(self.path)
            except FileExistsError:
                return False, "taken by another driver"
            self._write_owner()
            self.held = True
            return True, f"taken over ({reason})"
        finally:
            shutil.rmtree(guard, ignore_errors=True)

    def set_children(self, pids: set[int]) -> None:
        """Record the month's processes in the owner file (a lock stays alive while one runs)."""
        children = {str(p): s for p in sorted(pids) if (s := proc_start_time(p)) is not None}
        if children and children != self.owner.get("children") and self.held:
            self.owner["children"] = children
            try:
                self._write_owner()
            except OSError:
                pass

    def mine(self) -> bool:
        owner = self.read_owner()
        return owner is not None and all(owner.get(k) == self.owner[k] for k in ("host", "pid", "start"))

    def heartbeat(self) -> None:
        try:
            self.heartbeat_file.write_text(now())
        except OSError:
            pass

    def release(self) -> None:
        if self.held and self.mine():
            shutil.rmtree(self.path, ignore_errors=True)
        self.held = False


class ShortLock:
    """A lock directory held for a moment (appending a status line); stale after 60 s."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def __enter__(self):
        deadline = time.time() + 120
        while True:
            try:
                os.mkdir(self.path)
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > 60:
                        shutil.rmtree(self.path, ignore_errors=True)
                        continue
                except OSError:
                    continue
                if time.time() > deadline:
                    raise TimeoutError(f"cannot take {self.path}")
                time.sleep(0.2)

    def __exit__(self, *exc):
        shutil.rmtree(self.path, ignore_errors=True)


# ---------------------------------------------------------------- one attempt


@dataclass
class Attempt:
    year: int
    month: int
    attempt: int
    n_jobs_pv: int
    exit_code: int | None = None
    cause: str = ""
    runtime_s: float = 0.0
    peak_rss_gib: float | None = None
    start: str = ""
    free_gib: float | None = None
    detail: str = ""


def parse_time_file(path: Path) -> tuple[str, float | None]:
    """(first line, peak RSS GiB) of a GNU time -v output file."""
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return "", None
    first = text.splitlines()[0].strip() if text.strip() else ""
    m = re.search(r"Maximum resident set size \(kbytes\):\s*(\d+)", text)
    return first, (int(m.group(1)) * 1024 / GIB if m else None)


def classify(exit_code: int | None, time_line: str, log_text: str, oom_kills: list[str], done: bool,
             stopped: bool) -> tuple[str, str]:
    """(cause, detail) of a finished attempt: ok, oom, error or stopped."""
    if stopped:
        return "stopped", "stopped by the driver"
    if exit_code == 0:
        return ("ok", "") if done else ("error", "exit 0 but no gridded file")
    if oom_kills:
        return "oom", "kernel OOM kill: " + oom_kills[-1][:200]
    sig9 = exit_code in (137, -9) or "terminated by signal 9" in time_line
    if sig9:
        return "oom", "killed by signal 9"
    matches = list(OOM_PATTERNS.finditer(log_text))
    if matches:
        m = matches[-1]
        end = log_text.find("\n", m.end())
        line = log_text[log_text.rfind("\n", 0, m.start()) + 1: len(log_text) if end < 0 else end]
        return "oom", "log: " + line.strip()[:200]
    tail = [l for l in log_text.strip().splitlines() if l.strip()][-1:] or [""]
    return "error", tail[0].strip()[:200]


# ---------------------------------------------------------------- the driver


@dataclass
class Driver:
    args: argparse.Namespace
    layout: Layout
    cap_gib: float
    host: str = field(default_factory=host_name)
    stop_signal: bool = False
    child: subprocess.Popen | None = None
    consecutive_errors: int = 0
    attempts_used: dict = field(default_factory=dict)

    # ---- stop

    def stop_files(self) -> list[Path]:
        return [self.layout.logs / "STOP", self.layout.logs / f"STOP.{self.host}"]

    def stop_requested(self) -> bool:
        return self.stop_signal or any(p.exists() for p in self.stop_files())

    def on_signal(self, signum, _frame) -> None:
        self.stop_signal = True
        say(f"signal {signum}: stopping the current month")
        child = self.child
        if child is not None and child.poll() is None:
            # the month process itself: /usr/bin/time does not pass SIGTERM on
            for pid in descendants(child.pid) | {child.pid}:
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass

    # ---- memory

    def wait(self, seconds: float, why: str, lock: DirLock | None = None) -> bool:
        """Sleep, keeping a held lock alive; False if a stop was requested."""
        end = time.time() + seconds
        if seconds > 0:
            say(f"waiting {seconds / 60:.1f} min ({why})")
        while time.time() < end:
            if self.stop_requested():
                return False
            time.sleep(min(self.args.poll_seconds, max(0.0, end - time.time())))
            if lock is not None:
                lock.heartbeat()
        return not self.stop_requested()

    def wait_for_memory(self, lock: DirLock | None) -> bool:
        need = self.args.min_free_gb
        last_note = 0.0
        while True:
            if self.stop_requested():
                return False
            free = free_for_us(self.cap_gib)
            if free >= need:
                return True
            if time.time() - last_note > 600:
                say(f"waiting for memory: {free:.1f} GiB free for this account "
                    f"(MemAvailable {mem_available() / GIB:.1f} GiB, account RSS {account_rss() / GIB:.1f} GiB, "
                    f"cap {self.cap_gib:.0f} GiB), need {need:.0f} GiB")
                last_note = time.time()
            time.sleep(self.args.poll_seconds)
            if lock is not None:
                lock.heartbeat()

    # ---- commands

    def command(self, year: int, month: int, n_jobs_pv: int) -> list[str]:
        values = {
            "year": str(year), "month": f"{month:02d}", "n_jobs_pv": str(n_jobs_pv),
            "out_dir": str(self.layout.agg), "out_dir_farm": str(self.layout.farm),
            "out_dir_factors": str(self.layout.factors), "factor_set": str(self.args.factor_set),
            "figures_dir": str(self.layout.figures), "root": str(self.layout.root), "python": self.args.python,
            "pv_from": "" if self.args.pv_from is None else str(self.args.pv_from),
            "wind_turbines": self.args.wind_turbines or "",
            "wind_wakes": getattr(self.args, "wind_wakes", None) or "",
            "out_dir_farm_series": str(self.layout.farm_series),
        }
        if self.args.month_cmd:
            return [part.format(**values) for part in shlex.split(self.args.month_cmd)]
        cmd = [self.args.python, "-u", str(MONTH_SCRIPT), "--year", values["year"], "--month", values["month"],
               "--n-jobs-pv", values["n_jobs_pv"], "--out-dir", values["out_dir"],
               "--out-dir-farm", values["out_dir_farm"], "--out-dir-factors", values["out_dir_factors"],
               "--factor-set", values["factor_set"], "--figures-dir", values["figures_dir"]]
        if self.args.wind_turbines:
            cmd += ["--wind-turbines", self.args.wind_turbines]
        if getattr(self.args, "wind_wakes", None):
            cmd += ["--wind-wakes", self.args.wind_wakes]
        if getattr(self.args, "no_farm_series", False):
            cmd += ["--no-farm-series"]
        else:
            cmd += ["--out-dir-farm-series", values["out_dir_farm_series"]]
        if self.args.pv_from is not None:
            cmd += ["--pv-from", values["pv_from"]]
        return cmd

    def environment(self) -> dict:
        env = dict(os.environ)
        for var in THREAD_VARS:
            env[var] = str(self.args.threads)
        env.setdefault("MPLBACKEND", "Agg")
        env["HDF5_USE_FILE_LOCKING"] = "FALSE"
        env["PYTHONUNBUFFERED"] = "1"
        return env

    # ---- status

    def record(self, a: Attempt) -> None:
        self.layout.logs.mkdir(parents=True, exist_ok=True)
        row = [a.year, f"{a.month:02d}", a.attempt, "" if a.exit_code is None else a.exit_code, a.cause,
               f"{a.runtime_s:.0f}", "" if a.peak_rss_gib is None else f"{a.peak_rss_gib:.2f}", self.host,
               a.n_jobs_pv, a.start, "" if a.free_gib is None else f"{a.free_gib:.1f}",
               a.detail.replace("\t", " ").replace("\n", " "), self.layout.month_log(a.year, a.month)]
        with ShortLock(self.layout.logs / ".status.lock"):
            new = not self.layout.status.exists()
            with open(self.layout.status, "a", encoding="utf-8") as f:
                if new:
                    f.write("\t".join(STATUS_COLUMNS) + "\n")
                f.write("\t".join(str(v) for v in row) + "\n")

    # ---- one attempt

    def run_attempt(self, year: int, month: int, attempt: int, n_jobs_pv: int, lock: DirLock) -> Attempt:
        a = Attempt(year, month, attempt, n_jobs_pv, start=now())
        for p in self.layout.tmp_files(year, month):
            say(f"{year}-{month:02d}: removing stale temporary {p}")
            p.unlink(missing_ok=True)
        try:
            a.free_gib = free_for_us(self.cap_gib)
        except (OSError, RuntimeError):
            a.free_gib = None
        cmd = self.command(year, month, n_jobs_pv)
        time_file = self.layout.logs / f".time_{year}_{month:02d}_{self.host}_{os.getpid()}.txt"
        time_file.unlink(missing_ok=True)
        full = list(cmd)
        if self.args.nice is not None:
            full = ["nice", "-n", str(self.args.nice)] + full
        use_time = TIME_BIN.exists() and not self.args.no_time
        if use_time:
            full = [str(TIME_BIN), "-v", "-o", str(time_file)] + full
        log_path = self.layout.month_log(year, month)
        with open(log_path, "a", encoding="utf-8") as log:
            log.write(f"\n===== {now()} {self.host} pid {os.getpid()} attempt {attempt} n_jobs_pv {n_jobs_pv} "
                      f"free {a.free_gib if a.free_gib is None else round(a.free_gib, 1)} GiB\n"
                      f"===== {shlex.join(full)}\n")
            log.flush()
            offset = log.tell()
        say(f"{year}-{month:02d}: attempt {attempt}, --n-jobs-pv {n_jobs_pv}, log {log_path}")
        t0 = time.time()
        up0 = uptime()
        pids: set[int] = set()
        with open(log_path, "a", encoding="utf-8") as log:
            self.child = subprocess.Popen(full, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                          env=self.environment(), cwd=str(REPO_ROOT))
            pids.add(self.child.pid)
            first = True
            stop_seen = None
            while True:
                try:
                    self.child.wait(timeout=min(2.0, self.args.poll_seconds) if first else self.args.poll_seconds)
                    break
                except subprocess.TimeoutExpired:
                    pass
                first = False
                live = descendants(self.child.pid) | {self.child.pid}
                pids |= live
                lock.set_children(live)
                lock.heartbeat()
                if self.stop_signal:  # on_signal sent SIGTERM; kill what still runs after a minute
                    stop_seen = stop_seen or time.time()
                    if time.time() - stop_seen > 60:
                        for pid in descendants(self.child.pid) | {self.child.pid}:
                            try:
                                os.kill(pid, signal.SIGKILL)
                            except OSError:
                                pass
        a.exit_code = self.child.returncode
        self.child = None
        a.runtime_s = time.time() - t0
        time_line, a.peak_rss_gib = parse_time_file(time_file) if use_time else ("", None)
        with open(log_path, encoding="utf-8", errors="replace") as log:
            log.seek(offset)
            new_text = log.read()
        if use_time:
            try:
                with open(log_path, "a", encoding="utf-8") as log:
                    log.write("===== /usr/bin/time -v\n" + time_file.read_text(errors="replace"))
            except OSError:
                pass
            time_file.unlink(missing_ok=True)
        kills = dmesg_oom_kills(pids, up0) if a.exit_code else []
        a.cause, a.detail = classify(a.exit_code, time_line, new_text, kills, self.layout.done(year, month),
                                     self.stop_signal)
        with open(log_path, "a", encoding="utf-8") as log:
            log.write(f"===== {now()} exit {a.exit_code} cause {a.cause} {a.detail} runtime {a.runtime_s:.0f} s "
                      f"peak RSS {a.peak_rss_gib if a.peak_rss_gib is None else round(a.peak_rss_gib, 2)} GiB\n")
        self.record(a)
        say(f"{year}-{month:02d}: attempt {attempt} {a.cause} (exit {a.exit_code}, {a.runtime_s / 60:.1f} min, "
            f"peak {a.peak_rss_gib if a.peak_rss_gib is None else round(a.peak_rss_gib, 1)} GiB) {a.detail}")
        return a

    # ---- one month

    def run_month(self, year: int, month: int) -> str:
        """done, done_elsewhere, locked, ok, oom, error or stopped."""
        if self.layout.done(year, month):
            return "done"
        lock = DirLock(self.layout.locks / f"{year}_{month:02d}.lock", self.args.stale_lock_minutes * 60)
        got, note = lock.acquire()
        if not got:
            say(f"{year}-{month:02d}: skipped, {note}")
            return "locked"
        if note != "new":
            say(f"{year}-{month:02d}: lock {note}")
        try:
            if self.layout.done(year, month):  # finished by another driver meanwhile
                return "done_elsewhere"
            first_try = True
            oom_retries = 0
            while True:
                if not self.wait_for_memory(lock):
                    return "stopped"
                n = self.attempts_used.get((year, month), 0) + 1
                self.attempts_used[(year, month)] = n
                n_jobs = self.args.n_jobs_pv if first_try else 1
                a = self.run_attempt(year, month, n, n_jobs, lock)
                first_try = False
                if a.cause != "oom":
                    return a.cause
                if oom_retries >= self.args.max_retries:
                    say(f"{year}-{month:02d}: out of memory {oom_retries + 1} times, recorded as failed")
                    return "oom"
                oom_retries += 1
                pause = min(self.args.retry_wait_min * 2 ** (oom_retries - 1), self.args.max_wait_min) * 60
                if not self.wait(pause, f"out of memory; retry {oom_retries} of {self.args.max_retries} "
                                        f"with --n-jobs-pv 1 after this and enough free memory", lock):
                    return "stopped"
        finally:
            lock.release()

    # ---- the run

    def run(self, months: list[tuple[int, int]]) -> int:
        t0 = time.time()
        results: dict[tuple[int, int], str] = {}
        failed: list[tuple[int, int]] = []
        stop_code = None
        for pass_no, todo in ((1, months), (2, None)):
            if pass_no == 2:
                todo = [ym for ym in failed if not self.layout.done(*ym)]
                if stop_code is not None or not todo:
                    break
                say(f"final pass over {len(todo)} failed month(s)")
                failed = []
            for year, month in todo:
                if self.stop_requested():
                    stop_code = 4
                    break
                out = self.run_month(year, month)
                results[(year, month)] = out
                if out == "ok":
                    self.consecutive_errors = 0
                elif out in ("oom", "error"):
                    failed.append((year, month))
                    if out == "error":
                        self.consecutive_errors += 1
                        if self.consecutive_errors >= self.args.max_consecutive_errors:
                            say(f"stopping: {self.consecutive_errors} non-memory failures in a row "
                                f"(probably a bug; see the logs)")
                            stop_code = 2
                            break
                elif out == "stopped":
                    stop_code = 4
                    break
            if stop_code is not None:
                break
        return self.summary(months, results, failed, stop_code, time.time() - t0)

    def summary(self, months, results, failed, stop_code, elapsed) -> int:
        done_now = [ym for ym in months if self.layout.done(*ym)]
        missing = [ym for ym in months if not self.layout.done(*ym)]
        counts: dict[str, int] = {}
        for v in results.values():
            counts[v] = counts.get(v, 0) + 1
        say("===== summary")
        print(f"months requested: {len(months)}; done (gridded file present): {len(done_now)}; "
              f"not done: {len(missing)}", flush=True)
        print(f"this driver: {', '.join(f'{k} {v}' for k, v in sorted(counts.items())) or 'nothing to do'}; "
              f"{elapsed / 3600:.2f} h on {self.host}", flush=True)
        if missing:
            last = self.last_status()
            for ym in missing:
                row = last.get(ym)
                why = (f"{row['cause']} (attempt {row['attempt']}, exit {row['exit_code']}, {row['detail']})"
                       if row else results.get(ym, "not run"))
                print(f"  not done {ym[0]}-{ym[1]:02d}: {why}; log {self.layout.month_log(*ym)}", flush=True)
        print(f"logs: {self.layout.logs} (status.tsv, <year>_<mm>.log)", flush=True)
        if stop_code is not None:
            return stop_code
        return 0 if not missing else 1

    def last_status(self) -> dict:
        out = {}
        try:
            lines = self.layout.status.read_text(encoding="utf-8").splitlines()
        except OSError:
            return out
        for line in lines[1:]:
            row = dict(zip(STATUS_COLUMNS, line.split("\t")))
            try:
                out[(int(row["year"]), int(row["month"]))] = row
            except (KeyError, ValueError):
                continue
        return out


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--output-root", type=Path, required=True,
                   help="New output folder, e.g. DATA_ROOT/highres-renewable-dataset/uncalibrated-v1.3 "
                        "(uncalibrated-v1.2 is refused)")
    p.add_argument("--years", default="2025-1995", help="Years in the order run, e.g. 2025-1995 (default), 2018,2017")
    p.add_argument("--months", default="1-12", help="Months in the order run within a year (default 1-12)")
    p.add_argument("--factor-set", type=Path, default=Path(config.FACTOR_SET_DIR),
                   help="Complete factor set read (only read) for fallback months (default: the v1.2 set, "
                        "config.FACTOR_SET_DIR)")
    p.add_argument("--pv-from", type=Path, default=None,
                   help="Run root to take the solar output from, unchanged (weather_energy_monthly.py --pv-from): "
                        "only wind is calculated; months it has not finished are calculated in full. It is only "
                        "read: its locks, status.tsv and STOP files do not count here")
    p.add_argument("--wind-turbines", choices=("register", "start-year"), default=None,
                   help="Wind turbine model of the month runs (weather_energy_monthly.py --wind-turbines; default "
                        "config.WIND_TURBINES)")
    p.add_argument("--wind-wakes", choices=("jensen", "none"), default=None,
                   help="Wake losses of the month runs (weather_energy_monthly.py --wind-wakes; default "
                        "config.WIND_WAKES)")
    p.add_argument("--no-farm-series", action="store_true",
                   help="Do not write the internal per-farm wind series ({root}/per-farm-series/)")
    p.add_argument("--n-jobs-pv", type=int, default=2, help="PV jobs on the first attempt (default 2; 1 on retries)")
    p.add_argument("--max-retries", type=int, default=3, help="Retries of a month after running out of memory (default 3)")
    p.add_argument("--max-consecutive-errors", type=int, default=2,
                   help="Stop after this many non-memory failures in a row (default 2)")
    p.add_argument("--min-free-gb", type=float, default=70.0,
                   help="Free memory (GiB) this account needs before a month starts (default 70)")
    p.add_argument("--mem-cap-gb", type=float, default=None,
                   help=f"Per-user memory cap of the node, GiB (default: the user slice's limit, else {DEFAULT_CAP_GIB:.0f})")
    p.add_argument("--retry-wait-min", type=float, default=5.0,
                   help="Wait before the first retry after running out of memory, minutes; doubles per retry (default 5)")
    p.add_argument("--max-wait-min", type=float, default=60.0, help="Longest wait between retries, minutes (default 60)")
    p.add_argument("--stale-lock-minutes", type=float, default=15.0,
                   help="A lock of another host without a heartbeat for this long is taken over (default 15)")
    p.add_argument("--threads", type=int, default=2, help="OMP_NUM_THREADS etc. of the month runs (default 2)")
    p.add_argument("--nice", type=int, default=10, help="nice level of the month runs (default 10)")
    p.add_argument("--python", default=sys.executable, help="Python of the month runs (default: this one)")
    p.add_argument("--month-cmd", default=None,
                   help="Month command template instead of weather_energy_monthly.py (tests); placeholders: "
                        + ", ".join("{" + k + "}" for k in PLACEHOLDERS))
    p.add_argument("--poll-seconds", type=float, default=60.0, help=argparse.SUPPRESS)
    p.add_argument("--no-time", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--dry-run", action="store_true", help="List the months to run and their commands, run nothing")
    p.add_argument("--allow-mixed", action="store_true",
                   help="Resume a root whose finished months were written with another commit, other register "
                        "snapshots or other settings (provenance.py); without it such a root is refused")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        years = parse_int_list(args.years, 1900, 2100, "year")
        month_list = parse_int_list(args.months, 1, 12, "month")
    except ValueError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 3
    reason = refuse_reason(args.output_root) or pv_from_reason(args.output_root, args.pv_from)
    if reason:
        print(f"refused: {reason}", file=sys.stderr)
        return 3
    if args.n_jobs_pv < 1 or args.max_retries < 0 or args.max_consecutive_errors < 1:
        print("refused: --n-jobs-pv and --max-consecutive-errors must be at least 1, --max-retries at least 0",
              file=sys.stderr)
        return 3
    cap = args.mem_cap_gb if args.mem_cap_gb is not None else (detect_cap() or DEFAULT_CAP_GIB)
    if args.min_free_gb > cap:
        print(f"refused: --min-free-gb {args.min_free_gb} is above the cap {cap:.0f} GiB", file=sys.stderr)
        return 3
    if not args.month_cmd and not Path(args.factor_set).is_dir():
        print(f"refused: factor set {args.factor_set} is not a folder", file=sys.stderr)
        return 3
    layout = Layout(Path(os.path.abspath(args.output_root)))
    months = [(y, m) for y in years for m in month_list]
    driver = Driver(args, layout, cap)
    # step 14: never mix months of another commit, other snapshots or other settings in one root
    import provenance
    current = provenance.fingerprint(args.wind_turbines, getattr(args, "wind_wakes", None), args.pv_from)
    say(f"code {current['cerfres_git_commit']} (CERFRES {current['cerfres_version']}); snapshots "
        f"{current['cerfres_snapshots']}; settings {current['cerfres_settings']}")
    conflicts = provenance_conflicts(layout, current)
    if conflicts:
        head = (f"{len(conflicts)} finished month(s) in {layout.root} were written with another commit, other "
                f"snapshots or other settings than this run")
        for line in conflicts[:20]:
            print(f"  {line}", file=sys.stderr, flush=True)
        if len(conflicts) > 20:
            print(f"  ... and {len(conflicts) - 20} more", file=sys.stderr, flush=True)
        if not args.allow_mixed:
            print(f"refused: {head}; use a new output root, or --allow-mixed to resume anyway", file=sys.stderr)
            return 3
        say(f"--allow-mixed: {head}; resuming anyway")
    if args.dry_run:
        todo = [ym for ym in months if not layout.done(*ym)]
        print(f"{len(months)} months, {len(months) - len(todo)} done, {len(todo)} to run", flush=True)
        for y, m in todo:
            print(shlex.join(driver.command(y, m, args.n_jobs_pv)), flush=True)
        return 0
    for d in (layout.agg, layout.farm, layout.factors, layout.figures, layout.locks):
        d.mkdir(parents=True, exist_ok=True)
    stops = [p for p in driver.stop_files() if p.exists()]
    if stops:
        print(f"refused: stop file(s) present, remove them to run: {', '.join(map(str, stops))}", file=sys.stderr)
        return 4
    signal.signal(signal.SIGTERM, driver.on_signal)
    signal.signal(signal.SIGINT, driver.on_signal)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    say(f"{host_name()} pid {os.getpid()}: {len(months)} months ({years[0]}..{years[-1]}), output root {layout.root}")
    say(f"factor set (read only) {args.factor_set}; memory cap {cap:.0f} GiB, need {args.min_free_gb:.0f} GiB free "
        f"before a month; --n-jobs-pv {args.n_jobs_pv} (1 on retries), {args.max_retries} retries")
    if args.pv_from is not None:
        say(f"solar output taken from {args.pv_from} (read only); wind turbines {args.wind_turbines or 'config default'}")
    say(f"logs: {layout.logs} (status.tsv, <year>_<mm>.log); stop after the current month: touch "
        f"{layout.logs / 'STOP'} (all nodes) or {layout.logs / ('STOP.' + host_name())}")
    return driver.run(months)


if __name__ == "__main__":
    sys.exit(main())
