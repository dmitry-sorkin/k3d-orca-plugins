"""Orca wizard publishing, live checks and deferred macOS imports."""

import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import orca
import pytest
from k3d_kalibrators.common import preview
from k3d_kalibrators.common.forms import CalibrationInputs
from k3d_kalibrators.common.placeholder import box_triangles, write_placeholder
from k3d_kalibrators.max_flowrate.ui.page import MaxFlowratePage
from k3d_kalibrators.pressure_advance.domain.calibration import Settings, make_plan
from k3d_kalibrators.pressure_advance.ui import controller
from k3d_kalibrators.pressure_advance.ui.page import PressureAdvancePage
from k3d_kalibrators.ui.router import CalibratorsPage
from plugin_fixture import View

pytestmark = pytest.mark.usefixtures("profile")

GENERATION = {"type": "generate", "webview_locale": "ru-RU", "overrides": {"bed_temperature_c": 60}}


@pytest.fixture(params=[MaxFlowratePage, PressureAdvancePage])
def wizard(request: pytest.FixtureRequest) -> View[MaxFlowratePage | PressureAdvancePage]:
    return View(request.param())


def test_wizard_controls(wizard: View[MaxFlowratePage | PressureAdvancePage]) -> None:
    html = wizard.page.get_ui()
    for key in (
        "generate",
        "language-flag",
        "support",
        "profile-printer",
        "profile-process",
        "build-stamp",
        "flag-plate",
        "flag-pipeline",
        "flag-prepared",
    ):
        assert f'id="{key}"' in html
    for key in ("step-plate", "step-pipeline"):
        assert f'id="{key}"' not in html


@pytest.mark.parametrize(
    ("step", "probe"),
    [("plate", "plate_is_empty"), ("pipeline", "pipeline_ready")],
)
@pytest.mark.parametrize("ready", [True, False, None], ids=["ready", "blocked", "host-error"])
def test_wizard_checks(
    wizard: View[MaxFlowratePage | PressureAdvancePage],
    step: str,
    probe: str,
    ready: bool | None,
) -> None:
    with patch.object(
        wizard.page.controller,
        probe,
        return_value=ready,
        side_effect=RuntimeError("busy") if ready is None else None,
    ):
        reply = wizard.send(f"check_{step}", check_token=23)
    assert reply["type"] == "wizard_check"
    assert reply["check_token"] == 23
    assert reply["step"] == step
    assert reply["ok"] is bool(ready)
    assert bool(reply["hint"]) is not bool(ready)
    if ready is None:
        assert reply["hint"] == "busy"


@pytest.fixture
def pa_view() -> View[PressureAdvancePage]:
    view = View(PressureAdvancePage())
    view.send("resume", webview_locale="ru-RU")
    return view


def test_pa_form_and_profile(pa_view: View[PressureAdvancePage]) -> None:
    html = pa_view.page.get_ui()
    assert '<table id="test-fields" class="params">' in html
    assert 'id="busy"' in html
    for key in ("goal-fields", "extra-fields", "plate-message", "pipeline-message"):
        assert f'id="{key}"' not in html
    for key in ("main_goal", "additional_goal"):
        assert f'data-message="settings.{key}"' not in html
    state = pa_view.latest("state")
    assert "Pressure Advance" in state["catalog"]["title"]
    values = state["values"]
    assert values["nozzle_temperature_c"][0] == 210
    assert values["acceleration_mm_s2"] == [3000, "outer_wall_acceleration"]
    assert values["flow_percent"] == [98, "filament_flow_ratio"]
    assert values["fan_percent"] == [75, "fan_max_speed"]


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
    with patch.object(controller, "open_in_current_orca") as opened:
        pa_view.page.on_message(GENERATION)
    assert pa_view.last["type"] == "wizard_check"
    assert pa_view.last["step"] == step
    assert not pa_view.last["ok"]
    opened.assert_not_called()
    assert not (storage / controller.BODY_NAME).exists()


@pytest.fixture
def prepared(pa_view: View[PressureAdvancePage], storage: Path) -> Path:
    with (
        patch.object(sys, "platform", "win32"),
        patch.object(controller, "open_in_current_orca") as opened,
    ):
        pa_view.page.on_message(GENERATION)
        if pa_view.last.get("plan_id"):
            pa_view.page.on_message(GENERATION | {"accepted_plan_id": pa_view.last["plan_id"]})
    assert pa_view.last["type"] == "wizard_done"
    (placeholder,) = storage.glob("k3d_pa_*.3mf")
    assert Path(opened.call_args.args[0]) == placeholder
    return placeholder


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
    with ZipFile(prepared) as archive:
        model = ET.fromstring(archive.read("3D/3dmodel.model"))  # noqa: S314 - read the locally generated placeholder
    height = max(float(v.attrib["z"]) for v in model.findall(".//{*}vertex"))
    assert height == float(re.findall(r"^; Z_HEIGHT: ([0-9.]+)", body, re.MULTILINE)[-1])
    assert isinstance(pa_view.page.controller, controller.PressureAdvanceController)
    assert pa_view.page.controller.preparation_ready()
    assert pa_view.send("preparation_status") == {"type": "preparation", "prepared": True}
    assert pa_view.send("reset_preparation") == {"type": "preparation", "prepared": False}
    assert not body_path.exists()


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
    pa_view.send("inspect", overrides={"bed_temperature_c": 60, **overrides})
    assert isinstance(pa_view.page.controller, controller.PressureAdvanceController)
    assert pa_view.page.controller.placeholder_height_mm == pytest.approx(height, abs=5e-8)


