"""vipr.im (XFS image hoster) and the image hoster parts of the XFS template."""

import time

from jdlite.plugins.decrypter.vipergirls import VipergirlsToBoard
from jdlite.plugins.hoster.viprim import ViprIm
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import DownloadLink
from jdlite.runtime.browser import Browser
from jdlite.runtime.plugin import PluginEnvironment

from .apiserver import ApiServer, download, file_response

FID = "cz42keprvm8z"
NAME = "veronicasnow2.rd.096.jpg"
IMAGE = b"\xff\xd8\xff\xe0" + b"jpeg" * 4000


def image_page(base: str) -> str:
    return f"""<html><title>{NAME} - Vipr.im</title>
<a href="{base}/i/13630/{FID}.jpg/{NAME}" data-fancybox="gallery">
<img src="{base}/i/13630/{FID}.jpg/{NAME}" class="pic img img-responsive" alt="{NAME}" /></a>
<a href="{base}/i/13630/{FID}.jpg?download=1&amp;name={NAME}" download class="ddownloader">dl</a>
<textarea>[URL=https://vipr.im/{FID}][IMG]{base}/th/13630/{FID}.jpg[/IMG][/URL]</textarea>
</html>"""


def route_for(pages):
    def route(req):
        if req.path.startswith("/i/13630/"):
            return file_response(IMAGE, NAME, req.headers, "image/jpeg")
        if req.path.startswith("/th/"):
            return file_response(b"thumb", "thumb.jpg", req.headers, "image/jpeg")
        return pages(req)
    return route


class LocalViprIm(ViprIm):
    BASE = ""
    OVERRIDES = dict(ViprIm.OVERRIDES, websiteSupportsHTTPS=False)

    def getContentURL(self, link):
        return f"{self.BASE}/{self.getFUIDFromURL(link)}"


def test_patterns():
    reg = PluginRegistry.default()
    for url in (f"https://vipr.im/{FID}", f"https://i10.vipr.im/th/13630/{FID}.jpg",
                f"https://i10.vipr.im/i/13630/{FID}.jpg/{NAME}"):
        assert reg.find(url) is ViprIm, url
    thread = "https://vipergirls.to/threads/16500847-Veronica-Snow-100-Natural"
    assert reg.find_crawler(thread) is VipergirlsToBoard


def test_image_urls_use_file_page():
    plugin = ViprIm(PluginEnvironment())
    for url in (f"https://i10.vipr.im/th/13630/{FID}.jpg", f"https://i10.vipr.im/i/13630/{FID}.jpg/{NAME}"):
        assert plugin.getContentURL(DownloadLink(None, url)) == f"https://vipr.im/{FID}"
    assert plugin.getContentURL(DownloadLink(None, f"http://vipr.im/{FID}")) == f"https://vipr.im/{FID}"


def test_filename_from_page():
    plugin = ViprIm(PluginEnvironment())
    plugin.setDownloadLink(DownloadLink(None, f"https://vipr.im/{FID}"))
    assert plugin.scanInfo(image_page("https://i10.vipr.im"), [None, None, None])[0] == NAME


def test_dllink_skips_thumbnails():
    plugin = ViprIm(PluginEnvironment())
    page = image_page("https://i10.vipr.im")
    assert plugin.getDllinkImagehost(page) == f"https://i10.vipr.im/i/13630/{FID}.jpg/{NAME}"
    assert plugin.getDllinkImagehost('<img src="https://i10.vipr.im/th/13630/abc.jpg">') is None


def test_download(tmp_path):
    with ApiServer(route_for(lambda req: (200, image_page(req.base)))) as srv:
        LocalViprIm.BASE = srv.base
        _, link = download(LocalViprIm, f"https://i10.vipr.im/th/13630/{FID}.jpg", tmp_path)
    assert link.getName() == NAME
    assert (tmp_path / NAME).read_bytes() == IMAGE


def test_next_form(tmp_path):
    """Image hosts with a 'continue to image' form."""
    submitted = []

    def pages(req):
        if req.method == "POST":
            submitted.append(req.form)
            return 200, image_page(req.base)
        return 200, (f'<h2>{NAME}</h2><form method="POST" action="">'
                     f'<input type="hidden" name="op" value="view"><input type="hidden" name="id" value="{FID}">'
                     '<input type="hidden" name="method_premium" value="1">'
                     '<input type="submit" name="next" value="Continue to image"></form>')

    with ApiServer(route_for(pages)) as srv:
        LocalViprIm.BASE = srv.base
        _, link = download(LocalViprIm, f"https://vipr.im/{FID}", tmp_path)
    assert len(submitted) == 1 and "method_premium" not in submitted[0]
    assert link.getName() == NAME
    assert (tmp_path / NAME).read_bytes() == IMAGE


def test_request_interval_limit():
    host = "interval.example"
    Browser.setRequestIntervalLimitGlobal(host, True, 150)
    try:
        start = time.monotonic()
        for h in (host, "img." + host, host):
            Browser._wait_interval_limit(h)
        assert time.monotonic() - start >= 0.29
        start = time.monotonic()
        Browser._wait_interval_limit("other.example")
        Browser._wait_interval_limit("other.example")
        assert time.monotonic() - start < 0.1
    finally:
        Browser._interval_limits.pop(host, None)
