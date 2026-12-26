"""Test workbook equivalence and safe Orca project round trips."""

import json
from functools import partial
from pathlib import Path
from shutil import copyfile
from typing import Any
from unittest.mock import Mock, patch
from zipfile import ZipFile

import pytest
from k3d_kalibrators.accuracy import calculation as calc
from k3d_kalibrators.accuracy.integration import project as projects
from k3d_kalibrators.accuracy.integration.storage import AccuracyStorage
from k3d_kalibrators.accuracy.ui import controller as ui
from k3d_kalibrators.common.errors import CalibrationError


@pytest.fixture(params=["absolute", "relative", "balanced"])
def goal(request: pytest.FixtureRequest) -> str:
    return request.param


@pytest.fixture
def nominal() -> dict[str, float]:
    return {row.code: row.nominal_mm for row in calc.DIMENSIONS}


def test_contour_cancels_in_depth_and_beam_width_uses_the_other_axis(
    goal: str,
    nominal: dict[str, float],
) -> None:
    scales = {"x": 0.98, "y": 1.02}
    extra_width_mm = 0.2
    readings: dict[str, float] = {}
    for row in calc.DIMENSIONS:
        scale = scales[row.axis]
        readings[row.code] = (
            row.nominal_mm + (extra_width_mm if row.kind != "depth" else 0)
        ) * scale
    calculation = calc.calculate(readings, goal, True)
    result = calculation.correction
    assert result.scale_x == pytest.approx(1 / scales["x"], abs=5e-8)
    assert result.scale_y == pytest.approx(1 / scales["y"], abs=5e-8)
    assert result.contour_mm == pytest.approx(-extra_width_mm / 2, abs=5e-8)
    assert calculation.predicted == pytest.approx(nominal, abs=5e-8)
    assert calc.calculate(readings, goal, False).correction.contour_mm == 0


def test_zero_contour_removes_existing_orca_offset(goal: str, nominal: dict[str, float]) -> None:
    baseline = -0.007
    readings = {
        row.code: row.nominal_mm + (2 * baseline if row.kind != "depth" else 0)
        for row in calc.DIMENSIONS
    }
    calculation = calc.calculate(readings, goal, False, baseline)
    assert calculation.correction.contour_mm == 0
    assert calculation.correction.scale_x == pytest.approx(1, abs=5e-8)
    assert calculation.correction.scale_y == pytest.approx(1, abs=5e-8)
    assert calculation.predicted == pytest.approx(nominal, abs=5e-8)


def test_workbook_example_distinguishes_contour_delta_from_final_orca_value() -> None:
    values = (14.99, 14.96, 29.99, 99.77, 144.67, 14.94, 14.95, 29.96, 99.9, 144.9)
    readings = {row.code: value for row, value in zip(calc.DIMENSIONS, values, strict=True)}
    calculation = calc.calculate(readings, "absolute", True)
    sheet = calculation.correction
    sheet_prediction = calculation.predicted
    calculation = calc.calculate(readings, "absolute", True, -0.007)
    orca = calculation.correction
    orca_prediction = calculation.predicted
    assert sheet.contour_mm == pytest.approx(0.0065530275768, abs=5e-8)
    assert orca.contour_mm == pytest.approx(-0.0004469724232, abs=5e-8)
    assert list(sheet_prediction.values()) == list(orca_prediction.values())
    assert [f"{value:.2f}" for value in sheet_prediction.values()] == [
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
    ]
    assert orca.rounded_for_orca() == calc.Correction(1.0018, 1.0011, 0.0)
    assert sheet.rounded_for_orca().contour_mm == 0.007


@pytest.mark.parametrize("value", [1e-323, 1e308])
def test_unrepresentable_dimensions(nominal: dict[str, float], value: float) -> None:
    with pytest.raises(CalibrationError, match=r"error\.correction_range"):
        calc.calculate(dict.fromkeys(nominal, value), "absolute", True)


def test_rejects_collapsed_dimensions(nominal: dict[str, float]) -> None:
    with pytest.raises(CalibrationError, match=r"error\.correction_dimension"):
        calc.calculate(nominal | {"XLL": 10}, "absolute", True)
    dimension = "XWS"
    thin = nominal | {dimension: 0.0015}
    correction = calc.Correction(1.0, 1.0, -0.0005)
    assert calc.predict_dimensions(thin, correction, 0)[dimension] > 0
    with pytest.raises(CalibrationError, match=r"error\.correction_dimension"):
        calc.correction_for_orca(correction, thin, 0)


@pytest.mark.orca
@pytest.mark.usefixtures("host")
@pytest.mark.parametrize("action", ["plan", "apply", "verification"])
def test_invalid_saved_correction_allows_editing_but_blocks_export(
    storage: Path,
    nominal: dict[str, float],
    action: str,
) -> None:
    store = AccuracyStorage(storage)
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
    store.save_run(run)
    messages: list[dict[str, Any]] = []
    controller = ui.AccuracyController(messages.append)
    with (
        patch.object(ui, "export_project") as export,
        patch.object(controller, "open_file") as open_file,
    ):
        controller.on_message({"type": "load", "id": key})
        assert messages[-1]["type"] == "run"
        assert messages[-1]["orca_correction"] is None
        assert messages[-1]["run"]["before"] == run["before"]
        assert messages[-1]["correction_error"]
        controller.on_message({"type": action, "id": key})
        assert messages[-1]["type"] == "error"
        export.assert_not_called()
        open_file.assert_not_called()
    assert store.run(key) == run


