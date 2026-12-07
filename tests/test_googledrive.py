"""Google Drive hoster and folder crawler (website mode) against a local server."""

import hashlib
import json

import pytest

from jdlite.plugins.decrypter.googledrive import GoogleDriveCrawler
from jdlite.plugins.hoster.googledrive import PROPERTY_GOOGLE_DOCUMENT, GoogleDrive
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import DownloadLink, LinkStatus, PluginException
from jdlite.runtime.plugin import PluginEnvironment

from .apiserver import ApiServer, download, file_response

SMALL = b"small file " * 10_000
BIG = b"big file!! " * 30_000
DOC = b"PK\x03\x04 exported document"
FILES = {"1SmallFileId": ("small.bin", SMALL), "1BigFileId00": ("big.iso", BIG)}
API_KEY = "AIzaSyTESTKEY0123456789"


def quick(req):
    fid = req.q("id")
    if fid in FILES:
        name, data = FILES[fid]
        return 200, ")]}'\n" + json.dumps({"fileName": name, "sizeBytes": len(data), "scanResult": "OK",
                                            "downloadUrl": f"{req.base}/uc?id={fid}&export=download"})
    if fid == "1QuotaFile00":
        return 200, ")]}'\n" + json.dumps({"fileName": "q.bin", "sizeBytes": 5, "scanResult": "ERROR",
                                            "disposition": "QUOTA_EXCEEDED"})
    if fid == "1DocumentId0":
        return 200, ")]}'\n" + json.dumps({"fileName": "Notes", "sizeBytes": 0})
    return 404, "not found"


def route(req):
    p = req.path
    if p == "/uc" and req.method == "POST":
        return quick(req)
    if p == "/uc":
        fid = req.q("id")
        if fid == "1SmallFileId":
            return file_response(SMALL, "small.bin", req.headers)
        if fid == "1BigFileId00":
            if req.q("confirm") == "t":
                return file_response(BIG, "big.iso", req.headers)
            return 200, f'<form id="download-form" action="{req.base}/uc" method="get">' \
                        f'<input type="hidden" name="id" value="{fid}"><input type="hidden" name="export" value="download">' \
                        '<input type="hidden" name="confirm" value="t"></form>Google Drive can\'t scan this file for viruses.'
        if fid == "1QuotaFile00":
            return 200, "<title>Google Drive – Quota exceeded</title>"
    if p == "/file/d/1DocumentId0/view":
        return 200, "<title>Notes - Google Drive</title><script>\"docs-dm\": \"application/vnd.google-apps.document\"</script>"
    if p == "/feeds/download/documents/export/Export":
        return file_response(DOC, "Notes.zip", req.headers, "application/zip")
    if p == "/drive/folders/1FolderId000":
        return 200, (f'<title>Holiday - Google Drive</title><script>window[\'_DRIVE_ivd\'] = \'[]\';'
                     f'var k = ["{API_KEY}","{API_KEY[:6]}OTHER",null];</script>')
    if p == "/drive/v2beta/files":
        assert req.q("key") == API_KEY and "'1FolderId000' in parents" in req.q("q")
        if req.q("pageToken") is None:
            items = [{"kind": "drive#file", "id": "1SmallFileId", "title": "small.bin", "mimeType": "application/octet-stream",
                      "fileSize": str(len(SMALL)), "md5Checksum": hashlib.md5(SMALL).hexdigest()},
                     {"kind": "drive#file", "id": "1SubFolder00", "title": "Sub", "mimeType": "application/vnd.google-apps.folder"}]
            return 200, {"items": items, "nextPageToken": "PAGE2"}
        items = [{"kind": "drive#file", "id": "1DocumentId0", "title": "Notes",
                  "mimeType": "application/vnd.google-apps.document",
                  "exportLinks": {"application/zip": f"{req.base}/feeds/download/documents/export/Export?id=1DocumentId0&exportFormat=zip"}}]
        return 200, {"items": items}
    return 404, "not found"


