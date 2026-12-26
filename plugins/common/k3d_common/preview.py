"""Deliver local files to OrcaSlicer using platform-specific handlers."""

import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ctypes import CDLL, CFUNCTYPE, c_char_p, c_void_p
elif sys.platform == "darwin":
    # A first import in the Pages callback can prompt for file access when
    # Python caches ctypes. Load it with the other plugin dependencies.
    try:
        from ctypes import CDLL, CFUNCTYPE, c_char_p, c_void_p
    except (ImportError, OSError):
        CDLL = None


def orca_argument_list(*arguments: str) -> str:
    """Encode values as the quoted, C-escaped argument list expected by Orca's instance handler."""
    return ";".join(
        '"'
        + argument.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        + '"'
        for argument in arguments
    )


def deliver_copydata(
    send_message: Callable[..., int],
    target_hwnd: int,
    copy_data_address: int,
) -> None:
    """Send WM_COPYDATA and check whether Windows delivered it.

    The recipient may return zero after queuing an import. A failed
    SendMessageTimeoutW call is a transport failure and raises RuntimeError.
    """
    wm_copydata = 0x004A
    error_on_exit = 0x0020  # SMTO_ERRORONEXIT
    # The Orca handler can queue an import and return zero to Windows.
    # SendMessageTimeoutW reports delivery separately from that handler result.
    if not send_message(target_hwnd, wm_copydata, 0, copy_data_address, error_on_exit, 2000, None):
        raise RuntimeError("Windows could not deliver the file-open request to OrcaSlicer.")


def open_in_current_preview(path: str | Path) -> None:
    """Open a local G-code file through Orca's file-open event."""
    open_in_current_orca(path)


def queue_macos_3mf(path: Path) -> None:
    """Queue a generated model in this editor. Confirm it via ObjectAdded.

    Orca 2.5.3's GUI_App::MacOpenFiles can launch another process for 3MF.
    InstanceCheckMac.mm instead forwards a notification to the same parser
    as WM_COPYDATA. Invoke its receiver locally, never through the distributed
    notification center, whose name is shared by different data directories.
    """
    import orca

    info = orca.host.app_info()  # Also requires the GUI thread.
    if info.get("mode") != "editor" or info.get("version") != "2.5.3":
        raise RuntimeError("The local import handler requires OrcaSlicer 2.5.3 in editor mode.")
    if not path.is_absolute() or path.suffix.lower() != ".3mf" or not path.is_file():
        raise RuntimeError("Expected a local 3MF file.")
    _send_macos_message(orca_argument_list("OrcaSlicer", str(path)))


def _send_macos_message(arguments: str) -> None:
    """Call the private Objective-C receiver only when its signature matches."""
    if sys.platform != "darwin" or CDLL is None:
        raise RuntimeError("The macOS import bridge is unavailable.")

    objc = CDLL("/usr/lib/libobjc.A.dylib")
    pointer = c_void_p
    get_class = CFUNCTYPE(pointer, c_char_p)(("objc_lookUpClass", objc))
    selector = CFUNCTYPE(pointer, c_char_p)(("sel_registerName", objc))
    get_method = CFUNCTYPE(pointer, pointer, pointer)(("class_getInstanceMethod", objc))
    encoding = CFUNCTYPE(c_char_p, pointer)(("method_getTypeEncoding", objc))
    handler = get_class(b"OtherInstanceMessageHandlerMac")
    update = selector(b"message_update:")
    method = handler and get_method(handler, update)
    if not method or encoding(method) != b"v24@0:8@16":  # void (id, SEL, id) on 64-bit macOS
        raise RuntimeError("OrcaSlicer's local import handler is unavailable.")

    # objc_msgSend needs a fixed prototype for each selector on Apple Silicon.
    def send(result: Any, *types: Any) -> Callable[..., Any]:
        return CFUNCTYPE(result, pointer, pointer, *types)(("objc_msgSend", objc))

    def string(value: bytes) -> int:
        return send(pointer, c_char_p)(
            get_class(b"NSString"),
            selector(b"stringWithUTF8String:"),
            value,
        )

    data = string(arguments.encode("utf-8"))
    if not data:
        raise RuntimeError("Could not encode the calibration file path.")
    user_info = send(pointer, pointer, pointer)(
        get_class(b"NSDictionary"),
        selector(b"dictionaryWithObject:forKey:"),
        data,
        string(b"data"),
    )
    note = send(pointer, pointer, pointer, pointer)(
        get_class(b"NSNotification"),
        selector(b"notificationWithName:object:userInfo:"),
        string(b"OtherOrcaSlicerInstanceMessage"),
        None,
        user_info,
    )
    if not user_info or not note:
        raise RuntimeError("Could not prepare the local import request.")
    receiver = send(pointer)(handler, selector(b"new"))
    if not receiver:
        raise RuntimeError("Could not create the local import handler.")
    try:
        send(None, pointer)(receiver, update, note)
    finally:
        send(None)(receiver, selector(b"release"))


