"""Pinned public-platform extraction through one DNS-pinned, bounded transport."""
from __future__ import annotations

from collections.abc import Mapping
import errno
import http.client
import io
import re
import socket
import ssl
import threading
import zlib
from urllib.parse import parse_qs, urljoin, urlsplit

from mobile_web_reader import WebReadError, _Budget, _public_ip, _resolve, _target, _tls_context

PIN = "2026.10.26"
MAX_METADATA = 4 * 1024 * 1024
MAX_MEDIA = 128 * 1024 * 1024
MAX_REQUESTS = 32
MAX_DNS_ROWS = 64
_MAX_FORMAT_BACKUPS = 32
_INIT_LOCK = threading.Lock()
_RESOURCE_HEADERS = frozenset({"user-agent", "referer", "origin"})
_DOMAINS = {
    "youtube": ("youtube.com", "youtu.be", "googlevideo.com", "ytimg.com", "youtube-nocookie.com"),
    "bilibili": ("bilibili.com", "b23.tv", "bilivideo.com", "bilivideo.cn", "hdslb.com"),
}


class MediaError(ValueError):
    def __init__(self, code, message=None):
        self.code = "mobile.multimedia." + code
        super().__init__(message or self.code)


_NETWORK_FAILURES = {"dns_failed", "dns_busy", "timed_out", "tls_failed", "connection_failed"}
_SECURITY_FAILURES = {"url_invalid", "https_required", "platform_host_denied", "public_address_required", "redirect_invalid"}
_CANCEL_FAILURES = {"cancelled", "cancelled_or_expired"}
_SAFE_FAILURES = _NETWORK_FAILURES | _SECURITY_FAILURES | _CANCEL_FAILURES | {
    "single_media_url_required", "platform_unsupported", "headers_too_large", "request_invalid",
    "source_too_large", "request_limit", "response_invalid", "redirect_limit",
    "compressed_response_unsupported", "platform_http_error", "platform_access_denied", "platform_rate_limited",
    "extractor_request_invalid", "finite_single_media_required", "duration_invalid_or_too_long",
    "extractor_dependency_missing", "extractor_version_mismatch", "platform_extraction_unavailable",
    "media_download_unavailable",
    "subtitles_unavailable", "subtitles_empty", "subtitle_format_invalid", "subtitle_format_unsupported", "subtitles_too_large",
}
_FAILURE_MESSAGES = {
    "dns_failed": "Public media address resolution failed; platform access requirements were not verified.",
    "dns_busy": "Public media address resolution is busy; no platform access conclusion was established.",
    "timed_out": "Public media transport timed out; platform access requirements were not verified.",
    "tls_failed": "Public media TLS verification or handshake failed; no insecure fallback was attempted.",
    "connection_failed": "Public media transport could not complete its connection.",
    "platform_access_denied": "The public media server denied this request; no login or bypass was attempted.",
    "platform_rate_limited": "The public media server rate-limited this request; no bypass was attempted.",
    "platform_extraction_unavailable": "Public media extraction did not complete; the cause was not established. No login requirement was verified.",
    "media_download_unavailable": "Public media download did not complete; the cause was not established.",
}


def _http_failure(status):
    return "platform_access_denied" if status in {401, 403} else "platform_rate_limited" if status == 429 else "platform_http_error"


def _safe_failure(code):
    return MediaError(code, _FAILURE_MESSAGES.get(code))


