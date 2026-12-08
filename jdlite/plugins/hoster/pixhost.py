"""Port of jd.plugins.hoster.PixhostTo (image host pixhost.cc, formerly pixhost.to).

Source: JDownloader SVN, PixhostTo.java (revision 53216). Ported: image page
(``/show/``), thumbnail (``/thumbs/``) and direct image (``/images/``) URLs,
the dead pixhost.to domain, the "workingproxy.link" mirror for country blocked
visitors, the image URL from the page's gallery JSON, the file name with the
image ID (``<id>_<name>``) for gallery images, the file size via a request to
the image, ``text/plain`` image responses (checked by file signature).
"""

from __future__ import annotations

import re
from typing import Optional

from ...runtime.browser import Browser, URLConnection
from ...runtime.encoding import Encoding
from ...runtime.errors import LinkStatus, PluginException
from ...runtime.link import AvailableStatus, DownloadLink
from ...runtime.plugin import PluginForHost
from ...runtime.regex import Regex, quote

DOMAINS = ("pixhost.cc", "pixhost.to", "pixho.st", "workingproxy.link")
DEAD_DOMAINS = ("pixhost.to",)
PROXY_DOMAIN = "workingproxy.link"
EXT_DEFAULT = ".jpg"
PATTERN = r"https?://(?:\w+\.)?(?:" + "|".join(quote(d) for d in DOMAINS) + r")/(?:show|thumbs|images)/((\d+)/(\d+)_([^/<>#]+))"
#: file signatures of images (JD: FileSignatures, ImageExtensions)
_IMAGE_SIGNATURES = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a", b"BM")


def is_country_blocked(br: Browser) -> bool:
    """JD: PixhostToGallery.isCountryBlocked."""
    return br.containsHTML(r"(<title>\s*Pixhost\s*(-?\s*)?Regional Access Notice\s*</title>"
                           r"|>\s*Pixhost is unavailable in( the United Kingdom)?)")


class PixhostTo(PluginForHost):
    HOST = DOMAINS[0]
    NAMES = DOMAINS
    PATTERNS = (PATTERN,)
    JD_CLASS = "PixhostTo"
    JD_REVISION = 53216

    def createNewBrowserInstance(self) -> Browser:
        br = super().createNewBrowserInstance()
        br.setFollowRedirects(True)
        return br

    def getMaxSimultanFreeDownloadNum(self) -> int:
        return -1

    def getMaxChunks(self, account) -> int:
        return 1

    def isResumeable(self, link, account) -> bool:
        return False

    @staticmethod
    def _url_info(link: DownloadLink) -> Regex:
        return Regex(link.getPluginPatternMatcher(), PATTERN)

    def getFID(self, link: DownloadLink) -> Optional[str]:
        info = self._url_info(link)
        return f"{info.getMatch(1)}_{info.getMatch(2)}" if info.getMatch(1) else None

    def getLinkID(self, link: DownloadLink) -> str:
        fid = self.getFID(link)
        return f"pixhostto://image/{fid}" if fid else link.getLinkID()

    def getFilenameFromURL(self, link: DownloadLink) -> str:
        """Image ID + name: images of a gallery may all have the same name."""
        info = self._url_info(link)
        return f"{info.getMatch(2)}_{info.getMatch(3)}"

    def getFullsizeImageContenturl(self, link: DownloadLink) -> str:
        url = link.getPluginPatternMatcher()
        info = self._url_info(link)
        host = Browser.host_of(url) or self.getHost()  # without subdomain
        if host in DEAD_DOMAINS:
            host = self.getHost()
        return f"https://{host}/show/{info.getMatch(1)}/{info.getMatch(2)}_{info.getMatch(3)}"

    # ---- link check ------------------------------------------------------
    def requestFileInformation(self, link: DownloadLink) -> AvailableStatus:
        self.dllink = None
        filename_from_url = self.getFilenameFromURL(link)
        if not link.name:
            link.setName(filename_from_url)
        br = self.br
        url = self.getFullsizeImageContenturl(link)
        br.getPage(url)
        if is_country_blocked(br) and f"/{PROXY_DOMAIN}/" not in url.lower():
            url = re.sub(r"(?i)^https://.*?/", f"https://{PROXY_DOMAIN}/", url, count=1)
            br.getPage(url)
        con = br.getHttpConnection()
        if (con is not None and con.getResponseCode() == 404) or br.containsHTML(r">\s*Picture doesn\'t exist"):
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        if is_country_blocked(br):
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, "GEO blocked")
        part_of_gallery = br.containsHTML(r"class\s*=\s*\"[^\"]*show-(?:toolbar-)?gallery[^\"]*\"")
        filename = br.getRegex(r"title\s*:\s*'([^<>\"\']+)'").getMatch(0) \
            or br.getRegex(r"class\s*=\s*\"fa fa-picture-o\"[^>]*>\s*</i>\s*([^<]+)\s*<").getMatch(0)
        if part_of_gallery or not filename:
            # the title in the page may be the same for all images of a gallery
            filename = filename_from_url
        # the page of a gallery image lists all images of the gallery -> take the entry of this one
        current = br.getRegex(r"\{[^\}]*?" + re.escape(filename_from_url) + r"[^\}]*?\}").getMatch(-1)
        dllink = Regex(current, r"src\s*?:\s*?\'(http[^\"\']+)\'").getMatch(0) if current else None
        if not dllink:
            dllink = br.getRegex(r"(https?://[^/]+/images/[^<>\"\']+)").getMatch(0)
        ext = self.getFileNameExtensionFromString(dllink, EXT_DEFAULT) if dllink else EXT_DEFAULT
        filename = self.applyFilenameExtension(Encoding.htmlDecode(filename).strip(), ext)
        link.setFinalFileName(filename)
        if dllink:
            self.dllink = Encoding.htmlOnlyDecode(dllink)
            self.basicLinkCheck(link)
        return AvailableStatus.TRUE

    def basicLinkCheck(self, link: DownloadLink) -> None:
        """JD: basicLinkCheck -> file size from the image response."""
        con = self.br.cloneBrowser().openGetConnection(self.dllink)
        try:
            if not self.looksLikeDownloadableContent(con):
                if con.getResponseCode() == 404:
                    raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
                raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Image broken?", 60_000)
            size = con.getCompleteContentLength()
            if size > 0:
                link.setVerifiedFileSize(size)
        finally:
            con.disconnect()

    # ---- download --------------------------------------------------------
    def handleFree(self, link: DownloadLink) -> None:
        self.requestFileInformation(link)
        if not self.dllink:
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT)
        dl = self.openDownload(link, self.dllink, self.isResumeable(link, None), self.getMaxChunks(None))
        if not self.looksLikeDownloadableContent(dl.getConnection()):
            self.br.followConnection()
            if dl.getConnection().getResponseCode() == 404:
                raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Image broken?", 60_000)
        dl.startDownload()

    def looksLikeDownloadableContent(self, con: URLConnection) -> bool:
        if con.isOK() and (con.getContentType() or "").split(";")[0].strip().lower() == "text/plain":
            # images are sometimes served as text/plain: check the file signature
            try:
                head = con.peek(32)
            except Exception:  # noqa: BLE001
                head = b""
            if head:
                return head.startswith(_IMAGE_SIGNATURES) or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")
        return super().looksLikeDownloadableContent(con)
