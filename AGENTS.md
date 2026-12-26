# Working on K3D Kalibrators

Keep agent instructions here. See [Architecture](docs/ARCHITECTURE.md) for extension points and [Development](DEVELOPMENT.md) for setup, runtime compatibility and checks.

## Required workflow for features and bug fixes

1. Before coding, define what the user should observe, the acceptance criteria and the relevant boundaries or failure cases.
2. Add or identify a [behavioral test](docs/TESTING.md). When feasible, run it before the change and confirm it fails for the expected reason.
3. Implement the change and run the test. Show what failed before and passes now, or explain why a baseline was impractical.

## Mandatory test rule

Declare every value you supply and later check **once**, then reuse the same named variable, parameter or fixture field in setup and assertions. This includes mock calls and serialized data. See [test examples](docs/TESTING.md#reuse-test-values).

~~~python
# Wrong
flow.send("select_tool", tool=1)
assert flow.latest("state")["tool_index"] == 1

# Right
selected_tool = 1
flow.send("select_tool", tool=selected_tool)
assert flow.latest("state")["tool_index"] == selected_tool
~~~

## Project constraints

- Keep calibrators independent in `plugins/<name>/`. Only the router and catalog combine them. Use relative imports and register new top-level modules in the [import layers](pyproject.toml). Share code in [common](plugins/common/k3d_common) when a second calibrator needs the same contract.
- Keep calculations and G-code independent of Orca, UI and profile adapters. Pass host data explicitly to adapters and field schemas. Validate dynamic inputs at the boundary and use concrete types internally.
- Ship one wheel with one catalog Pages capability and one slicing capability. Preserve registered names, public re-exports, saved settings and formats, route keys and **Space → K3D** navigation. Set visibility in [`VISIBLE_KEYS`](plugins/k3d-kalibrators/k3d_kalibrators/catalog.py).
- Name quantities by meaning and unit. Distinguish path length, filament length, cross section and volume. Convert mm/s to mm/min at `G1 F` output. Explain non-obvious firmware commands in the adapter.
- Map each profile field once. Document its source, scope and handling of zero and empty values. Keep units in the schema, use the field key for validation and match translation keys and placeholders across locales.

## Calibration behavior

- Use one plan for tables and G-code. Pass `CalibrationSession.tool_index` to the snapshot reader. Reject unavailable tools with `error.tool`. On multi-tool printers, select `T{n}` before the first test move.
- Manual bounds may only narrow the workspace. Preserve exclusions and check rounded moves with `MotionWriter`. Enforce the [tower wall limit](plugins/common/k3d_common/jobs.py) before planning Pressure Advance or Retraction paths, even for calculation alone.
- Slicing wizards use the [shared pipeline](plugins/common/k3d_common/pipeline.py). Preserve the [registered class path](plugins/max-flowrate/max_flowrate/pipeline.py). Replace only model motion so Orca’s expanded start and end commands survive export.
- For Accuracy, preserve unsaved overrides and placement in the 3MF copy. Check predictions with both K3D and rounded Orca values. Revalidate saved corrections before applying them.

## Documentation and releases

- Keep only the root [English](README.md) and [Russian](README.ru.md) READMEs. Put formulas, units and limits in `plugins/<name>/DEVELOPMENT.md`. Record intentional [differences from K3D](docs/ORCA_DIFFERENCES.md). Write code, comments, docstrings, commits and GitHub publications in English.
- “Build the plugin” means [build and install](DEVELOPMENT.md#local-installation) unless the user requests a wheel only. Preserve active Orca drafts until the user reloads.
- Use `X.Y` with an optional prerelease suffix in [`project.version`](plugins/k3d-kalibrators/pyproject.toml). Change `X` only on request. Increment `Y` before pushing calibrator changes. Skip version changes for docs or tooling alone.

## Final checklist

Do not mark work complete until all applicable items pass.

- [ ] Each acceptance criterion has evidence from a test or observed result.
- [ ] Tests cover regressions, relevant boundaries and meaningful failures.
- [ ] Every asserted input has one named source. Tests tolerate behavior-preserving refactors.
- [ ] All [applicable checks](DEVELOPMENT.md#choose-checks) pass without weakening any gate.
- [ ] Affected documentation and docstrings reflect the change.
- [ ] The report separates simulated checks from native Orca results and identifies any unverified Orca behavior.
