"""Regression cases for K3D geometry, profile values and emitted machine state."""

import json
import re
from dataclasses import replace
from math import cos, pi, sin
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from k3d_kalibrators.common.geometry import Polygon, Rectangle
from k3d_kalibrators.common.locale import HostLocale, host_locale
from k3d_kalibrators.common.motion import MotionWriter
from k3d_kalibrators.common.orca_workspace import resolve_workspace
from k3d_kalibrators.common.preview import deliver_copydata, orca_argument_list
from k3d_kalibrators.max_flowrate.domain.calibration import (
    Settings,
    flow_steps,
    make_plan,
    minimum_fitting_step,
)
from k3d_kalibrators.max_flowrate.domain.errors import CalibrationError
from k3d_kalibrators.max_flowrate.domain.geometry import Bed
from k3d_kalibrators.max_flowrate.gcode.renderer import (
    generate_gcode,
    render_body,
)
from k3d_kalibrators.max_flowrate.gcode.templates import render_template
from k3d_kalibrators.max_flowrate.integration.orca_settings import (
    machine_gcode,
    nullable_number_at,
    orca_boolean,
    read_snapshot,
)
from k3d_kalibrators.max_flowrate.parameters import FIELDS, resolve_fields
from k3d_kalibrators.max_flowrate.ui.localization import (
    CATALOGS,
    messages,
    read_translation,
)

from tests.gcode import assert_tool_selection

BASE_SETTINGS = Settings(
    nozzle_diameter_mm=0.4,
    filament_diameter_mm=1.75,
    z_offset_mm=0,
    nozzle_temperature_c=210,
    bed_temperature_c=60,
    chamber_temperature_c=0,
    print_speed_mm_s=20,
    travel_speed_mm_s=200,
    start_flow_mm3_s=5,
    end_flow_mm3_s=25,
    flow_step_mm3_s=2,
    filament_per_sample_mm=200,
    retract_length_mm=1,
    retract_speed_mm_s=35,
    deretract_speed_mm_s=35,
    relative_extrusion=True,
    firmware_retraction=False,
    acceleration_mm_s2=5000,
    firmware="marlin",
    start_gcode="G28\nM109 S$HOTTEMP\nM190 S$BEDTEMP",
    end_gcode="M104 S0\nM140 S0",
)
RECTANGULAR_BED = Bed(((0, 0), (235, 0), (235, 235), (0, 235)))


def render(
    settings: Settings = BASE_SETTINGS,
    bed: Bed = RECTANGULAR_BED,
    object_definition: bool = False,
) -> str:
    return generate_gcode(
        settings,
        make_plan(settings, bed),
        tool_index=0,
        filament_index=0,
        klipper_object_definition=object_definition,
    )


@pytest.mark.parametrize(
    ("expected", "step", "descending"),
    [
        ([5, 7, 9, 10], 2, False),
        ([5, 7, 9, 10], 2, True),
        ([1, 1.1, 1.2, 1.3], 0.1, False),
        ([10], 2, False),
    ],
    ids=["ascending", "descending", "fractional", "single"],
)
def test_steps_include_end_once(
    expected: list[float],
    step: float,
    descending: bool,
) -> None:
    start, end = expected[0], expected[-1]
    if descending:
        start, end = end, start
    assert flow_steps(start, end, step) == expected


def test_default_first_sample_matches_k3d_formula_and_layout() -> None:
    plan = make_plan(BASE_SETTINGS, RECTANGULAR_BED)
    sample = plan.samples[0]
    assert (sample.start_x_mm, sample.start_y_mm, sample.line_count) == (5, 10, 10)
    assert sample.bead.height_mm == pytest.approx(0.374199, abs=5e-6)
    assert sample.bead.width_mm == pytest.approx((sample.bead.height_mm * 2), abs=5e-8)
    assert sample.line_length_mm == pytest.approx(192.422550, abs=5e-6)


