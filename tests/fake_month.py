#!/usr/bin/env python3
"""A stand-in for weather_energy_monthly.py in the tests of scripts/run_pipeline.py.

What a call does comes from a JSON spec: {"YYYY-MM": [action, action, ...], "default": [...]},
one action per call of that month (the last one repeats). Actions:
  ok            write the country series and the gridded file (temporary file, then rename), exit 0
  sleep:S       sleep S seconds, then ok
  oom           kill itself with SIGKILL, as the kernel's OOM killer does (exit 137 under time)
  memoryerror   print a numpy-style MemoryError traceback, exit 1
  error         print an ordinary traceback, exit 1
  nogrid        exit 0 without writing the gridded file
Every call appends a JSON line (year, month, n_jobs_pv, action, pid) to --calls.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from pathlib import Path


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--year", required=True)
    p.add_argument("--month", required=True)
    p.add_argument("--n-jobs-pv", type=int, required=True)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--out-dir-farm", required=True)
    p.add_argument("--spec", required=True)
    p.add_argument("--calls", required=True)
    a = p.parse_args()

    key = f"{a.year}-{a.month}"
    spec = json.loads(Path(a.spec).read_text())
    actions = spec.get(key, spec.get("default", ["ok"]))
    calls = Path(a.calls)
    previous = 0
    if calls.exists():
        previous = sum(1 for line in calls.read_text().splitlines()
                       if line and json.loads(line)["key"] == key)
    action = actions[min(previous, len(actions) - 1)]
    with open(calls, "a") as f:
        f.write(json.dumps({"key": key, "year": int(a.year), "month": int(a.month), "n_jobs_pv": a.n_jobs_pv,
                            "action": action, "pid": os.getpid()}) + "\n")
    print(f"=== Running {key} with {a.n_jobs_pv} PV jobs: {action}", flush=True)

    if action.startswith("sleep:"):
        time.sleep(float(action.split(":", 1)[1]))
        action = "ok"
    if action == "oom":
        os.kill(os.getpid(), signal.SIGKILL)
    if action == "memoryerror":
        print("Traceback (most recent call last):\n  File \"x.py\", line 1, in <module>\n"
              "numpy.core._exceptions._ArrayMemoryError: Unable to allocate 3.29 GiB for an array", flush=True)
        return 1
    if action == "error":
        print("Traceback (most recent call last):\n  File \"x.py\", line 1, in <module>\n"
              "ValueError: something is wrong", flush=True)
        return 1
    if action == "nogrid":
        return 0
    for folder, name in ((a.out_dir, "pv_wind_country_timeseries"), (a.out_dir_farm, "pv_wind_grid")):
        d = Path(folder) / a.year
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / f".tmp_{a.month}_{a.year}_{name}_{os.getpid()}.nc"
        tmp.write_text("fake")
        os.replace(tmp, d / f"{a.month}_{a.year}_{name}.nc")
    return 0


if __name__ == "__main__":
    sys.exit(main())
