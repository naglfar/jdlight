"""Port of jd.http.Browser (the subset used by plugins), built on requests.

The Java method names are kept on purpose: translated plugins call
``br.getPage(...)``, ``br.containsHTML(...)`` etc. exactly like the
original code, which keeps automated translation simple.
"""

from __future__ import annotations

import email.message
import logging
import re
import threading
import time
import urllib.parse
from typing import Dict, Iterator, List, Optional, Union

import requests

from . import flaresolverr, network
from .form import Form, MethodType
from .regex import Regex

log = logging.getLogger(__name__)

DEFAULT_USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"
_BASE_HREF = re.compile(r"""<base\s[^>]*href\s*=\s*["']([^"']+)["']""", re.I)
_SECOND_LEVEL = {"co", "com", "net", "org", "gov", "ac", "edu"}


class Headers(dict):
    """Case-insensitive-ish header map with Java-style ``put``."""

    def put(self, key: str, value: Optional[str]) -> None:
        for k in list(self):
            if k.lower() == key.lower():
                del self[k]
        if value is not None:
            self[key] = value

    def remove(self, key: str) -> None:
        self.put(key, None)

    def getValue(self, key: str) -> Optional[str]:
        for k, v in self.items():
            if k.lower() == key.lower():
                return v
        return None


class URLConnection:
    """Port of URLConnectionAdapter around a streaming requests.Response."""

    def __init__(self, response: requests.Response, request: "Request"):
        self.response = response
        self.request = request

    def getResponseCode(self) -> int:
        return self.response.status_code

    def getResponseMessage(self) -> str:
        return self.response.reason or ""

    def getURL(self) -> str:
        return self.response.url

    def getContentType(self) -> str:
        return self.response.headers.get("Content-Type", "")

    def getHeaderField(self, name: str) -> Optional[str]:
        return self.response.headers.get(name)

    def getRequestMethod(self) -> str:
        return self.request.method

    def getLongContentLength(self) -> int:
        try:
            return int(self.response.headers.get("Content-Length", -1))
        except ValueError:
            return -1

    def getCompleteContentLength(self) -> int:
        content_range = self.response.headers.get("Content-Range")
        if content_range and "/" in content_range:
            total = content_range.rsplit("/", 1)[1]
            if total.isdigit():
                return int(total)
        if self.isContentDecoded():
            return -1
        return self.getLongContentLength()

    def isContentDecoded(self) -> bool:
        enc = self.response.headers.get("Content-Encoding", "").lower()
        return enc not in ("", "identity", "none")

    def isContentDisposition(self) -> bool:
        return "Content-Disposition" in self.response.headers

    def isOK(self) -> bool:
        return 200 <= self.response.status_code < 300

    def isResumeSupported(self) -> bool:
        return self.response.status_code == 206 or self.response.headers.get("Accept-Ranges", "").lower() == "bytes"

    def iter_content(self, chunk_size: int = 64 * 1024) -> Iterator[bytes]:
        return self.response.raw.stream(chunk_size, decode_content=True)

    def peek(self, n: int) -> bytes:
        return self.response.raw.peek(n) if hasattr(self.response.raw, "peek") else b""

    def disconnect(self) -> None:
        self.response.close()

    def isConnected(self) -> bool:
        return not self.response.raw.closed


class Request:
    def __init__(self, method: str, url: str, body: Union[None, str, bytes] = None,
                 headers: Optional[Dict[str, str]] = None, content_type: Optional[str] = None):
        self.method = method
        self.url = url
        self.body = body
        self.headers = Headers(headers or {})
        if content_type:
            self.headers.put("Content-Type", content_type)
        self.response: Optional[requests.Response] = None
        self.html: Optional[str] = None
        self.requested = False

    # Java API
    def getUrl(self) -> str:
        return self.response.url if self.response is not None else self.url

    def getHeaders(self) -> Headers:
        return self.headers

    def getHtmlCode(self) -> str:
        return self.html or ""

    def setHtmlCode(self, html: str) -> None:
        self.html = html

    def isRequested(self) -> bool:
        return self.requested

    def getLocation(self) -> Optional[str]:
        if self.response is None:
            return None
        loc = self.response.headers.get("Location")
        if loc and self.response.is_redirect:
            return urllib.parse.urljoin(self.response.url, loc)
        refresh = self.response.headers.get("Refresh")
        if refresh:
            m = re.search(r"url\s*=\s*['\"]?([^'\";]+)", refresh, re.I)
            if m:
                return urllib.parse.urljoin(self.response.url, m.group(1))
        return None

    def getHttpConnection(self) -> Optional[URLConnection]:
        return URLConnection(self.response, self) if self.response is not None else None

    def containsHTML(self, pattern: str) -> bool:
        return Regex(self.getHtmlCode(), pattern).patternFind()

    def getResponseHeader(self, name: str) -> Optional[str]:
        return self.response.headers.get(name) if self.response is not None else None


