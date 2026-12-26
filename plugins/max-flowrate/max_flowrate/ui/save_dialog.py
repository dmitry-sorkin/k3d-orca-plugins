"""Native save-file dialog for the Max Flowrate analysis export."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

if sys.platform == "win32":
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

    def _file_path(
        suggested_name: str | None,
        title: str,
        file_filter: str,
        extension: str,
    ) -> Path | None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        comdlg32 = ctypes.WinDLL("comdlg32", use_last_error=True)
        choose_file = (
            comdlg32.GetOpenFileNameW if suggested_name is None else comdlg32.GetSaveFileNameW
        )
        user32.GetForegroundWindow.restype = wintypes.HWND
        choose_file.argtypes = [ctypes.POINTER(OpenFileNameW)]
        choose_file.restype = wintypes.BOOL

        file_buffer = ctypes.create_unicode_buffer(suggested_name or "", 32768)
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
        # Require an existing directory, keep cwd, hide read-only and use Explorer style.
        # Opening requires an existing file. Saving requests overwrite confirmation.
        mode = 0x00001000 if suggested_name is None else 0x00000002
        dialog.Flags = mode | 0x00000800 | 0x00000004 | 0x00000008 | 0x00080000

        if not choose_file(ctypes.byref(dialog)):
            return None
        return Path(file_buffer.value)


else:

    def _file_path(
        suggested_name: str | None,
        title: str,
        file_filter: str,
        extension: str,
    ) -> Path | None:
        raise NotImplementedError("Native file dialogs are only available on Windows.")


def save_text_file(suggested_name: str, content: str, title: str = "") -> str | None:
    """Ask the user where to save a CSV with the native Windows dialog.

    Returns the selected path, or None when the dialog is cancelled. Raises
    NotImplementedError on platforms without a native dialog implementation.
    """
    path = _file_path(suggested_name, title, "CSV (*.csv)\0*.csv\0All files (*.*)\0*.*\0\0", "csv")
    if path is None:
        return None
    path.write_text(content, encoding="utf-8", newline="")
    return str(path)


def save_png_file(suggested_name: str, content: bytes, title: str = "") -> str | None:
    """Ask the user where to save a PNG with the native Windows dialog."""
    if not content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("The image is not a PNG file.")
    path = _file_path(suggested_name, title, "PNG (*.png)\0*.png\0All files (*.*)\0*.*\0\0", "png")
    if path is None:
        return None
    path.write_bytes(content)
    return str(path)


@dataclass(frozen=True)
class TextFile:
    path: str
    content: str


def open_text_file(title: str = "") -> TextFile | None:
    """Ask the user for a CSV with the native Windows open dialog and read it.

    Returns the selected file or None when cancelled. UTF-8, UTF-16 with BOM and
    Windows-1251 files are accepted so Excel-saved copies can be loaded too.
    """
    path = _file_path(None, title, "CSV (*.csv)\0*.csv\0All files (*.*)\0*.*\0\0", "csv")
    if path is None:
        return None
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        content = raw.decode("utf-16")
    else:
        try:
            content = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            content = raw.decode("cp1251")
    return TextFile(str(path), content)
