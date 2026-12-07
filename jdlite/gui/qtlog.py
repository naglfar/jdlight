"""Filter for harmless Qt messages that would otherwise clutter the terminal."""

from __future__ import annotations

import sys
from typing import Callable, Optional

from PySide6.QtCore import qInstallMessageHandler

#: messages (exact text) that are dropped
IGNORED_MESSAGES = {
    # Qt's Wayland plugin, emitted twice whenever a menu bar menu is closed by clicking its
    # title again: QMenuBar asks for a mouse grab, Wayland only allows that for popups and Qt
    # simply skips it. Nothing goes wrong.
    "This plugin supports grabbing the mouse only for popup windows",
}

_previous: Optional[Callable] = None


def _handler(msg_type, context, message: str) -> None:
    if message in IGNORED_MESSAGES:
        return
    if _previous is not None:
        _previous(msg_type, context, message)
        return
    print(message, file=sys.stderr)


def install() -> None:
    """Install the filter in front of the current (usually Qt's default) message handler."""
    global _previous
    _previous = qInstallMessageHandler(_handler)
