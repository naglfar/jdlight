"""1fichier link check and free website flow against a local server."""

import pytest

from jdlite.plugins.hoster.onefichier import PROPERTY_DIRECTURL, PROPERTY_HOTLINK, OneFichierCom
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import DownloadLink, LinkStatus, PluginException
from jdlite.runtime.plugin import PluginEnvironment

from .apiserver import ApiServer, TokenSolver, download, file_response

DATA = b"1fichier!" * 50_000
FILE_PAGE = """<html><form method="post" action="">
<input type="hidden" name="adz" value="1.2"><input type="submit" name="save" value="Download"></form></html>"""
PW_PAGE = """<html><form method="post" action=""><input type="password" name="pass">
<input type="submit" value="Download"></form></html>"""


def route(req):
    if req.path == "/check_links.pl":
        lines = []
        for url in req.form.get("links[]", []):
            fid = url.rsplit("?", 1)[1]
            if fid == "gonegonegone":
                lines.append(f"{url};;;NOT FOUND")
            elif fid == "privateprivat":
                lines.append(f"{url};;;PRIVATE")
            else:
                lines.append(f"{url};{fid}.bin;{len(DATA)}")
        return 200, "\n".join(lines), "text/plain"
    fid = next(iter(req.query), "")
    if req.path == "/" and fid == "hotlinkfile1":
        return file_response(DATA, "hot.bin", req.headers)
    if req.path == "/" and fid in ("normalfile01", "waitfile0001", "pwfile000001"):
        if fid == "waitfile0001":
            return 200, "<html><p>You must wait 3 minutes between each downloads</p></html>"
        if fid == "pwfile000001" and req.form.get("pass") != ["hunter2"]:
            return 200, PW_PAGE
        if req.method == "POST" and req.form.get("did") == ["1"] and "save" not in req.form:
            return 200, f'<a href="{req.base}/dl/{fid}" style="float:none">Click here to download the file</a>'
        return 200, FILE_PAGE
    if req.path.startswith("/dl/"):
        return file_response(DATA, req.path[4:] + ".bin", req.headers)
    return None


@pytest.fixture
def server(monkeypatch):
    with ApiServer(route) as srv:
        monkeypatch.setattr(OneFichierCom, "CHECK_URL", srv.base + "/check_links.pl")
        monkeypatch.setattr(OneFichierCom, "getContentURL", lambda self, link: f"{srv.base}/?{self.getFID(link)}")
        original = OneFichierCom.canHandle.__func__
        monkeypatch.setattr(OneFichierCom, "canHandle",
                            classmethod(lambda cls, url: url.startswith(srv.base) or original(cls, url)))
        yield srv


def test_pattern():
    assert PluginRegistry.default().find("https://1fichier.com/?abcde12345") is OneFichierCom
    assert PluginRegistry.default().find("https://dl4free.com/?abcde12345") is OneFichierCom


def test_linkcheck(server):
    links = [DownloadLink(None, f"https://1fichier.com/?{fid}") for fid in ("normalfile01", "gonegonegone", "privateprivat")]
    assert OneFichierCom(PluginEnvironment()).checkLinks(links)
    assert links[0].isAvailable() and links[0].getFinalFileName() == "normalfile01.bin"
    assert not links[1].isAvailable()
    assert links[2].isAvailable() and links[2].hasProperty("acl_access_control_limit")


def test_free_download(server, tmp_path):
    _, link = download(OneFichierCom, "https://1fichier.com/?normalfile01", tmp_path)
    assert (tmp_path / "normalfile01.bin").read_bytes() == DATA
    assert link.getStringProperty(PROPERTY_DIRECTURL).endswith("/dl/normalfile01")


def test_hotlink(server, tmp_path):
    _, link = download(OneFichierCom, "https://1fichier.com/?hotlinkfile1", tmp_path)
    assert (tmp_path / "hot.bin").read_bytes() == DATA and link.hasProperty(PROPERTY_HOTLINK)


def test_password(server, tmp_path):
    _, link = download(OneFichierCom, "https://1fichier.com/?pwfile000001", tmp_path, TokenSolver(["hunter2"]))
    assert link.getDownloadPassword() == "hunter2"


def test_wait_between_downloads(server, tmp_path):
    with pytest.raises(PluginException) as e:
        download(OneFichierCom, "https://1fichier.com/?waitfile0001", tmp_path)
    assert e.value.status == LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE
    assert e.value.wait_ms == 3 * 60 * 1000
