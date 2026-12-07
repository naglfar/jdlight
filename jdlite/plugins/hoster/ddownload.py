"""Port of jd.plugins.hoster.DdownloadCom (XFileSharingProBasic with site-specific changes).

Source: JDownloader SVN, DdownloadCom.java (revision 53187). Ported: the
anonymous download (``adblock_detected=0`` in the captcha form, the site's own
file name / size / countdown markup, "Password Protected" pages, copyright
bans, HTTP 429/500), the Cloudflare 403 workaround (retry via the plain
``https://ddownload.com/<id>`` URL), short URLs, ``JDownloader2`` User-Agent.

Not ported yet: accounts/premium (website and API), traffic display, the
e-mail check for accounts.
"""

from __future__ import annotations

from typing import List, Optional

from ...runtime.browser import Browser
from ...runtime.errors import LinkStatus, PluginException
from ...runtime.form import Form
from ...runtime.link import AvailableStatus, DownloadLink
from ...runtime.regex import Regex
from ..templates.xfilesharingprobasic import XFileSharingProBasic, build_annotation_url

DOMAINS = ("ddownload.com", "ddl.to", "api.ddl.to", "esimpurcuesc.ddownload.com")
CLOUDFLARE_BLOCKED_WORKAROUND_PROPERTY = "cloudflare_block_workaround"


class _CloudflareBlocked(Exception):
    """JD: RuntimeException(CLOUDFLARE_BLOCKED_WORKAROUND_PROPERTY) from isOffline."""


class DdownloadCom(XFileSharingProBasic):
    HOST = DOMAINS[0]
    NAMES = DOMAINS
    PATTERNS = (build_annotation_url(DOMAINS),)
    JD_CLASS = "DdownloadCom"
    JD_REVISION = 53187
    OVERRIDES = {
        "isResumeable": True,
        "getMaxChunks": 1,
        # XFSConfigDdownloadCom.getMaxSimultaneousFreeDownloads default
        "getMaxSimultaneousFreeAnonymousDownloads": 1,
        "supportsPreciseExpireDate": ["/?op=payments"],
        "supports_availablecheck_filesize_html": False,
        "supports_availablecheck_filename_abuse": False,
        "supports_availablecheck_alt": False,
        "supportsShortURLs": True,
        "getDeadDomains": ["api.ddl.to", "esimpurcuesc.ddownload.com"],
    }

    def createNewBrowserInstance(self) -> Browser:
        br = super().createNewBrowserInstance()
        br.getHeaders().put("User-Agent", "JDownloader2")
        return br

    def siteSupportedNames(self) -> List[str]:
        return [*super().siteSupportedNames(), "ddl"]

    def buildExternalDownloadURL(self, link: DownloadLink) -> str:
        fid = self.getFUIDFromURL(link)
        return f"https://{self.getHost()}/{fid}" if fid else link.getPluginPatternMatcher()

    def getContentURL(self, link: DownloadLink) -> str:
        if link.hasProperty(CLOUDFLARE_BLOCKED_WORKAROUND_PROPERTY):
            return self.buildExternalDownloadURL(link)
        return super().getContentURL(link)

    # ---- link check ------------------------------------------------------
    def isOffline(self, link: DownloadLink, br: Browser) -> bool:
        if (br.containsHTML(r">\s*You don't have permission to access this resource.<")
                and br.containsHTML(r"<title>\s*403 Forbidden\s*</title>")
                and not link.hasProperty(CLOUDFLARE_BLOCKED_WORKAROUND_PROPERTY)):
            link.setProperty(CLOUDFLARE_BLOCKED_WORKAROUND_PROPERTY, True)
            raise _CloudflareBlocked()
        if br.containsHTML(r">\s*This file was banned by copyright"):
            return True
        return super().isOffline(link, br)

    def resolveShortURL(self, link: DownloadLink) -> None:
        try:
            super().resolveShortURL(link)
        except _CloudflareBlocked:
            super().resolveShortURL(link)

    def requestFileInformationWebsite(self, link: DownloadLink, account) -> AvailableStatus:
        try:
            return super().requestFileInformationWebsite(link, account)
        except _CloudflareBlocked:
            self.logger.info("403 page: retrying via %s", self.buildExternalDownloadURL(link))
            return super().requestFileInformationWebsite(link, account)

    def scanInfo(self, html: str, file_info: List[Optional[str]]) -> List[Optional[str]]:
        super().scanInfo(html, file_info)
        name = Regex(html, r"class=\"[^\"]*dk-dl-name\"[^>]*>\s*([^<]+)\s*</").getMatch(0) \
            or Regex(html, r"<h1[^>]*class=\"file-info-name\"[^>]*>([^<]+)</h1>").getMatch(0) \
            or Regex(html, r"class=\"[^\"]*filename\"[^>]*>\s*([^<]+)\s*</").getMatch(0) \
            or Regex(html, r"class=\"[^\"]*dl-file-name\"[^>]*>\s*([^<]+)\s*</").getMatch(0)
        size = Regex(html, r"class=\"[^\"]*dk-dl-size\"[^>]*>\s*([^<]+)\s*</").getMatch(0) \
            or Regex(html, r"class=\"(?:dl-)?file-size\">([^<>\"]+)<").getMatch(0) \
            or Regex(html, r"\[<font[^>]*>(\d+[^<>\"]+)</font>\]").getMatch(0) \
            or Regex(html, r"class=\"[^\"]*filesize\"[^>]*>\s*([^<]+)\s*</").getMatch(0)
        if name:
            file_info[0] = name
        if size:
            file_info[1] = size
        return file_info

    # ---- download --------------------------------------------------------
    def handleCaptcha(self, link: DownloadLink, br: Browser, form: Form) -> None:
        if form is not None and form.hasInputFieldByName("adblock_detected"):
            form.put("adblock_detected", "0")
        super().handleCaptcha(link, br, form)

    def regexWaittime(self, html: str) -> Optional[str]:
        return Regex(html, r"id=\"dk2CountdownNum\"[^>]*>\s*(\d{1,2})").getMatch(0) or super().regexWaittime(html)

    def isPasswordProtectedHTML(self, br: Browser) -> bool:
        return br.containsHTML(r"class=\"dk-dl-password\"|class=\"dk-pw-header\"|>\s*Password Protected") \
            or super().isPasswordProtectedHTML(br)

    def checkErrors(self, br: Browser, html: str, link: DownloadLink, account) -> None:
        con = br.getHttpConnection()
        code = con.getResponseCode() if con is not None else 0
        if code == 429:
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE, "Error 429 Too Many Requests", 60_000)
        if code == 500:
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error 500", 60_000)
        super().checkErrors(br, html, link, account)

    def getCleanupHTMLRegexes(self) -> List[str]:
        return [*super().getCleanupHTMLRegexes(), r"(= 'You have to wait \{t\} till the next download';)"]
