"""Native save-file dialog for the Max Flowrate analysis export."""

from __future__ import annotations

import sys
from pathlib import Path


def _save_file_path(suggested_name: str, title: str, file_filter: str, extension: str) -> Path | None:
    """Ask for a save path with the native Windows dialog."""
    if sys.platform != "win32":
        raise NotImplementedError("Native save dialog is only available on Windows.")

    import ctypes
    from ctypes import wintypes

    class OpenFileNameW(ctypes.Structure):
        _fields_ = [
            ("lStructSize", wintypes.DWORD),
            ("hwndOwner", wintypes.HWND),
            ("hInstance", wintypes.HINSTANCE),
            ("lpstrFilter", wintypes.LPCWSTR),
            ("lpstrCustomFilter", wintypes.LPWSTR),
            ("nMaxCustFilter", wintypes.DWORD),
            ("nFilterIndex", wintypes.DWORD),
            ("lpstrFile", wintypes.LPWSTR),
            ("nMaxFile", wintypes.DWORD),
            ("lpstrFileTitle", wintypes.LPWSTR),
            ("nMaxFileTitle", wintypes.DWORD),
            ("lpstrInitialDir", wintypes.LPCWSTR),
            ("lpstrTitle", wintypes.LPCWSTR),
            ("Flags", wintypes.DWORD),
            ("nFileOffset", wintypes.WORD),
            ("nFileExtension", wintypes.WORD),
            ("lpstrDefExt", wintypes.LPCWSTR),
            ("lCustData", wintypes.LPARAM),
            ("lpfnHook", wintypes.LPVOID),
            ("lpTemplateName", wintypes.LPCWSTR),
            ("pvReserved", wintypes.LPVOID),
            ("dwReserved", wintypes.DWORD),
            ("FlagsEx", wintypes.DWORD),
        ]

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    comdlg32 = ctypes.WinDLL("comdlg32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    comdlg32.GetSaveFileNameW.argtypes = [ctypes.POINTER(OpenFileNameW)]
    comdlg32.GetSaveFileNameW.restype = wintypes.BOOL

    file_buffer = ctypes.create_unicode_buffer(suggested_name, 32768)
    filter_buffer = ctypes.create_unicode_buffer(file_filter)
    title_buffer = ctypes.create_unicode_buffer(title)
    extension_buffer = ctypes.create_unicode_buffer(extension)

    dialog = OpenFileNameW()
    dialog.lStructSize = ctypes.sizeof(OpenFileNameW)
    dialog.hwndOwner = user32.GetForegroundWindow()
    dialog.lpstrFilter = ctypes.cast(filter_buffer, wintypes.LPCWSTR)
    dialog.nFilterIndex = 1
    dialog.lpstrFile = ctypes.cast(file_buffer, wintypes.LPWSTR)
    dialog.nMaxFile = len(file_buffer)
    dialog.lpstrTitle = ctypes.cast(title_buffer, wintypes.LPCWSTR)
    dialog.lpstrDefExt = ctypes.cast(extension_buffer, wintypes.LPCWSTR)
    # Overwrite prompt, hide read-only files, keep the current directory,
    # require an existing folder, and use the Explorer-style dialog.
    dialog.Flags = 0x00000002 | 0x00000004 | 0x00000008 | 0x00000800 | 0x00080000

    if not comdlg32.GetSaveFileNameW(ctypes.byref(dialog)):
        return None
    return Path(file_buffer.value)


def save_text_file(suggested_name: str, content: str, title: str = "") -> str | None:
    """Ask the user where to save a CSV with the native Windows dialog.

    Returns the selected path, or None when the dialog is cancelled. Raises
    NotImplementedError on platforms without a native dialog implementation.
    """
    path = _save_file_path(suggested_name, title, "CSV (*.csv)\0*.csv\0All files (*.*)\0*.*\0\0", "csv")
    if path is None:
        return None
    path.write_text(content, encoding="utf-8", newline="")
    return str(path)


def save_png_file(suggested_name: str, content: bytes, title: str = "") -> str | None:
    """Ask the user where to save a PNG with the native Windows dialog."""
    if not content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("The image is not a PNG file.")
    path = _save_file_path(suggested_name, title, "PNG (*.png)\0*.png\0All files (*.*)\0*.*\0\0", "png")
    if path is None:
        return None
    path.write_bytes(content)
    return str(path)


def open_text_file(title: str = "") -> tuple[str, str] | None:
    """Ask the user for a CSV with the native Windows open dialog and read it.

    Returns ``(path, text)`` or None when cancelled. UTF-8, UTF-16 with BOM and
    Windows-1251 files are accepted so Excel-saved copies can be loaded too.
    """
    if sys.platform != "win32":
        raise NotImplementedError("Native open dialog is only available on Windows.")

    import ctypes
    from ctypes import wintypes

    class OpenFileNameW(ctypes.Structure):
        _fields_ = [
            ("lStructSize", wintypes.DWORD),
            ("hwndOwner", wintypes.HWND),
            ("hInstance", wintypes.HINSTANCE),
            ("lpstrFilter", wintypes.LPCWSTR),
            ("lpstrCustomFilter", wintypes.LPWSTR),
            ("nMaxCustFilter", wintypes.DWORD),
            ("nFilterIndex", wintypes.DWORD),
            ("lpstrFile", wintypes.LPWSTR),
            ("nMaxFile", wintypes.DWORD),
            ("lpstrFileTitle", wintypes.LPWSTR),
            ("nMaxFileTitle", wintypes.DWORD),
            ("lpstrInitialDir", wintypes.LPCWSTR),
            ("lpstrTitle", wintypes.LPCWSTR),
            ("Flags", wintypes.DWORD),
            ("nFileOffset", wintypes.WORD),
            ("nFileExtension", wintypes.WORD),
            ("lpstrDefExt", wintypes.LPCWSTR),
            ("lCustData", wintypes.LPARAM),
            ("lpfnHook", wintypes.LPVOID),
            ("lpTemplateName", wintypes.LPCWSTR),
            ("pvReserved", wintypes.LPVOID),
            ("dwReserved", wintypes.DWORD),
            ("FlagsEx", wintypes.DWORD),
        ]

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    comdlg32 = ctypes.WinDLL("comdlg32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    comdlg32.GetOpenFileNameW.argtypes = [ctypes.POINTER(OpenFileNameW)]
    comdlg32.GetOpenFileNameW.restype = wintypes.BOOL

    file_buffer = ctypes.create_unicode_buffer(32768)
    filter_buffer = ctypes.create_unicode_buffer("CSV (*.csv)\0*.csv\0All files (*.*)\0*.*\0\0")
    title_buffer = ctypes.create_unicode_buffer(title)
    extension_buffer = ctypes.create_unicode_buffer("csv")

    dialog = OpenFileNameW()
    dialog.lStructSize = ctypes.sizeof(OpenFileNameW)
    dialog.hwndOwner = user32.GetForegroundWindow()
    dialog.lpstrFilter = ctypes.cast(filter_buffer, wintypes.LPCWSTR)
    dialog.nFilterIndex = 1
    dialog.lpstrFile = ctypes.cast(file_buffer, wintypes.LPWSTR)
    dialog.nMaxFile = len(file_buffer)
    dialog.lpstrTitle = ctypes.cast(title_buffer, wintypes.LPCWSTR)
    dialog.lpstrDefExt = ctypes.cast(extension_buffer, wintypes.LPCWSTR)
    # File must exist, folder must exist, hide read-only, keep cwd, Explorer style.
    dialog.Flags = 0x00001000 | 0x00000800 | 0x00000004 | 0x00000008 | 0x00080000

    if not comdlg32.GetOpenFileNameW(ctypes.byref(dialog)):
        return None
    path = Path(file_buffer.value)
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        content = raw.decode("utf-16")
    else:
        try:
            content = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            content = raw.decode("cp1251")
    return str(path), content
