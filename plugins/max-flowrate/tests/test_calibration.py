"""Regression cases for the K3D geometry and the emitted machine state."""

from dataclasses import replace
import importlib
from math import cos, pi, sin
from pathlib import Path
import re
import runpy
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

# Import the pure modules from the standalone wheel layout, so this suite also
# checks the same relative imports and packaged catalogs Orca will see.
_plugin_directory = Path(__file__).resolve().parents[1]
_build = runpy.run_path(str(_plugin_directory.parents[1] / "tools" / "build_wheel.py"))["build"]
_installation = tempfile.TemporaryDirectory()
_extracted = Path(_installation.name) / "installed"
with ZipFile(_build(_plugin_directory, Path(_installation.name))) as archive:
    archive.extractall(_extracted)
sys.path.insert(0, str(_extracted))
try:
    from k3d_max_flowrate.common.geometry import Rectangle
    from k3d_max_flowrate.common.locale import host_locale
    from k3d_max_flowrate.common.motion import MotionWriter
    from k3d_max_flowrate.common.orca_workspace import resolve_workspace
    from k3d_max_flowrate.common.preview import deliver_copydata, orca_argument_list
    from k3d_max_flowrate.max_flowrate.domain.calibration import Settings, flow_steps, make_plan
    from k3d_max_flowrate.max_flowrate.domain.errors import CalibrationError
    from k3d_max_flowrate.max_flowrate.domain.geometry import Bed
    from k3d_max_flowrate.max_flowrate.gcode.renderer import generate_gcode
    from k3d_max_flowrate.max_flowrate.gcode.templates import render_template
    from k3d_max_flowrate.max_flowrate.integration.orca_settings import (
        machine_gcode, nullable_number_at, orca_boolean, read_snapshot,
    )
    from k3d_max_flowrate.max_flowrate.parameters import FIELDS, resolve_fields
    from k3d_max_flowrate.max_flowrate.ui.localization import CATALOGS, messages, read_translation
finally:
    sys.path.remove(str(_extracted))


def tearDownModule():
    _installation.cleanup()


BASE_SETTINGS = Settings(
    nozzle_diameter_mm=0.4, filament_diameter_mm=1.75, z_offset_mm=0,
    nozzle_temperature_c=210, bed_temperature_c=60, chamber_temperature_c=0,
    print_speed_mm_s=20, travel_speed_mm_s=200,
    start_flow_mm3_s=5, end_flow_mm3_s=25, flow_step_mm3_s=2, filament_per_sample_mm=200,
    retract_length_mm=1, retract_speed_mm_s=35, deretract_speed_mm_s=35,
    relative_extrusion=True, firmware_retraction=False, acceleration_mm_s2=5000,
    firmware="marlin", start_gcode="G28\nM109 S$HOTTEMP\nM190 S$BEDTEMP",
    end_gcode="M104 S0\nM140 S0",
)
RECTANGULAR_BED = Bed(((0, 0), (235, 0), (235, 235), (0, 235)))


def render(settings=BASE_SETTINGS, bed=RECTANGULAR_BED, object_definition=False):
    return generate_gcode(settings, make_plan(settings, bed), tool_index=0, filament_index=0,
                          klipper_object_definition=object_definition)