@pytest.mark.gcode
def test_clamped_bead_preserves_distinct_low_flow_steps() -> None:
    expected_flows = [1, 1.5, 2]
    settings = replace(
        BASE_SETTINGS,
        nozzle_diameter_mm=2,
        start_flow_mm3_s=expected_flows[0],
        end_flow_mm3_s=expected_flows[-1],
        flow_step_mm3_s=0.5,
    )
    plan = make_plan(settings, RECTANGULAR_BED)
    assert [round(sample.actual_flow_mm3_s, 3) for sample in plan.samples] == expected_flows
    sample_gcode = render(settings).split("; Sample 1:", 1)[1]
    rates = re.findall(r"^G1 Y[\d.]+ E[\d.]+ F([\d.]+)$", sample_gcode, re.MULTILINE)
    assert set(rates) == {f"{flow * 60 / (1 + pi / 4):.3f}" for flow in expected_flows}
    with pytest.raises(CalibrationError, match=r"error\.flow_resolution"):
        make_plan(replace(settings, end_flow_mm3_s=1.00001), RECTANGULAR_BED)


@pytest.mark.gcode
def test_samples_emit_same_filament_in_both_modes(relative: bool) -> None:
    settings = replace(BASE_SETTINGS, relative_extrusion=relative)
    sample_blocks = re.split(r"; Sample \d+: .*?\n", render(settings))[1:]
    assert len(sample_blocks) > 1
    filament_mm = settings.filament_per_sample_mm
    for block in sample_blocks:
        extruder_values = [
            float(value) for value in re.findall(r"^G1 [^;\n]*\bE(-?[\d.]+)", block, re.MULTILINE)
        ]
        if relative:
            assert sum(extruder_values) == pytest.approx(filament_mm, abs=5e-4)
        else:
            # The first two E values are retract and recover.
            assert (extruder_values[-1] - extruder_values[1]) == pytest.approx(
                filament_mm,
                abs=5e-4,
            )


def test_circular_bed_and_exclusions() -> None:
    circle = tuple((110 * cos(i * pi / 24), 110 * sin(i * pi / 24)) for i in range(48))
    circle_bed = Bed(circle)
    plan = make_plan(BASE_SETTINGS, circle_bed)
    assert circle_bed.contains(plan.area)
    obstacle = ((0, 0), (40, 0), (40, 55), (0, 55))
    bed = replace(RECTANGULAR_BED, excluded_polygons_mm=(obstacle,))
    assert bed.contains(make_plan(BASE_SETTINGS, bed).area)


@pytest.mark.gcode
def test_invalid_z() -> None:
    with pytest.raises(CalibrationError, match=r"error\.bed_or_z"):
        make_plan(replace(BASE_SETTINGS, z_offset_mm=-0.5), RECTANGULAR_BED)
    with pytest.raises(CalibrationError, match=r"error\.motion_zero_z"):
        render(replace(BASE_SETTINGS, z_offset_mm=-0.3741))


def test_omitted_samples_are_kept_and_step_is_computed() -> None:
    settings = replace(BASE_SETTINGS, end_flow_mm3_s=40, flow_step_mm3_s=0.1)
    plan = make_plan(settings, RECTANGULAR_BED)
    assert plan.omitted_count > 0
    assert len(plan.samples) + plan.omitted_count == 351
    assert len(plan.omitted) == plan.omitted_count
    first_omitted = settings.start_flow_mm3_s + len(plan.samples) * settings.flow_step_mm3_s
    assert plan.omitted[0].nominal_flow_mm3_s == pytest.approx(first_omitted, abs=5e-8)
    step = minimum_fitting_step(settings, RECTANGULAR_BED)
    assert isinstance(step, int)
    assert (
        make_plan(
            replace(settings, flow_step_mm3_s=float(step)),
            RECTANGULAR_BED,
        ).omitted_count
        == 0
    )
    previous_step = step - 1
    if previous_step > 0:
        assert (
            make_plan(
                replace(settings, flow_step_mm3_s=float(previous_step)),
                RECTANGULAR_BED,
            ).omitted_count
            > 0
        )


