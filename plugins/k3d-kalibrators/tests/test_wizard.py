"""Orca wizard publishing, live checks and deferred macOS imports."""

import re
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import orca
import pytest
from k3d_kalibrators.common import preview
from k3d_kalibrators.common.placeholder import write_placeholder
from k3d_kalibrators.common.slicer import splice
from k3d_kalibrators.max_flowrate.ui.page import MaxFlowratePage
from k3d_kalibrators.pressure_advance.ui import controller
from k3d_kalibrators.pressure_advance.ui.page import PressureAdvancePage
from k3d_kalibrators.retraction.ui import controller as retraction_controller
from k3d_kalibrators.retraction.ui.page import RetractionPage
from k3d_kalibrators.ui.router import CalibratorsPage
from plugin_fixture import View

pytestmark = [
    pytest.mark.orca,
    pytest.mark.usefixtures("profile"),
]

GENERATION = {"type": "generate", "webview_locale": "ru-RU", "overrides": {"bed_temperature_c": 60}}


@pytest.fixture(params=[MaxFlowratePage, PressureAdvancePage, RetractionPage])
def wizard(
    request: pytest.FixtureRequest,
) -> View[MaxFlowratePage | PressureAdvancePage | RetractionPage]:
    return View(request.param())


def test_filament_count_check_tracks_material_slots(
    wizard: View[MaxFlowratePage | PressureAdvancePage],
    profile: dict[str, Any],
    host: Mock,
) -> None:
    bundle = host.preset_bundle.return_value
    bundle.current_filament_preset_names.return_value = ["PLA", "PETG", "ABS", "TPU"]
    profile.update(
        nozzle_diameter=[0.4],
        filament_map=[1, 1, 1, 1],
        extruder_printable_height=[],
    )
    assert wizard.send("filament_count") == {"type": "filament_count", "ok": True}
    state = wizard.send("refresh")
    assert state["type"] == "state"
    assert state["tool_count"] == 1
    assert state["multiple_filaments"] is True
    assert wizard.send("filament_count") == {"type": "filament_count", "ok": True}
    bundle.current_filament_preset_names.return_value = ["PLA", "PETG"]
    assert wizard.send("filament_count") == {"type": "filament_count", "ok": False}
    state = wizard.send("refresh")
    assert state["type"] == "state"
    assert state["multiple_filaments"] is True
    assert wizard.send("filament_count") == {"type": "filament_count", "ok": True}


@pytest.fixture(params=[MaxFlowratePage, PressureAdvancePage, RetractionPage])
def calibrator_view(
    request: pytest.FixtureRequest,
) -> View[MaxFlowratePage | PressureAdvancePage | RetractionPage]:
    return View(request.param())


def test_filament_selection_uses_its_mapped_tool(
    calibrator_view: View[MaxFlowratePage | PressureAdvancePage | RetractionPage],
    profile: dict[str, Any],
    host: Mock,
) -> None:
    bundle = host.preset_bundle.return_value
    names = ["PLA", "PETG", "ABS"]
    temperatures = [210, 230, 250]
    diameters = [0.4, 0.6]
    mapping = [1, 2, 1]
    expected_tools = [tool - 1 for tool in mapping]
    bundle.current_filament_preset_names.return_value = names
    profile.update(
        nozzle_diameter=diameters,
        filament_map=mapping,
        extruder_printable_height=[250, 250],
        nozzle_temperature_initial_layer=temperatures,
    )
    state = calibrator_view.send("refresh", webview_locale="en")
    assert state["type"] == "state"
    assert state["filament_count"] == len(names)
    assert state["filament_names"] == names
    assert state["filament_tools"] == expected_tools
    assert state["tool_count"] == len(diameters)
    assert state["filament_index"] == 0
    assert state["tool_index"] == 0

    selected_filament = 1
    state = calibrator_view.send(
        "select_filament",
        filament=selected_filament,
        webview_locale="en",
    )
    expected_tool = mapping[selected_filament] - 1
    assert state["type"] == "state"
    assert state["filament_index"] == selected_filament
    assert state["filament_name"] == names[selected_filament]
    assert state["tool_index"] == expected_tool
    assert state["nozzle_diameter_mm"] == diameters[expected_tool]
    assert state["values"]["nozzle_temperature_c"][0] == temperatures[selected_filament]


