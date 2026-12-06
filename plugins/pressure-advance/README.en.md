# K3D Pressure Advance

[Русский](README.md) · [Installation](../../README.en.md#installation)

A port of the [K3D v2.8 Pressure Advance tower](https://k3d.tech/calibrations/la/calibrator/) for Klipper, Marlin, and RepRapFirmware with extruder drive D0. Open it from **K3D Calibrators**, the dedicated tab, or **Space → K3D Pressure Advance**.

1. Select the printer, process, and filament in Orca. The calibrator shows the nozzle, filament, and source of each imported setting. Override values in the form as needed.
2. Set the PA range and segment count. Use **Additional calibration goal** to choose what varies across the four faces.

| Additional goal | What changes across the faces |
| --- | --- |
| No additional goal | The length of the slow section, with longer sections making speed transitions easier to examine. |
| PA smooth time | The smoothing time between the selected bounds. Available for Klipper. |
| Acceleration | Wall acceleration between the selected bounds. |
| Volumetric flow | The wall speeds required to reach the flow range on fast sections. The form reports the flow after speed rounding. |

3. Use **Calculate tower** to see segment values from bottom to top and settings for the rear, right, front, and left faces. When the fast section is too short to accelerate or the speed exceeds the Orca profile limit, the table shows the estimated peak. Generate the G-code to open it in Preview. Preview requires an empty project.
4. Match the best section of the printed tower to the table. Enter the resulting PA in the filament preset or firmware settings by hand.

The form includes Russian and English help, follows Orca's language by default, and accepts a JSON translation file.

The extrusion multiplier adjusts the volume deposited while printing and the reported volumetric flow. Retract and recovery moves use their configured distances in both extrusion modes. A deretraction speed of 0 follows the retraction speed, including manual edits.

[Formulas and constraints](DEVELOPMENT.md) · [Build the API reference](../../docs/README.en.md#build-the-api-reference)
