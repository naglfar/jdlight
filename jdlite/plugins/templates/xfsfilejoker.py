"""Port of org.jdownloader.plugins.components.XFileSharingProBasicSpecialFilejoker (website mode).

Source: JDownloader SVN, XFileSharingProBasicSpecialFilejoker.java (revision
53969): the XFS variant of filejoker.net and novafile.com. Ported: URL pattern
(``/file/<id>`` and ``/embed-<id>`` links), the internal file ID
(``'aff_file', '<n>'``) as link ID so the same file behind different public
IDs is detected as duplicate, the special download URL regexes, the "Security
Verification" page (hCaptcha / reCaptcha) after page loads and form submits.

Not ported: accounts and the special "ZeusCloudManager" API used for them.
"""

from __future__ import annotations

import re
from typing import List, Optional, Sequence

from ...runtime.browser import Browser
from ...runtime.errors import LinkStatus, PluginException
from ...runtime.form import Form
from ...runtime.link import DownloadLink
from ...runtime.regex import Regex
from .xfilesharingprobasic import XFileSharingProBasic, build_hosts_pattern_part

PROPERTY_INTERNAL_FILE_ID = "internal_file_id"
FILEJOKER_PATTERN_PART = r"/(?:embed-|file/)?[a-z0-9]{12}(?:/[^/]+(?:\.html)?)?"


def build_filejoker_annotation_url(domains: Sequence[str]) -> str:
    return r"https?://(?:www\.)?" + build_hosts_pattern_part(domains) + FILEJOKER_PATTERN_PART


class XFileSharingProBasicSpecialFilejoker(XFileSharingProBasic):
    JD_CLASS = "XFileSharingProBasicSpecialFilejoker"
    JD_REVISION = 53969

    def getLinkID(self, link: DownloadLink) -> str:
        internal = link.getStringProperty(PROPERTY_INTERNAL_FILE_ID)
        if internal:
            return f"{self.getHost()}://{internal}"
        return super().getLinkID(link)

    def buildNormalURLPath(self, link: Optional[DownloadLink], fuid: str) -> str:
        # JD: "/file/..." links must not be altered
        if link is not None and re.match(r"(?i)https?://[^/]+/file/.+", link.getPluginPatternMatcher() or ""):
            return "/file/" + fuid
        return super().buildNormalURLPath(link, fuid)

    def scanInfo(self, html: str, file_info: List[Optional[str]]) -> List[Optional[str]]:
        link = self.getDownloadLink()
        if link is not None and not link.hasProperty(PROPERTY_INTERNAL_FILE_ID):
            internal = Regex(html, r"'aff_file',\s*'(\d+)").getMatch(0)
            if internal:
                link.setProperty(PROPERTY_INTERNAL_FILE_ID, internal)
        return super().scanInfo(html, file_info)

    def getDllink(self, link: DownloadLink, account, br: Browser, src: str) -> Optional[str]:
        return Regex(src, r"\"(https?://f?s\d+[^/]+/[^\"]+)\"").getMatch(0) \
            or Regex(src, r"href\s*=\s*\"(https?://[^<>\"]+)\"\s*class\s*=\s*\"btn btn[^\"]*\"").getMatch(0) \
            or Regex(src, r"\"(https?://[^/]+/[a-z0-9]{50,100}/[^\"]+)\"").getMatch(0) \
            or super().getDllink(link, account, br, src)

    # ---- security verification -------------------------------------------
    def findFormDownload1Free(self, br: Browser) -> Optional[Form]:
        self.handleSecurityVerification(br)
        return super().findFormDownload1Free(br)

    def getPage(self, br: Browser, url: str) -> str:
        html = super().getPage(br, url)
        if self.handleSecurityVerification(br):
            html = self.correctBR(br)
        return html

    def submitForm(self, br: Browser, form: Form) -> str:
        html = super().submitForm(br, form)
        if self.handleSecurityVerification(br):
            html = self.correctBR(br)
        return html

    def isSecurityVerificationRequired(self, br: Browser) -> bool:
        return "op=captcha&id=" in (br.getURL() or "").lower() \
            or br.containsHTML(r"(?i)<h1>\s*Security Verification\s*</h1>")

    def getSecurityVerificationForm(self, br: Browser) -> Optional[Form]:
        return br.getFormbyProperty("name", "F1") or br.getFormbyProperty("id", "f1")

    def handleSecurityVerification(self, br: Browser) -> bool:
        """Solve the "Security Verification" captcha page; returns True if one was handled.

        Shown e.g. after opening many download pages in a short time (also for premium users).
        """
        if not self.isSecurityVerificationRequired(br):
            return False
        form = self.getSecurityVerificationForm(br)
        if form is None or not form.containsHTML("data-sitekey"):
            self.logger.warning("Failed to process security verification - subsequent handling may fail")
            return False
        html = self.getCorrectBR(br)
        if not (self.containsHCaptcha(html) or self.containsRecaptchaV2Class(html)):
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Unknown security verification captcha")
        self.logger.info("Handling security verification")
        self.handleCaptcha(self.getDownloadLink(), br, form)
        follow = br.isFollowingRedirects()
        br.setFollowRedirects(True)
        try:
            super().submitForm(br, form)
        finally:
            br.setFollowRedirects(follow)
        if self.isSecurityVerificationRequired(br):
            raise PluginException(LinkStatus.ERROR_CAPTCHA)
        return True
