"""Test workbook equivalence and safe Orca project round trips."""

import json
import runpy
import sys
from importlib import import_module
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

from typing_extensions import override


class AccuracyTests(TestCase):
    @classmethod
    @override
    def setUpClass(cls):
        package = Path(__file__).resolve().parents[1]
        build = runpy.run_path(str(package.parents[1] / "tools" / "build_wheel.py"))["build"]
        installation = TemporaryDirectory()
        cls.addClassCleanup(installation.cleanup)
        path = Path(installation.name)
        with ZipFile(build(package, path)) as archive:
            archive.extractall(path)
        orca = SimpleNamespace(
            base=object,
            plugin=lambda entry: entry,
            pages=SimpleNamespace(PagesPluginCapabilityBase=object),
            slicing=SimpleNamespace(
                SlicingPipelineCapabilityBase=object,
                Step=SimpleNamespace(psGCodePostProcess="psGCodePostProcess"),
            ),
        )
        with (
            patch.dict(sys.modules, {"orca": orca}),
            patch.object(sys, "path", [str(path), *sys.path]),
        ):
            cls.calc = import_module("k3d_kalibrators.accuracy.calculation")
            cls.project = import_module("k3d_kalibrators.accuracy.integration.project")
            cls.controller = import_module("k3d_kalibrators.accuracy.ui.controller")

    def test_contour_cancels_in_depth_and_beam_width_uses_the_other_axis(self):
        readings = {}
        for row in self.calc.DIMENSIONS:
            scale = {"x": 0.98, "y": 1.02}[row.axis]
            readings[row.code] = (row.nominal_mm + (0.2 if row.kind != "depth" else 0)) * scale
        for goal in ("absolute", "relative", "balanced"):
            with self.subTest(goal=goal):
                calculation = self.calc.calculate(readings, goal, True)
                result = calculation.correction
                predicted = calculation.predicted
                self.assertAlmostEqual(result.scale_x, 1 / 0.98)
                self.assertAlmostEqual(result.scale_y, 1 / 1.02)
                self.assertAlmostEqual(result.contour_mm, -0.1)
                for row in self.calc.DIMENSIONS:
                    self.assertAlmostEqual(predicted[row.code], row.nominal_mm)
                self.assertEqual(
                    self.calc.calculate(readings, goal, False).correction.contour_mm, 0
                )

    def test_zero_contour_removes_existing_orca_offset(self):
        baseline = -0.007
        readings = {
            row.code: row.nominal_mm + (2 * baseline if row.kind != "depth" else 0)
            for row in self.calc.DIMENSIONS
        }
        for goal in ("absolute", "relative", "balanced"):
            with self.subTest(goal=goal):
                calculation = self.calc.calculate(readings, goal, False, baseline)
                result = calculation.correction
                predicted = calculation.predicted
                self.assertEqual(result.contour_mm, 0)
                self.assertAlmostEqual(result.scale_x, 1)
                self.assertAlmostEqual(result.scale_y, 1)
                for row in self.calc.DIMENSIONS:
                    self.assertAlmostEqual(predicted[row.code], row.nominal_mm)

    def test_workbook_example_distinguishes_contour_delta_from_final_orca_value(self):
        values = (14.99, 14.96, 29.99, 99.77, 144.67, 14.94, 14.95, 29.96, 99.9, 144.9)
        readings = {
            row.code: value for row, value in zip(self.calc.DIMENSIONS, values, strict=True)
        }
        calculation = self.calc.calculate(readings, "absolute", True)
        sheet = calculation.correction
        sheet_prediction = calculation.predicted
        calculation = self.calc.calculate(readings, "absolute", True, -0.007)
        orca = calculation.correction
        orca_prediction = calculation.predicted
        self.assertAlmostEqual(sheet.contour_mm, 0.0065530275768)
        self.assertAlmostEqual(orca.contour_mm, -0.0004469724232)
        self.assertEqual(list(sheet_prediction.values()), list(orca_prediction.values()))
        self.assertEqual(
            [f"{value:.2f}" for value in sheet_prediction.values()],
            [
                "15.02",
                "14.99",
                "30.05",
                "99.95",
                "144.95",
                "14.98",
                "14.99",
                "29.99",
                "100.01",
                "145.07",
            ],
        )
        self.assertEqual(orca.rounded_for_orca(), self.calc.Correction(1.0018, 1.0011, 0.0))
        self.assertEqual(sheet.rounded_for_orca().contour_mm, 0.007)

    def test_rejects_collapsed_and_unrepresentable_dimensions(self):
        nominal = {row.code: row.nominal_mm for row in self.calc.DIMENSIONS}
        with self.assertRaisesRegex(self.calc.CalibrationError, "error.correction_dimension"):
            self.calc.calculate(nominal | {"XLL": 10}, "absolute", True)
        for value in (1e-323, 1e308):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(self.calc.CalibrationError, "error.correction_range"),
            ):
                self.calc.calculate(dict.fromkeys(nominal, value), "absolute", True)
        thin = nominal | {"XWS": 0.0015}
        correction = self.calc.Correction(1.0, 1.0, -0.0005)
        self.assertGreater(self.calc.predict_dimensions(thin, correction, 0)["XWS"], 0)
        with self.assertRaisesRegex(self.calc.CalibrationError, "error.correction_dimension"):
            self.calc.correction_for_orca(correction, thin, 0)

    def test_old_invalid_correction_keeps_measurements_editable_and_blocks_export(self):
        with TemporaryDirectory() as folder:
            storage = self.controller.AccuracyStorage(folder)
            nominal = {row.code: row.nominal_mm for row in self.calc.DIMENSIONS}
            key = "a" * 32
            run = {
                "id": key,
                "before": nominal | {"XLL": 10},
                "predicted": {"YWL": -50.625},
                "baseline_contour": 0.0,
                "correction": {"scale_x": 3.25, "scale_y": 1, "contour_mm": -32.8125},
                "verification": "b" * 32,
                "verified": True,
            }
            storage.save_run(run)
            host = SimpleNamespace(plugin=SimpleNamespace(storage=lambda: folder))
            messages = []
            controller = self.controller.AccuracyController(messages.append)
            with (
                patch.object(self.controller, "orca", SimpleNamespace(host=host)),
                patch.object(self.controller, "export_project") as export,
                patch.object(controller, "open_file") as open_file,
            ):
                controller.on_message({"type": "load", "id": key})
                self.assertEqual(messages[-1]["type"], "run")
                self.assertIsNone(messages[-1]["orca_correction"])
                self.assertEqual(messages[-1]["run"]["before"], run["before"])
                self.assertTrue(messages[-1]["correction_error"])
                for action in ("plan", "apply", "verification"):
                    controller.on_message({"type": action, "id": key})
                    self.assertEqual(messages[-1]["type"], "error")
                export.assert_not_called()
                open_file.assert_not_called()
            self.assertEqual(storage.run(key), run)

    @staticmethod
    def write_project(path: Path, test_model: bool = False):
        """Construct an Orca-shaped archive with one test or three print instances."""
        transforms = ['<item objectid="1" transform="1 0 0 0 1 0 0 0 1 100 100 15"/>']
        name = "k3d_accuracy_test_v8.stl" if test_model else "cube.stl"
        objects = [f'<object id="1"><metadata key="name" value="{name}"/></object>']
        plates = {1: [(1, 0)]}
        if not test_model:
            transforms.append('<item objectid="2" transform="0.8 0 0 0 0.8 0 0 0 1 50 45 15"/>')
            transforms.append('<item objectid="1" transform="1 0 0 0 1 0 0 0 1 280 100 15"/>')
            objects.append('<object id="2"><metadata key="name" value="cube.stl"/></object>')
            plates = {1: [(1, 0), (2, 0)], 2: [(1, 1)]}
        for plate_id, entries in plates.items():
            instances = "".join(
                f'<model_instance><metadata key="object_id" value="{obj}"/>'
                f'<metadata key="instance_id" value="{idx}"/></model_instance>'
                for obj, idx in entries
            )
            objects.append(
                f'<plate><metadata key="plater_id" value="{plate_id}"/>{instances}</plate>'
            )
        vertices = '<vertex x="-15" y="-15" z="-15"/><vertex x="15" y="15" z="15"/>'
        meshes = "".join(
            f'<object id="{index}"><mesh><vertices>{vertices}</vertices></mesh></object>'
            for index in range(1, 2 if test_model else 3)
        )
        with ZipFile(path, "w") as archive:
            archive.writestr(
                "3D/3dmodel.model",
                f"<model><resources>{meshes}</resources><build>{''.join(transforms)}</build></model>",
            )
            archive.writestr(
                "Metadata/model_settings.config", f"<config>{''.join(objects)}</config>"
            )
            archive.writestr(
                "Metadata/project_settings.config",
                '{"xy_contour_compensation":"-0.007","printable_area":["0x0","220x0","220x220","0x220"]}',
            )
            archive.writestr("Metadata/plate_1.gcode", "stale")

    def test_active_plate_compensation_preserves_centers_and_skips_shared_objects(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            original, target = folder / "original.3mf", folder / "corrected.3mf"
            self.write_project(original)
            project = self.project.Project(original)
            correction = self.calc.Correction(1.04, 1.06, 0.25)
            plan = project.plan(0, {1}, correction)
            changes = plan.changes
            skipped = plan.skipped
            self.assertEqual(skipped, [{"name": "cube.stl", "reason": "shared", "count": 1}])
            (change,) = changes
            self.assertEqual(change["transform"][9:], (50, 45, 15))
            self.assertAlmostEqual(change["scale"][0], 0.832)
            project.write(target, changes)
            with ZipFile(target) as archive:
                self.assertNotIn("Metadata/plate_1.gcode", archive.namelist())
            copy = self.project.Project(target)
            self.assertEqual(copy.plates, project.plates)
            self.assertEqual(copy.instances["1", 1], project.instances["1", 1])
            self.assertEqual(copy.contour("1"), -0.007)
            self.assertEqual(copy.contour("2"), 0.25)
            repeated = copy.plan(0, {1}, correction, {"entries": changes}).changes
            self.assertTrue(self.project.same_scale(repeated[0]["scale"], change["scale"]))

    def test_receipt_survives_rename_and_rebased_object_number(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            original, target, renamed = (
                root / name for name in ("original.3mf", "corrected.3mf", "renamed.3mf")
            )
            self.write_project(original)
            storage = self.controller.AccuracyStorage(root)
            project = self.project.Project(original)
            correction = self.calc.Correction(1.04, 1.06, 0.25)
            changes = project.plan(0, {1}, correction).changes
            key = "f" * 32
            project.write(target, changes, receipt_id=key)
            storage.write(
                storage.path(key, ".receipt.json"), {"path": str(target), "entries": changes}
            )
            with ZipFile(target) as source, ZipFile(renamed, "w") as destination:
                for name in source.namelist():
                    content = source.read(name)
                    for old, new in (
                        (b'objectid="2"', b'objectid="3"'),
                        (b'object id="2"', b'object id="3"'),
                        (b'key="object_id" value="2"', b'key="object_id" value="3"'),
                    ):
                        content = content.replace(old, new)
                    destination.writestr(name, content)
            resaved = self.project.Project(renamed)
            self.assertEqual(self.project.project_receipt_id(renamed), key)
            receipt = storage.receipt(str(renamed), resaved.receipt_id)
            repeated = resaved.plan(0, {1}, correction, receipt).changes
            (change,) = repeated
            self.assertEqual(change["object_id"], "3")
            self.assertTrue(self.project.same_scale(change["current_scale"], change["scale"]))

    def test_corrected_bounds_and_contour_stay_inside_plate(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "edge.3mf"
            vertices = "".join(
                f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in ((-15, -15, -15), (15, 15, 15))
            )
            with ZipFile(path, "w") as archive:
                archive.writestr(
                    "3D/3dmodel.model",
                    f'<model xmlns:p="urn:p"><resources><object id="1"><mesh><vertices>{vertices}'
                    "</vertices></mesh></object></resources><build>"
                    '<item objectid="1" transform="1 0 0 0 1 0 0 0 1 468 100 15"/></build></model>',
                )
                archive.writestr(
                    "Metadata/model_settings.config",
                    '<config><object id="1"/><plate><metadata key="plater_id" value="1"/></plate>'
                    '<plate><metadata key="plater_id" value="2"/><model_instance>'
                    '<metadata key="instance_id" value="0"/><metadata key="object_id" value="1"/>'
                    "</model_instance></plate></config>",
                )
                archive.writestr(
                    "Metadata/project_settings.config",
                    '{"printable_area":["0x0","220x0","220x220","0x220"], "printable_height":"250"}',
                )
            project = self.project.Project(path)
            plan = project.plan(1, {1}, self.calc.Correction(1.02, 1, 0.1))
            changes = plan.changes
            skipped = plan.skipped
            self.assertFalse(skipped)
            self.assertEqual(len(changes), 1)
            for correction in (
                self.calc.Correction(1.10, 1, 0),
                self.calc.Correction(1.02, 1, 0.8),
            ):
                with self.subTest(correction=correction):
                    plan = project.plan(1, {1}, correction)
                    changes = plan.changes
                    skipped = plan.skipped
                    self.assertFalse(changes)
                    self.assertEqual(skipped[0]["reason"], "workspace")

    def test_workflow_includes_history_baseline_offset_and_confirmed_copy(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            native_project = root / "native.3mf"
            self.write_project(native_project, test_model=True)
            plater = SimpleNamespace(
                export_3mf_copy=lambda target: copyfile(native_project, target),
                project_path=lambda: str(native_project),
            )
            bundle = SimpleNamespace(
                current_printer_preset=lambda: SimpleNamespace(name="Test Printer"),
                current_process_preset=lambda: SimpleNamespace(name="Test Process"),
                current_filament_preset_names=lambda: ["Material"],
                full_config_value={"nozzle_diameter": [0.4]}.get,
            )
            host = SimpleNamespace(
                plater=lambda: plater,
                preset_bundle=lambda: bundle,
                model=lambda: SimpleNamespace(
                    objects=lambda: [object()], current_plate_index=lambda: 0
                ),
                plugin=SimpleNamespace(storage=lambda: root),
                ui=SimpleNamespace(message=Mock(side_effect=["no", "yes"])),
            )
            events = []
            controller = self.controller.AccuracyController(events.append)
            from_native = Mock()
            with (
                patch.object(self.controller, "orca", SimpleNamespace(host=host)),
                patch.object(self.controller, "open_in_current_orca", from_native),
            ):
                controller.on_message({"type": "capture"})
                run = events[-1]["run"]
                identity = run["id"]
                measured = {
                    row.code: row.nominal_mm - (0.2 if row.kind != "depth" else 0)
                    for row in self.calc.DIMENSIONS
                }
                controller.on_message(
                    {
                        "type": "calculate",
                        "id": identity,
                        "values": measured,
                        "goal": "absolute",
                        "use_contour": True,
                    }
                )
                self.assertAlmostEqual(events[-1]["run"]["correction"]["contour_mm"], 0.093)
                self.assertIn("Material", events[-1]["note"])
                self.assertTrue(events[-1]["history"][0]["calculated"])
                self.assertFalse(events[-1]["history"][0]["verified"])
                # A calculated run can be used immediately, without opening
                # a verification project or inventing follow-up measurements.
                self.write_project(native_project)
                controller.on_message({"type": "plan", "id": identity})
                self.assertEqual(len(events[-1]["rows"]), 1)
                controller.on_message({"type": "apply", "id": identity})
                self.assertEqual(events[-1]["type"], "file")
                from_native.assert_called_once()
                corrected = self.project.Project(from_native.call_args.args[0])
                self.assertEqual(corrected.contour("1"), -0.007)
                self.assertAlmostEqual(corrected.contour("2"), 0.093)
                (persisted,) = (root / "accuracy-v1").glob("*.run.json")
                saved = json.loads(persisted.read_text(encoding="utf-8"))
                self.assertTrue(saved["applied"])
                self.assertFalse(saved["verified"])

                controller.on_message({"type": "verification", "id": identity})
                self.assertEqual(from_native.call_count, 2)
                verification = self.project.Project(from_native.call_args.args[0])
                self.assertAlmostEqual(verification.contour("1"), 0.093)
                controller.on_message({"type": "confirm", "id": identity, "values": measured})
                self.assertTrue(events[-1]["run"]["verified"])
                self.assertIn("Material", events[-1]["note"])
                self.assertEqual(
                    json.loads(persisted.read_text(encoding="utf-8"))["after"], measured
                )
                controller.on_message({"type": "new"})
                self.assertEqual(events[-1]["type"], "reset")
                self.assertEqual(events[-1]["history"][0]["id"], identity)
                controller.on_message({"type": "delete", "id": identity})
                self.assertTrue(persisted.is_file())
                controller.on_message({"type": "delete", "id": identity})
                self.assertEqual(events[-1]["history"], [])
                self.assertFalse(persisted.exists())
                self.assertTrue(corrected.path.is_file())
