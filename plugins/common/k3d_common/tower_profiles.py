"""Resolve physical defaults shared by the K3D tower tests."""

from dataclasses import replace
from typing import Any

from .profiles import OrcaSnapshot, PresetSource, at, nullable_number_at, read_snapshot


def read_tower_snapshot(
    bundle: PresetSource,
    tool_index: int | None = None,
    filament_index: int | None = None,
) -> OrcaSnapshot:
    """Add shared tower profile defaults to the shared merged configuration.

    Cool the tower with the selected filament's maximum fan setting and
    convert its extrusion ratio to M221 percent. Prefer outer-wall
    acceleration, resolving percentages against the normal acceleration.
    Pass tool_index or filament_index to read a specific selection.
    """
    snapshot = read_snapshot(bundle, tool_index=tool_index, filament_index=filament_index)
    values = dict(snapshot.values)

    def config(key: str) -> Any:
        return bundle.full_config_value(key)

    def include(field: str, key: str, value: Any) -> None:
        if value is not None:
            values[field] = (value, key)

    fan = nullable_number_at(config("fan_max_speed"), snapshot.filament_index)
    if fan is not None:
        include("fan_percent", "fan_max_speed", round(fan))
    ratio = nullable_number_at(config("filament_flow_ratio"), snapshot.filament_index)
    if ratio is not None and ratio > 0:
        include("flow_percent", "filament_flow_ratio", round(ratio * 100, 4))

    # The tower walls need the process's normal acceleration, not the first
    # layer acceleration used by the Max Flowrate lanes.
    values.pop("acceleration_mm_s2", None)
    normal_acceleration = nullable_number_at(config("default_acceleration"), snapshot.tool_index)
    outer_value = at(config("outer_wall_acceleration"), snapshot.tool_index)
    outer_acceleration = nullable_number_at(outer_value, 0)
    if isinstance(outer_value, str) and outer_value.endswith("%") and normal_acceleration:
        percent = nullable_number_at(outer_value.removesuffix("%"), 0)
        if percent is not None:
            outer_acceleration = normal_acceleration * percent / 100
    if outer_acceleration and outer_acceleration > 0:
        include("acceleration_mm_s2", "outer_wall_acceleration", outer_acceleration)
    elif normal_acceleration and normal_acceleration > 0:
        include("acceleration_mm_s2", "default_acceleration", normal_acceleration)
    return replace(snapshot, values=values)
