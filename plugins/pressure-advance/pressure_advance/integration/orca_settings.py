"""Read the effective settings and motion ceilings for the PA tower."""

from dataclasses import replace
from math import isfinite
from typing import Any

from ...common.profiles import OrcaSnapshot, nullable_number_at
from ...common.tower_profiles import read_tower_snapshot


def read_pa_snapshot(bundle: Any, tool_index: int | None = None) -> OrcaSnapshot:
    """Read the normal-mode machine limits reported by Orca.

    Machine limit vectors use the normal profile first and the silent
    variant second. These are estimates of firmware limits, so missing or
    nonpositive limits are omitted. Pass tool_index to read the vectors of a
    tool chosen on the page.
    """
    snapshot = read_tower_snapshot(bundle, tool_index=tool_index)
    values = dict(snapshot.values)
    for key in ("machine_max_speed_x", "machine_max_speed_y",
                "machine_max_acceleration_x", "machine_max_acceleration_y", "machine_max_acceleration_extruding"):
        limit = nullable_number_at(bundle.full_config_value(key), 0)
        if limit is not None and isfinite(limit) and limit > 0:
            values[key] = (limit, key)
    return replace(snapshot, values=values)
