"""Shared widgets of the package trees: progress bars, filter proxy, state keeping."""

from __future__ import annotations

from PySide6.QtCore import QSortFilterProxyModel, Qt
from PySide6.QtWidgets import QAbstractItemView, QApplication, QHeaderView, QStyle, QStyledItemDelegate, \
    QStyleOptionProgressBar, QTreeView

from ..core.controller import Category, category_of
from .fusion import LIST_FONT_DELTA, ROW_PADDING, header_style, scaled_font, uses_fusion
from .models import SORT_ROLE, PackageTreeModel


class RowDelegate(QStyledItemDelegate):
    """Default delegate; taller rows under Fusion."""

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        if uses_fusion():  # desktop styles such as Breeze already use roomy rows
            size.setHeight(size.height() + ROW_PADDING)
        return size

    def setEditorData(self, editor, index):
        # Qt calls this again on every dataChanged of the row; the lists refresh every second,
        # which would put the old name back while the user is typing. Fill the editor only once.
        if editor.property("jdlite_filled"):
            return
        editor.setProperty("jdlite_filled", True)
        super().setEditorData(editor, index)


class ProgressDelegate(RowDelegate):
    def paint(self, painter, option, index):
        value = index.data(Qt.DisplayRole)
        if not isinstance(value, int):
            return super().paint(painter, option, index)
        bar = QStyleOptionProgressBar()
        pad = 3 + (ROW_PADDING // 2 if uses_fusion() else 0)
        bar.rect = option.rect.adjusted(2, pad, -2, -pad)
        bar.minimum, bar.maximum, bar.progress = 0, 100, value
        bar.text = f"{value} %"
        bar.textVisible = True
        QApplication.style().drawControl(QStyle.CE_ProgressBar, bar, painter)


class PackageFilterProxy(QSortFilterProxyModel):
    """Sorting plus filtering by category (downloads) and a search text (names of files and packages).

    Package rows are shown when at least one of their links matches (recursive filtering).
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSortRole(SORT_ROLE)
        self.setRecursiveFilteringEnabled(True)
        self.category = Category.ALL
        self.text = ""

    def set_category(self, category: Category) -> None:
        self._change_filter(lambda: setattr(self, "category", category))

    def set_text(self, text: str) -> None:
        self._change_filter(lambda: setattr(self, "text", text.strip().lower()))

    def _change_filter(self, change) -> None:
        if hasattr(self, "beginFilterChange"):  # Qt >= 6.10, invalidateFilter() is deprecated there
            self.beginFilterChange()
            change()
            self.endFilterChange()
        else:
            change()
            self.invalidateFilter()

    def filterAcceptsRow(self, source_row, source_parent) -> bool:
        if self.category == Category.ALL and not self.text:
            return True
        model: PackageTreeModel = self.sourceModel()
        if not source_parent.isValid():
            return False  # a package is shown through its matching links
        kind, item = model.object_at(model.index(source_row, 0, source_parent))
        if self.category != Category.ALL and getattr(item, "state", None) is not None:
            if not hasattr(item, "package") or category_of(item.state) != self.category:
                return False
        if self.text:
            group = model.groups[source_parent.row()]
            haystack = f"{model.item_link(item).getName()}\n{group.name}".lower()
            return self.text in haystack
        return True


class TreeState:
    """Keeps expanded packages and the selection of a package tree across model resets."""

    def __init__(self, view: QTreeView, model: PackageTreeModel):
        self.view = view
        self.model = model
        self.expanded: set = set()
        self._selected: set = set()
        proxy = view.model()
        proxy.modelAboutToBeReset.connect(self._save)
        proxy.modelReset.connect(self._restore)
        view.expanded.connect(lambda idx: self.expanded.add(self._key(idx)))
        view.collapsed.connect(lambda idx: self.expanded.discard(self._key(idx)))

    def _key(self, proxy_index):
        kind, obj = self.model.object_at(self.view.model().mapToSource(proxy_index))
        return ("g", obj.key) if kind == "group" else ("i", self.model.item_key(obj))

    def _save(self) -> None:
        self._selected = {self._key(i) for i in self.view.selectionModel().selectedRows()}

    def _restore(self) -> None:
        proxy = self.view.model()
        selection = self.view.selectionModel()
        from PySide6.QtCore import QItemSelectionModel

        for row in range(proxy.rowCount()):
            index = proxy.index(row, 0)
            key = self._key(index)
            if key[1] in self.expanded or key in self.expanded:
                self.view.setExpanded(index, True)
            if key in self._selected:
                selection.select(index, QItemSelectionModel.Select | QItemSelectionModel.Rows)
            for child_row in range(proxy.rowCount(index)):
                child = proxy.index(child_row, 0, index)
                if self._key(child) in self._selected:
                    selection.select(child, QItemSelectionModel.Select | QItemSelectionModel.Rows)


def style_list(view) -> None:
    """Common look of the lists: slightly larger font, taller rows, roomier headers."""
    view.setFont(scaled_font(view, LIST_FONT_DELTA))
    view.setItemDelegate(RowDelegate(view))
    view.header().setStyleSheet(header_style())


def make_tree(model: PackageTreeModel) -> QTreeView:
    view = QTreeView()
    style_list(view)
    proxy = PackageFilterProxy(view)
    proxy.setSourceModel(model)
    view.setModel(proxy)
    view.setSortingEnabled(True)
    view.sortByColumn(-1, Qt.AscendingOrder)  # keep insertion order until the user sorts
    view.setSelectionBehavior(QAbstractItemView.SelectRows)
    view.setSelectionMode(QAbstractItemView.ExtendedSelection)
    view.setAlternatingRowColors(True)
    view.setUniformRowHeights(True)
    view.setAllColumnsShowFocus(True)
    view.header().setStretchLastSection(True)
    view.header().setSectionResizeMode(QHeaderView.Interactive)
    view.setContextMenuPolicy(Qt.CustomContextMenu)
    # names are edited only via F2 / "Rename" (double click opens files / toggles packages)
    view.setEditTriggers(QAbstractItemView.NoEditTriggers)
    return view
