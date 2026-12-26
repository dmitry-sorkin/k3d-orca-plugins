# Pressure Advance implementation

The [K3D v2.8 source](https://github.com/dmitry-sorkin/k3d-site/tree/main/docs/calibrations/la) defines the four test modes.

## Inputs and profile settings

[parameters.py](pressure_advance/parameters.py) defines the inputs for each mode and maps each goal to its range. [integration/orca_settings.py](pressure_advance/integration/orca_settings.py) adds the PA settings to the shared effective Orca profile. It converts filament flow ratio to percent for deposition and resolves percentage outer-wall acceleration against the normal acceleration. The shared controller applies manual overrides before creating a plan.

The catalog keeps the PA controller alive across tab switches. The standalone page adapter reuses its session. The [shared preferences](../common/k3d_common/preferences.py) propagate language changes to open forms.

## Tower geometry and sweep

[domain/calibration.py](pressure_advance/domain/calibration.py) plans the centered tower, diagonal raft and purge line in absolute printer XY. It checks both footprints against the profile's printable polygon and keep-out regions and checks the vertical extent against the available print height.

Each segment has at least five layers. Segment Z values include the first-layer offset. The raft uses the first layer of the first segment. The PA sweep interpolates between the smaller and larger bounds and uses six decimal places in the table and firmware commands. A varying range must produce distinct values after rounding. Equal endpoints define a constant setting.

## Motion and flow

[gcode/renderer.py](pressure_advance/gcode/renderer.py) prints the rear, right, front and left faces in that order, splitting each face into fast, slow and fast portions. In the base mode the slow section doubles at each face up to half the tower width. The other modes keep the length fixed and vary smoothing time, acceleration or fast-section flow.

The shared firmware adapters provide `M900`, `SET_PRESSURE_ADVANCE` and `M572 D0`. Klipper also supports its own smoothing command.

For bead width w and layer height h, the extrusion area in mm² is **A = (w − h)h + πh²/4**. For the flow goal, divide the requested flow by **A** and by the deposition multiplier expressed as a fraction.

The resulting fast speed uses the feedrate precision of `G1 F` and shares the 1,000 mm/s ceiling of the explicit fast speed. The slow speed uses the configured minimum and maximum speed difference.

At the high end of the flow range the planner may widen the tower to provide room for acceleration and deceleration. For every goal the shortest fast portion and the available profile limits give an optimistic peak at each face. The table shows the estimate when it falls below the command. Cornering and live firmware settings determine the actual motion.

The renderer sets `M221` to 100% and applies the multiplier to deposited material in its E coordinates, preserving configured E-only retract and recovery moves.

## Native PA preview after Slice plate

1. Start with an empty plate. Choose the printer, filament and process first, for example **Creality K1 SE 0.4 nozzle**, **Generic PLA** and **0.20mm Standard**.
2. Under **Process → Others → Slicing Pipeline Plugin**, add **K3D Kalibrators** last. Open **K3D Kalibrators → Pressure Advance**.
3. Enable **Settings → Automatically open G-code after slicing** to see the tower in a second OrcaSlicer window. Turn off **Allow only one OrcaSlicer instance** in Preferences. Otherwise the plugin warns you and skips automatic preview.
4. Click **Next** twice, then **Prepare slicing**. If prompted, import only the geometry from the indicated 3MF.
5. Wait for **Slicing prepared**, then click **Slice plate**.
6. Inspect the calibrated G-code in **K3D-PA-PREVIEW-ONLY**. Orca may ask to read the temporary slice or run its own executable. Close the viewer before slicing again.

Automatic preview is off by default. The plugin remembers the setting across restarts, printers and materials. When disabled, it skips the temporary slice, file copy and viewer launch.

In either mode, the original editor keeps the placeholder and its time estimate. **Export G-code** there consumes the pending calibration once.

### How the preview works

On OrcaSlicer 2.5.3 the [non-Bambu export pipeline](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.3/src/slic3r/GUI/BackgroundSlicingProcess.cpp#L863-L871) runs after the editor has loaded the placeholder. [PressureAdvancePreview](pressure_advance/ui/preview.py) records the internal slice path from the worker’s [GCodeExportFinished event](https://github.com/OrcaSlicer/OrcaSlicer/wiki/lifecycle_events). On a matching successful `SlicingJobComplete` it checks the single PA placeholder and pending body on the UI thread.

The export splice preserves the profile's expanded start and end commands and matches the slicer's layer tag dialect. The PA layer count and maximum layer Z comments come from the rendered body. The viewer opens a separate G-code copy under plugin storage. It uses the editor’s `--datadir` so both windows share profiles and settings.

The preview excludes subsequent scripts and plugins. Orca expands the machine end commands using the generated placeholder height, rounded up to a process layer. Regenerate any old 1 mm PA placeholder before slicing. Printers that already post-process during slicing keep Orca's own preview.
