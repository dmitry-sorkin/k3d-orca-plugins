# Developing K3D Kalibrators

See [Architecture](docs/ARCHITECTURE.md) for the package layout, controller lifecycle, export paths and how to add a calibrator.

## Set up the checkout

Use uv (CI pins 0.13.8) and Node.js 24 with npm. Development and tests require Python 3.11 or newer. The installed plugin must also run on Python 3.10. Run the following in the repository root.

~~~sh
uv sync --locked --python 3.11
npm ci --ignore-scripts
uv run --frozen prek install
~~~

The uv environment includes pdoc and the wheel builder. The last command installs both Git hook stages. Git worktrees share their hooks by default. To run the checks without installing hooks, use the commands below.

~~~sh
uv run --frozen prek run --all-files
uv run --frozen prek run --all-files --stage pre-push
~~~

The commit stage checks staged files, whitespace, structured data, spelling, imports, annotations, local links and translations. Changes to frontend sources also run ESLint, Stylelint and Prettier. The push stage checks the installed Python import graph, complexity, pytest coverage and the jsdom catalog.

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

Keep multi-item configuration arrays one item per line. In Python, a trailing comma tells Ruff to keep a call, import or collection expanded even when it fits on one line. Short coordinates can stay compact. Run the comma fix before formatting. The commit hook adds COM812 to the lint command so the formatter can run with its own compatible settings.

Run `uv run --frozen pytest -q` from the root to include both plugin suites and [the repository tests](tests). The [root conftest](conftest.py) builds and unpacks one wheel before collection. Import plugin modules by their installed names. Use the function-scoped `host` fixture for fresh Orca sessions and storage. Parametrize shared inputs in fixtures and independent cases with `pytest.mark.parametrize`. The coverage runner maps installed modules back to the checkout, counts unimported modules and writes `build/coverage.json`. The minimums are 90% of statements and 80% of branches. Complexipy caps cognitive complexity at 20 in the plugin and tools. Ruff limits cyclomatic complexity to 10.

The Pyrefly runner reads the wheel component map and checks all production modules against Python 3.10 for Linux, macOS and Windows. Run it from the root so relative component imports resolve under `k3d_kalibrators`. The Orca declarations in `typings/` are development-only. Native callbacks and JSON may require `Any`. Use concrete types once the inputs are validated and dataclasses for results with distinct fields. A Ruff exception must name a rule and give a reason on the same line, for example `# noqa: ARG002 - preserve the host callback signature`. Tests and development tools use the same strict Pyrefly preset on Python 3.11. Keep the [wheel smoke test](tools/smoke_plugin.py) compatible with Python 3.10.

Import Linter checks the assembled wheel, including indirect and type-only imports. The router and catalog compose independent calibrators. Each calibrator may depend on `common`. Register new top-level modules in the exhaustive layers in [pyproject.toml](pyproject.toml). Cycles between siblings and access to another package’s private modules fail the push checks. Domain calculations and G-code must run without the host or UI. English and Russian catalogs must have the same keys and placeholders. Write short functions and document units, external contracts and non-obvious decisions.

## Check the WebView

Install Chromium once, then regenerate the fixtures whenever the plugin changes.

~~~sh
npx --no-install playwright install chromium --only-shell
npm run test:packaged
npm run test:browser
~~~

The fixtures are the assembled wheel's page and real controller responses to a simulated two-tool profile. Browser tests use an in-memory bridge and no running slicer. Stylelint checks duplicate selectors. Descending specificity is disabled because its comparisons span unrelated form sections and element states. Before shipping, check both themes inside Orca, change the material and tool, edit a manual value, switch tabs and return. Exercise empty and occupied projects and confirm that Preview receives the generated file.

## Build and verify

~~~sh
uv run --frozen python tools/build_wheel.py plugins/k3d-kalibrators --out build/wheels/release
uv run --frozen python tools/verify_wheel.py build/wheels/release
uv run --no-project --python 3.10 --with build/wheels/release/*.whl python -I tools/smoke_plugin.py
uv build --wheel --python 3.11 --out-dir build/wheels/isolated plugins/k3d-kalibrators
uv run --frozen python tools/verify_wheel.py build/wheels/isolated
~~~

Use a separate output directory per version. Verification requires exactly one wheel. Both builds use Hatchling. Build from the checkout so the hook can include sibling components. In shells that do not expand `*.whl`, pass the exact wheel path to `--with`. The build timestamp is independent of `project.version`. The root project is a development environment only.

GitHub Actions runs on pull requests, pushes to main, version tags and manual dispatch. The Windows job tests installation under a temporary profile. Each system imports its wheel with Python 3.10 and a simulated Orca interface. Only a tag push can create a draft release. The tag must match the plugin version after normalization, so `v1.5-beta` and `v1.5b0` identify the same prerelease. The draft uses the exact verified Windows artifact.

For a tooling update, refresh the corresponding lockfile with uv or npm, review the dependency changes and run both hook stages and the browser tests. CI also runs actionlint, zizmor, PSScriptAnalyzer and `npm audit`.
