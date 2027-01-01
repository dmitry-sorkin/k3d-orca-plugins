"""Exercise Bambu PA through the packaged Pages and slicing capabilities."""

import json
import sys
from math import pi
from pathlib import Path
from shutil import copyfile
from typing import Any
from unittest.mock import Mock, patch
from zipfile import ZipFile

import orca
import pytest
from check_bambu_pa import check_export
from k3d_kalibrators.common.profiles import read_snapshot
from k3d_kalibrators.max_flowrate.pipeline import MaxFlowratePipeline
from k3d_kalibrators.pressure_advance.ui import controller
from k3d_kalibrators.pressure_advance.ui.page import PressureAdvancePage
from plugin_fixture import View

from tests.gcode import assert_tool_selection, commands
from tests.orca_project import write_plate_maps

pytestmark = pytest.mark.orca
LIMIT = "filament_max_volumetric_speed"
MODEL = "printer_model"
FLOW = "flow"
START = "flow_start_mm3_s"
END = "flow_end_mm3_s"
GENERIC_PLA_LIMIT = 12


@pytest.fixture
def bambu(profile: dict[str, Any]) -> View[PressureAdvancePage]:
    profile.update(
        printer_model="Bambu Lab A1 mini",
        gcode_flavor="marlin",
        curr_bed_type="High Temp Plate",
        extruder_printable_height=[],
        filament_max_volumetric_speed=[GENERIC_PLA_LIMIT],
    )
    view = View(PressureAdvancePage())
    view.send("refresh", webview_locale="en")
    return view


@pytest.mark.parametrize(
    "model",
    [
        "Bambu Lab A1",
        "Bambu Lab P1S",
        "Bambu Lab X1 Carbon",
        "  BAMBU LAB P2S ",
        "Bambu Lab Future",
    ],
)
def test_bambu_is_specific_to_pa_and_survives_renaming(
    bambu: View[PressureAdvancePage],
    host: Mock,
    profile: dict[str, Any],
    model: str,
) -> None:
    bundle = host.preset_bundle.return_value
    profile.update(printer_model=model, gcode_flavor="marlin2")
    state = bambu.send("refresh")
    assert state["values"]["firmware"] == ["bambu", MODEL]
    assert "bambu" in state["firmwares"]
    assert "firmware" not in read_snapshot(bundle).values
    profile[MODEL] = ""
    bundle.current_printer_preset.return_value.name = f"{model} 0.6 nozzle"
    assert bambu.send("refresh")["values"]["firmware"] == ["bambu", "printer_settings_id"]
    profile[MODEL] = "Other"
    values = bambu.send("refresh")["values"]
    assert values["firmware"] == ["marlin", "gcode_flavor"]
    assert START not in values


@pytest.mark.parametrize("locale", ["en", "ru"])
def test_incompatible_flavor_or_manual_firmware_cannot_arm_a_job(
    bambu: View[PressureAdvancePage],
    profile: dict[str, Any],
    storage: Path,
    locale: str,
) -> None:
    profile["gcode_flavor"] = "klipper"
    catalog = bambu.send("refresh", webview_locale=locale)["catalog"]
    for overrides in (dict[str, str](), {"firmware": "marlin"}, {"firmware": "bambu"}):
        result = bambu.send("generate", overrides=overrides, webview_locale=locale)
        assert result["items"] == [{"field": "firmware", "message": catalog["error.firmware"]}]
    assert not (storage / controller.BODY_NAME).exists()


def test_flow_defaults_and_manual_edits(bambu: View[PressureAdvancePage]) -> None:
    result = bambu.send("inspect", overrides={"goal": FLOW})
    assert result["type"] == "samples", result
    assert [face[1] for face in result["secondary"]["rows"]] == [
        7.9,
        9.267,
        10.633,
        GENERIC_PLA_LIMIT,
    ]
    assert bambu.latest("state")["catalog"]["result.bambu_flow_calibration"] in result["notes"]
    low, high = 8, 11
    edited = bambu.send("preview", overrides={"goal": FLOW, START: low, END: high})
    faces = edited["secondary"]["rows"]
    assert (faces[0][1], faces[-1][1]) == (low, high)
    invalid = bambu.send("preview", overrides={"goal": FLOW, START: 5})
    assert invalid["items"][0]["field"] == START
    assert "7.9" in invalid["items"][0]["message"]


