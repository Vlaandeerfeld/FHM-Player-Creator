"""
qt_templates.py
===============
Headless PyQt5 Georama-Bold template renderer for FHM 11 UI matching.
Generates pixel-crisp PNG templates on demand tailored to the active FHM 11
UI skin (`dark` or `default`) by auto-detecting `settings.dat` and reading
the corresponding `<skin>.qss` stylesheet and referenced PNG assets (with
calibrated built-in fallback palettes when the game install is unavailable).
"""

from __future__ import annotations

import dataclasses
import hashlib
import logging
import os
import re
import struct
import tempfile
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

import cv2
import numpy as np

from config_loader import get_assets_dir

logger = logging.getLogger("qt_templates")

RGB = Tuple[int, int, int]

_QT_APP = None
_FONT_FAMILY: Optional[str] = None
_CACHE_DIR = os.path.join(tempfile.gettempdir(), "fhm_player_creator_qt_cache")

_NAMED_COLORS: Dict[str, RGB] = {
    "white": (255, 255, 255),
    "black": (0, 0, 0),
    "gray": (128, 128, 128),
    "grey": (128, 128, 128),
    "lightgray": (211, 211, 211),
    "lightgrey": (211, 211, 211),
    "darkgray": (169, 169, 169),
    "darkgrey": (169, 169, 169),
    "silver": (192, 192, 192),
}

_STANDARD_INSTALL_DIRS = (
    r"C:\Program Files (x86)\Steam\steamapps\common\Franchise Hockey Manager 11",
    r"C:\Program Files (x86)\Out of the Park Developments\Franchise Hockey Manager 11",
    r"C:\Program Files\Out of the Park Developments\Franchise Hockey Manager 11",
)

_REGISTRY_SUBKEY = r"Software\OOTP Developments\Franchise Hockey Manager 11"


@dataclass(frozen=True)
class SkinTheme:
    skin_name: str
    is_dark: bool
    source: str
    detected_from: str
    topbar_bg: RGB
    topbar_fg: RGB
    dropdown_bg: RGB
    dropdown_fg: RGB
    button_bg: RGB
    button_fg: RGB
    dialog_button_bg: RGB
    dialog_button_fg: RGB
    modal_header_bg: RGB
    modal_header_fg: RGB
    list_row_bg: RGB
    list_row_fg: RGB
    exit_button_bg: RGB
    exit_button_fg: RGB


BUILTIN_SKIN_THEMES: Dict[str, SkinTheme] = {
    "dark": SkinTheme(
        skin_name="dark",
        is_dark=True,
        source="builtin fallback",
        detected_from="fallback",
        topbar_bg=(29, 29, 29),
        topbar_fg=(255, 255, 255),
        dropdown_bg=(153, 153, 153),
        dropdown_fg=(0, 0, 0),
        button_bg=(65, 66, 66),
        button_fg=(254, 254, 254),
        dialog_button_bg=(63, 64, 64),
        dialog_button_fg=(254, 254, 254),
        modal_header_bg=(110, 108, 109),
        modal_header_fg=(254, 254, 254),
        list_row_bg=(42, 43, 43),
        list_row_fg=(255, 255, 255),
        exit_button_bg=(0, 0, 0),
        exit_button_fg=(255, 255, 255),
    ),
    "default": SkinTheme(
        skin_name="default",
        is_dark=False,
        source="builtin fallback",
        detected_from="fallback",
        topbar_bg=(38, 38, 38),
        topbar_fg=(255, 255, 255),
        dropdown_bg=(204, 204, 204),
        dropdown_fg=(0, 0, 0),
        button_bg=(189, 189, 189),
        button_fg=(0, 0, 0),
        dialog_button_bg=(189, 189, 189),
        dialog_button_fg=(0, 0, 0),
        modal_header_bg=(0, 0, 0),
        modal_header_fg=(254, 254, 244),
        list_row_bg=(255, 255, 255),
        list_row_fg=(0, 0, 0),
        exit_button_bg=(254, 254, 244),
        exit_button_fg=(0, 0, 0),
    ),
}

_ACTIVE_THEME: Optional[SkinTheme] = None


def set_active_skin_theme(theme: SkinTheme) -> SkinTheme:
    """Set the module-wide active `SkinTheme` used when callers omit `theme`."""
    global _ACTIVE_THEME
    _ACTIVE_THEME = theme
    return theme


