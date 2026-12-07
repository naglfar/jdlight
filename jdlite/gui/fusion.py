"""Adjustments that only apply under Qt's own Fusion style.

Fusion is active when the PySide6 wheel from PyPI is used (its Qt cannot load the desktop's
style plugins), e.g. on Windows or in the portable Nuitka build. Desktop styles such as KDE
Breeze already provide roomy menus, toolbars and lists; there all of this is skipped, also
because style sheets would replace their native hover and press rendering.

Everything in this module returns neutral values (empty style sheets, unchanged fonts, no
extra row height) unless ``uses_fusion()`` is true.
"""

from __future__ import annotations

from PySide6.QtWidgets import QApplication

#: extra vertical space per list row (pixels) for a less cramped look
ROW_PADDING = 10
#: list and toolbar fonts relative to the application font (points)
LIST_FONT_DELTA = 0.5
TOOLBAR_FONT_DELTA = 1.0


#: left edge (px from the window border) where the first menu text and the filter texts
#: of the sidebar start, so that they line up
CONTENT_INSET = 10
MENU_ITEM_PADDING = (5, 10)        # vertical, horizontal
TOOL_BUTTON_PADDING = (5, 8)
HEADER_PADDING = (2, 8)
# measured offsets between the padding edge and the first painted pixel (Qt draws a few
# pixels of margin inside menu items, tool buttons and list items)
_MENU_TEXT_MARGIN = 6
_ITEM_TEXT_MARGIN = 3


def uses_fusion() -> bool:
    """True when Qt's own Fusion style is active."""
    style = QApplication.style()
    return style is not None and style.name().lower() == "fusion"


def menubar_style() -> str:
    if not uses_fusion():
        return ""
    left = CONTENT_INSET - MENU_ITEM_PADDING[1] - _MENU_TEXT_MARGIN
    return (f"QMenuBar {{ border: 0px; padding: 2px 0px 0px {left}px; }}"
            f"QMenuBar::item {{ padding: {MENU_ITEM_PADDING[0]}px {MENU_ITEM_PADDING[1]}px; }}")


#: QToolBar uses a single margin for all sides (its layout ignores per-side padding)
TOOLBAR_MARGIN = 4


def toolbar_style() -> str:
    if not uses_fusion():
        return ""
    return (f"QToolBar {{ border: 0px; padding: {TOOLBAR_MARGIN}px; spacing: 6px; }}"
            f"QToolBar > QToolButton {{ padding: {TOOL_BUTTON_PADDING[0]}px {TOOL_BUTTON_PADDING[1]}px; }}")


def sidebar_item_style() -> str:
    if not uses_fusion():
        return ""
    return f"QTreeWidget::item {{ padding-left: {CONTENT_INSET - _ITEM_TEXT_MARGIN}px; }}"


def header_style() -> str:
    if not uses_fusion():
        return ""
    return f"QHeaderView::section {{ padding: {HEADER_PADDING[0]}px {HEADER_PADDING[1]}px; }}"


def scaled_font(widget, delta: float):
    """Font of ``widget`` enlarged by ``delta`` points."""
    font = widget.font()
    if uses_fusion() and font.pointSizeF() > 0:
        font.setPointSizeF(font.pointSizeF() + delta)
    return font
