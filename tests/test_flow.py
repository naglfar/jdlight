"""End-to-end tests: link check + download through the real core and plugins."""

import hashlib
import os
import threading
import time

from jdlite.core.controller import DownloadController, State
from jdlite.core.downloader import HttpDownloader, TransferProgress
from jdlite.core.linkgrabber import CheckState, LinkGrabber, extract_urls
from jdlite.core.settings import Settings
from jdlite.plugins.hoster.directhttp import DirectHTTP
from jdlite.plugins.registry import PluginRegistry
from jdlite.plugins.templates.xfilesharingprobasic import make_xfs_plugin
from jdlite.runtime import AvailableStatus, DownloadLink, FilePackage, LinkStatus, PluginException
from jdlite.runtime.plugin import PluginEnvironment

from .fakeserver import FILE_DATA, FILE_ID, FILE_NAME, OFFLINE_ID, FakeServer, Handler

FAKE_XFS = make_xfs_plugin({"overrides": {"websiteSupportsHTTPS": False, "supports_availablecheck_alt": False,
                                          "getMaxSimultaneousFreeAnonymousDownloads": -1}},
                           ["127.0.0.1"])


def _registry() -> PluginRegistry:
    reg = PluginRegistry()
    reg.register(DirectHTTP)
    reg.register(FAKE_XFS)
    return reg


def _wait(predicate, timeout=30.0):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.1)
    return False


def test_extract_urls():
    text = "see [url=https://a.tld/x.zip]this[/url], also https://b.tld/abcdefghij12/f.rar."
    assert extract_urls(text) == ["https://a.tld/x.zip", "https://b.tld/abcdefghij12/f.rar"]


def test_xfs_linkcheck():
    with FakeServer() as srv:
        link = DownloadLink(None, f"{srv.base}/{FILE_ID}/{FILE_NAME}.html")
        assert FAKE_XFS.canHandle(link.getPluginPatternMatcher())
        plugin = FAKE_XFS(PluginEnvironment())
        assert plugin.run_linkcheck(link) == AvailableStatus.TRUE
        assert link.getName() == FILE_NAME
        assert link.getDownloadSize() == 4 * 1024 * 1024

        offline = DownloadLink(None, f"{srv.base}/{OFFLINE_ID}")
        try:
            FAKE_XFS(PluginEnvironment()).run_linkcheck(offline)
            raise AssertionError("expected offline")
        except PluginException as e:
            assert e.status == LinkStatus.ERROR_FILE_NOT_FOUND
        assert offline.availability == AvailableStatus.FALSE


def test_xfs_full_download_with_forms_wait_and_captcha(tmp_path):
    with FakeServer() as srv:
        settings = Settings(download_dir=str(tmp_path), max_parallel=2, chunks=1)
        ctrl = DownloadController(_registry(), settings)
        link = DownloadLink(None, f"{srv.base}/{FILE_ID}/{FILE_NAME}.html")
        [item] = ctrl.add([link], FilePackage("pkg"))
        assert _wait(lambda: item.state in (State.FINISHED, State.FAILED)), item
        assert item.state == State.FINISHED, item.message
        with open(item.file_path, "rb") as fh:
            assert hashlib.sha256(fh.read()).digest() == hashlib.sha256(FILE_DATA).digest()
        assert item.file_path == os.path.join(str(tmp_path), "pkg", FILE_NAME)
        ctrl.shutdown()


def test_linkgrabber_then_directhttp_chunked(tmp_path):
    with FakeServer() as srv:
        reg = _registry()
        grabber = LinkGrabber(reg)
        added = grabber.add_text(f"File: {srv.base}/direct/{FILE_NAME} and junk http://unsupported.tld/page")
        assert len(added) == 1
        assert _wait(lambda: added[0].state != CheckState.PENDING)
        assert added[0].state == CheckState.ONLINE
        assert added[0].link.getVerifiedFileSize() == len(FILE_DATA)
        links = grabber.take(added)
        Handler.counters.clear()
        ctrl = DownloadController(reg, Settings(download_dir=str(tmp_path), chunks=4))
        [item] = ctrl.add(links, FilePackage("p"))
        assert _wait(lambda: item.state in (State.FINISHED, State.FAILED))
        assert item.state == State.FINISHED, item.message
        assert open(item.file_path, "rb").read() == FILE_DATA
        assert Handler.counters.get("range", 0) >= 3  # chunks 2..4 used range requests
        ctrl.shutdown()
        grabber.shutdown()


def test_resume_after_abort(tmp_path):
    """Abort mid-transfer, then resume: the remaining bytes come via a range request."""
    from jdlite.core.downloader import SpeedLimiter

    with FakeServer() as srv:
        link = DownloadLink(None, f"{srv.base}/direct/{FILE_NAME}")
        abort = threading.Event()

        def handler_factory(limiter):
            def handler(dl):
                progress = TransferProgress()
                HttpDownloader(dl, str(tmp_path), progress, abort, limiter, 1).run()
            return handler

        env = PluginEnvironment(abort=abort, download_handler=handler_factory(SpeedLimiter(512 * 1024)))
        timer = threading.Timer(1.5, abort.set)
        timer.start()
        try:
            DirectHTTP(env).run_download(link)
            raise AssertionError("expected abort")
        except Exception as e:  # AbortedException
            assert type(e).__name__ == "AbortedException"
        part = tmp_path / (FILE_NAME + ".part")
        assert part.exists() and (tmp_path / (FILE_NAME + ".part.json")).exists()

        abort.clear()
        Handler.counters.clear()
        env2 = PluginEnvironment(abort=abort, download_handler=handler_factory(SpeedLimiter(0)))
        DirectHTTP(env2).run_download(link)
        assert Handler.counters.get("range", 0) == 1
        assert (tmp_path / FILE_NAME).read_bytes() == FILE_DATA
        assert not part.exists()



def test_registry_loads_converted_hosts():
    reg = PluginRegistry.default()
    assert len(reg) > 100
    cls = reg.find("https://akmfiles.com/abcdefghij12/some.file.rar.html")
    assert cls is not None and cls.HOST == "filepro.live"
    assert reg.find("https://example.com/file.zip") is DirectHTTP
    assert reg.find("https://example.com/page") is None


def test_subfolder_per_package_can_be_disabled(tmp_path):
    with FakeServer() as srv:
        ctrl = DownloadController(_registry(), Settings(download_dir=str(tmp_path), subfolder_per_package=False))
        [item] = ctrl.add([DownloadLink(None, f"{srv.base}/direct/{FILE_NAME}")], FilePackage("pkg"))
        assert _wait(lambda: item.state in (State.FINISHED, State.FAILED))
        assert item.file_path == os.path.join(str(tmp_path), FILE_NAME)
        ctrl.shutdown()
