"""Slicing pipeline step that completes a calibration job with the slicer's own G-code.

The calibrators do not write machine start or end G-code any more. Each one
renders only its test body and leaves it in the plugin's storage. When Orca
exports the plate, the profile's start and end blocks are already in the file,
expanded by the slicer, so this step swaps the sliced object motion for the
prepared body of whichever calibrator armed it.

One step serves every calibrator on purpose: the capability name is what the
user's print profile stores, so a single stable name keeps saved profiles valid
while new calibrators are added.
"""

from pathlib import Path

import orca

from .build_info import BUILD_ID, VERSION
from .compat import override
from .slicer import EXECUTABLE_END, EXECUTABLE_START, SliceMarkersMissing, splice

PENDING_NAME = "max_flowrate_body.gcode"
"""Body prepared by the flow-rate page, waiting for the next exported plate."""

BODY_NAMES = (PENDING_NAME, "pressure_advance_body.gcode")
"""Bodies of the calibrators this shared step can complete."""


def _log_build() -> None:
    """Record the loaded build as soon as the plugin imports this module."""
    try:
        directory = Path(orca.host.plugin.storage())
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / "slice_pipeline.txt").open("a", encoding="utf-8") as stream:
            stream.write(f"--- loaded {VERSION} build {BUILD_ID} from {Path(__file__).parent}\n")
    except Exception:  # noqa: BLE001 - logging must never break plugin loading
        return


_log_build()


def pending_path() -> Path:
    """Return the flow-rate body path inside the plugin's private storage."""
    return Path(orca.host.plugin.storage()) / PENDING_NAME


def find_pending_body() -> Path | None:
    """Return the newest prepared body of any calibrator.

    Storage is versioned by wheel, so a page that was open during an upgrade
    writes its body into the previous version folder. The slicing step looks in
    its own folder first and then in the sibling version folders.
    """
    own = pending_path()
    if own.is_file():
        return own
    try:
        candidates = [
            path
            for path in (
                *own.parent.parent.glob("k3d_kalibrators-*/*"),
                *own.parent.parent.glob("k3d_calibrators-*/*"),
            )
            if path.is_file() and path.name in BODY_NAMES
        ]
    except OSError:
        return None
    own_candidates = [
        path for path in own.parent.glob("*") if path.is_file() and path.name in BODY_NAMES
    ]
    bodies = [
        *own_candidates,
        *candidates,
    ]
    return max(bodies, key=lambda item: item.stat().st_mtime) if bodies else None


class CalibrationPipeline(orca.slicing.SlicingPipelineCapabilityBase):
    """Complete a calibration export with the slicer's start and end G-code.

    The name is the collection's own: the step serves every calibrator that
    prepares a body, and the pages accept the old per-calibrator name too, so a
    saved profile keeps working until the user reselects the entry.
    """

    @override
    def get_name(self) -> str:
        """Return the name the Slicing Pipeline setting lists."""
        return "K3D Kalibrators"

    @override
    def execute(self, ctx: "orca.slicing.SlicingPipelineContext") -> "orca.ExecutionResult":
        """Splice the prepared body of the armed calibrator into the export."""
        self.log(f"step={ctx.step!r}")
        if str(ctx.step) != str(orca.slicing.Step.psGCodePostProcess):
            return orca.ExecutionResult.success()
        body_file = find_pending_body()
        self.log(f"body={body_file}")
        if body_file is None:
            # Any other export of the project must stay untouched.
            return orca.ExecutionResult.success()
        gcode_path = Path(ctx.gcode_path)
        with gcode_path.open("r", encoding="utf-8", newline="") as stream:
            exported = stream.read()
        self.log(
            f"gcode={gcode_path} bytes={len(exported)} markers={EXECUTABLE_START in exported}/"
            f"{EXECUTABLE_END in exported}",
        )
        try:
            with body_file.open("r", encoding="utf-8", newline="") as stream:
                body = stream.read()
            completed = splice(exported, body)
        except SliceMarkersMissing as error:
            self.log(f"splice failed: {error}")
            return orca.ExecutionResult.success()
        with gcode_path.open("w", encoding="utf-8", newline="") as stream:
            stream.write(completed)
        body_file.unlink(missing_ok=True)
        self.log("spliced")
        return orca.ExecutionResult.success()

    @staticmethod
    def log(message: str) -> None:
        """Append a line to the step log next to the prepared body."""
        try:
            path = Path(orca.host.plugin.storage()) / "slice_pipeline.txt"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as stream:
                stream.write(message + "\n")
        except Exception:  # noqa: BLE001 - logging must never break a slice
            return