class _IntervalLimit:
    """Global minimum delay between requests to one host (JD Browser.setRequestIntervalLimitGlobal)."""

    def __init__(self, host: str, include_subdomains: bool, interval_ms: int):
        self.host = host.lower()
        self.include_subdomains = include_subdomains
        self.interval = interval_ms / 1000.0
        self.lock = threading.Lock()
        self.last = 0.0

    def matches(self, host: str) -> bool:
        host = host.lower()
        return host == self.host or (self.include_subdomains and host.endswith("." + self.host))

    def wait(self) -> None:
        with self.lock:
            delay = self.last + self.interval - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self.last = time.monotonic()


class Browser:
    _interval_limits: Dict[str, _IntervalLimit] = {}
    _interval_limits_lock = threading.Lock()

    @classmethod
    def setRequestIntervalLimitGlobal(cls, host: str, include_subdomains: bool, interval_ms: int) -> None:
        with cls._interval_limits_lock:
            current = cls._interval_limits.get(host.lower())
            if current is None or current.include_subdomains != include_subdomains or \
                    current.interval != interval_ms / 1000.0:
                cls._interval_limits[host.lower()] = _IntervalLimit(host, include_subdomains, interval_ms)

    @classmethod
    def _wait_interval_limit(cls, host: Optional[str]) -> None:
        if not host or not cls._interval_limits:
            return
        with cls._interval_limits_lock:
            limits = [lim for lim in cls._interval_limits.values() if lim.matches(host)]
        for lim in limits:
            lim.wait()

    def __init__(self, session: Optional[requests.Session] = None):
        self.session = session or requests.Session()
        self.session.headers.clear()
        self.headers = Headers({
            "User-Agent": DEFAULT_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "de,en-US;q=0.7,en;q=0.3",
            "Accept-Encoding": "gzip, deflate",
        })
        self.follow_redirects = False
        self.connect_timeout = 30.0
        self.read_timeout = 60.0
        self.request: Optional[Request] = None
        self.current_url: Optional[str] = None
        self.custom_charset: Optional[str] = None
        self.allowed_response_codes: List[int] = []
        self.abort_event: Optional[threading.Event] = None
        self.proxy: Optional[str] = None

    # ---- configuration ---------------------------------------------------
    def setFollowRedirects(self, value: bool) -> None:
        self.follow_redirects = bool(value)

    def isFollowingRedirects(self) -> bool:
        return self.follow_redirects

    def setReadTimeout(self, ms: int) -> None:
        self.read_timeout = ms / 1000.0

    def setConnectTimeout(self, ms: int) -> None:
        self.connect_timeout = ms / 1000.0

    def setCustomCharset(self, charset: Optional[str]) -> None:
        self.custom_charset = charset

    def setAllowedResponseCodes(self, *codes: int) -> None:
        self.allowed_response_codes = list(codes)

    def addAllowedResponseCodes(self, *codes: int) -> None:
        self.allowed_response_codes.extend(codes)

    def getHeaders(self) -> Headers:
        return self.headers

    def setHeader(self, key: str, value: Optional[str]) -> None:
        self.headers.put(key, value)

    def setCurrentURL(self, url: Optional[str]) -> None:
        self.current_url = url

    def setProxy(self, proxy: Optional[str]) -> None:
        self.proxy = proxy

    # ---- cookies ---------------------------------------------------------
    def setCookie(self, host: str, key: str, value: str) -> None:
        domain = _cookie_domain(host)
        self.session.cookies.set(key, value, domain=domain, path="/")

    def getCookie(self, host: str, key: str) -> Optional[str]:
        domain = _cookie_domain(host).lstrip(".")
        for c in self.session.cookies:
            if c.name == key and (not domain or c.domain.lstrip(".").endswith(domain) or domain.endswith(c.domain.lstrip("."))):
                return c.value
        return None

    def getCookies(self, host: Optional[str] = None) -> Dict[str, str]:
        domain = _cookie_domain(host).lstrip(".") if host else None
        result = {}
        for c in self.session.cookies:
            if domain is None or c.domain.lstrip(".").endswith(domain):
                result[c.name] = c.value
        return result

    def setCookies(self, host: str, cookies: Dict[str, str]) -> None:
        for k, v in cookies.items():
            self.setCookie(host, k, v)

    def clearCookies(self, host: Optional[str] = None) -> None:
        if host is None:
            self.session.cookies.clear()
            return
        domain = _cookie_domain(host).lstrip(".")
        for c in list(self.session.cookies):
            if c.domain.lstrip(".").endswith(domain):
                self.session.cookies.clear(c.domain, c.path, c.name)

    # ---- request construction --------------------------------------------
    def getBaseURL(self) -> Optional[str]:
        """URL relative links resolve against: the page's <base href> if present, else the page URL."""
        url = self.getURL()
        if self.request is not None and self.request.html:
            m = _BASE_HREF.search(self.request.html[:20000])
            if m:
                return urllib.parse.urljoin(url or "", m.group(1).strip())
        return url

    def _abs(self, url: str) -> str:
        base = self.getBaseURL()
        return urllib.parse.urljoin(base, url) if base else url

    def createGetRequest(self, url: str) -> Request:
        return Request("GET", self._abs(url))

    def createHeadRequest(self, url: str) -> Request:
        return Request("HEAD", self._abs(url))

    def createPostRequest(self, url: str, data: Union[None, str, Dict[str, str]] = None,
                          content_type: str = "application/x-www-form-urlencoded") -> Request:
        if isinstance(data, dict):
            data = "&".join(f"{k}={v}" for k, v in data.items())
        return Request("POST", self._abs(url), data or "", content_type=content_type)

    def createPostRequestRaw(self, url: str, body: str, content_type: str) -> Request:
        return Request("POST", self._abs(url), body, content_type=content_type)

    def createJSonPostRequest(self, url: str, json_text: str) -> Request:
        return Request("POST", self._abs(url), json_text, content_type="application/json; charset=UTF-8")

    def createFormRequest(self, form: Form) -> Request:
        action = form.getAction(self.getURL())
        if action is None:
            raise ValueError("Form without action and no current URL")
        if form.getMethod() == MethodType.POST:
            return Request("POST", action, form.getPropertyString(), content_type=form.encoding
                           if form.encoding.startswith("application/x-www") else "application/x-www-form-urlencoded")
        query = form.getPropertyString()
        parts = urllib.parse.urlsplit(action)
        action = urllib.parse.urlunsplit(parts._replace(query=query))
        return Request("GET", action)

    # ---- request execution -----------------------------------------------
    def openRequestConnection(self, request: Request, follow_redirects: Optional[bool] = None) -> URLConnection:
        self._check_abort()
        follow = self.follow_redirects if follow_redirects is None else follow_redirects
        started = time.time()
        response = self._send(request, follow)
        response = self._handle_challenge(request, response, follow, started)
        request.response = response
        request.requested = True
        self.request = request
        self.current_url = None
        return URLConnection(response, request)

    def _connection_settings(self, host: Optional[str]):
        net = network.get()
        if self.proxy:
            proxies = {"http": self.proxy, "https": self.proxy}
        else:
            # explicit empty mapping so that environment proxies do not sneak in for excluded hosts
            proxies = net.proxies_for(host) or {"http": "", "https": ""}
        if not net.verify_tls:
            verify = False
        elif net.ca_file and proxies.get("https"):
            verify = network.combined_ca_bundle(net.ca_file)
        else:
            verify = True
        return net, proxies, verify

    def _send(self, request: Request, follow: bool) -> requests.Response:
        headers = Headers(self.headers)
        referer = self.current_url or (self.request.getUrl() if self.request else None)
        if referer and headers.getValue("Referer") is None:
            headers.put("Referer", referer)
        for k, v in request.headers.items():
            headers.put(k, v)
        host = urllib.parse.urlsplit(request.url).hostname
        net, proxies, verify = self._connection_settings(host)
        if net.flaresolverr_url:
            clearance = flaresolverr.STORE.lookup(host)
            if clearance is not None:
                # clearance cookies are bound to FlareSolverr's User-Agent
                headers.put("User-Agent", clearance.user_agent)
                for name, value in clearance.cookies.items():
                    self.session.cookies.set(name, value, domain="." + clearance.host, path="/")
        self._wait_interval_limit(host)
        log.debug("%s %s%s", request.method, request.url, " (proxy)" if proxies.get("https") else "")
        return self.session.request(
            request.method,
            request.url,
            data=request.body.encode("utf-8") if isinstance(request.body, str) else request.body,
            headers=dict(headers),
            allow_redirects=follow,
            stream=True,
            timeout=(self.connect_timeout, self.read_timeout),
            proxies=proxies,
            verify=verify,
        )

    def _handle_challenge(self, request: Request, response: requests.Response, follow: bool,
                          started: float) -> requests.Response:
        """Solve a Cloudflare/DDoS-Guard challenge via FlareSolverr and repeat the request."""
        net = network.get()
        if not net.flaresolverr_url or not flaresolverr.maybe_challenge(response.status_code, response.headers):
            return response
        if not flaresolverr.is_challenge(response.status_code, response.headers, response.text):
            return response
        parts = urllib.parse.urlsplit(response.url)
        host = parts.hostname or ""
        _, proxies, _ = self._connection_settings(host)
        with flaresolverr.STORE.lock_for(host):
            clearance = flaresolverr.STORE.lookup(host)
            # a clearance created after this request was sent was unknown to it -> just repeat
            if clearance is None or clearance.created < started:
                solve_url = response.url if request.method == "GET" else f"{parts.scheme}://{parts.netloc}/"
                log.info("Challenge on %s - asking FlareSolverr", host)
                client = flaresolverr.FlareSolverrClient(net.flaresolverr_url, net.flaresolverr_timeout_ms)
                try:
                    clearance = client.solve(solve_url, host, proxies.get("https") or None)
                except flaresolverr.FlareSolverrError as e:
                    log.warning("FlareSolverr failed for %s: %s", host, e)
                    return response
                flaresolverr.STORE.put(clearance)
                log.info("Challenge on %s solved (%d cookies)", host, len(clearance.cookies))
        response.close()
        retry = self._send(request, follow)
        if not flaresolverr.maybe_challenge(retry.status_code, retry.headers) or \
                not flaresolverr.is_challenge(retry.status_code, retry.headers, retry.text):
            return retry
        if request.method == "GET" and clearance.html and clearance.url.rstrip("/") == response.url.rstrip("/"):
            log.warning("%s: still blocked after clearance - using the page rendered by FlareSolverr", host)
            retry.close()
            return _synthetic_response(clearance.url, clearance.status, clearance.html, request)
        log.warning("%s: blocked despite clearance (TLS fingerprinting?)", host)
        return retry

    def followConnection(self, ignore_errors: bool = True) -> str:
        if self.request is None or self.request.response is None:
            raise RuntimeError("No open connection")
        resp = self.request.response
        try:
            data = resp.content
        finally:
            resp.close()
        self.request.html = _decode_body(data, resp, self.custom_charset)
        return self.request.html

    def _perform(self, request: Request) -> str:
        con = self.openRequestConnection(request)
        if request.method == "HEAD":
            con.disconnect()
            request.html = ""
            return ""
        return self.followConnection()

    def getPage(self, url_or_request: Union[str, Request]) -> str:
        request = url_or_request if isinstance(url_or_request, Request) else self.createGetRequest(url_or_request)
        return self._perform(request)

    def postPage(self, url: str, data: Union[str, Dict[str, str]]) -> str:
        return self._perform(self.createPostRequest(url, data))

    def postPageRaw(self, url: str, body: str, content_type: str = "application/x-www-form-urlencoded") -> str:
        return self._perform(self.createPostRequestRaw(url, body, content_type))

    def submitForm(self, form: Form) -> str:
        return self._perform(self.createFormRequest(form))

    def openGetConnection(self, url: str) -> URLConnection:
        return self.openRequestConnection(self.createGetRequest(url))

    def openHeadConnection(self, url: str) -> URLConnection:
        return self.openRequestConnection(self.createHeadRequest(url))

    def openPostConnection(self, url: str, data: Union[str, Dict[str, str]]) -> URLConnection:
        return self.openRequestConnection(self.createPostRequest(url, data))

    def openFormConnection(self, form: Form) -> URLConnection:
        return self.openRequestConnection(self.createFormRequest(form))

    def followRedirect(self) -> Optional[str]:
        location = self.getRedirectLocation()
        if location:
            return self.getPage(location)
        return None

    def _check_abort(self) -> None:
        if self.abort_event is not None and self.abort_event.is_set():
            from .errors import AbortedException

            raise AbortedException()

    # ---- state access ----------------------------------------------------
    def getRequest(self) -> Optional[Request]:
        return self.request

    def getHttpConnection(self) -> Optional[URLConnection]:
        return self.request.getHttpConnection() if self.request else None

    def getURL(self) -> Optional[str]:
        if self.request is not None:
            return self.request.getUrl()
        return self.current_url

    def getRedirectLocation(self) -> Optional[str]:
        return self.request.getLocation() if self.request else None

    def toString(self) -> str:
        return self.request.getHtmlCode() if self.request else ""

    def getHtmlCode(self) -> str:
        return self.toString()

    __str__ = toString

    def containsHTML(self, pattern: str) -> bool:
        return self.request is not None and self.request.requested and self.request.containsHTML(pattern)

    def getRegex(self, pattern) -> Regex:
        return Regex(self.toString(), pattern)

    def getHost(self, url: Optional[str] = None) -> Optional[str]:
        return Browser.host_of(url or self.getURL())

    @staticmethod
    def host_of(url: Optional[str], include_subdomain: bool = False) -> Optional[str]:
        """Port of Browser.getHost: 'https://www.sub.example.co.uk/x' -> 'example.co.uk'."""
        if not url:
            return None
        if "://" not in url:
            url = "http://" + url
        host = urllib.parse.urlsplit(url).hostname
        if not host or include_subdomain or re.fullmatch(r"[\d.]+|\[.*\]", host):
            return host
        labels = host.split(".")
        if len(labels) >= 3 and labels[-2] in _SECOND_LEVEL and len(labels[-1]) == 2:
            return ".".join(labels[-3:])
        return ".".join(labels[-2:])

    # ---- forms -----------------------------------------------------------
    def getForms(self) -> List[Form]:
        return Form.get_forms(self.toString())

    def getForm(self, index: int) -> Optional[Form]:
        forms = self.getForms()
        return forms[index] if 0 <= index < len(forms) else None

    def getFormbyProperty(self, key: str, value: str) -> Optional[Form]:
        for f in self.getForms():
            if (f.getStringProperty(key) or "").lower() == value.lower():
                return f
        return None

    def getFormbyKey(self, key: str) -> Optional[Form]:
        for f in self.getForms():
            if f.hasInputFieldByName(key):
                return f
        return None

    def getFormByInputFieldKeyValue(self, key: str, value: str) -> Optional[Form]:
        for f in self.getForms():
            field = f.getInputField(key)
            if field is not None and field.getValue() is not None and field.getValue().lower() == value.lower():
                return f
        return None

    def getFormbyActionRegex(self, pattern: str) -> Optional[Form]:
        for f in self.getForms():
            if f.getAction() and Regex(f.getAction(), pattern).patternFind():
                return f
        return None

    def getFormByRegex(self, pattern: str) -> Optional[Form]:
        for f in self.getForms():
            if f.containsHTML(pattern):
                return f
        return None

    # ---- cloning ---------------------------------------------------------
    def cloneBrowser(self) -> "Browser":
        """Clone with shared cookies (like JD) but independent request state."""
        clone = Browser.__new__(Browser)
        clone.session = requests.Session()
        clone.session.headers.clear()
        clone.session.cookies = self.session.cookies
        clone.headers = Headers(self.headers)
        clone.follow_redirects = self.follow_redirects
        clone.connect_timeout = self.connect_timeout
        clone.read_timeout = self.read_timeout
        clone.request = self.request
        clone.current_url = self.current_url
        clone.custom_charset = self.custom_charset
        clone.allowed_response_codes = list(self.allowed_response_codes)
        clone.abort_event = self.abort_event
        clone.proxy = self.proxy
        return clone


