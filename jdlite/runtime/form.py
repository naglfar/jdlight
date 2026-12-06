"""Port of jd.parser.html.Form / InputField.

Like in JD, values are kept *form-encoded*: values parsed from HTML are
url-encoded on parse, values given to ``put`` are taken as they are (JD
plugins call ``form.put(key, Encoding.urlEncode(value))``), and the request
body is assembled without further encoding.
"""

from __future__ import annotations

import enum
import html as _html
import urllib.parse
from typing import Dict, List, Optional

from .encoding import Encoding
from .regex import Regex, compile_java

_FORM = compile_java(r"<form(\s[^>]*)?>(.*?)</form\s*>")
_ATTR = compile_java(r"""([\w:-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?""")
_INPUT = compile_java(r"<input(\s[^>]*?)/?>")
_BUTTON = compile_java(r"<button(\s[^>]*)?>(.*?)</button\s*>")
_TEXTAREA = compile_java(r"<textarea(\s[^>]*)?>(.*?)</textarea\s*>")
_SELECT = compile_java(r"<select(\s[^>]*)?>(.*?)</select\s*>")
_OPTION = compile_java(r"<option(\s[^>]*)?>")


class MethodType(enum.Enum):
    GET = "GET"
    POST = "POST"


def parse_attributes(attr_text: Optional[str]) -> Dict[str, Optional[str]]:
    attrs: Dict[str, Optional[str]] = {}
    for m in _ATTR.finditer(attr_text or ""):
        key = m.group(1).lower()
        if m.group(2) is not None:
            value = m.group(2)
        elif m.group(3) is not None:
            value = m.group(3)
        else:
            value = m.group(4)
        if key not in attrs:
            attrs[key] = _html.unescape(value) if value is not None else None
    return attrs


class InputField:
    def __init__(self, key: Optional[str], value: Optional[str], type_: Optional[str] = None,
                 disabled: bool = False):
        self.key = key
        self.value = value
        self.type = (type_ or "text").lower()
        self.disabled = disabled

    def getKey(self) -> Optional[str]:
        return self.key

    def getValue(self) -> Optional[str]:
        return self.value

    def setValue(self, value: Optional[str]) -> None:
        self.value = value

    def getType(self) -> str:
        return self.type

    def isDisabled(self) -> bool:
        return self.disabled

    def __repr__(self) -> str:
        return f"InputField({self.key!r}={self.value!r}, type={self.type!r})"


