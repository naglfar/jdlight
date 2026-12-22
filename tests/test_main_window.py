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
    assert [a.menu() for a in w._hamburger_menu.actions()] == w._menus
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


def _items(w, states):
    from jdlite.runtime import DownloadLink, FilePackage

    items = []
    for name, state in states:
        [it] = w.controller.add([DownloadLink(None, f"http://h/{name}")], FilePackage(name.split(".")[0]),
                                autostart=False)
        it.state = state
        items.append(it)
    w._refresh()
    return items


def _visible_names(w):
    proxy = w.dl_proxy
    names = []
    for row in range(proxy.rowCount()):
        group = proxy.index(row, 0)
        names += [proxy.index(r, 0, group).data() for r in range(proxy.rowCount(group))]
    return names


def test_sidebar_filters_and_search(window):
    from jdlite.core.controller import Category, State

    make, app = window
    w = make()
    _items(w, [("a.zip", State.FINISHED), ("b.zip", State.DOWNLOADING), ("c.zip", State.FAILED),
               ("d.zip", State.STOPPED)])
    assert w._category_items[Category.ALL].text(1) == "4"
    assert w._category_items[Category.FINISHED].text(1) == "1"
    w.sidebar.setCurrentItem(w._category_items[Category.FINISHED])
    assert _visible_names(w) == ["a.zip"]
    w.sidebar.setCurrentItem(w._category_items[Category.WAITING])
    assert _visible_names(w) == ["d.zip"]
    w.sidebar.setCurrentItem(w._category_items[Category.ALL])
    w.search.setText("c.z")
    assert _visible_names(w) == ["c.zip"]
    w.search.clear()
    assert len(_visible_names(w)) == 4


