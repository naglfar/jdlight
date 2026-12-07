"""Pixeldrain API flow against a local server."""

import hashlib

import pytest

from jdlite.plugins.hoster.pixeldrain import PixeldrainCom
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import DownloadLink, LinkStatus, PluginException
from jdlite.runtime.captcha import CaptchaType
from jdlite.runtime.plugin import PluginEnvironment

from .apiserver import ApiServer, TokenSolver, download, file_response

DATA = b"pixeldrain" * 50_000
NAME = "holiday video.mp4"
CAPTCHA_FID = "CaptchaF"


def route(req):
    if req.path == "/api/misc/ping":
        return 200, "pong", "text/plain"
    if req.path in ("/api/file/AbCd1234/info", f"/api/file/{CAPTCHA_FID}/info"):
        fid = req.path.split("/")[3]
        availability = "file_rate_limited_captcha_required" if fid == CAPTCHA_FID else ""
        return 200, {"id": fid, "name": NAME, "size": len(DATA), "hash_sha256": hashlib.sha256(DATA).hexdigest(),
                     "availability": availability, "abuse_type": ""}
    if req.path == "/api/file/Abused01/info":
        return 200, {"id": "Abused01", "name": "x", "size": 1, "hash_sha256": "00", "abuse_type": "copyright"}
    if req.path.endswith("/info"):
        return 404, {"success": False, "value": "not_found", "message": "The entity you requested could not be found"}
    if req.path == "/api/file/AbCd1234":
        return file_response(DATA, NAME, req.headers)
    if req.path == f"/api/file/{CAPTCHA_FID}":
        if req.q("recaptcha_response") != "TOKEN":
            return 403, {"success": False, "value": "file_rate_limited_captcha_required", "message": "captcha"}
        return file_response(DATA, NAME, req.headers)
    if req.path.startswith("/api/filesystem/"):
        return file_response(DATA, "ignored.bin", req.headers)
    return None


@pytest.fixture
def server(monkeypatch):
    with ApiServer(route) as srv:
        # first candidate is unreachable: the API base detection has to skip it
        monkeypatch.setattr(PixeldrainCom, "API_CANDIDATES", ("http://127.0.0.1:9/api", srv.base + "/api"))
        yield srv


def test_patterns_and_ids():
    reg = PluginRegistry.default()
    plugin = PixeldrainCom(PluginEnvironment())
    for url, fid in (("https://pixeldrain.com/u/AbCd1234", "AbCd1234"), ("https://pixeldra.in/api/file/XyZ99", "XyZ99"),
                     ("https://pixeldrain.net/AbCd1234", "AbCd1234"),
                     ("https://pixeldrain.com/api/filesystem/me/dir/a.txt", "me/dir/a.txt")):
        assert reg.find(url) is PixeldrainCom
        assert plugin.getFID(DownloadLink(None, url)) == fid


def test_linkcheck(server):
    link = DownloadLink(None, "https://pixeldrain.com/u/AbCd1234")
    PixeldrainCom(PluginEnvironment()).run_linkcheck(link)
    assert link.getFinalFileName() == NAME and link.getDownloadSize() == len(DATA)
    for fid in ("Gone0000", "Abused01"):
        with pytest.raises(PluginException) as e:
            PixeldrainCom(PluginEnvironment()).run_linkcheck(DownloadLink(None, f"https://pixeldrain.com/u/{fid}"))
        assert e.value.status == LinkStatus.ERROR_FILE_NOT_FOUND


def test_download_verifies_sha256(server, tmp_path):
    download(PixeldrainCom, "https://pixeldrain.com/u/AbCd1234", tmp_path)
    assert (tmp_path / NAME).read_bytes() == DATA
    assert any(r.path == "/api/file/AbCd1234" and "download" in r.query for r in server.log)


def test_rate_limited_file_needs_recaptcha(server, tmp_path):
    solver = TokenSolver(["TOKEN"])
    download(PixeldrainCom, f"https://pixeldrain.com/u/{CAPTCHA_FID}", tmp_path, solver)
    assert (tmp_path / NAME).read_bytes() == DATA
    assert solver.seen[0].type == CaptchaType.RECAPTCHA_V2


def test_filesystem_link_is_direct(server, tmp_path):
    url = f"{server.base}/api/filesystem/me/a.txt"
    link = DownloadLink(None, "https://pixeldrain.com/api/filesystem/me/a.txt")
    link.setPluginPatternMatcher(url)
    download(PixeldrainCom, url, tmp_path, link=link)
    [path] = tmp_path.iterdir()  # name from Content-Disposition, like any direct link
    assert path.read_bytes() == DATA
