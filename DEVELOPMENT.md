# Developing K3D Kalibrators

See [Architecture](docs/ARCHITECTURE.md) for the package layout, controller lifecycle, export paths and how to add a calibrator.

## Set up the checkout

Use uv (CI pins 0.13.8) and Node.js 24 with npm. Development and tests require Python 3.11 or newer. The installed plugin must also run on Python 3.10. Run the following in the repository root.

~~~sh
uv sync --locked --python 3.11
npm ci --ignore-scripts
~~~

The uv environment includes pdoc and the wheel builder.

### Git hooks

To install both hook stages, run the following command. Git worktrees share hooks by default.

~~~sh
uv run --frozen prek install
~~~

You can also run both stages manually without installing hooks.

~~~sh
uv run --frozen prek run --all-files
uv run --frozen prek run --all-files --stage pre-push
~~~

- **Pre-commit** checks staged files for whitespace, structured data and spelling. It also checks imports, annotations, local links and translations. Frontend changes trigger ESLint, Stylelint and Prettier.
- **Pre-push** checks the installed Python import graph, complexity, pytest coverage and the jsdom catalog.

## Run individual checks

| Task | Command |
| --- | --- |
| Add missing multiline commas | `uv run --frozen ruff check --select COM812 --fix` |
| Format Python | `uv run --frozen ruff format` |
| Lint Python | `uv run --frozen ruff check --extend-select COM812` |
| Check wheel architecture | `uv run --frozen python tools/check_imports.py` |
| Check types | `uv run --frozen python tools/check_types.py` |
| Check imports, translations and local links | `uv run --frozen python tools/check_project.py` |
| Run all Python tests | `uv run --frozen pytest -q` |
| Test one component | `uv run --frozen pytest plugins/k3d-kalibrators/tests/test_pressure_advance.py` |
| Measure wheel coverage | `uv run --frozen python tools/check_coverage.py` |
| Check WebView assets | `npm run lint` |
| Exercise the packaged catalog | `npm run test:packaged` |
| Build API documentation | `uv run --frozen python tools/build_docs.py` |

## How the checks work

### Formatting and complexity

Keep multi-item configuration arrays one item per line. In Python, a trailing comma tells Ruff to keep a call, import or collection expanded even when it fits on one line. Short coordinates can stay compact. Run the comma fix before formatting. The commit hook adds COM812 to the lint command so the formatter can run with its own compatible settings.

Ruff limits cyclomatic complexity to 10. Complexipy caps cognitive complexity at 20 in the plugin and tools. Each Ruff exception must name a rule and give a reason on the same line, for example `# noqa: ARG002 - preserve the host callback signature`.

### Tests and coverage

Run `uv run --frozen pytest -q` from the root to include both plugin suites and [the repository tests](tests). The [root conftest](conftest.py) builds and unpacks one wheel before collection. Import plugin modules by their installed names. Use the function-scoped `host` fixture for fresh Orca sessions and storage. Parametrize shared inputs in fixtures and independent cases with `pytest.mark.parametrize`.

The coverage runner maps installed modules back to the checkout, counts unimported modules and writes `build/coverage.json`. The minimums are 90% of statements and 80% of branches.

### Types and imports

Run the [Pyrefly wrapper](tools/check_types.py) from the root. The runner reads the wheel component map so relative imports resolve under `k3d_kalibrators`. Both checks use the strict preset.

- **Plugin** — Python 3.10 for Linux, macOS and Windows.
- **Tests and development tools** — Python 3.11. Keep the [wheel smoke test](tools/smoke_plugin.py) compatible with Python 3.10.

The Orca declarations in `typings/` are development-only. Native callbacks and JSON may require `Any`. Use concrete types once the inputs are validated and dataclasses for results with distinct fields.

Import Linter checks the assembled wheel, including indirect and type-only imports. Register new top-level modules in the exhaustive layers in [pyproject.toml](pyproject.toml). The [architecture guide](docs/ARCHITECTURE.md) shows the allowed import directions. Cycles between siblings and access to another package’s private modules fail the push checks.

Keep domain calculations and G-code independent of the host and UI. Write short functions and document units, external contracts and non-obvious decisions.

## Check the WebView

Install Chromium once per environment.

~~~sh
npx --no-install playwright install chromium --only-shell
~~~

After plugin changes, regenerate the packaged fixtures and run jsdom before Chromium.

~~~sh
npm run test:packaged
npm run test:browser
~~~

The fixtures are the assembled wheel's page and real controller responses to a simulated two-tool profile. Browser tests use an in-memory bridge and no running slicer.

English and Russian catalogs must have the same keys and placeholders. Stylelint checks duplicate selectors. Descending specificity is disabled because its comparisons span unrelated form sections and element states.

### Manual checks in Orca

Before shipping, check both themes inside Orca. Change the material and tool, edit a manual value, switch tabs and return. Exercise empty and occupied projects and confirm that Preview receives the generated file.

## Build and verify

Both builds use Hatchling. Build from the checkout so the hook can include sibling components. Use a separate output directory per version. Verification requires exactly one wheel.

### Release wheel

~~~sh
uv run --frozen python tools/build_wheel.py plugins/k3d-kalibrators --out build/wheels/release
uv run --frozen python tools/verify_wheel.py build/wheels/release
uv run --no-project --python 3.10 --with build/wheels/release/*.whl python -I tools/smoke_plugin.py
~~~

If your shell does not expand `*.whl`, pass the exact wheel path to `--with`.

### Isolated build

~~~sh
uv build --wheel --python 3.11 --out-dir build/wheels/isolated plugins/k3d-kalibrators
uv run --frozen python tools/verify_wheel.py build/wheels/isolated
~~~

The root project is a development environment only. The build timestamp is independent of `project.version`.

## CI and releases

GitHub Actions runs on pull requests, pushes to main, version tags and manual dispatch. The Windows job tests installation under a temporary profile. Each system imports its wheel with Python 3.10 and a simulated Orca interface.

Only a tag push can create a draft release. The tag must match the plugin version after normalization, so `v1.5-beta` and `v1.5b0` identify the same prerelease. The draft uses the exact verified Windows artifact.

For a tooling update, refresh the corresponding lockfile with uv or npm, review the dependency changes and run both hook stages and the browser tests. CI also runs actionlint, zizmor, PSScriptAnalyzer and `npm audit`.
