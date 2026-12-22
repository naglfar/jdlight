"""Package tree models of the GUI."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from jdlite.core.controller import DownloadController  # noqa: E402
from jdlite.core.linkgrabber import CheckState, CrawledLink, LinkGrabber  # noqa: E402
from jdlite.core.settings import Settings  # noqa: E402
from jdlite.gui.widgets import make_tree  # noqa: E402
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
    view = make_tree(model)
    from PySide6.QtCore import QItemSelectionModel

    view.selectionModel().select(view.model().index(0, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
    items = selected_objects(view, model)
    assert [c.link.getName() for c in items] == ["0.jpg", "1.jpg", "2.jpg", "3.jpg"]
    grabber.shutdown()


def test_package_progress_counts_downloads_of_unknown_size(app, tmp_path):
    """43 of 144 images finished, the others' sizes are not known yet -> not 100 %."""
    from jdlite.core.controller import State
    from jdlite.core.downloader import TransferProgress

    ctrl = DownloadController(PluginRegistry(), Settings(download_dir=str(tmp_path)))
    items = ctrl.add([DownloadLink(None, f"http://x/{i}.jpg") for i in range(144)], FilePackage("Post"),
                     autostart=False)
    for it in items[:43]:
        it.state, it.progress = State.FINISHED, TransferProgress()
        it.progress.total = it.progress.loaded = 400_000
    model = DownloadTreeModel(ctrl)
    model.refresh()
    package = model.index(0, model.PROGRESS_COLUMN)
    assert model.data(package) == 29  # 43 / 144
    for it in items[43:]:
        it.state = State.FINISHED
    model.refresh()  # package columns are computed once per refresh
    assert model.data(package) == 100
    ctrl.shutdown()


def test_image_select_captcha_dialog(app):
    from jdlite.gui.captcha import ImageSelectCaptchaDialog
    from jdlite.runtime.captcha import CaptchaChallenge, CaptchaType

    challenge = CaptchaChallenge(CaptchaType.IMAGE_SELECT, "example.com", explain="Pick", example=b"",
                                 choices=[b"", b"", b"", b"", b""], columns=4)
    dialog = ImageSelectCaptchaDialog(challenge)
    assert len(dialog.buttons) == 5 and dialog.value() == ""
    dialog.buttons[0].click()
    dialog.buttons[3].click()
    assert dialog.value() == "0,3"
