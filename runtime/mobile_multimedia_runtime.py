"""Deterministic finite media materials; no new model, Run, notes or scheduler."""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
import json
import math
from pathlib import Path
import re
import shutil
import threading
import time
from uuid import uuid4

from defusedxml import ElementTree
from mobile_multimedia_platform import (
    MediaError, PublicMediaTransport, MAX_MEDIA, extract_public, media_failure, stop_subtitle_fallback,
)

TTL_SECONDS = 600
MAX_SOURCES = 16
MAX_MATERIALS = 5000
MAX_TEXT = 2 * 1024 * 1024
MAX_PREPARE_MS = 300000
MAX_ATTACHMENT_BYTES = 256 * 1024 * 1024
SEGMENT_MS = 60000
_SOURCE = re.compile(r"media_[0-9a-f]{32}")
_UPLOAD = re.compile(r"uploads/[0-9a-f]{32}\.[a-z0-9]{1,10}")


def _check(cancelled):
    if cancelled():
        raise MediaError("cancelled_or_expired")


def _finite(value):
    return type(value) in {int, float} and math.isfinite(value)


def subtitle_rows(content, extension, duration_ms):
    if not isinstance(content, bytes) or len(content) > MAX_TEXT:
        raise MediaError("subtitles_too_large")
    text = content.decode("utf-8-sig", errors="strict")
    rows = []
    if extension in {"json", "json3"}:
        data = json.loads(text)
        if extension == "json3":
            for row in data.get("events", [])[:MAX_MATERIALS + 1]:
                start, length = row.get("tStartMs"), row.get("dDurationMs")
                parts = row.get("segs", [])
                if not isinstance(parts, list) or len(parts) > 1000:
                    raise MediaError("subtitle_format_invalid")
                value = "".join(part.get("utf8", "") for part in parts if isinstance(part, dict))
                if value.strip() and _finite(start) and _finite(length):
                    rows.append((start, start + length, value))
        else:
            for row in data.get("body", [])[:MAX_MATERIALS + 1]:
                if _finite(row.get("from")) and _finite(row.get("to")):
                    rows.append((row["from"] * 1000, row["to"] * 1000, row.get("content", "")))
    elif extension in {"vtt", "srt"}:
        def stamp(value):
            parts = value.replace(",", ".").split(":")
            if len(parts) not in {2, 3} or any(not re.fullmatch(r"\d{1,6}(?:\.\d{1,3})?", p) for p in parts):
                raise MediaError("subtitle_format_invalid")
            return round(sum(float(p) * (60 ** i) for i, p in enumerate(reversed(parts))) * 1000)
        lines = text.splitlines()
        index = 0
        while index < len(lines):
            if " --> " not in lines[index]:
                index += 1
                continue
            start, end = lines[index].split(" --> ", 1)
            index += 1
            body = []
            while index < len(lines) and lines[index].strip():
                body.append(lines[index])
                index += 1
            rows.append((stamp(start.strip()), stamp(end.strip().split()[0]), "\n".join(body)))
    elif extension == "xml":
        document = ElementTree.fromstring(content)
        for row in list(document)[:MAX_MATERIALS + 1]:
            start, length = row.get("start"), row.get("dur")
            if start is not None and length is not None:
                rows.append((float(start) * 1000, (float(start) + float(length)) * 1000, "".join(row.itertext())))
    else:
        raise MediaError("subtitle_format_unsupported")
    result = []
    for start, end, value in rows:
        if (not _finite(start) or not _finite(end) or not 0 <= start < end <= duration_ms + 30000
                or not isinstance(value, str) or len(value.encode("utf-8")) > 32768):
            raise MediaError("subtitle_format_invalid")
        if value.strip():
            result.append({"kind": "subtitle", "start_ms": round(start), "end_ms": min(round(end), duration_ms),
                "timing": "subtitle_cue", "text": value.strip()})
    if len(result) > MAX_MATERIALS or sum(len(row["text"].encode("utf-8")) for row in result) > MAX_TEXT:
        raise MediaError("subtitles_too_large")
    return result


