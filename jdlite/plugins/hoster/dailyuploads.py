"""Port of jd.plugins.hoster.DailyuploadsNet (XFileSharingProBasic with site-specific changes).

Source: JDownloader SVN, DailyuploadsNet.java (revision 53165). Ported: domains
(dailyuploads.in is dead), up to 8 simultaneous downloads, one chunk, no file
size from the HTML, ad script URLs (``adskeeper``) are never taken as download
URL. Not ported: accounts/premium.
"""

from __future__ import annotations

import re
from typing import Optional

from ...runtime.browser import Browser
from ...runtime.link import DownloadLink
from ..templates.xfilesharingprobasic import XFileSharingProBasic, build_annotation_url

DOMAINS = ("dailyuploads.net", "dailyuploads.cc", "dailyuploads.im", "dailyuploads.in", "dailyuploads.io")


class DailyuploadsNet(XFileSharingProBasic):
    HOST = DOMAINS[0]
    NAMES = DOMAINS
    PATTERNS = (build_annotation_url(DOMAINS),)
    JD_CLASS = "DailyuploadsNet"
    JD_REVISION = 53165
    OVERRIDES = {
        "isResumeable": True,
        "getMaxChunks": 1,
        "getMaxSimultaneousFreeAnonymousDownloads": 8,
        "getDeadDomains": ["dailyuploads.in"],
        "supports_availablecheck_filesize_html": False,
    }

    def getDllink(self, link: DownloadLink, account, br: Browser, src: str) -> Optional[str]:
        dllink = super().getDllink(link, account, br, src)
        if dllink and re.fullmatch(r"https?://.+adskeeper.+\.\d+\.js", dllink, re.S):
            return None
        return dllink

