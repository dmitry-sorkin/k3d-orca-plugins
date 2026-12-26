"""Generate pdoc HTML for the Orca plugin code using the actual wheel layouts."""

import argparse
from pathlib import Path

from plugin_fixture import installed_plugin

PROJECT_ROOT = Path(__file__).resolve().parents[1]
"""Location of the project sources and default documentation output."""


def build_docs(output: Path) -> None:
    """Render the collection entry point and all implementation modules.

    pdoc imports packages to resolve annotations and cross-references. Provide
    only the Orca types and decorator needed to import the page classes. Use
    wheel contents so component paths match the actual installation, and
    document the shared implementation once under the collection.
    """
    import pdoc
    from pdoc import render

    with installed_plugin():
        render.configure(docformat="markdown", show_source=False)
        pdoc.pdoc("k3d_kalibrators", output_directory=output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=PROJECT_ROOT / "build" / "api")
    build_docs(parser.parse_args().out)
