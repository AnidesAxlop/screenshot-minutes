"""Screen capture inside the app process (GDI via Pillow) - no external programs.

The cursor does not change because no new process is started
(launching an external screenshot program shows the "working in background" cursor).
"""

from __future__ import annotations

import ctypes
import logging
import os
from ctypes import wintypes
from pathlib import Path

from PIL import Image, ImageGrab

from .config import ImageSettings
from .i18n import t

log = logging.getLogger(__name__)

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
try:
    dwmapi = ctypes.WinDLL("dwmapi")
except OSError:  # pragma: no cover
    dwmapi = None

DWMWA_EXTENDED_FRAME_BOUNDS = 9
DESKTOP_SWITCHDESKTOP = 0x0100
UOI_NAME = 2
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79

user32.GetForegroundWindow.restype = wintypes.HWND
user32.OpenInputDesktop.restype = wintypes.HANDLE
user32.OpenInputDesktop.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
user32.CloseDesktop.argtypes = (wintypes.HANDLE,)
user32.GetUserObjectInformationW.argtypes = (
    wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)
)
user32.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
user32.IsIconic.argtypes = (wintypes.HWND,)
user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)


def set_dpi_awareness() -> None:
    """Window coordinates in physical pixels (matters with 125%/150% scaling)."""
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except AttributeError:
        pass
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        user32.SetProcessDPIAware()


def lower_thread_priority() -> None:
    """Lower priority for the capture thread - it does not compete with the user's work."""
    THREAD_PRIORITY_BELOW_NORMAL = -1
    kernel32.SetThreadPriority(kernel32.GetCurrentThread(), THREAD_PRIORITY_BELOW_NORMAL)


def is_screensaver_running() -> bool:
    SPI_GETSCREENSAVERRUNNING = 0x0072
    running = wintypes.BOOL()
    if user32.SystemParametersInfoW(SPI_GETSCREENSAVERRUNNING, 0, ctypes.byref(running), 0):
        return bool(running.value)
    return False


try:
    wtsapi32 = ctypes.WinDLL("wtsapi32")
    wtsapi32.WTSQuerySessionInformationW.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, ctypes.c_int,
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD))
    wtsapi32.WTSFreeMemory.argtypes = (ctypes.c_void_p,)
except OSError:  # pragma: no cover
    wtsapi32 = None

WTS_CURRENT_SESSION = 0xFFFFFFFF
WTSSessionInfoEx = 25
WTS_SESSIONSTATE_LOCK = 0


def _wts_session_locked() -> bool:
    """Session lock flag from Terminal Services (Win+L, lock screen after startup/wake)."""
    if wtsapi32 is None:
        return False
    buf, size = ctypes.c_void_p(), wintypes.DWORD()
    if not wtsapi32.WTSQuerySessionInformationW(None, WTS_CURRENT_SESSION, WTSSessionInfoEx,
                                                ctypes.byref(buf), ctypes.byref(size)):
        return False
    try:
        if size.value < 20:
            return False
        # WTSINFOEXW: Level (DWORD) + a union aligned to 8 bytes (it contains LARGE_INTEGER):
        # WTSINFOEX_LEVEL1_W: SessionId, SessionState, SessionFlags
        level, _pad, _sid, _state, flags = (ctypes.c_long * 5).from_address(buf.value)
        return level == 1 and flags == WTS_SESSIONSTATE_LOCK
    finally:
        wtsapi32.WTSFreeMemory(buf)


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]


kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
kernel32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
kernel32.ProcessIdToSessionId.argtypes = (wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))


def _logonui_running() -> bool:
    """logonui.exe is running in our session (sign-in/lock screen). No tasklist needed."""
    own = wintypes.DWORD()
    if not kernel32.ProcessIdToSessionId(kernel32.GetCurrentProcessId(), ctypes.byref(own)):
        return False
    snap = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        return False
    try:
        e = PROCESSENTRY32W(dwSize=ctypes.sizeof(PROCESSENTRY32W))
        ok = kernel32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.szExeFile.lower() == "logonui.exe":
                sid = wintypes.DWORD()
                if kernel32.ProcessIdToSessionId(e.th32ProcessID, ctypes.byref(sid)) and sid.value == own.value:
                    return True
            ok = kernel32.Process32NextW(snap, ctypes.byref(e))
        return False
    finally:
        kernel32.CloseHandle(snap)


def lock_reason() -> str | None:
    """Reason to skip a screenshot, or None when a screenshot can be taken."""
    if is_screensaver_running():
        return t("lock.screensaver")
    if _wts_session_locked():
        return t("lock.session_locked")
    if _logonui_running():
        return t("lock.logonui")
    if _input_desktop_not_default():
        return t("lock.other_desktop")
    return None


