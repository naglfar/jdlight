"""Main window: download list, linkgrabber, toolbar, settings."""

from __future__ import annotations

import os
import re
import threading
from typing import List

from PySide6.QtCore import QEvent, QModelIndex, QSortFilterProxyModel, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMenu,
                               QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QStyle,
                               QStyledItemDelegate, QStyleOptionProgressBar, QTableView, QTabWidget, QToolBar,
                               QVBoxLayout, QWidget)

from ..core.controller import DownloadController, DownloadItem, State
from ..core.linkgrabber import CheckState, CrawledLink, LinkGrabber, guess_package_name
from ..core.settings import Settings
from ..runtime.link import FilePackage
from . import icons
from .captcha import QtCaptchaSolver
from .models import DownloadTableModel, LinkGrabberModel, format_speed


class ProgressDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        value = index.data(Qt.DisplayRole)
        if not isinstance(value, int):
            return super().paint(painter, option, index)
        bar = QStyleOptionProgressBar()
        bar.rect = option.rect.adjusted(2, 3, -2, -3)
        bar.minimum, bar.maximum, bar.progress = 0, 100, value
        bar.text = f"{value} %"
        bar.textVisible = True
        QApplication.style().drawControl(QStyle.CE_ProgressBar, bar, painter)


class AddLinksDialog(QDialog):
    def __init__(self, parent=None, text: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Add links")
        self.resize(640, 360)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Paste links or any text containing links:"))
        self.edit = QPlainTextEdit(text)
        layout.addWidget(self.edit)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Check links")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def text(self) -> str:
        return self.edit.toPlainText()


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.settings = settings
        form = QFormLayout(self)
        dir_row = QHBoxLayout()
        self.dir_edit = QLineEdit(settings.download_dir)
        browse = QPushButton("…")
        browse.clicked.connect(self._browse)
        dir_row.addWidget(self.dir_edit)
        dir_row.addWidget(browse)
        form.addRow("Download folder", dir_row)
        self.parallel = QSpinBox(minimum=1, maximum=20, value=settings.max_parallel)
        form.addRow("Parallel downloads", self.parallel)
        self.chunks = QSpinBox(minimum=1, maximum=20, value=settings.chunks)
        form.addRow("Connections per download", self.chunks)
        self.limit = QSpinBox(minimum=0, maximum=10_000_000, value=settings.speed_limit_kib, suffix=" KiB/s")
        self.limit.setSpecialValueText("unlimited")
        form.addRow("Speed limit", self.limit)
        self.autostart = QCheckBox("Start downloads after adding")
        self.autostart.setChecked(settings.autostart)
        form.addRow(self.autostart)
        self.clipboard = QCheckBox("Monitor clipboard")
        self.clipboard.setChecked(settings.clipboard_monitor)
        form.addRow(self.clipboard)

        proxy_box = QGroupBox("Proxy")
        proxy_form = QFormLayout(proxy_box)
        self.proxy_edit = QLineEdit(settings.proxy)
        self.proxy_edit.setPlaceholderText("direct connection, e.g. http://127.0.0.1:8080 or socks5h://host:1080")
        proxy_form.addRow("Proxy URL", self.proxy_edit)
        self.proxy_hosts_edit = QLineEdit(settings.proxy_hosts)
        self.proxy_hosts_edit.setPlaceholderText("all hosts, e.g. katfile.*, rapidshare.io")
        self.proxy_hosts_edit.setToolTip("Comma separated host patterns that use the proxy. "
                                         "Subdomains are included. Empty = all hosts.")
        proxy_form.addRow("Only for hosts", self.proxy_hosts_edit)
        ca_row = QHBoxLayout()
        self.ca_edit = QLineEdit(settings.proxy_ca_file)
        self.ca_edit.setPlaceholderText("none, e.g. ~/.local/share/flaresolverr-proxy/mitmproxy/mitmproxy-ca-cert.pem")
        self.ca_edit.setToolTip("CA certificate of a TLS-intercepting proxy (mitmproxy). "
                                "Only used for connections through the proxy.")
        ca_browse = QPushButton("…")
        ca_browse.clicked.connect(self._browse_ca)
        ca_row.addWidget(self.ca_edit)
        ca_row.addWidget(ca_browse)
        proxy_form.addRow("CA certificate", ca_row)
        self.verify_tls = QCheckBox("Verify TLS certificates")
        self.verify_tls.setChecked(settings.verify_tls)
        proxy_form.addRow(self.verify_tls)
        form.addRow(proxy_box)

        fs_box = QGroupBox("Cloudflare / DDoS-Guard (FlareSolverr)")
        fs_form = QFormLayout(fs_box)
        fs_row = QHBoxLayout()
        self.fs_edit = QLineEdit(settings.flaresolverr_url)
        self.fs_edit.setPlaceholderText("off, e.g. http://localhost:8191/v1")
        self.fs_edit.setToolTip("When a site answers with a Cloudflare or DDoS-Guard challenge, jdlite asks "
                                "FlareSolverr to solve it and reuses the clearance cookies.")
        fs_test = QPushButton("Test")
        fs_test.clicked.connect(self._test_flaresolverr)
        fs_row.addWidget(self.fs_edit)
        fs_row.addWidget(fs_test)
        fs_form.addRow("FlareSolverr URL", fs_row)
        self.fs_timeout = QSpinBox(minimum=10, maximum=300, value=settings.flaresolverr_timeout_s, suffix=" s")
        fs_form.addRow("Max. solve time", self.fs_timeout)
        form.addRow(fs_box)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.resize(560, self.sizeHint().height())

    def _browse(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Download folder", self.dir_edit.text())
        if path:
            self.dir_edit.setText(path)

    def _browse_ca(self) -> None:
        start = os.path.expanduser(self.ca_edit.text().strip() or "~")
        path, _ = QFileDialog.getOpenFileName(self, "CA certificate", start, "Certificates (*.pem *.crt *.cer);;All files (*)")
        if path:
            self.ca_edit.setText(path)

    def _test_flaresolverr(self) -> None:
        from ..runtime.flaresolverr import FlareSolverrClient, FlareSolverrError

        url = self.fs_edit.text().strip()
        if not url:
            QMessageBox.information(self, "FlareSolverr", "Enter the FlareSolverr URL first.")
            return
        try:
            version = FlareSolverrClient(url).ping()
        except FlareSolverrError as e:
            QMessageBox.warning(self, "FlareSolverr", str(e))
            return
        QMessageBox.information(self, "FlareSolverr", f"FlareSolverr {version} is ready.")

    def _validate_and_accept(self) -> None:
        proxy = self.proxy_edit.text().strip()
        if proxy and not re.match(r"^(https?|socks5h?|socks4a?)://[^/\s]+$", proxy, re.I):
            QMessageBox.warning(self, "Settings", "Proxy URL must look like http://host:port or socks5h://host:port.")
            return
        fs = self.fs_edit.text().strip()
        if fs and not re.match(r"^https?://[^/\s]+(/.*)?$", fs, re.I):
            QMessageBox.warning(self, "Settings", "FlareSolverr URL must look like http://host:8191/v1.")
            return
        ca = os.path.expanduser(self.ca_edit.text().strip())
        if ca and not os.path.isfile(ca):
            QMessageBox.warning(self, "Settings", f"CA certificate not found:\n{ca}")
            return
        self.accept()

    def apply(self) -> None:
        s = self.settings
        s.download_dir = self.dir_edit.text().strip() or s.download_dir
        s.max_parallel = self.parallel.value()
        s.chunks = self.chunks.value()
        s.speed_limit_kib = self.limit.value()
        s.autostart = self.autostart.isChecked()
        s.clipboard_monitor = self.clipboard.isChecked()
        s.proxy = self.proxy_edit.text().strip()
        s.proxy_hosts = self.proxy_hosts_edit.text().strip()
        s.proxy_ca_file = self.ca_edit.text().strip()
        s.verify_tls = self.verify_tls.isChecked()
        s.flaresolverr_url = self.fs_edit.text().strip()
        s.flaresolverr_timeout_s = self.fs_timeout.value()
        s.apply_network()


def _make_table(model) -> QTableView:
    view = QTableView()
    proxy = QSortFilterProxyModel(view)
    proxy.setSourceModel(model)
    view.setModel(proxy)
    view.setSortingEnabled(True)
    view.setSelectionBehavior(QAbstractItemView.SelectRows)
    view.setSelectionMode(QAbstractItemView.ExtendedSelection)
    view.setAlternatingRowColors(True)
    view.verticalHeader().hide()
    view.verticalHeader().setDefaultSectionSize(24)
    view.horizontalHeader().setStretchLastSection(True)
    view.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    view.setContextMenuPolicy(Qt.CustomContextMenu)
    return view


class MainWindow(QMainWindow):
    def __init__(self, controller: DownloadController, grabber: LinkGrabber, settings: Settings,
                 captcha_solver: QtCaptchaSolver, plugin_count: int):
        super().__init__()
        self.controller = controller
        self.grabber = grabber
        self.settings = settings
        self.captcha_solver = captcha_solver
        captcha_solver.parent_widget = self
        self.setWindowTitle("jdlite")
        self.resize(1100, 600)
        self._dirty = threading.Event()
        controller.add_listener(self._dirty.set)
        grabber.add_listener(self._dirty.set)

        # --- tables -----------------------------------------------------
        self.dl_model = DownloadTableModel(controller)
        self.dl_view = _make_table(self.dl_model)
        self.dl_view.setItemDelegateForColumn(DownloadTableModel.PROGRESS_COLUMN, ProgressDelegate(self.dl_view))
        self.dl_view.customContextMenuRequested.connect(self._download_menu)
        self.dl_view.doubleClicked.connect(self._open_download)
        for col, width in enumerate((140, 300, 110, 90, 130, 100, 70)):
            self.dl_view.setColumnWidth(col, width)

        self.lg_model = LinkGrabberModel(grabber)
        self.lg_view = _make_table(self.lg_model)
        self.lg_view.customContextMenuRequested.connect(self._grabber_menu)
        for col, width in enumerate((220, 260, 110, 90, 160)):
            self.lg_view.setColumnWidth(col, width)

        grab_page = QWidget()
        grab_layout = QVBoxLayout(grab_page)
        grab_layout.setContentsMargins(0, 0, 0, 0)
        grab_layout.addWidget(self.lg_view)
        row = QHBoxLayout()
        row.addWidget(QLabel("Package name:"))
        self.package_edit = QLineEdit()
        self.package_edit.setPlaceholderText("automatic")
        row.addWidget(self.package_edit, 1)
        add_sel = QPushButton("Add selection")
        add_sel.clicked.connect(lambda: self._confirm(selected_only=True))
        add_all = QPushButton("Add all online links")
        add_all.setDefault(True)
        add_all.clicked.connect(lambda: self._confirm(selected_only=False))
        clear = QPushButton("Clear")
        clear.clicked.connect(self.grabber.clear)
        row.addWidget(add_sel)
        row.addWidget(add_all)
        row.addWidget(clear)
        grab_layout.addLayout(row)

        self.tabs = QTabWidget()
        self.tabs.addTab(self.dl_view, "Downloads")
        self.tabs.addTab(grab_page, "Linkgrabber")
        self.setCentralWidget(self.tabs)

        # --- toolbar ----------------------------------------------------
        tb = QToolBar("Main toolbar")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.addToolBar(tb)
        self._icon_actions = {}

        def action(text, icon_key, slot, shortcut=None):
            a = QAction(text, self)
            a.triggered.connect(slot)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            tb.addAction(a)
            self._icon_actions[icon_key] = a
            return a

        action("Add links", "add", self.add_links_dialog, "Ctrl+L")
        action("Start", "start", self.controller.start_all)
        action("Stop", "stop", self.controller.stop_all)
        action("Remove finished", "remove_finished", self.controller.remove_finished)
        tb.addSeparator()
        tb.addWidget(QLabel(" Limit: "))
        self.limit_box = QSpinBox(minimum=0, maximum=10_000_000, value=settings.speed_limit_kib, suffix=" KiB/s")
        self.limit_box.setSpecialValueText("unlimited")
        self.limit_box.setSingleStep(256)
        self.limit_box.valueChanged.connect(self._limit_changed)
        tb.addWidget(self.limit_box)
        tb.addSeparator()
        action("Settings", "settings", self.settings_dialog)
        self._apply_icons()
        paste = QAction(self)
        paste.setShortcut(QKeySequence.Paste)
        paste.triggered.connect(self._paste)
        self.addAction(paste)

        # --- status bar -------------------------------------------------
        self.status_speed = QLabel()
        self.status_captcha = QLabel()
        self.statusBar().addPermanentWidget(self.status_captcha)
        self.statusBar().addPermanentWidget(self.status_speed)
        self.statusBar().showMessage(f"{plugin_count} hoster plugins loaded", 8000)
        captcha_solver.queue_changed.connect(
            lambda n: self.status_captcha.setText(f"Captchas queued: {n}" if n else ""))

        # --- clipboard --------------------------------------------------
        self._last_clip = ""
        QGuiApplication.clipboard().dataChanged.connect(self._clipboard_changed)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh)
        self._timer.start(500)
        self._refresh()

    # ---- refresh -------------------------------------------------------
    def _refresh(self) -> None:
        self._dirty.clear()
        self.dl_model.refresh()
        self.lg_model.refresh()
        total = sum(self.dl_model.speed_of(it) for it in self.controller.items)
        active = sum(1 for it in self.controller.items if it.state == State.DOWNLOADING)
        self.status_speed.setText(f"{active} active  {format_speed(total)}")
        pending = sum(1 for c in self.grabber.links if c.state == CheckState.PENDING)
        busy = pending or self.grabber.crawling
        self.tabs.setTabText(1, f"Linkgrabber ({len(self.grabber.links)})" + (" …" if busy else ""))
        self.tabs.setTabText(0, f"Downloads ({len(self.controller.items)})")

    # ---- selection helpers -----------------------------------------------
    def _selected(self, view: QTableView, model) -> List:
        proxy = view.model()
        rows = {proxy.mapToSource(i).row() for i in view.selectionModel().selectedRows()}
        return [model.row_object(r) for r in sorted(rows) if r < len(model.rows)]

    # ---- linkgrabber -----------------------------------------------------
    def add_links_dialog(self) -> None:
        clip = QGuiApplication.clipboard().text()
        dlg = AddLinksDialog(self, clip if "://" in clip else "")
        if dlg.exec() == QDialog.Accepted:
            self.add_text(dlg.text())

    def add_text(self, text: str) -> None:
        added = self.grabber.add_text(text)
        if added:
            self.tabs.setCurrentIndex(1)
            self.statusBar().showMessage(f"{len(added)} links added", 5000)
        else:
            self.statusBar().showMessage("No supported links found", 5000)

    def _paste(self) -> None:
        self.add_text(QGuiApplication.clipboard().text())

    def _clipboard_changed(self) -> None:
        if not self.settings.clipboard_monitor:
            return
        text = QGuiApplication.clipboard().text()
        if text and text != self._last_clip:
            self._last_clip = text
            self.grabber.add_text(text)

    def _confirm(self, selected_only: bool) -> None:
        if selected_only:
            items: List[CrawledLink] = self._selected(self.lg_view, self.lg_model)
        else:
            items = [c for c in self.grabber.links if c.state in (CheckState.ONLINE, CheckState.UNKNOWN)]
        items = [c for c in items if c.plugin is not None and c.state != CheckState.PENDING]
        if not items:
            QMessageBox.information(self, "jdlite", "No links to add (still being checked or offline?).")
            return
        links = self.grabber.take(items)
        forced_name = self.package_edit.text().strip()
        self.package_edit.clear()
        if forced_name:
            groups = {forced_name: links}
        else:
            # one download package per crawler package (e.g. per forum post), the rest together
            groups = {}
            for link in links:
                fp = link.getFilePackage()
                groups.setdefault(fp.getName() if fp is not None else "", []).append(link)
            if "" in groups:
                rest = groups.pop("")
                groups[guess_package_name(rest)] = groups.get(guess_package_name(rest), []) + rest
        for name, group in groups.items():
            self.controller.add(group, FilePackage(name), autostart=self.settings.autostart)
        self.tabs.setCurrentIndex(0)

    def _grabber_menu(self, pos) -> None:
        items = self._selected(self.lg_view, self.lg_model)
        if not items:
            return
        menu = QMenu(self)
        menu.addAction("Add to downloads", lambda: self._confirm(selected_only=True))
        menu.addAction("Check again", lambda: self.grabber.recheck(items))
        menu.addAction("Copy URL", lambda: QGuiApplication.clipboard().setText(
            "\n".join(c.link.getPluginPatternMatcher() for c in items)))
        menu.addSeparator()
        menu.addAction("Remove", lambda: self.grabber.remove(items))
        menu.exec(self.lg_view.viewport().mapToGlobal(pos))

    # ---- downloads -------------------------------------------------------
    def _download_menu(self, pos) -> None:
        items: List[DownloadItem] = self._selected(self.dl_view, self.dl_model)
        if not items:
            return
        menu = QMenu(self)
        menu.addAction("Start", lambda: self.controller.start_items(items))
        menu.addAction("Stop", lambda: [self.controller.stop_item(it) for it in items])
        menu.addAction("Open folder", lambda: self._open_folder(items[0]))
        menu.addAction("Copy URL", lambda: QGuiApplication.clipboard().setText(
            "\n".join(it.link.getPluginPatternMatcher() for it in items)))
        menu.addSeparator()
        menu.addAction("Remove", lambda: self.controller.remove(items))
        menu.exec(self.dl_view.viewport().mapToGlobal(pos))

    def _open_folder(self, item: DownloadItem) -> None:
        folder = os.path.dirname(item.file_path) if item.file_path else (
            item.package.download_directory or self.settings.download_dir)
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def _open_download(self, index: QModelIndex) -> None:
        item = self.dl_model.row_object(self.dl_view.model().mapToSource(index).row())
        if item.state == State.FINISHED and item.file_path and os.path.exists(item.file_path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(item.file_path))

    # ---- settings --------------------------------------------------------
    def _limit_changed(self, value: int) -> None:
        self.controller.set_speed_limit(value)
        self.settings.save()

    def settings_dialog(self) -> None:
        dlg = SettingsDialog(self.settings, self)
        if dlg.exec() == QDialog.Accepted:
            dlg.apply()
            self.controller.set_speed_limit(self.settings.speed_limit_kib)
            self.limit_box.blockSignals(True)
            self.limit_box.setValue(self.settings.speed_limit_kib)
            self.limit_box.blockSignals(False)
            self.settings.save()

    def _apply_icons(self) -> None:
        if not getattr(self, "_icon_actions", None):
            return
        palette = QApplication.palette()
        icons.sync_icon_theme(palette)
        for key, act in self._icon_actions.items():
            act.setIcon(icons.icon(key, palette))

    def changeEvent(self, event) -> None:
        # follow light/dark switches of the desktop at runtime
        if event.type() in (QEvent.ApplicationPaletteChange, QEvent.PaletteChange, QEvent.ThemeChange):
            self._apply_icons()
        super().changeEvent(event)

    def closeEvent(self, event) -> None:
        self.statusBar().showMessage("Shutting down …")
        self.controller.shutdown()
        self.grabber.shutdown()
        self.settings.save()
        super().closeEvent(event)
