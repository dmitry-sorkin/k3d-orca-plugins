"""Assemble WebView documents and reusable calculator components from wheel assets."""

from dataclasses import dataclass
from html import escape
from pathlib import Path

SHARED_VIEW_DIRECTORY = Path(__file__).with_name("calibration_view")
"""Location of the common calculator form and its reusable header."""


def render_page(assets: Path, *, templates: str = "", scripts: str = "") -> str:
    """Assemble a full page, inserting optional templates and scripts from the wheel.

    Use the optional slots to include authored calculator assets in the catalog.
    Template nodes remain inert until the active route mounts their content.
    """
    document = (assets / "page.html").read_text(encoding="utf-8")
    style = (assets / "page.css").read_text(encoding="utf-8")
    script = (assets / "page.js").read_text(encoding="utf-8")
    replacements = {
        "<!-- page.css -->": f"<style>\n{style}</style>",
        "<!-- page.js -->": f"<script>\n{scripts}{script}</script>",
    }
    if templates:
        replacements["<!-- calculator templates -->"] = templates
    for marker, content in replacements.items():
        if document.count(marker) != 1:
            raise ValueError(f"Expected one {marker} marker in {assets / 'page.html'}")
        document = document.replace(marker, content, 1)
    return document


@dataclass(frozen=True)
class CalculatorView:
    """Reusable calculator markup, scoped styles, and a browser mount function.

    The markup is a fragment with a single main element. The script defines
    mountPage(root, bridge), which receives a shadow root and a bridge with
    postMessage and onMessage methods. Its return value tears down resources
    such as timers or global listeners when the catalog closes a calculator.
    """

    directory: Path
    """Location of page.html, page.css and page.js inside the wheel."""

    wizard: bool = False

    def template(self, key: str) -> str:
        """Return an inert template for the selected calculator's markup and CSS."""
        markup = (self.directory / "page.html").read_text(encoding="utf-8")
        style = (self.directory / "page.css").read_text(encoding="utf-8")
        heading_marker = "<!-- calibration heading -->"
        if heading_marker in markup:
            heading = (SHARED_VIEW_DIRECTORY / "heading.html").read_text(encoding="utf-8")
            markup = markup.replace(heading_marker, heading.strip(), 1)
            style = (
                (SHARED_VIEW_DIRECTORY / "heading.css").read_text(encoding="utf-8") + "\n" + style
            )
        return f'<template id="calculator-{escape(key, quote=True)}"><style>\n{style}</style>{markup}</template>'

    def script(self) -> str:
        """Read the calculator's authored mount function from the wheel."""
        script = (self.directory / "page.js").read_text(encoding="utf-8")
        if self.wizard:
            steps = (SHARED_VIEW_DIRECTORY / "steps.js").read_text(encoding="utf-8")
            return f"{steps}\n{script}"
        return script

    def document(self) -> str:
        """Render a full Orca tab which mounts the same component as the catalog."""
        return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <style>html {{ font-size: 14px; }} body {{ margin: 0; }} #calculator {{ min-height: 100vh; }}</style>
</head>
<body>
{self.template("tab")}
<div id="calculator"></div>
<script>
{self.script()}
const calculator = document.getElementById("calculator").attachShadow({{mode: "open"}});
calculator.append(document.getElementById("calculator-tab").content.cloneNode(true));
mountPage(calculator, window.orca);
</script>
</body>
</html>
"""


CALIBRATION_VIEW = CalculatorView(SHARED_VIEW_DIRECTORY)
"""Shared profile card, editable fields, and result layout for both K3D generators."""
