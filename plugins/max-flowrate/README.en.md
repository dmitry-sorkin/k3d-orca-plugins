# K3D Max Flowrate for OrcaSlicer

[Русский README](README.md)

A [K3D method](https://k3d.tech/calibrations/max_flowrate/calibrator/) test that prints individual samples at increasing flow rates. Every step receives the same specified length of filament. The sample table shows flow, line cross-section, and print parameters.

## Installation and use

1. Install the [collection](../../README.en.md#installation) and open Max Flowrate. For a standalone installation, [build the wheel](#build) and select it in Orca's plugin manager.
2. Select the printer, process, and material in Orca. The test uses filament slot 1 and its assigned tool. Start G-code must select that tool, preheat, and home the printer.
3. Set the flow range. Each field shows its units, help, and value source. When Orca settings change, the page offers to **Update values**. Manual overrides are kept. **Refresh from Orca** is always available. The plugin checks for changes again before calculation and generation.
4. Review the start and end G-code. Click **Calculate samples**. If only part of the range fits, confirm the listed steps.
5. In an empty project, click **Generate and open in Preview**. If the project contains models, a separate dialog asks you to remove them or open an empty project. If automatic opening is unavailable, the form shows the saved file path for manual import.
6. Print the test with your printer's normal workflow. Match the last usable sample to the table and use the result to tune the filament's maximum volumetric flow.

Marlin, Klipper and RepRapFirmware are supported for horizontal beds. Automatic opening uses Orca 2.5.2's Windows file handoff. Enable the Klipper adaptive mesh option only when exclude_object is configured. Generated files are stored in the plugin's jobs directory.

For Klipper, the preview warns if the test will command more than the default `max_extrude_cross_section` for the selected nozzle. It shows the minimum whole-number print speed for the selected flow range and purge. If your printer allows the selected cross-section, click Generate again to export the test.

## Settings and placeholders

The plugin reads Orca's merged preset configuration, including unsaved edits and project values exposed by the API. Filament retraction overrides take precedence over tool settings. A deretraction speed of 0 follows the retraction speed, including manual edits. The bed temperature uses the plate type reported by the API. Enter it manually when that type differs from the plate you wish to use or when the value is unavailable.

Object and modifier overrides, toolhead collision settings, material changes during the test, and named profiles from the web calibrator require separate support.

Supported placeholders include $HOTTEMP, $BEDTEMP, $FLOW (100%), simple temperature references such as {nozzle_temperature_initial_layer[initial_extruder]} and {chamber_temperature}, and {initial_extruder}, {current_extruder}, and [initial_no_support_extruder] for the test tool. Unsupported expressions, conditions, or placeholders produce a field error showing the offending text. You can override machine G-code for the current test. Edit literal temperatures directly in G-code.

Help for flow range, speeds, step size, filament length, nozzle diameter and Z-offset comes from the [K3D calibrator source](https://github.com/dmitry-sorkin/k3d-site/blob/5646f3e7822e3580526c25c97d00306ccba67b3a/docs/calibrations/max_flowrate/assets/js/lib.js). The plugin provides its own help for fields it handles differently.

## Differences from the web calibrator

- Flow range, step size, print speed and filament length per sample define the test. Travel speed, temperatures and machine G-code normally come from Orca.
- The plugin reads the printable polygon and exclusion zones in printer coordinates. On the web form, the equivalent inputs are bed dimensions and a centered-origin checkbox.
- The web generator sets filament diameter, retraction, extrusion mode and acceleration internally. The plugin can inherit these values from Orca and override them for the test. Chamber temperature is used for G-code substitution only. Klipper adaptive mesh is optional.

## Language and custom translations

Open **Language and translations** next to the page title. Russian and English are bundled. Automatic selection uses Orca's language when the plugin API exposes it. Orca 2.5.2 uses the system language reported by the WebView. You can select a language manually or load a UTF‑8 JSON file. Omitted strings use the built-in catalog. Unrecognized locales fall back to English.

~~~json
{
  "locale": "en",
  "strings": {
    "title": "Volumetric flow test",
    "result.saved": "Open this file in Orca: {path}"
  }
}
~~~

See the [Russian](max_flowrate/ui/i18n/ru.json) and [English](max_flowrate/ui/i18n/en.json) catalogs for message IDs. Preserve interpolation tokens such as {path} and {count}. Loaded translations persist in plugin settings. Use **Clear custom translations** to remove them.

## Build

From the orca-plugins root, run:

~~~powershell
python tools/build_wheel.py plugins/max-flowrate
~~~

The build requires Python 3.11+. From plugins/max-flowrate, run **python -B -m unittest discover -s tests -v**. See the [developer notes](DEVELOPMENT.md) for the method, settings, and firmware adapters and the [project conventions](../../CALIBRATOR_CONVENTIONS.md) for future calibrators.

Based on K3D v0.7 by Dmitry Sorkin, Kekht, and YTKAB0BP. Licensed under [GPL-3.0](LICENSE).

[Building the API reference](../../docs/README.en.md#build-the-api-reference)