@pytest.mark.parametrize("step", ["plate", "pipeline"])
@pytest.mark.parametrize(
    ("condition", "ready"),
    [("ready", True), ("blocked", False), ("unavailable", False)],
)
def test_wizard_checks(
    wizard: View[MaxFlowratePage | PressureAdvancePage],
    host: Mock,
    profile: dict[str, Any],
    step: str,
    condition: str,
    ready: bool,
) -> None:
    token = 23
    host_error = "busy"
    if condition == "blocked":
        if step == "plate":
            host.model.return_value.objects.return_value = [SimpleNamespace(name="part.3mf")]
        else:
            profile["slicing_pipeline_plugin"] = ["Other step"]
    elif condition == "unavailable":
        source = host.model if step == "plate" else host.preset_bundle
        source.side_effect = RuntimeError(host_error)
    reply = wizard.send(f"check_{step}", check_token=token)
    assert reply["type"] == "wizard_check"
    assert reply["check_token"] == token
    assert reply["step"] == step
    assert reply["ok"] is ready
    assert bool(reply["hint"]) is not ready
    if condition == "unavailable":
        assert host_error in reply["hint"]


@pytest.fixture
def pa_view() -> View[PressureAdvancePage]:
    view = View(PressureAdvancePage())
    view.send("resume", webview_locale="ru-RU")
    return view


def test_pa_profile(pa_view: View[PressureAdvancePage], profile: dict[str, Any]) -> None:
    state = pa_view.latest("state")
    assert "Pressure Advance" in state["catalog"]["title"]
    values = state["values"]
    assert values["nozzle_temperature_c"][0] == profile["nozzle_temperature_initial_layer"][0]
    assert values["acceleration_mm_s2"] == [3000, "outer_wall_acceleration"]
    assert values["flow_percent"] == [98, "filament_flow_ratio"]
    fan_key = "fan_max_speed"
    assert values["fan_percent"] == [profile[fan_key][0], fan_key]


@pytest.mark.parametrize("step", ["plate", "pipeline"])
def test_publish_rechecks_current_project(
    pa_view: View[PressureAdvancePage],
    host: Mock,
    profile: dict[str, Any],
    storage: Path,
    step: str,
) -> None:
    if step == "plate":
        host.model.return_value.objects.return_value = [SimpleNamespace()]
    else:
        profile["slicing_pipeline_plugin"] = ["VOSTOK Fast Tool Swaps"]
    with (
        patch.object(sys, "platform", "win32"),
        patch.object(controller, "open_in_current_orca") as opened,
    ):
        pa_view.page.on_message(GENERATION)
    assert pa_view.last["type"] == "wizard_check"
    assert pa_view.last["step"] == step
    assert not pa_view.last["ok"]
    opened.assert_not_called()
    assert not list(storage.rglob("*.3mf"))
    assert not list(storage.rglob("*.gcode"))


def prepare_placeholder(
    pa_view: View[PressureAdvancePage],
    overrides: dict[str, float],
) -> Path:
    with (
        patch.object(sys, "platform", "win32"),
        patch.object(controller, "open_in_current_orca") as opened,
    ):
        message = GENERATION | {"overrides": {"bed_temperature_c": 60, **overrides}}
        pa_view.page.on_message(message)
        if pa_view.last.get("plan_id"):
            pa_view.page.on_message(message | {"accepted_plan_id": pa_view.last["plan_id"]})
        assert pa_view.last["type"] == "wizard_done"
        opened.assert_called_once()
        return Path(opened.call_args.args[0])


@pytest.fixture
def prepared(pa_view: View[PressureAdvancePage]) -> Path:
    return prepare_placeholder(pa_view, {})


def placeholder_height(path: Path) -> float:
    with ZipFile(path) as archive:
        model = ET.fromstring(archive.read("3D/3dmodel.model"))  # noqa: S314 - local test output
    return max(float(v.attrib["z"]) for v in model.findall(".//{*}vertex"))


