"""Explorer folder picker for a request from the local browser."""

import ctypes as ct
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from ctypes import wintypes as win
from threading import Event
from time import monotonic
from uuid import UUID

# shobjidl_core.h: FileOpenDialog / IFileOpenDialog.
CLSID = UUID("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7").bytes_le
IID = UUID("D57C7288-D4AD-4768-BE02-9D969532D960").bytes_le
FOS_NOCHANGEDIR = 0x8
FOS_PICKFOLDERS = 0x20
FOS_FORCEFILESYSTEM = 0x40
FOS_PATHMUSTEXIST = 0x800
FOS_DONTADDTORECENT = 0x2000000
SIGDN_FILESYSPATH = 0x80058000
CANCELLED = 0x800704C7


@contextmanager
def _owner():
    # A visible, topmost tool window anchors the modal dialog on the screen
    # containing the button. Never disable a window owned by the browser.
    user = ct.WinDLL("user32", use_last_error=True)
    create = user.CreateWindowExW
    create.restype = win.HWND
    create.argtypes = [
        win.DWORD,
        win.LPCWSTR,
        win.LPCWSTR,
        win.DWORD,
        ct.c_int,
        ct.c_int,
        ct.c_int,
        ct.c_int,
        win.HWND,
        win.HMENU,
        win.HINSTANCE,
        ct.c_void_p,
    ]
    user.DestroyWindow.argtypes = [win.HWND]
    user.SetForegroundWindow.argtypes = [win.HWND]
    point = win.POINT()
    user.GetCursorPos(ct.byref(point))
    window = create(
        0x80 | 0x8,  # WS_EX_TOOLWINDOW | WS_EX_TOPMOST
        "STATIC",
        "ArchScope",
        0x80000000 | 0x10000000,  # WS_POPUP | WS_VISIBLE
        point.x,
        point.y,
        1,
        1,
        None,
        None,
        None,
        None,
    )
    if not window:
        raise ct.WinError(ct.get_last_error())
    try:
        user.SetForegroundWindow(window)
        yield window
    finally:
        user.DestroyWindow(window)


@contextmanager
def _watch(owner, cancel: Event):
    # A modal dialog pumps Windows messages. Cancel only this owner's popup
    # if the user refreshes the browser or abandons the selection.
    user = ct.WinDLL("user32", use_last_error=True)
    timer_id = ct.c_size_t
    callback = ct.WINFUNCTYPE(None, win.HWND, win.UINT, timer_id, win.DWORD)
    user.SetTimer.argtypes = [win.HWND, timer_id, win.UINT, callback]
    user.SetTimer.restype = timer_id
    user.KillTimer.argtypes = [win.HWND, timer_id]
    user.GetLastActivePopup.argtypes = [win.HWND]
    user.GetLastActivePopup.restype = win.HWND
    user.PostMessageW.argtypes = [win.HWND, win.UINT, win.WPARAM, win.LPARAM]
    deadline = monotonic() + 300

    @callback
    def tick(*_):
        if cancel.is_set() or monotonic() >= deadline:
            popup = user.GetLastActivePopup(owner)
            if popup and popup != owner:
                user.PostMessageW(popup, 0x10, 0, 0)  # WM_CLOSE

    timer = user.SetTimer(owner, 1, 150, tick)
    if not timer:
        raise ct.WinError(ct.get_last_error())
    try:
        yield
    finally:
        user.KillTimer(owner, timer)


def _select(cancel: Event) -> str:
    # Use the COM calling convention so a failed HRESULT becomes an OSError.
    ole = ct.OleDLL("ole32")
    raw = ct.WinDLL("ole32")
    raw.CoUninitialize.restype = None
    raw.CoTaskMemFree.restype = None
    raw.CoTaskMemFree.argtypes = [ct.c_void_p]
    pointer = ct.c_void_p
    output = ct.POINTER(pointer)
    release = ct.WINFUNCTYPE(win.ULONG)(2, "Release")
    show = ct.WINFUNCTYPE(ct.HRESULT, win.HWND)(3, "Show")
    set_options = ct.WINFUNCTYPE(ct.HRESULT, win.DWORD)(9, "SetOptions")
    get_options = ct.WINFUNCTYPE(ct.HRESULT, ct.POINTER(win.DWORD))(10, "GetOptions")
    set_title = ct.WINFUNCTYPE(ct.HRESULT, win.LPCWSTR)(17, "SetTitle")
    result = ct.WINFUNCTYPE(ct.HRESULT, output)(20, "GetResult")
    display_name = ct.WINFUNCTYPE(ct.HRESULT, win.DWORD, output)(5, "GetDisplayName")
    dialog, item, path = pointer(), pointer(), pointer()
    ole.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
    try:
        ole.CoCreateInstance(CLSID, None, 1, IID, ct.byref(dialog))  # CLSCTX_INPROC_SERVER
        options = win.DWORD()
        get_options(dialog, ct.byref(options))
        set_options(
            dialog,
            options.value
            | FOS_PICKFOLDERS
            | FOS_FORCEFILESYSTEM
            | FOS_PATHMUSTEXIST
            | FOS_NOCHANGEDIR
            | FOS_DONTADDTORECENT,
        )
        set_title(dialog, "ArchScope - 解析するフォルダーを選択")
        with _owner() as window, _watch(window, cancel):
            try:
                show(dialog, window)
            except OSError as exc:
                if (exc.winerror or 0) & 0xFFFFFFFF == CANCELLED:
                    return ""
                raise
        result(dialog, ct.byref(item))
        display_name(item, SIGDN_FILESYSPATH, ct.byref(path))
        return ct.wstring_at(path)
    finally:
        if path:
            raw.CoTaskMemFree(path)
        if item:
            release(item)
        if dialog:
            release(dialog)
        raw.CoUninitialize()


def choose_folder(cancel: Event | None = None) -> str:
    # Web workers may already be initialized for another COM apartment.
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="folder-picker") as worker:
        return worker.submit(_select, cancel or Event()).result()
