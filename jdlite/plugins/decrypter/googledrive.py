"""Port of jd.plugins.decrypter.GoogleDriveCrawler (website mode, public folders).

Source: JDownloader SVN, GoogleDriveCrawler.java (revision 52817). Ported:
``open?id=`` redirects, folder URLs (``/drive/folders/``, ``/folder/d/``,
``folderview``), resource keys, the folder page (title, web API key, team drive
id) and the paginated ``clients6.google.com/drive/v2beta/files`` listing with
file info (name, size, hashes, Google Documents, shortcuts); sub folders are
crawled again. Offline, private, empty folders and HTTP 429 are reported.

Not ported yet: the official API mode (needs an API key), private folders via
account. Differences: JD keeps the nested folder path; here every folder
becomes a package named after the folder.
"""

from __future__ import annotations

import json
import urllib.parse
from typing import ClassVar, List, Optional

from ...runtime.browser import Browser
from ...runtime.encoding import Encoding
from ...runtime.errors import AccountRequiredException, LinkStatus, PluginException
from ...runtime.link import DownloadLink, FilePackage
from ...runtime.plugin import CryptedLink, PluginForDecrypt
from ...runtime.regex import Regex
from ..hoster.googledrive import _HOSTS, GoogleDrive, parseFileInfoWebsiteWebAPI

PATTERN_FOLDER_NORMAL = r"(?i)/folder/d/([a-zA-Z0-9\-_]+)"
PATTERN_FOLDERVIEW = r"(?i)/(?:embedded)?folderview\?.+"
PATTERN_FOLDER_CURRENT = r"(?i)/.*/folders/([a-zA-Z0-9\-_]+)(/([a-zA-Z0-9\-_]+))?.*"
PATTERN_REDIRECT = r"(?i)/open\?id=([a-zA-Z0-9\-_]+)"
FIELDS = ("kind,mimeType,id,title,fileSize,description,md5Checksum,sha256Checksum,exportLinks,capabilities(canDownload),"
          "resourceKey,modifiedDate,shortcutDetails(targetId,targetMimeType),ownerNames")


def generateFileURL(file_id: str, resource_key: Optional[str] = None) -> str:
    return f"https://drive.google.com/file/d/{file_id}" + (f"?resourcekey={resource_key}" if resource_key else "")


def generateFolderURL(folder_id: str, resource_key: Optional[str] = None) -> str:
    return f"https://drive.google.com/drive/folders/{folder_id}" + (f"?resourcekey={resource_key}" if resource_key else "")


