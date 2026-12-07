"""Crawler support: forum thread (vipergirls) -> imx.to images, packages, hash check."""

import hashlib
import http.server
import threading
import time
import urllib.parse

import pytest

from jdlite.core.controller import DownloadController, State
from jdlite.core.linkgrabber import CheckState, LinkGrabber
from jdlite.core.settings import Settings
from jdlite.plugins.decrypter.vipergirls import VipergirlsToBoard
from jdlite.plugins.hoster.imxto import ImxTo
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import DownloadLink, FilePackage

IMAGES = {f"img{i:08d}ab": hashlib.sha256(f"image {i}".encode()).digest() * 2000 for i in range(5)}
POST_TITLE = "Some Model - Some Set, x5, 01/02/2026"


def _post(post_id: int, title: str, links) -> str:
    anchors = "".join(f'<a href="{u}" target="_blank"><img src="{u}/thumb.jpg" border="0"></a> ' for u in links)
    return (f'<li class="postbitlegacy" id="post_{post_id}"><a name="post{post_id}" href="#"></a>'
            f'<div class="content"><blockquote class="postcontent restore">{title}<br /><br />{anchors}</blockquote></div>'
            f'<div class="after_content"></div></li>')


class Forum(http.server.BaseHTTPRequestHandler):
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

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        base = f"http://{self.headers['Host']}"
        path = urllib.parse.urlsplit(self.path).path
        ids = list(IMAGES)
        if path == "/threads/100-some-thread":
            body = (f'<html><head><base href="{base}/" /></head>' + "<ol>" + _post(1, POST_TITLE, [f"{base}/i/{i}" for i in ids[:3]])
                    + _post(2, "Thanks!", []) + "</ol>"
                    + '<a href="threads/100-some-thread/page2">next</a>')
            return self._send(200, body.encode())
        if path == "/threads/100-some-thread/page2":
            body = "<ol>" + _post(3, "Second part", [f"{base}/i/{i}" for i in ids[3:]] + [f"{base}/i/{ids[0]}"]) + "</ol>"
            return self._send(200, body.encode())
        if path == "/threads/404-gone":
            return self._send(200, b'<html><div class="standard_error">No thread</div></html>')
        if path.startswith("/i/"):
            fid = path[3:]
            if fid not in IMAGES:
                return self._send(404, b"gone")
            return self._send(200, f'<html><title>{fid}.jpg – IMX.to</title><form method="post" action="">'
                                   f'<input type="hidden" name="imgToken" value="t">'
                                   f'<input type="submit" name="imgContinue" value="Continue to your image..."></form></html>'.encode())
        if path.startswith("/u/i/"):
            fid = path.rsplit("/", 1)[1].split(".")[0]
            return self._send(200, IMAGES[fid], "image/jpeg")
        return self._send(404, b"not found")

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        base = f"http://{self.headers['Host']}"
        fid = urllib.parse.urlsplit(self.path).path[3:]
        data = IMAGES[fid]
        md5 = hashlib.md5(data).hexdigest() if fid != "img00000004ab" else "0" * 32  # one image with a wrong hash
        body = (f'<html><title>{fid}.jpg – IMX.to</title><img class="centred" src="{base}/u/i/2026/12/05/{fid}.jpg" alt="">'
                f'<a href="{base}/u/i/2026/12/05/{fid}.jpg" title="x">full</a>'
                f'<span>"{base}/u/i/2026/12/05/{fid}.jpg" </span>'
                f'<p>FILESIZE <span>{len(data) / 1024:.2f} KB</span></p><p>HASH <span>{md5}</span></p></html>')
        return self._send(200, body.encode())


@pytest.fixture
def server(monkeypatch):
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Forum)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    yield base
    httpd.shutdown()
    httpd.server_close()


def _registry(base):
    port = base.rsplit(":", 1)[1]

    class LocalForum(VipergirlsToBoard):
        PATTERNS = (rf"http://127\.0\.0\.1:{port}/threads/(\d+)([a-z0-9\-]+).*",)

    class LocalImx(ImxTo):
        PATTERNS = (rf"http://127\.0\.0\.1:{port}/i/[a-z0-9]+",)
        BASE_URL = base

    reg = PluginRegistry()
    reg.register(LocalForum)
    reg.register(LocalImx)
    return reg


def test_crawl_thread_into_packages(server):
    reg = _registry(server)
    lg = LinkGrabber(reg)
    added = lg.add_text(f"look at {server}/threads/100-some-thread please")
    assert added == []  # crawled in the background
    assert lg.wait_idle(30)
    links = {c.link.getName(): c for c in lg.links}
    assert len(lg.links) == 5  # duplicate link on page 2 is skipped
    assert all(c.state == CheckState.ONLINE for c in lg.links)
    assert links["img00000000ab.jpg"].package_name == POST_TITLE
    assert links["img00000004ab.jpg"].package_name == "Second part"
    assert links["img00000001ab.jpg"].link.md5 == hashlib.md5(IMAGES["img00000001ab"]).hexdigest()
    lg.shutdown()


def test_offline_thread_is_shown(server):
    lg = LinkGrabber(_registry(server))
    lg.add_text(f"{server}/threads/404-gone")
    assert lg.wait_idle(30)
    assert [c.state for c in lg.links] == [CheckState.OFFLINE]
    lg.shutdown()


def test_download_images_with_hash_check(server, tmp_path):
    reg = _registry(server)
    lg = LinkGrabber(reg)
    lg.add_text(f"{server}/threads/100-some-thread")
    assert lg.wait_idle(30)
    links = lg.take(list(lg.links))
    lg.shutdown()
    ctrl = DownloadController(reg, Settings(download_dir=str(tmp_path), max_parallel=3))
    items = ctrl.add(links, FilePackage("Model / Set 01"))
    pkg_dir = tmp_path / "Model \u2044 Set 01"  # package name becomes a subfolder, "/" -> fraction slash
    end = time.time() + 60
    while any(it.state not in (State.FINISHED, State.FAILED) for it in items) and time.time() < end:
        time.sleep(0.1)
    ctrl.shutdown()
    by_name = {it.link.getName(): it for it in items}
    for fid, data in IMAGES.items():
        it = by_name[f"{fid}.jpg"]
        if fid == "img00000004ab":
            assert it.state == State.FAILED and "MD5 mismatch" in it.message
            assert not (pkg_dir / f"{fid}.jpg").exists()
        else:
            assert it.state == State.FINISHED, it.message
            assert (pkg_dir / f"{fid}.jpg").read_bytes() == data


def test_real_patterns():
    reg = PluginRegistry.default()
    assert reg.find_crawler("https://vipergirls.to/threads/16496907-Ari-Xotic-Lucky-Number-13-x184-09-09-2026") is VipergirlsToBoard
    assert reg.find("https://imx.to/i/wq8mn010lros") is ImxTo
    assert reg.find("https://image.imx.to/u/t/2026/12/05/wq8mn010lros.jpg") is ImxTo
    link = DownloadLink(None, "https://image.imx.to/u/t/2026/12/05/wq8mn010lros.jpg")
    assert ImxTo.getFID(link) == "wq8mn010lros"
