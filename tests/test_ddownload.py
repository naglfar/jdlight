"""DDownload (XFS with site-specific changes) against the local XFS test server."""

import time

from jdlite.core.controller import DownloadController, State
from jdlite.core.settings import Settings
from jdlite.plugins.hoster.ddownload import CLOUDFLARE_BLOCKED_WORKAROUND_PROPERTY, DdownloadCom
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import DownloadLink, FilePackage
from jdlite.runtime.plugin import PluginEnvironment

from .apiserver import ApiServer
from .fakeserver import FILE_DATA, FILE_ID, FILE_NAME, FakeServer, Handler


class LocalDdownload(DdownloadCom):
    HOST = "127.0.0.1"
    NAMES = ("127.0.0.1",)
    PATTERNS = (r"https?://127\.0\.0\.1(?::\d+)?/[a-z0-9]{12}(?:/.*)?",)
    OVERRIDES = dict(DdownloadCom.OVERRIDES, websiteSupportsHTTPS=False, supportsShortURLs=False)


def test_patterns():
    reg = PluginRegistry.default()
    for url in ("https://ddownload.com/abcdefghij12", "https://ddl.to/abcdefghij12/name.rar.html"):
        assert reg.find(url) is DdownloadCom


def test_free_download(tmp_path):
    with FakeServer() as srv:
        Handler.last_forms.clear()
        reg = PluginRegistry()
        reg.register(LocalDdownload)
        ctrl = DownloadController(reg, Settings(download_dir=str(tmp_path), chunks=1))
        [item] = ctrl.add([DownloadLink(None, f"{srv.base}/{FILE_ID}/{FILE_NAME}.html")], FilePackage("p"))
        end = time.time() + 30
        while item.state not in (State.FINISHED, State.FAILED, State.OFFLINE) and time.time() < end:
            time.sleep(0.1)
        ctrl.shutdown()
        assert item.state == State.FINISHED, item.message
        assert open(item.file_path, "rb").read() == FILE_DATA


def test_site_markup():
    plugin = DdownloadCom(PluginEnvironment())
    html = '<div class="dk-dl-name">Movie.mkv</div><span class="dk-dl-size">1.4 GB</span>' \
           '<span id="dk2CountdownNum">30</span>'
    plugin.setDownloadLink(DownloadLink(None, "https://ddownload.com/abcdefghij12"))
    assert plugin.scanInfo(html, [None, None, None])[:2] == ["Movie.mkv", "1.4 GB"]
    assert plugin.regexWaittime(html) == "30"


def test_cloudflare_403_workaround():
    forbidden = "<title>403 Forbidden</title><p>You don't have permission to access this resource.</p>"
    seen = []

    def route(req):
        seen.append(req.path)
        if req.path == "/abcdefghij12/name.rar.html":
            return 403, forbidden
        return 200, "<h1 class=\"file-info-name\">name.rar</h1>"

    class Local(DdownloadCom):
        OVERRIDES = dict(DdownloadCom.OVERRIDES, supportsShortURLs=False)

    with ApiServer(route) as srv:
        Local.getContentURL = lambda self, link: (
            f"{srv.base}/abcdefghij12" if link.hasProperty(CLOUDFLARE_BLOCKED_WORKAROUND_PROPERTY)
            else f"{srv.base}/abcdefghij12/name.rar.html")
        link = DownloadLink(None, "https://ddownload.com/abcdefghij12/name.rar.html")
        Local(PluginEnvironment()).run_linkcheck(link)
    assert seen == ["/abcdefghij12/name.rar.html", "/abcdefghij12"]
    assert link.getName() == "name.rar"