@pytest.mark.parametrize("limit", [0, None, "nil", 21])
def test_unset_or_high_limit_keeps_the_standard_end(
    bambu: View[PressureAdvancePage],
    profile: dict[str, Any],
    limit: int | str | None,
) -> None:
    profile[LIMIT] = [limit]
    assert END not in bambu.send("refresh")["values"]


def prepare(view: View[PressureAdvancePage], goal: str) -> Path:
    with (
        patch.object(sys, "platform", "win32"),
        patch.object(controller, "open_in_current_orca") as opened,
    ):
        reply = view.send("generate", overrides={"goal": goal})
    assert reply["type"] == "wizard_done", reply
    return Path(opened.call_args.args[0])


@pytest.mark.gcode
@pytest.mark.parametrize(("goal", "layers"), [("none", 165), (FLOW, 110), ("acceleration", 165)])
def test_bambu_tower_changes_pa_before_the_first_wall_of_each_segment(
    bambu: View[PressureAdvancePage],
    goal: str,
    layers: int,
) -> None:
    model = prepare(bambu, goal)
    body = (model.parent / controller.BODY_NAME).read_text()
    program = commands(body)
    assert_tool_selection(body, None)
    assert "M106 S0" in program
    assert all(not cmd.startswith(("M107", "G28", "SET_PRESSURE_ADVANCE")) for cmd in program)
    slices = body.split("; CHANGE_LAYER\n")[1:]
    assert len(slices) == layers
    assert "; Z_HEIGHT: 33.000" in slices[-1]
    rows = bambu.latest("samples")["rows"]
    assert [row[1] for row in rows] == [f"{i / 100:g}" for i in range(11)]
    for index, layer in enumerate(slices):
        section, offset = divmod(index, layers // len(rows))
        expected: list[str] = []
        if index == 1 or (index and not offset):
            expected = [f"M900 K{rows[section][1]} L1000 M10"]
            assert layer.index(expected[0]) < layer.index("; FEATURE: Outer wall")
        assert [cmd for cmd in commands(layer) if cmd.startswith("M900")] == expected


@pytest.mark.gcode
@pytest.mark.parametrize("tool", [0, 1])
def test_mapped_filament_selects_the_right_bambu_material(
    bambu: View[PressureAdvancePage],
    profile: dict[str, Any],
    host: Mock,
    tool: int,
) -> None:
    slot = 2
    mapping = [2 - tool, 2 - tool, tool + 1]
    host.preset_bundle.return_value.current_filament_preset_names.return_value = ["A", "B", "C"]
    profile.update(
        printer_model="Bambu Lab H2D",
        filament_map=mapping,
        nozzle_diameter=[0.6, 0.6],
        filament_flow_ratio=[1, 1, 0.98],
        filament_max_volumetric_speed=[8, 9, GENERIC_PLA_LIMIT],
    )
    nozzle = 0.4
    profile["nozzle_diameter"][tool] = nozzle
    state = bambu.send("select_filament", filament=slot)
    assert state["nozzle_diameter_mm"] == nozzle
    assert state["values"][END] == [GENERIC_PLA_LIMIT, LIMIT]
    assert state["values"][START][0] == 7.9
    model = prepare(bambu, FLOW)
    with ZipFile(model) as archive:
        settings = archive.read("Metadata/model_settings.config").decode()
    assert f'key="extruder" value="{slot + 1}"' in settings
    body = (model.parent / controller.BODY_NAME).read_text()
    assert_tool_selection(body, slot)


@pytest.mark.gcode
def test_single_extruder_bambu_selects_the_chosen_filament(
    bambu: View[PressureAdvancePage],
    profile: dict[str, Any],
    host: Mock,
) -> None:
    names = ["PLA", "PETG", "ABS"]
    host.preset_bundle.return_value.current_filament_preset_names.return_value = names
    profile.update(
        printer_model="Bambu Lab A1 mini",
        filament_map=[1, 1, 1],
        nozzle_diameter=[0.4],
        nozzle_temperature_initial_layer=[210, 230, 250],
    )
    selected_filament = 2
    state = bambu.send("select_filament", filament=selected_filament)
    assert state["tool_count"] == 1
    assert state["tool_index"] == 0
    assert state["filament_index"] == selected_filament
    assert state["filament_name"] == names[selected_filament]
    model = prepare(bambu, FLOW)
    body = (model.parent / controller.BODY_NAME).read_text()
    assert_tool_selection(body, selected_filament)


@pytest.mark.gcode
def test_h2d_reads_the_active_plate_filament_map(
    bambu: View[PressureAdvancePage],
    profile: dict[str, Any],
    host: Mock,
    tmp_path: Path,
) -> None:
    bundle = host.preset_bundle.return_value
    names = ["PPA-GF", "H2D PLA", "ABS"]
    bundle.current_filament_preset_names.return_value = names
    profile.update(
        printer_model="Bambu Lab H2D",
        filament_map=[1, 1, 1],
        nozzle_diameter=[0.4, 0.6],
        extruder_printable_height=[250, 250],
        filament_max_volumetric_speed=[8, 36, 35],
    )
    host.model.return_value.current_plate_index.return_value = 0
    saved = write_plate_maps(tmp_path / "saved.3mf", {0: "2 2 2"})
    host.plater.return_value.project_path.return_value = str(saved)
    host.plater.return_value.is_project_dirty.return_value = False
    project = write_plate_maps(tmp_path / "project.3mf", {0: "1 2 1"})

    def export_project(path: str) -> None:
        copyfile(project, Path(path))

    host.plater.return_value.export_3mf_copy.side_effect = export_project

    state = bambu.send("refresh", reload_plate_map=True, webview_locale="en")
    assert state["filament_tools"] == [0, 1, 0]
    assert state["tool_count"] == 2

    state = bambu.send("select_filament", filament=1, webview_locale="en")
    assert state["tool_index"] == 1
    assert state["nozzle_diameter_mm"] == 0.6

    write_plate_maps(project, {0: "1 1 2"})
    changed = bambu.send("refresh", reload_plate_map=True, webview_locale="en")
    assert changed["filament_tools"] == [0, 0, 1]
    assert changed["tool_index"] == 0

    write_plate_maps(project, {0: "1 2 1"})
    state = bambu.send("refresh", reload_plate_map=True, webview_locale="en")
    assert state["tool_index"] == 1

    model = prepare(bambu, FLOW)
    body = (model.parent / controller.BODY_NAME).read_text(encoding="utf-8")
    target = json.loads(body.splitlines()[1].removeprefix("; K3D slice target: "))
    assert target["filament_slot"] == 2
    assert target["tool"] == 2


@pytest.mark.gcode
def test_final_slice_must_agree_with_the_pa_tool_and_placeholder(
    bambu: View[PressureAdvancePage],
    profile: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool = 1
    nozzle = 0.4
    mapping = tool + 1
    profile.update(
        printer_model="Bambu Lab H2C",
        nozzle_diameter=[nozzle, nozzle],
        filament_map=[mapping],
    )
    state = bambu.send("select_filament", filament=0)
    model = prepare(bambu, FLOW)
    assert bambu.last["hint"] == state["catalog"]["wizard.bambu.hint"]
    body = model.parent / controller.BODY_NAME
    path = tmp_path / "plate_1.gcode"
    slot = 1
    header = f"; filament: {slot}\n; filament_map = {mapping}\n; printer_model = {profile[MODEL]}\n"
    filament = state["filament_name"]
    limit_line = f"; {LIMIT} = {GENERIC_PLA_LIMIT}\n"
    height = 33
    height_line = f"; max_z_height: {height:.2f}\n"
    header += limit_line + height_line
    header += f'; nozzle_diameter = {nozzle},{nozzle}\n; filament_settings_id = "{filament}"\n'
    start = "; EXECUTABLE_BLOCK_START\nG28\nT0 H-1\n"
    end = "; FEATURE: Custom\nG1 Z33.4\nM104 S0\n; EXECUTABLE_BLOCK_END\n"
    sliced = f"; CHANGE_LAYER\n; printing object {model.name} id:0 copy 0\nG1 X1\n"
    original = header + start + sliced + end
    ctx = Mock(step=orca.slicing.Step.psGCodePostProcess, gcode_path=str(path))
    pipeline = MaxFlowratePipeline()
    monkeypatch.setattr(orca, "PluginResult", Mock(), raising=False)
    failure = Mock()
    monkeypatch.setattr(orca.ExecutionResult, "failure", failure, raising=False)
    for invalid in (
        original.replace(f"filament_map = {mapping}", "filament_map = 1"),
        original.replace(f"filament: {slot}", "filament: 2"),
        original.replace(model.name, "Cube"),
        original.replace(height_line, "; max_z_height: 1.00\n"),
        original.replace(height_line, ""),
        original.replace(limit_line, ""),
        original.replace(limit_line, f"; {LIMIT} = 8\n"),
        original.replace(profile[MODEL], "Another printer"),
        original.replace(f"{nozzle},{nozzle}", f"{nozzle},0.6"),
        original.replace(filament, "PETG"),
        original.replace(sliced, sliced + sliced.replace("copy 0", "copy 1")),
        original.replace(header, ""),
        original.replace(end, ""),
    ):
        path.write_text(invalid)
        assert pipeline.execute(ctx) == failure.return_value
        assert path.read_text() == invalid
        assert body.is_file()
    path.write_text(original)
    summary = header.replace(height_line, f"; max_z_height: {height:.3f}\n")
    expected = summary + start + body.read_text() + end
    pipeline.execute(ctx)
    assert path.read_text() == expected
    assert not body.exists()
    assert pipeline.execute(ctx) == orca.ExecutionResult.success()
    assert path.read_text() == expected

    # A new Slice plate regenerates the unmodified placeholder after consuming the job.
    path.write_text(original)
    assert pipeline.execute(ctx) == failure.return_value
    assert path.read_text() == original
    assert not body.exists()
    for regular in (
        original.replace(model.name, "Cube"),
        original.replace(model.name, "k3d_pa_bracket.3mf"),
        original.replace(profile[MODEL], "Another printer"),
    ):
        path.write_text(regular)
        assert pipeline.execute(ctx) == orca.ExecutionResult.success()
        assert path.read_text() == regular


@pytest.mark.parametrize(
    ("nozzle", "limit"),
    [(0.2, 1.6), (0.4, GENERIC_PLA_LIMIT), (0.6, GENERIC_PLA_LIMIT), (0.8, GENERIC_PLA_LIMIT)],
)
def test_stock_nozzle_defaults_give_four_distinct_feasible_faces(
    bambu: View[PressureAdvancePage],
    profile: dict[str, Any],
    nozzle: float,
    limit: float,
) -> None:
    profile.update(nozzle_diameter=[nozzle], filament_max_volumetric_speed=[limit])
    result = bambu.send("inspect", overrides={"goal": FLOW})
    assert result["type"] == "samples", result
    faces = result["secondary"]["rows"]
    flows = [row[1] for row in faces]
    assert len(set(flows)) == 4
    assert min(flows) >= 1
    assert max(flows) == limit
    assert not result["warnings"]
    assert all(row[3] - row[2] >= 20 for row in faces)
    basic = bambu.send("inspect", overrides={"goal": "none"})
    assert basic["type"] == "samples", basic
    assert not basic["warnings"]
    height = min(0.3, nozzle * 0.5)
    width = nozzle * 1.05
    area = (width - height) * height + pi * height**2 / 4
    ratio = profile["filament_flow_ratio"][0]
    assert all(row[3] * area * ratio <= limit for row in basic["secondary"]["rows"])


@pytest.mark.parametrize("locale", ["en", "ru"])
def test_a2l_manual_flow_requires_confirmation_for_the_current_plan(
    bambu: View[PressureAdvancePage],
    profile: dict[str, Any],
    storage: Path,
    locale: str,
) -> None:
    profile[MODEL] = "Bambu Lab A2L"
    catalog = bambu.send("refresh", webview_locale=locale)["catalog"]
    low, high = 15, 25
    overrides = {"goal": FLOW, START: low, END: high}
    warning = catalog["result.bambu_flow_limit"].format(peak=high, limit=GENERIC_PLA_LIMIT)
    result = bambu.send("preview", overrides=overrides, webview_locale=locale)
    assert result["warnings"] == [warning]
    assert result["requires_confirmation"]
    job = storage / controller.BODY_NAME
    with (
        patch.object(sys, "platform", "win32"),
        patch.object(controller, "open_in_current_orca") as opened,
    ):
        review = bambu.send("generate", overrides=overrides, webview_locale=locale)
        assert not job.exists()
        assert review["warnings"] == [warning]
        accepted = review["plan_id"]
        profile[LIMIT] = [10]
        changed = bambu.send("generate", overrides=overrides, accepted_plan_id=accepted)
        assert changed["type"] == "samples"
        assert changed["plan_id"] != accepted
        assert not job.exists()
        opened.assert_not_called()
        reply = bambu.send("generate", overrides=overrides, accepted_plan_id=changed["plan_id"])
        assert reply["type"] == "wizard_done"
        opened.assert_called_once()
    assert f"fast flow {high:.3f}" in job.read_text()


@pytest.mark.parametrize("goal", ["none", "acceleration", FLOW])
def test_bambu_warning_uses_selected_material_and_peak_wall_flow(
    bambu: View[PressureAdvancePage],
    profile: dict[str, Any],
    goal: str,
) -> None:
    profile.update(filament_max_volumetric_speed=[21], printer_model="Bambu Lab P1P")
    overrides = {"goal": goal, "fast_speed_mm_s": 320, START: 25, END: 15}
    result = bambu.send("inspect", overrides=overrides)
    assert result["type"] == "samples", result
    assert result["requires_confirmation"]
    profile[LIMIT] = [0]
    assert not bambu.send("inspect", overrides=overrides)["warnings"]


def test_missing_hidden_plate_setting_identifies_its_field(
    bambu: View[PressureAdvancePage],
    profile: dict[str, Any],
) -> None:
    profile.pop("curr_bed_type")
    catalog = bambu.send("refresh")["catalog"]
    response = bambu.send("preview")
    field = "bed_temperature_c"
    assert response["items"][0]["field"] == field
    assert catalog[f"field.{field}"] in response["items"][0]["message"]


@pytest.mark.gcode
def test_export_checker_reads_sliced_archives_and_rejects_a_placeholder_or_bad_commands(
    bambu: View[PressureAdvancePage],
    tmp_path: Path,
    profile: dict[str, Any],
) -> None:
    model = prepare(bambu, FLOW)
    with pytest.raises(ValueError, match="one sliced plate"):
        check_export(model)
    body = (model.parent / controller.BODY_NAME).read_text()
    layers, height, slot = 110, 33, 1
    state = bambu.latest("state")
    printer = profile[MODEL]
    material = state["filament_name"]
    program = (
        f"; total layer number: {layers}\n; max_z_height: {height}\n; filament: {slot}\n"
        f"; filament_map = {slot}\n; nozzle_diameter = 0.4\n; printer_model = {printer}\n"
        f"; {LIMIT} = {GENERIC_PLA_LIMIT}\n"
        f'; filament_settings_id = "{material}"\n; EXECUTABLE_BLOCK_START\nG28\n'
        + body
        + "; FEATURE: Custom\nM104 S0\n; EXECUTABLE_BLOCK_END\n"
    )
    archive = tmp_path / "export.gcode.3mf"
    with ZipFile(archive, "w") as sliced:
        sliced.writestr("Metadata/plate_1.gcode", program)
    result = check_export(archive)
    assert f"{layers} layers" in result
    assert f"{height:.3f} mm" in result
    gcode = tmp_path / "export.gcode"
    gcode.write_text(program)
    assert check_export(gcode) == result
    assert "WARNING" not in result
    peak = 25
    gcode.write_text(program.replace(f"fast flow {GENERIC_PLA_LIMIT:.3f}", f"fast flow {peak:.3f}"))
    notice = check_export(gcode)
    assert (
        "WARNING" in notice and f"{peak} mm³/s" in notice and f"{GENERIC_PLA_LIMIT} mm³/s" in notice
    )
    command = "M900 K0.01 L1000 M10"
    for altered in (
        program.replace("Z3.300 F", "Z1.300 F"),
        program.replace(f"printer_model = {printer}", "printer_model = Bambu Lab P1S"),
        program.replace(f'filament_settings_id = "{material}"', 'filament_settings_id = "PETG"'),
        program.replace(f"{LIMIT} = {GENERIC_PLA_LIMIT}", f"{LIMIT} = 8"),
        program.replace(command, "M900 K0.01"),
        program.replace(command, f"{command}\n{command}"),
        program.replace(f"filament_map = {slot}", "filament_map = 2"),
        program.replace(f"max_z_height: {height}", "max_z_height: 1"),
        program.replace("; EXECUTABLE_BLOCK_END", ""),
    ):
        gcode.write_text(altered)
        with pytest.raises(ValueError):
            check_export(gcode)