def media_failure(error, *, fallback="platform_extraction_unavailable"):
    """Recover typed causes through the pinned extractor, never parse its text."""
    fallback = fallback if fallback in _SAFE_FAILURES else "platform_extraction_unavailable"
    try:
        from yt_dlp.networking.exceptions import HTTPError, SSLError, TransportError
        from yt_dlp.utils import DownloadCancelled
    except ImportError:
        HTTPError = SSLError = TransportError = DownloadCancelled = ()
    pending, seen, candidates = [(error, 0)], set(), []
    while pending and len(seen) < 32:
        current, depth = pending.pop()
        if not isinstance(current, BaseException) or id(current) in seen:
            continue
        seen.add(id(current))
        code = None
        if isinstance(current, MediaError):
            suffix = current.code.removeprefix("mobile.multimedia.") if isinstance(current.code, str) else None
            code = suffix if suffix in _SAFE_FAILURES else None
        elif isinstance(current, WebReadError):
            suffix = current.suffix
            code = (_http_failure(current.http_status) if suffix in {"login_required", "http_status"}
                and type(current.http_status) is int else "source_too_large" if suffix == "response_too_large"
                else suffix if suffix in _SAFE_FAILURES else None)
        elif isinstance(current, socket.gaierror):
            code = "dns_failed"
        elif isinstance(current, (ssl.SSLError, SSLError) if SSLError else ssl.SSLError):
            code = "tls_failed"
        elif isinstance(current, TimeoutError):
            code = "timed_out"
        elif DownloadCancelled and isinstance(current, DownloadCancelled):
            code = "cancelled"
        elif HTTPError and isinstance(current, HTTPError):
            code = _http_failure(current.status) if type(current.status) is int else "platform_http_error"
        elif isinstance(current, ConnectionError) or TransportError and isinstance(current, TransportError):
            code = "connection_failed"
        elif isinstance(current, OSError) and current.errno in {
                errno.ECONNABORTED, errno.ECONNREFUSED, errno.ECONNRESET, errno.EHOSTUNREACH,
                errno.ENETDOWN, errno.ENETUNREACH, errno.ENOTCONN, errno.EPIPE}:
            code = "connection_failed"
        elif isinstance(current, http.client.HTTPException):
            code = "response_invalid"
        if code is not None:
            priority = (0 if code in _CANCEL_FAILURES else 1 if code in _SECURITY_FAILURES
                else 2 if code in _NETWORK_FAILURES - {"connection_failed"}
                else 4 if code == "connection_failed" else 9 if code == "platform_extraction_unavailable" else 3)
            candidates.append((priority, -depth, code))
        if depth >= 8:
            continue
        # DownloadError.exc_info and ExtractorError.cause preserve typed causes.
        fields = vars(current)
        info = fields.get("exc_info")
        if isinstance(info, tuple) and len(info) == 3:
            pending.append((info[1], depth + 1))
        pending.append((fields.get("cause"), depth + 1))
        if current.__cause__ is not None:
            pending.append((current.__cause__, depth + 1))
        elif not current.__suppress_context__:
            pending.append((current.__context__, depth + 1))
    return _safe_failure(min(candidates)[2] if candidates else fallback)


def stop_subtitle_fallback(error):
    """Cancellation and security rejection are not a missing subtitle track."""
    return error.code.removeprefix("mobile.multimedia.") in _CANCEL_FAILURES | _SECURITY_FAILURES


def _resource_headers(info, row):
    # process=False leaves shared headers at the video level.
    result = {}
    for item in (info, row):
        headers = item.get("http_headers")
        if isinstance(headers, Mapping):
            for key, value in headers.items():
                if isinstance(key, str) and key.lower() in _RESOURCE_HEADERS:
                    result[key.lower()] = value
    return result


def _bilibili_public_play_info(play_info, checked_reference, record_gap):
    """Keep each DASH track intact; replace only a policy-rejected primary URL."""
    if not isinstance(play_info, dict) or not isinstance(play_info.get("dash"), dict):
        return play_info
    from yt_dlp.utils import traverse_obj

    def track(row):
        if not isinstance(row, dict):
            return row
        primary = traverse_obj(row, "baseUrl", "base_url", "url")
        if checked_reference(primary, "formats"):
            return row
        seen = {primary} if isinstance(primary, str) else set()
        for key in ("backupUrl", "backup_url"):
            backups = row.get(key)
            if not isinstance(backups, list):
                continue
            for candidate in backups[:_MAX_FORMAT_BACKUPS]:
                if isinstance(candidate, str):
                    if candidate in seen:
                        continue
                    seen.add(candidate)
                if checked_reference(candidate, "formats"):
                    result = dict(row)
                    for field in ("baseUrl", "base_url", "url"):
                        if field in row or field == "baseUrl":
                            result[field] = candidate
                    return result
            if len(backups) > _MAX_FORMAT_BACKUPS:
                record_gap("backup_reference_limit", len(backups) - _MAX_FORMAT_BACKUPS)
        return None

    def tracks(rows):
        if not isinstance(rows, list):
            return rows
        if len(rows) > 500:
            record_gap("format_reference_limit", len(rows) - 500)
        return [selected for row in rows[:500] if (selected := track(row)) is not None]

    dash = dict(play_info["dash"])
    for key in ("audio", "video"):
        if key in dash:
            dash[key] = tracks(dash[key])
    for key in ("dolby", "flac"):
        if isinstance(dash.get(key), dict) and "audio" in dash[key]:
            group = dict(dash[key])
            group["audio"] = track(group["audio"]) if isinstance(group["audio"], dict) else tracks(group["audio"])
            dash[key] = group
    return {**play_info, "dash": dash}


