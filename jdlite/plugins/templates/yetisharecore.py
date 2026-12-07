"""Port of org.jdownloader.plugins.components.YetiShareCore (website mode, anonymous download).

Source: JDownloader SVN, YetiShareCore.java (revision 54222). Method names are kept for side by
side comparison. Ported: link check (file info page ``<fuid>~i`` and the file
page itself), the pre-download loop (continue links/forms, wait time,
reCaptchaV2/Turnstile, "new YetiShare" direct_download with password),
URL- and HTML-based error handling.

Not ported yet: accounts/premium, the YetiShare API mode, the language-key
based error detection (``getErrorKeyFromErrorMessage``; the English/Polish/
Turkish/French message checks are ported), random user agent.
"""

from __future__ import annotations

import json
import time
import urllib.parse
from typing import Any, ClassVar, Dict, List, Optional, Sequence, Set

from ...runtime.browser import Browser
from ...runtime.captcha import CaptchaType
from ...runtime.encoding import Encoding
from ...runtime.errors import AccountRequiredException, LinkStatus, PluginException
from ...runtime.form import Form, MethodType
from ...runtime.jsobject import parse_js_object
from ...runtime.link import Account, AccountType, AvailableStatus, DownloadLink
from ...runtime.plugin import DownloadInterface, PluginForHost
from ...runtime.regex import Regex, quote

DEFAULT_PATTERN_PART = r"/(?!folder|shared|account|upgrade|faq|register)[A-Za-z0-9]+(?:/[^/<>]+)?"
PROPERTY_INTERNAL_FILE_ID = "INTERNALFILEID"


def build_annotation_url(domains: Sequence[str]) -> str:
    return r"https?://(?:www\.)?(?:" + "|".join(quote(d) for d in domains) + r")" + DEFAULT_PATTERN_PART


