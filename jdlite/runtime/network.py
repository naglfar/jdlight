"""Global network settings used by every Browser (proxy, TLS verification).

The application sets this once from its settings (and again when they
change); plugins never touch it. A typical use is a FlareSolverr-backed
mitmproxy that solves Cloudflare challenges transparently: proxy
``http://127.0.0.1:8080`` plus the mitmproxy CA certificate.
"""

from __future__ import annotations

import fnmatch
import threading
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass(frozen=True)
class NetworkConfig:
    #: e.g. "http://127.0.0.1:8080" or "socks5h://127.0.0.1:1080"; empty = direct
    proxy: str = ""
    #: only use the proxy for these hosts (glob patterns, subdomains included); empty = all hosts
    proxy_hosts: List[str] = field(default_factory=list)
    #: additional CA certificate (PEM) to trust, e.g. the mitmproxy CA; empty = system CAs only
    ca_file: str = ""
    #: False disables TLS certificate verification completely (not recommended)
    verify_tls: bool = True
    #: FlareSolverr endpoint, e.g. "http://localhost:8191/v1"; empty = no direct FlareSolverr support
    flaresolverr_url: str = ""
    flaresolverr_timeout_ms: int = 60_000

    def uses_proxy_for(self, host: Optional[str]) -> bool:
        if not self.proxy:
            return False
        if not self.proxy_hosts:
            return True
        labels = (host or "").lower().split(".")
        # "example.*" also matches "www.example.com": try the host and every parent domain
        candidates = [".".join(labels[i:]) for i in range(len(labels))]
        for pattern in self.proxy_hosts:
            pattern = pattern.strip().lower().lstrip("*.") if pattern.strip().startswith("*.") else pattern.strip().lower()
            if pattern and any(fnmatch.fnmatchcase(c, pattern) for c in candidates):
                return True
        return False

    def proxies_for(self, host: Optional[str]) -> Optional[Dict[str, str]]:
        if self.uses_proxy_for(host):
            return {"http": self.proxy, "https": self.proxy}
        return None


_lock = threading.Lock()
_current = NetworkConfig()
_bundles: Dict[str, str] = {}


def get() -> NetworkConfig:
    return _current


def configure(config: NetworkConfig) -> None:
    global _current
    with _lock:
        _current = config


def combined_ca_bundle(ca_file: str) -> str:
    """certifi's CA bundle plus the extra CA, so that direct TLS keeps working as well."""
    import os
    import tempfile

    import certifi

    with _lock:
        cached = _bundles.get(ca_file)
        if cached and os.path.exists(cached):
            return cached
        with open(certifi.where(), "rb") as fh:
            data = fh.read()
        with open(ca_file, "rb") as fh:
            data += b"\n" + fh.read()
        fd, path = tempfile.mkstemp(prefix="jdlite-ca-", suffix=".pem")
        with os.fdopen(fd, "wb") as out:
            out.write(data)
        _bundles[ca_file] = path
        return path
