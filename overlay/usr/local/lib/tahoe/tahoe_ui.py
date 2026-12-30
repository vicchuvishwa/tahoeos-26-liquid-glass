"""Shared v7.0 True Optical Liquid Glass engine, cached SDF Snell's Law refraction renderer, vector glyphs, and helpers for TahoeOS 26."""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import threading
from pathlib import Path
from typing import Callable, Dict

try:
    import numpy as np
    from PIL import Image, ImageFilter
    _HAS_OPTICS = True
except Exception:
    np = None  # type: ignore[assignment]
    Image = None  # type: ignore[assignment]
    ImageFilter = None  # type: ignore[assignment]
    _HAS_OPTICS = False

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PyQt6.QtWidgets import QWidget

CONFIG_DIR = Path.home() / ".config" / "tahoe"
CACHE_DIR = Path.home() / ".cache" / "tahoe"
STATE_FILE = CONFIG_DIR / "state.json"

ASSETS_DIR = Path("/usr/share/tahoe-assets")
WALLPAPER_LIGHT = ASSETS_DIR / "tahoe-26-light-wave.png"
WALLPAPER_LIGHT_1080 = ASSETS_DIR / "tahoe-26-light-wave-1080p.png"
WALLPAPER_DARK = ASSETS_DIR / "tahoe-26-dark-wave.png"
WALLPAPER_DARK_1080 = ASSETS_DIR / "tahoe-26-dark-wave-1080p.png"
PHOTO_MOUNTAIN = ASSETS_DIR / "tahoe-photo-mountain.png"
MENU_EMBLEM = ASSETS_DIR / "tahoe-menu-emblem.svg"
MENU_EMBLEM_DARK = ASSETS_DIR / "tahoe-menu-emblem-dark.svg"
FOLDERS_DIR = ASSETS_DIR / "folders"

DEFAULT_CONTROL_CENTER_LAYOUT = {
    "show_now_playing": True,
    "show_focus": True,
    "show_stage_manager": True,
    "show_mirroring": True,
    "show_display": True,
    "show_sound": True,
    "quick_toggles": ["theme", "calc", "timer", "capture"],
    "show_empty_slots": True,
}

DEFAULT_STATE = {
    "mode": "light",            # Legacy alias synced with "theme"
    "theme": "light",           # "light" (Azure Liquid Glass default) or "dark"
    "tint": "default",          # Legacy alias synced with "icon_tint"
    "icon_tint": "default",     # default, dark, clear, blue, purple, red, orange, yellow, green, grey
    "glass_mode": "smooth_vm",  # "smooth_vm" (cached optical SDF QPixmap) or "full_gpu"
    "glass_style": "liquid",    # "liquid" (true Snell's Law SDF refraction) or "frosted"
    "refraction": 1.0,          # 0.0 - 1.5 (bevel IOR warp strength)
    "dispersion": 0.5,          # 0.0 - 1.5 (RGB chromatic prism shimmer)
    "clarity": 0.85,            # 0.0 - 1.0 (interior transparency vs frost)
    "specular": 1.0,            # 0.0 - 1.5 (dual-lobe Fresnel rim catchlight)
    "accent": "#007AFF",
    "focus": False,
    "focus_label": "Personal",
    "airdrop": True,
    "stage_manager": False,
    "mirroring": False,
    "city": "San Francisco",
    "widget_photo": str(PHOTO_MOUNTAIN),
    "dock_size": 58,
    "control_center_edit": False,
    "control_center_layout": dict(DEFAULT_CONTROL_CENTER_LAYOUT),
}

# Pre-rendered glass surface cache (0 CPU per repaint -> silky 60fps in VirtualBox!)
_SURFACE_CACHE: Dict[tuple, QPixmap] = {}
_CACHE_MAX_ENTRIES = 220
_WALL_CACHE: Dict[tuple, "np.ndarray"] = {}
_STATE_CACHE_MTIME: int = -1
_STATE_CACHE_DATA: Dict = {}
_WALL_OVERRIDE_PATH: Path | None = None


def set_wallpaper_override(path: str | Path | None) -> None:
    """Optional override for offscreen preview rendering."""
    global _WALL_OVERRIDE_PATH
    _WALL_OVERRIDE_PATH = Path(path) if path else None
    _WALL_CACHE.clear()
    _SURFACE_CACHE.clear()


def clear_surface_cache() -> None:
    _SURFACE_CACHE.clear()


def _normalize_mode(val: str | None) -> str:
    if not val:
        return "light"
    return "dark" if str(val).strip().lower() == "dark" else "light"


def state_mtime_ns() -> int:
    try:
        return STATE_FILE.stat().st_mtime_ns if STATE_FILE.exists() else 0
    except Exception:
        return 0


def load_state() -> Dict:
    global _STATE_CACHE_MTIME, _STATE_CACHE_DATA
    mt = state_mtime_ns()
    if mt > 0 and mt == _STATE_CACHE_MTIME and _STATE_CACHE_DATA:
        out = dict(_STATE_CACHE_DATA)
        out["control_center_layout"] = dict(_STATE_CACHE_DATA.get("control_center_layout", DEFAULT_CONTROL_CENTER_LAYOUT))
        return out

    data = dict(DEFAULT_STATE)
    data["control_center_layout"] = dict(DEFAULT_CONTROL_CENTER_LAYOUT)
    try:
        if STATE_FILE.exists():
            raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if "theme" in raw and "mode" not in raw:
                    raw["mode"] = raw["theme"]
                elif "mode" in raw and "theme" not in raw:
                    raw["theme"] = raw["mode"]
                if "icon_tint" in raw and "tint" not in raw:
                    raw["tint"] = raw["icon_tint"]
                elif "tint" in raw and "icon_tint" not in raw:
                    raw["icon_tint"] = raw["tint"]
                layout_raw = raw.pop("control_center_layout", None)
                data.update(raw)
                if isinstance(layout_raw, dict):
                    merged = dict(DEFAULT_CONTROL_CENTER_LAYOUT)
                    merged.update(layout_raw)
                    data["control_center_layout"] = merged
    except Exception:
        pass
    data["mode"] = _normalize_mode(data.get("theme") or data.get("mode"))
    data["theme"] = data["mode"]
    for k, lo, hi, default in [
        ("refraction", 0.0, 1.5, 1.0),
        ("dispersion", 0.0, 1.5, 0.5),
        ("clarity", 0.0, 1.0, 0.85),
        ("specular", 0.0, 1.5, 1.0),
    ]:
        try:
            data[k] = max(lo, min(hi, float(data.get(k, default))))
        except Exception:
            data[k] = default
    _STATE_CACHE_MTIME = mt
    _STATE_CACHE_DATA = dict(data)
    _STATE_CACHE_DATA["control_center_layout"] = dict(data["control_center_layout"])
    return data


def save_state(updates: Dict) -> Dict:
    global _STATE_CACHE_MTIME, _STATE_CACHE_DATA
    data = load_state()
    u = dict(updates)
    if "theme" in u:
        m = _normalize_mode(u["theme"])
        u["theme"] = m
        u["mode"] = m
    elif "mode" in u:
        m = _normalize_mode(u["mode"])
        u["mode"] = m
        u["theme"] = m
    if "icon_tint" in u:
        u["tint"] = u["icon_tint"]
    elif "tint" in u:
        u["icon_tint"] = u["tint"]
    if "control_center_layout" in u and isinstance(u["control_center_layout"], dict):
        merged = dict(data.get("control_center_layout", DEFAULT_CONTROL_CENTER_LAYOUT))
        merged.update(u["control_center_layout"])
        u["control_center_layout"] = merged
    data.update(u)
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(STATE_FILE)
        _STATE_CACHE_MTIME = state_mtime_ns()
        _STATE_CACHE_DATA = dict(data)
    except Exception:
        pass
    return data


def get_optics(state: Dict | None = None) -> tuple[str, float, float, float, float]:
    st = state if state is not None else load_state()
    return (
        str(st.get("glass_style", "liquid")),
        round(float(st.get("refraction", 1.0)), 2),
        round(float(st.get("dispersion", 0.5)), 2),
        round(float(st.get("clarity", 0.85)), 2),
        round(float(st.get("specular", 1.0)), 2),
    )


def current_mode(mode: str | None = None) -> str:
    if mode:
        return _normalize_mode(mode)
    return _normalize_mode(load_state().get("theme", "light"))


def run_cmd(cmd: list[str], timeout: float = 2.0) -> str:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return (res.stdout or "").strip()
    except Exception:
        return ""


def run_cmd_async(cmd: list[str], timeout: float = 3.0, on_done: Callable[[str], None] | None = None) -> None:
    def _worker() -> None:
        out = run_cmd(cmd, timeout=timeout)
        if on_done:
            try:
                on_done(out)
            except Exception:
                pass
    threading.Thread(target=_worker, daemon=True).start()


def launch_detached(cmd: list[str]) -> None:
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except Exception:
        pass


