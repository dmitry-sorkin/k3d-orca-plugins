"""Replace the sliced model motion with the calibration body in exported G-code.

Orca wraps everything it generates with `; EXECUTABLE_BLOCK_START` and
`; EXECUTABLE_BLOCK_END`. Inside that block the profile's own machine start
G-code comes first (PRINT_START, G28, SET_PRINT_AUTO_BED_LEVELING and so on),
then the layers of the sliced model, and finally the profile's machine end
G-code. A calibration replaces only the model motion: the prologue and the
epilogue belong to the printer profile and stay exactly as the slicer wrote
them.
"""

import csv
import json
import re
from dataclasses import asdict, dataclass

EXECUTABLE_START = "; EXECUTABLE_BLOCK_START"
"""Comment Orca writes before the block it generates."""

EXECUTABLE_END = "; EXECUTABLE_BLOCK_END"
"""Comment Orca writes after the block it generates."""

LAYER_MARKERS = (";LAYER_CHANGE", "; CHANGE_LAYER", ";LAYER_CHANGE ")
"""Comments that start a new layer in an Orca export."""

EPILOGUE_MARKERS = (";TYPE:Custom", ";TYPE: Custom", "; FEATURE: Custom", "PRINT_END")
"""Comments that open the machine end G-code after the last model layer."""

_COMPATIBLE_TAGS = {
    "; CHANGE_LAYER": ";LAYER_CHANGE",
    "; Z_HEIGHT: ": ";Z:",
    "; LAYER_HEIGHT: ": ";HEIGHT:",
    "; FEATURE: ": ";TYPE:",
    "; LINE_WIDTH: ": ";WIDTH:",
}


class SliceMarkersMissing(ValueError):  # noqa: N818 - preserve the existing public exception name
    """The exported file has no usable block, prologue or epilogue."""


class SliceTargetError(ValueError):
    """Orca sliced a different printer, filament, tool or object than the prepared job."""


_TARGET_PREFIX = "; K3D slice target: "
_FILAMENT_SLOT_PREFIX = "; K3D filament slot: "


def bind_filament_slot(body: str, filament_slot: int) -> str:
    """Record the one-based filament slot for final tool selection at splice time."""
    if filament_slot < 1:
        raise ValueError("The filament slot must be one-based.")
    header, _, commands = body.partition("\n")
    return f"{header}\n{_FILAMENT_SLOT_PREFIX}{filament_slot}\n{commands}"


