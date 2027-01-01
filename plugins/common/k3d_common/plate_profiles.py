"""Apply Orca's per-plate filament map to the merged live profile."""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from .profiles import NamedPreset, PresetSource

PLATE_CONFIG = "Metadata/model_settings.config"


def read_plate_filament_map(path: Path, plate_index: int) -> tuple[int, ...] | None:
    """Read the one-based filament-to-tool override of one exported plate.

    Orca stores the effective assignment in model_settings.config next to the
    project's global filament_map. The global value is only the fallback for a
    plate without its own mapping. Return None when that fallback applies.
    """
    with ZipFile(path) as archive:
        config = archive.read(PLATE_CONFIG)
    root = ET.fromstring(config)  # noqa: S314 - Orca generated this local project copy
    for plate in root.findall("plate"):
        metadata = {entry.get("key"): entry.get("value") for entry in plate.findall("metadata")}
        if metadata.get("plater_id") != str(plate_index + 1):
            continue
        raw = metadata.get("filament_maps") or metadata.get("filament_map")
        if not raw:
            return None
        values = [part for part in re.split(r"[\s,]+", raw.strip()) if part]
        if not values or not all(part.isdigit() and int(part) > 0 for part in values):
            return None
        return tuple(int(part) for part in values)
    return None


@dataclass(frozen=True)
class PlateProfileSource:
    """Preset source whose filament map comes from the active plate."""

    bundle: PresetSource
    filament_map: tuple[int, ...]

    def full_config_value(self, key: str) -> Any:
        """Return the effective plate mapping and delegate every other key."""
        if key == "filament_map":
            return self.filament_map
        return self.bundle.full_config_value(key)

    def current_printer_preset(self) -> NamedPreset:
        return self.bundle.current_printer_preset()

    def current_process_preset(self) -> NamedPreset:
        return self.bundle.current_process_preset()

    def current_filament_preset_names(self) -> list[str]:
        return self.bundle.current_filament_preset_names()
