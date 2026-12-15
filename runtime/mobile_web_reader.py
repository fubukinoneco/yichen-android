"""Bounded public-page text reader. No cookies, browser state, proxy or login."""
from __future__ import annotations

import codecs
import http.client
from html.parser import HTMLParser
import ipaddress
import queue
import re
import socket
import ssl
import threading
import time
from urllib.parse import quote, urljoin, urlsplit, urlunsplit
import zlib
import certifi

MAX_URL = 4096
MAX_WIRE_BYTES = 1024 * 1024
MAX_DECODED_BYTES = 2 * 1024 * 1024
MAX_HEADER_BYTES = 32768
MAX_TEXT_CHARS = 16000
MAX_REDIRECTS = 4
TIMEOUT_SECONDS = 20.0
_DNS_SLOTS = threading.BoundedSemaphore(2)
_ENCODINGS = {"utf-8", "utf-8-sig", "ascii", "iso8859-1", "cp1252", "gb18030", "gbk", "big5", "utf-16", "utf-16-le", "utf-16-be"}
_PUBLIC_CONTENT_GATES = re.compile(
    r"^(?:sign[- ]in|log[- ]in|login|authentication required|access denied|unauthorized|"
    r"verify you are human|just a moment|enable javascript|403 forbidden|404 not found|"
    r"page not found|subscribe to continue)\b|^(?:\u8bf7\u767b\u5f55|\u8acb\u767b\u5165|\u767b\u5f55\u540e\u67e5\u770b)",
    re.IGNORECASE,
)
_MESSAGES = {
    "arguments_invalid": "网页读取参数无效。", "url_invalid": "只支持无账户凭证的公开 HTTP/HTTPS 页面及标准端口。",
    "public_address_required": "目标地址不是可读取的公开互联网地址。", "dns_failed": "无法解析网页地址。",
    "dns_busy": "地址解析暂时繁忙，请稍后再试。", "timed_out": "网页读取超时。", "cancelled": "网页读取已取消。",
    "tls_failed": "网页安全连接验证失败。", "connection_failed": "网页连接失败。", "http_status": "网页服务器未返回可读取的成功响应。",
    "login_required": "网页需要登录或拒绝访问，未尝试登录或绕过。", "redirect_limit": "网页重定向次数过多。",
    "redirect_invalid": "网页返回了无效或不安全的重定向。", "response_too_large": "网页响应超过安全读取限额。",
    "headers_too_large": "网页响应头超过安全限额。", "content_type_unsupported": "该链接不是支持的 HTML 或纯文本页面。",
    "encoding_unsupported": "网页字符或压缩编码不受支持。", "response_invalid": "网页响应不完整或格式无效。",
    "empty_text": "网页未包含可读取正文，可能需要脚本或交互加载。",
}


class WebReadError(ValueError):
    def __init__(self, code, *, http_status=None):
        self.suffix = code
        self.code = "mobile.web_reader." + code
        self.http_status = http_status
        super().__init__(_MESSAGES[code])


def _public_ip(value):
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        raise WebReadError("public_address_required") from None
    if (not address.is_global or address.is_multicast or address.is_reserved or address.is_unspecified
            or address.is_loopback or address.is_link_local):
        raise WebReadError("public_address_required")
    if address.version == 6 and (address.ipv4_mapped is not None or address.sixtofour is not None
            or address.teredo is not None or address in ipaddress.ip_network("64:ff9b::/96")
            or address in ipaddress.ip_network("64:ff9b:1::/48")):
        raise WebReadError("public_address_required")
    return address


def _target(value):
    if (not isinstance(value, str) or not value or len(value) > MAX_URL or "\\" in value
            or any(ord(c) < 33 or ord(c) == 127 for c in value)):
        raise WebReadError("url_invalid")
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None or parsed.password is not None:
            raise ValueError()
        host = parsed.hostname.rstrip(".").encode("idna").decode("ascii").lower()
        if "%" in host or len(host) > 253 or not host:
            raise ValueError()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if port != (443 if parsed.scheme == "https" else 80):
            raise ValueError()
        try:
            _public_ip(host)
        except WebReadError:
            try:
                ipaddress.ip_address(host)
            except ValueError:
                if ("." not in host or not re.fullmatch(r"[a-z0-9.-]+", host)
                        or host.endswith((".localhost", ".local", ".internal", ".lan", ".home", ".onion"))):
                    raise ValueError()
            else:
                raise
        authority = "[" + host + "]" if ":" in host else host
        path = quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~")
        query = quote(parsed.query, safe="%/:?@!$&'()*+,;=-._~")
        return urlunsplit((parsed.scheme, authority, path, query, "")), parsed.scheme, host, port, path + ("?" + query if query else "")
    except (ValueError, UnicodeError):
        raise WebReadError("url_invalid") from None


