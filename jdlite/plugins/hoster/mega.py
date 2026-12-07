"""Port of jd.plugins.hoster.MegaConz (public file links, anonymous download).

Source: JDownloader SVN, MegaConz.java (revision 49360).

Differences to the JD plugin:

* JD downloads the encrypted file and decrypts it afterwards in a second pass.
  Here the AES-CTR stream is decrypted while writing (CTR allows starting at any
  offset), so multiple connections and resume work without a second pass and
  without needing twice the disk space.
* After the download the MEGA meta-MAC (chunked CBC-MAC over the plaintext) is
  verified, like the official clients do. JD only runs its generic hash check.

Not ported yet: accounts, folder links (``#F!`` / ``/folder/``, crawler plugin),
files inside folders, preview fallback for blocked files, asking for a missing key.
"""

from __future__ import annotations

import base64
import json
import os
import random
import re
import struct
from typing import Any, Dict, Optional, Tuple

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from ...runtime.errors import LinkStatus, PluginException
from ...runtime.link import AvailableStatus, DownloadLink
from ...runtime.plugin import PluginForHost, StreamTransform
from ...runtime.regex import Regex, compile_java

DOMAINS = ("mega.co.nz", "mega.nz")
PATTERN_ENCRYPTION_KEY = r"[a-zA-Z0-9_\-\+]{43}=*"
PATTERN_FILE_FOLDER_ID = r"[a-zA-Z0-9]{8}"
PATTERN_FILE_OLD = r"#!([A-Za-z0-9]+)(!([a-zA-Z0-9_-]+))?"
PATTERN_FILE_NEW = r"(embed|file)/([a-zA-Z0-9]+)(#([a-zA-Z0-9_-]+))?"
URL_PATTERN_BASE = (r"(https?://(?:www\.)?(?:" + "|".join(re.escape(d) for d in DOMAINS)
                    + r")/|chrome://mega/content/secure\.html|mega:/*)")

#: API error codes, see https://github.com/meganz/sdk/blob/master/include/mega/types.h
API_ERRORS_OFFLINE = {
    -2: "Invalid URL format",
    -6: "Too many requests for this resource",
    -7: "Resource access out of range",
    -8: "Resource expired",
    -9: "Resource does not exist",
    -11: "Access denied",
    -16: "Resource administratively blocked",
}


# ----------------------------------------------------------------------------
# crypto helpers (MegaConz.b64decode, aByte_to_aInt, decrypt ...)
# ----------------------------------------------------------------------------
def b64decode(data: str) -> bytes:
    data = data.replace(",", "").replace("-", "+").replace("_", "/")
    return base64.b64decode(data + "=" * (-len(data) % 4))


def split_file_key(key_string: str) -> Tuple[bytes, bytes, Tuple[int, int]]:
    """Return (aes_key, nonce, meta_mac) from the 256-bit file key in the URL."""
    k = struct.unpack(">8I", b64decode(key_string)[:32])
    aes_key = struct.pack(">4I", k[0] ^ k[4], k[1] ^ k[5], k[2] ^ k[6], k[3] ^ k[7])
    nonce = struct.pack(">2I", k[4], k[5])
    return aes_key, nonce, (k[6], k[7])


def decrypt_attributes(at: str, aes_key: bytes) -> Optional[Dict[str, Any]]:
    """Decrypt the node attributes (``MEGA{"n":"name"}``), AES-CBC with zero IV."""
    data = b64decode(at)
    data += b"\0" * (-len(data) % 16)
    plain = Cipher(algorithms.AES(aes_key), modes.CBC(b"\0" * 16)).decryptor().update(data)
    text = plain.rstrip(b"\0").decode("utf-8", errors="replace")
    m = re.match(r"MEGA(\{.+\})", text, re.S)
    return json.loads(m.group(1)) if m else None


