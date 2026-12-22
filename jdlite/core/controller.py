"""Download queue: scheduling, retries, persistence."""

from __future__ import annotations

import enum
import json
import logging
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional
from urllib.parse import urlparse

import requests

from ..i18n import N_, _
from ..plugins.registry import PluginRegistry
from ..runtime.captcha import CaptchaSolver, NoCaptchaSolver
from ..runtime.errors import AbortedException, LinkStatus, PluginException
from ..runtime.link import DownloadLink, FilePackage
from ..runtime.plugin import DownloadInterface, PluginEnvironment
from .downloader import IF_EXISTS_SKIP, HttpDownloader, SpeedLimiter, SpeedMeter, TransferProgress, same_size, \
    sanitize_filename
from .settings import Settings

log = logging.getLogger(__name__)

#: second-level labels under a country TLD that belong to the suffix (example.co.uk)
_SECOND_LEVEL = {"ac", "co", "com", "edu", "gov", "net", "or", "org"}


def site_of(hostname: str) -> str:
    """Domain a server belongs to: s8d10.turboimg.net -> turboimg.net, www.example.co.uk -> example.co.uk."""
    labels = hostname.lower().rstrip(".").split(".")
    if len(labels) <= 2 or all(label.isdigit() for label in labels):
        return ".".join(labels)
    keep = 3 if len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL else 2
    return ".".join(labels[-keep:])


def download_host(item: "DownloadItem") -> str:
    """Host whose limits a download counts against: the plugin's host, for direct links the site."""
    link = item.link
    if link.host == "DirectHTTP":
        return site_of(urlparse(link.getPluginPatternMatcher()).hostname or "") or link.host
    return link.host


class State(enum.Enum):
    QUEUED = N_("Queued")
    RUNNING = N_("Running")
    WAITING = N_("Waiting")
    CAPTCHA = N_("Captcha")
    DOWNLOADING = N_("Downloading")
    RETRY = N_("Retry")
    FINISHED = N_("Finished")
    FAILED = N_("Failed")
    OFFLINE = N_("Offline")
    STOPPED = N_("Stopped")
    DISABLED = N_("Disabled")


ACTIVE_STATES = {State.RUNNING, State.WAITING, State.CAPTCHA, State.DOWNLOADING}


class Category(enum.Enum):
    """Filter groups of the download list."""

    ALL = N_("All")
    WAITING = N_("Waiting")
    ACTIVE = N_("Active")
    FINISHED = N_("Finished")
    FAILED = N_("Failed")


def category_of(state: State) -> Category:
    if state in ACTIVE_STATES:
        return Category.ACTIVE
    if state == State.FINISHED:
        return Category.FINISHED
    if state in (State.FAILED, State.OFFLINE):
        return Category.FAILED
    return Category.WAITING  # queued, retry, stopped, disabled


@dataclass
class DownloadItem:
    link: DownloadLink
    package: FilePackage
    state: State = State.STOPPED
    message: str = ""
    retry_at: float = 0.0
    attempts: int = 0
    file_path: Optional[str] = None
    progress: Optional[TransferProgress] = None
    abort: Optional[threading.Event] = None
    wait_remaining_ms: int = 0

    @property
    def id(self) -> int:
        return self.link.id

    @property
    def loaded(self) -> int:
        return self.progress.loaded if self.progress else (self.link.getDownloadSize() if self.state == State.FINISHED else 0)

    def to_dict(self) -> dict:
        state = self.state
        if state in ACTIVE_STATES or state == State.RETRY:
            state = State.QUEUED
        return {"link": self.link.to_dict(), "package": self.package.id, "state": state.name,
                "message": self.message, "file_path": self.file_path}


#: message of downloads that were skipped because the file was already on disk
SKIPPED_EXISTS = N_("File already exists")


