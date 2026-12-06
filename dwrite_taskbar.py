"""Direct2D/DirectWrite renderer that matches the Windows taskbar clock.

The native clock is a pair of TextBlocks using Segoe UI Variable, 12 DIP,
weight 400, grayscale antialiasing, right-aligned on a 16 px grid.  Direct2D's
DC render target draws a DirectWrite layout with the same engine, on the same
background colour, so glyphs and antialiasing match the shell.
"""

from __future__ import annotations

import ctypes
import logging
import math
from ctypes import wintypes

logger = logging.getLogger(__name__)

HRESULT = ctypes.c_long
ULONG = ctypes.c_ulong
UINT32 = ctypes.c_uint32
FLOAT = ctypes.c_float
HDC = ctypes.c_void_p

S_OK = 0
DXGI_FORMAT_B8G8R8A8_UNORM = 87
D2D1_ALPHA_MODE_IGNORE = 3
D2D1_RENDER_TARGET_TYPE_DEFAULT = 0
D2D1_RENDER_TARGET_USAGE_NONE = 0
D2D1_FEATURE_LEVEL_DEFAULT = 0
D2D1_TEXT_ANTIALIAS_MODE_GRAYSCALE = 2

DWRITE_FONT_WEIGHT_NORMAL = 400
DWRITE_FONT_STYLE_NORMAL = 0
DWRITE_FONT_STRETCH_NORMAL = 5
DWRITE_TEXT_ALIGNMENT_TRAILING = 1
DWRITE_WORD_WRAPPING_NO_WRAP = 1
DWRITE_LINE_SPACING_METHOD_UNIFORM = 1

TEXT_FAMILY = "Segoe UI Variable Text"
TEXT_SIZE = 12.2
LINE_HEIGHT = 16.0
BASELINE = 12.0


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


IID_IDWriteFactory = GUID(
    0xB859EE5A, 0xD838, 0x4B5B, (0xA2, 0xE8, 0x1A, 0xDC, 0x7D, 0x93, 0xDB, 0x48)
)
IID_ID2D1Factory = GUID(
    0x06152247, 0x6F50, 0x465A, (0x92, 0x45, 0x11, 0x8B, 0xFD, 0x3B, 0x60, 0x07)
)


class D2D1_PIXEL_FORMAT(ctypes.Structure):
    _fields_ = [("format", ctypes.c_int), ("alphaMode", ctypes.c_int)]


class D2D1_RENDER_TARGET_PROPERTIES(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("pixelFormat", D2D1_PIXEL_FORMAT),
        ("dpiX", FLOAT),
        ("dpiY", FLOAT),
        ("usage", ctypes.c_int),
        ("minLevel", ctypes.c_int),
    ]


class D2D1_POINT_2F(ctypes.Structure):
    _fields_ = [("x", FLOAT), ("y", FLOAT)]


class D2D1_COLOR_F(ctypes.Structure):
    _fields_ = [("r", FLOAT), ("g", FLOAT), ("b", FLOAT), ("a", FLOAT)]


class DWRITE_TEXT_RANGE(ctypes.Structure):
    _fields_ = [("startPosition", UINT32), ("length", UINT32)]


class DWRITE_TEXT_METRICS(ctypes.Structure):
    _fields_ = [
        ("left", FLOAT),
        ("top", FLOAT),
        ("width", FLOAT),
        ("widthIncludingTrailingWhitespace", FLOAT),
        ("height", FLOAT),
        ("layoutWidth", FLOAT),
        ("layoutHeight", FLOAT),
        ("maxBidiReorderingDepth", UINT32),
        ("lineCount", UINT32),
    ]


_dwrite = ctypes.WinDLL("dwrite")
_d2d1 = ctypes.WinDLL("d2d1")

_dwrite.DWriteCreateFactory.argtypes = [
    ctypes.c_int,
    ctypes.POINTER(GUID),
    ctypes.POINTER(ctypes.c_void_p),
]
_dwrite.DWriteCreateFactory.restype = HRESULT
_d2d1.D2D1CreateFactory.argtypes = [
    ctypes.c_int,
    ctypes.POINTER(GUID),
    ctypes.c_void_p,
    ctypes.POINTER(ctypes.c_void_p),
]
_d2d1.D2D1CreateFactory.restype = HRESULT


def _method(ptr: int, index: int, restype, *argtypes):
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0]
    address = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))[index]
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(address)


def _release(ptr: int) -> None:
    if ptr:
        try:
            _method(ptr, 2, ULONG)(ptr)
        except Exception:
            logger.debug("COM release failed", exc_info=True)


