"""Port of jd.plugins.hoster.GofileIo (anonymous download).

Source: JDownloader SVN, GofileIo.java (revision 52458). Gofile links are
folders (``/d/<code>``); the crawler (decrypter/gofile.py) turns them into
``/?c=<folder>#file=<id>`` links for this plugin, with name, size, MD5 and the
direct URL. Ported: guest token (``POST api.gofile.io/accounts``, reused for 30
minutes), API requests with HTTP 429 retry, link check via the stored direct URL
or by crawling the folder again, flagged ("malicious") files, download errors.

Not ported yet: API-token accounts, the setting to allow flagged files
(JD default: not allowed).
"""

from __future__ import annotations

import json
import threading
import time
import urllib.parse
from typing import ClassVar, Optional

from ...runtime.browser import Browser, Request
from ...runtime.errors import LinkStatus, PluginException
from ...runtime.link import AvailableStatus, DownloadLink
from ...runtime.plugin import Plugin, PluginForHost
from ...runtime.regex import Regex

#: JD: Base64 "SkRvd25sb2FkZXI8LT5Hb2ZpbGU="
USER_AGENT = "JDownloader<->Gofile"
COOKIE_ACCOUNT_TOKEN = "accountToken"
PROPERTY_DIRECTURL = "directurl"
PROPERTY_DANGEROUS_FILE = "dangerous_file"
PROPERTY_INTERNAL_FILEID = "internal_fileid"
PROPERTY_PARENT_FOLDER_ID = "parent_folder_id"
PROPERTY_PARENT_FOLDER_SHORT_ID = "parent_folder_short_id"
GUEST_TOKEN_EXPIRE_S = 30 * 60


