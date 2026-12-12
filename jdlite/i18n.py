"""Translations (gettext).

Source texts are English. Code marks user visible texts with:

- ``_("text")`` – translated where it is called;
- ``ngettext("one link", "{n} links", n).format(n=n)`` – texts with a number;
- ``N_("text")`` – only marks a text for extraction (module constants, enum values); it is
  translated later with ``_()`` where it is shown.

Placeholders are named (``{name}``) and filled with ``.format()`` after the translation, never
f-strings inside ``_()`` (they would not be found by the extraction).

Catalogs live in ``jdlite/locale/<lang>/LC_MESSAGES/jdlite.mo``; ``tools/i18n.py`` extracts
the texts and creates, updates and compiles the catalogs. Without a catalog (English) all
texts are shown as written in the code. Log messages and texts of ported plugins are not
translated.
"""

from __future__ import annotations

import gettext
import locale
import logging
import os
from pathlib import Path
from typing import Iterable, List, Optional

log = logging.getLogger(__name__)

DOMAIN = "jdlite"
LOCALE_DIR = Path(__file__).resolve().parent / "locale"
SOURCE_LANGUAGE = "en"

_translation: gettext.NullTranslations = gettext.NullTranslations()
_language = SOURCE_LANGUAGE


def _(message: str) -> str:
    return _translation.gettext(message)


def ngettext(singular: str, plural: str, n: int) -> str:
    return _translation.ngettext(singular, plural, n)


def N_(message: str) -> str:  # noqa: N802 - gettext convention
    return message


def available_languages(locale_dir: Optional[Path] = None) -> List[str]:
    """Language codes with a compiled catalog, plus the source language."""
    base = locale_dir or LOCALE_DIR
    found = {p.parent.parent.name for p in base.glob(f"*/LC_MESSAGES/{DOMAIN}.mo")} if base.is_dir() else set()
    return [SOURCE_LANGUAGE] + sorted(found - {SOURCE_LANGUAGE})


def system_languages() -> List[str]:
    """Preferred languages of the user from the environment (gettext order), e.g. ``["de_DE", "de"]``."""
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(var)
        if value:
            return [v.split(".")[0] for v in value.split(":") if v and v not in ("C", "POSIX")]
    try:
        code = locale.getlocale()[0]
    except ValueError:
        code = None
    return [code] if code else []


def _expand(languages: Iterable[str]) -> List[str]:
    """``de-AT`` -> ``de_AT``, ``de``; duplicates removed, order kept."""
    result: List[str] = []
    for lang in languages:
        lang = lang.replace("-", "_")
        for candidate in (lang, lang.split("_")[0]):
            if candidate and candidate not in result:
                result.append(candidate)
    return result


def setup(language: str = "", system: Optional[Iterable[str]] = None, locale_dir: Optional[Path] = None) -> str:
    """Activate the translation for ``language`` ("" = the system's languages); returns the language used.

    ``system`` overrides the detected system languages (the GUI passes Qt's UI languages).
    """
    global _translation, _language
    wanted = _expand([language] if language else (system if system is not None else system_languages()))
    base = locale_dir or LOCALE_DIR
    for lang in wanted:
        if lang == SOURCE_LANGUAGE:
            break
        try:
            _translation = gettext.translation(DOMAIN, str(base), languages=[lang])
            # gettext falls back from "de_AT" to "de" itself: report the catalog's language
            _language = (_translation.info().get("language") or lang).replace("-", "_")
            lang = _language
            log.info("Language: %s", lang)
            return lang
        except OSError:
            continue
    _translation, _language = gettext.NullTranslations(), SOURCE_LANGUAGE
    return SOURCE_LANGUAGE


def current_language() -> str:
    return _language
