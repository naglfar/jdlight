"""Nitroflare link check and free website flow against a local server."""

import hashlib

import pytest

from jdlite.plugins.hoster.nitroflare import PROPERTY_PREMIUM_REQUIRED, NitroFlareCom
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import DownloadLink, LinkStatus, PluginException
from jdlite.runtime.captcha import CaptchaType
from jdlite.runtime.plugin import PluginEnvironment

from .apiserver import ApiServer, TokenSolver, download, file_response

DATA = b"nitro" * 80_000
FID = "ABC123DEF456"
state = {"timer": False, "free": False}


def route(req):
    if req.path == "/":
        return 200, f"<html>Welcome to {req.headers['Host']}</html>"
    if req.path == "/api/v2/getFileInfo":
        files = {}
        for fid in req.q("files").split(","):
            if fid == FID:
                files[fid] = {"status": "online", "name": "movie.mkv", "size": str(len(DATA)),
                              "md5": hashlib.md5(DATA).hexdigest(), "premiumOnly": False, "password": None}
            elif fid == "PREMIUM00001":
                files[fid] = {"status": "online", "name": "p.bin", "size": "1", "premiumOnly": True}
        return 200, {"type": "success", "result": {"files": files or []}}
    if req.path == f"/view/{FID}":
        if req.method == "POST" and "goToFreePage" in req.form:
            state["free"] = True
            return 302, "", "text/html", {"Location": f"/view/{FID}/free"}
        return 200, f'<b>File Name: </b><span title="movie.mkv">movie.mkv</span>'
    if req.path == f"/view/{FID}/free":
        return 200, '<div id="CountDownTimer" data-timer="3"></div><div class="g-recaptcha" data-sitekey="RCKEY"></div>'
    if req.path in ("/ajax/setCookie.php", "/ajax/randHash.php"):
        return 200, "1"
    if req.path == "/ajax/freeDownload.php":
        if req.q("method") == "startTimer":
            state["timer"] = req.q("fileId") == FID
            return 200, "1"
        if req.q("method") == "fetchDownload":
            if not state["timer"] or req.q("g-recaptcha-response") != "TOKEN":
                return 200, "The captcha wasn't entered correctly"
            return 200, f'<a href="{req.base}/d/movie.mkv">Click here to download</a>'
    if req.path == "/d/movie.mkv":
        return file_response(DATA, "movie.mkv", req.headers)
    return None


@pytest.fixture
def server(monkeypatch):
    state.update(timer=False, free=False)
    with ApiServer(route) as srv:
        monkeypatch.setattr(NitroFlareCom, "BASE_CANDIDATES", ("http://127.0.0.1:9", srv.base))
        monkeypatch.setattr(NitroFlareCom, "sleep", lambda self, ms, link=None, message="": None)
        NitroFlareCom._base.clear()
        yield srv


def test_pattern():
    reg = PluginRegistry.default()
    assert reg.find(f"https://nitroflare.com/view/{FID}/movie.mkv") is NitroFlareCom
    assert reg.find(f"https://nitro.download/view/{FID}") is NitroFlareCom


def test_linkcheck(server):
    link = DownloadLink(None, f"https://nitroflare.com/view/{FID}")
    NitroFlareCom(PluginEnvironment()).run_linkcheck(link)
    assert link.getFinalFileName() == "movie.mkv" and link.getDownloadSize() == len(DATA)
    premium = DownloadLink(None, "https://nitroflare.com/view/PREMIUM00001")
    NitroFlareCom(PluginEnvironment()).run_linkcheck(premium)
    assert premium.getBooleanProperty(PROPERTY_PREMIUM_REQUIRED)
    with pytest.raises(PluginException) as e:
        NitroFlareCom(PluginEnvironment()).run_linkcheck(DownloadLink(None, "https://nitroflare.com/view/GONE00000000"))
    assert e.value.status == LinkStatus.ERROR_FILE_NOT_FOUND


def test_free_download(server, tmp_path):
    solver = TokenSolver(["TOKEN"])
    _, link = download(NitroFlareCom, f"https://nitroflare.com/view/{FID}", tmp_path, solver)
    assert (tmp_path / "movie.mkv").read_bytes() == DATA
    assert solver.seen[0].type == CaptchaType.RECAPTCHA_V2 and solver.seen[0].site_key == "RCKEY"
    assert state["free"]
    assert "/ajax/randHash.php" in server.paths()


def test_premium_only(server, tmp_path):
    with pytest.raises(PluginException) as e:
        download(NitroFlareCom, "https://nitroflare.com/view/PREMIUM00001", tmp_path)
    assert e.value.status == LinkStatus.ERROR_PREMIUM
