"""Entry point: ``python -m jdlite`` (GUI) or ``python -m jdlite --cli URL...``."""

from __future__ import annotations

import argparse
import logging
import sys


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def run_gui() -> int:
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        if sys.platform.startswith("linux"):
            print("jdlite uses the PySide6 of your distribution on Linux (for the desktop's Qt style).\n"
                  "Install it (e.g. 'pacman -S pyside6 qt6-webengine' or 'apt install python3-pyside6.*')\n"
                  "and create the environment with access to system packages:\n"
                  "    uv venv --system-site-packages && uv sync", file=sys.stderr)
            return 1
        raise

    from .core.controller import DownloadController
    from .core.linkgrabber import LinkGrabber
    from .core.settings import Settings, data_dir
    from .gui import translations
    from .gui.captcha import QtCaptchaSolver
    from .gui.main_window import MainWindow
    from .plugins.registry import PluginRegistry

    from .gui import qtlog

    qtlog.install()
    app = QApplication(sys.argv)
    app.setApplicationName("jdlite")
    app.setDesktopFileName("jdlite")
    settings = Settings.load()
    translations.install(app, settings.language)
    settings.apply_network()
    registry = PluginRegistry.default()
    solver = QtCaptchaSolver()
    controller = DownloadController(registry, settings, solver, state_file=str(data_dir() / "downloads.json"))
    controller.load()
    grabber = LinkGrabber(registry, settings.linkcheck_threads, auto_check=settings.auto_linkcheck,
                          duplicate_check=controller.duplicate_message)
    window = MainWindow(controller, grabber, settings, solver, len(registry))
    window.show()
    return app.exec()


def run_cli(urls, target: str, proxy=None, ca_file=None, flaresolverr=None) -> int:
    """Minimal headless mode: check and download the given URLs (no captcha support)."""
    import time

    from .core.controller import DownloadController, State
    from .core.linkgrabber import CheckState, LinkGrabber, guess_package_name
    from . import i18n
    from .core.settings import Settings
    from .i18n import _
    from .plugins.registry import PluginRegistry
    from .runtime.link import FilePackage

    settings = Settings.load()
    i18n.setup(settings.language)
    settings.download_dir = target
    if proxy is not None:
        settings.proxy, settings.proxy_hosts = proxy, ""
    if ca_file is not None:
        settings.proxy_ca_file = ca_file
    if flaresolverr is not None:
        settings.flaresolverr_url = flaresolverr
    settings.apply_network()
    registry = PluginRegistry.default()
    grabber = LinkGrabber(registry)
    grabber.add_text("\n".join(urls))
    grabber.wait_idle()
    if not grabber.links:
        print(_("No supported links."))
        return 1
    for c in grabber.links:
        pkg = f"[{c.package_name}] " if c.package_name else ""
        print(f"{_(c.state.value):12} {pkg}{c.link.getName()}  ({c.link.getDownloadSize()} B)  {_(c.message) if c.message else ''}")
    controller = DownloadController(registry, settings)
    links = grabber.take([c for c in grabber.links if c.plugin is not None and c.state != CheckState.OFFLINE])
    groups = {}
    for link in links:
        fp = link.getFilePackage()
        groups.setdefault(fp.getName() if fp is not None else "", []).append(link)
    for name, group in groups.items():
        controller.add(group, FilePackage(name or guess_package_name(group)))
    final = {State.FINISHED, State.FAILED, State.OFFLINE}
    while not all(it.state in final for it in controller.items):
        time.sleep(1)
        for it in controller.items:
            if it.state == State.DOWNLOADING and it.progress:
                print(f"\r{it.link.getName()}: {it.progress.loaded}/{it.progress.total}", end="", flush=True)
    print()
    for it in controller.items:
        print(f"{_(it.state.value):12} {it.link.getName()} {it.file_path or (_(it.message) if it.message else '')}")
    controller.shutdown()
    grabber.shutdown()
    return 0 if all(it.state == State.FINISHED for it in controller.items) else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="jdlite")
    ap.add_argument("--cli", nargs="+", metavar="URL", help="download without GUI")
    ap.add_argument("-o", "--output", default=".", help="target folder for --cli")
    ap.add_argument("--proxy", help="proxy URL for --cli (overrides the settings; '' = direct)")
    ap.add_argument("--ca-file", help="extra CA certificate for a TLS-intercepting proxy")
    ap.add_argument("--flaresolverr", help="FlareSolverr URL for --cli, e.g. http://localhost:8191/v1 ('' = off)")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    _setup_logging(args.verbose)
    if args.cli:
        return run_cli(args.cli, args.output, args.proxy, args.ca_file, args.flaresolverr)
    return run_gui()


if __name__ == "__main__":
    sys.exit(main())
