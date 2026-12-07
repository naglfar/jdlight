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
                               QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy, QSpinBox, QStyle,
                               QStyledItemDelegate, QStyleOptionProgressBar, QTabWidget, QToolBar, QToolButton, QTreeView,
                               QVBoxLayout, QWidget)

from ..core.controller import DownloadController, DownloadItem, State
from ..core.linkgrabber import CheckState, CrawledLink, LinkGrabber
from ..core.settings import Settings
from ..runtime.link import FilePackage
from . import icons
from .captcha import QtCaptchaSolver
from .models import DownloadTreeModel, LinkGrabberTreeModel, PackageTreeModel, format_speed, selected_objects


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
        self.subfolder = QCheckBox("Create a subfolder per package")
        self.subfolder.setChecked(settings.subfolder_per_package)
        form.addRow(self.subfolder)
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
        s.subfolder_per_package = self.subfolder.isChecked()
        s.proxy = self.proxy_edit.text().strip()
        s.proxy_hosts = self.proxy_hosts_edit.text().strip()
        s.proxy_ca_file = self.ca_edit.text().strip()
        s.verify_tls = self.verify_tls.isChecked()
        s.flaresolverr_url = self.fs_edit.text().strip()
        s.flaresolverr_timeout_s = self.fs_timeout.value()
        s.apply_network()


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


