"""The "Add links" dialog: collects and checks links before they become downloads.

It is non-modal and keeps collecting: further links pasted into the main
window or caught by the clipboard monitor land in the same open dialog.
"""

from __future__ import annotations

import os
from typing import List

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout)

from ..core.controller import DownloadController
from ..core.linkgrabber import CheckState, CrawledLink, LinkGrabber
from ..core.settings import Settings
from ..i18n import _, ngettext
from ..runtime.link import FilePackage
from .models import LinkGrabberTreeModel, selected_objects
from .widgets import TreeState, make_tree


class AddLinksDialog(QDialog):
    def __init__(self, grabber: LinkGrabber, controller: DownloadController, settings: Settings, parent=None):
        super().__init__(parent)
        self.grabber = grabber
        self.controller = controller
        self.settings = settings
        grabber.auto_check = settings.auto_linkcheck
        self.setWindowTitle(_("Add links"))
        self.setModal(False)
        self.resize(820, 520)
        layout = QVBoxLayout(self)

        # --- input --------------------------------------------------------
        row = QHBoxLayout()
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText(_("Paste links or any text with links"))
        self.input.setFixedHeight(self.fontMetrics().lineSpacing() * 3 + 12)
        row.addWidget(self.input, 1)
        self.find_button = QPushButton(_("Find links"))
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
        # animates the activity indicator of packages that are still being collected
        from .spinner import FRAME_MS

        self.spinner_timer = QTimer(self)
        self.spinner_timer.setInterval(FRAME_MS)
        self.spinner_timer.timeout.connect(self.model.advance_spinner)
        self.view = make_tree(self.model)
        for col, width in enumerate((380, 110, 90, 150)):
            self.view.setColumnWidth(col, width)
        self.state = TreeState(self.view, self.model)
        self.model.rename_handler = self._rename
        self.view.customContextMenuRequested.connect(self._context_menu)
        rename = QAction(_("Rename"), self.view)
        rename.setShortcut(QKeySequence(Qt.Key_F2))
        rename.setShortcutContext(Qt.WidgetWithChildrenShortcut)
        rename.triggered.connect(self._start_rename)
        self.view.addAction(rename)
        remove = QAction(_("Remove"), self.view)
        remove.setShortcut(QKeySequence.Delete)
        remove.setShortcutContext(Qt.WidgetWithChildrenShortcut)
        remove.triggered.connect(lambda: self.grabber.remove(self._selected()))
        self.view.addAction(remove)
        layout.addWidget(self.view, 1)
        status_row = QHBoxLayout()
        # crawlers and link checks: what is going on and how far it is
        self.progress = QProgressBar()
        self.progress.setTextVisible(True)
        self.progress.setMinimumWidth(260)
        self.progress.setVisible(False)
        status_row.addWidget(self.progress)
        self.stop_button = QPushButton(_("Stop"))
        self.stop_button.setToolTip(_("Stop collecting links; links found so far are kept"))
        self.stop_button.clicked.connect(self.grabber.stop_collecting)
        self.stop_button.setVisible(False)
        status_row.addWidget(self.stop_button)
        self.status = QLabel()
        self.status.setStyleSheet("color: palette(placeholder-text);")
        status_row.addWidget(self.status, 1)
        self.check_button = QPushButton(_("Check links"))
        self.check_button.setToolTip(_("Check all links that have not been checked yet"))
        self.check_button.clicked.connect(self.grabber.check_unchecked)
        status_row.addWidget(self.check_button)
        layout.addLayout(status_row)

        # --- options --------------------------------------------------------
        options = QHBoxLayout()
        self.auto_check = QCheckBox(_("Check links automatically"))
        self.auto_check.setToolTip(_("Check new links online as soon as they are added to this list"))
        self.auto_check.setChecked(settings.auto_linkcheck)
        self.auto_check.toggled.connect(self._set_auto_check)
        options.addWidget(self.auto_check)
        self.add_unchecked = QCheckBox(_("Add unchecked links"))
        self.add_unchecked.setToolTip(_("Also add links whose online check has not finished; "
                                        "they are checked when their download starts"))
        self.add_unchecked.setChecked(settings.add_unchecked_links)
        self.add_unchecked.toggled.connect(self._set_add_unchecked)
        options.addWidget(self.add_unchecked)
        options.addStretch(1)
        layout.addLayout(options)

        # --- target and buttons ---------------------------------------------
        bottom = QHBoxLayout()
        bottom.addWidget(QLabel(_("Save to")))
        self.folder = QLineEdit(settings.download_dir)
        bottom.addWidget(self.folder, 1)
        browse = QPushButton("…")
        browse.setFixedWidth(32)
        browse.clicked.connect(self._browse)
        bottom.addWidget(browse)
        self.start_now = QCheckBox(_("Start right away"))
        self.start_now.setChecked(settings.autostart)
        bottom.addWidget(self.start_now)
        cancel = QPushButton(_("Cancel"))
        cancel.clicked.connect(self.reject)
        bottom.addWidget(cancel)
        self.add_button = QPushButton(_("Add"))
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
            self.status.setText(_("No supported links found."))
        else:
            self.input.clear()

    def set_input(self, text: str) -> None:
        if not self.input.toPlainText().strip():
            self.input.setPlainText(text)

    def _browse(self) -> None:
        path = QFileDialog.getExistingDirectory(self, _("Save to"), self.folder.text())
        if path:
            self.folder.setText(path)

    # ---- options ---------------------------------------------------------
    def _set_auto_check(self, on: bool) -> None:
        self.settings.auto_linkcheck = self.grabber.auto_check = on
        self.settings.save()
        if on:
            self.grabber.check_unchecked()
        self.refresh()

    def _set_add_unchecked(self, on: bool) -> None:
        self.settings.add_unchecked_links = on
        self.settings.save()
        self.refresh()

    def _addable(self) -> List[CrawledLink]:
        return self.grabber.addable(include_unchecked=self.add_unchecked.isChecked())

    # ---- list ------------------------------------------------------------
    def refresh(self) -> None:
        self.model.refresh()
        links = [c for c in self.grabber.links if c.state != CheckState.COLLECTING]
        pending = sum(1 for c in links if c.state == CheckState.PENDING)
        unchecked = sum(1 for c in links if c.state == CheckState.UNCHECKED)
        self._show_progress(pending)
        parts = []
        if links:
            offline = sum(1 for c in links if c.state in (CheckState.OFFLINE, CheckState.UNSUPPORTED))
            dupes = sum(1 for c in links if c.duplicate)
            summary = [ngettext("{n} link", "{n} links", len(links)).format(n=len(links))]
            if offline:
                summary.append(ngettext("{n} offline or unsupported", "{n} offline or unsupported",
                                        offline).format(n=offline))
            if unchecked:
                summary.append(ngettext("{n} not checked", "{n} not checked", unchecked).format(n=unchecked))
            if dupes:
                summary.append(ngettext("{n} already in downloads (not ticked)",
                                        "{n} already in downloads (not ticked)", dupes).format(n=dupes))
            parts.append(", ".join(summary))
        self.status.setText("  ".join(parts))
        self.check_button.setVisible(unchecked > 0)
        count = len(self._addable())
        self.add_button.setText(ngettext("Add {n} file", "Add {n} files", count).format(n=count) if count else _("Add"))
        self.add_button.setEnabled(count > 0)

    def _show_progress(self, pending: int) -> None:
        crawl, check = self.grabber.crawl_progress, self.grabber.check_progress
        if self.grabber.crawling:
            total, done = max(crawl.total, 1), crawl.done
            text = ngettext("Collecting links: {done} / {total} page", "Collecting links: {done} / {total} pages",
                            total).format(done=done, total=total)
        elif pending:
            total, done = max(check.total, pending), check.done
            text = ngettext("Checking links: {done} / {total}", "Checking links: {done} / {total}",
                            total).format(done=min(done, total), total=total)
        else:
            self.spinner_timer.stop()
            self.progress.setVisible(False)
            self.stop_button.setVisible(False)
            return
        if not self.grabber.crawling:
            self.spinner_timer.stop()
        elif not self.spinner_timer.isActive():
            self.spinner_timer.start()
        self.progress.setRange(0, total)
        self.progress.setValue(min(done, total))
        self.progress.setFormat(text.replace("%", "%%"))
        self.progress.setVisible(True)
        self.stop_button.setVisible(self.grabber.crawling > 0)

    def _selected(self) -> List[CrawledLink]:
        return selected_objects(self.view, self.model)

    def _context_menu(self, pos) -> None:
        items = self._selected()
        if not items:
            return
        menu = QMenu(self)
        rename = menu.addAction(_("Rename"), self._start_rename)
        rename.setShortcut(QKeySequence(Qt.Key_F2))
        menu.addAction(_("Check") if all(c.state == CheckState.UNCHECKED for c in items) else _("Check again"),
                       lambda: self.grabber.recheck(items))
        menu.addAction(_("Copy URL"), lambda: QGuiApplication.clipboard().setText(
            "\n".join(c.link.getPluginPatternMatcher() for c in items)))
        menu.addSeparator()
        remove = menu.addAction(_("Remove"), lambda: self.grabber.remove(items))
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
            QMessageBox.warning(self, _("Rename"), str(e))
            return str(e)
        return None

    # ---- finish ----------------------------------------------------------
    def _add(self) -> None:
        items = self._addable()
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
