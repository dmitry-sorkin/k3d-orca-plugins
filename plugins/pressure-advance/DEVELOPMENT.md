# Pressure Advance implementation

The [K3D v2.8 source](https://github.com/dmitry-sorkin/k3d-site/tree/main/docs/calibrations/la) defines the four test modes.

## Inputs and profile settings

[parameters.py](pressure_advance/parameters.py) defines the inputs for each mode and maps each goal to its range. [integration/orca_settings.py](pressure_advance/integration/orca_settings.py) adds the PA settings to the shared effective Orca profile. It converts filament flow ratio to percent for deposition and resolves percentage outer-wall acceleration against the normal acceleration. The shared controller applies manual overrides before creating a plan.

The catalog keeps the PA controller alive across tab switches. The standalone page adapter reuses its session. The [shared preferences](../common/k3d_common/preferences.py) propagate language changes to open forms.

## Tower geometry and sweep

[domain/calibration.py](pressure_advance/domain/calibration.py) plans the centered tower, diagonal raft and purge line in absolute printer XY. It checks both footprints against the profile's printable polygon and keep-out regions and checks the vertical extent against the available print height.

Each segment has at least five layers. Segment Z values include the first-layer offset. The raft uses the first layer of the first segment. The PA sweep starts at `pa_start` and advances toward `pa_end` using exactly the entered `pa_step`, with six decimal places in the table and firmware commands. If the step does not land on the endpoint, one final segment uses `pa_end`. The form requires at least three segments, and a varying range must produce distinct values after rounding.

## Motion and flow

[gcode/renderer.py](pressure_advance/gcode/renderer.py) prints the rear, right, front and left faces in that order, splitting each face into fast, slow and fast portions. In the base mode the slow section doubles at each face up to half the tower width. The other modes keep the length fixed and vary smoothing time, acceleration or fast-section flow.

The shared firmware adapters provide `M900`, `SET_PRESSURE_ADVANCE` and `M572 D0`. Klipper also supports its own smoothing command.

For bead width w and layer height h, the extrusion area in mm² is **A = (w − h)h + πh²/4**. For the flow goal, divide the requested flow by **A** and by the deposition multiplier expressed as a fraction.

The resulting fast speed uses the feedrate precision of `G1 F` and shares the 1,000 mm/s ceiling of the explicit fast speed. The slow speed uses the configured minimum and maximum speed difference.

At the high end of the flow range the planner may widen the tower to provide room for acceleration and deceleration. For every goal the shortest fast portion and the available profile limits give an optimistic peak at each face. The table shows the estimate when it falls below the command. Cornering and live firmware settings determine the actual motion.

The renderer sets `M221` to 100% and applies the multiplier to deposited material in its E coordinates, preserving configured E-only retract and recovery moves.

## Bambu Lab

The PA wizard recognizes Marlin-compatible Bambu Lab models from `printer_model`. A missing model falls back to the preset name. Renaming a preset keeps the model binding. The [Bambu adapter](pressure_advance/gcode/firmware.py) turns off part cooling with `M106 S0` and sends [Orca's linear PA command](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.3/src/libslic3r/GCodeWriter.cpp#L599-L607) `M900 K… L1000 M10` before the first wall of each segment. Standard PA, volumetric flow and acceleration are available. Smoothing time requires Klipper.

The automatic flow range uses the nozzle, filament flow ratio and the selected filament's `filament_max_volumetric_speed`. An empty or zero limit keeps the usual 20 mm³/s upper bound. A positive limit can lower the upper bound and the standard fast speed. The planner adjusts the slow speed and lower bound to leave four distinct face flows with at least 20 mm/s contrast. The wizard compares the peak commanded wall flow on the four faces to the selected filament's positive limit in all three modes. For example, a 15–25 mm³/s sweep on Generic PLA with a 12 mm³/s limit can produce under-extrusion. The settings and review steps show a warning. Choose **Defaults** to reset the settings or **Prepare above limit** for an intentional override. Confirmation belongs to the displayed plan and its material limit. The export checker reports over-limit flow separately from structural errors.

### Verify a sliced plate

1. Start with an empty plate, a stock Bambu Lab 0.4 mm profile, Generic PLA and a 0.20 mm process. Put **K3D Kalibrators** last under **Process → Others → Slicing Pipeline Plugin**.
2. On dual-tool printers, select the filament in **K3D Kalibrators → Pressure Advance**. The plugin reads the physical tool from the active plate's filament map, falling back to the project-wide one-based `filament_map`. A prepared non-Bambu body resolves its final `T` command from the `filament_map` in the sliced G-code. A Bambu `T` command selects the zero-based filament slot. If the final assignment differs from the map used to prepare the test, the plugin rejects the slice and keeps the pending job.
3. Choose **Volumetric flow**, keep the other defaults, click **Next → Prepare slicing** and wait for **Slicing prepared**. Click **Slice plate** once. [OrcaSlicer 2.5.3 runs Bambu post-processing during slicing](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.3/src/slic3r/GUI/BackgroundSlicingProcess.cpp#L288-L300). The normal Preview should show a hollow tower with a raft. Stop if it shows the solid placeholder in the toolpath view. Orca reloads the moves and line offsets, so the thumbnail and total time and material estimates can still describe the placeholder.
4. Export the sliced plate locally as G-code or a single-plate G-code 3MF. From the repository root, run the [read-only checker](../../tools/check_bambu_pa.py) with `python3 tools/check_bambu_pa.py "/path/to/plate.gcode.3mf"`. Expect 110 layers, 33 mm and 11 segments from K0 to K0.1 in steps of 0.01. The first PA change follows the raft. A successful slice consumes the preparation. Prepare a fresh test before slicing again.

If the final printer, material, flow limit, nozzle, tool assignment or single labeled placeholder differs, the plugin rejects the slice and keeps the pending job. It also checks the original maximum layer height before replacing the motion because Orca has already expanded the machine end moves. Correct the assignment or reset and prepare again.

After a reset or successful slice, the pipeline rejects a fresh slice of the labeled Bambu PA placeholder. Remove it and prepare another test on an empty plate. Keep object labels and the pipeline enabled so Orca passes the model identity to the plugin.

### Confirm the printer applies K

The file check verifies commands and placement. Firmware behavior requires a physical test. For a print on the matching printer, [disable automatic flow calibration](https://github.com/OrcaSlicer/OrcaSlicer/wiki/pressure_advance_calib) in the print dialog. Compare the speed transitions on the same face from bottom to top using the [K3D guide](https://k3d.tech/calibrations/la/). Repeat with a narrower range around the most even segment, keeping the filament, nozzle and temperatures fixed. If the segments look identical, leave the saved K unchanged and check the printer's calibration settings and firmware.

## Separate PA preview for non-Bambu printers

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