@dataclass(frozen=True)
class SliceTarget:
    """Bind a pending calibration to the final, one-based Orca filament and tool mapping."""

    model_name: str
    printer_key: str
    printer: str
    filament_slot: int
    tool: int
    nozzle_mm: float
    filament_name: str
    minimum_height_mm: float
    """Unrounded tower height before Orca adds the printer Z offset."""
    flow_limit_mm3_s: float | None = None
    """Selected filament's positive limit, including limits above the default range."""

    def bind(self, body: str) -> str:
        """Store the expected slice beside the motion, preserving the generator header."""
        header, _, commands = body.partition("\n")
        return f"{header}\n{_TARGET_PREFIX}{json.dumps(asdict(self))}\n{commands}"

    def validate(self, exported: str) -> None:
        """Check the final assignment because Orca can remap filaments during slicing."""
        # Orca expands the machine end moves before the splice. Its height summary
        # has two decimal places. A shorter placeholder can leave those moves too low.
        height = re.search(r"^; max_z_height: (\d+(?:\.\d+)?)\r?$", exported, re.MULTILINE)
        if not height or float(height[1]) + 0.005 < self.minimum_height_mm:
            raise SliceTargetError(
                "Missing or insufficient sliced height. Prepare a new unscaled PA model.",
            )
        self._check_presets(exported)
        self._check_assignment(exported)
        self._check_flow_limit(exported)
        objects = set(
            re.findall(r"^; printing object (.+) id:(\d+) copy (\d+)\r?$", exported, re.MULTILINE),
        )
        if len(objects) != 1 or next(iter(objects))[0] != self.model_name:
            raise SliceTargetError(
                "Slice only the prepared calibration model with object labels enabled.",
            )

    def _check_presets(self, exported: str) -> None:
        printer = re.search(rf"^; {re.escape(self.printer_key)} = (.*)$", exported, re.MULTILINE)
        if not printer or printer[1].strip() != self.printer:
            raise SliceTargetError("Printer changed. Reset and prepare the calibration again.")
        nozzles = re.search(r"^; nozzle_diameter = (.*)$", exported, re.MULTILINE)
        names = re.search(r"^; filament_settings_id = (.*)$", exported, re.MULTILINE)
        try:
            diameters = nozzles[1].split(",") if nozzles else []
            materials = (
                next(csv.reader([names[1].strip()], delimiter=";", escapechar="\\"))
                if names
                else []
            )
            diameter = float(diameters[self.tool - 1])
            material = materials[self.filament_slot - 1]
        except (ValueError, IndexError, csv.Error) as error:
            raise SliceTargetError("Missing nozzle or filament settings in the slice.") from error
        if diameter != self.nozzle_mm or material != self.filament_name:
            raise SliceTargetError(
                "Nozzle or filament changed. Reset and prepare the calibration again.",
            )

    def _check_flow_limit(self, exported: str) -> None:
        """A changed material limit invalidates the plan the user reviewed."""
        line = re.search(r"^; filament_max_volumetric_speed = (.*)$", exported, re.MULTILINE)
        values = line[1].strip().split(",") if line else []
        try:
            raw = values[0 if len(values) == 1 else self.filament_slot - 1]
            limit = float(raw)
        except (ValueError, IndexError):
            limit = 0.0
        if (limit if limit > 0 else None) != self.flow_limit_mm3_s:
            raise SliceTargetError(
                "Filament flow limit changed. Reset and prepare the calibration again.",
            )

    def _check_assignment(self, exported: str) -> None:
        filament = re.search(r"^; filament: (.*)$", exported, re.MULTILINE)
        mapping = re.search(r"^; filament_map = (.*)$", exported, re.MULTILINE)
        tools = mapping[1].strip().split(",") if mapping else []
        if (
            not filament
            or filament[1].strip() != str(self.filament_slot)
            or not 1 <= self.filament_slot <= len(tools)
            or tools[self.filament_slot - 1].strip() != str(self.tool)
        ):
            raise SliceTargetError(
                f"Assign filament {self.filament_slot} to T{self.tool - 1} manually in Orca and slice again.",
            )


def _validate_target(exported: str, body: str) -> None:
    line = body.split("\n", 2)[1] if "\n" in body else ""
    if not line.startswith(_TARGET_PREFIX):
        if "\n; Firmware: bambu;" in body:
            raise SliceTargetError("Missing Bambu slice target. Reset and prepare the test again.")
        return
    try:
        target = SliceTarget(**json.loads(line.removeprefix(_TARGET_PREFIX)))
    except (ValueError, TypeError) as error:
        raise SliceTargetError("Invalid calibration target. Prepare the test again.") from error
    target.validate(exported)


def _resolve_tool_selection(exported: str, body: str) -> str:
    """Use the final sliced filament map instead of the pre-slice tool guess."""
    marker = re.search(
        rf"(?m)^{re.escape(_FILAMENT_SLOT_PREFIX)}(\d+)\r?\n?",
        body,
    )
    if marker is None:
        return body
    slot = int(marker[1])
    body = body[: marker.start()] + body[marker.end() :]
    if not re.search(r"(?m)^T\d+ ; Select the calibration tool(?=\r?$)", body):
        return body
    mapping = re.search(r"^; filament_map = ([^\r\n]+)", exported, re.MULTILINE)
    if mapping is None:
        raise SliceTargetError(
            "Could not resolve the calibration tool from the final filament map. "
            "Reset and prepare the test again.",
        )
    tools = [entry.strip() for entry in mapping[1].split(",")]
    if not 1 <= slot <= len(tools) or not tools[slot - 1].isdigit():
        raise SliceTargetError(
            "The selected filament is missing from the final filament map. "
            "Reset and prepare the test again.",
        )
    tool = int(tools[slot - 1])
    if tool < 1:
        raise SliceTargetError(
            "The selected filament has no final tool assignment. Reset and prepare the test again.",
        )
    return re.sub(
        r"(?m)^T\d+( ; Select the calibration tool)(?=\r?$)",
        rf"T{tool - 1}\1",
        body,
    )


