"""Rapidgator free download flow and Katfile stored-URL handling against local test servers."""

import http.server
import threading
import urllib.parse

import pytest

from jdlite.plugins.hoster.katfile import KatfileCom
from jdlite.plugins.hoster.rapidgator import RapidGatorNet
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import DownloadLink, LinkStatus, PluginException
from jdlite.runtime.captcha import CaptchaSolver, CaptchaType
from jdlite.runtime.plugin import PluginEnvironment

from .fakeserver import FILE_DATA, FILE_NAME, FakeServer, Handler

FID_HEX = "594b778b7e54d0093279c93c5462501c"


class RGHandler(http.server.BaseHTTPRequestHandler):
    log: list = []
    tokens: list = []

    def log_message(self, *a):
        pass

    def _send(self, code, body: bytes, ctype="text/html; charset=utf-8", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        RGHandler.log.append(self.path)
        base = f"http://{self.headers['Host']}"
        path = urllib.parse.urlsplit(self.path).path
        if path == f"/file/{FID_HEX}":
            body = f"""<html><head><title>Download file {FILE_NAME}</title></head><body>
<p>File size: <strong>4 MB</strong></p>
<script>var startTimerUrl = '/download/AjaxStartTimer'; var fid = 12345; var secs = 1;</script></body></html>"""
            return self._send(200, body.encode())
        if path == "/file/00000000000000000000000000000000":
            return self._send(404, b"<html>404 File not found</html>")
        if path == "/download/AjaxStartTimer":
            return self._send(200, b'{"state":"started","sid":"abcSID"}', "application/json")
        if path == "/download/AjaxGetDownloadLink":
            return self._send(200, b'{"state":"done"}', "application/json")
        if path == "/download/captcha":
            body = """<html><body><form id="captchaform" method="post" action="/download/captcha">
<div class="cf-turnstile" data-sitekey="0xTESTKEY"></div>
<input type="hidden" name="DownloadCaptchaForm[verifyCode]" value=""></form></body></html>"""
            return self._send(200, body.encode())
        if path == "/dl/file":
            return self._send(200, FILE_DATA, "application/octet-stream",
                              {"Content-Disposition": f'attachment; filename="{FILE_NAME}"', "Accept-Ranges": "bytes"})
        return self._send(404, b"not found")

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        form = urllib.parse.parse_qs(self.rfile.read(length).decode())
        RGHandler.tokens.append(form.get("DownloadCaptchaForm[verifyCode]", [None])[0])
        base = f"http://{self.headers['Host']}"
        if form.get("DownloadCaptchaForm[verifyCode]") == ["TOKEN-OK"]:
            body = f"<html><script>location.href = '{base}/dl/file';</script></html>"
        else:
            body = """<html><p>The verification code is incorrect</p>
<form id="captchaform" method="post" action="/download/captcha"><div class="cf-turnstile" data-sitekey="0xTESTKEY"></div>
<input type="hidden" name="DownloadCaptchaForm[verifyCode]" value=""></form></html>"""
        return self._send(200, body.encode())


@pytest.fixture
def rg_server(monkeypatch):
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), RGHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"127.0.0.1:{httpd.server_address[1]}"
    # point the plugin at the local server (content URL is always https://<HOST>/file/<fid>)
    monkeypatch.setattr(RapidGatorNet, "getContentURL", lambda self, link: f"http://{base}/file/{self.getFID(link)}")
    RGHandler.log.clear()
    RGHandler.tokens.clear()
    RapidGatorNet._last_captcha_type.clear()
    yield f"http://{base}"
    httpd.shutdown()
    httpd.server_close()


class TokenSolver(CaptchaSolver):
    def __init__(self, answers):
        self.answers = list(answers)
        self.seen = []

    def submit(self, challenge):
        self.seen.append(challenge)
        challenge.solve(self.answers.pop(0))


def _download(tmp_path, solver):
    from jdlite.core.downloader import HttpDownloader, TransferProgress

    def handler(dl):
        dl.final_path = HttpDownloader(dl, str(tmp_path), TransferProgress(), threading.Event()).run()

    env = PluginEnvironment(captcha_solver=solver, download_handler=handler)
    plugin = RapidGatorNet(env)
    link = DownloadLink(None, f"https://rapidgator.net/file/{FID_HEX}/{FILE_NAME}.html")
    plugin.run_download(link)
    return plugin, link


