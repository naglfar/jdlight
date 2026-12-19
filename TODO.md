# TODO

## Missing JDownloader core features (prioritised)

Suggested order: Click'n'Load + link protectors, then extraction, then accounts with a
debrid service.

### 1. Click'n'Load and link protectors

- [ ] Click'n'Load (CNL2) server on `127.0.0.1:9666` (`/jdcheck.js`, `/flash/addcrypted2`,
      AES-encrypted link lists) feeding the Add links dialog; setting to switch it off.
- [ ] Crawlers for common link protectors (filecrypt.cc first, then keeplinks etc.),
      including their captchas.
- [ ] Container files: DLC (and RSDF/CCF if still relevant) via File → Open and drag and drop.

### 2. Automatic extraction

- [ ] Extract finished packages: multi-part RAR, ZIP, 7z (via `7z`/`unrar` or a library),
      progress in the status column.
- [ ] Password list (global + per package), try passwords automatically.
- [ ] Options: extract into the package folder or a subfolder, delete archives afterwards.

### 3. Accounts and premium

- [ ] Account manager in the settings (user/password per hoster, status, traffic left,
      expiry), stored outside settings.json (ideally the system keyring).
- [ ] Premium flows in the ported plugins: XFS login, Rapidgator API v2, MEGA login,
      Katfile/rapidshare.io premium.
- [ ] Debrid/multihoster services (Real-Debrid, AllDebrid, Premiumize, …): one plugin each
      unlocks hundreds of hosters.

### 4. More hosters

- [x] Ported (anonymous download, tested against local servers): 1fichier, DDownload,
      Mediafire (+ folders), Gofile (+ folders), Pixeldrain, Nitroflare, Turbobit + HitFile
      (TurbobitCore), Google Drive (+ public folders, documents as zip export), vipr.im,
      Dailyuploads, Freedl (frdl.*), Usersdrive.
- [x] Live-checked 2026-12-09: Dailyuploads full download (no captcha); Freedl and DDownload stop at
      hCaptcha, Usersdrive at Turnstile (types and site keys detected, solving needs the GUI).
- [x] FileJoker on the ported XFileSharingProBasicSpecialFilejoker template (website mode; JD has no
      filejoker plugin any more). Link check works.
- [x] FileJoker free download with its own image captcha ("xcaptcha"): new IMAGE_SELECT captcha type
      with a pick-the-matching-images dialog; full flow tested against a local server.
- [x] FileJoker: real free download with a human-solved xcaptcha and the 120 s wait confirmed (2026-12-09).
- [ ] FileJoker shows truncated file names ("…") on the file page; the real name only comes with the download.
- [x] XFS template: image hoster handling (image URL detection, 'next' form loop, thumbnail filter)
      and JD's global request interval limit (`Browser.setRequestIntervalLimitGlobal`).
- [ ] Live-test these with real links (so far only the offline detection was checked live).
- [ ] Google Drive: account (cookie) login, API key mode, video stream downloads, export format
      selection for documents.
- [ ] Crawled sub folders (Gofile, Mediafire, Google Drive) become separate packages; JD keeps the nested
      folder path instead.
- [ ] Remaining template hosters (see `tools/convert_templates.py --report`).
- [x] Strategy: template families stay automatic; single hosters are ported on demand with
      `JD_CLASS` / `JD_REVISION`, kept current with `tools/upstream_changes.py`.
- [ ] Optional experiment: Java -> Python translator on ~50 simple single plugins to measure
      the real success rate (31 % of single plugins only use the 40 most common JD classes,
      55 % the 80 most common).

### 5. Video sites

- [ ] Use yt-dlp as a library: a generic hoster/crawler for every site yt-dlp supports
      (HLS/DASH, quality selection) instead of porting JD's video plugins.

### 6. Convenience

- [ ] Tray icon, minimise to tray, notification when a package is finished.
- [ ] Reorder packages/links, priorities, start/stop schedule.
- [x] Parallel downloads fair across hosts; limit per host = hoster limit and/or the setting
      *Downloads per host* (direct links count per site).
- [ ] Per-host overrides (own limit, chunks, speed limit for single hosts).
- [ ] Downloads waiting for a captcha or a hoster wait time still use a slot (as in JD); maybe let
      other hosts start meanwhile.
- [ ] Optional captcha solving services (2Captcha, Anti-Captcha).
- [ ] Plugin updates without a new build (see "Plugin updates without rebuilding").

Deliberately left out: router reconnect, proxy rotation, MyJDownloader remote control,
extensions.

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
      are kept); vipergirls.to threads and imx.to images verified live (184 images, MD5 ok),
      vipr.im images verified live (thread with 144 images, full-size downloads), pixhost.cc
      images and galleries verified live (thread with 160 images + gallery, no duplicates),
      turboimagehost.com images verified live via FlareSolverr (thread with 78 images; the
      image pages are behind Cloudflare). Albums are ported but not verified live yet.
- [ ] Port `ImxToGallery` (`imx.to/g/<id>`) and `VipergirlsTo` (`/secure/<hex>` links).
- [x] Visible collecting: pages a crawler works on show up at once as "Collecting" rows in
      their package (unticked and greyed out until it is complete, not added before, with an
      animated activity indicator in the status column), a progress bar ("Collecting links:
      23 / 78 pages") with a Stop button; up to 8 crawlers in parallel, at most 4 per crawler plugin (`MAX_CONCURRENT_CRAWLS`).
- [ ] Show the real host instead of "DirectHTTP" for direct links found by crawlers.
- [x] Subfolder per package (setting, default on).
- [x] Existing files and duplicates: links already in the download list are marked and unticked
      in the Add links dialog (by link ID, so thumbnail and image page URLs match); setting
      "If the file exists": skip (same size), rename or overwrite; running downloads never share
      a `.part` file and resume data of another link is not taken over.
- [ ] "Ask" as a further choice for existing files (needs a dialog from the download thread).
- [x] i18n prepared: gettext (`jdlite/i18n.py`), texts of GUI and core marked, plurals,
      `tools/i18n.py` (Babel) for the catalogs, language setting, Qt's own texts follow.
- [ ] First translation (German), then check the layouts with longer texts.

## Other

- [x] License: GPL-3.0-or-later (ported plugin logic is derived from JDownloader, GPLv3 or later).
- [ ] Before porting one of the 79 JD hoster files without a GPL header, check its license.
- [ ] Clarify the license of the JD browser component (`svn_browser`, no license header);
      only API/method names were taken over, no code.