def get_active_skin_theme() -> SkinTheme:
    """Return the active `SkinTheme` (defaults to built-in `dark` if unset)."""
    if _ACTIVE_THEME is None:
        return BUILTIN_SKIN_THEMES["dark"]
    return _ACTIVE_THEME


def _rgb_luminance(rgb: RGB) -> float:
    return (rgb[0] + rgb[1] + rgb[2]) / 3.0


def _read_fhm_registry_value(value_name: str) -> Optional[str]:
    if os.name != "nt":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REGISTRY_SUBKEY) as key:
            val, _ = winreg.QueryValueEx(key, value_name)
            text = str(val or "").strip()
            return text or None
    except Exception:
        return None


def find_fhm_install_dir(custom_dir: str = "") -> Optional[str]:
    """Locate the FHM 11 installation directory containing `data/skins`."""
    candidates = []
    if custom_dir and custom_dir.strip():
        candidates.append(custom_dir.strip())
    reg_app = _read_fhm_registry_value("app_path")
    if reg_app:
        candidates.append(reg_app)
    candidates.extend(_STANDARD_INSTALL_DIRS)

    for cand in candidates:
        if os.path.isdir(os.path.join(cand, "data", "skins")):
            return cand
    return None


def _resolve_settings_dat_path(pref_dir: Optional[str] = None) -> Optional[str]:
    candidates = []
    if pref_dir and pref_dir.strip():
        pd = pref_dir.strip()
        candidates.append(os.path.join(pd, "config", "settings.dat"))
        candidates.append(os.path.join(pd, "settings.dat"))
    else:
        reg_pref = _read_fhm_registry_value("pref_data")
        if reg_pref:
            candidates.append(os.path.join(reg_pref, "config", "settings.dat"))
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            candidates.append(
                os.path.join(
                    appdata,
                    "Out of the Park Developments",
                    "Franchise Hockey Manager 11",
                    "config",
                    "settings.dat",
                )
            )
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def detect_active_fhm_skin(pref_dir: Optional[str] = None) -> Optional[str]:
    """
    Detect FHM 11's active skin (`'dark'` or `'default'`) from `settings.dat`.
    Scans for big-endian Qt5 UTF-16BE `QString` entries matching `'dark'` or `'default'`.
    """
    settings_path = _resolve_settings_dat_path(pref_dir=pref_dir)
    if not settings_path:
        return None
    try:
        with open(settings_path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        logger.debug("Could not read settings.dat (%s): %s", settings_path, exc)
        return None

    if len(data) < 6:
        return None

    # Exact UTF-16BE QString markers (case-insensitive scan over length-prefixed strings)
    hits = []
    n = len(data)
    for i in range(n - 4):
        qlen = struct.unpack(">I", data[i : i + 4])[0]
        if qlen not in (8, 14):  # "dark" (4 chars = 8B), "default" (7 chars = 14B)
            continue
        end = i + 4 + qlen
        if end > n:
            continue
        try:
            text = data[i + 4 : end].decode("utf-16be", errors="strict").strip().lower()
        except UnicodeDecodeError:
            continue
        if text in ("dark", "default"):
            hits.append(text)

    if hits:
        return hits[-1]
    return None


def _parse_qss_color(val: str) -> Optional[RGB]:
    if not val:
        return None
    s = val.strip()

    # Check rgba(...) / rgb(...)
    m_rgba = re.search(
        r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([0-9.]+))?\s*\)",
        s,
        flags=re.IGNORECASE,
    )
    if m_rgba:
        r, g, b = int(m_rgba.group(1)), int(m_rgba.group(2)), int(m_rgba.group(3))
        alpha_str = m_rgba.group(4)
        if alpha_str is not None:
            alpha = float(alpha_str)
            if alpha <= 0.0:
                return None
        return (
            max(0, min(255, r)),
            max(0, min(255, g)),
            max(0, min(255, b)),
        )

    # Check #RRGGBB or #RGB
    m_hex = re.search(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b", s)
    if m_hex:
        hx = m_hex.group(1)
        if len(hx) == 3:
            hx = "".join(ch * 2 for ch in hx)
        return (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16))

    # Check named colors (standalone token)
    for token in re.split(r"[\s,;]+", s.lower()):
        if token in _NAMED_COLORS:
            return _NAMED_COLORS[token]
    return None