def platform_url(url):
    normalized, _, host, _, _ = _target(url)
    if urlsplit(normalized).scheme != "https":
        raise MediaError("https_required")
    if host in {"www.youtube.com", "youtube.com", "m.youtube.com", "youtu.be"}:
        path = urlsplit(normalized).path
        video = path.strip("/") if host == "youtu.be" else (
            parse_qs(urlsplit(normalized).query).get("v", [""])[0] if path == "/watch" else
            path.split("/")[2] if path.startswith(("/shorts/", "/live/", "/embed/")) and len(path.split("/")) == 3 else "")
        if re.fullmatch(r"[a-zA-Z0-9_-]{11}", video or "") is None:
            raise MediaError("single_media_url_required")
        return "youtube", "https://www.youtube.com/watch?v=" + video
    if host in {"www.bilibili.com", "bilibili.com", "m.bilibili.com"}:
        match = re.fullmatch(r"/video/(BV[a-zA-Z0-9]{10}|av[0-9]{1,15})/?", urlsplit(normalized).path)
        if match is None:
            raise MediaError("single_media_url_required")
        page = parse_qs(urlsplit(normalized).query).get("p", ["1"])[0]
        if not page.isdigit() or not 1 <= int(page) <= 1000:
            raise MediaError("single_media_url_required")
        return "bilibili", "https://www.bilibili.com/video/" + match[1] + "?p=" + str(int(page))
    if host == "b23.tv" and re.fullmatch(r"/[A-Za-z0-9]{1,32}/?", urlsplit(normalized).path):
        return "bilibili", normalized
    raise MediaError("platform_unsupported")


class _HeaderReader:
    def __init__(self, stream, budget):
        self.stream, self.budget, self.count, self.header = stream, budget, 0, True

    def readline(self, size=-1):
        self.budget.check()
        data = self.stream.readline(min(size, 32769 - self.count) if size >= 0 else 32769 - self.count)
        self.count += len(data)
        if self.count > 32768:
            raise MediaError("headers_too_large")
        return data

    def __getattr__(self, name):
        return getattr(self.stream, name)


