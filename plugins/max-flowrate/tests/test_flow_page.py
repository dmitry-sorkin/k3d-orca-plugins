"""Max Flowrate wizard, live profile changes and native file dialogs."""

import base64
import webbrowser
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import orca
import pytest
from k3d_kalibrators.max_flowrate.ui import controller
from k3d_kalibrators.max_flowrate.ui.localization import CATALOGS
from k3d_kalibrators.max_flowrate.ui.page import MaxFlowratePage
from plugin_fixture import View

from tests.gcode import assert_tool_selection

pytestmark = [
    pytest.mark.orca,
    pytest.mark.usefixtures("bundle"),
]

FlowView = View[MaxFlowratePage]
RU = "ru-RU"
OVERRIDES = {"print_speed_mm_s": 40, "retract_speed_mm_s": 20}


@pytest.fixture
def flow(flow_config: dict[str, Any]) -> FlowView:
    flow_config["slicing_pipeline_plugin"] = ["Other step", "K3D Max Flowrate"]
    return View(MaxFlowratePage())


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> Mock:
    launch = Mock()
    monkeypatch.setattr(controller, "open_in_current_orca", launch)
    return launch


def test_filament_choice_shared_across_views(
    flow: FlowView,
    flow_config: dict[str, Any],
    host: Mock,
) -> None:
    diameters = flow_config["nozzle_diameter"].copy()
    lengths = flow_config["retraction_length"].copy()
    filament_names = host.preset_bundle.return_value.current_filament_preset_names.return_value
    filament_tools = [tool - 1 for tool in flow_config["filament_map"]]
    default_filament, selected_filament = 0, 1
    default_tool, selected_tool = 0, 1
    other = View(MaxFlowratePage())
    flow.send("resume", webview_locale=RU)
    state = flow.latest("state")
    assert state["tool_count"] == len(diameters)
    assert state["tool_diameters"] == diameters
    assert state["filament_count"] == len(filament_names)
    assert state["filament_names"] == filament_names
    assert state["filament_tools"] == filament_tools
    assert state["filament_index"] == default_filament
    assert state["tool_index"] == default_tool
    assert state["nozzle_diameter_mm"] == diameters[default_tool]
    assert state["values"]["retract_length_mm"][0] == lengths[default_tool]
    flow.send("select_filament", filament=selected_filament, webview_locale=RU)
    state = flow.latest("state")
    assert state["filament_index"] == selected_filament
    assert state["filament_name"] == filament_names[selected_filament]
    assert state["tool_index"] == selected_tool
    assert state["nozzle_diameter_mm"] == diameters[selected_tool]
    assert (
        state["values"]["retract_length_mm"][0]
        == flow_config["filament_retraction_length"][selected_filament]
    )
    other.send("resume", webview_locale=RU)
    assert other.latest("state")["filament_index"] == selected_filament
    flow.send("refresh", webview_locale=RU)
    assert flow.latest("state")["filament_index"] == selected_filament
    error = flow.send("select_filament", filament=5, webview_locale=RU)
    assert error["type"] == "errors"
    assert error["items"][0]["field"] is None
    assert "филамент" in error["items"][0]["message"].lower()
    flow.send("refresh", webview_locale=RU)
    assert flow.latest("state")["filament_index"] == default_filament
    assert flow.latest("state")["tool_index"] == default_tool


@pytest.mark.parametrize(
    ("site", "url"),
    [
        ("boosty", "https://boosty.to/dmitrysorkin/donate"),
        ("donatex", "https://donatex.gg/donate/dmitry_sorkin"),
        ("donate.stream", "https://donate.stream/dmitrysorkin"),
    ],
)
def test_open_support_link(flow: FlowView, site: str, url: str) -> None:
    with patch.object(webbrowser, "open_new_tab", return_value=True) as support:
        flow.page.on_message({"type": "open_support", "site": site})
    support.assert_called_once_with(url)


