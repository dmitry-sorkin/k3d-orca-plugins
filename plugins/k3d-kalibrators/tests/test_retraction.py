"""Check the retraction sweep from the packaged plugin and the original tower geometry."""

import importlib
import re
import runpy
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from zipfile import ZipFile

from typing_extensions import override


class RetractionTests(unittest.TestCase):
    @classmethod
    @override
    def setUpClass(cls):
        directory = Path(__file__).resolve().parents[1]
        builder = runpy.run_path(str(directory.parents[1] / "tools" / "build_wheel.py"))["build"]
        installation = tempfile.TemporaryDirectory()
        cls.addClassCleanup(installation.cleanup)
        extracted = Path(installation.name)
        with ZipFile(builder(directory, extracted)) as archive:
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
            cls.domain = importlib.import_module("k3d_kalibrators.retraction.domain.calibration")
            cls.renderer = importlib.import_module("k3d_kalibrators.retraction.gcode.renderer")
            cls.integration = importlib.import_module(
                "k3d_kalibrators.retraction.integration.orca_settings"
            )
            cls.forms = importlib.import_module("k3d_kalibrators.common.forms")
            cls.error = importlib.import_module("k3d_kalibrators.common.errors").CalibrationError
            cls.parameters = importlib.import_module("k3d_kalibrators.retraction.parameters")
            cls.catalogs = importlib.import_module(
                "k3d_kalibrators.retraction.ui.controller"
            ).CATALOGS
        cls.profile = {
            "firmware": "klipper",
            "bed_polygon": ((0, 0), (235, 0), (235, 235), (0, 235)),
            "printable_height_mm": 250,
            "nozzle_temperature_c": 210,
            "bed_temperature_c": 60,
            "start_gcode": "G28\nM109 S$HOTTEMP",
            "end_gcode": "M104 S0",
        }
        resolved = cls.forms.resolve_fields(cls.parameters.FIELDS, {}, cls.profile)
        values, errors = resolved.values, resolved.errors
        if errors:
            raise AssertionError([error.key for error in errors])
        inputs = cls.parameters.settings_and_bed(values)
        cls.settings, cls.bed = inputs.settings, inputs.bed

    def render(self, settings: Any):
        plan = self.domain.make_plan(settings, self.bed)
        return self.renderer.generate_gcode(settings, plan, tool_index=0, filament_index=0)

    def test_matches_the_web_rafts_and_tower_order_for_both_modes(self):
        normal = self.settings
        hard = replace(normal, hard_mode=True)
        for settings, order in ((normal, [True, False, True, False]), (hard, [True] * 4)):
            with self.subTest(hard_mode=settings.hard_mode):
                plan = self.domain.make_plan(settings, self.bed)
                self.assertEqual(
                    plan.purge, ((52.5, 92.5), (182.5, 92.5), (182.5, 93.1), (52.5, 93.1))
                )
                self.assertAlmostEqual(plan.left_tower.raft[0][0], 52.8)
                self.assertAlmostEqual(plan.right_tower.raft[0][0], 152.8)
                self.assertEqual(plan.layers_per_segment, 12)
                walls = list(plan.wall_layers(settings))
                self.assertEqual(len(walls), 119)
                self.assertEqual(
                    [layer.tower_paths[0][0][0][0] > 117.5 for layer in walls[:4]], order
                )
                first_tower = plan.right_tower if settings.hard_mode else plan.left_tower
                self.assertEqual(walls[11].tower_paths[0], first_tower.separator_perimeters)
                self.assertEqual(walls[11].z_mm, 3.25)
                self.assertEqual(walls[-1].z_mm, 30)
                self.assertEqual(self.render(settings).count("; CHANGE_LAYER"), 120)

    def test_keeps_a_real_zero_and_supports_increasing_and_constant_endpoints(self):
        settings = replace(
            self.settings,
            relative_extrusion=True,
            segment_count=3,
            retract_length_bottom_mm=1,
            retract_length_top_mm=0,
            retract_speed_bottom_mm_s=20,
            retract_speed_top_mm_s=40,
        )
        plan = self.domain.make_plan(settings, self.bed)
        self.assertEqual(
            [(row.retract_length_mm, row.retract_speed_mm_s) for row in plan.segments],
            [(1, 20), (0.5, 30), (0, 40)],
        )
        gcode = self.render(settings)
        self.assertIn("G1 E-1.00000 F1200.000", gcode)
        self.assertIn("G1 E0.50000 F1800.000", gcode)
        self.assertFalse(re.search(r"^G1 E", gcode.split("; Z_HEIGHT: 6.250")[1], re.MULTILINE))
        increasing = self.domain.make_plan(
            replace(
                settings,
                retract_length_bottom_mm=0,
                retract_length_top_mm=1,
                retract_speed_top_mm_s=20,
            ),
            self.bed,
        )
        self.assertEqual(
            [(row.retract_length_mm, row.retract_speed_mm_s) for row in increasing.segments],
            [(0, 20), (0.5, 20), (1, 20)],
        )

    def test_gcode_flow_adjusts_only_deposition_in_both_extrusion_modes(self):
        for relative in (True, False):
            with self.subTest(relative_extrusion=relative):
                settings = replace(self.settings, relative_extrusion=relative)
                normal = self.render(settings)
                low_flow = self.render(replace(settings, flow_percent=80))
                self.assertIn("M221 S100", low_flow)
                for gcode in (normal, low_flow):
                    first_pair = re.findall(r"^G1 E(-?[\d.]+) F1800\.000$", gcode, re.MULTILINE)[:2]
                    self.assertEqual(list(map(float, first_pair)), [-1, 1 if relative else 0])
                deposited_prefix = r"^G1 X182\.500 E([\d.]+) F1800\.000$"
                baseline = float(re.findall(deposited_prefix, normal, re.MULTILINE)[0])
                reduced = float(re.findall(deposited_prefix, low_flow, re.MULTILINE)[0])
                self.assertAlmostEqual(reduced / baseline, 0.8, places=5)

    def test_wide_wall_transition_is_a_travel(self):
        settings = replace(self.settings, outer_wall_line_width_mm=1.5)
        moves = self.render(settings).split("; FEATURE: Outer wall\n", 1)[1].splitlines()
        self.assertRegex(moves[0], r"^G1 X[\d.]+ Y[\d.]+ F[\d.]+$")
        self.assertRegex(moves[1], r"^G1 .* E[\d.]+ F[\d.]+$")

    def test_optional_constant_pressure_advance_and_profile_overrides(self):
        settings = replace(self.settings, start_gcode="G28\n$LA", pressure_advance=0.05)
        for firmware, command in (
            ("klipper", "SET_PRESSURE_ADVANCE ADVANCE=0.05"),
            ("marlin", "M900 K0.05"),
            ("rrf", "M572 D0 S0.05"),
        ):
            with self.subTest(firmware=firmware):
                self.assertEqual(
                    self.render(replace(settings, firmware=firmware)).splitlines().count(command), 1
                )
        self.assertNotIn(
            "SET_PRESSURE_ADVANCE", self.render(replace(settings, pressure_advance=None))
        )
        settings_map = {
            "nozzle_diameter": [0.4, 0.6],
            "filament_map": [2],
            "retraction_length": [1.1, 1.4],
            "retraction_speed": [20, 30],
            "filament_retraction_length": "0",
            "filament_retraction_speed": "nil",
            "outer_wall_line_width": "110%",
            "initial_layer_line_width": 0,
            "line_width": 0.62,
            "enable_pressure_advance": [True],
            "pressure_advance": [0.07],
        }
        bundle = SimpleNamespace(
            full_config_value=settings_map.get,
            current_printer_preset=lambda: SimpleNamespace(name="Fixture"),
            current_process_preset=lambda: SimpleNamespace(name="Process"),
            current_filament_preset_names=lambda: ["PETG"],
        )
        snapshot = self.integration.read_retraction_snapshot(bundle)
        self.assertEqual(
            snapshot.values["retract_length_bottom_mm"], (0, "filament_retraction_length")
        )
        self.assertEqual(snapshot.values["retract_speed_top_mm_s"], (30, "retraction_speed"))
        self.assertEqual(snapshot.values["first_layer_line_width_mm"], (0.62, "line_width"))
        self.assertAlmostEqual(snapshot.values["outer_wall_line_width_mm"][0], 0.66)
        self.assertEqual(snapshot.values["pressure_advance"], (0.07, "pressure_advance"))

        # The tool chosen on the page decides which retraction vector is read:
        # filament_map maps the slot to T1 here, the explicit choice is T0.
        self.assertEqual(snapshot.tool_index, 1)
        self.assertEqual(snapshot.values["retract_speed_top_mm_s"], (30, "retraction_speed"))
        chosen = self.integration.read_retraction_snapshot(bundle, tool_index=0)
        self.assertEqual(chosen.tool_index, 0)
        self.assertEqual(chosen.values["retract_speed_top_mm_s"], (20, "retraction_speed"))

    def test_limits_and_translation_coverage(self):
        for changes, field in (
            ({"z_offset_mm": -0.25}, "z_offset_mm"),
            ({"layer_height_mm": 0.31}, "layer_height_mm"),
            ({"segment_height_mm": 0.5, "layer_height_mm": 0.3}, "segment_height_mm"),
            ({"tower_spacing_mm": 210}, "tower_spacing_mm"),
            ({"printable_height_mm": 29}, "segment_count"),
        ):
            with self.subTest(field=field), self.assertRaises(self.error) as error:
                self.domain.make_plan(replace(self.settings, **changes), self.bed)
            self.assertEqual(error.exception.field, field)
        settings = replace(self.settings, z_offset_mm=-0.2499)
        plan = self.domain.make_plan(settings, self.bed)
        with self.assertRaisesRegex(self.error, "error.motion_zero_z"):
            self.renderer.generate_gcode(settings, plan, tool_index=0, filament_index=0)
        for catalog in self.catalogs.values():
            for field in self.parameters.FIELDS:
                self.assertIn("field." + field.key, catalog)
                self.assertIn("help." + field.key, catalog)

    def test_rejects_an_oversized_tower_before_building_rafts(self):
        settings = replace(
            self.settings,
            layer_height_mm=0.05,
            segment_height_mm=20,
            segment_count=100,
            printable_height_mm=0,
        )
        with patch.object(self.domain, "diagonal_zigzag") as zigzag:
            with self.assertRaisesRegex(self.error, "error.tower_budget") as error:
                self.domain.make_plan(settings, self.bed)
            zigzag.assert_not_called()
        self.assertEqual(error.exception.values["layers"], 40_000)

    def test_multi_tool_printer_selects_the_test_tool(self):
        plan = self.domain.make_plan(self.settings, self.bed)
        self.assertNotIn("Select the calibration tool", self.render(self.settings))
        gcode = self.renderer.generate_gcode(
            self.settings, plan, tool_index=1, filament_index=0, tool_count=2
        )
        self.assertIn("T1 ; Select the calibration tool", gcode)
        self.assertLess(gcode.index("T1 ;"), gcode.index("G21 ; Use millimeters"))


if __name__ == "__main__":
    unittest.main()