@pytest.mark.gcode
def test_firmware_hooks_and_start_template() -> None:
    klipper = replace(BASE_SETTINGS, firmware="klipper", firmware_retraction=True)
    output = render(klipper, object_definition=True)
    assert output.index("EXCLUDE_OBJECT_DEFINE") < output.index("G28")
    assert "G10 ; Firmware retract" in output
    assert "G11 ; Firmware recover" in output
    assert "EXCLUDE_OBJECT_DEFINE" not in render()
    assert "; CHANGE_LAYER\n" in output
    heat = f"M109 S{klipper.nozzle_temperature_c:g}"
    assert heat in output
    assert render_template(
        "M109 S{nozzle_temperature[initial_extruder]} ; [note]",
        klipper,
        0,
        0,
        "start_gcode",
    ) == [f"{heat} ; [note]"]
    tool = 1
    assert render_template("T[initial_no_support_extruder]", klipper, tool, 0, "start_gcode") == [
        f"T{tool}",
    ]
    with pytest.raises(CalibrationError, match=r"error\.template"):
        render(
            replace(
                BASE_SETTINGS,
                start_gcode="{if nozzle_temperature[0] > 200}\nG28\n{endif}",
            ),
        )


@pytest.mark.gcode
def test_gcode_header_identifies_k3d_as_the_external_producer() -> None:
    output = render()
    assert output.startswith("; generated by K3D maximum flowrate calibrator\n")
    # Orca matches even an incidental mention anywhere in a generated comment.
    assert "OrcaSlicer" not in output
    assert "; CONFIG_BLOCK_START" not in output


@pytest.mark.gcode
@pytest.mark.parametrize(("tool_index", "tool_count"), [(0, 1), (0, 2), (1, 2)])
def test_body_selects_tool_only_on_multi_tool_printers(tool_index: int, tool_count: int) -> None:
    plan = make_plan(BASE_SETTINGS, RECTANGULAR_BED)
    full = generate_gcode(
        BASE_SETTINGS,
        plan,
        tool_index=tool_index,
        tool_count=tool_count,
        filament_index=0,
        klipper_object_definition=False,
    )
    body = render_body(
        BASE_SETTINGS,
        plan,
        tool_index=tool_index,
        tool_count=tool_count,
        klipper_object_definition=False,
    )
    assert "G28" not in body
    for output in (full, body):
        assert_tool_selection(output, tool_index if tool_count > 1 else None)


@pytest.mark.orca
@pytest.mark.gcode
def test_workspace_uses_stricter_profile_boundary_and_height(
    bundle: Mock,
    flow_config: dict[str, Any],
) -> None:
    height_key = "extruder_printable_height"
    tool_height, tool_width = 25, 80
    manual_height = 15
    flow_config.update(
        {
            "printable_height": 250,
            height_key: f"nil,{tool_height}",
            "extruder_printable_area": f"0x0,235x0,235x235,0x235#0x0,{tool_width}x0,{tool_width}x235,0x235",
            "bed_exclude_area": "10x10,20x10,20x20,10x20",
        },
    )
    profile = read_snapshot(bundle, filament_index=1)
    assert profile.values["printable_height_mm"] == (tool_height, height_key)
    workspace = resolve_workspace(profile, RECTANGULAR_BED, requested_height_mm=200)
    assert workspace.maximum_z_mm == tool_height
    assert workspace.bed.working_area().max_x <= tool_width
    assert not workspace.bed.contains(Rectangle(12, 12, 18, 18))
    assert resolve_workspace(profile, RECTANGULAR_BED).maximum_z_mm == tool_height
    assert resolve_workspace(profile, RECTANGULAR_BED, manual_height).maximum_z_mm == manual_height
    writer = MotionWriter([], BASE_SETTINGS, workspace)
    writer.move(x=15, y=15, z=4, speed_mm_s=20)  # Legacy keep-out is traversable.
    with pytest.raises(CalibrationError, match=r"error\.motion_xy"):
        writer.move(
            x=19,
            y=15,
            speed_mm_s=20,
            bead=make_plan(BASE_SETTINGS, RECTANGULAR_BED).purge_bead,
        )
    with pytest.raises(CalibrationError, match=r"error\.motion_xy"):
        writer.move(x=tool_width + 1, y=15, speed_mm_s=20)
    with pytest.raises(CalibrationError, match=r"error\.motion_max_z"):
        writer.move(z=tool_height + 0.001, speed_mm_s=20)
    below_rounded_z = replace(workspace, maximum_z_mm=tool_height + 0.0007)
    with pytest.raises(CalibrationError, match=r"error\.motion_max_z"):
        MotionWriter([], BASE_SETTINGS, below_rounded_z).move(z=tool_height + 0.0006, speed_mm_s=20)


