"""Linkgrabber: find URLs in text, assign plugins, run link checks."""

from __future__ import annotations

import concurrent.futures
import enum
import html
import logging
import re
import threading
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Set, Type

import requests

from ..i18n import N_, _
from ..plugins.registry import PluginRegistry
from ..runtime.errors import LinkStatus, PluginException
from ..runtime.link import AvailableStatus, DownloadLink, FilePackage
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
    #: placeholder of a page a crawler is still working on (replaced by its results)
    COLLECTING = N_("Collecting")
    UNCHECKED = N_("Not checked")
    PENDING = N_("Checking")
    ONLINE = N_("Online")
    OFFLINE = N_("Offline")
    UNKNOWN = N_("Unknown")
    UNSUPPORTED = N_("Unsupported")


@dataclass
class CrawledLink:
    link: DownloadLink
    plugin: Optional[Type[PluginForHost]]
    state: CheckState = CheckState.PENDING
    message: str = ""
    #: ticked in the "Add links" dialog (only ticked links are added)
    checked: bool = True
    #: set if the file is in the download list already ("Already in downloads"/"Already downloaded")
    duplicate: str = ""

    @property
    def id(self) -> int:
        return self.link.id

    @property
    def package_name(self) -> str:
        """Package given by a crawler (e.g. the forum post title), else empty."""
        fp = self.link.getFilePackage()
        return fp.getName() if fp is not None else ""

    @property
    def group_name(self) -> str:
        """Package this link is shown in and added to: crawler package, else derived from the file name."""
        return self.package_name or guess_package_name([self.link])


#: crawlers may return links to further crawlers; stop after this many levels
MAX_CRAWL_DEPTH = 5
#: crawler jobs that run at the same time (all hosts) ...
CRAWL_THREADS = 8
#: ... and per crawler plugin (a plugin may lower it with MAX_CONCURRENT_CRAWLS)
CRAWLS_PER_PLUGIN = 4


@dataclass
class Progress:
    """Jobs of the current run (counted since the grabber was last idle)."""

    total: int = 0
    done: int = 0

    @property
    def running(self) -> int:
        return self.total - self.done


