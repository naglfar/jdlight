"""Port of jd.plugins.decrypter.MediafireComFolder.

Source: JDownloader SVN, MediafireComFolder.java (revision 52758). Ported:
all the URL forms that carry a file ID (``/download/``, ``/?id``, ``quickkey=``,
``download.php?``, direct ``downloadNN.mediafire.com`` links, …) become
``/file/<id>`` links for the hoster plugin; folders (``/folder/<key>``, old
share keys, comma-separated lists) are listed via API ``folder/get_info.php``
and ``folder/get_content.php`` with pagination; sub folders are crawled again.

Differences: JD keeps the nested folder path for sub folders; here every
folder becomes a package named after the folder.
"""

from __future__ import annotations

import urllib.parse
from typing import List, Optional

from ...runtime.browser import Browser
from ...runtime.errors import LinkStatus, PluginException
from ...runtime.link import DownloadLink, FilePackage
from ...runtime.plugin import CryptedLink, PluginForDecrypt
from ...runtime.regex import Regex
from ..hoster.mediafire import (HOST_PATTERN, PROPERTY_DIRECTURL, PROPERTY_FILE_ID, PROTOCOL_AND_SUBDOMAINS,
                                TYPE_DIRECT, MediafireCom)

CONTENT_ID = "[a-z0-9]+"


def isFolderID(content_id: str) -> bool:
    return Regex(content_id, r"^[A-Za-z0-9]{13}$").matches()


def getFileIDFromURL(url: str) -> Optional[str]:
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    if query.get("quickkey"):
        return query["quickkey"][0]
    for pattern in (rf"(?i)/(?:download|file|file_premium|listen|watch|view)/({CONTENT_ID})",
                    rf"(?i)/download\.php\?({CONTENT_ID})", rf"(?i)/i\?({CONTENT_ID})",
                    rf"(?i)https?://[^/]+/\?({CONTENT_ID})"):
        fid = Regex(url, pattern).getMatch(0)
        if fid:
            return fid
    return Regex(url, "(?i)" + TYPE_DIRECT).getMatch(0)


class MediafireComFolder(PluginForDecrypt):
    HOST = "mediafire.com"
    NAMES = ("mediafire.com", "mfi.re")
    # (?!file/): /file/<id> links are handled by the hoster plugin directly
    PATTERNS = (PROTOCOL_AND_SUBDOMAINS + HOST_PATTERN + r"/(?!file/).+|" + TYPE_DIRECT,)
    JD_CLASS = "MediafireComFolder"
    JD_REVISION = 52758

    def createNewBrowserInstance(self) -> Browser:
        br = super().createNewBrowserInstance()
        br.setFollowRedirects(True)
        return br

    def decryptIt(self, param: CryptedLink) -> List[DownloadLink]:
        url = param.getCryptedUrl()
        fid = getFileIDFromURL(url)
        ids = Regex(url, r"https?://[^/]+/\?([a-z0-9,]+)").getMatch(0) \
            or Regex(url, r"/folder/([a-z0-9,]+)(/shared)?").getMatch(0)
        if ids:
            content_ids = ids.split(",")
            if len(content_ids) == 1 and isFolderID(content_ids[0]):
                return self.crawlFolderKey(content_ids[0])
            return [self.createDownloadlink(f"https://www.mediafire.com/folder/{cid}") if isFolderID(cid)
                    else self.createSingleFileDownloadlink(cid, None) for cid in content_ids]
        if fid:
            name = Regex(url, rf"(?i)/(?:download|file|file_premium|listen|watch|view)/{fid}/([^/?#]+)").getMatch(0) \
                or Regex(url, "(?i)" + TYPE_DIRECT).getMatch(1)
            if name:
                name = urllib.parse.unquote_plus(name)
            link = self.createSingleFileDownloadlink(fid, name)
            if Regex(url, "(?i)" + TYPE_DIRECT).matches():
                link.setProperty(PROPERTY_DIRECTURL, url)
            return [link]
        return self.crawlFolder(url)

    def crawlFolder(self, url: str) -> List[DownloadLink]:
        key = Regex(url, rf"(?i)/folder/({CONTENT_ID})").getMatch(0)
        if key is None:
            self.logger.info("Detected old sharekey --> Trying to get corresponding new sharekey")
            self.br.getPage(url)
            con = self.br.getHttpConnection()
            if con is not None and con.getResponseCode() == 404:
                raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
            key = self.br.getRegex(f"sharekey=({CONTENT_ID})").getMatch(0) \
                or self.br.getRegex(rf"afI\s*=\s*\"({CONTENT_ID})\"").getMatch(0)
            if key is None:
                raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        return self.crawlFolderKey(key)

    def crawlFolderKey(self, folder_key: str) -> List[DownloadLink]:
        if not isFolderID(folder_key):
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND, "Invalid folder key")
        hoster = MediafireCom(self.env)
        hoster.br = self.br
        query = {"folder_key": folder_key}
        try:
            info = hoster.apiCommand(None, "folder/get_info.php", query)["folder_info"]
            name = str(info.get("name") or folder_key)
            files_num, folders_num = int(info.get("file_count") or 0), int(info.get("folder_count") or 0)
            if files_num == 0 and folders_num == 0:
                raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND, "Empty folder")
            fp = FilePackage(name)
            if info.get("description"):
                fp.setComment(info["description"])
            ret: List[DownloadLink] = []
            for content_type, key in (("files", "files"), ("folders", "folders")):
                if (files_num if content_type == "files" else folders_num) == 0:
                    continue
                page = 1
                while True:
                    resp = hoster.apiCommand(None, "folder/get_content.php",
                                             dict(query, content_type=content_type, chunk=str(page)))
                    content = resp["folder_content"]
                    for item in content.get(key) or []:
                        if content_type == "files":
                            link = self.createSingleFileDownloadlink(str(item["quickkey"]), item.get("filename"))
                            MediafireCom.parseFileInfo(link, item)
                        else:
                            link = self.createDownloadlink(f"https://www.mediafire.com/folder/{item['folderkey']}")
                        link._setFilePackage(fp)
                        ret.append(link)
                        self.distribute(link)
                    if self.isAbort() or str(content.get("more_chunks", "")).lower() != "yes":
                        break
                    page += 1
            return ret
        except PluginException as e:
            if e.status == LinkStatus.ERROR_FILE_NOT_FOUND and e.message == "Empty folder":
                raise
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND) from None

    def createSingleFileDownloadlink(self, file_id: str, name: Optional[str]) -> DownloadLink:
        url = f"https://www.mediafire.com/file/{file_id}"
        if name:
            url += "/" + urllib.parse.quote(name, safe="")
        link = self.createDownloadlink(url)
        link.setProperty(PROPERTY_FILE_ID, file_id)
        return link
