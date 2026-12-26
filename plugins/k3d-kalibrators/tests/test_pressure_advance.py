"""Check tower geometry, firmware commands and measured values from the wheel."""

import importlib
import os
import re
import runpy
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from math import cos, pi, sin
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch
from zipfile import ZipFile

from typing_extensions import override


class PressureAdvanceTests(unittest.TestCase):
    @classmethod
    @override
    def setUpClass(cls):
        plugin_directory = Path(__file__).resolve().parents[1]
        builder = runpy.run_path(str(plugin_directory.parents[1] / "tools" / "build_wheel.py"))[
            "build"
        ]
        installation = tempfile.TemporaryDirectory()
        cls.addClassCleanup(installation.cleanup)
        extracted = Path(installation.name)
        with ZipFile(builder(plugin_directory, extracted)) as archive:
            archive.extractall(extracted)
        fake_orca = SimpleNamespace(
            base=object,
            plugin=lambda cls: cls,
            pages=SimpleNamespace(PagesPluginCapabilityBase=object),
            slicing=SimpleNamespace(
                SlicingPipelineCapabilityBase=object,
                Step=SimpleNamespace(psGCodePostProcess="psGCodePostProcess"),
            ),
        )
        with (
            patch.dict(sys.modules, {"orca": fake_orca}),
            patch.object(sys, "path", [str(extracted), *sys.path]),
        ):
            cls.tower = importlib.import_module(
                "k3d_kalibrators.pressure_advance.domain.calibration"
            )
            cls.renderer = importlib.import_module(
                "k3d_kalibrators.pressure_advance.gcode.renderer"
            )
            cls.error = importlib.import_module("k3d_kalibrators.common.errors").CalibrationError
            forms = importlib.import_module("k3d_kalibrators.common.forms")
            parameters = importlib.import_module("k3d_kalibrators.pressure_advance.parameters")
            cls.controller_module = importlib.import_module(
                "k3d_kalibrators.pressure_advance.ui.controller"
            )
            cls.router = importlib.import_module("k3d_kalibrators.ui.router")
            cls.pipeline = importlib.import_module("k3d_kalibrators.max_flowrate.pipeline")
            cls.placeholder = importlib.import_module("k3d_kalibrators.common.placeholder")
            cls.forms = forms
            cls.parameters = parameters
        profile = {
            "firmware": "klipper",
            "bed_polygon": ((0, 0), (220, 0), (220, 220), (0, 220)),
            "printable_height_mm": 250,
            "nozzle_diameter_mm": 0.4,
            "nozzle_temperature_c": 210,
            "bed_temperature_c": 60,
            "start_gcode": "G28\nM109 S$HOTTEMP",
            "end_gcode": "M104 S0",
        }
        resolved = forms.resolve_fields(parameters.FIELDS, {}, profile)
        values, errors = resolved.values, resolved.errors
        if errors:
            raise AssertionError([error.key for error in errors])
        inputs = parameters.settings_and_bed(values)
        cls.settings, cls.bed = inputs.settings, inputs.bed
        cls.values = values

    def render(self, settings: Any):
        plan = self.tower.make_plan(settings, self.bed)
        return self.renderer.generate_gcode(settings, plan, tool_index=0, filament_index=0)

    def test_baseline_has_eleven_segments_and_four_slow_lengths(self):
        plan = self.tower.make_plan(self.settings, self.bed)
        self.assertEqual(plan.center, (110, 110))
        self.assertEqual(plan.layers_per_segment, 15)
        self.assertEqual([face.name for face in plan.faces], ["rear", "right", "front", "left"])
        self.assertEqual([face.slow_length_mm for face in plan.faces], [2, 4, 8, 16])
        self.assertEqual(
            [segment.coefficient for segment in plan.segments], [i / 100 for i in range(11)]
        )
        self.assertAlmostEqual(plan.segments[0].first_z_mm, 0.4)
        self.assertAlmostEqual(plan.segments[-1].first_z_mm, 30.2)
        gcode = self.render(self.settings)
        self.assertEqual(gcode.count("; CHANGE_LAYER"), 165)
        self.assertEqual(gcode.count("SET_PRESSURE_ADVANCE ADVANCE="), 11)
        self.assertIn(
            "; Z_HEIGHT: 30.200\n; LAYER_HEIGHT: 0.200\nSET_PRESSURE_ADVANCE ADVANCE=0.1", gcode
        )
        self.assertIn("; FEATURE: Outer wall", gcode)

    def test_pa_step_defines_segment_count_and_perimeters_stay_fixed(self):
        self.assertEqual(self.settings.segment_count, 11)
        self.assertEqual(self.settings.perimeter_count, 2)
        values = dict(self.values)
        values["pa_step"] = 0.02
        values["perimeter_count"] = 10
        settings = self.parameters.settings_and_bed(values).settings
        self.assertEqual(settings.segment_count, 6)
        self.assertEqual(settings.perimeter_count, 2)
        values["pa_step"] = 0.001
        settings = self.parameters.settings_and_bed(values).settings
        self.assertEqual(settings.segment_count, 101)
        values["pa_step"] = 0.05
        settings = self.parameters.settings_and_bed(values).settings
        self.assertEqual(settings.segment_count, 3)
        values["pa_step"] = 0.1
        with self.assertRaises(self.error) as rejected:
            self.parameters.settings_and_bed(values)
        self.assertEqual(rejected.exception.key, "error.pa_min_segments")
        self.assertEqual(rejected.exception.field, "pa_step")

    def test_pa_step_fields_use_profile_acceleration_and_keep_both_speeds(self):
        fields = {field.key: field for field in self.parameters.FIELDS}
        self.assertNotIn("segment_count", fields)
        self.assertNotIn("perimeter_count", fields)
        self.assertEqual(fields["pa_step"].default, 0.01)
        self.assertEqual(fields["pa_step"].minimum, 0.001)
        self.assertEqual(fields["pa_step"].maximum, 0.2)
        self.assertEqual(fields["acceleration_mm_s2"].group, "printer")
        self.assertFalse(fields["fast_speed_mm_s"].when)
        self.assertFalse(fields["slow_speed_mm_s"].when)
        self.assertEqual(fields["smooth_time_s"].when, ())
        self.assertEqual(fields["goal"].default, "none")
        keys = [field.key for field in self.parameters.FIELDS]
        self.assertGreater(keys.index("goal"), keys.index("smooth_time_s"))
        for key in ("smooth_start_s", "acceleration_start_mm_s2", "flow_start_mm3_s"):
            self.assertGreater(keys.index(key), keys.index("goal"))

    def test_speed_difference_is_at_least_20_mm_s(self):
        values = dict(self.values)
        values["slow_speed_mm_s"] = 81
        values["fast_speed_mm_s"] = 100
        with self.assertRaises(self.error) as rejected:
            self.parameters.settings_and_bed(values)
        self.assertEqual(rejected.exception.key, "error.speed_difference")
        self.assertEqual(rejected.exception.field, "slow_speed_mm_s")
        self.assertEqual(rejected.exception.values["minimum"], 20)
        values["slow_speed_mm_s"] = 80
        self.parameters.settings_and_bed(values)

    def test_flow_goal_requires_20_speed_difference_and_reports_minimum_flow(self):
        settings = replace(self.settings, goal=self.tower.Goal.FLOW, goal_start=5, goal_end=20)
        with self.assertRaises(self.error) as rejected:
            self.tower.make_plan(settings, self.bed)
        self.assertEqual(rejected.exception.key, "error.flow_speed_delta")
        self.assertEqual(rejected.exception.field, "flow_start_mm3_s")
        self.assertEqual(rejected.exception.values["minimum"], 20)
        required = rejected.exception.values["flow"]
        self.assertGreater(required, 5)
        self.render(replace(settings, goal_start=required))

    def test_commands_for_three_firmwares_and_smoothing_limit(self):
        for firmware, command in (
            ("marlin", "M900 K0.1"),
            ("klipper", "SET_PRESSURE_ADVANCE ADVANCE=0.1"),
            ("rrf", "M572 D0 S0.1"),
        ):
            with self.subTest(firmware=firmware):
                self.assertIn(command, self.render(replace(self.settings, firmware=firmware)))
        smoothing = replace(
            self.settings, goal=self.tower.Goal.SMOOTH_TIME, goal_start=0.02, goal_end=0.05
        )
        lines = [line for line in self.render(smoothing).splitlines() if "SMOOTH_TIME=" in line]
        self.assertEqual(
            [line.split("=")[1] for line in lines[:4]], ["0.02", "0.03", "0.04", "0.05"]
        )
        with self.assertRaises(self.error) as rejected:
            self.render(replace(smoothing, firmware="marlin"))
        self.assertEqual(rejected.exception.field, "goal")

    def test_acceleration_sweeps_the_four_faces_in_order(self):
        settings = replace(
            self.settings, goal=self.tower.Goal.ACCELERATION, goal_start=1000, goal_end=10000
        )
        gcode = self.render(settings)
        commands = [line.split()[1] for line in gcode.splitlines() if line.startswith("M204 S")]
        self.assertEqual(commands[:5], ["S5000", "S1000", "S4000", "S7000", "S10000"])

    def test_flow_uses_rounded_feed_rates_and_deposition_multiplier(self):
        settings = replace(
            self.settings,
            goal=self.tower.Goal.FLOW,
            goal_start=8,
            goal_end=32,
            flow_percent=95,
            acceleration_mm_s2=2000,
        )
        plan = self.tower.make_plan(settings, self.bed)
        self.assertEqual(plan.layers_per_segment, 10)
        cross_section = ((0.6 - 0.3) * 0.3 + pi * 0.3**2 / 4) * 0.95
        for face, target in zip(plan.faces, (8, 16, 24, 32), strict=True):
            self.assertAlmostEqual(face.fast_speed_mm_s, target / cross_section, delta=0.00001)
            self.assertAlmostEqual(face.commanded_flow_mm3_s, face.fast_speed_mm_s * cross_section)
        self.assertGreater(plan.tower_width_mm, settings.tower_width_mm)
        gcode = self.render(settings)
        self.assertIn("M221 S100", gcode)
        self.assertIn(f"F{plan.faces[0].fast_speed_mm_s * 60:.3f}", gcode)
        with self.assertRaises(self.error) as rejected:
            self.render(replace(settings, goal_start=2))
        self.assertEqual(rejected.exception.field, "flow_start_mm3_s")

    def test_flow_multiplier_preserves_retraction_in_both_extrusion_modes(self):
        for relative in (True, False):
            with self.subTest(relative=relative):
                settings = replace(
                    self.settings,
                    relative_extrusion=relative,
                    retract_length_mm=1,
                    retract_speed_mm_s=35,
                    deretract_speed_mm_s=35,
                )
                baseline = self.render(settings)
                reduced = self.render(replace(settings, flow_percent=80))
                for gcode in (baseline, reduced):
                    pairs = re.findall(r"^G1 E(-?[\d.]+) F2100\.000$", gcode, re.MULTILINE)
                    self.assertEqual(list(map(float, pairs[:2])), [-1, 1 if relative else 0])
                deposited = r"^G1 [XY][\d.]+ E([\d.]+) "
                self.assertAlmostEqual(
                    float(re.findall(deposited, reduced, re.MULTILINE)[0])
                    / float(re.findall(deposited, baseline, re.MULTILINE)[0]),
                    0.8,
                    places=5,
                )

    def test_deretraction_follows_the_final_retract_speed_only_at_zero(self):
        settings = replace(
            self.settings, retract_length_mm=1, retract_speed_mm_s=20, relative_extrusion=True
        )
        for recovery_mm_s, feedrate in ((0, "1200.000"), (30, "1800.000")):
            with self.subTest(recovery_mm_s=recovery_mm_s):
                gcode = self.render(replace(settings, deretract_speed_mm_s=recovery_mm_s))
                self.assertIn("G1 E-1.00000 F1200.000", gcode)
                self.assertIn(f"G1 E1.00000 F{feedrate}", gcode)

    def test_narrow_pa_sweep_is_distinct_at_firmware_precision(self):
        settings = replace(self.settings, firmware="marlin", pa_start=0.002, pa_end=0.003)
        commands = [
            line for line in self.render(settings).splitlines() if line.startswith("M900 K")
        ]
        self.assertEqual(commands, [f"M900 K{index / 10000:g}" for index in range(20, 31)])
        tiny = self.render(replace(settings, pa_start=0.000001, pa_end=0.000002, segment_count=2))
        self.assertIn("M900 K0.000001", tiny)
        with self.assertRaisesRegex(self.error, "error.pa_resolution"):
            self.render(replace(settings, pa_end=0.002001))
        constant = self.tower.make_plan(replace(settings, pa_end=0.002), self.bed)
        self.assertEqual({segment.coefficient for segment in constant.segments}, {0.002})

    def test_estimates_speed_on_fast_portions_and_limits_flow_derived_speed(self):
        short_tower = replace(
            self.settings,
            tower_width_mm=20,
            slow_speed_mm_s=5,
            fast_speed_mm_s=1000,
            acceleration_mm_s2=500,
        )
        plan = self.tower.make_plan(short_tower, self.bed)
        self.assertTrue(all(face.reachable_speed_mm_s < 100 for face in plan.faces))
        limits = self.tower.make_plan(self.settings, self.bed, axis_speed_limits_mm_s=(90, 120))
        self.assertEqual(
            [min(face.fast_speed_mm_s, face.reachable_speed_mm_s) for face in limits.faces],
            [90, 100, 90, 100],
        )
        with self.assertRaisesRegex(self.error, "error.flow_speed_limit"):
            self.tower.make_plan(
                replace(
                    self.settings,
                    goal=self.tower.Goal.FLOW,
                    goal_start=160,
                    goal_end=180,
                    acceleration_mm_s2=50000,
                ),
                self.bed,
            )

    def test_fit_checks_purge_raft_z_and_tower_height(self):
        centered_bed = type(self.bed)(
            tuple((105 * cos(index * pi / 16), 105 * sin(index * pi / 16)) for index in range(32))
        )
        plan = self.tower.make_plan(self.settings, centered_bed)
        self.assertEqual(plan.center, (0, 0))
        self.assertTrue(centered_bed.contains(plan.envelope))
        self.assertTrue(
            all(
                centered_bed.contains(self.tower.bounds(path, width / 2))
                for path, width in (
                    (plan.raft_outline + plan.raft_fill, plan.raft_line_width_mm),
                    (plan.purge_path, plan.purge_line_width_mm),
                )
            )
        )
        for changes, field in (
            ({"z_offset_mm": -0.2}, "z_offset_mm"),
            ({"printable_height_mm": 30}, "pa_step"),
            ({"tower_width_mm": 220}, "tower_width_mm"),
        ):
            with self.subTest(field=field), self.assertRaises(self.error) as rejected:
                self.render(replace(self.settings, **changes))
            self.assertEqual(rejected.exception.field, field)
        with self.assertRaisesRegex(self.error, "error.motion_zero_z"):
            self.render(replace(self.settings, z_offset_mm=-0.1999))

    def test_rejects_an_oversized_tower_before_building_its_paths(self):
        settings = replace(
            self.settings,
            nozzle_diameter_mm=0.1,
            segment_height_mm=100,
            segment_count=100,
            perimeter_count=10,
            printable_height_mm=0,
        )
        with patch.object(self.tower, "diagonal_zigzag") as zigzag:
            with self.assertRaisesRegex(self.error, "error.tower_budget") as error:
                self.tower.make_plan(settings, self.bed)
            zigzag.assert_not_called()
        self.assertEqual(error.exception.field, "pa_step")
        self.assertEqual(error.exception.values["layers"], 200_000)

    def test_multi_tool_printer_selects_the_test_tool(self):
        plan = self.tower.make_plan(self.settings, self.bed)
        self.assertNotIn("Select the calibration tool", self.render(self.settings))
        gcode = self.renderer.generate_gcode(
            self.settings, plan, tool_index=1, filament_index=0, tool_count=2
        )
        self.assertIn("T1 ; Select the calibration tool", gcode)
        self.assertLess(gcode.index("T1 ;"), gcode.index("G21 ; Use millimeters"))

    def test_body_leaves_machine_start_and_end_to_the_slicer(self):
        plan = self.tower.make_plan(self.settings, self.bed)
        body = self.renderer.render_body(self.settings, plan, tool_index=0)
        self.assertNotIn("G28", body)
        self.assertNotIn("M104 S0", body)
        self.assertIn("; generated by K3D PA Calibrator", body)
        self.assertIn("SET_PRESSURE_ADVANCE ADVANCE=0.1", body)
        self.assertIn("G21 ; Use millimeters", body)
        self.assertLess(body.index("G21 ;"), body.index("SET_PRESSURE_ADVANCE ADVANCE=0.1"))
        full = self.render(self.settings)
        self.assertIn("G28", full)
        self.assertIn("M104 S0", full)
        self.assertGreater(full.index("G28"), body.index("; generated by K3D PA Calibrator"))

    def _prepare_preview(self, *, enabled: bool = True):
        self.events = SimpleNamespace(
            SliceStarted=1,
            GCodeExportStarted=2,
            GCodeExportFinished=3,
            SlicingJobComplete=4,
            ProjectClosed=5,
            NewProject=6,
            ProjectOpened=7,
            ObjectDeleted=8,
            ObjectAdded=9,
            ObjectChanged=10,
            ObjectTransformed=11,
            PresetSelected=12,
        )
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data_dir = root
        storage = root / "orca_plugins" / "plugin_data" / "k3d_kalibrators"
        name = self.controller_module.pa_model_name(self.settings)
        placeholder = self.placeholder.write_placeholder(storage, name, (50, 50, 150, 150))
        obj = SimpleNamespace(name=name, input_file=str(placeholder), instance_count=lambda: 1)
        self.host = Mock()
        self.host.plugin.storage.return_value = str(storage)
        self.host.app_info.return_value = {"mode": "editor", "version": "2.5.3"}
        self.host.model.return_value = SimpleNamespace(id=lambda: 7, objects=lambda: [obj])
        self.host.preset_bundle.return_value.full_config_value.return_value = ["K3D Kalibrators"]
        self.body = storage / self.controller_module.BODY_NAME
        plan = self.tower.make_plan(self.settings, self.bed)
        self.tower_body = self.renderer.render_body(self.settings, plan, tool_index=0)
        self.body.write_text(self.tower_body, encoding="utf-8")
        self.source = root / "Metadata" / f".{os.getpid()}.0.gcode"
        self.source.parent.mkdir()
        self.original = (
            b"; EXECUTABLE_BLOCK_START\r\nPRINT_START BED=60\r\n;LAYER_CHANGE\r\n"
            b"G1 X123\r\n;TYPE:Custom\r\nPRINT_END\r\n; EXECUTABLE_BLOCK_END\r\n"
        )
        self.source.write_bytes(self.original)
        self.finished = SimpleNamespace(id="7", code="ok", msg=str(self.source))
        self.complete = SimpleNamespace(id="7", code="ok", msg="")
        self.enterContext(patch.object(sys, "platform", "darwin"))
        self.enterContext(patch.object(sys, "executable", str(root / "OrcaSlicer")))
        self.launch = self.enterContext(patch("subprocess.Popen"))
        self.enterContext(
            patch.multiple(
                self.router.orca,
                create=True,
                host=self.host,
                LifecycleEvent=self.events,
                LifecycleEvtCode=SimpleNamespace(Ok="ok"),
                ExecutionResult=Mock(),
            )
        )
        self.page = self.router.CalibratorsPage()
        self.page.active_route = Mock()
        self.page.routes["pressure-advance"] = self.page.active_route
        self.observe = self.page.on_lifecycle_event
        if enabled:
            self._preference(enabled=True)

    def _preference(self, **payload: Any):
        # A fresh controller must recover the saved choice without an active printer.
        reply = Mock()
        controller = self.controller_module.PressureAdvanceController(reply)
        controller.on_message({"type": "preview_preference", **payload})
        return reply.call_args.args[0]

    def _slice(self):
        self.observe(self.events.GCodeExportFinished, self.finished)
        self.observe(self.events.SlicingJobComplete, self.complete)

    def test_default_skips_slice_access_and_still_exports_calibrated_layers(self):
        self._prepare_preview(enabled=False)
        self.assertFalse(self._preference()["enabled"])
        self.assertFalse(self._preference(enabled="true")["enabled"])
        with patch.object(Path, "open", side_effect=AssertionError("unexpected file access")):
            self._slice()
        self.launch.assert_not_called()
        self.host.ui.push_notification.assert_not_called()
        self.assertFalse((self.body.parent / "pa-preview").exists())
        self.assertEqual(self.body.read_text(encoding="utf-8"), self.tower_body)
        exported = self.source.with_suffix(".gcode.pp")
        exported.write_bytes(self.original)
        self.pipeline.MaxFlowratePipeline().execute(
            SimpleNamespace(step="psGCodePostProcess", gcode_path=str(exported))
        )
        result = exported.read_bytes()
        self.assertEqual(result.count(b";LAYER_CHANGE"), 165)
        self.assertEqual(result.count(b"SET_PRESSURE_ADVANCE ADVANCE="), 11)
        self.assertIn(b"PRINT_START BED=60\r\n", result)
        self.assertIn(b"PRINT_END\r\n", result)
        self.assertFalse(self.body.exists())

    def test_preview_preference_survives_reload_and_can_be_disabled_before_completion(self):
        self._prepare_preview()
        self.assertTrue(self._preference()["enabled"])
        with patch.object(Path, "unlink", side_effect=PermissionError):
            failed = self._preference(enabled=False)
        self.assertTrue(failed["failed"])
        self.assertTrue(failed["enabled"])
        self.observe(self.events.GCodeExportFinished, self.finished)
        self.assertFalse(self._preference(enabled=False)["enabled"])
        self.assertFalse(self._preference()["enabled"])
        self.host.preset_bundle.assert_not_called()
        self.observe(self.events.SlicingJobComplete, self.complete)
        self.launch.assert_not_called()
        self.assertTrue(self.body.exists())

    def test_slice_preview_keeps_the_editor_slice_and_one_shot_export(self):
        self._prepare_preview()
        with ThreadPoolExecutor(1) as worker:
            worker.submit(self.observe, self.events.GCodeExportFinished, self.finished).result()
        self.host.model.assert_not_called()
        self.page.active_route.controller.on_lifecycle_event.assert_not_called()
        self.launch.assert_not_called()
        self.observe(self.events.SlicingJobComplete, self.complete)
        self.observe(self.events.SlicingJobComplete, self.complete)
        self.launch.assert_called_once()
        executable, flag, data, path = self.launch.call_args.args[0]
        self.assertEqual((executable, flag), (sys.executable, "--datadir"))
        self.assertEqual(Path(data), self.data_dir)
        self.assertEqual(Path(path).parent, self.body.parent / "pa-preview")
        self.assertEqual(list(Path(path).parent.iterdir()), [Path(path)])
        preview = Path(path).read_bytes()
        self.assertEqual(preview.count(b";LAYER_CHANGE"), 165)
        self.assertEqual(preview.count(b"SET_PRESSURE_ADVANCE ADVANCE="), 11)
        self.assertIn(b";TYPE:Outer wall", preview)
        self.assertIn(b"PRINT_START BED=60\r\n", preview)
        self.assertIn(b"PRINT_END\r\n", preview)
        self.assertNotIn(b"G1 X123\r\n", preview)
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(self.body.read_text(encoding="utf-8"), self.tower_body)

        exported = self.source.with_suffix(".gcode.pp")
        exported.write_bytes(self.original)
        self.pipeline.MaxFlowratePipeline().execute(
            SimpleNamespace(step="psGCodePostProcess", gcode_path=str(exported))
        )
        self.assertEqual(exported.read_bytes(), preview)
        self.assertFalse(self.body.exists())

    def test_preview_requires_multiple_instances_enabled(self):
        self._prepare_preview()
        (self.data_dir / "OrcaSlicer.conf").write_text(
            '{"single_instance": true}', encoding="utf-8"
        )
        self._slice()
        self.launch.assert_not_called()
        self.host.ui.push_notification.assert_called_once()
        self.assertTrue(self.body.exists())

    def test_reslice_leaves_the_open_viewer_intact_until_it_exits(self):
        self._prepare_preview()
        self._slice()
        preview = Path(self.launch.call_args.args[0][-1])
        self.source.write_bytes(self.original.replace(b"BED=60", b"BED=70"))
        self.launch.return_value.poll.return_value = None
        self._slice()
        self.host.ui.push_notification.assert_called_once()
        self.launch.assert_called_once()
        self.assertIn(b"BED=60", preview.read_bytes())
        self.launch.return_value.poll.return_value = 0
        self._slice()
        self.assertEqual(self.launch.call_count, 2)
        self.assertIn(b"BED=70", preview.read_bytes())
        self.assertTrue(self.body.exists())

    def test_preview_discards_cancelled_stale_and_unrelated_slices(self):
        self._prepare_preview()
        for result in (SimpleNamespace(code="warn"), SimpleNamespace(code="ok", id="8")):
            self.observe(self.events.GCodeExportFinished, self.finished)
            self.observe(self.events.SlicingJobComplete, result)
            self.observe(self.events.SlicingJobComplete, self.complete)
        self.observe(self.events.GCodeExportFinished, self.finished)
        self.observe(self.events.SliceStarted, self.finished)
        self.observe(self.events.SlicingJobComplete, self.complete)
        self.finished.msg = str(self.source) + ".pp"
        self._slice()
        self.host.model.assert_not_called()
        self.finished.msg = str(self.source)
        obj = self.host.model.return_value.objects()[0]
        self.host.model.return_value.objects = lambda: [obj, obj]
        self._slice()
        self.host.model.return_value.objects = lambda: [obj]
        obj.input_file = "/other/project.3mf"
        self._slice()
        self.launch.assert_not_called()
        self.assertTrue(self.body.exists())

    def test_no_automatic_placement_shows_the_3mf_path_and_keeps_preparation(self):
        self._prepare_preview()
        reply = Mock()
        controller = self.controller_module.PressureAdvanceController(reply)
        controller.footprint = (50, 50, 150, 150)
        controller.placeholder_height_mm = 33.0
        controller.model_name = self.controller_module.pa_model_name(self.settings)
        controller.body_gcode = self.tower_body
        self.host.model.return_value.objects = list
        with (
            patch.object(sys, "platform", "win32"),
            patch.object(self.controller_module, "open_in_current_orca", side_effect=RuntimeError),
        ):
            controller.publish_job(None, controller.catalogs["en"])
        message = reply.call_args.args[0]
        self.assertIn(str(self.body.parent / controller.model_name), message["message"])
        self.assertEqual(self.body.read_text(encoding="utf-8"), self.tower_body)

    def test_denied_launch_preserves_the_slice_and_pending_test(self):
        self._prepare_preview()
        self.launch.side_effect = PermissionError("denied")
        self._slice()
        self.host.ui.push_notification.assert_called_once()
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(self.body.read_text(encoding="utf-8"), self.tower_body)

    def test_missing_markers_warn_without_touching_the_slice_or_pending_test(self):
        self._prepare_preview()
        self.source.write_bytes(b"G28\n")
        self._slice()
        self.launch.assert_not_called()
        self.host.ui.push_notification.assert_called_once()
        self.assertEqual(self.source.read_bytes(), b"G28\n")
        self.assertEqual(self.body.read_text(encoding="utf-8"), self.tower_body)

    def test_placeholder_name_follows_the_settings(self):
        name = self.controller_module.pa_model_name
        goal = self.controller_module.Goal
        plain = replace(self.settings, goal=goal.NONE, goal_start=None, goal_end=None)
        self.assertEqual(name(plain), "k3d_pa_0-0.1_d0.01.3mf")
        accel = replace(plain, goal=goal.ACCELERATION, goal_start=500, goal_end=2000)
        self.assertEqual(name(accel), "k3d_pa_0-0.1_d0.01_accel_500-2000.3mf")
        flow = replace(plain, goal=goal.FLOW, goal_start=5, goal_end=25)
        self.assertEqual(name(flow), "k3d_pa_0-0.1_d0.01_flowrate_5-25.3mf")
        smoothing = replace(plain, goal=goal.SMOOTH_TIME, goal_start=0.02, goal_end=0.05)
        self.assertEqual(name(smoothing), "k3d_pa_0-0.1_d0.01_smoothing_0.02-0.05.3mf")

    def test_pipeline_check_accepts_every_setting_shape(self):
        controller = self.controller_module.PressureAdvanceController(lambda message: None)
        for value in (
            "K3D Calibrators",
            ["K3D Calibrators"],
            "K3D Max Flowrate",
            ["K3D Max Flowrate"],
            "k3d_kalibrators-1.0-py3-none-any;;K3D Calibrators",
            "k3d_kalibrators-1.0-py3-none-any;;K3D Max Flowrate",
            ["VOSTOK Fast Tool Swaps", "K3D Calibrators"],
            ["VOSTOK Fast Tool Swaps", "K3D Max Flowrate"],
            "K3D Kalibrators",
            '"K3D Kalibrators"',
            '["K3D Kalibrators"]',
            '["K3D Kalibrators", "Other step"]',
        ):
            with self.subTest(value=value):
                fake = SimpleNamespace(
                    host=SimpleNamespace(
                        preset_bundle=lambda value=value: SimpleNamespace(
                            full_config_value=lambda key, value=value: value
                        )
                    ),
                    slicing=SimpleNamespace(
                        SlicingPipelineCapabilityBase=object,
                        Step=SimpleNamespace(psGCodePostProcess="psGCodePostProcess"),
                    ),
                    ExecutionResult=SimpleNamespace(success=lambda *a, **k: "success"),
                )
                with patch.object(self.controller_module.orca, "host", fake.host, create=True):
                    self.assertTrue(controller.pipeline_ready())
        other = SimpleNamespace(
            host=SimpleNamespace(
                preset_bundle=lambda: SimpleNamespace(
                    full_config_value=lambda key: ["VOSTOK Fast Tool Swaps"]
                )
            ),
            slicing=SimpleNamespace(
                SlicingPipelineCapabilityBase=object,
                Step=SimpleNamespace(psGCodePostProcess="psGCodePostProcess"),
            ),
            ExecutionResult=SimpleNamespace(success=lambda *a, **k: "success"),
        )
        with patch.object(self.controller_module.orca, "host", other.host, create=True):
            self.assertFalse(controller.pipeline_ready())

    def test_placeholder_is_a_closed_one_millimetre_box(self):
        placeholder = self.placeholder
        plan = self.tower.make_plan(self.settings, self.bed)
        footprint = (
            plan.envelope.min_x,
            plan.envelope.min_y,
            plan.envelope.max_x,
            plan.envelope.max_y,
        )
        vertices, triangles = placeholder.box_triangles(*footprint)
        self.assertEqual(len(vertices), 8)
        self.assertEqual(len(triangles), 12)
        self.assertAlmostEqual(min(point[2] for point in vertices), 0.0, places=4)
        self.assertAlmostEqual(max(point[2] for point in vertices), 1.0, places=4)
        with tempfile.TemporaryDirectory() as directory:
            path = placeholder.write_placeholder(
                directory, "k3d_pa_0-0.1_d0.01.3mf", footprint, extruder_slot=3
            )
            self.assertEqual(path.name, "k3d_pa_0-0.1_d0.01.3mf")
            with ZipFile(path) as archive:
                settings = archive.read("Metadata/model_settings.config").decode("utf-8")
                self.assertIn('key="extruder" value="3"', settings)
                self.assertIn('key="name" value="k3d_pa_0-0.1_d0.01.3mf"', settings)


if __name__ == "__main__":
    unittest.main()
