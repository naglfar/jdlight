"""Local HTTP server that imitates an XFileSharing site and a file server."""

from __future__ import annotations

import hashlib
import http.server
import re
import threading
import urllib.parse
from typing import Dict

FILE_ID = "abcdefghij12"
JS_FILE_ID = "kkkkkkkkkk12"  # Katfile style: download1 parameters only in JS variables
OFFLINE_ID = "zzzzzzzzzz99"
FILE_NAME = "test-file.bin"
FILE_DATA = hashlib.sha256(b"seed").digest() * 131072  # 4 MiB
CAPTCHA_SPANS = (
    '<span style="position:absolute;padding-left:30px;padding-top:4px;">&#51;</span>'
    '<span style="position:absolute;padding-left:5px;padding-top:6px;">&#49;</span>'
    '<span style="position:absolute;padding-left:18px;padding-top:2px;">&#50;</span>'
)  # visual order 1 2 3 -> code "123"


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "fake/1.0"
    counters: Dict[str, int] = {}
    last_forms: list = []

    def log_message(self, *args):  # silence
        pass

    def _send(self, code: int, body: bytes, ctype: str = "text/html; charset=utf-8", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _file(self, data: bytes, name: str):
        rng = self.headers.get("Range")
        headers = {"Accept-Ranges": "bytes", "Content-Disposition": f'attachment; filename="{name}"'}
        if rng:
            m = re.match(r"bytes=(\d+)-(\d*)", rng)
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else len(data) - 1
            part = data[start:end + 1]
            headers["Content-Range"] = f"bytes {start}-{end}/{len(data)}"
            Handler.counters["range"] = Handler.counters.get("range", 0) + 1
            self._send(206, part, "application/octet-stream", headers)
        else:
            self._send(200, data, "application/octet-stream", headers)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/direct/" + FILE_NAME:
            return self._file(FILE_DATA, FILE_NAME)
        if path.startswith("/d/x9y8z7/"):
            return self._file(FILE_DATA, FILE_NAME)
        if path.startswith("/" + OFFLINE_ID):
            return self._send(200, b"<html><body><h2>File Not Found</h2></body></html>")
        if path.startswith("/" + FILE_ID):
            return self._send(200, self._page1().encode())
        if path.startswith("/" + JS_FILE_ID):
            return self._send(200, self._page1_js().encode())
        return self._send(404, b"not found")

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        form = urllib.parse.parse_qs(self.rfile.read(length).decode())
        op = form.get("op", [""])[0]
        Handler.last_forms.append(form)
        if op == "download1":
            assert form.get("id") in ([FILE_ID], [JS_FILE_ID]), form
            assert "method_free" in form, form
            return self._send(200, self._page2().encode())
        if op == "download2":
            if form.get("code") != ["123"]:
                return self._send(200, b"<html><div class='err'>Wrong captcha</div></html>")
            if form.get("rand") != ["r4nd"]:
                return self._send(200, b"<html><div class='err'>Expired download session</div></html>")
            host = self.headers.get("Host")
            body = (f'<html><body><a href="http://{host}/d/x9y8z7/{FILE_NAME}">'
                    f'<i class="fa fa-download"></i> Download</a>'
                    f'<span>"http://{host}/d/x9y8z7/{FILE_NAME}"</span></body></html>')
            return self._send(200, body.encode())
        return self._send(400, b"bad op")

    @staticmethod
    def _page1() -> str:
        return f"""<html><head><title>Download {FILE_NAME}</title></head><body>
<h2>Download File <span>{FILE_NAME}</span></h2>
<span id="fsize">4 MB</span>
<!-- <a href="http://evil/d/aaaa/fake.bin">hidden</a> -->
<form method="POST" action="">
<input type="hidden" name="op" value="download1">
<input type="hidden" name="usr_login" value="">
<input type="hidden" name="id" value="{FILE_ID}">
<input type="hidden" name="fname" value="{FILE_NAME}">
<input type="hidden" name="referer" value="">
<input type="submit" name="method_free" value="Free Download">
<input type="submit" name="method_premium" value="Premium Download">
</form></body></html>"""

    @staticmethod
    def _page1_js() -> str:
        return f"""<html><body><h2>Download File <span>{FILE_NAME}</span></h2>
<script>var FILE_ID = "{JS_FILE_ID}"; var REFERER = ""; var USR_LOGIN = ""; var FNAME = "{FILE_NAME}";
var POST_URL = window.location.href.split('#')[0];</script>
<button onclick="go()">Free download</button></body></html>"""

    @staticmethod
    def _page2() -> str:
        return f"""<html><body>
<form name="F1" method="POST" action="">
<input type="hidden" name="op" value="download2">
<input type="hidden" name="id" value="{FILE_ID}">
<input type="hidden" name="rand" value="r4nd">
<input type="hidden" name="method_free" value="Free Download">
<div style="width:80px;height:26px;font:bold 13px Arial;background:#ccc;text-align:left;direction:ltr;">{CAPTCHA_SPANS}</div>
<input type="text" name="code" value="">
<span id="countdown_str">Wait <span id="cd">1</span> seconds</span>
<button type="submit" id="btn_download">Create Download Link</button>
</form></body></html>"""


class FakeServer:
    def __init__(self):
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
