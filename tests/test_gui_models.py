"""Package tree models of the GUI."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from jdlite.core.controller import DownloadController  # noqa: E402
from jdlite.core.linkgrabber import CheckState, CrawledLink, LinkGrabber  # noqa: E402
from jdlite.core.settings import Settings  # noqa: E402
from jdlite.gui.main_window import _make_tree  # noqa: E402
from jdlite.gui.models import DownloadTreeModel, LinkGrabberTreeModel, selected_objects  # noqa: E402
from jdlite.plugins.registry import PluginRegistry  # noqa: E402
from jdlite.runtime import DownloadLink, FilePackage  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_download_tree_groups_by_package(app, tmp_path):
    ctrl = DownloadController(PluginRegistry(), Settings(download_dir=str(tmp_path)))
    ctrl.add([DownloadLink(None, f"http://x/{i}.jpg") for i in range(3)], FilePackage("Post A"), autostart=False)
    ctrl.add([DownloadLink(None, "http://y/file.zip")], FilePackage("file"), autostart=False)
    model = DownloadTreeModel(ctrl)
    model.refresh()
    assert model.rowCount() == 2
    first = model.index(0, 0)
    assert model.data(first) == "Post A  (3)"
    assert model.rowCount(first) == 3
    assert model.data(model.index(1, 0, first)) == "1.jpg"
    assert model.parent(model.index(1, 0, first)) == first
    assert model.rowCount(model.index(0, 0, first)) == 0

    resets = []
    model.modelReset.connect(lambda: resets.append(1))
    model.refresh()  # nothing changed structurally -> no reset (keeps expansion/selection)
    assert resets == []
    ctrl.remove([ctrl.items[0]])
    model.refresh()
    assert resets == [1] and model.rowCount(model.index(0, 0)) == 2
    ctrl.shutdown()


def test_selecting_a_package_selects_its_links(app, tmp_path):
    grabber = LinkGrabber(PluginRegistry())
    fp = FilePackage("Thread post")
    for i in range(4):
        link = DownloadLink(None, f"http://imx/{i}")
        link.setName(f"{i}.jpg")
        link._setFilePackage(fp)
        grabber.links.append(CrawledLink(link, None, CheckState.ONLINE))
    loose = DownloadLink(None, "http://h/movie.part1.rar")
    grabber.links.append(CrawledLink(loose, None, CheckState.ONLINE))
    model = LinkGrabberTreeModel(grabber)
    model.refresh()
    assert [g.name for g in model.groups] == ["Thread post", "movie"]
    view = _make_tree(model)
    from PySide6.QtCore import QItemSelectionModel

    view.selectionModel().select(view.model().index(0, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
    items = selected_objects(view, model)
    assert [c.link.getName() for c in items] == ["0.jpg", "1.jpg", "2.jpg", "3.jpg"]
    grabber.shutdown()
