"""Port of jd.plugins.hoster.PixeldrainCom (API based, anonymous download).

Source: JDownloader SVN, PixeldrainCom.java (revision 54008). Ported: API base
auto-detection (``/api/misc/ping`` on every domain, for ISP blocks), link check
via ``/api/file/<id>/info`` (name, size, SHA-256, captcha requirement, abuse),
"filesystem" links (direct download, not checked), reCaptcha v2 when the file is
rate limited, API error handling.

Not ported yet: API-key accounts, the speed limit / reconnect setting
(JD default "allow speed limited download" is what happens here), mass link check.
"""

from __future__ import annotations

import json
import threading
import urllib.parse
from typing import ClassVar, Optional

from ...runtime.browser import Browser
from ...runtime.captcha import CaptchaType
from ...runtime.errors import LinkStatus, PluginException
from ...runtime.link import AvailableStatus, DownloadLink
from ...runtime.plugin import PluginForHost
from ...runtime.regex import Regex, quote

DOMAINS = ("pixeldrain.com", "pixeldrain.net", "pixeldra.in", "pixeldrain.nl", "pixeldrain.biz",
           "pixeldrain.tech", "pixeldrain.dev")
RECAPTCHA_SITEKEY = "6Lfbzz4UAAAAAAaBgox1R7jU0axiGneLDkOA-PKf"
PROPERTY_CAPTCHA_REQUIRED = "captcha_required"


def isCaptchaRequiredStatus(value: Optional[str]) -> bool:
    # "file_rate_limited_captcha_required", "virus_detected_captcha_required", …
    return bool(value) and value.lower().endswith("_captcha_required")


