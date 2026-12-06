"""Port of jd.parser.Regex / org.appwork.utils.Regex.

Semantics follow the Java original:

* A pattern given as string is compiled with CASE_INSENSITIVE | DOTALL
  (no MULTILINE: ``^``/``$`` anchor at the whole text).
* ``getMatch(n)`` returns group ``n + 1`` of the first match.
* ``getColumn(n)`` returns group ``n + 1`` of all matches.

The third-party ``regex`` module is used instead of ``re`` because it
supports Java syntax that ``re`` lacks (possessive quantifiers, atomic
groups, ``\\p{..}`` classes, variable-width lookbehind).
"""

from __future__ import annotations

import functools
from typing import Iterable, List, Optional, Union

import regex as _re

CASE_INSENSITIVE = _re.IGNORECASE
DOTALL = _re.DOTALL
MULTILINE = _re.MULTILINE

PatternLike = Union[str, "_re.Pattern[str]"]


def _translate_java(pattern: str) -> str:
    """Rewrite the few Java-only constructs into ``regex`` syntax."""
    out: List[str] = []
    i = 0
    n = len(pattern)
    while i < n:
        if pattern.startswith("\\Q", i):
            end = pattern.find("\\E", i + 2)
            literal = pattern[i + 2 : end if end != -1 else n]
            out.append(_re.escape(literal))
            i = n if end == -1 else end + 2
            continue
        if pattern[i] == "\\" and i + 1 < n:
            out.append(pattern[i : i + 2])
            i += 2
            continue
        out.append(pattern[i])
        i += 1
    return "".join(out)


@functools.lru_cache(maxsize=4096)
def compile_java(pattern: str, flags: int = CASE_INSENSITIVE | DOTALL) -> "_re.Pattern[str]":
    """Compile a Java regex with JD's default flags (cached)."""
    return _re.compile(_translate_java(pattern), flags | _re.VERSION0)


def quote(text: str) -> str:
    """Equivalent of ``Pattern.quote``."""
    return _re.escape(text)


def _as_text(data: object) -> str:
    if data is None:
        return ""
    if isinstance(data, str):
        return data
    to_html = getattr(data, "getHtmlCode", None)
    if callable(to_html):
        return to_html() or ""
    return str(data)


class Regex:
    def __init__(self, data: object, pattern: PatternLike, flags: Optional[int] = None):
        self._text = _as_text(data)
        if isinstance(pattern, str):
            self._pattern = compile_java(pattern) if flags is None else compile_java(pattern, flags)
        else:
            self._pattern = pattern

    def _iter(self):
        return self._pattern.finditer(self._text)

    def patternFind(self) -> bool:
        return self._pattern.search(self._text) is not None

    def matches(self) -> bool:
        return self._pattern.fullmatch(self._text) is not None

    def count(self) -> int:
        return sum(1 for _ in self._iter())

    def getMatch(self, group: int, entry: Optional[int] = None) -> Optional[str]:
        """getMatch(group) or Java's getMatch(group, entry)."""
        if entry is None:
            m = self._pattern.search(self._text)
            return m.group(group + 1) if m else None
        for idx, m in enumerate(self._iter()):
            if idx == entry:
                return m.group(group + 1)
        return None

    def getColumn(self, x: int) -> List[Optional[str]]:
        return [m.group(x + 1) for m in self._iter()]

    def getMatches(self) -> List[List[Optional[str]]]:
        result = []
        for m in self._iter():
            if self._pattern.groups == 0:
                result.append([m.group(0)])
            else:
                result.append([m.group(i) for i in range(1, self._pattern.groups + 1)])
        return result

    def getRow(self, y: int) -> Optional[List[Optional[str]]]:
        rows = self.getMatches()
        return rows[y] if 0 <= y < len(rows) else None

    # Pythonic aliases
    find = patternFind
    match = getMatch
    column = getColumn


def first_match(data: object, patterns: Iterable[PatternLike], group: int = 0) -> Optional[str]:
    """Return the first non-empty match of several patterns."""
    for p in patterns:
        value = Regex(data, p).getMatch(group)
        if value:
            return value
    return None
