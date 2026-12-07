"""A tiny local HTTP server driven by a route function, plus a download helper for plugin tests."""

from __future__ import annotations

import http.server
import json
import threading
import urllib.parse
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple, Union

from jdlite.runtime import DownloadLink
from jdlite.runtime.captcha import CaptchaSolver
from jdlite.runtime.plugin import PluginEnvironment


@dataclass
class Req:
    method: str
    path: str
    query: Dict[str, List[str]]
    form: Dict[str, List[str]]
    headers: Dict[str, str]
    base: str
    body: bytes = b""

    def q(self, key: str, default: Optional[str] = None) -> Optional[str]:
        return (self.query.get(key) or self.form.get(key) or [default])[0]


#: route result: (status, body[, content type[, headers]])
Result = Tuple


def file_response(data: bytes, name: str, headers: Dict[str, str], ctype: str = "application/octet-stream") -> Result:
    """200/206 response with Range support."""
    rng = headers.get("Range")
    extra = {"Content-Disposition": f'attachment; filename="{name}"', "Accept-Ranges": "bytes"}
    if rng and rng.startswith("bytes="):
        start, _, end = rng[6:].partition("-")
        start, end = int(start), int(end) if end else len(data) - 1
        extra["Content-Range"] = f"bytes {start}-{end}/{len(data)}"
        return 206, data[start:end + 1], ctype, extra
    return 200, data, ctype, extra


class _Handler(http.server.BaseHTTPRequestHandler):
    server: "ApiServer._Server"

    def log_message(self, *args):
        pass

    def _handle(self):
        split = urllib.parse.urlsplit(self.path)
        length = int(self.headers.get("Content-Length", 0) or 0)
        body = self.rfile.read(length) if length else b""
        form = {}
        if "application/x-www-form-urlencoded" in (self.headers.get("Content-Type") or ""):
            form = urllib.parse.parse_qs(body.decode(), keep_blank_values=True)
        req = Req(self.command, split.path, urllib.parse.parse_qs(split.query, keep_blank_values=True), form,
                  dict(self.headers), f"http://{self.headers['Host']}", body)
        self.server.owner.log.append(req)
        result = self.server.owner.route(req) or (404, "not found")
        code, payload, *rest = result
        ctype = rest[0] if rest else None
        headers = rest[1] if len(rest) > 1 else {}
        if isinstance(payload, (dict, list)):
            payload, ctype = json.dumps(payload).encode(), ctype or "application/json"
        elif isinstance(payload, str):
            payload = payload.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype or "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    do_GET = do_POST = do_HEAD = _handle


@dataclass
class ApiServer:
    route: Callable[[Req], Optional[Result]]
    log: List[Req] = field(default_factory=list)

    class _Server(http.server.ThreadingHTTPServer):
        owner: "ApiServer"

    def __enter__(self) -> "ApiServer":
        self.httpd = self._Server(("127.0.0.1", 0), _Handler)
        self.httpd.owner = self
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def paths(self) -> List[str]:
        return [r.path for r in self.log]


class TokenSolver(CaptchaSolver):
    def __init__(self, answers):
        self.answers = list(answers)
        self.seen = []

    def submit(self, challenge):
        self.seen.append(challenge)
        challenge.solve(self.answers.pop(0))


def download(plugin_cls, url: str, tmp_path, solver: Optional[CaptchaSolver] = None, link: Optional[DownloadLink] = None):
    """Run the free download of ``url`` with ``plugin_cls`` into ``tmp_path``; returns (plugin, link)."""
    from jdlite.core.downloader import HttpDownloader, TransferProgress

    def handler(dl):
        dl.final_path = HttpDownloader(dl, str(tmp_path), TransferProgress(), threading.Event()).run()

    env = PluginEnvironment(captcha_solver=solver, download_handler=handler) if solver else \
        PluginEnvironment(download_handler=handler)
    plugin = plugin_cls(env)
    link = link or DownloadLink(None, url)
    plugin.run_download(link)
    return plugin, link