def _linux_orca_executable() -> Path:
    """Return the executable that should open a file on Linux."""
    appimage = os.environ.get("APPIMAGE")
    candidate = Path(appimage) if appimage else Path("/proc/self/exe")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as error:
        raise RuntimeError("The running OrcaSlicer executable could not be identified.") from error
    if not resolved.is_file():
        raise RuntimeError("The running OrcaSlicer executable could not be identified.")
    return resolved


def open_in_separate_preview(path: Path, data: Path) -> subprocess.Popen[bytes]:
    """Run a second host process with the same data directory and editor profiles."""
    if sys.platform.startswith("linux"):
        executable = _linux_orca_executable()
    else:
        executable = Path(sys.executable)
        if not executable.is_absolute() or executable.stem.lower() not in (
            "orcaslicer",
            "orca-slicer",
        ):
            raise RuntimeError("The running OrcaSlicer executable could not be identified.")
    return subprocess.Popen(  # noqa: S603 - validated Orca executable and separate path arguments
        [
            str(executable),
            "--datadir",
            str(data),
            str(path),
        ],
    )


def _open_in_current_orca_linux(path: str | Path) -> None:
    """Start OrcaSlicer with the file; Linux has no in-process file-open API."""
    try:
        subprocess.Popen(  # noqa: S603 - validated Orca executable and separate path arguments
            [
                str(_linux_orca_executable()),
                str(path),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )
    except OSError as error:
        raise RuntimeError("Could not start OrcaSlicer to open the calibration file.") from error


def open_in_current_orca(path: str | Path) -> None:
    """Open a local file in OrcaSlicer.

    On Windows, queue the file-open event in the Orca window that owns this
    plugin. On Linux, start the running OrcaSlicer executable with the file
    because the host has no in-process file-open API. The caller retains the
    file and can display its path if delivery fails.
    """
    if sys.platform.startswith("linux"):
        _open_in_current_orca_linux(path)
        return
    if sys.platform != "win32":
        raise RuntimeError("The automatic preview bridge is available on Windows and Linux.")
    if sys.platform == "win32":
        # Run on Windows from an Orca UI callback. Require one visible, unowned
        # main window in the current process. Orca copies the request synchronously
        # and opens it later using the normal import behaviour for the file type.

        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        window_callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows.argtypes = [
            window_callback,
            wintypes.LPARAM,
        ]
        user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        ]
        user32.GetClassNameW.argtypes = [
            wintypes.HWND,
            wintypes.LPWSTR,
            ctypes.c_int,
        ]
        user32.GetWindowTextW.argtypes = [
            wintypes.HWND,
            wintypes.LPWSTR,
            ctypes.c_int,
        ]
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.GetWindow.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
        ]
        user32.GetWindow.restype = wintypes.HWND
        user32.SendMessageTimeoutW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t

        class CopyData(ctypes.Structure):
            _fields_ = [
                ("kind", ctypes.c_size_t),
                ("size_bytes", wintypes.DWORD),
                ("data", ctypes.c_void_p),
            ]

        candidates = []
        current_process_id = os.getpid()
        owner_window = 4  # GW_OWNER: omit Orca's owned dialogs and floating panels.

        @window_callback
        def collect_window(hwnd: int, _: int) -> bool:
            process_id = wintypes.DWORD()
            thread_id = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
            if process_id.value != current_process_id or not user32.IsWindowVisible(hwnd):
                return True
            class_name = ctypes.create_unicode_buffer(256)
            title = ctypes.create_unicode_buffer(512)
            user32.GetClassNameW(hwnd, class_name, len(class_name))
            user32.GetWindowTextW(hwnd, title, len(title))
            if (
                class_name.value == "wxWindowNR"
                and "orcaslicer" in title.value.lower()
                and not user32.GetWindow(hwnd, owner_window)
            ):
                candidates.append((hwnd, thread_id))
            return True

        user32.EnumWindows(collect_window, 0)
        if len(candidates) != 1:
            raise RuntimeError("The main OrcaSlicer window could not be identified uniquely.")
        target_hwnd, target_thread_id = candidates[0]
        get_thread_id = ctypes.WinDLL("kernel32").GetCurrentThreadId
        get_thread_id.restype = wintypes.DWORD
        if get_thread_id() != target_thread_id:
            # Never synchronously call into another thread that could be waiting
            # for the Python callback. The Pages message handler normally runs on UI.
            raise RuntimeError("Open the preview from Orca's UI thread.")

        payload = ctypes.create_unicode_buffer(orca_argument_list("orca-slicer.exe", str(path)))
        copy_data = CopyData(1, ctypes.sizeof(payload), ctypes.addressof(payload))
        # GUI_App receives this synchronously and posts the actual load event.
        # The Python buffer can be released after the receiver copies the path.
        deliver_copydata(user32.SendMessageTimeoutW, target_hwnd, ctypes.addressof(copy_data))