class _Budget:
    def __init__(self, cancelled, seconds):
        self.cancelled, self.deadline = cancelled, time.monotonic() + seconds
        self.closed = threading.Event()
        self.lock = threading.Lock()
        self.socket = None
        self.wire_bytes = 0
        self.reason = None
        self.watcher = threading.Thread(target=self._watch, name="Yichen-web-read-deadline", daemon=True)
        self.watcher.start()

    def _watch(self):
        while not self.closed.wait(.05):
            try:
                reason = "cancelled" if self.cancelled() else "timed_out" if time.monotonic() >= self.deadline else None
            except Exception:
                reason = "cancelled"
            if reason:
                self.reason = reason
                with self.lock:
                    if self.socket is not None:
                        try: self.socket.shutdown(socket.SHUT_RDWR)
                        except OSError: pass
                        self.socket.close()
                return

    def check(self):
        if self.reason or self.cancelled() or time.monotonic() >= self.deadline:
            raise WebReadError(self.reason or ("cancelled" if self.cancelled() else "timed_out"))

    def remaining(self):
        self.check()
        return max(.001, self.deadline - time.monotonic())

    def bind(self, value):
        with self.lock:
            self.check()
            self.socket = value

    def close(self):
        self.closed.set()
        with self.lock:
            if self.socket is not None:
                self.socket.close()
                self.socket = None


def _resolve(host, port, budget, resolver=None, *, max_rows=16):
    if type(max_rows) is not int or not 1 <= max_rows <= 64:
        raise WebReadError("dns_failed")
    try:
        address = _public_ip(host)
    except WebReadError:
        try: ipaddress.ip_address(host)
        except ValueError: pass
        else: raise
    else:
        family = socket.AF_INET if address.version == 4 else socket.AF_INET6
        return [(family, (str(address), port) if family == socket.AF_INET else (str(address), port, 0, 0))]
    if not _DNS_SLOTS.acquire(blocking=False):
        raise WebReadError("dns_busy")
    result = queue.Queue(maxsize=1)
    def work():
        try:
            result.put((True, (resolver or socket.getaddrinfo)(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)))
        except Exception:
            result.put((False, None))
        finally:
            _DNS_SLOTS.release()
    threading.Thread(target=work, name="Yichen-web-read-dns", daemon=True).start()
    while True:
        budget.check()
        try: success, rows = result.get(timeout=min(.05, budget.remaining()))
        except queue.Empty: continue
        if not success or not rows or len(rows) > max_rows:
            raise WebReadError("dns_failed")
        addresses = []
        for family, kind, protocol, _, address in rows:
            if family not in {socket.AF_INET, socket.AF_INET6} or kind != socket.SOCK_STREAM or protocol != socket.IPPROTO_TCP:
                raise WebReadError("dns_failed")
            ip = _public_ip(address[0])
            if (family == socket.AF_INET) != (ip.version == 4) or address[1] != port or (family == socket.AF_INET6 and address[3] != 0):
                raise WebReadError("dns_failed")
            target = (str(ip), port) if family == socket.AF_INET else (str(ip), port, 0, 0)
            if (family, target) not in addresses: addresses.append((family, target))
        return addresses


class _BoundedReader:
    def __init__(self, inner, budget):
        self.inner, self.budget = inner, budget
        self.header = True
        self.count = 0
    def _read(self, method, amount=-1):
        self.budget.check()
        limit = (MAX_HEADER_BYTES if self.header else MAX_HEADER_BYTES + MAX_WIRE_BYTES) - self.count
        data = getattr(self.inner, method)(min(amount, limit + 1) if amount >= 0 else limit + 1)
        self.count += len(data); self.budget.wire_bytes += len(data)
        if self.count > (MAX_HEADER_BYTES if self.header else MAX_HEADER_BYTES + MAX_WIRE_BYTES):
            raise WebReadError("headers_too_large" if self.header else "response_too_large")
        self.budget.check()
        return data
    def read(self, amount=-1): return self._read("read", amount)
    def read1(self, amount=-1): return self._read("read1", amount)
    def readline(self, amount=-1): return self._read("readline", amount)
    def __getattr__(self, name): return getattr(self.inner, name)


