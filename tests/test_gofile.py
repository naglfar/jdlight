"""Gofile crawler + hoster against a local API server."""

import hashlib
import time

import pytest

from jdlite.core.linkgrabber import CheckState, LinkGrabber
from jdlite.plugins.decrypter.gofile import GoFileIoCrawler, generateWT
from jdlite.plugins.hoster.gofile import PROPERTY_DIRECTURL, GofileIo
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import DownloadLink, LinkStatus, PluginException
from jdlite.runtime.plugin import PluginEnvironment

from .apiserver import ApiServer, TokenSolver, download, file_response

FILES = {"f1": (b"first file " * 30_000, "a.bin"), "f2": (b"second " * 10_000, "b.txt")}
TOKEN = "GUESTTOKEN0123456789abcdefghijkl"


def route(req):
    if req.path == "/accounts" and req.method == "POST":
        return 200, {"status": "ok", "data": {"token": TOKEN, "tier": "guest"}}
    if req.path.startswith("/contents/"):
        if req.headers.get("Authorization") != f"Bearer {TOKEN}" or req.headers.get("X-Website-Token") != generateWT(TOKEN):
            return 401, {"status": "error-auth"}
        folder = req.path.split("/")[2]
        if folder == "abc":
            children = {fid: {"id": fid, "type": "file", "name": name, "size": len(data),
                              "md5": hashlib.md5(data).hexdigest(), "link": f"{req.base}/download/web/{fid}/{name}",
                              "parentFolder": "uuid-abc"} for fid, (data, name) in FILES.items()}
            children["sub"] = {"id": "sub", "type": "folder", "code": "subcode", "name": "Sub"}
            return 200, {"status": "ok", "data": {"type": "folder", "name": "My folder", "code": "abc",
                                                  "canAccess": True, "children": children}}
        if folder == "locked":
            if req.q("password") != hashlib.sha256(b"secret").hexdigest():
                return 200, {"status": "ok", "data": {"passwordStatus": "passwordRequired"}}
            data, name = FILES["f2"]
            return 200, {"status": "ok", "data": {"type": "folder", "name": "Locked", "code": "locked", "canAccess": True,
                                                  "children": {"f2": {"id": "f2", "type": "file", "name": name,
                                                                      "size": len(data),
                                                                      "link": f"{req.base}/download/web/f2/{name}"}}}}
        return 200, {"status": "error-notFound", "data": {}}
    if req.path.startswith("/download/web/"):
        if f"accountToken={TOKEN}" not in (req.headers.get("Cookie") or ""):
            return 403, "no token"
        data, name = FILES[req.path.split("/")[3]]
        return file_response(data, name, req.headers)
    return None


@pytest.fixture
def server(monkeypatch):
    with ApiServer(route) as srv:
        monkeypatch.setattr(GofileIo, "SITE", srv.base)
        monkeypatch.setattr(GofileIo, "API_BASE", srv.base)
        GofileIo._guest_token.clear()
        yield srv


def test_patterns():
    reg = PluginRegistry.default()
    assert reg.find_crawler("https://gofile.io/d/AbC123") is GoFileIoCrawler
    assert reg.find_crawler("https://gofile.io/?c=AbC123#file=f1") is None
    assert reg.find("https://gofile.io/?c=AbC123#file=f1") is GofileIo


def test_website_token_changes_every_four_hours():
    assert generateWT("t", 0) == generateWT("t", 14399) != generateWT("t", 14400)


def test_crawl_folder(server):
    results = GoFileIoCrawler(PluginEnvironment()).run_crawl("https://gofile.io/d/abc")
    files = [r for r in results if "#file=" in r.getPluginPatternMatcher()]
    assert sorted(r.getFinalFileName() for r in files) == ["a.bin", "b.txt"]
    assert {r.getFilePackage().getName() for r in results} == {"My folder"}
    assert any(r.getPluginPatternMatcher().endswith("/d/subcode") for r in results)
    assert sum(1 for r in server.log if r.path == "/accounts") == 1  # guest token reused


def test_crawl_password(server):
    answers = TokenSolver(["wrong", "secret"])
    results = GoFileIoCrawler(PluginEnvironment(captcha_solver=answers)).run_crawl("https://gofile.io/d/locked")
    assert [r.getFinalFileName() for r in results] == ["b.txt"]
    assert results[0].getDownloadPassword() == "secret"


def test_offline_folder(server):
    with pytest.raises(PluginException) as e:
        GoFileIoCrawler(PluginEnvironment()).run_crawl("https://gofile.io/d/gone")
    assert e.value.status == LinkStatus.ERROR_FILE_NOT_FOUND


def test_download_with_stored_and_with_expired_directurl(server, tmp_path):
    [link] = [r for r in GoFileIoCrawler(PluginEnvironment()).run_crawl("https://gofile.io/d/abc")
              if r.getFinalFileName() == "a.bin"]
    download(GofileIo, "", tmp_path, link=link)
    assert (tmp_path / "a.bin").read_bytes() == FILES["f1"][0]
    # expired direct URL: the hoster crawls the folder again
    link.setProperty(PROPERTY_DIRECTURL, f"{server.base}/expired")
    (tmp_path / "a.bin").unlink()
    download(GofileIo, "", tmp_path, link=link)
    assert (tmp_path / "a.bin").read_bytes() == FILES["f1"][0]
    assert link.getStringProperty(PROPERTY_DIRECTURL).endswith("/download/web/f1/a.bin")


def test_linkgrabber_crawls_sub_folders(server):
    grabber = LinkGrabber(PluginRegistry.default())
    grabber.add_text("https://gofile.io/d/abc")
    assert grabber.wait_idle(20)
    states = {c.link.getName(): c.state for c in grabber.links}
    assert states["a.bin"] == CheckState.ONLINE and states["b.txt"] == CheckState.ONLINE