class CalibrationTests(unittest.TestCase):
    def test_steps_include_end_once_for_fractional_and_reverse_ranges(self):
        self.assertEqual(flow_steps(5, 10, 2), [5, 7, 9, 10])
        self.assertEqual(flow_steps(10, 5, 2), [5, 7, 9, 10])
        self.assertEqual(flow_steps(1, 1.3, 0.1), [1, 1.1, 1.2, 1.3])
        self.assertEqual(flow_steps(10, 10, 2), [10])

    def test_default_first_sample_matches_k3d_formula_and_layout(self):
        plan = make_plan(BASE_SETTINGS, RECTANGULAR_BED)
        sample = plan.samples[0]
        self.assertEqual((sample.start_x_mm, sample.start_y_mm, sample.line_count), (5, 10, 10))
        self.assertAlmostEqual(sample.bead.height_mm, 0.374199, places=5)
        self.assertAlmostEqual(sample.bead.width_mm, sample.bead.height_mm * 2)
        self.assertAlmostEqual(sample.line_length_mm, 192.422550, places=5)

    def test_clamped_bead_preserves_distinct_low_flow_steps(self):
        settings = replace(BASE_SETTINGS, nozzle_diameter_mm=2, start_flow_mm3_s=1,
                           end_flow_mm3_s=2, flow_step_mm3_s=0.5)
        plan = make_plan(settings, RECTANGULAR_BED)
        self.assertEqual([round(sample.actual_flow_mm3_s, 3) for sample in plan.samples], [1, 1.5, 2])
        sample_gcode = render(settings).split("; Sample 1:", 1)[1]
        rates = re.findall(r"^G1 Y[\d.]+ E[\d.]+ F([\d.]+)$", sample_gcode, re.M)
        self.assertEqual(set(rates), {f"{flow * 60 / (1 + pi / 4):.3f}" for flow in (1, 1.5, 2)})
        with self.assertRaisesRegex(CalibrationError, "error.flow_resolution"):
            make_plan(replace(settings, end_flow_mm3_s=1.00001), RECTANGULAR_BED)

    def test_samples_emit_same_filament_in_absolute_and_relative_modes(self):
        for relative in (True, False):
            settings = replace(BASE_SETTINGS, relative_extrusion=relative)
            sample_blocks = re.split(r"; Sample \d+: .*?\n", render(settings))[1:]
            self.assertGreater(len(sample_blocks), 1)
            for block in sample_blocks:
                extruder_values = [float(value) for value in re.findall(r"^G1 [^;\n]*\bE(-?[\d.]+)", block, re.M)]
                if relative:
                    self.assertAlmostEqual(sum(extruder_values), 200, places=3)
                else:
                    # The first two E values are retract and recover.
                    self.assertAlmostEqual(extruder_values[-1] - extruder_values[1], 200, places=3)

    def test_circular_bed_and_exclusions(self):
        circle = tuple((110 * cos(i * pi / 24), 110 * sin(i * pi / 24)) for i in range(48))
        circle_bed = Bed(circle)
        plan = make_plan(BASE_SETTINGS, circle_bed)
        self.assertTrue(circle_bed.contains(plan.area))
        obstacle = ((0, 0), (40, 0), (40, 55), (0, 55))
        bed = replace(RECTANGULAR_BED, excluded_polygons_mm=(obstacle,))
        self.assertTrue(bed.contains(make_plan(BASE_SETTINGS, bed).area))

    def test_partial_range_and_invalid_z(self):
        settings = replace(BASE_SETTINGS, end_flow_mm3_s=40, flow_step_mm3_s=0.1)
        plan = make_plan(settings, RECTANGULAR_BED)
        self.assertGreater(plan.omitted_count, 0)
        self.assertEqual(len(plan.samples) + plan.omitted_count, 351)
        with self.assertRaisesRegex(CalibrationError, "error.bed_or_z"):
            make_plan(replace(BASE_SETTINGS, z_offset_mm=-0.5), RECTANGULAR_BED)
        with self.assertRaisesRegex(CalibrationError, "error.motion_zero_z"):
            render(replace(BASE_SETTINGS, z_offset_mm=-0.3741))

    def test_firmware_hooks_and_start_template(self):
        klipper = replace(BASE_SETTINGS, firmware="klipper", firmware_retraction=True)
        output = render(klipper, object_definition=True)
        self.assertLess(output.index("EXCLUDE_OBJECT_DEFINE"), output.index("G28"))
        self.assertIn("G10 ; Firmware retract", output)
        self.assertIn("G11 ; Firmware recover", output)
        self.assertNotIn("EXCLUDE_OBJECT_DEFINE", render())
        self.assertIn("; CHANGE_LAYER\n", output)
        self.assertIn("M109 S210", output)
        self.assertEqual(render_template("M109 S{nozzle_temperature[initial_extruder]} ; [note]",
                                         klipper, 0, 0, "start_gcode"),
                         ["M109 S210 ; [note]"])
        self.assertEqual(render_template("T[initial_no_support_extruder]", klipper, 1, 0, "start_gcode"), ["T1"])
        with self.assertRaisesRegex(CalibrationError, "error.template"):
            render(replace(BASE_SETTINGS, start_gcode="{if nozzle_temperature[0] > 200}\nG28\n{endif}"))

    def test_gcode_header_identifies_k3d_as_the_external_producer(self):
        output = render()
        self.assertTrue(output.startswith("; generated by K3D maximum flowrate calibrator\n"))
        # Orca matches even an incidental mention anywhere in a generated comment.
        self.assertNotIn("OrcaSlicer", output)
        self.assertNotIn("; CONFIG_BLOCK_START", output)