class Form:
    def __init__(self, html_code: str = ""):
        self.html_code = html_code
        self.action: Optional[str] = None
        self.method = MethodType.GET
        self.properties: Dict[str, Optional[str]] = {}
        self.fields: List[InputField] = []
        self.encoding = "application/x-www-form-urlencoded"
        if html_code:
            self._parse(html_code)

    # ---- parsing ---------------------------------------------------------
    @classmethod
    def get_forms(cls, html: str) -> List["Form"]:
        forms = []
        for m in _FORM.finditer(html or ""):
            form = cls()
            form.html_code = m.group(0)
            form.properties = parse_attributes(m.group(1))
            form._parse_header()
            form._parse_fields(m.group(2))
            forms.append(form)
        return forms

    def _parse(self, html: str) -> None:
        m = _FORM.search(html)
        if m:
            self.properties = parse_attributes(m.group(1))
            self._parse_header()
            self._parse_fields(m.group(2))
        else:
            self._parse_fields(html)

    def _parse_header(self) -> None:
        self.action = self.properties.get("action")
        method = (self.properties.get("method") or "get").upper()
        self.method = MethodType.POST if method == "POST" else MethodType.GET
        if self.properties.get("enctype"):
            self.encoding = self.properties["enctype"]

    def _parse_fields(self, inner: str) -> None:
        tokens = []
        for m in _INPUT.finditer(inner):
            tokens.append((m.start(), "input", parse_attributes(m.group(1)), None))
        for m in _BUTTON.finditer(inner):
            tokens.append((m.start(), "button", parse_attributes(m.group(1)), None))
        for m in _TEXTAREA.finditer(inner):
            tokens.append((m.start(), "textarea", parse_attributes(m.group(1)), m.group(2)))
        for m in _SELECT.finditer(inner):
            tokens.append((m.start(), "select", parse_attributes(m.group(1)), m.group(2)))
        for _, kind, attrs, body in sorted(tokens, key=lambda t: t[0]):
            name = attrs.get("name")
            disabled = "disabled" in attrs
            if kind == "input":
                type_ = (attrs.get("type") or "text").lower()
                if type_ in ("checkbox", "radio") and "checked" not in attrs:
                    continue
                if type_ in ("image",):
                    continue
                value = attrs.get("value")
                if type_ in ("checkbox", "radio") and value is None:
                    value = "on"
                self.fields.append(InputField(name, _encode(value), type_, disabled))
            elif kind == "button":
                type_ = (attrs.get("type") or "submit").lower()
                if name:
                    self.fields.append(InputField(name, _encode(attrs.get("value")), type_, disabled))
            elif kind == "textarea":
                self.fields.append(InputField(name, _encode(_html.unescape(body or "")), "textarea", disabled))
            elif kind == "select":
                value = None
                first = None
                for om in _OPTION.finditer(body or ""):
                    oattrs = parse_attributes(om.group(1))
                    if first is None:
                        first = oattrs.get("value")
                    if "selected" in oattrs:
                        value = oattrs.get("value")
                        break
                self.fields.append(InputField(name, _encode(value if value is not None else first), "select", disabled))

    # ---- accessors -------------------------------------------------------
    def getHtmlCode(self) -> str:
        return self.html_code

    def containsHTML(self, pattern: str) -> bool:
        return Regex(self.html_code, pattern).patternFind()

    def getRegex(self, pattern: str) -> Regex:
        return Regex(self.html_code, pattern)

    def getAction(self, base_url: Optional[str] = None) -> Optional[str]:
        action = self.action
        if base_url is None:
            return action
        if not action:
            return base_url
        return urllib.parse.urljoin(base_url, action.strip())

    def setAction(self, action: Optional[str]) -> None:
        self.action = action

    def getMethod(self) -> MethodType:
        return self.method

    def setMethod(self, method: MethodType) -> None:
        self.method = method

    def getStringProperty(self, key: str) -> Optional[str]:
        return self.properties.get(key.lower())

    def getInputFields(self) -> List[InputField]:
        return list(self.fields)

    def getInputField(self, key: str) -> Optional[InputField]:
        for f in self.fields:
            if f.key == key:
                return f
        return None

    getInputFieldByName = getInputField

    def getInputFieldByType(self, type_: str) -> Optional[InputField]:
        for f in self.fields:
            if f.type == type_.lower():
                return f
        return None

    def hasInputFieldByName(self, key: str) -> bool:
        return self.getInputField(key) is not None

    def getInputFieldByNameRegex(self, pattern: str) -> Optional[InputField]:
        for f in self.fields:
            if f.key and Regex(f.key, pattern).matches():
                return f
        return None

    def put(self, key: str, value: Optional[str]) -> None:
        """Set a value (already form-encoded, as in JD)."""
        field = self.getInputField(key)
        if field is None:
            self.fields.append(InputField(key, value, "hidden"))
        else:
            field.value = value

    def remove(self, key: str) -> Optional[str]:
        field = self.getInputField(key)
        if field is None:
            return None
        self.fields.remove(field)
        return field.value

    def removeInputField(self, field: Optional[InputField]) -> None:
        if field is not None and field in self.fields:
            self.fields.remove(field)

    def addInputField(self, field: InputField) -> None:
        self.fields.append(field)

    # ---- serialisation ---------------------------------------------------
    def request_pairs(self) -> List[tuple]:
        pairs = []
        for f in self.fields:
            if not f.key or f.disabled:
                continue
            if f.type in ("submit", "button") and f is not self._submit_field():
                continue
            pairs.append((f.key, f.value or ""))
        return pairs

    def _submit_field(self) -> Optional[InputField]:
        for f in self.fields:
            if f.type in ("submit",) and f.key:
                return f
        return None

    def getPropertyString(self) -> str:
        """Form-encoded body (``k=v&k2=v2``), values are not re-encoded."""
        return "&".join(f"{k}={v}" for k, v in self.request_pairs())

    def __repr__(self) -> str:
        return f"Form(action={self.action!r}, method={self.method.value}, fields={self.fields})"


def _encode(value: Optional[str]) -> Optional[str]:
    return None if value is None else Encoding.urlEncode(value)
