"""Read the live preset bundle. This adapter has no dependency on a running GUI."""

import json
import re
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from math import isfinite
from typing import Any

from .firmware import ORCA_FIRMWARE_IDS


PLATE_TEMPERATURE_KEYS = {
    "supertack plate": "supertack_plate_temp",
    "cool plate": "cool_plate_temp",
    "engineering plate": "eng_plate_temp",
    "high temp plate": "hot_plate_temp",
    "textured pei plate": "textured_plate_temp",
    "textured cool plate": "textured_cool_plate_temp",
}


def at(value: Any, index: int) -> Any:
    """Return a scalar or select a vector element, inheriting a single shared entry."""
    if isinstance(value, (list, tuple)):
        return value[index] if 0 <= index < len(value) else value[0] if len(value) == 1 else None
    return value


def nullable_number_at(value: object, index: int) -> float | None:
    """Orca can serialize nullable material vectors as CSV with nil entries."""
    if isinstance(value, str):
        value = value.split(",")
    selected = at(value, index)
    if selected is None or isinstance(selected, str) and selected.strip().lower() in {"", "nil"}:
        return None
    try:
        return float(selected)
    except (TypeError, ValueError):
        return None


def orca_boolean(value: object) -> bool | None:
    """Orca bindings can expose a flag as a serialized config value."""
    if isinstance(value, str):
        value = value.strip().lower()
        if value in {"0", "false"}:
            return False
        if value in {"1", "true"}:
            return True
    elif isinstance(value, (bool, int)) and value in (0, 1):
        return bool(value)
    return None


def machine_gcode(value: str | None) -> str | None:
    """Undo Orca's C-style config escaping before displaying or rendering G-code."""
    if not isinstance(value, str) or "\n" in value or "\r" in value:
        return value
    escapes = {"n": "\n", "r": "\r", "\\": "\\", '"': '"'}
    return re.sub(r'\\([nr\\"])', lambda escaped: escapes[escaped[1]], value)


def points_from_config(value: object) -> list[list[float]]:
    """The bindings may return point tuples or the serialized XxY vector."""
    if isinstance(value, str):
        return [[float(coordinate) for coordinate in point.split("x")] for point in value.split(",")] if value.strip() else []
    if isinstance(value, (list, tuple)):
        if value and isinstance(value[0], str):
            return points_from_config(",".join(value))
        return [list(point) for point in value]
    return []


@dataclass(frozen=True)
class OrcaSnapshot:
    """Serializable copy of the settings the page displays and uses to calibrate.

    Each values entry holds the effective value and its Orca config key.
    Tool and filament indices are zero-based here, including when Orca used
    a one-based filament-to-tool mapping. No live native object is retained.
    """

    values: dict[str, tuple[Any, str]]
    printer_name: str
    process_name: str
    plate_name: str
    tool_diameters: tuple[float | None, ...]
    filament_names: tuple[str, ...]
    tool_index: int
    filament_index: int
    belt_printer: bool
    workspace_config: dict[str, Any] = field(default_factory=dict)
    """Raw Orca geometry used to validate G-code independently of form edits."""

    def revision(self) -> str:
        """Hash the effective settings, selections and labels for change detection.

        Sorting JSON keys makes equivalent snapshots compare the same even if
        the field insertion order changes.
        """
        normalized = json.dumps(asdict(self), sort_keys=True, ensure_ascii=True, separators=(",", ":"))
        return sha256(normalized.encode("ascii")).hexdigest()