class YetiShareCore(PluginForHost):
    OVERRIDES: ClassVar[Dict[str, Any]] = {}
    #: the template itself; generated and hand-ported subclasses set their own class
    JD_CLASS: ClassVar[str] = "YetiShareCore"
    JD_REVISION: ClassVar[int] = 54222
    #: link ids for which the "~i" info page turned out to be unusable (JD: temp property)
    _no_info_page: ClassVar[Set[str]] = set()

    def __init__(self, env=None):
        super().__init__(env)
        self._is_new_version = False

    # ------------------------------------------------------------------
    # configuration
    # ------------------------------------------------------------------
    def cfg(self, name: str, default: Any) -> Any:
        value = self.OVERRIDES.get(name, default)
        if isinstance(value, dict) and "anonymous" in value:
            return value["anonymous"]
        return value

    def cfg_account(self, name: str, account: Optional[Account], default: Any) -> Any:
        value = self.OVERRIDES.get(name)
        if not isinstance(value, dict):
            return default if value is None else value
        if account is None or account.type == AccountType.UNKNOWN:
            return value.get("anonymous", default)
        if account.type == AccountType.FREE:
            return value.get("free", default)
        return value.get("premium", default)

    def isResumeable(self, link, account) -> bool:
        return bool(self.cfg_account("isResumeable", account, True))

    def getMaxChunks(self, account) -> int:
        return int(self.cfg_account("getMaxChunks", account, 0))

    def getMaxSimultanFreeDownloadNum(self) -> int:
        return int(self.cfg("getMaxSimultanFreeDownloadNum", -1))

    def supports_https(self) -> bool:
        return bool(self.cfg("supports_https", True))

    def requiresWWW(self) -> bool:
        return bool(self.cfg("requiresWWW", True))

    def supports_availablecheck_over_info_page(self, link: DownloadLink) -> bool:
        if link.getLinkID() in self._no_info_page:
            return False
        return bool(self.cfg("supports_availablecheck_over_info_page", True))

    def supports_availablecheck_filesize_html(self) -> bool:
        return bool(self.cfg("supports_availablecheck_filesize_html", True))

    def getDeadDomains(self) -> List[str]:
        return list(self.cfg("getDeadDomains", []) or [])

    def createNewBrowserInstance(self) -> Browser:
        br = super().createNewBrowserInstance()
        br.setFollowRedirects(True)
        return br

    # ------------------------------------------------------------------
    # URLs
    # ------------------------------------------------------------------
    def getProtocol(self, url: str) -> str:
        if url.lower().startswith("https://") or self.supports_https():
            return "https://"
        return "http://"

    def appendWWWIfRequired(self, host: str) -> str:
        if not self.requiresWWW() or host.lower().startswith("www."):
            return host
        if host.lower() != (Browser.host_of(host) or "").lower():
            return host
        return "www." + host

    def getContentURL(self, link: DownloadLink) -> str:
        original = link.getPluginPatternMatcher()
        parts = urllib.parse.urlsplit(original)
        host = parts.hostname or self.getHost()
        dead = self.getDeadDomains()
        without_www = host[4:] if host.lower().startswith("www.") else host
        if host in dead or without_www in dead:
            base = Browser.host_of(host) or host
            host = host[: len(host) - len(base)] + self.getHost()
        port = f":{parts.port}" if parts.port else ""
        return self.getProtocol(original) + self.appendWWWIfRequired(host) + port + parts.path

    def getFUIDFromURL(self, url: Optional[str]) -> Optional[str]:
        if not url:
            return None
        return Regex(urllib.parse.urlsplit(url).path, r"^/([A-Za-z0-9]+)").getMatch(0)

    def getFUID(self, link: DownloadLink) -> Optional[str]:
        return self.getFUIDFromURL(link.getPluginPatternMatcher())

    def getLinkID(self, link: DownloadLink) -> str:
        fuid = self.getFUID(link)
        return f"{self.getHost()}://{fuid}" if fuid else link.getLinkID()

    def getInfoPageURL(self, link: DownloadLink) -> str:
        url = self.getContentURL(link)
        return Regex(url, r"(https?://[^/]+)").getMatch(0) + "/" + (self.getFUID(link) or "") + "~i"

    def getFallbackFilename(self, link: DownloadLink) -> Optional[str]:
        name = Regex(urllib.parse.urlsplit(link.getPluginPatternMatcher()).path, r"[^/]+/(.+)$").getMatch(0)
        return Encoding.htmlDecode(name) if name else self.getFUID(link)

    # ------------------------------------------------------------------
    # link check
    # ------------------------------------------------------------------
    def requestFileInformation(self, link: DownloadLink) -> AvailableStatus:
        return self.requestFileInformationWebsite(link, None, False)

    def requestFileInformationWebsite(self, link: DownloadLink, account: Optional[Account],
                                      is_download: bool) -> AvailableStatus:
        if not link.name:
            link.setName(self.getFallbackFilename(link))
        self.br.setFollowRedirects(True)
        file_info: List[Optional[str]] = [None, None]
        try:
            if self.supports_availablecheck_over_info_page(link) and not is_download:
                self.br.getPage(self.getInfoPageURL(link))
                try:
                    self.checkErrors(self.br, link, account)
                except AccountRequiredException:
                    msg = self.getErrorMsgURL(self.br) or ""
                    if msg.lower().startswith("file is not publicly available") or "plik nie jest publicznie" in msg.lower():
                        # e.g. rapidshare.io: info page is blocked, the file page itself works
                        self._no_info_page.add(link.getLinkID())
                        return self.requestFileInformationWebsite(link, account, is_download)
                    raise
                con = self.br.getHttpConnection()
                if "~i" not in (self.br.getURL() or "") or (con is not None and con.getResponseCode() == 404):
                    raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
                self.parseAndSetYetiShareVersion(self.br)
                self.scanInfo(link, file_info)
                self._apply_file_info(link, file_info)
                if self.br.containsHTML(r">\s*Status\s*:?\s*</[^>]*>\s*<[^>]*>\s*(Deleted|Usunięto|Usunięty|Silindi|Çöp)\s*</"):
                    raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
            else:
                content_url = self.getContentURL(link)
                if is_download:
                    dl = self.openDownload(link, content_url, self.isResumeable(link, account), self.getMaxChunks(account))
                    con = dl.getConnection()
                else:
                    con = self.br.openGetConnection(content_url)
                if self.looksLikeDownloadableContent(con):
                    name = self.getFileNameFromDispositionHeader(con)
                    if name:
                        link.setFinalFileName(Encoding.htmlDecode(name).strip())
                    if con.getCompleteContentLength() > 0:
                        link.setVerifiedFileSize(con.getCompleteContentLength())
                    if not is_download:
                        con.disconnect()
                    return AvailableStatus.TRUE
                self.br.followConnection()
                self.dl = None
                self.checkErrors(self.br, link, account)
                if self.isOfflineWebsite(self.br, link):
                    raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
                self.parseAndSetYetiShareVersion(self.br)
                self.scanInfo(link, file_info)
                self._apply_file_info(link, file_info)
        except PluginException as e:
            if is_download or e.status == LinkStatus.ERROR_FILE_NOT_FOUND:
                raise
            # other error during link check (e.g. limit reached) -> file should be online
            self.logger.info("Link check error ignored: %r", e)
            return AvailableStatus.TRUE
        return AvailableStatus.TRUE

    @staticmethod
    def _apply_file_info(link: DownloadLink, file_info: List[Optional[str]]) -> None:
        if file_info[0]:
            link.setName(Encoding.htmlDecode(file_info[0]).strip())
        if file_info[1]:
            link.setDownloadSize(PluginForHost.parseSize(Encoding.htmlDecode(file_info[1].replace(",", ""))))

    def isNewYetiShareVersion(self) -> bool:
        return self._is_new_version

    def parseAndSetYetiShareVersion(self, br: Browser) -> bool:
        self._is_new_version = br.containsHTML(r"https?://[^/]+/(account|register|account/login|account/logout)\"")
        return self._is_new_version

    def scanInfo(self, link: DownloadLink, file_info: List[Optional[str]]) -> List[Optional[str]]:
        br = self.br
        fuid = self.getFUID(link) or ""
        on_info_page = (fuid + "~i") in (br.getURL() or "")
        if self.isNewYetiShareVersion() or self.supports_availablecheck_over_info_page(link) or on_info_page:
            name = br.getRegex(r"<div class\s*=\s*\"[^\"]*dl__name\"[^>]*>\s*(.*?)\s*</div>").getMatch(0)
            size = br.getRegex(r"<div class\s*=\s*\"[^\"]*dl__size\"[^>]*>\s*(.*?)\s*(</div>|·)").getMatch(0)
            if name:
                file_info[0] = Encoding.htmlOnlyDecode(name).strip()
            if size:
                file_info[1] = Encoding.htmlOnlyDecode(size).strip()
            if file_info[0] and file_info[1]:
                return file_info
            better_name = br.getRegex(r">\s*File Page Link\s*</span>\s*<pre>https?://[^/]+/[A-Za-z0-9]+/([^<]+)</pre>").getMatch(0) \
                or br.getRegex(r">\s*(?:Information about|Informação sobre|Informacja o|Nazwa pliku) \"([^\"]+)\"\s*<").getMatch(0)
            if better_name:
                file_info[0] = better_name
            better_size = br.getRegex(r"Filesize\s*:\s*</span>\s*<span>([^<>\"]+)<").getMatch(0)
            if better_size:
                file_info[1] = better_size
            if better_name and better_size:
                return file_info
        if self.supports_availablecheck_over_info_page(link) or on_info_page:
            candidates: List[str] = []

            def add(name: Optional[str]) -> None:
                if name:
                    name = Encoding.htmlOnlyDecode(name).strip()
                    if name and name not in candidates:
                        candidates.append(name)

            if file_info[0]:
                add(Encoding.htmlDecode(file_info[0]))
            table = br.getRegex(r"class=\"responsiveInfoTable\">([^<>\"/]*?)<").getColumn(0)
            lang = br.getRegex(r"\"file_information_left_description\"\s*:\s*\"([^\"]+)\"").getMatch(0)
            lang_pattern = quote(lang) if lang else r"(?:Information about|Informação sobre)"
            add(br.getRegex(r"data\-animation\-delay=\"\d+\"\s*>\s*" + lang_pattern + r"\s*([^<>\"]*?)\s*</div>").getMatch(0)
                or br.getRegex(r">\s*" + lang_pattern + r"\s*([^<>\"]+)<").getMatch(0))
            add(br.getRegex(r"<meta\s*name\s*=\s*\"description[^\"]*\"\s*content\s*=\s*\"\s*(?:Information about|informacje o)\s*([^<>\"]+)\s*\"").getMatch(0))
            add(br.getRegex(r"class\s*=\s*\"description\-1[^\"]*\"\s*>\s*(?:Information about|informacje o)\s*([^<>\"]+)\s*<").getMatch(0))
            add(br.getRegex(r"(?:Filename|Dateiname|اسم الملف|Nome|Dosya Adı|Nazwa Pliku)\s*:[\t\n\r ]*?</td>[\t\n\r ]*?<td(?: class=\"responsiveInfoTable\")?>\s*([^<>\"]*?)\s*<").getMatch(0))
            if not file_info[1]:
                file_info[1] = br.getRegex(r"(?:Filesize|Dateigröße|حجم الملف|Tamanho|Boyut|Rozmiar Pliku)\s*:\s*</td>\s*?<td(?:\s*class=\"responsiveInfoTable\")?>\s*([^<>\"]*?)\s*<").getMatch(0)
            if not candidates and table:
                add(table[0])
            if not file_info[1] and len(table) > 1:
                file_info[1] = table[1]
            best = None
            for cand in candidates:
                if best is None or ("..." in best and "..." not in cand) or len(best) < len(cand):
                    best = cand
            file_info[0] = best
        else:
            rx = br.getRegex(r"<strong>([^<>\"]*?) \((\d+(?:,\d+)?(?:\.\d+)? (?:TB|GB|MB|KB|B))\)<")
            if not file_info[0]:
                file_info[0] = rx.getMatch(0)
            if self.supports_availablecheck_filesize_html():
                if not file_info[1]:
                    file_info[1] = rx.getMatch(1)
                if not file_info[1]:
                    file_info[1] = br.getRegex(r"(?:>\s*|\(\s*|\"\s*|\[\s*|\s+)([0-9\.]+(?:\s+|\&nbsp;)?(bytes)(?!ps|/s|\w|\s*Storage|\s*Disk|\s*Space|\s*traffic))").getMatch(0) \
                        or br.getRegex(r"(?:>\s*|\(\s*|\"\s*|\[\s*|\s+)([0-9\.]+(?:\s+|\&nbsp;)?(TB|GB|MB|KB)(?!ps|/s|\w|\s*Storage|\s*Disk|\s*Space|\s*traffic))").getMatch(0)
        return file_info

    def isOfflineWebsite(self, br: Browser, link: DownloadLink) -> bool:
        downloadable = self.getContinueLink(br) is not None or link.getStringProperty(PROPERTY_INTERNAL_FILE_ID) is not None \
            or self.regexInternalFileID(br) is not None
        file_page = br.containsHTML(r"class=\"downloadPageTable(V2)?\"") or br.containsHTML(r"class=\"download\-timer\"")
        url = br.getURL() or ""
        error_page = "/error.html" in url or "/index.html" in url
        con = br.getHttpConnection()
        offline_404 = con is not None and con.getResponseCode() == 404
        if self.getPasswordProtectedForm(br) is not None:
            return False
        return (not file_page or error_page or offline_404) and not downloadable

    # ------------------------------------------------------------------
    # errors
    # ------------------------------------------------------------------
    @staticmethod
    def getErrorMsgURL(br: Browser) -> Optional[str]:
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(br.getURL() or "").query)
        values = query.get("e")
        return values[0] if values else None

    @staticmethod
    def parseWaittime(src: str) -> int:
        hours = Regex(src, r"(?i)(\d+)\s*?hours?").getMatch(0)
        minutes = Regex(src, r"(?i)(\d+)\s*?minutes?").getMatch(0)
        seconds = Regex(src, r"(?i)(\d+)\s*?(?:seconds?|segundos)").getMatch(0)
        return (3600 * int(hours or 0) + 60 * int(minutes or 0) + int(seconds or 0) + 1) * 1000

    def checkErrors(self, br: Browser, link: Optional[DownloadLink], account: Optional[Account]) -> None:
        msg = self.getErrorMsgURL(br)
        if msg:
            low = msg.lower()
            if "you have reached the maximum concurrent downloads" in low:
                raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE, "Max. simultan downloads limit reached, wait to start more downloads", 60_000)
            if "could not open file for reading" in low:
                raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error 'Could not open file for reading'", 60 * 60_000)
            if "file is not publicly available" in low:
                raise AccountRequiredException(msg)
            if "you have reached the maximum permitted downloads in" in low or "you have reached the maximum permitted download filesize" in low:
                raise PluginException(LinkStatus.ERROR_IP_BLOCKED, msg, 30 * 60_000)
            if "file not found" in low or "file has been removed" in low or "archivo se ha eliminado" in low:
                raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
            if Regex(msg, r"(You must wait |Você deve esperar)").patternFind():
                wait = self.parseWaittime(msg) + 1000
                if wait < 180_000:
                    raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE, "Wait until new downloads can be started", wait)
                raise PluginException(LinkStatus.ERROR_IP_BLOCKED, msg, wait)
            if Regex(msg, r"Ten plik jest za duży do pobrania dla darmowego użytkownika|Aby pobierać pliki tego rozmiaru, musisz zarejestrować konto").patternFind():
                raise AccountRequiredException(msg)
            if "osiągnięto maksymalną liczbę jednoczesnych pobrań" in low:
                raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE, msg, 3 * 60_000)
            if any(t in low for t in ("plik nie jest publicznie", "nie znaleziono pliku", "plik został usunięty z powodu braku aktywności",
                                      "dosya bulunamadı", "dosya kaldırıldı", "fichier introuvable")):
                raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND, msg)
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, msg, 5 * 60_000)
        url = br.getURL() or ""
        if Regex(url, r"(?i)https?://[^/]+/register(\.html)?\?f=.+").matches():
            raise AccountRequiredException()
        html = br.toString()
        if br.containsHTML(r"Error: Too many concurrent download requests"):
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE, "Wait before starting new downloads", 3 * 60_000)
        if br.containsHTML(r">\s*File is not publicly available"):
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        if html.strip().lower() == "unknown user":
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error 'Unknown user'", 30 * 60_000)
        if html.strip().lower() == "error: wrong ip":
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error 'Wrong IP'", 5 * 60_000)
        wait_between = Regex(html, r"(>\s*You must wait (\d+) minutes? ((\d+) (segundos|seconds))?[^<]*between downloads)").getMatch(0)
        if wait_between:
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, "Wait between downloads", self.parseWaittime(wait_between))
        if urllib.parse.urlsplit(url).path.lower() == "/down_for_maintenance":
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE, "Maintenance Mode", 30 * 60_000)

    def checkErrorsLastResort(self, br: Browser) -> None:
        if Regex(br.getURL() or "", r"(?i)^https?://[^/]+/?$").matches():
            raise AccountRequiredException()
        if br.getRegex(r"recaptcha/api/noscript\?k=([^<>\"]*?)\"").getMatch(0):
            raise PluginException(LinkStatus.ERROR_FATAL, "Website uses reCaptchaV1 which has been shut down by Google")
        html = br.toString()
        if not html.strip():
            raise PluginException(LinkStatus.ERROR_FATAL, "Got blank page")
        if len(html) <= 100 and "<" not in html:
            raise PluginException(LinkStatus.ERROR_FATAL, html.strip())
        raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT)

    @staticmethod
    def checkResponseCodeErrors(br: Browser) -> None:
        con = br.getHttpConnection()
        if con is None:
            return
        code = con.getResponseCode()
        waits = {403: 5, 404: 5, 416: 2, 503: 1}
        if code in waits:
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, f"Server error {code}", waits[code] * 60_000)
        if code == 429:
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE, "Server error 429 too many requests", 5 * 60_000)

    # ------------------------------------------------------------------
    # download
    # ------------------------------------------------------------------
    @staticmethod
    def getDownloadModeDirectlinkProperty(account: Optional[Account]) -> str:
        if account is not None and account.type == AccountType.FREE:
            return "freelink2"
        if account is not None and account.type == AccountType.PREMIUM:
            return "premlink"
        return "freelink"

    def handleFree(self, link: DownloadLink) -> None:
        self.handleDownloadWebsite(link, None)

    def checkDirectLink(self, link: DownloadLink, account: Optional[Account]) -> None:
        prop = self.getDownloadModeDirectlinkProperty(account)
        url = link.getStringProperty(prop)
        if not url:
            return
        br2 = self.br.cloneBrowser()
        try:
            dl = self.openDownload(link, url, self.isResumeable(link, account), self.getMaxChunks(account), browser=br2)
        except Exception as e:  # noqa: BLE001 - stored URL is only an optimisation
            self.logger.info("Stored directurl failed: %s", e)
            self.dl = None
            return
        con = dl.getConnection()
        if con.getResponseCode() == 429:
            con.disconnect()
            self.dl = None
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE, "Server error 429 too many requests", 5 * 60_000)
        if not self.looksLikeDownloadableContent(con):
            con.disconnect()
            link.removeProperty(prop)
            self.dl = None

    def _open(self, link: DownloadLink, account, target) -> DownloadInterface:
        if isinstance(target, Form):
            target = self.br.createFormRequest(target)
        return self.openDownload(link, target, self.isResumeable(link, account), self.getMaxChunks(account))

    def handleDownloadWebsite(self, link: DownloadLink, account: Optional[Account]) -> None:
        self.checkDirectLink(link, account)
        if self.dl is None:
            self.requestFileInformationWebsite(link, account, True)
            if self.dl is None:
                self.handlePasswordProtection(link, account, self.br)
            if self.dl is None:
                self.checkErrors(self.br, link, account)
                self._pre_download_loop(link, account)
        if self.dl is None:
            self.checkErrors(self.br, link, account)
            if self.isOfflineWebsite(self.br, link):
                raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
            self.checkErrorsLastResort(self.br)
        dl = self.dl
        assert dl is not None
        link.setProperty(self.getDownloadModeDirectlinkProperty(account), dl.getConnection().getURL())
        if not self.looksLikeDownloadableContent(dl.getConnection()):
            self.br.followConnection()
            self.checkErrors(self.br, link, account)
            self.checkResponseCodeErrors(self.br)
            self.checkErrorsLastResort(self.br)
        dl.startDownload()

    def _pre_download_loop(self, link: DownloadLink, account: Optional[Account]) -> None:
        max_pages, max_captchas = 8, 3
        page_counter = captcha_counter = 0
        while True:
            self._check_abort()
            requested_captcha = False
            time_before = time.monotonic()
            stored_id = link.getStringProperty(PROPERTY_INTERNAL_FILE_ID)
            html_id = self.regexInternalFileID(self.br)
            if html_id is not None:
                if stored_id is None:
                    link.setProperty(PROPERTY_INTERNAL_FILE_ID, html_id)
                elif stored_id != html_id:
                    raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "fileID changed")
                file_id = link.getStringProperty(PROPERTY_INTERNAL_FILE_ID)
                self._new_yetishare_password(link, file_id)
                continue_link = self.getContinueLink(self.br)
                if not continue_link:
                    if self.br.containsHTML(r"triggerFileDownload\(" + file_id):
                        self.hookBeforeV2DirectDownload(link, account, self.br)
                        self.dl = self._open(link, account, "/account/direct_download/" + file_id)
                        return
                    self.logger.warning("direct_download impossible for unknown reasons")
            else:
                continue_link = self.getContinueLink(self.br)
            form = self.getContinueForm(self.br, page_counter, continue_link)
            if form is None and not continue_link:
                self.checkErrors(self.br, link, account)
                self.checkErrorsLastResort(self.br)
            if continue_link and self.isDownloadlink(continue_link):
                self.waitTime(self.br, link, time_before)
                self.dl = self._open(link, account, continue_link)
                return
            if form is None:
                self.waitTime(self.br, link, time_before)
                self.dl = self._open(link, account, continue_link)
            elif self.containsTurnstile(self.br):
                token = self.solveWebCaptcha(CaptchaType.TURNSTILE, self._site_key(), self.br.getURL())
                form.put("cf-turnstile-response", Encoding.urlEncode(token))
                form.put("cf-recaptcha-response", Encoding.urlEncode(token))
                self.waitTime(self.br, link, time_before)
                self.dl = self._open(link, account, form)
            elif self.containsRecaptchaV2Class(form) or self.br.containsHTML(r"data\-sitekey\s*=\s*|g\-recaptcha\'"):
                requested_captcha = True
                token = self.solveWebCaptcha(CaptchaType.RECAPTCHA_V2, self._site_key(), self.br.getURL())
                self.waitTime(self.br, link, time_before)
                if self.br.containsHTML("capcode"):
                    form.put("capcode", "false")
                form.put("g-recaptcha-response", Encoding.urlEncode(token))
                form.setMethod(MethodType.POST)
                self.hookBeforeCaptchaFormSubmit(self.br, form)
                self.dl = self._open(link, account, form)
            elif form.getMethod() == MethodType.POST:
                self.waitTime(self.br, link, time_before)
                self.hookBeforeCaptchaFormSubmit(self.br, form)
                self.dl = self._open(link, account, form)
            else:
                self.logger.warning("Unknown state")
                return
            if self.looksLikeDownloadableContent(self.dl.getConnection()):
                return
            self.br.followConnection()
            self.dl = None
            self.checkErrors(self.br, link, account)
            self.checkResponseCodeErrors(self.br)
            if page_counter >= max_pages:
                return
            if captcha_counter >= max_captchas:
                raise PluginException(LinkStatus.ERROR_CAPTCHA)
            if requested_captcha:
                captcha_counter += 1
            else:
                page_counter += 1

    def _site_key(self) -> str:
        return self.br.getRegex(r"data-sitekey\s*=\s*[\"']([^\"']+)").getMatch(0) or ""

    def _new_yetishare_password(self, link: DownloadLink, file_id: str) -> None:
        for _ in range(3):
            self.requestFileDetailsNewYetiShare(self.br, file_id)
            pw_form = self.br.getFormbyProperty("id", "folderPasswordForm")
            if pw_form is None:
                link.setPasswordProtected(False)
                return
            link.setPasswordProtected(True)
            pw_form.setMethod(MethodType.POST)
            code = link.getDownloadPassword() or self.getUserInput("Password?", link)
            if not code:
                raise PluginException(LinkStatus.ERROR_FATAL, "Download password not provided")
            pw_form.put("folderPassword", Encoding.urlEncode(code))
            self.br.submitForm(pw_form)
            try:
                success = json.loads(self.br.toString()).get("success") is True
            except ValueError:
                success = False
            if success:
                link.setDownloadPassword(code)
                self.requestFileDetailsNewYetiShare(self.br, file_id)
                return
            link.setDownloadPassword(None)
        raise PluginException(LinkStatus.ERROR_RETRY, "Wrong password entered")

    def requestFileDetailsNewYetiShare(self, br: Browser, file_id: str) -> None:
        br.postPage("/account/ajax/file_details", "u=" + file_id + "&p=true")
        try:
            html = json.loads(br.toString())["html"]
        except (ValueError, KeyError, TypeError):
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Unexpected file_details response") from None
        br.getRequest().setHtmlCode(str(html))

    def handlePasswordProtection(self, link: DownloadLink, account, br: Browser) -> None:
        form = self.getPasswordProtectedForm(br)
        if form is None:
            link.setPasswordProtected(False)
            return
        link.setPasswordProtected(True)
        code = link.getDownloadPassword() or self.getUserInput("Password?", link)
        if not code:
            raise PluginException(LinkStatus.ERROR_FATAL, "Download password not provided")
        form.put("filePassword", Encoding.urlEncode(code))
        self.dl = self._open(link, account, form)
        if self.looksLikeDownloadableContent(self.dl.getConnection()):
            link.setDownloadPassword(code)
            return
        br.followConnection()
        self.dl = None
        if self.getPasswordProtectedForm(br) is not None:
            link.setDownloadPassword(None)
            raise PluginException(LinkStatus.ERROR_RETRY, "Wrong password entered")
        link.setDownloadPassword(code)

    @staticmethod
    def getPasswordProtectedForm(br: Browser) -> Optional[Form]:
        return br.getFormbyKey("filePassword")

    def hookBeforeCaptchaFormSubmit(self, br: Browser, form: Form) -> None:
        pass

    def hookBeforeV2DirectDownload(self, link: DownloadLink, account, br: Browser) -> None:
        pass

    @staticmethod
    def regexInternalFileID(br: Browser) -> Optional[str]:
        return br.getRegex(r"showFileInformation\((\d+)").getMatch(0)

    @staticmethod
    def containsRecaptchaV2Class(src: object) -> bool:
        return Regex(src, r"class\s*=\s*\"g-recaptcha\b").patternFind()

    @staticmethod
    def containsTurnstile(src: object) -> bool:
        return Regex(src, r"class\s*=\s*\"cf-turnstile\b|challenges\.cloudflare\.com/turnstile").patternFind()

    def getContinueForm(self, br: Browser, loop_counter: int, continue_link: Optional[str]) -> Optional[Form]:
        form = br.getFormbyActionRegex(r".+pt=.+") or br.getFormByInputFieldKeyValue("submitted", "1") or br.getFormbyKey("submitted")
        if form is None:
            return None
        if continue_link and form.containsHTML(quote(continue_link)):
            return form
        ret = Form()
        ret.setMethod(form.getMethod())
        if continue_link:
            ret.setAction(continue_link)
        for field in form.getInputFields():
            if field.getKey() and ret.getInputField(field.getKey()) is None:
                ret.addInputField(field)
        ret.put("submit", "Submit")
        if not ret.hasInputFieldByName("submitted"):
            ret.put("submitted", "1")
        if not ret.hasInputFieldByName("d"):
            ret.put("d", "1")
        return ret

    def getDataMap(self, br: Browser) -> Optional[Dict[str, Any]]:
        sources = [br.getRegex(r"dlTimer\((\{.*?\})\)").getMatch(0)]
        sources += br.getRegex(r"x-data\s*=\s*\"\s*(\{.*?\})\s*\"\s*(?:>|[^<])").getColumn(0)
        result: Dict[str, Any] = {}
        for src in sources:
            data = parse_js_object(Encoding.htmlOnlyDecode(src)) if src else None
            if isinstance(data, dict):
                result.update(data)
        return result or None

    def getContinueLink(self, br: Browser) -> Optional[str]:
        data = self.getDataMap(br)
        if data and isinstance(data.get("link"), str):
            return data["link"]
        link = br.getRegex(r"\$\(\'\.download\-timer\'\)\.html\(\"<a href=\'(https?://[^<>\"]*?)\'").getMatch(0) \
            or br.getRegex(r"class=\'btn btn\-free\'[^>]*href=\'([^<>\"\']*?)\'>").getMatch(0) \
            or br.getRegex(r"<div class=\"captchaPageTable\">\s*<form method=\"POST\" action=\"(https?://[^<>\"]*?)\"").getMatch(0) \
            or br.getRegex(r"(https?://[^/]+/[^<>\"\':]*pt=[^<>\"\']*)(?:\"|\')").getMatch(0) \
            or self.getDllink(br)
        return Encoding.htmlOnlyDecode(link) if link else None

    def getDllink(self, br: Browser) -> Optional[str]:
        token = r"((?:https?:)?//[A-Za-z0-9\.\-]+\.[^/]+/[^<>\"]*?(?:\?|\&)download_token=[A-Za-z0-9]+[^<>\"\']*?)"
        ret = br.getRegex(r"openUrl\(\s*(?:\"|\')" + token + r"(?:\"|\')").getMatch(0) \
            or br.getRegex(r"source\s*:\s*(?:\"|\')" + token + r"(?:\"|\')").getMatch(0) \
            or br.getRegex(r"(?:\"|\')" + token + r"(?:\"|\')").getMatch(0) \
            or br.getRegex(r"\"(https?://[^\"]+(?<!/themes)/files/[^\"]+)\"").getMatch(0)
        return ret if self.isDownloadlink(ret) else None

    @staticmethod
    def isDownloadlink(url: Optional[str]) -> bool:
        return bool(url) and ("download_token=" in url or "/files/" in url)

    def regexWaittime(self, br: Browser) -> Optional[str]:
        data = self.getDataMap(br)
        if data:
            seconds = data.get("seconds", data.get("cooldown"))
            if isinstance(seconds, (int, float)):
                return str(int(seconds))
        return br.getRegex(r"\$\(\'\.download\-timer\-seconds\'\)\.html\((\d+)\);").getMatch(0) \
            or br.getRegex(r"var\s*?seconds\s*=\s*(\d+);").getMatch(0)

    def waitTime(self, br: Browser, link: DownloadLink, time_before: float) -> None:
        wait_str = self.regexWaittime(br)
        if not wait_str or not wait_str.isdigit():
            return
        wait = int(wait_str) - (int(time.monotonic() - time_before) - 1)
        if wait > 0:
            self.sleep(wait * 1000, link, "Wait time")


def make_yetishare_plugin(entry: Dict[str, Any], domains: Sequence[str]) -> type:
    main = domains[0]
    name = "YS_" + "".join(ch if ch.isalnum() else "_" for ch in main)
    return type(name, (YetiShareCore,), {
        "HOST": main,
        "NAMES": tuple(domains),
        "PATTERNS": (entry.get("pattern") or build_annotation_url(domains),),
        "OVERRIDES": dict(entry.get("overrides") or {}),
        "JD_CLASS": entry.get("jd_class", ""),
        "JD_REVISION": entry.get("jd_revision") or 0,
        "__module__": __name__,
    })
