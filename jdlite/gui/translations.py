"""Activate the translations of jdlite and of Qt's own texts (standard buttons, file dialogs)."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QLocale, QTranslator

from .. import i18n


def install(app: QCoreApplication, language: str = "") -> str:
    """Set up gettext for ``language`` ("" = Qt's UI languages of the system); returns the language used."""
    lang = i18n.setup(language, system=QLocale.system().uiLanguages())
    if lang != i18n.SOURCE_LANGUAGE:
        # Qt's own texts in the same language, but only if jdlite itself is translated
        translator = QTranslator(app)
        if translator.load(QLocale(lang), "qtbase", "_", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
            app.installTranslator(translator)
    return lang
