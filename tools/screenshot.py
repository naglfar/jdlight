"""Render the README screenshot (docs/downloads.png) from demo data, without network.

    uv run python tools/screenshot.py [output.png]

The main window is filled with made-up downloads in different states and rendered
offscreen. Settings and the download list of the user are not touched.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="jdlite-shot-")
os.environ["XDG_CONFIG_HOME"] = os.path.join(_tmp, "config")
os.environ["XDG_DATA_HOME"] = os.path.join(_tmp, "data")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# rendered at twice the size (like a HiDPI screen) so that it stays sharp when scaled
os.environ.setdefault("QT_SCALE_FACTOR", "2")
os.environ.setdefault("QT_STYLE_OVERRIDE", "Breeze")  # falls back to Fusion if not installed

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from jdlite.core.controller import DownloadController, DownloadItem, State  # noqa: E402
from jdlite.core.downloader import SpeedMeter, TransferProgress  # noqa: E402
from jdlite.core.linkgrabber import LinkGrabber  # noqa: E402
from jdlite.core.settings import Settings  # noqa: E402
from jdlite.gui import translations  # noqa: E402
from jdlite.gui.captcha import QtCaptchaSolver  # noqa: E402
from jdlite.gui.main_window import MainWindow  # noqa: E402
from jdlite.gui.models import DownloadTreeModel  # noqa: E402
from jdlite.plugins.registry import PluginRegistry  # noqa: E402
from jdlite.runtime import DownloadLink, FilePackage  # noqa: E402

KIB, MIB = 1024, 1024 * 1024


class FixedMeter(SpeedMeter):
    def __init__(self, speed: float):
        super().__init__()
        self._speed = speed

    def speed(self) -> float:
        return self._speed


class DemoProgress(TransferProgress):
    """Progress with a fixed speed (the real one measures it over time)."""

    def __init__(self, loaded: int, total: int, speed: float):
        super().__init__()
        self.loaded, self.total, self._speed = loaded, total, speed

    def speed(self) -> float:
        return self._speed


def _item(package, host, url, name, size, state, loaded=0, speed=0.0, message=""):
    link = DownloadLink(None, url)
    link.host = host
    link.setName(name)
    link.setDownloadSize(size)
    link._setFilePackage(package)
    item = DownloadItem(link, package, state, message)
    if state in (State.DOWNLOADING, State.WAITING):
        item.progress = DemoProgress(loaded, size, speed)
    return item


def demo_items():
    gallery = FilePackage("Some Image Gallery")
    images = [
        _item(gallery, "pixhost.to", f"https://pixhost.to/show/1/{i}_photo{i:02d}.jpg", f"photo{i:02d}.jpg",
              size, state, loaded, speed)
        for i, (size, state, loaded, speed) in enumerate([
            (412 * KIB, State.FINISHED, 0, 0),
            (388 * KIB, State.FINISHED, 0, 0),
            (455 * KIB, State.FINISHED, 0, 0),
            (431 * KIB, State.DOWNLOADING, 297 * KIB, 410 * KIB),
            (402 * KIB, State.DOWNLOADING, 96 * KIB, 380 * KIB),
            (397 * KIB, State.QUEUED, 0, 0),
        ], start=1)]
    video = FilePackage("Holiday Video")
    backup = FilePackage("Project Backup")
    archive = FilePackage("Old Archive")
    return images + [
        _item(video, "gofile.io", "https://gofile.io/d/AbC123", "holiday-2026.mp4", 1460 * MIB,
              State.DOWNLOADING, 657 * MIB, 6.2 * MIB),
        _item(backup, "1fichier.com", "https://1fichier.com/?abc123", "backup.part1.rar", 500 * MIB,
              State.WAITING, 0, 0, "Waiting 42s"),
        _item(backup, "1fichier.com", "https://1fichier.com/?def456", "backup.part2.rar", 318 * MIB, State.QUEUED),
        _item(archive, "rapidgator.net", "https://rapidgator.net/file/0123/archive.zip", "archive.zip", 210 * MIB,
              State.OFFLINE, message="File not found"),
    ]


def main(output: str) -> None:
    app = QApplication(sys.argv[:1])
    settings = Settings.load()
    translations.install(app, "en")
    registry = PluginRegistry.default()
    controller = DownloadController(registry, settings)  # not running: nothing is downloaded
    for item in demo_items():
        controller.packages[item.package.id] = item.package
        controller.items.append(item)
    speeds: dict = {}
    for item in controller.items:
        speeds[item.package.id] = speeds.get(item.package.id, 0.0) + (item.progress.speed() if item.progress else 0.0)
    controller._package_meters = {pid: FixedMeter(speed) for pid, speed in speeds.items()}
    controller.meter = FixedMeter(sum(speeds.values()))
    grabber = LinkGrabber(registry, auto_check=False)
    window = MainWindow(controller, grabber, settings, QtCaptchaSolver(), len(registry))
    window.resize(1100, 400)
    window.show()
    window._refresh()
    app.processEvents()
    view = window.dl_view
    view.expand(view.model().index(0, 0))  # the gallery, to show single files as well
    view.setColumnWidth(0, 290)
    for column in range(1, view.model().columnCount() - 1):
        view.resizeColumnToContents(column)
    view.setColumnWidth(DownloadTreeModel.PROGRESS_COLUMN, 140)

    def save() -> None:
        window.grab().save(output)
        print(f"wrote {output}")
        app.quit()

    QTimer.singleShot(1500, save)  # let the periodic refresh and the layout settle
    app.exec()
    controller.shutdown()
    grabber.shutdown()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "docs" / "downloads.png"))
