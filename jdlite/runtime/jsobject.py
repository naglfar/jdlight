"""Lenient parser for JavaScript object literals found in web pages.

Port of what plugins use ``JavaScriptEngineFactory.jsonToJavaMap`` for: turning
``{seconds: 30, link: 'https://…'}`` (unquoted keys, single quotes, trailing
commas) into a dict without running a JavaScript engine.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

_TOKEN = re.compile(r"""
    (?P<dstr>"(?:[^"\\]|\\.)*")
  | (?P<sstr>'(?:[^'\\]|\\.)*')
  | (?P<ident>[A-Za-z_$][\w$]*)
  | (?P<other>[^"'A-Za-z_$]+)
""", re.X | re.S)
_LITERALS = {"true", "false", "null"}


def js_to_json(text: str) -> str:
    out = []
    tokens = list(_TOKEN.finditer(text))
    for i, m in enumerate(tokens):
        if m.group("dstr") is not None:
            out.append(m.group("dstr"))
        elif m.group("sstr") is not None:
            inner = m.group("sstr")[1:-1].replace('\\"', '"').replace("\\'", "'")
            out.append(json.dumps(inner))
        elif m.group("ident") is not None:
            word = m.group("ident")
            nxt = tokens[i + 1].group(0).lstrip() if i + 1 < len(tokens) else ""
            if nxt.startswith(":"):
                out.append(json.dumps(word))          # unquoted key
            elif word in _LITERALS:
                out.append(word)
            elif word == "undefined":
                out.append("null")
            else:
                out.append(json.dumps(word))          # unknown identifier -> keep as string
        else:
            out.append(m.group("other"))
    result = "".join(out)
    return re.sub(r",\s*([}\]])", r"\1", result)     # trailing commas


def parse_js_object(text: Optional[str]) -> Optional[Any]:
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    try:
        return json.loads(js_to_json(text))
    except ValueError:
        return None
