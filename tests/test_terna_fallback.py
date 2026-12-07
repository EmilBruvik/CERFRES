"""Step 6c: Italy without Terna. Terna's terms are personal/non-commercial; it stays the source of
Italy's targets, but removing "Terna" from config.WIND_REGIONAL_SCALING["Italy"] and
config.PV_DISTRIBUTED_SERIES["Italy"] must give a valid fleet from Eurostat alone (national, to 2024,
held at 2024 for 2025). Uses the repository's filtered official tables (data/, which hold no Terna
row since step 9: exactly the fallback of official_tables.config_entries); the farms are synthetic."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import config
import fleet_sources as fs
import pv_distributed as pvd
import pv_regional_scaling as prs
import wind_fleet as wf
import wind_regional_scaling as wrs

EUROSTAT = "Eurostat nrg_inf_epcrw"


def without_terna(entries: dict) -> dict:
    return {c: {**e, "sources": [s for s in e["sources"] if s != "Terna"]} for c, e in entries.items()}


WIND_FALLBACK = without_terna(config.WIND_REGIONAL_SCALING)
PV_FALLBACK = without_terna(config.PV_DISTRIBUTED_SERIES)


@pytest.fixture(scope="module")
def wind_official():
    return wf.read_official(config.OFFICIAL_WIND_CAPACITY_CSV)


@pytest.fixture(scope="module")
def pv_official():
    return wf.read_official(config.OFFICIAL_PV_CAPACITY_CSV)


def eurostat(official):
    """Eurostat's Italian onshore wind (the target; Total where no split) or PV total per year."""
    t = official[(official["Area"] == "IT") & (official["Source"] == EUROSTAT)
                 & ~official["Note"].str.startswith(wf.NOT_FOR_QA)]
    mw = t["Onshore (MW)"].where(t["Onshore (MW)"].notna(), t["Total (MW)"]).astype(float)
    return dict(zip(t["Year"].astype(int), mw))


def test_config_falls_back_to_eurostat():
    assert "Terna" in config.WIND_REGIONAL_SCALING["Italy"]["sources"]
    assert "Terna" in config.PV_DISTRIBUTED_SERIES["Italy"]["sources"]
    assert WIND_FALLBACK["Italy"]["sources"] == [EUROSTAT]
    assert PV_FALLBACK["Italy"]["sources"] == [EUROSTAT]


def test_wind_targets_without_terna_are_eurostat_national(wind_official):
    spec = wrs.spec_from_config("Italy", WIND_FALLBACK["Italy"], {"Italy": "IT"})
    tgt, national = wrs.targets(wind_official, spec)
    assert set(tgt["Region"]) == {"IT"}                       # no regional Eurostat rows: one region
    assert set(national["Source"]) == {EUROSTAT}
    assert int(national["Year"].min()) == 2000 and int(national["Year"].max()) == 2024
    es = eurostat(wind_official)
    for y, mw in zip(national["Year"], national["MW"]):
        assert mw == pytest.approx(es[int(y)])


def italy_farms() -> pd.DataFrame:
    rows = [{"Capacity (MW)": 10.0, "Start year": 1995, "Latitude": 41.5, "Longitude": 15.5, "State/Province": "Puglia"},
            {"Capacity (MW)": 20.0, "Start year": 1998, "Latitude": 37.6, "Longitude": 13.9, "State/Province": "Sicilia"},
            {"Capacity (MW)": 15.0, "Start year": np.nan, "Latitude": 40.6, "Longitude": 15.8, "State/Province": "Basilicata"}]
    base = {"Country/Area": "Italy", "Phase Name": "--", "Status": "operating", "Installation Type": "Onshore",
            "Hub height (m)": 80.0, "Rotor diameter (m)": 90.0}
    raw = pd.DataFrame([{**base, **r} for r in rows])
    raw["GEM phase ID"] = [f"G{i:03d}" for i in range(len(raw))]
    raw["Project Name"] = [f"farm {i}" for i in range(len(raw))]
    return fs.standardize(raw, fs.WIND, source="GEM test", numeric=True)


def test_wind_fleet_without_terna_follows_eurostat_and_holds_2024(wind_official):
    out = wrs.apply(italy_farms(), wind_official, {"Italy": WIND_FALLBACK["Italy"]}, {"Italy": "IT"}, verbose=False)
    rep = wrs.get_reports(out)["Italy"]
    assert not rep.regional
    est = wrs.estimate_mask(out)
    assert est.sum() > 0 and (out.loc[est, wrs.REGION_COL] == "IT").all()
    es = eurostat(wind_official)
    total = {}
    for y in range(2000, 2026):
        on = wf.operating_on(out, f"{y}-12-31")
        total[y] = float(pd.to_numeric(out.loc[on, "Capacity (MW)"]).sum())
    for y in range(2000, 2025):
        assert total[y] == pytest.approx(es[y], abs=1e-6), y
    # the added capacity is held at its 2024 value (no farm starts in 2025 here, so the total too)
    assert total[2025] == pytest.approx(es[2024], abs=1e-6)


def test_distributed_pv_without_terna_uses_eurostat_and_holds_2024(pv_official):
    spec = PV_FALLBACK["Italy"]
    ye = pvd.official_year_ends(pv_official, "IT", spec["sources"])
    assert set(ye["Source"]) == {EUROSTAT}
    assert int(ye["Year"].min()) == 2008 and int(ye["Year"].max()) == 2024
    assert (ye["MW"] > 0).all()
    # a flat utility fleet of 1 000 MWac-eq: D(t) = O(t)/1.25 - 1 000 within the series, held after 2024
    u = np.full(prs.N_MONTHS, 1000.0)
    res = pvd.residual("Italy", ye, spec["rating"], u, 1000.0)
    dec24 = prs.month_index(pd.Period("2024-12", freq="M"))
    dec25 = prs.month_index(pd.Period("2025-12", freq="M"))
    o24 = float(ye.loc[ye["Year"] == 2024, "MW"].iloc[0])
    assert res.distributed[dec24] == pytest.approx(o24 / prs.DC_AC_RATIO - 1000.0)
    assert res.distributed[dec25] == pytest.approx(res.distributed[dec24])
    assert res.d25 == pytest.approx(res.distributed[dec24])
    assert not res.floored[dec24]
