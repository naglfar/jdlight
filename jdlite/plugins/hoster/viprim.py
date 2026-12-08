"""Port of jd.plugins.hoster.ViprIm (XFileSharingProBasic image hoster).

Source: JDownloader SVN, ViprIm.java (revision 50475). Ported: the custom URL
pattern (any subdomain, direct image / thumbnail URLs ``/i/<n>/<id>`` and
``/th/<n>/<id>``), the global request interval limit of one second, image
hoster mode, unlimited simultaneous downloads, one chunk.

Not from JD: direct image / thumbnail URLs are checked and downloaded via the
file page ``https://vipr.im/<id>`` (JD requests them as they are, which gives
the thumbnail or a 404), so the full-size image and its real name are used.
The file name is read from ``class="pic ..."`` (JD's ``class="pic"`` regex
misses it and costs an extra ``?op=report_file`` request per link).

vipr.im is the image host used by vipergirls.to; the forum thread crawler
(``VipergirlsToBoard``) returns its links.
"""

from __future__ import annotations

import urllib.parse
from typing import List, Optional

from ...runtime.browser import Browser
from ...runtime.link import DownloadLink
from ...runtime.regex import Regex
from ..templates.xfilesharingprobasic import (DEFAULT_PATTERN_PART, PATTERN_IMAGE, XFileSharingProBasic,
                                              build_hosts_pattern_part)

DOMAINS = ("vipr.im",)


class ViprIm(XFileSharingProBasic):
    HOST = DOMAINS[0]
    NAMES = DOMAINS
    PATTERNS = (r"https?://(?:\w+\.)?" + build_hosts_pattern_part(DOMAINS)
                + "(" + DEFAULT_PATTERN_PART + r"|/(?:th|i)/\d+/[a-z0-9]{12})",)
    JD_CLASS = "ViprIm"
    JD_REVISION = 50475
    OVERRIDES = {
        "isResumeable": True,
        "getMaxChunks": 1,
        "getMaxSimultaneousFreeAnonymousDownloads": -1,
        "isImagehoster": True,
        # 2020-11-24: https://vipr.im/?op=checkfiles is broken serverside
        "supports_availablecheck_alt": False,
    }

    def createNewBrowserInstance(self) -> Browser:
        # JD: init() -> Browser.setRequestIntervalLimitGlobal(getHost(), true, 1000)
        Browser.setRequestIntervalLimitGlobal(self.getHost(), True, 1000)
        return super().createNewBrowserInstance()

    def getContentURL(self, link: DownloadLink) -> str:
        m = PATTERN_IMAGE.search(urllib.parse.urlsplit(link.getPluginPatternMatcher()).path)
        if m:
            return f"https://{self.getHost()}/{m.group(1)}"
        return super().getContentURL(link)

    @staticmethod
    def _regex_pic_alt(html: str) -> Optional[str]:
        return Regex(html, r'<img[^>]*class="pic(?:\s[^"]*)?"[^>]*alt="([^<>"]+)"').getMatch(0)

    def regexImagehosterFilename(self, br: Browser) -> Optional[str]:
        return self._regex_pic_alt(br.toString()) or super().regexImagehosterFilename(br)

    def scanInfo(self, html: str, file_info: List[Optional[str]]) -> List[Optional[str]]:
        super().scanInfo(html, file_info)
        if not file_info[0]:
            file_info[0] = self._regex_pic_alt(html)
        return file_info
