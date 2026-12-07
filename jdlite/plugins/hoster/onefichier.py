"""Port of jd.plugins.hoster.OneFichierCom (website, anonymous download).

Source: JDownloader SVN, OneFichierCom.java (revision 53997). Ported: link
check via ``/check_links.pl`` (name, size, private/ACL), the free website flow
(stored direct URL, hotlinks, download form with password, "Click here to
download" link), the website error handling (wait between downloads, no free
slots, IP locks, maintenance, access control).

Not ported yet: accounts (API key and website login), CDN credits, the API
link check, the settings (JD defaults used: SSL mode "auto", no instant retry
on "no free slots", 15 minutes wait then).
"""

from __future__ import annotations

from typing import ClassVar, Optional

from ...runtime.browser import Browser
from ...runtime.encoding import Encoding
from ...runtime.errors import AccountRequiredException, LinkStatus, PluginException
from ...runtime.link import AvailableStatus, DownloadLink
from ...runtime.plugin import PluginForHost
from ...runtime.regex import Regex, quote

DOMAINS = ("1fichier.com", "alterupload.com", "cjoint.net", "desfichiers.net", "desfichiers.com", "dfichiers.com",
           "megadl.fr", "mesfichiers.org", "piecejointe.net", "pjointe.com", "tenvoi.com", "dl4free.com")
PROPERTY_HOTLINK = "hotlink"
PROPERTY_ACL_ACCESS_CONTROL_LIMIT = "acl_access_control_limit"
PROPERTY_DIRECTURL = "freeLink"
NO_FREE_SLOTS_WAIT_MINUTES = 15

IP_BLOCKED_PATTERNS = (
    r"/>\s*Téléchargements en cours",
    r"En téléchargement standard, vous ne pouvez télécharger qu\'un seul fichier",
    r">\s*veuillez patienter avant de télécharger un autre fichier",
    r">\s*You already downloading (some|a) file",
    r">\s*You can download only one file at a time",
    r">\s*Please wait a few seconds before downloading new ones",
    r">\s*You must wait for another download",
    r"Without premium status, you can download only one file at a time",
    r"Without Premium, you can only download one file at a time",
    r"Without Premium, you must wait between downloads",
    r"Warning ! Without subscription, you can only download one file at|<span style=\"color:red\">Warning\s*!\s*</span>"
    r"\s*<br/>Without subscription, you can only download one file at a time\.\.\.",
    r"<[^>]*>\s*Warning\s*!?\s*</[^>]*>\s*(?:<[^>]*>)?\s*Without subscription, you can only download one file at a time",
    r">\s*Votre adresse IP ouvre trop de connexions vers le serveur",
)