def test_profile_switch_rejects_a_missing_filament_before_refresh(
    flow: FlowView,
    bundle: Mock,
    storage: Path,
    opened: Mock,
) -> None:
    selected_filament = 1
    flow.send("select_filament", filament=selected_filament, webview_locale=RU)
    assert flow.latest("state")["filament_index"] == selected_filament
    bundle.current_filament_preset_names.return_value = ["PLA"]
    error = flow.send("generate", webview_locale=RU, overrides=OVERRIDES)
    assert error["type"] == "errors"
    assert "филамент" in error["items"][0]["message"].lower()
    opened.assert_not_called()
    assert not list(storage.rglob("*.3mf"))
    assert not list(storage.rglob("*.gcode"))
    flow.send("refresh")
    assert flow.latest("state")["filament_index"] == 0


def test_profile_poll_handles_unavailable_host(flow: FlowView, host: Mock) -> None:
    host.model.side_effect = RuntimeError("model unavailable")
    host.preset_bundle.side_effect = RuntimeError("presets unavailable")
    action = "preparation_state"
    poll = True
    assert flow.send(action, poll=poll) == {
        "type": action,
        "prepared": False,
        "plate": False,
        "plate_own_only": False,
        "pipeline": False,
        "poll": poll,
    }


def test_profile_remap_requires_refresh_before_generation(
    flow: FlowView,
    flow_config: dict[str, Any],
    host: Mock,
    opened: Mock,
) -> None:
    host.model.return_value.objects.return_value = [object()]
    first_tool, second_tool = 0, 1
    diameters = flow_config["nozzle_diameter"].copy()
    material = host.preset_bundle.return_value.current_filament_preset_names.return_value[0]
    temperature = flow_config["nozzle_temperature_initial_layer"][0]
    flow_config["filament_map"] = (second_tool + 1, first_tool + 1)
    state = flow.send("refresh", webview_locale=RU)
    assert state["type"] == "state"
    assert state["auto_language_label"] == "auto.webview"
    assert state["catalog"]["title"] == CATALOGS["ru"]["title"]
    assert state["fields"]
    assert state["filament_name"] == material
    assert state["filament_index"] == 0
    assert state["tool_index"] == second_tool
    assert state["nozzle_diameter_mm"] == diameters[second_tool]
    assert state["multiple_filaments"]
    assert state["values"]["nozzle_temperature_c"][0] == temperature
    revision = state["settings_revision"]
    flow.page.on_lifecycle_event(orca.LifecycleEvent.PresetSelected, None)
    assert flow.last == {"type": "settings_event"}
    assert flow.send("check_settings", base_revision=revision)["revision"] == revision
    flow_config["filament_map"] = (first_tool + 1, second_tool + 1)
    check = flow.send("check_settings", base_revision=revision)
    assert check["type"] == "settings_check"
    assert check["revision"] != revision
    assert flow.send("generate", overrides=OVERRIDES, base_revision=revision)["requires_refresh"]
    opened.assert_not_called()
    host.ui.message.assert_not_called()
    updated = flow.send("refresh")
    assert updated["settings_revision"] == check["revision"]
    assert updated["filament_index"] == 0
    assert updated["tool_index"] == first_tool
    assert updated["nozzle_diameter_mm"] == diameters[first_tool]
    assert updated["values"]["nozzle_temperature_c"][0] == temperature


def test_preview_does_not_replace_state(flow: FlowView) -> None:
    flow.send("refresh", webview_locale=RU)
    flow.messages.clear()
    result = flow.send("preview", webview_locale=RU)
    assert result["type"] == "samples"
    assert result["preview"]
    assert not any(item["type"] == "state" for item in flow.messages)


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("abc", "Начальный расход: неправильный формат"),
        ("999", "Начальный расход: неправильное значение. Допустимый диапазон: 1–50"),
    ],
)
def test_preview_input_errors(flow: FlowView, value: str, message: str) -> None:
    field = "start_flow_mm3_s"
    result = flow.send("preview", webview_locale=RU, overrides={field: value})
    assert result["type"] == "errors"
    assert result["items"][0]["field"] == field
    assert result["items"][0]["message"] == message