VOLUME = "0..2;30x30,40x30,40x40,30x40"


@pytest.mark.orca
@pytest.mark.gcode
@pytest.mark.parametrize(
    "config",
    [
        {"bed_exclude_volumes": VOLUME},
        {
            "bed_exclude_volume_mode": "per_extruder",
            "extruder_bed_exclude_volumes": [
                "",
                VOLUME,
            ],
        },
        {
            "bed_exclude_volume_mode": "toolhead_offset",
            "extruder_offset": "0x0,10x0",
            "bed_exclude_volumes": "0..2;20x30,30x30,30x40,20x40",
        },
    ],
    ids=["shared", "per-extruder", "toolhead-offset"],
)
def test_collision_volume_checks_travel_at_crossed_height(
    bundle: Mock,
    config: dict[str, Any],
) -> None:
    profile = read_snapshot(bundle, filament_index=1)
    workspace = resolve_workspace(
        replace(profile, workspace_config=config),
        RECTANGULAR_BED,
    )
    writer = MotionWriter([], BASE_SETTINGS, workspace)
    writer.move(x=10, y=35, z=1.5, speed_mm_s=200)
    with pytest.raises(CalibrationError, match=r"error\.motion_collision"):
        writer.move(x=60, speed_mm_s=200)
    writer.move(z=3, speed_mm_s=200)
    writer.move(x=60, speed_mm_s=200)
    writer.move(
        x=10,
        z=1.5,
        speed_mm_s=200,
    )  # Descends below 2 mm after clearing the volume.
    with pytest.raises(CalibrationError, match=r"error\.motion_collision"):
        writer.move(x=35, z=2, speed_mm_s=200)


MANUAL_BED = RECTANGULAR_BED.printable_polygon_mm
BED_POINTS = [f"{x}x{y}" for x, y in MANUAL_BED]
BED_TEXT = ",".join(BED_POINTS)
EXCLUSION = ((10, 10), (20, 10), (20, 20), (10, 20))
EXCLUSION_POINTS = [f"{x}x{y}" for x, y in EXCLUSION]
EXCLUSION_PAIRS = [list(point) for point in EXCLUSION]


