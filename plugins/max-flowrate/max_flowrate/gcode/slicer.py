"""Replace the sliced model motion with the calibration body in exported G-code.

Orca wraps everything it generates with `; EXECUTABLE_BLOCK_START` and
`; EXECUTABLE_BLOCK_END`. Inside that block the profile's own machine start
G-code comes first (PRINT_START, G28, SET_PRINT_AUTO_BED_LEVELING and so on),
then the layers of the sliced model, and finally the profile's machine end
G-code. A calibration replaces only the model motion: the prologue and the
epilogue belong to the printer profile and stay exactly as the slicer wrote
them.
"""

EXECUTABLE_START = "; EXECUTABLE_BLOCK_START"
"""Comment Orca writes before the block it generates."""

EXECUTABLE_END = "; EXECUTABLE_BLOCK_END"
"""Comment Orca writes after the block it generates."""

LAYER_MARKERS = (";LAYER_CHANGE", "; CHANGE_LAYER", ";LAYER_CHANGE ")
"""Comments that start a new layer in an Orca export."""

EPILOGUE_MARKERS = (";TYPE:Custom", ";TYPE: Custom", "; FEATURE: Custom", "PRINT_END")
"""Comments that open the machine end G-code after the last model layer."""


class SliceMarkersMissing(ValueError):
    """The exported file has no usable block, prologue or epilogue."""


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


def splice(exported: str, body: str) -> str:
    """Put the calibration body in place of the sliced model motion.

    The block prologue (machine start G-code) and the block epilogue (machine
    end G-code and the printer's own teardown) are preserved, because Orca emits
    both inside the executable block. The body replaces everything between the
    first layer marker and the first end-of-print marker. Missing markers raise
    `SliceMarkersMissing` instead of producing a broken file.
    """
    lines = exported.splitlines(keepends=True)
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

    layer_indices = [index for index in range(start_index + 1, end_index) if _is_layer_marker(lines[index])]
    if not layer_indices:
        raise SliceMarkersMissing("exported G-code has no layer markers")
    first_layer, last_layer = layer_indices[0], layer_indices[-1]

    epilogue_index = next((index for index in range(last_layer + 1, end_index)
                           if _is_epilogue_marker(lines[index])), None)
    if epilogue_index is None:
        raise SliceMarkersMissing("exported G-code has no machine end G-code marker")

    head = "".join(lines[: start_index + 1])
    prologue = "".join(lines[start_index + 1: first_layer])
    epilogue = "".join(lines[epilogue_index: end_index])
    tail = "".join(lines[end_index:])

    if prologue and not prologue.endswith("\n"):
        prologue += "\n"
    if body and not body.endswith("\n"):
        body += "\n"
    if epilogue and not epilogue.endswith("\n"):
        epilogue += "\n"
    return head + prologue + body + epilogue + tail