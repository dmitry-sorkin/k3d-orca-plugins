"""Resolve Orca's printable area, tool limits and collision-volume settings."""

import re
from math import inf, isfinite
from typing import Any

from .errors import CalibrationError
from .forms import polygon
from .geometry import Bed
from .profiles import OrcaSnapshot, points_from_config
from .workspace import CollisionVolume, Workspace


def _collision_volume(
    region: str,
    maximum_z_mm: float,
    offset: tuple[float, float],
) -> CollisionVolume | None:
    lower, upper = 0.0, inf
    coordinates = None
    for part in filter(None, (part.strip() for part in region.split(";"))):
        if "x" not in part and ".." in part:
            low, high = part.split("..")
            lower = float(low) if low.strip() else 0.0
            upper = float(high) if high.strip() else inf
            if not isfinite(lower) or (high.strip() and not isfinite(upper)) or lower >= upper:
                raise ValueError("Invalid collision height")
        else:
            coordinates = re.sub(r"^(points|polygon)=", "", part, flags=re.IGNORECASE)
    boundary = polygon(points_from_config(coordinates), minimum_area_mm2=0)
    lower, upper = max(lower, 0.0), min(upper, maximum_z_mm)
    if lower < upper:
        return CollisionVolume(
            tuple((x + offset[0], y + offset[1]) for x, y in boundary),
            lower,
            upper,
        )
    return None


def collision_volumes(
    spec: str,
    maximum_z_mm: float,
    offset: tuple[float, float],
) -> tuple[CollisionVolume, ...]:
    """Decode Orca's pipe/newline-delimited polygons with optional Z ranges.

    Missing range endpoints inherit the printer limits. Volumes entirely
    outside the usable height are excluded. Invalid definitions raise
    ValueError so a configured keep-out cannot silently be discarded.
    """
    regions = []
    for region in re.split(r"[|\n]", spec):
        if not region.strip():
            continue
        volume = _collision_volume(region, maximum_z_mm, offset)
        if volume:
            regions.append(volume)
    return tuple(regions)


def resolve_workspace(
    snapshot: OrcaSnapshot,
    bed: Bed,
    requested_height_mm: float = 0.0,
) -> Workspace:
    """Intersect editable layout bounds with Orca's selected printer/tool limits.

    A zero requested height means use the profile height. Additional form
    exclusions can narrow the layout; Orca's material keep-outs still apply.
    Toolhead volumes are kept separate because they apply to travel as well.
    """
    config = snapshot.workspace_config
    values = snapshot.values
    tool_index = snapshot.tool_index
    machine_height_mm = values.get("printable_height_mm", (inf, ""))[0]
    maximum_z_mm = (
        min(machine_height_mm, requested_height_mm)
        if requested_height_mm > 0
        else machine_height_mm
    )
    boundaries = list(bed.limiting_polygons_mm)
    exclusions = list(bed.excluded_polygons_mm)
    try:
        if "bed_polygon" in values:
            boundary = polygon(values["bed_polygon"][0])
            if boundary != bed.printable_polygon_mm:
                boundaries.append(boundary)
        if "bed_exclusions" in values:
            exclusions.extend(
                polygon(area, minimum_area_mm2=0, allow_compound=True)
                for area in values["bed_exclusions"][0]
            )
    except (IndexError, TypeError, ValueError, OverflowError) as error:
        raise CalibrationError("error.orca_geometry") from error
    return workspace_from_config(
        Bed(
            bed.printable_polygon_mm,
            tuple(dict.fromkeys(exclusions)),
            tuple(dict.fromkeys(boundaries)),
        ),
        maximum_z_mm,
        config,
        tool_index,
    )


def _tool_volumes(
    config: dict[str, Any],
    maximum_z_mm: float,
    tool_index: int,
) -> tuple[CollisionVolume, ...]:
    mode = config.get("bed_exclude_volume_mode") or "shared"
    spec = config.get("bed_exclude_volumes") or ""
    offset = (0.0, 0.0)
    if mode == "per_extruder":
        specs = config.get("extruder_bed_exclude_volumes") or ()
        if isinstance(specs, str):
            specs = (specs,)
        spec = specs[tool_index] if tool_index < len(specs) else ""
    elif spec and mode == "toolhead_offset":
        offsets = points_from_config(config.get("extruder_offset"))
        reference_index = max(0, int(config.get("master_extruder_id") or 1) - 1)
        if tool_index != reference_index:
            active_x, active_y = offsets[tool_index]
            reference_x, reference_y = offsets[min(reference_index, len(offsets) - 1)]
            offset = (active_x - reference_x, active_y - reference_y)
            if not all(isfinite(axis) for axis in offset):
                raise ValueError("Invalid tool offset")
    elif spec and mode != "shared":
        raise ValueError("Unknown collision volume mode")
    return collision_volumes(spec, maximum_z_mm, offset)


def workspace_from_config(
    bed: Bed,
    maximum_z_mm: float,
    config: dict[str, Any],
    tool_index: int,
) -> Workspace:
    """Add an Orca tool's printable polygon and collision volumes to a bed."""
    boundaries = list(bed.limiting_polygons_mm)
    try:
        tool_areas = config.get("extruder_printable_area")
        # Orca's points-group option serializes polygons with a # separator.
        if isinstance(tool_areas, str):
            tool_areas = tool_areas.split("#")
        if tool_areas and tool_index < len(tool_areas) and tool_areas[tool_index]:
            boundary = polygon(points_from_config(tool_areas[tool_index]))
            if boundary != bed.printable_polygon_mm:
                boundaries.append(boundary)

        volumes = _tool_volumes(config, maximum_z_mm, tool_index)
    except (IndexError, TypeError, ValueError, OverflowError) as error:
        raise CalibrationError("error.orca_geometry") from error
    return Workspace(
        Bed(bed.printable_polygon_mm, bed.excluded_polygons_mm, tuple(dict.fromkeys(boundaries))),
        maximum_z_mm,
        volumes,
    )
