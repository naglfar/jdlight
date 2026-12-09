"""Port of org.jdownloader.plugins.components.XFileSharingProBasic.

Source: JDownloader SVN, XFileSharingProBasic.java (revision 54246). Method
names are kept so that the original can be compared side by side. Ported is
the website flow for anonymous (free) downloads:

    requestFileInformationWebsite (XFS "old" style)  -> link check
    doFree: download1 form -> download2 form (+password, captcha, wait)
            -> direct url -> handleDownload

Not ported yet: account login/premium, the XFS API mode, official video
download (``/d/<fuid>``), HLS streams, mass link check over API.

The ~316 JD subclasses are mostly configuration (domains + a few
overridden flags). ``tools/convert_templates.py`` turns them into JSON, and
``make_xfs_plugin`` builds one Python class per entry.
"""

from __future__ import annotations

import re
import time
import urllib.parse
from typing import Any, ClassVar, Dict, List, Optional, Sequence

from ...runtime.browser import Browser, Request
from ...runtime.captcha import CaptchaType
from ...runtime.encoding import Encoding
from ...runtime.errors import AccountRequiredException, LinkStatus, PluginException
from ...runtime.form import Form, MethodType
from ...runtime.link import Account, AccountType, AvailableStatus, DownloadLink
from ...runtime.plugin import PluginForHost
from ...runtime.regex import Regex, compile_java, quote

PATTERN_NORMAL = compile_java(r"/([a-z0-9]{12})(/([^/]+)(?:\.html))?")
PATTERN_FILE = compile_java(r"/file/([a-z0-9]{12})")
PATTERN_EMBED_VIDEO = compile_java(r"/embed-([a-z0-9]{12})(\.html)?")
PATTERN_EMBED_VIDEO_2 = compile_java(r"/e/([a-z0-9]{12})")
PATTERN_SHORT = compile_java(r"/d/([A-Za-z0-9]+)")
PATTERN_OFFICIAL_VIDEO_DOWNLOAD = compile_java(r"/d/([a-z0-9]{12})")
PATTERN_IMAGE = compile_java(r"/(?:th|i)/\d+/([a-z0-9]{12})")

DEFAULT_PATTERN_PART = r"/(d/[A-Za-z0-9]+|(d|e)/[a-z0-9]{12}|embed-[a-z0-9]{12}\.html|[a-z0-9]{12}(/(?:(?!\\r|\r|\\n|\n).)+(?:\.html)?)?)"
DLLINK_HOST_PATTERN = r"[A-Za-z0-9\-\.]*"
HTML_ENTITY_TRUNCATED = "&#133;"
_TAG_CLEANUP = compile_java(r"(</b>|<b>|\.html)")


def build_hosts_pattern_part(domains: Sequence[str]) -> str:
    """Port of Plugin.buildHostsPatternPart."""
    return "(?:" + "|".join(quote(d) for d in domains) + ")"


def build_annotation_url(domains: Sequence[str]) -> str:
    return r"https?://(?:www\.)?" + build_hosts_pattern_part(domains) + r"(?::\d+)?" + DEFAULT_PATTERN_PART


class URLType:
    NORMAL = "NORMAL"
    FILE = "FILE"
    EMBED_VIDEO = "EMBED_VIDEO"
    EMBED_VIDEO_2 = "EMBED_VIDEO_2"
    SHORT = "SHORT"
    OFFICIAL_VIDEO_DOWNLOAD = "OFFICIAL_VIDEO_DOWNLOAD"
    IMAGE = "IMAGE"


