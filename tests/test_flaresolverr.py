"""Direct FlareSolverr support against a fake Cloudflare site and a fake FlareSolverr."""

import http.server
import json
import threading

import pytest

from jdlite.runtime import Browser, network
from jdlite.runtime.flaresolverr import STORE, FlareSolverrClient, FlareSolverrError, is_challenge
from jdlite.runtime.network import NetworkConfig

FS_UA = "Mozilla/5.0 (FlareSolverr test) Chrome/152"
CHALLENGE = b"<html><head><title>Just a moment...</title></head><body><script src='/cdn-cgi/challenge-platform/x.js'></script></body></html>"


class Site(http.server.BaseHTTPRequestHandler):
    """Answers with a Cloudflare challenge unless cf_clearance + the FlareSolverr UA are sent."""

    hits: list = []
    accept_clearance = True

    def log_message(self, *a):
        pass

    def _send(self, code, body, headers):
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle(self):
        cookie = self.headers.get("Cookie", "")
        ok = Site.accept_clearance and "cf_clearance=OK" in cookie and self.headers.get("User-Agent") == FS_UA
        Site.hits.append((self.command, self.path, ok))
        if not ok:
            return self._send(403, CHALLENGE, {"Server": "cloudflare", "Content-Type": "text/html; charset=UTF-8",
                                               "cf-mitigated": "challenge"})
        return self._send(200, f"<html><title>real page {self.path}</title></html>".encode(),
                          {"Server": "cloudflare", "Content-Type": "text/html"})

    do_GET = _handle

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self._handle()


class FakeFS(http.server.BaseHTTPRequestHandler):
    calls: list = []

    def log_message(self, *a):
        pass

    def _json(self, data):
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._json({"msg": "FlareSolverr is ready!", "version": "9.9.9"})

    def do_POST(self):
        cmd = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeFS.calls.append(cmd)
        self._json({"status": "ok", "message": "Challenge solved!", "solution": {
            "url": cmd["url"], "status": 200, "userAgent": FS_UA,
            "cookies": [{"name": "cf_clearance", "value": "OK", "domain": ".127.0.0.1"}],
            "response": "<html><title>rendered by flaresolverr</title></html>"}})


def _serve(handler):
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


@pytest.fixture
def setup():
    site, site_url = _serve(Site)
    fs, fs_url = _serve(FakeFS)
    Site.hits.clear()
    Site.accept_clearance = True
    FakeFS.calls.clear()
    STORE.clear()
    network.configure(NetworkConfig(flaresolverr_url=fs_url + "/v1"))
    yield site_url, fs_url
    network.configure(NetworkConfig())
    STORE.clear()
    for s in (site, fs):
        s.shutdown()
        s.server_close()


def test_challenge_detection():
    headers = {"Server": "cloudflare", "Content-Type": "text/html"}
    assert is_challenge(503, headers, "<title>Just a moment...</title>")
    assert not is_challenge(200, headers, "<title>Just a moment...</title>")
    assert not is_challenge(403, headers, "<html>Forbidden</html>")
    assert is_challenge(403, {"cf-mitigated": "challenge"}, "")


def test_challenge_is_solved_once_and_reused(setup):
    site_url, _ = setup
    br = Browser()
    assert "real page /a" in br.getPage(site_url + "/a")
    assert br.getHttpConnection().getResponseCode() == 200
    # a completely new Browser (e.g. another plugin instance) reuses the clearance
    assert "real page /b" in Browser().getPage(site_url + "/b")
    assert len(FakeFS.calls) == 1
    assert FakeFS.calls[0]["cmd"] == "request.get" and FakeFS.calls[0]["url"] == site_url + "/a"
    assert [ok for _, _, ok in Site.hits] == [False, True, True]


def test_post_is_solved_via_origin_and_repeated(setup):
    site_url, _ = setup
    assert "real page /form" in Browser().postPage(site_url + "/form", "a=1")
    assert FakeFS.calls[0]["url"] == site_url + "/"
    assert Site.hits[-1] == ("POST", "/form", True)


def test_fallback_to_rendered_html_when_clearance_does_not_help(setup):
    site_url, _ = setup
    Site.accept_clearance = False  # e.g. TLS fingerprinting
    br = Browser()
    assert "rendered by flaresolverr" in br.getPage(site_url + "/c")
    # POST cannot use rendered HTML -> the challenge page is returned to the plugin
    assert "Just a moment" in Browser().postPage(site_url + "/d", "x=1")


def test_disabled_without_url(setup):
    site_url, _ = setup
    network.configure(NetworkConfig())
    assert "Just a moment" in Browser().getPage(site_url + "/e")
    assert FakeFS.calls == []


def test_ping_and_errors(setup):
    _, fs_url = setup
    assert FlareSolverrClient(fs_url).ping() == "9.9.9"
    with pytest.raises(FlareSolverrError):
        FlareSolverrClient("http://127.0.0.1:9/v1").ping()