def _extract_qss_url(val: str) -> Optional[str]:
    if not val:
        return None
    m = re.search(r"url\(\s*['\"]?\[%SKINPATH\]/([^'\")]+)['\"]?\s*\)", val, flags=re.IGNORECASE)
    if not m:
        return None
    return m.group(1).strip().replace("/", os.sep)


def _sample_skin_image_rgb(
    skin_dir: str, rel_path: str, y_override: Optional[int] = None
) -> Optional[RGB]:
    """Load a skin PNG using Unicode-safe `np.fromfile` + `cv2.imdecode` and sample RGB."""
    full_path = os.path.join(skin_dir, rel_path)
    if not os.path.isfile(full_path):
        return None
    try:
        buf = np.fromfile(full_path, dtype=np.uint8)
        img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    except Exception as exc:
        logger.debug("Failed to sample skin image %s: %s", full_path, exc)
        return None
    if img is None or img.size == 0:
        return None
    h, w = img.shape[:2]
    sy = h // 2 if y_override is None else max(0, min(h - 1, int(y_override)))
    sx = w // 2
    b, g, r = img[sy, sx]
    return (int(r), int(g), int(b))


def _parse_qss_blocks(qss_text: str) -> Dict[str, Dict[str, str]]:
    """Strip block comments and parse `selector { prop: val; ... }` blocks."""
    clean = re.sub(r"/\*.*?\*/", "", qss_text, flags=re.DOTALL)
    blocks: Dict[str, Dict[str, str]] = {}
    for m in re.finditer(r"([^{}]+?)\s*\{([^}]*)\}", clean):
        raw_sel = m.group(1).strip()
        if not raw_sel:
            continue
        lines = [ln.strip() for ln in raw_sel.splitlines() if ln.strip()]
        selector = lines[-1] if lines else raw_sel
        body = m.group(2)
        props: Dict[str, str] = {}
        for decl in body.split(";"):
            if ":" not in decl:
                continue
            prop, val = decl.split(":", 1)
            pk = prop.strip().lower()
            pv = val.strip()
            if pk and pv:
                props[pk] = pv
        if props:
            key = selector.lower()
            existing = blocks.get(key)
            if existing is None:
                blocks[key] = props
            else:
                existing.update(props)
    return blocks


