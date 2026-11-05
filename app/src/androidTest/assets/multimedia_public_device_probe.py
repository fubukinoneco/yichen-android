"""Real public Bili/production-material pipeline, using only a test-owned identity bridge."""
from pathlib import Path
from types import SimpleNamespace
import json
import time
import traceback


def run_public_json(root_value, session, bridge, public_url="https://www.bilibili.com/video/BV1bK411W797?p=1"):
    from mobile_multimedia_platform import MediaError
    from mobile_multimedia_runtime import MobileMultimediaRuntime, TTL_SECONDS, MAX_MEDIA
    from mobile_speech import BUILTIN_SPEECH_CHANNEL_ID, BUILTIN_SPEECH_MODELS
    from mobile_web_reader import WebReadError

    if public_url not in {
        "https://www.bilibili.com/video/BV1bK411W797?p=1",
        "https://www.bilibili.com/video/BV1je4F6PEqY?p=1",
    }:
        raise ValueError("test_public_source_not_approved")
    root = Path(root_value).resolve()
    start = time.monotonic()
    deadline = start + 270
    report = {
        "passed": False, "stage": "create_test_owned_runtime", "android_python_execution": True,
        "url": public_url,
        "identity_authority": "independent test callbacks, not an authenticated production owner",
        "model_dispatch": "test adapter to actual bundled MobileSpeechPort, not an external provider",
        "metadata_extraction_calls": 0, "audio_preparation_calls": 0,
        "provider_model_calls": 0, "cookies_used": False, "proxy_used": False,
        "login_attempted": False, "external_js": False,
        "cache_ttl_seconds": TTL_SECONDS, "production_stream_limit_bytes": MAX_MEDIA,
        "complete_media_read": False, "formal_runner_authorization_verified": False,
        "saf_delivery_verified": False, "chat_delivery_verified": False,
    }
    runtime = None

    def cancelled():
        return time.monotonic() >= deadline

    class Speech:
        def transcribe_file(self, path, *, channel_id, model_id, trusted_inside_data_root, cancellation_check):
            if (channel_id != BUILTIN_SPEECH_CHANNEL_ID or model_id != BUILTIN_SPEECH_MODELS["stt"]
                    or trusted_inside_data_root is not True or cancellation_check()):
                raise MediaError("test_speech_dispatch_invalid")
            value = json.loads(str(bridge.transcribeJson(str(path))))
            if value.get("ok") is not True:
                raise MediaError("builtin_speech_failed")
            data = value["data"]
            if data["model"] != "sensevoice_zh_int8" or not isinstance(data["text"], str):
                raise MediaError("test_speech_result_invalid")
            return data["text"]

    try:
        scope = SimpleNamespace(auth_session_id=str(session), auth_generation=1)
        owner = SimpleNamespace(root=root,
            formal_host=SimpleNamespace(scope=scope, governance=SimpleNamespace(status=lambda: {"governance_revision": 1})),
            device_read_port=SimpleNamespace(documents_port=bridge), app=SimpleNamespace(speech=Speech()))
        context = SimpleNamespace(run_id="public-bili-test-run", runtime_generation=1,
            root_event=SimpleNamespace(session=SimpleNamespace(session_id="public-bili-test-conversation")))
        runtime = MobileMultimediaRuntime(owner, SimpleNamespace())
        report["stage"] = "real_android_public_metadata"
        report["metadata_extraction_calls"] = 1
        inspected = runtime.inspect({"url": report["url"]}, context, cancelled)
        report["metadata"] = {key: inspected[key] for key in
            ("duration_ms", "has_audio", "has_video", "subtitle_tracks", "platform_limits", "missing_formats_reason")}
        report["metadata"]["resource_reference_gaps"] = inspected.get("resource_reference_gaps", {})
        source_ref = inspected["source_ref"]
        entry = runtime.entries[source_ref]
        report["metadata"]["direct_format_count"] = len(entry["formats"])
        report["stage"] = "production_audio_download_native_decode_builtin_stt"
        report["audio_preparation_calls"] = 1
        end = min(15_000, inspected["duration_ms"])
        prepared = runtime.prepare({"source_ref": source_ref, "mode": "stt", "start_ms": 0, "end_ms": end},
            context, cancelled)
        report["prepared_range"] = prepared["prepared_range"]
        report["coverage"] = prepared["coverage"]
        report["prepared_audio_stream_bytes"] = Path(entry["audio_path"]).stat().st_size
        report["download_scope"] = "one full selected finite audio stream under production 128MiB cap; only first 15s decoded"
        report["stage"] = "read_actual_prepared_materials"
        page, images = runtime.read({"source_ref": source_ref, "start_index": 0, "limit": 8}, context, cancelled)
        if images or not page["items"] or any(row["kind"] != "stt" for row in page["items"]):
            raise MediaError("test_prepared_stt_material_missing")
        report["materials"] = [{key: row[key] for key in
            ("kind", "start_ms", "end_ms", "timing", "empty_transcript", "model")} | {"text_characters": len(row["text"])}
            for row in page["items"]]
        report["material_count"] = page["total_materials"]
        report["actual_transcript_retained_in_evidence"] = False
        report["passed"] = True
        report["stage"] = "public_materials_read"
    except Exception as error:
        report["failure_type"] = f"{type(error).__module__}.{type(error).__name__}"
        report["error_code"] = error.code if isinstance(error, (MediaError, WebReadError)) else "test_public_pipeline_failed"
        causes = []
        seen = set()
        while error is not None and id(error) not in seen and len(causes) < 6:
            seen.add(id(error))
            causes.append({"type": f"{type(error).__module__}.{type(error).__name__}",
                "safe_code": error.code if isinstance(error, (MediaError, WebReadError)) else None,
                "frames": [{"file": Path(frame.filename).name, "function": frame.name, "line": frame.lineno}
                    for frame in traceback.extract_tb(error.__traceback__)[-12:]]})
            error = error.__cause__ or error.__context__
        report["safe_cause_chain"] = causes
    finally:
        if runtime is not None:
            runtime.close()
        cache = root / "cache/multimedia"
        remaining = [path for path in cache.iterdir()] if cache.is_dir() else []
        report["working_cache_removed_immediately"] = not remaining
        report["user_source_deleted"] = False
        report["elapsed_seconds"] = round(time.monotonic() - start, 3)
        if remaining:
            report["passed"] = False
            report["cleanup_failure"] = "test_owned_working_cache_not_empty"
    return json.dumps(report, ensure_ascii=True)