def _cookie_domain(host: Optional[str]) -> str:
    if not host:
        return ""
    if "://" in host:
        host = urllib.parse.urlsplit(host).hostname or host
    return host


def _decode_body(data: bytes, resp: requests.Response, custom_charset: Optional[str]) -> str:
    charset = custom_charset
    if not charset:
        ctype = resp.headers.get("Content-Type", "")
        if ctype:
            msg = email.message.Message()
            msg["content-type"] = ctype
            charset = msg.get_param("charset")
    if not charset:
        m = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", data[:4096], re.I)
        charset = m.group(1).decode("ascii") if m else "utf-8"
    try:
        return data.decode(charset, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def _synthetic_response(url: str, status: int, html: str, request: Request) -> requests.Response:
    """A requests.Response carrying HTML that FlareSolverr rendered."""
    import io

    from requests.structures import CaseInsensitiveDict
    from urllib3.response import HTTPResponse

    body = html.encode("utf-8")
    resp = requests.Response()
    resp.status_code = status
    resp.url = url
    resp.reason = "OK" if status == 200 else ""
    resp.headers = CaseInsensitiveDict({"Content-Type": "text/html; charset=utf-8",
                                                            "Content-Length": str(len(body))})
    resp.raw = HTTPResponse(body=io.BytesIO(body), headers=dict(resp.headers), status=status, preload_content=False)
    resp.encoding = "utf-8"
    return resp
