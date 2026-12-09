"""Port of jd.plugins.Plugin / PluginForHost (core parts).

A plugin instance is created per job (link check or download), like in JD.
Everything the plugin needs from the outside world (captcha solving, user
input, the actual file transfer, abort signal, accounts) comes through a
``PluginEnvironment`` so the runtime stays independent of GUI and core.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Callable, ClassVar, List, Optional, Sequence

from .browser import Browser, Request, URLConnection
from .captcha import CaptchaChallenge, CaptchaSolver, CaptchaType, NoCaptchaSolver
from .encoding import Encoding, parse_size
from .errors import AbortedException, LinkStatus, PluginException
from .link import Account, AccountInfo, AvailableStatus, DownloadLink
from .regex import Regex, compile_java

_TEXT_TYPES = re.compile(r"^(text/|application/(json|xml|javascript|xhtml))", re.I)


@dataclass
class PluginEnvironment:
    captcha_solver: CaptchaSolver = field(default_factory=NoCaptchaSolver)
    abort: threading.Event = field(default_factory=threading.Event)
    #: called with (link, remaining_ms, message) while the plugin waits
    on_wait: Optional[Callable[[DownloadLink, int, str], None]] = None
    #: performs the transfer, see jdlite.core.downloader
    download_handler: Optional[Callable[["DownloadInterface"], None]] = None
    #: returns a usable account for a host or None
    account_provider: Optional[Callable[[str], Optional[Account]]] = None
    #: is this a link check (False) or a real download (True)?
    is_download: bool = False
    #: crawler plugins hand over results early through this callback (PluginForDecrypt.distribute)
    on_crawled: Optional[Callable[[List[DownloadLink]], None]] = None


class StreamTransform:
    """Transforms downloaded bytes before they are written (e.g. decryption)."""

    def update(self, data: bytes) -> bytes:
        raise NotImplementedError


class DownloadInterface:
    """What ``openDownload`` returns; mirrors JD's ``dl`` object."""

    def __init__(self, plugin: "PluginForHost", link: DownloadLink, browser: Browser, request: Request,
                 connection: URLConnection, resumable: bool, max_chunks: int):
        self.plugin = plugin
        self.link = link
        self.browser = browser
        self.request = request
        self.connection = connection
        self.resumable = resumable
        self.max_chunks = max_chunks
        #: optional factory ``offset -> StreamTransform``; called once per connection with the
        #: absolute file offset the connection starts at (must support random access, e.g. AES-CTR)
        self.transform_factory: Optional[Callable[[int], StreamTransform]] = None
        #: set by the download handler once the file is complete
        self.final_path: Optional[str] = None

    def getConnection(self) -> URLConnection:
        return self.connection

    def startDownload(self) -> bool:
        handler = self.plugin.env.download_handler
        if handler is None:
            self.connection.disconnect()
            raise PluginException(LinkStatus.ERROR_FATAL, "No download handler configured")
        handler(self)
        return True


