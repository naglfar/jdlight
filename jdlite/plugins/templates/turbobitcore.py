"""Port of org.jdownloader.plugins.components.TurbobitCore ("website V2", anonymous download).

Source: JDownloader SVN, TurbobitCore.java (revision 52763). Both JD subclasses
(TurboBitNet, HitFileNet) use the JSON API of the new website (``app.<domain>/api``),
so only that part is ported: mass link check (``/api/links/check``, size via
``/api/download/info`` on the second check, like JD with "fast link check" on),
the free download (``free/init`` with IP ban delay, reCaptcha v2 or Turnstile,
server side wait, ``prepare``/``start``), the mirror download with MD5 from the
URL, general and API error handling, ``/download/redirect/`` premium links.

Not ported yet: accounts/premium (login, mirrors), the old website (V1, also
disabled in JD), the settings (preferred/custom domain, parallel free downloads;
JD defaults used).
"""

from __future__ import annotations

import json
import random
from typing import ClassVar, Dict, List, Optional

from ...runtime.browser import Browser
from ...runtime.captcha import CaptchaType
from ...runtime.errors import AccountRequiredException, LinkStatus, PluginException
from ...runtime.link import AvailableStatus, DownloadLink
from ...runtime.plugin import PluginForHost
from ...runtime.regex import Regex

TYPE_PREMIUM_REDIRECT_LINKS = r"(?i)(?:https?://[^/]+/)?/?download/redirect/[A-Za-z0-9]+/([a-z0-9]+)"
PROPERTY_CHECKED_ATLEAST_ONETIME = "checked_atleast_onetime"


