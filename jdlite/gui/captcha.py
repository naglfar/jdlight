"""Captcha solving in the GUI.

Image selection captchas (pick the matching images) get a grid of toggle
buttons. Web captchas (reCaptcha v2, hCaptcha, Turnstile) are shown in a
QWebEngineView. The widget page is loaded with ``setHtml(html, baseUrl)``
where baseUrl is the hoster page, so the widget sees the hoster's origin
and accepts its site key - the same idea as JD's browser solver.
"""

from __future__ import annotations

import html
import logging
from collections import deque
from typing import Deque, List, Optional

from PySide6.QtCore import QObject, QSize, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QGridLayout, QLabel, QLineEdit, QToolButton, QVBoxLayout,
                               QWidget)

from ..i18n import _
from ..runtime.captcha import CaptchaChallenge, CaptchaSolver, CaptchaType

log = logging.getLogger(__name__)

_WIDGETS = {
    CaptchaType.RECAPTCHA_V2: ("https://www.google.com/recaptcha/api.js", "g-recaptcha", "grecaptcha"),
    CaptchaType.RECAPTCHA_V2_INVISIBLE: ("https://www.google.com/recaptcha/api.js", "g-recaptcha", "grecaptcha"),
    CaptchaType.HCAPTCHA: ("https://js.hcaptcha.com/1/api.js", "h-captcha", "hcaptcha"),
    CaptchaType.TURNSTILE: ("https://challenges.cloudflare.com/turnstile/v0/api.js", "cf-turnstile", "turnstile"),
}

