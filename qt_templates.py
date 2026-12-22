"""
qt_templates.py
===============
Headless PyQt5 Georama-Bold template renderer for FHM 11 UI matching.
Generates pixel-crisp PNG templates on demand so any variable league name,
manager name, menu item, or button can be matched via OpenCV.
"""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from typing import Optional, Tuple

from config_loader import get_assets_dir

logger = logging.getLogger("qt_templates")

_QT_APP = None
_FONT_FAMILY: Optional[str] = None
_CACHE_DIR = os.path.join(tempfile.gettempdir(), "fhm_player_creator_qt_cache")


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
            r"C:\Program Files (x86)\Steam\steamapps\common\Franchise Hockey Manager 11\data\fonts\Georama-Bold.ttf",
            r"C:\Windows\Fonts\Georama-Bold.ttf",
        ]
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
    bg_rgb: Tuple[int, int, int],
    fg_rgb: Tuple[int, int, int],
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


def generate_topbar_league_template(league_abbr: str) -> str:
    """White bold league abbreviation (e.g. `CHE`) on FHM top bar (`#1d1d1d`)."""
    return render_text_template(
        text=league_abbr.strip().upper(),
        bg_rgb=(29, 29, 29),
        fg_rgb=(255, 255, 255),
        pixel_size=18,
        padding_x=4,
        padding_y=2,
        bold=True,
    )


def generate_dropdown_item_template(
    text: str,
    bg_rgb: Tuple[int, int, int] = (176, 176, 176),
    fg_rgb: Tuple[int, int, int] = (0, 0, 0),
    pixel_size: int = 14,
) -> str:
    """Black bold menu item (e.g. `EDIT`) on FHM light-gray dropdown row."""
    return render_text_template(
        text=text.strip().upper(),
        bg_rgb=bg_rgb,
        fg_rgb=fg_rgb,
        pixel_size=pixel_size,
        padding_x=4,
        padding_y=2,
        bold=True,
    )


def generate_button_template(
    text: str,
    bg_rgb: Tuple[int, int, int] = (105, 105, 105),
    fg_rgb: Tuple[int, int, int] = (255, 255, 255),
    pixel_size: int = 13,
) -> str:
    """White bold button label (e.g. `CREATE PLAYER`, `SAVE`, `OK`, `CANCEL`)."""
    return render_text_template(
        text=text.strip().upper(),
        bg_rgb=bg_rgb,
        fg_rgb=fg_rgb,
        pixel_size=pixel_size,
        padding_x=6,
        padding_y=2,
        bold=True,
    )


def generate_modal_header_template(text: str = "CREATE PLAYER") -> str:
    """White uppercase title on FHM modal title bar (`#626262`)."""
    return render_text_template(
        text=text.strip().upper(),
        bg_rgb=(98, 98, 98),
        fg_rgb=(255, 255, 255),
        pixel_size=16,
        padding_x=3,
        padding_y=2,
        bold=True,
    )


def generate_list_row_template(
    text: str,
    bg_rgb: Tuple[int, int, int] = (44, 46, 47),
    fg_rgb: Tuple[int, int, int] = (255, 255, 255),
    pixel_size: int = 13,
) -> str:
    """White row text for dark list views (save selector, manager selector)."""
    return render_text_template(
        text=text.strip(),
        bg_rgb=bg_rgb,
        fg_rgb=fg_rgb,
        pixel_size=pixel_size,
        padding_x=4,
        padding_y=2,
        bold=True,
    )