class Plugin:
    #: main domain, e.g. "example.com"
    HOST: ClassVar[str] = ""
    #: all supported domains (first one is the main domain)
    NAMES: ClassVar[Sequence[str]] = ()
    #: url patterns (Java regex syntax, as in the @HostPlugin annotation)
    PATTERNS: ClassVar[Sequence[str]] = ()
    #: lower = checked later when several plugins match (generic plugins)
    PRIORITY: ClassVar[int] = 0
    #: JDownloader class this plugin was ported from (e.g. "RapidGatorNet")
    JD_CLASS: ClassVar[str] = ""
    #: SVN revision ($Revision$) of the Java file the port is based on; tools/upstream_changes.py
    #: shows the upstream changes made after it
    JD_REVISION: ClassVar[int] = 0

    def __init__(self, env: Optional[PluginEnvironment] = None):
        self.env = env or PluginEnvironment()
        self.logger = logging.getLogger(f"plugin.{self.getHost()}")
        self.br = self.createNewBrowserInstance()
        self._download_link: Optional[DownloadLink] = None
        self._account: Optional[Account] = None

    # ---- url matching ----------------------------------------------------
    @classmethod
    def compiled_patterns(cls):
        cached = cls.__dict__.get("_compiled_patterns")
        if cached is None:
            cached = [compile_java(p) for p in cls.PATTERNS]
            setattr(cls, "_compiled_patterns", cached)
        return cached

    @classmethod
    def canHandle(cls, url: str) -> bool:
        return any(p.search(url) for p in cls.compiled_patterns())

    @classmethod
    def find_urls(cls, text: str) -> List[str]:
        urls = []
        for p in cls.compiled_patterns():
            urls.extend(m.group(0) for m in p.finditer(text))
        return urls

    # ---- basics ----------------------------------------------------------
    def getHost(self) -> str:
        return self.HOST or (self.NAMES[0] if self.NAMES else type(self).__name__.lower())

    def siteSupportedNames(self) -> List[str]:
        return list(self.NAMES) or [self.getHost()]

    def createNewBrowserInstance(self) -> Browser:
        br = Browser()
        br.abort_event = self.env.abort
        return br

    def getDownloadLink(self) -> Optional[DownloadLink]:
        return self._download_link

    def setDownloadLink(self, link: Optional[DownloadLink]) -> None:
        self._download_link = link

    def getCurrentAccount(self) -> Optional[Account]:
        return self._account

    def isAbort(self) -> bool:
        return self.env.abort.is_set()

    def _check_abort(self) -> None:
        if self.isAbort():
            raise AbortedException()

    # ---- helpers used by many plugins ------------------------------------
    @staticmethod
    def parseSize(text: Optional[str]) -> int:
        return parse_size(text)

    def sleep(self, ms: int, link: Optional[DownloadLink] = None, message: str = "") -> None:
        """Interruptible wait with progress callback (Plugin.sleep)."""
        end = time.monotonic() + ms / 1000.0
        while True:
            remaining = end - time.monotonic()
            if remaining <= 0:
                break
            if self.env.on_wait and link is not None:
                self.env.on_wait(link, int(remaining * 1000), message or "Wait")
            if self.env.abort.wait(min(remaining, 1.0)):
                raise AbortedException()
        if self.env.on_wait and link is not None:
            self.env.on_wait(link, 0, "")

    def getUserInput(self, message: str, link: Optional[DownloadLink] = None) -> Optional[str]:
        challenge = CaptchaChallenge(CaptchaType.TEXT_INPUT, self.getHost(), explain=message,
                                     page_url=link.getPluginPatternMatcher() if link else None)
        return self._solve(challenge)

    def getCaptchaCode(self, method: str, captcha_url: str, link: Optional[DownloadLink] = None) -> str:
        """Download an image captcha and ask the user (Plugin.getCaptchaCode)."""
        brc = self.br.cloneBrowser()
        con = brc.openGetConnection(captcha_url)
        try:
            data = con.response.content
            mime = con.getContentType() or "image/jpeg"
        finally:
            con.disconnect()
        challenge = CaptchaChallenge(CaptchaType.IMAGE, self.getHost(), page_url=self.br.getURL(),
                                     image=data, image_mime=mime, explain=method)
        result = self._solve(challenge)
        if not result:
            raise PluginException(LinkStatus.ERROR_CAPTCHA)
        return result

    def solveImageSelectCaptcha(self, example: Optional[bytes], choices: List[bytes], explain: str,
                                columns: int = 4) -> List[int]:
        """Ask the user to pick images out of ``choices``; returns the picked indices."""
        challenge = CaptchaChallenge(CaptchaType.IMAGE_SELECT, self.getHost(), page_url=self.br.getURL(),
                                     explain=explain, example=example, choices=list(choices), columns=columns)
        result = self._solve(challenge)
        if result is None:
            raise PluginException(LinkStatus.ERROR_CAPTCHA)
        picked = []
        for part in result.split(","):
            part = part.strip()
            if part.isdigit() and int(part) < len(choices):
                picked.append(int(part))
        return picked

    def solveWebCaptcha(self, type_: CaptchaType, site_key: str, page_url: Optional[str] = None,
                        timeout_s: Optional[int] = None) -> str:
        """Common helper for reCaptchaV2 / hCaptcha / Turnstile (CaptchaHelper*.getToken)."""
        challenge = CaptchaChallenge(type_, self.getHost(), page_url=page_url or self.br.getURL(), site_key=site_key)
        if timeout_s is not None:
            challenge.timeout_s = timeout_s
        token = self._solve(challenge)
        if not token:
            raise PluginException(LinkStatus.ERROR_CAPTCHA)
        return token

    def _solve(self, challenge: CaptchaChallenge) -> Optional[str]:
        self._check_abort()
        self.logger.info("Captcha required: %s", challenge.type.value)
        self.env.captcha_solver.submit(challenge)
        result = challenge.wait(self.env.abort)
        self._check_abort()
        return result

    # ---- filename helpers ------------------------------------------------
    @staticmethod
    def getFileNameFromDispositionHeader(con: URLConnection) -> Optional[str]:
        header = con.getHeaderField("Content-Disposition")
        if not header:
            return None
        m = re.search(r"filename\*\s*=\s*([^']*)'[^']*'([^;]+)", header, re.I)
        if m:
            return urllib.parse.unquote(m.group(2).strip().strip('"'), encoding=m.group(1) or "utf-8")
        m = re.search(r'filename\s*=\s*"([^"]+)"', header, re.I) or re.search(r"filename\s*=\s*([^;]+)", header, re.I)
        if m:
            name = m.group(1).strip()
            try:
                name = name.encode("latin-1").decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                pass
            return urllib.parse.unquote(name)
        return None

    @staticmethod
    def getFileNameFromURL(url: str) -> Optional[str]:
        path = urllib.parse.urlsplit(url).path
        name = urllib.parse.unquote(path.rsplit("/", 1)[-1])
        return name or None

    @classmethod
    def getFileNameFromConnection(cls, con: URLConnection) -> Optional[str]:
        return cls.getFileNameFromDispositionHeader(con) or cls.getFileNameFromURL(con.getURL())

    @staticmethod
    def getFileNameExtensionFromString(name: Optional[str], default: Optional[str] = None) -> Optional[str]:
        if not name:
            return default
        m = re.search(r"(\.[A-Za-z0-9]{1,5})$", name)
        return m.group(1) if m else default

    @staticmethod
    def applyFilenameExtension(name: str, ext: str) -> str:
        base, old = os.path.splitext(name)
        if old.lower() == ext.lower():
            return name
        if old and re.fullmatch(r"\.(mp4|mkv|avi|flv|webm|mov|wmv|m4v)", old, re.I):
            return base + ext
        return name + ext