def read_snapshot(bundle: Any, tool_index: int | None = None, filament_index: int = 0) -> OrcaSnapshot:
    """Read the active merged presets and project overrides through Orca's bundle.

    Read each config key at most once per snapshot. By default, use the
    first filament slot and its mapped tool, falling back to T0. Callers
    can pass explicit zero-based indices when needed. A material
    retraction override takes precedence over the tool value. Some settings skip
    zero when traversing alternatives. Preserve zero deretraction speed so it
    can inherit the final retract speed after manual edits. Omit unresolved
    fields so the form schema can supply defaults or prompt for an explicit value.
    """
    cached_config = {}

    def config(key):
        if key not in cached_config:
            cached_config[key] = bundle.full_config_value(key)
        return cached_config[key]

    printer = bundle.current_printer_preset()
    process = bundle.current_process_preset()
    tool_diameters = config("nozzle_diameter")
    tool_diameters = tuple(tool_diameters) if isinstance(tool_diameters, (list, tuple)) else (tool_diameters,)
    tool_diameters = tool_diameters or (None,)
    filament_names = tuple(bundle.current_filament_preset_names()) or ("",)
    if type(filament_index) is not int or not 0 <= filament_index < len(filament_names):
        filament_index = 0
    if type(tool_index) is not int or not 0 <= tool_index < len(tool_diameters):
        # Orca stores physical tool mappings one-based.
        mapped_tool = at(config("filament_map"), filament_index)
        tool_index = mapped_tool - 1 if isinstance(mapped_tool, int) and 1 <= mapped_tool <= len(tool_diameters) else 0
    result = {}

    def include(field, source, value):
        if value is not None:
            result[field] = (value, source)

    def first(field, sources, index=0, *, zero_means_inherit=False):
        for key in sources:
            value = at(config(key), index)
            if value is None or (zero_means_inherit and not value):
                continue
            include(field, key, value)
            return

    printer_name = printer.name
    flavor = str(config("gcode_flavor") or "").lower()
    printer_model = str(config("printer_model") or "")
    # Bambu can declare Marlin-compatible syntax, while machine startup and job
    # handling still require a dedicated adapter.
    if not f"{printer_name} {printer_model}".lower().startswith("bambu"):
        include("firmware", "gcode_flavor", ORCA_FIRMWARE_IDS.get(flavor))
    include("nozzle_diameter_mm", "nozzle_diameter", tool_diameters[tool_index])

    bed_points = points_from_config(config("printable_area"))
    exclusion = points_from_config(config("bed_exclude_area"))
    if bed_points:
        include("bed_polygon", "printable_area", bed_points)
        if len(exclusion) >= 3:
            include("bed_exclusions", "bed_exclude_area", [exclusion])
    height_candidates = (
        (nullable_number_at(config("printable_height"), 0), "printable_height"),
        (nullable_number_at(config("extruder_printable_height"), tool_index), "extruder_printable_height"),
    )
    height, source = min(((value, key) for value, key in height_candidates if value and isfinite(value) and value > 0),
                         default=(None, "printable_height"), key=lambda item: item[0])
    include("printable_height_mm", source, height)
    workspace_config = {key: config(key) for key in ("extruder_printable_area", "bed_exclude_volumes",
                        "bed_exclude_volume_mode", "extruder_bed_exclude_volumes", "extruder_offset", "master_extruder_id")}

    raw_plate = config("curr_bed_type")
    if raw_plate in (None, "", "Default Plate"):
        raw_plate = config("default_bed_type")
    plate_name = str(raw_plate or "")
    bed_temperature_key = PLATE_TEMPERATURE_KEYS.get(plate_name.lower())
    if bed_temperature_key:
        first("bed_temperature_c", (bed_temperature_key + "_initial_layer", bed_temperature_key), filament_index)

    first("z_offset_mm", ("z_offset",))
    first("travel_speed_mm_s", ("travel_speed",), tool_index)
    first("acceleration_mm_s2", ("initial_layer_acceleration", "default_acceleration"), tool_index,
          zero_means_inherit=True)
    for field, key in (("relative_extrusion", "use_relative_e_distances"),
                       ("firmware_retraction", "use_firmware_retraction")):
        include(field, key, orca_boolean(config(key)))
    first("filament_diameter_mm", ("filament_diameter",), filament_index)
    first("nozzle_temperature_c", ("nozzle_temperature_initial_layer", "nozzle_temperature"),
          filament_index, zero_means_inherit=True)
    first("chamber_temperature_c", ("chamber_temperature",), filament_index)
    for field, key in (
        ("retract_length_mm", "retraction_length"),
        ("retract_speed_mm_s", "retraction_speed"),
        ("deretract_speed_mm_s", "deretraction_speed"),
    ):
        material_key = "filament_" + key
        include(field, material_key, nullable_number_at(config(material_key), filament_index))
        if field not in result:
            first(field, (key,), tool_index)
    for field, key in (("start_gcode", "machine_start_gcode"), ("end_gcode", "machine_end_gcode")):
        include(field, key, machine_gcode(config(key)))
    return OrcaSnapshot(result, printer_name, process.name, plate_name, tool_diameters,
                        filament_names, tool_index, filament_index,
                        orca_boolean(config("belt_printer")) is True, workspace_config)
