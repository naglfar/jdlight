"""Persistent settings (JSON in the XDG config directory)."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / "jdlite"


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(base) / "jdlite"


def _default_download_dir() -> str:
    for candidate in ("~/Downloads", "~/Download"):
        path = os.path.expanduser(candidate)
        if os.path.isdir(path):
            return path
    return os.path.expanduser("~")


@dataclass
class Settings:
    download_dir: str = ""
    max_parallel: int = 3
    #: downloads from one host at the same time (0 = no own limit; a plugin's lower limit always applies)
    max_per_host: int = 0
    chunks: int = 2
    speed_limit_kib: int = 0
    autostart: bool = True
    clipboard_monitor: bool = False
    show_menubar: bool = True
    show_toolbar: bool = True
    #: download each package into "<download dir>/<package name>/"
    subfolder_per_package: bool = True
    #: target file exists: "skip" (if it has the same size, else rename), "rename" or "overwrite"
    if_file_exists: str = "skip"
    linkcheck_threads: int = 4
    #: language of the user interface ("" = system language, "en" = the English source texts)
    language: str = ""
    #: "Add links" dialog: check new links online right away
    auto_linkcheck: bool = True
    #: "Add links" dialog: also add links whose online check has not finished (or was not started)
    add_unchecked_links: bool = False
    #: proxy URL, e.g. http://127.0.0.1:8080 (FlareSolverr/mitmproxy) or socks5h://host:port
    proxy: str = ""
    #: comma separated host patterns that use the proxy; empty = all hosts
    proxy_hosts: str = ""
    #: extra CA certificate (PEM) for TLS-intercepting proxies such as mitmproxy
    proxy_ca_file: str = ""
    verify_tls: bool = True
    #: FlareSolverr endpoint for solving Cloudflare/DDoS-Guard challenges, e.g. http://localhost:8191/v1
    flaresolverr_url: str = ""
    flaresolverr_timeout_s: int = 60

    def __post_init__(self) -> None:
        if not self.download_dir:
            self.download_dir = _default_download_dir()

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        path = path or config_dir() / "settings.json"
        if not path.exists():
            return cls()
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in raw.items() if k in known})

    def network_config(self):
        from ..runtime.network import NetworkConfig

        hosts = [h.strip() for h in self.proxy_hosts.replace(";", ",").split(",") if h.strip()]
        return NetworkConfig(proxy=self.proxy.strip(), proxy_hosts=hosts,
                             ca_file=os.path.expanduser(self.proxy_ca_file.strip()), verify_tls=self.verify_tls,
                             flaresolverr_url=self.flaresolverr_url.strip(),
                             flaresolverr_timeout_ms=max(10, int(self.flaresolverr_timeout_s)) * 1000)

    def apply_network(self) -> None:
        """Make the proxy/TLS settings effective for all browsers."""
        from ..runtime import network

        network.configure(self.network_config())

    def save(self, path: Path | None = None) -> None:
        path = path or config_dir() / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(asdict(self), fh, indent=2)
