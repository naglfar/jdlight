# jdlite

Lightweight download manager with a Qt GUI (PySide6).
Hoster support comes from the JDownloader plugins, which are ported to Python
and run on a re-implemented JD plugin API.

![Downloads](docs/downloads.png)

## Development

The project is managed with [uv](https://docs.astral.sh/uv/).

```bash
uv sync                          # create .venv and install all dependencies (incl. dev group)
uv run jdlite                    # start the GUI
uv run jdlite --cli URL [URL…]   # download without GUI
uv run pytest                    # run the tests
uv add <package>                 # add a runtime dependency
uv add --dev <package>           # add a development dependency
```

### Standalone build (Nuitka)

```bash
packaging/build_nuitka.sh            # -> build/nuitka/launcher.dist/jdlite.bin
```

The result is a self-contained folder (~440 MB, of which ~250 MB is QtWebEngine/Chromium)
that runs without a Python installation.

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
    hoster/        individual plugins (DirectHTTP, MEGA)
    templates/     ported JD base classes (so far XFileSharingProBasic)
    data/          hoster data generated from the JD sources (xfs_hosts.json)
    registry.py    URL -> plugin
  core/        download engine (resume, chunks, speed limit), queue,
               linkgrabber, settings
  gui/         main window, table models, captcha dialogs (QtWebEngine)
tools/
  convert_xfs.py   JD subclasses of XFileSharingProBasic -> JSON
```

### Importing plugins from JDownloader

```bash
uv run python tools/convert_xfs.py ~/coding/jdownloader_mirror/svn_trunk --report
```

The converter reads all 316 `extends XFileSharingProBasic` classes, takes over
domains and constant configuration overrides, and marks classes with custom
logic (e.g. overridden `scanInfo`, `checkErrors`, `getDllink`) as "needs manual
porting". Current state: **156 hosters enabled automatically**, 160 need manual
work (most common blockers: `scanInfo` 74×, `checkErrors` 40×, `isOffline` 35×).

### Web captchas

reCAPTCHA v2, hCaptcha and Turnstile are solved in a QWebEngine dialog. The
widget page is loaded with `setHtml(html, baseUrl=<hoster page>)` so that the
widget sees the hoster's domain and accepts its site key. Image captchas and
password prompts use a simple dialog.

## Prototype status

Working (covered by tests against a local XFS imitation): linkgrabber with
online check, XFS free download (download1 → download2, wait time, password,
captcha), MEGA public file links (decryption while downloading + MAC check),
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
