"""Read the active plate's filament map through Orca's live host API."""

from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

import orca

from .plate_profiles import PlateProfileSource, read_plate_filament_map
from .profiles import PresetSource, vector


@dataclass
class _PlateMapCache:
    identity: tuple[Any, ...] | None = None
    filament_map: tuple[int, ...] | None = None
    loaded: bool = False


_CACHE = _PlateMapCache()


def forget_current_plate_map() -> None:
    """Drop the cached map after a project, plate or slice lifecycle change."""
    _CACHE.identity = None
    _CACHE.filament_map = None
    _CACHE.loaded = False


def _active_plate() -> int:
    getter = getattr(orca.host.model(), "current_plate_index", None)
    if not callable(getter):
        return 0
    try:
        return max(0, int(getter()))
    except (TypeError, ValueError):
        return 0


def _project_path(plater: Any) -> str:
    getter = getattr(plater, "project_path", None)
    if not callable(getter):
        return ""
    try:
        value = getter()
    except Exception:  # noqa: BLE001 - a passive cache key must not break the page
        return ""
    return value if isinstance(value, str) else ""


def _project_identity(
    bundle: PresetSource,
    plater: Any,
    plate_index: int,
) -> tuple[Any, ...]:
    """Identify the project, plate and profile that own the exported mapping."""
    model = orca.host.model()
    id_getter = getattr(model, "id", None)
    try:
        model_id = id_getter() if callable(id_getter) else None
    except Exception:  # noqa: BLE001 - see _project_path
        model_id = None
    try:
        storage = orca.host.plugin.storage()
    except Exception:  # noqa: BLE001 - see _project_path
        storage = ""
    try:
        names = tuple(bundle.current_filament_preset_names())
        printer = bundle.current_printer_preset().name
    except Exception:  # noqa: BLE001 - see _project_path
        names = ()
        printer = ""
    return (
        id(bundle),
        id(plater),
        storage,
        _project_path(plater),
        model_id,
        plate_index,
        names,
        printer,
    )


def _uses_multiple_tools(bundle: PresetSource) -> bool:
    """Keep the ordinary single-tool path free of project export work."""
    config = bundle.full_config_value
    nozzle_diameters = vector(config("nozzle_diameter"))
    heights = vector(config("extruder_printable_height"))
    mapped = [
        int(text)
        for value in vector(config("filament_map"))
        if (text := str(value).strip()).isdigit() and int(text) > 0
    ]
    return max(1, len(nozzle_diameters), len(heights), max(mapped, default=0)) > 1


def _file_plate_map(
    path: Path,
    plate_index: int,
) -> tuple[bool, tuple[int, ...] | None]:
    """Return whether a project file could be read and its plate override."""
    if not path.is_file() or path.suffix.lower() != ".3mf":
        return False, None
    try:
        return True, read_plate_filament_map(path, plate_index)
    except (KeyError, OSError, ParseError, TypeError, ValueError, BadZipFile):
        return False, None


def _export_plate_map(
    plater: Any,
    plate_index: int,
) -> tuple[bool, tuple[int, ...] | None]:
    exporter = getattr(plater, "export_3mf_copy", None)
    if not callable(exporter):
        return False, None
    directory = Path(orca.host.plugin.storage())
    path = directory / f".k3d-plate-map-{uuid4().hex}.3mf"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        exporter(str(path))
    except Exception:  # noqa: BLE001 - older hosts or a busy project keep the global fallback
        return False, None
    try:
        return _file_plate_map(path, plate_index)
    finally:
        with suppress(OSError):
            path.unlink(missing_ok=True)


def _read_plate_map(
    plater: Any,
    plate_index: int,
) -> tuple[bool, tuple[int, ...] | None]:
    """Prefer the live project: auto grouping can change a clean project's plate."""
    return _export_plate_map(plater, plate_index)


def current_profiles(*, refresh: bool = False) -> PresetSource:
    """Return the live presets with the active plate's filament map applied.

    Orca's ``full_config_value()`` exposes the project-wide fallback only.
    H2D stores the actual filament-to-extruder assignment on each plate, so
    read that override from a project copy exported by Orca.
    A host without either API, or a failed export, keeps the global map.
    """
    bundle = orca.host.preset_bundle()
    if not _uses_multiple_tools(bundle):
        return bundle
    plater = orca.host.plater()
    plate_index = _active_plate()
    identity = _project_identity(bundle, plater, plate_index)
    if refresh or not _CACHE.loaded or _CACHE.identity != identity:
        read, filament_map = _read_plate_map(plater, plate_index)
        if not read and _CACHE.loaded and _CACHE.identity == identity:
            # Keep the last known map if a later refresh cannot read the copy.
            return (
                PlateProfileSource(bundle, _CACHE.filament_map) if _CACHE.filament_map else bundle
            )
        _CACHE.identity = identity
        _CACHE.filament_map = filament_map if read else None
        _CACHE.loaded = True
    if _CACHE.filament_map:
        return PlateProfileSource(bundle, _CACHE.filament_map)
    return bundle
