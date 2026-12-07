"""Port of jd.plugins.hoster.KatfileCom (XFileSharingProBasic with site-specific changes).

Source: JDownloader SVN, KatfileCom.java (revision 54010). Ported: anonymous
download (JavaScript based download1 "form", device_id on download2, offline
and premium-only detection, wait time in tenths of a second). Not ported:
accounts/premium, favicon.
"""

from __future__ import annotations

import uuid
from typing import Optional

from ...runtime.browser import Browser
from ...runtime.encoding import Encoding
from ...runtime.form import Form, MethodType
from ...runtime.link import DownloadLink
from ...runtime.regex import Regex
from ..templates.xfilesharingprobasic import XFileSharingProBasic, build_annotation_url

DOMAINS = ("katfile.com", "katfile.co", "katfile.biz", "katfile.space", "katfile.ws", "katfile.vip",
           "katfile.online", "katfile.cloud")


class KatfileCom(XFileSharingProBasic):
    HOST = DOMAINS[0]
    NAMES = DOMAINS
    PATTERNS = (build_annotation_url(DOMAINS),)
    JD_CLASS = "KatfileCom"
    JD_REVISION = 54010
    OVERRIDES = {
        "isResumeable": {"free": False, "premium": True, "anonymous": False},
        "getMaxChunks": {"free": 1, "premium": -2, "anonymous": 1},
        # XFSConfigKatfile.getMaxSimultaneousFreeDownloads default
        "getMaxSimultaneousFreeAnonymousDownloads": 1,
        "supportsPreciseExpireDate": [],
    }

    def findFormDownload1Free(self, br: Browser) -> Optional[Form]:
        download1 = super().findFormDownload1Free(br)
        if download1 is not None:
            return download1
        # 2026-08-04: no real <form> any more; parameters live in JS variables and are sent via fetch()
        html = self.getCorrectBR(br)
        file_id = Regex(html, r'var\s+FILE_ID\s*=\s*"([^"]+)"').getMatch(0)
        if file_id is None:
            return None
        fname = Regex(html, r'var\s+FNAME\s*=\s*"([^"]*)"').getMatch(0)
        referer = Regex(html, r'var\s+REFERER\s*=\s*"([^"]*)"').getMatch(0)
        usr_login = Regex(html, r'var\s+USR_LOGIN\s*=\s*"([^"]*)"').getMatch(0)
        form = Form()
        form.setMethod(MethodType.POST)
        form.setAction(br.getURL())
        form.put("op", "download1")
        form.put("usr_login", Encoding.urlEncode(usr_login) if usr_login is not None else "")
        form.put("id", file_id)
        form.put("fname", Encoding.urlEncode(fname) if fname is not None else "")
        form.put("referer", Encoding.urlEncode(referer) if referer is not None else "")
        form.put("method_free", "1")
        return form

    def findFormDownload2Free(self, br: Browser) -> Optional[Form]:
        download2 = super().findFormDownload2Free(br)
        if download2 is not None and download2.getInputFieldByName("device_id") is None:
            # the re-built website expects a random device id (kept in localStorage by the browser)
            download2.put("device_id", str(uuid.uuid4()))
        return download2

    def isOffline(self, link: DownloadLink, br: Browser) -> bool:
        if br.containsHTML(r"/404-remove|>\s*The file expired|>\s*The file was deleted by its owner"):
            return True
        return super().isOffline(link, br)

    def getPremiumOnlyErrorMessage(self, br: Browser) -> Optional[str]:
        if br.containsHTML(r">\s*This file is available for Premium"):
            return "This file is available for Premium"
        if "/?op=registration&redirect=" in (br.getURL() or "").lower():
            return "Account required to download this file"
        return super().getPremiumOnlyErrorMessage(br)

    def regexWaittime(self, html: str) -> Optional[str]:
        wait = Regex(html, r"var estimated_time = (\d+)").getMatch(0)
        if wait is not None:
            # tenths of a second, not seconds
            return str(int(wait) // 10)
        return super().regexWaittime(html)
