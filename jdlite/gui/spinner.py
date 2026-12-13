"""Activity indicator: frames of a rotating arc, drawn in the palette's highlight colour."""

from __future__ import annotations

from typing import Dict, List, Tuple

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPalette, QPen, QPixmap

#: frames per turn; the dialog shows one per FRAME_MS
FRAMES = 12
FRAME_MS = 80

_cache: Dict[Tuple[str, float, int], List[QIcon]] = {}


def spinner_frames(size: int = 16) -> List[QIcon]:
    """One icon per animation step (cached per colour and screen scale)."""
    color = QGuiApplication.palette().color(QPalette.Active, QPalette.Highlight)
    screen = QGuiApplication.primaryScreen()
    dpr = screen.devicePixelRatio() if screen is not None else 1.0
    key = (color.name(), dpr, size)
    frames = _cache.get(key)
    if frames is None:
        frames = _cache[key] = [_frame(i, size, dpr, color) for i in range(FRAMES)]
    return frames


def _frame(step: int, size: int, dpr: float, color: QColor) -> QIcon:
    pixmap = QPixmap(round(size * dpr), round(size * dpr))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    width = max(1.5, size / 8)
    rect = QRectF(width, width, size - 2 * width, size - 2 * width)
    track = QColor(color)
    track.setAlphaF(0.25)
    painter.setPen(QPen(track, width))
    painter.drawEllipse(rect)
    pen = QPen(color, width)
    pen.setCapStyle(Qt.RoundCap)
    painter.setPen(pen)
    # a quarter arc that turns clockwise (Qt angles: 1/16 degree, counter-clockwise)
    start = 90 - step * 360 // FRAMES
    painter.drawArc(rect, start * 16, -90 * 16)
    painter.end()
    return QIcon(pixmap)
