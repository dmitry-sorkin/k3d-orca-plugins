# K3D Kalibrators architecture

Orca loads [one plugin](../plugins/k3d-kalibrators/k3d_kalibrators/__init__.py) with one Pages capability and one slicing capability. Each calibrator is a tab inside the catalog. Stable capability names let Orca reuse saved settings across upgrades.

## Package and import boundaries

The [Hatchling hook](../plugins/k3d-kalibrators/hatch_build.py) maps the [component directories](../plugins/k3d-kalibrators/pyproject.toml) into sibling packages under `k3d_kalibrators`. For example, `plugins/max-flowrate/max_flowrate/ui/controller.py` becomes `k3d_kalibrators.max_flowrate.ui.controller`. Tests, pdoc and Import Linter use this assembled layout.

Imports flow downward and may skip layers. The [import contracts](../pyproject.toml) cover indirect and type-only imports too.

### Collection

```text
UI / router
 ↓
Catalog
 ↓
Independent calibrators
 ↓
common
```

### Inside a calibrator

Some layers are optional. The `|` separates modules that cannot import one another.

```text
UI
 ↓
parameters | integration | pipeline
 ↓
gcode
 ↓
domain | calculation
```

## Page and session lifetime

The [catalog](../plugins/k3d-kalibrators/k3d_kalibrators/catalog.py) pairs each stable key with a controller factory and a [CalculatorView](../plugins/common/k3d_common/assets.py). `VISIBLE_KEYS` sets the default tabs. Hidden calibrators still ship in the wheel.

Five clicks on a mounted calibrator's build stamp toggle developer mode. Enabling reveals the hidden tabs and sends `developer_mode: true` to mounted routes; disabling sends `developer_mode: false`, removes the hidden tabs and switches away from one if it was active.

The [router](../plugins/k3d-kalibrators/k3d_kalibrators/ui/router.py) assembles the WebView in `get_ui()`. Opening a tab creates its controller and mounts its view once. Switching tabs preserves both. Only the active route may send actions to `on_message()`. Reloading the WebView invalidates old route IDs and disconnects controllers.

Each G-code calibrator keeps its confirmed profile, selected filament and manual edits in a [session](../plugins/common/k3d_common/session.py) for the plugin lifetime. [Language preferences](../plugins/common/k3d_common/preferences.py) persist in plugin storage.

If a saved filament disappears before the first profile loads, the wizard shows the error and keeps calibration disabled. Choosing **Refresh from Orca**, returning to the tab or refocusing the window retries the current profile.

The first wizard step also has an **Update** button next to **Next** that refreshes the profile. Activating the calculator page or opening its first step rechecks the current filament count; if Orca's material list no longer matches the confirmed profile, the wizard returns to that step and asks for a refresh instead of keeping stale settings. Modern printers can expose more filament slots than physical tools, so this check counts filaments rather than tools.

The first step and the shared profile card select a filament slot, not a physical extruder. Each option shows the mapped tool and filament name, for example `T0 - Generic PPA`. The [profile reader](../plugins/common/k3d_common/profiles.py) derives the tool from the effective `filament_map`, so one tool can offer every material assigned to it. On multi-tool printers such as the H2D, Orca can store that map per plate instead of in the project-wide configuration. The [live profile adapter](../plugins/common/k3d_common/live_profiles.py) reads the active plate's override from a project copy exported by Orca and falls back to the project-wide map when the host or plate does not provide one. Returning to the tab or pressing **Refresh from Orca** reloads the map.

Bed point coordinates arrive in Orca's `ConfigOptionPoints` serialization, or as JSON point lists in forms and tests. The reader mirrors Orca's comma, lowercase `x` and numeric-prefix decoding. Orca's `bed_exclude_area` may also describe compound keep-outs with repeated or touching vertices; these are accepted as one even-odd region and split into simple pieces before layout checks, so internal bridge edges cannot reject a footprint.

## From profile to output

### G-code planning

1. The controller passes the preset bundle and filament selection to the [profile reader](../plugins/common/k3d_common/profiles.py).
2. The form resolves defaults, profile values and manual edits into validated inputs. The [workspace adapter](../plugins/common/k3d_common/orca_workspace.py) applies printer, tool and form limits.
3. The table and renderer share one plan. [MotionWriter](../plugins/common/k3d_common/motion.py) checks rounded moves against the workspace.

### Output by calibrator

- **Max Flowrate, Pressure Advance and Retraction** prepare a placeholder and a pending calibration body. At `psGCodePostProcess`, the [shared pipeline](../plugins/common/k3d_common/pipeline.py) uses [slice markers](../plugins/common/k3d_common/slicer.py) to replace model motion while preserving Orca's expanded start and end commands. Prepared bodies record the selected filament slot so the slicer can resolve the calibration `T` command from the final `filament_map` after Orca has remapped tools. Missing markers leave the export untouched. Bambu PA also checks the prepared model, printer, filament slot, material and nozzle against the final slice. A mismatch returns a recoverable error and preserves the pending body. A successful splice consumes the body. The [Max Flowrate wrapper](../plugins/max-flowrate/max_flowrate/pipeline.py) preserves the registered class path.
- **Retraction** uses the same wizard and pipeline with the [retraction renderer](../plugins/retraction/retraction/gcode/renderer.py) body. Its standalone `generate_gcode` remains available for callers that need a complete file. Retraction and PA each have an optional preview of the sliced body in a separate OrcaSlicer window.
- **Accuracy** follows a separate path. Its [controller](../plugins/accuracy/accuracy/ui/controller.py) uses `export_3mf_copy()` to capture unsaved overrides. The [project adapter](../plugins/accuracy/accuracy/integration/project.py) applies instance scale and object contour corrections to a copy. The router forwards project events to [AccuracyNotifications](../plugins/accuracy/accuracy/ui/notifications.py), which shows one notice per distinct set of discrepancies.

## Adding a calibrator

1. Create `plugins/<name>/<package>/` and register it in `tool.k3d-wheel.components` and the import contracts.
2. Register the controller, view and translated label in the catalog.
3. Add the key to `VISIBLE_KEYS` when the tab is ready to show.

### Implementation examples

- **Slicing wizard** — follow [Pressure Advance](../plugins/pressure-advance/pressure_advance/ui/controller.py) or [Retraction](../plugins/retraction/retraction/ui/controller.py). Declare fields in `parameters.py`, use `Field.when` for conditional inputs and set `methodology_url`. Implement `CalibrationController.build_output()` to return a `CalibrationOutput` with G-code, tables and notes. Include the pending body filename in `common.pipeline.BODY_NAMES`. Override the publishing or lifecycle hooks only when the calibrator needs extra checks.
- **Custom view** — follow [Accuracy](../plugins/accuracy/accuracy/ui/assets). Keep the HTML fragment, CSS and JavaScript separate. Use `<!-- calibration heading -->`, scope styles with `:host` and return a cleanup function from `mountPage(root, bridge)`.