class NativeMedia:
    def __init__(self, owner):
        self.owner = owner

    def invoke(self, operation, payload, context, cancelled):
        port = getattr(self.owner.device_read_port, "documents_port", None)
        method = getattr(port, "mediaCallJson", None)
        if not callable(method):
            raise MediaError("native_decoder_unavailable")
        signal = port.newMediaCancellation()
        done = threading.Event()

        def watch():
            while not done.wait(.05):
                if cancelled():
                    signal.cancel()
                    return

        watcher = threading.Thread(target=watch, daemon=True, name="android-media-cancel")
        watcher.start()
        try:
            _check(cancelled)
            scope = self.owner.formal_host.scope
            raw = str(method(scope.auth_session_id, scope.auth_generation, str(context.run_id), operation,
                json.dumps(payload, ensure_ascii=False, allow_nan=False), signal))
            if len(raw.encode("utf-8")) > 65536:
                raise MediaError("native_result_invalid")
            value = json.loads(raw)
            if not isinstance(value, dict) or value.get("ok") is not True:
                code = value.get("error_code", "native_decode_failed") if isinstance(value, dict) else "native_result_invalid"
                raise MediaError(code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,80}", code) else "native_result_invalid")
            _check(cancelled)
            return value["data"]
        finally:
            done.set()
            watcher.join(timeout=.2)