@pytest.mark.gcode
def test_pa_placeholder_and_body(prepared: Path, pa_view: View[PressureAdvancePage]) -> None:
    assert re.fullmatch(
        r"k3d_pa_[0-9.]+-[0-9.]+_d[0-9.]+(\.x)?(_(accel|flowrate|smoothing)_[0-9.]+-[0-9.]+)?\.3mf",
        prepared.name,
    )
    body_path = prepared.parent / controller.BODY_NAME
    body = body_path.read_text(encoding="utf-8")
    assert "SET_PRESSURE_ADVANCE" in body
    assert "; generated by K3D PA Calibrator" in body
    assert "EXECUTABLE_BLOCK" not in body
    layer_heights = re.findall(r"^; Z_HEIGHT: ([0-9.]+)", body, re.MULTILINE)
    assert placeholder_height(prepared) == float(layer_heights[-1])
    assert pa_view.send("preparation_status") == {"type": "preparation", "prepared": True}
    assert pa_view.send("reset_preparation") == {"type": "preparation", "prepared": False}
    assert not body_path.exists()


@pytest.fixture
def retraction_view() -> View[RetractionPage]:
    view = View(RetractionPage())
    view.send("resume", webview_locale="ru-RU")
    return view


def prepare_retraction_placeholder(
    retraction_view: View[RetractionPage],
    overrides: dict[str, float],
) -> Path:
    with (
        patch.object(sys, "platform", "win32"),
        patch.object(retraction_controller, "open_in_current_orca") as opened,
    ):
        message = GENERATION | {
            "overrides": {**GENERATION["overrides"], **overrides},
        }
        retraction_view.page.on_message(message)
        if retraction_view.last.get("plan_id"):
            retraction_view.page.on_message(
                message | {"accepted_plan_id": retraction_view.last["plan_id"]},
            )
        assert retraction_view.last["type"] == "wizard_done"
        opened.assert_called_once()
        return Path(opened.call_args.args[0])


@pytest.mark.gcode
def test_retraction_placeholder_and_body(
    retraction_view: View[RetractionPage],
) -> None:
    placeholder = prepare_retraction_placeholder(retraction_view, {})
    assert re.fullmatch(
        r"k3d_rct_[0-9.]+-[0-9.]+mm_[0-9.]+-[0-9.]+mms_x[0-9]+\.3mf",
        placeholder.name,
    )
    body_path = placeholder.parent / retraction_controller.BODY_NAME
    body = body_path.read_text(encoding="utf-8")
    assert "; generated by K3D Retraction calibrator" in body
    assert "EXECUTABLE_BLOCK" not in body
    assert "G28" not in body
    assert retraction_view.send("preparation_status") == {
        "type": "preparation",
        "prepared": True,
    }
    assert retraction_view.send("reset_preparation") == {
        "type": "preparation",
        "prepared": False,
    }
    assert not body_path.exists()


@pytest.mark.gcode
def test_retraction_body_selects_the_mapped_tool(
    retraction_view: View[RetractionPage],
    profile: dict[str, Any],
    host: Mock,
) -> None:
    bundle = host.preset_bundle.return_value
    names = ["PLA", "PETG", "ABS"]
    mapping = [1, 2, 1]
    bundle.current_filament_preset_names.return_value = names
    profile.update(
        nozzle_diameter=[0.4, 0.6],
        filament_map=mapping,
        extruder_printable_height=[250, 250],
    )
    retraction_view.send("refresh", webview_locale="ru-RU")
    selected_filament = 1
    expected_tool = mapping[selected_filament] - 1
    state = retraction_view.send(
        "select_filament",
        filament=selected_filament,
        webview_locale="ru-RU",
    )
    assert state["tool_count"] == len(set(mapping))
    assert state["tool_index"] == expected_tool
    placeholder = prepare_retraction_placeholder(retraction_view, {})
    body_path = placeholder.parent / retraction_controller.BODY_NAME
    body = body_path.read_text(encoding="utf-8")
    assert f"T{expected_tool} ; Select the calibration tool" in body
    assert "T0 ; Select the calibration tool" not in body


