"""Read the effective settings and motion ceilings for the PA tower."""

from dataclasses import replace
from math import isfinite
from typing import Any

from ...common.profiles import OrcaSnapshot, PresetSource, nullable_number_at
from ...common.tower_profiles import read_tower_snapshot
from ..domain.calibration import (
    DEFAULT_FAST_SPEED_MM_S,
    DEFAULT_FLOW_END_MM3_S,
    DEFAULT_FLOW_START_MM3_S,
    DEFAULT_SLOW_SPEED_MM_S,
    tower_defaults,
)

FLOW_LIMIT_KEY = "filament_max_volumetric_speed"


def _bambu_flow_defaults(values: dict[str, tuple[Any, str]], limit: float | None) -> None:
    """Use only the selected filament's positive limit. Leave invalid inputs to the form."""
    nozzle = nullable_number_at(values.get("nozzle_diameter_mm", (None, ""))[0], 0)
    ratio = values.get("flow_percent", (100, ""))[0] / 100
    if nozzle is None or not 0.1 <= nozzle <= 2 or not 0.01 <= ratio <= 2:
        return
    defaults = tower_defaults(nozzle, ratio, limit)
    if defaults.slow_mm_s != DEFAULT_SLOW_SPEED_MM_S:
        values["slow_speed_mm_s"] = (defaults.slow_mm_s, FLOW_LIMIT_KEY)
    if defaults.fast_mm_s != DEFAULT_FAST_SPEED_MM_S:
        values["fast_speed_mm_s"] = (defaults.fast_mm_s, FLOW_LIMIT_KEY)
    if defaults.start_mm3_s != DEFAULT_FLOW_START_MM3_S:
        values["flow_start_mm3_s"] = (defaults.start_mm3_s, "nozzle_diameter")
    if defaults.end_mm3_s != DEFAULT_FLOW_END_MM3_S:
        values["flow_end_mm3_s"] = (defaults.end_mm3_s, FLOW_LIMIT_KEY)


def read_pa_snapshot(
    bundle: PresetSource,
    tool_index: int | None = None,
    filament_index: int | None = None,
) -> OrcaSnapshot:
    """Read process layer heights and normal-mode machine limits from Orca.

    Machine limit vectors use the normal profile first and the silent
    variant second. These are estimates of firmware limits, so missing or
    nonpositive limits are omitted. Pass tool_index or filament_index to read
    a specific selection. Bambu flow bounds use that nozzle and the
    selected filament's positive volumetric limit, if available.
    """
    snapshot = read_tower_snapshot(
        bundle,
        tool_index=tool_index,
        filament_index=filament_index,
    )
    values = dict(snapshot.values)
    if snapshot.bambu_model is not None:
        source = "printer_model" if snapshot.bambu_model else "printer_settings_id"
        values["firmware"] = ("bambu", source)
        limit = nullable_number_at(
            bundle.full_config_value(FLOW_LIMIT_KEY),
            snapshot.filament_index,
        )
        if limit is not None and isfinite(limit) and limit > 0:
            # Keep the actual material limit even when it does not lower the default.
            values[FLOW_LIMIT_KEY] = (limit, FLOW_LIMIT_KEY)
        else:
            limit = None
        _bambu_flow_defaults(values, limit)
    for key in (
        "initial_layer_print_height",
        "layer_height",
        "machine_max_speed_x",
        "machine_max_speed_y",
        "machine_max_acceleration_x",
        "machine_max_acceleration_y",
        "machine_max_acceleration_extruding",
    ):
        value = nullable_number_at(bundle.full_config_value(key) or None, 0)
        if value is not None and isfinite(value) and value > 0:
            values[key] = (value, key)
    return replace(snapshot, values=values)
