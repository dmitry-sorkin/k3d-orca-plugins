"""Check the packaged pages and the routing contract."""

import importlib
import json
import re
import sys
import tempfile
import tomllib
import unittest
from math import pi
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from tools.build_wheel import PLUGIN, build


class PagesBase:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    def post_message(self, message: dict[str, Any]) -> None:
        self.messages.append(message)


class CollectionTests(unittest.TestCase):
    def test_wheel_registers_only_pages_and_routes_messages_in_the_pages_callback(self) -> None:  # noqa: PLR0915 - track one Orca registration through the full catalog lifecycle
        project_version = tomllib.loads((PLUGIN / "pyproject.toml").read_text(encoding="utf-8"))[
            "project"
        ]["version"]
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            wheel = build(PLUGIN, directory)
            extracted = directory / "__whl_extracted__" / wheel.stem
            with ZipFile(wheel) as archive:
                archive.extractall(extracted)
                paths = set(archive.namelist())
                for package in (
                    "ui",
                    "max_flowrate/ui",
                    "pressure_advance/ui",
                    "retraction/ui",
                    "accuracy/ui",
                ):
                    data_directory = f"k3d_kalibrators/{package}"
                    for resource in ("i18n/en.json", "i18n/ru.json"):
                        self.assertIn(f"{data_directory}/{resource}", paths)
                for extension in ("html", "css", "js"):
                    self.assertIn(f"k3d_kalibrators/ui/assets/page.{extension}", paths)
                    self.assertIn(
                        f"k3d_kalibrators/common/calibration_view/page.{extension}",
                        paths,
                    )
                build_info = archive.read("k3d_kalibrators/common/build_info.py").decode()
                self.assertRegex(build_info, r'BUILD_ID = "\d{12}"')
                self.assertIn(f'VERSION = "{project_version}"', build_info)

            plugin_classes: list[type[Any]] = []
            registered_capabilities: list[type[Any]] = []
            storage = Mock(return_value=directory)

            def register_plugin(entrypoint: type[Any]) -> type[Any]:
                plugin_classes.append(entrypoint)
                return entrypoint

            orca_values = {
                "nozzle_diameter": [0.4],
                "nozzle_temperature_initial_layer": [210],
                "printable_area": [
                    [0, 0],
                    [220, 0],
                    [220, 220],
                    [0, 220],
                ],
                "printable_height": 250,
                "gcode_flavor": "klipper",
                "hot_plate_temp_initial_layer": [60],
                "machine_start_gcode": "G28",
                "machine_end_gcode": "M104 S0",
                "default_acceleration": 5000,
                "outer_wall_acceleration": "60%",
                "filament_flow_ratio": [0.98],
                "fan_max_speed": [75],
                "slicing_pipeline_plugin": ["K3D Kalibrators"],
            }
            bundle = SimpleNamespace(
                current_printer_preset=lambda: SimpleNamespace(name="Test Printer"),
                current_process_preset=lambda: SimpleNamespace(name="Test Process"),
                current_filament_preset_names=lambda: ["Test Filament"],
                full_config_value=orca_values.get,
            )

            model_objects: list[SimpleNamespace] = []
            warning = Mock()
            notify = Mock()
            lifecycle = SimpleNamespace(
                ObjectAdded="added",
                ObjectTransformed="transform",
                SliceStarted="slice",
            )
            fake_orca = SimpleNamespace(
                base=object,
                plugin=register_plugin,
                register_capability=registered_capabilities.append,
                pages=SimpleNamespace(PagesPluginCapabilityBase=PagesBase),
                slicing=SimpleNamespace(
                    SlicingPipelineCapabilityBase=PagesBase,
                    Step=SimpleNamespace(psGCodePostProcess="psGCodePostProcess"),
                ),
                ExecutionResult=SimpleNamespace(success=Mock()),
                LifecycleEvent=lifecycle,
                host=SimpleNamespace(
                    plugin=SimpleNamespace(storage=storage),
                    preset_bundle=lambda: bundle,
                    model=lambda: SimpleNamespace(objects=lambda: model_objects, id=lambda: 1),
                    plater=lambda: SimpleNamespace(project_path=lambda: ""),
                    ui=SimpleNamespace(
                        message=warning,
                        push_notification=notify,
                        NotificationLevel=SimpleNamespace(WarningNotificationLevel="warning"),
                    ),
                ),
            )
            with (
                patch.dict(sys.modules, {"orca": fake_orca}),
                patch.object(
                    sys,
                    "path",
                    [
                        str(extracted),
                        *sys.path,
                    ],
                ),
            ):
                collection = importlib.import_module("k3d_kalibrators")
                self.assertEqual(plugin_classes, [collection.K3DKalibratorsPlugin])
                collection.K3DKalibratorsPlugin().register_capabilities()
                router, pipeline = [capability() for capability in registered_capabilities]
                self.assertEqual([router.get_name()], ["K3D Kalibrators"])
                self.assertEqual(pipeline.get_name(), "K3D Kalibrators")
                # The wheel exposes one page; the per-calibrator pages stay
                # importable, so their views can still be checked directly.
                pages = [
                    importlib.import_module(f"k3d_kalibrators.{package}.ui.page").__dict__[name]()
                    for package, name in (
                        ("max_flowrate", "MaxFlowratePage"),
                        ("pressure_advance", "PressureAdvancePage"),
                        ("retraction", "RetractionPage"),
                        ("accuracy", "AccuracyPage"),
                    )
                ]
                flow_page, pa_page, retract_page, accuracy_page = pages
                self.assertIn('id="generate"', flow_page.get_ui())
                pa_html = pa_page.get_ui()
                self.assertIn('id="generate"', pa_html)
                self.assertIn('id="language-flag"', pa_html)
                self.assertIn('id="support"', pa_html)
                self.assertIn('id="profile-printer"', pa_html)
                self.assertIn('id="profile-process"', pa_html)
                self.assertIn('id="build-stamp"', pa_html)
                self.assertIn('<table id="test-fields" class="params">', pa_html)
                self.assertNotIn('id="goal-fields"', pa_html)
                self.assertNotIn('data-message="settings.main_goal"', pa_html)
                self.assertNotIn('data-message="settings.additional_goal"', pa_html)
                self.assertNotIn('id="extra-fields"', pa_html)
                self.assertIn('id="flag-plate"', pa_html)
                self.assertIn('id="flag-pipeline"', pa_html)
                self.assertIn('id="flag-prepared"', pa_html)
                self.assertIn('id="busy"', pa_html)
                self.assertNotIn('id="plate-message"', pa_html)
                self.assertNotIn('id="pipeline-message"', pa_html)
                self.assertNotIn('id="step-plate"', pa_html)
                self.assertNotIn('id="step-pipeline"', pa_html)
                self.assertIn('id="generate"', retract_page.get_ui())
                self.assertIn('id="methodology"', retract_page.get_ui())
                self.assertIn('id="capture"', accuracy_page.get_ui())
                self.assertIn('class="preferences-content panel"', accuracy_page.get_ui())
                self.assertNotIn("<!-- calibration heading -->", accuracy_page.get_ui())
                self.assertIn('id="zero-contour"', accuracy_page.get_ui())
                self.assertIn(
                    'aria-describedby="contour-explanation contour-delta"',
                    accuracy_page.get_ui(),
                )
                self.assertIn('id="delete-run"', accuracy_page.get_ui())
                accuracy_page.on_message({"type": "ready", "webview_locale": "ru-RU"})
                self.assertEqual(
                    accuracy_page.messages[-1]["strings"]["title"],
                    "Точность печати K3D",
                )
                self.assertIn(
                    "к исходному контуру Orca",
                    accuracy_page.messages[-1]["strings"]["contour_explanation"],
                )
                storage.reset_mock()
                for page, script_function in (
                    (router, "showRoute"),
                    (flow_page, "mountPage"),
                    (pa_page, "orcaBridge"),
                ):
                    html = page.get_ui()
                    self.assertIn("<style>", html)
                    self.assertIn("<script>", html)
                    self.assertIn(script_function, html)
                    self.assertNotIn("<!-- page.js -->", html)
                catalog_html = router.get_ui()
                self.assertIn('<template id="calculator-max-flowrate">', catalog_html)
                self.assertIn('<template id="calculator-pressure-advance">', catalog_html)
                self.assertIn('<template id="calculator-retraction">', catalog_html)
                self.assertIn('<template id="calculator-accuracy">', catalog_html)
                self.assertRegex(catalog_html, r'attachShadow\(\{\s*mode:\s*"open"\s*\}\)')
                self.assertIn('id="choices" role="tablist"', catalog_html)
                self.assertIn('id="choices-shell"', catalog_html)
                self.assertIn('id="update-link"', catalog_html)
                self.assertIn('id="update-link-text"', catalog_html)
                self.assertIn('id="step-settings"', catalog_html)
                self.assertIn('id="tool-select"', catalog_html)
                self.assertIn('class="step-state"', catalog_html)
                self.assertNotIn('id="back"', catalog_html)
                self.assertNotIn("iframe", catalog_html)
                self.assertNotIn("<!-- calculator templates -->", catalog_html)
                router.on_message({"type": "ready", "locale": "ru-RU"})
                items = router.messages[-1]["items"]
                self.assertEqual(
                    [item["key"] for item in items],
                    [
                        "pressure-advance",
                        "max-flowrate",
                        "retraction",
                        "accuracy",
                    ],
                )
                self.assertEqual(
                    [item["hidden"] for item in items],
                    [
                        False,
                        False,
                        True,
                        True,
                    ],
                )
                self.assertFalse(items[0]["in_development"])
                self.assertEqual(router.messages[-1]["strings"]["title"], "K3D Kalibrators")
                self.assertEqual(
                    router.messages[-1]["strings"]["update.available"],
                    "Есть обновление",
                )
                self.assertEqual(router.messages[-1]["version"], project_version)
                self.assertEqual(
                    router.messages[-1]["releases_url"],
                    "https://github.com/dmitry-sorkin/k3d-orca-plugins/releases",
                )
                self.assertEqual(
                    router.messages[-1]["releases_api"],
                    "https://api.github.com/repos/dmitry-sorkin/k3d-orca-plugins/releases?per_page=100",
                )
                with patch("webbrowser.open_new_tab", return_value=True) as open_browser:
                    router.on_message({"type": "open_releases"})
                    open_browser.assert_called_once_with(
                        "https://github.com/dmitry-sorkin/k3d-orca-plugins/releases",
                    )
                router.on_message({"type": "open", "key": "pressure-advance"})
                self.assertEqual(
                    router.messages[-1],
                    {"type": "route", "key": "pressure-advance", "route_id": 1},
                )
                router.on_message(
                    {
                        "type": "route_message",
                        "route_id": 1,
                        "payload": {"type": "resume", "webview_locale": "ru-RU"},
                    },
                )
                pa_state = router.messages[-1]["payload"]
                self.assertEqual(pa_state["type"], "state")
                self.assertEqual(pa_state["methodology_url"], "https://k3d.tech/calibrations/la/")
                self.assertIn("Pressure Advance", pa_state["catalog"]["title"])
                self.assertEqual(pa_state["values"]["nozzle_temperature_c"][0], 210)
                router.on_message(
                    {
                        "type": "route_message",
                        "route_id": 1,
                        "payload": {"type": "edit_draft", "key": "goal", "value": "flow"},
                    },
                )
                pa_page.on_message({"type": "resume", "webview_locale": "ru-RU"})
                self.assertEqual(pa_page.messages[-2]["draft"], {"goal": "flow"})
                self.assertEqual(
                    pa_state["values"]["acceleration_mm_s2"],
                    [
                        3000,
                        "outer_wall_acceleration",
                    ],
                )
                self.assertEqual(
                    pa_state["values"]["flow_percent"],
                    [
                        98,
                        "filament_flow_ratio",
                    ],
                )
                self.assertEqual(
                    pa_state["values"]["fan_percent"],
                    [
                        75,
                        "fan_max_speed",
                    ],
                )

                generation = {
                    "type": "generate",
                    "webview_locale": "ru-RU",
                    "overrides": {"bed_temperature_c": 60},
                }
                pa_controller_module = importlib.import_module(
                    "k3d_kalibrators.pressure_advance.ui.controller",
                )
                # A model on the plate is refused right before publishing, without
                # writing a body or opening the placeholder.
                model_objects = [SimpleNamespace()]
                with (
                    patch.object(sys, "platform", "win32"),
                    patch.object(pa_controller_module, "open_in_current_orca") as opened,
                ):
                    pa_page.on_message(generation)
                    self.assertEqual(pa_page.messages[-1]["type"], "wizard_check")
                    self.assertEqual(pa_page.messages[-1]["step"], "plate")
                    self.assertFalse(pa_page.messages[-1]["ok"])
                    opened.assert_not_called()
                    self.assertFalse((Path(directory) / "pressure_advance_body.gcode").exists())

                    model_objects = []
                    pa_page.on_message(generation)
                    pa_page.on_message(
                        generation | {"accepted_plan_id": pa_page.messages[-1].get("plan_id")},
                    )
                self.assertEqual(pa_page.messages[-1]["type"], "wizard_done")
                body_path = Path(directory) / "pressure_advance_body.gcode"
                self.assertTrue(body_path.is_file())
                body = body_path.read_text(encoding="utf-8")
                self.assertIn("SET_PRESSURE_ADVANCE", body)
                self.assertIn("; generated by K3D PA Calibrator", body)
                self.assertNotIn("EXECUTABLE_BLOCK", body)
                self.assertTrue(pa_page.controller.preparation_ready())
                pa_page.on_message({"type": "preparation_status"})
                self.assertEqual(pa_page.messages[-1], {"type": "preparation", "prepared": True})
                pa_page.on_message({"type": "reset_preparation"})
                self.assertEqual(pa_page.messages[-1], {"type": "preparation", "prepared": False})
                self.assertFalse(body_path.exists())
                # A pipeline that lost the step is refused before publishing too.
                orca_values["slicing_pipeline_plugin"] = ["VOSTOK Fast Tool Swaps"]
                with patch.object(pa_controller_module, "open_in_current_orca") as opened_again:
                    pa_page.on_message(generation)
                    refusal = pa_page.messages[-1]
                    self.assertEqual(refusal["type"], "wizard_check")
                    self.assertEqual(refusal["step"], "pipeline")
                    self.assertFalse(refusal["ok"])
                    opened_again.assert_not_called()
                orca_values["slicing_pipeline_plugin"] = ["K3D Kalibrators"]

                placeholders = sorted(Path(directory).glob("k3d_pa_*.3mf"))
                self.assertEqual(len(placeholders), 1)
                placeholder = placeholders[0]
                self.assertRegex(
                    placeholder.name,
                    r"^k3d_pa_[0-9.]+-[0-9.]+_d[0-9.]+(\.x)?(_(accel|flowrate|smoothing)_"
                    r"[0-9.]+-[0-9.]+)?\.3mf$",
                )
                self.assertEqual(Path(opened.call_args.args[0]), placeholder)
                with ZipFile(placeholder) as archive:
                    model = ET.fromstring(archive.read("3D/3dmodel.model"))  # noqa: S314 - parse the XML of an Orca-generated project copy
                height = max(float(v.attrib["z"]) for v in model.findall(".//{*}vertex"))
                last_layer_z = float(re.findall(r"^; Z_HEIGHT: ([0-9.]+)", body, re.MULTILINE)[-1])
                self.assertEqual(height, last_layer_z)

                # macOS queues the import in this process. Only the matching
                # ObjectAdded may arm the original plan, once.
                preview = importlib.import_module("k3d_kalibrators.common.preview")

                def model(path: Path = placeholder, slot: int = 1) -> SimpleNamespace:
                    return SimpleNamespace(
                        name=path.name,
                        input_file=str(path),
                        instance_count=lambda: 1,
                        volume_count=lambda: 1,
                        volume=Mock(return_value=SimpleNamespace(extruder_id=lambda: slot)),
                    )

                with (
                    patch.object(sys, "platform", "darwin"),
                    patch.object(
                        fake_orca.host,
                        "app_info",
                        create=True,
                        return_value={"mode": "editor", "version": "2.5.3"},
                    ),
                    patch.object(preview, "_send_macos_message") as send,
                    patch.object(preview.subprocess, "Popen") as launch,
                ):
                    body_path.write_text("previous job", encoding="utf-8")
                    pa_page.on_message(generation)
                    send.assert_not_called()
                    self.assertEqual(body_path.read_text(encoding="utf-8"), "previous job")
                    pa_page.on_message({"type": "reset_preparation"})
                    pa_page.on_message(generation)
                    send.assert_called_once_with(
                        preview.orca_argument_list("OrcaSlicer", str(placeholder)),
                    )
                    self.assertTrue(pa_page.messages[-1]["waiting"])
                    self.assertEqual(pa_page.messages[-1]["hint"], str(placeholder))
                    self.assertFalse(body_path.exists())
                    pa_page.on_message(generation)
                    self.assertEqual(pa_page.messages[-1]["type"], "errors")
                    send.assert_called_once()
                    model_objects = [model()]
                    pa_page.on_lifecycle_event(lifecycle.ObjectAdded, None)
                    self.assertEqual(pa_page.messages[-1]["type"], "wizard_done")
                    self.assertEqual(body_path.read_text(encoding="utf-8"), body)
                    pa_page.on_message({"type": "reset_preparation"})
                    pa_page.on_lifecycle_event(lifecycle.ObjectAdded, None)
                    self.assertFalse(body_path.exists())

                    mismatches: tuple[
                        tuple[str, list[SimpleNamespace], dict[str, list[Any]]],
                        ...,
                    ] = (
                        ("file", [model(Path("/other") / placeholder.name)], {}),
                        ("slot", [model(slot=2)], {}),
                        ("pipeline", [model()], {"slicing_pipeline_plugin": []}),
                        ("profile", [model()], {"nozzle_diameter": [0.6]}),
                        (
                            "extra",
                            [
                                model(),
                                model(),
                            ],
                            {},
                        ),
                    )
                    for mismatch, objects, changed in mismatches:
                        with self.subTest(mismatch=mismatch), patch.dict(orca_values):
                            model_objects = []
                            pa_page.on_message(generation)
                            self.assertTrue(pa_page.messages[-1]["waiting"])
                            model_objects = objects
                            orca_values.update(changed)
                            pa_page.on_lifecycle_event(lifecycle.ObjectAdded, None)
                            self.assertFalse(pa_page.messages[-1]["waiting"])
                            self.assertFalse(body_path.exists())

                    model_objects = []
                    send.side_effect = RuntimeError("handler unavailable")
                    pa_page.on_message(generation)
                    self.assertEqual(pa_page.messages[-1]["hint"], str(placeholder))
                    self.assertNotIn(str(placeholder), pa_page.messages[-1]["message"])
                    self.assertFalse(body_path.exists())
                    pa_page.on_message({"type": "reset_preparation"})
                    model_objects = [model()]
                    pa_page.on_lifecycle_event(lifecycle.ObjectAdded, None)
                    self.assertFalse(body_path.exists())

                    # A different Orca version can still import the displayed file manually.
                    model_objects = []
                    fake_orca.host.app_info.return_value["version"] = "2.5.2"
                    send.reset_mock(side_effect=True)
                    pa_page.on_message(generation)
                    send.assert_not_called()
                    self.assertEqual(pa_page.messages[-1]["hint"], str(placeholder))
                    self.assertFalse(body_path.exists())
                    model_objects = [model()]
                    pa_page.on_lifecycle_event(lifecycle.ObjectAdded, None)
                    self.assertEqual(pa_page.messages[-1]["type"], "wizard_done")
                    self.assertEqual(body_path.read_text(encoding="utf-8"), body)
                    pa_page.on_message({"type": "reset_preparation"})

                    # The native file event may arrive after switching K3D tabs.
                    model_objects = []
                    fake_orca.host.app_info.return_value["version"] = "2.5.3"
                    router.on_message(
                        {"type": "route_message", "route_id": 1, "payload": generation},
                    )
                    send.assert_called_once()
                    router.open_route("max-flowrate")
                    model_objects = [model()]
                    router.on_lifecycle_event(lifecycle.ObjectTransformed, None)
                    self.assertFalse(body_path.exists())
                    router.on_lifecycle_event(lifecycle.ObjectAdded, None)
                    self.assertEqual(body_path.read_text(encoding="utf-8"), body)
                    self.assertEqual(router.active_route.id, 2)
                    self.assertFalse(router.routes["pressure-advance"].controller.waiting_for_model)
                    router.open_route("pressure-advance")
                    router.on_message(
                        {
                            "type": "route_message",
                            "route_id": 1,
                            "payload": {"type": "reset_preparation"},
                        },
                    )
                    launch.assert_not_called()

                model_objects = []
                pa_page.on_message({"type": "check_plate", "webview_locale": "ru-RU"})
                self.assertTrue(pa_page.messages[-1]["ok"])
                model_objects = [SimpleNamespace()]
                pa_page.on_message({"type": "check_plate", "webview_locale": "ru-RU"})
                self.assertFalse(pa_page.messages[-1]["ok"])
                pa_page.on_message({"type": "check_pipeline", "webview_locale": "ru-RU"})
                pipelined = pa_page.messages[-1]
                self.assertEqual(pipelined["step"], "pipeline")
                model_objects = []

                results = [m for m in pa_page.messages if m.get("type") == "samples"][-1]
                self.assertEqual(
                    results["columns"],
                    [
                        "segment",
                        "pa",
                        "smooth_time",
                        "height",
                    ],
                )
                self.assertEqual(len(results["rows"]), 11)
                self.assertEqual(
                    results["rows"][0][2:],
                    [
                        "0.04",
                        "0.4–3",
                    ],
                )
                self.assertEqual(results["rows"][-1][3], "30.2–33")
                self.assertEqual(len(results["secondary"]["rows"]), 4)

                # A 33 mm model would otherwise slice to 32.96 mm on this profile.
                with patch.dict(orca_values, initial_layer_print_height=0.2, layer_height=0.28):
                    pa_page.on_message(generation | {"type": "inspect"})
                    self.assertAlmostEqual(pa_page.controller.placeholder_height_mm, 33.24)

                # Without a process layer height, use 11 segments of 11 layers, excluding the Z offset.
                with patch.dict(
                    orca_values,
                    initial_layer_print_height=0.2,
                    layer_height=[],
                    z_offset=0.15,
                ):
                    overrides = {"bed_temperature_c": 60, "segment_height_mm": 2.37}
                    pa_page.on_message({"type": "inspect", "overrides": overrides})
                    self.assertAlmostEqual(pa_page.controller.placeholder_height_mm, 24.2)

                orca_values["machine_max_speed_x"] = [90, 30]
                pa_page.on_message(
                    {
                        "type": "inspect",
                        "webview_locale": "ru-RU",
                        "overrides": {"bed_temperature_c": 60},
                    },
                )
                limited = [m for m in pa_page.messages if m.get("type") == "samples"][-1]
                self.assertEqual(limited["secondary"]["columns"][-1], "reachable_speed")
                self.assertEqual(
                    [face[-1] for face in limited["secondary"]["rows"]],
                    [90, 100, 90, 100],
                )
                self.assertTrue(any("расчётного пика" in note for note in limited["notes"]))
                del orca_values["machine_max_speed_x"]

                pa_page.on_message(
                    {
                        "type": "inspect",
                        "webview_locale": "ru-RU",
                        "overrides": {"goal": "smooth_time", "bed_temperature_c": 60},
                    },
                )
                smoothed = pa_page.messages[-1]
                self.assertEqual(
                    smoothed["columns"],
                    [
                        "segment",
                        "pa",
                        "smooth_time",
                        "height",
                    ],
                )
                self.assertEqual(smoothed["rows"][0][2], "0.02, 0.03, 0.04, 0.05")
                pa_page.on_message(
                    {
                        "type": "inspect",
                        "webview_locale": "ru-RU",
                        "overrides": {"goal": "acceleration", "bed_temperature_c": 60},
                    },
                )
                accelerated = pa_page.messages[-1]
                self.assertEqual(
                    accelerated["columns"],
                    [
                        "segment",
                        "pa",
                        "smooth_time",
                        "acceleration",
                        "height",
                    ],
                )
                self.assertEqual(
                    accelerated["rows"][0][2:4],
                    [
                        "0.04",
                        "1000, 4000, 7000, 10000",
                    ],
                )
                pa_page.on_message(
                    {
                        "type": "inspect",
                        "webview_locale": "ru-RU",
                        "overrides": {
                            "goal": "flow",
                            "bed_temperature_c": 60,
                            "flow_start_mm3_s": 10,
                            "flow_end_mm3_s": 20,
                        },
                    },
                )
                flowing = pa_page.messages[-1]
                self.assertEqual(
                    flowing["columns"],
                    [
                        "segment",
                        "pa",
                        "smooth_time",
                        "goal_flow",
                        "height",
                    ],
                )
                self.assertEqual(
                    flowing["rows"][0][2:4],
                    [
                        "0.04",
                        "10, 13.333, 16.667, 20",
                    ],
                )
                self.assertEqual(flowing["columns"][-1], "height")
                storage.reset_mock()

                router.on_message({"type": "open", "key": "max-flowrate"})
                self.assertEqual(
                    router.messages[-1],
                    {"type": "route", "key": "max-flowrate", "route_id": 2},
                )
                router.on_message(
                    {
                        "type": "route_message",
                        "route_id": 2,
                        "payload": {"type": "refresh", "webview_locale": "ru-RU"},
                    },
                )
                # storage() is also read by the single-extruder diagnostic probe.
                self.assertTrue(storage.called)
                self.assertEqual(router.messages[-1]["payload"]["type"], "state")
                self.assertEqual(router.messages[-1]["payload"]["profile"][0], "Test Printer")
                self.assertEqual(
                    router.messages[-1]["payload"]["methodology_url"],
                    "https://k3d.tech/calibrations/max_flowrate/",
                )
                baseline = router.messages[-1]["payload"]["settings_revision"]
                self.assertEqual(
                    router.messages[-1]["payload"]["firmwares"],
                    [
                        "marlin",
                        "klipper",
                        "rrf",
                    ],
                )

                router.on_message(
                    {
                        "type": "route_message",
                        "route_id": 2,
                        "payload": {
                            "type": "edit_draft",
                            "key": "nozzle_temperature_c",
                            "value": "215",
                        },
                    },
                )
                orca_values["nozzle_temperature_initial_layer"] = [240]
                flow_page.on_message({"type": "resume", "webview_locale": "ru-RU"})
                self.assertEqual(flow_page.messages[-2]["values"]["nozzle_temperature_c"][0], 210)
                self.assertEqual(flow_page.messages[-2]["draft"], {"nozzle_temperature_c": "215"})
                self.assertEqual(flow_page.messages[-1]["type"], "settings_check")
                self.assertNotEqual(flow_page.messages[-1]["revision"], baseline)

                flow_page.on_message({"type": "refresh", "webview_locale": "ru-RU"})
                updated_route = router.messages[-1]["payload"]
                self.assertEqual(updated_route["type"], "shared_state")
                self.assertEqual(updated_route["values"]["nozzle_temperature_c"][0], 240)
                self.assertEqual(updated_route["draft"], {"nozzle_temperature_c": "215"})

                custom_translation = {"locale": "ru", "strings": {"title": "Проверка перевода"}}
                router.on_message(
                    {
                        "type": "route_message",
                        "route_id": 2,
                        "payload": {"type": "translation", "text": json.dumps(custom_translation)},
                    },
                )
                self.assertEqual(flow_page.messages[-1]["catalog"]["title"], "Проверка перевода")
                self.assertEqual(
                    json.loads((directory / "language.json").read_text(encoding="utf-8")),
                    {
                        "language": "ru",
                        "custom": {"ru": {"title": "Проверка перевода"}},
                    },
                )
                flow_page.on_message({"type": "clear_translations", "webview_locale": "ru-RU"})
                self.assertEqual(
                    router.messages[-1]["payload"]["catalog"]["title"],
                    "Калибровка максимального объёмного расхода",
                )

                live_edit = {
                    "type": "edit_draft",
                    "key": "deretract_speed_mm_s",
                    "value": "0,5",
                    "edit_id": 1,
                }
                flow_page.on_message(live_edit)
                error = {"key": "error.range_or_zero", "values": {"minimum": 1, "maximum": 300}}
                self.assertEqual(
                    flow_page.messages[-1],
                    {
                        "type": "draft_validation",
                        "field": "deretract_speed_mm_s",
                        "edit_id": 1,
                        "error": error,
                    },
                )
                self.assertEqual(
                    router.messages[-1]["payload"]["draft_errors"],
                    {"deretract_speed_mm_s": error},
                )
                flow_page.on_message({"type": "resume", "webview_locale": "ru-RU"})
                self.assertEqual(
                    flow_page.messages[-2]["draft_errors"],
                    {"deretract_speed_mm_s": error},
                )
                flow_page.on_message(live_edit | {"value": "0", "edit_id": 2})
                self.assertIsNone(flow_page.messages[-1]["error"])
                self.assertEqual(router.messages[-1]["payload"]["draft_errors"], {})

                # Valid JSON still uses the same polygon geometry validator as calculation.
                flow_page.on_message(
                    live_edit
                    | {"key": "bed_polygon", "value": "[[0,0],[1,1],[0,1],[1,0]]", "edit_id": 3},
                )
                polygon_error = flow_page.messages[-1]["error"]
                assert polygon_error is not None
                self.assertEqual(polygon_error["key"], "error.polygon")
                flow_page.on_message(
                    live_edit
                    | {
                        "key": "bed_polygon",
                        "value": "[[0,0],[220,0],[220,220],[0,220]]",
                        "edit_id": 4,
                    },
                )
                self.assertIsNone(flow_page.messages[-1]["error"])
                flow_page.on_message(
                    live_edit
                    | {"key": "bed_polygon", "value": "0x0,220x0,220x220,0x220", "edit_id": 5},
                )
                self.assertIsNone(flow_page.messages[-1]["error"])
                flow_page.on_message(
                    live_edit
                    | {
                        "key": "bed_exclusions",
                        "value": '["10x10","20x10","20x20","10x20"]',
                        "edit_id": 6,
                    },
                )
                self.assertIsNone(flow_page.messages[-1]["error"])

                flow_page.on_message({"type": "clear_draft"})
                self.assertEqual(
                    router.messages[-1]["payload"],
                    {"type": "draft", "draft": {}, "draft_errors": {}},
                )
                router.on_message({"type": "open", "key": "pressure-advance"})
                self.assertEqual(
                    router.messages[-1],
                    {"type": "route", "key": "pressure-advance", "route_id": 1},
                )
                flow_page.on_message(
                    {"type": "edit_draft", "key": "nozzle_temperature_c", "value": "245"},
                )
                self.assertEqual(router.messages[-1]["route_id"], 2)
                self.assertEqual(
                    router.messages[-1]["payload"]["draft"],
                    {"nozzle_temperature_c": "245"},
                )
                # Hidden tabs can receive shared state, but cannot trigger actions in Orca.
                message_count = len(router.messages)
                storage_count = storage.call_count
                router.on_message(
                    {"type": "route_message", "route_id": 2, "payload": {"type": "generate"}},
                )
                self.assertEqual(len(router.messages), message_count)
                self.assertEqual(storage.call_count, storage_count)

                router.on_message({"type": "open", "key": "max-flowrate"})
                self.assertEqual(
                    router.messages[-1],
                    {"type": "route", "key": "max-flowrate", "route_id": 2},
                )
                router.on_message(
                    {
                        "type": "route_message",
                        "route_id": 2,
                        "payload": {
                            "type": "check_settings",
                            "base_revision": updated_route["settings_revision"],
                        },
                    },
                )
                self.assertEqual(router.messages[-1]["payload"]["type"], "settings_check")

                router.on_message({"type": "open", "key": "retraction"})
                self.assertEqual(
                    router.messages[-1],
                    {"type": "route", "key": "retraction", "route_id": 3},
                )
                router.on_message(
                    {
                        "type": "route_message",
                        "route_id": 3,
                        "payload": {"type": "resume", "webview_locale": "ru-RU"},
                    },
                )
                state = router.messages[-1]["payload"]
                self.assertEqual(
                    state["methodology_url"],
                    "https://k3d.tech/calibrations/retractions/",
                )
                with patch("webbrowser.open_new_tab", return_value=True) as open_browser:
                    router.on_message(
                        {
                            "type": "route_message",
                            "route_id": 3,
                            "payload": {"type": "open_methodology", "url": "https://example.com"},
                        },
                    )
                    open_browser.assert_called_once_with(state["methodology_url"])

                router.on_message(
                    {
                        "type": "route_message",
                        "route_id": 3,
                        "payload": {
                            "type": "edit_draft",
                            "key": "retract_length_top_mm",
                            "value": "0",
                        },
                    },
                )
                retract_page.on_message({"type": "resume", "webview_locale": "ru-RU"})
                self.assertEqual(retract_page.messages[-2]["draft"], {"retract_length_top_mm": "0"})
                retract_page.on_message(
                    {
                        "type": "inspect",
                        "webview_locale": "ru-RU",
                        "overrides": {"bed_temperature_c": 60, "retract_length_top_mm": "0"},
                    },
                )
                results = retract_page.messages[-1]
                self.assertEqual(
                    results["columns"],
                    [
                        "segment",
                        "z",
                        "retract_length",
                        "retract_speed",
                    ],
                )
                self.assertEqual(results["rows"][-1], [10, 27.25, 0, 30])

                # With the Accuracy capability disabled, Orca only dispatches to the router.
                router.on_message({"type": "open", "key": "accuracy"})
                route_id = router.messages[-1]["route_id"]
                fake_orca.host.app_info = lambda: {"language": "en_US"}
                router.on_message(
                    {
                        "type": "route_message",
                        "route_id": route_id,
                        "payload": {
                            "type": "language",
                            "language": "ru",
                            "webview_locale": "en-US",
                        },
                    },
                )
                run_storage = importlib.import_module(
                    "k3d_kalibrators.accuracy.integration.storage",
                ).AccuracyStorage(directory)
                run = {
                    "id": "a" * 32,
                    "created": "2026-01-01",
                    "verified": False,
                    "applied": False,
                    "profile": {
                        "printer": "Test Printer",
                        "filament": "Test Filament",
                        "nozzle": 0.4,
                        "tool": 1,
                    },
                    "baseline_contour": 0.0,
                    "before": {
                        item["code"]: item["nominal_mm"]
                        for item in router.messages[-1]["payload"]["dimensions"]
                    },
                    "correction": {"scale_x": 1.02, "scale_y": 1.03, "contour_mm": 0.0},
                }
                run_storage.save_run(run)
                router.on_message({"type": "open", "key": "max-flowrate"})
                instance = SimpleNamespace(
                    printable=True,
                    id=lambda: 1,
                    scaling_factor=Mock(return_value=(1, 1, 1)),
                )
                model_objects = [
                    SimpleNamespace(
                        name="Cube",
                        is_mm_painted=lambda: False,
                        config_value=Mock(return_value=None),
                        volumes=list,
                        instances=lambda: [instance],
                    ),
                ]
                router.on_lifecycle_event(lifecycle.ObjectTransformed, None)
                notify.assert_not_called()
                run_storage.save_run(run | {"applied": True})
                router.on_lifecycle_event(lifecycle.SliceStarted, None)
                notify.assert_not_called()
                router.on_lifecycle_event(lifecycle.ObjectTransformed, None)
                self.assertIn("поправки отличаются", notify.call_args.args[1])
                # Enabling the tab must not duplicate a notification from the same edit.
                accuracy_page.on_lifecycle_event(lifecycle.ObjectTransformed, None)
                notify.assert_called_once()
                instance.scaling_factor.return_value = (1.02, 1.03, 1)
                accuracy_page.on_lifecycle_event(lifecycle.ObjectTransformed, None)
                notify.assert_called_once()
                accuracy_page.on_message(
                    {"type": "language", "language": "auto", "webview_locale": "en-US"},
                )
                fake_orca.host.app_info = lambda: {"language": "ru_RU"}
                instance.scaling_factor.return_value = (1, 1, 1)
                accuracy_page.on_lifecycle_event(lifecycle.ObjectTransformed, None)
                self.assertEqual(notify.call_count, 2)
                self.assertIn("поправки отличаются", notify.call_args.args[1])

                # A part override takes precedence over the object filament.
                # The renamed file is recognized by the embedded marker.
                marker = "b" * 32
                rotated = Mock(return_value=(0, 0, 0))
                instance.offset = lambda: (10, 20, 15)
                instance.rotation = rotated
                instance.scaling_factor.return_value = (1.02, 1.03, 2)
                model_objects[0].config_value = {"extruder": 2}.get
                model_objects[0].volumes = lambda: [
                    SimpleNamespace(config_value=Mock(return_value=1)),
                ]
                run_storage.write(
                    run_storage.path(marker, ".receipt.json"),
                    {
                        "entries": [
                            {
                                "name": "Cube",
                                "transform": [1.02, 0, 0, 0, 1.03, 0, 0, 0, 1, 10, 20, 15],
                                "contour": 0,
                            },
                        ],
                    },
                )

                def export_marked_project(path: Path) -> None:
                    with ZipFile(path, "w") as archive:
                        archive.writestr(
                            "3D/3dmodel.model",
                            f'<model><metadata name="K3DAccuracyReceipt">{marker}'
                            "</metadata><resources/></model>",
                        )

                export = Mock(side_effect=export_marked_project)
                fake_orca.host.plater = lambda: SimpleNamespace(
                    project_path=lambda: "renamed.3mf",
                    export_3mf_copy=export,
                )
                notify.reset_mock()
                router.on_lifecycle_event(lifecycle.ObjectTransformed, None)
                notify.assert_not_called()
                rotated.return_value = (0, 0, pi / 2)
                router.on_lifecycle_event(lifecycle.ObjectTransformed, None)
                export.assert_called_once()
                notify.assert_called_once()

                # One shared language selection updates every other calibrator.
                pages_before = {
                    page: len(page.messages) for page in (pa_page, retract_page, accuracy_page)
                }
                flow_page.on_message(
                    {"type": "language", "language": "en", "webview_locale": "ru-RU"},
                )
                self.assertEqual(
                    json.loads((directory / "language.json").read_text(encoding="utf-8"))[
                        "language"
                    ],
                    "en",
                )
                for page, before in pages_before.items():
                    self.assertTrue(
                        any(
                            message.get("type") == "state" and message.get("language") == "en"
                            for message in page.messages[before:]
                        ),
                    )

                router.on_message({"type": "ready", "locale": "ru-RU"})
                self.assertEqual(router.messages[-1]["type"], "choices")
                router.on_message({"type": "open", "key": "max-flowrate"})
                self.assertEqual(
                    router.messages[-1],
                    {"type": "route", "key": "max-flowrate", "route_id": 5},
                )
                message_count = len(router.messages)
                router.on_message(
                    {"type": "route_message", "route_id": 2, "payload": {"type": "generate"}},
                )
                flow_page.on_message(
                    {"type": "edit_draft", "key": "nozzle_temperature_c", "value": "260"},
                )
                self.assertEqual(len(router.messages), message_count)


if __name__ == "__main__":
    unittest.main()
