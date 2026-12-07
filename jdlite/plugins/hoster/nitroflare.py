"""Port of jd.plugins.hoster.NitroFlareCom (website, anonymous download).

Source: JDownloader SVN, NitroFlareCom.java (revision 54163). Ported: base
domain detection (nitroflare.com / .net / nitro.download), link check via
``/api/v2/getFileInfo`` (name, size, MD5, premium-only, password), the free
website flow (setCookie/goToFreePage/randHash dance, startTimer, wait time,
image captcha, hCaptcha or reCaptcha v2 solved during the wait), stored direct
URL, website and download error handling.

Not ported yet: accounts/premium (website and API), the setting to allow
multiple free downloads (JD default: off, one at a time).
"""

from __future__ import annotations

import hashlib
import json
import random
import threading
import time
import urllib.parse
from typing import ClassVar, Optional

from ...runtime.browser import Browser
from ...runtime.captcha import CaptchaType
from ...runtime.encoding import Encoding
from ...runtime.errors import AccountRequiredException, LinkStatus, PluginException
from ...runtime.link import AvailableStatus, DownloadLink
from ...runtime.plugin import PluginForHost
from ...runtime.regex import Regex, quote

DOMAINS = ("nitroflare.com", "nitroflare.net", "nitro.download")
PATTERN_FILE = r"/(?:view|watch)/([A-Z0-9]+)"
PROPERTY_PREMIUM_REQUIRED = "premiumRequired"
PROPERTY_DIRECTURL = "freelink"
#: JD's solution timeout for interactive captchas; longer waits are partly spent before solving
CAPTCHA_TIMEOUT_MS = 120_000


