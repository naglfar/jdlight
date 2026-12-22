"""Main window: one download list with a filter sidebar; links are added through the "Add links" dialog."""

from __future__ import annotations

import os
import threading
from typing import List, Optional

from PySide6.QtCore import QEvent, QModelIndex, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QGuiApplication, QIcon, QKeySequence
from PySide6.QtWidgets import (QApplication, QDialog, QHeaderView, QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu,
                               QMessageBox, QSizePolicy, QSplitter, QToolBar, QToolButton, QTreeView, QTreeWidget,
                               QTreeWidgetItem, QWidget)

from ..core.controller import Category, DownloadController, DownloadItem, State, category_of
from ..core.linkgrabber import LinkGrabber
from ..core.settings import Settings
from ..i18n import _, ngettext
from ..runtime.encoding import format_size
from . import icons
from .add_links import AddLinksDialog
from .captcha import QtCaptchaSolver
from .models import DownloadTreeModel, format_speed, selected_objects
from .settings_dialog import SettingsDialog
from .fusion import TOOLBAR_FONT_DELTA, menubar_style, scaled_font, sidebar_item_style, toolbar_style
from .widgets import ProgressDelegate, TreeState, make_tree, style_list

#: presets of the speed limit menu in the status bar (KiB/s, 0 = unlimited)
SPEED_PRESETS = (0, 256, 512, 1024, 2048, 5120, 10240)


