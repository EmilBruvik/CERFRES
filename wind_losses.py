"""Losses on wind output other than wakes (step 17): one fixed value, applied after a run.

CERFRES models wake losses per farm inside the power curves (Jensen/Katic, wind_model.py). It
does not model the other losses between the rotor and the grid: unavailability of turbines,
balance of plant and grid, and electrical losses. They are taken as one fixed fraction of the
output, the same for every country, onshore and offshore, and every year:

    WIND_OTHER_LOSSES = 0.10   (output x 0.90)

Basis: PECD 4.2 assumes "other than wake losses" of 10 % on average for existing installations
(product user guide v1.2, Sect. 2.9.1.6 and the notes to Table 2.6) and cites a literature range
of 5 to 10 % (Mortensen, 2018, Sect. 7: the additional losses "are often about 5-10% of the WAsP
AEP in total"). PECD varies the value between 5 and 15 % by country "to better fit measured data";
CERFRES does not, so that it stays independent of observed generation. The value is not to be
tuned by any score (Emil's decision, step 17). Curtailment is not part of it: CERFRES gives output
without curtailment.

The value lives here, not in config.py, so the running production drivers and a resumed run (which
compare config-derived settings, provenance.settings) are not affected. scripts/apply_wind_losses.py
writes a new root with the wind variables multiplied by output_factor(); the files carry the
attributes below, and a file that has them is refused (never applied twice).

numpy and pandas only (importable without the model stack).
"""
from __future__ import annotations

from typing import Mapping

import numpy as np
import pandas as pd

WIND_OTHER_LOSSES = 0.10

ATTR = "wind_other_losses"                 # the fraction, as text ("0.1")
ATTR_FACTOR = "wind_other_losses_factor"   # the multiplier applied ("0.9")
ATTR_NOTE = "wind_other_losses_note"
ATTR_SOURCE = "wind_other_losses_source_root"
MANIFEST = "WIND_LOSSES.json"              # written at the top of a root made by apply_wind_losses.py

# Factor statuses whose value is observed / modelled energy (factor_history): they follow the model's
# change (factor / output_factor), so a corrected series (model x factor) is unchanged. The other
# statuses carry the placeholder 1.0 ("no correction") and are kept.
RATIO_STATUSES = ("observed", "historical_fallback")


class AlreadyApplied(ValueError):
    """The input already carries the wind loss."""


def output_factor(losses: float = WIND_OTHER_LOSSES) -> float:
    """The multiplier for wind output: 1 - losses."""
    losses = float(losses)
    if not (0.0 <= losses < 1.0):
        raise ValueError(f"wind losses must be in [0, 1): {losses}")
    return 1.0 - losses


def note(losses: float = WIND_OTHER_LOSSES) -> str:
    return (f"Wind output multiplied by {output_factor(losses):g} after the model run "
            f"(scripts/apply_wind_losses.py): a fixed {losses:.0%} for losses other than wakes "
            "(unavailability, electrical losses), the same for every country, onshore and offshore, and "
            "every year, PECD 4.2's average for existing installations (product user guide, Sect. "
            "2.9.1.6); not fitted to observed generation. Wake losses are in the power curves. Curtailment "
            "is not modelled.")


def loss_attrs(losses: float = WIND_OTHER_LOSSES, source_root: str | None = None) -> dict[str, str]:
    out = {ATTR: f"{float(losses):g}", ATTR_FACTOR: f"{output_factor(losses):g}", ATTR_NOTE: note(losses)}
    if source_root is not None:
        out[ATTR_SOURCE] = str(source_root)
    return out


def applied(attrs: Mapping) -> bool:
    """True when a file's attributes say the loss is in its wind values."""
    return ATTR in attrs or ATTR_FACTOR in attrs


def check_not_applied(attrs: Mapping, what: str) -> None:
    if applied(attrs):
        raise AlreadyApplied(f"{what} already carries the wind loss ({ATTR}={attrs.get(ATTR)!r}): refused, "
                             "the loss is never applied twice")


def file_wind_factor(attrs: Mapping, want_losses: bool = True, losses: float = WIND_OTHER_LOSSES) -> float:
    """The multiplier that brings a file's wind values to the wanted state: with the loss
    (want_losses) or without it, whatever the file holds."""
    has = applied(attrs)
    if has:
        f_file = float(attrs.get(ATTR_FACTOR, output_factor(float(attrs.get(ATTR, losses)))))
    if want_losses:
        return 1.0 if has else output_factor(losses)
    return 1.0 / f_file if has else 1.0


