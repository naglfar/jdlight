"""Port of jd.plugins.hoster.GoogleDrive (website mode, anonymous download).

Source: JDownloader SVN, GoogleDrive.java (revision 53450). JD only uses the
official Drive API when the user enters an API key (default: none), so the
website mode is ported: quick link check (``POST /uc?export=download`` JSON:
name, size, direct URL, infected / download restricted / quota exceeded), the
file overview page as fallback (name, size, Google Document detection, image
preview URL), the download with the "can't scan for viruses" confirmation for
large files, Google Documents as export (JD default format: zip), resource keys,
quota / rate limit / private file / blocked-by-Google errors.

Not ported yet: accounts (cookie login), the API mode, video stream downloads
(JD default: original file; stream only as fallback when the owner disabled
downloads), choosing the export format of documents via the web API.
"""

from __future__ import annotations

import json
import mimetypes
import time
import urllib.parse
from typing import ClassVar, Optional

from ...runtime.browser import Browser
from ...runtime.encoding import Encoding
from ...runtime.errors import AccountRequiredException, LinkStatus, PluginException
from ...runtime.form import Form, MethodType
from ...runtime.link import AvailableStatus, DownloadLink
from ...runtime.plugin import PluginForHost
from ...runtime.regex import Regex, quote

DOMAINS = ("drive.google.com", "docs.google.com", "drive.usercontent.google.com")
_HOSTS = "(?:" + "|".join(quote(d) for d in DOMAINS) + ")"

PATTERN_GDOC = r"(?i)/document/d/([a-zA-Z0-9\-_]+).*"
PATTERN_FILE = r"(?i)/file/d/([a-zA-Z0-9\-_]+).*"
PATTERN_FILE_OLD = r"(?i)/(?:leaf|open)\?([^<>\"/]+)\?id=([A-Za-z0-9-_]+).*"
PATTERN_FILE_DOWNLOAD_PAGE = r"(?i)/(?:u/\d+/)?uc(?:\?|.*?&)id=([A-Za-z0-9-_]+).*"
PATTERN_DRIVE_USERCONTENT_DOWNLOAD = r"(?i)/download\?id=([A-Za-z0-9-_]+).*"
PATTERN_VIDEO_STREAM = r"(?i)/get_player\?docid=([A-Za-z0-9-_]+)"

PROPERTY_GOOGLE_DOCUMENT = "IS_GOOGLE_DOCUMENT"
PROPERTY_GOOGLE_DOCUMENT_FILE_EXTENSION = "GOOGLE_DOCUMENT_FILE_EXTENSION"
PROPERTY_FORCED_FINAL_DOWNLOADURL = "FORCED_FINAL_DOWNLOADURL"
PROPERTY_CAN_DOWNLOAD = "CAN_DOWNLOAD"
PROPERTY_IS_INFECTED = "is_infected"
PROPERTY_TIMESTAMP_QUOTA_REACHED_ANONYMOUS = "TIMESTAMP_QUOTA_REACHED_ANONYMOUS"
PROPERTY_DIRECTURL = "directurl"
PROPERTY_REAL_FILE_ID = "real_file_id"
PROPERTY_DIRECTURL_DRIVE_VIEWER = "directurl_drive_viewer"
PROPERTY_CACHED_FILENAME = "cached_filename"
PROPERTY_CACHED_LAST_DISPOSITION_STATUS = "cached_last_disposition_status"
PROPERTY_TMP_ALLOW_OBTAIN_MORE_INFORMATION = "tmp_allow_obtain_more_information"
PROPERTY_TMP_FILENAME_FROM_QUICK_LINKCHECK = "tmp_filename_from_quick_linkcheck"
PROPERTY_FILE_OWNER = "owner"
DISPOSITION_STATUS_QUOTA_EXCEEDED = "QUOTA_EXCEEDED"
#: GoogleConfig.getWaitOnQuotaReachedMinutes default
QUOTA_REACHED_WAIT_MS = 60 * 60 * 1000
RATE_LIMIT_WAIT_MS = 5 * 60 * 1000
#: GoogleConfig export format defaults (document / presentation / spreadsheet: ZIP)
DOCUMENT_EXPORT_EXT = "zip"


def looksLikeImageFile(name: Optional[str]) -> bool:
    return bool(name) and Regex(name, r"(?i)\.(jpe?g|png|gif|bmp|webp|tiff?)$").patternFind()


