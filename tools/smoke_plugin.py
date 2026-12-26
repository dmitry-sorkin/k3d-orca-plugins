"""Run with only the installed wheel and the embedded host interface on Python 3.10."""

import sys
from importlib import import_module
from importlib.metadata import version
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
        host=SimpleNamespace(),
    )
    with patch.dict(sys.modules, {"orca": host}):
        plugin = import_module("k3d_kalibrators")
        stamp = import_module("k3d_kalibrators.common.build_info")
        if version("k3d-kalibrators") != stamp.VERSION:
            raise ValueError("Installed plugin and wheel versions differ")
        plugin.K3DKalibratorsPlugin().register_capabilities()
        registered = [call.args[0] for call in register.call_args_list]
        (page,) = [cls for cls in registered if issubclass(cls, pages)]
        (pipeline,) = [cls for cls in registered if issubclass(cls, slicing)]
        if len(registered) != 2 or pipeline.__name__ != "MaxFlowratePipeline":
            raise ValueError("Unexpected plugin registrations")
        instance = page()
        if instance.get_name() != "K3D Kalibrators" or not instance.get_ui().strip():
            raise ValueError("Missing or renamed catalog")
        instance.post_message = Mock()
        instance.on_message({"type": "ready", "locale": "en-US"})
        choices = instance.post_message.call_args.args[0]
        expected = {"pressure-advance", "max-flowrate", "retraction", "accuracy"}
        if {item["key"] for item in choices["items"]} != expected:
            raise ValueError("Unexpected calibrator choices")
        instance.on_unload()


if __name__ == "__main__":
    check()