class GofileIo(PluginForHost):
    HOST = "gofile.io"
    NAMES = ("gofile.io",)
    # JD has no pattern; links are only created by the crawler
    PATTERNS = (r"https?://(?:www\.)?gofile\.io/\?c=[A-Za-z0-9\-]+#file=[A-Za-z0-9\-]+",)
    JD_CLASS = "GofileIo"
    JD_REVISION = 52458
    SITE: ClassVar[str] = "https://gofile.io"
    API_BASE: ClassVar[str] = "https://api.gofile.io"
    _guest_token: ClassVar[dict] = {}  # API base -> (token, timestamp)
    _token_lock = threading.Lock()

    def createNewBrowserInstance(self) -> Browser:
        br = super().createNewBrowserInstance()
        br.getHeaders().put("User-Agent", USER_AGENT)
        br.setFollowRedirects(True)
        return br

    def isResumeable(self, link, account) -> bool:
        return True

    def getMaxChunks(self, account) -> int:
        return -3

    @staticmethod
    def getFolderIDFromURL(link: DownloadLink) -> Optional[str]:
        return Regex(link.getPluginPatternMatcher(), r"(?:c=|/d/)([A-Za-z0-9]+)").getMatch(0)

    def getLinkID(self, link: DownloadLink) -> str:
        fid = Regex(link.getPluginPatternMatcher(), r"#file=([A-Za-z0-9\-]+)").getMatch(0)
        return f"{self.HOST}://{fid}" if fid else link.getLinkID()

    # ---- API helpers (shared with the crawler) ----------------------------
    @staticmethod
    def getPage(plugin: Plugin, br: Browser, request: Request) -> str:
        """Send ``request``; HTTP 429 is retried up to 5 times after 5 seconds."""
        for _ in range(6):
            con = br.openRequestConnection(request)
            code = con.getResponseCode()
            br.followConnection()
            if code == 429:
                plugin.sleep(5000)
                request = Request(request.method, request.url, request.body, dict(request.headers))
                continue
            if code == 200:
                return br.toString()
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, f"API error {code}")
        raise PluginException(LinkStatus.ERROR_RETRY, "Rate limited")

    @classmethod
    def getAndSetToken(cls, plugin: Plugin, br: Browser) -> str:
        with cls._token_lock:
            token, stamp = cls._guest_token.get(cls.API_BASE, (None, 0.0))
            if not token or time.monotonic() - stamp >= GUEST_TOKEN_EXPIRE_S:
                brc = br.cloneBrowser()
                req = brc.createJSonPostRequest(cls.API_BASE + "/accounts", "{}")
                req.getHeaders().put("Origin", cls.SITE)
                req.getHeaders().put("Referer", cls.SITE)
                response = json.loads(cls.getPage(plugin, brc, req))
                token = (response.get("data") or {}).get("token") if response.get("status") == "ok" else None
                if not token:
                    raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "No guest token")
                cls._guest_token[cls.API_BASE] = (token, time.monotonic())
        br.setCookie(urllib.parse.urlsplit(cls.SITE).hostname, COOKIE_ACCOUNT_TOKEN, token)
        return token

    @staticmethod
    def parseFileInfo(link: DownloadLink, entry: dict) -> None:
        url = entry.get("link") or entry.get("directLink")
        if (entry.get("size") or -1) > 0:
            link.setVerifiedFileSize(int(entry["size"]))
        if entry.get("name"):
            link.setFinalFileName(entry["name"])
        if entry.get("md5"):
            link.setMD5Hash(entry["md5"])
        if entry.get("description"):
            link.setComment(entry["description"])
        if entry.get("viruses"):
            link.setProperty(PROPERTY_DANGEROUS_FILE, True)
        else:
            link.removeProperty(PROPERTY_DANGEROUS_FILE)
        if url:
            link.setProperty(PROPERTY_DIRECTURL, url)
        link.setProperty(PROPERTY_INTERNAL_FILEID, entry.get("id"))
        link.setProperty(PROPERTY_PARENT_FOLDER_ID, entry.get("parentFolder"))

    def getPluginContentURL(self, link: DownloadLink) -> str:
        folder = link.getStringProperty(PROPERTY_PARENT_FOLDER_SHORT_ID) or link.getStringProperty(PROPERTY_PARENT_FOLDER_ID)
        if folder:
            return f"{self.SITE}/d/{folder}"
        return f"{self.SITE}/d/{self.getFolderIDFromURL(link)}"

    # ---- link check ------------------------------------------------------
    def requestFileInformation(self, link: DownloadLink) -> AvailableStatus:
        self.getAndSetToken(self, self.br)
        self.br.setCurrentURL(self.SITE + "/")  # referer is checked on download
        if self.checkDirectLink(link):
            return AvailableStatus.TRUE
        if not self.getFolderIDFromURL(link):
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        from ..decrypter.gofile import GoFileIoCrawler

        crawler = GoFileIoCrawler(self.env)
        crawler.br = self.br.cloneBrowser()
        results = crawler.crawlFolder(self.getPluginContentURL(link), link.getDownloadPassword())
        fresh = next((r for r in results if self.getLinkID(r) == self.getLinkID(link)), None)
        if fresh is None:
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        directurl = fresh.getStringProperty(PROPERTY_DIRECTURL)
        if not directurl:
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT)
        self.parseFileInfo(link, {"link": directurl})
        for key in (PROPERTY_DANGEROUS_FILE,):
            if fresh.hasProperty(key):
                link.setProperty(key, fresh.getProperty(key))
        if fresh.getDownloadPassword():
            link.setDownloadPassword(fresh.getDownloadPassword())
        return AvailableStatus.TRUE

    def checkDirectLink(self, link: DownloadLink) -> Optional[str]:
        dllink = link.getStringProperty(PROPERTY_DIRECTURL)
        if not dllink:
            return None
        try:
            con = self.br.cloneBrowser().openHeadConnection(dllink)
            con.disconnect()
            if not self.looksLikeDownloadableContent(con):
                return None
            if con.getCompleteContentLength() > 0:
                link.setVerifiedFileSize(con.getCompleteContentLength())
            name = self.getFileNameFromConnection(con)
            if name:
                link.setFinalFileName(name)
            return dllink
        except Exception as e:  # noqa: BLE001 - fall back to crawling, like JD
            self.logger.info("Stored direct URL failed: %s", e)
            return None

    def looksLikeDownloadableContent(self, con) -> bool:
        return con is not None and con.getResponseCode() in (200, 206) and con.isContentDisposition()

    # ---- download --------------------------------------------------------
    def handleFree(self, link: DownloadLink) -> None:
        self.requestFileInformation(link)
        directurl = link.getStringProperty(PROPERTY_DIRECTURL)
        if link.getBooleanProperty(PROPERTY_DANGEROUS_FILE):
            raise PluginException(LinkStatus.ERROR_FATAL, "This file was flagged as to contain malicious software")
        if not directurl:
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT)
        dl = self.openDownload(link, directurl, True, self.getMaxChunks(None))
        if not self.looksLikeDownloadableContent(dl.getConnection()):
            self.br.followConnection()
            html = self.br.toString()
            if self.br.containsHTML("Monthly download limit exceeded"):
                msg = html.strip() if len(html) <= 200 else "Monthly download limit exceeded"
                raise PluginException(LinkStatus.ERROR_IP_BLOCKED, msg, 24 * 60 * 60 * 1000)
            if self.br.containsHTML(r"Server is currently overloaded.\s*Premium accounts have priority access"):
                raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE,
                                      "Server is currently overloaded, premium accounts have priority", 30 * 60 * 1000)
            if Regex(self.br.getURL() or "", r"(?i)https?://[^/]+/d/[a-f0-9\-]+").matches():
                link.removeProperty(PROPERTY_DIRECTURL)
                raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error: Directurl expired?",
                                      3 * 60 * 1000)
            if len(html) <= 200:
                raise PluginException(LinkStatus.ERROR_FATAL, "Unknown error: " + html)
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT)
        dl.startDownload()