def is_session_locked() -> bool:
    """True when the screen is locked (Win+L, lock/sign-in screen, UAC) or the screen saver is running.

    On Windows 10/11 the lock screen (LockApp) is drawn on the normal desktop, so checking the
    input desktop alone is not enough - hence the WTS session flag and logonui.exe.
    """
    return lock_reason() is not None


def _input_desktop_not_default() -> bool:
    hdesk = user32.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
    if not hdesk:
        return True  # no access to the input desktop = locked
    try:
        buf = ctypes.create_unicode_buffer(256)
        needed = wintypes.DWORD()
        if not user32.GetUserObjectInformationW(hdesk, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(needed)):
            return False
        return buf.value.lower() != "default"
    finally:
        user32.CloseDesktop(hdesk)


def virtual_screen_rect() -> tuple[int, int, int, int]:
    x = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    y = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    w = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    h = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    return x, y, x + w, y + h


_SHELL_CLASSES = {"progman", "workerw", "shell_traywnd", "shell_secondarytraywnd"}


def foreground_window_rect() -> tuple[int, int, int, int] | None:
    """Rectangle of the active window (without invisible DWM borders), clipped to the screen."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd or user32.IsIconic(hwnd):
        return None
    cls = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, cls, 64)
    if cls.value.lower() in _SHELL_CLASSES:
        return None  # desktop / taskbar -> capture the whole screen

    rect = wintypes.RECT()
    ok = False
    if dwmapi is not None:
        ok = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd), DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)
        ) == 0
    if not ok and not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None

    vx0, vy0, vx1, vy1 = virtual_screen_rect()
    x0, y0 = max(rect.left, vx0), max(rect.top, vy0)
    x1, y1 = min(rect.right, vx1), min(rect.bottom, vy1)
    if x1 - x0 < 10 or y1 - y0 < 10:
        return None
    return x0, y0, x1, y1


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
user32.MonitorFromPoint.restype = wintypes.HMONITOR
user32.MonitorFromPoint.argtypes = (wintypes.POINT, wintypes.DWORD)
user32.GetMonitorInfoW.argtypes = (wintypes.HMONITOR, ctypes.POINTER(MONITORINFO))
MONITOR_DEFAULTTONEAREST = 2


def active_monitor_rect() -> tuple[int, int, int, int] | None:
    """Rectangle of the monitor with the active window ("current monitor").

    When there is no active window (e.g. the desktop was clicked) - the monitor with the mouse cursor.
    """
    hwnd = user32.GetForegroundWindow()
    if hwnd and not user32.IsIconic(hwnd):
        hmon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    else:
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        hmon = user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
    if not hmon:
        return None
    mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return None
    r = mi.rcMonitor
    return r.left, r.top, r.right, r.bottom


def grab(mode: str) -> Image.Image:
    """mode: 'active_monitor', 'active_window' or 'all_screens'."""
    if mode == "active_monitor":
        bbox = active_monitor_rect()
    elif mode == "active_window":
        bbox = foreground_window_rect()
    else:
        bbox = None
    # all_screens=True -> bbox in the coordinates of the whole virtual desktop
    return ImageGrab.grab(bbox=bbox, all_screens=True)


def process_image(img: Image.Image, s: ImageSettings) -> Image.Image:
    if img.mode not in ("RGB", "L", "P"):
        img = img.convert("RGB")
    if s.scale != 1.0:
        w, h = max(1, round(img.width * s.scale)), max(1, round(img.height * s.scale))
        img = img.resize((w, h), Image.Resampling.LANCZOS)
    if s.colors:
        img = img.quantize(colors=s.colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        if s.format == "jpg":
            img = img.convert("RGB")  # JPEG does not support palettes
    return img


def save_image(img: Image.Image, path: Path, s: ImageSettings) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Avoid overwriting when two screenshots land in the same second.
    final, n = path, 1
    while final.exists():
        final = path.with_name(f"{path.stem}_{n}{path.suffix}")
        n += 1
    tmp = final.with_name(final.name + ".part")
    if s.format == "jpg":
        img.save(tmp, "JPEG", quality=s.jpeg_quality, optimize=True)
    else:
        bits = None
        if img.mode == "P" and s.colors and s.colors <= 16:
            bits = 4 if s.colors > 2 else 1
        kwargs = {"compress_level": s.png_compress_level}
        if bits:
            kwargs["bits"] = bits
        img.save(tmp, "PNG", **kwargs)
    os.replace(tmp, final)  # the file appears complete (matters for future OCR)
    return final
