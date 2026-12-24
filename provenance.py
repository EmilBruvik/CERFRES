"""What made a month's output: code, input snapshots and main settings (step 14).

Every month file of the pipeline (country series, gridded file, internal per-farm series) carries
the attributes of file_attrs():

- cerfres_version: config.CERFRES_VERSION.
- cerfres_git_commit: the commit of the repository the code ran from (git_commit), with "+changes"
  and a short hash of the differences when the working tree differs from it (tracked changes and
  untracked files that are not ignored), so two different uncommitted states never look alike.
  "unknown (...)" where git is missing or the folder is not a repository; this never fails.
- cerfres_snapshots: JSON, register or table -> the snapshot date read (snapshot_dates).
- cerfres_settings: JSON, the main settings (settings): turbines, wakes, rooftop profile and tilt,
  and the other model switches of config.py that change the output.

scripts/run_pipeline.py compares these with its own (fingerprint) before it resumes a root: a root
whose finished months were written with another commit, other snapshots or other settings is
refused unless --allow-mixed is given (mismatches).
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
ATTRS = ("cerfres_version", "cerfres_git_commit", "cerfres_snapshots", "cerfres_settings")
#the attributes that must agree for a root to be resumed (all of ATTRS)
MATCH_ATTRS = ATTRS


def _git(args: list[str], repo: Path, timeout: float = 60.0) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, timeout=timeout,
                           env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None


def git_commit(repo: str | Path | None = None) -> str:
    """The short commit hash of HEAD, plus "+changes.<hash>" if the working tree differs from it
    (git diff HEAD, and the contents of untracked files that are not ignored); "unknown (no git)"
    or "unknown (not a git repository)" otherwise. Never raises."""
    repo = REPO_ROOT if repo is None else Path(repo)
    try:
        if _git(["--version"], repo) is None:
            return "unknown (no git)"
        head = _git(["rev-parse", "--short=12", "HEAD"], repo)
        if head is None or not head.strip():
            return "unknown (not a git repository)"
        head = head.strip()
        diff = _git(["diff", "HEAD", "--no-color", "--no-ext-diff", "--binary"], repo)
        others = _git(["ls-files", "--others", "--exclude-standard", "-z"], repo)
        if diff is None or others is None:
            return f"{head}+unknown-changes"
        untracked = sorted(p for p in others.split("\0") if p)
        if not diff and not untracked:
            return head
        h = hashlib.sha256(diff.encode("utf-8"))
        for p in untracked:
            h.update(b"\0" + p.encode("utf-8") + b"\0")
            try:
                h.update((repo / p).read_bytes())
            except OSError:
                h.update(b"<unreadable>")
        return f"{head}+changes.{h.hexdigest()[:10]}"
    except Exception as e:  # provenance must never stop a run
        return f"unknown ({type(e).__name__})"


def snapshot_dates() -> dict[str, str]:
    """Register or table -> the snapshot (date folder) the run reads: the wind registers of
    config.WIND_FLEET_SOURCES / PV_FLEET_SOURCES (MaStR, Géorisques and ODRÉ, REPD, Vindbrukskollen,
    ENS, NVE), and the full official capacity tables. "missing: ..." where none is found."""
    import config
    out: dict[str, str] = {}

    def put(name, fn):
        try:
            out[name] = Path(fn()).name
        except Exception as e:  # noqa: BLE001 - recorded, not raised
            out[name] = f"missing: {type(e).__name__}"

    import fleet_ens, fleet_georisques, fleet_mastr, fleet_nve, fleet_repd, fleet_vbk
    put("mastr", fleet_mastr.snapshot_dir)
    put("georisques", fleet_georisques.snapshot_dir)
    put("odre", lambda: fleet_georisques.odre_dir() or "none")
    put("repd", fleet_repd.snapshot_dir)
    put("vbk", fleet_vbk.snapshot_dir)
    put("ens", fleet_ens.snapshot_dir)
    put("nve", fleet_nve.snapshot_dir)
    try:
        import official_tables
        folder = official_tables.full_folder()
        out["official_capacity_full"] = Path(folder).name if folder is not None else "none (filtered tables)"
    except Exception as e:  # noqa: BLE001
        out["official_capacity_full"] = f"missing: {type(e).__name__}"
    out["gem_wind_tracker"] = Path(config.WIND_TRACKER_CSV).name
    out["gem_solar_tracker"] = Path(config.SOLAR_TRACKER_CSV).name
    return out


def settings(wind_turbines: str | None = None, wind_wakes: str | None = None, pv_from=None) -> dict:
    """The main settings of a month run: the wind turbine and wake modes (the command-line value,
    else config's), the rooftop profile and tilt, and the other switches of config.py that change
    the output. pv_from: the --pv-from root, if any (its solar output is taken over)."""
    import config
    g = lambda name, default=None: getattr(config, name, default)  # noqa: E731
    return {
        "wind_turbines": wind_turbines or g("WIND_TURBINES"),
        "wind_wakes": wind_wakes or g("WIND_WAKES"),
        "wind_turbine_relations": bool(g("WIND_TURBINE_RELATIONS_CSV") and Path(g("WIND_TURBINE_RELATIONS_CSV")).is_file()),
        "wind_phase_period": g("WIND_PHASE_PERIOD"),
        "wind_fleet_sources": g("WIND_FLEET_SOURCES"),
        "wind_synthetic_history": g("WIND_SYNTHETIC_HISTORY"),
        "wind_regional_scaling": sorted(g("WIND_REGIONAL_SCALING", {}) or {}),
        "pv_fleet_sources": g("PV_FLEET_SOURCES"),
        "pv_drop_tz": g("PV_DROP_TZ"),
        "pv_distributed_profile": g("PV_DISTRIBUTED_PROFILE"),
        "pv_distributed_profile_deg": g("PV_DISTRIBUTED_PROFILE_DEG"),
        "pv_rooftop_tilt_deg": g("PV_ROOFTOP_TILT_DEG"),
        "pv_min_irr_rule": g("PV_MIN_IRR_RULE"),
        "pv_solar_thermal_model": g("PV_SOLAR_THERMAL_MODEL"),
        "pv_tracking_max_lat": g("PV_TRACKING_MAX_LAT"),
        "csp_towers": ",".join(str(v) for v in g("CSP_TOWER_IDS", ())) or "none",
        "fleet_year_only_start": g("FLEET_YEAR_ONLY_START", "01-01"),
        "fleet_year_only_end": g("FLEET_YEAR_ONLY_END", "12-31"),
        "publish_restricted_unit": g("PUBLISH_RESTRICTED_UNIT", "rows"),
        "pv_from": None if pv_from is None else str(pv_from),
    }


def fingerprint(wind_turbines: str | None = None, wind_wakes: str | None = None, pv_from=None) -> dict[str, str]:
    """The provenance attributes (ATTRS) of a month run with these command-line choices."""
    import config
    return {
        "cerfres_version": str(getattr(config, "CERFRES_VERSION", "unknown")),
        "cerfres_git_commit": git_commit(),
        "cerfres_snapshots": json.dumps(snapshot_dates(), sort_keys=True),
        "cerfres_settings": json.dumps(settings(wind_turbines, wind_wakes, pv_from), sort_keys=True, default=str),
    }


def file_attrs(fp: dict[str, str]) -> dict[str, str]:
    """The attributes written into a month file: the fingerprint, and the settings of the step 14
    request also one by one (readable without JSON)."""
    s = json.loads(fp["cerfres_settings"])
    out = dict(fp)
    out["pv_distributed_profile"] = str(s.get("pv_distributed_profile"))
    out["pv_rooftop_tilt_deg"] = str(s.get("pv_rooftop_tilt_deg"))
    out["pv_solar_thermal_model"] = str(s.get("pv_solar_thermal_model"))
    out["pv_tracking_max_lat"] = str(s.get("pv_tracking_max_lat"))
    out["csp_towers"] = str(s.get("csp_towers"))
    out["fleet_year_only_start"] = str(s.get("fleet_year_only_start"))
    out["fleet_year_only_end"] = str(s.get("fleet_year_only_end"))
    return out


def read_attrs(path: str | Path) -> dict[str, str] | None:
    """The ATTRS of a month file (h5py; NetCDF4 files), {} if it has none, None if unreadable."""
    try:
        import h5py
        with h5py.File(path, "r") as f:
            out = {}
            for k in ATTRS:
                if k in f.attrs:
                    v = f.attrs[k]
                    out[k] = v.decode("utf-8") if isinstance(v, bytes) else str(v)
            return out
    except Exception:  # noqa: BLE001
        return None


def mismatches(found: dict[str, str] | None, current: dict[str, str]) -> list[str]:
    """What differs between a file's attributes and the current fingerprint ([] if nothing). A file
    without the attributes (written before step 14) or unreadable differs in everything."""
    if found is None:
        return ["file unreadable"]
    out = []
    for k in MATCH_ATTRS:
        a, b = found.get(k), current.get(k)
        if a is None:
            out.append(f"{k}: not recorded")
        elif a != b:
            if k in ("cerfres_settings", "cerfres_snapshots"):
                try:
                    da, db = json.loads(a), json.loads(b)
                    keys = sorted(set(da) | set(db))
                    diff = [f"{x}={da.get(x)!r}->{db.get(x)!r}" for x in keys if da.get(x) != db.get(x)]
                    out.append(f"{k}: " + ", ".join(diff))
                    continue
                except ValueError:
                    pass
            out.append(f"{k}: {a} -> {b}")
    return out