@pytest.mark.parametrize(
    ("goal", "extra", "expected"),
    [
        ("none", [], ["0.04"]),
        ("smooth_time", [], ["0.02, 0.03, 0.04, 0.05"]),
        ("acceleration", ["acceleration"], ["0.04", "1000, 4000, 7000, 10000"]),
        ("flow", ["goal_flow"], ["0.04", "10, 13.333, 16.667, 20"]),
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
        overrides.update(flow_start_mm3_s=10, flow_end_mm3_s=20)
    result = pa_view.send("inspect", webview_locale="ru-RU", overrides=overrides)
    assert result["columns"] == ["segment", "pa", "smooth_time", *extra, "height"]
    assert result["rows"][0][2:-1] == expected
    assert len(result["rows"]) == 11
    assert len(result["secondary"]["rows"]) == 4
    if goal == "none":
        assert result["rows"][0][-1] == "0.4–3"
        assert result["rows"][-1][-1] == "30.2–33"


def test_pa_reachable_speed(pa_view: View[PressureAdvancePage], profile: dict[str, Any]) -> None:
    profile["machine_max_speed_x"] = [90, 30]
    result = pa_view.send("inspect", webview_locale="ru-RU", overrides={"bed_temperature_c": 60})
    assert result["secondary"]["columns"][-1] == "reachable_speed"
    assert [face[-1] for face in result["secondary"]["rows"]] == [90, 100, 90, 100]
    assert any("расчётного пика" in note for note in result["notes"])


def model(path: Path, slot: int = 1) -> SimpleNamespace:
    return SimpleNamespace(
        name=path.name,
        input_file=str(path),
        instance_count=lambda: 1,
        volume_count=lambda: 1,
        volume=Mock(return_value=SimpleNamespace(extruder_id=lambda: slot)),
    )


@pytest.fixture
def mac_import(host: Mock, monkeypatch: pytest.MonkeyPatch) -> Mock:
    monkeypatch.setattr(sys, "platform", "darwin")
    host.app_info.return_value = {"mode": "editor", "version": "2.5.3"}
    send = Mock()
    monkeypatch.setattr(preview, "_send_macos_message", send)
    monkeypatch.setattr(
        preview.subprocess,
        "Popen",
        Mock(side_effect=AssertionError("unexpected external process")),
    )
    return send


@pytest.mark.parametrize("version", ["2.5.3", "2.5.2"], ids=["automatic", "manual"])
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
    if version == "2.5.3":
        mac_import.assert_called_once_with(preview.orca_argument_list("OrcaSlicer", str(prepared)))
    else:
        mac_import.assert_not_called()
    assert pa_view.last["waiting"]
    assert pa_view.last["hint"] == str(prepared)
    assert not path.exists()
    pa_view.page.on_message(GENERATION)
    assert pa_view.last["type"] == "errors"
    assert mac_import.call_count == int(version == "2.5.3")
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
    view.send("open", key="pressure-advance")
    view.send("route_message", route_id=1, payload=GENERATION)
    mac_import.assert_called_once()
    view.send("open", key="max-flowrate")
    host.model.return_value.objects.return_value = [model(prepared)]
    view.page.on_lifecycle_event(orca.LifecycleEvent.ObjectTransformed, None)
    assert not path.exists()
    view.page.on_lifecycle_event(orca.LifecycleEvent.ObjectAdded, None)
    assert path.read_bytes() == expected
    assert view.page.active_route is not None
    assert view.page.active_route.id == 2
    hidden = view.page.routes["pressure-advance"].controller
    assert isinstance(hidden, controller.PressureAdvanceController)
    assert not hidden.waiting_for_model
    view.send("open", key="pressure-advance")
    view.send("route_message", route_id=1, payload={"type": "reset_preparation"})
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
def test_pipeline_names(profile: dict[str, Any], value: str | list[str]) -> None:
    profile["slicing_pipeline_plugin"] = value
    assert controller.PressureAdvanceController.pipeline_ready()


def test_unrelated_pipeline(profile: dict[str, Any]) -> None:
    profile["slicing_pipeline_plugin"] = ["VOSTOK Fast Tool Swaps"]
    assert not controller.PressureAdvanceController.pipeline_ready()


@pytest.mark.parametrize(
    ("name", "slot"),
    [("k3d_max_flowrate_5-25_d2.3mf", 2), ("k3d_pa_0-0.1_d0.01.3mf", 3)],
)
def test_placeholder_mesh_and_extruder(
    tmp_path: Path,
    pa: CalibrationInputs[Settings],
    name: str,
    slot: int,
) -> None:
    if name.startswith("k3d_pa_"):
        area = make_plan(pa.settings, pa.bed).envelope
        footprint = (area.min_x, area.min_y, area.max_x, area.max_y)
    else:
        footprint = (12.5, 8.0, 42.5, 30.0)
    vertices, triangles = box_triangles(*footprint)
    assert len(vertices) == 8
    assert len(triangles) == 12
    x, y, z = zip(*vertices, strict=True)
    assert (min(x), min(y), max(x), max(y)) == pytest.approx(footprint, abs=5e-5)
    assert (min(z), max(z)) == pytest.approx((0, 1), abs=5e-5)
    path = write_placeholder(tmp_path, name, footprint, extruder_slot=slot)
    assert path.name == name
    with ZipFile(path) as archive:
        assert {
            "[Content_Types].xml",
            "_rels/.rels",
            "3D/3dmodel.model",
            "Metadata/model_settings.config",
        } <= set(archive.namelist())
        settings = archive.read("Metadata/model_settings.config").decode()
        assert f'key="extruder" value="{slot}"' in settings
        assert f'key="name" value="{name}"' in settings
        model = archive.read("3D/3dmodel.model").decode()
        assert f'name="{name}"' in model
        assert model.count("<vertex ") == 8
        assert model.count("<triangle ") == 12