_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<title>jdlite captcha</title>
<script src="{script}" async defer></script>
<style>body{{font-family:sans-serif;display:flex;flex-direction:column;align-items:center;
justify-content:center;height:95vh;margin:0}}p{{color:#555}}</style></head>
<body><p>Captcha for <b>{host}</b></p>
<div class="{css}" data-sitekey="{sitekey}" data-callback="jdliteDone"></div>
<script>window.__jdliteToken=null;function jdliteDone(t){{window.__jdliteToken=t;}}</script>
</body></html>"""


def build_widget_page(challenge: CaptchaChallenge) -> str:
    script, css, _unused = _WIDGETS[challenge.type]
    return _PAGE.format(script=script, css=css, sitekey=html.escape(challenge.site_key or "", quote=True),
                        host=html.escape(challenge.host))


class WebCaptchaDialog(QDialog):
    def __init__(self, challenge: CaptchaChallenge, parent: Optional[QWidget] = None):
        super().__init__(parent)
        from PySide6.QtWebEngineWidgets import QWebEngineView

        self.challenge = challenge
        self.token: Optional[str] = None
        self.setWindowTitle(_("Captcha – {host}").format(host=challenge.host))
        self.resize(480, 640)
        layout = QVBoxLayout(self)
        self.view = QWebEngineView(self)
        layout.addWidget(self.view)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        base = QUrl(challenge.page_url or f"https://{challenge.host}/")
        self.view.setHtml(build_widget_page(challenge), base)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._timer.start(500)

    def _poll(self) -> None:
        self.view.page().runJavaScript("window.__jdliteToken", 0, self._on_token)

    def _on_token(self, value) -> None:
        if value and not self.token:
            self.token = str(value)
            self._timer.stop()
            self.accept()


class ImageCaptchaDialog(QDialog):
    def __init__(self, challenge: CaptchaChallenge, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle((_("Captcha – {host}") if challenge.type == CaptchaType.IMAGE
                             else _("Input – {host}")).format(host=challenge.host))
        layout = QVBoxLayout(self)
        if challenge.type == CaptchaType.IMAGE and challenge.image:
            pix = QPixmap()
            pix.loadFromData(challenge.image)
            if pix.width() < 200:
                pix = pix.scaledToWidth(pix.width() * 2)
            img = QLabel()
            img.setPixmap(pix)
            layout.addWidget(img)
            layout.addWidget(QLabel(_("Please enter the code:")))
        else:
            layout.addWidget(QLabel(challenge.explain or _("Input required:")))
        self.edit = QLineEdit()
        if challenge.type == CaptchaType.TEXT_INPUT and "pass" in (challenge.explain or "").lower():
            self.edit.setEchoMode(QLineEdit.Password)
        layout.addWidget(self.edit)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def value(self) -> str:
        return self.edit.text().strip()


def _pixmap(data: Optional[bytes]) -> QPixmap:
    pix = QPixmap()
    if data:
        pix.loadFromData(data)
    return pix


class ImageSelectCaptchaDialog(QDialog):
    """Pick the matching images out of a grid (e.g. FileJoker's "pick shapes similar to the above")."""

    TILE = 96

    def __init__(self, challenge: CaptchaChallenge, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(_("Captcha – {host}").format(host=challenge.host))
        layout = QVBoxLayout(self)
        if challenge.example:
            example = QLabel()
            example.setPixmap(self._scaled(_pixmap(challenge.example)))
            example.setAlignment(Qt.AlignCenter)
            layout.addWidget(example)
        hint = QLabel(challenge.explain or _("Select all matching images"))
        hint.setAlignment(Qt.AlignCenter)
        layout.addWidget(hint)
        grid = QGridLayout()
        self.buttons: List[QToolButton] = []
        columns = max(1, challenge.columns)
        for i, data in enumerate(challenge.choices):
            button = QToolButton()
            button.setCheckable(True)
            button.setIcon(QIcon(self._scaled(_pixmap(data))))
            button.setIconSize(QSize(self.TILE, self.TILE))
            button.setFixedSize(self.TILE + 14, self.TILE + 14)
            button.setToolTip(_("Image {n}").format(n=i + 1))
            button.setStyleSheet("QToolButton { border: 4px solid transparent; border-radius: 6px; padding: 1px;"
                                 " background: transparent; }"
                                 "QToolButton:hover { border-color: palette(mid); }"
                                 "QToolButton:checked { border-color: palette(highlight); }")
            grid.addWidget(button, i // columns, i % columns)
            self.buttons.append(button)
        layout.addLayout(grid)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _scaled(self, pix: QPixmap) -> QPixmap:
        """Scale to the tile size (small captcha images are enlarged so shapes are easy to see)."""
        if pix.isNull():
            return pix
        return pix.scaled(self.TILE, self.TILE, Qt.KeepAspectRatio, Qt.SmoothTransformation)

    def value(self) -> str:
        """Comma separated indices of the selected images."""
        return ",".join(str(i) for i, b in enumerate(self.buttons) if b.isChecked())


class QtCaptchaSolver(QObject, CaptchaSolver):
    """Receives challenges from worker threads and shows them one after another."""

    _incoming = Signal(object)
    queue_changed = Signal(int)

    def __init__(self, parent_widget: Optional[QWidget] = None):
        QObject.__init__(self)
        self.parent_widget = parent_widget
        self._queue: Deque[CaptchaChallenge] = deque()
        self._busy = False
        self._incoming.connect(self._enqueue)

    def submit(self, challenge: CaptchaChallenge) -> None:  # called from worker threads
        self._incoming.emit(challenge)

    @Slot(object)
    def _enqueue(self, challenge: CaptchaChallenge) -> None:
        self._queue.append(challenge)
        self.queue_changed.emit(len(self._queue))
        if not self._busy:
            QTimer.singleShot(0, self._next)

    def _next(self) -> None:
        if not self._queue:
            self._busy = False
            return
        self._busy = True
        challenge = self._queue.popleft()
        self.queue_changed.emit(len(self._queue))
        try:
            if challenge.type in _WIDGETS:
                dlg = WebCaptchaDialog(challenge, self.parent_widget)
                ok = dlg.exec() == QDialog.Accepted
                challenge.solve(dlg.token if ok else None)
            elif challenge.type == CaptchaType.IMAGE_SELECT:
                dlg = ImageSelectCaptchaDialog(challenge, self.parent_widget)
                ok = dlg.exec() == QDialog.Accepted
                challenge.solve(dlg.value() if ok else None)
            else:
                dlg = ImageCaptchaDialog(challenge, self.parent_widget)
                ok = dlg.exec() == QDialog.Accepted
                challenge.solve(dlg.value() if ok and dlg.value() else None)
        except Exception:  # pragma: no cover - never leave a worker hanging
            log.exception("captcha dialog failed")
            challenge.skip()
        QTimer.singleShot(0, self._next)
