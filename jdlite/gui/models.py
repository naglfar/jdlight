"""Qt tree models: packages with their links, for the download list and the link grabber."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional, Sequence, Tuple

from PySide6.QtCore import QAbstractItemModel, QModelIndex, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette

from ..core.controller import ACTIVE_STATES, DownloadController, DownloadItem, State
from ..core.linkgrabber import CheckState, CrawledLink, LinkGrabber
from ..i18n import N_, _, ngettext
from ..runtime.encoding import format_size

#: role that returns sortable raw values (numbers for sizes/progress/speed)
SORT_ROLE = Qt.UserRole + 1
GREEN = QColor("#2e7d32")
RED = QColor("#c62828")


def format_speed(bps: float) -> str:
    return "" if bps <= 0 else f"{format_size(int(bps))}/s"


def check_count_text(state: CheckState, n: int) -> str:
    """"3 online", "1 offline" ... for the package rows of the link grabber."""
    texts = {
        CheckState.COLLECTING: ngettext("{n} page being collected", "{n} pages being collected", n),
        CheckState.UNCHECKED: ngettext("{n} not checked", "{n} not checked", n),
        CheckState.PENDING: ngettext("{n} checking", "{n} checking", n),
        CheckState.ONLINE: ngettext("{n} online", "{n} online", n),
        CheckState.OFFLINE: ngettext("{n} offline", "{n} offline", n),
        CheckState.UNKNOWN: ngettext("{n} unknown", "{n} unknown", n),
        CheckState.UNSUPPORTED: ngettext("{n} unsupported", "{n} unsupported", n),
    }
    return texts[state].format(n=n)


def format_eta(seconds: float) -> str:
    if seconds <= 0 or seconds > 30 * 86400:
        return ""
    seconds = math.ceil(seconds)  # "0:01" for the last second, never "0:00" while running
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _size_text(total: int, unknown: bool) -> str:
    """Package size: "?" if nothing is known, "x MiB+" if some sizes are still unknown."""
    if total <= 0:
        return "?" if unknown else format_size(0)
    return format_size(total) + ("+" if unknown else "")


@dataclass
class Group:
    key: Any
    name: str
    children: List[Any] = field(default_factory=list)


@dataclass
class GroupSummary:
    """Package columns of the download list, computed once per refresh."""

    loaded: int
    total: int
    unknown: bool
    speed: float
    progress: int
    remaining: Optional[int]
    finished: int
    failed: int
    hosts: str


class PackageTreeModel(QAbstractItemModel):
    """Two-level model: package rows (internalId 0) with link rows (internalId = package row + 1)."""

    HEADERS: Sequence[str] = ()

    def __init__(self) -> None:
        super().__init__()
        self.groups: List[Group] = []
        #: called as handler(kind, obj, new_name) when a name is edited (F2 / "Rename");
        #: returns an error message or None
        self.rename_handler: Optional[Callable[[str, Any, str], Optional[str]]] = None

    # ---- to implement ----------------------------------------------------
    def build_groups(self) -> List[Group]:
        raise NotImplementedError

    def group_data(self, group: Group, col: int, role: int) -> Any:
        raise NotImplementedError

    def item_data(self, item: Any, col: int, role: int) -> Any:
        raise NotImplementedError

    @staticmethod
    def item_key(item: Any) -> Any:
        return item.id

    # ---- structure -------------------------------------------------------
    def refresh(self) -> None:
        new = self.build_groups()
        old_shape = [(g.key, [self.item_key(c) for c in g.children]) for g in self.groups]
        new_shape = [(g.key, [self.item_key(c) for c in g.children]) for g in new]
        if old_shape != new_shape:
            self.beginResetModel()
            self.groups = new
            self.endResetModel()
            return
        self.groups = new
        last_col = len(self.HEADERS) - 1
        if self.groups:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.groups) - 1, last_col))
        for row, group in enumerate(self.groups):
            if group.children:
                parent = self.index(row, 0)
                self.dataChanged.emit(self.index(0, 0, parent), self.index(len(group.children) - 1, last_col, parent))

    def index(self, row: int, column: int, parent: QModelIndex = QModelIndex()) -> QModelIndex:  # noqa: B008
        if not parent.isValid():
            if 0 <= row < len(self.groups):
                return self.createIndex(row, column, 0)
            return QModelIndex()
        if parent.internalId() == 0 and 0 <= parent.row() < len(self.groups):
            if 0 <= row < len(self.groups[parent.row()].children):
                return self.createIndex(row, column, parent.row() + 1)
        return QModelIndex()

    def parent(self, index: QModelIndex = QModelIndex()) -> QModelIndex:  # noqa: B008
        if not index.isValid() or index.internalId() == 0:
            return QModelIndex()
        return self.createIndex(index.internalId() - 1, 0, 0)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008
        if not parent.isValid():
            return len(self.groups)
        if parent.internalId() == 0 and parent.column() == 0 and 0 <= parent.row() < len(self.groups):
            return len(self.groups[parent.row()].children)
        return 0

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008
        return len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return _(self.HEADERS[section])
        return None

    def object_at(self, index: QModelIndex) -> Tuple[str, Any]:
        """("group", Group) or ("item", item)."""
        if index.internalId() == 0:
            return "group", self.groups[index.row()]
        return "item", self.groups[index.internalId() - 1].children[index.row()]

    def edit_name(self, kind: str, obj: Any) -> str:
        """Plain name shown in the editor."""
        if kind == "group":
            return obj.name
        return self.item_link(obj).getName()

    @staticmethod
    def item_link(item: Any):
        return item.link

    def flags(self, index: QModelIndex):
        flags = super().flags(index)
        if index.isValid() and index.column() == 0 and self.rename_handler is not None:
            flags |= Qt.ItemIsEditable
        return flags

    def setData(self, index: QModelIndex, value: Any, role=Qt.EditRole) -> bool:
        if role != Qt.EditRole or not index.isValid() or index.column() != 0 or self.rename_handler is None:
            return False
        kind, obj = self.object_at(index)
        new_name = str(value).strip()
        if new_name == self.edit_name(kind, obj):
            return False
        error = self.rename_handler(kind, obj, new_name)
        if error:
            return False
        self.dataChanged.emit(index, index)
        return True

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        kind, obj = self.object_at(index)
        if role == Qt.EditRole:
            return self.edit_name(kind, obj) if index.column() == 0 else None
        if role == Qt.FontRole and kind == "group":
            from PySide6.QtGui import QFont

            font = QFont()
            font.setBold(True)
            return font
        if kind == "group":
            return self.group_data(obj, index.column(), role)
        return self.item_data(obj, index.column(), role)


# ---------------------------------------------------------------------------
# downloads
# ---------------------------------------------------------------------------
class DownloadTreeModel(PackageTreeModel):
    HEADERS = (N_("Name"), N_("Host"), N_("Size"), N_("Progress"), N_("Speed"), N_("ETA"), N_("Status"))
    PROGRESS_COLUMN = 3

    def __init__(self, controller: DownloadController):
        super().__init__()
        self.controller = controller
        self._speeds: dict = {}
        self._package_speeds: dict = {}
        #: active downloads per package as shown, and when the package last had one (see ACTIVE_HOLD)
        self._package_active: dict = {}
        self._last_active: dict = {}
        self._clock: Callable[[], float] = time.monotonic
        self._summaries: dict = {}

    #: a package keeps showing "Downloading" this long after its last active download, so that
    #: many small files do not make it flicker between "Downloading" and "x/y finished"
    ACTIVE_HOLD = 1.5

    def build_groups(self) -> List[Group]:
        self._speeds = {it.id: (it.progress.speed() if it.progress and it.state == State.DOWNLOADING else 0.0)
                        for it in self.controller.items}
        groups: dict = {}
        self._package_speeds = {}
        for it in list(self.controller.items):
            group = groups.get(it.package.id)
            if group is None:
                group = groups[it.package.id] = Group(it.package.id, it.package.name)
                self._package_speeds[it.package.id] = self.controller.package_speed(it.package)
            group.children.append(it)
        now = self._clock()
        self._package_active = {}
        for key, group in groups.items():
            active = sum(1 for it in group.children if it.state in ACTIVE_STATES)
            if active:
                self._last_active[key] = (now, active)
            else:
                since, last = self._last_active.get(key, (0.0, 0))
                if now - since < self.ACTIVE_HOLD and any(
                        it.state in (State.QUEUED, State.RETRY) for it in group.children):
                    active = last  # the next file is about to start
            self._package_active[key] = active
        self._summaries = {}  # filled on first use, until the next refresh
        return list(groups.values())

    def speed_of(self, item: DownloadItem) -> float:
        return self._speeds.get(item.id, 0.0)

    @staticmethod
    def _loaded_total(item: DownloadItem) -> Tuple[int, int]:
        total = item.progress.total if item.progress and item.progress.total > 0 else item.link.getDownloadSize()
        if item.state == State.FINISHED:
            return max(total, 0), max(total, 0)
        return (item.progress.loaded if item.progress else 0), total

    def progress_of(self, item: DownloadItem) -> int:
        if item.state == State.FINISHED:
            return 100
        loaded, total = self._loaded_total(item)
        return min(100, int(loaded * 100 / total)) if total > 0 else 0

    def _summarize(self, group: Group) -> "GroupSummary":
        """All package columns in one pass over the files (the view asks for every cell and role)."""
        items: List[DownloadItem] = group.children
        loaded = total = sized = finished = failed = 0
        unknown_loaded: List[int] = []
        open_known = open_unknown = 0  # bytes left of files with a known size, files without one
        hosts = set()
        for it in items:
            hosts.add(it.link.host)
            done, size = self._loaded_total(it)
            state = it.state
            if state == State.FINISHED:
                finished += 1
            elif state in (State.FAILED, State.OFFLINE):
                failed += 1
            if size > 0:
                sized += 1
                loaded, total = loaded + done, total + size
            else:
                unknown_loaded.append(done)
            if state not in (State.FINISHED, State.FAILED, State.OFFLINE):
                if size > 0:
                    open_known += max(0, size - done)
                else:
                    open_unknown += 1
        # files of unknown size count with the average known size: direct links only learn
        # their size when they start, so a package of small images would otherwise show
        # progress and ETA of the running files only
        progress, remaining = 0, None
        if sized:
            average = total / sized
            remaining = int(open_known + open_unknown * average)
            all_total = total + average * len(unknown_loaded)
            all_loaded = loaded + sum(min(done, average) for done in unknown_loaded)
            progress = min(99, int(all_loaded * 100 / all_total)) if all_total > 0 else 0
        if items and finished == len(items):
            progress = 100
        # the package's own meter: steady while many small files run one after another
        speed = self._package_speeds.get(group.key, 0.0) if self._package_active.get(group.key) else 0.0
        return GroupSummary(loaded, total, bool(unknown_loaded), speed, progress, remaining, finished, failed,
                            ", ".join(sorted(hosts)))

    def summary(self, group: Group) -> "GroupSummary":
        summary = self._summaries.get(group.key)
        if summary is None:
            summary = self._summaries[group.key] = self._summarize(group)
        return summary

    def group_data(self, group: Group, col: int, role: int) -> Any:
        if role not in (Qt.DisplayRole, SORT_ROLE, Qt.ToolTipRole, Qt.ForegroundRole):
            return None
        sm = self.summary(group)
        count = len(group.children)
        if role == Qt.ForegroundRole:
            if col == 6 and sm.finished == count:
                return GREEN
            if col == 6 and sm.failed:
                return RED
            return None
        if role == Qt.ToolTipRole:
            return group.name
        if col == 0:
            return f"{group.name}  ({count})" if role == Qt.DisplayRole else group.name.lower()
        if col == 1:
            return sm.hosts
        if col == 2:
            return _size_text(sm.total, sm.unknown) if role == Qt.DisplayRole else sm.total
        if col == 3:
            return sm.progress
        if col == 4:
            return format_speed(sm.speed) if role == Qt.DisplayRole else sm.speed
        if col == 5:
            return format_eta(sm.remaining / sm.speed) if sm.speed > 0 and sm.remaining is not None else ""
        if col == 6:
            active = self._package_active.get(group.key, 0)
            parts = [_("{finished}/{total} finished").format(finished=sm.finished, total=count)]
            if active:
                parts.insert(0, _("Downloading ({n})").format(n=active))
            if sm.failed:
                parts.append(ngettext("{n} failed", "{n} failed", sm.failed).format(n=sm.failed))
            return ", ".join(parts)
        return None

    def item_data(self, item: DownloadItem, col: int, role: int) -> Any:
        if role == Qt.ToolTipRole:
            return f"{item.link.getPluginPatternMatcher()}\n{_(item.message) if item.message else ''}"
        if role == Qt.ForegroundRole:
            if col == 6 and item.state == State.FINISHED:
                return GREEN
            if col == 6 and item.state in (State.FAILED, State.OFFLINE):
                return RED
            return None
        if role not in (Qt.DisplayRole, SORT_ROLE):
            return None
        speed = self.speed_of(item)
        if col == 0:
            return item.link.getName() if role == Qt.DisplayRole else item.link.getName().lower()
        if col == 1:
            return item.link.host
        if col == 2:
            size = item.link.getDownloadSize()
            return format_size(size) if role == Qt.DisplayRole else size
        if col == 3:
            return self.progress_of(item)
        if col == 4:
            return format_speed(speed) if role == Qt.DisplayRole else speed
        if col == 5:
            loaded, total = self._loaded_total(item)
            return format_eta((total - loaded) / speed) if speed > 0 and total > 0 else ""
        if col == 6:
            return _(item.state.value) + (f": {_(item.message)}" if item.message else "")
        return None


# ---------------------------------------------------------------------------
# link grabber
# ---------------------------------------------------------------------------
class LinkGrabberTreeModel(PackageTreeModel):
    HEADERS = (N_("Name"), N_("Host"), N_("Size"), N_("Status"), N_("URL"))

    def __init__(self, grabber: LinkGrabber):
        super().__init__()
        self.grabber = grabber
        #: packages in which crawlers are still collecting: shown unticked and greyed out
        self.collecting: set = set()
        #: current frame of the activity indicator in the status column of those packages
        self.spinner_frame = 0

    def is_collecting(self, kind: str, obj) -> bool:
        return (obj.name if kind == "group" else obj.group_name) in self.collecting

    # ---- tick boxes (which links are added) ------------------------------
    def flags(self, index: QModelIndex):
        flags = super().flags(index)
        if index.isValid() and index.column() == 0 and not self.is_collecting(*self.object_at(index)):
            flags |= Qt.ItemIsUserCheckable
        return flags

    @staticmethod
    def _group_check_state(group: Group):
        checked = sum(1 for c in group.children if c.checked)
        if checked == 0:
            return Qt.Unchecked
        return Qt.Checked if checked == len(group.children) else Qt.PartiallyChecked

    STATUS_COLUMN = 3

    def advance_spinner(self) -> None:
        """Next frame of the activity indicator (called by a timer while crawlers work)."""
        from .spinner import FRAMES

        self.spinner_frame = (self.spinner_frame + 1) % FRAMES
        for row, group in enumerate(self.groups):
            if group.name in self.collecting:
                index = self.index(row, self.STATUS_COLUMN)
                self.dataChanged.emit(index, index, [Qt.DecorationRole])

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        if role == Qt.DecorationRole and index.isValid() and index.column() == self.STATUS_COLUMN:
            kind, obj = self.object_at(index)
            if kind == "group" and obj.name in self.collecting:
                from .spinner import spinner_frames

                return spinner_frames()[self.spinner_frame]
            return None
        if role in (Qt.CheckStateRole, Qt.ForegroundRole) and index.isValid() and self.collecting:
            kind, obj = self.object_at(index)
            if self.is_collecting(kind, obj):
                if role == Qt.ForegroundRole:
                    return QGuiApplication.palette().color(QPalette.Disabled, QPalette.Text)
                return Qt.Unchecked if index.column() == 0 else None
        if role == Qt.CheckStateRole and index.isValid() and index.column() == 0:
            kind, obj = self.object_at(index)
            if kind == "group":
                return self._group_check_state(obj)
            return Qt.Checked if obj.checked else Qt.Unchecked
        return super().data(index, role)

    def setData(self, index: QModelIndex, value: Any, role=Qt.EditRole) -> bool:
        if role != Qt.CheckStateRole or not index.isValid() or index.column() != 0:
            return super().setData(index, value, role)
        checked = Qt.CheckState(value) != Qt.Unchecked
        kind, obj = self.object_at(index)
        if self.is_collecting(kind, obj):
            return False
        last_col = len(self.HEADERS) - 1
        if kind == "group":
            for child in obj.children:
                child.checked = checked
            if obj.children:
                self.dataChanged.emit(self.index(0, 0, index), self.index(len(obj.children) - 1, last_col, index))
        else:
            obj.checked = checked
            index = self.parent(index)
        self.dataChanged.emit(index, index.sibling(index.row(), last_col))
        return True

    def build_groups(self) -> List[Group]:
        self.collecting = self.grabber.collecting_groups()
        groups: dict = {}
        for c in list(self.grabber.links):
            name = c.group_name
            group = groups.get(name)
            if group is None:
                group = groups[name] = Group(name, name)
            group.children.append(c)
        return list(groups.values())

    def group_data(self, group: Group, col: int, role: int) -> Any:
        items: List[CrawledLink] = group.children
        if role == Qt.ToolTipRole:
            fp = items[0].link.getFilePackage() if items else None
            return (fp.comment if fp is not None and fp.comment else None) or group.name
        counts = {state: sum(1 for c in items if c.state == state) for state in CheckState}
        if role == Qt.ForegroundRole and col == 3:
            if counts[CheckState.ONLINE] == len(items):
                return GREEN
            if counts[CheckState.OFFLINE] or counts[CheckState.UNSUPPORTED]:
                return RED
            return None
        if role not in (Qt.DisplayRole, SORT_ROLE):
            return None
        sizes = [c.link.getDownloadSize() for c in items]
        total = sum(s for s in sizes if s > 0)
        if col == 0:
            return f"{group.name}  ({len(items)})" if role == Qt.DisplayRole else group.name.lower()
        if col == 1:
            return ", ".join(sorted({self._host(c) for c in items}))
        if col == 2:
            return _size_text(total, any(s < 0 for s in sizes)) if role == Qt.DisplayRole else total
        if col == 3:
            dupes = sum(1 for c in items if c.duplicate)
            parts = [check_count_text(state, n) for state, n in counts.items() if n]
            if dupes:
                parts.append(ngettext("{n} already in downloads", "{n} already in downloads", dupes).format(n=dupes))
            return ", ".join(parts)
        return None

    @staticmethod
    def _host(c: CrawledLink) -> str:
        return c.plugin.NAMES[0] if c.plugin and c.plugin.NAMES else c.link.host

    def item_data(self, c: CrawledLink, col: int, role: int) -> Any:
        if role == Qt.ForegroundRole and col == 3:
            if c.duplicate:
                return None
            if c.state == CheckState.ONLINE:
                return GREEN
            if c.state in (CheckState.OFFLINE, CheckState.UNSUPPORTED):
                return RED
            return None
        if role == Qt.ToolTipRole:
            return c.link.getPluginPatternMatcher()
        if role not in (Qt.DisplayRole, SORT_ROLE):
            return None
        if col == 0:
            return c.link.getName() if role == Qt.DisplayRole else c.link.getName().lower()
        if col == 1:
            return self._host(c)
        if col == 2:
            size = c.link.getDownloadSize()
            return format_size(size) if role == Qt.DisplayRole else size
        if col == 3:
            text = _(c.state.value) + (f": {_(c.message)}" if c.message else "")
            return f"{text} · {_(c.duplicate)}" if c.duplicate else text
        if col == 4:
            return c.link.getPluginPatternMatcher()
        return None


def selected_objects(view, model: PackageTreeModel) -> List[Any]:
    """Items of the selected rows; a selected package row stands for all its items."""
    proxy = view.model()
    result: List[Any] = []
    seen = set()
    for index in view.selectionModel().selectedRows():
        kind, obj = model.object_at(proxy.mapToSource(index))
        for item in (obj.children if kind == "group" else [obj]):
            if model.item_key(item) not in seen:
                seen.add(model.item_key(item))
                result.append(item)
    return result


def find_group(model: PackageTreeModel, key: Any) -> Optional[int]:
    for row, group in enumerate(model.groups):
        if group.key == key:
            return row
    return None
