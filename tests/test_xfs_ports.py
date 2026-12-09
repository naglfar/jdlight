"""Small XFS ports: DailyuploadsNet, FreedlInk, UsersdriveCom."""

from jdlite.plugins.hoster.dailyuploads import DailyuploadsNet
from jdlite.plugins.hoster.freedl import FreedlInk
from jdlite.plugins.hoster.usersdrive import UsersdriveCom
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import DownloadLink
from jdlite.runtime.browser import Browser, Request
from jdlite.runtime.plugin import PluginEnvironment


def _page(html: str, url: str = "https://example.com/abcdefghijkl") -> Browser:
    """Browser that shows ``html`` as if loaded from ``url``."""
    br = Browser()
    br.request = Request("GET", url)
    br.request.setHtmlCode(html)
    br.request.requested = True
    return br


def test_patterns():
    reg = PluginRegistry.default()
    cases = {
        "https://dailyuploads.net/7i9gyo6rxf3g/name.zip": DailyuploadsNet,
        "https://dailyuploads.in/7i9gyo6rxf3g": DailyuploadsNet,
        "https://frdl.io/sveu8jl3a3zv/name.zip.html": FreedlInk,
        "https://frdl.by/sveu8jl3a3zv": FreedlInk,
        "https://usersdrive.com/1zgrgh5tt7h4.html": UsersdriveCom,
    }
    for url, cls in cases.items():
        assert reg.find(url) is cls, url


def test_dead_domains():
    link = DownloadLink(None, "https://dailyuploads.in/7i9gyo6rxf3g/name.zip")
    assert DailyuploadsNet(PluginEnvironment()).getContentURL(link) == "https://dailyuploads.net/7i9gyo6rxf3g/name.zip"
    link = DownloadLink(None, "https://frdl.to/sveu8jl3a3zv")
    assert FreedlInk(PluginEnvironment()).getContentURL(link) == "https://freedl.ink/sveu8jl3a3zv"


def test_dailyuploads_ignores_ad_scripts():
    plugin = DailyuploadsNet(PluginEnvironment())
    link = DownloadLink(None, "https://dailyuploads.net/7i9gyo6rxf3g")
    br = Browser()
    ad = '<script src="https://jsc.adskeeper.com/d/l/dl.123.js"></script>'
    assert plugin.getDllink(link, None, br, ad) is None
    good = '<a href="https://s1.dailyuploads.net/d/abc123def456/name.zip">Download</a>'
    assert plugin.getDllink(link, None, br, good) == "https://s1.dailyuploads.net/d/abc123def456/name.zip"


def test_freedl_forms_wait_and_offline():
    plugin = FreedlInk(PluginEnvironment())
    html = """<form name="F1" method="POST"><input name="op" value="download2"></form>
<form name="FREE1" method="POST"><input name="op" value="download2"><input name="id" value="sveu8jl3a3zv">
<input name="adblock_detected" value=""></form>
<script>var sec = 45;</script>"""
    form = plugin.findFormDownload2Free(_page(html))
    assert form is not None and form.getInputField("id").getValue() == "sveu8jl3a3zv"  # FREE1, not the F1 ad
    assert form.getInputField("adblock_detected").getValue() == "0"
    assert form.getInputField("download_free").getValue() == "1"
    assert plugin.regexWaittime(html) == "45"
    assert plugin.regexWaittime("$seconds.html( 30 );") == "30"
    offline = _page("<html></html>", "https://frdl.io/404.html")
    assert plugin.isOffline(DownloadLink(None, "https://frdl.io/sveu8jl3a3zv"), offline)


def test_usersdrive_sets_adblock_detected(monkeypatch):
    plugin = UsersdriveCom(PluginEnvironment())
    form = _page('<form method="POST"><input name="op" value="download2"><input name="adblock_detected" value="1">'
                 '</form>').getForm(0)
    monkeypatch.setattr("jdlite.plugins.templates.xfilesharingprobasic.XFileSharingProBasic.handleCaptcha",
                        lambda self, link, br, f: None)
    plugin.handleCaptcha(DownloadLink(None, "https://usersdrive.com/1zgrgh5tt7h4.html"), Browser(), form)
    assert form.getInputField("adblock_detected").getValue() == "0"