class PublicMediaTransport:
    """No proxies/cookies/ambient DNS reconnect; all redirects repeat host+IP checks."""
    def __init__(self, platform, cancelled, *, seconds=90, max_total=MAX_MEDIA + 16 * MAX_METADATA):
        self.platform, self.cancelled = platform, cancelled
        self.budget = _Budget(cancelled, seconds)
        self.requests, self.total, self.max_total = 0, 0, max_total
        self.decoded_total = 0

    def close(self):
        self.budget.close()

    def _checked(self, url):
        target = _target(url)
        if target[1] != "https" or not any(target[2] == d or target[2].endswith("." + d) for d in _DOMAINS[self.platform]):
            raise MediaError("platform_host_denied")
        return target

    def fetch(self, url, *, data=None, headers=None, limit=MAX_METADATA, output=None):
        if data is not None and (not isinstance(data, bytes) or len(data) > 65536):
            raise MediaError("request_invalid")
        method = "POST" if data is not None else "GET"
        for redirects in range(5):
            self.budget.check()
            if self.total > self.max_total or self.decoded_total > self.max_total:
                raise MediaError("source_too_large")
            self.requests += 1
            if self.requests > MAX_REQUESTS:
                raise MediaError("request_limit")
            target = self._checked(url)
            # Public video CDNs can return more than 16 addresses. Validate all
            # bounded records before pinning one; never drop a private tail.
            family, address = _resolve(target[2], target[3], self.budget, max_rows=MAX_DNS_ROWS)[0]
            raw = socket.socket(family, socket.SOCK_STREAM)
            connection = response = None
            self.budget.bind(raw)
            try:
                raw.settimeout(min(8, self.budget.remaining()))
                raw.connect(address)
                if str(_public_ip(raw.getpeername()[0])) != address[0]:
                    raise MediaError("public_address_required")
                raw = _tls_context().wrap_socket(raw, server_hostname=target[2])
                self.budget.bind(raw)
                raw.settimeout(min(15, self.budget.remaining()))
                stream_holder = []

                class SocketView:
                    def makefile(self, *args, **kwargs):
                        reader = _HeaderReader(raw.makefile(*args, **kwargs), self_budget)
                        stream_holder.append(reader)
                        return reader

                self_budget = self.budget
                view = SocketView()

                class Response(http.client.HTTPResponse):
                    def __init__(self, _sock, *args, **kwargs):
                        super().__init__(view, *args, **kwargs)

                    def begin(self):
                        super().begin()
                        stream_holder[0].header = False

                connection = http.client.HTTPConnection(target[2], target[3])
                connection.sock, connection.response_class = raw, Response
                safe_headers = {"Host": target[2], "User-Agent": "Mozilla/5.0 Yichen-Media-Reader/1.0",
                    "Accept-Encoding": "identity", "Connection": "close"}
                for key, value in (headers or {}).items():
                    if key.lower() in {"user-agent", "accept", "content-type", "origin", "referer", "range",
                            "x-youtube-client-name", "x-youtube-client-version", "x-origin"}:
                        if not isinstance(value, str) or len(value) > 4096 or any(
                                ord(c) < 32 or ord(c) == 127 or ord(c) > 255 for c in value):
                            raise MediaError("request_invalid")
                        safe_headers[key.lower().title()] = value
                connection.request(method, target[4], body=data, headers=safe_headers)
                response = connection.getresponse()
                for key in ("content-type", "content-length", "content-encoding", "location", "transfer-encoding"):
                    if len(response.headers.get_all(key, [])) > 1:
                        raise MediaError("response_invalid")
                if response.status in {301, 302, 303, 307, 308}:
                    if redirects == 4 or not response.headers.get("location"):
                        raise MediaError("redirect_limit")
                    url = urljoin(target[0], response.headers["location"])
                    if response.status == 303:
                        method, data = "GET", None
                    continue
                encoding = response.headers.get("content-encoding", "identity").strip().lower()
                if encoding not in {"identity", "gzip", "deflate"} or output is not None and encoding != "identity":
                    raise MediaError("compressed_response_unsupported")
                length = response.headers.get("content-length")
                if length is not None and (not re.fullmatch(r"[0-9]{1,10}", length.strip()) or int(length) > limit):
                    raise MediaError("source_too_large")
                transfer = response.headers.get("transfer-encoding")
                if transfer is not None and (transfer.strip().lower() != "chunked" or length is not None):
                    raise MediaError("response_invalid")
                if response.status not in {200, 206}:
                    raise _safe_failure(_http_failure(response.status))
                sink = output if output is not None else io.BytesIO()
                decoder = None if encoding == "identity" else zlib.decompressobj(
                    16 + zlib.MAX_WBITS if encoding == "gzip" else zlib.MAX_WBITS)
                size, decoded_size = 0, 0
                while True:
                    self.budget.check()
                    remaining = min(limit - size, self.max_total - self.total)
                    if decoder is None:
                        remaining = min(remaining, self.max_total - self.decoded_total)
                    if remaining < 0:
                        raise MediaError("source_too_large")
                    try:
                        reader = response.read if output is not None else response.read1
                        chunk = reader(min(65536 if output is not None else 16384, remaining + 1))
                    except http.client.IncompleteRead as error:
                        self.total += len(error.partial)
                        self.budget.check()
                        raise MediaError("response_invalid") from None
                    except OSError:
                        self.budget.check()
                        raise
                    self.budget.check()
                    if not chunk:
                        break
                    size += len(chunk)
                    self.total += len(chunk)
                    if size > limit or self.total > self.max_total:
                        raise MediaError("source_too_large")
                    remaining = min(limit - decoded_size, self.max_total - self.decoded_total)
                    try:
                        decoded = chunk if decoder is None else decoder.decompress(chunk, remaining + 1)
                    except zlib.error:
                        raise MediaError("response_invalid") from None
                    self.budget.check()
                    decoded_size += len(decoded)
                    self.decoded_total += len(decoded)
                    if decoded_size > limit or self.decoded_total > self.max_total or decoder is not None and decoder.unconsumed_tail:
                        raise MediaError("source_too_large")
                    if decoder is not None and decoder.unused_data:
                        raise MediaError("response_invalid")
                    sink.write(decoded)
                if length is not None and size != int(length):
                    raise MediaError("response_invalid")
                if decoder is not None and not decoder.eof:
                    raise MediaError("response_invalid")
                self.budget.check()
                result_headers = dict(response.headers)
                if output is None:
                    # The extractor receives a decoded, dechunked BytesIO, not
                    # the original HTTP wire representation.
                    result_headers = {key: value for key, value in result_headers.items()
                        if key.lower() not in {"content-encoding", "content-length", "transfer-encoding"}}
                    result_headers["Content-Length"] = str(decoded_size)
                return {"url": target[0], "headers": result_headers, "status": response.status,
                    "size": size, "decoded_size": decoded_size,
                    "body": None if output is not None else sink.getvalue()}
            finally:
                if response is not None:
                    response.close()
                if connection is not None:
                    connection.close()
                raw.close()
        raise MediaError("redirect_limit")


