"""Port of jd.plugins.hoster.MediafireCom (anonymous download).

Source: JDownloader SVN, MediafireCom.java (revision 53182). Ported: link check
via API ``file/get_info.php`` (name, size, hash, private/password/deleted),
the website download (hotlinked files, IP limit avoidance, reCaptcha v2 and
checkbox captcha forms, password form, "malicious file" advisory, the various
ways the download button is hidden, stored direct URL), error codes (errno).

Not ported yet: accounts/premium (API ``file/get_links.php``), the settings to
reconnect on captcha and to allow flagged files (JD defaults: off), the random
User-Agent per download, mass link check.
"""

from __future__ import annotations

import base64
import json
import urllib.parse
from typing import ClassVar, Optional

from ...runtime.browser import Browser
from ...runtime.captcha import CaptchaType
from ...runtime.encoding import Encoding
from ...runtime.errors import AccountRequiredException, LinkStatus, PluginException
from ...runtime.form import Form
from ...runtime.link import AvailableStatus, DownloadLink
from ...runtime.plugin import PluginForHost
from ...runtime.regex import Regex

DOMAINS = ("mediafire.com", "mfi.re")
PROTOCOL_AND_SUBDOMAINS = r"https?://(?:(?:www|app)\.)?"
HOST_PATTERN = r"(?:mediafire\.com|mfi\.re)"
TYPE_DIRECT = r"https?://download\d+.mediafire(?:cdn)?\.com/[^/]+/([a-z0-9]+)/([^/\"']+)"
PROPERTY_FILE_ID = "fileid"
PROPERTY_PRIVATE_FILE = "privatefile"
PROPERTY_DIRECTURL = "directurl"
PW_PROTECTED = r"aria-labelledby\s*=\s*\"passwordmsg\"|class\s*=\s*\"passwordPrompt\""

#: errno query parameter of the error page -> (status, message)
ERRNO = {
    320: (LinkStatus.ERROR_FILE_NOT_FOUND, "File is removed by the originating user or MediaFire"),
    323: (LinkStatus.ERROR_FILE_NOT_FOUND, "Dangerous File Blocked"),
    326: (LinkStatus.ERROR_FILE_NOT_FOUND, "Dangerous File Identified by Google Safe Browsing"),
    378: (LinkStatus.ERROR_FILE_NOT_FOUND, "File Removed for Violation (of TOS)"),
    380: (LinkStatus.ERROR_FILE_NOT_FOUND, "Claimed by a copyright holder through a valid DMCA request"),
    382: (LinkStatus.ERROR_FILE_NOT_FOUND, "File Belongs to Suspended Account"),
    386: (LinkStatus.ERROR_FILE_NOT_FOUND, "File Blocked for Violation"),
    388: (LinkStatus.ERROR_FILE_NOT_FOUND, "Identified as copyrighted work"),
    394: (LinkStatus.ERROR_FATAL, "Download not possible, restriction based on uploaders account"),
    999: (LinkStatus.ERROR_FATAL, "File has been set to private, only owner can download."),
}
#: API error codes that mean "offline"
API_OFFLINE = {104, 110, 111, 114}


def set_hash(link: DownloadLink, value: Optional[str]) -> None:
    """JD HashInfo.parse: the hash type follows from its length."""
    if not value:
        return
    if len(value) == 64:
        link.setSha256Hash(value)
    elif len(value) == 32:
        link.setMD5Hash(value)


