"""Bound generated tower output and publish complete calibration files."""

from pathlib import Path
from uuid import uuid4

from .errors import CalibrationError

MAX_TOWER_WALL_LINES = 100_000
"""Ceiling for the estimated generated wall lines in an Orca UI callback."""


def require_tower_budget(layer_count: int, lines_per_wall_layer: int) -> None:
    """Reject an oversized tower before building its layers or rendering G-code.

    Layer zero is the raft. Use an upper bound per subsequent layer so
    rounding away redundant moves cannot affect whether a plan is accepted.
    Machine templates and the first-layer paths are outside this wall budget.
    """
    estimated_lines = (layer_count - 1) * lines_per_wall_layer
    if estimated_lines > MAX_TOWER_WALL_LINES:
        raise CalibrationError(
            "error.tower_budget",
            "segment_count",
            layers=layer_count,
            lines=estimated_lines,
            limit=MAX_TOWER_WALL_LINES,
        )


def save_job(storage: str | Path, gcode: str, filename_prefix: str) -> Path:
    """Publish a job under a fresh path so Orca can load it asynchronously."""
    job_directory = Path(storage) / "jobs"
    job_directory.mkdir(exist_ok=True)
    # Give each run a distinct path. Orca ignores reopening the same path while
    # it is already showing that G-code, and the load event reads asynchronously.
    output = job_directory / f"{filename_prefix}_{uuid4().hex[:10]}.gcode"
    temporary = output.with_suffix(".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(gcode)
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    return output
