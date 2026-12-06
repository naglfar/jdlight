"""Toolbar icons follow the palette (light icons on dark themes)."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QIcon, QPalette  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from jdlite.gui import icons  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _palette(window: str, text: str) -> QPalette:
    pal = QPalette()
    for group in (QPalette.Active, QPalette.Inactive, QPalette.Disabled):
        pal.setColor(group, QPalette.Window, QColor(window))
        pal.setColor(group, QPalette.ButtonText, QColor(text))
    return pal


def _brightest_pixel(icon: QIcon) -> int:
    img = icon.pixmap(24, 24).toImage()
    return max(QColor(img.pixel(x, y)).lightness() for x in range(img.width()) for y in range(img.height())
               if QColor.fromRgba(img.pixel(x, y)).alpha() > 200)


def test_builtin_icons_use_text_colour(app):
    QIcon.setThemeName("")
    dark = _palette("#202326", "#fcfcfc")
    light = _palette("#eff0f1", "#232629")
    for key in icons.ICONS:
        assert _brightest_pixel(icons.icon(key, dark)) > 200, key
        assert _brightest_pixel(icons.icon(key, light)) < 80, key


def test_is_dark(app):
    assert icons.is_dark(_palette("#202326", "#fff"))
    assert not icons.is_dark(_palette("#eff0f1", "#000"))