class XFileSharingProBasic(PluginForHost):
    #: values of overridden config methods, from tools/convert_templates.py
    OVERRIDES: ClassVar[Dict[str, Any]] = {}
    #: name of the JD class this was generated from
    #: the template itself; generated and hand-ported subclasses set their own class
    JD_CLASS: ClassVar[str] = "XFileSharingProBasic"
    JD_REVISION: ClassVar[int] = 54246

    _free_running: ClassVar[Dict[str, int]] = {}

    def __init__(self, env=None):
        super().__init__(env)
        self._has_checked_embed = False
        self._file_info: List[Optional[str]] = [None, None, None]

    # ------------------------------------------------------------------
    # configuration (overridable through OVERRIDES)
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

    def createNewBrowserInstance(self) -> Browser:
        br = super().createNewBrowserInstance()
        br.setFollowRedirects(True)
        return br

    def isResumeable(self, link, account) -> bool:
        default = account is not None and account.type in (AccountType.FREE, AccountType.PREMIUM, AccountType.LIFETIME)
        return bool(self.cfg_account("isResumeable", account, default))

    def getMaxChunks(self, account) -> int:
        premium = account is not None and account.type in (AccountType.PREMIUM, AccountType.LIFETIME)
        return int(self.cfg_account("getMaxChunks", account, 0 if premium else 1))

    def getMaxSimultanFreeDownloadNum(self) -> int:
        return int(self.cfg("getMaxSimultaneousFreeAnonymousDownloads", 1))

    def websiteSupportsHTTPS(self) -> bool:
        return bool(self.cfg("websiteSupportsHTTPS", True))

    def useHTTPS(self) -> bool:
        return self.websiteSupportsHTTPS()

    def requiresWWW(self) -> bool:
        return bool(self.cfg("requiresWWW", False))

    def supportsShortURLs(self) -> bool:
        return bool(self.cfg("supportsShortURLs", True))

    def isImagehoster(self) -> bool:
        return bool(self.cfg("isImagehoster", False))

    def isVideohosterEmbed(self) -> bool:
        return bool(self.cfg("isVideohosterEmbed", False))

    def isVideohoster_enforce_video_filename(self) -> bool:
        return bool(self.cfg("isVideohoster_enforce_video_filename", False))

    def supports_availablecheck_alt(self) -> bool:
        return bool(self.cfg("supports_availablecheck_alt", True))

    def supports_availablecheck_filename_abuse(self) -> bool:
        return bool(self.cfg("supports_availablecheck_filename_abuse", True))

    def supports_availablecheck_filesize_html(self) -> bool:
        return bool(self.cfg("supports_availablecheck_filesize_html", True))

    def supports_availablecheck_filesize_bytes_from_sharebox(self) -> bool:
        return bool(self.cfg("supports_availablecheck_filesize_bytes_from_sharebox", True))

    def preDownloadWaittimeSkippable(self) -> bool:
        return bool(self.cfg("preDownloadWaittimeSkippable", False))

    def getDeadDomains(self) -> List[str]:
        return list(self.cfg("getDeadDomains", []) or [])

    def supportsPreciseExpireDate(self) -> List[str]:
        return list(self.cfg("supportsPreciseExpireDate", ["/?op=payments", "/upgrade"]) or [])

    # ------------------------------------------------------------------
    # URL handling
    # ------------------------------------------------------------------
    def getURLType(self, url: Optional[str]) -> Optional[str]:
        if not url:
            return None
        path = urllib.parse.urlsplit(url).path
        short = PATTERN_SHORT.search(path) if self.supportsShortURLs() else None
        if short and len(short.group(1)) < 12:
            return URLType.SHORT
        if PATTERN_OFFICIAL_VIDEO_DOWNLOAD.search(path):
            return URLType.OFFICIAL_VIDEO_DOWNLOAD
        if PATTERN_FILE.search(path):
            return URLType.FILE
        if PATTERN_NORMAL.search(path):
            return URLType.NORMAL
        if PATTERN_EMBED_VIDEO.search(path):
            return URLType.EMBED_VIDEO
        if PATTERN_EMBED_VIDEO_2.search(path):
            return URLType.EMBED_VIDEO_2
        if self.isImagehoster() and PATTERN_IMAGE.search(path):
            return URLType.IMAGE
        return None

    def getFUID(self, url: Optional[str], type_: Optional[str]) -> Optional[str]:
        if not url or not type_:
            return None
        path = urllib.parse.urlsplit(url).path
        pattern = {
            URLType.IMAGE: PATTERN_IMAGE,
            URLType.EMBED_VIDEO: PATTERN_EMBED_VIDEO,
            URLType.EMBED_VIDEO_2: PATTERN_EMBED_VIDEO_2,
            URLType.FILE: PATTERN_FILE,
            URLType.SHORT: PATTERN_SHORT,
            URLType.OFFICIAL_VIDEO_DOWNLOAD: PATTERN_OFFICIAL_VIDEO_DOWNLOAD,
            URLType.NORMAL: PATTERN_NORMAL,
        }[type_]
        m = pattern.search(path)
        return m.group(1) if m else None

    def getFUIDFromURL(self, link: DownloadLink) -> Optional[str]:
        url = link.getPluginPatternMatcher()
        return self.getFUID(url, self.getURLType(url))

    def getLinkID(self, link: DownloadLink) -> str:
        fuid = self.getFUIDFromURL(link)
        return f"{self.getHost()}://{fuid}" if fuid else link.getLinkID()

    def appendWWWIfRequired(self, host: str) -> str:
        if not self.requiresWWW() or host.lower().startswith("www."):
            return host
        if host.lower() != (Browser.host_of(host) or "").lower():
            return host
        return "www." + host

    def getContentURL(self, link: DownloadLink) -> str:
        original = link.getPluginPatternMatcher()
        parts = urllib.parse.urlsplit(original)
        url_host = parts.hostname or self.getHost()
        protocol = "https" if self.useHTTPS() or parts.scheme == "https" else "http"
        host = url_host
        dead = self.getDeadDomains()
        without_www = url_host[4:] if url_host.lower().startswith("www.") else url_host
        if url_host in dead or without_www in dead:
            base = Browser.host_of(url_host) or url_host
            host = url_host[: len(url_host) - len(base)] + self.getHost()
        host = self.appendWWWIfRequired(host)
        if parts.port:
            host = f"{host}:{parts.port}"
        return urllib.parse.urlunsplit((protocol, host, parts.path, parts.query, ""))

    def buildNormalURLPath(self, link: Optional[DownloadLink], fuid: str) -> str:
        """JD: buildURLPath(link, fuid, URL_TYPE.NORMAL)."""
        return "/" + fuid

    def getMainPage(self, br: Optional[Browser] = None) -> str:
        br = br or self.br
        url = br.getURL()
        if url:
            parts = urllib.parse.urlsplit(url)
            host = parts.netloc
            protocol = "https" if self.useHTTPS() or parts.scheme == "https" else "http"
        else:
            host = self.getHost()
            protocol = "https" if self.useHTTPS() else "http"
        return f"{protocol}://{self.appendWWWIfRequired(host)}"

    def getFilenameFromURL(self, link: DownloadLink) -> Optional[str]:
        path = urllib.parse.urlsplit(link.getPluginPatternMatcher()).path
        m = compile_java(r"/[a-z0-9]{12}/(.*?)(?:\.html|\?|$)").search(path)
        return urllib.parse.unquote(m.group(1)).strip() if m and m.group(1) else None

    # ------------------------------------------------------------------
    # HTML cleanup (correctBR)
    # ------------------------------------------------------------------
    def getCleanupHTMLRegexes(self) -> List[str]:
        return [
            r"<\!(\-\-.*?\-\-)>",
            r"""(<div[^>]*style\s*=\s*"[^"]*display: ?none;"[^>]*>.*?</div>)""",
            r"(visibility:hidden>.*?<)",
        ]

    def correctBR(self, br: Browser) -> str:
        html = br.toString()
        for pattern in self.getCleanupHTMLRegexes():
            for match in Regex(html, pattern).getColumn(0):
                if match is None:
                    continue
                if "none" in pattern.lower() and (self.containsHCaptcha(match) or self.containsRecaptchaV2Class(match)
                                                  or self.containsPlainTextCaptcha(match)):
                    continue
                html = html.replace(match, "")
        if br.request is not None:
            br.request.setHtmlCode(html)
        return html

    def getCorrectBR(self, br: Browser) -> str:
        return br.toString()

    def getPage(self, br: Browser, url: str) -> str:
        br.getPage(url)
        return self.correctBR(br)

    def submitForm(self, br: Browser, form: Form) -> str:
        br.submitForm(form)
        return self.correctBR(br)

    # ------------------------------------------------------------------
    # captcha detection helpers
    # ------------------------------------------------------------------
    @staticmethod
    def containsHCaptcha(src: object) -> bool:
        return Regex(src, r"class\s*=\s*\"h-captcha\"|hcaptcha\.com/1/api\.js").patternFind()

    @staticmethod
    def containsRecaptchaV2Class(src: object) -> bool:
        return Regex(src, r"class\s*=\s*\"g-recaptcha\b").patternFind()

    @staticmethod
    def containsTurnstile(src: object) -> bool:
        return Regex(src, r"class\s*=\s*\"cf-turnstile\b|challenges\.cloudflare\.com/turnstile").patternFind()

    @staticmethod
    def containsPlainTextCaptcha(src: object) -> bool:
        text = src if isinstance(src, str) else getattr(src, "getHtmlCode", lambda: str(src))()
        return ";background:#ccc;text-align" in (text or "").lower()

    # ------------------------------------------------------------------
    # link check
    # ------------------------------------------------------------------
    def requestFileInformation(self, link: DownloadLink) -> AvailableStatus:
        return self.requestFileInformationWebsite(link, None)

    def requestFileInformationWebsite(self, link: DownloadLink, account: Optional[Account]) -> AvailableStatus:
        self._file_info = [None, None, None]
        content_url = self.getContentURL(link)
        self.br.setCookie(content_url, "lang", "english")
        req = self.br.createGetRequest(content_url)
        if self.probeDirectDownload(link, account, self.br, req, True):
            return AvailableStatus.TRUE
        if self.supportsShortURLs() and self.getURLType(link.getPluginPatternMatcher()) == URLType.SHORT:
            self.resolveShortURL(link)
        urltype = self.getURLType(self.br.getURL())
        fuid = self.getFUIDFromURL(link)
        if fuid is None:
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Unable to find file id")
        if urltype not in (URLType.NORMAL, URLType.SHORT, None):
            url = self.getMainPage(self.br) + self.buildNormalURLPath(link, fuid)
            if url != content_url:
                req2 = self.br.createGetRequest(url)
                if self.probeDirectDownload(link, account, self.br, req2, True):
                    return AvailableStatus.TRUE
        if self.isOffline(link, self.br):
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        file_info = self._file_info
        altbr = self.br.cloneBrowser()
        if self.isPremiumOnlyURL(self.br):
            if file_info[0] is None and self.supports_availablecheck_filename_abuse():
                file_info[0] = self.getFnameViaAbuseLink(altbr, link)
            if file_info[1] is None and self.supports_availablecheck_alt():
                self.getFilesizeViaAvailablecheckAlt(altbr, link)
        else:
            self.scanInfo(self.getCorrectBR(self.br), file_info)
            if not file_info[0] or self.isTruncatedFilename(file_info[0]):
                better = self.truncated_or_missing_filename_workaround(altbr, link)
                if better:
                    file_info[0] = better
            if not file_info[1] and self.supports_availablecheck_alt():
                self.getFilesizeViaAvailablecheckAlt(altbr, link)
        if file_info[0]:
            self.setFilename(file_info[0], link)
        elif not link.name:
            link.setName(self.getFallbackFilename(link))
        if file_info[1]:
            link.setDownloadSize(self.parseSize(file_info[1]))
        if file_info[2]:
            link.setMD5Hash(file_info[2].strip())
        return AvailableStatus.TRUE

    def probeDirectDownload(self, link: DownloadLink, account, br: Browser, request: Request, set_filesize: bool) -> bool:
        request.headers.put("Accept-Encoding", "identity")
        con = br.openRequestConnection(request)
        try:
            if self.looksLikeDownloadableContent(con):
                total = con.getCompleteContentLength()
                if set_filesize and total > 0:
                    link.setVerifiedFileSize(total)
                name = self.getFileNameFromConnection(con)
                if name:
                    link.setFinalFileName(name)
                self.storeDirecturl(link, account, con.getURL())
                return True
            br.followConnection()
            self.correctBR(br)
            return False
        finally:
            con.disconnect()

    def resolveShortURL(self, link: DownloadLink) -> None:
        """Simplified port: after following redirects, take the normal URL from the current page."""
        url = self.br.getURL() or ""
        if self.getURLType(url) == URLType.NORMAL:
            link.setPluginPatternMatcher(url)
            return
        fuid = Regex(self.br.toString(), r"name=\"id\"\s+value=\"([a-z0-9]{12})\"").getMatch(0)
        if fuid:
            link.setPluginPatternMatcher(self.getMainPage(self.br) + "/" + fuid)

    def isOffline(self, link: DownloadLink, br: Browser) -> bool:
        con = br.getHttpConnection()
        if con is not None and con.getResponseCode() == 404:
            return True
        prefix = r">\s*([*-]\s*)?"
        checks = [
            r"^\s*No such file\s*$",
            prefix + r"File Not Found\s*<",
            prefix + r"File Deleted\s*<",
            prefix + r"The file was (removed|deleted) by",
            r">[^<>:\"]*Reason for deletion:?",
            prefix + r"File has been removed due to copyright issues\s*<",
            prefix + r"The file expired",
            prefix + r"Sorry, we can't find the page you're looking for",
            prefix + r"File could not be found due to expiration or removal by the file owner",
            prefix + r"The file of the above link no longer exists",
            prefix + r"video you are looking for is not found",
            prefix + r"The file you were looking for doesn't exist",
            prefix + r"File is not? longer available as it",
            r"^File was deleted$",
        ]
        return any(br.containsHTML(p) for p in checks)

    def scanInfo(self, html: str, file_info: List[Optional[str]]) -> List[Optional[str]]:
        """Port of scanInfo (official-video-download probe left out)."""
        link = self.getDownloadLink()
        url_fuid = self.getFUIDFromURL(link) if link else None
        quoted_fuid = quote(url_fuid) if url_fuid else None
        filename = Regex(html, r'name="fname"[^>]*value="([^"]+)"').getMatch(0)
        if not filename:
            filename = Regex(html, r'class\s*=\s*"dfilename"[^>]*>\s*(?:<div>)?\s*([^<>"]*?)</').getMatch(0)
            if not filename:
                filename = Regex(html, r'<div[^>]*id\s*=\s*"dfilename"[^>]*>\s*(?:<div>)?\s*([^<>"]*?)</').getMatch(0)
        filesize_bytes: Optional[str] = None
        filesize_unit: Optional[str] = None
        # sharebox textareas
        textareas = Regex(html, r"(?i)<textarea[^>]*>(.*?)</textarea>").getColumn(0)
        sharebox_pattern = (quoted_fuid + r"(?:\.html)?(?:/[^\]]+)?\]([^\"]+) - \s*(\d+)\[/URL\]") if quoted_fuid else None
        if textareas:
            names: Dict[str, int] = {}

            def count(name: Optional[str]) -> None:
                if name:
                    names[name] = names.get(name, 0) + 1

            for textarea in textareas:
                if quoted_fuid:
                    rx = Regex(textarea, r"(?i)(?:^|=\s*\")https?://[^/]+/" + quoted_fuid + r"/([^/?]+?)(\.html)?(\s*$|\"\s+)")
                    if rx.patternFind():
                        count(rx.getMatch(0))
                count(Regex(textarea, r"(?i)\[URL=[^\]]+\]\[IMG\][^\[]+\[/IMG\](.*?)\[/URL\]").getMatch(0))
                if sharebox_pattern:
                    rx = Regex(textarea, sharebox_pattern)
                    name = rx.getMatch(0)
                    if name and "]" in name:
                        lead = name[: name.index("]")]
                        if name.endswith(lead):
                            name = name[name.index("]") + 1:]
                    count(name)
                    if filesize_bytes is None:
                        filesize_bytes = rx.getMatch(1)
                if filesize_unit is None:
                    filesize_unit = Regex(textarea, r"(?i)([\d\.]+ (?:B|KB|MB|GB))(\[/URL\]|</a>)").getMatch(0)
            if names:
                filename = max(names.items(), key=lambda kv: (kv[1], kv[0].count(" ")))[0]
        if (filename is None or filesize_bytes is None) and sharebox_pattern:
            rx = Regex(html, sharebox_pattern)
            filename = filename or rx.getMatch(0)
            filesize_bytes = filesize_bytes or rx.getMatch(1)
        if not self.supports_availablecheck_filesize_bytes_from_sharebox():
            filesize_bytes = None
        if not filename and url_fuid:
            filename = Regex(html, r"(?i)You have requested.*?https?://(?:www\.)?[^/]+/" + url_fuid + r"/([^<>\"]+)<").getMatch(0)
        if not filename:
            filename = Regex(html, r"<h2>\s*Download File\s*(?:<(?:span|b)[^>]*>)?\s*(.+?)\s*(</(?:span|b|h2)>)").getMatch(0)
        if not filename:
            filename = Regex(html, r"Filename:?\s*(<[^>]+>\s*)+?([^<>\"]+)").getMatch(1)
        if not filename or not (filesize_unit or filesize_bytes):
            table = Regex(html, r"<h\d+>\s*Download\s*File\s*</h\d+>\s*<table[^>]*>(.*?)</table>").getMatch(0)
            if table:
                filename = filename or Regex(table, r"<td>\s*<font[^>]*>\s*(.*?)\s*</font>").getMatch(0)
                if not (filesize_unit or filesize_bytes):
                    filesize_unit = Regex(table, r">\s*Size\s*:\s*([0-9\.]+\s*(TB|GB|MB|KB|B))").getMatch(0)
        if not filename and url_fuid:
            filename = Regex(html, r"(?i)<h4 [^>]*>\s*Download\s*([^<]*?)\s*</h\d+>").getMatch(0)
            if not filename and self.isImagehoster():
                filename = Regex(html, r'class="pic"[^>]*alt="([^<>"]*?)"').getMatch(0)
            if not filename:
                filename = Regex(html, r"(?i)\[URL=https?://[^/]+/" + url_fuid + r"[^/<>\]]*?\]\[IMG\][^<>\"\[\]]+\[/IMG\]([^<>\"]+)\[/URL\]").getMatch(0)
            if not filename:
                filename = Regex(html, r"<title>\s*Watch(?:ing)?\s*([^<>\"]+)\s*</title>").getMatch(0)
        if filesize_bytes is None:
            filesize_bytes = Regex(html, r"\((\d+\s*bytes)\)").getMatch(0)
        if not (filesize_unit or filesize_bytes):
            filesize_unit = Regex(html, r"id\s*=\s*\"fsize[^\"]*\"\s*>\s*([0-9\.]+\s*[MBTGK]+)\s*<").getMatch(0)
            if not filesize_unit:
                filesize_unit = Regex(html, r"class\s*=\s*\"statd\"\s*>\s*size\s*</span>\s*<span>\s*([0-9\.]+\s*[MBTGK]+)\s*<").getMatch(0)
            if not filesize_unit and self.supports_availablecheck_filesize_html():
                filesize_unit = self.scanGenericFileSize(html)
        file_info[0] = filename
        file_info[1] = filesize_bytes or filesize_unit
        return file_info

    @staticmethod
    def scanGenericFileSize(html: str) -> Optional[str]:
        ret = Regex(html, r"(?:>\s*|\(\s*|\"\s*|\[\s*|\s+)([0-9\.]+(?:\s+|\&nbsp;)?(bytes)(?!ps|/s|\w|\s*Storage|\s*Disk|\s*Space|\s*traffic))").getMatch(0)
        if not ret:
            ret = Regex(html, r"(?:>\s*|\(\s*|\"\s*|\[\s*|\s+)([0-9\.]+(?:\s+|\&nbsp;)?(TB|GB|MB|KB)(?!ps|/s|\w|\s*Storage|\s*Disk|\s*Space|\s*traffic))").getMatch(0)
        return ret

    def isTruncatedFilename(self, name: Optional[str]) -> bool:
        return bool(name) and name.endswith(HTML_ENTITY_TRUNCATED)

    def truncated_or_missing_filename_workaround(self, br: Browser, link: DownloadLink) -> Optional[str]:
        if self._has_checked_embed or not self.supports_availablecheck_filename_abuse():
            return None
        return self.getFnameViaAbuseLink(br, link)

    def getFnameViaAbuseLink(self, br: Browser, link: DownloadLink) -> Optional[str]:
        br.getPage(self.getMainPage(br) + "/?op=report_file&id=" + (self.getFUIDFromURL(link) or ""))
        if br.containsHTML(r">\s*No such file\s*<") or br.containsHTML(r"^No such file$"):
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        return self.regexFilenameAbuse(br)

    @staticmethod
    def regexFilenameAbuse(br: Browser) -> Optional[str]:
        src_text = Regex(br.toString(), r"(<b>Filename\s*:?\s*<[^\n]+</td>)").getMatch(0)
        if src_text:
            name = Regex(src_text, r">([^>]+)</td>$").getMatch(0)
            if name:
                return name
        for p in (r"Filename:\s*</b>([^<]+)</div>",
                  r"<label[^>]*>\s*Filename\s*</label>\s*<input[^>]*class=\"form-control form-control-plaintext\"[^>]*value=\"([^\"]+)\"",
                  r"<label[^>]*>Filename</label>([^<]+)</div>"):
            name = br.getRegex(p).getMatch(0)
            if name:
                return name
        return None

    def getFilesizeViaAvailablecheckAlt(self, br: Browser, link: DownloadLink) -> bool:
        """Simplified port of massLinkcheckerWebsite for a single link (``/?op=checkfiles``)."""
        try:
            br.postPage(self.getMainPage(br) + "/?op=checkfiles",
                        "op=checkfiles&process=Check+URLs&list=" + Encoding.urlEncode(self.getContentURL(link)))
        except Exception as e:  # noqa: BLE001 - optional fallback, never fatal
            self.logger.info("availablecheck_alt failed: %s", e)
            return False
        fuid = self.getFUIDFromURL(link)
        if not fuid:
            return False
        row = br.getRegex(r"<tr>((?:(?!</tr>).)*?" + quote(fuid) + r"(?:(?!</tr>).)*?)</tr>").getMatch(0)
        if not row:
            return False
        if Regex(row, r"color:\s*red|>\s*Not found").patternFind():
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        size = Regex(row, r"(\d+(?:\.\d+)?\s*(?:TB|GB|MB|KB|B))").getMatch(0)
        if size:
            link.setDownloadSize(self.parseSize(size))
        return True

    def setFilename(self, name: str, link: DownloadLink) -> None:
        name = name.strip()
        if self.isTruncatedFilename(name):
            from_url = self.getFilenameFromURL(link)
            if from_url and len(from_url) > len(name) - len(HTML_ENTITY_TRUNCATED):
                link.setName(from_url)
                return
        if Encoding.isHtmlEntityCoded(name):
            name = Encoding.htmlDecode(name)
        name = _TAG_CLEANUP.sub("", name).strip()
        if self.isVideohoster_enforce_video_filename():
            name = self.applyFilenameExtension(name, ".mp4")
        link.setName(name)

    def getFallbackFilename(self, link: DownloadLink) -> str:
        name = self.getFilenameFromURL(link) or self.getFUIDFromURL(link) or link.getName()
        if not self.getFileNameExtensionFromString(name):
            if self.isVideohoster_enforce_video_filename():
                name += ".mp4"
            elif self.isImagehoster():
                name += ".jpg"
        return name

    # ------------------------------------------------------------------
    # premium-only / errors
    # ------------------------------------------------------------------
    def isPremiumOnlyURL(self, br: Browser) -> bool:
        url = br.getURL() or ""
        if "/?op=login&redirect=" in url.lower():
            return True
        if Regex(url, r"(?i).*/login\?redirect=.*").matches():
            return True
        return any(page.lower() in url.lower() for page in self.supportsPreciseExpireDate())

    def getPremiumOnlyErrorMessage(self, br: Browser) -> Optional[str]:
        texts = [
            "The file you requested reached max downloads",
            "This file reached max downloads",
            "Available Only for Premium Members",
            "File is available only for Premium users",
            "Please Buy Premium To download",
            "This file is not available for free download",
            "Only Premium user can download this file",
            "This video is available for Premium Users only",
            "This file is available for Premium Users only",
        ]
        msg = None
        for text in texts:
            msg = br.getRegex(r">(\s*" + quote(text) + r"[^<]*)").getMatch(0)
            if msg:
                break
        if not msg:
            msg = br.getRegex(r">((\s*Sorry\s*,)?\s*This file (can|only can|can only) be downloaded by[^<]+)").getMatch(0)
        if not msg:
            msg = br.getRegex(r">\s*(You can download files up to \d+ [^<]*)").getMatch(0)
        return Encoding.htmlDecode(msg).strip() if msg else None

    def isPremiumOnly(self, br: Browser) -> bool:
        return self.isPremiumOnlyURL(br) or self.getPremiumOnlyErrorMessage(br) is not None

    def isServerUnderMaintenance(self, br: Browser) -> bool:
        con = br.getHttpConnection()
        return (con is not None and con.getResponseCode() == 500) or br.containsHTML(r">\s*This server is in maintenance mode") \
            or br.containsHTML(r">\s*Technical Maintenance\s*<")

    def isPasswordProtectedHTML(self, br: Browser) -> bool:
        return br.containsHTML(r"<br>\s*<b>\s*Passwor(d|t)\s*:?\s*</b>\s*(<input|</div)")

    def checkErrors(self, br: Browser, html: str, link: DownloadLink, account: Optional[Account]) -> None:
        if Regex(html, r"(?i)>\s*Wrong password").patternFind():
            if link.isPasswordProtected():
                link.setDownloadPassword(None)
                raise PluginException(LinkStatus.ERROR_RETRY, "Wrong password entered")
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Got error 'wrong password' but website never prompted for one")
        if Regex(html, r"(?i)>\s*Wrong captcha").patternFind():
            raise PluginException(LinkStatus.ERROR_CAPTCHA)
        if Regex(html, r"(?i)>\s*Skipped countdown\s*<").patternFind():
            raise PluginException(LinkStatus.ERROR_FATAL, "Fatal countdown error (countdown skipped)")
        limit_files = Regex(html, r"(?i)>\s*(You have reached the maximum limit \d+ files in \d+ hours)").getMatch(0)
        precise = Regex(html, r"(?i)((You have reached the download(\-| )limit|You have to wait)[^<>]+)").getMatch(0)
        if precise is None:
            precise = Regex(html, r"Download limit reached.\s*Please wait\s*(.*?)\s*before your next download").getMatch(0)
        if precise is not None:
            parts = {unit: Regex(precise, r"(?i)\s*(\d+)\s*" + unit + "s?").getMatch(0) for unit in ("day", "hour", "minute", "second")}
            if not any(parts.values()):
                wait = 60 * 60 * 1000
            else:
                d, h, m, s = (int(parts[u] or 0) for u in ("day", "hour", "minute", "second"))
                wait = (d * 86400 + h * 3600 + m * 60 + s + 1) * 1000
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, "Download limit reached or wait until next download can be started", wait)
        if limit_files is not None:
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, limit_files, 15 * 60 * 1000)
        if "you're using all download slots for ip" in html.lower():
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, "You're using all download slots for IP...", 5 * 60 * 1000)
        if "error happened when generating download link" in html.lower():
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error 'Error happened when generating Download Link'", 10 * 60 * 1000)
        premium_msg = self.getPremiumOnlyErrorMessage(br)
        if premium_msg is not None:
            raise AccountRequiredException(premium_msg)
        if self.isPremiumOnly(br):
            raise AccountRequiredException()
        if Regex(html, r"(?i)>\s*Expired download session").patternFind():
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error 'Expired download session'", 10 * 60 * 1000)
        if self.isServerUnderMaintenance(br):
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server is under maintenance", 30 * 60 * 1000)
        if self.isOffline(link, br):
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        if Regex(html, r"(?i)>\s*Video is processing now").patternFind():
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Not (yet) downloadable: Video is still being encoded or broken", 10 * 60 * 1000)
        if br.containsHTML(r">\s*Downloads disabled for this file"):
            raise PluginException(LinkStatus.ERROR_FATAL, "Uploader has disabled downloads for this file")
        if br.containsHTML(r">\s*Downloads are disabled for your country"):
            raise PluginException(LinkStatus.ERROR_FATAL, "Downloads are disabled for your country")
        if br.containsHTML(r">\s*File was locked by administrator"):
            raise PluginException(LinkStatus.ERROR_FATAL, "File was locked by administrator")
        if Regex(html, r">\s*Couldn't generate direct link").patternFind():
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Couldn't generate direct link")
        self.checkResponseCodeErrors(br)

    def checkResponseCodeErrors(self, br: Browser) -> None:
        con = br.getHttpConnection()
        if con is None:
            return
        code = con.getResponseCode()
        if code in (403, 404, 416, 500):
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, f"Server error {code}", 5 * 60 * 1000)
        if code == 503:
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE, "Server error 503 connection limit reached", 15 * 60 * 1000)

    def checkErrorsLastResort(self, br: Browser) -> None:
        err = br.getRegex(r"class=\"[^\"]*(?:err|alert-danger)[^\"]*\"[^>]*>([^<]+)<").getMatch(0)
        if err and err.strip():
            raise PluginException(LinkStatus.ERROR_FATAL, Encoding.htmlDecode(err).strip())
        err = br.getRegex(r"id=\"over_player_msg\"[^>]*?>([^<>\"]+)<").getMatch(0)
        if err:
            raise PluginException(LinkStatus.ERROR_FATAL, Encoding.htmlDecode(err).strip())
        html = br.toString()
        if not html.strip():
            raise PluginException(LinkStatus.ERROR_FATAL, "Got blank page")
        if len(html) <= 100 and "<" not in html:
            raise PluginException(LinkStatus.ERROR_FATAL, html.strip())
        raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT)

    # ------------------------------------------------------------------
    # download
    # ------------------------------------------------------------------
    def getDownloadModeDirectlinkProperty(self, account: Optional[Account]) -> str:
        if account is not None and account.type == AccountType.FREE:
            return "freelink2"
        if account is not None and account.type in (AccountType.PREMIUM, AccountType.LIFETIME):
            return "premlink"
        return "freelink"

    def storeDirecturl(self, link: DownloadLink, account, url: str) -> None:
        link.setProperty(self.getDownloadModeDirectlinkProperty(account), url)

    def handleFree(self, link: DownloadLink) -> None:
        self.doFree(link, None)

    def attemptStoredDownloadurlDownload(self, link: DownloadLink, account) -> bool:
        prop = self.getDownloadModeDirectlinkProperty(account)
        url = link.getStringProperty(prop)
        if not url:
            return False
        # like JD's checkDirectLinkAndSetFilesize: check with a cloned browser (keeps self.br's referer/state
        # clean) and a HEAD request (does not use up one-time free links)
        br2 = self.br.cloneBrowser()
        if self.cfg("supportsHEADRequestForDirecturlCheck", True):
            request = br2.createHeadRequest(url)
        else:
            request = br2.createGetRequest(url)
        request.headers.put("Accept-Encoding", "identity")
        try:
            con = br2.openRequestConnection(request, follow_redirects=True)
        except Exception as e:  # noqa: BLE001 - a stored URL is only an optimisation
            self.logger.info("Stored directurl check failed: %s", e)
            link.removeProperty(prop)
            return False
        con.disconnect()
        if con.getResponseCode() == 503:
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE, "Server error 503 connection limit reached", 15 * 60 * 1000)
        if not self.looksLikeDownloadableContent(con):
            self.logger.info("Stored directurl is not valid any more")
            link.removeProperty(prop)
            return False
        dl = self.openDownload(link, url, self.isResumeable(link, account), self.getMaxChunks(account), browser=br2)
        if not self.looksLikeDownloadableContent(dl.getConnection()):
            dl.getConnection().disconnect()
            link.removeProperty(prop)
            return False
        dl.startDownload()
        return True

    def doFree(self, link: DownloadLink, account: Optional[Account]) -> None:
        if self.attemptStoredDownloadurlDownload(link, account):
            return
        self.requestFileInformationWebsite(link, account)
        if link.getStringProperty(self.getDownloadModeDirectlinkProperty(account)):
            # link check already ended on the file itself
            if self.attemptStoredDownloadurlDownload(link, account):
                return
        dllink = self.getDllink(link, account, self.br, self.getCorrectBR(self.br))
        if not dllink and self.isImagehoster():
            dllink = self.handleImageForms(link, account)
        if not dllink:
            self.checkErrors(self.br, self.getCorrectBR(self.br), link, account)
            download1 = self.findFormDownload1Free(self.br)
            if download1 is not None:
                self.logger.info("Found download1 Form")
                self.waitTime(link, time.monotonic())
                self.submitForm(self.br, download1)
                self.checkErrors(self.br, self.getCorrectBR(self.br), link, account)
                dllink = self.getDllink(link, account, self.br, self.getCorrectBR(self.br))
        if not dllink:
            download2 = self.findFormDownload2Free(self.br)
            if download2 is None:
                self.logger.warning("Failed to find download2 Form")
            for _ in range(3):
                if download2 is None:
                    break
                time_before = time.monotonic()
                self.handlePassword(download2, link)
                self.handleCaptcha(link, self.br, download2)
                self.waitTime(link, time_before)
                if self.tryDownload(self.br, link, account, self.br.createFormRequest(download2)):
                    return
                self.checkErrors(self.br, self.getCorrectBR(self.br), link, account)
                dllink = self.getDllink(link, account, self.br, self.getCorrectBR(self.br))
                if dllink:
                    break
                download2 = self.findFormDownload2Free(self.br)
        if not dllink:
            self.checkErrors(self.br, self.getCorrectBR(self.br), link, account)
            self.checkErrorsLastResort(self.br)
        self.handleDownload(link, account, dllink)

    def handleImageForms(self, link: DownloadLink, account) -> Optional[str]:
        """Image hosts: submit the 'next' form (up to four times) until the image URL shows up."""
        self.checkErrors(self.br, self.getCorrectBR(self.br), link, account)
        form = self.findImageForm(self.br)
        for attempt in range(4):
            if form is None:
                break
            self.logger.info("imghost_next_form loop %d / 3", attempt + 1)
            self.submitForm(self.br, form)
            self.checkErrors(self.br, self.getCorrectBR(self.br), link, account)
            dllink = self.getDllink(link, account, self.br, self.getCorrectBR(self.br))
            # image hosts often show the file name only next to the image
            name = self.regexImagehosterFilename(self.br)
            if name:
                link.setName(Encoding.htmlOnlyDecode(name))
            if dllink:
                self.logger.info("Found image directurl: %s", dllink)
                return dllink
            form = self.findImageForm(self.br)
        return None

    def tryDownload(self, br: Browser, link: DownloadLink, account, request: Request) -> bool:
        """Send a request that may directly answer with the file (DOWNLOAD_ATTEMPT_FLAGS.CONNECT_OR_EXCEPTION)."""
        dl = self.openDownload(link, request, self.isResumeable(link, account), self.getMaxChunks(account), browser=br)
        if self.looksLikeDownloadableContent(dl.getConnection()):
            self.storeDirecturl(link, account, dl.getConnection().getURL())
            dl.startDownload()
            return True
        br.followConnection()
        self.correctBR(br)
        self.dl = None
        return False

    def handleDownload(self, link: DownloadLink, account, dllink: str) -> None:
        if Encoding.isHtmlEntityCoded(dllink):
            dllink = Encoding.htmlOnlyDecode(dllink)
        if ".m3u8" in dllink:
            raise PluginException(LinkStatus.ERROR_FATAL, "HLS streams are not supported yet")
        dl = self.openDownload(link, dllink, self.isResumeable(link, account), self.getMaxChunks(account))
        con = dl.getConnection()
        if not self.looksLikeDownloadableContent(con):
            self.br.followConnection()
            self.correctBR(self.br)
            self.checkErrors(self.br, self.getCorrectBR(self.br), link, account)
            self.checkResponseCodeErrors(self.br)
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Final downloadlink did not lead to downloadable content")
        self.storeDirecturl(link, account, con.getURL())
        dl.startDownload()

    def findFormDownload1Free(self, br: Browser) -> Optional[Form]:
        form = br.getFormByInputFieldKeyValue("op", "download1")
        if form is None:
            return None
        form.remove("method_premium")
        field = form.getInputField("method_free")
        if field is None or field.getValue() is None or field.isDisabled():
            form.removeInputField(field)
            value = form.getRegex(r'"method_free" value="([^<>"]+)"').getMatch(0) or "Free Download"
            form.put("method_free", Encoding.urlEncode(value))
        return form

    def findFormDownload2Free(self, br: Browser) -> Optional[Form]:
        ret = None
        for form in br.getForms():
            op = form.getInputField("op")
            if form.containsHTML("method_") and op is not None and op.getValue() and "download" in op.getValue():
                ret = form
                break
        if ret is None:
            ret = br.getFormbyProperty("name", "F1") or br.getFormByInputFieldKeyValue("op", "download2")
        if ret is None:
            return None
        adblock = ret.getInputField("adblock_detected")
        if adblock is not None and not adblock.getValue():
            adblock.setValue("0")
        return ret

    def handlePassword(self, form: Form, link: DownloadLink) -> None:
        if self.isPasswordProtectedHTML(self.br):
            link.setPasswordProtected(True)
            password = link.getDownloadPassword() or self.getUserInput("Password?", link)
            if not password:
                link.setDownloadPassword(None)
                raise PluginException(LinkStatus.ERROR_FATAL, "Pre-Download Password not provided")
            form.put("password", Encoding.urlEncode(password))
            link.setDownloadPassword(password)
        else:
            link.setPasswordProtected(False)

    def handleCaptcha(self, link: DownloadLink, br: Browser, form: Form) -> None:
        html = self.getCorrectBR(br)
        site_key = form.getRegex(r'data-sitekey="([^"]+)').getMatch(0) or br.getRegex(r'data-sitekey="([^"]+)').getMatch(0)
        if Regex(html, r"\$\.post\(\s*\"/ddl\"").patternFind():
            ctype = CaptchaType.HCAPTCHA if self.containsHCaptcha(html) else CaptchaType.RECAPTCHA_V2
            token = self.solveWebCaptcha(ctype, site_key or "", br.getURL())
            ajax = Form()
            ajax.setMethod(MethodType.POST)
            ajax.setAction("/ddl")
            rand = form.getInputField("rand")
            if rand is not None:
                ajax.put("rand", rand.getValue())
            file_id = br.getRegex(r'"file_id"\s*:\s*"?([^",}]+)').getMatch(0)
            if file_id:
                ajax.put("file_id", file_id)
            ajax.put("op", "captcha1")
            key = "h-captcha-response" if ctype == CaptchaType.HCAPTCHA else "g-recaptcha-response"
            ajax.put(key, Encoding.urlEncode(token))
            form.put("g-recaptcha-response", "")
            brc = br.cloneBrowser()
            brc.getHeaders().put("X-Requested-With", "XMLHttpRequest")
            brc.submitForm(ajax)
            answer = brc.toString().strip().lower()
            if answer == "error: wrong captcha":
                raise PluginException(LinkStatus.ERROR_CAPTCHA)
            if answer != "ok":
                raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "ajax captcha handling failed")
        elif self.containsTurnstile(form) or (site_key and self.containsTurnstile(html) and not self.containsRecaptchaV2Class(form)):
            token = self.solveWebCaptcha(CaptchaType.TURNSTILE, site_key or "", br.getURL())
            form.put("cf-turnstile-response", Encoding.urlEncode(token))
        elif self.containsHCaptcha(form):
            token = self.solveWebCaptcha(CaptchaType.HCAPTCHA, site_key or "", br.getURL())
            form.put("h-captcha-response", Encoding.urlEncode(token))
            form.put("g-recaptcha-response", Encoding.urlEncode(token))
        elif self.containsRecaptchaV2Class(form) or site_key:
            token = self.solveWebCaptcha(CaptchaType.RECAPTCHA_V2, site_key or "", br.getURL())
            form.put("g-recaptcha-response", Encoding.urlEncode(token))
        elif self.containsPlainTextCaptcha(form.getHtmlCode()):
            letters = Regex(br.toString(), r"<span style=.position:absolute;padding-left:(\d+)px;padding-top:\d+px;.>(&#\d+;)</span>").getMatches()
            if not letters:
                raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "plaintext captcha handling broken")
            code = "".join(Encoding.htmlDecode(ch) for _, ch in sorted(letters, key=lambda x: int(x[0])))
            form.put("code", code)
        elif "/captchas/" in html.lower():
            captcha_url = None
            for url in Regex(br.toString(), r"""(?:src|href)\s*=\s*["']([^"']*/captchas/[^"']+)""").getColumn(0):
                captcha_url = url
                break
            if not captcha_url:
                captcha_url = Regex(html, r"(/captchas/[a-z0-9]+\.jpe?g)").getMatch(0)
            if not captcha_url:
                raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Standard captcha handling broken")
            captcha_url = urllib.parse.urljoin(br.getURL() or "", captcha_url)
            form.put("code", self.getCaptchaCode("xfilesharingprobasic", captcha_url, link))
        elif Regex(html, r"(api\.recaptcha\.net|google\.com/recaptcha/api/)").patternFind():
            raise PluginException(LinkStatus.ERROR_FATAL, "Website uses reCaptchaV1 which has been shut down by Google")

    def regexWaittime(self, html: str) -> Optional[str]:
        for p in (r"id=(?:\"|\')countdown_str(?:\"|\')[^>]*>[^<>]*<span id=[^>]*>\s*(\d+)\s*</span>",
                  r"class=\"seconds\"[^>]*>\s*(\d+)\s*</span>",
                  r"class=\"seconds\"[^>]*>\s*(\d+)\s*<",
                  r"id=\"seconds\"[^>]*>\s*(\d+)\s*<"):
            wait = Regex(html, p).getMatch(0)
            if wait:
                return wait
        return None

    def waitTime(self, link: DownloadLink, time_before: float) -> None:
        wait_str = self.regexWaittime(self.br.toString())
        if self.preDownloadWaittimeSkippable() or not wait_str or not wait_str.isdigit():
            return
        remaining = int(wait_str) - int(time.monotonic() - time_before)
        if remaining > 0:
            self.logger.info("Waiting %d seconds", remaining)
            self.sleep(remaining * 1000, link, "Wait time")

    def getDownloadurlRegexes(self) -> List[str]:
        host = DLLINK_HOST_PATTERN
        base = r"(https?://(?:\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}|" + host + r")(?::(?:\d+)?)?/(?:files|d|cgi\-bin/dl\.cgi|dl)/(?:\d+/)?[a-z0-9]+/"
        return [
            '"' + base + r"[^<>\"/]*)" + '"',
            base + r"[^<>\"/']*)" + r"'\s*\)\s*;",
            base + r"[^<>\"'/]*)",
            r"href=\"(https?://[^\"]+)\"[^>]*>\s*(?:<i[^>]*>[^>]*/i>)?\s*Direct Download Link",
            r"href=\"(https?://[^\"]+)\"[^>]*>\s*(?:<i[^>]*>[^>]*/i>)?\s*Lancer le téléchargement",
            r"href=\"(https?://[^\"]+)\"[^>]*>\s*<i[^>]*class\s*=\s*\"[^\"]*fa-download[^\"]*\"",
        ]

    def getDllink(self, link: DownloadLink, account, br: Browser, src: str) -> Optional[str]:
        current = br.getURL()
        dllink = None
        for pattern in self.getDownloadurlRegexes():
            candidate = Regex(src, pattern).getMatch(0)
            if candidate and candidate != current:
                dllink = candidate
                break
        if not dllink:
            dllink = self.getDllinkVideohost(src)
        if not dllink and self.isImagehoster():
            dllink = self.getDllinkImagehost(src)
        return Encoding.htmlOnlyDecode(dllink) if dllink else None

    def getImageDownloadurlRegexes(self) -> List[str]:
        """Possible final image URLs; group 1 is the URL (relative URLs allowed)."""
        host = r"(?:\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}|" + DLLINK_HOST_PATTERN + ")"
        prefix = r"(?:https?://" + host + r"(?::(?:\d+)?)?)?"
        name = r"[^<>\"'\[\]]+"
        return [
            "(" + prefix + r"/img/\d+/" + name + ")",
            "(" + prefix + r"/img/[a-z0-9]+/" + name + ")",
            "(" + prefix + r"/img/" + name + ")",
            "(" + prefix + r"/i/\d+/" + name + ")",
            "(" + prefix + r"/i/\d+/" + name + r"(?!_t\.[A-Za-z]{3,4}))",
        ]

    def getDllinkImagehost(self, src: str) -> Optional[str]:
        """Most frequent image URL in ``src`` that is not a thumbnail."""
        counts: Dict[str, int] = {}
        for pattern in self.getImageDownloadurlRegexes():
            for url in Regex(src, pattern).getColumn(0):
                counts[url] = counts.get(url, 0) + 1
        best: Optional[str] = None
        for url, count in counts.items():
            if re.match(r".+_t\.[A-Za-z]{3,4}$", url, re.S) or re.match(r".+/th/\d+.*$", url, re.S):
                continue
            if best is None or count > counts[best]:
                best = url
        if best is None and counts:
            self.logger.info("All possible image directurls have been filtered (all thumbnails?)")
        return best

    def findImageForm(self, br: Browser) -> Optional[Form]:
        """Form behind 'continue to image' on image hosts."""
        form = br.getFormbyKey("next")
        if form is not None and form.hasInputFieldByName("method_premium"):
            form.remove("method_premium")
        return form

    def regexImagehosterFilename(self, br: Browser) -> Optional[str]:
        return br.getRegex(r'class="pic"[^>]*alt="([^<>"]*?)"').getMatch(0)

    def getDllinkVideohost(self, src: str) -> Optional[str]:
        """Simplified: first progressive (non-HLS) file from a jwplayer-style 'sources' list."""
        sources = Regex(src, r"\"?sources\"?\s*:\s*(\[[^\]]+\])").getMatch(0)
        if not sources:
            return None
        files = Regex(sources, r"(?:file|src)\"?\s*:\s*\"(https?://[^\"]+)\"").getColumn(0)
        files += Regex(sources, r"\"(https?://[^\"]+\.(?:mp4|m3u8)[^\"]*)\"").getColumn(0)
        progressive = [f for f in files if f and ".m3u8" not in f]
        return progressive[0] if progressive else (files[0] if files else None)


def make_xfs_plugin(entry: Dict[str, Any], domains: Sequence[str]) -> type:
    """Create a plugin class for one domain group of a converted JD subclass."""
    main = domains[0]
    name = "XFS_" + "".join(ch if ch.isalnum() else "_" for ch in main)
    attrs = {
        "HOST": main,
        "NAMES": tuple(domains),
        "PATTERNS": (entry.get("pattern") or build_annotation_url(domains),),
        "OVERRIDES": dict(entry.get("overrides") or {}),
        "JD_CLASS": entry.get("jd_class", ""),
        "JD_REVISION": entry.get("jd_revision") or 0,
        "__module__": __name__,
    }
    return type(name, (XFileSharingProBasic,), attrs)