@pytest.mark.parametrize(
    ("pipeline", "ready"),
    [(None, False), ('"K3D Kalibrators"', True), (["Other step", "K3D Max Flowrate"], True)],
)
def test_live_pipeline_check(
    flow: FlowView,
    flow_config: dict[str, Any],
    pipeline: str | list[str] | None,
    ready: bool,
) -> None:
    flow_config["slicing_pipeline_plugin"] = pipeline
    result = flow.send("check_pipeline")
    assert result["step"] == "pipeline"
    assert result["ok"] is ready
    assert bool(result["hint"]) is not ready


@pytest.mark.parametrize("name", [None, "cube.3mf", "k3d_max_flowrate_5-25_d2.3mf"])
def test_check_plate(flow: FlowView, host: Mock, name: str | None) -> None:
    if name:
        host.model.return_value.objects.return_value = [SimpleNamespace(name=name)]
    result = flow.send("check_plate")
    assert result["step"] == "plate"
    assert result["ok"] is (name is None)
    assert bool(result["hint"]) == bool(name)
    assert result["plate_own_only"] == bool(name and name.startswith("k3d_"))


def test_occupied_project_blocks_generation(
    flow: FlowView,
    host: Mock,
    opened: Mock,
    storage: Path,
) -> None:
    host.model.return_value.objects.return_value = [object()]
    result = flow.send("generate", webview_locale=RU, overrides=OVERRIDES)
    assert result["type"] == "errors"
    assert result["items"][0]["message"] == CATALOGS["ru"]["error.occupied"]
    host.ui.message.assert_called_once()
    opened.assert_not_called()
    assert not list(storage.rglob("*.3mf"))
    assert not list(storage.rglob("*.gcode"))


DERETRACT_FIELD = "deretract_speed_mm_s"


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"bed_polygon": [[300, 300], [535, 300], [535, 535], [300, 535]]}, None),
        (OVERRIDES | {DERETRACT_FIELD: 0.5}, DERETRACT_FIELD),
    ],
    ids=["outside-bed", "invalid-deretract"],
)
def test_invalid_job_never_opens(
    flow: FlowView,
    storage: Path,
    opened: Mock,
    overrides: dict[str, Any],
    field: str | None,
) -> None:
    error = flow.send("generate", webview_locale=RU, overrides=overrides)
    opened.assert_not_called()
    assert not (storage / "jobs").exists()
    assert not (storage / controller.PENDING_NAME).exists()
    assert error["type"] == "errors"
    if field:
        assert error["items"][0]["field"] == field


@pytest.mark.gcode
@pytest.mark.parametrize(
    ("recovery", "feedrate"),
    [({}, 1200), ({DERETRACT_FIELD: 30}, 1800)],
    ids=["inherited", "overridden"],
)
def test_generation_opens_placeholder_and_preserves_retraction(
    flow: FlowView,
    storage: Path,
    opened: Mock,
    flow_config: dict[str, Any],
    recovery: dict[str, int],
    feedrate: int,
) -> None:
    length = flow_config["retraction_length"][0]
    result = flow.send("generate", webview_locale=RU, overrides=OVERRIDES | recovery)
    assert not flow.latest("samples")["warnings"]
    assert result["type"] == "wizard_done"
    body = (storage / controller.PENDING_NAME).read_text(encoding="utf-8")
    assert "Nominal test range" in body
    assert f"G1 E-{length:.5f} F1200.000" in body
    assert f"G1 E{length:.5f} F{feedrate}.000" in body
    assert "EXECUTABLE_BLOCK" not in body
    placeholder = storage / "k3d_max_flowrate_5-25_d2.3mf"
    opened.assert_called_once_with(placeholder)


