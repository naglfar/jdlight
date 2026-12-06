"""Katfile, YetiShare (rapidshare.io) and proxy support against local test servers."""

import http.server
import re
import threading
import time
import urllib.parse
import urllib.request

import pytest

from jdlite.core.controller import DownloadController, State
from jdlite.core.settings import Settings
from jdlite.plugins.hoster.katfile import KatfileCom
from jdlite.plugins.hoster.rapidshareio import RapidshareIo
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import Browser, DownloadLink, FilePackage, network
from jdlite.runtime.network import NetworkConfig

from .fakeserver import FILE_DATA, FILE_NAME, JS_FILE_ID, FakeServer, Handler


def _run(reg, url, tmp_path, timeout=30):
    ctrl = DownloadController(reg, Settings(download_dir=str(tmp_path), chunks=1))
    [item] = ctrl.add([DownloadLink(None, url)], FilePackage("p"))
    end = time.time() + timeout
    while item.state not in (State.FINISHED, State.FAILED, State.OFFLINE) and time.time() < end:
        time.sleep(0.1)
    ctrl.shutdown()
    return item


# ---------------------------------------------------------------------------
# Katfile
# ---------------------------------------------------------------------------
class LocalKatfile(KatfileCom):
    HOST = "127.0.0.1"
    NAMES = ("127.0.0.1",)
    PATTERNS = (r"https?://127\.0\.0\.1(?::\d+)?/[a-z0-9]{12}(?:/.*)?",)
    OVERRIDES = dict(KatfileCom.OVERRIDES, websiteSupportsHTTPS=False, supports_availablecheck_alt=False)


def test_katfile_js_download1_and_device_id(tmp_path):
    with FakeServer() as srv:
        Handler.last_forms.clear()
        reg = PluginRegistry()
        reg.register(LocalKatfile)
        item = _run(reg, f"{srv.base}/{JS_FILE_ID}/{FILE_NAME}.html", tmp_path)
        assert item.state == State.FINISHED, item.message
        assert open(item.file_path, "rb").read() == FILE_DATA
        ops = [f.get("op", [""])[0] for f in Handler.last_forms]
        assert ops[:2] == ["download1", "download2"]
        assert Handler.last_forms[0]["method_free"] == ["1"]
        assert "device_id" in Handler.last_forms[1]


def test_katfile_wait_time_is_tenths_of_seconds():
    assert KatfileCom().regexWaittime("<script>var estimated_time = 150;</script>") == "15"


# ---------------------------------------------------------------------------
# YetiShare / rapidshare.io
# ---------------------------------------------------------------------------
YS_ID = "Ab12Cd34"


class YetiHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body: bytes, ctype="text/html; charset=utf-8", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        base = f"http://{self.headers['Host']}"
        path = urllib.parse.urlsplit(self.path).path
        if path == f"/{YS_ID}~i":
            # info page blocked like on rapidshare.io -> plugin falls back to the file page
            self.send_response(302)
            self.send_header("Location", f"{base}/error?e=File+is+not+publicly+available.")
            self.end_headers()
            return
        if path == "/error":
            return self._send(200, b"<html>error</html>")
        if path == f"/{YS_ID}":
            body = f"""<html><body><a href="{base}/account">Account</a>
<div class="download-timer">
<strong>{FILE_NAME} (4 MB)</strong>
<script>var seconds = 1;
$('.download-timer').html("<a href='{base}/{YS_ID}?pt=TOKEN1'>continue</a>");</script></div></body></html>"""
            return self._send(200, body.encode())
        if path == "/dl":
            return self._send(200, FILE_DATA, "application/octet-stream",
                              {"Content-Disposition": f'attachment; filename="{FILE_NAME}"'})
        return self._send(404, b"not found")

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        form = urllib.parse.parse_qs(self.rfile.read(length).decode())
        base = f"http://{self.headers['Host']}"
        if form.get("submitted") == ["1"]:
            # the "captcha page" answers with the final URL wrapped in a google viewer URL (RapidshareIo.getContinueLink)
            body = f"<html><script>openUrl('https://docs.google.com/gview?url={base}/dl?download_token=abc123');</script></html>"
            return self._send(200, body.encode())
        return self._send(400, b"bad")


