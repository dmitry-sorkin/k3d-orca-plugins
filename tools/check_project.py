"""Validate the installed import graph, source policy, translations and local links."""

import ast
import json
import re
import tokenize
from collections.abc import Iterator
from importlib.util import resolve_name
from pathlib import Path
from urllib.parse import unquote, urlsplit

from check_types import ROOT, module_names


def dependencies(tree: ast.Module, package: str) -> Iterator[str]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            parent = resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                yield f"{parent}.{alias.name}"


def check_layer(source: str, dependency: str, components: set[str]) -> None:
    parts = source.split(".")
    target = dependency.split(".")
    if len(parts) < 2 or parts[1] not in components:
        return
    if target[0] == "k3d_kalibrators" and (
        len(target) == 1 or target[1] not in {parts[1], "common"}
    ):
        raise ValueError(f"{source} imports another component: {dependency}")
    if len(parts) < 3 or parts[2] not in {"domain", "gcode", "calculation"}:
        return
    forbidden = {
        "ui",
        "integration",
        "profiles",
        "calibrator",
        "wizard",
        "orca_workspace",
        "preview",
        "pipeline",
    }
    if parts[2] != "gcode":
        forbidden.add("gcode")
    if target[0] == "orca" or (
        target[0] == "k3d_kalibrators" and len(target) > 2 and target[2] in forbidden
    ):
        raise ValueError(f"{source} imports a host or UI dependency: {dependency}")


def check_annotations(path: Path, tree: ast.Module) -> None:
    for node in ast.walk(tree):
        annotation = None
        if isinstance(node, (ast.arg, ast.AnnAssign)):
            annotation = node.annotation
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            annotation = node.returns
        if annotation and re.search(r"\bobject\b", ast.unparse(annotation)):
            raise ValueError(
                f"{path}:{annotation.lineno}: use a specific type or Any at a dynamic boundary"
            )
    with path.open("rb") as stream:
        for token in tokenize.tokenize(stream.readline):
            if token.type != tokenize.COMMENT:
                continue
            if re.match(
                r"#\s*(?:(?:ruff|flake8):\s*)?noqa\b|#\s*(type|pyrefly):\s*ignore",
                token.string,
                re.IGNORECASE,
            ) and not re.fullmatch(r"# noqa: [A-Z]+\d+(?:, [A-Z]+\d+)* - \S.+", token.string):
                raise ValueError(f"{path}:{token.start[0]}: suppression requires a rule and reason")


def check_python() -> None:
    modules = module_names()
    components = {name.split(".")[1] for name in modules.values() if name.count(".") == 1} - {
        "ui",
        "catalog",
    }
    for path in [
        *ROOT.glob("plugins/**/*.py"),
        *ROOT.glob("tools/*.py"),
        *ROOT.glob("tests/*.py"),
        *ROOT.glob("typings/**/*.pyi"),
    ]:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        check_annotations(path, tree)
        module = modules.get(path.relative_to(ROOT).as_posix())
        if not module:
            if (
                "plugins" in path.relative_to(ROOT).parts
                and "tests" not in path.relative_to(ROOT).parts
                and path.name != "hatch_build.py"
            ):
                raise ValueError(f"Unpackaged component: {path}")
            continue
        package = module if path.name == "__init__.py" else module.rpartition(".")[0]
        for dependency in dependencies(tree, package):
            check_layer(module, dependency, components)


def unique_pairs(items: list[tuple[str, str]]) -> dict[str, str]:
    result = dict(items)
    if len(items) != len(result):
        raise ValueError("Duplicate translation key")
    return result


def translations(path: Path) -> dict[str, set[str]]:
    catalog = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_pairs)
    result = {}
    for key, text in catalog.items():
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"{path}: empty or invalid translation for {key}")
        result[key] = set(re.findall(r"\{([a-zA-Z_]\w*)\}", text))
    return result


def check_assets() -> None:
    for directory in ROOT.glob("plugins/**/ui/i18n"):
        en = translations(directory / "en.json")
        ru = translations(directory / "ru.json")
        mismatch = sorted(key for key in en.keys() | ru.keys() if en.get(key) != ru.get(key))
        if mismatch:
            raise ValueError(f"{directory}: locale keys or placeholders differ for {mismatch}")
    for path in [*ROOT.glob("*.md"), *ROOT.glob("docs/**/*.md"), *ROOT.glob("plugins/**/*.md")]:
        for link in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
            url = urlsplit(link)
            if url.scheme or url.netloc or not url.path or url.path == "../../releases":
                continue
            if not (path.parent / unquote(url.path)).exists():
                raise ValueError(f"{path}: broken local link to {link}")


if __name__ == "__main__":
    check_python()
    check_assets()
