"""Port of jd.plugins.decrypter.TurboimagehostCom (image host turboimagehost.com).

Source: JDownloader SVN, TurboimagehostCom.java (revision 52704). Image pages
(``/p/<id>/<name>.html``) and thumbnails (``<server>.turboimg.net/t1/<id>_<name>``)
become the full-size image URL (downloaded by DirectHTTP) with name and size
from the page; albums (``/album/<id>/<name>/``) become their image pages, page
by page, in one package named after the album.

Changes: the dead domain turboimagehost.net is replaced by turboimagehost.com.
The image pages are behind a Cloudflare challenge (solved by FlareSolverr if
configured); the images themselves are not.
"""

from __future__ import annotations

import os
import re
from typing import List, Set
from urllib.parse import unquote, urljoin, urlparse

from ...runtime.browser import Browser
from ...runtime.encoding import Encoding, parse_size
from ...runtime.errors import LinkStatus, PluginException
from ...runtime.flaresolverr import is_challenge
from ...runtime.link import DownloadLink, FilePackage
from ...runtime.plugin import CryptedLink, PluginForDecrypt
from ...runtime.regex import Regex, quote

DOMAINS = ("turboimagehost.com", "turboimagehost.net", "turboimg.net")
DEAD_DOMAINS = ("turboimagehost.net",)
PATTERN_IMAGE = r"(?i)/p/(\d+)/([^/]+)(\.html)"
PATTERN_THUMBNAIL = r"(?i)//([a-z0-9\-]+\.turboimg\.net)/t1/(\d+)_([^/]+(\.jpe?g|png|gif))"
PATTERN_ALBUM = r"(?i)/album/(\d+)/([^/]+)/?"
_HOSTS = "|".join(quote(d) for d in DOMAINS)


class TurboimagehostCom(PluginForDecrypt):
    HOST = DOMAINS[0]
    NAMES = DOMAINS
    PATTERNS = (
        r"(?i)https?://(?:www\.)?(?:" + _HOSTS + r")/(?:p/\d+/[^/]+\.html|album/\d+/[^/]+/?)"
        r"|https?://[a-z0-9\-]+\.turboimg\.net/t1/\d+_[^/]+\.(?:jpe?g|png|gif)",
    )
    JD_CLASS = "TurboimagehostCom"
    JD_REVISION = 52704

    def createNewBrowserInstance(self) -> Browser:
        br = super().createNewBrowserInstance()
        br.setFollowRedirects(True)
        return br

    def decryptIt(self, param: CryptedLink) -> List[DownloadLink]:
        url = param.getCryptedUrl()
        host = urlparse(url).hostname or ""
        if host.removeprefix("www.") in DEAD_DOMAINS:
            url = re.sub(r"(?i)^(https?://)[^/]+", rf"\1www.{self.getHost()}", url, count=1)
        if Regex(url, PATTERN_ALBUM).patternFind():
            return self.crawlAlbum(url)
        return self.crawlImage(url)

    def crawlAlbum(self, contenturl: str) -> List[DownloadLink]:
        br = self.br
        br.getPage(contenturl)
        self.checkOffline(br)
        gallery_id = Regex(contenturl, PATTERN_ALBUM).getMatch(0)
        title = br.getRegex(r"class\s*=\s*\"galleryTitle\">\s*<h1>\s*(.*?)\s*</h1>").getMatch(0)
        if not title:
            self.logger.warning("Failed to find gallery title -> Using gallery_id as fallback")
            title = gallery_id
        fp = FilePackage(Encoding.htmlDecode(title).strip())
        ret: List[DownloadLink] = []
        seen: Set[str] = set()
        pages: Set[str] = set()
        page = 1
        while not self.isAbort():
            for m in re.finditer(PATTERN_IMAGE, br.toString()):
                image_url = urljoin(br.getURL(), m.group(0))
                if image_url in seen:
                    continue
                seen.add(image_url)
                image = self.createDownloadlink(image_url)
                image._setFilePackage(fp)
                ret.append(image)
                self.distribute(image)
            self.logger.info("Crawled page %d | Found items so far: %d", page, len(ret))
            next_page = br.getRegex(r"label\s*=\s*\"Next\"\s*href\s*=\s*\"(\?p=\d+)\"").getMatch(0)
            if not next_page:
                break
            if next_page in pages:
                self.logger.info("Stopping because: nextPage has already been crawled")
                break
            pages.add(next_page)
            br.getPage(urljoin(br.getURL(), next_page))
            page += 1
        return ret

    def crawlImage(self, url: str) -> List[DownloadLink]:
        thumbnail = Regex(url, PATTERN_THUMBNAIL)
        if thumbnail.patternFind():
            # thumbnail -> image page, which has the full-size URL
            contenturl = f"https://www.{self.getHost()}/p/{thumbnail.getMatch(1)}/{thumbnail.getMatch(2)}.html"
        else:
            contenturl = url
        br = self.br
        br.getPage(contenturl)
        self.checkOffline(br)
        finallink = br.getRegex(r"\"(https?://s\d+d\d+\.[^/]+/sp/[a-z0-9]+/.*?)\"").getMatch(0)
        if not finallink:
            con = br.getHttpConnection()
            if con is not None and is_challenge(con.getResponseCode(), con.response.headers, br.toString()):
                raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE,
                                      "Cloudflare challenge: set up FlareSolverr in the settings", 60_000)
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT)
        finallink = Encoding.htmlOnlyDecode(finallink)
        link = self.createDownloadlink(finallink)
        filename = unquote(os.path.basename(urlparse(finallink).path))
        if filename:
            link.setName(re.sub(r"(?i)\.html?$", "", filename))
        else:
            self.logger.warning("Failed to find filename")
        size = parse_size(br.getRegex(r"File size: (\d+[^<]+)</p>").getMatch(0))
        if size > 0:
            link.setDownloadSize(size)
        link.setAvailable(True)
        link.setContentUrl(contenturl)
        return [link]

    @staticmethod
    def checkOffline(br: Browser) -> None:
        con = br.getHttpConnection()
        if con is not None and con.getResponseCode() == 404:
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        # removed images redirect to the main page
        if urlparse(br.getURL() or "").path in ("", "/"):
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
