"""Mediafire crawler + hoster against a local server."""

import hashlib

import pytest

from jdlite.plugins.decrypter.mediafire import MediafireComFolder, getFileIDFromURL
from jdlite.plugins.hoster.mediafire import PROPERTY_DIRECTURL, MediafireCom
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import DownloadLink, LinkStatus, PluginException
from jdlite.runtime.plugin import PluginEnvironment

from .apiserver import ApiServer, TokenSolver, download, file_response

DATA = b"mediafire " * 40_000
FILES = {"aaaa1111bbbb": "song.mp3", "pw00pw00pw00": "secret.zip", "cap0cap0cap0": "captcha.bin"}
FOLDER = "abcdefghij123"


def api(req, resp):
    return 200, {"response": dict(resp, result="Success")}


def route(req):
    p = req.path
    if p == "/api/1.5/file/get_info.php":
        key = req.q("quick_key")
        if key not in FILES:
            return 200, {"response": {"result": "Error", "error": 111, "message": "Quick Key is missing"}}
        return api(req, {"file_info": {"quickkey": key, "filename": FILES[key], "size": str(len(DATA)),
                                       "hash": hashlib.sha256(DATA).hexdigest(), "privacy": "public",
                                       "password_protected": "yes" if key.startswith("pw") else "no"}})
    if p == "/api/1.5/folder/get_info.php":
        if req.q("folder_key") != FOLDER:
            return 200, {"response": {"result": "Error", "error": 112, "message": "Invalid folder key"}}
        return api(req, {"folder_info": {"name": "Album", "file_count": "3", "folder_count": "1"}})
    if p == "/api/1.5/folder/get_content.php":
        chunk = int(req.q("chunk"))
        if req.q("content_type") == "folders":
            return api(req, {"folder_content": {"folders": [{"folderkey": "subfolder1234"}], "more_chunks": "no"}})
        keys = list(FILES)[:2] if chunk == 1 else list(FILES)[2:]
        return api(req, {"folder_content": {"files": [{"quickkey": k, "filename": FILES[k], "size": len(DATA),
                                                       "privacy": "public"} for k in keys],
                                            "more_chunks": "yes" if chunk == 1 else "no"}})
    if p.startswith("/file/aaaa1111bbbb"):
        return 200, f'<a class="input popsok" aria-label="Download file" href="{req.base}/dl/aaaa1111bbbb/song.mp3" ' \
                    'id="downloadButton">Download</a>'
    if p.startswith("/file/pw00pw00pw00"):
        if req.q("downloadp") == "hunter2":
            return 200, f'<a href="{req.base}/dl/pw00pw00pw00/secret.zip" id="downloadButton">Download</a>'
        return 200, '<div class="passwordPrompt"><form name="download" method="post" action="">' \
                    '<input type="password" name="downloadp"></form></div>'
    if p.startswith("/file/cap0cap0cap0"):
        if req.q("mf_captcha_response") == "1":
            return 200, f'<a href="{req.base}/dl/cap0cap0cap0/captcha.bin" id="downloadButton">x</a>'
        return 200, '<form name="form_captcha" method="post" action="">' \
                    '<label for="customCaptchaCheckbox">I am human</label></form>'
    if p.startswith("/dl/"):
        return file_response(DATA, p.rsplit("/", 1)[-1], req.headers)
    return None


@pytest.fixture
def server(monkeypatch):
    with ApiServer(route) as srv:
        monkeypatch.setattr(MediafireCom, "API_BASE", srv.base + "/api/1.5/")
        monkeypatch.setattr(MediafireCom, "getContentURL",
                            lambda self, link: srv.base + "/file/" + self.getFUID(link))
        yield srv


def test_patterns_and_ids():
    reg = PluginRegistry.default()
    assert reg.find("https://www.mediafire.com/file/aaaa1111bbbb/song.mp3/file") is MediafireCom
    assert reg.find_crawler("https://www.mediafire.com/file/aaaa1111bbbb/song.mp3/file") is None
    for url in ("https://www.mediafire.com/download/aaaa1111bbbb/song.mp3", "https://www.mediafire.com/?aaaa1111bbbb",
                "https://www.mediafire.com/folder/abcdefghij123/Album", "https://mfi.re/?aaaa1111bbbb",
                "https://download1234.mediafire.com/xyz/aaaa1111bbbb/song.mp3"):
        assert reg.find_crawler(url) is MediafireComFolder, url
    assert getFileIDFromURL("https://www.mediafire.com/view/?quickkey=k3y") == "k3y"


def test_crawl_single_and_folder(server):
    [link] = MediafireComFolder(PluginEnvironment()).run_crawl("https://www.mediafire.com/download/aaaa1111bbbb/song.mp3")
    assert link.getPluginPatternMatcher() == "https://www.mediafire.com/file/aaaa1111bbbb/song.mp3"
    results = MediafireComFolder(PluginEnvironment()).run_crawl(f"https://www.mediafire.com/folder/{FOLDER}/Album")
    urls = [r.getPluginPatternMatcher() for r in results]
    assert len(urls) == 4 and urls[-1].endswith("/folder/subfolder1234")
    assert {r.getFilePackage().getName() for r in results} == {"Album"}
    with pytest.raises(PluginException) as e:
        MediafireComFolder(PluginEnvironment()).run_crawl("https://www.mediafire.com/folder/zzzzzzzzzzzzz")
    assert e.value.status == LinkStatus.ERROR_FILE_NOT_FOUND


def test_linkcheck(server):
    link = DownloadLink(None, "https://www.mediafire.com/file/aaaa1111bbbb/song.mp3/file")
    MediafireCom(PluginEnvironment()).run_linkcheck(link)
    assert link.getFinalFileName() == "song.mp3" and link.getDownloadSize() == len(DATA)
    with pytest.raises(PluginException) as e:
        MediafireCom(PluginEnvironment()).run_linkcheck(DownloadLink(None, "https://www.mediafire.com/file/gone00000000"))
    assert e.value.status == LinkStatus.ERROR_FILE_NOT_FOUND


@pytest.mark.parametrize("fid", ["aaaa1111bbbb", "cap0cap0cap0"])
def test_download(server, tmp_path, fid):
    _, link = download(MediafireCom, f"https://www.mediafire.com/file/{fid}", tmp_path)
    assert (tmp_path / FILES[fid]).read_bytes() == DATA
    assert link.getStringProperty(PROPERTY_DIRECTURL).endswith(f"/dl/{fid}/{FILES[fid]}")


def test_password(server, tmp_path):
    _, link = download(MediafireCom, "https://www.mediafire.com/file/pw00pw00pw00", tmp_path,
                       TokenSolver(["wrong", "hunter2"]))
    assert (tmp_path / "secret.zip").read_bytes() == DATA
    assert link.getDownloadPassword() == "hunter2"
