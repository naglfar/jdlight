"""HTTP transfer engine (replacement for JD's RAFDownload).

Features: resume via ``.part`` + ``.part.json`` (chunk map), multiple
connections (HTTP range chunks), global speed limit, abort without losing
progress, a policy for existing files (skip, rename, overwrite) and
reservations so that two downloads never write the same ``.part`` file.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from typing import Callable, Dict, List, Optional

from ..i18n import _
from ..runtime.browser import Browser, URLConnection
from ..runtime.errors import AbortedException, LinkStatus, PluginException
from ..runtime.plugin import DownloadInterface, Plugin

log = logging.getLogger(__name__)

_BUF = 64 * 1024
#: "/" is the only character (besides NUL) that Linux forbids in names; it looks the same as
#: U+2044 FRACTION SLASH, which KDE Dolphin uses as replacement as well
FRACTION_SLASH = "\u2044"
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_WINDOWS_INVALID = re.compile(r'[\\:*?"<>|]')
_WINDOWS_RESERVED = re.compile(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$")
#: room for the ".part.json" suffix within the usual 255 byte limit of file names
_MAX_NAME_BYTES = 240

#: what to do if the target file exists already (setting ``if_file_exists``)
IF_EXISTS_SKIP = "skip"  # skip if the existing file has the expected size, else rename
IF_EXISTS_RENAME = "rename"  # save as "name (1).ext"
IF_EXISTS_OVERWRITE = "overwrite"
IF_EXISTS_CHOICES = (IF_EXISTS_SKIP, IF_EXISTS_RENAME, IF_EXISTS_OVERWRITE)


def same_size(path: str, size: int) -> bool:
    """True if ``path`` is a file of ``size`` bytes (``size`` unknown -> False)."""
    try:
        return size > 0 and os.path.isfile(path) and os.path.getsize(path) == size
    except OSError:
        return False


def _numbered(path: str, i: int) -> str:
    base, ext = os.path.splitext(path)
    return f"{base} ({i}){ext}"


def _part_owner(final_path: str) -> Optional[str]:
    """Owner (link URL) recorded in the resume data of ``final_path``'s ``.part`` file."""
    try:
        with open(final_path + ".part.json", encoding="utf-8") as fh:
            return json.load(fh).get("owner") or None
    except (OSError, ValueError, AttributeError):
        return None


