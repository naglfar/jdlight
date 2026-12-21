# jdlite

Lightweight Qt download manager running JDownloader plugins ported to Python

The [JDownloader](https://jdownloader.org/) plugins run on a re-implemented JD plugin API,
so ports stay close to the Java originals; the GUI is PySide6.

![Downloads](docs/downloads.png)

- Hosters: 1fichier, Rapidgator, MEGA, Google Drive, Gofile, Mediafire, Pixeldrain and more,
  plus ~200 XFileSharing / YetiShare hosters generated from the JD sources
- Crawlers for folders, forum threads and image hosts
- Captchas (reCAPTCHA, hCaptcha, Turnstile, image captchas) solved in a dialog
- Cloudflare / DDoS-Guard via [FlareSolverr](https://github.com/FlareSolverr/FlareSolverr),
  proxy support
- Not yet: accounts/premium, extraction, Click'n'Load (see [TODO.md](TODO.md))

## Development

The project is managed with [uv](https://docs.astral.sh/uv/). On Linux jdlite uses the
PySide6 of your distribution, so that the desktop's Qt style and integration (e.g. KDE
Breeze) are used; on Windows and macOS PySide6 comes from PyPI.

```bash
sudo pacman -S pyside6 qt6-webengine     # Arch/Manjaro; Debian/Ubuntu: python3-pyside6.*
uv venv --system-site-packages           # Linux: the venv must see the system PySide6
uv sync
uv run jdlite                            # GUI
uv run jdlite --cli URL [URL…]           # download without GUI
uv run pytest
```

Tools:

| Command | Purpose |
|---|---|
| `uv run python tools/convert_templates.py <jd mirror> --report` | regenerate the XFS / YetiShare hosters from the JD sources |
| `uv run python tools/upstream_changes.py [--diff]` | ported plugins whose Java source changed upstream (`JD_CLASS`, `JD_REVISION`) |
| `uv run python tools/i18n.py extract\|init\|update\|compile` | translation catalogs (gettext) |
| `uv run python tools/screenshot.py` | regenerate `docs/downloads.png` |
| `packaging/build_nuitka.sh` | standalone build (Nuitka) |

## License

GNU General Public License v3.0 or later, see [LICENSE](LICENSE). The ported plugin logic is
derived from JDownloader, whose plugins are licensed under GPLv3 or later.