@pytest.mark.gcode
def test_retraction_tool_follows_the_final_filament_map(
    retraction_view: View[RetractionPage],
    profile: dict[str, Any],
    host: Mock,
) -> None:
    bundle = host.preset_bundle.return_value
    names = ["PLA", "PETG", "ABS", "TPU"]
    bundle.current_filament_preset_names.return_value = names
    profile.update(
        nozzle_diameter=[0.4, 0.4, 0.4, 0.4],
        filament_map=[1, 1, 1, 1],
        extruder_printable_height=[250, 250, 250, 250],
    )
    retraction_view.send("refresh", webview_locale="ru-RU")
    selected_filament = 3
    state = retraction_view.send(
        "select_filament",
        filament=selected_filament,
        webview_locale="ru-RU",
    )
    assert state["tool_index"] == 0
    placeholder = prepare_retraction_placeholder(retraction_view, {})
    body_path = placeholder.parent / retraction_controller.BODY_NAME
    body = body_path.read_text(encoding="utf-8")
    assert "T0 ; Select the calibration tool" in body
    exported = (
        "; HEADER_BLOCK_START\n"
        "; EXECUTABLE_BLOCK_START\n"
        "T3\n"
        ";LAYER_CHANGE\n"
        ";Z:0.200\n"
        "G1 X1 Y1 E0.1\n"
        ";TYPE:Custom\n"
        "PRINT_END\n"
        "; EXECUTABLE_BLOCK_END\n"
        "; CONFIG_BLOCK_START\n"
        "; filament_map = 1,1,1,4\n"
        "; CONFIG_BLOCK_END\n"
    )
    spliced = splice(exported, body)
    assert "T3 ; Select the calibration tool" in spliced
    assert "T0 ; Select the calibration tool" not in spliced
    assert "; K3D filament slot:" not in spliced


def test_retraction_result_table_lists_segments_top_to_bottom(
    retraction_view: View[RetractionPage],
) -> None:
    result = retraction_view.send(
        "inspect",
        webview_locale="ru-RU",
        overrides={"bed_temperature_c": GENERATION["overrides"]["bed_temperature_c"]},
    )
    rows = result["rows"]
    assert [row[0] for row in rows] == list(range(len(rows), 0, -1))
    assert [row[1] for row in rows] == sorted((row[1] for row in rows), reverse=True)


@pytest.mark.parametrize(
    ("layers", "overrides", "height"),
    [
        ({"layer_height": 0.28}, {}, 25.4),
        ({"layer_height": [], "z_offset": 0.15}, {"segment_height_mm": 2.37}, 20.25),
    ],
    ids=["round-up-to-process-layer", "fallback-excludes-z-offset"],
)
def test_retraction_placeholder_height(
    retraction_view: View[RetractionPage],
    profile: dict[str, Any],
    layers: dict[str, Any],
    overrides: dict[str, float],
    height: float,
) -> None:
    profile.update(layers, initial_layer_print_height=0.2)
    path = prepare_retraction_placeholder(retraction_view, overrides)
    assert placeholder_height(path) == pytest.approx(height, abs=5e-8)


@pytest.mark.parametrize(
    ("changes", "expected_warning"),
    [
        ({"retract_speed_top_mm_s": "70"}, True),
        ({"retract_speed_top_mm_s": "30"}, False),
        ({"retract_length_top_mm": "1.0", "retract_speed_top_mm_s": "75"}, False),
    ],
    ids=["both-changing", "speed-constant", "length-constant"],
)
def test_retraction_recommends_separate_length_and_speed(
    retraction_view: View[RetractionPage],
    changes: dict[str, str],
    expected_warning: bool,
) -> None:
    overrides = {
        "bed_temperature_c": GENERATION["overrides"]["bed_temperature_c"],
        **changes,
    }
    result = retraction_view.send(
        "preview",
        webview_locale="ru-RU",
        overrides=overrides,
    )
    assert result["type"] == "samples"
    warning = retraction_view.latest("state")["catalog"]["warning.separate_length_speed"]
    assert result["warnings"] == ([warning] if expected_warning else [])
    assert result["requires_confirmation"] is False


