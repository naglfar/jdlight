"""Port of jd.nutils.encoding.Encoding and SizeFormatter helpers."""

from __future__ import annotations

import html
import re
import urllib.parse
from typing import Optional

_ENTITY = re.compile(r"&(#\d+|#x[0-9a-fA-F]+|[a-zA-Z]+);")
_UNICODE_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})")


class Encoding:
    @staticmethod
    def urlEncode(s: Optional[str]) -> Optional[str]:
        return None if s is None else urllib.parse.quote_plus(s, safe="")

    @staticmethod
    def urlDecode(s: Optional[str], plus_to_space: bool = True) -> Optional[str]:
        if s is None:
            return None
        return urllib.parse.unquote_plus(s) if plus_to_space else urllib.parse.unquote(s)

    @staticmethod
    def htmlDecode(s: Optional[str]) -> Optional[str]:
        """JD's htmlDecode: html entities and %-escapes."""
        if s is None:
            return None
        s = html.unescape(s)
        if "%" in s:
            try:
                s = urllib.parse.unquote(s)
            except Exception:  # pragma: no cover - defensive
                pass
        return s

    @staticmethod
    def unicodeDecode(s: Optional[str]) -> Optional[str]:
        """JD's unicodeDecode: ``\\uXXXX`` escapes (and ``\\xXX``, as found in JavaScript strings)."""
        if s is None:
            return None
        return _UNICODE_ESCAPE.sub(lambda m: chr(int(m.group(1) or m.group(2), 16)), s)

    @staticmethod
    def htmlOnlyDecode(s: Optional[str]) -> Optional[str]:
        return None if s is None else html.unescape(s)

    @staticmethod
    def isHtmlEntityCoded(s: Optional[str]) -> bool:
        return bool(s) and _ENTITY.search(s) is not None


_UNITS = {
    "B": 1,
    "BYTE": 1,
    "BYTES": 1,
    "KB": 1024,
    "KIB": 1024,
    "MB": 1024**2,
    "MIB": 1024**2,
    "GB": 1024**3,
    "GIB": 1024**3,
    "TB": 1024**4,
    "TIB": 1024**4,
}
_SIZE = re.compile(r"([\d.,]+)\s*(?:&nbsp;)?\s*([KMGT]?i?B(?:ytes?)?|bytes?)?", re.IGNORECASE)


def parse_size(text: Optional[str]) -> int:
    """Port of SizeFormatter.getSize: '1.5 MB' -> 1572864, '123 bytes' -> 123. Returns -1 if unknown."""
    if not text:
        return -1
    m = _SIZE.search(text)
    if not m:
        return -1
    number = m.group(1)
    if "," in number and "." in number:
        number = number.replace(",", "")
    else:
        number = number.replace(",", ".")
    try:
        value = float(number)
    except ValueError:
        return -1
    unit = (m.group(2) or "B").upper()
    if unit.startswith("BYTE"):
        unit = "B"
    return int(value * _UNITS.get(unit, 1))


def format_size(num: Optional[int]) -> str:
    if num is None or num < 0:
        return "?"
    value = float(num)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.2f} {unit}"
        value /= 1024
    return f"{num} B"  # pragma: no cover