def palette(mode: str | None = None) -> Dict[str, str]:
    m = current_mode(mode)
    if m == "dark":
        return {
            "mode": "dark",
            "glass_bg": "rgba(18, 28, 48, 192)",
            "glass_card": "rgba(255, 255, 255, 24)",
            "glass_card_hover": "rgba(255, 255, 255, 42)",
            "glass_border": "rgba(255, 255, 255, 86)",
            "glass_inner": "rgba(255, 255, 255, 40)",
            "text": "#F5F8FF",
            "text_muted": "rgba(232, 240, 255, 190)",
            "accent": "#0A84FF",
            "accent_soft": "rgba(10, 132, 255, 232)",
            "input_bg": "rgba(255, 255, 255, 26)",
            "pill_off": "rgba(255, 255, 255, 30)",
            "pill_on": "#0A84FF",
            "pill_on_text": "#FFFFFF",
            "slider_track": "rgba(255, 255, 255, 46)",
            "danger": "#FF453A",
            "drawer_bg": "rgba(24, 38, 66, 200)",
        }
    return {
        "mode": "light",
        "glass_bg": "rgba(232, 244, 255, 210)",
        "glass_card": "rgba(255, 255, 255, 134)",
        "glass_card_hover": "rgba(255, 255, 255, 186)",
        "glass_border": "rgba(255, 255, 255, 215)",
        "glass_inner": "rgba(255, 255, 255, 165)",
        "text": "#0F172A",
        "text_muted": "rgba(15, 23, 42, 168)",
        "accent": "#007AFF",
        "accent_soft": "rgba(0, 122, 255, 236)",
        "input_bg": "rgba(255, 255, 255, 182)",
        "pill_off": "rgba(255, 255, 255, 128)",
        "pill_on": "#007AFF",
        "pill_on_text": "#FFFFFF",
        "slider_track": "rgba(15, 23, 42, 34)",
        "danger": "#FF3B30",
        "drawer_bg": "rgba(164, 204, 238, 198)",
    }


def font_family() -> str:
    return "Inter"


def ui_font(size: int = 10, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFont(font_family(), size)
    f.setStyleHint(QFont.StyleHint.SansSerif)
    f.setWeight(weight)
    return f


def base_qss(mode: str | None = None) -> str:
    p = palette(mode)
    return f"""
    QWidget {{
        font-family: "Inter", "SF Pro Display", "Noto Sans", "Segoe UI", sans-serif;
        color: {p['text']};
        font-size: 13px;
    }}
    QFrame#GlassRoot {{
        background-color: {p['glass_bg']};
        border: 1.5px solid {p['glass_border']};
        border-radius: 24px;
    }}
    QFrame#GlassCard {{
        background-color: {p['glass_card']};
        border: 1px solid {p['glass_inner']};
        border-radius: 18px;
    }}
    QFrame#GlassCard:hover {{
        background-color: {p['glass_card_hover']};
    }}
    QPushButton#PillBtn {{
        background-color: {p['pill_off']};
        border: 1px solid {p['glass_inner']};
        border-radius: 18px;
        padding: 7px 14px;
        font-weight: 600;
        color: {p['text']};
    }}
    QPushButton#PillBtn:hover {{
        background-color: {p['glass_card_hover']};
    }}
    QPushButton#PillBtn[active="true"] {{
        background-color: {p['pill_on']};
        border: 1px solid rgba(255, 255, 255, 165);
        color: {p['pill_on_text']};
    }}
    QPushButton#CircleBtn {{
        background-color: {p['pill_off']};
        border: 1px solid {p['glass_inner']};
        border-radius: 20px;
        font-size: 14px;
        font-weight: 600;
        color: {p['text']};
    }}
    QPushButton#CircleBtn:hover {{
        background-color: {p['glass_card_hover']};
    }}
    QPushButton#CircleBtn[active="true"] {{
        background-color: {p['pill_on']};
        border: 1px solid rgba(255, 255, 255, 175);
        color: {p['pill_on_text']};
    }}
    QLineEdit, QTextEdit {{
        background-color: {p['input_bg']};
        border: 1px solid {p['glass_border']};
        border-radius: 16px;
        padding: 8px 12px;
        color: {p['text']};
        selection-background-color: {p['accent']};
        selection-color: white;
    }}
    QSlider::groove:horizontal {{
        height: 10px;
        border-radius: 5px;
        background: {p['slider_track']};
    }}
    QSlider::sub-page:horizontal {{
        height: 10px;
        border-radius: 5px;
        background: {p['accent_soft']};
    }}
    QSlider::handle:horizontal {{
        width: 24px;
        height: 16px;
        margin: -3px 0;
        border-radius: 8px;
        background: #FFFFFF;
        border: 1px solid rgba(0, 0, 0, 26);
    }}
    QScrollBar:vertical {{
        width: 6px;
        background: transparent;
        margin: 4px 0;
    }}
    QScrollBar::handle:vertical {{
        background: rgba(100, 120, 150, 105);
        border-radius: 3px;
        min-height: 24px;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}
    QListWidget {{
        background: transparent;
        border: none;
        outline: none;
    }}
    QListWidget::item {{
        padding: 8px 12px;
        border-radius: 12px;
        margin: 2px 0;
    }}
    QListWidget::item:selected {{
        background-color: {p['accent_soft']};
        color: #FFFFFF;
    }}
    QListWidget::item:hover:!selected {{
        background-color: {p['glass_card_hover']};
    }}
    QToolTip {{
        background-color: rgba(24, 38, 62, 236);
        color: #FFFFFF;
        border: 1px solid rgba(255, 255, 255, 118);
        border-radius: 8px;
        padding: 4px 8px;
        font-size: 11px;
    }}
    """


def apply_shadow(widget: QWidget, blur: int = 34, y: int = 12, alpha: int = 75) -> None:
    _ = (widget, blur, y, alpha)


def apply_overlay_flags(widget: QWidget, layer: str = "top", accepts_focus: bool = True) -> None:
    flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
    if layer == "bottom":
        flags |= Qt.WindowType.WindowStaysOnBottomHint
    elif layer in ("top", "popup"):
        flags |= Qt.WindowType.WindowStaysOnTopHint
    if not accepts_focus:
        flags |= Qt.WindowType.WindowDoesNotAcceptFocus
    widget.setWindowFlags(flags)
    widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    widget.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)


def set_prop(widget: QWidget, name: str, value) -> None:
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def is_offscreen() -> bool:
    return os.environ.get("QT_QPA_PLATFORM", "").lower() in ("offscreen", "minimal")


def ensure_overlay_platform() -> None:
    if os.environ.get("QT_QPA_PLATFORM"):
        return
    session = os.environ.get("XDG_SESSION_TYPE", "").lower()
    if session != "wayland" and not os.environ.get("WAYLAND_DISPLAY"):
        return
    display = os.environ.get("DISPLAY", "")
    if not display:
        env_out = run_cmd(["systemctl", "--user", "show-environment"], timeout=1.0)
        for line in env_out.splitlines():
            if line.startswith("DISPLAY=") and len(line) > 8:
                display = line.split("=", 1)[1].strip()
                break
    if not display:
        xdir = Path("/tmp/.X11-unix")
        if xdir.is_dir():
            socks = sorted(p.name for p in xdir.glob("X*") if p.name[1:].isdigit())
            if socks:
                display = f":{socks[0][1:]}"
    if display:
        os.environ["DISPLAY"] = display
        os.environ["QT_QPA_PLATFORM"] = "xcb"


def is_vm_env() -> bool:
    """Fast cached detection of VM / VirtualBox environment for cursor safety."""
    virt = os.environ.get("TAHOE_IS_VM")
    if virt == "1":
        return True
    try:
        for p in ("/sys/class/dmi/id/sys_vendor", "/sys/class/dmi/id/product_name"):
            if Path(p).is_file():
                txt = Path(p).read_text(encoding="utf-8", errors="ignore").lower()
                if any(k in txt for k in ("innotek", "virtualbox", "oracle", "vmware", "qemu", "kvm", "bochs")):
                    return True
    except Exception:
        pass
    return False


def set_interactive_cursor(widget: QWidget) -> None:
    """Use PointingHandCursor only on native bare-metal sessions.

    On VirtualBox/XWayland, rapid cursor-shape swaps between Wayland wl_pointer
    and XWayland xcb bitmaps (especially on frameless Tool windows) can cause
    cursor flicker or blanking on click; ArrowCursor stays 100% visible & crisp.
    """
    from PyQt6.QtGui import QCursor
    if is_vm_env() or os.environ.get("QT_QPA_PLATFORM", "").lower() == "xcb":
        widget.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
    else:
        widget.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))


_XRANDR_CACHE: tuple[float, tuple[int, int, int, int] | None] = (0.0, None)


def get_screen_bounds(widget: QWidget | None = None) -> tuple[int, int, int, int]:
    global _XRANDR_CACHE
    import time
    from PyQt6.QtGui import QCursor, QGuiApplication

    screen = None
    try:
        screen = QGuiApplication.screenAt(QCursor.pos())
    except Exception:
        pass
    if screen is None and widget is not None:
        try:
            screen = widget.screen()
        except Exception:
            pass
    if screen is None:
        screen = QGuiApplication.primaryScreen()

    left, top, sw, sh = 0, 0, 1280, 800
    if screen is not None:
        geo = screen.availableGeometry()
        if 320 <= geo.width() <= 7680 and 240 <= geo.height() <= 4320:
            left, top, sw, sh = geo.left(), geo.top(), geo.width(), geo.height()
        else:
            full = screen.geometry()
            if 320 <= full.width() <= 7680 and 240 <= full.height() <= 4320:
                left, top, sw, sh = full.left(), full.top(), full.width(), full.height()

    if not is_offscreen() and os.environ.get("DISPLAY"):
        now = time.monotonic()
        cached_t, cached_rect = _XRANDR_CACHE
        if cached_rect is None or (now - cached_t) > 3.0:
            xr = run_cmd(["xrandr", "--current"], timeout=1.0)
            parsed = None
            if xr:
                m = re.search(r"connected\s+(?:primary\s+)?(\d+)x(\d+)\+(\d+)\+(\d+)", xr)
                if m:
                    parsed = (int(m.group(3)), int(m.group(4)), int(m.group(1)), int(m.group(2)))
            _XRANDR_CACHE = (now, parsed)
            cached_rect = parsed
        if cached_rect is not None:
            xx, xy, xw, xh = cached_rect
            if xw >= 320 and xh >= 240 and (sw > xw or sh > xh or left < xx or left >= xx + xw):
                left, top, sw, sh = xx, xy, xw, xh
    return left, top, sw, sh