def _make_tree(model: PackageTreeModel) -> QTreeView:
    from .models import SORT_ROLE

    view = QTreeView()
    proxy = QSortFilterProxyModel(view)
    proxy.setSourceModel(model)
    proxy.setSortRole(SORT_ROLE)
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

        # --- package trees ----------------------------------------------
        self.dl_model = DownloadTreeModel(controller)
        self.dl_view = _make_tree(self.dl_model)
        self.dl_view.setItemDelegateForColumn(DownloadTreeModel.PROGRESS_COLUMN, ProgressDelegate(self.dl_view))
        self.dl_view.customContextMenuRequested.connect(self._download_menu)
        self.dl_view.doubleClicked.connect(self._open_download)
        for col, width in enumerate((380, 110, 90, 130, 100, 70)):
            self.dl_view.setColumnWidth(col, width)
        self.dl_state = TreeState(self.dl_view, self.dl_model)
        self.dl_model.rename_handler = self._rename_download

        self.lg_model = LinkGrabberTreeModel(grabber)
        self.lg_view = _make_tree(self.lg_model)
        self.lg_view.customContextMenuRequested.connect(self._grabber_menu)
        for col, width in enumerate((420, 110, 90, 170)):
            self.lg_view.setColumnWidth(col, width)
        self.lg_state = TreeState(self.lg_view, self.lg_model)
        self.lg_model.rename_handler = self._rename_grabber
        for view in (self.dl_view, self.lg_view):
            rename = QAction("Rename", view)
            rename.setShortcut(QKeySequence(Qt.Key_F2))
            rename.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            rename.triggered.connect(lambda checked=False, v=view: self._start_rename(v))
            view.addAction(rename)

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

        # --- actions --------------------------------------------------
        self._icon_actions = {}

        def action(text, slot, shortcut=None, icon_key=None):
            a = QAction(text, self)
            a.triggered.connect(slot)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            if icon_key:
                self._icon_actions[icon_key] = a
            # shortcuts must keep working while menu bar and toolbar are hidden
            self.addAction(a)
            return a

        self.act_add = action("&Add links…", self.add_links_dialog, "Ctrl+L", "add")
        self.act_paste = action("&Paste links", self._paste, QKeySequence.Paste)
        self.act_quit = action("&Quit", self.close, QKeySequence.Quit)
        self.act_start = action("&Start all", self.controller.start_all, None, "start")
        self.act_stop = action("S&top all", self.controller.stop_all, None, "stop")
        self.act_remove_finished = action("&Remove finished", self.controller.remove_finished, None, "remove_finished")
        self.act_settings = action("&Configure jdlite…", self.settings_dialog, "Ctrl+Shift+,", "settings")
        self.act_about = action("&About jdlite", self._about)
        self.act_about_qt = action("About &Qt", QApplication.aboutQt)
        self.act_menubar = action("Show &Menubar", self._toggle_menubar, "Ctrl+M", "menu")
        self.act_menubar.setCheckable(True)

        # --- toolbar ----------------------------------------------------
        tb = QToolBar("Main Toolbar")
        tb.setObjectName("mainToolBar")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.addToolBar(tb)
        self.toolbar = tb
        for act, text in ((self.act_add, "Add links"), (self.act_start, "Start"), (self.act_stop, "Stop"),
                          (self.act_remove_finished, "Remove finished")):
            act.setIconText(text)  # short labels in the toolbar
            tb.addAction(act)
        tb.addSeparator()
        tb.addWidget(QLabel(" Limit: "))
        self.limit_box = QSpinBox(minimum=0, maximum=10_000_000, value=settings.speed_limit_kib, suffix=" KiB/s")
        self.limit_box.setSpecialValueText("unlimited")
        self.limit_box.setSingleStep(256)
        self.limit_box.valueChanged.connect(self._limit_changed)
        tb.addWidget(self.limit_box)
        tb.addSeparator()
        self.act_settings.setIconText("Settings")
        tb.addAction(self.act_settings)
        # right aligned menu ("hamburger") button, only shown while the menu bar is hidden
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._spacer_action = tb.addWidget(spacer)
        self.menu_button = QToolButton()
        self.menu_button.setToolTip("Menu")
        self.menu_button.setPopupMode(QToolButton.InstantPopup)
        self.menu_button.setAutoRaise(True)
        self.menu_button.setStyleSheet("QToolButton::menu-indicator { image: none; width: 0px; }")
        self._menu_button_action = tb.addWidget(self.menu_button)
        self.act_toolbar = tb.toggleViewAction()
        self.act_toolbar.setText("Show &Toolbar")
        self.act_toolbar.toggled.connect(self._toolbar_toggled)

        # --- menu bar ---------------------------------------------------
        mb = self.menuBar()
        file_menu = mb.addMenu("&File")
        file_menu.addActions([self.act_add, self.act_paste])
        file_menu.addSeparator()
        file_menu.addAction(self.act_quit)
        dl_menu = mb.addMenu("&Downloads")
        dl_menu.addActions([self.act_start, self.act_stop])
        dl_menu.addSeparator()
        dl_menu.addAction(self.act_remove_finished)
        settings_menu = mb.addMenu("&Settings")
        settings_menu.addActions([self.act_menubar, self.act_toolbar])
        settings_menu.addSeparator()
        settings_menu.addAction(self.act_settings)
        help_menu = mb.addMenu("&Help")
        help_menu.addActions([self.act_about, self.act_about_qt])
        self._menus = [file_menu, dl_menu, settings_menu, help_menu]
        self.menu_button.setMenu(self._build_hamburger_menu())

        self._apply_icons()
        self.act_menubar.setChecked(settings.show_menubar)
        tb.setVisible(settings.show_toolbar)
        self._apply_menubar_visibility(settings.show_menubar)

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
    @staticmethod
    def _selected(view: QTreeView, model: PackageTreeModel) -> List:
        return selected_objects(view, model)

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
        forced_name = self.package_edit.text().strip()
        self.package_edit.clear()
        # the same packages as shown in the link grabber (crawler package or derived from the file name)
        groups: dict = {}
        for c in items:
            groups.setdefault(forced_name or c.group_name, []).append(c.link)
        self.grabber.take(items)
        for name, group in groups.items():
            self.controller.add(group, FilePackage(name), autostart=self.settings.autostart)
        self.tabs.setCurrentIndex(0)

    def _grabber_menu(self, pos) -> None:
        items = self._selected(self.lg_view, self.lg_model)
        if not items:
            return
        menu = QMenu(self)
        menu.addAction("Add to downloads", lambda: self._confirm(selected_only=True))
        self._add_rename_action(menu, self.lg_view)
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
        self._add_rename_action(menu, self.dl_view)
        menu.addAction("Copy URL", lambda: QGuiApplication.clipboard().setText(
            "\n".join(it.link.getPluginPatternMatcher() for it in items)))
        menu.addSeparator()
        menu.addAction("Remove", lambda: self.controller.remove(items))
        menu.exec(self.dl_view.viewport().mapToGlobal(pos))

    # ---- renaming --------------------------------------------------------
    def _add_rename_action(self, menu: QMenu, view: QTreeView) -> None:
        action = menu.addAction("Rename", lambda: self._start_rename(view))
        action.setShortcut(QKeySequence(Qt.Key_F2))
        action.setEnabled(view.currentIndex().isValid())

    @staticmethod
    def _start_rename(view: QTreeView) -> None:
        """Open the inline editor for the name of the current row (package or file)."""
        current = view.currentIndex()
        if current.isValid():
            index = current.sibling(current.row(), 0)
            view.setCurrentIndex(index)
            view.scrollTo(index)
            view.edit(index)

    def _rename_download(self, kind: str, obj, new_name: str):
        try:
            if kind == "group":
                package = obj.children[0].package
                self.controller.rename_package(package, new_name)
            else:
                self.controller.rename_item(obj, new_name)
        except (ValueError, OSError) as e:
            QMessageBox.warning(self, "Rename", str(e))
            return str(e)
        return None

    def _rename_grabber(self, kind: str, obj, new_name: str):
        try:
            if kind == "group":
                was_expanded = ("g", obj.key) in self.lg_state.expanded
                self.grabber.rename_group(list(obj.children), new_name)
                if was_expanded:
                    self.lg_state.expanded.add(("g", new_name.strip()))
            else:
                self.grabber.rename_link(obj, new_name)
        except ValueError as e:
            QMessageBox.warning(self, "Rename", str(e))
            return str(e)
        return None

    def _open_folder(self, item: DownloadItem) -> None:
        folder = os.path.dirname(item.file_path) if item.file_path else self.controller.target_dir(item)
        if not os.path.isdir(folder):
            folder = self.settings.download_dir
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def _open_download(self, index: QModelIndex) -> None:
        kind, item = self.dl_model.object_at(self.dl_view.model().mapToSource(index))
        if kind != "item":
            return  # double click on a package expands/collapses it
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

    # ---- menu bar / toolbar ---------------------------------------------
    def _build_hamburger_menu(self) -> QMenu:
        """Menu for the toolbar button: exactly the menus of the (hidden) menu bar."""
        menu = QMenu(self)
        for sub in self._menus:
            menu.addMenu(sub)
        return menu

    def _toggle_menubar(self) -> None:
        self._apply_menubar_visibility(self.act_menubar.isChecked())
        self.settings.show_menubar = self.act_menubar.isChecked()
        self.settings.save()

    def _apply_menubar_visibility(self, visible: bool) -> None:
        """Like Kate: without menu bar the toolbar (with the menu button) is always shown."""
        self.menuBar().setVisible(visible)
        self._spacer_action.setVisible(not visible)
        self._menu_button_action.setVisible(not visible)
        if not visible:
            self.toolbar.setVisible(True)
        self.act_toolbar.setEnabled(visible)

    def _toolbar_toggled(self, visible: bool) -> None:
        self.settings.show_toolbar = visible
        self.settings.save()

    def createPopupMenu(self) -> QMenu:
        """Right click on menu bar / toolbar: toggles for both (default only lists the toolbar)."""
        menu = QMenu(self)
        menu.addActions([self.act_menubar, self.act_toolbar])
        return menu

    def _about(self) -> None:
        from .. import __version__

        QMessageBox.about(self, "About jdlite",
                          f"<h3>jdlite {__version__}</h3>"
                          "<p>Lightweight download manager running ported JDownloader plugins.</p>"
                          "<p>License: GNU General Public License v3.0 or later</p>")

    def _apply_icons(self) -> None:
        if not getattr(self, "_icon_actions", None):
            return
        palette = QApplication.palette()
        icons.sync_icon_theme(palette)
        for key, act in self._icon_actions.items():
            act.setIcon(icons.icon(key, palette))
        if getattr(self, "menu_button", None) is not None:
            self.menu_button.setIcon(icons.icon("menu", palette))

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