class GoogleDriveCrawler(PluginForDecrypt):
    HOST = "drive.google.com"
    NAMES = ("drive.google.com", "docs.google.com", "drive.usercontent.google.com")
    PATTERNS = (r"https?://" + _HOSTS + r"(/open\?id=([a-zA-Z0-9\-_]+)|folder/d/([a-zA-Z0-9\-_]+)"
                r"|/(?:embedded)?folderview\?.+|/.*/folders/([a-zA-Z0-9\-_]+)(/([a-zA-Z0-9\-_]+))?.*)",)
    JD_CLASS = "GoogleDriveCrawler"
    JD_REVISION = 52817
    #: tests point these at a local server
    DRIVE_BASE: ClassVar[str] = "https://drive.google.com"
    WEBAPI_BASE_2: ClassVar[str] = "https://clients6.google.com/drive"

    def createNewBrowserInstance(self) -> Browser:
        return GoogleDrive.prepBrowser(super().createNewBrowserInstance())

    @staticmethod
    def findFolderID(url: str) -> Optional[str]:
        fid = Regex(url, PATTERN_FOLDER_NORMAL).getMatch(0)
        if fid:
            return fid
        current = Regex(url, PATTERN_FOLDER_CURRENT)
        if current.patternFind():
            return current.getMatch(2) or current.getMatch(0)
        return Regex(url, r"(?:\?|\&)id=([^\&=]+)").getMatch(0)

    @staticmethod
    def findFolderResourceKey(url: str) -> Optional[str]:
        return (urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("resourcekey") or [None])[0]

    def decryptIt(self, param: CryptedLink) -> List[DownloadLink]:
        url = param.getCryptedUrl().replace("http://", "https://", 1)
        if Regex(url, PATTERN_REDIRECT).patternFind():
            self.br.setFollowRedirects(False)
            self.br.getPage(url)
            target = self.br.getRedirectLocation()
            self.br.setFollowRedirects(True)
            for _ in range(4):
                if target is None:
                    raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
                if GoogleDrive.canHandle(target):
                    return [self.createDownloadlink(target)]
                if not Regex(target, PATTERN_REDIRECT).patternFind() and self.canHandle(target):
                    url = target
                    break
                self.br.setFollowRedirects(False)
                self.br.getPage(target)
                target = self.br.getRedirectLocation()
                self.br.setFollowRedirects(True)
            else:
                raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Too many redirects")
        return self.crawlWebsite(url)

    def crawlWebsite(self, url: str) -> List[DownloadLink]:
        br = self.br
        folder_id = self.findFolderID(url)
        resource_key = self.findFolderResourceKey(url)
        if folder_id is None:
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Unable to find folder id")
        br.getPage(f"{self.DRIVE_BASE}/drive/folders/{folder_id}" + (f"?resourcekey={resource_key}" if resource_key else ""))
        folder_id = self.findFolderID(br.getURL() or "") or folder_id
        code = br.getHttpConnection().getResponseCode()
        if code == 404:
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND, "This folder is offline")
        if "accounts.google.com" in (br.getURL() or "") or code == 403:
            raise AccountRequiredException("This is a private folder")
        if code == 429:
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE, "Error 429 too many requests", 5 * 60 * 1000)
        title = self.getCurrentFolderTitleWebsite(br) or folder_id
        ivd = br.getRegex(r"window\['_DRIVE_ivd'\]\s*=\s*'\[(.*?)';").getMatch(0)
        if ivd is None:
            ivd = Encoding.unicodeDecode(br.getRegex(r"window\['_DRIVE_ivd'\]\s*=\s*'(.*?)';").getMatch(0) or "")
        keys = br.getRegex(r"\"([A-Za-z0-9\-_]{6})([A-Za-z0-9\-_]+)\"\s*,\s*\"\1[A-Za-z0-9\-_]+\"\s*,\s*null").getRow(0)
        if not keys or len(keys) != 2:
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Web API key not found")
        key = keys[0] + keys[1]
        team_drive = Regex(ivd, r",null,\d{10,},\d+,\"([A-Za-z0-9_\-]{10,30})\",null,null").getMatch(0)
        query = {
            "openDrive": "false", "reason": "102", "syncType": "0", "errorRecovery": "false",
            "q": f"trashed = false and '{folder_id}' in parents",
            "fields": f"kind,nextPageToken,incompleteSearch,items({FIELDS})",
            "appDataFilter": "NO_APP_DATA", "spaces": "drive", "maxResults": "50",
            "orderBy": "folder,title_natural asc", "retryCount": "0", "key": key, "supportsTeamDrives": "true",
        }
        if resource_key:
            query["resourcekey"] = resource_key
        if team_drive:
            query.update(includeTeamDriveItems="true", teamDriveId=team_drive, corpora="teamDrive")
        brc = br.cloneBrowser()
        if resource_key:
            brc.getHeaders().put("X-Goog-Drive-Resource-Keys", f"{folder_id}/{resource_key}")
        for header, value in (("Accept", "*/*"), ("Origin", "https://drive.google.com"),
                              ("Referer", "https://drive.google.com/"), ("X-Requested-With", "XMLHttpRequest"),
                              ("X-Javascript-User-Agent", "google-api-javascript-client/1.1.0")):
            brc.getHeaders().put(header, value)
        hoster = GoogleDrive(self.env)
        fp = FilePackage(title)
        ret: List[DownloadLink] = []
        seen = set()
        while True:
            brc.getPage(f"{self.WEBAPI_BASE_2}/v2beta/files?" + urllib.parse.urlencode(query, quote_via=urllib.parse.quote))
            entries = json.loads(brc.toString())
            items = entries.get("items")
            if items is None:
                raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Unexpected folder listing")
            if not items:
                if not ret:
                    raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND, "Empty folder")
                break
            before = len(ret)
            for resource in items:
                link = self.parseResource(hoster, resource, seen)
                if link is not None:
                    link._setFilePackage(fp)
                    ret.append(link)
                    self.distribute(link)
            token = entries.get("nextPageToken")
            if self.isAbort() or not token or len(ret) == before:
                break
            query["pageToken"] = token
            self.sleep(500)
        return ret

    def parseResource(self, hoster: GoogleDrive, resource: dict, seen: set) -> Optional[DownloadLink]:
        mime = resource.get("mimeType")
        shortcut = resource.get("shortcutDetails")
        if shortcut:
            rid, mime = str(shortcut["targetId"]), shortcut.get("targetMimeType")
        else:
            rid = str(resource["id"])
        if rid in seen:
            return None
        seen.add(rid)
        is_folder = str(mime).lower() == "application/vnd.google-apps.folder"
        if str(resource.get("kind", "")).lower() == "drive#file" and not is_folder:
            link = self.createDownloadlink(generateFileURL(rid, resource.get("resourceKey")))
            parseFileInfoWebsiteWebAPI(hoster, link, resource)
            return link
        return self.createDownloadlink(generateFolderURL(rid, resource.get("resourceKey")))

    @staticmethod
    def getCurrentFolderTitleWebsite(br: Browser) -> Optional[str]:
        title = br.getRegex(r"\"title\":\"([^\"]+)\",\"urlPrefix\"").getMatch(0) or br.getRegex(r"<title>([^<]+)</title>").getMatch(0)
        if not title:
            return None
        title = Encoding.htmlDecode(title).strip()
        for suffix in (" - Google Drive", " – Google Drive"):
            if title.endswith(suffix):
                title = title[: -len(suffix)]
        return title or None
