"""Qt table models for the download list and the linkgrabber."""

from __future__ import annotations

from typing import Any, Callable, List, Sequence

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from ..core.controller import DownloadController, DownloadItem, State
from ..core.linkgrabber import CheckState, CrawledLink, LinkGrabber
from ..runtime.encoding import format_size


def format_speed(bps: float) -> str:
    return "" if bps <= 0 else f"{format_size(int(bps))}/s"


def format_eta(seconds: float) -> str:
    if seconds <= 0 or seconds > 30 * 86400:
        return ""
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class _SnapshotModel(QAbstractTableModel):
    """Keeps a snapshot list of row objects; refresh() syncs it with the source."""

    HEADERS: Sequence[str] = ()

    def __init__(self, source: Callable[[], List[Any]]):
        super().__init__()
        self._source = source
        self.rows: List[Any] = []

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: B008
        return len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.HEADERS[section]
        return None

    def refresh(self) -> None:
        new_rows = list(self._source())
        if [id(r) for r in new_rows] != [id(r) for r in self.rows]:
            self.beginResetModel()
            self.rows = new_rows
            self.endResetModel()
        elif self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, len(self.HEADERS) - 1))

    def row_object(self, row: int) -> Any:
        return self.rows[row]


class DownloadTableModel(_SnapshotModel):
    HEADERS = ("Package", "Name", "Host", "Size", "Progress", "Speed", "ETA", "Status")
    PROGRESS_COLUMN = 4

    def __init__(self, controller: DownloadController):
        super().__init__(lambda: controller.items)
        self.controller = controller
        self._speeds: dict = {}

    def refresh(self) -> None:
        self._speeds = {it.id: (it.progress.speed() if it.progress and it.state == State.DOWNLOADING else 0.0)
                        for it in self.controller.items}
        super().refresh()

    def speed_of(self, item: DownloadItem) -> float:
        return self._speeds.get(item.id, 0.0)

    def progress_of(self, item: DownloadItem) -> int:
        if item.state == State.FINISHED:
            return 100
        total = item.progress.total if item.progress and item.progress.total > 0 else item.link.getDownloadSize()
        if total <= 0 or item.progress is None:
            return 0
        return min(100, int(item.progress.loaded * 100 / total))

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        item: DownloadItem = self.rows[index.row()]
        col = index.column()
        if role == Qt.DisplayRole:
            if col == 0:
                return item.package.name
            if col == 1:
                return item.link.getName()
            if col == 2:
                return item.link.host
            if col == 3:
                return format_size(item.link.getDownloadSize())
            if col == 4:
                return self.progress_of(item)
            if col == 5:
                return format_speed(self.speed_of(item))
            if col == 6:
                speed = self.speed_of(item)
                total = item.link.getDownloadSize()
                if speed > 0 and total > 0 and item.progress:
                    return format_eta((total - item.progress.loaded) / speed)
                return ""
            if col == 7:
                return item.state.value + (f": {item.message}" if item.message else "")
        if role == Qt.ToolTipRole:
            return f"{item.link.getPluginPatternMatcher()}\n{item.message}"
        if role == Qt.ForegroundRole and col == 7:
            from PySide6.QtGui import QColor

            if item.state == State.FINISHED:
                return QColor("#2e7d32")
            if item.state in (State.FAILED, State.OFFLINE):
                return QColor("#c62828")
        return None


class LinkGrabberModel(_SnapshotModel):
    HEADERS = ("Package", "Name", "Host", "Size", "Status", "URL")

    def __init__(self, grabber: LinkGrabber):
        super().__init__(lambda: grabber.links)
        self.grabber = grabber

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        c: CrawledLink = self.rows[index.row()]
        col = index.column()
        if role == Qt.DisplayRole:
            if col == 0:
                return c.package_name
            if col == 1:
                return c.link.getName()
            if col == 2:
                return c.plugin.NAMES[0] if c.plugin and c.plugin.NAMES else c.link.host
            if col == 3:
                return format_size(c.link.getDownloadSize())
            if col == 4:
                return c.state.value + (f": {c.message}" if c.message else "")
            if col == 5:
                return c.link.getPluginPatternMatcher()
        if role == Qt.ToolTipRole and col == 0 and c.link.getFilePackage() is not None:
            return c.link.getFilePackage().comment or c.package_name
        if role == Qt.ForegroundRole and col == 4:
            from PySide6.QtGui import QColor

            if c.state == CheckState.ONLINE:
                return QColor("#2e7d32")
            if c.state in (CheckState.OFFLINE, CheckState.UNSUPPORTED):
                return QColor("#c62828")
        return None
