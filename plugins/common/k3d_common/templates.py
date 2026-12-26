"""Render the supported subset of Orca and K3D machine placeholders."""

import re

from typing import Protocol

from .errors import CalibrationError


# The alias table accepts scalar temperature placeholders from Orca and K3D.
# Full Orca template expressions need the slicer's parser and runtime context.
NOZZLE_KEYS = {
    "temperature", "first_layer_temperature", "nozzle_temperature",
    "nozzle_temperature_initial_layer", "nozzle_temperature_initial_layer_single",
}
BED_KEYS = {
    "bed_temperature", "first_layer_bed_temperature", "bed_temperature_initial_layer",
    "bed_temperature_initial_layer_single",
    *(f"{plate}_temp{suffix}" for plate in
      ("hot_plate", "supertack_plate", "cool_plate", "textured_cool_plate", "eng_plate", "textured_plate")
      for suffix in ("", "_initial_layer")),
}
TEMPLATE_TOKEN = re.compile(r"\{[^{}\n]*\}|\[(?:[^\[\]\n]|\[[^\[\]\n]*\])*\]|\$[A-Za-z_]\w*")
TEMPERATURE_REFERENCE = re.compile(r"([a-z_]\w*)(?:\s*\[\s*(?:\d+|initial_extruder)\s*\])?", re.I)


class TemplateTemperatures(Protocol):
    """Scalar temperatures read while expanding a machine G-code template."""

    @property
    def nozzle_temperature_c(self) -> int: ...
    @property
    def bed_temperature_c(self) -> int: ...
    @property
    def chamber_temperature_c(self) -> int: ...


def render_template(template: str, settings: TemplateTemperatures, tool_index: int, filament_index: int,
                    field: str, *, flow_percent: float = 100,
                    extra_tokens: dict[str, str] | None = None) -> list[str]:
    """Expand recognized settings and tool tokens in machine start or end G-code.

    Match scalar Orca temperature names, single-element references and
    the K3D dollar-prefixed temperature aliases. Tool and filament
    indices are zero-based. Preserve semicolon comments without
    interpreting their contents. Unknown template expressions raise a
    CalibrationError associated with the source form field. A caller may
    supply additional K3D dollar tokens by uppercase name, including the $ prefix.
    """
    def replacement(match: re.Match[str]) -> str:
        token = match.group()
        if extra_tokens and token.upper() in extra_tokens:
            return extra_tokens[token.upper()]
        key = token[1:-1].strip().lower()
        reference = TEMPERATURE_REFERENCE.fullmatch(key)
        if reference:
            key = reference[1].lower()
        if token.upper() == "$HOTTEMP" or key in NOZZLE_KEYS:
            return str(settings.nozzle_temperature_c)
        if token.upper() == "$BEDTEMP" or key in BED_KEYS:
            return str(settings.bed_temperature_c)
        if token.upper() == "$FLOW":
            return f"{flow_percent:g}"
        if key in {"chamber_temperature", "chamber_minimal_temperature"}:
            return str(settings.chamber_temperature_c)
        if key in {"initial_extruder", "current_extruder", "initial_no_support_extruder"}:
            return str(tool_index)
        if key == "initial_filament_type":
            # This token needs the actual material name from Orca's template context.
            raise CalibrationError("error.template", field, detail=token)
        if key == "initial_filament":
            return str(filament_index)
        raise CalibrationError("error.template", field, detail=token)

    lines = []
    for line in template.splitlines():
        command, separator, comment = line.partition(";")
        expanded = TEMPLATE_TOKEN.sub(replacement, command)
        if any(marker in expanded for marker in "{}[]$"):
            raise CalibrationError("error.template", field, detail=command.strip()[:160])
        lines.append(expanded + separator + comment)
    return lines
