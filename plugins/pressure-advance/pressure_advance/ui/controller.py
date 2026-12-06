"""Use the shared Orca form and render a K3D Pressure Advance tower."""

from collections.abc import Callable
from dataclasses import replace
from math import inf, isfinite
from pathlib import Path
from typing import Any

import orca

from ...common.assets import CALIBRATION_VIEW
from ...common.calibrator import CalibrationController, CalibrationNote, CalibrationOutput, ResultTable
from ...common.errors import CalibrationError
from ...common.firmware import pressure_advance_value
from ...common.locale import load_catalogs
from ...common.orca_workspace import resolve_workspace
from ...common.profiles import OrcaSnapshot
from ...common.session import CalibrationSession
from ..domain.calibration import Goal, make_plan, rounded
from ..gcode.renderer import generate_gcode
from ..integration.orca_settings import read_pa_snapshot
from ..parameters import FIELDS, settings_and_bed


VIEW = CALIBRATION_VIEW
"""WebView component shared by the catalog and the dedicated Orca tab."""

CATALOGS = load_catalogs(Path(__file__).with_name("i18n"))
"""English and Russian text for the pressure advance form."""

SESSION = CalibrationSession(FIELDS)
"""One Pressure Advance draft across the catalog and dedicated tab."""


class PressureAdvanceController(CalibrationController):
    """Resolve Orca settings and publish a Pressure Advance plan and G-code."""

    methodology_url = "https://k3d.tech/calibrations/la/"
    fields = FIELDS
    catalogs = CATALOGS
    preferences_filename = "pressure_advance_language.json"

    def __init__(self, post_message: Callable[[dict[str, Any]], None], session: CalibrationSession | None = None) -> None:
        super().__init__(post_message, SESSION if session is None else session)

    @staticmethod
    def current_snapshot() -> OrcaSnapshot:
        """Read the first filament slot and the tool mapped to it."""
        return read_pa_snapshot(orca.host.preset_bundle())

    def build_output(self, values: dict[str, object], snapshot: OrcaSnapshot) -> CalibrationOutput:
        """Report segment coefficients and the actual settings of the four faces."""
        settings, bed = settings_and_bed(values)
        if settings.firmware == "rrf" and snapshot.tool_index != 0:
            raise CalibrationError("error.rrf_tool")
        workspace = resolve_workspace(snapshot, bed, settings.printable_height_mm)
        if isfinite(workspace.maximum_z_mm):
            settings = replace(settings, printable_height_mm=workspace.maximum_z_mm)
        profile_limits = snapshot.values
        speed_limits = tuple(profile_limits.get(f"machine_max_speed_{axis}", (inf, ""))[0] for axis in "xy")
        print_acceleration_limit = profile_limits.get("machine_max_acceleration_extruding", (inf, ""))[0]
        acceleration_limits = tuple(min(print_acceleration_limit,
                                        profile_limits.get(f"machine_max_acceleration_{axis}", (inf, ""))[0])
                                    for axis in "xy")
        plan = make_plan(settings, workspace.bed, axis_speed_limits_mm_s=speed_limits,
                         axis_acceleration_limits_mm_s2=acceleration_limits)
        gcode = generate_gcode(settings, plan, tool_index=snapshot.tool_index, filament_index=snapshot.filament_index,
                               workspace=workspace)

        sections = ResultTable(("segment", "pa", "z"), tuple(
            (segment.number, pressure_advance_value(segment.coefficient), rounded(segment.first_z_mm, 3))
            for segment in plan.segments
        ))
        goal_columns = {Goal.NONE: "slow_length", Goal.SMOOTH_TIME: "smooth_time", Goal.ACCELERATION: "acceleration",
                        Goal.FLOW: "commanded_flow"}
        speed_limited = any(face.reachable_speed_mm_s < face.fast_speed_mm_s for face in plan.faces)
        face_columns = ("face", goal_columns[settings.goal], "slow_speed", "fast_speed")
        if speed_limited:
            face_columns += ("reachable_speed",)
        faces = ResultTable(face_columns, tuple(
            ("face." + face.name,
             rounded(face.commanded_flow_mm3_s, 3) if settings.goal == Goal.FLOW else
             pressure_advance_value(face.goal_value) if settings.goal == Goal.SMOOTH_TIME else face.goal_value,
             face.slow_speed_mm_s, face.fast_speed_mm_s)
            + ((rounded(min(face.fast_speed_mm_s, face.reachable_speed_mm_s), 3),) if speed_limited else ())
            for face in plan.faces
        ))
        notes = []
        if plan.tower_width_mm > settings.tower_width_mm:
            notes.append(CalibrationNote("result.tower_widened", {"width": rounded(plan.tower_width_mm, 2)}))
        if plan.speed_delta_low:
            notes.append(CalibrationNote("result.speed_delta_low", {"threshold": settings.min_speed_delta_mm_s}))
        if speed_limited:
            notes.append(CalibrationNote("result.speed_unreachable", {}))
        prefix = f"K3D_PA_{plan.segments[0].coefficient:g}-{plan.segments[-1].coefficient:g}_{settings.goal.value}"
        return CalibrationOutput(gcode, prefix, sections, secondary=faces, notes=tuple(notes))