class MediafireCom(PluginForHost):
    HOST = DOMAINS[0]
    NAMES = DOMAINS
    PATTERNS = (PROTOCOL_AND_SUBDOMAINS + HOST_PATTERN + r"/file/([a-z0-9]+)(/([^/]+))?",)
    JD_CLASS = "MediafireCom"
    JD_REVISION = 53182
    API_BASE: ClassVar[str] = "https://www.mediafire.com/api/1.5/"

    def createNewBrowserInstance(self) -> Browser:
        br = super().createNewBrowserInstance()
        br.setFollowRedirects(True)
        br.setCustomCharset("utf-8")
        return br

    def getAGBLink(self) -> str:
        return "https://www.mediafire.com/terms_of_service.php"

    def isResumeable(self, link, account) -> bool:
        return True

    def getMaxChunks(self, account) -> int:
        return -15

    @staticmethod
    def getFUID(link: DownloadLink) -> Optional[str]:
        from ..decrypter.mediafire import getFileIDFromURL

        return link.getStringProperty(PROPERTY_FILE_ID) or getFileIDFromURL(link.getPluginPatternMatcher())

    def getLinkID(self, link: DownloadLink) -> str:
        fid = self.getFUID(link)
        return f"{self.HOST}://{fid}" if fid else link.getLinkID()

    def getContentURL(self, link: DownloadLink) -> str:
        return link.getPluginPatternMatcher().replace("http://", "https://", 1)

    # ---- API -------------------------------------------------------------
    def apiCommand(self, link: Optional[DownloadLink], command: str, query: dict, br: Optional[Browser] = None) -> dict:
        br = br or self.br
        query = dict(query, response_format="json")
        req = br.createGetRequest(self.API_BASE + command + "?" + urllib.parse.urlencode(query, safe=","))
        req.getHeaders().put("Accept", "*/*")
        req.getHeaders().put("X-Requested-With", "XMLHttpRequest")
        br.getPage(req)
        return self.handleApiError(br, link)

    @staticmethod
    def handleApiError(br: Browser, link: Optional[DownloadLink]) -> dict:
        try:
            resp = json.loads(br.toString())["response"]
        except (ValueError, KeyError):
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Invalid API response", 60_000) from None
        if str(resp.get("result", "")).lower() == "error":
            message = str(resp.get("message"))
            code = int(resp.get("error") or 0)
            if code in API_OFFLINE:
                raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND, message)
            if code == 173:
                raise AccountRequiredException(message)
            raise PluginException(LinkStatus.ERROR_FATAL, message)
        return resp

    # ---- link check ------------------------------------------------------
    def requestFileInformation(self, link: DownloadLink) -> AvailableStatus:
        if not link.getName():
            name = Regex(link.getPluginPatternMatcher(), self.PATTERNS[0]).getMatch(2)
            if name:
                link.setName(Encoding.htmlDecode(urllib.parse.unquote_plus(name)).strip())
        br = self.br.cloneBrowser()
        try:
            resp = self.apiCommand(link, "file/get_info.php", {"quick_key": self.getFUID(link)}, br)
        except PluginException as e:
            if e.status == LinkStatus.ERROR_FILE_NOT_FOUND:
                link.setAvailable(False)
            raise
        infos = resp.get("file_infos") or resp.get("file_info")
        if isinstance(infos, dict):
            infos = [infos]
        info = next((i for i in infos or [] if i.get("quickkey") == self.getFUID(link)), None)
        if info is None:
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        self.parseFileInfo(link, info)
        if not link.isAvailable():
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        return AvailableStatus.TRUE

    @staticmethod
    def parseFileInfo(link: DownloadLink, info: dict) -> None:
        if info.get("filename"):
            link.setFinalFileName(info["filename"])
        try:
            size = int(info.get("size", -1))
        except (TypeError, ValueError):
            size = -1
        if size >= 0:
            link.setVerifiedFileSize(size)
        set_hash(link, info.get("hash"))
        if str(info.get("privacy", "")).lower() == "public":
            link.removeProperty(PROPERTY_PRIVATE_FILE)
        else:
            link.setProperty(PROPERTY_PRIVATE_FILE, True)
        link.setPasswordProtected(str(info.get("password_protected", "")).lower() in ("yes", "true", "1"))
        deleted = Regex(str(info.get("delete_date") or ""), r"^\d{4}-\d{2}-\d{2}").matches()
        link.setAvailable(not deleted)

    # ---- download --------------------------------------------------------
    def handleFree(self, link: DownloadLink) -> None:
        stored = link.getStringProperty(PROPERTY_DIRECTURL)
        br = self.br
        dllink = None
        if stored:
            self.logger.info("Trying to re-use stored directurl: %s", stored)
            dllink = stored
        else:
            self.requestFileInformation(link)
            if link.hasProperty(PROPERTY_PRIVATE_FILE):
                raise AccountRequiredException("Private file: Only downloadable for users with permission and owner")
            contenturl = self.getContentURL(link)
            dl = self.openDownload(link, contenturl, True, self.getMaxChunks(None))
            if self.looksLikeDownloadableContent(dl.getConnection()):
                self.logger.info("Found hotlinked item")
                dl.startDownload()
                return
            br.followConnection()
            if self.getIPLimitReachedSecondsStr(br) is not None:
                self.logger.info("Detected IP limit -> Trying to avoid it")
                for attempt in range(11):
                    br.clearCookies(None)
                    self.sleep(2000, link)
                    br.getPage(contenturl)
                    if self.getIPLimitReachedSecondsStr(br) is None:
                        self.logger.info("Successfully avoided limit")
                        break
                    if self.isAbort():
                        break
            self.handleCaptcha(link, br)
            self.handlePW(link, br)
            if br.containsHTML(r"class=\"MalwareAdvisory\""):
                raise PluginException(LinkStatus.ERROR_FATAL, "This file was flagged as to contain malicious software")
            dllink = br.getRegex(r"kNO\s*=\s*\"(https?://.*?)\"").getMatch(0) \
                or br.getRedirectLocation() \
                or br.getRegex(r"href\s*=\s*\"(https?://[^\"]+)\"\s*id\s*=\s*\"downloadButton\"").getMatch(0) \
                or br.getRegex("(" + TYPE_DIRECT + ")").getMatch(0)
            if not dllink:
                scrambled = br.getRegex(r"data-scrambled-url\s*=\s*\"(.*?)\"").getMatch(0)
                if scrambled:
                    dllink = base64.b64decode(scrambled + "=" * (-len(scrambled) % 4)).decode("utf-8", "replace")
        if not dllink:
            self.handleNonAPIErrors(br)
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT)
        link.setProperty(PROPERTY_DIRECTURL, dllink)
        try:
            dl = self.openDownload(link, dllink, True, self.getMaxChunks(None))
            if not self.looksLikeDownloadableContent(dl.getConnection()):
                br.followConnection()
                code = dl.getConnection().getResponseCode()
                if code in (403, 404):
                    raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, f"Server error {code}", 30 * 60 * 1000)
                self.handleNonAPIErrors(br)
                raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT)
        except Exception:
            if stored:
                link.removeProperty(PROPERTY_DIRECTURL)
                raise PluginException(LinkStatus.ERROR_RETRY, "Stored directurl expired?") from None
            raise
        dl.startDownload()

    @staticmethod
    def getCaptchaForm(br: Browser) -> Optional[Form]:
        return br.getFormbyProperty("name", "form_captcha")

    def handleCaptcha(self, link: DownloadLink, br: Browser) -> None:
        form = self.getCaptchaForm(br)
        if form is None:
            return
        self.logger.info("Captcha needed")
        for _ in range(5):
            self.handleNonAPIErrors(br)
            if form.containsHTML("g-recaptcha-response"):
                key = br.getRegex(r"data-sitekey\s*=\s*\"([^\"]+)\"").getMatch(0)
                token = self.solveWebCaptcha(CaptchaType.RECAPTCHA_V2, key, br.getURL())
                if not token:
                    raise PluginException(LinkStatus.ERROR_CAPTCHA)
                form.put("g-recaptcha-response", Encoding.urlEncode(token))
            elif form.containsHTML(r"for=\"customCaptchaCheckbox\""):
                form.put("mf_captcha_response", "1")
            else:
                raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Unsupported captcha type")
            br.submitForm(form)
            form = self.getCaptchaForm(br)
            if form is None:
                return
            self.logger.info("Wrong captcha")
        raise PluginException(LinkStatus.ERROR_CAPTCHA)

    def handlePW(self, link: DownloadLink, br: Browser) -> None:
        if not br.containsHTML(PW_PROTECTED):
            link.setPasswordProtected(False)
            return
        link.setPasswordProtected(True)
        for _ in range(3):
            password = link.getDownloadPassword() or self.getUserInput(
                f"Download password for {self.getHost()}/{link.getName()}", link)
            if not password:
                raise PluginException(LinkStatus.ERROR_FATAL, "Password wrong")
            form = self.getPasswordForm(br)
            if form is None:
                raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Password form not found")
            form.put("downloadp", Encoding.urlEncode(password))
            follow = br.isFollowingRedirects()
            br.setFollowRedirects(False)
            try:
                br.submitForm(form)
            finally:
                br.setFollowRedirects(follow)
            if self.getPasswordForm(br) is None:
                link.setDownloadPassword(password)
                return
            link.setDownloadPassword(None)
        raise PluginException(LinkStatus.ERROR_RETRY, "Password wrong")

    @staticmethod
    def getPasswordForm(br: Browser) -> Optional[Form]:
        form = br.getFormByRegex(PW_PROTECTED)
        if form is not None:
            return form
        form = br.getFormbyProperty("name", "download")
        if form is not None and form.getInputField("downloadp") is None:
            return None
        return form

    def handleNonAPIErrors(self, br: Browser) -> None:
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(br.getURL() or "").query)
        errno = (query.get("errno") or [None])[0]
        if errno and errno.isdigit():
            status, message = ERRNO.get(int(errno), (LinkStatus.ERROR_FATAL, f"Unknown errorcode: {errno}"))
            raise PluginException(status, message)
        if "download_repair.php" in (br.getURL() or "").lower():
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE,
                                  "We are generating a new download key for this file.", 5 * 60 * 1000)
        if br.containsHTML(r"class=\"error\-title\">\s*Temporarily Unavailable\s*</p>"):
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "This file is temporarily unavailable!",
                                  30 * 60 * 1000)
        if br.containsHTML(r"class=\"error-title\"[^>]*>\s*This download is currently unavailable\s*<"):
            secs = br.getRegex(r"we will retry your download again in (\d+) seconds\.?\s*<").getMatch(0)
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "This file is temporarily unavailable!",
                                  int(secs or 60) * 1000 + 2)
        wait = self.getIPLimitReachedSecondsStr(br)
        if wait is not None:
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, "Downloadlimit reached", int(wait) * 1000)

    @staticmethod
    def getIPLimitReachedSecondsStr(br: Browser) -> Optional[str]:
        return br.getRegex(r"var limitReachedTTL = (\d+);").getMatch(0)