def setGoogleDocStatus(link: DownloadLink, is_doc: bool) -> None:
    if is_doc:
        link.setProperty(PROPERTY_GOOGLE_DOCUMENT, True)
    elif Regex(link.getPluginPatternMatcher(), PATTERN_GDOC).patternFind():
        link.setProperty(PROPERTY_GOOGLE_DOCUMENT, False)


def isGoogleDocument(link: DownloadLink) -> bool:
    cached = link.getProperty(PROPERTY_GOOGLE_DOCUMENT)
    if cached is not None:
        return bool(cached)
    return Regex(link.getPluginPatternMatcher(), PATTERN_GDOC).patternFind()


def setFilename(plugin, link: DownloadLink, looks_like_doc: Optional[bool], name: str, final: bool) -> None:
    if isGoogleDocument(link) or looks_like_doc:
        ext = link.getStringProperty(PROPERTY_GOOGLE_DOCUMENT_FILE_EXTENSION) or DOCUMENT_EXPORT_EXT
        name = plugin.applyFilenameExtension(name, "." + ext.lstrip("."))
    if final:
        link.setFinalFileName(name)
    else:
        link.setName(name)
    link.setProperty(PROPERTY_CACHED_FILENAME, name)


def parseFileInfoWebsiteWebAPI(plugin, link: DownloadLink, entries: dict) -> None:
    """JD parseFileInfoAPIAndWebsiteWebAPI for the website (v2beta) JSON scheme."""
    name = str(entries.get("title") or "")
    try:
        size = int(entries.get("fileSize", -1))
    except (TypeError, ValueError):
        size = -1
    owners = entries.get("ownerNames") or []
    if owners:
        link.setProperty(PROPERTY_FILE_OWNER, owners[0])
    mime = entries.get("mimeType") or ""
    shortcut = entries.get("shortcutDetails")
    if shortcut:
        mime = shortcut.get("targetMimeType") or mime
    doc_type = Regex(mime, r"(?i)application/vnd\.google-apps\.(.+)").getMatch(0)
    if doc_type is not None:
        setGoogleDocStatus(link, True)
        exports = {}
        for url in (entries.get("exportLinks") or {}).values():
            fmt = (urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("exportFormat") or [None])[0]
            if fmt:
                exports[fmt.lower()] = url
        for ext in (DOCUMENT_EXPORT_EXT, "pdf", "odt", "ods", "txt"):
            if ext in exports:
                link.setProperty(PROPERTY_FORCED_FINAL_DOWNLOADURL, exports[ext])
                link.setProperty(PROPERTY_GOOGLE_DOCUMENT_FILE_EXTENSION, ext)
                break
        setFilename(plugin, link, True, name, True)
    else:
        setGoogleDocStatus(link, False)
        if mime and not plugin.getFileNameExtensionFromString(name):
            ext = mimetypes.guess_extension(mime)
            if ext:
                name += ext
        setFilename(plugin, link, False, name, True)
    if size > -1:
        link.setVerifiedFileSize(size)
    if entries.get("md5Checksum"):
        link.setMD5Hash(entries["md5Checksum"])
    if entries.get("sha256Checksum"):
        link.setSha256Hash(entries["sha256Checksum"])
    if entries.get("description"):
        link.setComment(entries["description"])
    can_download = (entries.get("capabilities") or {}).get("canDownload")
    if can_download is not None:
        link.setProperty(PROPERTY_CAN_DOWNLOAD, bool(can_download))
    link.setAvailable(True)


