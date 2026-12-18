# K3D Calibrators

[Русский](README.md) · [Installation](../../README.en.md#installation)

The main wheel bundles Max Flowrate, Pressure Advance, Retraction and Dimensional Accuracy. The plugin adds a single **K3D Calibrators** tab in Orca. Currently the catalog shows only Max Flowrate; the other calibrators are bundled but hidden. Forms keep edited values and open results as you switch sub-tabs.

Max Flowrate does not write the machine start and end G-code itself: Orca slices the plate, and at `psGCodePostProcess` the plugin replaces the object motion with the calibrator body. Select `K3D Max Flowrate` in the **Slicing Pipeline Plugin** print setting and grant the plugin the `tools` permission, which starts the slice and the export. When slicing is unavailable, the plugin writes a standalone file with its own start G-code, as before.

Max Flowrate, Pressure Advance and Retraction share a draft between the form and the catalog and offer a refresh when Orca settings change. Dimensional Accuracy restores runs from shared history. Keep **K3D Calibrators** enabled to receive discrepancy notifications.

On a printer with several extruders the profile card gains a tool selector, T0 to T(N-1). The chosen tool decides which values come from the profile's vector settings: nozzle diameter, travel speed, acceleration, the tool's printable height, retractions and machine limits. The choice lives in the session, survives switching sub-tabs and reaches the G-code as a `T{n}` command before the test moves, so Preview shows extrusion on the selected tool. With a single extruder the selector is hidden and nothing changes. A tool the profile does not have is reported as a form error, and the form falls back to the tool assigned to the filament.

Fields show format and range errors as you type. Calculation and generation validate the values again and check the planned test against printer limits.

[Wheel components](pyproject.toml) · [Calibrator registry](k3d_calibrators/catalog.py) · [Project conventions (Russian)](../../CALIBRATOR_CONVENTIONS.md)
