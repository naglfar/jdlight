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

- [ ] Load template data (e.g. `xfs_hosts.json`) additionally from a user directory
      (e.g. `~/.local/share/jdlite/plugins/`) so it can be updated without a rebuild.
- [ ] Allow loading uncompiled Python plugins from the user directory at runtime.
      Requires a stable plugin API: plugins only import `jdlite.runtime` plus a documented
      stdlib whitelist that is guaranteed to be included in the build.
- [ ] Update mechanism with signed plugin packages.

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

## Other

- [x] License: GPL-3.0-or-later (ported plugin logic is derived from JDownloader, GPLv3 or later).
- [ ] Before porting one of the 79 JD hoster files without a GPL header, check its license.
- [ ] Clarify the license of the JD browser component (`svn_browser`, no license header);
      only API/method names were taken over, no code.