class MobileMultimediaRuntime:
    def __init__(self, owner, files, *, native=None, extractor=extract_public, clock=time.time, monotonic=time.monotonic):
        self.owner, self.files, self.clock, self.monotonic = owner, files, clock, monotonic
        self.native = native or NativeMedia(owner)
        self.extractor = extractor
        self.root = Path(owner.root).resolve()
        self.cache = self.root / "cache" / "multimedia"
        self.cache.mkdir(parents=True, exist_ok=True)
        if self.cache.is_symlink() or self.cache.resolve() != self.cache:
            raise MediaError("cache_scope_invalid")
        self._lock = threading.RLock()
        self._timer = None
        self._closed = False
        self.entries = {}
        self.maintenance()

    def _expired(self, entry):
        return (self.clock() >= entry["expires_at"] or self.clock() < entry["created_at"]
            or self.monotonic() >= entry["monotonic_deadline"])

    def _arm_timer(self):
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self._closed or not self.entries:
            return
        remaining = min(entry["monotonic_deadline"] for entry in self.entries.values()) - self.monotonic()
        delay = max(.01, remaining) if remaining > 0 else 5.0
        self._timer = threading.Timer(delay, self._expiry_tick)
        self._timer.daemon = True
        self._timer.name = "android-media-owned-cache-expiry"
        self._timer.start()

    def _expiry_tick(self):
        # One next-deadline cache timer, not a model/task scheduler or wake alarm.
        with self._lock:
            if not self._closed:
                self.maintenance()

    def maintenance(self):
        # This only removes our opaque entry directories, never source paths.
        with self._lock:
            try:
                for folder in list(self.cache.iterdir())[:128]:
                    if not _SOURCE.fullmatch(folder.name) or folder.is_symlink() or not folder.is_dir():
                        continue
                    entry = self.entries.get(folder.name)
                    if entry is None or self._expired(entry):
                        try:
                            shutil.rmtree(folder)
                        except FileNotFoundError:
                            pass
                        except OSError:
                            # Logical expiry still refuses reads; a private-file
                            # cleanup error cannot kill other entries' timer.
                            continue
                        self.entries.pop(folder.name, None)
            finally:
                self._arm_timer()

    def _binding(self, context):
        host = self.owner.formal_host
        return (host.scope, str(context.run_id), context.runtime_generation,
            host.governance.status()["governance_revision"], context.root_event.session.session_id)

    def _entry(self, source_ref, context):
        with self._lock:
            entry = self.entries.get(source_ref)
        if entry is None or self._expired(entry):
            self.maintenance()
            raise MediaError("source_expired_or_unknown")
        if self._binding(context) != entry["binding"]:
            raise MediaError("source_scope_changed")
        source = entry.get("source_path")
        if entry["kind"] == "attachment" and source:
            cache = getattr(self.owner, "media_payload_cache", None)
            if cache is not None:
                cache.require_available(entry["original_path"])
            file = Path(source)
            if file.is_symlink() or not file.is_file() or file.stat().st_size != entry["size_bytes"]:
                raise MediaError("attachment_source_changed")
        return entry

    def require_source_grant(self, entry, context, cancelled):
        """Potential SAF I/O belongs outside the identity authorization lock."""
        deadline = time.monotonic() + 20
        check = lambda: cancelled() or self._expired(entry) or time.monotonic() >= deadline
        if entry.get("authorized_workfolder"):
            binding, relative = entry["authorized_workfolder"]
            current = self.files._call("describe", {"binding_id": binding, "path": relative}, cancelled=check)
            if current != entry["authorized_description"]:
                raise MediaError("authorized_source_changed_or_revoked")
        elif entry.get("authorized_resource_ref"):
            self.native.invoke("validate_source", {"source": "authorized_resource",
                "source_resource_ref": entry["authorized_resource_ref"]}, context, check)
        _check(check)

    @contextmanager
    def native_source(self, entry, role, context, check):
        if entry.get("authorized_workfolder"):
            authorization = getattr(self.files, "authorized_context", None)
            with (authorization(context) if callable(authorization) else nullcontext()), self.files._source(
                    *entry["authorized_workfolder"], check, cancellable_open=True) as (stream, unchanged):
                yield {"source": "authorized_fd", "source_fd": stream.fileno()}
                if not unchanged():
                    raise MediaError("authorized_source_changed_or_revoked")
        elif entry.get("authorized_resource_ref"):
            yield {"source": "authorized_resource", "source_resource_ref": entry["authorized_resource_ref"]}
        else:
            yield {"source": self._media_file(entry, role, context, check)}

    def _cancel(self, entry, context, cancelled):
        def check():
            return cancelled() or self._expired(entry)
        return check

    def _new(self, context, kind):
        with self._lock:
            self.maintenance()
            if self._closed or len(self.entries) >= MAX_SOURCES:
                raise MediaError("source_capacity_or_closed")
            token = "media_" + uuid4().hex
            folder = self.cache / token
            folder.mkdir(mode=0o700)
            now = self.clock()
            entry = {"source_ref": token, "binding": self._binding(context), "kind": kind, "folder": folder,
                "created_at": now, "expires_at": now + TTL_SECONDS,
                "monotonic_deadline": self.monotonic() + TTL_SECONDS, "materials": [], "coverage": [],
                "subtitles_loaded": False, "subtitle_failure": None, "next_material": 0}
            self.entries[token] = entry
            self._arm_timer()
            return entry

    def _public(self, entry):
        return {"source_ref": entry["source_ref"], "source_kind": entry["kind"], "title": entry["title"],
            "duration_ms": entry["duration_ms"], "has_audio": entry["has_audio"], "has_video": entry["has_video"],
            "subtitle_tracks": [{k: row[k] for k in ("language", "automatic", "ext")} for row in entry.get("subtitles", [])],
            "created_at": entry["created_at"], "expires_at": entry["expires_at"], "reads_extend_expiry": False,
            "expiry_scope": "working_materials_and_downloads_not_user_source", "source_deleted": False,
            "material_count": len(entry["materials"]), "coverage": list(entry["coverage"][-4:]),
            "coverage_history_complete": len(entry["coverage"]) <= 4,
            "platform_limits": entry.get("extraction_limits", []), "missing_formats_reason": entry.get("missing_formats_reason"),
            "resource_reference_gaps": entry.get("resource_reference_gaps", {})}

    def inspect(self, arguments, context, cancelled):
        if "source_ref" in arguments:
            entry = self._entry(arguments["source_ref"], context)
            self.require_source_grant(entry, context, cancelled)
            return self._public(entry)
        if ("url" in arguments) == ("path" in arguments):
            raise MediaError("one_source_required")
        entry = self._new(context, "url" if "url" in arguments else "attachment")
        check = self._cancel(entry, context, cancelled)
        try:
            if "url" in arguments:
                info = self.extractor(arguments["url"], check)
                entry.update(info)
                entry.update(has_audio=any(f["audio"] for f in info["formats"]),
                    has_video=any(f["video"] for f in info["formats"]))
            else:
                path = arguments["path"]
                if _UPLOAD.fullmatch(path):
                    # Only typed, admitted attachment hints from this Run grant a
                    # private upload. A user/model string is not a capability.
                    from mobile_media_payload_cache import _native_references
                    record = self.owner.formal_host.trusted_run(str(context.run_id), read_only=True)
                    known = {r["path"]: r for event in (record.root_event, *record.interaction_events)
                        for r in _native_references(event, self.root)}
                    reference = known.get(path)
                    if reference is None:
                        raise MediaError("task_attachment_required")
                    source = self.root / "documents" / path
                    if source.is_symlink() or source.resolve().parent != (self.root / "documents" / "uploads").resolve():
                        raise MediaError("source_scope_invalid")
                    cache = getattr(self.owner, "media_payload_cache", None)
                    if cache is not None:
                        cache.require_available(path)
                    if not source.is_file() or source.stat().st_size != reference["size_bytes"] or source.stat().st_size > MAX_ATTACHMENT_BYTES:
                        raise MediaError("source_too_large_or_changed")
                    entry.update(source_path=str(source), original_path=path, size_bytes=reference["size_bytes"])
                elif path.startswith("workfolder:"):
                    qualified = self.files._split(path)
                    if qualified is None or not qualified[1]:
                        raise MediaError("authorized_file_required")
                    entry.update(kind="authorized_file")
                    entry["authorized_workfolder"] = qualified
                    entry["authorized_description"] = self.files._call("describe", {"binding_id": qualified[0], "path": qualified[1]}, cancelled=check)
                elif re.fullmatch(r"android-resource-[0-9a-f]{32}", path):
                    entry.update(kind="authorized_file")
                    entry["authorized_resource_ref"] = path
                else:
                    raise MediaError("authorized_media_reference_required")
                with self.native_source(entry, "audio", context, check) as source:
                    probe = self.native.invoke("probe", source, context, check)
                if type(probe.get("duration_ms")) is not int or not 0 < probe["duration_ms"] <= 12 * 3600 * 1000:
                    raise MediaError("duration_invalid_or_too_long")
                entry.update(probe, title=Path(path).name[:300], subtitles=[])
            _check(check)
            return self._public(entry)
        except BaseException:
            with self._lock:
                self.entries.pop(entry["source_ref"], None)
                shutil.rmtree(entry["folder"], ignore_errors=True)
                self._arm_timer()
            raise

    def _material(self, entry, row):
        if len(entry["materials"]) >= MAX_MATERIALS:
            raise MediaError("material_limit")
        entry["next_material"] += 1
        row = {"material_id": "m" + str(entry["next_material"]).zfill(6), **row}
        entry["materials"].append(row)

    def _media_file(self, entry, role, context, check):
        if entry.get("source_path"):
            return entry["source_path"]
        key = role + "_path"
        if entry.get(key):
            return entry[key]
        rows = [row for row in entry["formats"] if row[role]]
        if role == "video":
            rows = [row for row in rows if 0 < row["height"] <= 720]
        rows.sort(key=lambda row: (row["video"] if role == "audio" else row["height"], row["bitrate"]))
        if not rows:
            raise MediaError("public_" + role + "_format_unavailable",
                "No supported public " + role + " format is available; no platform access requirement was established.")
        row = rows[0]
        target = entry["folder"] / (role + "." + row["ext"])
        fetcher = PublicMediaTransport(entry["platform"], check, seconds=120, max_total=MAX_MEDIA)
        try:
            with target.open("xb") as output:
                fetcher.fetch(row["url"], headers=row["headers"], limit=MAX_MEDIA, output=output)
            _check(check)
            entry[key] = str(target)
            return str(target)
        except Exception as error:
            target.unlink(missing_ok=True)
            raise media_failure(error, fallback="media_download_unavailable") from None
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        finally:
            fetcher.close()

    def _load_subtitles(self, entry, check, language):
        if entry["subtitles_loaded"]:
            failure = entry["subtitle_failure"]
            if failure:
                error = media_failure(MediaError(failure.removeprefix("mobile.multimedia.")), fallback="subtitles_unavailable")
                if stop_subtitle_fallback(error):
                    raise error
            return
        entry["subtitles_loaded"] = True
        rows = list(entry.get("subtitles", []))
        rows.sort(key=lambda row: (row["language"] != language if language else not row["language"].startswith("zh"),
            row["automatic"], {"json3": 0, "json": 1, "vtt": 2, "srt": 3}.get(row["ext"], 4)))
        if not rows:
            return
        row = rows[0]
        fetcher = None
        try:
            if "data" in row:
                content = row["data"].encode("utf-8")
            else:
                fetcher = PublicMediaTransport(entry["platform"], check, seconds=45)
                content = fetcher.fetch(row["url"], headers=row.get("headers"), limit=MAX_TEXT)["body"]
            parsed = subtitle_rows(content, row["ext"], entry["duration_ms"])
            if not parsed:
                raise MediaError("subtitles_empty")
            entry["subtitle_rows"] = [{**item, "language": row["language"], "automatic": row["automatic"]} for item in parsed]
        except Exception as error:
            _check(check)
            failure = media_failure(error, fallback="subtitles_unavailable")
            entry["subtitle_failure"] = failure.code
            if stop_subtitle_fallback(failure):
                raise failure from None
        finally:
            if fetcher is not None:
                fetcher.close()

    def prepare(self, arguments, context, cancelled):
        entry = self._entry(arguments["source_ref"], context)
        self.require_source_grant(entry, context, cancelled)
        if len(entry["coverage"]) >= 128:
            raise MediaError("preparation_batch_limit")
        check = self._cancel(entry, context, cancelled)
        start = arguments.get("start_ms", 0)
        end = arguments.get("end_ms", min(start + MAX_PREPARE_MS, entry["duration_ms"]))
        if not 0 <= start < end <= entry["duration_ms"] or end - start > MAX_PREPARE_MS:
            raise MediaError("prepare_range_invalid")
        mode = arguments.get("mode", "auto")
        frames = arguments.get("frame_times_ms", [])
        if any(not start <= moment < end for moment in frames):
            raise MediaError("frame_outside_range")
        if frames and not entry["has_video"]:
            raise MediaError("video_unavailable")
        if mode in {"auto", "subtitles"}:
            self._load_subtitles(entry, check, arguments.get("language"))
        before = len(entry["materials"])
        selected = [row for row in entry.get("subtitle_rows", []) if row["start_ms"] < end and row["end_ms"] > start]
        coverage = []
        if mode in {"auto", "subtitles"} and selected:
            for row in selected:
                coverage.append({"start_ms": row["start_ms"], "end_ms": row["end_ms"], "evidence": "subtitle_cue"})
                if not any(
                        all(old.get(k) == row.get(k) for k in ("kind", "start_ms", "end_ms", "text")) for old in entry["materials"]):
                    self._material(entry, row)
        elif mode == "subtitles":
            failure = entry["subtitle_failure"]
            if failure:
                raise media_failure(MediaError(failure.removeprefix("mobile.multimedia.")), fallback="subtitles_unavailable")
            raise MediaError("subtitles_unavailable", "No public subtitle track is available.")
        elif mode != "frames":
            from mobile_speech import BUILTIN_SPEECH_CHANNEL_ID, BUILTIN_SPEECH_MODELS
            for left in range(start, end, SEGMENT_MS):
                right = min(left + SEGMENT_MS, end)
                cached = next((row for row in entry["materials"] if row["kind"] == "stt"
                    and row.get("requested_start_ms") == left and row.get("requested_end_ms") == right), None)
                if cached is not None:
                    coverage.append({"start_ms": cached["start_ms"], "end_ms": cached["end_ms"],
                        "evidence": "stt_segment", "empty_transcript": cached["empty_transcript"]})
                    continue
                target = entry["folder"] / ("segment-" + uuid4().hex + ".wav")
                try:
                    with self.native_source(entry, "audio", context, check) as source:
                        receipt = self.native.invoke("audio_segment", {**source, "target": str(target),
                            "start_ms": left, "end_ms": right}, context, check)
                    actual_start, actual_end = receipt.get("start_ms"), receipt.get("end_ms")
                    if (type(actual_start) is not int or type(actual_end) is not int
                            or not left <= actual_start < actual_end <= right):
                        raise MediaError("native_segment_invalid")
                    _check(check)
                    text = self.owner.app.speech.transcribe_file(target,
                        channel_id=BUILTIN_SPEECH_CHANNEL_ID, model_id=BUILTIN_SPEECH_MODELS["stt"],
                        trusted_inside_data_root=True, cancellation_check=check)
                    _check(check)
                    if len(text.encode("utf-8")) > 32768:
                        raise MediaError("transcript_too_large")
                    self._material(entry, {"kind": "stt", "start_ms": actual_start, "end_ms": actual_end,
                        "requested_start_ms": left, "requested_end_ms": right,
                        "timing": "segment_range", "text": text, "empty_transcript": not bool(text.strip()),
                        "model": BUILTIN_SPEECH_MODELS["stt"]})
                    coverage.append({"start_ms": actual_start, "end_ms": actual_end,
                        "evidence": "stt_segment", "empty_transcript": not bool(text.strip())})
                finally:
                    target.unlink(missing_ok=True)
        if frames:
            for moment in frames:
                if any(row["kind"] == "frame" and row["requested_ms"] == moment for row in entry["materials"]):
                    continue
                target = entry["folder"] / ("frame-" + uuid4().hex + ".jpg")
                with self.native_source(entry, "video", context, check) as source:
                    receipt = self.native.invoke("frame", {**source, "target": str(target), "time_ms": moment}, context, check)
                actual = receipt.get("time_ms")
                if type(actual) is not int or not 0 <= actual <= entry["duration_ms"] or not target.is_file() or target.stat().st_size > 256 * 1024:
                    target.unlink(missing_ok=True)
                    raise MediaError("native_frame_invalid")
                self._material(entry, {"kind": "frame", "start_ms": actual, "end_ms": actual,
                    "requested_ms": moment, "timing": "nearest_sync_sample_reference", "exact_frame_pts_verified": False,
                    "image_path": str(target),
                    "width": receipt["width"], "height": receipt["height"]})
        _check(check)
        entry["coverage"].append({"start_ms": start, "end_ms": end, "mode": mode,
            "evidence_ranges": coverage[:16], "evidence_range_count": len(coverage),
            "evidence_ranges_complete": len(coverage) <= 16, "all_coordinates_in_material_pages": True,
            "complete_speech_coverage_verified": False,
            "subtitle_gaps_mean": "no_cue_not_proof_of_no_speech", "new_materials": len(entry["materials"]) - before,
            "frame_times_ms": frames})
        return {**self._public(entry), "prepared_range": {"start_ms": start, "end_ms": end},
            "next_start_ms": end if end < entry["duration_ms"] else None,
            "subtitle_failure": entry["subtitle_failure"], "contents_read_by_model": False,
            "range_is_not_full_listening_proof": True}

    def read(self, arguments, context, cancelled):
        entry = self._entry(arguments["source_ref"], context)
        self.require_source_grant(entry, context, cancelled)
        check = self._cancel(entry, context, cancelled)
        index, limit = arguments.get("start_index", 0), arguments.get("limit", 8)
        if index > len(entry["materials"]):
            raise MediaError("material_index_invalid")
        result, images, size = [], [], 0
        for position in range(index, min(index + limit, len(entry["materials"]))):
            row = entry["materials"][position]
            public = {k: v for k, v in row.items() if k != "image_path"}
            cost = len(json.dumps(public, ensure_ascii=False).encode("utf-8"))
            if cost > 16384:
                # No silent text truncation: a stable continuation can address a
                # single unusually long cue without losing any character.
                offset = arguments.get("text_offset", 0) if position == index else 0
                public["text"] = row.get("text", "")[offset:offset + 3500]
                end = offset + len(public["text"])
                public.update(text_offset=offset, next_text_offset=end if end < len(row.get("text", "")) else None)
                cost = len(json.dumps(public, ensure_ascii=False).encode("utf-8"))
            elif arguments.get("text_offset", 0) and position == index:
                raise MediaError("text_offset_invalid")
            if size + cost > 16000 and result:
                break
            if row["kind"] == "frame":
                public["image_included"] = arguments.get("include_images", False)
                if public["image_included"]:
                    if len(images) == 2:
                        break
                    images.append(row)
            result.append(public)
            size += cost
            if public.get("next_text_offset") is not None:
                break
        _check(check)
        next_index = index + len(result)
        if result and result[-1].get("next_text_offset") is not None:
            next_index -= 1
        return {"source_ref": entry["source_ref"], "items": result, "start_index": index,
            "next_index": next_index if next_index < len(entry["materials"]) else None,
            "total_materials": len(entry["materials"]), "expires_at": entry["expires_at"]}, images

    def search(self, arguments, context, cancelled):
        entry = self._entry(arguments["source_ref"], context)
        self.require_source_grant(entry, context, cancelled)
        query = arguments["query"].casefold()
        if not query.strip():
            raise MediaError("query_invalid")
        start, matches = arguments.get("start_index", 0), []
        next_index = None
        for index in range(start, len(entry["materials"])):
            row = entry["materials"][index]
            text = row.get("text", "")
            position = text.casefold().find(query)
            if position >= 0:
                matches.append({"material_id": row["material_id"], "index": index, "kind": row["kind"],
                    "start_ms": row["start_ms"], "end_ms": row["end_ms"], "timing": row["timing"],
                    "excerpt": text[max(0, position - 100):position + len(query) + 200]})
                if len(matches) == arguments.get("limit", 10):
                    next_index = index + 1 if index + 1 < len(entry["materials"]) else None
                    break
        _check(self._cancel(entry, context, cancelled))
        return {"source_ref": entry["source_ref"], "query": arguments["query"], "matches": matches,
            "next_index": next_index, "search_scope": "prepared_materials_only", "complete_media_read": False}

    def close(self):
        # No source cleanup, no task resumption; entries never survive an owner.
        with self._lock:
            self._closed = True
            self.entries.clear()
            self.maintenance()