@pytest.mark.orca
@pytest.mark.parametrize(
    ("field", "raw", "expected"),
    [
        ("bed_polygon", BED_TEXT, MANUAL_BED),
        ("bed_polygon", " " + ", ".join(BED_POINTS) + " ", MANUAL_BED),
        ("bed_polygon", BED_POINTS, MANUAL_BED),
        ("bed_polygon", f'"{BED_TEXT}"', MANUAL_BED),
        ("bed_exclusions", ",".join(EXCLUSION_POINTS), (EXCLUSION,)),
        ("bed_exclusions", EXCLUSION_POINTS, (EXCLUSION,)),
        ("bed_exclusions", [EXCLUSION_PAIRS], (EXCLUSION,)),
        ("bed_exclusions", EXCLUSION_PAIRS, (EXCLUSION,)),
        ("bed_exclusions", [EXCLUSION_POINTS], (EXCLUSION,)),
    ],
    ids=[
        "bed-text",
        "bed-spaced",
        "bed-vector",
        "bed-quoted",
        "exclusion-text",
        "exclusion-vector",
        "exclusion-nested",
        "exclusion-flat",
        "exclusion-nested-vector",
    ],
)
def test_manual_polygon_formats(
    bundle: Mock,
    flow_config: dict[str, Any],
    field: str,
    raw: Any,
    expected: Polygon | tuple[Polygon, ...],
) -> None:
    flow_config["printable_area"] = "0x0,250x0,250x250,0x250"
    resolved = resolve_fields(read_snapshot(bundle).values, {field: raw})
    assert not resolved.errors
    assert resolved.values[field] == expected


@pytest.mark.orca
@pytest.mark.parametrize(
    "excluded",
    [
        "0x0,255x0,255x255,0x255,0x0,2x2,2x253,253x253,253x2,2x2",
        "0x0,3x0,3x420,0x420,0x0,423x0,423x0,423x0,423x0,426x0,426x420,423x420,423x0,0x0,0x0,0x0",
        "0x0,28x0,28x28,0x28,0x28,8x28,8x256,0x256",
        "25x245,25x240,115x240,115x245,208x245,208x240,245x240,245x245,208x245",
        "0x0,16x0,16x13,0x13,0x0,0x0,0x0,0x0,0x13,6x13,6x23,0x23,0x13,0x13,0x13,0x13,"
        "0x387,53x387,53x390,0x390,0x387,0x387,0x397,0x390,338x390,338x384,390x384,"
        "390x390,0x390",
        "0x305,0x302,35x302,35x305,305x305,305x305,305x305,305x20,293x20,293x0,305x0,"
        "305x20,305x305",
    ],
    ids=[
        "anycubic-kobra-3",
        "anycubic-kobra-3-max",
        "bbl",
        "qidi-q1-pro",
        "qidi-x-max-4",
        "qidi-x-plus-4",
    ],
)
def test_profile_accepts_orca_compound_bed_exclusions(
    bundle: Mock,
    flow_config: dict[str, Any],
    excluded: str,
) -> None:
    flow_config["printable_area"] = "0x0,500x0,500x500,0x500"
    flow_config["bed_exclude_area"] = excluded
    resolved = resolve_fields(read_snapshot(bundle).values, {})
    assert not resolved.errors
    exclusions = resolved.values["bed_exclusions"]
    assert isinstance(exclusions, tuple)
    assert len(exclusions) == 1


@pytest.mark.orca
def test_profile_ignores_an_invalid_orca_bed_exclusion(
    bundle: Mock,
    flow_config: dict[str, Any],
) -> None:
    flow_config["bed_exclude_area"] = "0x0,40x40,0x50,50x0"
    resolved = resolve_fields(read_snapshot(bundle).values, {})
    assert not resolved.errors
    assert resolved.values["bed_exclusions"] == ()


@pytest.mark.orca
@pytest.mark.parametrize(
    "raw",
    [
        [[0, 0], [40, 40], [0, 50], [50, 0]],
        "0x0,40x40,0x50,50x0",
    ],
    ids=["coordinates", "orca"],
)
def test_rejects_a_self_crossing_manual_bed(bundle: Mock, raw: list[list[int]] | str) -> None:
    field = "bed_polygon"
    resolved = resolve_fields(read_snapshot(bundle).values, {field: raw})
    assert [(error.field, error.key) for error in resolved.errors] == [(field, "error.polygon")]


