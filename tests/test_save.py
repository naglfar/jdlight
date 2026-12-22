"""Saving the download list: concurrent writers, delayed writing."""

import json
import os
import threading

from jdlite.core.controller import DownloadController
from jdlite.core.settings import Settings
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import DownloadLink, FilePackage


def _controller(tmp_path):
    return DownloadController(PluginRegistry(), Settings(download_dir=str(tmp_path)),
                              state_file=str(tmp_path / "state" / "downloads.json"))


def test_concurrent_saves_do_not_collide(tmp_path):
    """Parallel downloads finishing at once used to share one .tmp file (FileNotFoundError)."""
    ctrl = _controller(tmp_path)
    ctrl.add([DownloadLink(None, f"http://x/{i}.jpg") for i in range(200)], FilePackage("Post"), autostart=False)
    errors = []

    def worker():
        try:
            for _ in range(10):
                ctrl.save()
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    with open(ctrl.state_file, encoding="utf-8") as fh:
        assert len(json.load(fh)["items"]) == 200
    assert os.listdir(os.path.dirname(ctrl.state_file)) == ["downloads.json"]  # no temp files left
    ctrl.shutdown()


def test_changes_are_written_after_a_delay_and_on_shutdown(tmp_path):
    ctrl = _controller(tmp_path)
    ctrl.SAVE_DELAY = 60  # the scheduler must not write during the test
    ctrl.add([DownloadLink(None, "http://x/a.jpg")], FilePackage("Post"), autostart=False)
    assert not os.path.exists(ctrl.state_file)  # adding does not write the whole list at once
    assert ctrl._save_due is not None

    ctrl._save_due = 0  # due now
    ctrl._save_if_due()
    assert os.path.exists(ctrl.state_file)
    assert ctrl._save_due is None

    ctrl.add([DownloadLink(None, "http://x/b.jpg")], FilePackage("Post 2"), autostart=False)
    ctrl.shutdown()
    with open(ctrl.state_file, encoding="utf-8") as fh:
        assert len(json.load(fh)["items"]) == 2


def test_many_changes_are_written_once(tmp_path, monkeypatch):
    ctrl = _controller(tmp_path)
    ctrl.SAVE_DELAY = 60
    writes = []
    real_save = ctrl.save
    monkeypatch.setattr(ctrl, "save", lambda: (writes.append(1), real_save()))
    for i in range(50):
        ctrl.request_save()
    ctrl._save_if_due()
    assert writes == []  # not due yet
    ctrl._save_due = 0
    ctrl._save_if_due()
    ctrl._save_if_due()
    assert writes == [1]
    ctrl._stop.set()
