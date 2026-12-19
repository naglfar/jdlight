# jdlite

Lightweight download manager with a Qt GUI (PySide6).
Hoster support comes from the JDownloader plugins, which are ported to Python
and run on a re-implemented JD plugin API.

![Downloads](docs/downloads.png)

One download list with filters (all, active, waiting, finished, failed) and a search
field. Links are added through the *Add links* dialog (Ctrl+L, or Ctrl+V anywhere in the
main window): it collects and checks links, crawls pages, groups them into packages that
can be renamed (F2) or unticked, and adds them to the list. Pages that are still being
crawled appear at once as placeholder rows (their package greyed out with an activity
indicator), with a progress bar and a Stop button. Links that are in the download list already are marked and unticked. If a target file exists, the download is
skipped (same size), saved under a new name or overwrites it (setting).

Several downloads run at the same time (setting, default 3). Free slots are shared fairly
between hosts: a long list from one host does not hold up the downloads of other hosts.
The limit per host is the lower of the hoster's own limit (many free hosters allow only one
download) and the setting *Downloads per host*; direct links count per site
(`s8d10.turboimg.net` and `s7d3.turboimg.net` are one host).

![Add links](docs/add-links.png)

## Development

The project is managed with [uv](https://docs.astral.sh/uv/).

On Linux jdlite uses the **PySide6 of your distribution**, built against the system Qt.
Only that Qt can load the desktop's Qt style and platform integration (e.g. KDE Breeze,
colour scheme, icons, file dialogs); the PySide6 wheels from PyPI bring their own Qt and
always fall back to Qt's Fusion style. On Windows and macOS PySide6 comes from PyPI.

```bash
sudo pacman -S pyside6 qt6-webengine     # Arch/Manjaro; Debian/Ubuntu: python3-pyside6.*
uv venv --system-site-packages           # Linux: the venv must see the system PySide6
```

```bash
uv sync                          # create .venv and install all dependencies (incl. dev group)
uv run jdlite                    # start the GUI
uv run jdlite --cli URL [URL…]   # download without GUI
uv run pytest                    # run the tests
uv add <package>                 # add a runtime dependency
uv add --dev <package>           # add a development dependency
```

### Translations

The user interface is prepared for translations (gettext); so far it is English only.
Texts are marked in the code with `_("…")`, `ngettext("one {n}", "{n} more", n)` and
`N_("…")` for constants; placeholders are named and filled with `.format()` (see
`jdlite/i18n.py`). Log messages and texts of the ported plugins stay English. The language
follows the system unless one is chosen in the settings (applies after a restart).

```bash
uv run python tools/i18n.py extract      # update jdlite/locale/jdlite.pot from the code
uv run python tools/i18n.py init de      # start a catalog: jdlite/locale/de/LC_MESSAGES/jdlite.po
uv run python tools/i18n.py update       # merge new texts into all catalogs
uv run python tools/i18n.py compile      # .po -> .mo (commit both)
```

### Standalone build (Nuitka)

```bash
packaging/build_nuitka.sh            # -> build/nuitka/launcher.dist/jdlite.bin
```

The result is a self-contained folder (~440 MB, of which ~250 MB is QtWebEngine/Chromium)
that runs without a Python installation. On Linux the script builds in its own environment
(`build/venv-nuitka`) with the PySide6 wheel from PyPI: Nuitka does not bundle the system Qt,
so a binary built from the system PySide6 would only run where exactly that Qt is installed.
The portable binary therefore uses Qt's Fusion style; for the native KDE look a distribution
package or a Flatpak with the KDE runtime is the better way to ship jdlite.

Downloads are stored in `<download folder>/<package name>/` (can be switched off in the settings).

Settings: `~/.config/jdlite/settings.json`, download list: `~/.local/share/jdlite/downloads.json`.

## Layout

```
jdlite/
  runtime/     Re-implementation of the JD plugin API (Browser, Form, Regex,
               DownloadLink, PluginForHost, LinkStatus/PluginException,
               captcha challenges). Method names stay Java camelCase
               (br.getPage, containsHTML …) so that ported plugins read almost
               line by line like the original.
  plugins/
    hoster/        individual plugins (DirectHTTP, MEGA, Rapidgator, 1fichier, Nitroflare, Turbobit,
                   HitFile, Google Drive, Katfile, DDownload, Dailyuploads, Freedl, Usersdrive, FileJoker,
                   Mediafire, Gofile, Pixeldrain,
                   rapidshare.io, imx.to, vipr.im, pixhost)
    decrypter/     crawler plugins (Google Drive, Gofile and Mediafire folders, vipergirls.to threads,
                   pixhost galleries, turboimagehost images and albums)
    templates/     ported JD base classes (XFileSharingProBasic, YetiShareCore, TurbobitCore,
                   XFileSharingProBasicSpecialFilejoker)
    data/          hoster data generated from the JD sources (xfs_hosts.json, yetishare_hosts.json)
    registry.py    URL -> plugin
  core/        download engine (resume, chunks, speed limit), queue,
               linkgrabber, settings
  gui/         main window, add links dialog, settings dialog, package tree models,
               captcha dialogs (QtWebEngine)
tools/
  convert_templates.py   JD subclasses of XFileSharingProBasic / YetiShareCore -> JSON
  upstream_changes.py    ported plugins whose Java source changed upstream, with diffs
```

