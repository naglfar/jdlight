"""Captcha challenges handed from plugins to the host application.

JD's CaptchaHelperHostPluginRecaptchaV2 / HCaptcha / CloudflareTurnstile all
reduce to: "show the widget for <sitekey> on <page url> and give me the
token". The GUI solves these with QtWebEngine by loading a tiny page with
the site's origin as base URL, so the widget accepts the domain.
"""

from __future__ import annotations

import enum
import itertools
import threading
from dataclasses import dataclass, field
from typing import List, Optional

_ids = itertools.count(1)


class CaptchaType(enum.Enum):
    IMAGE = "image"
    RECAPTCHA_V2 = "recaptchav2"
    RECAPTCHA_V2_INVISIBLE = "recaptchav2_invisible"
    HCAPTCHA = "hcaptcha"
    TURNSTILE = "turnstile"
    TEXT_INPUT = "text"  # e.g. download password
    #: pick the matching images out of ``choices``; response: comma separated indices ("" = none)
    IMAGE_SELECT = "image_select"


@dataclass
class CaptchaChallenge:
    type: CaptchaType
    host: str
    page_url: Optional[str] = None
    site_key: Optional[str] = None
    image: Optional[bytes] = None
    image_mime: str = "image/jpeg"
    explain: str = ""
    #: IMAGE_SELECT: example image (may be None), images to pick from, images per row
    example: Optional[bytes] = None
    choices: List[bytes] = field(default_factory=list)
    columns: int = 4
    timeout_s: int = 300
    id: int = field(default_factory=lambda: next(_ids))
    _done: threading.Event = field(default_factory=threading.Event, repr=False)
    response: Optional[str] = None
    skipped: bool = False

    def solve(self, response: Optional[str]) -> None:
        self.response = response
        self.skipped = response is None
        self._done.set()

    def skip(self) -> None:
        self.solve(None)

    def wait(self, abort: Optional[threading.Event] = None) -> Optional[str]:
        """Block until solved, skipped, timed out or aborted."""
        waited = 0.0
        while not self._done.wait(0.25):
            waited += 0.25
            if abort is not None and abort.is_set():
                return None
            if waited >= self.timeout_s:
                return None
        return self.response


class CaptchaSolver:
    """Interface implemented by the host application (GUI, CLI, tests)."""

    def submit(self, challenge: CaptchaChallenge) -> None:
        raise NotImplementedError


class NoCaptchaSolver(CaptchaSolver):
    def submit(self, challenge: CaptchaChallenge) -> None:
        challenge.skip()