class PluginForHost(Plugin):
    """Base for hoster plugins (jd.plugins.PluginForHost)."""

    PREMIUM = False

    def __init__(self, env: Optional[PluginEnvironment] = None):
        super().__init__(env)
        self.dl: Optional[DownloadInterface] = None

    # ---- to override -----------------------------------------------------
    def requestFileInformation(self, link: DownloadLink) -> AvailableStatus:
        raise NotImplementedError

    def handleFree(self, link: DownloadLink) -> None:
        raise NotImplementedError

    def handlePremium(self, link: DownloadLink, account: Account) -> None:
        self.handleFree(link)

    def fetchAccountInfo(self, account: Account) -> AccountInfo:
        raise PluginException(LinkStatus.ERROR_FATAL, "Accounts not supported by this plugin")

    def checkLinks(self, links: Sequence[DownloadLink]) -> bool:
        """Mass link check; return False if not supported."""
        return False

    def getMaxChunks(self, account: Optional[Account]) -> int:
        return 1

    def isResumeable(self, link: DownloadLink, account: Optional[Account]) -> bool:
        return True

    def getMaxSimultanFreeDownloadNum(self) -> int:
        return -1

    def getAGBLink(self) -> str:
        return f"https://{self.getHost()}/"

    # ---- framework entry points (called by the core) ---------------------
    def run_linkcheck(self, link: DownloadLink) -> AvailableStatus:
        self.setDownloadLink(link)
        try:
            status = self.requestFileInformation(link)
            link.setAvailableStatus(status or AvailableStatus.TRUE)
        except PluginException as e:
            if e.status == LinkStatus.ERROR_FILE_NOT_FOUND:
                link.setAvailableStatus(AvailableStatus.FALSE)
            else:
                link.setAvailableStatus(AvailableStatus.UNCHECKABLE)
            raise
        return link.availability

    def run_download(self, link: DownloadLink, account: Optional[Account] = None) -> None:
        self.env.is_download = True
        self.setDownloadLink(link)
        self._account = account
        if account is not None:
            self.handlePremium(link, account)
        else:
            self.handleFree(link)

    # ---- download helpers ------------------------------------------------
    def looksLikeDownloadableContent(self, con: URLConnection) -> bool:
        if not con.isOK():
            return False
        if con.isContentDisposition():
            return True
        ctype = con.getContentType()
        if not ctype:
            return True
        return not _TEXT_TYPES.match(ctype)

    def openDownload(self, link: DownloadLink, url_or_request, resumable: bool = True, max_chunks: int = 1,
                     browser: Optional[Browser] = None) -> DownloadInterface:
        """Port of jd.plugins.BrowserAdapter.openDownload."""
        br = browser or self.br
        if isinstance(url_or_request, str):
            request = br.createGetRequest(url_or_request)
        else:
            request = url_or_request
        request.headers.put("Accept-Encoding", "identity")
        con = br.openRequestConnection(request, follow_redirects=True)
        self.dl = DownloadInterface(self, link, br, request, con, resumable, max_chunks)
        return self.dl

    def handleDownloadConnectionErrors(self, br: Browser, con: URLConnection) -> None:
        """Common error mapping for a non-file response (PluginForHost.handleConnectionErrors)."""
        br.followConnection()
        code = con.getResponseCode()
        if code == 403:
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error 403", 60_000)
        if code == 404:
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error 404", 60_000)
        if code == 503:
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error 503", 60_000)
        raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Final downloadurl did not lead to file content")