PRIMARY_ID, SECONDARY_ID = "1", "2"
SHARED_INSTANCE = (PRIMARY_ID, 1)
CUBE = "cube.stl"
CENTER = (50, 45, 15)
BASELINE_CONTOUR_MM = -0.007
STALE_GCODE = "Metadata/plate_1.gcode"
MATERIAL = "Material"


def write_project(path: Path, test_model: bool = False) -> None:
    """Construct an Orca-shaped archive with one test or three print instances."""
    transforms = [f'<item objectid="{PRIMARY_ID}" transform="1 0 0 0 1 0 0 0 1 100 100 15"/>']
    name = "k3d_accuracy_test_v8.stl" if test_model else CUBE
    objects = [f'<object id="{PRIMARY_ID}"><metadata key="name" value="{name}"/></object>']
    plates = {1: [(PRIMARY_ID, 0)]}
    if not test_model:
        center = " ".join(map(str, CENTER))
        transforms.append(
            f'<item objectid="{SECONDARY_ID}" transform="0.8 0 0 0 0.8 0 0 0 1 {center}"/>',
        )
        transforms.append(
            f'<item objectid="{PRIMARY_ID}" transform="1 0 0 0 1 0 0 0 1 280 100 15"/>',
        )
        objects.append(
            f'<object id="{SECONDARY_ID}"><metadata key="name" value="{CUBE}"/></object>',
        )
        plates[1].append((SECONDARY_ID, 0))
        plates[2] = [SHARED_INSTANCE]
    for plate_id, entries in plates.items():
        instances = "".join(
            f'<model_instance><metadata key="object_id" value="{obj}"/>'
            f'<metadata key="instance_id" value="{idx}"/></model_instance>'
            for obj, idx in entries
        )
        objects.append(
            f'<plate><metadata key="plater_id" value="{plate_id}"/>{instances}</plate>',
        )
    vertices = '<vertex x="-15" y="-15" z="-15"/><vertex x="15" y="15" z="15"/>'
    meshes = "".join(
        f'<object id="{index}"><mesh><vertices>{vertices}</vertices></mesh></object>'
        for index in ((PRIMARY_ID,) if test_model else (PRIMARY_ID, SECONDARY_ID))
    )
    with ZipFile(path, "w") as archive:
        archive.writestr(
            "3D/3dmodel.model",
            f"<model><resources>{meshes}</resources><build>{''.join(transforms)}</build></model>",
        )
        archive.writestr(
            "Metadata/model_settings.config",
            f"<config>{''.join(objects)}</config>",
        )
        archive.writestr(
            "Metadata/project_settings.config",
            json.dumps(
                {
                    "xy_contour_compensation": str(BASELINE_CONTOUR_MM),
                    "printable_area": ["0x0", "220x0", "220x220", "0x220"],
                },
            ),
        )
        archive.writestr(STALE_GCODE, "stale")


@pytest.fixture
def project(tmp_path: Path) -> projects.Project:
    original = tmp_path / "original.3mf"
    write_project(original)
    return projects.Project(original)


CORRECTION = calc.Correction(1.04, 1.06, 0.25)


def test_active_plate_compensation_preserves_centers_and_skips_shared_objects(
    project: projects.Project,
    tmp_path: Path,
) -> None:
    target = tmp_path / "corrected.3mf"
    plan = project.plan(0, {1}, CORRECTION)
    changes = plan.changes
    assert plan.skipped == [{"name": CUBE, "reason": "shared", "count": 1}]
    (change,) = changes
    assert change["transform"][9:] == CENTER
    assert change["scale"][0] == pytest.approx(0.832, abs=5e-8)
    project.write(target, changes)
    with ZipFile(target) as archive:
        assert STALE_GCODE not in archive.namelist()
    copy = projects.Project(target)
    assert copy.plates == project.plates
    assert copy.instances[SHARED_INSTANCE] == project.instances[SHARED_INSTANCE]
    assert copy.contour(PRIMARY_ID) == BASELINE_CONTOUR_MM
    assert copy.contour(SECONDARY_ID) == CORRECTION.contour_mm
    repeated = copy.plan(0, {1}, CORRECTION, {"entries": changes}).changes
    assert projects.same_scale(repeated[0]["scale"], change["scale"])