class _SocketView:
    def __init__(self, raw, budget): self.raw, self.budget, self.reader = raw, budget, None
    def makefile(self, *args, **kwargs):
        self.reader = _BoundedReader(self.raw.makefile(*args, **kwargs), self.budget)
        return self.reader


def _tls_context():
    # create_default_context may open SSLKEYLOGFILE; this reader never writes TLS secrets.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_verify_locations(cafile=certifi.where())
    return context


def _open(target, budget):
    _, scheme, host, port, path = target
    addresses = _resolve(host, port, budget)
    # One attempt at one already-validated address: no DNS retry or alternate transport.
    family, address = addresses[0]
    raw = socket.socket(family, socket.SOCK_STREAM)
    budget.bind(raw)
    try:
        raw.settimeout(min(8.0, budget.remaining()))
        raw.connect(address)
        if _public_ip(raw.getpeername()[0]) != ipaddress.ip_address(address[0]):
            raise WebReadError("public_address_required")
        if scheme == "https":
            raw.settimeout(budget.remaining())
            raw = _tls_context().wrap_socket(raw, server_hostname=host)
            budget.bind(raw)
        raw.settimeout(budget.remaining())
        connection = http.client.HTTPConnection(host, port, timeout=budget.remaining())
        connection.sock = raw
        view = _SocketView(raw, budget)
        class Response(http.client.HTTPResponse):
            def __init__(self, sock, *args, **kwargs): super().__init__(view, *args, **kwargs)
            def begin(self):
                super().begin()
                view.reader.header = False
        connection.response_class = Response
        connection.request("GET", path, headers={"Host": urlsplit(target[0]).netloc, "User-Agent": "Yichen-Public-Page-Reader/1.0",
            "Accept": "text/html,application/xhtml+xml,text/plain", "Accept-Encoding": "identity", "Connection": "close"})
        return connection, connection.getresponse()
    except BaseException:
        raw.close()
        raise


def _body(response, budget):
    encoding = response.headers.get("content-encoding", "identity").strip().lower()
    if encoding not in {"identity", "gzip", "deflate"}: raise WebReadError("encoding_unsupported")
    decoder = None if encoding == "identity" else zlib.decompressobj(16 + zlib.MAX_WBITS if encoding == "gzip" else zlib.MAX_WBITS)
    length = response.headers.get("content-length")
    if length is not None and (not re.fullmatch(r"[0-9]{1,10}", length.strip()) or int(length) > MAX_WIRE_BYTES):
        raise WebReadError("response_too_large")
    if any(len(response.headers.get_all(name, [])) > 1 for name in ("content-type", "content-encoding", "content-length", "location", "transfer-encoding")):
        raise WebReadError("response_invalid")
    if response.headers.get("transfer-encoding", "chunked").strip().lower() != "chunked": raise WebReadError("response_invalid")
    if response.headers.get("transfer-encoding") and length is not None: raise WebReadError("response_invalid")
    content, received = bytearray(), 0
    while True:
        budget.check()
        chunk = response.read1(16384)
        if not chunk: break
        received += len(chunk)
        if received > MAX_WIRE_BYTES: raise WebReadError("response_too_large")
        try: decoded = chunk if decoder is None else decoder.decompress(chunk, MAX_DECODED_BYTES - len(content) + 1)
        except zlib.error: raise WebReadError("response_invalid") from None
        content.extend(decoded)
        if len(content) > MAX_DECODED_BYTES or decoder is not None and decoder.unconsumed_tail:
            raise WebReadError("response_too_large")
    if length is not None and received != int(length): raise WebReadError("response_invalid")
    if decoder is not None and (not decoder.eof or decoder.unused_data): raise WebReadError("response_invalid")
    return bytes(content)


