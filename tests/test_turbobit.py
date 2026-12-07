"""TurbobitCore (website V2 API) with TurboBitNet against a local server."""

import hashlib
import json

import pytest

from jdlite.plugins.hoster.turbobit import HitFileNet, TurboBitNet
from jdlite.plugins.registry import PluginRegistry
from jdlite.plugins.templates.turbobitcore import TurbobitCore
from jdlite.runtime import DownloadLink, LinkStatus, PluginException
from jdlite.runtime.captcha import CaptchaType
from jdlite.runtime.plugin import PluginEnvironment

from .apiserver import ApiServer, TokenSolver, download, file_response

DATA = b"turbo" * 70_000
MD5 = hashlib.md5(DATA).hexdigest()
calls = []


def route(req):
    body = json.loads(req.body or b"{}") if req.headers.get("Content-Type", "").startswith("application/json") else {}
    calls.append(req.path)
    if req.path == "/api/links/check":
        out = []
        for url in req.form["links"][0].split("\n"):
            fid = url.rsplit("/", 1)[1].removesuffix(".html")
            out.append({"id": fid, "url": url, "name": "video.mp4" if fid == "abc123def456" else None,
                        "status": "active" if fid in ("abc123def456", "banned000000") else "inactive"})
        return 200, out
    if req.path == "/api/download/info":
        if body["fileId"] not in ("abc123def456", "banned000000"):
            return 400, {"error_name": "file_is_not_available_for_download", "data": []}
        return 200, {"file": {"name": "video.mp4", "size": len(DATA)}, "premiumOnlyDownload": False,
                     "freeDownloadSize": 10**9}
    if req.path == "/api/download/free/init":
        if body["fileId"] == "banned000000":
            return 200, {"ipBan": {"delay": 120}}
        return 200, {}
    if req.path == "/api/captcha":
        return 200, {"driver": "turnstile", "publicKey": "0xKEY", "index": 3}
    if req.path == "/api/download/free/captcha":
        if body.get("captchaResponse") != "TOKEN" or body.get("captchaIndex") != 3:
            return 400, {"error_name": "invalid_captcha", "data": []}
        return 200, {"delay": 1}
    if req.path in ("/api/download/free/prepare",):
        return 200, []
    if req.path == "/api/download/free/start":
        return 200, {"downloadUrl": f"{req.base}/dl/video.mp4?md5={MD5}"}
    if req.path == "/dl/video.mp4":
        return file_response(DATA, "video.mp4", req.headers)
    return None


@pytest.fixture
def server(monkeypatch):
    calls.clear()
    with ApiServer(route) as srv:
        monkeypatch.setattr(TurbobitCore, "getWebsiteV2Base", lambda self: srv.base)
        monkeypatch.setattr(TurbobitCore, "sleep", lambda self, ms, link=None, message="": None)
        yield srv


def test_patterns():
    reg = PluginRegistry.default()
    assert reg.find("https://turbobit.net/abc123def456.html") is TurboBitNet
    assert reg.find("https://turb.cc/abc123def456/video.mp4.html") is TurboBitNet
    assert reg.find("https://hitfile.net/AbCdEf1") is HitFileNet
    assert TurboBitNet().getFUID(DownloadLink(None, "https://turbobit.net/download/free/abc123def456")) == "abc123def456"


def test_linkcheck_fast_then_deep(server):
    link = DownloadLink(None, "https://turbobit.net/abc123def456.html")
    TurboBitNet(PluginEnvironment()).run_linkcheck(link)
    assert link.getFinalFileName() == "video.mp4" and link.getKnownDownloadSize() < 0
    TurboBitNet(PluginEnvironment()).run_linkcheck(link)  # second check: size via download/info
    assert link.getDownloadSize() == len(DATA)
    with pytest.raises(PluginException) as e:
        TurboBitNet(PluginEnvironment()).run_linkcheck(DownloadLink(None, "https://turbobit.net/gone00000000.html"))
    assert e.value.status == LinkStatus.ERROR_FILE_NOT_FOUND


def test_free_download_turnstile(server, tmp_path):
    solver = TokenSolver(["TOKEN"])
    _, link = download(TurboBitNet, "https://turbobit.net/abc123def456.html", tmp_path, solver)
    assert (tmp_path / "video.mp4").read_bytes() == DATA
    assert solver.seen[0].type == CaptchaType.TURNSTILE and solver.seen[0].site_key == "0xKEY"
    assert solver.seen[0].page_url == "https://turbobit.net/abc123def456.html"
    assert calls.index("/api/download/free/prepare") < calls.index("/api/download/free/start")


def test_wrong_captcha_and_ip_ban(server, tmp_path):
    with pytest.raises(PluginException) as e:
        download(TurboBitNet, "https://turbobit.net/abc123def456.html", tmp_path, TokenSolver(["WRONG"]))
    assert e.value.status == LinkStatus.ERROR_CAPTCHA
    with pytest.raises(PluginException) as e:
        download(TurboBitNet, "https://turbobit.net/banned000000.html", tmp_path)
    assert e.value.status == LinkStatus.ERROR_IP_BLOCKED and e.value.wait_ms == 120_000
