"""Check the packaged pages and the routing contract."""

import importlib
import json
from math import pi
from pathlib import Path
import runpy
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile


class PagesBase:
    def __init__(self):
        self.messages = []

    def post_message(self, message):
        self.messages.append(message)


class CollectionTests(unittest.TestCase):
    def test_wheel_registers_only_pages_and_routes_messages_in_the_pages_callback(self):
        plugin_directory = Path(__file__).resolve().parents[1]
        builder = runpy.run_path(str(plugin_directory.parents[1] / "tools" / "build_wheel.py"))["build"]
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            wheel = builder(plugin_directory, directory)
            extracted = directory / "__whl_extracted__" / wheel.stem
            with ZipFile(wheel) as archive:
                archive.extractall(extracted)
                paths = set(archive.namelist())
                for package in ("ui", "max_flowrate/ui", "pressure_advance/ui", "retraction/ui", "accuracy/ui"):
                    data_directory = f"k3d_calibrators/{package}"
                    for resource in ("i18n/en.json", "i18n/ru.json"):
                        self.assertIn(f"{data_directory}/{resource}", paths)
                for extension in ("html", "css", "js"):
                    self.assertIn(f"k3d_calibrators/ui/assets/page.{extension}", paths)
                    self.assertIn(f"k3d_calibrators/common/calibration_view/page.{extension}", paths)

            plugin_classes = []
            registered_capabilities = []
            storage = Mock(return_value=directory)

            def register_plugin(entrypoint):
                plugin_classes.append(entrypoint)
                return entrypoint

            orca_values = {
                "nozzle_diameter": [0.4], "nozzle_temperature_initial_layer": [210],
                "printable_area": [[0, 0], [220, 0], [220, 220], [0, 220]],
                "printable_height": 250, "gcode_flavor": "klipper", "hot_plate_temp_initial_layer": [60],
                "machine_start_gcode": "G28", "machine_end_gcode": "M104 S0",
                "default_acceleration": 5000, "outer_wall_acceleration": "60%",
                "filament_flow_ratio": [0.98], "fan_max_speed": [75],
            }
            bundle = SimpleNamespace(
                current_printer_preset=lambda: SimpleNamespace(name="Test Printer"),
                current_process_preset=lambda: SimpleNamespace(name="Test Process"),
                current_filament_preset_names=lambda: ["Test Filament"],
                full_config_value=orca_values.get,
            )

            model_objects = Mock(return_value=[])
            warning = Mock()
            notify = Mock()
            lifecycle = SimpleNamespace(ObjectTransformed="transform", SliceStarted="slice")
            fake_orca = SimpleNamespace(
                base=object, plugin=register_plugin, register_capability=registered_capabilities.append,
                pages=SimpleNamespace(PagesPluginCapabilityBase=PagesBase),
                LifecycleEvent=lifecycle,
                host=SimpleNamespace(plugin=SimpleNamespace(storage=storage), preset_bundle=lambda: bundle,
                                     model=lambda: SimpleNamespace(objects=model_objects, id=lambda: 1),
                                     plater=lambda: SimpleNamespace(project_path=lambda: ""),
                                     ui=SimpleNamespace(message=warning, push_notification=notify,
                                                        NotificationLevel=SimpleNamespace(WarningNotificationLevel="warning"))),
            )
            with patch.dict(sys.modules, {"orca": fake_orca}), patch.object(sys, "path", [str(extracted), *sys.path]):
                collection = importlib.import_module("k3d_calibrators")
                self.assertEqual(plugin_classes, [collection.K3DCalibratorsPlugin])
                collection.K3DCalibratorsPlugin().register_capabilities()
                router, flow_page, pa_page, retract_page, accuracy_page = [capability() for capability in registered_capabilities]
                self.assertEqual([page.get_name() for page in (router, flow_page, pa_page, retract_page, accuracy_page)], [
                    "K3D Calibrators", "K3D Max Flowrate", "K3D Pressure Advance", "K3D Retraction", "K3D Accuracy",
                ])
                self.assertIn('id="generate"', flow_page.get_ui())
                self.assertIn('id="generate"', pa_page.get_ui())
                self.assertIn('id="generate"', retract_page.get_ui())
                self.assertIn('id="methodology"', retract_page.get_ui())
                self.assertIn('id="capture"', accuracy_page.get_ui())
                self.assertIn('class="preferences-content panel"', accuracy_page.get_ui())
                self.assertNotIn("<!-- calibration heading -->", accuracy_page.get_ui())
                self.assertIn('id="zero-contour"', accuracy_page.get_ui())
                self.assertIn('aria-describedby="contour-explanation contour-delta"', accuracy_page.get_ui())
                self.assertIn('id="delete-run"', accuracy_page.get_ui())
                accuracy_page.on_message({"type": "ready", "webview_locale": "ru-RU"})
                self.assertEqual(accuracy_page.messages[-1]["strings"]["title"], "Точность печати K3D")
                self.assertIn("к исходному контуру Orca", accuracy_page.messages[-1]["strings"]["contour_explanation"])
                storage.reset_mock()
                for page, script_function in ((router, "showRoute"), (flow_page, "shareFieldEdit"), (pa_page, "orcaBridge")):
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
                self.assertIn('attachShadow({mode: "open"})', catalog_html)
                self.assertIn('id="choices" role="tablist"', catalog_html)
                self.assertNotIn('id="back"', catalog_html)
                self.assertNotIn("iframe", catalog_html)
                self.assertNotIn("<!-- calculator templates -->", catalog_html)
                router.on_message({"type": "ready", "locale": "ru-RU"})
                self.assertEqual([item["key"] for item in router.messages[-1]["items"]],
                                 ["max-flowrate", "pressure-advance", "retraction", "accuracy"])
                self.assertFalse(router.messages[-1]["items"][1]["in_development"])
                self.assertEqual(router.messages[-1]["strings"]["title"], "Калибраторы K3D")
                router.on_message({"type": "open", "key": "pressure-advance"})
                self.assertEqual(router.messages[-1], {"type": "route", "key": "pressure-advance", "route_id": 1})
                router.on_message({"type": "route_message", "route_id": 1,
                                   "payload": {"type": "resume", "webview_locale": "ru-RU"}})
                pa_state = router.messages[-1]["payload"]
                self.assertEqual(pa_state["type"], "state")
                self.assertEqual(pa_state["methodology_url"], "https://k3d.tech/calibrations/la/")
                self.assertIn("Pressure Advance", pa_state["catalog"]["title"])
                self.assertEqual(pa_state["values"]["nozzle_temperature_c"][0], 210)
                router.on_message({"type": "route_message", "route_id": 1,
                                   "payload": {"type": "edit_draft", "key": "goal", "value": "flow"}})
                pa_page.on_message({"type": "resume", "webview_locale": "ru-RU"})
                self.assertEqual(pa_page.messages[-2]["draft"], {"goal": "flow"})
                self.assertEqual(pa_state["values"]["acceleration_mm_s2"], [3000, "outer_wall_acceleration"])
                self.assertEqual(pa_state["values"]["flow_percent"], [98, "filament_flow_ratio"])
                self.assertEqual(pa_state["values"]["fan_percent"], [75, "fan_max_speed"])

                generation = {"type": "generate", "webview_locale": "ru-RU", "overrides": {"bed_temperature_c": 60}}
                model_objects.return_value = [object()]
                pa_page.on_message(generation)
                warning.assert_called_once()
                self.assertEqual(pa_page.messages[-1]["type"], "errors")
                self.assertFalse((directory / "jobs").exists())

                model_objects.return_value = []
                preview = type(pa_page.controller)
                with patch.object(preview, "show_preview") as open_preview:
                    pa_page.on_message(generation)
                    open_preview.assert_called_once()
                    path = open_preview.call_args.args[0]
                self.assertIn("SET_PRESSURE_ADVANCE ADVANCE=0.1", path.read_text(encoding="utf-8"))
                results = pa_page.messages[-2]
                self.assertEqual(results["columns"], ["segment", "pa", "z"])
                self.assertEqual(len(results["rows"]), 11)
                self.assertEqual(len(results["secondary"]["rows"]), 4)
                orca_values["machine_max_speed_x"] = [90, 30]
                pa_page.on_message({"type": "inspect", "webview_locale": "ru-RU",
                                    "overrides": {"bed_temperature_c": 60}})
                limited = pa_page.messages[-1]
                self.assertEqual(limited["secondary"]["columns"][-1], "reachable_speed")
                self.assertEqual([face[-1] for face in limited["secondary"]["rows"]], [90, 100, 90, 100])
                self.assertTrue(any("расчётного пика" in note for note in limited["notes"]))
                del orca_values["machine_max_speed_x"]
                storage.reset_mock()

                router.on_message({"type": "open", "key": "max-flowrate"})
                self.assertEqual(router.messages[-1], {"type": "route", "key": "max-flowrate", "route_id": 2})
                router.on_message({"type": "route_message", "route_id": 2,
                                   "payload": {"type": "refresh", "webview_locale": "ru-RU"}})
                storage.assert_called_once()
                self.assertEqual(router.messages[-1]["payload"]["type"], "state")
                self.assertEqual(router.messages[-1]["payload"]["profile"][0], "Test Printer")
                self.assertEqual(router.messages[-1]["payload"]["methodology_url"],
                                 "https://k3d.tech/calibrations/max_flowrate/")
                baseline = router.messages[-1]["payload"]["settings_revision"]
                self.assertEqual(router.messages[-1]["payload"]["firmwares"], ["marlin", "klipper", "rrf"])

                router.on_message({"type": "route_message", "route_id": 2,
                                   "payload": {"type": "edit_draft", "key": "nozzle_temperature_c", "value": "215"}})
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
                router.on_message({"type": "route_message", "route_id": 2,
                                   "payload": {"type": "translation", "text": json.dumps(custom_translation)}})
                self.assertEqual(flow_page.messages[-1]["catalog"]["title"], "Проверка перевода")
                self.assertEqual(json.loads((directory / "language.json").read_text(encoding="utf-8")), {
                    "language": "ru", "custom": {"ru": {"title": "Проверка перевода"}},
                })
                flow_page.on_message({"type": "clear_translations", "webview_locale": "ru-RU"})
                self.assertEqual(router.messages[-1]["payload"]["catalog"]["title"], "Объёмный расход K3D")

                live_edit = {"type": "edit_draft", "key": "deretract_speed_mm_s", "value": "0,5", "edit_id": 1}
                flow_page.on_message(live_edit)
                error = {"key": "error.range_or_zero", "values": {"minimum": 1, "maximum": 300}}
                self.assertEqual(flow_page.messages[-1], {"type": "draft_validation", "field": "deretract_speed_mm_s",
                                                         "edit_id": 1, "error": error})
                self.assertEqual(router.messages[-1]["payload"]["draft_errors"], {"deretract_speed_mm_s": error})
                flow_page.on_message({"type": "resume", "webview_locale": "ru-RU"})
                self.assertEqual(flow_page.messages[-2]["draft_errors"], {"deretract_speed_mm_s": error})
                flow_page.on_message(live_edit | {"value": "0", "edit_id": 2})
                self.assertIsNone(flow_page.messages[-1]["error"])
                self.assertEqual(router.messages[-1]["payload"]["draft_errors"], {})

                # Valid JSON still uses the same polygon geometry validator as calculation.
                flow_page.on_message(live_edit | {"key": "bed_polygon", "value": "[[0,0],[1,1],[0,1],[1,0]]",
                                                  "edit_id": 3})
                self.assertEqual(flow_page.messages[-1]["error"]["key"], "error.polygon")
                flow_page.on_message(live_edit | {"key": "bed_polygon", "value": "[[0,0],[220,0],[220,220],[0,220]]",
                                                  "edit_id": 4})
                self.assertIsNone(flow_page.messages[-1]["error"])

                flow_page.on_message({"type": "clear_draft"})
                self.assertEqual(router.messages[-1]["payload"], {"type": "draft", "draft": {}, "draft_errors": {}})
                router.on_message({"type": "open", "key": "pressure-advance"})
                self.assertEqual(router.messages[-1], {"type": "route", "key": "pressure-advance", "route_id": 1})
                flow_page.on_message({"type": "edit_draft", "key": "nozzle_temperature_c", "value": "245"})
                self.assertEqual(router.messages[-1]["route_id"], 2)
                self.assertEqual(router.messages[-1]["payload"]["draft"], {"nozzle_temperature_c": "245"})
                # Hidden tabs can receive shared state, but cannot trigger actions in Orca.
                message_count = len(router.messages)
                storage_count = storage.call_count
                router.on_message({"type": "route_message", "route_id": 2, "payload": {"type": "generate"}})
                self.assertEqual(len(router.messages), message_count)
                self.assertEqual(storage.call_count, storage_count)

                router.on_message({"type": "open", "key": "max-flowrate"})
                self.assertEqual(router.messages[-1], {"type": "route", "key": "max-flowrate", "route_id": 2})
                router.on_message({"type": "route_message", "route_id": 2,
                                   "payload": {"type": "check_settings", "base_revision": updated_route["settings_revision"]}})
                self.assertEqual(router.messages[-1]["payload"]["type"], "settings_check")

                router.on_message({"type": "open", "key": "retraction"})
                self.assertEqual(router.messages[-1], {"type": "route", "key": "retraction", "route_id": 3})
                router.on_message({"type": "route_message", "route_id": 3,
                                   "payload": {"type": "resume", "webview_locale": "ru-RU"}})
                state = router.messages[-1]["payload"]
                self.assertEqual(state["methodology_url"], "https://k3d.tech/calibrations/retractions/")
                with patch("webbrowser.open_new_tab", return_value=True) as open_browser:
                    router.on_message({"type": "route_message", "route_id": 3,
                                       "payload": {"type": "open_methodology", "url": "https://example.com"}})
                    open_browser.assert_called_once_with(state["methodology_url"])

                router.on_message({"type": "route_message", "route_id": 3, "payload": {
                    "type": "edit_draft", "key": "retract_length_top_mm", "value": "0",
                }})
                retract_page.on_message({"type": "resume", "webview_locale": "ru-RU"})
                self.assertEqual(retract_page.messages[-2]["draft"], {"retract_length_top_mm": "0"})
                retract_page.on_message({"type": "inspect", "webview_locale": "ru-RU",
                                         "overrides": {"bed_temperature_c": 60, "retract_length_top_mm": "0"}})
                results = retract_page.messages[-1]
                self.assertEqual(results["columns"], ["segment", "z", "retract_length", "retract_speed"])
                self.assertEqual(results["rows"][-1], [10, 27.25, 0, 30])

                # With the Accuracy capability disabled, Orca only dispatches to the router.
                router.on_message({"type": "open", "key": "accuracy"})
                route_id = router.messages[-1]["route_id"]
                fake_orca.host.app_info = lambda: {"language": "en_US"}
                router.on_message({"type": "route_message", "route_id": route_id, "payload": {
                    "type": "language", "language": "ru", "webview_locale": "en-US",
                }})
                run_storage = importlib.import_module("k3d_calibrators.accuracy.integration.storage").AccuracyStorage(directory)
                run = {"id": "a" * 32, "created": "2026-01-01", "verified": False, "applied": False,
                       "profile": {"printer": "Test Printer", "filament": "Test Filament", "nozzle": 0.4, "tool": 1},
                       "baseline_contour": 0.0,
                       "before": {item["code"]: item["nominal_mm"] for item in router.messages[-1]["payload"]["dimensions"]},
                       "correction": {"scale_x": 1.02, "scale_y": 1.03, "contour_mm": 0.0}}
                run_storage.save_run(run)
                router.on_message({"type": "open", "key": "max-flowrate"})
                instance = SimpleNamespace(printable=True, id=lambda: 1, scaling_factor=Mock(return_value=(1, 1, 1)))
                model_objects.return_value = [SimpleNamespace(name="Cube", is_mm_painted=lambda: False,
                    config_value=lambda key: None, volumes=lambda: [], instances=lambda: [instance])]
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
                accuracy_page.on_message({"type": "language", "language": "auto", "webview_locale": "en-US"})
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
                model_objects.return_value[0].config_value = lambda key: 2 if key == "extruder" else None
                model_objects.return_value[0].volumes = lambda: [SimpleNamespace(config_value=lambda key: 1)]
                run_storage.write(run_storage.path(marker, ".receipt.json"), {"entries": [
                    {"name": "Cube", "transform": [1.02, 0, 0, 0, 1.03, 0, 0, 0, 1, 10, 20, 15], "contour": 0},
                ]})

                def export_marked_project(path):
                    with ZipFile(path, "w") as archive:
                        archive.writestr("3D/3dmodel.model", f'<model><metadata name="K3DAccuracyReceipt">{marker}'
                                         '</metadata><resources/></model>')

                export = Mock(side_effect=export_marked_project)
                fake_orca.host.plater = lambda: SimpleNamespace(project_path=lambda: "renamed.3mf", export_3mf_copy=export)
                notify.reset_mock()
                router.on_lifecycle_event(lifecycle.ObjectTransformed, None)
                notify.assert_not_called()
                rotated.return_value = (0, 0, pi / 2)
                router.on_lifecycle_event(lifecycle.ObjectTransformed, None)
                export.assert_called_once()
                notify.assert_called_once()

                router.on_message({"type": "ready", "locale": "ru-RU"})
                self.assertEqual(router.messages[-1]["type"], "choices")
                router.on_message({"type": "open", "key": "max-flowrate"})
                self.assertEqual(router.messages[-1], {"type": "route", "key": "max-flowrate", "route_id": 5})
                message_count = len(router.messages)
                router.on_message({"type": "route_message", "route_id": 2, "payload": {"type": "generate"}})
                flow_page.on_message({"type": "edit_draft", "key": "nozzle_temperature_c", "value": "260"})
                self.assertEqual(len(router.messages), message_count)


if __name__ == "__main__":
    unittest.main()
