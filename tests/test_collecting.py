"""Link grabber while crawlers work: placeholder rows, progress, stop, parallel crawlers."""

import os
import threading
import time

import pytest

from jdlite.core.linkgrabber import CheckState, LinkGrabber
from jdlite.plugins.hoster.directhttp import DirectHTTP
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import DownloadLink, FilePackage, LinkStatus, PluginException
from jdlite.runtime.plugin import PluginForDecrypt


def _thread_crawled(lg) -> bool:
    """The thread is done and its three image pages are being collected."""
    with lg.lock:
        return lg.crawl_progress.done == 1 and lg.crawling == 3


def _wait(predicate, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class Thread(PluginForDecrypt):
    """A "forum thread" with three image pages, all in one package."""

    HOST = "forum.invalid"
    NAMES = (HOST,)
    PATTERNS = (r"https://forum\.invalid/t/\d+",)

    def decryptIt(self, param):
        fp = FilePackage("Post")
        links = [self.createDownloadlink(f"https://images.invalid/p/{i}.html") for i in range(3)]
        for link in links:
            link._setFilePackage(fp)
        return links


class ImagePage(PluginForDecrypt):
    """An image page: waits until the test releases it, then returns the image (or fails)."""

    HOST = "images.invalid"
    NAMES = (HOST,)
    PATTERNS = (r"https://images\.invalid/p/\d+\.html",)
    release = threading.Event()
    running = 0
    peak = 0
    lock = threading.Lock()

    def decryptIt(self, param):
        cls = type(self)
        with cls.lock:
            cls.running += 1
            cls.peak = max(cls.peak, cls.running)
        try:
            while not cls.release.wait(0.05):
                if self.isAbort():
                    return []
            number = param.getCryptedUrl().rsplit("/", 1)[1].split(".")[0]
            if number == "1":
                raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
            return [self.createDownloadlink(f"https://cdn.images.invalid/{number}.jpg")]
        finally:
            with cls.lock:
                cls.running -= 1


@pytest.fixture
def grabber():
    ImagePage.release = threading.Event()
    ImagePage.running = ImagePage.peak = 0
    reg = PluginRegistry()
    for plugin in (Thread, ImagePage, DirectHTTP):
        reg.register(plugin)
    lg = LinkGrabber(reg, auto_check=False)
    yield lg
    ImagePage.release.set()
    lg.shutdown()


def test_placeholders_until_the_pages_are_crawled(grabber):
    grabber.add_text("https://forum.invalid/t/1")
    # the image pages show up at once, in the package of the post
    assert _wait(lambda: _thread_crawled(grabber))
    pages = [c for c in grabber.links if c.state == CheckState.COLLECTING]
    assert {c.group_name for c in pages} == {"Post"}
    assert grabber.addable(include_unchecked=True) == []  # placeholders are never added
    assert grabber.crawling == 3 and grabber.crawl_progress.total == 4 and grabber.crawl_progress.done == 1

    ImagePage.release.set()
    assert grabber.wait_idle(10)
    by_url = {c.link.getPluginPatternMatcher(): c for c in grabber.links}
    assert set(by_url) == {"https://cdn.images.invalid/0.jpg", "https://images.invalid/p/1.html",
                           "https://cdn.images.invalid/2.jpg"}
    # a failed page keeps its row with the error
    assert by_url["https://images.invalid/p/1.html"].state == CheckState.OFFLINE
    assert all(c.group_name == "Post" for c in grabber.links)
    assert grabber.crawl_progress.done == grabber.crawl_progress.total == 4


def test_stop_collecting(grabber):
    grabber.add_text("https://forum.invalid/t/1")
    assert _wait(lambda: _thread_crawled(grabber))
    grabber.stop_collecting()
    assert all(c.state != CheckState.COLLECTING for c in grabber.links)
    assert _wait(lambda: grabber.crawling == 0)
    ImagePage.release.set()
    time.sleep(0.2)
    assert grabber.links == []  # results of stopped crawlers are dropped
    # collecting works again afterwards
    grabber.add_text("https://images.invalid/p/7.html")
    assert grabber.wait_idle(10)
    assert [c.link.getPluginPatternMatcher() for c in grabber.links] == ["https://cdn.images.invalid/7.jpg"]


def test_crawlers_run_in_parallel_with_a_limit_per_plugin(grabber, monkeypatch):
    grabber.add_text(" ".join(f"https://images.invalid/p/{i}.html" for i in range(10, 20)))
    assert _wait(lambda: ImagePage.running == 4)
    time.sleep(0.2)
    assert ImagePage.peak == 4  # CRAWLS_PER_PLUGIN
    ImagePage.release.set()
    assert grabber.wait_idle(10)
    assert len(grabber.links) == 10

    monkeypatch.setattr(ImagePage, "MAX_CONCURRENT_CRAWLS", 1, raising=False)
    grabber.clear()
    ImagePage.release, ImagePage.peak = threading.Event(), 0
    grabber._crawl_slots.clear()
    grabber.add_text("https://images.invalid/p/30.html https://images.invalid/p/31.html")
    assert _wait(lambda: ImagePage.running == 1)
    time.sleep(0.2)
    assert ImagePage.peak == 1
    ImagePage.release.set()
    assert grabber.wait_idle(10)


def test_dialog_shows_progress_and_stop(grabber, tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from jdlite.core.controller import DownloadController
    from jdlite.core.settings import Settings
    from jdlite.gui.add_links import AddLinksDialog

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    QApplication.instance() or QApplication([])
    settings = Settings.load()
    controller = DownloadController(grabber.registry, settings)
    dialog = AddLinksDialog(grabber, controller, settings)
    try:
        dialog.add_text("https://forum.invalid/t/1")
        assert _wait(lambda: _thread_crawled(grabber))
        dialog.refresh()
        assert not dialog.progress.isHidden() and not dialog.stop_button.isHidden()
        assert dialog.progress.format() == "Collecting links: 1 / 4 pages"
        assert dialog.model.rowCount() == 1  # the package of the post, with the placeholders
        dialog.stop_button.click()
        assert _wait(lambda: grabber.crawling == 0)
        dialog.refresh()
        assert dialog.progress.isHidden() and dialog.stop_button.isHidden()
    finally:
        controller.shutdown()


def _crawled(url, package, state, plugin=DirectHTTP):
    from jdlite.core.linkgrabber import CrawledLink

    link = DownloadLink(None, url)
    link._setFilePackage(package)
    return CrawledLink(link, plugin if state != CheckState.COLLECTING else None, state)


def test_packages_being_collected_are_not_added(grabber):
    post, other = FilePackage("Post"), FilePackage("Other")
    done = _crawled("https://cdn.images.invalid/0.jpg", post, CheckState.ONLINE)
    page = _crawled("https://images.invalid/p/1.html", post, CheckState.COLLECTING)
    elsewhere = _crawled("https://cdn.images.invalid/9.jpg", other, CheckState.ONLINE)
    grabber.links = [done, page, elsewhere]
    assert grabber.collecting_groups() == {"Post"}
    assert grabber.addable() == [elsewhere]
    grabber.links = [done, elsewhere]  # collecting finished
    assert grabber.addable() == [done, elsewhere]


def test_collecting_packages_are_unticked_and_greyed(grabber, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication, QPalette
    from PySide6.QtWidgets import QApplication

    from jdlite.gui.models import LinkGrabberTreeModel

    QApplication.instance() or QApplication([])
    post, other = FilePackage("Post"), FilePackage("Other")
    grabber.links = [_crawled("https://cdn.images.invalid/0.jpg", post, CheckState.ONLINE),
                     _crawled("https://images.invalid/p/1.html", post, CheckState.COLLECTING),
                     _crawled("https://cdn.images.invalid/9.jpg", other, CheckState.ONLINE)]
    model = LinkGrabberTreeModel(grabber)
    model.refresh()
    rows = {model.groups[r].name: model.index(r, 0) for r in range(model.rowCount())}
    grey = QGuiApplication.palette().color(QPalette.Disabled, QPalette.Text)
    for index in (rows["Post"], model.index(0, 0, rows["Post"]), model.index(0, 3, rows["Post"])):
        assert model.data(index, Qt.ForegroundRole) == grey
    for index in (rows["Post"], model.index(0, 0, rows["Post"])):
        assert model.data(index, Qt.CheckStateRole) == Qt.Unchecked
        assert not model.flags(index) & Qt.ItemIsUserCheckable
        assert not model.setData(index, Qt.Checked, Qt.CheckStateRole)
    assert model.data(rows["Other"], Qt.CheckStateRole) == Qt.Checked
    assert model.flags(rows["Other"]) & Qt.ItemIsUserCheckable
    # collecting finished: the package is ticked again (the links were never unticked)
    grabber.links = [c for c in grabber.links if c.state != CheckState.COLLECTING]
    model.refresh()
    rows = {model.groups[r].name: model.index(r, 0) for r in range(model.rowCount())}
    assert model.data(rows["Post"], Qt.CheckStateRole) == Qt.Checked
    assert model.data(rows["Post"], Qt.ForegroundRole) is None


def test_activity_indicator_on_collecting_packages(grabber, tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from jdlite.core.controller import DownloadController
    from jdlite.core.settings import Settings
    from jdlite.gui.add_links import AddLinksDialog
    from jdlite.gui.spinner import FRAMES

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    app = QApplication.instance() or QApplication([])
    settings = Settings.load()
    controller = DownloadController(grabber.registry, settings)
    dialog = AddLinksDialog(grabber, controller, settings)
    model = dialog.model
    try:
        dialog.add_text("https://forum.invalid/t/1")
        assert _wait(lambda: _thread_crawled(grabber))
        dialog.refresh()
        assert dialog.spinner_timer.isActive()
        package = model.index(0, model.STATUS_COLUMN)
        first = model.data(package, Qt.DecorationRole)
        assert first is not None and not first.isNull()
        assert model.data(model.index(0, 0), Qt.DecorationRole) is None  # only in the status column
        assert model.data(model.index(0, model.STATUS_COLUMN, model.index(0, 0)), Qt.DecorationRole) is None
        frames = set()
        for _ in range(FRAMES):
            model.advance_spinner()
            frames.add(model.data(package, Qt.DecorationRole).cacheKey())
        assert len(frames) == FRAMES  # it turns
        ImagePage.release.set()
        assert grabber.wait_idle(10)
        dialog.refresh()
        assert not dialog.spinner_timer.isActive()
        assert model.data(model.index(0, model.STATUS_COLUMN), Qt.DecorationRole) is None
        app.processEvents()
    finally:
        controller.shutdown()
