"""FileJoker (XFileSharingProBasicSpecialFilejoker template)."""

import pytest

from jdlite.plugins.hoster.filejoker import FileJokerNet, parse_xcaptcha
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import DownloadLink
from jdlite.runtime.browser import Browser, Request
from jdlite.runtime.errors import LinkStatus, PluginException
from jdlite.runtime.captcha import CaptchaType
from jdlite.runtime.plugin import PluginEnvironment

from .apiserver import ApiServer, TokenSolver, download, file_response


def _page(html: str, url: str = "https://filejoker.net/v3b51e6b4bv9") -> Browser:
    br = Browser()
    br.request = Request("GET", url)
    br.request.setHtmlCode(html)
    br.request.requested = True
    return br


def _plugin(url="https://filejoker.net/v3b51e6b4bv9"):
    plugin = FileJokerNet(PluginEnvironment())
    link = DownloadLink(None, url)
    plugin.setDownloadLink(link)
    return plugin, link


def test_patterns():
    reg = PluginRegistry.default()
    for url in ("https://filejoker.net/v3b51e6b4bv9", "https://www.filejoker.net/file/v3b51e6b4bv9",
                "https://filejoker.net/v3b51e6b4bv9/name.zip.html"):
        assert reg.find(url) is FileJokerNet, url


def test_internal_file_id_is_link_id():
    plugin, link = _plugin()
    plugin.scanInfo("<script>Cookies.set('aff_file', '120069247', { expires: 14 });</script>", [None, None, None])
    assert plugin.getLinkID(link) == "filejoker.net://120069247"


def test_file_links_keep_their_path():
    plugin, link = _plugin("https://filejoker.net/file/v3b51e6b4bv9")
    assert plugin.buildNormalURLPath(link, "v3b51e6b4bv9") == "/file/v3b51e6b4bv9"
    plugin, link = _plugin()
    assert plugin.buildNormalURLPath(link, "v3b51e6b4bv9") == "/v3b51e6b4bv9"


def test_download_url():
    plugin, link = _plugin()
    html = '<a href="https://fs12.filejoker.net/abc/name.zip" class="btn btn-success">Download</a>'
    assert plugin.getDllink(link, None, Browser(), html) == "https://fs12.filejoker.net/abc/name.zip"


def test_security_verification_detected():
    plugin, _ = _plugin()
    assert plugin.isSecurityVerificationRequired(_page("<h1>Security Verification</h1>"))
    assert plugin.isSecurityVerificationRequired(_page("", "https://filejoker.net/?op=captcha&id=x"))
    assert not plugin.isSecurityVerificationRequired(_page("<h1>File</h1>"))


XC_JS = """var pics = [
{ url: "/xcaptcha/i/c1d2/a.png", val: "v0" },
{ url: "/xcaptcha/i/c1d2/b.png", val: "v1" },
{ url: "/xcaptcha/i/c1d2/c.png", val: "v2" },
]
var per_row = parseInt("3");
    var example_pic = $('<img>', {
        src: "/xcaptcha/i/c1d2/ex.png",
        class: 'captcha-item',
    });
    var example_text = $('<p>', {
        html: 'Pick shapes similar to the above',
    });
            text: 'c1d2_' + answer.join('-'),
"""
FILE = b"PK\x03\x04" + b"zip" * 5000


def test_parse_xcaptcha():
    captcha = parse_xcaptcha(XC_JS)
    assert captcha.challenge_id == "c1d2" and captcha.per_row == 3
    assert captcha.pics == [("/xcaptcha/i/c1d2/a.png", "v0"), ("/xcaptcha/i/c1d2/b.png", "v1"),
                            ("/xcaptcha/i/c1d2/c.png", "v2")]
    assert captcha.example_url == "/xcaptcha/i/c1d2/ex.png"
    assert captcha.prompt == "Pick shapes similar to the above"
    assert captcha.answer([0, 2]) == "c1d2_v0-v2"


def test_wait_time():
    plugin, _ = _plugin()
    assert plugin.regexWaittime('Please Wait <span id="count" class="alert-success">120</span> seconds') == "120"


def test_free_download_with_xcaptcha(tmp_path, monkeypatch):
    seen = {}

    def route(req):
        if req.path == "/xcaptcha/api.js":
            return 200, XC_JS, "application/javascript"
        if req.path.startswith("/xcaptcha/i/"):
            return 200, b"\x89PNG\r\n\x1a\n" + req.path.encode(), "image/png"
        if req.path == "/ddl":
            seen["ddl"] = {k: v[0] for k, v in req.form.items()}
            return 200, "OK"
        if req.path == "/dl/name.zip":
            return file_response(FILE, "name.zip", req.headers)
        op = req.q("op")
        if op == "download1":
            return 200, f"""<form action="{req.base}/v3b51e6b4bv9" method="post" name="F1">
<input type="hidden" name="op" value="download2"><input type="hidden" name="id" value="v3b51e6b4bv9">
<input type="hidden" name="rand" value="r4nd"><input type="hidden" name="method_free" value="1">
<script src="{req.base}/xcaptcha/api.js" async defer></script>
<div class="g-recaptcha" data-callback="imNotARobot" data-sitekey="d1d53ad768bbEskdfm32Mal"></div>
Please Wait <span id="count" class="alert-success">120</span> seconds</form>
<script>function imNotARobot() {{ $.post( "/ddl", {{ op:"captcha1", "file_id": "120069247", rand: "r4nd" }} ); }}</script>"""
        if op == "download2":
            seen["download2"] = {k: v[0] for k, v in req.form.items()}
            return 302, "", "text/html", {"Location": f"{req.base}/dl/name.zip"}
        return 200, f"""<p class="file-name">name.zip</p><p class="file-size">43.0 Mb</p>
<form action="{req.base}/v3b51e6b4bv9" method="post" name="F22"><input type="hidden" name="op" value="download1">
<input type="hidden" name="id" value="v3b51e6b4bv9"><input type="hidden" name="fname" value="name.zip">
<input type="hidden" name="method_free" value="1"></form>
<script>Cookies.set('aff_file', '120069247', {{ expires: 14 }});</script>"""

    waits = []
    monkeypatch.setattr(FileJokerNet, "sleep", lambda self, ms, link=None, *a, **k: waits.append(ms))
    solver = TokenSolver(["0,2"])
    with ApiServer(route) as srv:
        monkeypatch.setattr(FileJokerNet, "getContentURL", lambda self, link: f"{srv.base}/v3b51e6b4bv9")
        monkeypatch.setattr(FileJokerNet, "OVERRIDES", dict(FileJokerNet.OVERRIDES, websiteSupportsHTTPS=False))
        _, link = download(FileJokerNet, "https://filejoker.net/v3b51e6b4bv9", tmp_path, solver)
    [challenge] = solver.seen
    assert challenge.type == CaptchaType.IMAGE_SELECT and challenge.columns == 3
    assert len(challenge.choices) == 3 and challenge.example.endswith(b"ex.png")
    assert seen["ddl"] == {"op": "captcha1", "file_id": "120069247", "rand": "r4nd", "lang_id": "c1d2_v0-v21111"}
    assert seen["download2"]["g-recaptcha-response"] == "c1d2_v0-v2"
    assert waits and max(waits) >= 110_000
    assert (tmp_path / "name.zip").read_bytes() == FILE