class PixeldrainCom(PluginForHost):
    HOST = DOMAINS[0]
    NAMES = DOMAINS
    PATTERNS = (r"https?://(?:www\.)?(?:" + "|".join(quote(d) for d in DOMAINS)
                + r")/(?:api/filesystem/([A-Za-z0-9]{2,}/.+)|u/([A-Za-z0-9]{2,})|api/file/([A-Za-z0-9]{2,})"
                  r"|([A-Za-z0-9]{2,}))",)
    JD_CLASS = "PixeldrainCom"
    JD_REVISION = 54008
    #: https base URLs tried by getAPIBase (tests point this at a local server)
    API_CANDIDATES: ClassVar[tuple] = tuple(f"https://{d}/api" for d in DOMAINS)
    _api_base: ClassVar[dict] = {}
    _api_lock = threading.Lock()

    def createNewBrowserInstance(self) -> Browser:
        br = super().createNewBrowserInstance()
        br.getHeaders().put("User-Agent", "JDownloader")
        br.setFollowRedirects(True)
        return br

    def getAGBLink(self) -> str:
        return f"https://{self.getHost()}/about"

    def isResumeable(self, link, account) -> bool:
        return True

    def getMaxChunks(self, account) -> int:
        link = self.getDownloadLink()
        return 0 if link is not None and self.isLinktypeFilesystem(link) else 1

    # ---- ids -------------------------------------------------------------
    @staticmethod
    def getFilesystemFileID(link: DownloadLink) -> Optional[str]:
        return Regex(link.getPluginPatternMatcher(), r"(?i)https?://[^/]+/api/filesystem/(.+)").getMatch(0)

    def isLinktypeFilesystem(self, link: DownloadLink) -> bool:
        return self.getFilesystemFileID(link) is not None

    def getFID(self, link: DownloadLink) -> Optional[str]:
        fs = self.getFilesystemFileID(link)
        if fs:
            return fs
        row = Regex(link.getPluginPatternMatcher(), self.PATTERNS[0]).getRow(0)
        if not row:
            return None
        return next((v for v in row[1:4] if v), None)

    def getLinkID(self, link: DownloadLink) -> str:
        fid = self.getFID(link)
        return f"{self.HOST}://{fid}" if fid else link.getLinkID()

    # ---- API -------------------------------------------------------------
    def getAPIBase(self, br: Optional[Browser] = None) -> str:
        key = self.API_CANDIDATES
        with self._api_lock:
            base = self._api_base.get(key)
            if base:
                return base
            br = br.cloneBrowser() if br is not None else self.createNewBrowserInstance()
            for candidate in self.API_CANDIDATES:
                try:
                    br.getPage(candidate + "/misc/ping")
                    if br.toString().strip().lower() == "pong":
                        self.logger.info("Auto detected api base: %s", candidate)
                        self._api_base[key] = candidate
                        return candidate
                except Exception as e:  # noqa: BLE001 - try the next domain, like JD
                    self.logger.info("API base %s failed: %s", candidate, e)
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE,
                                  "Blocked by ISP? See: pixeldrain.com/about#toc_8", 30 * 60 * 1000)

    def checkErrors(self, br: Browser, link: Optional[DownloadLink]) -> dict:
        try:
            entries = json.loads(br.toString())
        except ValueError:
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Invalid API response", 60_000) from None
        if not isinstance(entries, dict) or entries.get("success", True) is not False:
            return entries
        value = entries.get("value") or ""
        message = entries.get("message")
        if isCaptchaRequiredStatus(value):
            raise PluginException(LinkStatus.ERROR_CAPTCHA, message)
        if value.lower() == "not_found":
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        if value.lower() == "out_of_transfer":
            # filesystem link whose owner is out of traffic
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, message, 2 * 60 * 60 * 1000)
        raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, message, 60_000)

    # ---- link check ------------------------------------------------------
    def requestFileInformation(self, link: DownloadLink) -> AvailableStatus:
        if self.isLinktypeFilesystem(link):
            if not link.getName():
                link.setName(self.getFileNameFromURL(link.getPluginPatternMatcher()))
            return AvailableStatus.UNCHECKABLE
        fid = self.getFID(link)
        self.br.getPage(f"{self.getAPIBase(self.br)}/file/{fid}/info")
        data = self.checkErrors(self.br, link)
        if data.get("id") != fid:
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        self.setDownloadLinkInfo(link, data)
        if not link.isAvailable():
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        return AvailableStatus.TRUE

    @staticmethod
    def setDownloadLinkInfo(link: DownloadLink, data: dict) -> None:
        if data.get("name"):
            link.setFinalFileName(data["name"])
        if data.get("size") is not None:
            link.setVerifiedFileSize(int(data["size"]))
        if data.get("hash_sha256"):
            link.setSha256Hash(str(data["hash_sha256"]))
        if data.get("description"):
            link.setComment(data["description"])
        if isCaptchaRequiredStatus(data.get("availability")):
            link.setProperty(PROPERTY_CAPTCHA_REQUIRED, True)
        else:
            link.removeProperty(PROPERTY_CAPTCHA_REQUIRED)
        # abused files still deliver their info, but cannot be downloaded
        link.setAvailable(not data.get("abuse_type"))

    # ---- download --------------------------------------------------------
    def handleFree(self, link: DownloadLink) -> None:
        self.requestFileInformation(link)
        if self.isLinktypeFilesystem(link):
            dllink = link.getPluginPatternMatcher()
        else:
            query = "download="
            if link.hasProperty(PROPERTY_CAPTCHA_REQUIRED):
                token = self.solveWebCaptcha(CaptchaType.RECAPTCHA_V2, RECAPTCHA_SITEKEY,
                                             f"https://{self.getHost()}/u/{self.getFID(link)}")
                if not token:
                    raise PluginException(LinkStatus.ERROR_CAPTCHA)
                query += "&recaptcha_response=" + urllib.parse.quote(token, safe="")
            dllink = f"{self.getAPIBase(self.br)}/file/{self.getFID(link)}?{query}"
        dl = self.openDownload(link, dllink, self.isResumeable(link, None), self.getMaxChunks(None))
        if not self.looksLikeDownloadableContent(dl.getConnection()):
            self.br.followConnection()
            self.checkErrors(self.br, link)
            # API: never "plugin defect"
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error", 5 * 60 * 1000)
        dl.startDownload()