class OneFichierCom(PluginForHost):
    HOST = DOMAINS[0]
    NAMES = DOMAINS
    PATTERNS = (r"https?://(?:www\.)?(?:" + "|".join(quote(d) for d in DOMAINS) + r")/\?([a-z0-9]{5,20})",)
    JD_CLASS = "OneFichierCom"
    JD_REVISION = 53997
    #: link check endpoint (tests point it at a local server)
    CHECK_URL: ClassVar[str] = "https://1fichier.com/check_links.pl"

    def createNewBrowserInstance(self) -> Browser:
        br = super().createNewBrowserInstance()
        br.setFollowRedirects(True)
        return self.prepareBrowserWebsite(br)

    @staticmethod
    def prepareBrowserWebsite(br: Browser) -> Browser:
        br.setConnectTimeout(3 * 60 * 1000)
        br.setReadTimeout(3 * 60 * 1000)
        br.getHeaders().put("Accept", "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8")
        br.getHeaders().put("Accept-Language", "en-us,en;q=0.5")
        br.setCustomCharset("utf-8")
        br.setCookie("1fichier.com", "LG", "en")
        return br

    def getAGBLink(self) -> str:
        return "https://www.1fichier.com/en/cgu.html"

    def getMaxSimultanFreeDownloadNum(self) -> int:
        return 1

    def isResumeable(self, link, account) -> bool:
        return True

    def getMaxChunks(self, account) -> int:
        link = self.getDownloadLink()
        return -3 if link is not None and link.hasProperty(PROPERTY_HOTLINK) else 1

    def getFID(self, link: DownloadLink) -> Optional[str]:
        return Regex(link.getPluginPatternMatcher(), self.PATTERNS[0]).getMatch(0)

    def getLinkID(self, link: DownloadLink) -> str:
        fid = self.getFID(link)
        return f"{self.HOST}://{fid}" if fid else link.getLinkID()

    def getContentURL(self, link: DownloadLink) -> str:
        fid = self.getFID(link)
        if not fid:
            return link.getPluginPatternMatcher()
        host = Regex(link.getPluginPatternMatcher(), r"https?://(?:www\.)?([^/]+)").getMatch(0)
        return f"https://{host}/?{fid}"

    def getContentURLWebsite(self, link: DownloadLink) -> str:
        url = self.getContentURL(link)
        return url + "&lg=en" if "?" in url and "&" not in url else url

    # ---- link check ------------------------------------------------------
    def requestFileInformation(self, link: DownloadLink) -> AvailableStatus:
        if not link.getName():
            link.setName(self.getFID(link))
        if not self.checkLinks([link]):
            return AvailableStatus.UNCHECKED
        if not link.isAvailable():
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        return AvailableStatus.TRUE

    def checkLinks(self, links) -> bool:
        br = self.br.cloneBrowser()
        try:
            for start in range(0, len(links), 100):
                batch = links[start:start + 100]
                body = "&".join("links[]=" + Encoding.urlEncode(self.getContentURL(l)) for l in batch)
                br.postPageRaw(self.CHECK_URL, body)
                for link in batch:
                    fid = self.getFID(link)
                    if not link.getName():
                        link.setName(fid)
                    # JD compiles this with MULTILINE only: the match must stay on one line
                    line = Regex(br.toString(), "(" + quote(fid) + "[^\\r\\n]+)").getMatch(0)
                    if line is None:
                        self.logger.warning("Failed to find fileID information for fileID: %s", fid)
                        link.setAvailable(False)
                        continue
                    props = line.split(";")
                    if len(props) == 3:
                        link.removeProperty(PROPERTY_ACL_ACCESS_CONTROL_LIMIT)
                        link.setAvailable(True)
                        link.setFinalFileName(Encoding.htmlDecode(props[1]))
                        link.setVerifiedFileSize(int(props[2]))
                    elif len(props) == 4:
                        status = props[3].strip().upper()
                        if status in ("NOT FOUND", "BAD LINK"):
                            link.setAvailable(False)
                        elif status == "PRIVATE":
                            link.setAvailable(True)
                            link.setProperty(PROPERTY_ACL_ACCESS_CONTROL_LIMIT, True)
                        else:
                            self.logger.warning("Found unknown error_status: %s", status)
                    else:
                        self.logger.warning("Linkchecker is broken!")
                        return False
        except Exception as e:  # noqa: BLE001 - like JD: "not checked"
            self.logger.info("Link check failed: %s", e)
            return False
        return True

    # ---- download --------------------------------------------------------
    def handleFree(self, link: DownloadLink) -> None:
        br = self.br
        stored = link.getStringProperty(PROPERTY_DIRECTURL)
        if stored:
            self.logger.info("Attempting to download stored directurl: %s", stored)
            dl = self.openDownload(link, stored, True, self.getMaxChunks(None))
            if self.looksLikeDownloadableContent(dl.getConnection()):
                dl.startDownload()
                return
            self.logger.info("Stored directurl is invalid")
            br.followConnection()
            link.removeProperty(PROPERTY_DIRECTURL)
        content_url = self.getContentURLWebsite(link)
        dl = self.openDownload(link, content_url, True, self.getMaxChunks(None))
        if self.looksLikeDownloadableContent(dl.getConnection()):
            self.logger.info("Link is hotlink")
            link.setProperty(PROPERTY_DIRECTURL, dl.getConnection().getURL())
            link.setProperty(PROPERTY_HOTLINK, True)
            dl.startDownload()
            return
        link.removeProperty(PROPERTY_HOTLINK)
        br.followConnection()
        if br.getHttpConnection().getResponseCode() == 404:
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        self.errorHandlingWebsite(link, br)
        form = br.getForm(0)
        if form is None:
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Download form not found")
        pass_code = link.getDownloadPassword()
        if self.isPasswordProtectedFileWebsite(br):
            self.logger.info("Handling password protected link...")
            link.setPasswordProtected(True)
            if pass_code is None:
                pass_code = self.getUserInput("Password?", link)
            form.put("pass", Encoding.urlEncode(pass_code or ""))
        form.remove("save")
        form.put("did", "1")
        dl = self.openDownload(link, br.createFormRequest(form), True, self.getMaxChunks(None))
        if self.looksLikeDownloadableContent(dl.getConnection()):
            link.setProperty(PROPERTY_DIRECTURL, dl.getConnection().getURL())
            if link.isPasswordProtected():
                link.setDownloadPassword(pass_code)
            dl.startDownload()
            return
        br.followConnection()
        if self.isPasswordProtectedFileWebsite(br):
            if pass_code is None:
                raise PluginException(LinkStatus.ERROR_FATAL,
                                      "Website states 'Wrong download password' but password hasn't been sent before")
            link.setDownloadPassword(None)
            raise PluginException(LinkStatus.ERROR_RETRY, "Wrong password entered")
        if link.isPasswordProtected():
            link.setDownloadPassword(pass_code)
        if self.isErrorNoFreeSlots(br):
            self.errorNoFreeSlots()
        dllink = br.getRegex(r"<a href=\"([^\"]+)\"[^>]*>\s*(?:Click here to|Start your) download").getMatch(0) \
            or br.getRegex(r"align:middle\">\s+<a href=(\"|')(https?://[a-zA-Z0-9_\-]+\.(1fichier|desfichiers)\.com/"
                           r"[a-zA-Z0-9]+.*?)\1").getMatch(1)
        if dllink is None:
            self.errorHandlingWebsite(link, br)
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT)
        dl = self.openDownload(link, dllink, True, self.getMaxChunks(None))
        if not self.looksLikeDownloadableContent(dl.getConnection()):
            self.logger.warning("The final dllink seems not to be a file!")
            br.followConnection()
            self.errorHandlingWebsite(link, br)
            if link.hasProperty(PROPERTY_ACL_ACCESS_CONTROL_LIMIT):
                raise PluginException(LinkStatus.ERROR_FATAL, "Access to this file has been restricted")
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT)
        link.setProperty(PROPERTY_DIRECTURL, dllink)
        dl.startDownload()

    def isPasswordProtectedFileWebsite(self, br: Browser) -> bool:
        form = br.getFormbyKey("pass")
        action = form.getAction(br.getURL()) if form is not None else None
        return action is not None and self.canHandle(action)

    @staticmethod
    def isErrorNoFreeSlots(br: Browser) -> bool:
        return br.containsHTML(r">\s*Free downloads are limited|>\s*Free download is temporarily limited due to high demand"
                               r"|>\s*all free guest slots are currently in use|>\s*all free download slots are currently in use")

    @staticmethod
    def errorNoFreeSlots() -> None:
        raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE,
                              "Free download is temporarily limited. Buy premium, try a free account or try again later.",
                              NO_FREE_SLOTS_WAIT_MINUTES * 60 * 1000)

    def errorHandlingWebsite(self, link: DownloadLink, br: Browser) -> None:
        code = br.getHttpConnection().getResponseCode()
        if br.containsHTML(r">\s*File not found"):
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        if br.containsHTML(r">\s*Software error:?\s*<"):
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error 'Software error'", 10 * 60 * 1000)
        if br.containsHTML(r">\s*Connexion à la base de données impossible<|>Can\'t connect DB") or "/?c=DB" in (br.getURL() or ""):
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Internal database error", 5 * 60 * 1000)
        if br.containsHTML("not possible to free unregistered users"):
            raise AccountRequiredException()
        if br.containsHTML("Your account will be unlock"):
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, "IP blocked for security reasons", 60 * 60 * 1000)
        if br.containsHTML(r">\s*Access to this file is protected|>\s*This file is protected"):
            if br.containsHTML(r">\s*The owner of this file has reserved access to the subscribers of our services"):
                raise AccountRequiredException("The owner of this file has reserved access to the subscribers of our services")
            link.setProperty(PROPERTY_ACL_ACCESS_CONTROL_LIMIT, True)
            raise PluginException(LinkStatus.ERROR_FATAL, "Access to this file has been restricted")
        if br.containsHTML(r">\s*Your requests are too fast"):
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE, "Rate limit reached", 30 * 1000)
        if code == 403:
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error 403", 15 * 60 * 1000)
        if code == 404:
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error 404", 30 * 60 * 1000)
        if code == 503 and br.containsHTML(r">\s*Our services are in maintenance\.\s*Please come back after"):
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE, "Hoster is in maintenance mode!",
                                  20 * 60 * 1000)
        if br.containsHTML(r">?\s*The free offer is intended to") and br.containsHTML(
                r">?\s*You already downloaded for free more than|>\s*It is not designed for intensive or continuous use"
                r"|>\s*These limit"):
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED,
                                  "Unusual usage detected - downloading blocked (reached daily free download limit)",
                                  60 * 60 * 1000)
        if self.isErrorNoFreeSlots(br):
            self.errorNoFreeSlots()
        internal = br.getRegex(r">\s*Internal error\s*(.*?)\s*<br/>\s*Please try again later or contact the support").getMatch(0)
        if internal is not None:
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE,
                                  f"Internal error {internal} - please try again later", 5 * 60 * 1000)
        minutes = br.getRegex(r"you must wait (at least|up to)\s*(\d+)\s*minutes between each downloads").getMatch(1) \
            or br.getRegex(r">\s*You must wait\s*(\d+)\s*minutes").getMatch(0) \
            or br.getRegex(r">\s*Vous devez attendre encore\s*(\d+)\s*minutes").getMatch(0)
        if br.containsHTML(r">\s*IP Locked|>\s*Will be unlocked within 1h\."):
            minutes = "60"
        if minutes is not None or any(br.containsHTML(p) for p in IP_BLOCKED_PATTERNS):
            wait = int(minutes or 5) * 60 * 1000
            status = LinkStatus.ERROR_IP_BLOCKED if wait >= 10 * 60 * 1000 else LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE
            raise PluginException(status, "You must wait between downloads", wait)