@pytest.fixture
def server(monkeypatch):
    with ApiServer(route) as srv:
        monkeypatch.setattr(GoogleDrive, "DRIVE_BASE", srv.base)
        monkeypatch.setattr(GoogleDrive, "DOCS_BASE", srv.base)
        monkeypatch.setattr(GoogleDriveCrawler, "DRIVE_BASE", srv.base)
        monkeypatch.setattr(GoogleDriveCrawler, "WEBAPI_BASE_2", srv.base + "/drive")
        monkeypatch.setattr(GoogleDriveCrawler, "sleep", lambda self, ms, link=None, message="": None)
        yield srv


def test_patterns():
    reg = PluginRegistry.default()
    for url in ("https://drive.google.com/file/d/1SmallFileId/view?usp=sharing",
                "https://drive.google.com/uc?id=1SmallFileId&export=download",
                "https://drive.usercontent.google.com/download?id=1SmallFileId",
                "https://docs.google.com/document/d/1DocumentId0/edit"):
        assert reg.find(url) is GoogleDrive, url
        assert reg.find_crawler(url) is None, url
    for url in ("https://drive.google.com/drive/folders/1FolderId000?usp=sharing",
                "https://drive.google.com/drive/u/0/folders/1FolderId000", "https://drive.google.com/open?id=1abc"):
        assert reg.find_crawler(url) is GoogleDriveCrawler, url
    assert GoogleDrive.findFileID("https://docs.google.com/document/d/1DocumentId0/edit") == "1DocumentId0"


def test_linkcheck(server):
    link = DownloadLink(None, "https://drive.google.com/file/d/1SmallFileId/view")
    GoogleDrive(PluginEnvironment()).run_linkcheck(link)
    assert link.getFinalFileName() == "small.bin" and link.getDownloadSize() == len(SMALL)
    with pytest.raises(PluginException) as e:
        GoogleDrive(PluginEnvironment()).run_linkcheck(DownloadLink(None, "https://drive.google.com/file/d/1GoneFile000/view"))
    assert e.value.status == LinkStatus.ERROR_FILE_NOT_FOUND


@pytest.mark.parametrize("fid", ["1SmallFileId", "1BigFileId00"])
def test_download_with_and_without_virus_scan_confirmation(server, tmp_path, fid):
    name, data = FILES[fid]
    download(GoogleDrive, f"https://drive.google.com/file/d/{fid}/view", tmp_path)
    assert (tmp_path / name).read_bytes() == data


def test_google_document_export(server, tmp_path):
    _, link = download(GoogleDrive, "https://drive.google.com/file/d/1DocumentId0/view", tmp_path)
    assert link.getBooleanProperty(PROPERTY_GOOGLE_DOCUMENT)
    assert (tmp_path / "Notes.zip").read_bytes() == DOC


def test_quota_exceeded(server, tmp_path):
    with pytest.raises(PluginException) as e:
        download(GoogleDrive, "https://drive.google.com/file/d/1QuotaFile00/view", tmp_path)
    assert e.value.status == LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE and "quota" in e.value.message.lower()


def test_folder_crawl(server):
    results = GoogleDriveCrawler(PluginEnvironment()).run_crawl("https://drive.google.com/drive/folders/1FolderId000?usp=sharing")
    urls = [r.getPluginPatternMatcher() for r in results]
    assert urls == ["https://drive.google.com/file/d/1SmallFileId", "https://drive.google.com/drive/folders/1SubFolder00",
                    "https://drive.google.com/file/d/1DocumentId0"]
    assert results[0].getFinalFileName() == "small.bin" and results[0].getDownloadSize() == len(SMALL)
    assert results[2].getFinalFileName() == "Notes.zip" and results[2].getBooleanProperty(PROPERTY_GOOGLE_DOCUMENT)
    assert {r.getFilePackage().getName() for r in results} == {"Holiday"}