class PathReservations:
    """Target paths of running downloads.

    A download reserves its target path before it opens the ``.part`` file.
    A path that another running download holds, or whose resume data belongs
    to another link, is not used: the download gets "name (1).ext" instead.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held: Dict[str, object] = {}

    def reserve(self, path: str, token: object, owner: str = "") -> str:
        with self._lock:
            candidate, i = path, 1
            while self._held.get(candidate, token) is not token or self._foreign(candidate, owner):
                candidate, i = _numbered(path, i), i + 1
            self._held[candidate] = token
            return candidate

    def release(self, path: str, token: object) -> None:
        with self._lock:
            if self._held.get(path) is token:
                del self._held[path]

    def held(self, path: str) -> bool:
        with self._lock:
            return path in self._held

    @staticmethod
    def _foreign(path: str, owner: str) -> bool:
        recorded = _part_owner(path)
        return bool(owner and recorded and recorded != owner)


#: shared by all downloads of the process
RESERVATIONS = PathReservations()


def sanitize_filename(name: str, windows: Optional[bool] = None) -> str:
    """Make a package or file name usable as a single path component.

    Linux/macOS: only "/" is replaced (by the look-alike fraction slash); all other characters
    stay. Control characters (newline, tab ...) are replaced by "_" on every platform.
    Windows: additionally \\ : * ? " < > | become "_" and reserved device names are prefixed.
    Leading dots are removed so that names never turn into hidden files or "." / "..".
    """
    if windows is None:
        windows = os.name == "nt"
    name = _CONTROL_CHARS.sub("_", name.replace("/", FRACTION_SLASH))
    if windows:
        name = _WINDOWS_INVALID.sub("_", name).rstrip(" .")
        if _WINDOWS_RESERVED.match(name):
            name = "_" + name
    name = name.strip().lstrip(".").strip()
    return _truncate_utf8(name, _MAX_NAME_BYTES) or "download"


def _truncate_utf8(name: str, max_bytes: int) -> str:
    """Shorten to max_bytes (UTF-8), keeping a short extension."""
    if len(name.encode("utf-8")) <= max_bytes:
        return name
    base, ext = os.path.splitext(name)
    if len(ext.encode("utf-8")) > 16:
        base, ext = name, ""
    budget = max_bytes - len(ext.encode("utf-8"))
    base = base.encode("utf-8")[:budget].decode("utf-8", errors="ignore").rstrip()
    return base + ext


class SpeedLimiter:
    """Shared token bucket; ``limit_bps <= 0`` disables limiting."""

    def __init__(self, limit_bps: int = 0):
        self.limit_bps = limit_bps
        self._lock = threading.Lock()
        self._allowance = 0.0
        self._last = time.monotonic()

    def consume(self, n: int, abort: threading.Event) -> None:
        while self.limit_bps > 0:
            with self._lock:
                now = time.monotonic()
                self._allowance = min(self.limit_bps, self._allowance + (now - self._last) * self.limit_bps)
                self._last = now
                if self._allowance >= n or self._allowance >= self.limit_bps:
                    self._allowance -= n
                    return
                missing = (n - self._allowance) / self.limit_bps
            if abort.wait(min(missing, 0.5)):
                return


@dataclass
class Chunk:
    start: int
    end: int  # inclusive, -1 = until EOF (unknown size)
    done: int = 0

    @property
    def remaining(self) -> int:
        return -1 if self.end < 0 else self.end - self.start + 1 - self.done

    @property
    def finished(self) -> bool:
        return self.end >= 0 and self.remaining <= 0


class SpeedMeter:
    """Bytes/s over the last seconds, counted where the data arrives.

    The bytes are summed in short buckets; a meter shared by several downloads (a package,
    all downloads) keeps a steady speed while many small files run one after another.
    """

    WINDOW = 3.0
    BUCKET = 0.25
    #: shorter spans are stretched to this, so the first chunks do not show a huge speed
    MIN_SPAN = 0.5

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: deque = deque()  # [bucket number, bytes]
        self._start: Optional[float] = None

    def add(self, n: int) -> None:
        now = self._clock()
        bucket = int(now / self.BUCKET)
        with self._lock:
            if self._start is None:
                self._start = now
            if self._buckets and self._buckets[-1][0] == bucket:
                self._buckets[-1][1] += n
            else:
                self._buckets.append([bucket, n])
            self._prune(now)

    def _prune(self, now: float) -> None:
        oldest = int((now - self.WINDOW) / self.BUCKET)
        while self._buckets and self._buckets[0][0] < oldest:
            self._buckets.popleft()

    def speed(self) -> float:
        now = self._clock()
        with self._lock:
            self._prune(now)
            if self._start is None or not self._buckets:
                return 0.0
            span = min(self.WINDOW, max(now - self._start, self.MIN_SPAN))
            return sum(b[1] for b in self._buckets) / span


class TransferProgress:
    """Bytes of one download; ``meters`` also count them (e.g. for its package and all downloads)."""

    def __init__(self, *meters: SpeedMeter) -> None:
        self.total = -1
        self.loaded = 0
        self.lock = threading.Lock()
        self.meter = SpeedMeter()
        self._meters = (self.meter, *meters)

    def add(self, n: int) -> None:
        with self.lock:
            self.loaded += n
        for meter in self._meters:
            meter.add(n)

    def speed(self) -> float:
        """Bytes/s over the last ~3 seconds."""
        return self.meter.speed()


class HttpDownloader:
    def __init__(self, dl: DownloadInterface, target_dir: str, progress: TransferProgress,
                 abort: threading.Event, limiter: Optional[SpeedLimiter] = None, default_chunks: int = 1,
                 on_filename: Optional[Callable[[str], None]] = None, if_exists: str = IF_EXISTS_RENAME,
                 reservations: Optional[PathReservations] = None):
        self.dl = dl
        self.target_dir = target_dir
        self.progress = progress
        self.abort = abort
        self.limiter = limiter or SpeedLimiter(0)
        self.default_chunks = max(1, default_chunks)
        self.on_filename = on_filename
        self._lock = threading.Lock()
        self._errors: List[BaseException] = []
        self.final_path: Optional[str] = None
        self.if_exists = if_exists
        self.reservations = reservations or RESERVATIONS
        #: owner recorded in the resume data: a ``.part`` file of another link is never resumed
        self.owner = dl.link.getPluginPatternMatcher() or ""
        #: True if the download was skipped because the file exists already
        self.skipped = False

    # ------------------------------------------------------------------
    def run(self) -> str:
        con = self.dl.getConnection()
        link = self.dl.link
        if not self.dl.plugin.looksLikeDownloadableContent(con):
            self.dl.plugin.handleDownloadConnectionErrors(self.dl.browser, con)
        name = link.forced_name or link.getFinalFileName() or Plugin.getFileNameFromConnection(con) or link.getName()
        name = sanitize_filename(name)
        if not link.forced_name:
            link.setFinalFileName(name)
        if self.on_filename:
            self.on_filename(name)
        os.makedirs(self.target_dir, exist_ok=True)
        final_path = os.path.join(self.target_dir, name)
        total = con.getCompleteContentLength()
        if self.if_exists == IF_EXISTS_SKIP and same_size(final_path, total):
            log.info("Skipping %s: the file exists already", final_path)
            con.disconnect()
            self.skipped = True
            self.final_path = final_path
            return final_path
        token = object()
        final_path = self.reservations.reserve(final_path, token, self.owner)
        try:
            return self._transfer(con, link, final_path, total)
        finally:
            self.reservations.release(final_path, token)

    def _transfer(self, con: URLConnection, link, final_path: str, total: int) -> str:
        part_path = final_path + ".part"
        meta_path = part_path + ".json"
        if total > 0 and link.getVerifiedFileSize() < 0 and not con.isContentDecoded():
            link.setVerifiedFileSize(total)
        url = con.getURL()
        resumable = self.dl.resumable and total > 0 and con.isResumeSupported() and not con.isContentDecoded()
        chunks = self._load_meta(meta_path, part_path, total) if resumable else None
        if chunks is None:
            n = self._chunk_count(total, resumable)
            chunks = self._split(total, n)
            with open(part_path, "wb") as fh:
                if total > 0:
                    fh.truncate(total)
        self.progress.total = total
        self.progress.loaded = sum(c.done for c in chunks)

        first_reusable = chunks[0].done == 0 and chunks[0].start == 0
        threads: List[threading.Thread] = []
        stop_meta = threading.Event()
        meta_thread = threading.Thread(target=self._meta_writer, args=(meta_path, chunks, total, stop_meta),
                                       daemon=True) if resumable else None
        if meta_thread:
            meta_thread.start()
        reused = False
        try:
            for idx, chunk in enumerate(chunks):
                if chunk.finished:
                    continue
                reuse = None
                if idx == 0 and first_reusable:
                    reuse, reused = con, True
                t = threading.Thread(target=self._run_chunk, args=(chunk, part_path, url, reuse), daemon=True)
                threads.append(t)
                t.start()
            if not reused:
                con.disconnect()
            for t in threads:
                while t.is_alive():
                    t.join(0.2)
        finally:
            stop_meta.set()
            if meta_thread:
                meta_thread.join()
            if resumable:
                self._write_meta(meta_path, chunks, total)
        if self.abort.is_set():
            raise AbortedException()
        if self._errors:
            err = self._errors[0]
            if isinstance(err, PluginException):
                raise err
            raise PluginException(LinkStatus.ERROR_DOWNLOAD_INCOMPLETE, _("Transfer failed: {error}").format(error=err), 30_000)
        loaded = sum(c.done for c in chunks)
        if total > 0 and loaded != total:
            raise PluginException(LinkStatus.ERROR_DOWNLOAD_INCOMPLETE, _("Incomplete: {loaded}/{total} bytes").format(loaded=loaded, total=total), 10_000)
        self._verify_hash(link, part_path)
        if self.if_exists != IF_EXISTS_OVERWRITE:
            final_path = _unique_path(final_path)
        os.replace(part_path, final_path)
        if os.path.exists(meta_path):
            os.remove(meta_path)
        self.final_path = final_path
        return final_path

    # ------------------------------------------------------------------
    @staticmethod
    def _verify_hash(link, path: str) -> None:
        """Compare with the MD5/SHA-256 the hoster published (JD: hash check after download)."""
        for algo, expected in (("sha256", link.sha256), ("md5", link.md5)):
            if not expected:
                continue
            digest = hashlib.new(algo)
            with open(path, "rb") as fh:
                for block in iter(lambda: fh.read(1024 * 1024), b""):
                    digest.update(block)
            if digest.hexdigest().lower() != expected.strip().lower():
                os.remove(path)
                for suffix in (".json",):
                    if os.path.exists(path + suffix):
                        os.remove(path + suffix)
                raise PluginException(LinkStatus.ERROR_DOWNLOAD_FAILED, f"{algo.upper()} mismatch (corrupt download)")
            log.info("%s ok for %s", algo.upper(), link.getName())
            return

    def _chunk_count(self, total: int, resumable: bool) -> int:
        if not resumable or total < 2 * 1024 * 1024:
            return 1
        # JD semantics: 0 = unlimited, -n = at most n, n > 0 = exactly n (1 = no chunking)
        mc = self.dl.max_chunks
        if mc == 0:
            wanted = self.default_chunks
        else:
            wanted = min(abs(mc), self.default_chunks)
        return max(1, min(wanted, 20))

    @staticmethod
    def _split(total: int, n: int) -> List[Chunk]:
        if total <= 0:
            return [Chunk(0, -1)]
        size = total // n
        chunks = []
        for i in range(n):
            start = i * size
            end = total - 1 if i == n - 1 else start + size - 1
            chunks.append(Chunk(start, end))
        return chunks

    def _load_meta(self, meta_path: str, part_path: str, total: int) -> Optional[List[Chunk]]:
        if not (os.path.exists(meta_path) and os.path.exists(part_path)):
            return None
        try:
            with open(meta_path, encoding="utf-8") as fh:
                meta = json.load(fh)
            if meta.get("total") != total:
                return None
            if meta.get("owner") and self.owner and meta["owner"] != self.owner:
                log.info("Not resuming %s: it belongs to %s", part_path, meta["owner"])
                return None
            chunks = [Chunk(**c) for c in meta["chunks"]]
            log.info("Resuming %s at %d bytes", part_path, sum(c.done for c in chunks))
            return chunks
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _write_meta(self, meta_path: str, chunks: List[Chunk], total: int) -> None:
        tmp = meta_path + ".tmp"
        with self._lock:
            data = {"total": total, "owner": self.owner, "chunks": [asdict(c) for c in chunks]}
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, meta_path)

    def _meta_writer(self, meta_path: str, chunks: List[Chunk], total: int, stop: threading.Event) -> None:
        while not stop.wait(1.0):
            try:
                self._write_meta(meta_path, chunks, total)
            except OSError:  # pragma: no cover - disk issues
                log.exception("Could not write resume data")

    def _run_chunk(self, chunk: Chunk, part_path: str, url: str, con: Optional[URLConnection]) -> None:
        own_con = con is None
        try:
            if own_con:
                br: Browser = self.dl.browser.cloneBrowser()
                req = br.createGetRequest(url)
                req.headers.put("Accept-Encoding", "identity")
                end = "" if chunk.end < 0 else str(chunk.end)
                req.headers.put("Range", f"bytes={chunk.start + chunk.done}-{end}")
                con = br.openRequestConnection(req, follow_redirects=True)
                if con.getResponseCode() != 206:
                    raise PluginException(LinkStatus.ERROR_DOWNLOAD_INCOMPLETE,
                                          _("Range request answered with {code}").format(code=con.getResponseCode()), 30_000)
            factory = self.dl.transform_factory
            transform = factory(chunk.start + chunk.done) if factory is not None else None
            with open(part_path, "r+b") as fh:
                fh.seek(chunk.start + chunk.done)
                for data in con.iter_content(_BUF):
                    if self.abort.is_set() or self._errors:
                        break
                    if chunk.end >= 0 and len(data) > chunk.remaining:
                        data = data[: chunk.remaining]
                    fh.write(transform.update(data) if transform is not None else data)
                    with self._lock:
                        chunk.done += len(data)
                    self.progress.add(len(data))
                    self.limiter.consume(len(data), self.abort)
                    if chunk.finished:
                        break
        except AbortedException:
            pass
        except BaseException as e:  # noqa: BLE001 - collected and re-raised in run()
            log.warning("Chunk %s failed: %s", chunk, e)
            self._errors.append(e)
        finally:
            if con is not None:
                con.disconnect()


def _unique_path(path: str) -> str:
    if not os.path.exists(path):
        return path
    i = 1
    while os.path.exists(_numbered(path, i)):
        i += 1
    return _numbered(path, i)