class _PageText(HTMLParser):
    hidden = {"head", "script", "style", "noscript", "template", "svg", "math", "iframe", "object", "canvas", "nav", "footer", "header", "aside", "form", "button", "select"}
    void = {"br", "hr", "img", "input", "meta", "link", "source", "wbr", "embed", "area", "base", "col", "param", "track"}
    blocks = {"p", "div", "br", "hr", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "main", "blockquote", "pre"}
    def __init__(self, limit, budget=None, *, inspect_public=False):
        super().__init__(convert_charrefs=True)
        self.stack, self.parts, self.main, self.title = [], [], [], []
        self.lengths = [0, 0]
        self.limit = limit + 1
        self.budget = budget
        self.inspect_public = inspect_public
        self.public_blocked = False
        self.public_body = [None, None]
        self.heading = ""
    def _add(self, text):
        if any(tag in self.hidden for tag in self.stack): return
        text = "\n" if not text.strip() and "\n" in text else re.sub(r"\s+", " ", text)
        for index, target in enumerate((self.parts, self.main)):
            if index == 1 and not any(tag in {"main", "article"} for tag in self.stack): continue
            remaining = self.limit - self.lengths[index]
            if remaining > 0:
                target.append(text[:remaining]); self.lengths[index] += min(len(text), remaining)
    def handle_starttag(self, tag, attrs):
        if self.budget is not None: self.budget.check()
        if len(self.stack) >= 256: raise WebReadError("response_too_large")
        if self.inspect_public:
            if tag == "h1":
                self.public_blocked |= _access_gate(self.heading)
                self.heading = ""
            names = {name: (value or "").strip().lower() for name, value in attrs}
            css = "".join(names.get("style", "").split())
            # The general reader retains its normal behavior. A citation is
            # narrower: ambiguous hidden text or an access interstitial is not
            # proof of anonymous body reading.
            if (tag == "meta" and names.get("http-equiv") == "refresh"
                    or tag == "input" and (names.get("type") == "password"
                        or {"current-password", "one-time-code"}.intersection(names.get("autocomplete", "").split()))
                    or "data-sitekey" in names
                    or (tag not in self.hidden and not any(parent in self.hidden for parent in self.stack)
                        and ("hidden" in names or names.get("aria-hidden") == "true"
                             or names.get("role") in {"dialog", "navigation"} or tag == "dialog"
                             or any(prop in css for prop in ("display:none", "visibility:hidden", "content-visibility:hidden"))))):
                self.public_blocked = True
        if tag not in self.void: self.stack.append(tag)
        if tag in self.blocks: self._add("\n")
    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.void: self.handle_endtag(tag)
    def handle_endtag(self, tag):
        if tag in self.blocks: self._add("\n")
        if tag in self.stack:
            del self.stack[len(self.stack) - 1 - self.stack[::-1].index(tag):]
    def handle_data(self, data):
        if self.budget is not None: self.budget.check()
        if "title" in self.stack and sum(map(len, self.title)) < 256: self.title.append(data[:256])
        if self.inspect_public:
            if "h1" in self.stack and len(self.heading) < 256:
                self.heading += data[:256 - len(self.heading)]
            if (not self.public_blocked and not any(tag in self.hidden for tag in self.stack)
                    and any(tag in {"p", "pre", "blockquote", "li", "dd", "td"} for tag in self.stack)):
                snippet = _clean(data[:256])[:8].strip()
                if any(char.isalnum() for char in snippet):
                    if self.public_body[0] is None and self.lengths[0] < self.limit:
                        self.public_body[0] = len(_clean("".join(self.parts))), snippet
                    if (self.public_body[1] is None and self.lengths[1] < self.limit
                            and ("main" in self.stack or "article" in self.stack)):
                        self.public_body[1] = len(_clean("".join(self.main))), snippet
        self._add(data)


def _clean(text):
    text = "".join(c for c in text if ord(c) >= 32 or c in "\n\t\r")
    return "\n".join(line for raw in text.splitlines() if (line := re.sub(r"\s+", " ", raw).strip()))


def _access_gate(text):
    return _PUBLIC_CONTENT_GATES.search(" ".join(text.split()[:12])) is not None


def _public_headers(headers):
    return (not any(headers.get_all(name, []) for name in
                    ("location", "refresh", "www-authenticate", "proxy-authenticate", "cf-mitigated"))
            and all(value.split(";", 1)[0].strip().lower() == "inline"
                    for value in headers.get_all("content-disposition", [])))


