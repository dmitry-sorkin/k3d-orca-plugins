from typing import TypeVar
from . import host as host, pages as pages, slicing as slicing

class base:
    def register_capabilities(self) -> None: ...

_T = TypeVar("_T", bound=base)
def plugin(cls: type[_T]) -> type[_T]: ...
def register_capability(capability: type[pages.PagesPluginCapabilityBase | slicing.SlicingPipelineCapabilityBase]) -> None: ...

class ExecutionResult:
    @staticmethod
    def success(message: str = ...) -> ExecutionResult: ...

class LifecycleEvent:
    ObjectAdded: LifecycleEvent
    SliceStarted: LifecycleEvent
    GCodeExportStarted: LifecycleEvent
    GCodeExportFinished: LifecycleEvent
    SlicingJobComplete: LifecycleEvent
    ProjectClosed: LifecycleEvent
    NewProject: LifecycleEvent
class LifecycleEvtCode:
    Ok: LifecycleEvtCode