@pytest.mark.parametrize(
    ("layers", "overrides", "height"),
    [
        ({"layer_height": 0.28}, {}, 33.24),
        ({"layer_height": [], "z_offset": 0.15}, {"segment_height_mm": 2.37}, 24.2),
    ],
    ids=["round-up-to-process-layer", "fallback-excludes-z-offset"],
)
def test_pa_placeholder_height(
    pa_view: View[PressureAdvancePage],
    profile: dict[str, Any],
    layers: dict[str, Any],
    overrides: dict[str, float],
    height: float,
) -> None:
    profile.update(layers, initial_layer_print_height=0.2)
    path = prepare_placeholder(pa_view, overrides)
    assert placeholder_height(path) == pytest.approx(height, abs=5e-8)


FLOW_START, FLOW_END = 10, 20
ACCELERATION = "acceleration"


@pytest.mark.parametrize(
    ("goal", "extra", "expected"),
    [
        ("none", [], ["0.04"]),
        ("smooth_time", [], ["0.02, 0.03, 0.04, 0.05"]),
        (ACCELERATION, [ACCELERATION], ["0.04", "1000, 4000, 7000, 10000"]),
        ("flow", ["goal_flow"], ["0.04", f"{FLOW_START}, 13.333, 16.667, {FLOW_END}"]),
    ],
)
def test_pa_result_columns(
    pa_view: View[PressureAdvancePage],
    goal: str,
    extra: list[str],
    expected: list[str],
) -> None:
    overrides = {"goal": goal, "bed_temperature_c": 60}
    if goal == "flow":
        overrides.update(flow_start_mm3_s=FLOW_START, flow_end_mm3_s=FLOW_END)
    result = pa_view.send("inspect", webview_locale="ru-RU", overrides=overrides)
    assert result["columns"] == ["segment", "pa", "smooth_time", *extra, "height"]
    assert result["rows"][0][2:-1] == expected
    assert len(result["rows"]) == 11
    assert len(result["secondary"]["rows"]) == 4
    if goal == "none":
        assert result["rows"][0][-1] == "0.4–3"
        assert result["rows"][-1][-1] == "30.2–33"


def test_pa_reachable_speed(pa_view: View[PressureAdvancePage], profile: dict[str, Any]) -> None:
    x_limit = 90
    profile["machine_max_speed_x"] = [x_limit, 30]
    result = pa_view.send("inspect", webview_locale="ru-RU", overrides={"bed_temperature_c": 60})
    assert result["secondary"]["columns"][-1] == "reachable_speed"
    assert [face[-1] for face in result["secondary"]["rows"]] == [x_limit, 100, x_limit, 100]
    assert any("расчётного пика" in note for note in result["notes"])


def model(path: Path, slot: int = 1) -> SimpleNamespace:
    return SimpleNamespace(
        name=path.name,
        input_file=str(path),
        instance_count=lambda: 1,
        volume_count=lambda: 1,
        volume=Mock(return_value=SimpleNamespace(extruder_id=lambda: slot)),
    )


AUTOMATIC_VERSION = "2.5.3"


@pytest.fixture
def mac_import(host: Mock, monkeypatch: pytest.MonkeyPatch) -> Mock:
    monkeypatch.setattr(sys, "platform", "darwin")
    host.app_info.return_value = {"mode": "editor", "version": AUTOMATIC_VERSION}
    send = Mock()
    monkeypatch.setattr(preview, "_send_macos_message", send)
    monkeypatch.setattr(
        preview.subprocess,
        "Popen",
        Mock(side_effect=AssertionError("unexpected external process")),
    )
    return send


