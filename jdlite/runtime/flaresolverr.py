"""Direct FlareSolverr support: solve Cloudflare / DDoS-Guard challenges transparently.

How it works (same idea as a FlareSolverr-backed proxy, but inside the Browser):

1. A response looks like a challenge (403/429/503 from Cloudflare/DDoS-Guard
   with a challenge page).
2. FlareSolverr (``request.get``) opens the page in a real browser and returns
   the clearance cookies (``cf_clearance`` …) plus its User-Agent.
3. The clearance is stored per host and applied to every following request
   to that host (cookies + User-Agent), the original request is sent again.
4. If the site still answers with a challenge (e.g. TLS fingerprinting), the
   HTML rendered by FlareSolverr is used for GET requests of that URL.

The clearance is only valid for the IP it was solved from, so when jdlite uses
a proxy for the host, the same proxy is handed to FlareSolverr.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, Optional

import requests

log = logging.getLogger(__name__)

CHALLENGE_STATUS = {403, 429, 503}
BODY_MARKERS = ("Just a moment...", "challenge-platform", "cf-chl-", "cf_chl_opt", "DDoS-Guard")


@dataclass
class Clearance:
    host: str
    cookies: Dict[str, str]
    user_agent: str
    created: float = field(default_factory=time.time)
    #: rendered page of the URL that was solved (fallback for blocked direct requests)
    url: str = ""
    status: int = 200
    html: str = ""


class FlareSolverrError(Exception):
    pass


def maybe_challenge(status: int, headers) -> bool:
    """Cheap check on status + headers, before the body is read."""
    if status not in CHALLENGE_STATUS:
        return False
    if "cf-mitigated" in headers:
        return True
    server = headers.get("Server", "").lower()
    ctype = headers.get("Content-Type", "").lower()
    return ("cloudflare" in server or "ddos-guard" in server) and "text/html" in ctype


def is_challenge(status: int, headers, body: str) -> bool:
    if not maybe_challenge(status, headers):
        return False
    if headers.get("cf-mitigated", "").lower() == "challenge":
        return True
    return any(marker in body for marker in BODY_MARKERS)


class FlareSolverrClient:
    def __init__(self, url: str, max_timeout_ms: int = 60_000):
        self.url = url.rstrip("/")
        if not self.url.endswith("/v1"):
            self.url += "/v1"
        self.max_timeout_ms = max_timeout_ms

    def ping(self) -> str:
        """Return FlareSolverr's version string or raise FlareSolverrError."""
        base = self.url[: -len("/v1")] or self.url
        try:
            resp = requests.get(base + "/", timeout=10, proxies={"http": "", "https": ""})
            data = resp.json()
        except (requests.RequestException, ValueError) as e:
            raise FlareSolverrError(f"FlareSolverr not reachable at {base}: {e}") from e
        if "FlareSolverr" not in str(data.get("msg", "")):
            raise FlareSolverrError(f"Unexpected answer from {base}: {data}")
        return str(data.get("version", "?"))

    def solve(self, url: str, host: str, proxy: Optional[str] = None) -> Clearance:
        payload: Dict[str, object] = {"cmd": "request.get", "url": url, "maxTimeout": self.max_timeout_ms}
        if proxy:
            payload["proxy"] = {"url": proxy}
        try:
            resp = requests.post(self.url, data=json.dumps(payload), headers={"Content-Type": "application/json"},
                                 timeout=self.max_timeout_ms / 1000 + 30, proxies={"http": "", "https": ""})
            data = resp.json()
        except (requests.RequestException, ValueError) as e:
            raise FlareSolverrError(f"FlareSolverr request failed: {e}") from e
        if data.get("status") != "ok":
            raise FlareSolverrError(data.get("message") or "FlareSolverr error")
        sol = data["solution"]
        return Clearance(
            host=host,
            cookies={c["name"]: c["value"] for c in sol.get("cookies", [])},
            user_agent=sol.get("userAgent", ""),
            url=sol.get("url", url),
            status=int(sol.get("status") or 200),
            html=sol.get("response") or "",
        )


class ClearanceStore:
    """Per-host clearances shared by all Browser instances."""

    def __init__(self) -> None:
        self._data: Dict[str, Clearance] = {}
        self._locks: Dict[str, threading.Lock] = {}
        self._lock = threading.Lock()

    def lookup(self, host: Optional[str]) -> Optional[Clearance]:
        if not host:
            return None
        host = host.lower()
        best: Optional[Clearance] = None
        with self._lock:
            for dom, cred in self._data.items():
                if host == dom or host.endswith("." + dom):
                    if best is None or len(dom) > len(best.host):
                        best = cred
        return best

    def put(self, clearance: Clearance) -> None:
        with self._lock:
            self._data[clearance.host.lower()] = clearance

    def lock_for(self, host: str) -> threading.Lock:
        with self._lock:
            return self._locks.setdefault(host.lower(), threading.Lock())

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


STORE = ClearanceStore()
