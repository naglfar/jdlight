"""Settings dialog."""

from __future__ import annotations

import os
import re

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QLineEdit, QMessageBox, QPushButton, QSpinBox)

from ..core.downloader import IF_EXISTS_OVERWRITE, IF_EXISTS_RENAME, IF_EXISTS_SKIP
from ..core.settings import Settings

IF_EXISTS_LABELS = (
    (IF_EXISTS_SKIP, "Skip the download (if the file has the same size, else rename)"),
    (IF_EXISTS_RENAME, "Save under a new name, e.g. \"name (1).ext\""),
    (IF_EXISTS_OVERWRITE, "Overwrite the existing file"),
)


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
        self.if_exists = QComboBox()
        for value, label in IF_EXISTS_LABELS:
            self.if_exists.addItem(label, value)
        self.if_exists.setCurrentIndex(max(0, self.if_exists.findData(settings.if_file_exists)))
        form.addRow("If the file exists", self.if_exists)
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
        s.if_file_exists = self.if_exists.currentData()
        s.proxy = self.proxy_edit.text().strip()
        s.proxy_hosts = self.proxy_hosts_edit.text().strip()
        s.proxy_ca_file = self.ca_edit.text().strip()
        s.verify_tls = self.verify_tls.isChecked()
        s.flaresolverr_url = self.fs_edit.text().strip()
        s.flaresolverr_timeout_s = self.fs_timeout.value()
        s.apply_network()
