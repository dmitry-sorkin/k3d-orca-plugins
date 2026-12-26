"""Run with only the installed wheel and the embedded host interface on Python 3.10."""

import sys
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import Mock, patch


def identity(cls: type) -> type:
    return cls


def check() -> None:
    pages = type("Pages", (), {})
    slicing = type("Slicing", (), {})
    register = Mock()
    host = SimpleNamespace(
        base=type("PluginBase", (), {}),
        plugin=identity,
        pages=SimpleNamespace(PagesPluginCapabilityBase=pages),
        slicing=SimpleNamespace(SlicingPipelineCapabilityBase=slicing),
        register_capability=register,
    )
    with patch.dict(sys.modules, {"orca": host}):
        plugin = import_module("k3d_kalibrators")
        plugin.K3DKalibratorsPlugin().register_capabilities()
        registered = [call.args[0] for call in register.call_args_list]
        (page,) = [cls for cls in registered if issubclass(cls, pages)]
        (pipeline,) = [cls for cls in registered if issubclass(cls, slicing)]
        if len(registered) != 2 or pipeline.__name__ != "MaxFlowratePipeline":
            raise ValueError("Unexpected plugin registrations")
        instance = page()
        document = instance.get_ui()
        if (
            instance.get_name() != "K3D Kalibrators"
            or document.count('<template id="calculator-') != 4
        ):
            raise ValueError("Missing or renamed catalog")
        instance.on_unload()


if __name__ == "__main__":
    check()
