"""Add retraction sweep defaults to Orca's effective printer and material settings."""

from dataclasses import replace
from typing import Any

from ...common.profiles import OrcaSnapshot, PresetSource, at, nullable_number_at, orca_boolean
from ...common.tower_profiles import read_tower_snapshot


def _profile_number(
    bundle: PresetSource,
    key: str,
    index: int,
    percent_base: float | None = None,
) -> float | None:
    raw = at(bundle.full_config_value(key), index)
    if isinstance(raw, str) and raw.strip().endswith("%"):
        percent = nullable_number_at(raw.strip()[:-1], 0)
        return percent_base * percent / 100 if percent_base and percent is not None else None
    return nullable_number_at(raw, 0)


def _include_process_layer_heights(bundle: PresetSource, values: dict[str, Any]) -> None:
    """Keep Orca's process layer heights for placeholder height rounding."""
    for key in ("initial_layer_print_height", "layer_height"):
        value = nullable_number_at(bundle.full_config_value(key) or None, 0)
        if value is not None and value > 0:
            values[key] = (value, key)


def read_retraction_snapshot(
    bundle: PresetSource,
    tool_index: int | None = None,
    filament_index: int | None = None,
) -> OrcaSnapshot:
    """Resolve line widths, speeds and material settings from the selected profiles.

    Orca expresses line-width percentages against the active nozzle. A
    zero line width inherits the general width, then the nozzle diameter.
    Use the effective retract length as the bottom endpoint and the effective
    retract speed as both endpoints. PA stays at its machine start value
    when the filament does not enable it. Pass tool_index or filament_index
    to read a specific selection.
    """
    snapshot = read_tower_snapshot(
        bundle,
        tool_index=tool_index,
        filament_index=filament_index,
    )
    values = dict(snapshot.values)
    tool_index = snapshot.tool_index
    filament_index = snapshot.filament_index
    nozzle_width_mm = nullable_number_at(snapshot.tool_diameters, tool_index)

    def positive_field(
        field: str,
        keys: tuple[str, ...],
        *,
        percent_base: float | None = None,
    ) -> bool:
        for key in keys:
            value = _profile_number(bundle, key, tool_index, percent_base=percent_base)
            if value is not None and value > 0:
                values[field] = (value, key)
                return True
        return False

    for width_field, width_key in (
        ("outer_wall_line_width_mm", "outer_wall_line_width"),
        ("first_layer_line_width_mm", "initial_layer_line_width"),
    ):
        if (
            not positive_field(width_field, (width_key, "line_width"), percent_base=nozzle_width_mm)
            and nozzle_width_mm
        ):
            values[width_field] = (nozzle_width_mm, "nozzle_diameter")
    positive_field("layer_height_mm", ("layer_height",))
    positive_field("print_speed_mm_s", ("outer_wall_speed", "inner_wall_speed"))
    positive_field("first_layer_speed_mm_s", ("initial_layer_speed",))
    _include_process_layer_heights(bundle, values)

    if "retract_length_mm" in values:
        values["retract_length_bottom_mm"] = values["retract_length_mm"]
    if "retract_speed_mm_s" in values:
        values["retract_speed_bottom_mm_s"] = values["retract_speed_top_mm_s"] = values[
            "retract_speed_mm_s"
        ]

    pa_enabled = orca_boolean(
        at(bundle.full_config_value("enable_pressure_advance"), filament_index),
    )
    if pa_enabled is not None:
        values["apply_pressure_advance"] = (pa_enabled, "enable_pressure_advance")
    pa_value = _profile_number(bundle, "pressure_advance", index=filament_index)
    if pa_value is not None:
        values["pressure_advance"] = (pa_value, "pressure_advance")
    return replace(snapshot, values=values)
