# K3D Retraction

[Русский](README.md) · [Installation](../../README.en.md#installation)

A two-tower test based on the [K3D methodology](https://k3d.tech/calibrations/retractions/). Open it in **K3D Retraction**, from the **K3D Calibrators** catalog, or through Orca's **Space** search.

1. Select the printer, process, and filament in Orca. The calibrator uses the effective values, including filament retraction overrides. You can edit the fields by hand.
2. Set retraction length and speed for the bottom and top segments. To sweep only one parameter, use matching endpoints for the other. A zero length skips retraction in that segment.
3. Choose a mode. Normal mode alternates the starting tower between layers. Hard mode starts every layer on the right, adding a crossing at layer changes.
4. Select **Calculate segments** to see the start height, distance, and speed of each segment. Generate the G-code to load it in Preview with an empty Orca project.
5. After printing, match the result to the table and enter the selected values in your preset.

The plugin supports Klipper, Marlin, and RepRapFirmware. The selected speed applies to both retract and recovery. When the active filament preset enables Pressure Advance, the calibrator uses its fixed coefficient. You can override the coefficient or keep the value set by firmware and machine start G-code.

[Implementation notes](DEVELOPMENT.md) · [API reference](../../docs/README.en.md#build-the-api-reference)
