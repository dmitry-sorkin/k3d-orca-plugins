# Developing K3D Kalibrators

See [Architecture](docs/ARCHITECTURE.md) for the package layout, controller lifecycle, export paths and how to add a calibrator.

## Set up the checkout

Use uv (CI pins 0.13.8) and Node.js 24 with npm. Development and tests require Python 3.11 or newer. The installed plugin must also run on Python 3.10. Run the following in the repository root.

~~~sh
uv sync --locked --python 3.11
npm ci --ignore-scripts
~~~

The uv environment includes pdoc and the wheel builder. You can build and test the plugin without a separate checkout of the K3D website.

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

## Choose checks

Combine the rows that apply to your change. See [Testing behavior changes](docs/TESTING.md) for test design.

| Change | Checks |
| --- | --- |
| Documentation | Applicable pre-commit hooks, including spelling and local links |
| Python | Ruff lint and format, Pyrefly, Import Linter and affected pytest cases |
| Shared behavior or fixtures | Full pytest suite with wheel coverage |
| Calibration logic | Compare results using the [K3D references](AGENTS.md#k3d-reference-methodology) and [calibration test guidance](docs/TESTING.md#calibration-expectations) |
| G-code | Physical limits and output comparisons on identical inputs before and after a refactor |
| WebView | Frontend lint, packaged jsdom tests and Chromium in both themes |
| Packaging | Build, verify and smoke-test the wheel |
| Public Python API | Rebuild pdoc and inspect affected pages under `build/api/` |
| Tooling or dependencies | Review lockfile changes, run both hook stages and browser tests |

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
| Exercise the simulated Orca host | `uv run --frozen pytest -m orca` |
| Check G-code rendering, motion limits, preview and export | `uv run --frozen pytest -m gcode` |
| Check G-code with the simulated host | `uv run --frozen pytest -m "gcode and orca"` |
| Test one component | `uv run --frozen pytest plugins/k3d-kalibrators/tests/test_pressure_advance.py` |
| Measure wheel coverage | `uv run --frozen python tools/check_coverage.py` |
| Check WebView assets | `npm run lint` |
| Exercise the packaged catalog | [WebView checks](#check-the-webview) |
| Build API documentation | `uv run --frozen python tools/build_docs.py` |

## How the checks work

### Formatting and complexity

Keep multi-item configuration arrays one item per line. In Python, a trailing comma tells Ruff to keep a call, import or collection expanded even when it fits on one line. Short coordinates can stay compact. Run the comma fix before formatting. The commit hook adds COM812 to the lint command so the formatter can run with its own compatible settings.

Ruff limits cyclomatic complexity to 10. Complexipy caps cognitive complexity at 20 in the plugin and tools. Each Ruff exception must name a rule and give a reason on the same line, for example `# noqa: ARG002 - preserve the host callback signature`.

### Tests and coverage

Pytest discovers tests in both plugin directories and [the root suite](tests). The [root conftest](conftest.py) builds and unpacks one wheel before collection.

[Name each input you assert](docs/TESTING.md#reuse-test-values) once, including values supplied to mocks.

~~~python
# Wrong
flow.send("load_analysis_csv", title="Load CSV")
native.assert_called_once_with("Load CSV")

# Right
title = "Load CSV"
flow.send("load_analysis_csv", title=title)
native.assert_called_once_with(title)
~~~

The [coverage script](tools/check_coverage.py) runs the full suite, maps installed modules to the checkout, counts unimported modules and writes `build/coverage.json`. The minimums are 90% of statements and 80% of branches.

### Types and imports

Run the [Pyrefly wrapper](tools/check_types.py) from the root. The runner reads the wheel component map so relative imports resolve under `k3d_kalibrators`. Both checks use the strict preset.

- **Plugin** — Python 3.10 for Linux, macOS and Windows.
- **Tests and development tools** — Python 3.11. Keep the [wheel smoke test](tools/smoke_plugin.py) compatible with Python 3.10.

The Orca declarations in `typings/` are development-only. Reserve `Any` for native callbacks and JSON. Prefer dataclasses for results with distinct fields.

Import Linter applies the [layer rules](docs/ARCHITECTURE.md#package-and-import-boundaries) to the assembled wheel, including indirect and type-only imports. The push checks reject sibling cycles and imports of another package’s private modules.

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

The fixtures include the packaged catalog, standalone pages and real controller responses for a simulated two-tool printer. The WebView tests run offline with an in-memory Orca bridge. jsdom exercises the controls and release notices. Chromium checks the wizard layout in both themes.

English and Russian catalogs must have the same keys and placeholders. Stylelint checks duplicate selectors. Descending specificity is disabled because its comparisons span unrelated form sections and element states.

### Manual checks in Orca

Before shipping, check both themes inside Orca. Change the material and tool, edit a manual value, switch tabs and return. Exercise empty and occupied projects and confirm that Preview receives the generated file.

When changing native integrations, test the affected path in Orca on the target system. Check model import on macOS, file dialogs and preview on Windows, or executable discovery on Linux. For Windows installer changes, also verify installation and cache handling on Windows.

## Build and verify

Both builds use Hatchling. Build from the checkout so the hook can include sibling components. Use a separate output directory per version. Verification requires exactly one wheel.

### Local installation

On Windows, run `.\tools\build_and_install_orca.ps1` to build and install the plugin. If Orca is running, the active draft stays open until the user chooses **Delete cache and reload**. Use the release wheel build for tests, releases or a build without installation.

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

The root project supplies the build tools. CI skips the development dependencies for packaging and publishing. The installed plugin has no third-party runtime dependencies. The build timestamp is independent of `project.version`.

## CI and releases

Pull requests, pushes to main, version tags and manual runs use two parallel Ubuntu jobs. New commits cancel older runs for the same pull request.

- **Python, WebView and documentation** runs both hook stages, Chromium, pdoc and `npm audit`. The hooks include pytest with coverage, simulated Orca behavior and type checks for Linux, macOS and Windows.
- **Wheel, installer and workflow checks** verifies the portable `py3-none-any` wheel, loads it on Python 3.10 with a simulated host and checks the isolated build. It also tests the PowerShell installer in a temporary profile and runs PSScriptAnalyzer, actionlint and zizmor.

The [workflow](.github/workflows/release-plugin.yml) checks the filename, the pure Python flag and the compatibility tag inside the wheel. After both jobs pass, the [release script](tools/publish_release.py) verifies the downloaded artifact again. All platforms use that same wheel.

| Event | Result |
| --- | --- |
| Pull request, fork or manual run | Checks and downloadable CI artifact only |
| Documentation-only push to `main` | Checks and CI artifact only |
| Other push to `main` | A Nightly prerelease for the pushed commit |
| Push of a matching `v*` tag | A draft with the tested wheel and generated notes for manual publication |

### Recommended releases

1. Check the target commit and [plugin version](plugins/k3d-kalibrators/pyproject.toml), then push the matching version tag. For example, use `v1.7-beta` for `1.7b0` so older installations recognize the update. The tag and wheel must match after Python version normalization.
2. Open the draft in [GitHub Releases](https://github.com/dmitry-sorkin/k3d-orca-plugins/releases). Edit the description to highlight user-visible changes. Keep the download link and installation instructions, review the generated changes since the previous recommended version and check the attached `.whl`.
3. To make this the recommended download, leave **This is a pre-release** unchecked, select **Set as latest release** and click **Publish release**. Until then, the recommended download stays unchanged.

Rerunning the workflow preserves draft edits and published releases. If the expected wheel is missing or its upload is incomplete, the job stops for manual review. Check the draft against the tested workflow artifact before publishing.

### Nightly builds

Nightly builds publish automatically after checks pass. The [Nightly download page](https://github.com/dmitry-sorkin/k3d-orca-plugins/releases/tag/nightly) is a prerelease with a fixed tag. Its notes link to the newest successful build and up to 19 earlier wheels. The first successful Nightly creates this page. Its source archives belong to the index. Use the linked wheels for testing.

Each build has a separate tag such as `nightly-20261226-abcdef01abcd` using the UTC commit date and 12 characters of the Git SHA. A wheel version such as `1.7b0+nightly.142.gabcdef01abcd` adds the workflow run number and commit without changing tracked files. The run number orders builds even when jobs finish out of order. Existing catalog checks ignore the `nightly-` tags.

After updating the index, the workflow removes only expired bot-created Nightly releases with a matching marker, wheel and commit, along with their tags. It leaves recommended releases, drafts and unrelated tags alone. Rerunning the same workflow can repair the index or finish cleanup.

### Check the release process locally

The publication tests use a simulated GitHub client. To inspect an actual Nightly wheel locally, run the following in a POSIX shell with an empty output directory.

~~~sh
uv run --frozen pytest -q tests/test_packaging.py tests/test_releases.py
export GITHUB_RUN_NUMBER=142
export GITHUB_SHA="$(git rev-parse HEAD)"
uv run --frozen python tools/build_wheel.py plugins/k3d-kalibrators --nightly --out build/wheels/nightly
uv run --frozen python tools/verify_wheel.py build/wheels/nightly --nightly
uv run --no-project --python 3.10 --with build/wheels/nightly/*.whl python -I tools/smoke_plugin.py
~~~

### Tooling updates

For a tooling update, refresh the corresponding lockfile with uv or npm.
