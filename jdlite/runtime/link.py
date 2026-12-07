"""Port of jd.plugins.DownloadLink, FilePackage and Account (subset)."""

from __future__ import annotations

import enum
import itertools
import threading
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

_ids = itertools.count(1)


class AvailableStatus(enum.Enum):
    UNCHECKED = "unchecked"
    UNCHECKABLE = "uncheckable"
    TRUE = "online"
    FALSE = "offline"


class AccountType(enum.Enum):
    FREE = "free"
    PREMIUM = "premium"
    LIFETIME = "lifetime"
    UNKNOWN = "unknown"


@dataclass
class AccountInfo:
    valid_until_ms: int = -1
    traffic_left: int = -1
    unlimited_traffic: bool = True
    status: str = ""


@dataclass
class Account:
    host: str
    user: str
    password: str
    type: AccountType = AccountType.UNKNOWN
    enabled: bool = True
    info: AccountInfo = field(default_factory=AccountInfo)
    properties: Dict[str, Any] = field(default_factory=dict)

    def getUser(self) -> str:
        return self.user

    def getPass(self) -> str:
        return self.password

    def getHoster(self) -> str:
        return self.host

    def getType(self) -> AccountType:
        return self.type

    def setType(self, t: AccountType) -> None:
        self.type = t

    def getStringProperty(self, key: str, default: Optional[str] = None) -> Optional[str]:
        v = self.properties.get(key, default)
        return None if v is None else str(v)

    def setProperty(self, key: str, value: Any) -> None:
        if value is None:
            self.properties.pop(key, None)
        else:
            self.properties[key] = value


class FilePackage:
    def __init__(self, name: str = "", download_directory: str = "", base_directory: str = ""):
        self.id = next(_ids)
        self.name = name
        #: exact target folder (no package subfolder is added); empty = derived
        self.download_directory = download_directory
        #: folder the package subfolder is created in; empty = download folder from the settings
        self.base_directory = base_directory
        self.comment = ""

    def setName(self, name: str) -> None:
        self.name = name

    def getName(self) -> str:
        return self.name

    def setComment(self, comment: str) -> None:
        self.comment = comment

    @staticmethod
    def getInstance() -> "FilePackage":
        return FilePackage()

    def __repr__(self) -> str:
        return f"FilePackage({self.name!r})"


