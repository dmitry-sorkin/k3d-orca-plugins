"""Connect Max Flowrate planning and rendering to the shared Orca calculator UI."""

from collections.abc import Callable
from decimal import Decimal
from math import ceil
from pathlib import Path
from typing import Any

from ...common.assets import CALIBRATION_VIEW
from ...common.calibrator import CalibrationController, CalibrationNote, CalibrationOutput, ResultTable
from ...common.preview import open_in_current_preview
from ...common.orca_workspace import resolve_workspace
from ...common.profiles import OrcaSnapshot
from ..domain.calibration import PURGE_FLOW_MM3_S, make_plan
from ..gcode.renderer import generate_gcode
from ..parameters import FIELDS, settings_and_bed
from .localization import CATALOGS
from .session import SESSION, MaxFlowrateSession


VIEW = CALIBRATION_VIEW
"""WebView component shared by the catalog and the dedicated Orca tab."""


class MaxFlowrateController(CalibrationController):
    """Present the volumetric flow test and render its samples as printable G-code."""

    methodology_url = "https://k3d.tech/calibrations/max_flowrate/"
    fields = FIELDS
    catalogs = CATALOGS
    guidance_field = "flow_step_mm3_s"

    def __init__(self, post_message: Callable[[dict[str, Any]], None], session: MaxFlowrateSession | None = None) -> None:
        super().__init__(post_message, SESSION if session is None else session)

    def build_output(self, values: dict[str, object], snapshot: OrcaSnapshot) -> CalibrationOutput:
        """Plan, render and tabulate the flow steps that fit the print bed."""
        settings, bed, object_definition = settings_and_bed(values)
        workspace = resolve_workspace(snapshot, bed)
        plan = make_plan(settings, workspace.bed)
        gcode = generate_gcode(settings, plan, tool_index=snapshot.tool_index,
                               filament_index=snapshot.filament_index, klipper_object_definition=object_definition,
                               workspace=workspace)
        rows = tuple(
            (number, sample.nominal_flow_mm3_s, sample.bead.area_mm2,
             sample.bead.width_mm, sample.bead.height_mm, sample.bead.speed_mm_s)
            for number, sample in enumerate(plan.samples, 1)
        )
        prefix = f"K3D_MaxFlow_{settings.start_flow_mm3_s:g}-{settings.end_flow_mm3_s:g}"
        warnings = []
        if settings.firmware == "klipper":
            default_limit_mm2 = 4 * Decimal(str(settings.nozzle_diameter_mm)) ** 2
            peak_area_mm2 = max(plan.purge_bead.area_mm2, *(sample.bead.area_mm2 for sample in plan.samples))
            if peak_area_mm2 > float(default_limit_mm2) + 1e-9:
                # Cover the entire requested range and purge, even if some steps do not fit yet.
                peak_target_flow_mm3_s = max(PURGE_FLOW_MM3_S, settings.start_flow_mm3_s, settings.end_flow_mm3_s)
                # Keep exact whole-number speeds from rounding up due to binary arithmetic.
                minimum_speed_mm_s = ceil(Decimal(str(peak_target_flow_mm3_s)) / default_limit_mm2)
                warnings.extend((
                    CalibrationNote("result.klipper_section", {
                        "area": f"{peak_area_mm2:.3f}", "limit": f"{default_limit_mm2:.3f}",
                    }),
                    CalibrationNote("result.klipper_minimum_speed", {"speed": minimum_speed_mm_s}),
                ))
        return CalibrationOutput(
            gcode, prefix, ResultTable(("number", "flow", "cross_section", "width", "height", "speed"), rows),
            omitted_count=plan.omitted_count, warnings=tuple(warnings),
        )

    def show_preview(self, path: Path) -> None:
        """Request that this Orca window opens the saved Max Flowrate job."""
        open_in_current_preview(path)