@pytest.mark.parametrize("version", [AUTOMATIC_VERSION, "2.5.2"], ids=["automatic", "manual"])
def test_matching_import_arms_original_plan_once(
    prepared: Path,
    pa_view: View[PressureAdvancePage],
    mac_import: Mock,
    host: Mock,
    version: str,
) -> None:
    path = prepared.parent / controller.BODY_NAME
    body = path.read_bytes()
    host.app_info.return_value["version"] = version
    pa_view.page.on_message(GENERATION)
    mac_import.assert_not_called()
    assert path.read_bytes() == body
    pa_view.send("reset_preparation")
    pa_view.page.on_message(GENERATION)
    if version == AUTOMATIC_VERSION:
        mac_import.assert_called_once_with(preview.orca_argument_list("OrcaSlicer", str(prepared)))
    else:
        mac_import.assert_not_called()
    assert pa_view.last["waiting"]
    assert pa_view.last["hint"] == str(prepared)
    assert not path.exists()
    pa_view.page.on_message(GENERATION)
    assert pa_view.last["type"] == "errors"
    assert mac_import.call_count == int(version == AUTOMATIC_VERSION)
    host.model.return_value.objects.return_value = [model(prepared)]
    pa_view.page.on_lifecycle_event(orca.LifecycleEvent.ObjectAdded, None)
    assert pa_view.last["type"] == "wizard_done"
    assert path.read_bytes() == body
    pa_view.send("reset_preparation")
    pa_view.page.on_lifecycle_event(orca.LifecycleEvent.ObjectAdded, None)
    assert not path.exists()


@pytest.mark.parametrize(
    ("file", "slot", "count", "changes"),
    [
        (False, 1, 1, {}),
        (True, 2, 1, {}),
        (True, 1, 1, {"slicing_pipeline_plugin": []}),
        (True, 1, 1, {"nozzle_diameter": [0.6]}),
        (True, 1, 2, {}),
    ],
    ids=["file", "slot", "pipeline", "profile", "extra"],
)
def test_import_mismatch_never_arms_job(
    pa_view: View[PressureAdvancePage],
    mac_import: Mock,
    host: Mock,
    profile: dict[str, Any],
    storage: Path,
    file: bool,
    slot: int,
    count: int,
    changes: dict[str, Any],
) -> None:
    pa_view.page.on_message(GENERATION)
    mac_import.assert_called_once()
    assert pa_view.last["waiting"]
    path = Path(pa_view.last["hint"])
    if not file:
        path = Path("/other") / path.name
    host.model.return_value.objects.return_value = [model(path, slot) for _ in range(count)]
    profile.update(changes)
    pa_view.page.on_lifecycle_event(orca.LifecycleEvent.ObjectAdded, None)
    assert not pa_view.last["waiting"]
    assert not (storage / controller.BODY_NAME).exists()


def test_failed_placement_shows_the_3mf_path_and_keeps_preparation(
    pa_view: View[PressureAdvancePage],
    storage: Path,
) -> None:
    with (
        patch.object(sys, "platform", "win32"),
        patch.object(controller, "open_in_current_orca", side_effect=RuntimeError),
    ):
        pa_view.page.on_message(GENERATION)
    (path,) = storage.glob("k3d_pa_*.3mf")
    assert pa_view.last["type"] == "wizard_done"
    assert str(path) in pa_view.last["message"]
    assert pa_view.send("preparation_status")["prepared"]
    assert b"SET_PRESSURE_ADVANCE" in (storage / controller.BODY_NAME).read_bytes()


def test_cancel_manual_import(
    pa_view: View[PressureAdvancePage],
    mac_import: Mock,
    host: Mock,
    storage: Path,
) -> None:
    mac_import.side_effect = RuntimeError("handler unavailable")
    pa_view.page.on_message(GENERATION)
    (path,) = storage.glob("k3d_pa_*.3mf")
    assert pa_view.last["hint"] == str(path)
    assert str(path) not in pa_view.last["message"]
    assert not (storage / controller.BODY_NAME).exists()
    pa_view.send("reset_preparation")
    host.model.return_value.objects.return_value = [model(path)]
    pa_view.page.on_lifecycle_event(orca.LifecycleEvent.ObjectAdded, None)
    assert not (storage / controller.BODY_NAME).exists()


