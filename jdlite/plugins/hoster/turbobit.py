"""Ports of jd.plugins.hoster.TurboBitNet and jd.plugins.hoster.HitFileNet (TurbobitCore).

Source: JDownloader SVN, TurboBitNet.java (revision 52753), HitFileNet.java
(revision 51473). Both only configure the template: domains, URL patterns,
pre-download wait, ``.html`` ending. The preferred/custom domain setting is
not ported (JD default: the main domain).
"""

from __future__ import annotations

from typing import List

from ...runtime.regex import quote
from ..templates.turbobitcore import TurbobitCore

TURBOBIT_DOMAINS = (
    "turbobit.net", "ifolder.com.ua", "turo-bit.net", "depositfiles.com.ua", "dlbit.net", "hotshare.biz", "sibit.net",
    "turbobit.ru", "xrfiles.ru", "turbabit.net", "filedeluxe.com", "filemaster.ru", "файлообменник.рф", "turboot.ru",
    "kilofile.com", "twobit.ru", "forum.flacmania.ru", "filhost.ru", "fayloobmennik.com", "rapidfile.tk", "turbo.to",
    "cccy.su", "turbo-bit.net", "turbobit.cc", "turbobit.pw", "turb.to", "turbo-bit.pw", "turbobit.cloud",
    "turbobit.online", "turbobit.live", "wayupload.com", "turb.cc", "turbobit5.net", "turbobith.net", "turbobi.pw",
    "turbobbit.com", "turbobyt.com", "trubobit.com", "turboget.net", "turbobiyt.net", "turbobif.com", "turbobite.net",
    "tourbobit.com", "turbobitn.com", "turbobeet.net", "turbobita.net", "turboobit.com", "turbobitt.net",
    "turbobyte.net", "trbt.cc", "torbobit.net")


def _hosts(domains) -> str:
    return r"https?://(?:www\.|new\.|m\.)?(?:" + "|".join(quote(d) for d in domains) + ")"


class TurboBitNet(TurbobitCore):
    HOST = TURBOBIT_DOMAINS[0]
    NAMES = TURBOBIT_DOMAINS
    PATTERNS = (_hosts(TURBOBIT_DOMAINS)
                + r"/([A-Za-z0-9]+(/[^<>\"/]*?)?\.html|download/free/[a-z0-9]+|/?download/redirect/[A-Za-z0-9]+/[a-z0-9]+)",)
    JD_CLASS = "TurboBitNet"
    JD_REVISION = 52753

    def siteSupportedNames(self) -> List[str]:
        return [*TURBOBIT_DOMAINS, "turbobit"]


class HitFileNet(TurbobitCore):
    HOST = "hitfile.net"
    NAMES = ("hitfile.net",)
    PATTERNS = (_hosts(NAMES) + r"/(download/free/[a-z0-9]+|/?download/redirect/[A-Za-z0-9]+/[a-z0-9]+|(?!abuse|faq|files"
                r"|impressum|linkchecker|premium|reseller|rules|rulesdownload|favicon|locale|login|reg|upload)[A-Za-z0-9]+)",)
    JD_CLASS = "HitFileNet"
    JD_REVISION = 51473

    def minimum_pre_download_waittime_seconds(self) -> int:
        return 38

    def downloadurls_need_html_ending(self) -> bool:
        return False

    def siteSupportedNames(self) -> List[str]:
        return ["hitfile.net", "hitfile"]
