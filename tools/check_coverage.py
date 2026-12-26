"""Combine branch arcs from every temporary wheel and include never-imported modules."""

import json
from pathlib import Path

import coverage
import pytest
from check_types import ROOT, module_names


def source_paths() -> dict[str, str]:
    paths = {}
    for path, module in module_names().items():
        suffix = "/__init__.py" if path.endswith("/__init__.py") else ".py"
        paths[module.replace(".", "/") + suffix] = str(ROOT / path)
    return paths


def combined_coverage(data: coverage.CoverageData) -> coverage.Coverage:
    sources = source_paths()
    arcs: dict[str, set[tuple[int, int]]] = {name: set() for name in sources.values()}
    for filename in data.measured_files():
        path = Path(filename).as_posix()
        key = "k3d_kalibrators/" + path.rsplit("/k3d_kalibrators/", 1)[-1]
        arcs[sources[key]].update(data.arcs(filename) or ())
    result = coverage.Coverage(branch=True, data_file=None, config_file=False)
    result.get_data().add_arcs({name: list(pairs) for name, pairs in arcs.items()})
    return result


def check() -> int:
    trace = coverage.Coverage(
        branch=True, config_file=False, data_file=None, include=["*/k3d_kalibrators/*"]
    )
    with trace.collect():
        status = pytest.main(["-q", "--tb=short"])
    if status:
        return status
    result = combined_coverage(trace.get_data())
    output = ROOT / "build/coverage.json"
    output.parent.mkdir(exist_ok=True)
    result.json_report(morfs=list(source_paths().values()), outfile=str(output))
    totals = json.loads(output.read_text(encoding="utf-8"))["totals"]
    lines = 100 * totals["covered_lines"] / totals["num_statements"]
    branches = 100 * totals["covered_branches"] / totals["num_branches"]
    print(f"Wheel coverage: {lines:.2f}% lines, {branches:.2f}% branches ({output})")
    return int(lines < 90 or branches < 80)


if __name__ == "__main__":
    raise SystemExit(check())
