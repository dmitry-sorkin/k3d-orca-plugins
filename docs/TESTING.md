# Testing behavior changes

Exercise a supported interface and check what the user or another component can observe. Derive expected results from the requirement, a worked example or a physical invariant. Never compute the expected value with the code under test.

- **[Export](../plugins/max-flowrate/tests/test_pipeline.py)** — start with distinct profile commands and model moves. Check that the calibration replaces only model motion and preserves the profile start and end commands exactly.
- **[Occupied plate](../plugins/k3d-kalibrators/tests/test_wizard.py)** — request preparation with a model present. Check that the wizard reports the blocked plate and writes no job.

Prefer real internal components. Mock external boundaries such as Orca or native dialogs when needed. Assert exact values where the contract requires them. Avoid assertions about private helpers, internal call order, literal HTML or JavaScript source, and incidental snapshots.

## Pytest

- Import `k3d_kalibrators.*` from the assembled wheel. Use the [function-scoped `host` fixture](../conftest.py) for fresh Orca sessions and `tmp_path` for files.
- Use `pytest.mark.parametrize` when inputs and expectations vary. Parametrize fixtures for [shared setup or implementations](../plugins/k3d-kalibrators/tests/test_towers.py). Use readable IDs and combine only meaningful cases.
- Each test should pass alone and in any order. Keep a sequence together when it tests a state transition. Consider [Hypothesis](../tests/test_invariants.py) for numeric invariants.

Use [coverage](../DEVELOPMENT.md#tests-and-coverage) to find missed behavior. Avoid brittle assertions added solely to raise a percentage.
