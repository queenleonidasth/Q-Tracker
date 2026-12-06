"""Register the bundled UI font privately for this process.

Poppins is shipped with the app (SIL Open Font License) so the taskbar and
flyout look the same on every Windows install without touching the system font
registry.  ``AddFontResourceExW`` with ``FR_PRIVATE`` makes the faces visible
only to Q-Tracker.
"""

from __future__ import annotations

import ctypes
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

FR_PRIVATE = 0x10
UI_FONT_FAMILY = "Inter"
UI_FONT_FILES = (
    "Inter-Regular.ttf",
    "Inter-Medium.ttf",
    "Inter-SemiBold.ttf",
    "Inter-Bold.ttf",
    "Poppins-Regular.ttf",
    "Poppins-Medium.ttf",
    "Poppins-SemiBold.ttf",
    "Poppins-Bold.ttf",
)

_registered = False


def register_bundled_fonts(root: Path) -> bool:
    """Load the bundled font faces; return whether any face was registered."""
    global _registered
    if _registered:
        return True
    font_dir = Path(root) / "assets" / "fonts"
    if not font_dir.is_dir():
        return False
    try:
        gdi32 = ctypes.windll.gdi32
        add_font = gdi32.AddFontResourceExW
        add_font.argtypes = [ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
        add_font.restype = ctypes.c_int
    except (AttributeError, OSError):
        logger.warning("Bundled font support is unavailable")
        return False

    added = 0
    for filename in UI_FONT_FILES:
        path = font_dir / filename
        if not path.is_file():
            continue
        try:
            added += int(add_font(str(path), FR_PRIVATE, None) or 0)
        except OSError:
            logger.exception("Could not register bundled font %s", filename)
    _registered = added > 0
    return _registered
