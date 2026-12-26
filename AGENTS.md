# Working on K3D Kalibrators

Keep agent instructions in this file. See [Architecture](docs/ARCHITECTURE.md) for layers, lifecycle and adding calibrators. Run [development commands](DEVELOPMENT.md) from the root with Python 3.11+. The plugin and [smoke test](tools/smoke_plugin.py) must run on Python 3.10.

## Where code belongs

- Read a similar implementation and its tests first. Keep calibrators in separate `plugins/<name>/` directories. Use relative imports. Only the router and catalog may combine calibrators.
- Keep `domain/`, `calculation.py` and `gcode/` independent of Orca, UI and profile adapters. Pass host data explicitly to `integration/` and `parameters.py`. Handle WebView messages in controllers.
- Move code into [common](plugins/common/k3d_common) when a second calibrator needs the same contract. Register new top-level modules in the [import layers](pyproject.toml). Avoid cycles and cross-package private imports.
- Ship one wheel with one catalog Pages capability and one slicing capability. Preserve registered names, route keys and the **Space → K3D** search path into the catalog. Set tab visibility in [`VISIBLE_KEYS`](plugins/k3d-kalibrators/k3d_kalibrators/catalog.py).

## Writing code

- Prefer small functions with explicit inputs and outputs. Use typed dataclasses for structured results. Limit `Any` to dynamic boundaries such as host callbacks and JSON. Validate inputs and use concrete types internally.
- Keep changes focused. Remove superseded code and avoid speculative abstractions and pass-through wrappers. Preserve compatibility adapters, public re-exports, saved settings and serialized formats.
- Name quantities by meaning and unit, e.g. `nominal_flow_mm3_s` and `retract_length_mm`. Distinguish path length, filament length, cross section and volume. Convert mm/s to mm/min at `G1 F` output. Explain non-obvious firmware commands in the adapter.
- Map each profile field once. Document its source, scope (tool, material or project), and how zero and empty values behave. Reuse its key for validation. Keep units in the schema and match keys and placeholders in `en.json` and `ru.json`.
- Update docstrings when signatures, message formats or data sources change. Fix failures without weakening checks. Give the exact rule and reason on each `# noqa` line.

## Calibration behavior

- Use one plan for tables and G-code. Pass `CalibrationSession.tool_index` to the snapshot reader. Reject an unavailable selection with `error.tool`. On multi-tool printers, select `T{n}` before the first test move.
- Manual bounds may only narrow the workspace. Preserve exclusions and check rounded moves with `MotionWriter`. Before planning Pressure Advance or Retraction paths, enforce the [100,000-line wall limit](plugins/common/k3d_common/jobs.py) even for calculation alone.
- Use the [shared pipeline](plugins/common/k3d_common/pipeline.py) for slicing wizards. Preserve the [registered class path](plugins/max-flowrate/max_flowrate/pipeline.py). Replace only model motion so Orca’s expanded start and end commands survive export.
- For Accuracy, preserve unsaved overrides and placement in the 3MF copy. Check predictions with both K3D and rounded Orca values. Revalidate saved corrections before applying them.

## Writing tests

- Import `k3d_kalibrators.*` from the wheel assembled by [pytest](conftest.py). Reuse fixtures and keep component setup local. Use the function-scoped `host` fixture for Orca state and `tmp_path` for files.
- Use `pytest.mark.parametrize` when only inputs and expected results vary. Parametrize fixtures for shared setup variants or [the same contract across implementations](plugins/k3d-kalibrators/tests/test_towers.py). Give cases readable IDs. Combine parameters only when each combination matters.
- Test independent behaviors separately. Keep stateful sequences together, such as [replanning with cached geometry](plugins/k3d-kalibrators/tests/test_dimensional_accuracy.py). Tests must pass alone and in any order.
- Assert observable results using independently derived expectations. Use [Hypothesis](tests/test_invariants.py) for numeric and geometric invariants. Preserve branch coverage when consolidating cases.

## Verification

Run all applicable checks. [prek.toml](prek.toml) defines both hook stages.

| Change | Checks |
| --- | --- |
| Documentation | Spelling, local links and applicable commit hooks |
| Python | Ruff lint and format, Pyrefly, Import Linter and affected pytest cases |
| Shared behavior or fixtures | `uv run --frozen python tools/check_coverage.py` across `plugins/` and `tests/` |
| G-code | Check physical limits. Compare output before and after refactoring on identical inputs |
| WebView | Frontend lint, packaged jsdom tests, then Chromium in both themes |
| Packaging | Build and verify the wheel, then smoke-test it on Python 3.10 |
| Public Python API | Rebuild pdoc and check the affected pages under `build/api/` |
| Tooling or dependencies | Review lockfile changes, run both hook stages and browser tests |

Compare ports against the [K3D source](https://github.com/dmitry-sorkin/k3d-site) with reproducible inputs. The wheel builds without a site checkout. Report native Orca checks separately from simulated host and browser tests. In Orca, check empty and occupied projects, material and tool changes, draft persistence across tabs, both themes and Preview.

## Documentation and releases

- Keep only the root [English](README.md) and [Russian](README.ru.md) READMEs. Put formulas, units and limits in `plugins/<name>/DEVELOPMENT.md`. Record intentional [differences from K3D](docs/ORCA_DIFFERENCES.md). Write code, comments, docstrings, commits and GitHub publications in English.
- “Build the plugin” means build and install by default. On Windows run `.\tools\build_and_install_orca.ps1`. If Orca is running, leave the active draft intact until the user chooses **Delete cache and reload**. Use `tools/build_wheel.py` for tests, releases or explicit build-only requests.
- Set `project.version` in the [collection metadata](plugins/k3d-kalibrators/pyproject.toml). Use `X.Y` with an optional prerelease suffix (`b0` in `1.5b0`). Change `X` only on request. Increment `Y` before pushing calibrator changes. Leave versions unchanged for documentation or tooling alone. The [build hook](plugins/k3d-kalibrators/hatch_build.py) generates the timestamp separately.