def extract_public(url, cancelled):
    try:
        platform, url = platform_url(url)
    except (MediaError, WebReadError) as error:
        raise media_failure(error) from None
    try:
        from yt_dlp import YoutubeDL
        from yt_dlp.globals import all_plugins_loaded, plugin_dirs
        from yt_dlp.networking import Request, Response
        from yt_dlp.version import __version__
    except ImportError:
        raise MediaError("extractor_dependency_missing") from None
    if __version__ != PIN:
        raise MediaError("extractor_version_mismatch")
    transport = PublicMediaTransport(platform, cancelled)
    reference_gaps = {"formats": {}, "subtitles": {}}

    def record_format_gap(code, count):
        reference_gaps["formats"][code] = reference_gaps["formats"].get(code, 0) + count

    def checked_reference(value, kind):
        transport.budget.check()
        try:
            transport._checked(value)
            return True
        except (MediaError, WebReadError) as error:
            failure = media_failure(error)
            code = failure.code.removeprefix("mobile.multimedia.")
            if code not in _SECURITY_FAILURES:
                raise failure from None
            reference_gaps[kind][code] = reference_gaps[kind].get(code, 0) + 1
            return False

    class Log:
        def debug(self, *_args, **_kwargs): pass
        def warning(self, *_args, **_kwargs): pass
        def error(self, *_args, **_kwargs): pass

    class Extractor(YoutubeDL):
        def urlopen(self, request):
            if not isinstance(request, Request):
                raise MediaError("extractor_request_invalid")
            result = transport.fetch(request.url, data=request.data, headers=dict(request.headers))
            return Response(io.BytesIO(result["body"]), result["url"], result["headers"], status=result["status"])

    try:
        with _INIT_LOCK:
            # This Android-owned dependency has no other user: no plugin search or
            # import is allowed, including current-directory and home directories.
            plugin_dirs.value = []
            all_plugins_loaded.value = True
            extractor = Extractor({"quiet": True, "logger": Log(), "no_warnings": True,
                "noplaylist": True, "cachedir": False, "cookiefile": None, "cookiesfrombrowser": None,
                "usenetrc": False, "proxy": "", "js_runtimes": {}, "remote_components": [],
                "skip_download": True, "extract_flat": False, "ignore_no_formats_error": True,
                "extractor_retries": 0, "retries": 0, "no_check_formats": True,
                "writesubtitles": False, "writeautomaticsub": False, "listsubtitles": True}, auto_init=False)
        if platform == "youtube":
            from yt_dlp.extractor.youtube import YoutubeIE
            extractor.add_info_extractor(YoutubeIE())
            key = YoutubeIE.ie_key()
        else:
            from yt_dlp.extractor.bilibili import BiliBiliIE

            class PublicBiliBiliIE(BiliBiliIE):
                IE_NAME = BiliBiliIE.IE_NAME

                @classmethod
                def ie_key(cls):
                    return BiliBiliIE.ie_key()

                def extract_formats(self, play_info):
                    selected = _bilibili_public_play_info(play_info, checked_reference, record_format_gap)
                    return super().extract_formats(selected)

            if urlsplit(url).hostname == "b23.tv":
                url = transport.fetch(url, limit=MAX_METADATA)["url"]
                _, url = platform_url(url)
            extractor.add_info_extractor(PublicBiliBiliIE())
            key = BiliBiliIE.ie_key()
        with extractor:
            info = extractor.extract_info(url, download=False, process=False, ie_key=key)
        if (not isinstance(info, dict) or info.get("_type", "video") != "video" or info.get("is_live")
                or info.get("live_status") in {"is_live", "is_upcoming"}):
            raise MediaError("finite_single_media_required")
        duration = info.get("duration")
        if type(duration) not in {int, float} or not 0 < duration <= 12 * 3600:
            raise MediaError("duration_invalid_or_too_long")
        subtitles = []
        for automatic, group in ((False, info.get("subtitles", {})), (True, info.get("automatic_captions", {}))):
            if not isinstance(group, dict):
                continue
            for language, rows in list(group.items())[:100]:
                for row in (rows if isinstance(rows, list) else [])[:20]:
                    if not isinstance(row, dict) or row.get("ext") not in {"json3", "vtt", "srt", "json"}:
                        continue
                    if row.get("url"):
                        if not checked_reference(row["url"], "subtitles"):
                            continue
                        subtitles.append({"language": str(language)[:40], "automatic": automatic,
                            "ext": row["ext"], "url": row["url"], "headers": _resource_headers(info, row)})
                    elif isinstance(row.get("data"), str) and len(row["data"].encode("utf-8")) <= 2 * 1024 * 1024:
                        subtitles.append({"language": str(language)[:40], "automatic": automatic,
                            "ext": row["ext"], "data": row["data"]})
        formats = []
        for row in (info.get("formats") or [])[:500]:
            if (not isinstance(row, dict) or row.get("protocol") not in {"https", "http", None}
                    or row.get("has_drm") or row.get("fragments") or not row.get("url")
                    or row.get("ext") not in {"m4a", "mp4", "webm", "mp3", "ogg"}):
                continue
            if not checked_reference(row["url"], "formats"):
                continue
            formats.append({"url": row["url"], "ext": row["ext"], "audio": row.get("acodec") not in {None, "none"},
                "video": row.get("vcodec") not in {None, "none"}, "height": row.get("height") or 0,
                "bitrate": row.get("tbr") or 0, "headers": _resource_headers(info, row)})
        return {"platform": platform, "url": url, "title": str(info.get("title") or "Media")[:300],
            "duration_ms": round(duration * 1000), "subtitles": subtitles[:100], "formats": formats,
            "extraction_limits": ["public_only", "no_external_js", "no_cookies", "no_drm", "direct_formats_only"],
            "resource_reference_gaps": {kind: counts for kind, counts in reference_gaps.items() if counts},
            "missing_formats_reason": None if formats else "no_supported_public_direct_format"}
    except Exception as error:
        raise media_failure(error) from None
    finally:
        transport.close()