def load_skin_theme_from_qss(
    skin_name: str, skin_dir: str, *, detected_from: str = "config"
) -> SkinTheme:
    """Parse `<skin_dir>/<skin_name>.qss` and sample referenced `[%SKINPATH]` PNGs."""
    sn = skin_name.strip().lower()
    if sn not in BUILTIN_SKIN_THEMES:
        sn = "dark"
    base = BUILTIN_SKIN_THEMES[sn]
    qss_path = os.path.join(skin_dir, f"{sn}.qss")
    if not os.path.isfile(qss_path):
        return dataclasses.replace(base, detected_from=detected_from)

    try:
        with open(qss_path, "r", encoding="utf-8", errors="ignore") as fh:
            qss_text = fh.read()
    except OSError as exc:
        logger.debug("Could not read QSS file %s: %s", qss_path, exc)
        return dataclasses.replace(base, detected_from=detected_from)

    blocks = _parse_qss_blocks(qss_text)

    topbar_bg, topbar_fg = base.topbar_bg, base.topbar_fg
    dropdown_bg, dropdown_fg = base.dropdown_bg, base.dropdown_fg
    button_bg, button_fg = base.button_bg, base.button_fg
    dialog_button_bg, dialog_button_fg = base.dialog_button_bg, base.dialog_button_fg
    modal_header_bg, modal_header_fg = base.modal_header_bg, base.modal_header_fg
    list_row_bg, list_row_fg = base.list_row_bg, base.list_row_fg
    exit_button_bg, exit_button_fg = base.exit_button_bg, base.exit_button_fg

    # Dropdown menu item (e.g. EDIT)
    dd_props = blocks.get("qmenu#upperareamenu::item", {})
    c = _parse_qss_color(dd_props.get("background-color") or dd_props.get("background", ""))
    if c:
        dropdown_bg = c
    c = _parse_qss_color(dd_props.get("color", ""))
    if c:
        dropdown_fg = c

    # Action button (CREATE PLAYER, SAVE, etc.)
    ab_props = blocks.get("qpushbutton#action_button", {})
    c = _parse_qss_color(ab_props.get("color", ""))
    if c:
        button_fg = c
    ab_url = _extract_qss_url(
        ab_props.get("border-image")
        or ab_props.get("background-image")
        or ab_props.get("background", "")
    )
    if ab_url:
        sampled = _sample_skin_image_rgb(skin_dir, ab_url)
        if sampled:
            button_bg = sampled

    # Dialog buttons (OK, CANCEL)
    db_props = blocks.get("qpushbutton#dialog_button_ok") or blocks.get("qpushbutton#dialog_button", {})
    c = _parse_qss_color(db_props.get("color", ""))
    if c:
        dialog_button_fg = c
    db_url = _extract_qss_url(
        db_props.get("border-image")
        or db_props.get("background-image")
        or db_props.get("background", "")
    )
    if db_url:
        sampled = _sample_skin_image_rgb(skin_dir, db_url)
        if sampled:
            dialog_button_bg = sampled

    # Modal header title text
    dh_props = blocks.get("qlabel#dialog_header", {})
    c = _parse_qss_color(dh_props.get("color", ""))
    if c:
        modal_header_fg = c

    # Modal background PNG -> header bar (y=20) & body/list background (center)
    pop_props = blocks.get("qwidget#popup", {})
    pop_url = _extract_qss_url(pop_props.get("border-image", ""))
    if pop_url:
        hdr_sample = _sample_skin_image_rgb(skin_dir, pop_url, y_override=20)
        if hdr_sample:
            modal_header_bg = hdr_sample
        body_sample = _sample_skin_image_rgb(skin_dir, pop_url)
        if body_sample:
            list_row_bg = body_sample

    # List row text (HeaderLabelBlack flips across Dark/Default skins)
    hlb_props = blocks.get("qlabel#headerlabelblack", {})
    c = _parse_qss_color(hlb_props.get("color", ""))
    if c:
        list_row_fg = c
    if abs(_rgb_luminance(list_row_fg) - _rgb_luminance(list_row_bg)) < 40.0:
        list_row_fg = (255, 255, 255) if _rgb_luminance(list_row_bg) < 128.0 else (0, 0, 0)

    # Start screen exit button
    ex_props = blocks.get("qpushbutton#start_screen_exit", {})
    c = _parse_qss_color(ex_props.get("background-color") or ex_props.get("background", ""))
    if c:
        exit_button_bg = c
    c = _parse_qss_color(ex_props.get("color", ""))
    if c:
        exit_button_fg = c

    # Top bar button texture
    tb_sample = _sample_skin_image_rgb(skin_dir, os.path.join("upper_area", "top_menu_up.png"))
    if tb_sample:
        topbar_bg = tb_sample

    is_dark = _rgb_luminance(list_row_bg) < 128.0

    return SkinTheme(
        skin_name=sn,
        is_dark=is_dark,
        source=f"qss ({qss_path})",
        detected_from=detected_from,
        topbar_bg=topbar_bg,
        topbar_fg=topbar_fg,
        dropdown_bg=dropdown_bg,
        dropdown_fg=dropdown_fg,
        button_bg=button_bg,
        button_fg=button_fg,
        dialog_button_bg=dialog_button_bg,
        dialog_button_fg=dialog_button_fg,
        modal_header_bg=modal_header_bg,
        modal_header_fg=modal_header_fg,
        list_row_bg=list_row_bg,
        list_row_fg=list_row_fg,
        exit_button_bg=exit_button_bg,
        exit_button_fg=exit_button_fg,
    )


def resolve_skin_theme(
    requested_skin: str = "auto",
    fhm_install_dir: str = "",
    pref_dir: Optional[str] = None,
    *,
    detected_from_override: Optional[str] = None,
) -> SkinTheme:
    """Resolve the active `SkinTheme` from config/CLI, `settings.dat`, and `<skin>.qss`."""
    req = str(requested_skin or "auto").strip().lower()
    if not req:
        req = "auto"
    if req == "light":
        req = "default"

    if req == "auto":
        detected = detect_active_fhm_skin(pref_dir=pref_dir)
        if detected in ("dark", "default"):
            skin_name = detected
            detected_from = detected_from_override or "settings.dat"
        else:
            skin_name = "dark"
            detected_from = detected_from_override or "fallback"
    elif req in ("dark", "default"):
        skin_name = req
        detected_from = detected_from_override or "config"
    else:
        raise ValueError(f"Invalid ui_skin '{requested_skin}' (expected 'auto', 'dark', or 'default')")

    install_dir = find_fhm_install_dir(fhm_install_dir)
    if install_dir:
        skin_dir = os.path.join(install_dir, "data", "skins", skin_name)
        qss_path = os.path.join(skin_dir, f"{skin_name}.qss")
        if os.path.isfile(qss_path):
            return load_skin_theme_from_qss(skin_name, skin_dir, detected_from=detected_from)

    return dataclasses.replace(BUILTIN_SKIN_THEMES[skin_name], detected_from=detected_from)


