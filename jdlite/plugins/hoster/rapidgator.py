"""Port of jd.plugins.hoster.RapidGatorNet (website, anonymous free download).

Source: JDownloader SVN, RapidGatorNet.java. Ported: link check (incl.
hotlinked files), the free download flow (start timer -> server side wait ->
captcha -> download link), solving the captcha during the wait (JD option
"captcha during pre download wait", default on), website error handling.

Not ported yet: accounts/premium (website and API v2), the experimental
IP-based wait time bookkeeping, custom referer, ADSCaptcha (dead).
"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
from typing import ClassVar, Optional

from ...runtime.browser import Browser
from ...runtime.captcha import CaptchaType
from ...runtime.encoding import Encoding
from ...runtime.errors import AccountRequiredException, LinkStatus, PluginException
from ...runtime.form import Form
from ...runtime.link import AvailableStatus, DownloadLink
from ...runtime.plugin import PluginForHost
from ...runtime.regex import Regex, quote

DOMAINS = ("rapidgator.net", "rapidgator.asia", "rg.to")
RECAPTCHA_SITEKEY = "6LcSUAsUAAAAAKBeQQE893pf0Io66-mIeKWPl5yF"
TURNSTILE_SITEKEY = "0x4AAAAAACGwIXkmZ2lsGdCV"

FREE_RECONNECTWAIT_GENERAL_MILLIS = 60 * 60 * 1001
FREE_RECONNECTWAIT_DAILYLIMIT_MILLIS = 3 * 60 * 60 * 1000
FREE_RECONNECTWAIT_BETWEEN_DOWNLOADS_MILLIS = 2 * 60 * 60 * 1000
#: answering the captcha later than this gets the IP banned for an hour
FREE_CAPTCHA_EXPIRE_TIME_SECONDS = 105


class RapidGatorNet(PluginForHost):
    HOST = DOMAINS[0]
    NAMES = DOMAINS
    PATTERNS = (r"https?://(?:www\.)?(?:" + "|".join(quote(d) for d in DOMAINS)
                + r")/file/([a-z0-9]{32}(?:/[^/<>]+\.html)?|\d+(?:/[^/<>]+\.html)?)",)
    JD_CLASS = "RapidGatorNet"
    JD_REVISION = 53890
    #: JD plugin setting "EnableFreeDownloadModeCaptchaDuringPreDownloadWait" (default true)
    CAPTCHA_DURING_WAIT = True
    #: JD plugin setting "EnableResumeFree" (default false)
    RESUME_FREE = False
    #: captcha type of the last free download ("recaptcha" / "turnstile"), JD: PROPERTY_LAST_USED_CAPTCHA_TYPE
    _last_captcha_type: ClassVar[dict] = {}

    def createNewBrowserInstance(self) -> Browser:
        br = super().createNewBrowserInstance()
        br.getHeaders().put("Accept-Charset", "ISO-8859-1,utf-8;q=0.7,*;q=0.3")
        br.getHeaders().put("Accept-Language", "en-US,en;q=0.8")
        br.setCookie(self.HOST, "lang", "en")
        br.setCustomCharset("UTF-8")
        br.setReadTimeout(120 * 1000)
        br.setConnectTimeout(60 * 1000)
        br.setFollowRedirects(True)
        return br

    # ---- url helpers -----------------------------------------------------
    @staticmethod
    def getFID(link: DownloadLink) -> Optional[str]:
        return Regex(link.getPluginPatternMatcher(), r"(?i)/file/([a-z0-9]{32}|\d+)").getMatch(0)

    def getContentURL(self, link: DownloadLink) -> str:
        return f"https://{self.HOST}/file/{self.getFID(link)}"

    def getLinkID(self, link: DownloadLink) -> str:
        fid = self.getFID(link)
        return f"rapidgator.net://{fid}" if fid else link.getLinkID()

    @staticmethod
    def getFallbackFilename(link: DownloadLink) -> Optional[str]:
        name = Regex(link.getPluginPatternMatcher(), r"(?i).+/(.+)\.html$").getMatch(0)
        if name:
            return urllib.parse.unquote(name)
        return RapidGatorNet.getFID(link)

    def getMaxSimultanFreeDownloadNum(self) -> int:
        return 1

    def getMaxChunks(self, account) -> int:
        return 1

    def isResumeable(self, link, account) -> bool:
        if link.getBooleanProperty("hotlink"):
            return True
        return bool(link.getProperty("resumeable", self.RESUME_FREE))

    # ---- link check ------------------------------------------------------
    def requestFileInformation(self, link: DownloadLink) -> AvailableStatus:
        if not link.name:
            link.setName(self.getFallbackFilename(link))
        con = self.br.openGetConnection(self.getContentURL(link))
        try:
            if self.looksLikeDownloadableContent(con):
                # hotlinked by a premium user
                if con.getCompleteContentLength() > 0:
                    link.setVerifiedFileSize(con.getCompleteContentLength())
                if not link.getFinalFileName():
                    name = self.getFileNameFromConnection(con)
                    if name:
                        link.setFinalFileName(name)
                link.setProperty("hotlink", True)
                return AvailableStatus.TRUE
            self.br.followConnection()
        finally:
            con.disconnect()
        self.checkOfflineWebsite(self.br, link, True)
        name = self.br.getRegex(r"Downloading\s*:\s*</strong>\s*<a href=\"\"[^>]*>([^<>\"]+)<").getMatch(0) \
            or self.br.getRegex(r"<title>\s*Download file\s*([^<>\"]+)</title>").getMatch(0)
        if name:
            link.setFinalFileName(Encoding.htmlDecode(name).strip())
        size = self.br.getRegex(r"File size:\s*<strong>([^<>\"]+)</strong>").getMatch(0)
        if size:
            link.setDownloadSize(self.parseSize(size))
        md5 = self.br.getRegex(r">\s*MD5\s*:\s*([A-Fa-f0-9]{32})<").getMatch(0)
        if md5:
            link.setMD5Hash(md5)
        return AvailableStatus.TRUE

    # ---- download --------------------------------------------------------
    def handleFree(self, link: DownloadLink) -> None:
        prop = "freelink"
        stored = link.getStringProperty(prop)
        final_url: Optional[str] = None
        if stored:
            final_url = stored
        else:
            dl = self.openDownload(link, self.getContentURL(link), True, 1)
            if self.looksLikeDownloadableContent(dl.getConnection()):
                self._start(link, dl, prop, stored)
                return
            self.dl = None
            self.br.followConnection()
            final_url = self._free_download_url(link)
        try:
            dl = self.openDownload(link, final_url, self.isResumeable(link, None), self.getMaxChunks(None))
            link.setProperty(prop, dl.getConnection().getURL())
            if not self.looksLikeDownloadableContent(dl.getConnection()):
                self.br.followConnection()
                self.handleErrorsWebsite(self.br, link)
                raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Unknown server error")
        except PluginException as e:
            if stored and final_url == stored:
                link.removeProperty(prop)
                raise PluginException(LinkStatus.ERROR_RETRY, "Stored directurl expired?") from e
            raise
        self._start(link, dl, prop, stored)

    def _start(self, link: DownloadLink, dl, prop: str, stored: Optional[str]) -> None:
        if "bytes" not in (dl.getConnection().getHeaderField("Accept-Ranges") or "").lower():
            # resume impossible according to header: disable it for future attempts
            link.setProperty("resumeable", False)
        dl.startDownload()

    def _free_download_url(self, link: DownloadLink) -> str:
        br = self.br
        start_timer_url = br.getRegex(r"var startTimerUrl = '([^']+)';").getMatch(0)
        fid = br.getRegex(r"var fid = (\d+);").getMatch(0)
        secs = br.getRegex(r"var secs = (\d+);").getMatch(0)
        if not (start_timer_url and fid and secs):
            self.handleErrorsWebsite(br, link, extended_offline_check=True)
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT)
        wait_ms = int(secs) * 1000
        br2 = br.cloneBrowser()
        br2.getHeaders().put("X-Requested-With", "XMLHttpRequest")
        br2.getHeaders().put("Accept", "application/json, text/javascript, */*; q=0.01")
        br2.getPage(start_timer_url + "?fid=" + fid)
        resp = self._json(br2)
        if str(resp.get("state", "")).lower() != "started":
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, f"Error in pre download step #1 | state: {resp.get('state')}")
        sid = resp.get("sid")
        if not sid:
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "No sid")

        token: Optional[str] = None
        token_type: Optional[str] = None
        last_type = self._last_captcha_type.get("type")
        if self.CAPTCHA_DURING_WAIT and last_type in ("recaptcha", "turnstile"):
            # JD trick: the site key is known, so the captcha can be solved during the server side wait
            started = time.monotonic()
            if wait_ms > FREE_CAPTCHA_EXPIRE_TIME_SECONDS * 1000:
                self.sleep(wait_ms - FREE_CAPTCHA_EXPIRE_TIME_SECONDS * 1000, link, "Wait time")
            if last_type == "recaptcha":
                token = self.solveWebCaptcha(CaptchaType.RECAPTCHA_V2, RECAPTCHA_SITEKEY, self.getContentURL(link),
                                             FREE_CAPTCHA_EXPIRE_TIME_SECONDS)
            else:
                token = self.solveWebCaptcha(CaptchaType.TURNSTILE, TURNSTILE_SITEKEY, self.getContentURL(link),
                                             FREE_CAPTCHA_EXPIRE_TIME_SECONDS)
            token_type = last_type
            wait_ms -= int((time.monotonic() - started) * 1000)
        if wait_ms + 1000 > 0:
            self.sleep(wait_ms + 1000, link, "Wait time")
        br2.getPage("/download/AjaxGetDownloadLink?sid=" + str(sid))
        resp = self._json(br2)
        if str(resp.get("state", "")).lower() != "done":
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE,
                                  f"Error in pre download step #2 | state: {resp.get('state')} | code: {resp.get('code')}")
        br.getPage("/download/captcha")
        self.handleErrorsWebsite(br, link)
        form = br.getFormbyProperty("id", "captchaform")
        if form is not None:
            for _ in range(5):
                if self._contains_turnstile(br):
                    if token is None or token_type != "turnstile":
                        token = self.solveWebCaptcha(CaptchaType.TURNSTILE, self._site_key(br) or TURNSTILE_SITEKEY,
                                                     br.getURL(), FREE_CAPTCHA_EXPIRE_TIME_SECONDS)
                    self._last_captcha_type["type"] = "turnstile"
                elif self._contains_recaptcha(br):
                    if token is None or token_type != "recaptcha":
                        token = self.solveWebCaptcha(CaptchaType.RECAPTCHA_V2, self._site_key(br) or RECAPTCHA_SITEKEY,
                                                     br.getURL(), FREE_CAPTCHA_EXPIRE_TIME_SECONDS)
                    self._last_captcha_type["type"] = "recaptcha"
                else:
                    self._last_captcha_type.pop("type", None)
                    raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Unknown captcha type")
                form.put("DownloadCaptchaForm[verifyCode]", Encoding.urlEncode(token))
                form.put("g-recaptcha-response", Encoding.urlEncode(token))
                token = token_type = None
                br.submitForm(form)
                if br.getCookie(br.getURL(), "failed_on_captcha") == "1":
                    raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Captcha timeout")
                if br.containsHTML(r"(>\s*Please fix the following input errors|>\s*The verification code is incorrect"
                                   r"|api\.recaptcha\.net/|google\.com/recaptcha/api/)"):
                    form = br.getFormbyProperty("id", "captchaform") or form
                    continue
                break
            else:
                raise PluginException(LinkStatus.ERROR_CAPTCHA)
        final_url = br.getRegex(r"'(https?://[A-Za-z0-9\-_]+\.[^/]+//\?r=download/index&session_id=[A-Za-z0-9]+)'").getMatch(0) \
            or br.getRegex(r"location\.href\s*=\s*'(https?://.*?)'").getMatch(0) \
            or br.getRegex(r"(https?://[^/]+/download/[^<>\"\']+)").getMatch(0)
        if not final_url:
            self.handleErrorsWebsite(br, link)
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "No download URL")
        return final_url

    @staticmethod
    def _json(br: Browser) -> dict:
        try:
            data = json.loads(br.toString())
        except ValueError:
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Unexpected response: " + br.toString()[:120]) from None
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _site_key(br: Browser) -> Optional[str]:
        return br.getRegex(r"data-sitekey\s*=\s*[\"']([^\"']+)").getMatch(0)

    @staticmethod
    def _contains_turnstile(br: Browser) -> bool:
        return br.containsHTML(r"class\s*=\s*\"cf-turnstile\b|challenges\.cloudflare\.com/turnstile")

    @staticmethod
    def _contains_recaptcha(br: Browser) -> bool:
        return br.containsHTML(r"class\s*=\s*\"g-recaptcha\b|google\.com/recaptcha/api\.js|recaptcha/api\.js")

    # ---- errors ----------------------------------------------------------
    def checkOfflineWebsite(self, br: Browser, link: DownloadLink, extended: bool) -> None:
        con = br.getHttpConnection()
        if con is not None and con.getResponseCode() == 404:
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        if br.containsHTML(r">\s*404 File not found"):
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        if extended and (self.getFID(link) or "") not in (br.getURL() or "") and not self.isBuyFile(br):
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)

    @staticmethod
    def isBuyFile(br: Browser) -> bool:
        url = (br.getURL() or "").lower()
        return "/site/pleaselogin" in url or "/subscription/create" in url or br.containsHTML("/wallet/BuyFile/id/")

    def handleErrorsWebsite(self, br: Browser, link: DownloadLink, extended_offline_check: bool = False) -> None:
        html = br.toString()
        error_json = None
        if html.startswith("{"):
            try:
                data = json.loads(html)
                if data.get("success") is False:
                    error_json = str(data.get("error"))
            except ValueError:
                pass
        con = br.getHttpConnection()
        error_header = con.getHeaderField("X-Error") if con is not None else None
        if "unexpected range request" in ((error_header or "") + (error_json or "")).lower():
            if self.isResumeable(link, None):
                link.setProperty("resumeable", False)
                raise PluginException(LinkStatus.ERROR_RETRY, "Resume failed")
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Unknown resume related server error")
        if error_json is not None:
            raise PluginException(LinkStatus.ERROR_FATAL, error_json)
        self.checkOfflineWebsite(br, link, extended_offline_check)
        if br.containsHTML(r"id=\"exceeded_storage\""):
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, "Uploaders' storage is full. Wait until uploader buys more traffic to download this file")
        minutes = br.getRegex(r"Delay between downloads must be not less than (\d+) min[^<]*<").getMatch(0)
        if minutes:
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, "Delay between downloads",
                                  min(FREE_RECONNECTWAIT_BETWEEN_DOWNLOADS_MILLIS, int(minutes) * 60 * 1000))
        if br.containsHTML(r">\s*Error\. Link expired\. You have reached your daily limit of downloads\."):
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, "Link expired, or You've reached your daily limit", FREE_RECONNECTWAIT_DAILYLIMIT_MILLIS)
        if br.containsHTML(r">\s*File is already downloading\s*<"):
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE, "Wait before starting new downloads", 60 * 1000)
        if br.containsHTML(r"File is temporarily not available, please try again later"):
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "File is temporarily not available, please try again later")
        if br.containsHTML(r">\s*File is temporarily unavailable, please try again later\.\s*Maintenance in data center"):
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Maintenance in data center")
        if br.containsHTML(r">\s*You have reached your hourly downloads limit\."):
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, "You've reached your hourly downloads limit", FREE_RECONNECTWAIT_GENERAL_MILLIS)
        if br.containsHTML(r">\s*You have reached your daily downloads limit"):
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, "You've reached your daily downloads limit", FREE_RECONNECTWAIT_GENERAL_MILLIS)
        if br.containsHTML(r"You can`t download more than 1 file at a time in free mode\.\s*<|>\s*Wish to remove the restrictions\?"):
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE,
                                  "You can't download more than one file within a certain time period in free mode", 300 * 1000)
        if br.containsHTML(r">\s*An unexpected error occurred\s*\.?\s*<"):
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "An unexpected error occurred", 15 * 60 * 1000)
        msg = br.getRegex(r"(The files of this publisher \"[^\"<>]+\" can be downloaded only by subscribers\.)").getMatch(0) \
            or br.getRegex(r"\">\s*(Buy for [0-9.]+ USD)").getMatch(0)
        if msg:
            raise AccountRequiredException(msg)
        if self.isBuyFile(br):
            raise AccountRequiredException("The files of this publisher can be downloaded only by subscribers.")
        msg = br.getRegex(r"'(You can download files up to ([\d\.]+ ?(MB|GB)) in free mode)\s*<").getMatch(0)
        if msg:
            raise AccountRequiredException(msg)
        if br.containsHTML(r"This file can be downloaded by premium only\s*</div>"):
            raise AccountRequiredException("This file can be downloaded by premium only")
        code = con.getResponseCode() if con is not None else 200
        if code in (403, 404):
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, f"Server error {code}", 5 * 60 * 1000)
        if code == 416:
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error 416", 10 * 60 * 1000)
