"""Port of jd.plugins.hoster.FreedlInk (XFileSharingProBasic with site-specific changes).

Source: JDownloader SVN, FreedlInk.java (revision 53890). Ported: domains
(frdl.to and frdl.is are dead), ``download_free=1`` in the download1/download2
forms, the ``FREE1`` form (``F1`` is an ad for premium) with
``adblock_detected=0``, the wait time from the page's JavaScript, ``/404.html``
as offline page, the 5 digit image captcha. Added: the domains frdl.hk and
frdl.by. Not ported: accounts/premium.
"""

from __future__ import annotations

from typing import Optional

from ...runtime.browser import Browser
from ...runtime.form import Form
from ...runtime.link import DownloadLink
from ...runtime.regex import Regex
from ..templates.xfilesharingprobasic import XFileSharingProBasic, build_annotation_url

#: frdl.hk and frdl.by are not in JD yet: 2026-12 frdl.io redirects there
DOMAINS = ("freedl.ink", "frdl.to", "frdl.io", "frdl.is", "frdl.my", "frdl.hk", "frdl.by")


class FreedlInk(XFileSharingProBasic):
    HOST = DOMAINS[0]
    NAMES = DOMAINS
    PATTERNS = (build_annotation_url(DOMAINS),)
    JD_CLASS = "FreedlInk"
    JD_REVISION = 53890
    OVERRIDES = {
        "isResumeable": True,
        "getMaxChunks": 1,
        "getMaxSimultaneousFreeAnonymousDownloads": -1,
        "getDeadDomains": ["frdl.to", "frdl.is"],
    }

    def findFormDownload1Free(self, br: Browser) -> Optional[Form]:
        form = super().findFormDownload1Free(br)
        if form is not None:
            form.put("download_free", "1")
        return form

    def findFormDownload2Free(self, br: Browser) -> Optional[Form]:
        form = br.getFormbyProperty("name", "FREE1")  # "F1" is an ad for premium, "FREE1" is the right one
        if form is not None:
            adblock = form.getInputField("adblock_detected")
            if adblock is not None and not adblock.getValue():
                adblock.setValue("0")
        else:
            form = super().findFormDownload2Free(br)
            if form is None:
                return None
        form.put("download_free", "1")
        return form

    def regexWaittime(self, html: str) -> Optional[str]:
        return Regex(html, r"seconds\.html\(\s*(\d+)\s*\)").getMatch(0) \
            or Regex(html, r"var sec = (\d+);").getMatch(0) \
            or super().regexWaittime(html)

    def isOffline(self, link: DownloadLink, br: Browser) -> bool:
        return "/404.html" in (br.getURL() or "").lower() or super().isOffline(link, br)

    def getCaptchaCode(self, method: str, captcha_url: str, link: Optional[DownloadLink] = None) -> str:
        # JD: numeric captcha with exactly 5 digits (own captcha method id)
        return super().getCaptchaCode("Enter the 5 digits", captcha_url, link)