class LinkGrabber:
    def __init__(self, registry: PluginRegistry, threads: int = 4, auto_check: bool = True,
                 duplicate_check: Optional[Callable[[DownloadLink, Optional[Type[PluginForHost]]], Optional[str]]] = None):
        self.registry = registry
        #: returns a message if a link is in the download list already (DownloadController.duplicate_message)
        self.duplicate_check = duplicate_check
        #: check new links right away; otherwise they stay "Not checked" until check() is called
        self.auto_check = auto_check
        self.links: List[CrawledLink] = []
        self.lock = threading.RLock()
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=threads, thread_name_prefix="linkcheck")
        self._crawl_pool = concurrent.futures.ThreadPoolExecutor(max_workers=CRAWL_THREADS,
                                                                 thread_name_prefix="crawler")
        self._crawl_slots: Dict[type, threading.Semaphore] = {}
        self._listeners: List[Callable[[], None]] = []
        self._seen: Set[str] = set()
        #: number of crawler jobs that are still running or queued
        self.crawling = 0
        #: crawler jobs (pages) and link checks of the current run, for a progress display
        self.crawl_progress = Progress()
        self.check_progress = Progress()
        #: set by stop_collecting(); every run of crawlers gets a fresh one
        self._crawl_abort = threading.Event()
        self._idle = threading.Condition(self.lock)

    def add_listener(self, fn: Callable[[], None]) -> None:
        self._listeners.append(fn)

    def _changed(self) -> None:
        for fn in list(self._listeners):
            fn()

    def add_text(self, text: str, include_unsupported: bool = False) -> List[CrawledLink]:
        """Add all URLs found in ``text``.

        URLs handled by a hoster plugin are added and checked right away (and
        returned); URLs handled by a crawler plugin are crawled in the
        background and their results are added when they arrive.
        """
        added = []
        for url in extract_urls(text):
            crawled = self._add_link(DownloadLink(None, url), depth=0, include_unsupported=include_unsupported)
            if crawled is not None:
                added.append(crawled)
        self._changed()
        return added

    def _add_link(self, link: DownloadLink, depth: int, include_unsupported: bool = False) -> Optional[CrawledLink]:
        url = link.getPluginPatternMatcher()
        with self.lock:
            if url in self._seen:
                return None
            self._seen.add(url)
        crawler = self.registry.find_crawler(url)
        if crawler is not None and depth < MAX_CRAWL_DEPTH:
            # placeholder row right away: the page shows up before the crawler has finished
            if crawler.NAMES and not link.host:
                link.host = crawler.NAMES[0]
            placeholder = CrawledLink(link, None, CheckState.COLLECTING)
            with self.lock:
                if self.crawling == 0:
                    self.crawl_progress = Progress()
                    if self.check_progress.running <= 0:
                        self.check_progress = Progress()
                self.crawling += 1
                self.crawl_progress.total += 1
                self.links.append(placeholder)
                abort = self._crawl_abort
            self._crawl_pool.submit(self._crawl, crawler, placeholder, depth, abort)
            return None
        plugin = self.registry.find(url)
        if plugin is None and not include_unsupported:
            return None
        if plugin is not None and plugin.NAMES:
            link.host = plugin.NAMES[0]
        if plugin is None:
            state = CheckState.UNSUPPORTED
        else:
            state = CheckState.PENDING if self.auto_check else CheckState.UNCHECKED
        crawled = CrawledLink(link, plugin, state)
        if plugin is not None:
            self._mark_duplicate(crawled)
        with self.lock:
            self.links.append(crawled)
            if state == CheckState.PENDING:
                self._count_check()
        if state == CheckState.PENDING:
            self._pool.submit(self._check, crawled)
        return crawled

    def _count_check(self) -> None:
        """A link check starts (call with the lock held)."""
        # a new run starts only when nothing is going on (crawlers add checks while they work)
        if self.check_progress.running <= 0 and self.crawling == 0:
            self.check_progress = Progress()
        self.check_progress.total += 1

    def _crawl_slot(self, crawler) -> threading.Semaphore:
        with self.lock:
            slot = self._crawl_slots.get(crawler)
            if slot is None:
                limit = getattr(crawler, "MAX_CONCURRENT_CRAWLS", CRAWLS_PER_PLUGIN)
                slot = self._crawl_slots[crawler] = threading.Semaphore(max(1, limit))
            return slot

    def _crawl(self, crawler, placeholder: CrawledLink, depth: int, abort: threading.Event) -> None:
        source = placeholder.link
        url = source.getPluginPatternMatcher()
        parent_package = source.getFilePackage()

        def accept(results: List[DownloadLink]) -> None:
            if abort.is_set():
                return
            for result in results:
                if result.getFilePackage() is None and parent_package is not None:
                    result._setFilePackage(parent_package)
                self._add_link(result, depth + 1)
            self._changed()

        failed = None
        slot = self._crawl_slot(crawler)
        try:
            # wait for a free slot of this crawler (one host is not hit by all threads at once)
            while not slot.acquire(timeout=0.5):
                if abort.is_set():
                    return
            try:
                if abort.is_set():
                    return
                plugin = crawler(PluginEnvironment(on_crawled=accept, abort=abort))
                log.info("Crawling %s with %s", url, crawler.__name__)
                accept(plugin.run_crawl(url))  # results that were distributed early are skipped as duplicates
            finally:
                slot.release()
        except PluginException as e:
            state = CheckState.OFFLINE if e.status == LinkStatus.ERROR_FILE_NOT_FOUND else CheckState.UNKNOWN
            failed = (state, e.message or e.status.name)
        except requests.RequestException as e:
            failed = (CheckState.UNKNOWN, _("Network error: {error}").format(error=type(e).__name__))
        except Exception as e:  # noqa: BLE001
            if not abort.is_set():
                log.exception("Crawler crashed for %s", url)
            failed = (CheckState.UNKNOWN, _("Crawler error: {error}").format(error=e))
        finally:
            with self.lock:
                if failed is not None and not abort.is_set():
                    # the placeholder stays as the failed entry
                    placeholder.state, placeholder.message = failed
                else:
                    self.links = [c for c in self.links if c is not placeholder]
                self.crawling -= 1
                self.crawl_progress.done += 1
                self._idle.notify_all()
            self._changed()

    def stop_collecting(self) -> None:
        """Stop all crawlers: queued pages are dropped, running crawlers stop at their next step."""
        with self.lock:
            self._crawl_abort.set()
            self._crawl_abort = threading.Event()
            self.links = [c for c in self.links if c.state != CheckState.COLLECTING]
        self._changed()

    def wait_idle(self, timeout: Optional[float] = None) -> bool:
        """Wait until all crawlers and link checks have finished."""
        import time

        end = None if timeout is None else time.monotonic() + timeout
        with self.lock:
            while self.crawling > 0 or any(c.state == CheckState.PENDING for c in self.links):
                remaining = None if end is None else end - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return False
                self._idle.wait(0.2 if remaining is None else min(0.2, remaining))
        return True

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
            crawled.state, crawled.message = CheckState.UNKNOWN, _("Network error: {error}").format(error=type(e).__name__)
        except Exception as e:  # noqa: BLE001
            log.exception("Link check crashed for %s", crawled.link)
            crawled.state, crawled.message = CheckState.UNKNOWN, _("Plugin error: {error}").format(error=e)
        self._mark_duplicate(crawled)  # some hosts only know the file ID after the check
        with self.lock:
            self.check_progress.done += 1
        self._changed()

    def _mark_duplicate(self, crawled: CrawledLink) -> None:
        """Mark (and untick) links whose file is in the download list already."""
        if self.duplicate_check is None or crawled.duplicate:
            return
        try:
            message = self.duplicate_check(crawled.link, crawled.plugin)
        except Exception:  # noqa: BLE001
            log.exception("Duplicate check failed for %s", crawled.link)
            return
        if message:
            crawled.duplicate = message
            crawled.checked = False

    def check_unchecked(self) -> None:
        """Start the online check of all links that have not been checked yet."""
        with self.lock:
            items = [c for c in self.links if c.state == CheckState.UNCHECKED]
        self.recheck(items)

    def recheck(self, items: List[CrawledLink]) -> None:
        for c in items:
            if c.plugin is not None and c.state != CheckState.PENDING:
                c.state, c.message = CheckState.PENDING, ""
                with self.lock:
                    self._count_check()
                self._pool.submit(self._check, c)
        self._changed()

    def rename_link(self, crawled: CrawledLink, new_name: str) -> None:
        new_name = new_name.strip()
        if not new_name:
            raise ValueError(_("The name must not be empty."))
        crawled.link.forced_name = new_name
        self._changed()

    def rename_group(self, items: List[CrawledLink], new_name: str) -> None:
        """Give all links of a link grabber package a new (shared) package."""
        new_name = new_name.strip()
        if not new_name:
            raise ValueError(_("The name must not be empty."))
        old = items[0].link.getFilePackage() if items else None
        package = FilePackage(new_name)
        if old is not None:
            package.comment = old.comment
        with self.lock:
            for c in items:
                c.link._setFilePackage(package)
        self._changed()

    def collecting_groups(self) -> Set[str]:
        """Packages in which a crawler is still collecting links (they are not added yet)."""
        with self.lock:
            return {c.group_name for c in self.links if c.state == CheckState.COLLECTING}

    def addable(self, include_unchecked: bool = False) -> List[CrawledLink]:
        """Links the "Add" button takes: ticked, supported by a plugin and not offline.

        Without ``include_unchecked`` only links whose online check has finished are taken.
        Packages that are still being collected are left out as a whole.
        """
        states = {CheckState.ONLINE, CheckState.UNKNOWN}
        if include_unchecked:
            states |= {CheckState.UNCHECKED, CheckState.PENDING}
        with self.lock:
            collecting = self.collecting_groups()
            return [c for c in self.links if c.checked and c.plugin is not None and c.state in states
                    and c.group_name not in collecting]

    def take(self, items: List[CrawledLink]) -> List[DownloadLink]:
        """Remove items from the grabber and return their DownloadLinks."""
        ids = {c.id for c in items}
        with self.lock:
            self.links = [c for c in self.links if c.id not in ids]
            # allow adding the same URLs again later
            self._seen -= {c.link.getPluginPatternMatcher() for c in items}
        self._changed()
        return [c.link for c in items if c.plugin is not None]

    def remove(self, items: List[CrawledLink]) -> None:
        self.take(items)

    def clear(self) -> None:
        self.stop_collecting()
        with self.lock:
            self.links = []
            self._seen.clear()
        self._changed()

    def shutdown(self) -> None:
        self._crawl_pool.shutdown(wait=False, cancel_futures=True)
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
