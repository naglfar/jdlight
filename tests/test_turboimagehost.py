"""turboimagehost.com: image pages, thumbnails and albums -> full-size image URLs."""

import pytest

from jdlite.plugins.decrypter.turboimagehost import TurboimagehostCom
from jdlite.plugins.hoster.directhttp import DirectHTTP
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime.errors import LinkStatus, PluginException
from jdlite.runtime.plugin import PluginEnvironment

from .apiserver import ApiServer

IMAGE = "https://s8d10.turboimg.net/sp/95daa4189d0892c327d858821c56ea5f/fanta451.jpg"
PAGE = "https://www.turboimagehost.com/p/133405567/fanta451.jpg.html"


def image_page() -> str:
    return f"""<html><title>Fanta 451 (fanta451.jpg) Image - 133405567 - TurboImageHost.com</title>
<a href="{IMAGE}"><img src="{IMAGE}" class="uImage" id="uImage"></a>
<p>File size: 136.93 KB</p></html>"""


def album_page(page: int) -> str:
    images = "".join(f'<a href="/p/{100 + page * 10 + i}/img{page}{i}.jpg.html"><img src="x"></a>'
                     f'<a href="https://www.turboimagehost.com/p/{100 + page * 10 + i}/img{page}{i}.jpg.html">again</a>'
                     for i in range(2))
    # page 2 links to itself as "next" as well: the crawler must stop there
    nav = '<a label="Next" href="?p=2">'
    return f'<div class="galleryTitle"><h1>My &amp; Album</h1></div>{images}{nav}'


def crawl(route, url, monkeypatch):
    requested = []

    def logging_route(req):
        requested.append(req.path + (f"?p={req.q('p')}" if req.q("p") else ""))
        return route(req)

    with ApiServer(logging_route) as srv:
        crawler = TurboimagehostCom(PluginEnvironment())
        get_page = crawler.br.getPage

        def local(page_url):
            if page_url.startswith("https://"):
                page_url = srv.base + "/" + page_url.split("/", 3)[3]
            return get_page(page_url)

        monkeypatch.setattr(crawler.br, "getPage", local)
        return crawler.run_crawl(url), requested


def test_patterns():
    reg = PluginRegistry.default()
    for url in (PAGE, "https://s8d10.turboimg.net/t1/133405567_fanta451.jpg",
                "https://www.turboimagehost.com/album/123/my-album/", "https://turboimagehost.net/p/1/a.jpg.html"):
        assert reg.find_crawler(url) is TurboimagehostCom, url
    # the full-size image is a plain file for DirectHTTP
    assert reg.find_crawler(IMAGE) is None and reg.find(IMAGE) is DirectHTTP


@pytest.mark.parametrize("url", [PAGE, "https://s8d10.turboimg.net/t1/133405567_fanta451.jpg",
                                 "https://turboimagehost.net/p/133405567/fanta451.jpg.html"])
def test_image(url, monkeypatch):
    def route(req):
        if req.path == "/p/133405567/fanta451.jpg.html":
            return 200, image_page()
        return 404, "not found"

    [link], requested = crawl(route, url, monkeypatch)
    assert requested == ["/p/133405567/fanta451.jpg.html"]  # thumbnails and the dead domain use the image page
    assert link.getPluginPatternMatcher() == IMAGE
    assert link.getName() == "fanta451.jpg"
    assert link.getDownloadSize() == int(136.93 * 1024)
    assert link.getContentUrl() == PAGE


def test_album_pages(monkeypatch):
    def route(req):
        return 200, album_page(int(req.q("p", "1")))

    links, requested = crawl(route, "https://www.turboimagehost.com/album/123/my-album/", monkeypatch)
    assert requested == ["/album/123/my-album/", "/album/123/my-album/?p=2"]
    urls = [link.getPluginPatternMatcher() for link in links]
    assert len(urls) == 4 and len(set(urls)) == 4  # relative and absolute links of an image merged
    assert all(u.endswith(".jpg.html") and "/p/1" in u for u in urls)
    assert links[0].getFilePackage().getName() == "My & Album"


def test_offline(monkeypatch):
    with pytest.raises(PluginException) as e:
        crawl(lambda req: (404, "gone"), PAGE, monkeypatch)
    assert e.value.status == LinkStatus.ERROR_FILE_NOT_FOUND


def test_cloudflare_challenge_without_flaresolverr(monkeypatch):
    def route(req):
        return (403, "<html><title>Just a moment...</title></html>", "text/html",
                {"Server": "cloudflare", "cf-mitigated": "challenge"})

    with pytest.raises(PluginException) as e:
        crawl(route, PAGE, monkeypatch)
    assert e.value.status == LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE
    assert "FlareSolverr" in e.value.message
