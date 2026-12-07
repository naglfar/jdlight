"""Port (simplified) of jd.plugins.hoster.DirectHTTP.

Handles plain file URLs: everything ending in a known file extension and
``directhttp://`` links. Lowest priority, so specialised plugins win.
"""

from __future__ import annotations

from ...runtime.errors import LinkStatus, PluginException
from ...runtime.link import AvailableStatus, DownloadLink
from ...runtime.plugin import PluginForHost

EXTENSIONS = (
    "7z|zip|rar|r\\d{2}|\\d{3}|bin|tar|gz|tgz|bz2|xz|zst|iso|img|dmg|exe|msi|apk|deb|rpm|appimage|"
    "pdf|epub|cbz|cbr|doc|docx|xls|xlsx|ppt|pptx|odt|txt|csv|"
    "mp3|flac|ogg|opus|m4a|wav|aac|"
    "mp4|mkv|avi|webm|mov|wmv|m4v|flv|mpg|mpeg|ts|"
    "jpg|jpeg|png|gif|webp|bmp|tiff|svg"
)


class DirectHTTP(PluginForHost):
    HOST = "DirectHTTP"
    JD_CLASS = "DirectHTTP"
    JD_REVISION = 54067
    NAMES = ("DirectHTTP",)
    PATTERNS = (
        r"^directhttp://.+",
        r"^https?://[^\s?#]+\.(?:" + EXTENSIONS + r")(?:\?[^\s#]*)?(?:#.*)?$",
    )
    PRIORITY = -100

    def _url(self, link: DownloadLink) -> str:
        url = link.getPluginPatternMatcher()
        if url.startswith("directhttp://"):
            url = url[len("directhttp://"):]
        return url

    def requestFileInformation(self, link: DownloadLink) -> AvailableStatus:
        self.br.setFollowRedirects(True)
        con = self.br.openGetConnection(self._url(link))
        try:
            if con.getResponseCode() in (404, 410):
                raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
            if not self.looksLikeDownloadableContent(con):
                raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND, "No file content")
            name = self.getFileNameFromConnection(con)
            if name:
                link.setFinalFileName(name)
            size = con.getCompleteContentLength()
            if size >= 0:
                link.setVerifiedFileSize(size)
            return AvailableStatus.TRUE
        finally:
            con.disconnect()

    def handleFree(self, link: DownloadLink) -> None:
        dl = self.openDownload(link, self._url(link), resumable=True, max_chunks=0)
        if not self.looksLikeDownloadableContent(dl.getConnection()):
            self.handleDownloadConnectionErrors(self.br, dl.getConnection())
        dl.startDownload()

    def getMaxChunks(self, account) -> int:
        return 0
