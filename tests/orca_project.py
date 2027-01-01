"""Build minimal Orca project copies for profile-reader tests."""

from pathlib import Path
from zipfile import ZipFile


def write_plate_maps(path: Path, plates: dict[int, str | None]) -> Path:
    """Write model_settings.config with one placeholder per plate."""
    entries = []
    for plate, mapping in plates.items():
        metadata = f'<metadata key="plater_id" value="{plate + 1}"/>'
        if mapping is not None:
            metadata += (
                '<metadata key="filament_map_mode" value="Auto For Flush"/>'
                f'<metadata key="filament_maps" value="{mapping}"/>'
            )
        entries.append(f"<plate>{metadata}</plate>")
    with ZipFile(path, "w") as archive:
        archive.writestr(
            "Metadata/model_settings.config",
            f"<config>{''.join(entries)}</config>",
        )
    return path