def _get_qt_app():
    global _QT_APP
    from PyQt5.QtWidgets import QApplication

    if _QT_APP is None:
        existing = QApplication.instance()
        if existing:
            _QT_APP = existing
        else:
            _QT_APP = QApplication(["fhm_player_creator", "-platform", "offscreen"])
    return _QT_APP


def get_georama_font(pixel_size: int = 13, bold: bool = True):
    global _FONT_FAMILY
    from PyQt5.QtGui import QFont, QFontDatabase

    _get_qt_app()
    db = QFontDatabase()

    if _FONT_FAMILY is None:
        candidates = [
            os.path.join(get_assets_dir(), "georama.ttf"),
        ]
        install_dir = find_fhm_install_dir()
        if install_dir:
            candidates.append(os.path.join(install_dir, "data", "fonts", "Georama-Bold.ttf"))
        candidates.extend(
            [
                r"C:\Program Files (x86)\Steam\steamapps\common\Franchise Hockey Manager 11\data\fonts\Georama-Bold.ttf",
                r"C:\Windows\Fonts\Georama-Bold.ttf",
            ]
        )
        for p in candidates:
            if os.path.isfile(p):
                fid = db.addApplicationFont(p)
                if fid != -1:
                    fams = db.applicationFontFamilies(fid)
                    if fams:
                        _FONT_FAMILY = fams[0]
                        logger.debug("Loaded Georama font from %s (%s)", p, _FONT_FAMILY)
                        break
        if _FONT_FAMILY is None:
            _FONT_FAMILY = "Georama" if "Georama" in db.families() else "Arial"
            logger.warning("Georama TTF not found; falling back to %s", _FONT_FAMILY)

    font = QFont(_FONT_FAMILY)
    font.setPixelSize(pixel_size)
    font.setBold(bold)
    return font


def render_text_template(
    text: str,
    bg_rgb: RGB,
    fg_rgb: RGB,
    pixel_size: int = 14,
    padding_x: int = 4,
    padding_y: int = 3,
    bold: bool = True,
    output_path: Optional[str] = None,
) -> str:
    """Render `text` using headless PyQt5 and return path to the saved PNG."""
    from PyQt5.QtCore import QRect, Qt
    from PyQt5.QtGui import QColor, QFontMetrics, QPainter, QPixmap

    _get_qt_app()
    font = get_georama_font(pixel_size=pixel_size, bold=bold)
    metrics = QFontMetrics(font)

    if hasattr(metrics, "horizontalAdvance"):
        text_w = metrics.horizontalAdvance(text)
    else:
        text_w = metrics.width(text)
    text_h = metrics.height()

    w = max(12, text_w + padding_x * 2)
    h = max(12, text_h + padding_y * 2)

    if output_path is None:
        os.makedirs(_CACHE_DIR, exist_ok=True)
        key = hashlib.md5(
            f"{text}|{bg_rgb}|{fg_rgb}|{pixel_size}|{padding_x}|{padding_y}|{bold}".encode("utf-8")
        ).hexdigest()[:12]
        safe = "".join(c if c.isalnum() else "_" for c in text)[:24]
        output_path = os.path.join(_CACHE_DIR, f"{safe}_{key}.png")
    else:
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)

    pixmap = QPixmap(w, h)
    pixmap.fill(QColor(bg_rgb[0], bg_rgb[1], bg_rgb[2]))

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.TextAntialiasing, True)
    painter.setFont(font)
    painter.setPen(QColor(fg_rgb[0], fg_rgb[1], fg_rgb[2]))
    painter.drawText(QRect(0, 0, w, h), Qt.AlignCenter, text)
    painter.end()

    if not pixmap.save(output_path, "PNG"):
        raise RuntimeError(f"Failed to save Qt5 template to {output_path}")
    return output_path


