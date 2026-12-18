"""Renaming packages and target file names."""

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from jdlite.core.controller import DownloadController, State  # noqa: E402
from jdlite.core.linkgrabber import CheckState, CrawledLink, LinkGrabber  # noqa: E402
from jdlite.core.settings import Settings  # noqa: E402
from jdlite.plugins.hoster.directhttp import DirectHTTP  # noqa: E402
from jdlite.plugins.registry import PluginRegistry  # noqa: E402
from jdlite.runtime import DownloadLink, FilePackage  # noqa: E402

from .fakeserver import FILE_DATA, FILE_NAME, FakeServer  # noqa: E402


def _registry():
    reg = PluginRegistry()
    reg.register(DirectHTTP)
    return reg


def _wait(pred, timeout=30):
    end = time.time() + timeout
    while time.time() < end and not pred():
        time.sleep(0.05)
    return pred()


def test_rename_before_download_is_used_as_file_name(tmp_path):
    with FakeServer() as srv:
        ctrl = DownloadController(_registry(), Settings(download_dir=str(tmp_path)))
        [item] = ctrl.add([DownloadLink(None, f"{srv.base}/direct/{FILE_NAME}")], FilePackage("pkg"), autostart=False)
        ctrl.rename_item(item, "renamed/file.bin")
        ctrl.rename_package(item.package, "My package")
        ctrl.start_items([item])
        assert _wait(lambda: item.state == State.FINISHED), item.message
        assert item.file_path == str(tmp_path / "My package" / "renamed⁄file.bin")
        assert item.link.getName() == "renamed/file.bin"
        assert open(item.file_path, "rb").read() == FILE_DATA
        ctrl.shutdown()


def test_rename_finished_file_and_package_folder_on_disk(tmp_path):
    with FakeServer() as srv:
        ctrl = DownloadController(_registry(), Settings(download_dir=str(tmp_path)))
        [item] = ctrl.add([DownloadLink(None, f"{srv.base}/direct/{FILE_NAME}")], FilePackage("old"))
        assert _wait(lambda: item.state == State.FINISHED), item.message
        ctrl.rename_item(item, "new.bin")
        assert item.file_path == str(tmp_path / "old" / "new.bin") and os.path.exists(item.file_path)
        ctrl.rename_package(item.package, "new package")
        assert not (tmp_path / "old").exists()
        assert item.file_path == str(tmp_path / "new package" / "new.bin") and os.path.exists(item.file_path)
        ctrl.shutdown()


def test_rename_errors(tmp_path):
    ctrl = DownloadController(_registry(), Settings(download_dir=str(tmp_path)))
    a, b = ctrl.add([DownloadLink(None, "http://x/a.zip"), DownloadLink(None, "http://x/b.zip")], FilePackage("p"),
                    autostart=False)
    other = ctrl.add([DownloadLink(None, "http://x/c.zip")], FilePackage("other"), autostart=False)[0]
    with pytest.raises(ValueError):
        ctrl.rename_item(a, "   ")
    a.state = State.DOWNLOADING
    with pytest.raises(ValueError, match="Stop"):
        ctrl.rename_item(a, "x")
    with pytest.raises(ValueError, match="Stop"):
        ctrl.rename_package(a.package, "x")
    a.state = State.STOPPED
    (tmp_path / "p").mkdir()
    (tmp_path / "other").mkdir()
    with pytest.raises(ValueError, match="already exists"):
        ctrl.rename_package(a.package, "other")
    assert a.package.name == "p"  # unchanged after the error
    del b, other
    ctrl.shutdown()


def test_rename_partial_download_files(tmp_path):
    ctrl = DownloadController(_registry(), Settings(download_dir=str(tmp_path)))
    [item] = ctrl.add([DownloadLink(None, "http://x/a.zip")], FilePackage("p"), autostart=False)
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "a.zip.part").write_bytes(b"123")
    (tmp_path / "p" / "a.zip.part.json").write_text("{}")
    ctrl.rename_item(item, "b.zip")
    assert (tmp_path / "p" / "b.zip.part").read_bytes() == b"123"
    assert (tmp_path / "p" / "b.zip.part.json").exists()
    ctrl.shutdown()


def test_link_grabber_rename():
    grabber = LinkGrabber(PluginRegistry())
    fp = FilePackage("post")
    fp.setComment("https://forum/post")
    items = []
    for i in range(2):
        link = DownloadLink(None, f"http://h/{i}.jpg")
        link._setFilePackage(fp)
        items.append(CrawledLink(link, None, CheckState.ONLINE))
    grabber.links.extend(items)
    grabber.rename_group(items, "New title")
    assert {c.group_name for c in items} == {"New title"}
    assert items[0].link.getFilePackage().comment == "https://forum/post"
    grabber.rename_link(items[0], "first.jpg")
    items[0].link.setFinalFileName("from-plugin.jpg")  # a later link check must not undo the rename
    assert items[0].link.getName() == "first.jpg"
    grabber.shutdown()


def test_model_set_data_calls_rename_handler():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from jdlite.gui.models import LinkGrabberTreeModel

    app = QApplication.instance() or QApplication([])
    grabber = LinkGrabber(PluginRegistry())
    link = DownloadLink(None, "http://h/film.part1.rar")
    grabber.links.append(CrawledLink(link, None, CheckState.ONLINE))
    model = LinkGrabberTreeModel(grabber)
    calls = []
    model.rename_handler = lambda kind, obj, name: calls.append((kind, name)) or None
    model.refresh()
    group = model.index(0, 0)
    assert model.flags(group) & Qt.ItemIsEditable
    assert model.data(group, Qt.EditRole) == "film"  # plain name, without the "(1)" count
    assert model.setData(group, "Film 2026")
    assert not model.setData(model.index(0, 0, group), "film.part1.rar")  # unchanged -> no call
    assert calls == [("group", "Film 2026")]
    grabber.shutdown()
    del app


@pytest.mark.parametrize("row", ["group", "item"])
def test_refresh_keeps_the_text_in_an_open_editor(row):
    """The periodic refresh must not put the old name back into the editor while the user types."""
    from PySide6.QtWidgets import QApplication, QLineEdit

    from jdlite.gui.models import LinkGrabberTreeModel
    from jdlite.gui.widgets import make_tree

    app = QApplication.instance() or QApplication([])
    grabber = LinkGrabber(PluginRegistry())
    link = DownloadLink(None, "http://h/film.part1.rar")
    grabber.links.append(CrawledLink(link, None, CheckState.ONLINE))
    model = LinkGrabberTreeModel(grabber)
    model.rename_handler = lambda kind, obj, name: None
    view = make_tree(model)
    model.refresh()
    view.expandAll()
    view.show()
    index = view.model().index(0, 0)
    if row == "item":
        index = view.model().index(0, 0, index)
    view.setCurrentIndex(index)
    view.edit(index)
    app.processEvents()
    editor = view.findChild(QLineEdit)
    assert editor is not None and editor.text() == ("film" if row == "group" else "film.part1.rar")
    editor.setText("New name")
    model.refresh()  # what the GUI timer does every second
    app.processEvents()
    assert editor.text() == "New name"
    view.close()
    grabber.shutdown()