def _limit_text(kib: int) -> str:
    return _("unlimited") if kib <= 0 else f"{format_size(kib * 1024)}/s"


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
        self.add_dialog: Optional[AddLinksDialog] = None

        # --- download list ----------------------------------------------
        self.dl_model = DownloadTreeModel(controller)
        self.dl_view = make_tree(self.dl_model)
        self.dl_proxy = self.dl_view.model()
        self.dl_view.setItemDelegateForColumn(DownloadTreeModel.PROGRESS_COLUMN, ProgressDelegate(self.dl_view))
        self.dl_view.customContextMenuRequested.connect(self._download_menu)
        self.dl_view.doubleClicked.connect(self._open_download)
        for col, width in enumerate((380, 110, 90, 130, 100, 70)):
            self.dl_view.setColumnWidth(col, width)
        self.dl_state = TreeState(self.dl_view, self.dl_model)
        self.dl_model.rename_handler = self._rename_download
        self.dl_view.selectionModel().selectionChanged.connect(self._update_actions)
        self._view_action(_("Rename"), Qt.Key_F2, lambda: self._start_rename(self.dl_view))
        self._view_action(_("Remove"), QKeySequence.Delete, self._remove_selected)

        # --- filter sidebar ------------------------------------------------
        self.sidebar = QTreeWidget()
        self.sidebar.setHeaderHidden(True)
        self.sidebar.setColumnCount(2)
        self.sidebar.setRootIsDecorated(False)
        style_list(self.sidebar)
        # filter texts start where the menu texts and the first toolbar icon start
        self.sidebar.setFrameShape(QTreeWidget.NoFrame)
        self.sidebar.setStyleSheet(sidebar_item_style())
        self.sidebar.header().setStretchLastSection(False)
        self.sidebar.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.sidebar.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self._category_items = {}
        for category in Category:
            item = QTreeWidgetItem([_(category.value), "0"])
            item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            item.setData(0, Qt.UserRole, category)
            self.sidebar.addTopLevelItem(item)
            self._category_items[category] = item
        self.sidebar.setCurrentItem(self._category_items[Category.ALL])
        self.sidebar.currentItemChanged.connect(self._category_changed)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self.sidebar)
        splitter.addWidget(self.dl_view)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([160, 940])
        splitter.setChildrenCollapsible(False)
        self.setCentralWidget(splitter)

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

        # lambda: triggered(checked) would otherwise arrive as ``text=False`` and skip the clipboard
        self.act_add = action(_("&Add links…"), lambda: self.open_add_links(), "Ctrl+L", "add")
        self.act_paste = action(_("&Paste links"), self._paste, QKeySequence.Paste)
        self.act_quit = action(_("&Quit"), self.close, QKeySequence.Quit)
        self.act_start = action(_("&Start"), self._start, None, "start")
        self.act_pause = action(_("&Pause"), self._pause, None, "pause")
        self.act_remove = action(_("&Remove…"), self._remove_selected, None, "remove")
        self.act_remove_finished = action(_("Remove &finished"), self.controller.remove_finished, None, "remove_finished")
        self.act_select_all = action(_("Select &all"), self.dl_view.selectAll)
        self.act_find = action(_("&Filter…"), self._focus_search, QKeySequence.Find)
        self.act_settings = action(_("&Configure jdlite…"), self.settings_dialog, "Ctrl+Shift+,", "settings")
        self.act_about = action(_("&About jdlite"), self._about)
        self.act_about_qt = action(_("About &Qt"), QApplication.aboutQt)
        self.act_menubar = action(_("Show &Menubar"), self._toggle_menubar, "Ctrl+M", "menu")
        self.act_menubar.setCheckable(True)

        # --- toolbar ----------------------------------------------------
        tb = QToolBar(_("Main Toolbar"))
        tb.setObjectName("mainToolBar")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        tb.setFont(scaled_font(tb, TOOLBAR_FONT_DELTA))
        # no frame lines above/below the toolbar (Fusion draws them for menu bar and toolbar)
        tb.setStyleSheet(toolbar_style())
        self.menuBar().setStyleSheet(menubar_style())
        self.addToolBar(tb)
        self.toolbar = tb
        for act, text in ((self.act_add, _("Add links")), (self.act_start, _("Start")),
                          (self.act_pause, _("Pause")), (self.act_remove, _("Remove")),
                          (self.act_remove_finished, _("Remove finished"))):
            act.setIconText(text)  # short labels in the toolbar
            tb.addAction(act)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        self.search = QLineEdit()
        self.search.setPlaceholderText(_("Filter"))
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(280)
        self.search.setMinimumWidth(200)
        self._search_icon = self.search.addAction(QIcon(), QLineEdit.LeadingPosition)
        self.search.textChanged.connect(self.dl_proxy.set_text)
        self.search.textChanged.connect(lambda: self.dl_view.expandAll() if self.search.text() else None)
        tb.addWidget(self.search)
        # menu ("hamburger") button, only shown while the menu bar is hidden
        self.menu_button = QToolButton()
        self.menu_button.setToolTip(_("Menu"))
        self.menu_button.setAutoRaise(True)
        self._menu_button_action = tb.addWidget(self.menu_button)
        self.act_toolbar = tb.toggleViewAction()
        self.act_toolbar.setText(_("Show &Toolbar"))
        # "triggered" only fires for user actions ("toggled" also fires when Qt shows/hides the window)
        self.act_toolbar.triggered.connect(self._toolbar_toggled)

        # --- menu bar ---------------------------------------------------
        mb = self.menuBar()
        file_menu = mb.addMenu(_("&File"))
        file_menu.addActions([self.act_add, self.act_paste])
        file_menu.addSeparator()
        file_menu.addAction(self.act_quit)
        dl_menu = mb.addMenu(_("&Downloads"))
        dl_menu.addActions([self.act_start, self.act_pause])
        dl_menu.addSeparator()
        dl_menu.addActions([self.act_remove, self.act_remove_finished])
        dl_menu.addSeparator()
        dl_menu.addActions([self.act_select_all, self.act_find])
        settings_menu = mb.addMenu(_("&Settings"))
        settings_menu.addActions([self.act_menubar, self.act_toolbar])
        settings_menu.addSeparator()
        settings_menu.addAction(self.act_settings)
        help_menu = mb.addMenu(_("&Help"))
        help_menu.addActions([self.act_about, self.act_about_qt])
        self._menus = [file_menu, dl_menu, settings_menu, help_menu]
        # the menu is opened on click instead of being attached with setMenu(): that way no
        # dropdown arrow is drawn, without a style sheet that would replace the native look
        self._hamburger_menu = self._build_hamburger_menu()
        self.menu_button.clicked.connect(lambda: self._popup(self.menu_button, self._hamburger_menu))

        self._apply_icons()
        self.act_menubar.setChecked(settings.show_menubar)
        tb.setVisible(settings.show_toolbar)
        self._apply_menubar_visibility(settings.show_menubar)

        # --- status bar -------------------------------------------------
        self.status_captcha = QLabel()
        self.speed_button = QToolButton()
        self.speed_button.setAutoRaise(True)
        self.speed_button.setToolTip(_("Download speed – click to change the limit"))
        self._limit_menu = self._build_limit_menu()
        self.speed_button.clicked.connect(lambda: self._popup(self.speed_button, self._limit_menu, above=True))
        self.statusBar().addPermanentWidget(self.status_captcha)
        self.statusBar().addPermanentWidget(self.speed_button)
        self.statusBar().showMessage(ngettext("{n} hoster plugin loaded", "{n} hoster plugins loaded", plugin_count)
                                     .format(n=plugin_count), 8000)
        captcha_solver.queue_changed.connect(
            lambda n: self.status_captcha.setText(_("Captchas queued: {n}").format(n=n) if n else ""))

        # --- clipboard --------------------------------------------------
        self._last_clip = ""
        QGuiApplication.clipboard().dataChanged.connect(self._clipboard_changed)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh)
        self._timer.start(500)
        self._refresh()
        self._update_actions()

    @staticmethod
    def _popup(button: QToolButton, menu: QMenu, above: bool = False) -> None:
        if above:
            pos = button.mapToGlobal(button.rect().topLeft())
            pos.setY(pos.y() - menu.sizeHint().height())
        else:
            pos = button.mapToGlobal(button.rect().bottomLeft())
        menu.exec(pos)

    def _view_action(self, text, shortcut, slot) -> None:
        act = QAction(text, self.dl_view)
        act.setShortcut(QKeySequence(shortcut))
        act.setShortcutContext(Qt.WidgetWithChildrenShortcut)
        act.triggered.connect(slot)
        self.dl_view.addAction(act)

    # ---- refresh -------------------------------------------------------
    def _refresh(self) -> None:
        self._dirty.clear()
        self.dl_model.refresh()
        items = list(self.controller.items)
        counts = {c: 0 for c in Category}
        counts[Category.ALL] = len(items)
        for it in items:
            counts[category_of(it.state)] += 1
        for category, item in self._category_items.items():
            item.setText(1, str(counts[category]))
        self.act_remove_finished.setEnabled(counts[Category.FINISHED] > 0)
        total = self.controller.total_speed() if counts[Category.ACTIVE] else 0.0
        active = counts[Category.ACTIVE]
        speed = format_speed(total) or "0 B/s"
        parts = ["\u2193 " + speed, _("limit {limit}").format(limit=_limit_text(self.settings.speed_limit_kib))]
        if active:
            parts.append(ngettext("{n} active", "{n} active", active).format(n=active))
        self.speed_button.setText("  ·  ".join(parts))
        if self.add_dialog is not None and self.add_dialog.isVisible():
            self.add_dialog.refresh()

    def _category_changed(self, current, _previous) -> None:
        if current is not None:
            self.dl_proxy.set_category(current.data(0, Qt.UserRole))
            self.dl_view.expandAll()  # filtered views show the matching files directly

    def _focus_search(self) -> None:
        self.toolbar.setVisible(True)
        self.search.setFocus()
        self.search.selectAll()

    # ---- selection-aware actions ---------------------------------------------
    def _selected(self) -> List[DownloadItem]:
        return selected_objects(self.dl_view, self.dl_model)

    def _update_actions(self, *args) -> None:
        has_selection = bool(self.dl_view.selectionModel().selectedRows())
        self.act_start.setToolTip(_("Start selected downloads") if has_selection else _("Start all downloads"))
        self.act_pause.setToolTip(_("Pause selected downloads") if has_selection else _("Pause all downloads"))
        self.act_remove.setEnabled(has_selection)

    def _start(self) -> None:
        items = self._selected()
        if items:
            self.controller.start_items(items)
        else:
            self.controller.start_all()

    def _pause(self) -> None:
        items = self._selected()
        if items:
            self.controller.stop_items(items)
        else:
            self.controller.stop_all()

    def _remove_selected(self) -> None:
        items = self._selected()
        if not items:
            return
        text = ngettext("Remove {n} download from the list?", "Remove {n} downloads from the list?",
                        len(items)).format(n=len(items))
        if QMessageBox.question(self, _("Remove"), text + "\n" + _("Files on disk are kept.")) == QMessageBox.Yes:
            self.controller.remove(items)

    # ---- adding links ------------------------------------------------------
    def open_add_links(self, text: Optional[str] = None, activate: bool = True) -> AddLinksDialog:
        """Show the (non-modal) "Add links" dialog; ``text`` is searched for links right away."""
        if self.add_dialog is None:
            self.add_dialog = AddLinksDialog(self.grabber, self.controller, self.settings, self)
        dialog = self.add_dialog
        if text is None:
            clip = QGuiApplication.clipboard().text()
            if "://" in clip:
                dialog.set_input(clip)
        dialog.show()
        if activate:
            dialog.raise_()
            dialog.activateWindow()
        if text:
            dialog.add_text(text)
        return dialog

    def _paste(self) -> None:
        self.open_add_links(QGuiApplication.clipboard().text())

    def _clipboard_changed(self) -> None:
        if not self.settings.clipboard_monitor:
            return
        text = QGuiApplication.clipboard().text()
        if text and text != self._last_clip and "://" in text:
            self._last_clip = text
            self.open_add_links(text, activate=False)

    # ---- downloads -------------------------------------------------------
    def _download_menu(self, pos) -> None:
        items = self._selected()
        if not items:
            return
        menu = QMenu(self)
        menu.addAction(self.act_start)
        menu.addAction(self.act_pause)
        menu.addAction(_("Open folder"), lambda: self._open_folder(items[0]))
        rename = menu.addAction(_("Rename"), lambda: self._start_rename(self.dl_view))
        rename.setShortcut(QKeySequence(Qt.Key_F2))
        menu.addAction(_("Copy URL"), lambda: QGuiApplication.clipboard().setText(
            "\n".join(it.link.getPluginPatternMatcher() for it in items)))
        menu.addSeparator()
        remove = menu.addAction(_("Remove…"), self._remove_selected)
        remove.setShortcut(QKeySequence.Delete)
        menu.exec(self.dl_view.viewport().mapToGlobal(pos))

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
                self.controller.rename_package(obj.children[0].package, new_name)
            else:
                self.controller.rename_item(obj, new_name)
        except (ValueError, OSError) as e:
            QMessageBox.warning(self, _("Rename"), str(e))
            return str(e)
        return None

    def _open_folder(self, item: DownloadItem) -> None:
        folder = os.path.dirname(item.file_path) if item.file_path else self.controller.target_dir(item)
        if not os.path.isdir(folder):
            folder = self.settings.download_dir
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def _open_download(self, index: QModelIndex) -> None:
        kind, item = self.dl_model.object_at(self.dl_proxy.mapToSource(index))
        if kind != "item":
            return  # double click on a package expands/collapses it
        if item.state == State.FINISHED and item.file_path and os.path.exists(item.file_path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(item.file_path))

    # ---- speed limit -------------------------------------------------------
    def _build_limit_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.addSection(_("Speed limit"))
        for kib in SPEED_PRESETS:
            act = menu.addAction(_limit_text(kib), lambda k=kib: self.set_speed_limit(k))
            act.setCheckable(True)
        menu.addSeparator()
        menu.addAction(_("Custom…"), self._custom_limit)
        menu.aboutToShow.connect(lambda: [a.setChecked(a.text() == _limit_text(self.settings.speed_limit_kib))
                                          for a in menu.actions() if a.isCheckable()])
        return menu

    def _custom_limit(self) -> None:
        value, ok = QInputDialog.getInt(self, _("Speed limit"), _("Limit in KiB/s (0 = unlimited):"),
                                        self.settings.speed_limit_kib, 0, 10_000_000, 64)
        if ok:
            self.set_speed_limit(value)

    def set_speed_limit(self, kib: int) -> None:
        self.controller.set_speed_limit(kib)
        self.settings.save()
        self._refresh()

    def settings_dialog(self) -> None:
        dlg = SettingsDialog(self.settings, self)
        if dlg.exec() == QDialog.Accepted:
            dlg.apply()
            self.controller.set_speed_limit(self.settings.speed_limit_kib)
            self.settings.save()
            self._refresh()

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
        self._menu_button_action.setVisible(not visible)
        if not visible:
            self.toolbar.setVisible(True)
        self.act_toolbar.setEnabled(visible)

    def _toolbar_toggled(self, visible: bool) -> None:
        if visible == self.settings.show_toolbar:
            return
        self.settings.show_toolbar = visible
        self.settings.save()

    def createPopupMenu(self) -> QMenu:
        """Right click on menu bar / toolbar: toggles for both (default only lists the toolbar)."""
        menu = QMenu(self)
        menu.addActions([self.act_menubar, self.act_toolbar])
        return menu

    def _about(self) -> None:
        from .. import __version__

        QMessageBox.about(self, _("About jdlite"),
                          f"<h3>jdlite {__version__}</h3>"
                          "<p>" + _("Lightweight download manager running ported JDownloader plugins.") + "</p>"
                          "<p>" + _("License: GNU General Public License v3.0 or later") + "</p>")

    def _apply_icons(self) -> None:
        if not getattr(self, "_icon_actions", None):
            return
        palette = QApplication.palette()
        icons.sync_icon_theme(palette)
        for key, act in self._icon_actions.items():
            act.setIcon(icons.icon(key, palette))
        if getattr(self, "menu_button", None) is not None:
            self.menu_button.setIcon(icons.icon("menu", palette))
        if getattr(self, "_search_icon", None) is not None:
            self._search_icon.setIcon(icons.icon("search", palette))

    def changeEvent(self, event) -> None:
        # follow light/dark switches of the desktop at runtime
        if event.type() in (QEvent.ApplicationPaletteChange, QEvent.PaletteChange, QEvent.ThemeChange):
            self._apply_icons()
        super().changeEvent(event)

    def closeEvent(self, event) -> None:
        self.statusBar().showMessage(_("Shutting down …"))
        if self.add_dialog is not None:
            self.add_dialog.close()
        self.controller.shutdown()
        self.grabber.shutdown()
        self.settings.save()
        super().closeEvent(event)
