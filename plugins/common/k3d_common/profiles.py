"""Read the live preset bundle. This adapter has no dependency on a running GUI."""

import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from functools import cache
from hashlib import sha256
from math import isfinite
from typing import Any, Protocol

from .errors import CalibrationError
from .firmware import ORCA_FIRMWARE_IDS
from .forms import points_from_config as points_from_config
from .forms import polygon

PLATE_TEMPERATURE_KEYS = {
    "supertack plate": "supertack_plate_temp",
    "cool plate": "cool_plate_temp",
    "engineering plate": "eng_plate_temp",
    "high temp plate": "hot_plate_temp",
    "textured pei plate": "textured_plate_temp",
    "textured cool plate": "textured_cool_plate_temp",
}


class NamedPreset(Protocol):
    @property
    def name(self) -> str: ...


class PresetSource(Protocol):
    """Subset of the live Orca bundle consumed by the profile readers."""

    def full_config_value(self, key: str) -> Any: ...
    def current_printer_preset(self) -> NamedPreset: ...
    def current_process_preset(self) -> NamedPreset: ...
    def current_filament_preset_names(self) -> list[str]: ...


def vector(value: Any) -> tuple[Any, ...]:
    """Return a profile value as a tuple of per-extruder entries.

    Orca returns vectors as lists, but some keys reach the plugin as CSV text
    with `,` or `;` between the entries. Splitting it here keeps the extruder
    count and the per-tool reads correct either way.
    """
    if isinstance(value, (list, tuple)):
        return tuple(value)
    if isinstance(value, str) and (";" in value or "," in value):
        return tuple(part.strip() for part in re.split(r"[;,]", value))
    return (value,)


def at(value: Any, index: int) -> Any:
    """Return a scalar or select a vector element, inheriting a single shared entry."""
    entries = vector(value)
    if len(entries) > 1:
        return entries[index] if 0 <= index < len(entries) else None
    return entries[0] if entries else None


def nullable_number_at(value: Any, index: int) -> float | None:
    """Orca can serialize nullable material vectors as CSV with nil entries."""
    if isinstance(value, str):
        value = value.split(",")
    selected = at(value, index)
    if selected is None or (isinstance(selected, str) and selected.strip().lower() in {"", "nil"}):
        return None
    try:
        return float(selected)
    except (TypeError, ValueError):
        return None


def orca_boolean(value: Any) -> bool | None:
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

    tool_count: int = 1
    """Number of extruders the profile declares, at least one."""

    bambu_model: str | None = None
    """Compatible Bambu model, empty for preset-name detection, None for other firmware."""

    filament_tools: tuple[int, ...] = ()
    """Zero-based physical tool assigned to each filament slot."""

    def revision(self) -> str:
        """Hash the effective settings, selections and labels for change detection.

        Sorting JSON keys makes equivalent snapshots compare the same even if
        the field insertion order changes.
        """
        normalized = json.dumps(
            asdict(self),
            sort_keys=True,
            ensure_ascii=True,
            separators=(",", ":"),
        )
        return sha256(normalized.encode("ascii")).hexdigest()


def _tool_diameters(config: Callable[[str], Any], filament_map: tuple[Any, ...]) -> tuple[Any, ...]:
    tool_diameters = vector(config("nozzle_diameter")) or (None,)
    # The nozzle vector is the usual source of the extruder count, but a
    # single-nozzle profile still lists its extruders in other vectors, and
    # filament_map is one-based. Take the widest source so a multi-extruder
    # printer offers every tool on the page.
    extruder_heights = vector(config("extruder_printable_height"))
    mapped_tools = [
        int(value)
        for value in filament_map
        if str(value).strip().isdigit() and int(str(value).strip()) > 0
    ]
    tool_count = max(1, len(tool_diameters), len(extruder_heights), max(mapped_tools, default=0))
    if len(tool_diameters) < tool_count:
        tool_diameters = tool_diameters + (None,) * (tool_count - len(tool_diameters))
    return tool_diameters


def filament_count(bundle: PresetSource) -> int:
    """Return how many filament slots the live Orca project currently declares."""
    return len(tuple(bundle.current_filament_preset_names())) or 1