def get_full_screen_size(widget: QWidget | None = None) -> tuple[int, int, int, int]:
    """Return full physical monitor (left, top, w, h) for exact wallpaper sampling."""
    from PyQt6.QtGui import QCursor, QGuiApplication

    screen = None
    try:
        screen = QGuiApplication.screenAt(QCursor.pos())
    except Exception:
        pass
    if screen is None and widget is not None:
        try:
            screen = widget.screen()
        except Exception:
            pass
    if screen is None:
        screen = QGuiApplication.primaryScreen()

    if screen is not None:
        g = screen.geometry()
        if 320 <= g.width() <= 7680 and 240 <= g.height() <= 4320:
            return g.left(), g.top(), g.width(), g.height()
    return get_screen_bounds(widget)


def widget_screen_origin(widget: QWidget) -> tuple[int, int]:
    """Return widget top-left coordinates in active monitor space (screen_x, screen_y)."""
    sl, st, _sw, _sh = get_full_screen_size(widget)
    try:
        gp = widget.mapToGlobal(widget.rect().topLeft())
        return int(gp.x() - sl), int(gp.y() - st)
    except Exception:
        return 0, 0


def place_window(
    widget: QWidget,
    anchor: str,
    margin_x: int = 16,
    margin_y: int = 12,
    top_bar_min: int = 40,
) -> tuple[int, int]:
    left, top, sw, sh = get_screen_bounds(widget)
    eff_top = max(top + margin_y, top_bar_min)
    w = max(1, widget.width())
    h = max(1, widget.height())

    if anchor == "top_left":
        x, y = left + margin_x, eff_top
    elif anchor == "top_right":
        x, y = left + sw - w - margin_x, eff_top
    elif anchor == "top_center":
        x, y = left + (sw - w) // 2, max(top + 8, margin_y)
    elif anchor == "upper_center":
        x, y = left + (sw - w) // 2, max(eff_top, top + int(sh * 0.16))
    elif anchor == "game_hud":
        x, y = left + sw - w - margin_x, max(eff_top + 16, top + 56)
    else:
        x, y = left + (sw - w) // 2, top + (sh - h) // 2

    x = max(left, min(x, left + max(0, sw - w)))
    y = max(top, min(y, top + max(0, sh - h)))
    widget.move(int(x), int(y))
    return int(x), int(y)


def skip_taskbar(widget: QWidget) -> None:
    if is_offscreen() or not os.environ.get("DISPLAY"):
        return
    try:
        wid = int(widget.winId())
        if wid <= 0:
            return
        run_cmd_async(["wmctrl", "-i", "-r", hex(wid), "-b", "add,skip_taskbar,skip_pager"], timeout=1.5)
    except Exception:
        pass


# ===========================================================================
# v7.0 True Optical Liquid Glass Engine
# Continuous-curvature Squircle SDF + Snell's Law Edge Lensing +
# Chromatic Dispersion + Vibrancy Boost + Dual-Lobe Specular Fresnel Rim
# ===========================================================================

def _find_active_wallpaper(mode: str) -> Path | None:
    if _WALL_OVERRIDE_PATH and _WALL_OVERRIDE_PATH.is_file():
        return _WALL_OVERRIDE_PATH
    cands = (
        [WALLPAPER_DARK_1080, WALLPAPER_DARK, Path("/usr/share/wallpapers/MacTahoe-Dark/contents/images/3840x2160.jpeg")]
        if mode == "dark"
        else [WALLPAPER_LIGHT_1080, WALLPAPER_LIGHT, Path("/usr/share/wallpapers/MacTahoe-Light/contents/images/3840x2160.jpeg")]
    )
    for c in cands:
        if c.is_file():
            return c
    return None


def _get_wallpaper_array(mode: str, scr_w: int, scr_h: int) -> "np.ndarray":
    key = (str(_WALL_OVERRIDE_PATH or ""), mode, scr_w, scr_h)
    arr = _WALL_CACHE.get(key)
    if arr is not None:
        return arr

    wp = _find_active_wallpaper(mode)
    if wp is not None:
        try:
            im = Image.open(wp).convert("RGB")
            # Cover-crop identically to KDE Plasma's ScaledAndCropped wallpaper mode
            iw, ih = im.size
            scale = max(scr_w / max(1, iw), scr_h / max(1, ih))
            nw, nh = max(scr_w, int(round(iw * scale))), max(scr_h, int(round(ih * scale)))
            im = im.resize((nw, nh), Image.Resampling.BILINEAR)
            ox, oy = (nw - scr_w) // 2, (nh - scr_h) // 2
            im = im.crop((ox, oy, ox + scr_w, oy + scr_h))
            arr = np.asarray(im, dtype=np.float32) / 255.0
            if len(_WALL_CACHE) >= 4:
                _WALL_CACHE.clear()
            _WALL_CACHE[key] = arr
            return arr
        except Exception:
            pass

    # Clean azure wave fallback so optics never crash if wallpaper is absent
    yy, xx = np.mgrid[0:scr_h, 0:scr_w].astype(np.float32)
    t = np.clip((xx / max(1, scr_w)) * 0.6 + (yy / max(1, scr_h)) * 0.6, 0.0, 1.0)
    if mode == "dark":
        c0 = np.array([0.05, 0.14, 0.34], dtype=np.float32)
        c1 = np.array([0.04, 0.38, 0.85], dtype=np.float32)
    else:
        c0 = np.array([0.82, 0.89, 0.96], dtype=np.float32)
        c1 = np.array([0.03, 0.42, 0.92], dtype=np.float32)
    arr = c0[None, None, :] * (1.0 - t[:, :, None]) + c1[None, None, :] * t[:, :, None]
    _WALL_CACHE[key] = arr
    return arr


def _sample_bilinear(img: "np.ndarray", x: "np.ndarray", y: "np.ndarray") -> "np.ndarray":
    h, w, _ = img.shape
    xc = np.clip(x, 0.0, w - 1.001)
    yc = np.clip(y, 0.0, h - 1.001)
    x0 = np.floor(xc).astype(np.int32)
    y0 = np.floor(yc).astype(np.int32)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    wx = (xc - x0)[:, :, None]
    wy = (yc - y0)[:, :, None]
    top = img[y0, x0] * (1.0 - wx) + img[y0, x1] * wx
    bot = img[y1, x0] * (1.0 - wx) + img[y1, x1] * wx
    return top * (1.0 - wy) + bot * wy


def _boost_vibrancy(rgb: "np.ndarray", sat_mult: float = 1.35, lift: float = 0.0) -> "np.ndarray":
    lum = (rgb[:, :, 0] * 0.2126 + rgb[:, :, 1] * 0.7152 + rgb[:, :, 2] * 0.0722)[:, :, None]
    out = lum + (rgb - lum) * sat_mult + lift
    return np.clip(out, 0.0, 1.0)