def test_import_completes_after_switching_tabs(
    prepared: Path,
    pa_view: View[PressureAdvancePage],
    mac_import: Mock,
    host: Mock,
) -> None:
    path = prepared.parent / controller.BODY_NAME
    expected = path.read_bytes()
    pa_view.send("reset_preparation")
    view = View(CalibratorsPage())
    pa_id = view.send("open", key="pressure-advance")["route_id"]
    view.send("route_message", route_id=pa_id, payload=GENERATION)
    mac_import.assert_called_once()
    flow_id = view.send("open", key="max-flowrate")["route_id"]
    host.model.return_value.objects.return_value = [model(prepared)]
    view.page.on_lifecycle_event(orca.LifecycleEvent.ObjectTransformed, None)
    assert not path.exists()
    view.page.on_lifecycle_event(orca.LifecycleEvent.ObjectAdded, None)
    assert path.read_bytes() == expected
    status = view.send("route_message", route_id=flow_id, payload={"type": "preparation_status"})
    assert status["route_id"] == flow_id
    assert not status["payload"]["prepared"]
    pa_id = view.send("open", key="pressure-advance")["route_id"]
    status = view.send("route_message", route_id=pa_id, payload={"type": "preparation_status"})
    assert status["payload"]["prepared"]
    view.send("route_message", route_id=pa_id, payload={"type": "reset_preparation"})
    assert not path.exists()


@pytest.mark.parametrize(
    "value",
    [
        "K3D Calibrators",
        ["K3D Calibrators"],
        "K3D Max Flowrate",
        ["K3D Max Flowrate"],
        "k3d_kalibrators-1.0-py3-none-any;;K3D Calibrators",
        "k3d_kalibrators-1.0-py3-none-any;;K3D Max Flowrate",
        [
            "VOSTOK Fast Tool Swaps",
            "K3D Calibrators",
        ],
        [
            "VOSTOK Fast Tool Swaps",
            "K3D Max Flowrate",
        ],
        "K3D Kalibrators",
        '"K3D Kalibrators"',
        '["K3D Kalibrators"]',
        '["K3D Kalibrators", "Other step"]',
    ],
)
def test_pipeline_names(
    pa_view: View[PressureAdvancePage],
    profile: dict[str, Any],
    value: str | list[str],
) -> None:
    profile["slicing_pipeline_plugin"] = value
    assert pa_view.send("check_pipeline")["ok"]


@pytest.mark.parametrize(
    ("name", "slot", "footprint"),
    [
        ("k3d_max_flowrate_5-25_d2.3mf", 2, (12.5, 8.0, 42.5, 30.0)),
        ("k3d_pa_0-0.1_d0.01.3mf", 3, (-25.0, -20.0, 25.0, 20.0)),
    ],
)
def test_placeholder_mesh_and_extruder(
    tmp_path: Path,
    name: str,
    slot: int,
    footprint: tuple[float, float, float, float],
) -> None:
    path = write_placeholder(tmp_path, name, footprint, extruder_slot=slot)
    assert path.name == name
    with ZipFile(path) as archive:
        assert {"[Content_Types].xml", "_rels/.rels"} <= set(archive.namelist())
        model = ET.fromstring(archive.read("3D/3dmodel.model"))  # noqa: S314 - local test output
        settings = ET.fromstring(archive.read("Metadata/model_settings.config"))  # noqa: S314 - local test output
    obj = model.find(".//{*}object")
    assert obj is not None and obj.get("name") == name
    assert model.find(f".//{{*}}item[@objectid='{obj.attrib['id']}']") is not None
    for part in ("object", "object/part"):
        metadata = {
            m.attrib["key"]: m.attrib["value"] for m in settings.findall(f"{part}/metadata")
        }
        assert metadata["extruder"] == str(slot)
        assert metadata["name"] == name

    vertices = obj.findall(".//{*}vertex")
    bounds: list[tuple[float, float]] = []
    for axis in "xyz":
        coords = [float(vertex.attrib[axis]) for vertex in vertices]
        bounds.append((min(coords), max(coords)))
    (xmin, xmax), (ymin, ymax), z = bounds
    assert (xmin, ymin, xmax, ymax) == pytest.approx(footprint, abs=5e-5)
    assert z == pytest.approx((0, 1), abs=5e-5)
    # A closed mesh uses each edge twice, once in each direction.
    edges = Counter[tuple[int, int]]()
    for triangle in obj.findall(".//{*}triangle"):
        a, b, c = (int(triangle.attrib[key]) for key in ("v1", "v2", "v3"))
        assert len({a, b, c}) == 3
        edges.update([(a, b), (b, c), (c, a)])
    assert {start for start, _ in edges} == set(range(len(vertices)))
    assert all(count == edges[b, a] == 1 for (a, b), count in edges.items())
