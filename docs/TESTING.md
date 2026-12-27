# Testing behavior changes

Exercise a supported interface and check what the user or another component can observe. Derive expectations from requirements or worked examples. Never compute expected values with the code under test.

- **[Export](../plugins/max-flowrate/tests/test_pipeline.py)** — start with distinct profile commands and model moves. Check that the calibration replaces only model motion and preserves the profile start and end commands exactly.
- **[Occupied plate](../plugins/k3d-kalibrators/tests/test_wizard.py)** — request preparation with a model present. Check that the wizard reports the blocked plate and writes no job.

Prefer real internal components. Mock external boundaries such as Orca or native dialogs when needed. Assert exact values where the contract requires them. Avoid assertions about private helpers, internal call order, literal HTML or JavaScript source, and incidental snapshots.

## Calibration expectations

Use independently verified [K3D outputs](../AGENTS.md#k3d-reference-methodology), published formulas or physical invariants. Preserve useful examples as regression tests with reproducible inputs and identify the source where relevant. For [intentional deviations](ORCA_DIFFERENCES.md), test the documented behavior and the failure it prevents.

Keep tests self-contained. They must run without downloading references, running upstream generators or opening spreadsheets.

## Reuse test values

**Required in every test.** When a value is set, sent, passed or written and later checked, name it once and reuse it in both places. This applies to fixtures, helpers, parameter tables, mocks and values inside strings or files. Use the narrowest shared scope. Capture mutable inputs before the action so a mutation cannot change the expectation.

~~~python
# Wrong
reply = wizard.send("check_plate", check_token=23)
assert reply["check_token"] == 23

# Right
token = 23
reply = wizard.send("check_plate", check_token=token)
assert reply["check_token"] == token
~~~

~~~js
// Wrong
select.value = "1";
select.dispatchEvent(new window.Event("change"));
assert.equal(sent.at(-1).payload.filament, 1);

// Right
const selectedFilament = 1;
select.value = String(selectedFilament);
select.dispatchEvent(new window.Event("change"));
assert.equal(sent.at(-1).payload.filament, selectedFilament);
~~~

Reuse the input even when its representation changes. For a computed result, keep an independent expectation. For example, a test may supply a speed of `20` mm/s and expect `F1200.000`. Keep unrelated quantities separate even when their values happen to match.

## Pytest

- Import `k3d_kalibrators.*` from the assembled wheel. Use the [function-scoped `host` fixture](../conftest.py) for fresh Orca sessions and `tmp_path` for files.
- Mark tests that use `host` directly or indirectly with `orca`. Use `gcode` for G-code rendering, motion limits, preview or export. [Combine markers](../DEVELOPMENT.md#run-individual-checks) as needed. Use [`pytestmark`](../plugins/k3d-kalibrators/tests/test_preview.py) for a whole module and decorators for individual tests.
- Use `pytest.mark.parametrize` when inputs and expectations vary. Parametrize fixtures for [shared setup or implementations](../plugins/k3d-kalibrators/tests/test_towers.py). Use readable IDs and combine only meaningful cases.
- Each test should pass alone and in any order. Keep a sequence together when it tests a state transition. Consider [Hypothesis](../tests/test_invariants.py) for numeric invariants.

Use [coverage](../DEVELOPMENT.md#tests-and-coverage) to find missed behavior. Avoid brittle assertions added solely to raise a percentage.