@pytest.mark.orca
@pytest.mark.gcode
def test_travel_does_not_cross_a_concave_cutout(bundle: Mock) -> None:
    bed = Bed(
        ((0, 0), (100, 0), (100, 100), (60, 100), (60, 40), (40, 40), (40, 100), (0, 100)),
    )
    workspace = resolve_workspace(read_snapshot(bundle), bed)
    writer = MotionWriter([], BASE_SETTINGS, workspace)
    writer.move(x=20, y=60, z=1, speed_mm_s=200)
    with pytest.raises(CalibrationError, match=r"error\.motion_xy"):
        writer.move(x=80, speed_mm_s=200)
    writer.move(y=30, speed_mm_s=200)
    writer.move(x=80, speed_mm_s=200)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("0", False), ("false", False), ("1", True)],
)
def test_serialized_flags(raw: str, expected: bool) -> None:
    assert orca_boolean(raw) is expected


@pytest.mark.parametrize("enabled", [False, True])
def test_native_boolean_is_preserved(enabled: bool) -> None:
    assert orca_boolean(enabled) is enabled


@pytest.mark.orca
def test_orca_serialization_of_flags_and_machine_code(
    bundle: Mock,
    end_gcode: str,
) -> None:
    end, pin = "END_PRINT", "SET_PIN PIN=LED VALUE=1"
    assert machine_gcode(rf"{end}\n{pin}") == f"{end}\n{pin}"
    message = "Done"
    assert machine_gcode(rf"M117 \"{message}\"\\n") == rf'M117 "{message}"\n'
    values = read_snapshot(bundle).values
    assert values["end_gcode"][0] == end_gcode
    assert values["relative_extrusion"][0] is True
    assert values["firmware_retraction"][0] is False


@pytest.mark.parametrize(
    "raw",
    ["nil", ["nil", 0]],
)
def test_nullable_numbers(raw: str | list[str | int]) -> None:
    assert nullable_number_at(raw, 0) is None


def test_nullable_number_preserves_zero() -> None:
    value = 0
    assert nullable_number_at(f"nil,{value}", 1) == value


@pytest.mark.orca
def test_serialized_nil_retraction_inherits_tool_speed(
    bundle: Mock,
    flow_config: dict[str, Any],
) -> None:
    retract = "retraction_speed"
    recover = "deretraction_speed"
    speed = flow_config[retract][0]
    recovery_speed = flow_config[recover][0]
    snapshot = read_snapshot(bundle)
    assert snapshot.values["retract_speed_mm_s"] == (speed, retract)
    assert snapshot.values["deretract_speed_mm_s"] == (recovery_speed, recover)


@pytest.mark.orca
@pytest.mark.parametrize("index", [-1, 2], ids=["negative", "past-last-tool"])
def test_snapshot_rejects_unavailable_tools(bundle: Mock, index: int) -> None:
    with pytest.raises(CalibrationError) as rejected:
        read_snapshot(bundle, tool_index=index)
    assert rejected.value.key == "error.tool"


@pytest.mark.orca
@pytest.mark.parametrize("index", [-1, 2], ids=["negative", "past-last-filament"])
def test_snapshot_rejects_unavailable_filaments(bundle: Mock, index: int) -> None:
    with pytest.raises(CalibrationError) as rejected:
        read_snapshot(bundle, filament_index=index)
    assert rejected.value.key == "error.filament"


