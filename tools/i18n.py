"""Translation catalogs of jdlite (needs the dev dependency Babel).

    uv run python tools/i18n.py extract        # jdlite/locale/jdlite.pot from the source
    uv run python tools/i18n.py init de        # new catalog jdlite/locale/de/LC_MESSAGES/jdlite.po
    uv run python tools/i18n.py update         # merge new texts of the .pot into all .po files
    uv run python tools/i18n.py compile        # .po -> .mo (shipped with the package)

Texts are found in ``_()``, ``N_()`` and ``ngettext()`` calls (see jdlite/i18n.py). The ported
plugins are not scanned: their texts stay English.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCALE = ROOT / "jdlite" / "locale"
POT = LOCALE / "jdlite.pot"
DOMAIN = "jdlite"
#: scanned sources (relative to the repository); plugins are left out on purpose
SOURCES = ("jdlite/__main__.py", "jdlite/core", "jdlite/gui")


def _babel(*args: str) -> None:
    subprocess.run([sys.executable, "-m", "babel.messages.frontend", *args], check=True, cwd=ROOT)


def extract(output: Path = POT) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    _babel("extract", "--no-wrap", "--sort-by-file", "--project=jdlite", "--copyright-holder=jdlite contributors",
           "-k", "_", "-k", "N_", "-k", "ngettext:1,2", "--no-default-keywords",
           "-o", str(output), *SOURCES)


def init(lang: str) -> None:
    _babel("init", "-D", DOMAIN, "-i", str(POT), "-d", str(LOCALE), "-l", lang, "--no-wrap")


def update() -> None:
    _babel("update", "-D", DOMAIN, "-i", str(POT), "-d", str(LOCALE), "--no-wrap", "--ignore-obsolete")


def compile_catalogs() -> None:
    if any(LOCALE.glob(f"*/LC_MESSAGES/{DOMAIN}.po")):
        _babel("compile", "-D", DOMAIN, "-d", str(LOCALE), "--statistics")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("extract")
    sub.add_parser("init").add_argument("lang")
    sub.add_parser("update")
    sub.add_parser("compile")
    args = parser.parse_args()
    if args.command == "extract":
        extract()
    elif args.command == "init":
        init(args.lang)
    elif args.command == "update":
        update()
    else:
        compile_catalogs()
    return 0


if __name__ == "__main__":
    sys.exit(main())
