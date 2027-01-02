"""Step 9: the full official tables (outside git) and the filtered ones (data/); which one a process
reads (official_tables.py), the fallback warning, and that no withheld value is in a file git would
commit (scripts/check_withheld.py). Every number in the fixtures is made up; the checks against the
real full tables skip when they are not available."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import config
import official_tables as otab


@pytest.fixture
def fresh(monkeypatch):
    """A clean resolution for the test (restored afterwards), no pinned date."""
    monkeypatch.setattr(otab, "_RESOLVED", None)
    monkeypatch.setattr(config, "OFFICIAL_CAPACITY_FULL_DATE", None)
    return monkeypatch


def _fake_full(folder: Path) -> Path:
    """A dated folder with two full tables (copies of data/'s filtered tables, enough to resolve)."""
    folder.mkdir(parents=True)
    shutil.copyfile(config.OFFICIAL_WIND_CAPACITY_CSV, folder / otab.FULL_NAMES[otab.WIND])
    shutil.copyfile(config.OFFICIAL_PV_CAPACITY_CSV, folder / otab.FULL_NAMES[otab.PV])
    return folder


def test_withheld_sources_match_the_fetch_script():
    import fetch_official_capacity as foc

    assert set(otab.WITHHELD_SOURCES) == set(foc.NOT_REDISTRIBUTABLE)


def test_full_tables_are_found_in_the_latest_dated_folder(tmp_path, fresh):
    _fake_full(tmp_path / "2026-01-01")
    latest = _fake_full(tmp_path / "2026-02-01")
    (tmp_path / "notes").mkdir()
    fresh.setenv(config.OFFICIAL_CAPACITY_FULL_ENV, str(tmp_path))
    t = otab.resolve(refresh=True)
    assert t.mode == otab.FULL and t.folder == latest
    assert otab.wind_csv() == latest / "official_wind_capacity_full.csv"
    assert otab.pv_csv() == latest / "official_pv_capacity_full.csv"
    # a pinned date, or the dated folder itself
    fresh.setattr(config, "OFFICIAL_CAPACITY_FULL_DATE", "2026-01-01")
    assert otab.full_folder() == tmp_path / "2026-01-01"
    fresh.setattr(config, "OFFICIAL_CAPACITY_FULL_DATE", "2099-01-01")
    with pytest.raises(FileNotFoundError, match="2099-01-01"):
        otab.full_folder()
    fresh.setattr(config, "OFFICIAL_CAPACITY_FULL_DATE", None)
    fresh.setenv(config.OFFICIAL_CAPACITY_FULL_ENV, str(latest))
    assert otab.full_folder() == latest


def test_the_fallback_warns_loudly_and_names_the_countries(tmp_path, fresh, capsys):
    fresh.setenv(config.OFFICIAL_CAPACITY_FULL_ENV, str(tmp_path / "nowhere"))
    with pytest.warns(otab.FilteredTablesWarning) as rec:
        t = otab.resolve(refresh=True)
    assert t.mode == otab.FILTERED and t.folder is None
    assert t.wind == Path(config.OFFICIAL_WIND_CAPACITY_CSV) and t.pv == Path(config.OFFICIAL_PV_CAPACITY_CSV)
    msg = str(rec[0].message)
    for country in ("Italy", "Hungary", "Ireland", *otab.QA_WITHOUT_WITHHELD["wind"], *otab.QA_WITHOUT_WITHHELD["pv"]):
        assert country in msg, country
    assert "WARNING" in capsys.readouterr().err
    # cached: the same pair for the whole process, no second warning
    assert otab.resolve() is t


@pytest.mark.parametrize("make_root", [False, True])
def test_a_pinned_date_falls_back_without_any_full_table(tmp_path, fresh, capsys, make_root):
    """As with the published input data: config.py pins a date, but there are no full tables."""
    root = tmp_path / "tables"
    if make_root:
        (root / "inputs").mkdir(parents=True)
    fresh.setenv(config.OFFICIAL_CAPACITY_FULL_ENV, str(root))
    fresh.setattr(config, "OFFICIAL_CAPACITY_FULL_DATE", "2026-12-19")
    with pytest.warns(otab.FilteredTablesWarning):
        t = otab.resolve(refresh=True)
    assert t.mode == otab.FILTERED and t.folder is None
    assert "WARNING" in capsys.readouterr().err


def test_a_wrong_pinned_date_beside_other_tables_is_an_error(tmp_path, fresh):
    _fake_full(tmp_path / "2026-01-01")
    fresh.setenv(config.OFFICIAL_CAPACITY_FULL_ENV, str(tmp_path))
    fresh.setattr(config, "OFFICIAL_CAPACITY_FULL_DATE", "2026-12-19")
    with pytest.raises(FileNotFoundError, match="2026-12-19.*but in 2026-01-01"):
        otab.resolve(refresh=True)


def test_an_incomplete_full_folder_is_an_error_not_a_mix(tmp_path, fresh):
    folder = tmp_path / "2026-01-01"
    folder.mkdir()
    shutil.copyfile(config.OFFICIAL_WIND_CAPACITY_CSV, folder / otab.FULL_NAMES[otab.WIND])
    fresh.setenv(config.OFFICIAL_CAPACITY_FULL_ENV, str(tmp_path))
    with pytest.raises(FileNotFoundError, match="never mixed"):
        otab.resolve(refresh=True)


def test_require_same_mode():
    full = pd.DataFrame({"Source": ["A", "B"], "Redistributable": ["yes", "no"]})
    filtered = pd.DataFrame({"Source": ["A"], "Redistributable": ["yes"]})
    assert otab.require_same_mode(full, full) == otab.FULL
    assert otab.require_same_mode(filtered, filtered) == otab.FILTERED
    with pytest.raises(ValueError, match="mixed"):
        otab.require_same_mode(full, filtered)
    with pytest.raises(ValueError, match="Redistributable"):
        otab.table_mode(pd.DataFrame({"Source": ["A"]}))


def test_config_entries_drop_withheld_sources_only_without_the_full_tables(tmp_path, fresh):
    fresh.setenv(config.OFFICIAL_CAPACITY_FULL_ENV, str(tmp_path / "nowhere"))
    with pytest.warns(otab.FilteredTablesWarning):
        otab.resolve(refresh=True)
    wind = otab.config_entries(config.WIND_REGIONAL_SCALING)
    pv = otab.config_entries(config.PV_DISTRIBUTED_SERIES)
    assert wind["Italy"]["sources"] == [s for s in config.WIND_REGIONAL_SCALING["Italy"]["sources"] if s != "Terna"]
    assert "Terna" not in pv["Italy"]["sources"] and pv["Italy"]["sources"]
    assert "MAVIR" not in pv["Hungary"]["sources"] and pv["Hungary"]["sources"]
    assert "SEAI" not in pv["Ireland"]["sources"] and pv["Ireland"]["sources"]
    for entries in (wind, pv):
        for e in entries.values():
            assert not set(e.get("sources", [])) & set(otab.WITHHELD_SOURCES)
    # every other entry is unchanged; the configuration itself is not touched
    for c, e in config.PV_DISTRIBUTED_SERIES.items():
        if not set(e.get("sources", [])) & set(otab.WITHHELD_SOURCES):
            assert pv[c] == e, c
    assert "Terna" in config.WIND_REGIONAL_SCALING["Italy"]["sources"]
    # with the full tables: the configuration as it is
    fresh.setenv(config.OFFICIAL_CAPACITY_FULL_ENV, str(_fake_full(tmp_path / "2026-01-01")))
    otab.resolve(refresh=True)
    assert otab.config_entries(config.PV_DISTRIBUTED_SERIES) is config.PV_DISTRIBUTED_SERIES


def test_targets_list_names_every_country_with_a_withheld_target():
    withheld = set(otab.WITHHELD_SOURCES)
    uses = {c for entries in (config.WIND_REGIONAL_SCALING, config.PV_DISTRIBUTED_SERIES)
            for c, e in entries.items() if set(e.get("sources", [])) & withheld}
    assert uses == set(otab.TARGETS_WITHOUT_WITHHELD)


def test_the_lists_match_the_full_tables():
    paths = otab.full_paths()
    if paths is None:
        pytest.skip("full official tables not available")
    no = {k: pd.read_csv(p, keep_default_na=False, dtype=str).query("Redistributable == 'no'")
          for k, p in paths.items()}
    for kind in (otab.WIND, otab.PV):
        assert set(otab.QA_WITHOUT_WITHHELD[kind]) <= set(no[kind]["Country"]), kind
    for country in otab.TARGETS_WITHOUT_WITHHELD:
        assert country in set(no["wind"]["Country"]) | set(no["pv"]["Country"])


def test_no_module_reads_the_repository_tables_directly():
    """Every reader goes through official_tables (full tables when available, else filtered, never
    mixed); only these modules may name config.OFFICIAL_*_CAPACITY_CSV."""
    allowed = {"config.py", "official_tables.py", "scripts/fetch_official_capacity.py"}
    offenders = []
    for path in sorted(list(ROOT.glob("*.py")) + list((ROOT / "scripts").glob("*.py"))):
        rel = path.relative_to(ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        if rel not in allowed and ("OFFICIAL_WIND_CAPACITY_CSV" in text or "OFFICIAL_PV_CAPACITY_CSV" in text):
            offenders.append(rel)
    assert not offenders


def test_fetch_never_overwrites_a_full_table_folder(tmp_path):
    import fetch_official_capacity as foc

    assert foc.full_tables_folder("2026-01-01", full_out=tmp_path / "new") == tmp_path / "new"
    _fake_full(tmp_path / "old")
    with pytest.raises(SystemExit, match="never overwritten"):
        foc.full_tables_folder("2026-01-01", full_out=tmp_path / "old")


def test_fetch_writes_the_full_tables_outside_and_the_filtered_ones_in_data(tmp_path):
    import fetch_official_capacity as foc

    def table(rows):
        base = {"Country": "Austria", "Area": "AT", "As of": "2024-12-31", "Onshore (MW)": "",
                "Offshore (MW)": "", "URL": "u", "Retrieved": "2026-01-01", "Licence": "l", "AC/DC": "",
                "Note": "n"}
        return pd.DataFrame([{**base, "Year": y, "Total (MW)": v, "Source": s, "Redistributable": r}
                             for y, v, s, r in rows])[foc.COLUMNS]

    wind = table([(2023, 111.1, "Energy-Charts", "yes"), (2024, 222.2, "ENTSO-E NGC", "no")])
    pv = table([(2023, 333.3, "Eurostat nrg_inf_epcrw", "yes"), (2024, 444.4, "ENTSO-E NGC", "no")])
    folder = tmp_path / "tables" / "2026-01-01"
    foc.write_tables(wind, pv, folder, tmp_path / "data" / "w.csv", tmp_path / "data" / "p.csv")
    full_w = pd.read_csv(folder / otab.FULL_NAMES[otab.WIND], dtype=str, keep_default_na=False)
    pub_w = pd.read_csv(tmp_path / "data" / "w.csv", dtype=str, keep_default_na=False)
    assert set(full_w["Redistributable"]) == {"yes", "no"} and set(pub_w["Redistributable"]) == {"yes"}
    assert (folder / otab.FULL_NAMES[otab.PV]).is_file()
    assert otab.table_mode(full_w) == otab.FULL and otab.table_mode(pub_w) == otab.FILTERED


def test_withheld_inputs_are_required_for_the_full_tables(tmp_path):
    import fetch_official_capacity as foc

    with pytest.raises(FileNotFoundError, match="outside git"):
        foc.read_withheld_inputs(tmp_path / "missing.csv")
    f = tmp_path / "inputs.csv"
    f.write_text("Country,Source,Total (MW)\nHungary,MAVIR,1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="columns"):
        foc.read_withheld_inputs(f)
    f.write_text("Country,Source,Total (MW),Note\nHungary,MAVIR,1111.1,made up\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Ireland"):
        foc.read_withheld_inputs(f)
    f.write_text("Country,Source,Total (MW),Note\nHungary,MAVIR,1111.1,made up\nIreland,SEAI,2222.2,made up\n",
                 encoding="utf-8")
    entries = foc.national_pv_entries(f)
    assert ("Hungary", 1111.1) in {(e[0], e[1]) for e in entries}
    assert ("Ireland", 2222.2) in {(e[0], e[1]) for e in entries}


def test_gitignore_keeps_full_tables_out_and_data_files_in():
    import subprocess

    probe = ["data/official_wind_capacity_full.csv", "data/official_pv_capacity_full.csv",
             "official_pv_capacity_full.csv"]
    needed = ["data/official_wind_capacity.csv", "data/official_pv_capacity.csv", "data/pv_regional_targets.csv",
              "data/wind_fleet_additions.csv", "data/wind_fleet_corrections.csv", "data/wind_fleet_exclusions.csv",
              "data/official_capacity_README.md"]
    try:
        res = subprocess.run(["git", "check-ignore", "--no-index", "-v", *probe, *needed], cwd=ROOT,
                             capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        pytest.skip("git not available")
    if res.returncode not in (0, 1):
        pytest.skip(f"git check-ignore failed: {res.stderr.strip()}")
    rule = {}
    for line in res.stdout.splitlines():
        src, path = line.split("\t")
        rule[path] = src.split(":", 2)[2]
    for p in probe:
        assert p in rule and not rule[p].startswith("!"), p           # ignored
    for p in needed:
        assert p not in rule or rule[p].startswith("!"), p            # not ignored (or re-included)


# ------------------------------------------------------------------ the leak scan (scripts/check_withheld.py)

FULL = ("Source,Area,Year,Total (MW),Note,Redistributable\n"
        "Pub,X,2024,1500.5,published,yes\n"
        "Hidden,X,2025,7421.3,made up,no\n")


def test_check_withheld_finds_a_value_in_any_file(tmp_path):
    import check_withheld as cw

    t = tmp_path / "t_full.csv"
    t.write_text(FULL, encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "ok.md").write_text("1 500.5 MW published\n", encoding="utf-8")
    (repo / "bad.md").write_text("line one\nHidden: 7 421,3 MW\n", encoding="utf-8")
    (repo / "bad.csv").write_text("a,b\nx,\"7,421.3\"\n", encoding="utf-8")
    (repo / "blob.bin").write_bytes(b"\x00\x017421.3")
    status, lines = cw.scan(repo, tables=[t], files=["ok.md", "bad.md", "bad.csv", "blob.bin"])
    assert status == cw.LEAKS
    assert any(l.startswith("bad.md:2:") for l in lines) and any(l.startswith("bad.csv:") for l in lines)
    assert not any(l.startswith(("ok.md", "blob.bin")) for l in lines)
    status, lines = cw.scan(repo, tables=[t], files=["ok.md"])
    assert status == cw.CLEAN and not lines


def test_check_withheld_skips_without_the_full_tables(tmp_path, fresh):
    import check_withheld as cw

    fresh.setenv(config.OFFICIAL_CAPACITY_FULL_ENV, str(tmp_path / "nowhere"))
    status, _ = cw.scan(ROOT)
    assert status == cw.SKIPPED
    assert cw.main([]) == 0 and cw.main(["--strict"]) == 2


def test_no_withheld_value_in_any_file_git_would_commit():
    """Every tracked and untracked-but-not-ignored file, against the current full tables."""
    import subprocess

    import check_withheld as cw

    if otab.full_paths() is None:
        pytest.skip("full official tables not available")
    try:
        status, lines = cw.scan(ROOT)
    except (OSError, subprocess.SubprocessError) as e:
        pytest.skip(f"git not available: {e}")
    assert status == cw.CLEAN, "withheld values in files git would commit:\n" + "\n".join(lines[:40])
