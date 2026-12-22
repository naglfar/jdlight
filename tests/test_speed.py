"""Speed and ETA: measured where the data arrives, steady across many small files."""

import os

from jdlite.core.downloader import SpeedMeter, TransferProgress

KIB = 1024


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_speed_of_a_download_shorter_than_one_refresh():
    clock = Clock()
    meter = SpeedMeter(clock)
    for _ in range(4):  # 400 KiB within 0.3 s, finished before the GUI looked at it
        meter.add(100 * KIB)
        clock.now += 0.1
    assert meter.speed() > 0


def test_first_chunks_do_not_show_a_huge_speed():
    clock = Clock()
    meter = SpeedMeter(clock)
    meter.add(64 * KIB)
    clock.now += 0.01
    assert meter.speed() == 64 * KIB / SpeedMeter.MIN_SPAN


def test_shared_meter_is_steady_across_many_small_files():
    clock = Clock()
    package = SpeedMeter(clock)
    speeds = []
    for _ in range(20):  # small files one after another, 400 KiB/s, short gaps between them
        progress = TransferProgress(package)
        for _ in range(5):
            progress.add(40 * KIB)
            clock.now += 0.1
        clock.now += 0.05  # next file starts
        speeds.append(package.speed())
    steady = speeds[5:]  # once the 3 s window is full
    assert all(300 * KIB < s < 400 * KIB for s in steady), [int(s / KIB) for s in steady]


def test_speed_falls_to_zero_when_nothing_arrives():
    clock = Clock()
    meter = SpeedMeter(clock)
    for _ in range(10):
        meter.add(10 * KIB)
        clock.now += 0.1
    clock.now += SpeedMeter.WINDOW + 0.5
    assert meter.speed() == 0


def test_package_speed_and_eta_in_the_model(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from jdlite.core.controller import DownloadController, DownloadItem, State
    from jdlite.core.settings import Settings
    from jdlite.gui.models import DownloadTreeModel
    from jdlite.plugins.registry import PluginRegistry
    from jdlite.runtime import DownloadLink, FilePackage

    QApplication.instance() or QApplication([])
    ctrl = DownloadController(PluginRegistry(), Settings(download_dir=str(tmp_path)))
    package = FilePackage("Gallery")
    items = []
    for i in range(3):
        link = DownloadLink(None, f"https://img.invalid/{i}.jpg")
        link.setDownloadSize(400 * KIB)
        link._setFilePackage(package)
        items.append(DownloadItem(link, package, State.FINISHED if i == 0 else State.QUEUED))
    ctrl.items.extend(items)
    # the second file is just starting: it has no own speed yet, but the package has one
    items[1].state = State.DOWNLOADING
    meter = SpeedMeter()
    ctrl._package_meters[package.id] = meter
    items[1].progress = TransferProgress(meter)
    meter.add(800 * KIB)
    model = DownloadTreeModel(ctrl)
    model.refresh()
    group = model.index(0, 0)
    speed = model.data(model.index(0, 4), Qt.DisplayRole)
    eta = model.data(model.index(0, 5), Qt.DisplayRole)
    assert speed and eta, (speed, eta)
    ctrl.shutdown()
    assert group.isValid()


def test_eta_estimates_files_of_unknown_size(tmp_path):
    from jdlite.core.controller import DownloadController, DownloadItem, State
    from jdlite.core.settings import Settings
    from jdlite.gui.models import DownloadTreeModel
    from jdlite.plugins.registry import PluginRegistry
    from jdlite.runtime import DownloadLink, FilePackage

    ctrl = DownloadController(PluginRegistry(), Settings(download_dir=str(tmp_path)))
    package = FilePackage("Gallery")
    for i, (size, state) in enumerate([(300 * KIB, State.FINISHED), (500 * KIB, State.FINISHED),
                                       (-1, State.QUEUED), (-1, State.QUEUED), (-1, State.OFFLINE)]):
        link = DownloadLink(None, f"https://img.invalid/{i}.jpg")
        if size > 0:
            link.setDownloadSize(size)
        ctrl.items.append(DownloadItem(link, package, state))
    model = DownloadTreeModel(ctrl)
    model.refresh()
    assert model.summary(model.groups[0]).remaining == 2 * 400 * KIB  # two queued files of average size
    unknown = FilePackage("Unknown sizes")
    ctrl.items.append(DownloadItem(DownloadLink(None, "https://img.invalid/x.jpg"), unknown, State.QUEUED))
    model.refresh()
    assert model.summary(model.groups[1]).remaining is None  # nothing known: no ETA instead of a wrong one
    ctrl.shutdown()


def test_package_status_does_not_flicker_between_small_files(tmp_path):
    from PySide6.QtCore import Qt

    from jdlite.core.controller import DownloadController, DownloadItem, State
    from jdlite.core.settings import Settings
    from jdlite.gui.models import DownloadTreeModel
    from jdlite.plugins.registry import PluginRegistry
    from jdlite.runtime import DownloadLink, FilePackage

    ctrl = DownloadController(PluginRegistry(), Settings(download_dir=str(tmp_path)))
    package = FilePackage("Gallery")
    items = [DownloadItem(DownloadLink(None, f"https://img.invalid/{i}.jpg"), package, State.QUEUED)
             for i in range(3)]
    ctrl.items.extend(items)
    clock = Clock()
    model = DownloadTreeModel(ctrl)
    model._clock = clock

    def status():
        model.refresh()
        return model.data(model.index(0, 6), Qt.DisplayRole)

    assert status() == "0/3 finished"  # waiting for a slot: not downloading
    items[0].state = State.RUNNING  # "Starting" counts as active too
    assert status() == "Downloading (1), 0/3 finished"
    items[0].state = State.FINISHED  # gap before the next file starts
    clock.now += 0.5
    assert status() == "Downloading (1), 1/3 finished"
    items[1].state = State.DOWNLOADING
    clock.now += 0.5
    assert status() == "Downloading (1), 1/3 finished"
    items[1].state = State.FINISHED
    clock.now += DownloadTreeModel.ACTIVE_HOLD + 0.1  # nothing started for a while: the package is idle
    assert status() == "2/3 finished"
    items[2].state = State.FINISHED  # the last file: no hold
    assert status() == "3/3 finished"
    ctrl.shutdown()
