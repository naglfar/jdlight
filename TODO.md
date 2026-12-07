# TODO

## Deployment (Nuitka)

Test build works (`packaging/build_nuitka.sh`, Nuitka 4.4.1, Python 3.14):
CLI download, plugin registry (156 XFS hosters + DirectHTTP) and GUI start were
verified in the compiled binary.

- [ ] Verify the QtWebEngine captcha dialog inside the compiled binary (not exercised yet;
      libraries and `QtWebEngineProcess` are present and resolve).
- [ ] Reduce size (currently 441 MB):
  - [ ] drop unneeded WebEngine locales / Qt translations (~50–60 MB)
  - [ ] evaluate solving web captchas in the system browser instead of QtWebEngine
        (JD's approach) – removes Chromium, estimated ~100–150 MB total
- [ ] Executable is named `jdlite.bin` because `jdlite` collides with the package data
      folder `jdlite/` in the dist; expose it as `jdlite` via AppImage/Flatpak/start script.
- [ ] Packaging: prefer `--standalone` + AppImage/Flatpak/installer over `--onefile`
      (onefile would unpack ~440 MB on every start).
- [ ] Build per target OS (Windows/macOS builds not tried yet).

## Plugin updates without rebuilding

A compiled binary freezes the plugin state; JDownloader's strength is daily plugin updates.
The Nuitka binary embeds a full CPython, so plain `.py` plugins can be imported at runtime.

Plan:

| Part | Location | Updatable without a new build |
|---|---|---|
| Plugin API (`jdlite.runtime`), download engine, GUI | compiled into the binary | no |
| Templates (XFS, YetiShare, …) and hoster plugins | `.py` in `~/.local/share/jdlite/plugins/` | yes |
| Hoster data (`*_hosts.json`) | JSON in the same directory | yes |

Built-in plugins stay in the binary as a baseline; a newer version of the same plugin in the
user directory takes precedence.

- [ ] **Versioned plugin API:** every plugin package declares the API version it needs
      (e.g. `API >= 3`); incompatible plugins are skipped with a message. The API in the binary
      may only be extended, never changed incompatibly.
- [ ] **Absolute imports:** switch plugins from `from ...runtime import …` to
      `from jdlite.runtime import …` so they also work outside the package.
- [ ] **Allowed modules:** a documented whitelist (stdlib modules + `regex`, `requests`,
      `cryptography`) that the build includes explicitly (Nuitka only bundles imported modules);
      plugins importing anything else are disabled with a clear message.
- [ ] **Python version:** distribute plugins as source (no `.pyc`); no syntax newer than the
      Python version of the build.
- [ ] **Registry load order:** templates, then hoster plugins, then JSON data; user directory
      before binary, higher version wins.
- [ ] **Signed updates:** `index.json` (versions + SHA-256 per file) signed with Ed25519
      (`cryptography`), public key embedded in the binary, HTTPS only; files are accepted only if
      signature and hashes match.
- [ ] **Atomic switch:** download into a temp directory, verify, then replace the plugin directory
      as a whole; on errors the previous state stays active.
- [ ] **Own plugins:** optional separate directory without signature check, only when enabled
      explicitly in the settings (plugins run with full user rights, there is no sandbox).
- [ ] **Update source:** static directory (e.g. GitHub releases or a branch) with `index.json`,
      `index.json.sig` and the plugin files; check at start and every few hours. The converter
      pipeline produces new plugin states from the JD mirror.
- [ ] **Verify in the Nuitka build:** load an external plugin from the user directory in the
      compiled binary.

## Plugin behaviour

- [ ] XFS link check did not detect a made-up file ID on akmfiles.com as offline; the
      download only failed later with `ERROR_PLUGIN_DEFECT` ("Failed to find download2 Form").
      Investigate with real online/offline links.
- [ ] Test the 156 automatically imported XFS hosters against the real websites;
      some may be offline by now.
- [ ] Port the 160 XFS and 32 YetiShare hosters that need manual work
      (see `tools/convert_templates.py --report`).
- [ ] Katfile: live link check works and the free flow produced a real download URL; a full download is
      still untested (free links are single-use and the IP is blocked ~2 h after a link was generated).
- [x] Rapidgator: free download verified end-to-end in the GUI (Turnstile solved in the QtWebEngine dialog,
      157 MiB zip complete and intact).
- [ ] Rapidgator: accounts / API v2 not ported.
- [ ] Test rapidshare.io with a real link (so far only offline detection was checked live).
- [ ] YetiShare: language-key based error detection (`getErrorKeyFromErrorMessage`) not ported.
- [ ] Not ported yet: accounts/premium, XFS API mode, official video download, HLS,
      crawler plugins (`PluginForDecrypt`), other templates (KernelVideoSharing, antiDDoS, …).

## MEGA

- [ ] Folder links (`#F!…`, `/folder/…`) need the MEGA crawler plugin (`jd.plugins.decrypter.MegaConz`).
- [ ] Accounts (login, quota info), preview fallback for blocked files, asking for a missing key.

## FlareSolverr

- [ ] Optionally use FlareSolverr sessions (`sessions.create`) to keep one browser per host.
- [ ] Show "solving Cloudflare challenge" in the status column while FlareSolverr works.

## Crawlers

- [x] Crawler support in the link grabber (results are processed recursively, crawler packages
      are kept); vipergirls.to threads and imx.to images verified live (184 images, MD5 ok).
- [ ] Port `ImxToGallery` (`imx.to/g/<id>`) and `VipergirlsTo` (`/secure/<hex>` links).
- [ ] Option "subfolder per package" for the download directory.

## Other

- [x] License: GPL-3.0-or-later (ported plugin logic is derived from JDownloader, GPLv3 or later).
- [ ] Before porting one of the 79 JD hoster files without a GPL header, check its license.
- [ ] Clarify the license of the JD browser component (`svn_browser`, no license header);
      only API/method names were taken over, no code.