def _compute_squircle_sdf(w: int, h: int, radius: float) -> "np.ndarray":
    """Continuous-curvature superellipse rounded-rect SDF (negative inside, 0 at edge)."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    hx = w * 0.5
    hy = h * 0.5
    px = np.abs(xx + 0.5 - hx)
    py = np.abs(yy + 0.5 - hy)
    r = float(min(radius, hx, hy))

    # True circles & full capsules stay exact L2; rectangular cards use Apple-like L3.2 squircle!
    is_capsule = r >= min(hx, hy) - 1.5
    p_exp = 2.0 if is_capsule else 3.2

    qx = np.maximum(px - (hx - r), 0.0)
    qy = np.maximum(py - (hy - r), 0.0)
    outer_dist = np.power(np.power(qx, p_exp) + np.power(qy, p_exp) + 1e-8, 1.0 / p_exp)
    inner_dist = np.minimum(np.maximum(px - (hx - r), py - (hy - r)), 0.0)
    return outer_dist + inner_dist - r


def render_liquid_glass_image(
    w: int,
    h: int,
    radius: float = 24.0,
    screen_x: int = 0,
    screen_y: int = 0,
    scr_w: int = 1280,
    scr_h: int = 800,
    mode: str = "light",
    variant: str = "clear",     # "clear" (optical glassy) | "regular" (readable frost + refractive rim)
    tint_top: tuple[int, int, int, int] = (255, 255, 255, 28),
    tint_bottom: tuple[int, int, int, int] = (225, 240, 255, 20),
    shadow_pad: int = 10,
    shadow_alpha: int = 56,
    refraction: float = 1.0,
    dispersion: float = 0.5,
    clarity: float = 0.85,
    specular: float = 1.0,
) -> "Image.Image":
    """Render a true optical Liquid Glass RGBA Pillow image via vectorized SDF Snell's Law math."""
    total_w = w + shadow_pad * 2
    total_h = h + shadow_pad * 2

    sd = _compute_squircle_sdf(w, h, radius)
    # Anti-aliased shape alpha mask (smooth 1.25px feather)
    alpha_mask = np.clip(0.5 - sd / 1.15, 0.0, 1.0)
    dist_in = np.maximum(-sd, 0.0)

    # Analytic bevel dome height & 3D surface normal N (tight Apple optical lens bevel!)
    bevel_w = float(min(max(7.0, min(w, h) * 0.16), 14.0))
    t = np.clip(dist_in / bevel_w, 0.0, 1.0)
    one_m_t = 1.0 - t
    z_raw = np.sqrt(np.maximum(1.0 - one_m_t * one_m_t, 0.0))
    slope = one_m_t / np.maximum(z_raw, 0.16)
    slope = np.minimum(slope, 3.8) * np.clip(t * 6.0 + 0.15, 0.0, 1.0)

    gy, gx = np.gradient(sd)
    gnorm = np.sqrt(gx * gx + gy * gy + 1e-6)
    ux = gx / gnorm
    uy = gy / gnorm

    nx = ux * slope * 0.50
    ny = uy * slope * 0.50
    nz = np.ones_like(nx)
    nlen = np.sqrt(nx * nx + ny * ny + nz * nz + 1e-6)
    nx /= nlen
    ny /= nlen
    nz /= nlen

    # Snell's Law refraction displacement (IOR ~ 1.18 - 1.24 at default refraction=1.0)
    ior = 1.0 + 0.24 * float(refraction)
    refract_k = (1.0 - 1.0 / max(1.001, ior)) * bevel_w * 3.1
    rim_lens = np.power(one_m_t, 1.55)
    dx_refract = -nx * refract_k * rim_lens
    dy_refract = -ny * refract_k * rim_lens

    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    base_x = screen_x + xx + dx_refract
    base_y = screen_y + yy + dy_refract

    wall = _get_wallpaper_array(mode, scr_w, scr_h)

    # Subtle chromatic dispersion strictly along curved refractive rim
    disp_amp = float(dispersion) * 2.2 * np.power(one_m_t, 2.0)
    if disp_amp.max() > 0.04:
        r_img = _sample_bilinear(wall, base_x + ux * disp_amp, base_y + uy * disp_amp)[:, :, 0]
        g_img = _sample_bilinear(wall, base_x, base_y)[:, :, 1]
        b_img = _sample_bilinear(wall, base_x - ux * disp_amp, base_y - uy * disp_amp)[:, :, 2]
        refracted = np.stack([r_img, g_img, b_img], axis=-1)
    else:
        refracted = _sample_bilinear(wall, base_x, base_y)

    # Clear vs Regular optical frost blur (Pillow C-fast GaussianBlur!)
    if variant == "regular":
        blur_r = max(3.5, 9.5 - clarity * 3.0)
        sat_mult = 1.18
        lift = 0.02 if mode == "light" else -0.02
    else:
        blur_r = max(0.8, (1.0 - clarity) * 8.0 + 0.8)
        sat_mult = 1.38 if mode == "light" else 1.42
        lift = 0.025 if mode == "light" else 0.0

    src_u8 = np.clip(refracted * 255.0, 0, 255).astype(np.uint8)
    blurred_u8 = np.asarray(
        Image.fromarray(src_u8, "RGB").filter(ImageFilter.GaussianBlur(radius=blur_r)),
        dtype=np.float32,
    ) / 255.0

    # Keep the bent outer rim razor-crisp (no foggy pillowing!)
    edge_clarity = np.clip(np.power(one_m_t, 1.35) * (0.86 if variant == "clear" else 0.52), 0.0, 0.88)[:, :, None]
    glass_rgb = blurred_u8 * (1.0 - edge_clarity) + refracted * edge_clarity
    glass_rgb = _boost_vibrancy(glass_rgb, sat_mult=sat_mult, lift=lift)

    # Subtle directional surface tint veil (top -> bottom)
    vt = ((xx / max(1, w)) * 0.35 + (yy / max(1, h)) * 0.65)[:, :, None]
    t0 = np.array([tint_top[0], tint_top[1], tint_top[2]], dtype=np.float32) / 255.0
    t1 = np.array([tint_bottom[0], tint_bottom[1], tint_bottom[2]], dtype=np.float32) / 255.0
    ta0 = tint_top[3] / 255.0
    ta1 = tint_bottom[3] / 255.0
    tint_rgb = t0[None, None, :] * (1.0 - vt) + t1[None, None, :] * vt
    tint_a = ta0 * (1.0 - vt) + ta1 * vt
    if variant == "clear" and max(ta0, ta1) < 0.72:
        tint_a = tint_a * (0.62 + (1.0 - clarity) * 0.85)
    glass_rgb = glass_rgb * (1.0 - tint_a) + tint_rgb * tint_a

    # Delicate inner caustic pool (tight, non-pillowy)
    caustic_dir = np.clip((xx / max(1, w) - 0.16) * 0.65 + (yy / max(1, h) - 0.18) * 0.65, 0.0, 1.0)
    caustic_band = np.exp(-np.power((dist_in - bevel_w * 0.68) / max(2.8, bevel_w * 0.42), 2.0))
    caustic = caustic_band * caustic_dir * 0.055 * float(specular)

    # Dual-lobe directional specular Fresnel rim!
    def _half(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
        hx_v, hy_v, hz_v = lx, ly, lz + 1.0
        ln = math.sqrt(hx_v * hx_v + hy_v * hy_v + hz_v * hz_v)
        return hx_v / ln, hy_v / ln, hz_v / ln

    h1 = _half(-0.62, -0.68, 0.39)
    h2 = _half(0.62, 0.68, 0.39)
    ndh1 = np.clip(nx * h1[0] + ny * h1[1] + nz * h1[2], 0.0, 1.0)
    ndh2 = np.clip(nx * h2[0] + ny * h2[1] + nz * h2[2], 0.0, 1.0)

    spec1 = np.power(ndh1, 136.0) * 1.18
    sheen1 = np.power(ndh1, 18.0) * 0.085 * one_m_t
    spec2 = np.power(ndh2, 92.0) * 0.56

    fresnel = np.power(1.0 - np.clip(nz, 0.0, 1.0), 3.8) * 0.46
    rim_1px = np.exp(-np.power(np.maximum(dist_in - 0.55, 0.0) / 0.80, 2.0))
    dir_weight = 0.22 + 0.78 * np.maximum(np.power(ndh1, 3.2), np.power(ndh2, 3.2) * 0.82)
    edge_hi = rim_1px * dir_weight * 0.92

    top_sweep = np.clip(1.0 - (yy / max(1, h)) * 2.4, 0.0, 1.0) * (0.06 if variant == "clear" else 0.04)

    light_add = (spec1 + sheen1 + spec2 + fresnel * 0.42 + edge_hi + caustic + top_sweep) * float(specular)
    # Very subtle prism cool-shift on razor rim
    glass_rgb[:, :, 0] = np.clip(glass_rgb[:, :, 0] + light_add * 0.97, 0.0, 1.0)
    glass_rgb[:, :, 1] = np.clip(glass_rgb[:, :, 1] + light_add * 0.99, 0.0, 1.0)
    glass_rgb[:, :, 2] = np.clip(glass_rgb[:, :, 2] + light_add * 1.03, 0.0, 1.0)

    # Assemble padded canvas with physical soft drop shadow
    canvas = np.zeros((total_h, total_w, 4), dtype=np.float32)
    if shadow_pad > 0 and shadow_alpha > 0:
        sh_mask = np.zeros((total_h, total_w), dtype=np.uint8)
        y_off = max(1, int(round(shadow_pad * 0.28)))
        sy0 = min(total_h - h, shadow_pad + y_off)
        sh_mask[sy0:sy0 + h, shadow_pad:shadow_pad + w] = np.clip(alpha_mask * 255.0, 0, 255).astype(np.uint8)
        sh_blur = np.asarray(
            Image.fromarray(sh_mask, "L").filter(ImageFilter.GaussianBlur(radius=max(2.5, shadow_pad * 0.52))),
            dtype=np.float32,
        ) / 255.0
        sh_a = np.clip(sh_blur * (shadow_alpha / 255.0) * 1.35, 0.0, 0.65)
        canvas[:, :, 0] = 0.015
        canvas[:, :, 1] = 0.075
        canvas[:, :, 2] = 0.200
        canvas[:, :, 3] = sh_a

    # Alpha-over the crisp optical glass layer onto the shadow canvas
    dst_r = canvas[shadow_pad:shadow_pad + h, shadow_pad:shadow_pad + w, :3]
    dst_a = canvas[shadow_pad:shadow_pad + h, shadow_pad:shadow_pad + w, 3]
    out_a = alpha_mask + dst_a * (1.0 - alpha_mask)
    safe_a = np.maximum(out_a, 1e-6)
    canvas[shadow_pad:shadow_pad + h, shadow_pad:shadow_pad + w, :3] = (
        glass_rgb * alpha_mask[:, :, None] + dst_r * (dst_a * (1.0 - alpha_mask))[:, :, None]
    ) / safe_a[:, :, None]
    canvas[shadow_pad:shadow_pad + h, shadow_pad:shadow_pad + w, 3] = out_a

    return Image.fromarray(np.clip(canvas * 255.0, 0, 255).astype(np.uint8), "RGBA")


def _pil_to_qpixmap(im: "Image.Image", dpr: float = 1.0) -> QPixmap:
    data = im.tobytes("raw", "RGBA")
    qi = QImage(data, im.width, im.height, im.width * 4, QImage.Format.Format_RGBA8888)
    pm = QPixmap.fromImage(qi.copy())
    pm.setDevicePixelRatio(dpr)
    return pm


def draw_hover_glint(p: QPainter, rect: QRectF, radius: float, rel_x: float = 0.5, rel_y: float = 0.25, alpha: int = 58) -> None:
    """Lightweight dynamic specular glint overlay on hover (zero shader recompute!)."""
    p.save()
    clip = QPainterPath()
    clip.addRoundedRect(rect, radius, radius)
    p.setClipPath(clip)
    cx = rect.left() + rect.width() * max(0.0, min(1.0, rel_x))
    cy = rect.top() + rect.height() * max(0.0, min(1.0, rel_y))
    rad = max(rect.width(), rect.height()) * 0.72
    g = QRadialGradient(QPointF(cx, cy), rad)
    g.setColorAt(0.0, QColor(255, 255, 255, alpha))
    g.setColorAt(0.45, QColor(220, 240, 255, int(alpha * 0.35)))
    g.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.fillRect(rect, g)
    p.restore()


def render_glass_pixmap(
    w: int,
    h: int,
    radius: float = 24.0,
    top_color: QColor | None = None,
    bottom_color: QColor | None = None,
    border_top: QColor | None = None,
    border_bottom: QColor | None = None,
    sheen_alpha: int = 44,
    shadow_pad: int = 0,
    shadow_alpha: int = 48,
    dpr: float = 1.0,
    *,
    widget: QWidget | None = None,
    screen_pos: tuple[int, int] | None = None,
    variant: str = "clear",
    optical: bool = True,
    mode: str | None = None,
) -> QPixmap:
    """Paint and cache a True Optical Liquid Glass surface (with graceful pure-Qt fallback)."""
    tc = top_color or QColor(255, 255, 255, 42)
    bc = bottom_color or QColor(225, 240, 255, 28)
    bt = border_top or QColor(255, 255, 255, 215)
    bb = border_bottom or QColor(255, 255, 255, 95)

    st = load_state()
    m = _normalize_mode(mode or st.get("theme", "light"))
    glass_style, refraction, dispersion, clarity, specular = get_optics(st)
    use_optical = bool(optical and _HAS_OPTICS and glass_style == "liquid" and w >= 16 and h >= 16)

    sx, sy, sw, sh = 0, 0, 1280, 800
    if use_optical:
        _sl, _st_y, sw, sh = get_full_screen_size(widget)
        if screen_pos is not None:
            sx, sy = int(screen_pos[0]), int(screen_pos[1])
        elif widget is not None:
            sx, sy = widget_screen_origin(widget)
        # Quantize position to 2px grid so minor jitter hits cache immediately!
        sx = (sx // 2) * 2
        sy = (sy // 2) * 2

    key = (
        w, h, round(radius, 1),
        tc.rgba(), bc.rgba(), bt.rgba(), bb.rgba(),
        sheen_alpha, shadow_pad, shadow_alpha, round(dpr, 2),
        use_optical, m, variant, sx, sy, sw, sh,
        refraction, dispersion, clarity, specular,
        str(_WALL_OVERRIDE_PATH or ""),
    )
    cached = _SURFACE_CACHE.get(key)
    if cached is not None:
        return cached

    if len(_SURFACE_CACHE) >= _CACHE_MAX_ENTRIES:
        _SURFACE_CACHE.clear()

    if use_optical:
        try:
            im = render_liquid_glass_image(
                w=w, h=h, radius=radius,
                screen_x=sx, screen_y=sy, scr_w=sw, scr_h=sh,
                mode=m, variant=variant,
                tint_top=(tc.red(), tc.green(), tc.blue(), tc.alpha()),
                tint_bottom=(bc.red(), bc.green(), bc.blue(), bc.alpha()),
                shadow_pad=shadow_pad, shadow_alpha=shadow_alpha,
                refraction=refraction, dispersion=dispersion,
                clarity=clarity, specular=specular,
            )
            pm = _pil_to_qpixmap(im, dpr=1.0)
            _SURFACE_CACHE[key] = pm
            return pm
        except Exception:
            pass

    # Pure-Qt fallback (dual-lobe specular rim + baked soft shadow)
    total_w = w + shadow_pad * 2
    total_h = h + shadow_pad * 2
    pm = QPixmap(max(1, int(total_w * dpr)), max(1, int(total_h * dpr)))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    rect = QRectF(shadow_pad + 0.75, shadow_pad + 0.75, w - 1.5, h - 1.5)
    r = min(radius, rect.width() / 2.0, rect.height() / 2.0)

    if shadow_pad > 0 and shadow_alpha > 0:
        steps = min(5, max(2, shadow_pad // 3))
        for i in range(steps, 0, -1):
            frac = i / steps
            spread = shadow_pad * frac * 0.72
            y_off = shadow_pad * frac * 0.28
            alpha = int(shadow_alpha * ((1.0 - frac * 0.78) ** 1.6) / steps * 2.1)
            sr = rect.adjusted(-spread, -spread + y_off, spread, spread + y_off)
            sp = QPainterPath()
            sp.addRoundedRect(sr, r + spread * 0.65, r + spread * 0.65)
            p.fillPath(sp, QColor(4, 22, 58, max(2, min(80, alpha))))

    path = QPainterPath()
    path.addRoundedRect(rect, r, r)

    grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    grad.setColorAt(0.0, tc)
    grad.setColorAt(1.0, bc)
    p.fillPath(path, grad)

    if sheen_alpha > 0:
        p.save()
        p.setClipPath(path)
        sheen = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + rect.height() * 0.48))
        sheen.setColorAt(0.0, QColor(255, 255, 255, sheen_alpha))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(rect, sheen)
        p.restore()

    bgrad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    bgrad.setColorAt(0.0, bt)
    bgrad.setColorAt(0.45, QColor(bt.red(), bt.green(), bt.blue(), 48))
    bgrad.setColorAt(0.55, QColor(bb.red(), bb.green(), bb.blue(), 42))
    bgrad.setColorAt(1.0, bb)
    p.setPen(QPen(QBrush(bgrad), 1.35))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)

    p.end()
    _SURFACE_CACHE[key] = pm
    return pm


def draw_rounded_pixmap(p: QPainter, target: QRectF, pix: QPixmap, radius: float) -> None:
    if pix.isNull():
        return
    p.save()
    clip = QPainterPath()
    clip.addRoundedRect(target, radius, radius)
    p.setClipPath(clip)
    scaled = pix.scaled(
        int(max(1, target.width())),
        int(max(1, target.height())),
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    sx = (scaled.width() - target.width()) / 2.0
    sy = (scaled.height() - target.height()) / 2.0
    p.drawPixmap(target.topLeft() - QPointF(sx, sy), scaled)
    p.restore()


# ---------------------------------------------------------------------------
# Crisp Painted Vector Glyphs (ZERO font/glyph-missing tofu issues!)
# ---------------------------------------------------------------------------

def draw_glyph(p: QPainter, kind: str, rect: QRectF, color: QColor, stroke: float = 1.9) -> None:
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    cx, cy = rect.center().x(), rect.center().y()
    s = min(rect.width(), rect.height())
    u = s / 24.0
    pen = QPen(color, max(1.0, stroke * u), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    if kind == "wifi":
        for r_u, start, span in [(8.5, 45, 90), (5.5, 45, 90), (2.6, 45, 90)]:
            r = r_u * u
            p.drawArc(QRectF(cx - r, cy + 4.5 * u - r, r * 2, r * 2), start * 16, span * 16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(QPointF(cx, cy + 5.2 * u), 1.65 * u, 1.65 * u)

    elif kind == "bluetooth":
        path = QPainterPath()
        path.moveTo(cx - 3.6 * u, cy - 3.8 * u)
        path.lineTo(cx + 4.0 * u, cy + 3.6 * u)
        path.lineTo(cx, cy + 7.5 * u)
        path.lineTo(cx, cy - 7.5 * u)
        path.lineTo(cx + 4.0 * u, cy - 3.6 * u)
        path.lineTo(cx - 3.6 * u, cy + 3.8 * u)
        p.drawPath(path)

    elif kind == "airdrop":
        for r_u in (7.5, 4.9, 2.3):
            r = r_u * u
            p.drawArc(QRectF(cx - r, cy - r, r * 2, r * 2), -42 * 16, 264 * 16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(QPointF(cx, cy + 1.0 * u), 1.35 * u, 1.35 * u)

    elif kind == "focus_person":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(QPointF(cx, cy - 3.2 * u), 3.0 * u, 3.0 * u)
        body = QPainterPath()
        body.moveTo(cx - 5.5 * u, cy + 6.4 * u)
        body.quadTo(cx - 5.0 * u, cy + 0.8 * u, cx, cy + 0.8 * u)
        body.quadTo(cx + 5.0 * u, cy + 0.8 * u, cx + 5.5 * u, cy + 6.4 * u)
        body.closeSubpath()
        p.drawPath(body)

    elif kind == "moon":
        outer = QPainterPath()
        outer.addEllipse(QPointF(cx, cy), 6.8 * u, 6.8 * u)
        cut = QPainterPath()
        cut.addEllipse(QPointF(cx + 3.2 * u, cy - 2.6 * u), 5.6 * u, 5.6 * u)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawPath(outer.subtracted(cut))

    elif kind == "sun":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(QPointF(cx, cy), 4.4 * u, 4.4 * u)
        p.setPen(pen)
        for i in range(8):
            ang = i * math.pi / 4.0
            p.drawLine(
                QPointF(cx + math.cos(ang) * 6.5 * u, cy + math.sin(ang) * 6.5 * u),
                QPointF(cx + math.cos(ang) * 8.6 * u, cy + math.sin(ang) * 8.6 * u),
            )

    elif kind == "sun_filled":
        p.setPen(Qt.PenStyle.NoPen)
        g = QRadialGradient(QPointF(cx - 1.5 * u, cy - 1.5 * u), 7.5 * u)
        g.setColorAt(0.0, QColor("#FFF275"))
        g.setColorAt(0.7, QColor("#FFD60A"))
        g.setColorAt(1.0, QColor("#FF9F0A"))
        p.setBrush(g)
        p.drawEllipse(QPointF(cx, cy), 6.2 * u, 6.2 * u)

    elif kind == "wind":
        p.drawLine(QPointF(cx - 6.8 * u, cy - 2.2 * u), QPointF(cx + 4.0 * u, cy - 2.2 * u))
        p.drawArc(QRectF(cx + 1.8 * u, cy - 6.2 * u, 4.2 * u, 4.0 * u), -90 * 16, 210 * 16)
        p.drawLine(QPointF(cx - 6.8 * u, cy + 1.6 * u), QPointF(cx + 6.0 * u, cy + 1.6 * u))
        p.drawLine(QPointF(cx - 4.2 * u, cy + 5.2 * u), QPointF(cx + 2.6 * u, cy + 5.2 * u))
        p.drawArc(QRectF(cx + 0.8 * u, cy + 5.2 * u, 3.6 * u, 3.4 * u), -110 * 16, 200 * 16)

    elif kind == "cloud":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(QPointF(cx - 3.6 * u, cy + 1.0 * u), 3.6 * u, 3.2 * u)
        p.drawEllipse(QPointF(cx + 0.2 * u, cy - 1.8 * u), 4.6 * u, 4.2 * u)
        p.drawEllipse(QPointF(cx + 4.0 * u, cy + 1.2 * u), 3.3 * u, 2.9 * u)
        p.drawRoundedRect(QRectF(cx - 6.8 * u, cy + 0.6 * u, 13.8 * u, 3.8 * u), 2.0 * u, 2.0 * u)

    elif kind == "rain":
        draw_glyph(p, "cloud", rect.adjusted(0, -2.2 * u, 0, -2.2 * u), color, stroke)
        p.setPen(pen)
        for dx in (-3.2, 0.2, 3.4):
            p.drawLine(QPointF(cx + dx * u, cy + 4.5 * u), QPointF(cx + (dx - 1.0) * u, cy + 7.2 * u))

    elif kind == "stage_manager":
        for dy in (-4.4, 0.0, 4.4):
            p.drawRoundedRect(QRectF(cx - 7.6 * u, cy + dy * u - 1.3 * u, 3.0 * u, 2.6 * u), 0.9 * u, 0.9 * u)
        p.drawRoundedRect(QRectF(cx - 2.4 * u, cy - 5.8 * u, 9.8 * u, 11.6 * u), 2.2 * u, 2.2 * u)

    elif kind == "mirroring":
        p.drawRoundedRect(QRectF(cx - 7.2 * u, cy - 5.6 * u, 10.6 * u, 8.2 * u), 1.8 * u, 1.8 * u)
        p.drawRoundedRect(QRectF(cx - 2.8 * u, cy - 2.0 * u, 10.0 * u, 7.6 * u), 1.8 * u, 1.8 * u)

    elif kind == "prev":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        for ox in (-5.0, 0.8):
            tri = QPainterPath()
            tri.moveTo(cx + ox * u, cy)
            tri.lineTo(cx + (ox + 5.6) * u, cy - 4.2 * u)
            tri.lineTo(cx + (ox + 5.6) * u, cy + 4.2 * u)
            tri.closeSubpath()
            p.drawPath(tri)

    elif kind == "next":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        for ox in (-5.6, 0.2):
            tri = QPainterPath()
            tri.moveTo(cx + (ox + 5.6) * u, cy)
            tri.lineTo(cx + ox * u, cy - 4.2 * u)
            tri.lineTo(cx + ox * u, cy + 4.2 * u)
            tri.closeSubpath()
            p.drawPath(tri)

    elif kind == "play":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        tri = QPainterPath()
        tri.moveTo(cx - 3.8 * u, cy - 5.8 * u)
        tri.lineTo(cx + 6.0 * u, cy)
        tri.lineTo(cx - 3.8 * u, cy + 5.8 * u)
        tri.closeSubpath()
        p.drawPath(tri)

    elif kind == "pause":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(cx - 4.6 * u, cy - 5.4 * u, 3.2 * u, 10.8 * u), 1.1 * u, 1.1 * u)
        p.drawRoundedRect(QRectF(cx + 1.4 * u, cy - 5.4 * u, 3.2 * u, 10.8 * u), 1.1 * u, 1.1 * u)

    elif kind == "speaker_low":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        sp = QPainterPath()
        sp.moveTo(cx - 3.6 * u, cy - 2.6 * u)
        sp.lineTo(cx - 1.2 * u, cy - 2.6 * u)
        sp.lineTo(cx + 2.4 * u, cy - 5.8 * u)
        sp.lineTo(cx + 2.4 * u, cy + 5.8 * u)
        sp.lineTo(cx - 1.2 * u, cy + 2.6 * u)
        sp.lineTo(cx - 3.6 * u, cy + 2.6 * u)
        sp.closeSubpath()
        p.drawPath(sp)

    elif kind == "speaker_high":
        draw_glyph(p, "speaker_low", rect.adjusted(-2 * u, 0, -2 * u, 0), color, stroke)
        p.setPen(pen)
        p.drawArc(QRectF(cx - 0.5 * u, cy - 3.2 * u, 4.4 * u, 6.4 * u), -52 * 16, 104 * 16)
        p.drawArc(QRectF(cx - 1.8 * u, cy - 5.6 * u, 8.2 * u, 11.2 * u), -52 * 16, 104 * 16)

    elif kind == "airplay":
        p.drawArc(QRectF(cx - 7.0 * u, cy - 5.6 * u, 14.0 * u, 11.2 * u), -52 * 16, 284 * 16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        tri = QPainterPath()
        tri.moveTo(cx, cy + 1.2 * u)
        tri.lineTo(cx - 4.4 * u, cy + 6.4 * u)
        tri.lineTo(cx + 4.4 * u, cy + 6.4 * u)
        tri.closeSubpath()
        p.drawPath(tri)

    elif kind == "contrast":
        p.drawEllipse(QPointF(cx, cy), 6.8 * u, 6.8 * u)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawPie(QRectF(cx - 6.8 * u, cy - 6.8 * u, 13.6 * u, 13.6 * u), 90 * 16, 180 * 16)

    elif kind == "calculator":
        p.drawRoundedRect(QRectF(cx - 5.8 * u, cy - 7.2 * u, 11.6 * u, 14.4 * u), 2.4 * u, 2.4 * u)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(cx - 3.6 * u, cy - 5.0 * u, 7.2 * u, 3.0 * u), 1.0 * u, 1.0 * u)
        for ry in (0.4, 3.4):
            for rx in (-2.5, 0.0, 2.5):
                p.drawEllipse(QPointF(cx + rx * u, cy + ry * u), 0.9 * u, 0.9 * u)

    elif kind == "timer":
        p.drawEllipse(QPointF(cx, cy + 1.0 * u), 6.2 * u, 6.2 * u)
        p.drawLine(QPointF(cx - 2.2 * u, cy - 7.2 * u), QPointF(cx + 2.2 * u, cy - 7.2 * u))
        p.drawLine(QPointF(cx, cy - 7.2 * u), QPointF(cx, cy - 5.2 * u))
        p.drawLine(QPointF(cx, cy + 1.0 * u), QPointF(cx + 2.8 * u, cy - 1.6 * u))

    elif kind == "capture":
        o = 6.6 * u
        ln = 3.2 * u
        for sx_d in (-1, 1):
            for sy_d in (-1, 1):
                px = cx + sx_d * o
                py = cy + sy_d * o
                p.drawLine(QPointF(px, py), QPointF(px - sx_d * ln, py))
                p.drawLine(QPointF(px, py), QPointF(px, py - sy_d * ln))
        p.drawEllipse(QPointF(cx, cy), 2.9 * u, 2.9 * u)

    elif kind == "camera":
        p.drawRoundedRect(QRectF(cx - 7.6 * u, cy - 4.4 * u, 15.2 * u, 10.6 * u), 2.4 * u, 2.4 * u)
        p.drawLine(QPointF(cx - 3.0 * u, cy - 4.4 * u), QPointF(cx - 1.8 * u, cy - 6.8 * u))
        p.drawLine(QPointF(cx - 1.8 * u, cy - 6.8 * u), QPointF(cx + 1.8 * u, cy - 6.8 * u))
        p.drawLine(QPointF(cx + 1.8 * u, cy - 6.8 * u), QPointF(cx + 3.0 * u, cy - 4.4 * u))
        p.drawEllipse(QPointF(cx, cy + 1.0 * u), 3.0 * u, 3.0 * u)

    elif kind == "waveform":
        for i, h_u in enumerate([2.6, 5.4, 7.6, 4.4, 2.4]):
            x = cx + (i - 2) * 3.2 * u
            p.drawLine(QPointF(x, cy - h_u * u), QPointF(x, cy + h_u * u))

    elif kind == "ai_knot":
        pen.setWidthF(max(1.3, 1.85 * u))
        p.setPen(pen)
        for i in range(6):
            p.save()
            p.translate(cx, cy)
            p.rotate(i * 60.0)
            path = QPainterPath()
            path.moveTo(0, -1.8 * u)
            path.cubicTo(4.2 * u, -2.0 * u, 5.6 * u, -6.2 * u, 0.8 * u, -7.2 * u)
            path.cubicTo(-2.6 * u, -7.6 * u, -4.4 * u, -4.2 * u, -2.2 * u, -1.2 * u)
            p.drawPath(path)
            p.restore()

    elif kind == "search":
        p.drawEllipse(QPointF(cx - 1.5 * u, cy - 1.5 * u), 5.6 * u, 5.6 * u)
        p.drawLine(QPointF(cx + 2.6 * u, cy + 2.6 * u), QPointF(cx + 7.2 * u, cy + 7.2 * u))

    elif kind == "apps":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        for r_i in (-4.4, 0.0, 4.4):
            for c_i in (-4.4, 0.0, 4.4):
                p.drawEllipse(QPointF(cx + c_i * u, cy + r_i * u), 1.45 * u, 1.45 * u)

    elif kind == "folder":
        f = QPainterPath()
        f.moveTo(cx - 7.4 * u, cy - 3.6 * u)
        f.lineTo(cx - 7.4 * u, cy - 5.2 * u)
        f.quadTo(cx - 7.4 * u, cy - 6.6 * u, cx - 5.8 * u, cy - 6.6 * u)
        f.lineTo(cx - 1.8 * u, cy - 6.6 * u)
        f.lineTo(cx - 0.2 * u, cy - 4.4 * u)
        f.lineTo(cx + 5.8 * u, cy - 4.4 * u)
        f.quadTo(cx + 7.4 * u, cy - 4.4 * u, cx + 7.4 * u, cy - 2.8 * u)
        f.lineTo(cx + 7.4 * u, cy + 5.0 * u)
        f.quadTo(cx + 7.4 * u, cy + 6.6 * u, cx + 5.8 * u, cy + 6.6 * u)
        f.lineTo(cx - 5.8 * u, cy + 6.6 * u)
        f.quadTo(cx - 7.4 * u, cy + 6.6 * u, cx - 7.4 * u, cy + 5.0 * u)
        f.closeSubpath()
        p.drawPath(f)

    elif kind == "actions":
        p.drawPolygon(QPolygonF([
            QPointF(cx, cy - 6.6 * u),
            QPointF(cx + 7.0 * u, cy - 2.6 * u),
            QPointF(cx, cy + 1.2 * u),
            QPointF(cx - 7.0 * u, cy - 2.6 * u),
        ]))
        p.drawLine(QPointF(cx - 7.0 * u, cy + 1.6 * u), QPointF(cx, cy + 5.4 * u))
        p.drawLine(QPointF(cx + 7.0 * u, cy + 1.6 * u), QPointF(cx, cy + 5.4 * u))

    elif kind == "clipboard":
        p.drawRoundedRect(QRectF(cx - 5.4 * u, cy - 5.2 * u, 10.8 * u, 12.6 * u), 2.0 * u, 2.0 * u)
        p.drawRoundedRect(QRectF(cx - 2.6 * u, cy - 7.0 * u, 5.2 * u, 3.0 * u), 1.0 * u, 1.0 * u)
        p.drawLine(QPointF(cx - 2.8 * u, cy - 0.5 * u), QPointF(cx + 2.8 * u, cy - 0.5 * u))
        p.drawLine(QPointF(cx - 2.8 * u, cy + 3.0 * u), QPointF(cx + 2.0 * u, cy + 3.0 * u))

    elif kind == "minus":
        p.drawLine(QPointF(cx - 4.4 * u, cy), QPointF(cx + 4.4 * u, cy))

    elif kind == "plus":
        p.drawLine(QPointF(cx - 4.4 * u, cy), QPointF(cx + 4.4 * u, cy))
        p.drawLine(QPointF(cx, cy - 4.4 * u), QPointF(cx, cy + 4.4 * u))

    elif kind == "note":
        p.drawRoundedRect(QRectF(cx - 6.0 * u, cy - 6.4 * u, 12.0 * u, 12.8 * u), 2.2 * u, 2.2 * u)
        p.drawLine(QPointF(cx - 3.0 * u, cy - 2.2 * u), QPointF(cx + 3.0 * u, cy - 2.2 * u))
        p.drawLine(QPointF(cx - 3.0 * u, cy + 1.2 * u), QPointF(cx + 1.6 * u, cy + 1.2 * u))

    elif kind == "bulb":
        p.drawEllipse(QPointF(cx, cy - 1.8 * u), 4.8 * u, 4.8 * u)
        p.drawLine(QPointF(cx - 2.2 * u, cy + 4.6 * u), QPointF(cx + 2.2 * u, cy + 4.6 * u))
        p.drawLine(QPointF(cx - 1.6 * u, cy + 6.8 * u), QPointF(cx + 1.6 * u, cy + 6.8 * u))

    elif kind == "video":
        p.drawRoundedRect(QRectF(cx - 7.4 * u, cy - 4.6 * u, 10.6 * u, 9.2 * u), 2.2 * u, 2.2 * u)
        p.drawPolygon(QPolygonF([
            QPointF(cx + 3.4 * u, cy - 1.6 * u),
            QPointF(cx + 7.6 * u, cy - 4.0 * u),
            QPointF(cx + 7.6 * u, cy + 4.0 * u),
            QPointF(cx + 3.4 * u, cy + 1.6 * u),
        ]))

    elif kind == "mic":
        p.drawRoundedRect(QRectF(cx - 2.8 * u, cy - 6.6 * u, 5.6 * u, 8.6 * u), 2.8 * u, 2.8 * u)
        p.drawArc(QRectF(cx - 5.2 * u, cy - 2.2 * u, 10.4 * u, 7.6 * u), 180 * 16, 180 * 16)
        p.drawLine(QPointF(cx, cy + 5.4 * u), QPointF(cx, cy + 7.8 * u))

    elif kind == "screen":
        p.drawRoundedRect(QRectF(cx - 7.2 * u, cy - 5.4 * u, 14.4 * u, 9.8 * u), 2.0 * u, 2.0 * u)
        p.drawLine(QPointF(cx - 3.0 * u, cy + 6.6 * u), QPointF(cx + 3.0 * u, cy + 6.6 * u))

    elif kind == "music_shazam":
        p.drawArc(QRectF(cx - 4.8 * u, cy - 5.6 * u, 7.4 * u, 7.4 * u), 45 * 16, 190 * 16)
        p.drawArc(QRectF(cx - 2.6 * u, cy - 1.8 * u, 7.4 * u, 7.4 * u), -135 * 16, 190 * 16)

    elif kind == "alarm":
        p.drawEllipse(QPointF(cx, cy + 0.8 * u), 5.6 * u, 5.6 * u)
        p.drawLine(QPointF(cx, cy - 2.2 * u), QPointF(cx, cy + 1.0 * u))
        p.drawLine(QPointF(cx, cy + 1.0 * u), QPointF(cx + 2.4 * u, cy + 2.4 * u))
        p.drawLine(QPointF(cx - 5.8 * u, cy - 5.0 * u), QPointF(cx - 3.4 * u, cy - 6.8 * u))
        p.drawLine(QPointF(cx + 5.8 * u, cy - 5.0 * u), QPointF(cx + 3.4 * u, cy - 6.8 * u))

    elif kind == "send":
        p.drawPolygon(QPolygonF([
            QPointF(cx - 6.4 * u, cy - 0.6 * u),
            QPointF(cx + 6.8 * u, cy - 6.2 * u),
            QPointF(cx + 1.0 * u, cy + 6.8 * u),
            QPointF(cx - 0.8 * u, cy + 1.2 * u),
        ]))

    elif kind == "photo":
        p.drawRoundedRect(QRectF(cx - 6.6 * u, cy - 5.2 * u, 13.2 * u, 10.4 * u), 2.0 * u, 2.0 * u)
        p.drawEllipse(QPointF(cx - 2.8 * u, cy - 1.8 * u), 1.4 * u, 1.4 * u)
        p.drawLine(QPointF(cx - 5.4 * u, cy + 4.0 * u), QPointF(cx - 1.0 * u, cy - 0.2 * u))
        p.drawLine(QPointF(cx - 1.0 * u, cy - 0.2 * u), QPointF(cx + 1.8 * u, cy + 2.4 * u))
        p.drawLine(QPointF(cx + 1.8 * u, cy + 2.4 * u), QPointF(cx + 4.0 * u, cy + 0.6 * u))
        p.drawLine(QPointF(cx + 4.0 * u, cy + 0.6 * u), QPointF(cx + 5.6 * u, cy + 4.0 * u))

    elif kind == "rocket":
        p.drawPolygon(QPolygonF([
            QPointF(cx, cy - 7.4 * u),
            QPointF(cx + 3.8 * u, cy - 1.6 * u),
            QPointF(cx + 3.2 * u, cy + 4.0 * u),
            QPointF(cx - 3.2 * u, cy + 4.0 * u),
            QPointF(cx - 3.8 * u, cy - 1.6 * u),
        ]))
        p.drawEllipse(QPointF(cx, cy - 1.6 * u), 1.4 * u, 1.4 * u)
        p.drawLine(QPointF(cx - 3.2 * u, cy + 2.0 * u), QPointF(cx - 6.0 * u, cy + 5.2 * u))
        p.drawLine(QPointF(cx + 3.2 * u, cy + 2.0 * u), QPointF(cx + 6.0 * u, cy + 5.2 * u))

    elif kind == "controller":
        p.drawRoundedRect(QRectF(cx - 7.8 * u, cy - 4.0 * u, 15.6 * u, 8.6 * u), 4.2 * u, 4.2 * u)
        p.drawLine(QPointF(cx - 4.6 * u, cy), QPointF(cx - 2.0 * u, cy))
        p.drawLine(QPointF(cx - 3.3 * u, cy - 1.3 * u), QPointF(cx - 3.3 * u, cy + 1.3 * u))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(QPointF(cx + 2.8 * u, cy - 0.8 * u), 0.9 * u, 0.9 * u)
        p.drawEllipse(QPointF(cx + 4.6 * u, cy + 0.8 * u), 0.9 * u, 0.9 * u)

    elif kind == "butterfly":
        p.setPen(Qt.PenStyle.NoPen)
        lw = QPainterPath()
        lw.moveTo(cx, cy)
        lw.cubicTo(cx - 7.2 * u, cy - 8.2 * u, cx - 9.2 * u, cy + 1.0 * u, cx - 2.2 * u, cy + 1.4 * u)
        lw.cubicTo(cx - 7.6 * u, cy + 3.2 * u, cx - 4.8 * u, cy + 8.6 * u, cx, cy + 3.2 * u)
        lw.closeSubpath()
        lg = QLinearGradient(cx - 8 * u, cy - 6 * u, cx, cy + 6 * u)
        lg.setColorAt(0.0, QColor("#A855F7"))
        lg.setColorAt(0.55, QColor("#6366F1"))
        lg.setColorAt(1.0, QColor("#3B82F6"))
        p.fillPath(lw, lg)

        rw = QPainterPath()
        rw.moveTo(cx, cy)
        rw.cubicTo(cx + 7.2 * u, cy - 8.2 * u, cx + 9.2 * u, cy + 1.0 * u, cx + 2.2 * u, cy + 1.4 * u)
        rw.cubicTo(cx + 7.6 * u, cy + 3.2 * u, cx + 4.8 * u, cy + 8.6 * u, cx, cy + 3.2 * u)
        rw.closeSubpath()
        rg = QLinearGradient(cx + 8 * u, cy - 6 * u, cx, cy + 6 * u)
        rg.setColorAt(0.0, QColor("#F472B6"))
        rg.setColorAt(0.55, QColor("#FB7185"))
        rg.setColorAt(1.0, QColor("#FB923C"))
        p.fillPath(rw, rg)

    elif kind == "sparkle_orb":
        g = QLinearGradient(rect.topLeft(), rect.bottomRight())
        g.setColorAt(0.0, QColor("#38BDF8"))
        g.setColorAt(0.35, QColor("#A855F7"))
        g.setColorAt(0.7, QColor("#EC4899"))
        g.setColorAt(1.0, QColor("#FB923C"))
        p.setPen(QPen(QBrush(g), max(1.6, 2.4 * u)))
        p.drawEllipse(QPointF(cx, cy), 6.2 * u, 6.2 * u)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        star = QPainterPath()
        star.moveTo(cx, cy - 3.6 * u)
        star.quadTo(cx + 0.6 * u, cy - 0.6 * u, cx + 3.6 * u, cy)
        star.quadTo(cx + 0.6 * u, cy + 0.6 * u, cx, cy + 3.6 * u)
        star.quadTo(cx - 0.6 * u, cy + 0.6 * u, cx - 3.6 * u, cy)
        star.quadTo(cx - 0.6 * u, cy - 0.6 * u, cx, cy - 3.6 * u)
        p.drawPath(star)

    elif kind == "tahoe_logo":
        p.setPen(Qt.PenStyle.NoPen)
        bg = QLinearGradient(rect.topLeft(), rect.bottomRight())
        bg.setColorAt(0.0, QColor("#93C5FD"))
        bg.setColorAt(0.5, QColor("#2563EB"))
        bg.setColorAt(1.0, QColor("#06B6D4"))
        p.setBrush(bg)
        p.drawRoundedRect(rect.adjusted(1.5 * u, 1.5 * u, -1.5 * u, -1.5 * u), 5.6 * u, 5.6 * u)
        wave = QPainterPath()
        wave.moveTo(rect.left() + 1.5 * u, cy + 3.5 * u)
        wave.cubicTo(cx - 3 * u, cy - 3.5 * u, cx + 2 * u, cy + 5.0 * u, rect.right() - 1.5 * u, cy - 2.0 * u)
        wave.lineTo(rect.right() - 1.5 * u, rect.bottom() - 1.5 * u)
        wave.lineTo(rect.left() + 1.5 * u, rect.bottom() - 1.5 * u)
        wave.closeSubpath()
        p.setBrush(QColor(255, 255, 255, 92))
        p.drawPath(wave)
        p.setPen(QPen(QColor(255, 255, 255, 190), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(1.5 * u, 1.5 * u, -1.5 * u, -1.5 * u), 5.6 * u, 5.6 * u)

    p.restore()


def paint_mountain_fallback(w: int, h: int, radius: float = 22.0) -> QPixmap:
    pm = QPixmap(w, h)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
    p.setClipPath(clip)

    sky = QLinearGradient(0, 0, 0, h * 0.58)
    sky.setColorAt(0.0, QColor("#6EA4D6"))
    sky.setColorAt(0.55, QColor("#A9C8E4"))
    sky.setColorAt(1.0, QColor("#D5E4F0"))
    p.fillRect(0, 0, w, h, sky)

    p.setPen(Qt.PenStyle.NoPen)
    for cx, cy, rw, rh, alpha in [
        (0.28, 0.24, 0.42, 0.16, 175),
        (0.66, 0.18, 0.52, 0.18, 195),
        (0.48, 0.30, 0.58, 0.14, 150),
    ]:
        g = QRadialGradient(QPointF(w * cx, h * cy), w * rw * 0.5)
        g.setColorAt(0.0, QColor(255, 255, 255, alpha))
        g.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setBrush(g)
        p.drawEllipse(QRectF(w * (cx - rw / 2), h * (cy - rh / 2), w * rw, h * rh))

    far = QPainterPath()
    far.moveTo(0, h * 0.62)
    far.lineTo(w * 0.18, h * 0.48)
    far.lineTo(w * 0.44, h * 0.54)
    far.lineTo(w * 0.72, h * 0.44)
    far.lineTo(w, h * 0.52)
    far.lineTo(w, h)
    far.lineTo(0, h)
    far.closeSubpath()
    fg = QLinearGradient(0, h * 0.42, 0, h * 0.72)
    fg.setColorAt(0.0, QColor("#4D6A88"))
    fg.setColorAt(1.0, QColor("#2D4A5E"))
    p.fillPath(far, fg)

    mid = QPainterPath()
    mid.moveTo(0, h * 0.66)
    mid.quadraticCurveTo(w * 0.28, h * 0.46, w * 0.54, h * 0.40)
    mid.quadraticCurveTo(w * 0.78, h * 0.45, w, h * 0.64)
    mid.lineTo(w, h)
    mid.lineTo(0, h)
    mid.closeSubpath()
    mg = QLinearGradient(0, h * 0.38, w * 0.3, h)
    mg.setColorAt(0.0, QColor("#36504B"))
    mg.setColorAt(0.45, QColor("#2B473E"))
    mg.setColorAt(1.0, QColor("#182B24"))
    p.fillPath(mid, mg)

    front = QPainterPath()
    front.moveTo(0, h * 0.78)
    front.quadraticCurveTo(w * 0.36, h * 0.62, w * 0.72, h * 0.80)
    front.lineTo(w, h * 0.74)
    front.lineTo(w, h)
    front.lineTo(0, h)
    front.closeSubpath()
    p.fillPath(front, QColor("#1E3328"))
    p.end()
    return pm


def paint_mac_folder(
    size: int,
    top_hex: str = "#5EC2FF",
    bottom_hex: str = "#1C86EE",
    symbol: str = "",
    rainbow: bool = False,
) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    s = float(size)
    u = s / 64.0

    tab = QPainterPath()
    tab.moveTo(5 * u, 16 * u)
    tab.quadTo(5 * u, 11 * u, 10 * u, 11 * u)
    tab.lineTo(24 * u, 11 * u)
    tab.quadTo(27 * u, 11 * u, 29 * u, 14 * u)
    tab.lineTo(32 * u, 18 * u)
    tab.lineTo(54 * u, 18 * u)
    tab.quadTo(59 * u, 18 * u, 59 * u, 23 * u)
    tab.lineTo(59 * u, 48 * u)
    tab.quadTo(59 * u, 53 * u, 54 * u, 53 * u)
    tab.lineTo(10 * u, 53 * u)
    tab.quadTo(5 * u, 53 * u, 5 * u, 48 * u)
    tab.closeSubpath()

    if rainbow:
        tg = QLinearGradient(5 * u, 12 * u, 59 * u, 12 * u)
        tg.setColorAt(0.0, QColor("#0284C7"))
        tg.setColorAt(0.25, QColor("#16A34A"))
        tg.setColorAt(0.5, QColor("#EAB308"))
        tg.setColorAt(0.75, QColor("#F97316"))
        tg.setColorAt(1.0, QColor("#DC2626"))
        p.fillPath(tab, tg)
    else:
        p.fillPath(tab, QColor(bottom_hex).darker(118))

    body = QPainterPath()
    body.addRoundedRect(QRectF(5 * u, 21 * u, 54 * u, 33 * u), 6.5 * u, 6.5 * u)
    if rainbow:
        bg = QLinearGradient(5 * u, 21 * u, 59 * u, 54 * u)
        bg.setColorAt(0.0, QColor("#38BDF8"))
        bg.setColorAt(0.28, QColor("#4ADE80"))
        bg.setColorAt(0.52, QColor("#FACC15"))
        bg.setColorAt(0.76, QColor("#FB923C"))
        bg.setColorAt(1.0, QColor("#F43F5E"))
        p.fillPath(body, bg)
    else:
        bg = QLinearGradient(0, 21 * u, 0, 54 * u)
        bg.setColorAt(0.0, QColor(top_hex))
        bg.setColorAt(1.0, QColor(bottom_hex))
        p.fillPath(body, bg)

    p.setPen(QPen(QColor(255, 255, 255, 165), max(1.0, 1.3 * u)))
    p.drawLine(QPointF(11 * u, 22.2 * u), QPointF(53 * u, 22.2 * u))

    if symbol:
        f = QFont("Noto Color Emoji", int(18 * u))
        p.setFont(f)
        p.setPen(QColor(255, 255, 255, 228))
        p.drawText(QRectF(5 * u, 23 * u, 54 * u, 30 * u), Qt.AlignmentFlag.AlignCenter, symbol)

    p.end()
    return pm


def make_tahoe_size(w: int, h: int) -> QSize:
    return QSize(max(1, int(w)), max(1, int(h)))
