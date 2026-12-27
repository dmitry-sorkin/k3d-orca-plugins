"""Read back one Bambu PA export without importing Orca, moving a printer or modifying files."""

import argparse
import csv
import json
import re
from pathlib import Path
from zipfile import BadZipFile, ZipFile


def read_plate(path: Path) -> str:
    """Accept plain G-code or one sliced plate inside an Orca or Bambu 3MF."""
    if path.suffix.lower() != ".3mf":
        return path.read_text(encoding="utf-8")
    with ZipFile(path) as archive:
        plates = [p for p in archive.namelist() if re.fullmatch(r"Metadata/plate_\d+\.gcode", p)]
        if len(plates) != 1:
            raise ValueError("Export one sliced plate. The preparation model contains no G-code.")
        return archive.read(plates[0]).decode("utf-8").replace("\r\n", "\n")


def _field(pattern: str, text: str) -> str:
    match = re.search(pattern, text, re.MULTILINE)
    if not match:
        raise ValueError(f"Missing G-code field matching {pattern}")
    return match[1]


def _check_tool(header: str, setup: str) -> str:
    """Compare the logical T command and physical tool against the actual slice header."""
    target = json.loads(_field(r"^; K3D slice target: (.+)$", setup))
    slot, tool = int(target["filament_slot"]), int(target["tool"])
    key = re.escape(target["printer_key"])
    printer = _field(rf"^; {key} = (.+)$", header)
    names = _field(r"^; filament_settings_id = (.+)$", header)
    materials = next(csv.reader([names], delimiter=";", escapechar="\\"))
    if printer != target["printer"] or materials[slot - 1] != target["filament_name"]:
        raise ValueError("The printer or material differs from the PA plan.")
    used = int(_field(r"^; filament: (\d+)$", header))
    mapping = _field(r"^; filament_map = (.+)$", header).split(",")
    if slot != used or slot < 1 or int(mapping[slot - 1]) != tool:
        raise ValueError("The sliced filament or tool differs from the PA plan.")
    nozzles = _field(r"^; nozzle_diameter = (.+)$", header).split(",")
    if tool < 1 or float(nozzles[tool - 1]) != target["nozzle_mm"]:
        raise ValueError("Nozzle diameter differs from the PA plan.")
    selectors = re.findall(r"^T(\d+)\b", setup, re.MULTILINE)
    if selectors != ([str(slot - 1)] if len(nozzles) > 1 else []):
        raise ValueError("Unexpected calibration tool selection.")
    return f"{target['printer']} · T{tool - 1} · filament {slot}"


def _flow_notice(header: str, setup: str) -> str:
    """Report a manual override separately from the structural checks, including old exports."""
    target = json.loads(_field(r"^; K3D slice target: (.+)$", setup))
    line = re.search(r"^; filament_max_volumetric_speed = (.+)$", header, re.MULTILINE)
    limits = line[1].split(",") if line else []
    raw = limits[0 if len(limits) == 1 else int(target["filament_slot"]) - 1] if limits else ""
    limit = float(raw) if raw.strip().lower() not in ("", "nil") else 0
    if (
        "flow_limit_mm3_s" in target
        and (limit if limit > 0 else None) != target["flow_limit_mm3_s"]
    ):
        raise ValueError("Filament flow limit differs from the PA plan.")
    flows = re.findall(r"^; \w+ face: .*?fast flow ([\d.]+) mm\^3/s$", setup, re.MULTILINE)
    if len(flows) != 4:
        raise ValueError("Expected the planned flow for all four faces.")
    peak = max(map(float, flows))
    if 0 < limit < peak:
        return (
            f"\nWARNING: planned wall flow {peak:g} mm³/s exceeds filament limit {limit:g} mm³/s."
        )
    return ""


