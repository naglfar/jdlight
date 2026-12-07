"""Port of jd.plugins.hoster.ImxTo (image host).

Source: JDownloader SVN, ImxTo.java (revision 54222). Image pages need a
"Continue to your image" form; after it the page shows the direct URL, file
size and MD5. Changes: the 2026 title format "<name> – IMX.to" is recognised,
and the link check always sends the continue form (JD does so when hash checks
are enabled, which is the default) so size and MD5 are known in the link grabber.
"""

from __future__ import annotations

import re
from typing import Optional

from ...runtime.browser import Browser
from ...runtime.encoding import Encoding
from ...runtime.errors import LinkStatus, PluginException
from ...runtime.link import AvailableStatus, DownloadLink
from ...runtime.plugin import PluginForHost
from ...runtime.regex import Regex

PROPERTY_DIRECTURL = "directurl"
EXT_DEFAULT = ".jpg"
TYPE_THUMBNAIL = r"(?i)https?://[^/]+/(?:u/)?t/\d+/\d+/\d+/([a-z0-9]+)\.[a-z]+"
TYPE_FULLSIZE = r"(?i)https?://[^/]+/(?:u/)?i/\d+/\d+/\d+/([a-z0-9]+)\.[a-z]+"


class ImxTo(PluginForHost):
    HOST = "imx.to"
    NAMES = ("imx.to",)
    PATTERNS = (r"https?://(?:\w+\.)?imx\.to/((?:u/)?(?:i|t)/\d+/\d+/\d+/([a-z0-9]+)\.[a-z]+|(?:i/|img\-)[a-z0-9]+)",)
    JD_CLASS = "ImxTo"
    JD_REVISION = 54222
    BASE_URL = "https://imx.to"

    def createNewBrowserInstance(self) -> Browser:
        br = super().createNewBrowserInstance()
        br.setFollowRedirects(True)
        return br

    def getMaxSimultanFreeDownloadNum(self) -> int:
        return 1

    def getMaxChunks(self, account) -> int:
        return 1

    def isResumeable(self, link, account) -> bool:
        return False

    @staticmethod
    def getFID(link: DownloadLink) -> Optional[str]:
        url = link.getPluginPatternMatcher()
        for pattern in (TYPE_THUMBNAIL, TYPE_FULLSIZE):
            if Regex(url, pattern).matches():
                return Regex(url, pattern).getMatch(0)
        return Regex(url, r"/(?:img-)?([a-z0-9]+)$").getMatch(0)

    def getLinkID(self, link: DownloadLink) -> str:
        fid = self.getFID(link)
        return f"{self.HOST}://{fid}" if fid else link.getLinkID()

    # ---- link check ------------------------------------------------------
    def requestFileInformation(self, link: DownloadLink) -> AvailableStatus:
        added_url = link.getPluginPatternMatcher()
        fid = self.getFID(link)
        if not link.name and fid:
            link.setName(fid + EXT_DEFAULT)
        self.br.getPage(f"{self.BASE_URL}/i/{fid}")
        con = self.br.getHttpConnection()
        if (con is not None and con.getResponseCode() == 404) or fid not in (self.br.getURL() or ""):
            if Regex(added_url, TYPE_THUMBNAIL).matches():
                # thumbnail URL of an image whose page is gone: try the full size image directly
                image = re.sub(r"^https?://x", "https://i", added_url.replace("/t/", "/i/", 1))
                con = self.br.cloneBrowser().openHeadConnection(image)
                con.disconnect()
                if self.looksLikeDownloadableContent(con):
                    link.setProperty(PROPERTY_DIRECTURL, image)
                    return AvailableStatus.TRUE
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        self.sendContinueForm(self.br)
        self.getAndSetFileInfo(link)
        dllink = self.findDownloadurl(self.br)
        if dllink:
            link.setProperty(PROPERTY_DIRECTURL, dllink)
        return AvailableStatus.TRUE

    def getAndSetFileInfo(self, link: DownloadLink) -> None:
        br = self.br
        name = br.getRegex(r"<title>\s*IMX\.to\s*/\s*([^<>\"]+)\s*</title>").getMatch(0) \
            or br.getRegex(r"<title>\s*([^<>\"]+?)\s*[–-]\s*IMX\.to\s*</title>").getMatch(0) \
            or br.getRegex(r"class\s*=\s*\"img-title\"[^>]*>\s*(.*?)\s*</").getMatch(0)
        if name:
            name = Encoding.htmlDecode(name).strip()
            if not self.getFileNameExtensionFromString(name):
                name += EXT_DEFAULT
            link.setFinalFileName(name)
        size = br.getRegex(r">\s*File size\s*<[^>]*>\s*([^<]+)\s*<").getMatch(0) \
            or br.getRegex(r"FILESIZE\s*<span[^>]*>([^<]+)</span>").getMatch(0)
        if size:
            link.setDownloadSize(self.parseSize(size))
        md5 = br.getRegex(r">\s*Hash\s*<[^>]*>\s*([0-9a-f]+)\s*<").getMatch(0) \
            or br.getRegex(r"HASH\s*<span[^>]*>([^<]+)</span>").getMatch(0)
        if md5:
            link.setMD5Hash(md5.strip())

    # ---- download --------------------------------------------------------
    def handleFree(self, link: DownloadLink) -> None:
        stored = link.getStringProperty(PROPERTY_DIRECTURL)
        if stored:
            dllink = stored
        else:
            self.requestFileInformation(link)
            dllink = link.getStringProperty(PROPERTY_DIRECTURL)
            if not dllink:
                raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "No download URL")
        try:
            dl = self.openDownload(link, dllink, False, 1)
            con = dl.getConnection()
            if not self.looksLikeDownloadableContent(con):
                self.br.followConnection()
                code = con.getResponseCode()
                if code in (403, 404):
                    raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, f"Server error {code}", 60_000)
                if code == 503:
                    raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE, "Server error 503 too many connections", 60_000)
                raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT)
        except PluginException:
            if stored:
                link.removeProperty(PROPERTY_DIRECTURL)
                raise PluginException(LinkStatus.ERROR_RETRY, "Stored directurl expired") from None
            raise
        dl.startDownload()

    def sendContinueForm(self, br: Browser) -> bool:
        form = br.getFormbyKey("imgContinue")
        if form is None:
            self.logger.info("Failed to find continueForm")
            return False
        br.submitForm(form)
        return True

    @staticmethod
    def findDownloadurl(br: Browser) -> Optional[str]:
        return br.getRegex(r"\"(https?://[^/]+/u/i/[^\"]+)\" ").getMatch(0)
