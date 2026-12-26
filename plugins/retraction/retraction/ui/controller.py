"""Connect the retraction tower to the shared Orca Pages form."""

from collections.abc import Callable
from dataclasses import replace
from math import isfinite
from pathlib import Path
from typing import Any

import orca

from ...common.assets import CALIBRATION_VIEW
from ...common.calibrator import CalibrationController, CalibrationOutput, ResultTable
from ...common.compat import override
from ...common.errors import CalibrationError
from ...common.forms import Values
from ...common.locale import load_catalogs
from ...common.orca_workspace import resolve_workspace
from ...common.profiles import OrcaSnapshot
from ...common.session import CalibrationSession
from ..domain.calibration import make_plan
from ..gcode.renderer import generate_gcode
from ..integration.orca_settings import read_retraction_snapshot
from ..parameters import FIELDS, settings_and_bed

VIEW = CALIBRATION_VIEW
CATALOGS = load_catalogs(Path(__file__).with_name("i18n"))
SESSION = CalibrationSession(FIELDS)


class RetractionController(CalibrationController):
    """Resolve profile values and return a single plan for the table and G-code."""

    fields = FIELDS
    catalogs = CATALOGS
    preferences_filename = "language.json"
    methodology_url = "https://k3d.tech/calibrations/retractions/"

    def __init__(
        self,
        post_message: Callable[[dict[str, Any]], None],
        session: CalibrationSession | None = None,
    ) -> None:
        super().__init__(post_message, SESSION if session is None else session)

    @override
    def current_snapshot(self) -> OrcaSnapshot:
        """Read the tool chosen on the page instead of the mapped one."""
        return read_retraction_snapshot(
            orca.host.preset_bundle(),
            tool_index=self.session.tool_index,
        )

    @override
    def build_output(self, values: Values, snapshot: OrcaSnapshot) -> CalibrationOutput:
        """Return actual retraction values for every segment from bottom to top."""
        inputs = settings_and_bed(values)
        settings = inputs.settings
        bed = inputs.bed
        if (
            settings.pressure_advance is not None
            and settings.firmware == "rrf"
            and snapshot.tool_index != 0
        ):
            raise CalibrationError("error.rrf_tool", "apply_pressure_advance")
        workspace = resolve_workspace(snapshot, bed, settings.printable_height_mm)
        if isfinite(workspace.maximum_z_mm):
            settings = replace(settings, printable_height_mm=workspace.maximum_z_mm)
        plan = make_plan(settings, workspace.bed)
        gcode = generate_gcode(
            settings,
            plan,
            tool_index=snapshot.tool_index,
            filament_index=snapshot.filament_index,
            workspace=workspace,
            tool_count=len(snapshot.tool_diameters),
        )
        rows = tuple(
            (
                segment.number,
                segment.first_z_mm,
                segment.retract_length_mm,
                segment.retract_speed_mm_s,
            )
            for segment in plan.segments
        )
        speed_and_length = ResultTable(("segment", "z", "retract_length", "retract_speed"), rows)
        first, last = plan.segments[0], plan.segments[-1]
        prefix = f"K3D_Retraction_{first.retract_length_mm:g}-{last.retract_length_mm:g}mm"
        return CalibrationOutput(gcode, prefix, speed_and_length)