### Importing plugins from JDownloader

```bash
uv run python tools/convert_templates.py ~/coding/jdownloader_mirror/svn_trunk --report
```

The converter reads all JD hoster classes that extend a ported template, takes
over domains and constant configuration overrides, and marks classes with
custom logic (e.g. overridden `scanInfo`, `checkErrors`, `getDllink`) as "needs
manual porting". Hand-ported plugins (`JD_CLASS`) take precedence over generated
entries. Current state:

| Template | JD plugins | enabled automatically | need manual work |
|---|---|---|---|
| XFileSharingProBasic | 316 | 156 | 160 (most common: `scanInfo` 74×, `checkErrors` 40×) |
| YetiShareCore | 85 | 53 | 32 (most common: custom URL pattern 19×, `getContinueLink` 7×) |

### Following upstream changes

Template hosters are regenerated by the converter. All other plugins are ported
by hand when needed, staying close to the Java original. Each port records the
JD class and the SVN revision it is based on (`JD_CLASS`, `JD_REVISION`):

```bash
uv run python tools/upstream_changes.py            # which ports changed upstream
uv run python tools/upstream_changes.py --diff     # with the Java diffs
uv run python tools/upstream_changes.py rapidgator # one port, with diff
```

The mirror is taken from `$JD_MIRROR` or `../jdownloader_mirror` (`--mirror`).
After carrying the changes over, set `JD_REVISION` to the new revision. The tool
also reports generated template data that is older than the Java sources.
The exit code is 1 when anything is outdated.

### Cloudflare / DDoS-Guard (FlareSolverr)

Settings → Cloudflare / DDoS-Guard: enter the FlareSolverr endpoint, e.g.
`http://localhost:8191/v1` (the *Test* button checks it). When a site answers with
a Cloudflare or DDoS-Guard challenge, jdlite asks FlareSolverr to solve it, stores
the clearance cookies and FlareSolverr's User-Agent per host, applies them to all
following requests to that host (all plugins and download connections) and repeats
the request. If the site still blocks (e.g. TLS fingerprinting), GET requests fall
back to the HTML rendered by FlareSolverr. When a proxy is used for the host, it is
passed on to FlareSolverr so that the clearance matches the IP. CLI: `--flaresolverr URL`.

FlareSolverr must be reachable from jdlite, e.g. `docker run -p 8191:8191 ghcr.io/flaresolverr/flaresolverr`.

### Proxy

Settings → Proxy: a proxy URL (`http://`, `socks5h://`), an optional list of host
patterns that use it (`katfile.*, rapidshare.io`; subdomains included, empty = all
hosts), an extra CA certificate for TLS-intercepting proxies (e.g. a mitmproxy) and
TLS verification. The CLI accepts `--proxy` and `--ca-file`.

### Web captchas

reCAPTCHA v2, hCaptcha and Turnstile are solved in a QWebEngine dialog. The
widget page is loaded with `setHtml(html, baseUrl=<hoster page>)` so that the
widget sees the hoster's domain and accepts its site key. Image captchas and
password prompts use a simple dialog.

## Prototype status

Working (covered by tests against a local XFS imitation): linkgrabber with
online check, XFS and YetiShare free download (download1 → download2, wait time, password,
captcha), MEGA public file links (decryption while downloading + MAC check),
Rapidgator free download (timer, wait, Turnstile/reCaptcha),
crawler plugins (e.g. a vipergirls.to thread -> one package per post with all
imx.to / vipr.im / pixhost / turboimagehost images), XFS image hosters (image page, 'continue to image' form), MD5/SHA-256 check against hashes published by the hoster,
DirectHTTP, multi-chunk download, resume after abort, speed limit,
persistence of the download list.

Not ported yet: accounts/premium, XFS API mode, official video download and
HLS streams, crawler plugins (`PluginForDecrypt`), extraction, proxy, reconnect.
The 156 automatically imported hosters have not been tested one by one against
the real websites; some of them may be offline by now.

## License

jdlite is licensed under the **GNU General Public License v3.0 or later**
(`GPL-3.0-or-later`), see [LICENSE](LICENSE). The ported plugin logic is
derived from JDownloader, whose plugins are licensed under GPLv3 or later.
