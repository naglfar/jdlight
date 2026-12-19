"""Parallel downloads: fair across hosts, limits per host (plugin and setting)."""

import threading
import time

import pytest

from jdlite.core.controller import ACTIVE_STATES, DownloadController, download_host, site_of
from jdlite.core.settings import Settings
from jdlite.plugins.hoster.directhttp import DirectHTTP
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import DownloadLink, FilePackage
from jdlite.runtime.plugin import PluginForHost

RELEASE = threading.Event()


class Blocking(PluginForHost):
    """Stays in the download until the test releases it."""

    LIMIT = -1

    def getMaxSimultanFreeDownloadNum(self) -> int:
        return self.LIMIT

    def handleFree(self, link):
        while not RELEASE.wait(0.02):
            if self.isAbort():
                return


def _hoster(host: str, limit: int = -1):
    pattern = r"https://" + host.replace(".", r"\.") + r"/f/\d+"
    return type(host, (Blocking,), {"HOST": host, "NAMES": (host,), "PATTERNS": (pattern,), "LIMIT": limit})


ONE, TWO, THREE = _hoster("one.invalid"), _hoster("two.invalid"), _hoster("three.invalid")
STRICT = _hoster("strict.invalid", limit=1)


def _wait(pred, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def make(tmp_path):
    RELEASE.clear()
    controllers = []

    def make(**settings):
        reg = PluginRegistry()
        for plugin in (ONE, TWO, THREE, STRICT, DirectHTTP):
            reg.register(plugin)
        ctrl = DownloadController(reg, Settings(download_dir=str(tmp_path), **settings))
        controllers.append(ctrl)
        return ctrl

    yield make
    RELEASE.set()
    for ctrl in controllers:
        ctrl.shutdown()


def _add(ctrl, urls):
    links = []
    for url in urls:
        link = DownloadLink(None, url)
        plugin = ctrl.registry.find(url)
        link.host = plugin.NAMES[0]  # as the link grabber does
        links.append(link)
    return ctrl.add(links, FilePackage("pkg"))


def _active_hosts(ctrl):
    with ctrl.lock:
        return sorted(download_host(it) for it in ctrl.items if it.state in ACTIVE_STATES)


def test_other_hosts_are_not_stuck_behind_one_host(make):
    ctrl = make(max_parallel=3)
    # a long list from one host first, the other hosts at the end
    _add(ctrl, [f"https://one.invalid/f/{i}" for i in range(10)]
         + ["https://two.invalid/f/1", "https://three.invalid/f/1"])
    assert _wait(lambda: len(_active_hosts(ctrl)) == 3)
    time.sleep(0.3)
    assert _active_hosts(ctrl) == ["one.invalid", "three.invalid", "two.invalid"]


def test_free_slots_go_back_to_one_host_when_alone(make):
    ctrl = make(max_parallel=3)
    _add(ctrl, [f"https://one.invalid/f/{i}" for i in range(5)])
    assert _wait(lambda: len(_active_hosts(ctrl)) == 3)
    with ctrl.lock:  # in list order within a host
        assert [it.link.getPluginPatternMatcher()[-1] for it in ctrl.items if it.state in ACTIVE_STATES] \
            == ["0", "1", "2"]


def test_plugin_limit_per_host(make):
    ctrl = make(max_parallel=4)
    _add(ctrl, [f"https://strict.invalid/f/{i}" for i in range(4)] + ["https://one.invalid/f/1"])
    assert _wait(lambda: len(_active_hosts(ctrl)) == 2)
    time.sleep(0.3)
    assert _active_hosts(ctrl) == ["one.invalid", "strict.invalid"]


def test_user_limit_per_host(make):
    ctrl = make(max_parallel=5, max_per_host=2)
    _add(ctrl, [f"https://one.invalid/f/{i}" for i in range(4)]
         + [f"https://strict.invalid/f/{i}" for i in range(3)])
    assert _wait(lambda: len(_active_hosts(ctrl)) == 3)
    time.sleep(0.3)
    # the user's limit caps one.invalid; the plugin's lower limit stays for strict.invalid
    assert _active_hosts(ctrl) == ["one.invalid", "one.invalid", "strict.invalid"]


def test_direct_links_count_per_site():
    assert site_of("s8d10.turboimg.net") == site_of("s7d3.turboimg.net") == "turboimg.net"
    assert site_of("www.example.co.uk") == "example.co.uk"
    assert site_of("example.com") == "example.com"
    assert site_of("127.0.0.1") == "127.0.0.1"
    from jdlite.core.controller import DownloadItem

    link = DownloadLink(None, "https://s8d10.turboimg.net/sp/abc/a.jpg")
    link.host = "DirectHTTP"
    assert download_host(DownloadItem(link, FilePackage("p"))) == "turboimg.net"