class CtrDecryptor(StreamTransform):
    """AES-128-CTR keystream positioned at an arbitrary byte offset."""

    def __init__(self, aes_key: bytes, nonce: bytes, offset: int):
        counter = nonce + struct.pack(">Q", offset // 16)
        self._ctx = Cipher(algorithms.AES(aes_key), modes.CTR(counter)).decryptor()
        skip = offset % 16
        if skip:
            self._ctx.update(b"\0" * skip)

    def update(self, data: bytes) -> bytes:
        return self._ctx.update(data)


def mega_chunk_sizes(size: int):
    """MEGA MAC chunk boundaries: 128 KiB, 256 KiB, ... 1 MiB, then 1 MiB each."""
    pos, n = 0, 1
    while pos < size:
        length = min(n * 128 * 1024, 1024 * 1024, size - pos)
        yield length
        pos += length
        n = min(n + 1, 8)


def compute_meta_mac(path: str, aes_key: bytes, nonce: bytes) -> Tuple[int, int]:
    """Condensed file MAC as stored in the file key (k[6], k[7])."""
    size = os.path.getsize(path)
    file_mac = Cipher(algorithms.AES(aes_key), modes.CBC(b"\0" * 16)).encryptor()
    last = b"\0" * 16
    with open(path, "rb") as fh:
        for length in mega_chunk_sizes(size):
            block = fh.read(length)
            block += b"\0" * (-len(block) % 16)
            chunk_mac = Cipher(algorithms.AES(aes_key), modes.CBC(nonce + nonce)).encryptor().update(block)[-16:]
            last = file_mac.update(chunk_mac)
    m = struct.unpack(">4I", last)
    return m[0] ^ m[1], m[2] ^ m[3]


# ----------------------------------------------------------------------------
# plugin
# ----------------------------------------------------------------------------
class MegaConz(PluginForHost):
    HOST = "mega.nz"
    JD_CLASS = "MegaConz"
    JD_REVISION = 49360
    NAMES = ("mega.nz", "mega.co.nz", "mega.io")
    PATTERNS = (URL_PATTERN_BASE + "(" + PATTERN_FILE_OLD + "|" + PATTERN_FILE_NEW + ")",)
    API_BASE = "https://g.api.mega.co.nz"
    #: "1" = https download URLs (content is encrypted and MAC-checked anyway)
    USE_SSL = "1"

    # ---- url parsing -----------------------------------------------------
    @staticmethod
    def _decoded(url: str) -> str:
        return url.replace("%21", "!")

    @classmethod
    def getPublicFileID(cls, url: str) -> Optional[str]:
        url = cls._decoded(url)
        return Regex(url, PATTERN_FILE_NEW).getMatch(1) or Regex(url, PATTERN_FILE_OLD).getMatch(0)

    @classmethod
    def getPublicFileKey(cls, link: DownloadLink) -> Optional[str]:
        url = cls._decoded(link.getPluginPatternMatcher())
        key = Regex(url, PATTERN_FILE_NEW).getMatch(3) or Regex(url, PATTERN_FILE_OLD).getMatch(2)
        if cls.isValidDecryptionKey(link.getDownloadPassword()):
            key = link.getDownloadPassword()
        return key

    @staticmethod
    def isValidDecryptionKey(key: Optional[str]) -> bool:
        return bool(key) and Regex(key, PATTERN_ENCRYPTION_KEY).patternFind()

    def getLinkID(self, link: DownloadLink) -> str:
        return f"mega://{self.getPublicFileID(link.getPluginPatternMatcher())}"

    def getMaxSimultanFreeDownloadNum(self) -> int:
        return -1

    # ---- API -------------------------------------------------------------
    def apiRequest(self, **params: Any) -> Dict[str, Any]:
        """POST one command to /cs; returns the response object or raises on error codes."""
        url = f"{self.API_BASE}/cs?id={random.randint(0, 2**31 - 1)}"
        body = json.dumps([params])
        text = self.br.postPageRaw(url, body, "text/plain;charset=UTF-8").strip()
        con = self.br.getHttpConnection()
        if con is not None and con.getResponseCode() == 500:
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Server is Busy", 10 * 60 * 1000)
        try:
            data = json.loads(text)
        except ValueError:
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, f"Response: {text[:200]}") from None
        if isinstance(data, list) and len(data) == 1:
            data = data[0]
        if isinstance(data, dict):
            if isinstance(data.get("e"), int) and len(data) == 1:
                data = data["e"]
            else:
                return data
        if isinstance(data, int):
            self._raise_api_error(data, params.get("g") == 1)
        raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, f"Response: {text[:200]}")

    @staticmethod
    def _raise_api_error(code: int, download: bool) -> None:
        if code == -3:
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE, "A temporary issue. Retry again later", 5 * 60 * 1000)
        if code == -4:
            raise PluginException(LinkStatus.ERROR_HOSTER_TEMPORARILY_UNAVAILABLE, "You have exceeded your command weight per time quota. Retry again later", 5 * 60 * 1000)
        if code == -17:
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, "Request over quota", 60 * 60 * 1000)
        if code == -18:
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Resource temporarily not available, please try again later", 5 * 60 * 1000)
        if download and code in (-6, -11):
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, API_ERRORS_OFFLINE[code], 5 * 60 * 1000)
        if code in API_ERRORS_OFFLINE:
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND, API_ERRORS_OFFLINE[code])
        raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, f"Unhandled error code: {code}")

    # ---- link check ------------------------------------------------------
    def requestFileInformation(self, link: DownloadLink) -> AvailableStatus:
        file_id = self.getPublicFileID(link.getPluginPatternMatcher())
        if not file_id or not compile_java(PATTERN_FILE_FOLDER_ID).search(file_id):
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND, "Invalid fileID")
        if not link.name:
            link.setName(file_id)
        key = self.getPublicFileKey(link)
        if not self.isValidDecryptionKey(key):
            link.setName("INVALID_OR_MISSING_DECRYPTION_KEY_" + file_id)
            raise PluginException(LinkStatus.ERROR_FATAL, "Invalid or missing decryption key")
        response = self.apiRequest(a="g", p=file_id)
        size = response.get("s")
        at = response.get("at")
        if size is None or at is None:
            raise PluginException(LinkStatus.ERROR_FILE_NOT_FOUND)
        link.setVerifiedFileSize(int(size))
        aes_key, _, _ = split_file_key(key)
        attributes = decrypt_attributes(at, aes_key)
        if attributes is None or not attributes.get("n"):
            link.setName("INVALID_OR_MISSING_DECRYPTION_KEY_" + file_id)
            raise PluginException(LinkStatus.ERROR_FATAL, "Invalid or missing decryption key")
        link.setFinalFileName(str(attributes["n"]).replace("\\", ""))
        return AvailableStatus.TRUE

    # ---- download --------------------------------------------------------
    def handleFree(self, link: DownloadLink) -> None:
        self.requestFileInformation(link)
        file_id = self.getPublicFileID(link.getPluginPatternMatcher())
        key = self.getPublicFileKey(link)
        aes_key, nonce, meta_mac = split_file_key(key)
        response = self.apiRequest(a="g", g=1, v=1, ssl=self.USE_SSL, p=file_id)
        url = response.get("g")
        if isinstance(url, list):
            if len(url) != 1:
                raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "Unsupported raid download")
            url = url[0]
        if not isinstance(url, str) or not url:
            code = response.get("e")
            if isinstance(code, int):
                self._raise_api_error(code, True)
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, "No download URL")
        # "MEGA does not like much connections!" (JD uses -10 = at most 10)
        dl = self.openDownload(link, url, resumable=True, max_chunks=-10)
        con = dl.getConnection()
        if con.getResponseCode() == 503:
            self.br.followConnection()
            raise PluginException(LinkStatus.ERROR_TEMPORARILY_UNAVAILABLE, "Too many connections", 5 * 60 * 1000)
        if con.getResponseCode() == 509 or "bandwidth limit exceeded" in con.getResponseMessage().lower():
            self.br.followConnection()
            left = con.getHeaderField("X-MEGA-Time-Left") or ""
            wait = max(30 * 60 * 1000, int(left) * 1000 if left.isdigit() else 0)
            raise PluginException(LinkStatus.ERROR_IP_BLOCKED, "509 Bandwidth Limit Exceeded", wait)
        if "html" in con.getContentType().lower() or not con.isOK():
            self.br.followConnection()
            raise PluginException(LinkStatus.ERROR_PLUGIN_DEFECT, f"Unexpected response {con.getResponseCode()}")
        dl.transform_factory = lambda offset: CtrDecryptor(aes_key, nonce, offset)
        dl.startDownload()
        if dl.final_path:
            self.logger.info("Verifying MEGA MAC of %s", dl.final_path)
            if compute_meta_mac(dl.final_path, aes_key, nonce) != meta_mac:
                raise PluginException(LinkStatus.ERROR_DOWNLOAD_FAILED, "MEGA MAC check failed (corrupt download)")


__all__ = ["MegaConz", "CtrDecryptor", "compute_meta_mac", "decrypt_attributes", "split_file_key"]
