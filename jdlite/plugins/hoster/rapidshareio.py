"""Port of jd.plugins.hoster.RapidshareIo (YetiShareCore).

Source: JDownloader SVN, RapidshareIo.java (revision 47729).
"""

from __future__ import annotations

import urllib.parse
from typing import Optional

from ...runtime.browser import Browser
from ..templates.yetisharecore import YetiShareCore, build_annotation_url

DOMAINS = ("rapidshare.io",)


class RapidshareIo(YetiShareCore):
    HOST = DOMAINS[0]
    NAMES = DOMAINS
    PATTERNS = (build_annotation_url(DOMAINS),)
    JD_CLASS = "RapidshareIo"
    JD_REVISION = 47729
    OVERRIDES = {
        "isResumeable": {"free": True, "premium": True, "anonymous": True},
        "getMaxChunks": {"free": 0, "premium": 0, "anonymous": 0},
        "getMaxSimultanFreeDownloadNum": -1,
    }

    def getContinueLink(self, br: Browser) -> Optional[str]:
        url = super().getContinueLink(br)
        if url:
            # 2022-07-22: real URL can be wrapped, e.g. https://docs.google.com/gview?url=<real downloadurl>
            inner = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("url")
            if inner and "download_token" in inner[0]:
                return inner[0]
        return url