class TurbobitCore(PluginForHost):
    JD_CLASS: ClassVar[str] = "TurbobitCore"
    JD_REVISION: ClassVar[int] = 52763
    #: TurbobitCoreConfig.isEnableFastLinkcheck default
    FAST_LINKCHECK: ClassVar[bool] = True

    def createNewBrowserInstance(self) -> Browser:
        br = super().createNewBrowserInstance()
        br.setFollowRedirects(True)
        return br

    # ---- subclass hooks --------------------------------------------------
    def downloadurls_need_html_ending(self) -> bool:
        return True

    def minimum_pre_download_waittime_seconds(self) -> int:
        return 60

    def getConfiguredDomain(self) -> str:
        return self.getHost()

    def getDeadDomains(self) -> List[str]:
        return []

    # ---- browser / urls --------------------------------------------------
    def getMainpage(self) -> str:
        return f"https://{self.getConfiguredDomain()}/"

    def getWebsiteV2Base(self) -> str:
        return f"https://app.{self.getConfiguredDomain()}"

    def prepBrowserGeneral(self, br: Browser) -> Browser:
        for header in ("Pragma", "Cache-Control", "Accept-Charset", "Referer"):
            br.getHeaders().remove(header)
        br.getHeaders().put("Accept", "text/html, application/xhtml+xml, */*")
        br.getHeaders().put("Accept-Language", "en-EN")
        br.setCustomCharset("UTF-8")
        for key, value in (("JD", "1"), ("set_user_lang_change", "en"), ("user_lang", "en")):
            br.setCookie(self.getConfiguredDomain(), key, value)
        return br

    def prepBrowserWebsiteV2(self, br: Browser) -> Browser:
        self.prepBrowserGeneral(br)
        br.getHeaders().put("Accept", "application/json, text/plain, */*")
        br.setCookie(self.getConfiguredDomain(), "site_version", "2")
        br.setAllowedResponseCodes(400)
        return br

    def getAGBLink(self) -> str:
        return self.getMainpage() + "rules"

    def getMaxSimultanFreeDownloadNum(self) -> int:
        return 1

    def getFUID(self, link: DownloadLink) -> str:
        url = link.getPluginPatternMatcher()
        fuid = Regex(url, TYPE_PREMIUM_REDIRECT_LINKS).getMatch(0) if Regex(url, TYPE_PREMIUM_REDIRECT_LINKS).matches() \
            else (Regex(url, r"(?i)https?://[^/]+/([A-Za-z0-9]+)(?:/[^/]+)?(?:\.html)?$").getMatch(0)
                  or Regex(url, r"(?i)download/free/([A-Za-z0-9]+)").getMatch(0))
        if not fuid:
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Unable to find file id")
        return fuid

    def getLinkID(self, link: DownloadLink) -> str:
        try:
            return f"{self.getHost()}://{self.getFUID(link)}"
        except PluginException:
            return link.getLinkID()

    def getContentURL(self, link: DownloadLink, domain: Optional[str] = None) -> str:
        domain = domain or self.getConfiguredDomain()
        if domain in self.getDeadDomains():
            domain = self.getHost()
        url = f"https://{domain}/{self.getFUID(link)}"
        return url + ".html" if self.downloadurls_need_html_ending() else url

    def buildExternalDownloadURL(self, link: DownloadLink) -> str:
        return self.getContentURL(link, self.getHost())

    # ---- link check ------------------------------------------------------
    def checkLinks(self, links) -> bool:
        deep: List[DownloadLink] = []
        try:
            return self.checkLinksWebsite_V2(links, deep)
        finally:
            for link in deep:
                self.logger.info("Performing deep linkcheck for: %s", link.getPluginPatternMatcher())
                try:
                    link.setAvailableStatus(self.requestFileInformation_WebsiteV2(link, False))
                except PluginException as e:
                    link.setAvailableStatus(AvailableStatus.FALSE if e.status == LinkStatus.ERROR_FILE_NOT_FOUND
                                            else AvailableStatus.UNCHECKABLE)

    def checkLinksWebsite_V2(self, links, deep: List[DownloadLink]) -> bool:
        brc = self.prepBrowserWebsiteV2(self.createNewBrowserInstance())
        brc.getHeaders().put("X-Requested-With", "XMLHttpRequest")
        try:
            for start in range(0, len(links), 50):
                batch = links[start:start + 50]
                by_id: Dict[str, DownloadLink] = {self.getFUID(l): l for l in batch}
                body = "links=" + "%0A".join(_url_encode(self.getContentURL(l)) for l in batch)
                brc.postPage(self.getWebsiteV2Base() + "/api/links/check", body)
                for entry in json.loads(brc.toString()):
                    link = by_id.pop(entry.get("id"), None)
                    if link is None:
                        continue
                    if entry.get("name"):
                        link.setFinalFileName(entry["name"])
                    status = entry.get("status")
                    if status == "active":
                        link.setAvailable(True)
                        checked_before = link.getBooleanProperty(PROPERTY_CHECKED_ATLEAST_ONETIME)
                        if link.getKnownDownloadSize() < 0 and (checked_before or not self.FAST_LINKCHECK):
                            deep.append(link)
                        link.setProperty(PROPERTY_CHECKED_ATLEAST_ONETIME, True)
                    elif status == "inactive":
                        link.setAvailable(False)
                    else:
                        link.setAvailableStatus(AvailableStatus.UNCHECKED)
                for link in by_id.values():
                    link.setAvailableStatus(AvailableStatus.UNCHECKED)
                    self.logger.warning("Unable to check link: %s", link.getPluginPatternMatcher())
        except Exception as e:  # noqa: BLE001 - like JD: "not checked"
            self.logger.info("Link check failed: %s", e)
            return False
        return True

    def requestFileInformation(self, link: DownloadLink) -> AvailableStatus:
        self.checkLinks([link])
        if not link.isAvailabilityStatusChecked():
            return AvailableStatus.UNCHECKED
        if not link.isAvailable():
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        return AvailableStatus.TRUE

    def requestFileInformation_WebsiteV2(self, link: DownloadLink, is_download: bool) -> AvailableStatus:
        fid = self.getFUID(link)
        brc = self.prepBrowserWebsiteV2(self.br.cloneBrowser())
        brc.postPageRaw(self.getWebsiteV2Base() + "/api/download/info",
                        json.dumps({"fileId": fid, "referrer": None, "site": None, "shortDomain": ""}),
                        "application/json")
        entries = self.checkErrorsWebsiteV2(brc, link)
        file = entries["file"]
        size = int(file["size"])
        link.setFinalFileName(str(file["name"]))
        link.setVerifiedFileSize(size)
        if is_download:
            if entries.get("premiumOnlyDownload") is True:
                raise AccountRequiredException("Only downloadable for premium users")
            free_size = entries.get("freeDownloadSize")
            if free_size is not None and size > int(free_size):
                raise AccountRequiredException(
                    f"Limit reached for free download of this file (only {int(free_size)} bytes free traffic left "
                    "for this file). You can download this file using a premium account.")
        return AvailableStatus.TRUE

    # ---- download --------------------------------------------------------
    def handleFree(self, link: DownloadLink) -> None:
        if Regex(link.getPluginPatternMatcher(), TYPE_PREMIUM_REDIRECT_LINKS).matches():
            if self.initSingleDownload(link, link.getPluginPatternMatcher(), premium_link=True):
                self.dl.startDownload()
                return
            self.logger.info("Download of pre given directurl failed --> Attempting normal free download")
        fid = self.getFUID(link)
        brc = self.prepBrowserWebsiteV2(self.br.cloneBrowser())
        self.requestFileInformation_WebsiteV2(link, True)
        api = self.getWebsiteV2Base() + "/api"
        self._post_json(brc, api + "/download/free/init", {"fileId": fid})
        freedl = self.checkErrorsWebsiteV2(brc, link)
        ban = freedl.get("ipBan")
        if ban:
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, "IP ban", int(ban["delay"]) * 1000)
        brc.getPage(api + "/captcha")
        captcha = self.checkErrorsWebsiteV2(brc, link)
        driver = str(captcha.get("driver", ""))
        site_url = self.buildExternalDownloadURL(link)
        if driver.lower().startswith("recaptcha"):
            token = self.solveWebCaptcha(CaptchaType.RECAPTCHA_V2, str(captcha["publicKey"]), site_url)
        elif driver.lower().startswith("turnstile"):
            token = self.solveWebCaptcha(CaptchaType.TURNSTILE, str(captcha["publicKey"]), site_url)
        else:
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, f"Unsupported captcha: {driver}")
        if not token:
            raise PluginException(LinkStatus.ERROR_CAPTCHA)
        brc.postPageRaw(api + "/download/free/captcha",
                        '{"fileId":%s,"captchaResponse":%s,"captchaIndex":%s}'
                        % (json.dumps(fid), json.dumps(token), captcha.get("index")), "application/json")
        delay = self.checkErrorsWebsiteV2(brc, link)
        self.sleep(int(delay["delay"]) * 1000, link)
        self._post_json(brc, api + "/download/free/prepare", {"fileId": fid})
        self.checkErrorsWebsiteV2(brc, link)
        brc.getHeaders().put("Referer", f"https://new.{self.getHost()}/download/started/{fid}")
        self._post_json(brc, api + "/download/free/start", {"fileId": fid})
        download = self.checkErrorsWebsiteV2(brc, link)
        mirrors = [str(download["downloadUrl"]).replace("%", "%25")]
        self.initMirrorDownload(link, mirrors)
        self.dl.startDownload()

    @staticmethod
    def _post_json(br: Browser, url: str, data: dict) -> None:
        br.postPageRaw(url, json.dumps(data, separators=(",", ":")), "application/json")

    def initMirrorDownload(self, link: DownloadLink, mirrors: List[str]) -> None:
        unique = list(dict.fromkeys(mirrors))
        random.shuffle(unique)
        for i, url in enumerate(unique):
            self.logger.info("Trying mirror %d/%d: %s", i + 1, len(unique), url)
            try:
                if self.initSingleDownload(link, url):
                    return
            except PluginException:
                if i == len(unique) - 1:
                    raise
                self.logger.info("Skipping broken mirror: %s", url)
        raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Failed to find final downloadlink")

    def initSingleDownload(self, link: DownloadLink, url: str, premium_link: bool = False) -> bool:
        br = self.br
        br.setCurrentURL(None)
        br.getHeaders().put("Referer", "")
        dl = self.openDownload(link, url, True, 0 if premium_link else 1)
        con = dl.getConnection()
        ok = False
        try:
            if "/error/download/ip" in con.getURL():
                br.followConnection()
                raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE,
                                      "You cannot download this file with your current IP", 60 * 60 * 1000)
            if con.getResponseCode() in (403, 404):
                br.followConnection()
                raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, f"Server error {con.getResponseCode()}")
            if not self.looksLikeDownloadableContent(con):
                br.followConnection()
                self.handleGeneralErrors(br)
                raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE,
                                      "Final downloadlink did not lead to downloadable content")
            if con.getLongContentLength() == 0:
                raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error, server sends empty file",
                                      5 * 60 * 1000)
            md5 = Regex(con.getURL(), r"(?i)md5=([a-f0-9]{32})").getMatch(0)
            if md5:
                link.setMD5Hash(md5)
            ok = True
            return True
        finally:
            if not ok:
                con.disconnect()
                self.dl = None

    def handleGeneralErrors(self, br: Browser) -> None:
        if br.containsHTML("Try to download it once again after"):
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error 'Try again later'", 20 * 60 * 1000)
        if br.containsHTML(r">\s*Ссылка просрочена\. Пожалуйста получите"):
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error 'link expired'", 5 * 60 * 1000)
        if br.containsHTML(r"Our service is currently unavailable in your country\."):
            raise PluginException(LinkStatus.ERROR_FATAL, f"{self.getHost()} is currently unavailable in your country!")
        if br.containsHTML(r">\s*Your IP exceeded the max\.? number of files that can be downloaded"):
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE,
                                  "Your IP exceeded the max number of files that can be downloaded", 5 * 60 * 1000)

    def checkErrorsWebsiteV2(self, br: Browser, link: Optional[DownloadLink]) -> dict:
        try:
            obj = json.loads(br.toString())
        except ValueError:
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Invalid API response", 60_000) from None
        if isinstance(obj, list):
            if obj:
                raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Unexpected API response")
            return {}
        if not isinstance(obj, dict):
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Unexpected API response")
        error_key, message = obj.get("error_name"), obj.get("message")
        if error_key is None and message is None:
            return obj
        localized = None
        if isinstance(obj.get("data"), dict):
            for value in obj["data"].values():
                if isinstance(value, list) and value:
                    localized = localized or value[0]
        if error_key is not None:
            if error_key.lower() == "invalid_captcha":
                raise PluginException(LinkStatus.ERROR_CAPTCHA)
            if error_key.lower() == "file_is_not_available_for_download":
                raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
            raise PluginException(LinkStatus.ERROR_FATAL, localized or error_key)
        if str(message).lower() == "file size is greater than allowed":
            raise AccountRequiredException(message)
        raise PluginException(LinkStatus.ERROR_FATAL, localized or message)


def _url_encode(value: str) -> str:
    import urllib.parse

    return urllib.parse.quote(value, safe="")
