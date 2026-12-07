"""Menu bar, Ctrl+M, hamburger button and toolbar visibility of the main window."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from jdlite.core.controller import DownloadController  # noqa: E402
from jdlite.core.linkgrabber import LinkGrabber  # noqa: E402
from jdlite.core.settings import Settings  # noqa: E402
from jdlite.gui.captcha import QtCaptchaSolver  # noqa: E402
from jdlite.gui.main_window import MainWindow  # noqa: E402
from jdlite.plugins.registry import PluginRegistry  # noqa: E402


@pytest.fixture
def window(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    app = QApplication.instance() or QApplication([])
    created = []

    def make():
        reg = PluginRegistry()
        settings = Settings.load()
        w = MainWindow(DownloadController(reg, settings), LinkGrabber(reg), settings, QtCaptchaSolver(), 0)
        w.show()
        app.processEvents()
        created.append(w)
        return w

    yield make, app
    for w in created:
        w.controller.shutdown()
        w.grabber.shutdown()


def test_ctrl_m_toggles_menubar_and_hamburger(window):
    make, app = window
    w = make()
    assert w.menuBar().isVisible() and not w._menu_button_action.isVisible()
    assert [m.title() for m in w._menus] == ["&File", "&Downloads", "&Settings", "&Help"]
    QTest.keyClick(w, Qt.Key_M, Qt.ControlModifier)
    app.processEvents()
    assert not w.menuBar().isVisible() and w._menu_button_action.isVisible()
    # the button shows exactly the menu bar's menus, nothing else
    assert [a.menu() for a in w.menu_button.menu().actions()] == w._menus
    QTest.keyClick(w, Qt.Key_M, Qt.ControlModifier)
    app.processEvents()
    assert w.menuBar().isVisible() and not w._menu_button_action.isVisible()


def test_toolbar_is_forced_while_menubar_is_hidden(window):
    make, app = window
    w = make()
    assert [a.text() for a in w.createPopupMenu().actions()] == ["Show &Menubar", "Show &Toolbar"]
    w.act_toolbar.trigger()  # same action as the toolbar's context menu entry
    assert not w.toolbar.isVisible()
    QTest.keyClick(w, Qt.Key_M, Qt.ControlModifier)  # hide menu bar -> toolbar comes back
    app.processEvents()
    assert not w.menuBar().isVisible() and w.toolbar.isVisible()
    assert not w.act_toolbar.isEnabled()  # cannot hide the toolbar now (like Kate)
    w.act_toolbar.trigger()
    assert w.toolbar.isVisible()
    assert "Ctrl+M" not in w.statusBar().currentMessage()  # no extra status messages
    w2 = make()  # settings are persisted
    assert not w2.menuBar().isVisible() and w2.toolbar.isVisible() and not w2.act_toolbar.isEnabled()
    QTest.keyClick(w2, Qt.Key_M, Qt.ControlModifier)
    app.processEvents()
    assert w2.menuBar().isVisible() and w2.act_toolbar.isEnabled()
    w2.act_toolbar.trigger()
    assert not w2.toolbar.isVisible()
