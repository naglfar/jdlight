"""filejoker.net on top of the ported XFileSharingProBasicSpecialFilejoker template.

The current JD source has no plugin for filejoker.net any more, only the
template written for it (still used by NovaFileCom). Settings follow the
template defaults; the site's free download is "Slow Download" (download1 form
with ``method_free``).

Free downloads use the site's own image captcha ("xcaptcha", not in JD): it
poses as a reCaptcha box with a fake site key; ``/xcaptcha/api.js`` lists the
images to pick from (each with an opaque value), an example image and the
challenge ID. The user picks the matching images (IMAGE_SELECT captcha); the
answer ``<challenge id>_<value>-<value>...`` is posted like the page does
(``/ddl`` ``op=captcha1`` with ``lang_id=<answer>1111``) and sent as
``g-recaptcha-response`` with the download2 form. The wait time ("Please Wait
<span id="count">120</span> seconds") is not found by the template regexes
and read separately.
Not ported: accounts (cookies + ZeusCloudManager API).
"""

from __future__ import annotations

import urllib.parse
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from ...runtime.browser import Browser
from ...runtime.encoding import Encoding
from ...runtime.errors import LinkStatus, PluginException
from ...runtime.form import Form, MethodType
from ...runtime.link import DownloadLink
from ...runtime.regex import Regex
from ..templates.xfsfilejoker import XFileSharingProBasicSpecialFilejoker, build_filejoker_annotation_url

DOMAINS = ("filejoker.net",)
XCAPTCHA_SCRIPT = r"/xcaptcha/api\.js"


@dataclass
class XCaptcha:
    """Contents of /xcaptcha/api.js."""
    challenge_id: str
    pics: List[Tuple[str, str]] = field(default_factory=list)  # (image URL, value)
    example_url: Optional[str] = None
    prompt: str = "Pick shapes similar to the above"
    per_row: int = 4

    def answer(self, picked: List[int]) -> str:
        return self.challenge_id + "_" + "-".join(self.pics[i][1] for i in picked)


def parse_xcaptcha(js: str) -> Optional[XCaptcha]:
    challenge_id = Regex(js, r"text:\s*'([^']+)_'\s*\+\s*answer\.join").getMatch(0)
    if not challenge_id:
        return None
    captcha = XCaptcha(challenge_id)
    for url, val in Regex(js, r"url:\s*\"([^\"]+)\"\s*,\s*val:\s*\"([^\"]+)\"").getMatches():
        captcha.pics.append((url, val))
    captcha.example_url = Regex(js, r"example_pic\s*=\s*\$\('<img>',\s*\{\s*src:\s*\"([^\"]+)\"").getMatch(0)
    prompt = Regex(js, r"example_text\s*=\s*\$\('<p>',\s*\{\s*html:\s*'([^']+)'").getMatch(0)
    if prompt:
        captcha.prompt = prompt
    per_row = Regex(js, r"per_row\s*=\s*parseInt\(\"(\d+)\"\)").getMatch(0)
    if per_row:
        captcha.per_row = int(per_row)
    return captcha


class FileJokerNet(XFileSharingProBasicSpecialFilejoker):
    HOST = DOMAINS[0]
    NAMES = DOMAINS
    PATTERNS = (build_filejoker_annotation_url(DOMAINS),)
    OVERRIDES = {
        "isResumeable": True,
        "getMaxChunks": 1,
        "getMaxSimultaneousFreeAnonymousDownloads": 1,
    }

    def handleCaptcha(self, link: DownloadLink, br: Browser, form: Form) -> None:
        if br.containsHTML(XCAPTCHA_SCRIPT):
            self.handleXCaptcha(br, form)
            return
        super().handleCaptcha(link, br, form)

    def regexWaittime(self, html: str) -> Optional[str]:
        return Regex(html, r"<span id=\"count\"[^>]*>\s*(\d+)\s*<").getMatch(0) or super().regexWaittime(html)

    def handleXCaptcha(self, br: Browser, form: Form) -> None:
        page = br.getURL() or f"https://{self.getHost()}/"
        script = br.getRegex(r"src=\"([^\"]*/xcaptcha/api\.js[^\"]*)\"").getMatch(0) or "/xcaptcha/api.js"
        brc = br.cloneBrowser()
        brc.getPage(urllib.parse.urljoin(page, script))
        captcha = parse_xcaptcha(brc.toString())
        if captcha is None or not captcha.pics:
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "FileJoker image captcha handling broken")
        example = self._image(brc, urllib.parse.urljoin(page, captcha.example_url)) if captcha.example_url else None
        choices = [self._image(brc, urllib.parse.urljoin(page, url)) for url, _ in captcha.pics]
        picked = self.solveImageSelectCaptcha(example, choices, captcha.prompt, captcha.per_row)
        answer = captcha.answer(picked)
        # the page's imNotARobot(): $.post("/ddl", {op: "captcha1", file_id, rand, lang_id: answer + '1111'})
        ajax = Form()
        ajax.setMethod(MethodType.POST)
        ajax.setAction(urllib.parse.urljoin(page, "/ddl"))
        ajax.put("op", "captcha1")
        file_id = br.getRegex(r"\"file_id\"\s*:\s*\"(\d+)\"").getMatch(0)
        if file_id:
            ajax.put("file_id", file_id)
        rand = form.getInputField("rand")
        if rand is not None and rand.getValue():
            ajax.put("rand", rand.getValue())
        ajax.put("lang_id", Encoding.urlEncode(answer + "1111"))
        brx = br.cloneBrowser()
        brx.getHeaders().put("X-Requested-With", "XMLHttpRequest")
        brx.submitForm(ajax)
        self.logger.info("xcaptcha answer sent, response: %r", brx.toString()[:200])
        # the answer textarea sits inside the download2 form
        form.put("g-recaptcha-response", Encoding.urlEncode(answer))

    @staticmethod
    def _image(br: Browser, url: str) -> bytes:
        con = br.openGetConnection(url)
        try:
            return con.response.content
        finally:
            con.disconnect()