def test_rapidgator_patterns():
    reg = PluginRegistry.default()
    for url in (f"https://rapidgator.net/file/{FID_HEX}/x.zip.html", f"https://rg.to/file/{FID_HEX}",
                "https://rapidgator.asia/file/123456789/a.rar.html"):
        assert reg.find(url) is RapidGatorNet


def test_rapidgator_linkcheck(rg_server):
    link = DownloadLink(None, f"https://rapidgator.net/file/{FID_HEX}/{FILE_NAME}.html")
    RapidGatorNet(PluginEnvironment()).run_linkcheck(link)
    assert link.getFinalFileName() == FILE_NAME
    assert link.getDownloadSize() == 4 * 1024 * 1024
    gone = DownloadLink(None, "https://rapidgator.net/file/00000000000000000000000000000000")
    with pytest.raises(PluginException) as e:
        RapidGatorNet(PluginEnvironment()).run_linkcheck(gone)
    assert e.value.status == LinkStatus.ERROR_FILE_NOT_FOUND


def test_rapidgator_free_download_with_wrong_then_right_captcha(rg_server, tmp_path):
    solver = TokenSolver(["TOKEN-BAD", "TOKEN-OK"])
    plugin, link = _download(tmp_path, solver)
    assert (tmp_path / FILE_NAME).read_bytes() == FILE_DATA
    assert [c.type for c in solver.seen] == [CaptchaType.TURNSTILE, CaptchaType.TURNSTILE]
    assert solver.seen[0].site_key == "0xTESTKEY"
    assert solver.seen[0].timeout_s == 105  # late answers get the IP banned on rapidgator
    assert RGHandler.tokens == ["TOKEN-BAD", "TOKEN-OK"]
    assert "AjaxStartTimer?fid=12345" in " ".join(RGHandler.log)
    assert RapidGatorNet._last_captcha_type == {"type": "turnstile"}


def test_rapidgator_solves_captcha_during_wait_when_type_is_known(rg_server, tmp_path):
    RapidGatorNet._last_captcha_type["type"] = "turnstile"
    solver = TokenSolver(["TOKEN-OK"])
    _download(tmp_path, solver)
    # solved before /download/captcha was requested, with JD's known site key
    assert len(solver.seen) == 1
    assert solver.seen[0].site_key == "0x4AAAAAACGwIXkmZ2lsGdCV"
    captcha_page_index = RGHandler.log.index("/download/captcha")
    assert captcha_page_index > 0 and RGHandler.tokens == ["TOKEN-OK"]


# ---------------------------------------------------------------------------
# Katfile / XFS: stored one-time URL must be checked with HEAD on a cloned browser
# ---------------------------------------------------------------------------
class LocalKatfile(KatfileCom):
    HOST = "127.0.0.1"
    NAMES = ("127.0.0.1",)
    PATTERNS = (r"https?://127\.0\.0\.1(?::\d+)?/[a-z0-9]{12}(?:/.*)?",)
    OVERRIDES = dict(KatfileCom.OVERRIDES, websiteSupportsHTTPS=False, supports_availablecheck_alt=False)


def test_used_stored_url_is_dropped_without_polluting_the_page(tmp_path):
    with FakeServer() as srv:
        link = DownloadLink(None, f"{srv.base}/abcdefghij12/{FILE_NAME}.html")
        # a stored URL that no longer serves a file (like katfile's "This download link has already been used")
        link.setProperty("freelink", f"{srv.base}/used/link")
        Handler.last_forms.clear()
        started = []
        plugin = LocalKatfile(PluginEnvironment(download_handler=lambda dl: started.append(dl.getConnection().getURL())))
        plugin.run_download(link)
        assert started == [f"{srv.base}/d/x9y8z7/{FILE_NAME}"]
        assert link.getStringProperty("freelink") == started[0]
        # the browser used for the website never had the dead URL as referer
        assert all("/used/link" not in str(f) for f in Handler.last_forms)
