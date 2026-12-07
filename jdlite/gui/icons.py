"""Toolbar icons that follow the light/dark colour scheme.

Qt from PyPI lacks the desktop's platform theme plugin (e.g. KDE's), so it
follows a dark colour scheme but keeps the light icon theme ("breeze" instead
of "breeze-dark") and Fusion's standard icons, which are dark on dark. We
therefore

1. switch between ``<theme>`` and ``<theme>-dark`` to match the palette, and
2. fall back to small built-in SVG icons drawn in the palette's text colour
   when the icon theme does not provide an icon.
"""

from __future__ import annotations

import os
from typing import Dict, Tuple

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

# freedesktop icon name, built-in SVG (24x24, "currentColor" is replaced by the text colour)
_SVG_HEAD = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
ICONS: Dict[str, Tuple[str, str]] = {
    "add": ("list-add", _SVG_HEAD + '<path d="M12 5v14M5 12h14"/></svg>'),
    "start": ("media-playback-start", _SVG_HEAD + '<path d="M7 4.5v15l12-7.5z" fill="currentColor"/></svg>'),
    "pause": ("media-playback-pause", _SVG_HEAD + '<rect x="6" y="5" width="4" height="14" rx="1" fill="currentColor"/>'
                                                  '<rect x="14" y="5" width="4" height="14" rx="1" fill="currentColor"/></svg>'),
    "remove": ("edit-delete", _SVG_HEAD + '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/></svg>'),
    "stop": ("media-playback-stop", _SVG_HEAD + '<rect x="6" y="6" width="12" height="12" rx="1" fill="currentColor"/></svg>'),
    "remove_finished": ("edit-clear-history", _SVG_HEAD
                        + '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/><path d="M10 11v6M14 11v6"/></svg>'),
    "search": ("edit-find", _SVG_HEAD + '<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5 5"/></svg>'),
    "menu": ("application-menu", _SVG_HEAD + '<path d="M4 6h16M4 12h16M4 18h16"/></svg>'),
    "settings": ("configure", _SVG_HEAD
                 + '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1'
                   'M4.9 19.1L7 17M17 7l2.1-2.1"/><circle cx="12" cy="12" r="7"/></svg>'),
}


def is_dark(palette: QPalette) -> bool:
    return palette.color(QPalette.Window).lightness() < 128


def _theme_exists(name: str) -> bool:
    return any(os.path.isfile(os.path.join(path, name, "index.theme")) for path in QIcon.themeSearchPaths())


def sync_icon_theme(palette: QPalette) -> None:
    """Use the ``-dark`` variant of the icon theme for dark palettes and vice versa."""
    name = QIcon.themeName()
    if not name:
        return
    base = name[: -len("-dark")] if name.endswith("-dark") else name
    wanted = base + "-dark" if is_dark(palette) else base
    if wanted != name and _theme_exists(wanted):
        QIcon.setThemeName(wanted)


def _svg_icon(svg: str, palette: QPalette) -> QIcon:
    icon = QIcon()
    for mode, group in ((QIcon.Normal, QPalette.Active), (QIcon.Disabled, QPalette.Disabled)):
        color: QColor = palette.color(group, QPalette.ButtonText)
        renderer = QSvgRenderer(QByteArray(svg.replace("currentColor", color.name()).encode()))
        for size in (16, 22, 24, 32, 48, 64):
            pixmap = QPixmap(size, size)
            pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.Antialiasing)
            renderer.render(painter, QRectF(0, 0, size, size))
            painter.end()
            icon.addPixmap(pixmap, mode)
    return icon


def icon(key: str, palette: QPalette | None = None) -> QIcon:
    palette = palette or QGuiApplication.palette()
    theme_name, svg = ICONS[key]
    if QIcon.themeName() and QIcon.hasThemeIcon(theme_name):
        return QIcon.fromTheme(theme_name)
    return _svg_icon(svg, palette)
