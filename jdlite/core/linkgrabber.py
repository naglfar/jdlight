"""Linkgrabber: find URLs in text, assign plugins, run link checks."""

from __future__ import annotations

import concurrent.futures
import enum
import html
import logging
import re
import threading
from dataclasses import dataclass
from typing import Callable, List, Optional, Type

import requests

from ..plugins.registry import PluginRegistry
from ..runtime.errors import PluginException
from ..runtime.link import AvailableStatus, DownloadLink
from ..runtime.plugin import PluginEnvironment, PluginForHost

log = logging.getLogger(__name__)

_URL = re.compile(r"""(?:https?|ftp)://[^\s<>"'\]\[)(]+""", re.I)
_TRAILING = ".,;:!?"


def extract_urls(text: str) -> List[str]:
    """Find URLs in free text (also in HTML/BBCode), keep order, drop duplicates."""
    text = html.unescape(text or "")
    seen = set()
    urls = []
    for m in _URL.finditer(text):
        url = m.group(0).rstrip(_TRAILING)
        if url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


class CheckState(enum.Enum):
    PENDING = "Checking"
    ONLINE = "Online"
    OFFLINE = "Offline"
    UNKNOWN = "Unknown"
    UNSUPPORTED = "Unsupported"


@dataclass
class CrawledLink:
    link: DownloadLink
    plugin: Optional[Type[PluginForHost]]
    state: CheckState = CheckState.PENDING
    message: str = ""

    @property
    def id(self) -> int:
        return self.link.id


class LinkGrabber:
    def __init__(self, registry: PluginRegistry, threads: int = 4):
        self.registry = registry
        self.links: List[CrawledLink] = []
        self.lock = threading.RLock()
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=threads, thread_name_prefix="linkcheck")
        self._listeners: List[Callable[[], None]] = []

    def add_listener(self, fn: Callable[[], None]) -> None:
        self._listeners.append(fn)

    def _changed(self) -> None:
        for fn in list(self._listeners):
            fn()

    def add_text(self, text: str, include_unsupported: bool = False) -> List[CrawledLink]:
        added = []
        with self.lock:
            known = {c.link.getPluginPatternMatcher() for c in self.links}
            for url in extract_urls(text):
                if url in known:
                    continue
                plugin = self.registry.find(url)
                if plugin is None and not include_unsupported:
                    continue
                link = DownloadLink(plugin.NAMES[0] if plugin and plugin.NAMES else None, url)
                crawled = CrawledLink(link, plugin, CheckState.PENDING if plugin else CheckState.UNSUPPORTED)
                self.links.append(crawled)
                added.append(crawled)
        self._changed()
        for crawled in added:
            if crawled.plugin is not None:
                self._pool.submit(self._check, crawled)
        return added

    def _check(self, crawled: CrawledLink) -> None:
        assert crawled.plugin is not None
        try:
            plugin = crawled.plugin(PluginEnvironment())
            status = plugin.run_linkcheck(crawled.link)
            crawled.state = CheckState.ONLINE if status == AvailableStatus.TRUE else CheckState.UNKNOWN
        except PluginException as e:
            if crawled.link.availability == AvailableStatus.FALSE:
                crawled.state = CheckState.OFFLINE
            else:
                crawled.state, crawled.message = CheckState.UNKNOWN, e.message or e.status.name
        except requests.RequestException as e:
            crawled.state, crawled.message = CheckState.UNKNOWN, f"Network error: {type(e).__name__}"
        except Exception as e:  # noqa: BLE001
            log.exception("Link check crashed for %s", crawled.link)
            crawled.state, crawled.message = CheckState.UNKNOWN, f"Plugin error: {e}"
        self._changed()

    def recheck(self, items: List[CrawledLink]) -> None:
        for c in items:
            if c.plugin is not None:
                c.state, c.message = CheckState.PENDING, ""
                self._pool.submit(self._check, c)
        self._changed()

    def take(self, items: List[CrawledLink]) -> List[DownloadLink]:
        """Remove items from the grabber and return their DownloadLinks."""
        ids = {c.id for c in items}
        with self.lock:
            self.links = [c for c in self.links if c.id not in ids]
        self._changed()
        return [c.link for c in items if c.plugin is not None]

    def remove(self, items: List[CrawledLink]) -> None:
        self.take(items)

    def clear(self) -> None:
        with self.lock:
            self.links = []
        self._changed()

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


def guess_package_name(links: List[DownloadLink]) -> str:
    """Derive a package name from the first file name (strip part/extension)."""
    for link in links:
        name = link.getName()
        if name:
            name = re.sub(r"(\.part\d+)?\.(rar|zip|7z|r\d\d|\d{3})$", "", name, flags=re.I)
            name = re.sub(r"\.[A-Za-z0-9]{2,4}$", "", name)
            return name or "Package"
    return "Package"