def test_start_and_pause_use_the_selection(window):
    from PySide6.QtCore import QItemSelectionModel

    from jdlite.core.controller import State

    make, app = window
    w = make()
    a, b = _items(w, [("a.zip", State.STOPPED), ("b.zip", State.STOPPED)])
    assert not w.act_remove.isEnabled()
    w.dl_view.selectionModel().select(w.dl_proxy.index(0, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
    assert w.act_remove.isEnabled()
    w.act_start.trigger()
    assert a.state != State.STOPPED and b.state == State.STOPPED  # only the selected package
    w.dl_view.clearSelection()
    a.state = b.state = State.QUEUED
    w.act_pause.trigger()  # nothing selected -> everything
    assert a.state == State.STOPPED and b.state == State.STOPPED


def test_speed_limit_menu_in_status_bar(window):
    make, app = window
    w = make()
    [act] = [a for a in w._limit_menu.actions() if a.text() == "512.00 KiB/s"]
    act.trigger()
    assert w.settings.speed_limit_kib == 512 and w.controller.limiter.limit_bps == 512 * 1024
    assert "limit 512.00 KiB/s" in w.speed_button.text()


def test_add_links_dialog(window, tmp_path):
    import time

    from PySide6.QtCore import Qt as _Qt

    from jdlite.plugins.hoster.directhttp import DirectHTTP

    from .fakeserver import FILE_NAME, FakeServer

    make, app = window
    w = make()
    w.grabber.registry.register(DirectHTTP)
    with FakeServer() as srv:
        dialog = w.open_add_links(f"{srv.base}/direct/{FILE_NAME}?a=1\n{srv.base}/direct/other.zip")
        end = time.time() + 20
        while time.time() < end and any(c.state.name == "PENDING" for c in w.grabber.links):
            app.processEvents()
            time.sleep(0.05)
        dialog.refresh()
        # other.zip does not exist on the server -> offline, not counted
        assert dialog.add_button.text() == "Add 1 file"
        model = dialog.model
        model.setData(model.index(0, 0), _Qt.Unchecked, _Qt.CheckStateRole)  # untick the package
        dialog.refresh()
        assert not dialog.add_button.isEnabled()
        model.setData(model.index(0, 0), _Qt.Checked, _Qt.CheckStateRole)
        dialog.folder.setText(str(tmp_path / "elsewhere"))
        dialog.start_now.setChecked(False)
        dialog._add()
    assert not dialog.isVisible() and w.grabber.links == []
    [item] = w.controller.items
    assert item.package.base_directory == str(tmp_path / "elsewhere")
    assert w.controller.target_dir(item) == str(tmp_path / "elsewhere" / "test-file")


def test_add_links_dialog_without_link_check(window, tmp_path):
    import time

    from jdlite.core.controller import State
    from jdlite.core.linkgrabber import CheckState
    from jdlite.core.settings import Settings
    from jdlite.plugins.hoster.directhttp import DirectHTTP

    from .fakeserver import FILE_DATA, FILE_NAME, FakeServer

    def wait(pred, timeout=20):
        end = time.time() + timeout
        while time.time() < end and not pred():
            app.processEvents()
            time.sleep(0.05)
        return pred()

    make, app = window
    w = make()
    w.settings.auto_linkcheck = False
    w.grabber.registry.register(DirectHTTP)
    with FakeServer() as srv:
        dialog = w.open_add_links(f"{srv.base}/direct/{FILE_NAME}\n{srv.base}/direct/other.zip")
        dialog.refresh()
        assert [c.state for c in w.grabber.links] == [CheckState.UNCHECKED] * 2
        assert dialog.check_button.isVisibleTo(dialog) and not dialog.add_button.isEnabled()
        # adding unchecked links (setting is saved)
        dialog.add_unchecked.setChecked(True)
        assert dialog.add_button.text() == "Add 2 files"
        assert Settings.load().add_unchecked_links and not Settings.load().auto_linkcheck
        dialog.add_unchecked.setChecked(False)
        # check on demand
        dialog.check_button.click()
        assert wait(lambda: all(c.state not in (CheckState.UNCHECKED, CheckState.PENDING) for c in w.grabber.links))
        dialog.refresh()
        assert dialog.add_button.text() == "Add 1 file" and not dialog.check_button.isVisibleTo(dialog)
        # turning automatic checks on checks links that are still unchecked
        w.grabber.add_text(f"{srv.base}/direct/third.bin")
        assert w.grabber.links[-1].state == CheckState.UNCHECKED
        dialog.auto_check.setChecked(True)
        assert wait(lambda: w.grabber.links[-1].state not in (CheckState.UNCHECKED, CheckState.PENDING))
        assert Settings.load().auto_linkcheck
        # unchecked links become downloads and are checked when they start
        dialog.auto_check.setChecked(False)
        w.grabber.clear()
        dialog.add_unchecked.setChecked(True)
        w.grabber.add_text(f"{srv.base}/direct/{FILE_NAME}")
        dialog.refresh()
        dialog.folder.setText(str(tmp_path / "dl"))
        dialog.start_now.setChecked(True)
        dialog._add()
        [item] = w.controller.items
        assert wait(lambda: item.state == State.FINISHED), item.message
        assert open(item.file_path, "rb").read() == FILE_DATA


def test_add_links_action_puts_the_clipboard_into_the_input(window):
    make, app = window
    w = make()
    app.clipboard().setText("see https://example.invalid/a.zip")
    w.act_add.trigger()  # menu / toolbar / Ctrl+L
    assert w.add_dialog is not None and w.add_dialog.isVisible()
    assert w.add_dialog.input.toPlainText() == "see https://example.invalid/a.zip"
    assert w.grabber.links == []  # parsed only on "Find links"
    w.add_dialog.reject()


def test_opening_the_window_does_not_write_settings(window, tmp_path):
    from jdlite.core.settings import config_dir

    make, app = window
    make()
    assert not (config_dir() / "settings.json").exists()


def test_closing_the_window_does_not_change_toolbar_setting(window):
    from jdlite.core.settings import Settings

    make, app = window
    w = make()
    w.hide()  # Qt hides the toolbar with the window -> must not be saved as "toolbar off"
    app.processEvents()
    assert Settings.load().show_toolbar is True


def test_remove_finished_button(window):
    from jdlite.core.controller import State
    from jdlite.runtime import DownloadLink, FilePackage

    make, _app = window
    w = make()
    assert w.act_remove_finished in w.toolbar.actions()
    done, stopped = w.controller.add([DownloadLink(None, f"http://x/{i}.jpg") for i in range(2)],
                                     FilePackage("Post"), autostart=False)
    w._refresh()
    assert not w.act_remove_finished.isEnabled()  # nothing to remove
    done.state = State.FINISHED
    w._refresh()
    assert w.act_remove_finished.isEnabled()
    w.act_remove_finished.trigger()
    assert w.controller.items == [stopped]
    w._refresh()
    assert not w.act_remove_finished.isEnabled()
