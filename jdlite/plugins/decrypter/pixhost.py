"""Port of jd.plugins.decrypter.PixhostToGallery (pixhost.cc galleries).

Source: JDownloader SVN, PixhostToGallery.java (revision 53159). All images of
``/gallery/<id>`` become one package named after the gallery, using the
"workingproxy.link" mirror for country blocked visitors.

Changes: the gallery title is also read from ``<h1>`` (2026 layout; JD looks
for ``<h2>``), and each image is returned once although the page links it
several times (image page and thumbnail), always as image page URL
``https://pixhost.cc/show/...`` so it matches links posted elsewhere (e.g. in
the same forum post) and duplicates are dropped by the link grabber.
"""

from __future__ import annotations

import re
from typing import List, Set

from ...runtime.encoding import Encoding
from ...runtime.errors import LinkStatus, PluginException
from ...runtime.link import DownloadLink, FilePackage
from ...runtime.plugin import CryptedLink, PluginForDecrypt
from ...runtime.regex import Regex, quote
from ..hoster.pixhost import DOMAINS, PROXY_DOMAIN, PixhostTo, is_country_blocked

_HTTP_LINK = re.compile(r"""https?://[^\s<>"'\\]+""")


class PixhostToGallery(PluginForDecrypt):
    HOST = DOMAINS[0]
    NAMES = DOMAINS
    PATTERNS = (r"https?://(?:www\.)?(?:" + "|".join(quote(d) for d in DOMAINS) + r")/gallery/([A-Za-z0-9]+)",)
    JD_CLASS = "PixhostToGallery"
    JD_REVISION = 53159

    def createNewBrowserInstance(self):
        br = super().createNewBrowserInstance()
        br.setFollowRedirects(True)
        return br

    def decryptIt(self, param: CryptedLink) -> List[DownloadLink]:
        gallery_id = Regex(param.getCryptedUrl(), self.PATTERNS[0]).getMatch(0)
        url = f"https://{self.getHost()}/gallery/{gallery_id}"
        br = self.br
        br.getPage(url)
        if is_country_blocked(br) and f"/{PROXY_DOMAIN}/" not in url.lower():
            url = re.sub(r"(?i)^https://.*?/", f"https://{PROXY_DOMAIN}/", url, count=1)
            br.getPage(url)
        con = br.getHttpConnection()
        if (con is not None and con.getResponseCode() == 404) or br.containsHTML(r">\s*Picture doesn\'t exist"):
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        if is_country_blocked(br):
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, "GEO blocked")
        title = br.getRegex(r"<h2>\s*([^<]+)\s*</h2>").getMatch(0) \
            or br.getRegex(r"<h1>\s*([^<]+)\s*</h1>").getMatch(0) \
            or gallery_id
        fp = FilePackage(Encoding.htmlDecode(title).strip())
        ret: List[DownloadLink] = []
        seen: Set[str] = set()
        for found in _HTTP_LINK.findall(br.toString()):
            found = re.sub(r"%5D%5Bimg.+", "", found)  # broken BBCode URLs
            if not PixhostTo.canHandle(found):
                continue
            info = Regex(Encoding.htmlOnlyDecode(found), PixhostTo.PATTERNS[0])
            fid = info.getMatch(2)
            if fid in seen:
                continue
            seen.add(fid)
            link = self.createDownloadlink(f"https://{self.getHost()}/show/{info.getMatch(0)}")
            link.setAvailable(True)
            link._setFilePackage(fp)
            ret.append(link)
        if not ret:
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "No images found")
        return ret
