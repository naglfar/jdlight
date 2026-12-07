"""Port of jd.plugins.decrypter.GoFileIoCrawler (folder links).

Source: JDownloader SVN, GoFileIoCrawler.java (revision 53159). Ported: the
``/contents/<id>`` API with guest token and ``X-Website-Token``, password
protected folders (asks for the password, sends its SHA-256), sub folders
(crawled recursively as their own packages), single file results, errors.

Differences: JD keeps the nested folder path for sub folders; here every
folder becomes a package named after the folder.
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.parse
from typing import List, Optional

from ...runtime.browser import Browser
from ...runtime.errors import AccountRequiredException, LinkStatus, PluginException
from ...runtime.link import DownloadLink, FilePackage
from ...runtime.plugin import CryptedLink, PluginForDecrypt
from ...runtime.regex import Regex
from ..hoster.gofile import PROPERTY_PARENT_FOLDER_SHORT_ID, USER_AGENT, GofileIo

#: secret part of the X-Website-Token (JD: generateWT)
WT_SALT = "9844d94d963d30"


def generateWT(token: Optional[str], now: Optional[float] = None) -> Optional[str]:
    if token is None:
        return None
    block = int(now if now is not None else time.time()) // 14400
    return hashlib.sha256(f"{USER_AGENT}::::{token}::{block}::{WT_SALT}".encode()).hexdigest()


class GoFileIoCrawler(PluginForDecrypt):
    HOST = "gofile.io"
    NAMES = ("gofile.io",)
    # (?!…): the file links this crawler creates are handled by the hoster plugin
    PATTERNS = (r"https?://(?:www\.)?gofile\.io/(?!\S*#file=)(?:#download#|\?c=|d/)([A-Za-z0-9\-]+)",)
    JD_CLASS = "GoFileIoCrawler"
    JD_REVISION = 53159

    def createNewBrowserInstance(self) -> Browser:
        br = super().createNewBrowserInstance()
        br.getHeaders().put("User-Agent", USER_AGENT)
        br.setFollowRedirects(True)
        return br

    def decryptIt(self, param: CryptedLink) -> List[DownloadLink]:
        return self.crawlFolder(param.getCryptedUrl(), None)

    def crawlFolder(self, url: str, password: Optional[str]) -> List[DownloadLink]:
        site, api = GofileIo.SITE, GofileIo.API_BASE
        brc = self.br.cloneBrowser()
        token = GofileIo.getAndSetToken(self, brc)
        folder_id = Regex(url, r"(?:#download#|\?c=|/d/)([A-Za-z0-9\-]+)").getMatch(0)
        if not folder_id:
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        query = {"contentId": folder_id}
        pass_code = password
        password_required = False
        attempt = 0
        while True:
            if password_required or pass_code is not None:
                if attempt > 0 or pass_code is None:
                    pass_code = self.getUserInput("Password?")
                    if not pass_code:
                        break
                query["password"] = hashlib.sha256(pass_code.encode()).hexdigest()
            req = brc.createGetRequest(f"{api}/contents/{folder_id}?{urllib.parse.urlencode(query)}")
            req.getHeaders().put("Authorization", f"Bearer {token}")
            req.getHeaders().put("X-Website-Token", generateWT(token))
            req.getHeaders().put("Origin", site)
            req.getHeaders().put("Referer", site)
            response = json.loads(GofileIo.getPage(self, brc, req))
            data = response.get("data") or {}
            status = (data.get("passwordStatus") or "").lower()
            if status in ("passwordrequired", "passwordwrong"):
                password_required, pass_code = True, None
                attempt += 1
                if attempt >= 3:
                    break
                continue
            password_required = False
            break
        if password_required:
            raise PluginException(LinkStatus.ERROR_FATAL, "Wrong password")
        if response.get("status") != "ok":
            if response.get("status") == "error-notPremium":
                raise AccountRequiredException("Premium account required to access this link")
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        if data.get("canAccess") is not True:
            raise AccountRequiredException("Private link")
        children = dict(data.get("children") or {})
        if data.get("type") == "file":
            single = True
            children[data.get("id")] = data
        elif data.get("type") == "folder":
            single = False
        else:
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, f"Unknown type {data.get('type')}")
        if not children:
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND, "Empty folder")
        short_id = data.get("code")
        files: List[DownloadLink] = []
        folders: List[DownloadLink] = []
        for child_id, entry in children.items():
            kind = (entry.get("type") or "").lower()
            if kind == "file":
                file_id = folder_id if single else child_id
                link = self.createDownloadlink(f"https://{self.HOST}/?c={folder_id}#file={file_id}")
                GofileIo.parseFileInfo(link, entry)
                if short_id:
                    link.setProperty(PROPERTY_PARENT_FOLDER_SHORT_ID, short_id)
                link.setAvailable(True)
                files.append(link)
            elif kind == "folder":
                folders.append(self.createDownloadlink(f"https://{self.HOST}/d/{entry.get('code')}"))
            else:
                self.logger.warning("Unsupported resource type: %s", kind)
        name = None if single else data.get("name")
        loose = len(files) == 1 and not folders
        fp = FilePackage(name or folder_id)
        if data.get("description"):
            fp.setComment(data["description"])
        for result in files + folders:
            if pass_code is not None:
                result.setDownloadPassword(pass_code)
            if loose:
                if data.get("description"):
                    result.setComment(data["description"])
            else:
                result._setFilePackage(fp)
        return files + folders
