"""The "Add links" dialog: collects and checks links before they become downloads.

It is non-modal and keeps collecting: further links pasted into the main
window or caught by the clipboard monitor land in the same open dialog.
"""

from __future__ import annotations

import os
from typing import List

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox,
                               QPlainTextEdit, QPushButton, QVBoxLayout)

from ..core.controller import DownloadController
from ..core.linkgrabber import CheckState, CrawledLink, LinkGrabber
from ..core.settings import Settings
from ..runtime.link import FilePackage
from .models import LinkGrabberTreeModel, selected_objects
from .widgets import TreeState, make_tree


class AddLinksDialog(QDialog):
    def __init__(self, grabber: LinkGrabber, controller: DownloadController, settings: Settings, parent=None):
        super().__init__(parent)
        self.grabber = grabber
        self.controller = controller
        self.settings = settings
        self.setWindowTitle("Add links")
        self.setModal(False)
        self.resize(820, 520)
        layout = QVBoxLayout(self)

        # --- input --------------------------------------------------------
        row = QHBoxLayout()
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("Paste links or any text with links")
        self.input.setFixedHeight(self.fontMetrics().lineSpacing() * 3 + 12)
        row.addWidget(self.input, 1)
        self.find_button = QPushButton("Find links")
        self.find_button.setToolTip("Ctrl+Return")
        self.find_button.clicked.connect(self._find_links)
        row.addWidget(self.find_button, 0, Qt.AlignTop)
        layout.addLayout(row)
        find = QAction(self)
        find.setShortcut(QKeySequence("Ctrl+Return"))
        find.triggered.connect(self._find_links)
        self.addAction(find)

        # --- found links --------------------------------------------------
        self.model = LinkGrabberTreeModel(grabber)
        self.view = make_tree(self.model)
        for col, width in enumerate((380, 110, 90, 150)):
            self.view.setColumnWidth(col, width)
        self.state = TreeState(self.view, self.model)
        self.model.rename_handler = self._rename
        self.view.customContextMenuRequested.connect(self._context_menu)
        rename = QAction("Rename", self.view)
        rename.setShortcut(QKeySequence(Qt.Key_F2))
        rename.setShortcutContext(Qt.WidgetWithChildrenShortcut)
        rename.triggered.connect(self._start_rename)
        self.view.addAction(rename)
        remove = QAction("Remove", self.view)
        remove.setShortcut(QKeySequence.Delete)
        remove.setShortcutContext(Qt.WidgetWithChildrenShortcut)
        remove.triggered.connect(lambda: self.grabber.remove(self._selected()))
        self.view.addAction(remove)
        layout.addWidget(self.view, 1)
        self.status = QLabel()
        self.status.setStyleSheet("color: palette(placeholder-text);")
        layout.addWidget(self.status)

        # --- target and buttons ---------------------------------------------
        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("Save to"))
        self.folder = QLineEdit(settings.download_dir)
        bottom.addWidget(self.folder, 1)
        browse = QPushButton("…")
        browse.setFixedWidth(32)
        browse.clicked.connect(self._browse)
        bottom.addWidget(browse)
        self.start_now = QCheckBox("Start right away")
        self.start_now.setChecked(settings.autostart)
        bottom.addWidget(self.start_now)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        bottom.addWidget(cancel)
        self.add_button = QPushButton("Add")
        self.add_button.setDefault(True)
        self.add_button.clicked.connect(self._add)
        bottom.addWidget(self.add_button)
        layout.addLayout(bottom)
        self.refresh()

    # ---- input -----------------------------------------------------------
    def add_text(self, text: str) -> int:
        """Look for links in ``text``; returns the number of links added directly (crawlers add later)."""
        before = len(self.grabber.links) + self.grabber.crawling
        self.grabber.add_text(text)
        self.refresh()
        return len(self.grabber.links) + self.grabber.crawling - before

    def _find_links(self) -> None:
        text = self.input.toPlainText()
        if not text.strip():
            return
        if self.add_text(text) == 0 and self.grabber.crawling == 0:
            self.status.setText("No supported links found.")
        else:
            self.input.clear()

    def set_input(self, text: str) -> None:
        if not self.input.toPlainText().strip():
            self.input.setPlainText(text)

    def _browse(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Save to", self.folder.text())
        if path:
            self.folder.setText(path)

    # ---- list ------------------------------------------------------------
    def refresh(self) -> None:
        self.model.refresh()
        links = list(self.grabber.links)
        pending = sum(1 for c in links if c.state == CheckState.PENDING)
        parts = []
        if self.grabber.crawling:
            parts.append(f"Collecting links from {self.grabber.crawling} page{'s' if self.grabber.crawling > 1 else ''}…")
        if pending:
            parts.append(f"Checking {pending} link{'s' if pending > 1 else ''}…")
        if not parts and links:
            offline = sum(1 for c in links if c.state in (CheckState.OFFLINE, CheckState.UNSUPPORTED))
            parts.append(f"{len(links)} links" + (f", {offline} offline or unsupported" if offline else ""))
        self.status.setText("  ".join(parts))
        count = len(self.grabber.addable())
        self.add_button.setText(f"Add {count} file{'s' if count != 1 else ''}" if count else "Add")
        self.add_button.setEnabled(count > 0)

    def _selected(self) -> List[CrawledLink]:
        return selected_objects(self.view, self.model)

    def _context_menu(self, pos) -> None:
        items = self._selected()
        if not items:
            return
        menu = QMenu(self)
        rename = menu.addAction("Rename", self._start_rename)
        rename.setShortcut(QKeySequence(Qt.Key_F2))
        menu.addAction("Check again", lambda: self.grabber.recheck(items))
        menu.addAction("Copy URL", lambda: QGuiApplication.clipboard().setText(
            "\n".join(c.link.getPluginPatternMatcher() for c in items)))
        menu.addSeparator()
        remove = menu.addAction("Remove", lambda: self.grabber.remove(items))
        remove.setShortcut(QKeySequence.Delete)
        menu.exec(self.view.viewport().mapToGlobal(pos))

    def _start_rename(self) -> None:
        current = self.view.currentIndex()
        if current.isValid():
            index = current.sibling(current.row(), 0)
            self.view.setCurrentIndex(index)
            self.view.edit(index)

    def _rename(self, kind: str, obj, new_name: str):
        try:
            if kind == "group":
                was_expanded = ("g", obj.key) in self.state.expanded
                self.grabber.rename_group(list(obj.children), new_name)
                if was_expanded:
                    self.state.expanded.add(("g", new_name.strip()))
            else:
                self.grabber.rename_link(obj, new_name)
        except ValueError as e:
            QMessageBox.warning(self, "Rename", str(e))
            return str(e)
        return None

    # ---- finish ----------------------------------------------------------
    def _add(self) -> None:
        items = self.grabber.addable()
        if not items:
            return
        folder = os.path.expanduser(self.folder.text().strip())
        base = "" if not folder or os.path.abspath(folder) == os.path.abspath(self.settings.download_dir) else folder
        groups: dict = {}
        for c in items:
            groups.setdefault(c.group_name, []).append(c.link)
        self.grabber.take(items)
        for name, links in groups.items():
            self.controller.add(links, FilePackage(name, base_directory=base), autostart=self.start_now.isChecked())
        self.grabber.clear()  # unticked or offline links are dropped with the dialog
        self.accept()

    def reject(self) -> None:
        self.grabber.clear()
        self.input.clear()
        super().reject()

    def closeEvent(self, event) -> None:
        self.grabber.clear()
        self.input.clear()
        super().closeEvent(event)