def test_receipt_survives_rename_and_rebased_object_number(
    project: projects.Project,
    tmp_path: Path,
) -> None:
    target = tmp_path / "corrected.3mf"
    renamed = tmp_path / "renamed.3mf"
    storage = AccuracyStorage(tmp_path)
    changes = project.plan(0, {1}, CORRECTION).changes
    key = "f" * 32
    project.write(target, changes, receipt_id=key)
    storage.write(
        storage.path(key, ".receipt.json"),
        {"path": str(target), "entries": changes},
    )
    new_id = "3"
    with ZipFile(target) as source, ZipFile(renamed, "w") as destination:
        for name in source.namelist():
            content = source.read(name)
            for attribute in ("objectid", "object id", 'key="object_id" value'):
                old = f'{attribute}="{SECONDARY_ID}"'.encode()
                new = f'{attribute}="{new_id}"'.encode()
                content = content.replace(old, new)
            destination.writestr(name, content)
    resaved = projects.Project(renamed)
    assert projects.project_receipt_id(renamed) == key
    receipt = storage.receipt(str(renamed), resaved.receipt_id)
    repeated = resaved.plan(0, {1}, CORRECTION, receipt).changes
    (change,) = repeated
    assert change["object_id"] == new_id
    assert projects.same_scale(change["current_scale"], change["scale"])


@pytest.fixture
def edge_project(tmp_path: Path) -> projects.Project:
    path = tmp_path / "edge.3mf"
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
    return projects.Project(path)


@pytest.mark.parametrize(
    "correction",
    [calc.Correction(1.10, 1, 0), calc.Correction(1.02, 1, 0.8)],
    ids=["scale", "contour"],
)
def test_compensation_must_fit_plate(
    edge_project: projects.Project,
    correction: calc.Correction,
) -> None:
    # Replanning with cached vertices must still check the new scale and contour.
    valid = edge_project.plan(1, {1}, calc.Correction(1.02, 1, 0.1))
    assert not valid.skipped
    assert len(valid.changes) == 1
    plan = edge_project.plan(1, {1}, correction)
    assert not plan.changes
    assert plan.skipped[0]["reason"] == "workspace"


@pytest.fixture
def native_project(storage: Path, host: Mock) -> Path:
    path = storage / "native.3mf"
    write_project(path, test_model=True)
    plater = host.plater.return_value
    plater.export_3mf_copy.side_effect = partial(copyfile, path)
    plater.project_path.return_value = str(path)
    bundle = host.preset_bundle.return_value
    bundle.current_filament_preset_names.return_value = [MATERIAL]
    bundle.full_config_value.side_effect = {"nozzle_diameter": [0.4]}.get
    host.model.return_value.objects.return_value = [object()]
    host.model.return_value.current_plate_index.return_value = 0
    host.ui.message.side_effect = ["no", "yes"]
    return path


@pytest.mark.orca
def test_workflow_includes_history_baseline_offset_and_confirmed_copy(
    native_project: Path,
    storage: Path,
) -> None:
    expected_contour_mm = 0.093
    events: list[dict[str, Any]] = []
    controller = ui.AccuracyController(events.append)
    with patch.object(ui, "open_in_current_orca") as from_native:
        controller.on_message({"type": "capture"})
        run = events[-1]["run"]
        identity = run["id"]
        measured = {
            row.code: row.nominal_mm - (0.2 if row.kind != "depth" else 0)
            for row in calc.DIMENSIONS
        }
        controller.on_message(
            {
                "type": "calculate",
                "id": identity,
                "values": measured,
                "goal": "absolute",
                "use_contour": True,
            },
        )
        assert events[-1]["run"]["correction"]["contour_mm"] == pytest.approx(
            expected_contour_mm,
            abs=5e-8,
        )
        assert MATERIAL in events[-1]["note"]
        assert events[-1]["history"][0]["calculated"]
        assert not events[-1]["history"][0]["verified"]
        # A calculated run can be used immediately, without opening
        # a verification project or inventing follow-up measurements.
        write_project(native_project)
        controller.on_message({"type": "plan", "id": identity})
        assert len(events[-1]["rows"]) == 1
        controller.on_message({"type": "apply", "id": identity})
        assert events[-1]["type"] == "file"
        from_native.assert_called_once()
        corrected = projects.Project(from_native.call_args.args[0])
        assert corrected.contour(PRIMARY_ID) == BASELINE_CONTOUR_MM
        assert corrected.contour(SECONDARY_ID) == pytest.approx(expected_contour_mm, abs=5e-8)
        (persisted,) = (storage / "accuracy-v1").glob("*.run.json")
        saved = json.loads(persisted.read_text(encoding="utf-8"))
        assert saved["applied"]
        assert not saved["verified"]

        controller.on_message({"type": "verification", "id": identity})
        assert from_native.call_count == 2
        verification = projects.Project(from_native.call_args.args[0])
        assert verification.contour(PRIMARY_ID) == pytest.approx(expected_contour_mm, abs=5e-8)
        controller.on_message({"type": "confirm", "id": identity, "values": measured})
        assert events[-1]["run"]["verified"]
        assert MATERIAL in events[-1]["note"]
        assert json.loads(persisted.read_text(encoding="utf-8"))["after"] == measured
        controller.on_message({"type": "new"})
        assert events[-1]["type"] == "reset"
        assert events[-1]["history"][0]["id"] == identity
        controller.on_message({"type": "delete", "id": identity})
        assert persisted.is_file()
        controller.on_message({"type": "delete", "id": identity})
        assert events[-1]["history"] == []
        assert not persisted.exists()
        assert corrected.path.is_file()
