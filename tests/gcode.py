"""Read executable commands independently of descriptions in G-code comments."""

import re


def commands(gcode: str) -> list[str]:
    return [command for line in gcode.splitlines() if (command := line.partition(";")[0].strip())]


def assert_tool_selection(gcode: str, expected: int | None) -> None:
    program = commands(gcode)
    tools = [line for line in program if re.fullmatch(r"T\d+", line)]
    if expected is None:
        assert not tools
        return
    assert tools == [f"T{expected}"]
    first_move = next(i for i, line in enumerate(program) if line.startswith(("G0 ", "G1 ")))
    assert program.index(tools[0]) < first_move
