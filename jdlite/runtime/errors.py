"""Port of jd.plugins.LinkStatus / PluginException and related exceptions."""

from __future__ import annotations

import enum
from typing import Optional


class LinkStatus(enum.IntEnum):
    """Error codes used by plugins (values match jd.plugins.LinkStatus)."""

    ERROR_RETRY = 1 << 2
    ERROR_PLUGIN_DEFECT = 1 << 3
    ERROR_FILE_NOT_FOUND = 1 << 5
    ERROR_DOWNLOAD_INCOMPLETE = 1 << 7
    ERROR_ALREADYEXISTS = 1 << 8
    ERROR_DOWNLOAD_FAILED = 1 << 9
    ERROR_CAPTCHA = 1 << 10
    ERROR_PREMIUM = 1 << 11
    ERROR_IP_BLOCKED = 1 << 12
    ERROR_TEMPORARILY_UNAVAILABLE = 1 << 13
    ERROR_HOSTER_TEMPORARILY_UNAVAILABLE = 1 << 14
    ERROR_FATAL = 1 << 17
    ERROR_DOWNLOAD_FAILED_TIMEOUT = 1 << 18


class PluginException(Exception):
    def __init__(self, status: LinkStatus, message: Optional[str] = None, wait_ms: int = -1):
        super().__init__(message or status.name)
        self.status = status
        self.message = message
        self.wait_ms = wait_ms

    def getLinkStatus(self) -> LinkStatus:
        return self.status

    def __repr__(self) -> str:
        return f"PluginException({self.status.name}, {self.message!r}, wait_ms={self.wait_ms})"


class AccountRequiredException(PluginException):
    def __init__(self, message: Optional[str] = None):
        super().__init__(LinkStatus.ERROR_PREMIUM, message or "Account required")


class AccountInvalidException(PluginException):
    def __init__(self, message: Optional[str] = None):
        super().__init__(LinkStatus.ERROR_PREMIUM, message or "Account invalid")


class AccountUnavailableException(PluginException):
    def __init__(self, message: Optional[str] = None, wait_ms: int = 5 * 60 * 1000):
        super().__init__(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, message or "Account unavailable", wait_ms)


class DecrypterException(Exception):
    pass


class AbortedException(Exception):
    """Raised inside plugins when the user stopped the download."""