def generate_topbar_league_template(
    league_abbr: str,
    theme: Optional[SkinTheme] = None,
) -> str:
    """Bold league abbreviation (e.g. `CHE`) on FHM top bar."""
    t = theme or get_active_skin_theme()
    return render_text_template(
        text=league_abbr.strip().upper(),
        bg_rgb=t.topbar_bg,
        fg_rgb=t.topbar_fg,
        pixel_size=18,
        padding_x=4,
        padding_y=2,
        bold=True,
    )


def generate_dropdown_item_template(
    text: str,
    bg_rgb: Optional[RGB] = None,
    fg_rgb: Optional[RGB] = None,
    pixel_size: int = 14,
    theme: Optional[SkinTheme] = None,
) -> str:
    """Menu item (e.g. `EDIT`) on FHM upper-area dropdown row."""
    t = theme or get_active_skin_theme()
    return render_text_template(
        text=text.strip().upper(),
        bg_rgb=bg_rgb if bg_rgb is not None else t.dropdown_bg,
        fg_rgb=fg_rgb if fg_rgb is not None else t.dropdown_fg,
        pixel_size=pixel_size,
        padding_x=4,
        padding_y=2,
        bold=True,
    )


def generate_button_template(
    text: str,
    bg_rgb: Optional[RGB] = None,
    fg_rgb: Optional[RGB] = None,
    pixel_size: int = 13,
    theme: Optional[SkinTheme] = None,
) -> str:
    """Action button label (e.g. `CREATE PLAYER`, `SAVE`)."""
    t = theme or get_active_skin_theme()
    return render_text_template(
        text=text.strip().upper(),
        bg_rgb=bg_rgb if bg_rgb is not None else t.button_bg,
        fg_rgb=fg_rgb if fg_rgb is not None else t.button_fg,
        pixel_size=pixel_size,
        padding_x=6,
        padding_y=2,
        bold=True,
    )


def generate_dialog_button_template(
    text: str,
    bg_rgb: Optional[RGB] = None,
    fg_rgb: Optional[RGB] = None,
    pixel_size: int = 13,
    theme: Optional[SkinTheme] = None,
) -> str:
    """Dialog button label (e.g. `OK`, `CANCEL`)."""
    t = theme or get_active_skin_theme()
    return render_text_template(
        text=text.strip().upper(),
        bg_rgb=bg_rgb if bg_rgb is not None else t.dialog_button_bg,
        fg_rgb=fg_rgb if fg_rgb is not None else t.dialog_button_fg,
        pixel_size=pixel_size,
        padding_x=6,
        padding_y=2,
        bold=True,
    )


def generate_exit_button_template(
    text: str = "EXIT",
    bg_rgb: Optional[RGB] = None,
    fg_rgb: Optional[RGB] = None,
    pixel_size: int = 13,
    theme: Optional[SkinTheme] = None,
) -> str:
    """Start-screen exit button label."""
    t = theme or get_active_skin_theme()
    return render_text_template(
        text=text.strip().upper(),
        bg_rgb=bg_rgb if bg_rgb is not None else t.exit_button_bg,
        fg_rgb=fg_rgb if fg_rgb is not None else t.exit_button_fg,
        pixel_size=pixel_size,
        padding_x=6,
        padding_y=2,
        bold=True,
    )


def generate_modal_header_template(
    text: str = "CREATE PLAYER",
    theme: Optional[SkinTheme] = None,
) -> str:
    """Uppercase title on FHM modal title bar."""
    t = theme or get_active_skin_theme()
    return render_text_template(
        text=text.strip().upper(),
        bg_rgb=t.modal_header_bg,
        fg_rgb=t.modal_header_fg,
        pixel_size=16,
        padding_x=3,
        padding_y=2,
        bold=True,
    )


def generate_list_row_template(
    text: str,
    bg_rgb: Optional[RGB] = None,
    fg_rgb: Optional[RGB] = None,
    pixel_size: int = 13,
    theme: Optional[SkinTheme] = None,
) -> str:
    """Row text for list views (save selector, manager selector, status popups)."""
    t = theme or get_active_skin_theme()
    return render_text_template(
        text=text.strip(),
        bg_rgb=bg_rgb if bg_rgb is not None else t.list_row_bg,
        fg_rgb=fg_rgb if fg_rgb is not None else t.list_row_fg,
        pixel_size=pixel_size,
        padding_x=4,
        padding_y=2,
        bold=True,
    )
