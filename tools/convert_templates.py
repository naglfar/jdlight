#!/usr/bin/env python3
"""Convert JDownloader template subclasses (XFileSharingProBasic, YetiShareCore) into jdlite host data.

Usage:
    python tools/convert_templates.py <path to JD svn_trunk> [--template xfs|yetishare|all] [--report]

For every ``class X extends <Template>`` in jd/plugins/hoster the converter
extracts

* the domain groups from ``getPluginDomains()``,
* overridden config methods that return a constant (``return true;``) or
  the usual FREE / PREMIUM / anonymous AccountType branches,
* ``getDeadDomains()`` lists,
* every other overridden method as ``custom_methods``.

A host is ``enabled`` when none of its custom methods changes the anonymous
download flow; otherwise it needs a hand-written (or translated) port and is
listed in the report.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# Methods that only exist for JD's plugin framework; nothing to convert.
IGNORED = {
    "getPluginDomains", "getAnnotationNames", "siteSupportedNames", "getAnnotationUrls", "rewriteHost",
    "getConfigInterface", "getAGBLink", "getPurchasePremiumURL", "getMaxSimultanPremiumDownloadNum",
    "getMaxSimultaneousFreeAccountDownloads", "onChanged", "highlight", "getFeatures", "customizeFeatures",
    "hasCaptcha", "hasAutoCaptcha", "getDescription", "reset", "resetDownloadlink", "resetPluginGlobals",
}

# Overrides that do not influence the anonymous (free) website download.
ACCOUNT_ONLY = {
    "regExTrafficLeft", "getLoginURL", "isLoggedin", "fetchAccountInfoWebsite", "fetchAccountInfoAPI",
    "findFormDownload2Premium", "handlePremium", "findExpireTimestamp", "loginWebsite", "fetchAccountInfo",
    "supportsAPISingleLinkcheck", "supportsAPIMassLinkcheck", "allowAPIDownloadIfApikeyIsAvailable",
    "allowAPIAvailablecheckInPremiumModeIfApikeyIsAvailable", "enableAccountApiOnlyMode", "requiresCookieLogin",
    "getAPIKey", "getAPIBase", "loginAPI", "isAPIKey", "looksLikeValidAPIKey", "getMaxSimultanFreeDownloadNum",
    "massLinkcheckerAPI", "supportsAPIKeyLogin", "setAccountLimitsByType", "getRelativeAccountInfoURL",
    "requestFileInformationAPI", "getDllinkAPI", "allowToGenerateAPIKeyInWebsiteMode", "getLoginURLs",
    "getRelativeLoginURL", "fetchAccountInfoWebsiteStorable", "checkErrorsLoginWebsite",
    "getDllinkViaOfficialVideoDownload", "requiresCaptchaForOfficialVideoDownload",
    "getDllinkViaOfficialVideoDownloadNew", "getPreferredDownloadQualityStr",
}

# Config methods ported as plain values (see XFileSharingProBasic.cfg).
VALUE_METHODS = {
    "isResumeable", "getMaxChunks", "getMaxSimultaneousFreeAnonymousDownloads", "websiteSupportsHTTPS",
    "requiresWWW", "supportsShortURLs", "isImagehoster", "isVideohosterEmbed", "isVideohoster_enforce_video_filename",
    "supports_availablecheck_alt", "supports_availablecheck_filename_abuse", "supports_availablecheck_filesize_html",
    "supports_availablecheck_filesize_bytes_from_sharebox", "supports_availablecheck_filesize_alt_fast",
    "supports_availablecheck_filesize_via_embedded_video", "preDownloadWaittimeSkippable", "getDeadDomains",
    "supportsPreciseExpireDate", "supportsMassLinkcheckOverWebsite", "trustAvailablecheckVideoEmbed",
    "supportsHEADRequestForDirecturlCheck", "isVideohoster", "useHTTPS",
}

_METHOD_HEADER = re.compile(
    r"(?:@Override\s+)?(?:(?:public|protected|private)\s+)?(?:static\s+)?(?:final\s+)?"
    r"(?:[\w<>\[\],.? ]+?)\s+(\w+)\s*\(([^)]*)\)\s*(?:throws\s+[\w.,\s]+)?\{"
)
YETISHARE_VALUE_METHODS = {
    "isResumeable", "getMaxChunks", "getMaxSimultanFreeDownloadNum", "supports_https", "requiresWWW",
    "supports_availablecheck_over_info_page", "supports_availablecheck_filesize_html", "getDeadDomains",
    "enableRandomUserAgent",
}
YETISHARE_ACCOUNT_ONLY = {
    "isLoggedin", "loginWebsite", "fetchAccountInfoWebsite", "regexExpireDate", "isPremiumAccount",
    "fillWebsiteLoginForm", "enforce_old_login_method", "getAccountNameSpaceLogin", "getAccountNameSpaceHome",
    "getAccountNameSpaceUpgrade", "getAccountNameSpaceEditAccount", "getAccountNameSpaceLogout",
    "setAccountLimitsByType", "canUseAPI", "supportsAPIDownloads", "enableAPIOnlyMode", "handlePremium",
    "fetchAccountInfoWebsiteAPI", "parseExpireTimeStamp", "allowToAttemptAPIUsageInWebsiteModeDuringAccountCheck",
    "allowToGenerateAPIKeyInWebsiteModeDuringAccountCheck", "supportsAPISingleAvailablecheck", "getAPIBase",
    "fetchAccountInfo", "verifyCookies", "getMaxSimultanFreeAccountDownloads",
}

TEMPLATES = {
    "xfs": {"class": "XFileSharingProBasic", "values": VALUE_METHODS, "account_only": ACCOUNT_ONLY,
            "output": "xfs_hosts.json"},
    "yetishare": {"class": "YetiShareCore", "values": YETISHARE_VALUE_METHODS,
                  "account_only": ACCOUNT_ONLY | YETISHARE_ACCOUNT_ONLY, "output": "yetishare_hosts.json"},
}
DATA_DIR = Path(__file__).resolve().parent.parent / "jdlite/plugins/data"
_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')
_KEYWORDS = {"if", "for", "while", "switch", "catch", "synchronized", "return", "new", "else"}


def strip_comments(src: str) -> str:
    """Remove // and /* */ comments while keeping string literals intact."""
    out = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c == '"' or c == "'":
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            out.append(src[i:j + 1])
            i = j + 1
        elif src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j == -1 else j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            i = n if j == -1 else j + 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def match_brace(src: str, open_idx: int) -> int:
    depth = 0
    i, n = open_idx, len(src)
    while i < n:
        c = src[i]
        if c == '"' or c == "'":
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            i = j + 1
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n - 1


