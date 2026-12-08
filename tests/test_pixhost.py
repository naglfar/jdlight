"""pixhost.cc image host and gallery crawler."""

from jdlite.plugins.decrypter.pixhost import PixhostToGallery
from jdlite.plugins.hoster.pixhost import PixhostTo
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import DownloadLink
from jdlite.runtime.errors import LinkStatus, PluginException
from jdlite.runtime.plugin import PluginEnvironment

from .apiserver import ApiServer, download, file_response

IMAGE = b"\xff\xd8\xff\xe0" + b"jpeg" * 3000
PATH = "7713/821898877_june2160.jpg"


def show_page(base: str) -> str:
    """Image page of a gallery image: the gallery JSON lists all images."""
    items = "".join(f"""{{
    src: '{base}/images/7713/{name}',
    title: '{name.split("_", 1)[1]}',
    image_name: "{name}" }},""" for name in ("821898861_june2159.jpg", "821898877_june2160.jpg"))
    return f"""<html><script>var pswp_items = [{items}];</script>
<div class="show-menu__item show-gallery"><a href="/gallery/LKyy6">Gallery</a></div>
<a href="{base}/images/7713/821898861_june2159.jpg">first</a></html>"""


def gallery_page(base: str) -> str:
    return f"""<html><h1 id="age-gate-title">Adults only</h1>
<h2 id="gallery-share-title">Share gallery</h2>
<h1>June 4 - 2013-08-22</h1>
<a href="https://pixhost.cc/show/7713/1_a.jpg"><img src="https://t3.pixhost.cc/thumbs/7713/1_a.jpg"></a>
<a href="https://pixhost.cc/show/7713/2_b.jpg"><img src="https://t3.pixhost.cc/thumbs/7713/2_b.jpg"></a>
<img src="https://t3.pixhost.cc/thumbs/7713/3_c.jpg">
[url=https://pixhost.cc/show/7713/1_a.jpg%5D%5Bimg]x[/img][/url]</html>"""


class LocalPixhost(PixhostTo):
    BASE = ""

    def getFullsizeImageContenturl(self, link):
        info = self._url_info(link)
        return f"{self.BASE}/show/{info.getMatch(0)}"


def test_patterns():
    reg = PluginRegistry.default()
    for url in (f"https://pixhost.cc/show/{PATH}", f"https://t3.pixhost.cc/thumbs/{PATH}",
                f"https://img3.pixhost.cc/images/{PATH}", f"https://pixhost.to/show/{PATH}"):
        assert reg.find(url) is PixhostTo, url
        assert reg.find_crawler(url) is None
    assert reg.find_crawler("https://pixhost.cc/gallery/LKyy6") is PixhostToGallery


def test_content_url_and_name():
    plugin = PixhostTo(PluginEnvironment())
    for url in (f"https://t3.pixhost.cc/thumbs/{PATH}", f"https://pixhost.to/show/{PATH}"):
        link = DownloadLink(None, url)
        assert plugin.getFullsizeImageContenturl(link) == f"https://pixhost.cc/show/{PATH}"
        assert plugin.getFilenameFromURL(link) == "821898877_june2160.jpg"
        assert plugin.getLinkID(link) == "pixhostto://image/7713_821898877"


def test_download_picks_the_image_of_the_gallery_json(tmp_path):
    requested = []

    def route(req):
        if req.path.startswith("/images/"):
            requested.append(req.path)
            # pixhost sometimes answers images with text/plain
            return file_response(IMAGE, "x.jpg", req.headers, "text/plain")
        if req.path == f"/show/{PATH}":
            return 200, show_page(req.base)
        return 404, "<p>Bild existiert nicht</p>"

    with ApiServer(route) as srv:
        LocalPixhost.BASE = srv.base
        _, link = download(LocalPixhost, f"https://t3.pixhost.cc/thumbs/{PATH}", tmp_path)
    assert requested[-1] == "/images/7713/821898877_june2160.jpg"
    assert link.getName() == "821898877_june2160.jpg" and link.getDownloadSize() == len(IMAGE)
    assert (tmp_path / "821898877_june2160.jpg").read_bytes() == IMAGE


def test_offline(tmp_path):
    with ApiServer(lambda req: (404, "<p>Bild existiert nicht</p>")) as srv:
        LocalPixhost.BASE = srv.base
        link = DownloadLink(None, f"https://pixhost.cc/show/{PATH}")
        try:
            LocalPixhost(PluginEnvironment()).run_linkcheck(link)
            raise AssertionError("expected offline")
        except PluginException as e:
            assert e.status == LinkStatus.ERROR_FILE_NOT_FOUND


def test_gallery(monkeypatch):
    with ApiServer(lambda req: (200, gallery_page(req.base))) as srv:
        crawler = PixhostToGallery(PluginEnvironment())
        monkeypatch.setattr(crawler.br, "getPage", _rewrite(crawler.br.getPage, srv.base))
        links = crawler.run_crawl("https://pixhost.to/gallery/LKyy6")
    # one image page URL per image, thumbnails and broken BBCode URLs merged
    assert [link.getPluginPatternMatcher() for link in links] == [
        "https://pixhost.cc/show/7713/1_a.jpg", "https://pixhost.cc/show/7713/2_b.jpg",
        "https://pixhost.cc/show/7713/3_c.jpg"]
    assert links[0].getFilePackage().getName() == "June 4 - 2013-08-22"


def _rewrite(get_page, base):
    def wrapper(url):
        return get_page(base + "/" + url.split("/", 3)[3])
    return wrapper