class NitroFlareCom(PluginForHost):
    HOST = DOMAINS[0]
    NAMES = DOMAINS
    PATTERNS = (r"https?://(?:www\.)?(?:" + "|".join(quote(d) for d in DOMAINS) + r")" + PATTERN_FILE,)
    JD_CLASS = "NitroFlareCom"
    JD_REVISION = 54163
    #: base URLs tried by getBaseURL (tests point this at a local server)
    BASE_CANDIDATES: ClassVar[tuple] = tuple(f"https://{d}" for d in DOMAINS)
    _base: ClassVar[dict] = {}
    _base_lock = threading.Lock()

    def createNewBrowserInstance(self) -> Browser:
        br = super().createNewBrowserInstance()
        br.setFollowRedirects(True)
        br.setAllowedResponseCodes(500)
        return br

    def getAGBLink(self) -> str:
        return f"https://{self.getHost()}/tos"

    def getMaxSimultanFreeDownloadNum(self) -> int:
        return 1

    def isResumeable(self, link, account) -> bool:
        return False

    def getMaxChunks(self, account) -> int:
        return 1

    @staticmethod
    def getFID(link: DownloadLink) -> Optional[str]:
        return Regex(link.getPluginPatternMatcher(), PATTERN_FILE).getMatch(0)

    def getLinkID(self, link: DownloadLink) -> str:
        fid = self.getFID(link)
        return f"{self.HOST}://{fid}" if fid else link.getLinkID()

    # ---- base domain -----------------------------------------------------
    def getBaseURL(self) -> str:
        """JD getBaseDomain: the first domain whose main page loads and mentions itself."""
        with self._base_lock:
            base = self._base.get(self.BASE_CANDIDATES)
            if base:
                return base
            brc = self.br.cloneBrowser()
            for candidate in self.BASE_CANDIDATES:
                try:
                    brc.getPage(candidate)
                    host = urllib.parse.urlsplit(brc.getURL() or "").netloc
                    name = urllib.parse.urlsplit(candidate).netloc
                    if host and brc.containsHTML(quote(name)):
                        base = f"{urllib.parse.urlsplit(brc.getURL()).scheme}://{host}"
                        self._base[self.BASE_CANDIDATES] = base
                        return base
                except Exception as e:  # noqa: BLE001 - try the next domain, like JD
                    self.logger.info("Base domain %s failed: %s", candidate, e)
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "No working Nitroflare base domain found! Blocked?!")

    def getAPIBase(self) -> str:
        return self.getBaseURL() + "/api/v2"

    def getCorrectedDownloadURL(self, link: DownloadLink) -> str:
        return f"{self.getBaseURL()}/view/{self.getFID(link)}"

    # ---- link check ------------------------------------------------------
    def checkLinks(self, links) -> bool:
        br = self.createNewBrowserInstance()
        try:
            for start in range(0, len(links), 100):
                batch = links[start:start + 100]
                br.getPage(self.getAPIBase() + "/getFileInfo?files=" + "%2C".join(self.getFID(l) for l in batch))
                if br.containsHTML("In these moments we are upgrading the site system"):
                    for link in batch:
                        link.setAvailableStatus(AvailableStatus.UNCHECKABLE)
                    return True
                files = (json.loads(br.toString()).get("result") or {}).get("files")
                files = files if isinstance(files, dict) else {}
                for link in batch:
                    info = files.get(self.getFID(link))
                    if not info:
                        link.setAvailable(False)
                        continue
                    link.setAvailable(str(info.get("status", "")).lower() == "online")
                    if info.get("name"):
                        link.setFinalFileName(info["name"])
                    if info.get("size") is not None:
                        link.setVerifiedFileSize(int(info["size"]))
                    if info.get("md5"):
                        link.setMD5Hash(info["md5"])
                    # NitroflareConfig.isTrustAPIAboutPremiumOnlyFlag default true
                    if info.get("premiumOnly") is True:
                        link.setProperty(PROPERTY_PREMIUM_REQUIRED, True)
                    else:
                        link.removeProperty(PROPERTY_PREMIUM_REQUIRED)
                    link.setPasswordProtected(info.get("password") is not None)
        except PluginException:
            raise
        except Exception as e:  # noqa: BLE001 - like JD: "not checked"
            self.logger.info("Link check failed: %s", e)
            return False
        return True

    def requestFileInformation(self, link: DownloadLink) -> AvailableStatus:
        if not self.checkLinks([link]) or not link.isAvailabilityStatusChecked():
            return AvailableStatus.UNCHECKABLE
        if not link.isAvailable():
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        return link.availability

    def requestFileInformationWebsite(self, link: DownloadLink) -> None:
        br = self.br
        br.getPage(self.getCorrectedDownloadURL(link))
        if br.getHttpConnection().getResponseCode() == 404 or br.containsHTML(
                r">\s*This file has been removed|>\s*File doesn't exist<|This file has been removed due"
                r"|>\s*This file has been removed by its owner"):
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        if self.getFID(link) not in (br.getURL() or ""):
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        name = br.getRegex(r"<b>File\s*Name\s*:\s*</b><span title=\"([^<>\"]*?)\"").getMatch(0) \
            or br.getRegex(r"alt=\"\" /><span title=\"([^<>\"]*?)\">").getMatch(0)
        if name and not link.getFinalFileName():
            link.setName(Encoding.htmlDecode(name).strip())

    # ---- download --------------------------------------------------------
    def handleFree(self, link: DownloadLink) -> None:
        fid = self.getFID(link)
        stored = link.getStringProperty(PROPERTY_DIRECTURL)
        br = self.br
        if stored:
            self.logger.info("Re-using stored directurl: %s", stored)
            dllink = stored
        else:
            self.requestFileInformation(link)
            if link.getBooleanProperty(PROPERTY_PREMIUM_REQUIRED):
                raise AccountRequiredException()
            self.requestFileInformationWebsite(link)
            self.handleErrors(br, False, False)
            ajax = self.setAjaxHeaders(br.cloneBrowser())
            ajax.postPage("/ajax/setCookie.php", "fileId=" + fid)
            for attempt in range(5):
                self.sleep(random.randint(5, 9) * 1000, link)
                br.postPage(br.getURL(), "goToFreePage=")
                self.randomHash(br.cloneBrowser(), link)
                ajax.postPage("/ajax/setCookie.php", "fileId=" + fid)
                if (br.getURL() or "").endswith("/free"):
                    break
                if attempt >= 3:
                    self.logger.warning("setCookie: Possible failure")
                    break
            ajax.postPage("/ajax/freeDownload.php", "method=startTimer&fileId=" + fid)
            self.handleErrors(ajax, False, False)
            if not ajax.containsHTML(r"^\s*1\s*$"):
                self.handleErrors(ajax, False, True)
            dllink = self.fetchDownload(link, br, ajax)
        try:
            dl = self.openDownload(link, dllink, self.isResumeable(link, None), self.getMaxChunks(None))
            if not self.looksLikeDownloadableContent(dl.getConnection()):
                self.handleDownloadErrors(br, True)
        except Exception:
            if stored:
                link.removeProperty(PROPERTY_DIRECTURL)
                raise PluginException(LinkStatus.ERROR_RETRY, "Stored directurl expired") from None
            raise
        link.setProperty(PROPERTY_DIRECTURL, dllink)
        dl.startDownload()

    def fetchDownload(self, link: DownloadLink, br: Browser, ajax: Browser) -> str:
        started = time.monotonic()
        wait_secs = br.getRegex(r"<div id=\"CountDownTimer\" data-timer=\"(\d+)\"").getMatch(0)
        repeat = 5
        for i in range(1, repeat + 1):
            query = {"method": "fetchDownload"}
            if br.containsHTML("plugins/cool-captcha/captcha.php"):
                code = self.getCaptchaCode("nitroflare", urllib.parse.urljoin(br.getURL(), "/plugins/cool-captcha/captcha.php"), link)
                if i == 1:
                    wait = int(wait_secs) - int(time.monotonic() - started) + 1 if wait_secs else 60
                    if wait > 0:
                        self.sleep(wait * 1000, link)
                query["captcha"] = code
            else:
                wait_ms = int(wait_secs) * 1000 if wait_secs else 60
                if i == 1 and wait_ms > CAPTCHA_TIMEOUT_MS:
                    self.logger.info("Wait time is longer than the captcha timeout: waiting a part before solving")
                    self.sleep(wait_ms - CAPTCHA_TIMEOUT_MS, link)
                if self.containsHCaptcha(br):
                    key = br.getRegex(r"data-sitekey\s*=\s*\"([^\"]+)\"").getMatch(0)
                    token = self.solveWebCaptcha(CaptchaType.HCAPTCHA, key, br.getURL())
                    query["g-recaptcha-response"] = token
                    query["h-captcha-response"] = token
                else:
                    key = br.getRegex(r"data-sitekey\s*=\s*\"([^\"]+)\"").getMatch(0)
                    token = self.solveWebCaptcha(CaptchaType.RECAPTCHA_V2, key, br.getURL())
                    query["captcha"] = token
                    query["g-recaptcha-response"] = token
                if not token:
                    raise PluginException(LinkStatus.ERROR_CAPTCHA)
                if i == 1:
                    remaining = wait_ms - int((time.monotonic() - started) * 1000) + 1500
                    if remaining > 0:
                        self.sleep(remaining, link)
            ajax.postPage("/ajax/freeDownload.php", urllib.parse.urlencode(query))
            if ajax.containsHTML(r"(?i)The captcha wasn't entered correctly|You have to fill the captcha"):
                if i + 1 == repeat:
                    raise PluginException(LinkStatus.ERROR_CAPTCHA)
                continue
            break
        hosts = "|".join(quote(d) for d in DOMAINS)
        dllink = ajax.getRegex(r"\"(https?://[a-z0-9\-_]+\.(?:" + hosts + r")/[^\"]+)\"").getMatch(0) \
            or ajax.getRegex(r"(?i)href=\"(https?://[^\"]+)\"[^>]*>Click here to download").getMatch(0)
        if dllink is None:
            self.handleErrors(ajax, True, True)
        return dllink

    @staticmethod
    def containsHCaptcha(br: Browser) -> bool:
        return br.containsHTML(r"class=\"h-captcha\"|hcaptcha\.com/1/api\.js")

    def randomHash(self, br: Browser, link: DownloadLink) -> None:
        value = hashlib.md5(f"{link.getPluginPatternMatcher()}{int(time.time() * 1000)}".encode()).hexdigest()
        base = self.getBaseURL()
        br.setCookie(urllib.parse.urlsplit(base).hostname, "randHash", value)
        self.setAjaxHeaders(br)
        br.postPage(base + "/ajax/randHash.php", "randHash=" + value)

    @staticmethod
    def setAjaxHeaders(br: Browser) -> Browser:
        br.getHeaders().put("Accept", "*/*")
        br.getHeaders().put("X-Requested-With", "XMLHttpRequest")
        return br

    def handleErrors(self, br: Browser, post_captcha: bool, last_resort: bool) -> None:
        html = br.toString()
        if post_captcha:
            if br.containsHTML(r"You don't have an entry ticket\. Please refresh the page to get a new one"):
                raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE,
                                      "You don't have an entry ticket. Please refresh the page to get a new one.",
                                      2 * 60 * 1000)
            if br.containsHTML("File doesn't exist"):
                raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        start = html.lstrip("﻿").lower()
        if start.startswith("to continue this download please"):
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE,
                                  "To continue this download please purchase premium or turn off your VPN.", 60 * 60 * 1000)
        if start.startswith("you can't use free download with a vpn"):
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE,
                                  "You can't use free download with a VPN / proxy turned on", 60 * 60 * 1000)
        if br.containsHTML("This file is available with premium key only|This file is available with Premium only"):
            link = self.getDownloadLink()
            if link is not None:
                link.setProperty(PROPERTY_PREMIUM_REQUIRED, True)
            raise AccountRequiredException()
        if br.containsHTML("Free downloading is not possible"):
            minutes = br.getRegex(r"You have to wait (\d+) minutes to download").getMatch(0)
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, "Free downloading is not possible",
                                  int(minutes) * 60 * 1001 if minutes else 60 * 60 * 1000)
        if start.startswith("free download is currently unavailable due to overloading in the server"):
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE,
                                  "Free download Overloaded, will try again later", 5 * 60 * 1000)
        if br.containsHTML(r">\s*Your ip (has|is) been blocked, if you think it is mistake contact us"):
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, "Your ip is blocked", 30 * 60 * 1000)
        if last_resort:
            if 0 < len(html) <= 100:
                raise PluginException(LinkStatus.ERROR_FATAL, "Website error: " + html)
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT)

    def handleDownloadErrors(self, br: Browser, last_chance: bool) -> None:
        br.followConnection()
        err = "ERROR: Wrong IP. If you are using proxy, please turn it off / Or buy premium key to remove the limitation"
        if br.containsHTML(quote(err)):
            raise PluginException(LinkStatus.ERROR_FATAL, err)
        if br.containsHTML(r">\s*This download exceeds the daily download limit\. You can purchase"):
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE,
                                  "You do not have enough traffic left to start this download.")
        if last_chance:
            if br.getHttpConnection().getResponseCode() == 404:
                raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
            if br.containsHTML("ERROR: link expired. Please unlock the file again"):
                raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error 'link expired'", 2 * 60 * 1000)
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT)