def _extract(data, content_type, max_chars, budget=None, *, inspect_public=False):
    charset = re.search(r"charset\s*=\s*[\"']?([A-Za-z0-9_-]{1,32})", content_type, re.I)
    meta = re.search(rb"<meta\b[^>]{0,512}\bcharset\s*=\s*[\"']?([A-Za-z0-9_-]{1,32})", data[:8192], re.I)
    charset = charset.group(1) if charset else meta.group(1).decode("ascii") if meta else "utf-8-sig"
    if charset == "utf-8-sig" and data.startswith((b"\xff\xfe", b"\xfe\xff")): charset = "utf-16"
    try:
        codec = codecs.lookup(charset).name
        if codec not in _ENCODINGS: raise LookupError()
        text = data.decode(codec, errors="strict")
    except (LookupError, UnicodeError): raise WebReadError("encoding_unsupported") from None
    kind = content_type.split(";", 1)[0].strip().lower()
    title = ""
    if kind in {"text/html", "application/xhtml+xml"}:
        parser = _PageText(max_chars * 2, budget, inspect_public=inspect_public)
        parser.feed(text); parser.close()
        title = _clean("".join(parser.title))[:256]
        primary = any(part.strip() for part in parser.main)
        text = _clean("".join(parser.main if primary else parser.parts))
        excerpt_proof = parser.public_body[int(primary)]
        public = (inspect_public and not parser.public_blocked and excerpt_proof is not None
                  and excerpt_proof[1] in text[excerpt_proof[0]:max_chars]
                  and not any(_access_gate(value) for value in (title, parser.heading, text[:256])))
    else:
        text = _clean(text)
        public = (inspect_public and not text.lstrip().startswith("<") and not _access_gate(text[:256])
                  and any(char.isalnum() for char in text[:max_chars]))
    if not text: raise WebReadError("empty_text")
    return title, text[:max_chars], len(text) > max_chars, public


def read_webpage(url, *, max_chars=12000, cancelled=lambda: False, inspect_public=False, _opener=None):
    """Return actual public text or a bounded honest failure; injected opener is test-only."""
    budget = None
    status = None
    try:
        if type(max_chars) is not int or not 1 <= max_chars <= MAX_TEXT_CHARS or not callable(cancelled):
            raise WebReadError("arguments_invalid")
        target = _target(url)
        budget = _Budget(cancelled, TIMEOUT_SECONDS)
        opener = _opener or _open
        for redirects in range(MAX_REDIRECTS + 1):
            budget.check()
            connection = response = None
            try:
                connection, response = opener(target, budget)
                status = response.status
                if status in {301, 302, 303, 307, 308}:
                    if redirects == MAX_REDIRECTS: raise WebReadError("redirect_limit")
                    location = response.headers.get("location")
                    if not location or len(response.headers.get_all("location", [])) != 1: raise WebReadError("redirect_invalid")
                    try:
                        next_target = _target(urljoin(target[0], location))
                        if target[1] == "https" and next_target[1] != "https": raise WebReadError("redirect_invalid")
                        target = next_target
                    except WebReadError: raise WebReadError("redirect_invalid") from None
                    continue
                if status in {401, 403, 407}: raise WebReadError("login_required", http_status=status)
                if status != 200: raise WebReadError("http_status", http_status=status)
                content_type = response.headers.get("content-type", "")
                if content_type.split(";", 1)[0].strip().lower() not in {"text/html", "application/xhtml+xml", "text/plain"}:
                    raise WebReadError("content_type_unsupported")
                data = _body(response, budget)
                title, text, truncated, public = _extract(data, content_type, max_chars, budget,
                    inspect_public=(inspect_public is True and not redirects and target[1] == "https"
                                    and _public_headers(response.headers)))
                budget.check()
                return {"success": True, "url": url, "final_url": target[0], "title": title, "text": text,
                    "truncated": truncated, "characters": len(text), "http_status": status, "redirects": redirects,
                    "content_type": content_type[:128], "wire_bytes": budget.wire_bytes, "decoded_bytes": len(data),
                    "byte_measurement_scope": "HTTP response plaintext bytes consumed, not TCP/TLS or process RSS",
                    "contents_untrusted": True, "script_execution": False, "cookies_used": False,
                    **({"_native_citation_body": True} if public else {})}
            finally:
                if response is not None: response.close()
                if connection is not None: connection.close()
    except WebReadError as error:
        code, message = error.code, str(error)
        status = error.http_status or status
    except (OSError, ValueError, http.client.HTTPException, zlib.error) as error:
        suffix = "tls_failed" if isinstance(error, ssl.SSLError) else "timed_out" if isinstance(error, (TimeoutError, socket.timeout)) else "response_invalid" if isinstance(error, http.client.HTTPException) else "connection_failed"
        suffix = budget.reason if budget is not None and budget.reason else suffix
        code, message = "mobile.web_reader." + suffix, _MESSAGES[suffix]
    finally:
        if budget is not None: budget.close()
    return {"success": False, "error_code": code, "message": message, "http_status": status,
        "wire_bytes": budget.wire_bytes if budget is not None else 0,
        "text": "", "contents_untrusted": True, "cookies_used": False, "script_execution": False}
