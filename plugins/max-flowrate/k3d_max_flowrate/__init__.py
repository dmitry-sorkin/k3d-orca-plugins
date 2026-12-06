"""Standalone Orca entry point for the Max Flowrate test.

Orca imports this package to discover the decorated plugin. The pure calculator
modules can also be imported in tooling without an embedded Orca runtime.
"""

try:
    import orca
except ModuleNotFoundError as error:
    if error.name != "orca":
        raise
else:
    from .standalone import K3DMaxFlowratePlugin
