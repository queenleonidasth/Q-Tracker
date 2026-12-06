"""Small native Windows taskbar overlay backed only by persisted tracker state.

Provider I/O is owned by :mod:`usage_service`; this window merely repaints when
the state fingerprint changes.  Keeping those concerns separate avoids the old
20 Hz top-most loop and overlapping network requests.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

from app_paths import resource_root
from fonts import UI_FONT_FAMILY, register_bundled_fonts
from settings import Settings
from state_store import AtomicStateStore
from ui_models import (
    TrackerView,
    billing_spend_text,
    build_tracker_view,
    context_detail_lines,
    countdown_suffix,
    format_tooltip_text,
    is_reset_imminent,
    openai_billing_lines,
    taskbar_overlay_width,
    taskbar_windows,
    _format_window_reset_detail,
)

_UI_FONT_REGISTERED = register_bundled_fonts(resource_root())


HANDLE = ctypes.c_void_p
HWND = ctypes.c_void_p
HDC = ctypes.c_void_p
HFONT = ctypes.c_void_p
ATOM = ctypes.c_ushort
BOOL = ctypes.c_int
UINT = ctypes.c_uint
INT = ctypes.c_int
DWORD = ctypes.c_uint
LONG = ctypes.c_long
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, HWND, UINT, WPARAM, LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(BOOL, HWND, LPARAM)
WINEVENTPROC = ctypes.WINFUNCTYPE(
    None,
    HANDLE,
    UINT,
    HWND,
    LONG,
    LONG,
    DWORD,
    DWORD,
)

WS_VISIBLE = 0x10000000
WS_CHILD = 0x40000000
WS_CLIPCHILDREN = 0x02000000
WS_CLIPSIBLINGS = 0x04000000
WS_SYSMENU = 0x00080000
WS_POPUP = 0x80000000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_TOPMOST = 0x00000008
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TRANSPARENT = 0x00000020

CS_DROPSHADOW = 0x00020000
DT_NOPREFIX = 0x0800
FW_NORMAL = 400
FW_MEDIUM = 500
FW_SEMIBOLD = 600
FW_BOLD = 700

WM_DESTROY = 0x0002
WM_PAINT = 0x000F
WM_CLOSE = 0x0010
WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
WM_ERASEBKGND = 0x0014
WM_NOTIFY = 0x004E
WM_SETTINGCHANGE = 0x001A
WM_DISPLAYCHANGE = 0x007E
WM_TIMER = 0x0113
WM_MOUSEMOVE = 0x0200
WM_SETCURSOR = 0x0020
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_DPICHANGED = 0x02E0
WM_SHELL_ZORDER_REPAIR = 0x8001
EVENT_SYSTEM_FOREGROUND = 0x0003
EVENT_OBJECT_REORDER = 0x8004
WINEVENT_OUTOFCONTEXT = 0x0000

CS_HREDRAW = 0x0002
CS_VREDRAW = 0x0001
CS_DBLCLKS = 0x0008
IDC_ARROW = 32512
IDC_HAND = 32649
BK_TRANSPARENT = 1
DT_SINGLELINE = 0x0020
DT_VCENTER = 0x0004
DT_LEFT = 0x0000
DT_CENTER = 0x0001
DT_RIGHT = 0x0002
DT_NOCLIP = 0x0100
SWP_NOACTIVATE = 0x0010
SWP_NOZORDER = 0x0004
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_SHOWWINDOW = 0x0040
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
HWND_TOP = 0
LWA_COLORKEY = 0x00000001
LWA_ALPHA = 0x00000002
TOOLTIP_ALPHA = 210
FLYOUT_ALPHA = 252
FLYOUT_CORNER_RADIUS = 14
FLYOUT_USE_ACRYLIC = False
# Providers kept out of every readout surface: the taskbar overlay and the
# hover dashboard alike.
HIDDEN_PROVIDER_IDS = frozenset()
TASKBAR_PROVIDER_PRIORITY = {"codex": 0, "opencode_go": 1, "agy": 2}
OPENAI_BILLING_URL = "https://platform.openai.com/settings/organization/billing/overview"
OPENCODE_CONSOLE_URL = "https://opencode.ai/console"
FLYOUT_ACTION_HEIGHT = 32
FLYOUT_ACTION_GAP = 6
FLYOUT_ACTION_INSET = 14
FLYOUT_ACTION_ICON_INDENT = 30
FLYOUT_ACTIONS = (
    ("refresh", "Refresh now"),
    ("opencode_usage", "OpenCode Usage"),
    ("startup", "Start with Windows"),
    ("exit", "Exit"),
)
FLYOUT_ACTION_ICONS = {
    "refresh": "",
    "opencode_usage": "",
    "startup": "",
    "exit": "",
}
FLYOUT_ACTION_TONES = {"refresh": "primary", "exit": "danger"}
TPM_RETURNCMD = 0x0100
MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
MF_GRAYED = 0x0001
MF_CHECKED = 0x0008
FW_BOLD = 700
DEFAULT_CHARSET = 1
ANTIALIASED_QUALITY = 4
CLEARTYPE_QUALITY = 5
COLORKEY_RGB = 0x00010101
TASKBAR_NOTIFICATION_CLASS = "TrayNotifyWnd"
TASKBAR_NOTIFICATION_GAP = 8
TASKBAR_RIGHT_RESERVE = 230
TASKBAR_LEFT_MARGIN = 12
TASKBAR_PRIMARY_GAP = 20
TASKBAR_PRIMARY_CLASSES = frozenset({"Start", "MSTaskListWClass", "MSTaskSwWClass", "ReBarWindow32"})
FULLSCREEN_TOLERANCE_PX = 2
MAX_AUTO_WIDTH = 720
MIN_AUTO_WIDTH = 240
DATA_REFRESH_TIMER_ID = 1
SHELL_SYNC_TIMER_ID = 2
SHELL_SYNC_INTERVAL_MS = 10
TOOLTIP_HOVER_DELAY_MS = 450
SHELL_RECONNECT_INTERVAL_MS = 2_000
GW_HWNDPREV = 3
GW_OWNER = 4
HWND_TOPMOST = -1
u32 = ctypes.windll.user32
g32 = ctypes.windll.gdi32
k32 = ctypes.windll.kernel32
dwmapi = ctypes.windll.dwmapi
comctl32 = getattr(ctypes.windll, "comctl32", None)

k32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
k32.GetModuleHandleW.restype = HANDLE
k32.OpenProcess.argtypes = [DWORD, BOOL, DWORD]
k32.OpenProcess.restype = HANDLE
k32.QueryFullProcessImageNameW.argtypes = [HANDLE, DWORD, ctypes.POINTER(ctypes.c_wchar), ctypes.POINTER(DWORD)]
k32.QueryFullProcessImageNameW.restype = BOOL
k32.CloseHandle.argtypes = [HANDLE]
k32.CloseHandle.restype = BOOL
u32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
u32.FindWindowW.restype = HANDLE
u32.GetWindowRect.argtypes = [HANDLE, ctypes.POINTER(wintypes.RECT)]
u32.GetWindowRect.restype = BOOL
if hasattr(u32, "EnumChildWindows"):
    u32.EnumChildWindows.argtypes = [HWND, WNDENUMPROC, LPARAM]
    u32.EnumChildWindows.restype = BOOL
u32.GetClassNameW.argtypes = [HANDLE, ctypes.POINTER(ctypes.c_wchar), INT]
u32.GetClassNameW.restype = INT
u32.GetWindowThreadProcessId.argtypes = [HANDLE, ctypes.POINTER(DWORD)]
u32.GetWindowThreadProcessId.restype = DWORD
u32.GetWindow.argtypes = [HANDLE, UINT]
u32.GetWindow.restype = HANDLE
u32.GetParent.argtypes = [HANDLE]
u32.GetParent.restype = HANDLE
u32.IsWindow.argtypes = [HANDLE]
u32.IsWindow.restype = BOOL
u32.GetClientRect.argtypes = [HANDLE, ctypes.POINTER(wintypes.RECT)]
u32.GetClientRect.restype = BOOL
if hasattr(u32, "ScreenToClient"):
    u32.ScreenToClient.argtypes = [HWND, ctypes.POINTER(wintypes.POINT)]
    u32.ScreenToClient.restype = BOOL
u32.RegisterClassExW.argtypes = [ctypes.c_void_p]
u32.RegisterClassExW.restype = ATOM
u32.CreateWindowExW.argtypes = [DWORD, ctypes.c_wchar_p, ctypes.c_wchar_p, DWORD, INT, INT, INT, INT, HANDLE, HANDLE, HANDLE, ctypes.c_void_p]
u32.CreateWindowExW.restype = HANDLE
u32.ShowWindow.argtypes = [HANDLE, INT]
u32.ShowWindow.restype = BOOL
u32.UpdateWindow.argtypes = [HANDLE]
u32.UpdateWindow.restype = BOOL
u32.DestroyWindow.argtypes = [HANDLE]
u32.DestroyWindow.restype = BOOL
u32.PostQuitMessage.argtypes = [INT]
u32.PostQuitMessage.restype = None
u32.DefWindowProcW.argtypes = [HANDLE, UINT, WPARAM, LPARAM]
u32.DefWindowProcW.restype = LRESULT
u32.SetTimer.argtypes = [HANDLE, ctypes.c_size_t, UINT, ctypes.c_void_p]
u32.SetTimer.restype = ctypes.c_size_t
u32.KillTimer.argtypes = [HANDLE, ctypes.c_size_t]
u32.KillTimer.restype = BOOL
u32.InvalidateRect.argtypes = [HANDLE, ctypes.c_void_p, BOOL]
u32.InvalidateRect.restype = BOOL
u32.BeginPaint.argtypes = [HANDLE, ctypes.c_void_p]
u32.BeginPaint.restype = HDC
u32.EndPaint.argtypes = [HANDLE, ctypes.c_void_p]
u32.EndPaint.restype = BOOL
u32.FillRect.argtypes = [HDC, ctypes.POINTER(wintypes.RECT), HANDLE]
u32.FillRect.restype = INT
u32.DrawTextW.argtypes = [HDC, ctypes.c_wchar_p, INT, ctypes.POINTER(wintypes.RECT), UINT]
u32.DrawTextW.restype = INT
u32.SetLayeredWindowAttributes.argtypes = [HANDLE, ctypes.c_uint, ctypes.c_ubyte, DWORD]
u32.SetLayeredWindowAttributes.restype = BOOL
u32.GetSystemMetrics.argtypes = [INT]
u32.GetSystemMetrics.restype = INT
g32.GetPixel.argtypes = [HDC, INT, INT]
g32.GetPixel.restype = DWORD
u32.SetWindowPos.argtypes = [HANDLE, HANDLE, INT, INT, INT, INT, UINT]
u32.SetWindowPos.restype = BOOL
u32.SetWinEventHook.argtypes = [UINT, UINT, HANDLE, WINEVENTPROC, DWORD, DWORD, UINT]
u32.SetWinEventHook.restype = HANDLE
u32.UnhookWinEvent.argtypes = [HANDLE]
u32.UnhookWinEvent.restype = BOOL
u32.LoadCursorW.argtypes = [HANDLE, ctypes.c_void_p]
u32.LoadCursorW.restype = HANDLE
u32.GetMessageW.argtypes = [ctypes.c_void_p, HANDLE, UINT, UINT]
u32.GetMessageW.restype = INT
u32.TranslateMessage.argtypes = [ctypes.c_void_p]
u32.TranslateMessage.restype = BOOL
u32.DispatchMessageW.argtypes = [ctypes.c_void_p]
u32.DispatchMessageW.restype = LRESULT
u32.PostMessageW.argtypes = [HANDLE, UINT, WPARAM, LPARAM]
u32.PostMessageW.restype = BOOL
u32.CreatePopupMenu.argtypes = []
u32.CreatePopupMenu.restype = HANDLE
u32.AppendMenuW.argtypes = [HANDLE, UINT, ctypes.c_size_t, ctypes.c_wchar_p]
u32.AppendMenuW.restype = BOOL
u32.TrackPopupMenu.argtypes = [HANDLE, UINT, INT, INT, INT, HANDLE, ctypes.c_void_p]
u32.TrackPopupMenu.restype = INT
u32.DestroyMenu.argtypes = [HANDLE]
u32.DestroyMenu.restype = BOOL
u32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
u32.GetCursorPos.restype = BOOL
u32.SetForegroundWindow.argtypes = [HANDLE]
u32.SetForegroundWindow.restype = BOOL
u32.RegisterWindowMessageW.argtypes = [ctypes.c_wchar_p]
u32.RegisterWindowMessageW.restype = UINT
WM_TASKBARCREATED = u32.RegisterWindowMessageW("TaskbarCreated")
MSGFLT_ALLOW = 1
if hasattr(u32, "ChangeWindowMessageFilterEx"):
    u32.ChangeWindowMessageFilterEx.argtypes = [HANDLE, UINT, DWORD, ctypes.c_void_p]
    u32.ChangeWindowMessageFilterEx.restype = BOOL
if hasattr(u32, "SendMessageW"):
    u32.SendMessageW.argtypes = [HWND, UINT, WPARAM, ctypes.c_void_p]
    u32.SendMessageW.restype = LRESULT

TTS_ALWAYSTIP = 0x01
TTS_NOPREFIX = 0x02
TTF_IDISHWND = 0x0001
TTF_SUBCLASS = 0x0010
TTF_TRACK = 0x0020
TTF_ABSOLUTE = 0x0080
TTM_ADDTOOLW = 0x0400 + 50
TTM_UPDATETIPTEXTW = 0x0400 + 57
TTM_SETMAXTIPWIDTH = 0x0400 + 24
TTM_SETDELAYTIME = 0x0400 + 3
TTM_RELAYEVENT = 0x0400 + 7
TTM_TRACKACTIVATE = 0x0400 + 17
TTM_TRACKPOSITION = 0x0400 + 18
TTM_SETWINDOWTHEME = 0x200B
NM_CUSTOMDRAW = 0xFFFFFFF4
CDDS_PREPAINT = 0x00000001
CDDS_ITEMPREPAINT = 0x00010001
CDRF_DODEFAULT = 0x00000000
CDRF_SKIPDEFAULT = 0x00000004
CDRF_NOTIFYITEMDRAW = 0x00000020
TTDT_AUTOPOP = 2
TTDT_INITIAL = 3
ICC_BAR_CLASSES = 0x00000004
ICC_WIN95_CLASSES = 0x000000FF


class INITCOMMONCONTROLSEX(ctypes.Structure):
    _fields_ = [("dwSize", DWORD), ("dwICC", DWORD)]


class TOOLINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", UINT),
        ("uFlags", UINT),
        ("hwnd", HWND),
        ("uId", ctypes.c_size_t),
        ("rect", wintypes.RECT),
        ("hinst", HANDLE),
        ("lpszText", ctypes.c_wchar_p),
        ("lParam", LPARAM),
        ("lpReserved", ctypes.c_void_p),
    ]


class NMHDR(ctypes.Structure):
    _fields_ = [("hwndFrom", HWND), ("idFrom", ctypes.c_size_t), ("code", UINT)]


class NMCUSTOMDRAW(ctypes.Structure):
    _fields_ = [
        ("hdr", NMHDR),
        ("dwDrawStage", DWORD),
        ("hdc", HDC),
        ("rc", wintypes.RECT),
        ("dwItemSpec", ctypes.c_size_t),
        ("uItemState", UINT),
        ("lItemlParam", LPARAM),
    ]


class NMTTCUSTOMDRAW(ctypes.Structure):
    _fields_ = [("nmcd", NMCUSTOMDRAW), ("uDrawFlags", UINT)]


class ACCENT_POLICY(ctypes.Structure):
    _fields_ = [
        ("AccentState", INT),
        ("AccentFlags", INT),
        ("GradientColor", DWORD),
        ("AnimationId", INT),
    ]


class WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
    _fields_ = [
        ("Attribute", INT),
        ("Data", ctypes.c_void_p),
        ("SizeOfData", ctypes.c_size_t),
    ]


ACCENT_ENABLE_ACRYLICBLURBEHIND = 4
WCA_ACCENT_POLICY = 19
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMWCP_ROUND = 2
DWMSBT_TRANSIENTWINDOW = 3


g32.CreateSolidBrush.argtypes = [ctypes.c_uint]
g32.CreateSolidBrush.restype = HANDLE
g32.CreateFontW.argtypes = [INT, INT, INT, INT, INT, DWORD, DWORD, DWORD, DWORD, DWORD, DWORD, DWORD, DWORD, ctypes.c_wchar_p]
g32.CreateFontW.restype = HANDLE
g32.SelectObject.argtypes = [HDC, HANDLE]
g32.SelectObject.restype = HANDLE
g32.DeleteObject.argtypes = [HANDLE]
g32.DeleteObject.restype = BOOL
g32.SetBkMode.argtypes = [HDC, INT]
g32.SetBkMode.restype = INT
g32.SetTextColor.argtypes = [HDC, ctypes.c_uint]
g32.SetTextColor.restype = ctypes.c_uint
g32.GetTextExtentPoint32W.argtypes = [HDC, ctypes.c_wchar_p, INT, ctypes.POINTER(wintypes.SIZE)]
g32.GetTextExtentPoint32W.restype = BOOL
g32.CreateCompatibleDC.argtypes = [HDC]
g32.CreateCompatibleDC.restype = HDC
u32.GetDC.argtypes = [HWND]
u32.GetDC.restype = HDC
u32.ReleaseDC.argtypes = [HWND, HDC]
u32.ReleaseDC.restype = INT
g32.CreateCompatibleBitmap.argtypes = [HDC, INT, INT]
g32.CreateCompatibleBitmap.restype = HANDLE
g32.BitBlt.argtypes = [HDC, INT, INT, INT, INT, HDC, INT, INT, DWORD]
g32.BitBlt.restype = BOOL
g32.DeleteDC.argtypes = [HDC]
g32.DeleteDC.restype = BOOL
g32.CreatePen.argtypes = [INT, INT, ctypes.c_uint]
g32.CreatePen.restype = HANDLE
g32.RoundRect.argtypes = [HDC, INT, INT, INT, INT, INT, INT]
g32.RoundRect.restype = BOOL


class WNDCLASSEX(ctypes.Structure):
    _fields_ = [
        ("cbSize", UINT), ("style", UINT), ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", INT), ("cbWndExtra", INT), ("hInstance", HANDLE),
        ("hIcon", HANDLE), ("hCursor", HANDLE), ("hbrBackground", HANDLE),
        ("lpszMenuName", ctypes.c_wchar_p), ("lpszClassName", ctypes.c_wchar_p),
        ("hIconSm", HANDLE),
    ]


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hdc", HDC), ("fErase", BOOL), ("rcPaint", wintypes.RECT),
        ("fRestore", BOOL), ("fIncUpdate", BOOL), ("rgbReserved", ctypes.c_byte * 32),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", DWORD),
    ]


u32.GetForegroundWindow.argtypes = []
u32.GetForegroundWindow.restype = HWND
u32.MonitorFromWindow.argtypes = [HWND, DWORD]
u32.MonitorFromWindow.restype = HANDLE
u32.GetMonitorInfoW.argtypes = [HANDLE, ctypes.POINTER(MONITORINFO)]
u32.GetMonitorInfoW.restype = BOOL
u32.IsWindowVisible.argtypes = [HWND]
u32.IsWindowVisible.restype = BOOL
u32.IsIconic.argtypes = [HWND]
u32.IsIconic.restype = BOOL
dwmapi.DwmGetWindowAttribute.argtypes = [HWND, DWORD, ctypes.c_void_p, DWORD]
dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
if hasattr(dwmapi, "DwmSetWindowAttribute"):
    dwmapi.DwmSetWindowAttribute.argtypes = [HWND, DWORD, ctypes.c_void_p, DWORD]
    dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long


def rgb(value: Any) -> int:
    """Convert a CSS hex color or RGB tuple into a Win32 COLORREF."""
    if isinstance(value, str) and len(value.lstrip("#")) == 6:
        value = value.lstrip("#")
        red, green, blue = int(value[:2], 16), int(value[2:4], 16), int(value[4:], 16)
    elif isinstance(value, (tuple, list)) and len(value) >= 3:
        red, green, blue = (int(value[index]) for index in range(3))
    else:
        red, green, blue = 255, 255, 255
    return red | (green << 8) | (blue << 16)


# Shared palette: provider accents identify the brand, severity colours identify
# the state, and the text tiers keep the hierarchy consistent across surfaces.
COLOR_TEXT_PRIMARY = rgb("#F4EDE1")
COLOR_TEXT_SECONDARY = rgb("#C8BBA8")
COLOR_TEXT_TERTIARY = rgb("#9E907D")
COLOR_OK = rgb("#CDB97E")
COLOR_STALE = rgb("#E0A45C")
COLOR_ERROR = rgb("#E08787")
COLOR_DANGER = rgb("#E89A9A")
COLOR_SURFACE = rgb("#1C1B24")
COLOR_SURFACE_BORDER = rgb("#4A4552")
COLOR_DIVIDER = rgb("#3C3947")
COLOR_ACTION_BG = rgb("#27242F")
COLOR_ACTION_BG_HOVER = rgb("#332F3D")
COLOR_ACTION_BORDER = rgb("#47424F")
COLOR_ACTION_BORDER_HOVER = rgb("#5E5768")
COLOR_ACTION_PRIMARY = rgb("#E8C98C")
COLOR_ACTION_PRIMARY_HOVER = rgb("#F2D9A6")
COLOR_ACTION_PRIMARY_TEXT = rgb("#1C1B24")
COLOR_DANGER_BORDER = rgb("#704A4D")
COLOR_DANGER_BG_HOVER = rgb("#352530")
# Actual Windows taskbar clock element (read through UI Automation TextPattern):
# Segoe UI Variable, FontSize 12, FontWeight 400, white, ClearType, 16 px
# TextBlocks stacked on a 16 px grid. GDI -12 reproduces the element's metrics.
COLOR_TASKBAR_TEXT = rgb("#FFFFFF")
TASKBAR_FONT_FAMILY = "Segoe UI Variable"
TASKBAR_FONT_SIZE = -12
TASKBAR_LINE_HEIGHT = 16
TASKBAR_RIGHT_MARGIN = 12
DOT_DIAMETER = 7
DOT_GAP = 5
FLYOUT_BADGE_SIZE = 22
FLYOUT_PROVIDER_INDENT = FLYOUT_BADGE_SIZE + 8


def _blend(color: int, background: int, amount: float) -> int:
    """Blend a COLORREF toward a background; GDI has no alpha in pens/brushes."""
    amount = max(0.0, min(1.0, amount))
    red = int(((color & 0xFF) * amount) + ((background & 0xFF) * (1.0 - amount)))
    green = int((((color >> 8) & 0xFF) * amount) + (((background >> 8) & 0xFF) * (1.0 - amount)))
    blue = int((((color >> 16) & 0xFF) * amount) + (((background >> 16) & 0xFF) * (1.0 - amount)))
    return red | (green << 8) | (blue << 16)


class FontCache:
    def __init__(self) -> None:
        self.fonts: dict[tuple[str, int, int], HANDLE] = {}

    def get(
        self,
        name: str,
        size: int,
        weight: int = FW_BOLD,
        quality: int = ANTIALIASED_QUALITY,
    ) -> HANDLE:
        if name in {UI_FONT_FAMILY, "Poppins"} and weight in (FW_MEDIUM, FW_SEMIBOLD):
            # Poppins exposes its 500/600 weights as separate faces instead of
            # GDI weights, so select them explicitly.
            face = "Medium" if weight == FW_MEDIUM else "SemiBold"
            name = f"{UI_FONT_FAMILY} {face}"
            weight = FW_NORMAL
        key = (name, size, weight, quality)
        if key not in self.fonts:
            self.fonts[key] = g32.CreateFontW(
                size, 0, 0, 0, weight, 0, 0, 0,
                DEFAULT_CHARSET, 0, 0, quality, 0, name
            )
        return self.fonts[key]

    def cleanup(self) -> None:
        for handle in self.fonts.values():
            if handle:
                g32.DeleteObject(handle)
        self.fonts.clear()


@dataclass
class _Runtime:
    store: AtomicStateStore
    settings: Settings
    on_open: Callable[[], Any]
    on_refresh: Callable[[], Any]
    view: TrackerView
    hwnd: Optional[HWND] = None
    popup_hwnd: Optional[HWND] = None
    tooltip_hwnd: Optional[HWND] = None
    tooltip_toolinfo: Optional[TOOLINFOW] = None
    tooltip_text: str = ""
    tooltip_active: bool = False
    hover_ticks: int = 0
    ticks: int = 0
    last_position: Optional[tuple[int, int, int, int]] = None
    last_notification_bounds: Optional[tuple[int, int, int, int]] = None
    last_notification_taskbar: Optional[int] = None
    last_notification_taskbar_bounds: Optional[tuple[int, int, int, int]] = None
    overlay_hidden: bool = False
    compact_countdowns: bool = False
    shutting_down: bool = False
    session_ending: bool = False
    flyout_hits: tuple[tuple[int, int, int, int, str], ...] = ()
    flyout_hover: str = ""


@dataclass(frozen=True, slots=True)
class RenderSegment:
    text: str
    color: int
    gap_after: int = 0
    size: int = 0
    weight: int = FW_BOLD
    dot: int = 0


@dataclass(frozen=True, slots=True)
class TaskbarColumn:
    name: str
    name_color: tuple[int, int, int]
    lines: tuple[str, ...]


TASKBAR_PROVIDER_GAP = 16
TASKBAR_ROW_FONT_SIZE = 12.2


_runtime: Optional[_Runtime] = None
_wndproc_ref: Optional[WNDPROC] = None
_window_class_registered = False
_flyout_class_registered = False
_winevent_proc: Optional[WINEVENTPROC] = None
_winevent_hook: Optional[HANDLE] = None
_reorder_winevent_hook: Optional[HANDLE] = None
_background_brush: Optional[HANDLE] = None
_overlay_color_key = COLORKEY_RGB
_font_cache = FontCache()


ERROR_CLASS_ALREADY_EXISTS = 1410
DWMWA_EXTENDED_FRAME_BOUNDS = 9
MONITOR_DEFAULTTONULL = 0
DESKTOP_SHELL_CLASSES = frozenset({"Progman", "WorkerW"})
SHELL_PROCESS_NAMES = frozenset(
    {
        "explorer.exe",
        "searchhost.exe",
        "searchapp.exe",
        "startmenuexperiencehost.exe",
        "shellexperiencehost.exe",
    }
)


def request_close() -> None:
    """Ask the UI thread to close; safe to call from the tray thread."""
    if _runtime is not None and _runtime.hwnd:
        u32.PostMessageW(_runtime.hwnd, WM_CLOSE, 0, 0)
    else:
        u32.PostQuitMessage(0)



def _right_aligned_start(client_width: int, content_width: int) -> int:
    """Keep taskbar text visually aligned to the right edge with a 12 px margin."""
    if client_width <= 0:
        return 0
    return max(10, client_width - content_width - 12)


def _render_segments(
    view: TrackerView,
    provider_styles: dict[str, dict[str, object]],
    include_countdown: bool = True,
    taskbar_window_map: Optional[dict[str, tuple[str, ...]]] = None,
) -> tuple[RenderSegment, ...]:
    window_map = taskbar_window_map or {}
    visible = tuple(
        provider for provider in view.providers if provider.provider_id not in HIDDEN_PROVIDER_IDS
    )
    if not visible:
        return (
            RenderSegment(
                "Q-Tracker — waiting for data",
                COLOR_TEXT_SECONDARY,
                size=16,
                weight=FW_NORMAL,
            ),
        )

    segments: list[RenderSegment] = []
    for provider_index, provider in enumerate(visible):
        has_next_provider = provider_index < len(visible) - 1
        style = provider_styles.get(provider.provider_id, {})
        display_name = str(style.get("display_name") or provider.display_name or provider.provider_id.title())
        accent = rgb(style.get("color", "#7C93E8"))
        segments.append(
            RenderSegment(
                display_name,
                accent,
                6,
                size=18,
                weight=FW_NORMAL,
                dot=accent,
            )
        )
        if provider.indicator:
            indicator_color = COLOR_STALE if provider.status == "stale" else COLOR_ERROR
            segments.append(
                RenderSegment(provider.indicator, indicator_color, 5, size=15, weight=FW_NORMAL)
            )

        windows = taskbar_windows(provider, preferred_ids=window_map.get(provider.provider_id))
        if not windows:
            spend = billing_spend_text(provider.billing)
            segments.append(
                RenderSegment(
                    spend or "—",
                    COLOR_TEXT_PRIMARY if spend else COLOR_TEXT_SECONDARY,
                    10 if has_next_provider else 0,
                    size=18,
                    weight=FW_NORMAL,
                )
            )
        for window_index, window in enumerate(windows):
            has_next_window = window_index < len(windows) - 1
            quota_color = (
                COLOR_ERROR
                if window.severity == "critical"
                else COLOR_STALE
                if window.severity == "warning"
                else COLOR_TEXT_PRIMARY
            )
            tail_gap = 6 if has_next_window else 10 if has_next_provider else 0
            # Show the reset countdown only when the quota is low enough to matter.
            countdown = (
                countdown_suffix(window.reset_in)
                if include_countdown and window.severity != "normal"
                else ""
            )
            segments.append(
                RenderSegment(
                    f"{window.remaining_percent:.0f}%",
                    quota_color,
                    3,
                    size=20,
                    weight=FW_NORMAL,
                )
            )
            segments.append(
                RenderSegment(
                    window.short_label,
                    COLOR_TEXT_TERTIARY,
                    4 if countdown else tail_gap,
                    size=13,
                    weight=FW_NORMAL,
                )
            )
            if countdown:
                segments.append(
                    RenderSegment(
                        countdown,
                        COLOR_TEXT_TERTIARY,
                        tail_gap,
                        size=13,
                        weight=FW_NORMAL,
                    )
                )
            if has_next_window:
                segments.append(
                    RenderSegment("·", COLOR_DIVIDER, 6, size=13, weight=FW_NORMAL)
                )
        if has_next_provider:
            segments.append(
                RenderSegment("│", COLOR_DIVIDER, 10, size=13, weight=FW_NORMAL)
            )
    return tuple(segments)


def _taskbar_overlay_position(
    taskbar_bounds: tuple[int, int, int, int],
    configured_width: int,
    notification_bounds: Optional[tuple[int, int, int, int]] = None,
    desired_width: Optional[int] = None,
    primary_bounds: Optional[tuple[int, int, int, int]] = None,
    side: str = "right",
) -> Optional[tuple[int, int, int, int]]:
    left, top, right, bottom = taskbar_bounds
    taskbar_width = right - left
    taskbar_height = bottom - top
    if taskbar_width <= 0 or taskbar_height <= 0:
        return None
    width = taskbar_overlay_width(configured_width, taskbar_width)
    if desired_width is not None and desired_width > 0:
        ceiling = min(MAX_AUTO_WIDTH, max(taskbar_width - 300, MIN_AUTO_WIDTH))
        width = max(MIN_AUTO_WIDTH, min(int(desired_width), ceiling))
    if taskbar_width >= taskbar_height:
        safe_right = right - TASKBAR_RIGHT_RESERVE
        notification_gap = TASKBAR_NOTIFICATION_GAP
        if notification_bounds is not None:
            notification_left, notification_top, notification_right, notification_bottom = notification_bounds
            overlaps_taskbar = notification_top < bottom and notification_bottom > top
            inside_taskbar = (
                left + notification_gap <= notification_left < right
                and notification_right <= right
                and notification_left < notification_right
            )
            if overlaps_taskbar and inside_taskbar:
                safe_right = notification_left - notification_gap
        safe_right = min(right, safe_right)
        safe_left = left + TASKBAR_LEFT_MARGIN
        regions: list[tuple[int, int]] = []
        if primary_bounds is not None:
            primary_left, primary_top, primary_right, primary_bottom = primary_bounds
            overlaps_taskbar = primary_top < bottom and primary_bottom > top
            inside_taskbar = (
                left <= primary_left < right
                and left < primary_right <= right
                and primary_left < primary_right
            )
            if overlaps_taskbar and inside_taskbar:
                right_region_left = primary_right + TASKBAR_PRIMARY_GAP
                left_region_right = primary_left - TASKBAR_PRIMARY_GAP
                if right_region_left < safe_right:
                    regions.append((right_region_left, safe_right))
                if safe_left < left_region_right:
                    regions.append((safe_left, left_region_right))
        if not regions:
            regions.append((safe_left, safe_right))

        full_width_regions = [region for region in regions if region[1] - region[0] >= width]
        if full_width_regions:
            if side == "left":
                region_left, region_right = min(full_width_regions, key=lambda region: region[0])
            else:
                region_left, region_right = max(full_width_regions, key=lambda region: region[1])
        else:
            region_left, region_right = max(regions, key=lambda region: region[1] - region[0])
        available_width = max(1, region_right - region_left)
        width = min(width, available_width)
        x = region_left if side == "left" else region_right - width
        return x, top, width, taskbar_height
    width = taskbar_width
    height = min(180, max(60, taskbar_height - 150))
    return left, bottom - height - 100, width, height


def _taskbar_notification_client_bounds(
    taskbar: HWND,
    screen_bounds: tuple[int, int, int, int],
) -> Optional[tuple[int, int, int, int]]:
    """Convert a notification-area rectangle from screen to taskbar space."""
    screen_to_client = getattr(u32, "ScreenToClient", None)
    if screen_to_client is None:
        return None
    top_left = wintypes.POINT(screen_bounds[0], screen_bounds[1])
    bottom_right = wintypes.POINT(screen_bounds[2], screen_bounds[3])
    try:
        if not screen_to_client(taskbar, ctypes.byref(top_left)):
            return None
        if not screen_to_client(taskbar, ctypes.byref(bottom_right)):
            return None
    except (AttributeError, OSError, TypeError):
        return None
    if bottom_right.x <= top_left.x or bottom_right.y <= top_left.y:
        return None
    return top_left.x, top_left.y, bottom_right.x, bottom_right.y


def _taskbar_primary_controls_bounds(
    taskbar: HWND,
) -> Optional[tuple[int, int, int, int]]:
    """Return the visible Start/task-button band in screen coordinates."""
    enum_children = getattr(u32, "EnumChildWindows", None)
    get_window_rect = getattr(u32, "GetWindowRect", None)
    is_window_visible = getattr(u32, "IsWindowVisible", None)
    if enum_children is None or get_window_rect is None:
        return None

    candidates: list[tuple[int, int, int, int]] = []

    def collect(hwnd: HWND, _data: LPARAM) -> bool:
        try:
            if _window_class_name(hwnd) not in TASKBAR_PRIMARY_CLASSES:
                return True
            if is_window_visible is not None and not is_window_visible(hwnd):
                return True
            bounds = wintypes.RECT()
            if not get_window_rect(hwnd, ctypes.byref(bounds)):
                return True
            if bounds.right <= bounds.left or bounds.bottom <= bounds.top:
                return True
            candidates.append((bounds.left, bounds.top, bounds.right, bounds.bottom))
        except (AttributeError, OSError, TypeError):
            return True
        return True

    callback = WNDENUMPROC(collect)
    try:
        enum_children(taskbar, callback, 0)
    except (AttributeError, OSError, TypeError):
        return None
    if not candidates:
        return None
    return (
        min(bounds[0] for bounds in candidates),
        min(bounds[1] for bounds in candidates),
        max(bounds[2] for bounds in candidates),
        max(bounds[3] for bounds in candidates),
    )


def _taskbar_child_position(
    taskbar: HWND,
    configured_width: int,
    desired_width: Optional[int] = None,
) -> Optional[tuple[int, int, int, int]]:
    """Return geometry in ``Shell_TrayWnd`` client coordinates.

    A child window must be positioned in its parent's client space.  Using
    the current taskbar client size also keeps the 230 px right anchor stable
    when the display resolution or taskbar DPI changes. The notification-area
    boundary is converted into the same client coordinate space before use.
    """
    get_client_rect = getattr(u32, "GetClientRect", None)
    if get_client_rect is None:
        return None
    client = wintypes.RECT()
    try:
        if not get_client_rect(taskbar, ctypes.byref(client)):
            return None
    except (AttributeError, OSError):
        return None
    taskbar_width = client.right - client.left
    taskbar_height = client.bottom - client.top
    if taskbar_width <= 0 or taskbar_height <= 0:
        return None
    notification_bounds = None
    primary_bounds = None
    if taskbar_width >= taskbar_height:
        screen_bounds = _taskbar_notification_bounds(taskbar)
        if screen_bounds is not None:
            notification_bounds = _taskbar_notification_client_bounds(taskbar, screen_bounds)
        screen_bounds = _taskbar_primary_controls_bounds(taskbar)
        if screen_bounds is not None:
            primary_bounds = _taskbar_notification_client_bounds(taskbar, screen_bounds)
    return _taskbar_overlay_position(
        (client.left, client.top, client.right, client.bottom),
        configured_width,
        notification_bounds,
        desired_width,
        primary_bounds,
    )


def _rect_covers_monitor(
    window_bounds: tuple[int, int, int, int],
    monitor_bounds: tuple[int, int, int, int],
    tolerance: int = FULLSCREEN_TOLERANCE_PX,
) -> bool:
    window_left, window_top, window_right, window_bottom = window_bounds
    monitor_left, monitor_top, monitor_right, monitor_bottom = monitor_bounds
    return (
        window_left <= monitor_left + tolerance
        and window_top <= monitor_top + tolerance
        and window_right >= monitor_right - tolerance
        and window_bottom >= monitor_bottom - tolerance
    )


def _window_bounds(hwnd: HWND) -> Optional[tuple[int, int, int, int]]:
    bounds = wintypes.RECT()
    try:
        result = dwmapi.DwmGetWindowAttribute(
            hwnd,
            DWMWA_EXTENDED_FRAME_BOUNDS,
            ctypes.byref(bounds),
            ctypes.sizeof(bounds),
        )
    except (AttributeError, OSError):
        result = -1
    if result == 0 and bounds.right > bounds.left and bounds.bottom > bounds.top:
        return bounds.left, bounds.top, bounds.right, bounds.bottom
    if not u32.GetWindowRect(hwnd, ctypes.byref(bounds)):
        return None
    if bounds.right <= bounds.left or bounds.bottom <= bounds.top:
        return None
    return bounds.left, bounds.top, bounds.right, bounds.bottom


def _monitor_for_window(
    hwnd: HWND,
) -> Optional[tuple[HANDLE, tuple[int, int, int, int]]]:
    monitor_from_window = getattr(u32, "MonitorFromWindow", None)
    get_monitor_info = getattr(u32, "GetMonitorInfoW", None)
    if monitor_from_window is None or get_monitor_info is None:
        return None
    monitor = monitor_from_window(hwnd, MONITOR_DEFAULTTONULL)
    if not monitor:
        return None
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    if not get_monitor_info(monitor, ctypes.byref(info)):
        return None
    bounds = info.rcMonitor
    if bounds.right <= bounds.left or bounds.bottom <= bounds.top:
        return None
    return monitor, (bounds.left, bounds.top, bounds.right, bounds.bottom)


def _window_class_name(hwnd: HWND) -> str:
    class_name = ctypes.create_unicode_buffer(256)
    if not u32.GetClassNameW(hwnd, class_name, len(class_name)):
        return ""
    return class_name.value


def _taskbar_notification_bounds(
    taskbar: HWND,
) -> Optional[tuple[int, int, int, int]]:
    """Return the visible Explorer notification-area rectangle in screen space."""
    enum_children = getattr(u32, "EnumChildWindows", None)
    get_window_rect = getattr(u32, "GetWindowRect", None)
    is_window_visible = getattr(u32, "IsWindowVisible", None)
    if enum_children is None or get_window_rect is None:
        return None

    candidates: list[tuple[int, int, int, int]] = []

    def collect(hwnd: HWND, _data: LPARAM) -> bool:
        try:
            if _window_class_name(hwnd) != TASKBAR_NOTIFICATION_CLASS:
                return True
            if is_window_visible is not None and not is_window_visible(hwnd):
                return True
            bounds = wintypes.RECT()
            if not get_window_rect(hwnd, ctypes.byref(bounds)):
                return True
            if bounds.right <= bounds.left or bounds.bottom <= bounds.top:
                return True
            candidates.append((bounds.left, bounds.top, bounds.right, bounds.bottom))
        except (AttributeError, OSError, TypeError):
            return True
        return True

    callback = WNDENUMPROC(collect)
    try:
        enum_children(taskbar, callback, 0)
    except (AttributeError, OSError, TypeError):
        return None
    return max(candidates, key=lambda bounds: bounds[0], default=None)


def _window_process_name(hwnd: HWND) -> str:
    get_process_id = getattr(u32, "GetWindowThreadProcessId", None)
    if get_process_id is None:
        return ""
    process_id = DWORD()
    if not get_process_id(hwnd, ctypes.byref(process_id)):
        return ""
    open_process = getattr(k32, "OpenProcess", None)
    query_name = getattr(k32, "QueryFullProcessImageNameW", None)
    close_handle = getattr(k32, "CloseHandle", None)
    if open_process is None or query_name is None or close_handle is None:
        return ""
    process = open_process(0x1000, False, process_id.value)
    if not process:
        return ""
    try:
        path = ctypes.create_unicode_buffer(32768)
        path_length = DWORD(len(path))
        if not query_name(process, 0, path, ctypes.byref(path_length)):
            return ""
        return path.value.rsplit("\\", 1)[-1].casefold()
    finally:
        close_handle(process)


def _is_windows_shell_window(hwnd: HWND) -> bool:
    return (
        _window_class_name(hwnd) in DESKTOP_SHELL_CLASSES
        or _window_process_name(hwnd).casefold() in SHELL_PROCESS_NAMES
    )


def _is_desktop_shell_window(hwnd: HWND) -> bool:
    return _is_windows_shell_window(hwnd)


def _on_win_event(
    _hook: HANDLE,
    event: int,
    _hwnd: HWND,
    _id_object: int,
    _id_child: int,
    _event_thread: int,
    _event_time: int,
) -> None:
    if event not in (EVENT_SYSTEM_FOREGROUND, EVENT_OBJECT_REORDER):
        return
    try:
        if _runtime is not None and _runtime.hwnd and not _runtime.overlay_hidden:
            _ensure_overlay_above_taskbar(_runtime.hwnd)
            post_message = getattr(u32, "PostMessageW", None)
            if post_message is not None:
                post_message(_runtime.hwnd, WM_SHELL_ZORDER_REPAIR, 0, 0)
    except Exception:
        # WinEvent callbacks must never escape into the native callback boundary.
        return


def _install_shell_event_hook() -> bool:
    global _winevent_hook, _reorder_winevent_hook, _winevent_proc
    if _winevent_hook and _reorder_winevent_hook:
        return True
    set_hook = getattr(u32, "SetWinEventHook", None)
    if set_hook is None:
        return False
    _winevent_proc = WINEVENTPROC(_on_win_event)
    foreground_hook = set_hook(
        EVENT_SYSTEM_FOREGROUND,
        EVENT_SYSTEM_FOREGROUND,
        None,
        _winevent_proc,
        0,
        0,
        WINEVENT_OUTOFCONTEXT,
    )
    if not foreground_hook:
        _winevent_proc = None
        return False
    reorder_hook = set_hook(
        EVENT_OBJECT_REORDER,
        EVENT_OBJECT_REORDER,
        None,
        _winevent_proc,
        0,
        0,
        WINEVENT_OUTOFCONTEXT,
    )
    if not reorder_hook:
        u32.UnhookWinEvent(foreground_hook)
        _winevent_proc = None
        return False
    _winevent_hook = foreground_hook
    _reorder_winevent_hook = reorder_hook
    return True


def _uninstall_shell_event_hook() -> None:
    global _winevent_hook, _reorder_winevent_hook, _winevent_proc
    if _winevent_hook:
        u32.UnhookWinEvent(_winevent_hook)
    if _reorder_winevent_hook:
        u32.UnhookWinEvent(_reorder_winevent_hook)
    _winevent_hook = None
    _reorder_winevent_hook = None
    _winevent_proc = None


def _foreground_fullscreen_on_taskbar_monitor(
    overlay_hwnd: HWND,
) -> Optional[bool]:
    foreground = u32.GetForegroundWindow()
    if not foreground:
        return None
    taskbar = u32.FindWindowW("Shell_TrayWnd", None)
    if not taskbar:
        return None
    if foreground == overlay_hwnd or foreground == taskbar:
        return False
    if _is_desktop_shell_window(foreground):
        return False
    if not u32.IsWindowVisible(foreground) or u32.IsIconic(foreground):
        return False
    foreground_monitor = _monitor_for_window(foreground)
    taskbar_monitor = _monitor_for_window(taskbar)
    if foreground_monitor is None or taskbar_monitor is None:
        return None
    if foreground_monitor[0] != taskbar_monitor[0]:
        return False
    foreground_bounds = _window_bounds(foreground)
    if foreground_bounds is None:
        return None
    return _rect_covers_monitor(foreground_bounds, foreground_monitor[1])


def _taskbar_visible() -> bool:
    taskbar = u32.FindWindowW("Shell_TrayWnd", None)
    return bool(taskbar and u32.IsWindowVisible(taskbar))


def _ensure_overlay_above_taskbar(hwnd: HWND) -> bool:
    if not hwnd:
        return False
    taskbar = u32.FindWindowW("Shell_TrayWnd", None)
    if not taskbar or not u32.IsWindowVisible(taskbar):
        return False
    get_parent = getattr(u32, "GetParent", None)
    if get_parent is not None and get_parent(hwnd) == taskbar:
        # GetParent returns the owner for a WS_POPUP too.  An owned top-level
        # popup is already stacked above its owner; do not treat it as a child.
        if u32.GetWindow(hwnd, GW_OWNER) == taskbar:
            return True
        if not u32.GetWindow(hwnd, GW_HWNDPREV):
            return True
        return bool(
            u32.SetWindowPos(
                hwnd,
                HWND_TOP,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            )
        )
    window_above = u32.GetWindow(hwnd, GW_HWNDPREV)
    while window_above:
        if window_above == taskbar:
            return bool(
                u32.SetWindowPos(
                    hwnd,
                    HWND_TOPMOST,
                    0,
                    0,
                    0,
                    0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
                )
            )
        window_above = u32.GetWindow(window_above, GW_HWNDPREV)
    return True


def _sync_overlay_visibility(hwnd: HWND) -> None:
    if _runtime is None or not hwnd:
        return
    if not _taskbar_visible():
        should_hide = True
    else:
        fullscreen = _foreground_fullscreen_on_taskbar_monitor(hwnd)
        if fullscreen is None:
            return
        should_hide = fullscreen
    if should_hide and not _runtime.overlay_hidden:
        u32.ShowWindow(hwnd, SW_HIDE)
        _runtime.overlay_hidden = True
    elif not should_hide and _runtime.overlay_hidden:
        _reposition(hwnd)
        u32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
        _runtime.overlay_hidden = False


def _reposition(hwnd: HWND) -> bool:
    if _runtime is None or not hwnd:
        return False
    find_window = getattr(u32, "FindWindowW", None)
    if find_window is None:
        return False
    taskbar = find_window("Shell_TrayWnd", None)
    if not taskbar:
        return False
    display = getattr(_runtime.settings, "display", {}) or {}
    configured_width = int(display.get("width", 460))
    full_needed = _content_width(include_countdown=True) + _CONTENT_MARGINS_PX
    # Calculate the native taskbar-child position from screen geometry and
    # convert it back to client coordinates before passing it to SetWindowPos.
    # Keep the last notification-area anchor when Start temporarily hides it.
    bounds = wintypes.RECT()
    get_window_rect = getattr(u32, "GetWindowRect", None)
    if get_window_rect is None or not get_window_rect(taskbar, ctypes.byref(bounds)):
        return False
    taskbar_bounds = (bounds.left, bounds.top, bounds.right, bounds.bottom)
    notification_bounds = _taskbar_notification_bounds(taskbar)
    if notification_bounds is not None:
        # Start temporarily hides TrayNotifyWnd on some shell builds.
        # Cache its last real boundary instead of falling back to a narrower
        # fixed reserve that makes the tracker slide right by ~67 pixels.
        _runtime.last_notification_bounds = notification_bounds
        _runtime.last_notification_taskbar = taskbar
        _runtime.last_notification_taskbar_bounds = taskbar_bounds
    elif (
        getattr(_runtime, "last_notification_taskbar", None) == taskbar
        and getattr(_runtime, "last_notification_taskbar_bounds", None) == taskbar_bounds
    ):
        notification_bounds = getattr(_runtime, "last_notification_bounds", None)
    side = "right" if str(display.get("taskbar_side", "right")).lower() == "right" else "left"
    position = _taskbar_overlay_position(
        taskbar_bounds,
        configured_width,
        notification_bounds=notification_bounds,
        desired_width=full_needed,
        primary_bounds=_taskbar_primary_controls_bounds(taskbar),
        side=side,
    )
    if position is None:
        logger.debug("_reposition: no valid taskbar position yet")
        return False
    # Shell taskbar repaints over free-floating windows while Start is open.
    # Render as a taskbar child, but use the cached tray boundary so the
    # position stays fixed through Start/notification-area transitions.
    position = (
        position[0] - bounds.left,
        position[1] - bounds.top,
        position[2],
        position[3],
    )
    _runtime.compact_countdowns = position[2] + 4 < full_needed
    if _runtime.last_position == position:
        return True
    x, y, width, height = position
    if not u32.SetWindowPos(
        hwnd,
        None,
        x,
        y,
        width,
        height,
        SWP_NOZORDER | SWP_NOACTIVATE,
    ):
        return False
    _runtime.last_position = position
    return True



def _display_font_settings() -> tuple[str, int]:
    display = getattr(_runtime.settings, "display", {}) if _runtime is not None else {}
    name = str(display.get("font_name") or UI_FONT_FAMILY)
    if name == UI_FONT_FAMILY and not _UI_FONT_REGISTERED:
        name = "Segoe UI Variable Text"
    return (name, int(display.get("font_size", 18)))


def _ui_font_family() -> str:
    name = _display_font_settings()[0]
    if name == "Segoe UI Variable Display":
        return "Segoe UI Variable Text"
    return name


def _segment_font(segment: RenderSegment) -> HANDLE:
    name, base_size = _display_font_settings()
    return _font_cache.get(name, segment.size or base_size, segment.weight)


def _taskbar_font(size: int = TASKBAR_FONT_SIZE) -> HANDLE:
    return _font_cache.get(
        TASKBAR_FONT_FAMILY,
        size,
        FW_NORMAL,
        CLEARTYPE_QUALITY,
    )


def _color_tuple(value: Any) -> tuple[int, int, int]:
    if isinstance(value, str):
        text = value.strip().lstrip("#")
        if len(text) == 6:
            try:
                return tuple(int(text[index : index + 2], 16) for index in (0, 2, 4))
            except ValueError:
                pass
    elif isinstance(value, (tuple, list)) and len(value) >= 3:
        try:
            return (int(value[0]), int(value[1]), int(value[2]))
        except (TypeError, ValueError):
            pass
    return (255, 255, 255)


def _utf16_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _taskbar_text_color() -> tuple[int, int, int]:
    display = getattr(_runtime.settings, "display", {}) if _runtime is not None else {}
    value = str(display.get("taskbar_text_color") or "#FFFFFF").strip().lstrip("#")
    if len(value) == 6:
        try:
            return tuple(int(value[index : index + 2], 16) for index in (0, 2, 4))
        except ValueError:
            pass
    return (255, 255, 255)


def _dwrite_text_renderer() -> Any:
    try:
        from dwrite_taskbar import get_renderer

        return get_renderer()
    except Exception:
        logger.debug("DirectWrite taskbar renderer unavailable", exc_info=True)
        return None


def _sample_taskbar_background() -> tuple[int, int, int]:
    """Median taskbar colour around the overlay, used for AA and the colour key."""
    fallback = (47, 40, 36)
    if _runtime is None or not _runtime.hwnd:
        return fallback
    rect = wintypes.RECT()
    get_rect = getattr(u32, "GetWindowRect", None)
    if get_rect is None or not get_rect(_runtime.hwnd, ctypes.byref(rect)):
        return fallback
    hdc = u32.GetDC(None)
    if not hdc:
        return fallback
    try:
        screen_width = int(u32.GetSystemMetrics(0))
        y = rect.top + 8
        colors: list[tuple[int, int, int]] = []
        start = max(0, rect.left - 300)
        end = min(screen_width, rect.right + 300)
        for x in range(start, end, 16):
            if rect.left <= x <= rect.right:
                continue
            color = int(g32.GetPixel(hdc, x, y))
            if color == 0xFFFFFFFF:
                continue
            red, green, blue = color & 0xFF, (color >> 8) & 0xFF, (color >> 16) & 0xFF
            if max(red, green, blue) <= 140:
                colors.append((red, green, blue))
        if not colors:
            return fallback
        colors.sort()
        return colors[len(colors) // 2]
    finally:
        u32.ReleaseDC(None, hdc)


def _set_overlay_color_key(hwnd: HWND, color: int) -> None:
    global _overlay_color_key
    if int(color) == int(_overlay_color_key):
        return
    set_layered = getattr(u32, "SetLayeredWindowAttributes", None)
    if set_layered is None:
        return
    try:
        if set_layered(hwnd, int(color), 0, LWA_COLORKEY):
            _overlay_color_key = int(color)
    except (OSError, TypeError, ValueError):
        logger.debug("Could not update the overlay colour key", exc_info=True)


def _measure_text(hdc: HDC, text: str) -> int:
    size = wintypes.SIZE()
    g32.GetTextExtentPoint32W(hdc, text, len(text), ctypes.byref(size))
    return size.cx


def _segment_width(hdc: HDC, segment: RenderSegment) -> int:
    font = _segment_font(segment)
    old_font = g32.SelectObject(hdc, font)
    try:
        width = _measure_text(hdc, segment.text)
    finally:
        g32.SelectObject(hdc, old_font)
    if segment.dot:
        width += DOT_DIAMETER + DOT_GAP
    return width


def _draw_status_dot(hdc: HDC, color: int, x: int, height: int) -> None:
    top = max(0, (height - DOT_DIAMETER) // 2)
    brush = g32.CreateSolidBrush(color)
    pen = g32.CreatePen(0, 1, color)
    old_brush = g32.SelectObject(hdc, brush)
    old_pen = g32.SelectObject(hdc, pen)
    g32.RoundRect(
        hdc,
        x,
        top,
        x + DOT_DIAMETER,
        top + DOT_DIAMETER,
        DOT_DIAMETER,
        DOT_DIAMETER,
    )
    g32.SelectObject(hdc, old_brush)
    g32.SelectObject(hdc, old_pen)
    g32.DeleteObject(brush)
    g32.DeleteObject(pen)


_CONTENT_MARGINS_PX = 24


def _taskbar_window_map() -> dict[str, tuple[str, ...]]:
    """Read validated per-provider taskbar window preferences from settings."""
    if _runtime is None:
        return {}
    display = getattr(_runtime.settings, "display", {}) or {}
    mapping = display.get("taskbar_windows")
    return mapping if isinstance(mapping, dict) else {}


def _taskbar_provider_column(
    provider: Any,
    provider_styles: dict[str, dict[str, Any]],
    taskbar_window_map: dict[str, tuple[str, ...]],
) -> TaskbarColumn:
    style = provider_styles.get(provider.provider_id, {})
    name = str(style.get("display_name") or provider.display_name or provider.provider_id.title())
    accent = _color_tuple(style.get("color", "#E8C98C"))
    if provider.indicator:
        name = f"{name} {provider.indicator}"
    windows = taskbar_windows(
        provider, preferred_ids=taskbar_window_map.get(provider.provider_id)
    )
    if windows:
        lines = tuple(
            f"{window.short_label.removeprefix('Gem ') if provider.provider_id == 'agy' else window.short_label} {window.remaining_percent:.0f}%"
            for window in windows
        )
    else:
        spend = billing_spend_text(provider.billing)
        lines = (spend or "—",)
    return TaskbarColumn(name, accent, lines)


def _provider_urgency(provider: Any) -> float:
    """Lower is more urgent: errors first, then the lowest remaining window."""
    if provider.status not in ("ok", ""):
        return -1.0
    values = [window.remaining_percent for window in provider.windows]
    return min(values) if values else 100.0


def _render_taskbar_columns(
    view: TrackerView,
    provider_styles: dict[str, dict[str, Any]],
    taskbar_window_map: Optional[dict[str, tuple[str, ...]]] = None,
    max_providers: int = 3,
) -> tuple[TaskbarColumn, ...]:
    """Select the providers and quota details for the taskbar row."""
    visible = tuple(
        provider for provider in view.providers if provider.provider_id not in HIDDEN_PROVIDER_IDS
    )
    if not visible:
        return (TaskbarColumn("Q-Tracker", (255, 255, 255), ("waiting for data",)),)
    limit = max(1, min(3, int(max_providers)))
    if len(visible) > limit:
        ranked = sorted(
            visible,
            key=lambda provider: (
                _provider_urgency(provider),
                TASKBAR_PROVIDER_PRIORITY.get(provider.provider_id, 5),
            ),
        )
        keep = {provider.provider_id for provider in ranked[:limit]}
        visible = tuple(provider for provider in visible if provider.provider_id in keep)
    window_map = taskbar_window_map or {}
    return tuple(
        _taskbar_provider_column(provider, provider_styles, window_map)
        for provider in visible
    )


def _measure_taskbar_text(text: str, font_size: float) -> int:
    renderer = _dwrite_text_renderer()
    if renderer is not None:
        try:
            return renderer.measure((text,), font_size=font_size)
        except Exception:
            logger.exception("DirectWrite taskbar measurement failed")
    hdc = u32.GetDC(None)
    if not hdc:
        return 0
    try:
        font = _taskbar_font(-int(round(font_size)))
        old_font = g32.SelectObject(hdc, font)
        try:
            return _measure_text(hdc, text)
        finally:
            g32.SelectObject(hdc, old_font)
    finally:
        u32.ReleaseDC(None, hdc)


def _taskbar_row_layout(
    columns: tuple[TaskbarColumn, ...],
    available_width: Optional[int] = None,
) -> tuple[tuple[tuple[str, int], ...], int]:
    """Measure the row, keeping provider names visible when taskbar space is tight."""
    max_details = max((len(column.lines) for column in columns), default=0)
    for detail_count in range(max_details, -1, -1):
        texts = tuple(
            "  ".join((column.name, " · ".join(column.lines[:detail_count])))
            if detail_count and column.lines else column.name
            for column in columns
        )
        items_list = []
        for index, (column, text) in enumerate(zip(columns, texts)):
            pair = columns[(index // 2) * 2:(index // 2) * 2 + 2]
            name_width = max(_measure_taskbar_text(item.name, TASKBAR_ROW_FONT_SIZE) for item in pair)
            details = text[len(column.name):].strip()
            detail_width = _measure_taskbar_text(details, TASKBAR_ROW_FONT_SIZE) if details else 0
            items_list.append((text, name_width + (10 + detail_width if details else 0) + 2))
        items = tuple(items_list)
        column_widths = [max(width for _, width in items[index:index + 2]) for index in range(0, len(items), 2)]
        total_width = sum(column_widths) + TASKBAR_PROVIDER_GAP * max(0, len(column_widths) - 1)
        if available_width is None or total_width <= available_width:
            return items, total_width
    return items, total_width


def _taskbar_row_blocks(
    columns: tuple[TaskbarColumn, ...], width: int, height: int, side: str
) -> tuple[tuple[str, tuple[tuple[int, int, tuple[int, int, int]], ...], int, int, int], ...]:
    items, total_width = _taskbar_row_layout(columns, width - _CONTENT_MARGINS_PX)
    x = (
        TASKBAR_RIGHT_MARGIN
        if side == "left"
        else max(1, width - TASKBAR_RIGHT_MARGIN - total_width)
    )
    row_count = min(2, len(columns))
    top = max(0, (height - row_count * TASKBAR_LINE_HEIGHT) // 2)
    blocks = []
    for index, (column, (text, item_width)) in enumerate(zip(columns, items)):
        y = top + (index % 2) * TASKBAR_LINE_HEIGHT
        name_range = (0, _utf16_length(column.name), column.name_color)
        pair = columns[(index // 2) * 2:(index // 2) * 2 + 2]
        name_width = max(_measure_taskbar_text(item.name, TASKBAR_ROW_FONT_SIZE) for item in pair)
        blocks.append((column.name, (name_range,), x, y, name_width + 2))
        details = text[len(column.name):].strip()
        if details:
            blocks.append((details, (), x + name_width + 10, y, item_width - name_width - 10))
        if index % 2 == 1:
            x += max(items[index - 1][1], item_width) + TASKBAR_PROVIDER_GAP
    return tuple(blocks)


def _content_width(include_countdown: bool = True) -> int:
    """Preferred width of the taskbar row (0 when no view)."""
    if _runtime is None:
        return 0
    display = getattr(_runtime.settings, "display", {}) or {}
    columns = _render_taskbar_columns(
        _runtime.view,
        getattr(_runtime.settings, "provider_styles", {}),
        taskbar_window_map=_taskbar_window_map(),
        max_providers=int(display.get("taskbar_max_providers", 3)),
    )
    _items, total_width = _taskbar_row_layout(columns)
    return total_width


def _draw_text(hdc: HDC, text: str, x: int, height: int) -> None:
    rectangle = wintypes.RECT(x, 0, x + 600, height)
    u32.DrawTextW(hdc, text, -1, ctypes.byref(rectangle), DT_SINGLELINE | DT_VCENTER | DT_LEFT | DT_NOCLIP)


def _paint(hwnd: HWND) -> None:
    if _runtime is None:
        return
    paint = PAINTSTRUCT()
    hdc = u32.BeginPaint(hwnd, ctypes.byref(paint))
    if not hdc:
        return
    rectangle = wintypes.RECT()
    u32.GetClientRect(hwnd, ctypes.byref(rectangle))
    width, height = max(1, rectangle.right), max(1, rectangle.bottom)
    memory_dc = g32.CreateCompatibleDC(hdc)
    bitmap = g32.CreateCompatibleBitmap(hdc, width, height)
    old_bitmap = g32.SelectObject(memory_dc, bitmap)
    brush = g32.CreateSolidBrush(COLORKEY_RGB)
    u32.FillRect(memory_dc, ctypes.byref(rectangle), brush)
    g32.DeleteObject(brush)
    g32.SetBkMode(memory_dc, BK_TRANSPARENT)

    columns = _render_taskbar_columns(
        _runtime.view,
        _runtime.settings.provider_styles,
        taskbar_window_map=_taskbar_window_map(),
        max_providers=int(_runtime.settings.display.get("taskbar_max_providers", 3)),
    )
    side = str(_runtime.settings.display.get("taskbar_side", "right")).lower()
    blocks = _taskbar_row_blocks(columns, width, height, side)

    background = _sample_taskbar_background()
    background_brush = g32.CreateSolidBrush(rgb(background))
    u32.FillRect(memory_dc, ctypes.byref(rectangle), background_brush)
    g32.DeleteObject(background_brush)
    text_color = _taskbar_text_color()
    renderer = _dwrite_text_renderer()
    drawn = False
    if renderer is not None:
        try:
            drawn = bool(
                renderer.render_blocks(
                    memory_dc,
                    blocks,
                    width,
                    height,
                    background,
                    text_color=text_color,
                    line_height=float(TASKBAR_LINE_HEIGHT),
                    font_size=TASKBAR_ROW_FONT_SIZE,
                )
            )
        except Exception:
            logger.exception("DirectWrite taskbar paint failed")
    if drawn:
        _set_overlay_color_key(hwnd, rgb(background))
    else:
        font = _taskbar_font(-int(round(TASKBAR_ROW_FONT_SIZE)))
        old_font = g32.SelectObject(memory_dc, font)
        base_color = rgb(text_color)
        text_right = max(1, width - TASKBAR_RIGHT_MARGIN)
        for text, ranges, block_x, block_y, block_width in blocks:
            right = min(text_right, block_x + block_width)
            if block_x >= right:
                break
            block_rect = wintypes.RECT(
                block_x, block_y, right, block_y + TASKBAR_LINE_HEIGHT
            )
            flags = DT_SINGLELINE | DT_VCENTER | DT_LEFT | DT_NOPREFIX
            g32.SetTextColor(memory_dc, rgb(ranges[0][2]) if ranges else base_color)
            u32.DrawTextW(memory_dc, text, -1, ctypes.byref(block_rect), flags)
        g32.SelectObject(memory_dc, old_font)
        _set_overlay_color_key(hwnd, rgb(background))

    g32.BitBlt(hdc, 0, 0, width, height, memory_dc, 0, 0, 0x00CC0020)
    g32.SelectObject(memory_dc, old_bitmap)
    g32.DeleteObject(bitmap)
    g32.DeleteDC(memory_dc)
    u32.EndPaint(hwnd, ctypes.byref(paint))


def _toggle_startup() -> None:
    from dataclasses import replace

    from app_paths import build_startup_command
    from reliability import apply_autostart

    try:
        enabled = _startup_state()
        new_state = not enabled
        apply_autostart(new_state, build_startup_command())
        if _runtime is not None:
            updated = replace(_runtime.settings, auto_start=new_state)
            updated.save()
            _runtime.settings = updated
    except Exception:
        logger.exception("Could not toggle Windows startup")


def _run_command(action: str) -> None:
    """Run one dashboard/menu command from either surface."""
    if _runtime is None or not action:
        return
    if action == "refresh":
        _runtime.on_refresh()
        return
    if action == "configure_openai":
        from openai_credentials import configure_gui

        try:
            saved = configure_gui()
        except Exception:
            logger.exception("OpenAI credential dialog failed")
            return
        if saved:
            _runtime.on_refresh()
        return
    if action == "billing_page":
        import webbrowser

        try:
            webbrowser.open(OPENAI_BILLING_URL)
        except Exception:
            logger.warning("Could not open the OpenAI billing page")
        return
    if action == "opencode_usage":
        import webbrowser

        try:
            webbrowser.open(OPENCODE_CONSOLE_URL)
        except Exception:
            logger.warning("Could not open the OpenCode Console")
        return
    if action == "startup":
        _toggle_startup()
        return
    if action == "exit" and _runtime.hwnd:
        u32.PostMessageW(_runtime.hwnd, WM_CLOSE, 0, 0)


def _show_menu(hwnd: HWND) -> None:
    if _runtime is None:
        return
    from startup import is_startup_enabled

    menu = u32.CreatePopupMenu()
    command_map: dict[int, str] = {}
    try:
        for menu_id, (action, label) in enumerate(FLYOUT_ACTIONS, start=2):
            flags = MF_STRING
            if action == "startup" and is_startup_enabled():
                flags |= MF_CHECKED
            u32.AppendMenuW(menu, flags, menu_id, label)
            command_map[menu_id] = action
        u32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        for detail in context_detail_lines(_runtime.view):
            u32.AppendMenuW(menu, MF_STRING | MF_GRAYED, 0, detail[:160])
        point = wintypes.POINT()
        u32.GetCursorPos(ctypes.byref(point))
        u32.SetForegroundWindow(hwnd)
        command = u32.TrackPopupMenu(menu, TPM_RETURNCMD, point.x, point.y, 0, hwnd, None)
    finally:
        u32.DestroyMenu(menu)
    _run_command(command_map.get(int(command or 0), ""))


def _handle_to_int(handle: Any) -> int:
    if isinstance(handle, int):
        return handle
    if hasattr(handle, "value") and handle.value is not None:
        return handle.value
    return 0


@dataclass(frozen=True)
class FlyoutLine:
    text: str
    color: int
    is_bold: bool = False
    is_header: bool = False
    is_highlighted: bool = False
    extra_gap_before: int = 0
    action: str = ""
    is_subheader: bool = False
    is_divider: bool = False
    badge: str = ""
    badge_color: int = 0
    status_color: int = 0
    icon: str = ""
    tone: str = ""
    indent: int = 0


def _startup_state() -> bool:
    """Current auto-start preference, read when the dashboard is drawn."""
    if _runtime is not None:
        value = getattr(_runtime.settings, "auto_start", None)
        if value is not None:
            return bool(value)
    try:
        from startup import is_startup_enabled

        return bool(is_startup_enabled())
    except Exception:
        return False


def _flyout_action_lines(startup_enabled: bool) -> tuple[FlyoutLine, ...]:
    """The right-click commands, reachable directly inside the dashboard."""
    lines = [
        FlyoutLine(
            "Actions",
            COLOR_TEXT_SECONDARY,
            is_bold=True,
            extra_gap_before=14,
        )
    ]
    for action, label in FLYOUT_ACTIONS:
        text = f"Start with Windows: {'On' if startup_enabled else 'Off'}" if action == "startup" else label
        lines.append(
            FlyoutLine(
                text,
                COLOR_TEXT_PRIMARY,
                action=action,
                extra_gap_before=2,
                icon=FLYOUT_ACTION_ICONS.get(action, ""),
                tone=FLYOUT_ACTION_TONES.get(action, ""),
            )
        )
    return tuple(lines)


def _build_flyout_lines(
    view: TrackerView,
    provider_styles: dict[str, dict[str, Any]],
    startup_enabled: Optional[bool] = None,
) -> tuple[FlyoutLine, ...]:
    # Keep the hierarchy close to Windows 11 shell flyouts: a strong row label
    # followed by quieter detail rows, without decorative bullets.
    visible = tuple(
        provider for provider in view.providers if provider.provider_id not in HIDDEN_PROVIDER_IDS
    )
    age_text = next((provider.age_text for provider in visible if provider.age_text), "")
    lines: list[FlyoutLine] = [
        FlyoutLine("Q-Tracker", COLOR_TEXT_PRIMARY, is_header=True),
        FlyoutLine(
            f"Updated {age_text}" if age_text else "Quotas & reset times",
            COLOR_TEXT_SECONDARY,
            is_subheader=True,
        ),
    ]
    if not visible:
        lines.append(
            FlyoutLine(
                "Waiting for provider quota data...",
                COLOR_TEXT_SECONDARY,
                extra_gap_before=6,
            )
        )
    else:
        for idx, provider in enumerate(visible):
            style = provider_styles.get(provider.provider_id, {})
            color = rgb(style.get("color", "#F4EDE1"))
            name = str(style.get("display_name") or provider.display_name or provider.provider_id.title())
            status_suffix = ""
            if provider.status == "stale":
                status_suffix = " (stale)"
            elif provider.status not in ("ok", ""):
                status_suffix = f" ({provider.status})"
            if idx > 0:
                lines.append(FlyoutLine("", COLOR_DIVIDER, is_divider=True))
            status_color = (
                COLOR_STALE
                if provider.status == "stale"
                else COLOR_ERROR
                if provider.status not in ("ok", "")
                else COLOR_OK
            )
            lines.append(
                FlyoutLine(
                    f"{name}{status_suffix}",
                    color,
                    is_bold=True,
                    extra_gap_before=2,
                    badge=str(style.get("icon") or name[:1] or "?"),
                    badge_color=color,
                    status_color=status_color,
                )
            )
            billing_lines = openai_billing_lines(provider)
            if provider.windows:
                for window in provider.windows:
                    detail = _format_window_reset_detail(window)
                    imminent = is_reset_imminent(window.reset_in)
                    lines.append(
                        FlyoutLine(
                            f"{window.label}: {window.remaining_percent:.0f}% left · {detail}",
                            COLOR_STALE if imminent else COLOR_TEXT_PRIMARY,
                            is_bold=imminent,
                            is_highlighted=imminent,
                        )
                    )
            elif not billing_lines:
                lines.append(FlyoutLine("No active quota windows", COLOR_TEXT_SECONDARY))
            for detail in billing_lines:
                lines.append(FlyoutLine(detail, COLOR_TEXT_PRIMARY))
    lines.extend(
        _flyout_action_lines(_startup_state() if startup_enabled is None else startup_enabled)
    )
    return tuple(lines)


def _flyout_line_height(line: FlyoutLine) -> int:
    if line.is_divider:
        return 11
    if line.action:
        return FLYOUT_ACTION_HEIGHT
    if line.is_header:
        return 32
    if line.is_subheader:
        return 22
    if line.is_bold:
        return 28
    return 26


def _flyout_layout(
    lines: tuple[FlyoutLine, ...],
    width: int,
) -> tuple[tuple[int, int, int, int, FlyoutLine], ...]:
    """Row rectangles shared by the painter and the click hit-test."""
    rows = []
    y = 16
    for index, line in enumerate(lines):
        y += line.extra_gap_before
        height = _flyout_line_height(line)
        rows.append((22, y, max(22, width - 22), y + height, line))
        y += height
    return tuple(rows)


def _measure_flyout_size(lines: tuple[FlyoutLine, ...]) -> tuple[int, int]:
    hdc = u32.GetDC(None)
    if not hdc:
        return 440, 210
    try:
        title_font = _font_cache.get(_ui_font_family(), 19, FW_BOLD)
        sub_font = _font_cache.get(_ui_font_family(), 15, FW_NORMAL)
        bold_font = _font_cache.get(_ui_font_family(), 17, FW_SEMIBOLD)
        normal_font = _font_cache.get(_ui_font_family(), 16, FW_NORMAL)
        action_font = _font_cache.get(_ui_font_family(), 16, FW_SEMIBOLD)
        max_w = 310
        total_h = 32
        for line in lines:
            if line.is_subheader:
                font = sub_font
            elif line.action:
                font = action_font
            elif line.is_header:
                font = title_font
            elif line.is_bold:
                font = bold_font
            else:
                font = normal_font
            line_height = _flyout_line_height(line)
            if line.is_divider:
                text_width = 0
            else:
                old_font = g32.SelectObject(hdc, font)
                size = wintypes.SIZE()
                g32.GetTextExtentPoint32W(hdc, line.text, len(line.text), ctypes.byref(size))
                g32.SelectObject(hdc, old_font)
                text_width = size.cx + line.indent
                if line.badge or (line.action and line.icon):
                    text_width += FLYOUT_ACTION_ICON_INDENT
            if text_width > max_w:
                max_w = text_width
            total_h += line_height + line.extra_gap_before
        width = min(620, max(360, max_w + 48))
        height = total_h
        return width, height
    finally:
        u32.ReleaseDC(None, hdc)


def _fill_rounded_rect(
    hdc: HDC,
    left: int,
    top: int,
    right: int,
    bottom: int,
    radius: int,
    fill: int,
    border: Optional[int] = None,
) -> None:
    brush = g32.CreateSolidBrush(fill)
    pen = g32.CreatePen(0, 1, fill if border is None else border)
    old_brush = g32.SelectObject(hdc, brush)
    old_pen = g32.SelectObject(hdc, pen)
    g32.RoundRect(hdc, left, top, right, bottom, radius, radius)
    g32.SelectObject(hdc, old_brush)
    g32.SelectObject(hdc, old_pen)
    g32.DeleteObject(brush)
    g32.DeleteObject(pen)


def _paint_flyout(hwnd: HWND) -> None:
    if _runtime is None:
        return
    paint = PAINTSTRUCT()
    hdc = u32.BeginPaint(hwnd, ctypes.byref(paint))
    if not hdc:
        return
    rectangle = wintypes.RECT()
    u32.GetClientRect(hwnd, ctypes.byref(rectangle))
    width = max(1, rectangle.right - rectangle.left)
    height = max(1, rectangle.bottom - rectangle.top)

    memory_dc = g32.CreateCompatibleDC(hdc)
    bitmap = g32.CreateCompatibleBitmap(hdc, width, height)
    old_bitmap = g32.SelectObject(memory_dc, bitmap)

    # Windows 11 shell-like dark card. The popup itself is globally
    # translucent and additionally asks DWM for an acrylic backdrop.
    _fill_rounded_rect(
        memory_dc,
        0,
        0,
        width,
        height,
        FLYOUT_CORNER_RADIUS,
        COLOR_SURFACE,
        COLOR_SURFACE_BORDER,
    )
    highlight_brush = g32.CreateSolidBrush(_blend(rgb("#FFFFFF"), COLOR_SURFACE_BORDER, 0.20))
    highlight = wintypes.RECT(
        FLYOUT_CORNER_RADIUS,
        1,
        max(FLYOUT_CORNER_RADIUS + 1, width - FLYOUT_CORNER_RADIUS),
        2,
    )
    u32.FillRect(memory_dc, ctypes.byref(highlight), highlight_brush)
    g32.DeleteObject(highlight_brush)

    g32.SetBkMode(memory_dc, BK_TRANSPARENT)

    title_font = _font_cache.get(_ui_font_family(), 19, FW_BOLD)
    sub_font = _font_cache.get(_ui_font_family(), 15, FW_NORMAL)
    bold_font = _font_cache.get(_ui_font_family(), 17, FW_SEMIBOLD)
    normal_font = _font_cache.get(_ui_font_family(), 16, FW_NORMAL)
    action_font = _font_cache.get(_ui_font_family(), 16, FW_SEMIBOLD)
    badge_font = _font_cache.get(_ui_font_family(), 11, FW_BOLD)
    icon_font = _font_cache.get("Segoe Fluent Icons", 15, FW_NORMAL)

    lines = _build_flyout_lines(_runtime.view, getattr(_runtime.settings, "provider_styles", {}))
    rows = _flyout_layout(lines, width)
    hits: list[tuple[int, int, int, int, str]] = []

    for left, top, right, bottom, line in rows:
        if line.is_divider:
            divider_y = top + (bottom - top) // 2
            divider_brush = g32.CreateSolidBrush(COLOR_DIVIDER)
            divider_rect = wintypes.RECT(left + 4, divider_y, right - 4, divider_y + 1)
            u32.FillRect(memory_dc, ctypes.byref(divider_rect), divider_brush)
            g32.DeleteObject(divider_brush)
            continue

        if line.is_highlighted:
            _fill_rounded_rect(
                memory_dc,
                left - 6,
                top - 2,
                right + 6,
                bottom + 2,
                8,
                _blend(COLOR_STALE, COLOR_SURFACE, 0.18),
                _blend(COLOR_STALE, COLOR_SURFACE, 0.38),
            )

        if line.action:
            hovered = getattr(_runtime, "flyout_hover", "") == line.action
            chip = wintypes.RECT(
                left - FLYOUT_ACTION_INSET + 8,
                top + 2,
                right + FLYOUT_ACTION_INSET - 8,
                bottom - 2,
            )
            if line.tone == "primary":
                fill = COLOR_ACTION_PRIMARY_HOVER if hovered else COLOR_ACTION_PRIMARY
                border = fill
                text_color = COLOR_ACTION_PRIMARY_TEXT
            elif line.tone == "danger":
                fill = COLOR_DANGER_BG_HOVER if hovered else COLOR_ACTION_BG
                border = COLOR_DANGER if hovered else COLOR_DANGER_BORDER
                text_color = COLOR_DANGER
            else:
                fill = COLOR_ACTION_BG_HOVER if hovered else COLOR_ACTION_BG
                border = COLOR_ACTION_BORDER_HOVER if hovered else COLOR_ACTION_BORDER
                text_color = COLOR_TEXT_PRIMARY
            _fill_rounded_rect(
                memory_dc,
                chip.left,
                chip.top,
                chip.right,
                chip.bottom,
                8,
                fill,
                border,
            )
            if line.icon:
                old_icon_font = g32.SelectObject(memory_dc, icon_font)
                g32.SetTextColor(memory_dc, text_color)
                icon_rect = wintypes.RECT(
                    chip.left + 10,
                    top,
                    chip.left + FLYOUT_ACTION_ICON_INDENT,
                    bottom,
                )
                u32.DrawTextW(
                    memory_dc,
                    line.icon,
                    -1,
                    ctypes.byref(icon_rect),
                    DT_SINGLELINE | DT_VCENTER | DT_CENTER | DT_NOPREFIX,
                )
                g32.SelectObject(memory_dc, old_icon_font)
            old_font = g32.SelectObject(memory_dc, action_font)
            g32.SetTextColor(memory_dc, text_color)
            label_rect = wintypes.RECT(
                chip.left + FLYOUT_ACTION_ICON_INDENT,
                top,
                chip.right - 8,
                bottom,
            )
            u32.DrawTextW(
                memory_dc,
                line.text,
                -1,
                ctypes.byref(label_rect),
                DT_SINGLELINE | DT_VCENTER | DT_LEFT | DT_NOPREFIX,
            )
            g32.SelectObject(memory_dc, old_font)
            hits.append((chip.left, top, chip.right, bottom, line.action))
            continue

        text_left = left + line.indent
        if line.badge:
            badge_top = top + (bottom - top - FLYOUT_BADGE_SIZE) // 2
            _fill_rounded_rect(
                memory_dc,
                left,
                badge_top,
                left + FLYOUT_BADGE_SIZE,
                badge_top + FLYOUT_BADGE_SIZE,
                FLYOUT_BADGE_SIZE,
                line.badge_color,
            )
            old_badge_font = g32.SelectObject(memory_dc, badge_font)
            g32.SetTextColor(memory_dc, COLOR_ACTION_PRIMARY_TEXT)
            badge_rect = wintypes.RECT(
                left,
                badge_top,
                left + FLYOUT_BADGE_SIZE,
                badge_top + FLYOUT_BADGE_SIZE,
            )
            u32.DrawTextW(
                memory_dc,
                line.badge,
                -1,
                ctypes.byref(badge_rect),
                DT_SINGLELINE | DT_VCENTER | DT_CENTER | DT_NOPREFIX,
            )
            g32.SelectObject(memory_dc, old_badge_font)
            text_left = left + FLYOUT_BADGE_SIZE + 8

        text_right = right - 4
        if line.status_color:
            dot_top = top + (bottom - top - DOT_DIAMETER) // 2
            _fill_rounded_rect(
                memory_dc,
                right - DOT_DIAMETER - 4,
                dot_top,
                right - 4,
                dot_top + DOT_DIAMETER,
                DOT_DIAMETER,
                line.status_color,
            )
            text_right = right - DOT_DIAMETER - 12

        font = (
            title_font
            if line.is_header
            else sub_font
            if line.is_subheader
            else bold_font
            if line.is_bold
            else normal_font
        )
        row_rect = wintypes.RECT(text_left, top, text_right, bottom)
        old_font = g32.SelectObject(memory_dc, font)
        g32.SetTextColor(memory_dc, line.color)
        u32.DrawTextW(memory_dc, line.text, -1, ctypes.byref(row_rect), DT_SINGLELINE | DT_VCENTER | DT_LEFT | DT_NOPREFIX)
        g32.SelectObject(memory_dc, old_font)

    _runtime.flyout_hits = tuple(hits)

    g32.BitBlt(hdc, 0, 0, width, height, memory_dc, 0, 0, 0x00CC0020)
    g32.SelectObject(memory_dc, old_bitmap)
    g32.DeleteObject(bitmap)
    g32.DeleteDC(memory_dc)
    u32.EndPaint(hwnd, ctypes.byref(paint))


def _flyout_point(lparam: int) -> tuple[int, int]:
    """Client coordinates packed into an LPARAM."""
    return (
        ctypes.c_short(lparam & 0xFFFF).value,
        ctypes.c_short((lparam >> 16) & 0xFFFF).value,
    )


def _flyout_action_at(x: int, y: int) -> str:
    if _runtime is None:
        return ""
    for left, top, right, bottom, action in getattr(_runtime, "flyout_hits", ()):
        if left <= x <= right and top <= y <= bottom:
            return action
    return ""


def _flyout_wnd_proc(hwnd: HWND, message: int, wparam: int, lparam: int) -> int:
    try:
        if message == WM_PAINT:
            _paint_flyout(hwnd)
            return 0
        if message == WM_ERASEBKGND:
            return 1
        if message == WM_MOUSEMOVE:
            if _runtime is not None:
                action = _flyout_action_at(*_flyout_point(lparam))
                if action != getattr(_runtime, "flyout_hover", ""):
                    _runtime.flyout_hover = action
                    u32.InvalidateRect(hwnd, None, 0)
            return 0
        if message == WM_SETCURSOR:
            if _runtime is not None and getattr(_runtime, "flyout_hover", ""):
                load_cursor = getattr(u32, "LoadCursorW", None)
                set_cursor = getattr(u32, "SetCursor", None)
                if load_cursor is not None and set_cursor is not None:
                    set_cursor(load_cursor(None, IDC_HAND))
                    return 1
            return 0
        if message == WM_LBUTTONUP:
            _run_command(_flyout_action_at(*_flyout_point(lparam)))
            return 0
    except Exception:
        pass
    return u32.DefWindowProcW(hwnd, message, wparam, lparam)


_flyout_wndproc_ref: Optional[WNDPROC] = None


def _acrylic_gradient_color(
    red: int = 27,
    green: int = 26,
    blue: int = 34,
    alpha: int = 204,
) -> int:
    """Pack an acrylic tint as AABBGGRR for AccentPolicy."""
    return (
        (max(0, min(255, int(alpha))) << 24)
        | (max(0, min(255, int(blue))) << 16)
        | (max(0, min(255, int(green))) << 8)
        | max(0, min(255, int(red)))
    )


def _apply_flyout_visual_effects(hwnd: HWND) -> bool:
    """Enable Windows 11 dark acrylic styling, with layered alpha as fallback."""
    if not hwnd:
        return False

    # Keep the popup visually aligned with Windows 11 shell flyouts.
    dwm_set = getattr(dwmapi, "DwmSetWindowAttribute", None)
    if dwm_set is not None:
        try:
            dark = INT(1)
            dwm_set(
                hwnd,
                DWMWA_USE_IMMERSIVE_DARK_MODE,
                ctypes.byref(dark),
                ctypes.sizeof(dark),
            )
            corners = INT(DWMWCP_ROUND)
            dwm_set(
                hwnd,
                DWMWA_WINDOW_CORNER_PREFERENCE,
                ctypes.byref(corners),
                ctypes.sizeof(corners),
            )
        except (AttributeError, OSError, TypeError, ValueError):
            pass

    acrylic_enabled = False
    composition = getattr(u32, "SetWindowCompositionAttribute", None) if FLYOUT_USE_ACRYLIC else None
    if composition is not None:
        try:
            try:
                composition.argtypes = [HWND, ctypes.POINTER(WINDOWCOMPOSITIONATTRIBDATA)]
                composition.restype = BOOL
            except (AttributeError, TypeError):
                pass
            accent = ACCENT_POLICY(
                ACCENT_ENABLE_ACRYLICBLURBEHIND,
                2,
                _acrylic_gradient_color(),
                0,
            )
            data = WINDOWCOMPOSITIONATTRIBDATA(
                WCA_ACCENT_POLICY,
                ctypes.cast(ctypes.byref(accent), ctypes.c_void_p),
                ctypes.sizeof(accent),
            )
            acrylic_enabled = bool(composition(hwnd, ctypes.byref(data)))
        except (AttributeError, OSError, TypeError, ValueError):
            acrylic_enabled = False

    # Newer Windows builds can provide the shell transient-window backdrop even
    # when the older AccentPolicy acrylic call is unavailable.
    if FLYOUT_USE_ACRYLIC and not acrylic_enabled and dwm_set is not None:
        try:
            backdrop = INT(DWMSBT_TRANSIENTWINDOW)
            acrylic_enabled = (
                dwm_set(
                    hwnd,
                    DWMWA_SYSTEMBACKDROP_TYPE,
                    ctypes.byref(backdrop),
                    ctypes.sizeof(backdrop),
                )
                == 0
            )
        except (AttributeError, OSError, TypeError, ValueError):
            acrylic_enabled = False

    # Guaranteed translucency even if the compositor refuses acrylic.
    set_layered = getattr(u32, "SetLayeredWindowAttributes", None)
    if set_layered is not None:
        try:
            set_layered(hwnd, 0, FLYOUT_ALPHA, LWA_ALPHA)
        except (AttributeError, OSError, TypeError, ValueError):
            pass
    return acrylic_enabled


def _init_tooltip(hwnd: HWND) -> None:
    """Create the custom translucent Windows-style hover flyout."""
    global _flyout_wndproc_ref, _flyout_class_registered
    if _runtime is None or not hwnd:
        return
    existing = getattr(_runtime, "popup_hwnd", None)
    if existing and u32.IsWindow(existing):
        return
    try:
        instance = k32.GetModuleHandleW(None)
        class_name = "QTrackerHoverFlyoutV2"
        if _flyout_wndproc_ref is None:
            _flyout_wndproc_ref = WNDPROC(_flyout_wnd_proc)

        if not _flyout_class_registered:
            window_class = WNDCLASSEX()
            window_class.cbSize = ctypes.sizeof(WNDCLASSEX)
            window_class.style = CS_HREDRAW | CS_VREDRAW | CS_DROPSHADOW
            window_class.lpfnWndProc = _flyout_wndproc_ref
            window_class.hInstance = instance
            window_class.hCursor = u32.LoadCursorW(None, IDC_ARROW)
            window_class.hbrBackground = None
            window_class.lpszClassName = class_name
            if not u32.RegisterClassExW(ctypes.byref(window_class)):
                get_err = getattr(k32, "GetLastError", ctypes.get_last_error)
                if get_err() != ERROR_CLASS_ALREADY_EXISTS:
                    logger.warning(
                        "_init_tooltip: hover flyout class registration failed with %s",
                        get_err(),
                    )
                    return
            _flyout_class_registered = True

        get_parent = getattr(u32, "GetParent", None)
        owner = get_parent(hwnd) if get_parent is not None else None
        if not owner:
            owner = hwnd

        ex_style = (
            WS_EX_TOPMOST
            | WS_EX_TOOLWINDOW
            | WS_EX_NOACTIVATE
            | WS_EX_LAYERED
        )
        popup_hwnd = u32.CreateWindowExW(
            ex_style,
            class_name,
            None,
            WS_POPUP,
            0,
            0,
            1,
            1,
            owner,
            None,
            instance,
            None,
        )
        if not popup_hwnd:
            logger.warning("_init_tooltip: custom hover flyout creation failed")
            return

        acrylic_enabled = _apply_flyout_visual_effects(popup_hwnd)
        _runtime.popup_hwnd = popup_hwnd
        # Keep this alias for compatibility with cleanup/tests that still refer
        # to the historical tooltip handle.
        _runtime.tooltip_hwnd = popup_hwnd
        _runtime.tooltip_toolinfo = None
        _runtime.tooltip_active = False
        _runtime.hover_ticks = 0
        _runtime.tooltip_text = format_tooltip_text(_runtime.view)
        logger.info(
            "_init_tooltip: custom hover flyout created hwnd=%s acrylic=%s alpha=%s",
            popup_hwnd,
            acrylic_enabled,
            FLYOUT_ALPHA,
        )
    except Exception as exc:
        logger.warning("_init_tooltip failed: %s", exc)


def _show_flyout(hwnd: HWND, widget_rect: wintypes.RECT) -> None:
    if _runtime is None:
        return
    popup_hwnd = getattr(_runtime, "popup_hwnd", None) or getattr(_runtime, "tooltip_hwnd", None)
    if not popup_hwnd:
        return

    provider_styles = getattr(_runtime.settings, "provider_styles", {}) if hasattr(_runtime, "settings") else {}
    lines = _build_flyout_lines(_runtime.view, provider_styles)
    width, height = _measure_flyout_size(lines)
    width = min(width, 520)

    widget_width = widget_rect.right - widget_rect.left
    x = widget_rect.left + (widget_width - width) // 2
    y = widget_rect.top - height - 10

    if widget_rect.top < 150:
        y = widget_rect.bottom + 10

    monitor_info = _monitor_for_window(hwnd)
    if monitor_info:
        m_left, m_top, m_right, m_bottom = monitor_info[1]
        x = min(x, m_right - width - 8)
        x = max(x, m_left + 8)
        y = min(y, m_bottom - height - 8)
        y = max(y, m_top + 8)
    else:
        x = max(10, x)
        y = max(10, y)

    _apply_flyout_visual_effects(popup_hwnd)
    u32.SetWindowPos(
        popup_hwnd,
        HWND_TOPMOST,
        int(x),
        int(y),
        int(width),
        int(height),
        SWP_NOACTIVATE | SWP_SHOWWINDOW,
    )
    u32.ShowWindow(popup_hwnd, SW_SHOWNOACTIVATE)
    u32.InvalidateRect(popup_hwnd, None, 0)
    update = getattr(u32, "UpdateWindow", None)
    if update is not None:
        update(popup_hwnd)
    _runtime.tooltip_active = True
    _runtime.flyout_hover = ""


def _hide_flyout() -> None:
    if _runtime is None:
        return
    popup_hwnd = getattr(_runtime, "popup_hwnd", None) or getattr(_runtime, "tooltip_hwnd", None)
    if not popup_hwnd:
        return
    if getattr(_runtime, "tooltip_active", False):
        u32.ShowWindow(popup_hwnd, SW_HIDE)
        _runtime.tooltip_active = False
        _runtime.flyout_hover = ""
        _runtime.flyout_hits = ()


def _update_tooltip() -> None:
    if _runtime is None:
        return
    _runtime.tooltip_text = format_tooltip_text(_runtime.view)
    popup_hwnd = getattr(_runtime, "popup_hwnd", None) or getattr(_runtime, "tooltip_hwnd", None)
    if not popup_hwnd:
        return
    u32.InvalidateRect(popup_hwnd, None, 0)
    if getattr(_runtime, "tooltip_active", False) and getattr(_runtime, "hwnd", None):
        widget_rect = wintypes.RECT()
        get_rect = getattr(u32, "GetWindowRect", None)
        if get_rect is not None and get_rect(_runtime.hwnd, ctypes.byref(widget_rect)):
            _show_flyout(_runtime.hwnd, widget_rect)


def _draw_tooltip_content(hdc: HDC, rectangle: wintypes.RECT) -> None:
    """Draw the translucent tooltip card with per-quota emphasis."""
    if _runtime is None or not hdc:
        return
    background = g32.CreateSolidBrush(rgb((23, 22, 29)))
    border = g32.CreatePen(0, 1, COLOR_SURFACE_BORDER)
    old_brush = g32.SelectObject(hdc, background)
    old_pen = g32.SelectObject(hdc, border)
    g32.RoundRect(
        hdc,
        rectangle.left,
        rectangle.top,
        rectangle.right,
        rectangle.bottom,
        12,
        12,
    )
    g32.SelectObject(hdc, old_brush)
    g32.SelectObject(hdc, old_pen)
    g32.DeleteObject(background)
    g32.DeleteObject(border)

    provider_styles = getattr(_runtime.settings, "provider_styles", {}) if hasattr(_runtime, "settings") else {}
    lines = _build_flyout_lines(_runtime.view, provider_styles)
    g32.SetBkMode(hdc, BK_TRANSPARENT)
    title_font = _font_cache.get(_ui_font_family(), 15, FW_BOLD)
    bold_font = _font_cache.get(_ui_font_family(), 13, FW_SEMIBOLD)
    normal_font = _font_cache.get(_ui_font_family(), 13, FW_NORMAL)
    y = rectangle.top + 8
    content_left = rectangle.left + 14
    content_right = rectangle.right - 14

    for line in lines:
        y += line.extra_gap_before
        line_height = 22 if line.is_header else 20 if line.is_bold else 18
        text_rect = wintypes.RECT(content_left, y, content_right, y + line_height)
        if line.is_highlighted:
            highlight = wintypes.RECT(
                max(rectangle.left + 5, content_left - 6),
                y - 2,
                min(rectangle.right - 5, content_right + 6),
                y + line_height + 2,
            )
            brush = g32.CreateSolidBrush(_blend(COLOR_STALE, COLOR_SURFACE, 0.20))
            pen = g32.CreatePen(0, 1, _blend(COLOR_STALE, COLOR_SURFACE, 0.40))
            old_brush = g32.SelectObject(hdc, brush)
            old_pen = g32.SelectObject(hdc, pen)
            g32.RoundRect(hdc, highlight.left, highlight.top, highlight.right, highlight.bottom, 8, 8)
            g32.SelectObject(hdc, old_brush)
            g32.SelectObject(hdc, old_pen)
            g32.DeleteObject(brush)
            g32.DeleteObject(pen)

        font = title_font if line.is_header else bold_font if line.is_bold else normal_font
        old_font = g32.SelectObject(hdc, font)
        g32.SetTextColor(hdc, line.color)
        u32.DrawTextW(
            hdc,
            line.text,
            -1,
            ctypes.byref(text_rect),
            DT_SINGLELINE | DT_VCENTER | DT_LEFT | DT_NOPREFIX,
        )
        g32.SelectObject(hdc, old_font)
        y += line_height


def _handle_tooltip_custom_draw(lparam: int) -> int:
    if _runtime is None or not lparam:
        return CDRF_DODEFAULT
    try:
        draw = ctypes.cast(ctypes.c_void_p(int(lparam)), ctypes.POINTER(NMTTCUSTOMDRAW)).contents
        tooltip_hwnd = getattr(_runtime, "tooltip_hwnd", None)
        if (
            draw.nmcd.hdr.code != NM_CUSTOMDRAW
            or _handle_to_int(draw.nmcd.hdr.hwndFrom) != _handle_to_int(tooltip_hwnd)
        ):
            return CDRF_DODEFAULT
        if draw.nmcd.dwDrawStage == CDDS_PREPAINT:
            return CDRF_NOTIFYITEMDRAW
        if draw.nmcd.dwDrawStage == CDDS_ITEMPREPAINT:
            _draw_tooltip_content(draw.nmcd.hdc, draw.nmcd.rc)
            return CDRF_SKIPDEFAULT
    except Exception:
        logger.exception("Tooltip custom draw failed")
    return CDRF_DODEFAULT


def _sync_tooltip_hover(hwnd: HWND) -> None:
    if _runtime is None or not hwnd:
        return
    popup_hwnd = getattr(_runtime, "popup_hwnd", None) or getattr(_runtime, "tooltip_hwnd", None)
    if not popup_hwnd:
        return
    if getattr(_runtime, "overlay_hidden", False):
        if getattr(_runtime, "tooltip_active", False):
            _hide_flyout()
        return

    get_cursor = getattr(u32, "GetCursorPos", None)
    get_rect = getattr(u32, "GetWindowRect", None)
    if get_cursor is None or get_rect is None:
        return

    pt = wintypes.POINT()
    if not get_cursor(ctypes.byref(pt)):
        return
    widget_rect = wintypes.RECT()
    if not get_rect(hwnd, ctypes.byref(widget_rect)):
        return

    is_over_widget = (
        widget_rect.left - 4 <= pt.x <= widget_rect.right + 4
        and widget_rect.top - 4 <= pt.y <= widget_rect.bottom + 4
    )

    is_over_popup = False
    if getattr(_runtime, "tooltip_active", False) and popup_hwnd:
        popup_rect = wintypes.RECT()
        if get_rect(popup_hwnd, ctypes.byref(popup_rect)):
            is_over_popup = (
                popup_rect.left - 4 <= pt.x <= popup_rect.right + 4
                and popup_rect.top - 4 <= pt.y <= popup_rect.bottom + 4
            )

    if is_over_widget or is_over_popup:
        _runtime.hover_ticks = getattr(_runtime, "hover_ticks", 0) + 1
        hover_elapsed_ms = _runtime.hover_ticks * SHELL_SYNC_INTERVAL_MS
        if hover_elapsed_ms >= TOOLTIP_HOVER_DELAY_MS and not getattr(_runtime, "tooltip_active", False):
            _show_flyout(hwnd, widget_rect)
    else:
        _runtime.hover_ticks = 0
        if getattr(_runtime, "tooltip_active", False):
            _hide_flyout()


def _wnd_proc(hwnd: HWND, message: int, wparam: int, lparam: int) -> int:
    if _runtime is None:
        return u32.DefWindowProcW(hwnd, message, wparam, lparam)
    try:
        if message == WM_NOTIFY:
            return _handle_tooltip_custom_draw(lparam)
        if message == WM_SHELL_ZORDER_REPAIR:
            if not _runtime.overlay_hidden:
                _ensure_overlay_above_taskbar(hwnd)
            return 0
        if message == WM_TIMER:
            if wparam == SHELL_SYNC_TIMER_ID:
                _sync_overlay_visibility(hwnd)
                if not _runtime.overlay_hidden:
                    # Explorer can keep this taskbar child alive without
                    # forwarding WM_DISPLAYCHANGE/WM_DPICHANGED to it.  A
                    # no-op reposition check keeps the anchor current after
                    # a resolution or taskbar-layout change; SetWindowPos is
                    # only issued when the client geometry actually differs.
                    _reposition(hwnd)
                    _ensure_overlay_above_taskbar(hwnd)
                _sync_tooltip_hover(hwnd)
                return 0
            if wparam == DATA_REFRESH_TIMER_ID:
                _runtime.ticks += 1
                view = build_tracker_view(
                    _runtime.store.load(),
                    _runtime.settings.enabled_providers,
                )
                if view.fingerprint != _runtime.view.fingerprint:
                    _runtime.view = view
                    _reposition(hwnd)
                    _update_tooltip()
                    u32.InvalidateRect(hwnd, None, 0)
                return 0
            return u32.DefWindowProcW(hwnd, message, wparam, lparam)
        if message == WM_PAINT:
            _paint(hwnd)
            return 0
        if message == WM_ERASEBKGND:
            return 1
        if message in (WM_DISPLAYCHANGE, WM_SETTINGCHANGE, WM_DPICHANGED) or (WM_TASKBARCREATED and message == WM_TASKBARCREATED):
            _reposition(hwnd)
            return 0
        if message == WM_LBUTTONDBLCLK:
            _runtime.on_open()
            return 0
        if message == WM_RBUTTONDOWN:
            _show_menu(hwnd)
            return 0
        if message == WM_QUERYENDSESSION:
            return 1
        if message == WM_ENDSESSION:
            if wparam:
                _runtime.session_ending = True
                _runtime.shutting_down = True
                u32.PostQuitMessage(0)
            return 0
        if message == WM_CLOSE:
            _runtime.shutting_down = True
            _uninstall_shell_event_hook()
            if getattr(_runtime, "popup_hwnd", None):
                destroy_win = getattr(u32, "DestroyWindow", None)
                if destroy_win is not None:
                    try:
                        destroy_win(_runtime.popup_hwnd)
                    except Exception:
                        pass
                _runtime.popup_hwnd = None
                _runtime.tooltip_hwnd = None
                _runtime.tooltip_toolinfo = None
                _runtime.tooltip_active = False
            u32.KillTimer(hwnd, DATA_REFRESH_TIMER_ID)
            u32.KillTimer(hwnd, SHELL_SYNC_TIMER_ID)
            u32.DestroyWindow(hwnd)
            return 0
        if message == WM_DESTROY:
            _uninstall_shell_event_hook()
            if getattr(_runtime, "shutting_down", False) or getattr(
                _runtime, "session_ending", False
            ):
                _font_cache.cleanup()
            if getattr(_runtime, "popup_hwnd", None):
                destroy_win = getattr(u32, "DestroyWindow", None)
                if destroy_win is not None:
                    try:
                        destroy_win(_runtime.popup_hwnd)
                    except Exception:
                        pass
                _runtime.popup_hwnd = None
                _runtime.tooltip_hwnd = None
                _runtime.tooltip_toolinfo = None
                _runtime.tooltip_active = False
            if getattr(_runtime, "hwnd", None) == hwnd:
                _runtime.hwnd = None
            if getattr(_runtime, "shutting_down", False):
                u32.PostQuitMessage(0)
            return 0
    except Exception:
        # UI callback failures must not tear down Explorer's taskbar overlay.
        logger.exception("Taskbar window procedure failed for message %s", message)
        return u32.DefWindowProcW(hwnd, message, wparam, lparam)
    return u32.DefWindowProcW(hwnd, message, wparam, lparam)


def _create_taskbar_child(
    instance: HANDLE,
    class_name: str,
    width: int,
    taskbar: HWND,
) -> HANDLE:
    """Keep the overlay painted on the taskbar, outside Explorer's toolbar layout.

    The independently layered popup is covered by Explorer during Start UI.
    Use the original taskbar child geometry with a stable cached tray anchor.
    """
    return u32.CreateWindowExW(
        WS_EX_NOACTIVATE | WS_EX_LAYERED | WS_EX_TOPMOST,
        class_name,
        "Q-Tracker",
        WS_CHILD | WS_VISIBLE | WS_CLIPCHILDREN | WS_CLIPSIBLINGS | WS_SYSMENU,
        0,
        0,
        width,
        48,
        taskbar,
        None,
        instance,
        None,
    )


def _create_window(max_retries: int = 30, retry_delay: float = 0.5) -> bool:
    global _wndproc_ref, _background_brush, _window_class_registered
    if _runtime is None:
        return False
    if _runtime.hwnd:
        return True
    import time

    taskbar = None
    bounds = wintypes.RECT()
    get_rect = getattr(u32, "GetWindowRect", None)
    for attempt in range(max_retries):
        taskbar = u32.FindWindowW("Shell_TrayWnd", None)
        if taskbar:
            if get_rect and get_rect(taskbar, ctypes.byref(bounds)):
                if (bounds.right - bounds.left) > 0 and (bounds.bottom - bounds.top) > 0:
                    break
                taskbar = None
            else:
                break
        if attempt < max_retries - 1 and retry_delay > 0:
            time.sleep(retry_delay)

    if not taskbar:
        logger.warning("_create_window: taskbar not found after %d attempts", max_retries)
        return False
    instance = k32.GetModuleHandleW(None)
    class_name = "QTrackerTaskbarV1"
    if _wndproc_ref is None:
        _wndproc_ref = WNDPROC(_wnd_proc)
    if _background_brush is None:
        _background_brush = g32.CreateSolidBrush(COLORKEY_RGB)
    if not _window_class_registered:
        window_class = WNDCLASSEX()
        window_class.cbSize = ctypes.sizeof(WNDCLASSEX)
        window_class.style = CS_HREDRAW | CS_VREDRAW | CS_DBLCLKS
        window_class.lpfnWndProc = _wndproc_ref
        window_class.hInstance = instance
        window_class.hCursor = u32.LoadCursorW(None, IDC_ARROW)
        window_class.hbrBackground = _background_brush
        window_class.lpszClassName = class_name
        if not u32.RegisterClassExW(ctypes.byref(window_class)):
            get_err = getattr(k32, "GetLastError", ctypes.get_last_error)
            if get_err() != ERROR_CLASS_ALREADY_EXISTS:
                logger.warning("_create_window: RegisterClassExW failed with %s", get_err())
                return False
        _window_class_registered = True
    _runtime.hwnd = _create_taskbar_child(
        instance,
        class_name,
        int(_runtime.settings.display.get("width", 460)),
        taskbar,
    )
    if not _runtime.hwnd:
        get_err = getattr(k32, "GetLastError", ctypes.get_last_error)
        logger.warning("_create_window: _create_taskbar_child failed with %s", get_err())
        return False
    # A new child HWND starts at its creation geometry; force the next
    # _reposition pass to apply the cached taskbar position.
    _runtime.last_position = None
    if hasattr(u32, "ChangeWindowMessageFilterEx") and WM_TASKBARCREATED:
        try:
            u32.ChangeWindowMessageFilterEx(_runtime.hwnd, WM_TASKBARCREATED, MSGFLT_ALLOW, None)
        except (AttributeError, OSError):
            pass
    u32.SetLayeredWindowAttributes(_runtime.hwnd, _overlay_color_key, 0, LWA_COLORKEY)
    _init_tooltip(_runtime.hwnd)
    _reposition(_runtime.hwnd)
    u32.SetTimer(
        _runtime.hwnd,
        DATA_REFRESH_TIMER_ID,
        int(_runtime.settings.display.get("update_interval_ms", 1_000)),
        None,
    )
    u32.SetTimer(
        _runtime.hwnd,
        SHELL_SYNC_TIMER_ID,
        SHELL_SYNC_INTERVAL_MS,
        None,
    )
    _install_shell_event_hook()
    u32.ShowWindow(_runtime.hwnd, 5)
    u32.UpdateWindow(_runtime.hwnd)
    return True


def _ensure_taskbar_window() -> bool:
    """Recreate the overlay when Explorer replaces its taskbar window."""
    if _runtime is None:
        return False
    taskbar = u32.FindWindowW("Shell_TrayWnd", None)
    hwnd = _runtime.hwnd
    if hwnd and u32.IsWindow(hwnd) and taskbar and u32.GetParent(hwnd) == taskbar:
        # Explorer may have recreated the taskbar with a different width or
        # notification-area geometry. Re-anchor even when the parent is valid.
        try:
            _reposition(hwnd)
        except Exception:
            logger.exception("Taskbar re-anchor failed")
        try:
            _ensure_overlay_above_taskbar(hwnd)
        except Exception:
            logger.exception("Taskbar z-order repair failed")
        return True
    if hwnd:
        _runtime.hwnd = None
        _runtime.last_position = None
        if u32.IsWindow(hwnd):
            u32.DestroyWindow(hwnd)
    return _create_window(max_retries=1, retry_delay=0)



def run_taskbar(
    store: AtomicStateStore,
    settings: Settings,
    on_open: Callable[[], Any],
    on_refresh: Callable[[], Any],
) -> int:
    """Run the native taskbar message loop on the calling thread."""
    global _runtime, _background_brush
    _runtime = _Runtime(
        store=store,
        settings=settings,
        on_open=on_open,
        on_refresh=on_refresh,
        view=build_tracker_view(store.load(), settings.enabled_providers),
    )
    reconnect_timer = None
    try:
        try:
            created = _create_window(max_retries=10, retry_delay=0.2)
        except Exception:
            logger.exception("Initial taskbar window creation failed")
            created = False
        logger.info("_create_window initial result: %s (hwnd: %s)", created, _runtime.hwnd if _runtime else None)
        # A thread timer is not owned by the taskbar child, so it survives when
        # Explorer destroys and replaces Shell_TrayWnd during login or restart.
        reconnect_timer = u32.SetTimer(None, 0, SHELL_RECONNECT_INTERVAL_MS, None)

        message = wintypes.MSG()
        message_errors = 0
        while True:
            result = u32.GetMessageW(ctypes.byref(message), None, 0, 0)
            if result == 0:
                logger.info("Taskbar message loop exited")
                return 0
            if result < 0:
                if _runtime is not None and (_runtime.shutting_down or _runtime.session_ending):
                    logger.info("Taskbar message loop ended for shutdown")
                    return 0
                message_errors += 1
                logger.warning(
                    "GetMessageW failed (%s), recovery attempt %d", result, message_errors
                )
                if message_errors >= 5:
                    logger.error("Taskbar message loop failed repeatedly; restarting the UI")
                    return 1
                time.sleep(1.0)
                try:
                    _ensure_taskbar_window()
                except Exception:
                    logger.exception("Taskbar recovery failed")
                continue
            message_errors = 0
            if (
                reconnect_timer
                and message.message == WM_TIMER
                and message.wParam == reconnect_timer
            ):
                try:
                    _ensure_taskbar_window()
                except Exception:
                    logger.exception("Taskbar reconnect tick failed")

            u32.TranslateMessage(ctypes.byref(message))
            u32.DispatchMessageW(ctypes.byref(message))
    finally:
        if reconnect_timer:
            u32.KillTimer(None, reconnect_timer)
            reconnect_timer = None
        _font_cache.cleanup()
        # The window class keeps its background brush handle for the lifetime
        # of the process; do not free it while the class may be re-registered
        # or reused after a UI restart.
        _runtime = None


if __name__ == "__main__":
    from app import main

    raise SystemExit(main([]))