class DownloadLink:
    """A single downloadable item.

    Java-style accessors are kept so that ported plugins read like the
    original code; the core uses the plain attributes.
    """

    def __init__(self, plugin_host: Optional[str], url: str, content_url: Optional[str] = None):
        self.id = next(_ids)
        self.host = plugin_host or urllib.parse.urlparse(url).hostname or ""
        self.plugin_pattern_matcher = url
        self.content_url = content_url or url
        self.container_url: Optional[str] = None
        self.name: Optional[str] = None
        self.final_name: Optional[str] = None
        #: name chosen by the user (rename); wins over anything a plugin sets
        self.forced_name: Optional[str] = None
        self.download_size: int = -1
        self.verified_size: int = -1
        self.md5: Optional[str] = None
        self.sha256: Optional[str] = None
        self.availability = AvailableStatus.UNCHECKED
        self.password_protected = False
        self.download_password: Optional[str] = None
        self.comment: Optional[str] = None
        self.properties: Dict[str, Any] = {}
        self.file_package: Optional[FilePackage] = None
        self.lock = threading.RLock()

    # ---- identity / urls -------------------------------------------------
    def getHost(self) -> str:
        return self.host

    def getPluginPatternMatcher(self) -> str:
        return self.plugin_pattern_matcher

    def setPluginPatternMatcher(self, url: str) -> None:
        self.plugin_pattern_matcher = url

    def getContentUrl(self) -> str:
        return self.content_url

    def setContentUrl(self, url: str) -> None:
        self.content_url = url

    def getContainerUrl(self) -> Optional[str]:
        return self.container_url

    def getLinkID(self) -> str:
        return self.properties.get("LINKDUPEID") or f"{self.host}://{self.plugin_pattern_matcher}"

    def setLinkID(self, value: str) -> None:
        self.properties["LINKDUPEID"] = value

    # ---- names -----------------------------------------------------------
    def getName(self) -> str:
        if self.forced_name:
            return self.forced_name
        if self.final_name:
            return self.final_name
        if self.name:
            return self.name
        path = urllib.parse.urlparse(self.plugin_pattern_matcher).path.rstrip("/")
        return urllib.parse.unquote(path.rsplit("/", 1)[-1]) or self.host

    def setName(self, name: Optional[str]) -> None:
        self.name = name.strip() if name else name

    def getFinalFileName(self) -> Optional[str]:
        return self.final_name

    def setFinalFileName(self, name: Optional[str]) -> None:
        self.final_name = name.strip() if name else name

    def setForcedFileName(self, name: Optional[str]) -> None:
        self.setFinalFileName(name)

    # ---- sizes / hashes --------------------------------------------------
    def setDownloadSize(self, size: int) -> None:
        if size is not None and size >= 0:
            self.download_size = int(size)

    def getDownloadSize(self) -> int:
        return self.verified_size if self.verified_size >= 0 else self.download_size

    def setVerifiedFileSize(self, size: int) -> None:
        self.verified_size = int(size)
        if size >= 0:
            self.download_size = int(size)

    def getVerifiedFileSize(self) -> int:
        return self.verified_size

    def getKnownDownloadSize(self) -> int:
        return self.getDownloadSize()

    def isSizeSet(self) -> bool:
        return self.getDownloadSize() >= 0

    def setMD5Hash(self, md5: Optional[str]) -> None:
        self.md5 = md5

    def setSha256Hash(self, sha: Optional[str]) -> None:
        self.sha256 = sha

    # ---- availability ----------------------------------------------------
    def setAvailable(self, available: bool) -> None:
        self.availability = AvailableStatus.TRUE if available else AvailableStatus.FALSE

    def setAvailableStatus(self, status: AvailableStatus) -> None:
        self.availability = status

    def isAvailable(self) -> bool:
        return self.availability != AvailableStatus.FALSE

    def isAvailabilityStatusChecked(self) -> bool:
        return self.availability != AvailableStatus.UNCHECKED

    # ---- password --------------------------------------------------------
    def setPasswordProtected(self, value: bool) -> None:
        self.password_protected = value

    def isPasswordProtected(self) -> bool:
        return self.password_protected

    def getDownloadPassword(self) -> Optional[str]:
        return self.download_password

    def setDownloadPassword(self, pw: Optional[str]) -> None:
        self.download_password = pw

    # ---- properties ------------------------------------------------------
    def setProperty(self, key: str, value: Any) -> None:
        if value is None:
            self.properties.pop(key, None)
        else:
            self.properties[key] = value

    def removeProperty(self, key: str) -> None:
        self.properties.pop(key, None)

    def getProperty(self, key: str, default: Any = None) -> Any:
        return self.properties.get(key, default)

    def getStringProperty(self, key: str, default: Optional[str] = None) -> Optional[str]:
        v = self.properties.get(key, default)
        return None if v is None else str(v)

    def getBooleanProperty(self, key: str, default: bool = False) -> bool:
        return bool(self.properties.get(key, default))

    def getIntegerProperty(self, key: str, default: int = -1) -> int:
        return int(self.properties.get(key, default))

    def getLongProperty(self, key: str, default: int = -1) -> int:
        return int(self.properties.get(key, default))

    def hasProperty(self, key: str) -> bool:
        return key in self.properties

    def setComment(self, comment: Optional[str]) -> None:
        self.comment = comment

    def _setFilePackage(self, fp: FilePackage) -> None:
        self.file_package = fp

    def getFilePackage(self) -> Optional[FilePackage]:
        return self.file_package

    # ---- persistence -----------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        return {
            "host": self.host,
            "url": self.plugin_pattern_matcher,
            "content_url": self.content_url,
            "name": self.name,
            "final_name": self.final_name,
            "forced_name": self.forced_name,
            "download_size": self.download_size,
            "verified_size": self.verified_size,
            "md5": self.md5,
            "availability": self.availability.value,
            "download_password": self.download_password,
            "properties": {k: v for k, v in self.properties.items() if _is_json(v)},
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "DownloadLink":
        link = cls(d.get("host"), d["url"], d.get("content_url"))
        link.name = d.get("name")
        link.final_name = d.get("final_name")
        link.forced_name = d.get("forced_name")
        link.download_size = d.get("download_size", -1)
        link.verified_size = d.get("verified_size", -1)
        link.md5 = d.get("md5")
        link.availability = AvailableStatus(d.get("availability", "unchecked"))
        link.download_password = d.get("download_password")
        link.properties.update(d.get("properties") or {})
        return link

    def __repr__(self) -> str:
        return f"DownloadLink({self.host!r}, {self.plugin_pattern_matcher!r}, name={self.getName()!r})"


def _is_json(value: Any) -> bool:
    return isinstance(value, (str, int, float, bool, list, dict)) or value is None