@pytest.mark.orca
def test_snapshot_indexes_tool_and_filament_and_preserves_zero_override(
    bundle: Mock,
    flow_config: dict[str, Any],
    filament_retract_speed_mm_s: int,
) -> None:
    slot = 1
    tool = flow_config["filament_map"][slot] - 1
    diameter = flow_config["nozzle_diameter"][tool]
    bed_temperature = flow_config["textured_plate_temp_initial_layer"][slot]
    length = flow_config["filament_retraction_length"][slot]
    recovery_key = "deretraction_speed"
    recovery = flow_config[recovery_key][tool]
    snapshot = read_snapshot(bundle, filament_index=slot)
    assert snapshot.tool_index == tool
    assert snapshot.filament_tools == tuple(
        mapped_tool - 1 for mapped_tool in flow_config["filament_map"]
    )
    assert snapshot.values["nozzle_diameter_mm"][0] == diameter
    assert snapshot.values["bed_temperature_c"][0] == bed_temperature
    assert snapshot.values["retract_length_mm"][0] == length
    assert snapshot.values["retract_speed_mm_s"] == (
        filament_retract_speed_mm_s,
        "filament_retraction_speed",
    )
    assert snapshot.values["deretract_speed_mm_s"] == (recovery, recovery_key)
    temperature, step = 245, 1.25
    resolved = resolve_fields(
        snapshot.values,
        {"nozzle_temperature_c": str(temperature), "flow_step_mm3_s": str(step).replace(".", ",")},
    )
    values, errors = resolved.values, resolved.errors
    assert errors == []
    assert values["nozzle_temperature_c"] == temperature
    assert values["flow_step_mm3_s"] == step


def test_locale_fallback_and_stable_ui_ids() -> None:
    assert CATALOGS["en"].keys() == CATALOGS["ru"].keys()
    for key in ("tool.select", "tool.select_help", "error.tool", "error.filament"):
        assert key in CATALOGS["en"]
        assert key in CATALOGS["ru"]
    for field in FIELDS:
        assert "field." + field.key in CATALOGS["en"]
        assert "help." + field.key in CATALOGS["en"]
    locale, title = "ru_RU", "Тест"
    translation = read_translation(json.dumps({"locale": locale, "strings": {"title": title}}))
    assert messages(locale, "auto", {translation.locale: translation.strings})["title"] == title
    assert messages("de_DE", "auto", {})["title"] == CATALOGS["en"]["title"]
    with pytest.raises(CalibrationError, match=r"error\.translation"):
        read_translation('{"locale":"ru","strings":{"result.saved":"missing path"}}')


def test_orca_argument_escapes_non_ascii_paths_and_separators() -> None:
    executable = "orca-slicer.exe"
    folder, filename = "Мой стол;1", "job.gcode"
    path = rf"C:\{folder}\{filename}"
    assert orca_argument_list(executable, path) == rf'"{executable}";"C:\\{folder}\\{filename}"'


def test_preview_checks_delivery_and_ignores_window_procedure_result() -> None:
    window, address = 12, 34
    send_message = Mock(return_value=1)
    deliver_copydata(send_message, window, address)
    # A null result pointer ignores the return from Orca's message handler.
    send_message.assert_called_once_with(window, 0x004A, 0, address, 0x0020, 2000, None)
    send_message.return_value = 0
    with pytest.raises(RuntimeError, match="could not deliver"):
        deliver_copydata(send_message, window, address)


RU_APP = "ru_RU"
EN_APP = "en_US"
RU_WEB = "ru-RU"


@pytest.mark.parametrize(
    ("info", "language", "webview", "expected"),
    [
        ({"language": RU_APP}, EN_APP, "en-US", HostLocale(RU_APP, "auto")),
        (RuntimeError("UI thread required"), EN_APP, RU_WEB, HostLocale(EN_APP, "auto")),
        (None, RU_APP, "en-US", HostLocale(RU_APP, "auto")),
        (None, None, RU_WEB, HostLocale(RU_WEB, "auto.webview")),
        (None, None, None, HostLocale("en", "auto.webview")),
    ],
    ids=["app-info", "unavailable", "legacy", "webview", "default"],
)
def test_automatic_language_prefers_orca(
    info: dict[str, str] | RuntimeError | None,
    language: str | None,
    webview: str | None,
    expected: HostLocale,
) -> None:
    host = SimpleNamespace()
    if info is not None:
        host.app_info = (
            Mock(side_effect=info) if isinstance(info, RuntimeError) else Mock(return_value=info)
        )
    if language:
        host.app_language = Mock(return_value=language)
    assert host_locale(host, webview) == expected