def is_wind_variable(name: str) -> bool:
    """The time-varying wind output variables of CERFRES files (wind_power_mw, wind_power_mw_2025,
    wind_power_mw_onshore, wind_power_mw_offshore)."""
    return name.startswith("wind_power_mw")


def scale(values: np.ndarray, factor: float) -> np.ndarray:
    """values x factor in the values' own float type (float32 stays float32)."""
    values = np.asarray(values)
    return values * values.dtype.type(factor) if np.issubdtype(values.dtype, np.floating) else values * factor


# step 18: the as-built wind of the country series split by installation type (added by
# scripts/apply_wind_losses.py to the loss root's country series)
SPLIT_VARIABLES = {"onshore": "wind_power_mw_onshore", "offshore": "wind_power_mw_offshore"}
SPLIT_NEGATIVE_TOLERANCE_MW = 1e-6   # onshore = total - offshore may round below 0 by this much


def split_wind_by_type(total: np.ndarray, farm_power: np.ndarray, farm_area, farm_type, areas) -> tuple:
    """The as-built wind of each area split into onshore and offshore (step 18).

    total: (time, area) the country series' wind_power_mw; farm_power: (time, farm) the per-farm
    series' wind_power_mw on the same time axis and in the same state (both with the loss or both
    without); farm_area, farm_type: the farm's area and installation_type ("onshore"/"offshore").
    offshore = sum of the area's offshore farms; onshore = total - offshore, so onshore + offshore =
    total exactly. Returns (onshore, offshore, mismatch): mismatch {area: max |sum of all the area's
    farms - total| in MW} where above 1e-3 x the area's maximum (a farm the series puts in another
    zone, e.g. SE2/SE3: the split stays exact on the series' total, the farm counts as onshore of
    the series' area). Raises ValueError if onshore falls below -SPLIT_NEGATIVE_TOLERANCE_MW (an
    offshore farm the series counts in another area)."""
    total = np.asarray(total, dtype=np.float64)
    farm_power = np.asarray(farm_power, dtype=np.float64)
    fa = np.asarray(farm_area).astype(str)
    ft = np.asarray(farm_type).astype(str)
    unknown = sorted(set(ft) - {"onshore", "offshore"})
    if unknown:
        raise ValueError(f"unknown installation_type values {unknown}")
    areas = [str(a) for a in areas]
    if total.shape != (farm_power.shape[0], len(areas)):
        raise ValueError(f"shapes differ: total {total.shape}, farms {farm_power.shape}, {len(areas)} areas")
    offshore = np.zeros_like(total)
    mismatch = {}
    for i, a in enumerate(areas):
        k = fa == a
        offshore[:, i] = farm_power[:, k & (ft == "offshore")].sum(axis=1)
        d = float(np.nanmax(np.abs(farm_power[:, k].sum(axis=1) - total[:, i]))) if len(total) else 0.0
        if d > 1e-3 * max(1.0, float(np.nanmax(np.abs(total[:, i])) if len(total) else 0.0)):
            mismatch[a] = d
    onshore = total - offshore
    low = np.nanmin(onshore, axis=0) if len(onshore) else np.zeros(len(areas))
    bad = [areas[i] for i in np.flatnonzero(low < -SPLIT_NEGATIVE_TOLERANCE_MW)]
    if bad:
        raise ValueError(f"onshore below 0 in {bad}: offshore farms outside the series' area")
    return onshore, offshore, mismatch


def scale_factor_table(frame: pd.DataFrame, losses: float = WIND_OTHER_LOSSES) -> tuple[pd.DataFrame, list[str]]:
    """A run's factor file (Area, PV_Factor, Wind_Factor, PV_Status, Wind_Status) for the model with
    the loss: Wind_Factor / output_factor where the status is a ratio of observed to modelled energy,
    unchanged elsewhere; PV unchanged. Also the warnings: rows of other statuses whose factor is not
    1.0 (kept)."""
    f = output_factor(losses)
    out = frame.copy()
    status = out["Wind_Status"].astype(str)
    ratio = status.isin(RATIO_STATUSES)
    out.loc[ratio, "Wind_Factor"] = out.loc[ratio, "Wind_Factor"].astype(float) / f
    odd = out[~ratio & (out["Wind_Factor"].astype(float) != 1.0)]
    warn = [f"{r.Area}: Wind_Status {r.Wind_Status} with factor {r.Wind_Factor} (kept)" for r in odd.itertuples()]
    return out, warn
