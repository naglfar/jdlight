"""Translations: gettext setup, plurals, extraction, translated GUI texts."""

import os
import re
from pathlib import Path

import pytest
from babel.messages.catalog import Catalog
from babel.messages.mofile import write_mo

from jdlite import i18n
from jdlite.i18n import _, ngettext

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def german(tmp_path):
    """A small German catalog; the English source texts are restored afterwards."""
    catalog = Catalog(locale="de", domain=i18n.DOMAIN)
    catalog.add("Add links", "Links hinzufügen")
    catalog.add("&File", "&Datei")
    catalog.add("Queued", "Wartet")
    catalog.add("Already in downloads", "Schon in den Downloads")
    catalog.add(("Add {n} file", "Add {n} files"), ("{n} Datei hinzufügen", "{n} Dateien hinzufügen"))
    target = tmp_path / "de" / "LC_MESSAGES"
    target.mkdir(parents=True)
    with open(target / f"{i18n.DOMAIN}.mo", "wb") as fh:
        write_mo(fh, catalog)
    yield tmp_path
    i18n.setup(i18n.SOURCE_LANGUAGE)


def test_source_language_without_catalog():
    assert i18n.setup("en") == "en"
    assert _("Add links") == "Add links"
    assert ngettext("Add {n} file", "Add {n} files", 2).format(n=2) == "Add 2 files"


def test_german_catalog(german):
    assert i18n.setup("de", locale_dir=german) == "de"
    assert i18n.current_language() == "de"
    assert _("Add links") == "Links hinzufügen"
    assert _("not in the catalog") == "not in the catalog"
    assert ngettext("Add {n} file", "Add {n} files", 1).format(n=1) == "1 Datei hinzufügen"
    assert ngettext("Add {n} file", "Add {n} files", 3).format(n=3) == "3 Dateien hinzufügen"
    assert i18n.available_languages(german) == ["en", "de"]


def test_language_selection(german):
    # region variants fall back to the language, the first available language of the list wins
    assert i18n.setup("", system=["de-AT", "en-US"], locale_dir=german) == "de"
    assert i18n.setup("", system=["fr-FR", "de_DE"], locale_dir=german) == "de"
    # English preferred over German: the source texts
    assert i18n.setup("", system=["en-GB", "de-DE"], locale_dir=german) == "en"
    assert i18n.setup("fr", locale_dir=german) == "en"
    assert _("Add links") == "Add links"


def test_system_languages(monkeypatch):
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    assert i18n.system_languages() == ["de_DE"]
    monkeypatch.setenv("LANGUAGE", "fr:de")
    assert i18n.system_languages() == ["fr", "de"]


def test_extraction(tmp_path):
    from tools.i18n import extract

    pot = tmp_path / "jdlite.pot"
    extract(pot)
    text = pot.read_text(encoding="utf-8")
    for msgid in ('msgid "&Add links…"', 'msgid "Queued"', 'msgid "Not checked"', 'msgid "Add {n} file"',
                  'msgid_plural "Add {n} files"', 'msgid "Skip the download (if the file has the same size, else rename)"'):
        assert msgid in text, msgid
    assert "jdlite/plugins/" not in text  # texts of ported plugins stay English


def test_no_formatted_strings_inside_gettext_calls():
    """_(f"...") would never be found in a catalog; placeholders are filled with .format()."""
    pattern = re.compile(r"\b(?:_|N_|ngettext)\(\s*f[\"']")
    offenders = [f"{path}:{n}" for path in (ROOT / "jdlite").rglob("*.py")
                 for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if pattern.search(line)]
    assert offenders == []


def test_compiled_catalogs_exist():
    for po in (ROOT / "jdlite" / "locale").glob("*/LC_MESSAGES/*.po"):
        assert po.with_suffix(".mo").exists(), f"{po}: run tools/i18n.py compile"


def test_gui_uses_the_translation(german, tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from jdlite.core.controller import DownloadController
    from jdlite.core.linkgrabber import LinkGrabber
    from jdlite.core.settings import Settings
    from jdlite.gui.captcha import QtCaptchaSolver
    from jdlite.gui.main_window import MainWindow
    from jdlite.gui.models import DownloadTreeModel
    from jdlite.plugins.registry import PluginRegistry

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    QApplication.instance() or QApplication([])
    i18n.setup("de", locale_dir=german)
    reg = PluginRegistry()
    settings = Settings.load()
    w = MainWindow(DownloadController(reg, settings), LinkGrabber(reg), settings, QtCaptchaSolver(), 0)
    try:
        assert w._menus[0].title() == "&Datei"
        assert w.act_add.iconText() == "Links hinzufügen"
        assert w._category_items  # sidebar built from the translated category names
        model = DownloadTreeModel(w.controller)
        assert model.headerData(0, Qt.Horizontal) == "Name"  # not in the catalog: source text
    finally:
        w.controller.shutdown()
        w.grabber.shutdown()