class GoogleDrive(PluginForHost):
    HOST = DOMAINS[0]
    NAMES = DOMAINS
    PATTERNS = (r"https?://" + _HOSTS + r"/(?:(?:leaf|open)\?([^<>\"/]+)?id=[A-Za-z0-9\-_]+.*"
                r"|(?:u/\d+/)?uc(?:\?|.*?&)id=[A-Za-z0-9\-_]+.*|download\?id=[A-Za-z0-9\-_]+.*"
                r"|(?:a/[a-zA-z0-9\.]+/)?(?:file|document)/d/[A-Za-z0-9\-_]+.*)"
                r"|https?://video\.google\.com/get_player\?docid=[A-Za-z0-9\-_]+",)
    JD_CLASS = "GoogleDrive"
    JD_REVISION = 53450
    #: tests point these at a local server
    DRIVE_BASE: ClassVar[str] = "https://drive.google.com"
    DOCS_BASE: ClassVar[str] = "https://docs.google.com"

    def createNewBrowserInstance(self) -> Browser:
        return self.prepBrowser(super().createNewBrowserInstance())

    @staticmethod
    def prepBrowser(br: Browser) -> Browser:
        br.getHeaders().put("Accept-Language", "en-gb, en;q=0.9")
        br.setCustomCharset("utf-8")
        br.setFollowRedirects(True)
        br.setAllowedResponseCodes(429)
        return br

    def getAGBLink(self) -> str:
        return "https://www.google.com/intl/en/policies/terms/"

    def siteSupportedNames(self):
        return ["drive.google.com", "docs.google.com", "googledrive"]

    def isResumeable(self, link, account) -> bool:
        return not isGoogleDocument(link)

    def getMaxChunks(self, account) -> int:
        link = self.getDownloadLink()
        return 1 if link is not None and isGoogleDocument(link) else -6

    # ---- ids -------------------------------------------------------------
    @staticmethod
    def findFileID(url: Optional[str]) -> Optional[str]:
        if not url:
            return None
        for pattern in (PATTERN_GDOC, PATTERN_FILE):
            fid = Regex(url, pattern).getMatch(0)
            if fid:
                return fid
        fid = Regex(url, PATTERN_FILE_OLD).getMatch(1)
        if fid:
            return fid
        for pattern in (PATTERN_FILE_DOWNLOAD_PAGE, PATTERN_DRIVE_USERCONTENT_DOWNLOAD, PATTERN_VIDEO_STREAM):
            fid = Regex(url, pattern).getMatch(0)
            if fid:
                return fid
        return None

    def getFID(self, link: DownloadLink) -> Optional[str]:
        return link.getStringProperty(PROPERTY_REAL_FILE_ID) or self.findFileID(link.getPluginPatternMatcher())

    def getLinkID(self, link: DownloadLink) -> str:
        fid = self.getFID(link)
        return f"{self.HOST}://{fid}" if fid else link.getLinkID()

    @staticmethod
    def getFileResourceKey(link: DownloadLink) -> Optional[str]:
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(link.getPluginPatternMatcher()).query)
        return (query.get("resourcekey") or [None])[0]

    def getFileViewURL(self, link: DownloadLink) -> str:
        url = f"{self.DRIVE_BASE}/file/d/{self.getFID(link)}/view"
        key = self.getFileResourceKey(link)
        return url + (f"?resourcekey={key}" if key else "")

    def constructFileDirectDownloadUrl(self, link: DownloadLink) -> str:
        url = f"{self.DRIVE_BASE}/uc?id={self.getFID(link)}&export=download"
        key = self.getFileResourceKey(link)
        return url + (f"&resourcekey={key}" if key else "")

    def getGoogleDocumentDirecturl(self, link: DownloadLink) -> str:
        return link.getStringProperty(PROPERTY_FORCED_FINAL_DOWNLOADURL) or \
            f"{self.DOCS_BASE}/feeds/download/documents/export/Export?id={self.getFID(link)}&exportFormat={DOCUMENT_EXPORT_EXT}"

    # ---- cached conditions -----------------------------------------------
    @staticmethod
    def canDownloadOfficially(link: DownloadLink) -> bool:
        return link.getBooleanProperty(PROPERTY_CAN_DOWNLOAD, True)

    @staticmethod
    def isCachedDownloadQuotaReached(link: DownloadLink) -> bool:
        return time.time() * 1000 - link.getLongProperty(PROPERTY_TIMESTAMP_QUOTA_REACHED_ANONYMOUS, 0) < 10 * 60 * 1000

    # ---- link check ------------------------------------------------------
    def requestFileInformation(self, link: DownloadLink) -> AvailableStatus:
        fid = self.getFID(link)
        if fid is None:
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Unable to find file id")
        if not link.getName() or link.getName() == link.host:
            setFilename(self, link, None, fid, False)
        link.removeProperty(PROPERTY_DIRECTURL)
        deeper_offline_check = False
        try:
            try:
                status = self.handleLinkcheckQuick(self.br, link)
                if status == AvailableStatus.TRUE:
                    eligible = link.hasProperty(PROPERTY_TMP_ALLOW_OBTAIN_MORE_INFORMATION)
                    done_before = link.getFinalFileName() is not None or isGoogleDocument(link) \
                        or link.getVerifiedFileSize() > 0
                    if looksLikeImageFile(link.getName()) and not self.canDownloadOfficially(link):
                        self.logger.info("Looking for more information about this un-downloadable image")
                    elif done_before or not eligible:
                        return status
            except PluginException as e:
                if e.status != LinkStatus.ERROR_FILE_NOT_FOUND:
                    raise
                self.logger.info("Looks like that file is offline -> double-checking as it could also be a private file")
                deeper_offline_check = True
            self.handleLinkcheckFileOverview(self.br, link, deeper_offline_check)
        except AccountRequiredException:
            if self.env.is_download:
                raise
            return AvailableStatus.TRUE
        finally:
            link.removeProperty(PROPERTY_TMP_ALLOW_OBTAIN_MORE_INFORMATION)
        return AvailableStatus.TRUE

    def handleLinkcheckQuick(self, br: Browser, link: DownloadLink) -> AvailableStatus:
        for prop in (PROPERTY_DIRECTURL, PROPERTY_CAN_DOWNLOAD, PROPERTY_IS_INFECTED,
                     PROPERTY_CACHED_LAST_DISPOSITION_STATUS, PROPERTY_TIMESTAMP_QUOTA_REACHED_ANONYMOUS):
            link.removeProperty(prop)
        link.setProperty(PROPERTY_TMP_ALLOW_OBTAIN_MORE_INFORMATION, True)
        br.getHeaders().put("X-Drive-First-Party", "DriveViewer")
        query = {"id": self.getFID(link)}
        key = self.getFileResourceKey(link)
        if key:
            query["resourcekey"] = key
        query.update(authuser="0", export="download")
        try:
            br.postPage(f"{self.DRIVE_BASE}/uc?{urllib.parse.urlencode(query)}", "")
        finally:
            br.getHeaders().remove("X-Drive-First-Party")
        code = br.getHttpConnection().getResponseCode()
        if code == 403:
            self.errorAccountRequiredOrPrivateFile()
        if code == 404:
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        raw = br.getRegex(r"^.*?(\{.+\})\s*$").getMatch(0)
        if raw is None:
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Unexpected quick link check response")
        entries = json.loads(raw)
        name = entries.get("fileName")
        link.setProperty(PROPERTY_TMP_FILENAME_FROM_QUICK_LINKCHECK, name)
        size = entries.get("sizeBytes")
        if size is not None:
            if int(size) == 0:
                # Google Documents have no size
                if name:
                    setFilename(self, link, True, name, False)
                return AvailableStatus.TRUE
            link.setVerifiedFileSize(int(size))
        if name:
            setFilename(self, link, None, name, True)
        elif link.getStringProperty(PROPERTY_CACHED_FILENAME):
            setFilename(self, link, None, link.getStringProperty(PROPERTY_CACHED_FILENAME), False)
        if str(entries.get("scanResult", "")).upper() == "ERROR":
            disposition = str(entries.get("disposition", ""))
            link.setProperty(PROPERTY_CACHED_LAST_DISPOSITION_STATUS, disposition)
            if disposition.upper() == "FILE_INFECTED_NOT_OWNER":
                link.setProperty(PROPERTY_IS_INFECTED, True)
            elif disposition.upper() == "DOWNLOAD_RESTRICTED":
                link.setProperty(PROPERTY_CAN_DOWNLOAD, False)
            elif disposition.upper() == DISPOSITION_STATUS_QUOTA_EXCEEDED:
                link.setProperty(PROPERTY_TIMESTAMP_QUOTA_REACHED_ANONYMOUS, int(time.time() * 1000))
            else:
                raise PluginException(LinkStatus.ERROR_FATAL, disposition)
            return AvailableStatus.TRUE
        link.setProperty(PROPERTY_DIRECTURL, entries.get("downloadUrl"))
        link.removeProperty(PROPERTY_TMP_ALLOW_OBTAIN_MORE_INFORMATION)
        return AvailableStatus.TRUE

    def handleLinkcheckFileOverview(self, br: Browser, link: DownloadLink, special_offline_check: bool) -> None:
        br.getPage(self.getFileViewURL(link))
        code = br.getHttpConnection().getResponseCode()
        if code == 404 or br.containsHTML(r"<p class=\"error\-caption\"[^>]*>\s*Sorry, we are unable to retrieve this document"):
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        fid = self.getFID(link)
        if special_offline_check and code == 403 and not br.containsHTML(quote(fid)):
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        fid_now = self.findFileID(br.getURL())
        if fid_now and fid_now != fid:
            link.setProperty(PROPERTY_REAL_FILE_ID, fid_now)
        self.handleErrorsWebsite(br, link)
        name = br.getRegex(r"'id'\s*:\s*'" + quote(fid) + r"'\s*,\s*'title'\s*:\s*'(.*?)'").getMatch(0) \
            or br.getRegex(r"'title'\s*:\s*'([^<>\"\']+)'").getMatch(0) \
            or br.getRegex(r"<title>([^<]+) - Google Drive\s*</title>").getMatch(0) \
            or br.getRegex(r"<meta property=\"og:title\" content=\"([^\"]+)\"").getMatch(0)
        official_download = br.containsHTML(r"6export\\u003ddownload|export=download")
        looks_like_doc = br.containsHTML(r"\"docs-dm\":\s*\"application/vnd\.")
        setGoogleDocStatus(link, looks_like_doc and not official_download)
        if name:
            quick = link.getStringProperty(PROPERTY_TMP_FILENAME_FROM_QUICK_LINKCHECK)
            name = quick or Encoding.unicodeDecode(name).strip()
            setFilename(self, link, isGoogleDocument(link), Encoding.htmlDecode(name), True)
        size = br.getRegex(quote(fid) + r"/view\"[^\]]*\s*,\s*\"(\d+)\"\s*\]").getMatch(0) \
            or br.getRegex(r"\"sizeInBytes\"\s*:\s*(\d+),").getMatch(0)
        if size and int(size) > 0:
            link.setDownloadSize(int(size))
        if looksLikeImageFile(link.getName()):
            viewer = br.getRegex(r"\"(https?://[^/\"]+/([^\"]*/)?drive-viewer/[^\"]+)").getMatch(0)
            if viewer:
                viewer = json.loads(f'"{viewer}"') if "\\u" in viewer else viewer
                viewer = Regex(viewer, r"^(.*?)(?:=s\d+[^&\?]+|=w\d+-h\d+[^&\?]+)?$").getMatch(0)
                link.setProperty(PROPERTY_DIRECTURL_DRIVE_VIEWER, viewer)

    # ---- download --------------------------------------------------------
    def handleFree(self, link: DownloadLink) -> None:
        self.requestFileInformation(link)
        directurl = None
        non_original = False
        if not self.canDownloadOfficially(link) and looksLikeImageFile(link.getName()) \
                and link.hasProperty(PROPERTY_DIRECTURL_DRIVE_VIEWER):
            directurl = link.getStringProperty(PROPERTY_DIRECTURL_DRIVE_VIEWER)
            non_original = True
        elif isGoogleDocument(link):
            directurl = self.getGoogleDocumentDirecturl(link)
            non_original = True
        if directurl is None:
            self.checkForCachedUnDownloadableConditions(link)
            directurl = link.getStringProperty(PROPERTY_DIRECTURL) or self.constructFileDirectDownloadUrl(link)
        br = self.br
        dl = self.openDownload(link, directurl, self.isResumeable(link, None), self.getMaxChunks(None))
        if not self.looksLikeDownloadableContent(dl.getConnection()):
            br.followConnection()
            form = self.findConfirmDownloadurlForm(br)
            if form is None:
                self.downloadFailedLastResortErrorhandling(link, dl)
            dl = self.openDownload(link, br.createFormRequest(form), self.isResumeable(link, None), self.getMaxChunks(None))
            if not self.looksLikeDownloadableContent(dl.getConnection()):
                br.followConnection()
                self.downloadFailedLastResortErrorhandling(link, dl)
        link.removeProperty(PROPERTY_TIMESTAMP_QUOTA_REACHED_ANONYMOUS)
        if link.getFinalFileName() is None:
            name = self.getFileNameFromConnection(dl.getConnection())
            if name:
                link.setFinalFileName(name)
                link.setProperty(PROPERTY_CACHED_FILENAME, name)
        if non_original:
            # exported documents / previews: size and hashes of the original do not apply
            size = link.getVerifiedFileSize()
            if size > 0:
                link.setVerifiedFileSize(-1)
                link.setDownloadSize(size)
            link.setMD5Hash(None)
            link.setSha256Hash(None)
        dl.startDownload()

    @staticmethod
    def findConfirmDownloadurlForm(br: Browser) -> Optional[Form]:
        url = br.getRegex(r"\"([^\"]*?/uc[^\"]+export=download[^<>\"]*?confirm=[^<>\"]+)\"").getMatch(0)
        if url is None:
            for href in br.getRegex(r"(?:href|action)\s*=\s*\"([^\"]+)\"").getColumn(0):
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(Encoding.htmlDecode(href)).query)
                if "export" in query and "confirm" in query:
                    url = href
                    break
        if url is not None:
            form = Form()
            form.setMethod(MethodType.GET)
            form.setAction(urllib.parse.urljoin(br.getURL() or "", Encoding.htmlDecode(url)))
            return form
        return br.getFormbyProperty("id", "downloadForm") or br.getFormbyProperty("id", "download-form")

    def checkForCachedUnDownloadableConditions(self, link: DownloadLink) -> None:
        if link.getBooleanProperty(PROPERTY_IS_INFECTED):
            self.errorFileInfected()
        if not self.canDownloadOfficially(link):
            raise PluginException(LinkStatus.ERROR_FATAL, "Download disabled by file owner!")
        if self.isCachedDownloadQuotaReached(link):
            self.errorDownloadQuotaReachedWebsite(link)

    def downloadFailedLastResortErrorhandling(self, link: DownloadLink, dl) -> None:
        br = self.br
        if "application/json" in (br.getHttpConnection().getContentType() or ""):
            try:
                error = json.loads(br.toString()).get("error") or {}
            except ValueError:
                error = {}
            if error:
                raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, str(error.get("message")), 5 * 60 * 1000)
        self.handleErrorsWebsite(br, link)
        if dl is not None and dl.getConnection().getResponseCode() == 416:
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server error 416", 5 * 60 * 1000)
        if isGoogleDocument(link):
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE,
                                  "This Google Document is not downloadable or not available in desired format")
        if not self.canDownloadOfficially(link):
            raise PluginException(LinkStatus.ERROR_FATAL, "Download disabled by file owner!")
        raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Unknown error: File download failed")

    # ---- errors ----------------------------------------------------------
    def handleErrorsWebsite(self, br: Browser, link: DownloadLink) -> None:
        code = br.getHttpConnection().getResponseCode()
        if code == 429:
            if br.containsHTML(r"class=\"g-recaptcha\"|data-sitekey"):
                raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE,
                                      "Rate limited - captcha required but not implemented yet", RATE_LIMIT_WAIT_MS)
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Rate limited", RATE_LIMIT_WAIT_MS)
        if code == 403 and br.containsHTML(r"(?i)but your computer or network may be sending automated queries"):
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, "Blocked by Google", 5 * 60 * 1000)
        if br.containsHTML(r">\s*Sorry, this file is infected with a virus"):
            link.setProperty(PROPERTY_IS_INFECTED, True)
            self.errorFileInfected()
        if self.isQuotaReachedWebsiteFile(br, link):
            self.errorDownloadQuotaReachedWebsite(link)
        host = urllib.parse.urlsplit(br.getURL() or "").hostname or ""
        if host == "accounts.google.com" or code == 401 or code == 403:
            self.errorAccountRequiredOrPrivateFile()

    @staticmethod
    def isQuotaReachedWebsiteFile(br: Browser, link: DownloadLink) -> bool:
        if br.containsHTML(r"(?i)error\-subcaption\">Too many users have viewed or downloaded this file recently\. "
                           r"Please try accessing the file again later\.|<title>Google Drive – (Quota|Cuota|Kuota|La quota|Quote)"):
            return True
        return br.containsHTML(r"class=\"uc\-error\-caption\"") and \
            link.getStringProperty(PROPERTY_CACHED_LAST_DISPOSITION_STATUS) == DISPOSITION_STATUS_QUOTA_EXCEEDED

    @staticmethod
    def errorAccountRequiredOrPrivateFile() -> None:
        raise AccountRequiredException("Private file")

    @staticmethod
    def errorFileInfected() -> None:
        raise PluginException(LinkStatus.ERROR_FATAL, "File is virus infected. Only file owner can download this file.")

    @staticmethod
    def errorDownloadQuotaReachedWebsite(link: DownloadLink) -> None:
        link.setProperty(PROPERTY_TIMESTAMP_QUOTA_REACHED_ANONYMOUS, int(time.time() * 1000))
        raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE,
                              "Download quota reached: Try later or add Google account and retry", QUOTA_REACHED_WAIT_MS)