def class_methods(src: str, body_start: int, body_end: int) -> List[Tuple[str, str, str]]:
    """Top-level methods of the class body: (name, params, body)."""
    methods = []
    i = body_start
    while i < body_end:
        m = _METHOD_HEADER.search(src, i, body_end)
        if not m:
            break
        name = m.group(1)
        open_idx = m.end() - 1
        close_idx = match_brace(src, open_idx)
        if name not in _KEYWORDS:
            methods.append((name, m.group(2).strip(), src[open_idx + 1:close_idx]))
        i = close_idx + 1
    return methods


def parse_literal(expr: str):
    expr = expr.strip()
    if expr in ("true", "Boolean.TRUE"):
        return True
    if expr in ("false", "Boolean.FALSE"):
        return False
    if expr == "null":
        return None
    if re.fullmatch(r"-?\d+[lL]?", expr):
        return int(expr.rstrip("lL"))
    if expr == "Integer.MAX_VALUE":
        return -1
    m = re.fullmatch(r'"((?:[^"\\]|\\.)*)"', expr)
    if m:
        return m.group(1).encode().decode("unicode_escape")
    m = re.fullmatch(r"new\s+String\s*\[\s*\]\s*\{(.*)\}", expr, re.S)
    if m:
        return _STRING.findall(m.group(1))
    m = re.fullmatch(r"(?:Arrays\.asList|List\.of)\s*\((.*)\)", expr, re.S)
    if m:
        return _STRING.findall(m.group(1))
    raise ValueError(expr)


def parse_value_method(name: str, body: str):
    """Return a value for a constant/AccountType-branch method or raise ValueError."""
    stripped = " ".join(body.split())
    m = re.fullmatch(r"return (.+?);", stripped)
    if m:
        return parse_literal(m.group(1))
    if "AccountType" in body or "isPremium(" in body or "isFree(" in body:
        returns = re.findall(r"return ([^;]+);", body)
        branches = re.split(r"\belse\b", body)
        if len(returns) == 3 and len(branches) >= 3:
            values = {}
            for branch in branches:
                r = re.search(r"return ([^;]+);", branch)
                if not r:
                    continue
                v = parse_literal(r.group(1))
                if re.search(r"FREE|isFree\(", branch) and "free" not in values:
                    values["free"] = v
                elif re.search(r"PREMIUM|LIFETIME|isPremium\(", branch) and "premium" not in values:
                    values["premium"] = v
                else:
                    values["anonymous"] = v
            if len(values) == 3:
                return values
    if name == "getDeadDomains":
        domains = _STRING.findall(body)
        if domains and "add(" in body:
            return domains
    raise ValueError(body[:80])


