"""The filter drops the known harmless Wayland message and passes everything else on."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import qInstallMessageHandler, qWarning  # noqa: E402

from jdlite.gui import qtlog  # noqa: E402


def test_filter_drops_only_the_known_message():
    seen = []
    previous = qInstallMessageHandler(lambda t, c, m: seen.append(m))
    try:
        qtlog.install()
        qWarning("This plugin supports grabbing the mouse only for popup windows")
        qWarning("something else")
    finally:
        qInstallMessageHandler(previous)
    assert seen == ["something else"]