@pytest.mark.gcode
@pytest.mark.parametrize(
    ("filament", "tool", "slot"),
    [(0, 1, 1), (1, 0, 2)],
    ids=["first-filament-t1", "second-filament-t0"],
)
def test_generated_3mf_and_gcode_follow_the_remapped_tool(
    flow: FlowView,
    flow_config: dict[str, Any],
    opened: Mock,
    storage: Path,
    filament: int,
    tool: int,
    slot: int,
) -> None:
    flow_config["filament_map"] = [2, 1]
    flow.send("select_filament", filament=filament)
    result = flow.send("generate", overrides=OVERRIDES)
    assert result["type"] == "wizard_done"
    opened.assert_called_once()
    with ZipFile(opened.call_args.args[0]) as archive:
        settings = ET.fromstring(archive.read("Metadata/model_settings.config"))  # noqa: S314 - local test output
    for part in ("object", "object/part"):
        extruder = settings.find(f"{part}/metadata[@key='extruder']")
        assert extruder is not None and extruder.get("value") == str(slot)
    body = (storage / controller.PENDING_NAME).read_text(encoding="utf-8")
    assert_tool_selection(body, tool)


def test_slow_job_samples_and_reset(flow: FlowView, storage: Path, opened: Mock) -> None:
    done = flow.send("generate", webview_locale=RU, overrides={"print_speed_mm_s": 20})
    samples = flow.latest("samples")
    assert not samples["requires_confirmation"]
    assert samples["warnings"] == []
    assert samples["columns"] == ["number", "flow", "cross_section", "width", "height", "speed"]
    assert samples["filament_per_sample_mm"] == 200
    assert samples["rows"][0][2] == pytest.approx(0.25, abs=5e-8)
    assert samples["rows"][-1][2] == pytest.approx(1.25, abs=5e-8)
    opened.assert_called_once()
    assert done["type"] == "wizard_done"
    assert flow.send("preparation_status") == {"type": "preparation", "prepared": True}
    assert flow.send("reset_preparation") == {"type": "preparation", "prepared": False}
    assert not (storage / controller.PENDING_NAME).exists()


PNG = b"\x89PNG\r\n\x1a\ntest"


@pytest.fixture(
    params=[
        ("save_analysis_csv", "save_text_file", "analysis_saved"),
        ("save_analysis_image", "save_png_file", "analysis_image_saved"),
        ("load_analysis_csv", "open_text_file", "analysis_load"),
    ],
    ids=["save-csv", "save-image", "open-csv"],
)
def dialog(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[str, Mock, str]:
    action, method, reply = request.param
    native = Mock()
    monkeypatch.setattr(controller, method, native)
    return action, native, reply


def test_analysis_dialog_success(flow: FlowView, dialog: tuple[str, Mock, str]) -> None:
    action, native, reply = dialog
    image = action == "save_analysis_image"
    filename = "report.png" if image else "report.csv"
    path = f"C:/tmp/{filename}"
    expected = {"type": reply, "ok": True, "path": path}
    csv = "a,b"
    if action == "load_analysis_csv":
        title = "Load CSV"
        native.return_value = SimpleNamespace(path=path, content=csv)
        result = flow.send(action, title=title)
        native.assert_called_once_with(title)
        expected["content"] = csv
    else:
        title = "Save"
        native.return_value = path
        content = base64.b64encode(PNG).decode("ascii") if image else csv
        result = flow.send(action, filename=filename, content=content, title=title)
        native.assert_called_once_with(filename, PNG if image else content, title)
    assert result == expected


@pytest.mark.parametrize(
    ("failure", "details"),
    [
        (None, {"cancelled": True}),
        (NotImplementedError("unsupported"), {"unsupported": True}),
        (OSError("disk full"), {}),
    ],
    ids=["cancelled", "unsupported", "write-error"],
)
def test_analysis_dialog_failures(
    flow: FlowView,
    dialog: tuple[str, Mock, str],
    failure: Exception | None,
    details: dict[str, Any],
) -> None:
    action, native, reply = dialog
    native.side_effect = failure
    native.return_value = None
    expected = {"type": reply, "ok": False, **details}
    if failure is not None:
        expected["error"] = str(failure)
    assert flow.send(action) == expected
    native.assert_called_once()