class YetiOldStyleHandler(YetiHandler):
    def do_GET(self):
        if "pt=TOKEN1" in self.path:
            base = f"http://{self.headers['Host']}"
            body = f"""<html><body><div class="captchaPageTable"><form method="POST" action="{base}/{YS_ID}?pt=TOKEN1">
<input type="hidden" name="submitted" value="1"><input type="submit" value="Download"></form></div></body></html>"""
            return self._send(200, body.encode())
        return super().do_GET()


class LocalRapidshare(RapidshareIo):
    HOST = "127.0.0.1"
    NAMES = ("127.0.0.1",)
    PATTERNS = (r"https?://127\.0\.0\.1(?::\d+)?/[A-Za-z0-9]+",)
    OVERRIDES = dict(RapidshareIo.OVERRIDES, supports_https=False, requiresWWW=False)


@pytest.fixture
def yeti_server():
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), YetiOldStyleHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_yetishare_linkcheck_falls_back_from_info_page(yeti_server):
    from jdlite.runtime.plugin import PluginEnvironment

    link = DownloadLink(None, f"{yeti_server}/{YS_ID}")
    LocalRapidshare(PluginEnvironment()).run_linkcheck(link)
    assert link.getName() == FILE_NAME
    assert link.getDownloadSize() == 4 * 1024 * 1024


def test_yetishare_download_flow(yeti_server, tmp_path):
    reg = PluginRegistry()
    reg.register(LocalRapidshare)
    item = _run(reg, f"{yeti_server}/{YS_ID}", tmp_path)
    assert item.state == State.FINISHED, item.message
    assert open(item.file_path, "rb").read() == FILE_DATA


def test_rapidshare_patterns():
    reg = PluginRegistry.default()
    assert reg.find("https://rapidshare.io/Zz9Yy8Xx") is RapidshareIo
    assert reg.find("https://rapidshare.io/account/login") is None
    assert reg.find("https://katfile.cloud/abcdefghij12/a.rar.html") is KatfileCom


# ---------------------------------------------------------------------------
# Proxy
# ---------------------------------------------------------------------------
class ForwardProxy(http.server.BaseHTTPRequestHandler):
    seen: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        ForwardProxy.seen.append(self.path)
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(self.path) as r:
            body = r.read()
            self.send_response(r.status)
            self.send_header("Content-Type", r.headers.get("Content-Type", "text/html"))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)


def test_proxy_setting_and_host_filter():
    proxy = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ForwardProxy)
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    try:
        with FakeServer() as srv:
            target = f"{srv.base}/abcdefghij12/x.html"
            ForwardProxy.seen.clear()
            network.configure(NetworkConfig(proxy=f"http://127.0.0.1:{proxy.server_address[1]}"))
            assert "Download File" in Browser().getPage(target)
            assert ForwardProxy.seen == [target]

            network.configure(NetworkConfig(proxy=f"http://127.0.0.1:{proxy.server_address[1]}", proxy_hosts=["katfile.*"]))
            Browser().getPage(target)
            assert len(ForwardProxy.seen) == 1  # 127.0.0.1 is not in the host list -> direct
    finally:
        network.configure(NetworkConfig())
        proxy.shutdown()
        proxy.server_close()


@pytest.mark.parametrize("host,expected", [
    ("katfile.com", True), ("www.katfile.cloud", True), ("rapidshare.io", True),
    ("cdn.rapidshare.io", True), ("mega.nz", False),
])
def test_proxy_host_patterns(host, expected):
    cfg = NetworkConfig(proxy="http://p:1", proxy_hosts=["katfile.*", "rapidshare.io"])
    assert cfg.uses_proxy_for(host) is expected


def test_settings_build_network_config():
    s = Settings(proxy=" http://127.0.0.1:8080 ", proxy_hosts="katfile.*; rapidshare.io", proxy_ca_file="~/ca.pem")
    cfg = s.network_config()
    assert cfg.proxy == "http://127.0.0.1:8080"
    assert cfg.proxy_hosts == ["katfile.*", "rapidshare.io"]
    assert not cfg.ca_file.startswith("~")
    assert re.match(r".*/ca\.pem$", cfg.ca_file)
