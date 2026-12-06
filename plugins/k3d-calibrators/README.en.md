# K3D Calibrators

[Русский](README.md) · [Installation](../../README.en.md#installation)

The main wheel bundles Max Flowrate, Pressure Advance, Retraction and Dimensional Accuracy. Each calibrator has a tab in the **K3D Calibrators** page. Forms keep edited values and open results as you switch tabs within that page. Each calibrator's dedicated tab in Orca can be enabled through the plugin manager.

Max Flowrate, Pressure Advance and Retraction share a draft between their two views and offer a refresh when Orca settings change. Dimensional Accuracy restores runs from shared history. Keep either **K3D Calibrators** or **K3D Accuracy** enabled to receive discrepancy notifications. If the standalone Max Flowrate wheel is installed, disable it in the plugin manager to remove the duplicate tab.

Fields show format and range errors as you type. Calculation and generation validate the values again and check the planned test against printer limits.

[Wheel components](pyproject.toml) · [Calibrator registry](k3d_calibrators/catalog.py) · [Project conventions (Russian)](../../CALIBRATOR_CONVENTIONS.md)