class Preset:
    name = "Test preset"


class Bundle:
    def current_printer_preset(self):
        return Preset()

    def current_process_preset(self):
        return Preset()

    def current_filament_preset_names(self):
        return ["PLA", "PETG"]

    def full_config_value(self, key):
        return {
            "nozzle_diameter": [0.4, 0.6], "filament_map": [1, 2], "gcode_flavor": "klipper",
            "curr_bed_type": "Textured PEI Plate", "textured_plate_temp_initial_layer": [55, 80],
            "nozzle_temperature_initial_layer": [215, 235], "filament_diameter": [1.75, 1.75],
            "printable_area": "0x0,235x0,235x235,0x235",
            "retraction_length": [1.2, 1.5], "filament_retraction_length": [None, 0],
            "filament_retraction_speed": "nil,45", "retraction_speed": [35, 40], "deretraction_speed": [0, 0],
            "machine_start_gcode": r"G28\nM109 S$HOTTEMP", "machine_end_gcode": r"M104 S0\nM140 S0",
            "belt_printer": "0", "use_relative_e_distances": "1", "use_firmware_retraction": "0",
        }.get(key)


class IntegrationContractTests(unittest.TestCase):
    def test_workspace_uses_the_stricter_profile_boundary_and_height(self):
        class LimitedBundle(Bundle):
            def full_config_value(self, key):
                limits = {
                    "printable_height": 250,
                    "extruder_printable_height": "nil,25",
                    "extruder_printable_area": "0x0,235x0,235x235,0x235#0x0,80x0,80x235,0x235",
                    "bed_exclude_area": "10x10,20x10,20x20,10x20",
                }
                return limits[key] if key in limits else super().full_config_value(key)

        profile = read_snapshot(LimitedBundle(), filament_index=1)
        self.assertEqual(profile.values["printable_height_mm"], (25, "extruder_printable_height"))
        workspace = resolve_workspace(profile, RECTANGULAR_BED, requested_height_mm=200)
        self.assertEqual(workspace.maximum_z_mm, 25)
        self.assertLessEqual(workspace.bed.working_area().max_x, 80)
        self.assertFalse(workspace.bed.contains(Rectangle(12, 12, 18, 18)))
        self.assertEqual(resolve_workspace(profile, RECTANGULAR_BED).maximum_z_mm, 25)
        self.assertEqual(resolve_workspace(profile, RECTANGULAR_BED, 15).maximum_z_mm, 15)
        writer = MotionWriter([], BASE_SETTINGS, workspace)
        writer.move(x=15, y=15, z=4, speed_mm_s=20)  # Legacy keep-out is traversable.
        with self.assertRaisesRegex(CalibrationError, "error.motion_xy"):
            writer.move(x=19, y=15, speed_mm_s=20, bead=make_plan(BASE_SETTINGS, RECTANGULAR_BED).purge_bead)
        with self.assertRaisesRegex(CalibrationError, "error.motion_xy"):
            writer.move(x=81, y=15, speed_mm_s=20)
        with self.assertRaisesRegex(CalibrationError, "error.motion_max_z"):
            writer.move(z=25.001, speed_mm_s=20)
        below_rounded_z = replace(workspace, maximum_z_mm=25.0007)
        with self.assertRaisesRegex(CalibrationError, "error.motion_max_z"):
            MotionWriter([], BASE_SETTINGS, below_rounded_z).move(z=25.0006, speed_mm_s=20)

    def test_collision_volume_checks_travel_at_the_crossed_height(self):
        profile = read_snapshot(Bundle(), filament_index=1)
        outline = "30x30,40x30,40x40,30x40"
        modes = (
            {"bed_exclude_volumes": "0..2;" + outline},
            {"bed_exclude_volume_mode": "per_extruder", "extruder_bed_exclude_volumes": ["", "0..2;" + outline]},
            {"bed_exclude_volume_mode": "toolhead_offset", "extruder_offset": "0x0,10x0",
             "bed_exclude_volumes": "0..2;20x30,30x30,30x40,20x40"},
        )
        for config in modes:
            with self.subTest(config=config):
                workspace = resolve_workspace(replace(profile, workspace_config=config), RECTANGULAR_BED)
                writer = MotionWriter([], BASE_SETTINGS, workspace)
                writer.move(x=10, y=35, z=1.5, speed_mm_s=200)
                with self.assertRaisesRegex(CalibrationError, "error.motion_collision"):
                    writer.move(x=60, speed_mm_s=200)
                writer.move(z=3, speed_mm_s=200)
                writer.move(x=60, speed_mm_s=200)
                writer.move(x=10, z=1.5, speed_mm_s=200)  # Descends below 2 mm after clearing the volume.
                with self.assertRaisesRegex(CalibrationError, "error.motion_collision"):
                    writer.move(x=35, z=2, speed_mm_s=200)

    def test_rejects_a_self_crossing_manual_bed(self):
        _, errors = resolve_fields(read_snapshot(Bundle()).values, {
            "bed_polygon": [[0, 0], [40, 40], [0, 50], [50, 0]],
        })
        self.assertEqual([(error.field, error.key) for error in errors], [("bed_polygon", "error.polygon")])

    def test_travel_does_not_cross_a_concave_cutout(self):
        bed = Bed(((0, 0), (100, 0), (100, 100), (60, 100), (60, 40), (40, 40), (40, 100), (0, 100)))
        workspace = resolve_workspace(read_snapshot(Bundle()), bed)
        writer = MotionWriter([], BASE_SETTINGS, workspace)
        writer.move(x=20, y=60, z=1, speed_mm_s=200)
        with self.assertRaisesRegex(CalibrationError, "error.motion_xy"):
            writer.move(x=80, speed_mm_s=200)
        writer.move(y=30, speed_mm_s=200)
        writer.move(x=80, speed_mm_s=200)

    def test_orca_serialization_of_flags_and_machine_code(self):
        self.assertIs(orca_boolean("0"), False)
        self.assertIs(orca_boolean("false"), False)
        self.assertIs(orca_boolean("1"), True)
        self.assertIs(orca_boolean(True), True)
        self.assertEqual(machine_gcode(r'END_PRINT\nSET_PIN PIN=LED VALUE=1'), "END_PRINT\nSET_PIN PIN=LED VALUE=1")
        self.assertEqual(machine_gcode(r'M117 \"Done\"\\n'), 'M117 "Done"\\n')
        values = read_snapshot(Bundle()).values
        self.assertEqual(values["end_gcode"][0], "M104 S0\nM140 S0")
        self.assertIs(values["relative_extrusion"][0], True)
        self.assertIs(values["firmware_retraction"][0], False)

    def test_serialized_nil_retraction_inherits_tool_speed(self):
        self.assertIsNone(nullable_number_at("nil", 0))
        self.assertIsNone(nullable_number_at(["nil", 0], 0))
        self.assertEqual(nullable_number_at("nil,0", 1), 0)
        snapshot = read_snapshot(Bundle())
        self.assertEqual(snapshot.values["retract_speed_mm_s"], (35, "retraction_speed"))
        self.assertEqual(snapshot.values["deretract_speed_mm_s"], (0, "deretraction_speed"))

    def test_snapshot_indexes_tool_and_filament_and_preserves_zero_override(self):
        snapshot = read_snapshot(Bundle(), filament_index=1)
        self.assertEqual(snapshot.tool_index, 1)
        self.assertEqual(snapshot.values["nozzle_diameter_mm"][0], 0.6)
        self.assertEqual(snapshot.values["bed_temperature_c"][0], 80)
        self.assertEqual(snapshot.values["retract_length_mm"][0], 0)
        self.assertEqual(snapshot.values["retract_speed_mm_s"], (45, "filament_retraction_speed"))
        self.assertEqual(snapshot.values["deretract_speed_mm_s"], (0, "deretraction_speed"))
        values, errors = resolve_fields(snapshot.values, {"nozzle_temperature_c": "245", "flow_step_mm3_s": "1,25"})
        self.assertEqual(errors, [])
        self.assertEqual(values["nozzle_temperature_c"], 245)
        self.assertEqual(values["flow_step_mm3_s"], 1.25)

    def test_locale_fallback_and_stable_ui_ids(self):
        self.assertEqual(CATALOGS["en"].keys(), CATALOGS["ru"].keys())
        for field in FIELDS:
            self.assertIn("field." + field.key, CATALOGS["en"])
            self.assertIn("help." + field.key, CATALOGS["en"])
        locale, translated = read_translation('{"locale":"ru_RU","strings":{"title":"Тест"}}')
        self.assertEqual(messages("ru_RU", "auto", {locale: translated})["title"], "Тест")
        self.assertEqual(messages("de_DE", "auto", {})["title"], CATALOGS["en"]["title"])
        with self.assertRaisesRegex(CalibrationError, "error.translation"):
            read_translation('{"locale":"ru","strings":{"result.saved":"missing path"}}')

    def test_orca_argument_escapes_non_ascii_paths_and_separators(self):
        self.assertEqual(orca_argument_list("orca-slicer.exe", r"C:\Мой стол;1\job.gcode"),
                         r'"orca-slicer.exe";"C:\\Мой стол;1\\job.gcode"')

    def test_preview_checks_delivery_and_ignores_window_procedure_result(self):
        send_message = Mock(return_value=1)
        deliver_copydata(send_message, 12, 34)
        # A null result pointer ignores the return from Orca's message handler.
        send_message.assert_called_once_with(12, 0x004A, 0, 34, 0x0020, 2000, None)
        send_message.return_value = 0
        with self.assertRaisesRegex(RuntimeError, "could not deliver"):
            deliver_copydata(send_message, 12, 34)

    def test_automatic_language_prefers_orca_when_available(self):
        mock_host = SimpleNamespace(app_info=lambda: {"language": "ru_RU"}, app_language=lambda: "en_US")
        self.assertEqual(host_locale(mock_host, "en-US"), ("ru_RU", "auto"))
        mock_host.app_info = Mock(side_effect=RuntimeError("UI thread required"))
        self.assertEqual(host_locale(mock_host, "ru-RU"), ("en_US", "auto"))
        mock_host = SimpleNamespace(app_language=lambda: "ru_RU")
        self.assertEqual(host_locale(mock_host, "en-US"), ("ru_RU", "auto"))
        self.assertEqual(host_locale(SimpleNamespace(), "ru-RU"), ("ru-RU", "auto.webview"))
        self.assertEqual(host_locale(SimpleNamespace(), None), ("en", "auto.webview"))

    def test_page_saves_then_opens_only_for_empty_project(self):
        with tempfile.TemporaryDirectory() as directory:
            objects = [object()]
            dialog = Mock()

            class LiveBundle(Bundle):
                temperature_c = 215
                filament_tool_mapping = [2, 1]

                def full_config_value(self, key):
                    if key == "nozzle_temperature_initial_layer":
                        return [self.temperature_c, 235]
                    if key == "filament_map":
                        return self.filament_tool_mapping
                    return super().full_config_value(key)

            class PageBase:
                def __init__(self):
                    self.responses = []

                def post_message(self, response):
                    self.responses.append(response)

            bundle = LiveBundle()
            host = SimpleNamespace(
                preset_bundle=lambda: bundle,
                model=lambda: SimpleNamespace(objects=lambda: objects),
                plugin=SimpleNamespace(storage=lambda: directory),
                ui=SimpleNamespace(message=dialog),
            )
            registered_capabilities = []
            fake_orca = SimpleNamespace(
                host=host, pages=SimpleNamespace(PagesPluginCapabilityBase=PageBase),
                plugin=lambda cls: cls, base=object, register_capability=registered_capabilities.append,
                LifecycleEvent=SimpleNamespace(PresetSelected="preset_selected"),
            )
            with patch.dict(sys.modules, {"orca": fake_orca}):
                entry = importlib.import_module("k3d_max_flowrate.standalone")
                controller = importlib.import_module("k3d_max_flowrate.max_flowrate.ui.controller")
                entry.K3DMaxFlowratePlugin().register_capabilities()
                (page_type,) = registered_capabilities
                page = page_type()
            with patch.object(controller, "open_in_current_preview") as preview:
                html = page.get_ui()
                self.assertIn('id="generate"', html)
                self.assertIn("shareFieldEdit", html)
                self.assertIn("<style>", html)
                self.assertIn('<dd id="profile-tool">', html)
                self.assertIn('<dd id="profile-filament">', html)
                self.assertNotIn('<select id="tool"', html)
                self.assertNotIn('<select id="filament"', html)
                request = {"type": "generate", "webview_locale": "ru-RU",
                           "overrides": {"print_speed_mm_s": 40, "retract_speed_mm_s": 20}}
                page.on_message({"type": "refresh", "webview_locale": "ru-RU", "filament_index": 1, "tool_index": 0})
                self.assertEqual(page.responses[-1]["type"], "state")
                self.assertEqual(page.responses[-1]["auto_language_label"], "auto.webview")
                self.assertEqual(page.responses[-1]["catalog"]["title"], CATALOGS["ru"]["title"])
                self.assertTrue(page.responses[-1]["fields"])
                self.assertEqual(page.responses[-1]["filament_name"], "PLA")
                self.assertEqual(page.responses[-1]["tool_index"], 1)
                self.assertEqual(page.responses[-1]["nozzle_diameter_mm"], 0.6)
                self.assertTrue(page.responses[-1]["multiple_filaments"])
                self.assertEqual(page.responses[-1]["values"]["nozzle_temperature_c"][0], 215)
                base_revision = page.responses[-1]["settings_revision"]
                page.on_lifecycle_event("preset_selected", None)
                self.assertEqual(page.responses[-1], {"type": "settings_event"})
                page.on_message({"type": "check_settings", "base_revision": base_revision})
                self.assertEqual(page.responses[-1]["revision"], base_revision)
                bundle.filament_tool_mapping = [1, 2]
                page.on_message({"type": "check_settings", "base_revision": base_revision})
                self.assertEqual(page.responses[-1]["type"], "settings_check")
                self.assertNotEqual(page.responses[-1]["revision"], base_revision)
                new_revision = page.responses[-1]["revision"]
                page.on_message(request | {"base_revision": base_revision})
                self.assertTrue(page.responses[-1]["requires_refresh"])
                preview.assert_not_called()
                dialog.assert_not_called()
                page.on_message({"type": "refresh"})
                self.assertEqual(page.responses[-1]["settings_revision"], new_revision)
                self.assertEqual(page.responses[-1]["tool_index"], 0)
                self.assertEqual(page.responses[-1]["nozzle_diameter_mm"], 0.4)
                self.assertEqual(page.responses[-1]["values"]["nozzle_temperature_c"][0], 215)
                page.on_message(request)
                dialog.assert_called_once()
                preview.assert_not_called()
                self.assertFalse((Path(directory) / "jobs").exists())
                self.assertEqual(page.responses[-1]["type"], "errors")

                objects.clear()
                page.on_message(request | {"overrides": {
                    "bed_polygon": [[300, 300], [535, 300], [535, 535], [300, 535]],
                }})
                preview.assert_not_called()
                self.assertFalse((Path(directory) / "jobs").exists())
                self.assertEqual(page.responses[-1]["type"], "errors")
                page.on_message(request)
                self.assertFalse(page.responses[-2]["warnings"])
                preview.assert_called_once()
                output_path = preview.call_args.args[0]
                gcode = output_path.read_text(encoding="utf-8")
                self.assertIn("Nominal test range", gcode)
                self.assertIn("G1 E-1.20000 F1200.000", gcode)
                self.assertIn("G1 E1.20000 F1200.000", gcode)
                self.assertEqual(page.responses[-1]["type"], "status")
                self.assertIn(str(output_path), page.responses[-1]["message"])

                preview.reset_mock()
                page.on_message(request | {"overrides": request["overrides"] | {"deretract_speed_mm_s": 0.5}})
                preview.assert_not_called()
                self.assertEqual(page.responses[-1]["items"][0]["field"], "deretract_speed_mm_s")
                page.on_message(request | {"overrides": request["overrides"] | {"deretract_speed_mm_s": 30}})
                preview.assert_called_once()
                gcode = preview.call_args.args[0].read_text(encoding="utf-8")
                self.assertIn("G1 E-1.20000 F1200.000", gcode)
                self.assertIn("G1 E1.20000 F1800.000", gcode)

                preview.reset_mock()
                slow_request = request | {"overrides": {"print_speed_mm_s": 20}}
                page.on_message(slow_request)
                results = page.responses[-1]
                self.assertTrue(results["requires_confirmation"])
                self.assertIn("max_extrude_cross_section", results["warnings"][0])
                self.assertIn("40 мм/с", results["warnings"][1])
                self.assertEqual(results["columns"], ["number", "flow", "cross_section", "width", "height", "speed"])
                self.assertAlmostEqual(results["rows"][0][2], 0.25)
                self.assertAlmostEqual(results["rows"][-1][2], 1.25)
                preview.assert_not_called()
                page.on_message(slow_request | {"accepted_plan_id": results["plan_id"]})
                preview.assert_called_once()


if __name__ == "__main__":
    unittest.main()