def _check(result: int, label: str) -> None:
    if result < 0:
        raise OSError(f"{label} failed: 0x{result & 0xFFFFFFFF:08X}")


class TaskbarTextRenderer:
    """Render right-aligned taskbar lines with the shell's text engine."""

    def __init__(self) -> None:
        self._dwrite = ctypes.c_void_p()
        self._d2d = ctypes.c_void_p()
        self._format = ctypes.c_void_p()
        self._closed = False
        _check(
            _dwrite.DWriteCreateFactory(
                0, ctypes.byref(IID_IDWriteFactory), ctypes.byref(self._dwrite)
            ),
            "DWriteCreateFactory",
        )
        _check(
            _d2d1.D2D1CreateFactory(
                0, ctypes.byref(IID_ID2D1Factory), None, ctypes.byref(self._d2d)
            ),
            "D2D1CreateFactory",
        )
        create_format = _method(
            self._dwrite,
            15,
            HRESULT,
            ctypes.c_wchar_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            FLOAT,
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_void_p),
        )
        _check(
            create_format(
                self._dwrite,
                TEXT_FAMILY,
                None,
                DWRITE_FONT_WEIGHT_NORMAL,
                DWRITE_FONT_STYLE_NORMAL,
                DWRITE_FONT_STRETCH_NORMAL,
                ctypes.c_float(TEXT_SIZE),
                "en-US",
                ctypes.byref(self._format),
            ),
            "CreateTextFormat",
        )
        _check(
            _method(self._format, 3, HRESULT, ctypes.c_int)(
                self._format, DWRITE_TEXT_ALIGNMENT_TRAILING
            ),
            "SetTextAlignment",
        )
        _check(
            _method(self._format, 5, HRESULT, ctypes.c_int)(
                self._format, DWRITE_WORD_WRAPPING_NO_WRAP
            ),
            "SetWordWrapping",
        )
        _check(
            _method(self._format, 10, HRESULT, ctypes.c_int, FLOAT, FLOAT)(
                self._format,
                DWRITE_LINE_SPACING_METHOD_UNIFORM,
                ctypes.c_float(LINE_HEIGHT),
                ctypes.c_float(BASELINE),
            ),
            "SetLineSpacing",
        )

    def _layout(
        self,
        lines: tuple[str, ...],
        width: float,
        height: float,
        font_size: float | None = None,
    ):
        text = "\n".join(lines)
        layout = ctypes.c_void_p()
        _check(
            _method(
                self._dwrite,
                18,
                HRESULT,
                ctypes.c_wchar_p,
                UINT32,
                ctypes.c_void_p,
                FLOAT,
                FLOAT,
                ctypes.POINTER(ctypes.c_void_p),
            )(
                self._dwrite,
                text,
                len(text),
                self._format,
                ctypes.c_float(width),
                ctypes.c_float(height),
                ctypes.byref(layout),
            ),
            "CreateTextLayout",
        )
        if font_size is not None:
            try:
                set_size = _method(
                    layout,
                    35,
                    HRESULT,
                    FLOAT,
                    DWRITE_TEXT_RANGE,
                )
                set_size(
                    layout,
                    ctypes.c_float(font_size),
                    DWRITE_TEXT_RANGE(0, len(text.encode("utf-16-le")) // 2),
                )
            except Exception:
                logger.debug("Could not set the compact taskbar font size", exc_info=True)
        return layout

    def measure(self, lines: tuple[str, ...], font_size: float | None = None) -> int:
        """Width of the widest rendered line, including trailing bearings."""
        layout = self._layout(lines, 10_000.0, 1_000.0, font_size)
        try:
            metrics = DWRITE_TEXT_METRICS()
            _check(
                _method(layout, 60, HRESULT, ctypes.POINTER(DWRITE_TEXT_METRICS))(
                    layout, ctypes.byref(metrics)
                ),
                "GetMetrics",
            )
            return int(math.ceil(metrics.widthIncludingTrailingWhitespace))
        finally:
            _release(layout.value or 0)

    def _brush(self, target: int, color: tuple[int, int, int]):
        brush = ctypes.c_void_p()
        _check(
            _method(
                target,
                8,
                HRESULT,
                ctypes.POINTER(D2D1_COLOR_F),
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            )(
                target,
                ctypes.byref(
                    D2D1_COLOR_F(
                        color[0] / 255.0,
                        color[1] / 255.0,
                        color[2] / 255.0,
                        1.0,
                    )
                ),
                None,
                ctypes.byref(brush),
            ),
            "CreateSolidColorBrush",
        )
        return brush

    def render_blocks(
        self,
        hdc: int,
        blocks: tuple[tuple[str, tuple[tuple[int, int, tuple[int, int, int]], ...], int, int, int], ...],
        width: int,
        height: int,
        background: tuple[int, int, int],
        text_color: tuple[int, int, int] = (255, 255, 255),
        line_height: float = LINE_HEIGHT,
        font_size: float | None = None,
    ) -> bool:
        """Draw positioned single-line blocks, each with its own name ranges."""
        target = ctypes.c_void_p()
        base_brush = ctypes.c_void_p()
        try:
            properties = D2D1_RENDER_TARGET_PROPERTIES(
                D2D1_RENDER_TARGET_TYPE_DEFAULT,
                D2D1_PIXEL_FORMAT(DXGI_FORMAT_B8G8R8A8_UNORM, D2D1_ALPHA_MODE_IGNORE),
                0.0,
                0.0,
                D2D1_RENDER_TARGET_USAGE_NONE,
                D2D1_FEATURE_LEVEL_DEFAULT,
            )
            _check(
                _method(
                    self._d2d,
                    16,
                    HRESULT,
                    ctypes.POINTER(D2D1_RENDER_TARGET_PROPERTIES),
                    ctypes.POINTER(ctypes.c_void_p),
                )(self._d2d, ctypes.byref(properties), ctypes.byref(target)),
                "CreateDCRenderTarget",
            )
            rect = wintypes.RECT(0, 0, width, height)
            _check(
                _method(target, 57, HRESULT, HDC, ctypes.POINTER(wintypes.RECT))(
                    target, hdc, ctypes.byref(rect)
                ),
                "BindDC",
            )
            _method(target, 51, None, FLOAT, FLOAT)(
                target, ctypes.c_float(96.0), ctypes.c_float(96.0)
            )
            _method(target, 48, None)(target)  # BeginDraw
            _method(target, 34, None, ctypes.c_int)(
                target, D2D1_TEXT_ANTIALIAS_MODE_GRAYSCALE
            )
            color = D2D1_COLOR_F(
                background[0] / 255.0,
                background[1] / 255.0,
                background[2] / 255.0,
                1.0,
            )
            _method(target, 47, None, ctypes.POINTER(D2D1_COLOR_F))(
                target, ctypes.byref(color)
            )
            base_brush = self._brush(target, text_color)
            _check(
                _method(self._format, 3, HRESULT, ctypes.c_int)(self._format, 0),
                "SetTextAlignment",
            )
            _check(
                _method(self._format, 10, HRESULT, ctypes.c_int, FLOAT, FLOAT)(
                    self._format,
                    DWRITE_LINE_SPACING_METHOD_UNIFORM,
                    ctypes.c_float(line_height),
                    ctypes.c_float(BASELINE),
                ),
                "SetLineSpacing",
            )
            for text, ranges, block_x, block_y, block_width in blocks:
                layout = self._layout(
                    (text,),
                    float(max(1, block_width + 2)),
                    float(height),
                    font_size,
                )
                brushes: list[ctypes.c_void_p] = []
                try:
                    for start, length, name_color in ranges:
                        if length <= 0 or name_color == text_color:
                            continue
                        brush = self._brush(target, name_color)
                        brushes.append(brush)
                        try:
                            set_effect = _method(
                                layout,
                                38,
                                HRESULT,
                                ctypes.c_void_p,
                                DWRITE_TEXT_RANGE,
                            )
                            set_effect(
                                layout,
                                brush,
                                DWRITE_TEXT_RANGE(start, length),
                            )
                        except Exception:
                            logger.debug(
                                "Could not apply per-name text colour", exc_info=True
                            )
                    _method(
                        target,
                        28,
                        None,
                        D2D1_POINT_2F,
                        ctypes.c_void_p,
                        ctypes.c_void_p,
                        ctypes.c_int,
                    )(
                        target,
                        D2D1_POINT_2F(float(block_x), float(block_y) + 2.0),
                        layout,
                        base_brush,
                        0,
                    )
                finally:
                    for brush in brushes:
                        _release(brush.value or 0)
                    _release(layout.value or 0)
            _check(
                _method(target, 49, HRESULT, ctypes.c_void_p, ctypes.c_void_p)(
                    target, None, None
                ),
                "EndDraw",
            )
            return True
        finally:
            _release(base_brush.value or 0)
            _release(target.value or 0)

    def render(
        self,
        hdc: int,
        lines: tuple[tuple[str, int, tuple[int, int, int]], ...],
        width: int,
        height: int,
        background: tuple[int, int, int],
        origin_y: float,
        right_margin: int,
        text_color: tuple[int, int, int] = (255, 255, 255),
        alignment: str = "right",
        line_height: float = LINE_HEIGHT,
    ) -> bool:
        texts = tuple(line[0] for line in lines)
        text_alignment = (
            DWRITE_TEXT_ALIGNMENT_TRAILING if alignment == "right" else 0
        )
        _check(
            _method(self._format, 3, HRESULT, ctypes.c_int)(
                self._format, text_alignment
            ),
            "SetTextAlignment",
        )
        _check(
            _method(self._format, 10, HRESULT, ctypes.c_int, FLOAT, FLOAT)(
                self._format,
                DWRITE_LINE_SPACING_METHOD_UNIFORM,
                ctypes.c_float(line_height),
                ctypes.c_float(BASELINE),
            ),
            "SetLineSpacing",
        )
        layout = self._layout(texts, float(width), float(height))
        target = ctypes.c_void_p()
        brushes: list[ctypes.c_void_p] = []
        try:
            properties = D2D1_RENDER_TARGET_PROPERTIES(
                D2D1_RENDER_TARGET_TYPE_DEFAULT,
                D2D1_PIXEL_FORMAT(DXGI_FORMAT_B8G8R8A8_UNORM, D2D1_ALPHA_MODE_IGNORE),
                0.0,
                0.0,
                D2D1_RENDER_TARGET_USAGE_NONE,
                D2D1_FEATURE_LEVEL_DEFAULT,
            )
            _check(
                _method(
                    self._d2d,
                    16,
                    HRESULT,
                    ctypes.POINTER(D2D1_RENDER_TARGET_PROPERTIES),
                    ctypes.POINTER(ctypes.c_void_p),
                )(self._d2d, ctypes.byref(properties), ctypes.byref(target)),
                "CreateDCRenderTarget",
            )
            rect = wintypes.RECT(0, 0, width, height)
            _check(
                _method(target, 57, HRESULT, HDC, ctypes.POINTER(wintypes.RECT))(
                    target, hdc, ctypes.byref(rect)
                ),
                "BindDC",
            )
            _method(target, 51, None, FLOAT, FLOAT)(
                target, ctypes.c_float(96.0), ctypes.c_float(96.0)
            )
            _method(target, 48, None)(target)  # BeginDraw
            _method(target, 34, None, ctypes.c_int)(
                target, D2D1_TEXT_ANTIALIAS_MODE_GRAYSCALE
            )
            color = D2D1_COLOR_F(
                background[0] / 255.0,
                background[1] / 255.0,
                background[2] / 255.0,
                1.0,
            )
            _method(target, 47, None, ctypes.POINTER(D2D1_COLOR_F))(
                target, ctypes.byref(color)
            )
            base_brush = self._brush(target, text_color)
            brushes.append(base_brush)
            offset = 0
            for text, ranges in lines:
                for start, length, name_color in ranges:
                    if length <= 0 or name_color == text_color:
                        continue
                    name_brush = self._brush(target, name_color)
                    brushes.append(name_brush)
                    try:
                        set_effect = _method(
                            layout,
                            38,
                            HRESULT,
                            ctypes.c_void_p,
                            DWRITE_TEXT_RANGE,
                        )
                        set_effect(
                            layout,
                            name_brush,
                            DWRITE_TEXT_RANGE(offset + start, length),
                        )
                    except Exception:
                        logger.debug("Could not apply per-name text colour", exc_info=True)
                offset += len(text.encode("utf-16-le")) // 2 + 1
            origin_x = float(right_margin) if alignment == "left" else float(-right_margin)
            _method(
                target,
                28,
                None,
                D2D1_POINT_2F,
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_int,
            )(
                target,
                D2D1_POINT_2F(origin_x, float(origin_y)),
                layout,
                base_brush,
                0,
            )
            _check(
                _method(target, 49, HRESULT, ctypes.c_void_p, ctypes.c_void_p)(
                    target, None, None
                ),
                "EndDraw",
            )
            return True
        finally:
            for brush in brushes:
                _release(brush.value or 0)
            _release(target.value or 0)
            _release(layout.value or 0)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        _release(self._format.value or 0)
        _release(self._d2d.value or 0)
        _release(self._dwrite.value or 0)


_renderer: TaskbarTextRenderer | None = None
_renderer_failed = False


def get_renderer() -> TaskbarTextRenderer | None:
    """Lazily create the shared renderer; return None when Direct2D is absent."""
    global _renderer, _renderer_failed
    if _renderer is not None or _renderer_failed:
        return _renderer
    try:
        _renderer = TaskbarTextRenderer()
    except Exception:
        _renderer_failed = True
        logger.exception("DirectWrite taskbar renderer is unavailable")
    return _renderer