def _check_motion(layer: str, index: int) -> str:
    """Compare the Z command at the start of extrusion with the layer annotation."""
    feature = "Outer wall" if index else "Support interface"
    before, marker, after = layer.partition(f"; FEATURE: {feature}\n")
    if not marker or not re.search(r"^G1 [XY][^;\n]* E[-\d.]+ ", after, re.MULTILINE):
        raise ValueError(f"Missing {feature} extrusion on layer {index + 1}.")
    moves = re.findall(r"^G1 [^;\n]*?\bZ([-\d.]+)\b", before, re.MULTILINE)
    height = _field(r"^; Z_HEIGHT: ([\d.]+)$", before)
    if not moves or moves[-1] != height:
        raise ValueError(f"Z move differs from the reported height on layer {index + 1}.")
    return before


def _check_layers(setup: str, layers: list[str]) -> str:
    """Check all segment boundaries, including the raft before the first wall."""
    segments = re.findall(
        r"^; Segment \d+: PA ([\d.]+), first wall Z ([\d.]+) mm$",
        setup,
        re.MULTILINE,
    )
    count = int(_field(r"layers per segment: (\d+)$", setup))
    if len(segments) < 3 or count < 5 or len(layers) != len(segments) * count:
        raise ValueError("The layer count does not match the planned segments.")
    for i, layer in enumerate(layers):
        index, offset = divmod(i, count)
        before = _check_motion(layer, i)
        changes = re.findall(r"^[ \t]*M900\b.*$", layer, re.MULTILINE)
        if i == 1 or (i and not offset):
            k, z = segments[index]
            expected = f"M900 K{k} L1000 M10"
            if (
                changes != [expected]
                or expected not in before
                or f"; Z_HEIGHT: {z}\n" not in before
            ):
                raise ValueError(f"Expected {expected} before the wall at Z {z} mm.")
        elif changes:
            raise ValueError(f"Unexpected PA change on layer {i + 1}.")
    return f"{len(segments)} segments · K{segments[0][0]} to K{segments[-1][0]}"


def check_export(path: Path) -> str:
    """Verify PA placement and reported tower height, independent of the renderer."""
    program = read_plate(path)
    header, start, executable = program.partition("; EXECUTABLE_BLOCK_START")
    block, end, _ = executable.partition("; EXECUTABLE_BLOCK_END")
    marker = "; generated by K3D PA Calibrator"
    if not start or not end or block.count(marker) != 1 or "; printing object " in block:
        raise ValueError(
            "Expected one completed PA tower. Check the slicing pipeline and export again.",
        )
    tower = block.partition(marker)[2]
    setup, *layers = tower.split("; CHANGE_LAYER\n")
    mode = _field(r"^; Firmware: bambu; additional goal: (\w+)$", setup)
    tool = _check_tool(header, setup)
    if not layers or "; FEATURE: Custom\n" not in layers[-1]:
        raise ValueError("Missing tower or machine end boundary.")
    layers[-1] = layers[-1].partition("; FEATURE: Custom\n")[0]
    if re.search(r"^[ \t]*M900\b", setup, re.MULTILINE):
        raise ValueError("Unexpected PA change before the raft.")
    sweep = _check_layers(setup, layers)
    height = _field(r"^; Z_HEIGHT: ([\d.]+)$", layers[-1])
    reported_layers = int(_field(r"^; total layer number: (\d+)$", header))
    reported_height = float(_field(r"^; max_z_height: ([\d.]+)$", header))
    if len(layers) != reported_layers or float(height) != reported_height:
        raise ValueError("Preview height or layer count differs from the tower.")
    summary = f"{tool} · {mode} · {sweep} · {len(layers)} layers · {height} mm"
    return summary + _flow_notice(header, setup)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    try:
        print("PASS (G-code structure)", check_export(parser.parse_args().export))
    except (OSError, ValueError, BadZipFile, IndexError, KeyError, TypeError, csv.Error) as error:
        parser.exit(1, f"Could not verify PA export. {error}\n")