def _material_slot(
    filament_index: int | None,
    requested_tool: int | None,
    filament_names: tuple[str, ...],
    filament_map: tuple[Any, ...],
) -> int:
    if type(filament_index) is not int or not 0 <= filament_index < len(filament_names):
        # The filament slot follows the chosen tool: on a multi-extruder printer
        # each tool can carry a different material preset, and temperatures,
        # filament diameter and retraction must come from that tool's slot.
        filament_index = 0
        if requested_tool is not None:
            slot = next(
                (
                    slot
                    for slot, mapped in enumerate(filament_map[: len(filament_names)])
                    if str(mapped).strip() == str(requested_tool + 1)
                ),
                None,
            )
            if slot is None and len(filament_names) > requested_tool:
                # Without a usable filament_map the materials are listed in
                # tool order, one slot per extruder.
                slot = requested_tool
            filament_index = slot if slot is not None else 0
    return filament_index


def _requested_filament(
    filament_index: int | None,
    filament_names: tuple[str, ...],
) -> int | None:
    if filament_index is not None and (
        type(filament_index) is not int or not 0 <= filament_index < len(filament_names)
    ):
        raise CalibrationError("error.filament")
    return filament_index


def _workspace(
    config: Callable[[str], Any],
    include: Callable[[str, str, Any], None],
    tool_index: int,
) -> dict[str, Any]:
    bed_points = points_from_config(config("printable_area"))
    exclusion = points_from_config(config("bed_exclude_area"))
    if bed_points:
        include("bed_polygon", "printable_area", bed_points)
        if len(exclusion) >= 3:
            try:
                polygon(exclusion, minimum_area_mm2=0, allow_compound=True)
            except (TypeError, ValueError, OverflowError):
                # Orca also ignores an invalid legacy keep-out on profile load.
                pass
            else:
                include("bed_exclusions", "bed_exclude_area", [exclusion])
    height_candidates = (
        (nullable_number_at(config("printable_height"), 0), "printable_height"),
        (
            nullable_number_at(config("extruder_printable_height"), tool_index),
            "extruder_printable_height",
        ),
    )
    height, source = min(
        (
            (value, key)
            for value, key in height_candidates
            if value and isfinite(value) and value > 0
        ),
        default=(None, "printable_height"),
        key=lambda item: item[0],
    )
    include("printable_height_mm", source, height)
    return {
        key: config(key)
        for key in (
            "extruder_printable_area",
            "bed_exclude_volumes",
            "bed_exclude_volume_mode",
            "extruder_bed_exclude_volumes",
            "extruder_offset",
            "master_extruder_id",
        )
    }


def _retraction(
    config: Callable[[str], Any],
    include: Callable[[str, str, Any], None],
    tool_index: int,
    filament_index: int,
    implicit_slot: bool,
) -> None:
    for field_name, key in (
        ("retract_length_mm", "retraction_length"),
        ("retract_speed_mm_s", "retraction_speed"),
        ("deretract_speed_mm_s", "deretraction_speed"),
    ):
        material_key = "filament_" + key
        material_value = nullable_number_at(config(material_key), filament_index)
        # A material retraction length of zero means "use the printer value",
        # so it must not shadow the per-tool number read below.
        if field_name == "retract_length_mm" and implicit_slot and not material_value:
            material_value = None
        if material_value is None:
            include(field_name, key, at(config(key), tool_index))
        else:
            include(field_name, material_key, material_value)


def _requested_tool(tool_index: int | None, tool_count: int) -> int | None:
    if tool_index is not None and (type(tool_index) is not int or not 0 <= tool_index < tool_count):
        raise CalibrationError("error.tool")
    return tool_index


def _physical_tool(
    requested_tool: int | None,
    filament_map: tuple[Any, ...],
    filament_index: int,
    tool_count: int,
) -> int:
    if requested_tool is not None:
        return requested_tool
    return _mapped_tool(filament_map, filament_index, tool_count)


def _mapped_tool(
    filament_map: tuple[Any, ...],
    filament_index: int,
    tool_count: int,
) -> int:
    # Orca stores physical tool mappings one-based.
    mapped_tool = at(filament_map, filament_index)
    mapped_tool = int(mapped_tool) if str(mapped_tool).strip().isdigit() else 0
    return mapped_tool - 1 if 1 <= mapped_tool <= tool_count else 0


def _plate_name(config: Callable[[str], Any]) -> str:
    raw_plate = config("curr_bed_type")
    if raw_plate in (None, "", "Default Plate"):
        raw_plate = config("default_bed_type")
    return str(raw_plate or "")


def is_bambu_profile(model: str, printer_name: str) -> bool:
    """Renamed presets keep their model. Use the preset name only if the model is absent."""
    return bool(re.match(r"bambu(?:lab)?\b", model.strip() or printer_name.strip(), re.IGNORECASE))