def parse_domains(body: str) -> List[List[str]]:
    groups = []
    for m in re.finditer(r"\.add\(\s*new\s+String\s*\[\s*\]\s*\{([^}]*)\}\s*\)", body):
        domains = _STRING.findall(m.group(1))
        if domains:
            groups.append(domains)
    return groups


def convert_file(path: Path, template: Dict = TEMPLATES["xfs"]) -> Optional[Dict]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    src = strip_comments(raw)
    cm = re.search(r"public\s+class\s+(\w+)\s+extends\s+" + template["class"] + r"\b[^{]*\{", src)
    if not cm:
        return None
    body_open = cm.end() - 1
    body_close = match_brace(src, body_open)
    revision = re.search(r"\$Revision:\s*(\d+)", raw)
    entry = {
        "jd_class": cm.group(1),
        "jd_revision": int(revision.group(1)) if revision else None,
        "domains": [],
        "overrides": {},
        "custom_methods": [],
        "blocking_methods": [],
        "enabled": True,
        "notes": [],
    }
    for name, params, body in class_methods(src, body_open + 1, body_close):
        if name == cm.group(1):
            continue  # constructor
        if name == "getPluginDomains":
            entry["domains"] = parse_domains(body)
            continue
        if name == "getAnnotationUrls":
            if template["class"] + ".buildAnnotationUrls" not in body and "buildAnnotationUrls(getPluginDomains())" not in body:
                entry["custom_methods"].append(name)
                entry["blocking_methods"].append(name)
                entry["notes"].append("custom URL pattern")
            continue
        if name == "buildAnnotationUrls":
            entry["custom_methods"].append(name)
            entry["blocking_methods"].append(name)
            entry["notes"].append("custom URL pattern")
            continue
        if name in IGNORED:
            continue
        if name in template["values"]:
            try:
                entry["overrides"][name] = parse_value_method(name, body)
                continue
            except ValueError:
                pass
        entry["custom_methods"].append(name)
        if name not in template["account_only"]:
            entry["blocking_methods"].append(name)
    if not entry["domains"]:
        entry["enabled"] = False
        entry["notes"].append("no domains found")
    if entry["blocking_methods"]:
        entry["enabled"] = False
    if any(m in template["account_only"] for m in entry["custom_methods"]):
        entry["notes"].append("account/premium code not ported")
    return entry


def convert_template(svn_trunk: Path, key: str, output: Optional[Path], report: bool) -> None:
    template = TEMPLATES[key]
    hoster_dir = svn_trunk / "src/jd/plugins/hoster"
    hosts = []
    for path in sorted(hoster_dir.glob("*.java")):
        text = path.read_text(encoding="utf-8", errors="replace")
        if not re.search(r"extends\s+" + template["class"] + r"\b", text):
            continue
        entry = convert_file(path, template)
        if entry:
            hosts.append(entry)
    enabled = [h for h in hosts if h["enabled"]]
    domain_groups = sum(len(h["domains"]) for h in enabled)
    output = output or DATA_DIR / template["output"]
    output.parent.mkdir(parents=True, exist_ok=True)
    with open(output, "w", encoding="utf-8") as fh:
        json.dump({"template": template["class"], "hosts": hosts}, fh, indent=1, ensure_ascii=False)
    print(f"{template['class']}: {len(hosts)} plugins, {len(enabled)} enabled ({domain_groups} host plugins), "
          f"{len(hosts) - len(enabled)} need manual porting -> {output}")
    blockers: Dict[str, int] = {}
    for h in hosts:
        for m in h["blocking_methods"]:
            blockers[m] = blockers.get(m, 0) + 1
    print("  most common blockers:", ", ".join(f"{k} ({v})" for k, v in sorted(blockers.items(), key=lambda kv: -kv[1])[:12]))
    if report:
        for h in hosts:
            if not h["enabled"]:
                print(f"    {h['jd_class']}: {', '.join(h['blocking_methods']) or ', '.join(h['notes'])}")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("svn_trunk", type=Path)
    ap.add_argument("--template", choices=[*TEMPLATES, "all"], default="all")
    ap.add_argument("-o", "--output", type=Path, help="output file (only with a single --template)")
    ap.add_argument("--report", action="store_true", help="print the blocking methods per host")
    args = ap.parse_args(argv)
    if not (args.svn_trunk / "src/jd/plugins/hoster").is_dir():
        print(f"not a JD svn_trunk: {args.svn_trunk}", file=sys.stderr)
        return 2
    keys = list(TEMPLATES) if args.template == "all" else [args.template]
    if args.output and len(keys) > 1:
        print("--output needs a single --template", file=sys.stderr)
        return 2
    for key in keys:
        convert_template(args.svn_trunk, key, args.output, args.report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
