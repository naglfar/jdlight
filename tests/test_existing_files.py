"""Existing files and duplicate links: skip/rename/overwrite, .part reservations, link grabber marks."""

import json
import threading

import pytest

from jdlite.core.controller import SKIPPED_EXISTS, DownloadController, DownloadItem, State
from jdlite.core.downloader import (IF_EXISTS_OVERWRITE, IF_EXISTS_RENAME, IF_EXISTS_SKIP, HttpDownloader,
                                    PathReservations, TransferProgress)
from jdlite.core.linkgrabber import LinkGrabber
from jdlite.core.settings import Settings
from jdlite.plugins.hoster.directhttp import DirectHTTP
from jdlite.plugins.hoster.pixhost import PixhostTo
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import DownloadLink, FilePackage
from jdlite.runtime.plugin import PluginEnvironment

from .fakeserver import FILE_DATA, FILE_NAME, FakeServer

PATH = "7713/821898877_june2160.jpg"


def _download(url, tmp_path, if_exists):
    result = {}

    def handler(dl):
        downloader = HttpDownloader(dl, str(tmp_path), TransferProgress(), threading.Event(), if_exists=if_exists)
        dl.final_path = result["path"] = downloader.run()
        result["skipped"] = downloader.skipped

    DirectHTTP(PluginEnvironment(download_handler=handler)).run_download(DownloadLink(None, url))
    return result


@pytest.mark.parametrize("policy, existing, name, content, skipped", [
    (IF_EXISTS_SKIP, FILE_DATA, FILE_NAME, FILE_DATA, True),  # same size: not downloaded again
    (IF_EXISTS_SKIP, b"other", "test-file (1).bin", FILE_DATA, False),  # different file: new name
    (IF_EXISTS_RENAME, FILE_DATA, "test-file (1).bin", FILE_DATA, False),
    (IF_EXISTS_OVERWRITE, b"other", FILE_NAME, FILE_DATA, False),
])
def test_if_file_exists(tmp_path, policy, existing, name, content, skipped):
    (tmp_path / FILE_NAME).write_bytes(existing)
    with FakeServer() as srv:
        result = _download(f"{srv.base}/direct/{FILE_NAME}", tmp_path, policy)
    assert result["skipped"] is skipped
    assert result["path"] == str(tmp_path / name)
    assert (tmp_path / name).read_bytes() == content
    if name != FILE_NAME:
        assert (tmp_path / FILE_NAME).read_bytes() == existing
    assert not list(tmp_path.glob("*.part*"))


def test_reservations_keep_part_files_apart(tmp_path):
    res = PathReservations()
    target = str(tmp_path / "a.zip")
    first, second = object(), object()
    assert res.reserve(target, first, "https://host/1") == target
    # a second running download with the same name gets its own .part file
    assert res.reserve(target, second, "https://host/2") == str(tmp_path / "a (1).zip")
    res.release(target, first)
    assert not res.held(target)
    # resume data of another link is not taken over ...
    (tmp_path / "a.zip.part").write_bytes(b"x")
    (tmp_path / "a.zip.part.json").write_text(json.dumps({"total": 1, "owner": "https://host/1", "chunks": []}))
    assert res.reserve(target, object(), "https://host/3") == str(tmp_path / "a (2).zip")
    # ... but the own one is
    assert res.reserve(target, object(), "https://host/1") == target


def _controller(tmp_path):
    return DownloadController(PluginRegistry.default(), Settings(download_dir=str(tmp_path)))


def test_duplicate_detection_uses_the_link_id(tmp_path):
    ctrl = _controller(tmp_path)
    try:
        [item] = ctrl.add([DownloadLink(None, f"https://pixhost.cc/show/{PATH}")], FilePackage("p"), autostart=False)
        thumb = DownloadLink(None, f"https://t3.pixhost.cc/thumbs/{PATH}")
        assert ctrl.find_duplicate(thumb) is item
        assert ctrl.duplicate_message(thumb, PixhostTo) == "Already in downloads"
        item.state = State.FINISHED
        assert ctrl.duplicate_message(thumb) == "Already downloaded"
        assert ctrl.duplicate_message(DownloadLink(None, "https://pixhost.cc/show/7713/1_other.jpg")) is None
        ctrl.remove([item])
        assert ctrl.duplicate_message(thumb) is None
    finally:
        ctrl.shutdown()


def test_link_grabber_unticks_duplicates(tmp_path):
    ctrl = _controller(tmp_path)
    grabber = LinkGrabber(PluginRegistry.default(), auto_check=False, duplicate_check=ctrl.duplicate_message)
    try:
        ctrl.add([DownloadLink(None, f"https://pixhost.cc/show/{PATH}")], FilePackage("p"), autostart=False)
        dupe, new = grabber.add_text(f"https://t3.pixhost.cc/thumbs/{PATH} https://pixhost.cc/show/7713/1_x.jpg")
        assert dupe.duplicate == "Already in downloads" and not dupe.checked
        assert not new.duplicate and new.checked
        assert grabber.addable(include_unchecked=True) == [new]
    finally:
        grabber.shutdown()
        ctrl.shutdown()


def test_skip_before_the_hoster_is_contacted(tmp_path):
    """With name and size from the link check an existing file is skipped without any request."""
    class NoDownload(DirectHTTP):
        def run_download(self, link):
            raise AssertionError("the hoster must not be contacted")

    ctrl = _controller(tmp_path)
    try:
        link = DownloadLink(None, "https://example.invalid/f.bin")
        link.setFinalFileName("f.bin")
        link.setVerifiedFileSize(len(FILE_DATA))
        package = FilePackage("p")
        (tmp_path / "p").mkdir()
        (tmp_path / "p" / "f.bin").write_bytes(FILE_DATA)
        link._setFilePackage(package)
        item = DownloadItem(link, package, State.RUNNING, abort=threading.Event())
        ctrl._run_item(item, NoDownload)
        assert item.state == State.FINISHED and item.message == SKIPPED_EXISTS
        assert item.file_path == str(tmp_path / "p" / "f.bin")
        assert item.loaded == len(FILE_DATA)
    finally:
        ctrl.shutdown()
