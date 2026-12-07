"""Port of jd.plugins.decrypter.VipergirlsToBoard (forum threads).

Source: JDownloader SVN, VipergirlsToBoard.java (revision 52435). Every post
becomes its own package named after the post title; all external links of the
post are returned (other crawlers / hoster plugins handle them). Supports
thread pagination, a specific page (``/pageN``) and a specific post
(``?p=<id>`` / ``#post<id>``).

Not ported: ``VipergirlsTo`` (``/secure/<hex>`` redirect links).
"""

from __future__ import annotations

import re
from typing import List, Optional, Set

from ...runtime.browser import Browser
from ...runtime.encoding import Encoding
from ...runtime.errors import LinkStatus, PluginException
from ...runtime.link import DownloadLink, FilePackage
from ...runtime.plugin import CryptedLink, PluginForDecrypt
from ...runtime.regex import Regex, quote

DOMAINS = ("vipergirls.to", "viper.to")
_HTTP_LINK = re.compile(r"""https?://[^\s<>"'\[\]]+""")


class VipergirlsToBoard(PluginForDecrypt):
    HOST = DOMAINS[0]
    NAMES = DOMAINS
    PATTERNS = (r"https?://(?:www\.)?(?:" + "|".join(quote(d) for d in DOMAINS) + r")/threads/(\d+)([a-z0-9\-]+).*",)
    JD_CLASS = "VipergirlsToBoard"
    JD_REVISION = 52435

    def createNewBrowserInstance(self) -> Browser:
        br = super().createNewBrowserInstance()
        br.setFollowRedirects(True)
        return br

    def decryptIt(self, param: CryptedLink) -> List[DownloadLink]:
        ret: List[DownloadLink] = []
        contenturl = param.getCryptedUrl()
        br = self.br
        br.getPage(contenturl)
        con = br.getHttpConnection()
        if (con is not None and con.getResponseCode() == 404) or br.containsHTML(r"class=\"standard_error\""):
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        thread_id = Regex(contenturl, r"(?i)threads/(\d+)").getMatch(0)
        target_page = Regex(contenturl, r"(?i)/page(\d+)").getMatch(0)
        page = int(target_page) if target_page else 1
        target_post = Regex(contenturl, r"(?i)(?:post|p=)(\d+)").getMatch(0)
        dupes: Set[str] = set()
        while not self.isAbort():
            posts = br.getRegex(r"<li[^>]*id\s*=\s*\"post_[^>]*>(.*?)</li>\s*<(li[^>]*id\s*=\s*\"post|/ol)").getColumn(0)
            if not posts:
                self.logger.info("Stopping because: found zero results on page %d", page)
                break
            new_items = 0
            for post in posts:
                post = post.replace("&#91;", "[")  # for later removal of broken tags
                post_id = Regex(post, r"name\s*=\s*\"post(\d+)").getMatch(0)
                content = Regex(post, r"<h2 class=\"title icon\">\s*(.*?)\s*<div\s*class\s*=\s*\"(after_content|postfoot)\"").getMatch(0) \
                    or Regex(post, r"<div\s*class\s*=\s*\"content\"\s*>\s*(.*?)\s*<div\s*class\s*=\s*\"(after_content|postfoot)\"").getMatch(0) \
                    or ""
                title = self._post_title(post, content) or f"{thread_id}_{post_id}"
                title = Encoding.htmlDecode(re.sub(r"(<img.*>)", "", title)).strip()
                fp = FilePackage(title)
                fp.setComment(f"https://{br.getHost(None) or self.HOST}/threads/{thread_id}?p={post_id}&viewfull=1#post{post_id}")
                results = Regex(content, r"<a href=\"(https?://[^\"]+)").getColumn(0)
                if not results:
                    # older/broken posts with plain-text links
                    results = _HTTP_LINK.findall(content)
                this_post: List[DownloadLink] = []
                for result in results:
                    result = re.sub(r"https?://\[img\](https?://.*?)\[/img\]", r"\1", result)  # broken tags
                    if result in dupes or self.canHandle(result):
                        continue
                    dupes.add(result)
                    new_items += 1
                    link = self.createDownloadlink(Encoding.htmlOnlyDecode(result))
                    link._setFilePackage(fp)
                    if target_post is None:
                        self.distribute(link)
                    this_post.append(link)
                ret.extend(this_post)
                if target_post is not None and target_post == post_id:
                    return this_post
            next_page = br.getRegex(r"(threads/" + thread_id + r"[^/]+/page" + str(page + 1) + r"[^\"]*)\"").getMatch(0)
            self.logger.info("Crawled page %d | new items: %d | next page: %s", page, new_items, next_page)
            if target_page or not next_page or new_items == 0 or target_post is not None:
                break
            page += 1
            br.getPage(Encoding.htmlOnlyDecode(next_page))
        if not ret:
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "No links found")
        return ret

    @staticmethod
    def _post_title(post: str, content: str) -> Optional[str]:
        title_area = Regex(content, r"(.*?)<(a href|img src)").getMatch(0)
        if title_area:
            complex_title = Regex(title_area, r"<blockquote[^>]*>(.+)").getMatch(0)
            if complex_title:
                t = re.sub(r"<br\s*/>\s*<br\s*/>[^<]+", "", complex_title)
                t = re.sub(r"<[^>]*>", "", t)
                t = re.sub(r"[\r\n\t]+", " ", t)
                t = Encoding.htmlOnlyDecode(t.lstrip())
                t = re.sub(r"\s+&", "", t)
                if t.strip():
                    return t
        for pattern in (
            r"<div style\s*=\s*\"text-align: center;\">\s*<i>\s*<b>\s*<font color\s*=\s*\s*\"red\"\s*>\s*<font[^>]*>(.*?)</font>\s*</font>\s*</b>\s*</i>\s*<br />",
            r"<b>\s*<div style\s*=\s*\"text-align: center;\">\s*<font[^>]*>\s*(.*?)\s*</font>\s*</div>\s*</b>",
            r"<blockquote[^>]*>\s*<b>\s*(.*?)\s*</b>\s*<br",
            r"<h2[^>]*>[\r\n\s]*(.*?)[\r\n\s]*</h2>",
        ):
            title = Regex(post, pattern).getMatch(0)
            if title:
                return title
        return None