def _stripped(line: str) -> str:
    """Return the comment text of a line without surrounding whitespace."""
    return line.strip()


def _is_layer_marker(line: str) -> bool:
    """Tell whether a line starts a new layer."""
    stripped = _stripped(line)
    return any(stripped.startswith(marker.strip()) for marker in LAYER_MARKERS)


def _is_epilogue_marker(line: str) -> bool:
    """Tell whether a line opens the machine end G-code."""
    stripped = _stripped(line)
    return any(stripped.startswith(marker) for marker in EPILOGUE_MARKERS)


def _compatible_preview_line(line: str) -> str:
    """Translate only calibration comments to Orca's non-Bambu preview format."""
    if line.startswith("; "):
        for tag, replacement in _COMPATIBLE_TAGS.items():
            if line.startswith(tag):
                return replacement + line[len(tag) :]
    return line


def _executable_block(lines: list[str]) -> range:
    start_index = end_index = None
    for index, line in enumerate(lines):
        stripped = _stripped(line).lstrip(";").strip()
        if start_index is None and stripped == EXECUTABLE_START.lstrip(";").strip():
            start_index = index
            continue
        if start_index is not None and stripped == EXECUTABLE_END.lstrip(";").strip():
            end_index = index
            break
    if start_index is None or end_index is None:
        raise SliceMarkersMissing("exported G-code has no executable block")
    return range(start_index, end_index)


def splice(exported: str, body: str) -> str:
    """Put the calibration body in place of the sliced model motion.

    The block prologue (machine start G-code) and the block epilogue (machine
    end G-code and the printer's own teardown) are preserved, because Orca emits
    both inside the executable block. The body replaces everything between the
    first layer marker and the first end-of-print marker, using the same
    preview tags as the sliced model. Missing markers raise `SliceMarkersMissing`.
    A bound body raises `SliceTargetError` if the final plate or tool changed.
    """
    _validate_target(exported, body)
    body = _resolve_tool_selection(exported, body)
    lines = exported.splitlines(keepends=True)
    block = _executable_block(lines)
    start_index, end_index = block.start, block.stop

    layer_indices = [
        index for index in range(start_index + 1, end_index) if _is_layer_marker(lines[index])
    ]
    if not layer_indices:
        raise SliceMarkersMissing("exported G-code has no layer markers")
    first_layer, last_layer = layer_indices[0], layer_indices[-1]

    epilogue_index = next(
        (index for index in range(last_layer + 1, end_index) if _is_epilogue_marker(lines[index])),
        None,
    )
    if epilogue_index is None:
        raise SliceMarkersMissing("exported G-code has no machine end G-code marker")

    # Match the tag format Orca actually sliced, including for custom printer presets.
    if _stripped(lines[first_layer]) == ";LAYER_CHANGE":
        body = "".join(_compatible_preview_line(line) for line in body.splitlines(keepends=True))

    head = "".join(lines[: start_index + 1])
    prologue = "".join(lines[start_index + 1 : first_layer])
    epilogue = "".join(lines[epilogue_index:end_index])
    tail = "".join(lines[end_index:])

    # Orca also labels the preview in the file header and footer. Only replace
    # these comments, never a Z move in the profile's expanded machine blocks.
    if body.startswith("; generated by K3D PA Calibrator"):
        layers = re.findall(r"^;(?:Z:| Z_HEIGHT: )(\d+\.\d+)\r?$", body, re.MULTILINE)
        if layers:
            head = re.sub(
                r"(?m)^; total layer number: \d+(?=\r?$)",
                f"; total layer number: {len(layers)}",
                head,
            )
            head = re.sub(
                r"(?m)^; max_z_height: [\d.]+(?=\r?$)",
                f"; max_z_height: {layers[-1]}",
                head,
            )
            tail = re.sub(
                r"(?m)^; total layers count = \d+(?=\r?$)",
                f"; total layers count = {len(layers)}",
                tail,
            )

    if prologue and not prologue.endswith("\n"):
        prologue += "\n"
    if body and not body.endswith("\n"):
        body += "\n"
    if epilogue and not epilogue.endswith("\n"):
        epilogue += "\n"
    return head + prologue + body + epilogue + tail
