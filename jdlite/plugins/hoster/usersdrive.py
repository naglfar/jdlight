"""Port of jd.plugins.hoster.UsersdriveCom (XFileSharingProBasic with site-specific changes).

Source: JDownloader SVN, UsersdriveCom.java (revision 46225). Ported:
``adblock_detected=0`` in the captcha form (may increase the download speed
for free users), one simultaneous free download, chunks as allowed by the
template (-2). Not ported: accounts/premium.
"""

from __future__ import annotations

from ...runtime.browser import Browser
from ...runtime.form import Form
from ...runtime.link import DownloadLink
from ..templates.xfilesharingprobasic import XFileSharingProBasic, build_annotation_url

DOMAINS = ("usersdrive.com",)


class UsersdriveCom(XFileSharingProBasic):
    HOST = DOMAINS[0]
    NAMES = DOMAINS
    PATTERNS = (build_annotation_url(DOMAINS),)
    JD_CLASS = "UsersdriveCom"
    JD_REVISION = 46225
    OVERRIDES = {
        "isResumeable": True,
        "getMaxChunks": -2,
        "getMaxSimultaneousFreeAnonymousDownloads": 1,
    }

    def handleCaptcha(self, link: DownloadLink, br: Browser, form: Form) -> None:
        if form is not None and form.hasInputFieldByName("adblock_detected"):
            form.put("adblock_detected", "0")
        super().handleCaptcha(link, br, form)