class CryptedLink:
    """Port of jd.plugins.CryptedLink: the URL a crawler works on."""

    def __init__(self, url: str, source_url: Optional[str] = None):
        self.url = url
        self.source_url = source_url

    def getCryptedUrl(self) -> str:
        return self.url

    def setCryptedUrl(self, url: str) -> None:
        self.url = url

    def getCryptedUrlAsString(self) -> str:
        return self.url


class PluginForDecrypt(Plugin):
    """Base for crawler plugins (jd.plugins.PluginForDecrypt).

    ``decryptIt`` returns DownloadLinks; their URLs are processed again by the
    link grabber (another crawler or a hoster plugin). A FilePackage set on a
    result (``link._setFilePackage(fp)``) becomes the package in the link grabber.
    """

    PRIORITY = 10

    def decryptIt(self, param: CryptedLink) -> List[DownloadLink]:
        raise NotImplementedError

    def createDownloadlink(self, url: str) -> DownloadLink:
        return DownloadLink(None, url)

    def distribute(self, *links: DownloadLink) -> None:
        """Hand over results before the crawler has finished (JD: distribute)."""
        if self.env.on_crawled is not None:
            self.env.on_crawled(list(links))

    def run_crawl(self, url: str) -> List[DownloadLink]:
        return list(self.decryptIt(CryptedLink(url)) or [])


__all__ = [
    "AvailableStatus",
    "DownloadInterface",
    "Encoding",
    "LinkStatus",
    "Plugin",
    "PluginEnvironment",
    "PluginException",
    "PluginForDecrypt",
    "CryptedLink",
    "PluginForHost",
    "Regex",
]
