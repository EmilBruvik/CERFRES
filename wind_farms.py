"""Wind farms: groups of fleet rows that share wakes (step 13).

The wake model (wind_model.py) needs the number of turbines of a whole farm, not of a register row:
MaStR, ENS, Vindbrukskollen and others have one row per turbine or per commissioning month. Rows are
grouped into farms once per fleet table (farm_groups), within one country and one bucket (onshore;
offshore, floating included):

1. Register farm identifiers (register_farm_ids), where a row has one: MaStR Lokation; the
   Géorisques park (Source ID); the Vindbrukskollen project area; NVE's plant number (else its
   plant name); Castilla y León and Navarra farms (Source ID); a REPD row (one scheme); GEM's
   location ID (shared by the phases of a GEM project). Rows with the same identifier are one farm,
   unless they lie apart: an identifier's rows are split where single linkage at ID_SPLIT_KM
   separates them (two GEM projects of the same name in different places).
2. Rows without an identifier (ENS, MaStR phases without a Lokation) are clustered among
   themselves by single linkage within LINK_KM (onshore 1.5 km, offshore 3 km; docs/fleet_sources.md,
   step 13, gives the distances in the registers that justify them), and each such cluster joins the
   nearest identified farm of the same country and bucket that one of its rows has within LINK_KM.
   Rows with different identifiers are never joined, directly or through unidentified rows.
3. Aggregate rows stand for many dispersed small farms, not one farm: synthetic retired farms
   (ID prefix SYNTH) and CERFRES estimate rows on grid points (Wind scaling location "grid:...").
   Each is its own farm; its turbine count is the capacity-weighted median farm size of the real
   farms of its country and bucket (aggregate_turbines), not its capacity / rated power.
   CERFRES estimate rows placed at a real farm join that farm (they are linked by distance or by
   the farm's identifier through "Wind scaling location") but add no turbines to it: they stand
   for capacity of the region, not of that farm.

Turbines per row (row_turbines): "Number of turbines" where > 0; else capacity / turbine rating
(REPD's "Turbine capacity (MW)"); else capacity / a rating given by the caller (step 13 addendum:
the typical rating of the row's build-year class, wind_turbines.RATING_COL; before, the rated power
of the row's reference turbine, which put 274 turbines in Zeewolde). A farm's turbine count in a month (farm_turbines) is the sum over its rows
that count in that fleet state (as built in the month, or the fixed 2025 fleet): a farm with an
extension of 2016 has fewer turbines in 2015.

The farm identifiers are internal: they come from register rows and must not appear in a
published per-farm table for sources that may not be redistributed (ENS).

numpy, pandas and scipy only.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

ONSHORE, OFFSHORE = "onshore", "offshore"
LINK_KM = {ONSHORE: 1.5, OFFSHORE: 3.0}
ID_SPLIT_KM = 10.0
EARTH_KM = 6371.0
FARM_COL = "Farm ID (CERFRES)"
AGGREGATE_PREFIXES = ("SYNTH",)
ESTIMATE_COL = "CERFRES estimate"
SCALING_LOCATION_COL = "Wind scaling location"


def bucket(installation_type) -> np.ndarray:
    s = pd.Series(np.asarray(installation_type, dtype=object)).astype(str).str.lower()
    return np.where(s.str.contains("offshore", regex=False), OFFSHORE, ONSHORE).astype(object)


def _col(df: pd.DataFrame, name: str) -> pd.Series:
    if name in df.columns:
        return df[name]
    return pd.Series(None, index=df.index, dtype=object)


def _text(s: pd.Series) -> pd.Series:
    t = s.astype(object).where(s.notna(), None)
    return t.map(lambda v: None if v is None or str(v).strip() in ("", "nan", "None") else str(v).strip())


def _num(df: pd.DataFrame, name: str) -> np.ndarray:
    if name not in df.columns:
        return np.full(len(df), np.nan)
    return pd.to_numeric(df[name], errors="coerce").to_numpy(dtype=float)


def _estimate_mask(df: pd.DataFrame) -> np.ndarray:
    if ESTIMATE_COL not in df.columns:
        return np.zeros(len(df), dtype=bool)
    e = df[ESTIMATE_COL]
    return e.where(e.notna(), False).astype(bool).to_numpy()


def aggregate_mask(df: pd.DataFrame) -> np.ndarray:
    """Rows that stand for many dispersed farms (point 3 of the module docstring)."""
    pid = df["GEM phase ID"].astype(str)
    out = pid.str.startswith(AGGREGATE_PREFIXES).to_numpy().copy()
    loc = _text(_col(df, SCALING_LOCATION_COL)).fillna("")
    out |= _estimate_mask(df) & loc.str.startswith("grid:").to_numpy()
    return out


def register_farm_ids(df: pd.DataFrame) -> np.ndarray:
    """The register farm identifier of each row (object array; None where it has none)."""
    pid = df["GEM phase ID"].astype(str)
    src_id = _text(_col(df, "Source ID"))
    out = pd.Series(None, index=df.index, dtype=object)

    def put(mask, values):
        mask = np.asarray(mask, dtype=bool) & values.notna().to_numpy()
        out[mask] = values[mask]

    put(pid.str.startswith("MASTR:"), "MASTR-LOK:" + _text(_col(df, "MaStR Lokation")))
    put(pid.str.startswith("GEORISQUES:"), "GEORISQUES-PARC:" + src_id)
    put(pid.str.startswith("VBK:"), "VBK-AREA:" + _text(_col(df, "VBK project area")))
    nve_no = pd.to_numeric(_col(df, "NVE anleggsnr"), errors="coerce")
    nve = ("NVE-PLANT:" + nve_no.map(lambda v: f"{v:.0f}" if np.isfinite(v) else None)).where(nve_no.notna(), None)
    nve = nve.where(nve.notna(), "NVE-NAME:" + _text(_col(df, "Project Name")))
    put(pid.str.startswith("NVE:"), nve)
    put(pid.str.startswith(("JCYL:", "NAV:")), "REGION:" + src_id)
    put(pid.str.startswith("REPD:"), "REPD:" + src_id)
    gem = pid.str.match(r"^G\d")
    put(gem, "GEM-LOC:" + _text(_col(df, "GEM location ID")))
    # CERFRES estimate rows at a real farm: that farm's identifier, through the GEM phase ID of the farm
    est = _estimate_mask(df)
    if est.any():
        loc = _text(_col(df, SCALING_LOCATION_COL))
        at_farm = est & loc.notna().to_numpy() & ~loc.fillna("").str.startswith("grid:").to_numpy()
        if at_farm.any():
            by_pid = pd.Series(out.to_numpy(), index=pid.to_numpy())
            by_pid = by_pid[~by_pid.index.duplicated()]
            ids = loc[at_farm].map(lambda g: by_pid.get(g))
            out[at_farm] = ids.to_numpy()
    arr = np.array(out.to_numpy(dtype=object), dtype=object)
    arr[pd.isna(arr) | aggregate_mask(df)] = None
    return arr


class _UnionFind:
    def __init__(self, n: int):
        self.p = np.arange(n)

    def find(self, i: int) -> int:
        p = self.p
        r = i
        while p[r] != r:
            r = p[r]
        while p[i] != r:
            p[i], i = r, p[i]
        return r

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra < rb:
                self.p[rb] = ra
            else:
                self.p[ra] = rb


def _xyz(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    la, lo = np.radians(lat), np.radians(lon)
    return EARTH_KM * np.column_stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)])


def _pairs_within(xyz: np.ndarray, km: float) -> np.ndarray:
    """Index pairs (i < j) whose chord distance is at most km (about the great-circle distance at
    these scales)."""
    from scipy.spatial import cKDTree
    if len(xyz) < 2:
        return np.zeros((0, 2), dtype=np.int64)
    return cKDTree(xyz).query_pairs(km, output_type="ndarray")


def farm_groups(df: pd.DataFrame, link_km: dict | None = None, id_split_km: float = ID_SPLIT_KM) -> pd.Series:
    """Farm label per row (the smallest GEM phase ID among the farm's rows; a string), indexed like
    df. See the module docstring."""
    link_km = LINK_KM if link_km is None else link_km
    n = len(df)
    pid = df["GEM phase ID"].astype(str).to_numpy()
    ids = register_farm_ids(df)
    agg = aggregate_mask(df)
    lat = _num(df, "Latitude")
    lon = _num(df, "Longitude")
    has_xy = np.isfinite(lat) & np.isfinite(lon)
    country = df["Country/Area"].astype(str).to_numpy()
    b = bucket(_col(df, "Installation Type"))
    uf = _UnionFind(n)
    xyz = _xyz(np.where(has_xy, lat, 0.0), np.where(has_xy, lon, 0.0))
    for (c, bb), rows in pd.Series(np.arange(n)).groupby([country, b]):
        rows = rows.to_numpy()
        # 1. one identifier: one farm, split where single linkage at id_split_km separates it
        rid = pd.Series(ids[rows])
        for _, members in rid.groupby(rid, sort=False).groups.items():
            m = rows[np.asarray(members)]
            m = m[has_xy[m]] if has_xy[m].any() else m
            if len(m) < 2:
                continue
            # all within id_split_km / 2 of the first row: every pair is within id_split_km
            if not has_xy[m].all() or np.linalg.norm(xyz[m] - xyz[m[0]], axis=1).max() <= id_split_km / 2:
                for j in m[1:]:
                    uf.union(m[0], j)
                continue
            for i, j in _pairs_within(xyz[m], id_split_km):
                uf.union(m[i], m[j])
        # 2. rows without an identifier, by distance to any row (aggregate rows stay alone)
        cand = rows[has_xy[rows] & ~agg[rows]]
        if len(cand) < 2:
            continue
        no_id = np.array([ids[i] is None for i in cand])
        if not no_id.any():
            continue
        pairs = _pairs_within(xyz[cand], float(link_km[bb]))
        # 2a. rows without an identifier among themselves
        both = no_id[pairs[:, 0]] & no_id[pairs[:, 1]]
        for i, j in pairs[both]:
            uf.union(cand[i], cand[j])
        # 2b. each such cluster joins the one identified farm nearest to it (if any is within
        # reach), so that unidentified rows never bridge two identified farms
        mixed = pairs[no_id[pairs[:, 0]] != no_id[pairs[:, 1]]]
        if len(mixed):
            free = np.where(no_id[mixed[:, 0]], mixed[:, 0], mixed[:, 1])
            fixed = np.where(no_id[mixed[:, 0]], mixed[:, 1], mixed[:, 0])
            dist = np.linalg.norm(xyz[cand[free]] - xyz[cand[fixed]], axis=1)
            best: dict = {}
            for f_, x_, d_ in zip(free, fixed, dist):
                r = uf.find(cand[f_])
                if r not in best or d_ < best[r][1]:
                    best[r] = (cand[x_], d_)
            for r, (x_, _) in best.items():
                uf.union(r, x_)
    roots = np.array([uf.find(i) for i in range(n)])
    label = pd.Series(pid).groupby(roots).transform("min").to_numpy()
    return pd.Series(label, index=df.index, name=FARM_COL)


def row_turbines(df: pd.DataFrame, reference_rated_mw: np.ndarray) -> np.ndarray:
    """Turbines of each row (float; module docstring). reference_rated_mw: the rated power (MW) of
    each row's reference turbine, used where the register gives neither count nor rating."""
    cap = _num(df, "Capacity (MW)")
    nt = _num(df, "Number of turbines")
    tmw = _num(df, "Turbine capacity (MW)")
    ref = np.asarray(reference_rated_mw, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where(np.isfinite(nt) & (nt > 0), nt,
                       np.where(np.isfinite(tmw) & (tmw > 0), cap / tmw, cap / ref))
    return np.where(np.isfinite(out) & (out > 0), out, 0.0)


def aggregate_turbines(df: pd.DataFrame, farm: pd.Series, turbines: np.ndarray, counted: np.ndarray) -> np.ndarray:
    """The turbine count of each aggregate row: the capacity-weighted median turbine count of the
    real farms of its country and bucket (rows counted in the fleet state), 1 where there is none."""
    agg = aggregate_mask(df)
    out = np.zeros(len(df))
    if not agg.any():
        return out
    real = ~agg & ~_estimate_mask(df) & np.asarray(counted, dtype=bool)
    cap = _num(df, "Capacity (MW)")
    key = pd.Series(df["Country/Area"].astype(str).to_numpy() + "|" + bucket(_col(df, "Installation Type")))
    farms = pd.DataFrame({"farm": farm.to_numpy(), "key": key, "n": np.where(real, turbines, 0.0),
                          "mw": np.where(real, cap, 0.0)})[real]
    per = farms.groupby(["key", "farm"]).agg(n=("n", "sum"), mw=("mw", "sum")).reset_index()
    med = {}
    for k, g in per.groupby("key"):
        g = g.sort_values("n")
        c = g["mw"].cumsum().to_numpy()
        med[k] = float(g["n"].to_numpy()[np.searchsorted(c, 0.5 * c[-1])]) if c[-1] > 0 else 1.0
    out[agg] = [med.get(k, 1.0) for k in key[agg]]
    return out


def farm_turbines(df: pd.DataFrame, farm: pd.Series, turbines: np.ndarray, counted: np.ndarray,
                  aggregate_n: np.ndarray | None = None) -> np.ndarray:
    """Turbines of each row's farm in one fleet state: the sum of row_turbines over the farm's rows
    that count (counted), CERFRES estimate rows excluded; aggregate rows get aggregate_n (default
    aggregate_turbines). Rows that do not count get their farm's count all the same (0 if none)."""
    counted = np.asarray(counted, dtype=bool)
    agg = aggregate_mask(df)
    adds = counted & ~agg & ~_estimate_mask(df)
    s = pd.Series(np.where(adds, turbines, 0.0)).groupby(farm.to_numpy()).transform("sum").to_numpy()
    if agg.any():
        an = aggregate_turbines(df, farm, turbines, counted) if aggregate_n is None else aggregate_n
        s = np.where(agg, an, s)
    return s