def link_dupe_id(plugin_cls, link: DownloadLink) -> str:
    """ID that is the same for all URLs of one file (JD: LinkID / dupe ID)."""
    if plugin_cls is not None:
        try:
            plugin = plugin_cls(PluginEnvironment())
            get = getattr(plugin, "getLinkID", None)
            if get is not None:
                return get(link) or link.getLinkID()
        except Exception:  # noqa: BLE001 - fall back to the URL
            log.debug("getLinkID failed for %s", link, exc_info=True)
    return link.getLinkID()


class DownloadController:
    MAX_ATTEMPTS = 5
    #: changes are written at most this often (seconds); writing the whole list after every
    #: finished file is too much with thousands of entries and many small downloads
    SAVE_DELAY = 2.0

    def __init__(self, registry: PluginRegistry, settings: Settings,
                 captcha_solver: Optional[CaptchaSolver] = None, state_file: Optional[str] = None):
        self.registry = registry
        self.settings = settings
        self.captcha_solver = captcha_solver or NoCaptchaSolver()
        self.state_file = state_file
        self.items: List[DownloadItem] = []
        self.packages: Dict[int, FilePackage] = {}
        self.lock = threading.RLock()
        self.limiter = SpeedLimiter(settings.speed_limit_kib * 1024)
        self.running = False
        self._listeners: List[Callable[[], None]] = []
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._threads: Dict[int, threading.Thread] = {}
        #: cached dupe IDs of the items (see link_dupe_id)
        self._dupe_ids: Dict[int, str] = {}
        #: getMaxSimultanFreeDownloadNum per plugin class (asked once, not on every scheduler pass)
        self._plugin_limits: Dict[type, int] = {}
        #: speed of all downloads and per package (steady across many short downloads)
        self.meter = SpeedMeter()
        self._package_meters: Dict[int, SpeedMeter] = {}
        #: one writer at a time; time of the first change not yet written (None: nothing to write)
        self._save_lock = threading.Lock()
        self._save_due: Optional[float] = None
        self._scheduler = threading.Thread(target=self._schedule_loop, name="scheduler", daemon=True)
        self._scheduler.start()

    # ---- listeners -------------------------------------------------------
    def add_listener(self, fn: Callable[[], None]) -> None:
        self._listeners.append(fn)

    def _changed(self) -> None:
        for fn in list(self._listeners):
            try:
                fn()
            except Exception:  # pragma: no cover
                log.exception("listener failed")

    # ---- list management -------------------------------------------------
    def add(self, links: List[DownloadLink], package: FilePackage, autostart: bool = True) -> List[DownloadItem]:
        with self.lock:
            if autostart:
                self.running = True
            self.packages[package.id] = package
            new = []
            for link in links:
                link._setFilePackage(package)
                item = DownloadItem(link, package, State.QUEUED if autostart else State.STOPPED)
                self.items.append(item)
                new.append(item)
        self.request_save()
        self._changed()
        self._wake.set()
        return new

    def remove(self, items: List[DownloadItem]) -> None:
        for it in items:
            self.stop_item(it)
        with self.lock:
            ids = {it.id for it in items}
            self.items = [it for it in self.items if it.id not in ids]
            for i in ids:
                self._dupe_ids.pop(i, None)
            used = {it.package.id for it in self.items}
            self.packages = {k: v for k, v in self.packages.items() if k in used}
        self.request_save()
        self._changed()

    def find_duplicate(self, link: DownloadLink, plugin_cls=None) -> Optional[DownloadItem]:
        """Item of the download list for the same file as ``link`` (other URL forms included)."""
        if plugin_cls is None:
            plugin_cls = self.registry.find(link.getPluginPatternMatcher())
        key = link_dupe_id(plugin_cls, link)
        with self.lock:
            items = list(self.items)
        for it in items:
            if it.link is link:
                continue
            known = self._dupe_ids.get(it.id)
            if known is None:
                known = self._dupe_ids[it.id] = link_dupe_id(
                    self.registry.find(it.link.getPluginPatternMatcher()), it.link)
            if known == key:
                return it
        return None

    def duplicate_message(self, link: DownloadLink, plugin_cls=None) -> Optional[str]:
        """Text for the link grabber if ``link`` is in the download list already, else None."""
        it = self.find_duplicate(link, plugin_cls)
        if it is None:
            return None
        return N_("Already downloaded") if it.state == State.FINISHED else N_("Already in downloads")

    def remove_finished(self) -> None:
        self.remove([it for it in self.items if it.state == State.FINISHED])

    def item(self, item_id: int) -> Optional[DownloadItem]:
        with self.lock:
            return next((it for it in self.items if it.id == item_id), None)

    # ---- control ---------------------------------------------------------
    def start_all(self) -> None:
        with self.lock:
            self.running = True
            for it in self.items:
                if it.state in (State.STOPPED, State.FAILED):
                    it.state, it.message, it.attempts = State.QUEUED, "", 0
        self._changed()
        self._wake.set()

    def stop_all(self) -> None:
        with self.lock:
            self.running = False
            for it in self.items:
                if it.state in ACTIVE_STATES or it.state in (State.QUEUED, State.RETRY):
                    self.stop_item(it)
        self._changed()

    def start_items(self, items: List[DownloadItem]) -> None:
        with self.lock:
            self.running = True
            for it in items:
                if it.state not in ACTIVE_STATES and it.state != State.FINISHED:
                    it.state, it.message, it.attempts, it.retry_at = State.QUEUED, "", 0, 0
        self._changed()
        self._wake.set()

    def stop_items(self, items: List[DownloadItem]) -> None:
        with self.lock:
            for it in items:
                self.stop_item(it)
        self._changed()

    def stop_item(self, it: DownloadItem) -> None:
        if it.abort is not None:
            it.abort.set()
        if it.state not in (State.FINISHED, State.OFFLINE):
            it.state = State.STOPPED
            it.message = ""

    def set_speed_limit(self, kib: int) -> None:
        self.settings.speed_limit_kib = kib
        self.limiter.limit_bps = kib * 1024

    def shutdown(self) -> None:
        self._stop.set()
        for it in self.items:
            if it.abort is not None:
                it.abort.set()
        self._wake.set()
        for t in list(self._threads.values()):
            t.join(timeout=5)
        self.save()

    # ---- scheduling ------------------------------------------------------
    def _schedule_loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(0.5)
            self._wake.clear()
            if self._stop.is_set():
                break
            try:
                self._schedule_once()
            except Exception:  # pragma: no cover
                log.exception("scheduler error")
            self._save_if_due()

    def _schedule_once(self) -> None:
        now = time.time()
        with self.lock:
            if not self.running:
                return
            active = [it for it in self.items if it.state in ACTIVE_STATES]
            free_slots = self.settings.max_parallel - len(active)
            if free_slots <= 0:
                return
            per_host: Dict[str, int] = {}
            for it in active:
                host = download_host(it)
                per_host[host] = per_host.get(host, 0) + 1
            # queued downloads with their plugin and host limit, in list order
            candidates = []
            for it in self.items:
                if it.state == State.RETRY and it.retry_at <= now:
                    it.state = State.QUEUED
                if it.state != State.QUEUED:
                    continue
                plugin_cls = self.registry.find(it.link.getPluginPatternMatcher())
                if plugin_cls is None:
                    it.state, it.message = State.FAILED, N_("No plugin")
                    continue
                candidates.append((it, plugin_cls, download_host(it), self._host_limit(plugin_cls)))
            # fair across hosts: each free slot goes to the first download of the host with the
            # fewest running downloads, so other hosts are not stuck behind a long list of one host
            while free_slots > 0:
                best = None
                for pos, (it, plugin_cls, host, limit) in enumerate(candidates):
                    running = per_host.get(host, 0)
                    if limit > 0 and running >= limit:
                        continue
                    if best is None or running < per_host.get(candidates[best][2], 0):
                        best = pos
                        if running == 0:
                            break
                if best is None:
                    break
                it, plugin_cls, host, _limit = candidates.pop(best)
                per_host[host] = per_host.get(host, 0) + 1
                free_slots -= 1
                it.state, it.message = State.RUNNING, N_("Starting")
                it.abort = threading.Event()
                t = threading.Thread(target=self._run_item, args=(it, plugin_cls), name=f"dl-{it.id}", daemon=True)
                self._threads[it.id] = t
                t.start()
        self._changed()

    def package_speed(self, package: FilePackage) -> float:
        meter = self._package_meters.get(package.id)
        return meter.speed() if meter is not None else 0.0

    def total_speed(self) -> float:
        return self.meter.speed()

    def _host_limit(self, plugin_cls) -> int:
        """Downloads per host at the same time (0 = no limit): the plugin's and the user's limit."""
        limit = self._plugin_limits.get(plugin_cls)
        if limit is None:
            try:
                limit = int(plugin_cls(PluginEnvironment()).getMaxSimultanFreeDownloadNum())
            except Exception:  # pragma: no cover - a broken plugin must not stop the scheduler
                log.exception("getMaxSimultanFreeDownloadNum of %s", plugin_cls.__name__)
                limit = 1
            self._plugin_limits[plugin_cls] = limit
        user = self.settings.max_per_host
        if limit > 0 and user > 0:
            return min(limit, user)
        return limit if limit > 0 else max(0, user)

    def _run_item(self, it: DownloadItem, plugin_cls) -> None:
        abort = it.abort
        assert abort is not None
        with self.lock:
            package_meter = self._package_meters.setdefault(it.package.id, SpeedMeter())
        it.progress = TransferProgress(package_meter, self.meter)

        def on_wait(link: DownloadLink, remaining_ms: int, message: str) -> None:
            it.wait_remaining_ms = remaining_ms
            if remaining_ms > 0:
                it.state = State.WAITING
                it.message = f"{message} {remaining_ms // 1000}s"
            else:
                it.state = State.RUNNING
                it.message = ""
            self._changed()

        class _SolverProxy(CaptchaSolver):
            def submit(inner, challenge):  # noqa: N805
                it.state, it.message = State.CAPTCHA, N_("Solve captcha")
                self._changed()
                self.captcha_solver.submit(challenge)

        skipped = False

        def handle_download(dl: DownloadInterface) -> None:
            nonlocal skipped
            it.state, it.message = State.DOWNLOADING, ""
            self._changed()
            target = self.target_dir(it)
            downloader = HttpDownloader(dl, target, it.progress, abort, self.limiter, self.settings.chunks,
                                        if_exists=self.settings.if_file_exists)
            it.file_path = dl.final_path = downloader.run()
            skipped = downloader.skipped

        env = PluginEnvironment(captcha_solver=_SolverProxy(), abort=abort, on_wait=on_wait,
                                download_handler=handle_download, is_download=True)
        try:
            existing = self._existing_file(it)
            if existing:
                # name and size are known from the link check: no need to wait for the hoster
                log.info("Skipping %s: %s exists already", it.link.getName(), existing)
                it.file_path, skipped = existing, True
            else:
                plugin = plugin_cls(env)
                plugin.run_download(it.link)
            if it.file_path is None:
                raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, _("Plugin did not start a download"))
            if skipped:
                it.progress = None  # shows the full size, nothing was transferred
            it.state, it.message = State.FINISHED, SKIPPED_EXISTS if skipped else ""
            log.info("Finished %s -> %s", it.link.getName(), it.file_path)
        except AbortedException:
            if it.state not in (State.FINISHED,):
                it.state, it.message = State.STOPPED, ""
        except PluginException as e:
            if abort.is_set():
                it.state, it.message = State.STOPPED, ""
            else:
                self._handle_plugin_error(it, e)
        except requests.RequestException as e:
            if abort.is_set():
                it.state, it.message = State.STOPPED, ""
            else:
                self._retry(it, _("Network error: {error}").format(error=type(e).__name__), 30_000)
        except Exception as e:  # noqa: BLE001
            log.exception("Plugin crashed for %s", it.link)
            it.state, it.message = State.FAILED, _("Plugin error: {error}").format(error=e)
        finally:
            it.wait_remaining_ms = 0
            self._threads.pop(it.id, None)
            self._dupe_ids.pop(it.id, None)  # the link check may have changed the ID
            self.request_save()
            self._changed()
            self._wake.set()

    def _existing_file(self, it: DownloadItem) -> Optional[str]:
        """Target file of a download that is complete on disk already (only with "skip" and a known name/size)."""
        if self.settings.if_file_exists != IF_EXISTS_SKIP:
            return None
        name = it.link.forced_name or it.link.getFinalFileName()
        size = it.link.getVerifiedFileSize()
        if not name or size <= 0:
            return None
        path = os.path.join(self.target_dir(it), sanitize_filename(name))
        return path if same_size(path, size) else None

    # ---- renaming --------------------------------------------------------
    def rename_item(self, it: DownloadItem, new_name: str) -> None:
        """Rename the target file; files already on disk (finished or partial) are renamed too.

        Raises ValueError with a user readable message if that is not possible.
        """
        new_name = new_name.strip()
        if not new_name:
            raise ValueError(_("The name must not be empty."))
        with self.lock:
            if it.state in ACTIVE_STATES:
                raise ValueError(_("Stop the download before renaming it."))
            disk_name = sanitize_filename(new_name)
            if it.state == State.FINISHED and it.file_path and os.path.exists(it.file_path):
                new_path = os.path.join(os.path.dirname(it.file_path), disk_name)
                if new_path != it.file_path:
                    if os.path.exists(new_path):
                        raise ValueError(_("A file named \"{name}\" already exists.").format(name=disk_name))
                    os.rename(it.file_path, new_path)
                    it.file_path = new_path
            else:
                folder = self.target_dir(it)
                old_part = os.path.join(folder, sanitize_filename(it.link.getName())) + ".part"
                new_part = os.path.join(folder, disk_name) + ".part"
                if os.path.exists(old_part) and old_part != new_part:
                    if os.path.exists(new_part):
                        raise ValueError(_("A partial download named \"{name}\" already exists.").format(name=disk_name))
                    os.rename(old_part, new_part)
                    if os.path.exists(old_part + ".json"):
                        os.replace(old_part + ".json", new_part + ".json")
            it.link.forced_name = new_name
        self.request_save()
        self._changed()

    def rename_package(self, package: FilePackage, new_name: str) -> None:
        """Rename a package; its subfolder is renamed as well if it already exists."""
        new_name = new_name.strip()
        if not new_name:
            raise ValueError(_("The name must not be empty."))
        with self.lock:
            items = [it for it in self.items if it.package is package]
            if any(it.state in ACTIVE_STATES for it in items):
                raise ValueError(_("Stop the downloads of this package before renaming it."))
            old_dir = self.target_dir(items[0]) if items else None
            old_name = package.name
            package.name = new_name
            new_dir = self.target_dir(items[0]) if items else None
            if old_dir and new_dir and old_dir != new_dir and os.path.isdir(old_dir):
                if os.path.exists(new_dir):
                    package.name = old_name
                    raise ValueError(_("The folder \"{folder}\" already exists.").format(folder=new_dir))
                os.rename(old_dir, new_dir)
                for it in items:
                    if it.file_path and it.file_path.startswith(old_dir + os.sep):
                        it.file_path = new_dir + it.file_path[len(old_dir):]
        self.request_save()
        self._changed()

    def target_dir(self, it: DownloadItem) -> str:
        """Download folder of an item: package folder if set, else the download folder (+ package subfolder)."""
        if it.package.download_directory:
            return it.package.download_directory
        base = it.package.base_directory or self.settings.download_dir
        if self.settings.subfolder_per_package and it.package.name:
            return os.path.join(base, sanitize_filename(it.package.name))
        return base

    def _retry(self, it: DownloadItem, message: str, wait_ms: int) -> None:
        it.attempts += 1
        if it.attempts >= self.MAX_ATTEMPTS:
            it.state, it.message = State.FAILED, message
            return
        it.state = State.RETRY
        it.retry_at = time.time() + max(wait_ms, 1000) / 1000.0
        it.message = message

    def _handle_plugin_error(self, it: DownloadItem, e: PluginException) -> None:
        msg = e.message or e.status.name
        log.info("PluginException for %s: %r", it.link, e)
        if e.status == LinkStatus.ERROR_FILE_NOT_FOUND:
            it.state, it.message = State.OFFLINE, N_("File not found")
            it.link.setAvailable(False)
        elif e.status in (LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE,
                          LinkStatus.ERROR_IP_BLOCKED, LinkStatus.ERROR_DOWNLOAD_INCOMPLETE,
                          LinkStatus.ERROR_DOWNLOAD_FAILED_TIMEOUT):
            self._retry(it, msg, e.wait_ms if e.wait_ms > 0 else 60_000)
        elif e.status in (LinkStatus.ERROR_CAPTCHA, LinkStatus.ERROR_RETRY):
            self._retry(it, msg if e.status == LinkStatus.ERROR_RETRY else N_("Captcha wrong/skipped"), 1000)
        elif e.status == LinkStatus.ERROR_PREMIUM:
            it.state, it.message = State.FAILED, msg if e.message else N_("Premium account required")
        else:
            it.state, it.message = State.FAILED, msg

    # ---- persistence -----------------------------------------------------
    def request_save(self) -> None:
        """Write the list soon (see SAVE_DELAY); the scheduler thread does the writing."""
        with self.lock:
            if self._save_due is None:
                self._save_due = time.monotonic() + self.SAVE_DELAY

    def _save_if_due(self) -> None:
        due = self._save_due
        if due is not None and time.monotonic() >= due:
            try:
                self.save()
            except OSError:
                log.exception("could not save the download list")

    def save(self) -> None:
        """Write the list now (also writes changes requested with request_save)."""
        if not self.state_file:
            return
        with self._save_lock:
            with self.lock:
                self._save_due = None
                data = {
                    "packages": [{"id": p.id, "name": p.name, "dir": p.download_directory, "base": p.base_directory}
                                 for p in self.packages.values()],
                    "items": [it.to_dict() for it in self.items],
                }
            folder = os.path.dirname(self.state_file)
            os.makedirs(folder, exist_ok=True)
            # json.dumps uses the C encoder; json.dump streams through the much slower Python one
            text = json.dumps(data, indent=1)
            fd, tmp = tempfile.mkstemp(prefix=os.path.basename(self.state_file) + ".", suffix=".tmp", dir=folder)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(text)
                os.replace(tmp, self.state_file)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise

    def load(self) -> None:
        if not self.state_file or not os.path.exists(self.state_file):
            return
        with open(self.state_file, encoding="utf-8") as fh:
            data = json.load(fh)
        id_map: Dict[int, FilePackage] = {}
        for p in data.get("packages", []):
            fp = FilePackage(p["name"], p.get("dir", ""), p.get("base", ""))
            id_map[p["id"]] = fp
            self.packages[fp.id] = fp
        for d in data.get("items", []):
            link = DownloadLink.from_dict(d["link"])
            fp = id_map.get(d["package"]) or FilePackage("Unknown")
            self.packages.setdefault(fp.id, fp)
            link._setFilePackage(fp)
            state = State[d.get("state", "STOPPED")]
            if state == State.QUEUED:
                state = State.STOPPED
            self.items.append(DownloadItem(link, fp, state, d.get("message", ""), file_path=d.get("file_path")))
        self._changed()