def _read_firmware(
    config: Callable[[str], Any],
    printer_name: str,
    include: Callable[[str, str, Any], None],
) -> str | None:
    """Expose common dialects directly and reserve Bambu for dedicated adapters."""
    flavor = str(config("gcode_flavor") or "").strip().lower()
    firmware = ORCA_FIRMWARE_IDS.get(flavor)
    model = str(config("printer_model") or "").strip()
    if is_bambu_profile(model, printer_name):
        return model if firmware == "marlin" else None
    include("firmware", "gcode_flavor", firmware)
    return None


def read_snapshot(
    bundle: PresetSource,
    tool_index: int | None = None,
    filament_index: int | None = None,
) -> OrcaSnapshot:
    """Read the active merged presets and project overrides through Orca's bundle.

    Read each config key at most once per snapshot. By default, use the
    first filament slot and its mapped tool, falling back to T0. Callers
    can pass explicit zero-based indices when needed. A material
    retraction override takes precedence over the tool value. Some settings skip
    zero when traversing alternatives. Preserve zero deretraction speed so it
    can inherit the final retract speed after manual edits. Omit unresolved
    fields so the form schema can supply defaults or prompt for an explicit value.
    """
    config = cache(bundle.full_config_value)

    printer = bundle.current_printer_preset()
    process = bundle.current_process_preset()
    filament_map = vector(config("filament_map"))
    tool_diameters = _tool_diameters(config, filament_map)
    tool_count = len(tool_diameters)
    filament_names = tuple(bundle.current_filament_preset_names()) or ("",)
    requested_filament = _requested_filament(filament_index, filament_names)
    slot_given = type(requested_filament) is int
    requested_tool = _requested_tool(tool_index, tool_count)
    filament_index = _material_slot(
        requested_filament,
        requested_tool,
        filament_names,
        filament_map,
    )
    filament_tools = tuple(
        _mapped_tool(filament_map, index, tool_count) for index in range(len(filament_names))
    )
    tool_index = _physical_tool(requested_tool, filament_map, filament_index, tool_count)
    result = {}

    def include(field: str, source: str, value: Any) -> None:
        if value is not None:
            result[field] = (value, source)

    def first(
        field: str,
        sources: tuple[str, ...],
        index: int = 0,
        *,
        zero_means_inherit: bool = False,
    ) -> None:
        for key in sources:
            value = at(config(key), index)
            if value is None or (zero_means_inherit and not value):
                continue
            include(field, key, value)
            return

    printer_name = printer.name
    bambu_model = _read_firmware(config, printer_name, include)
    include("nozzle_diameter_mm", "nozzle_diameter", tool_diameters[tool_index])

    workspace_config = _workspace(config, include, tool_index)

    plate_name = _plate_name(config)
    bed_temperature_key = PLATE_TEMPERATURE_KEYS.get(plate_name.lower())
    if bed_temperature_key:
        first(
            "bed_temperature_c",
            (bed_temperature_key + "_initial_layer", bed_temperature_key),
            filament_index,
        )

    first("z_offset_mm", ("z_offset",))
    first("travel_speed_mm_s", ("travel_speed",), tool_index)
    first(
        "acceleration_mm_s2",
        ("initial_layer_acceleration", "default_acceleration"),
        tool_index,
        zero_means_inherit=True,
    )
    for field_name, key in (
        ("relative_extrusion", "use_relative_e_distances"),
        ("firmware_retraction", "use_firmware_retraction"),
    ):
        include(field_name, key, orca_boolean(config(key)))
    first("filament_diameter_mm", ("filament_diameter",), filament_index)
    first(
        "nozzle_temperature_c",
        ("nozzle_temperature_initial_layer", "nozzle_temperature"),
        filament_index,
        zero_means_inherit=True,
    )
    first("chamber_temperature_c", ("chamber_temperature",), filament_index)
    _retraction(
        config,
        include,
        tool_index,
        filament_index,
        requested_tool is not None and not slot_given,
    )
    for field_name, key in (
        ("start_gcode", "machine_start_gcode"),
        ("end_gcode", "machine_end_gcode"),
    ):
        include(field_name, key, machine_gcode(config(key)))
    return OrcaSnapshot(
        result,
        printer_name,
        process.name,
        plate_name,
        tool_diameters,
        filament_names,
        tool_index,
        filament_index,
        orca_boolean(config("belt_printer")) is True,
        workspace_config,
        tool_count,
        bambu_model,
        filament_tools=filament_tools,
    )
