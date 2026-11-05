"""TEST ONLY: simulated model HTTP, original authenticated PDI and original decoders.

Install before launching MainActivity. No restore API exists: process termination
is the only way back to ordinary networking. No identity, trigger or receipt is replaced.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time


CASES = ("win_to_phone_private", "public", "group")
SERVER_CASES = ("server_to_phone_private", "public", "group")
SERVER_PROFILE = "server_ordinary_user"
SERVER_CREATOR_PROFILE = "server_native_creator"
SERVER_PROFILES = frozenset((SERVER_PROFILE, SERVER_CREATOR_PROFILE))
CLIENT_VERSION = "yichen.pdi.client.v3"
ROUTE_VERSION = "pdi.desktop.v2"
EVIDENCE = "SIMULATED_MODEL_REAL_AUTHENTICATED_TRANSPORT"
ROUND = re.compile(r"r16-android-[a-z0-9][a-z0-9-]{0,95}")
BOUNDARIES = {"not_real_model_quality_or_supplier_acceptance", "no_authentication_permission_or_receipt_bypass",
    "no_direct_sql_message_insertion", "old_failed_inputs_outputs_and_claims_preserved",
    "test_instrumentation_not_in_formal_release", "no_sending_before_both_endpoint_readiness"}
RUN_COUNTS = ("queued", "running", "waiting_for_input", "waiting_for_confirmation", "completed", "failed", "cancelled", "timed_out")
OUTBOX_COUNTS = ("pending", "leased", "delivered", "dead_letter", "publication_uncertain")
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,256}")
HEX = re.compile(r"[0-9a-f]{64}")
MAX_BODY = 2 * 1024 * 1024
_guard = None
DEFERRED_DIRECT_POLICY = "first_original_issued_server_direct_v1"
_ORIGINAL_ACCEPTED_SOURCE_AUTHORITY = object()
MEME_REPLIES = frozenset(("static_small", "animated_small", "animated_original"))
CREATOR_MEME_REPLIES = {"public": "static_small", "group": "animated_small", "server_to_phone_private": "animated_original"}
_meme_fixtures = None
_sticker_fixtures = None
_sticker_ai_before = None
_sticker_expectations = {}
_sticker_ingress = {}


def _require(value):
    if not value:
        raise ValueError("pdi.simulated.contract_rejected")


def _json(text, maximum):
    _require(isinstance(text, str) and len(text.encode("utf-8")) <= maximum)
    def unique(items):
        result = {}
        for key, value in items:
            _require(key not in result)
            result[key] = value
        return result
    return json.loads(text, object_pairs_hook=unique, parse_constant=lambda _: _require(False))


def _fixture_import_failure(library, step, reply=None, error=None):
    code, unknown = None, None
    if isinstance(reply, dict):
        code = reply.get("error_code")
        unknown = reply.get("outcome_unknown")
    elif (type(error).__module__, type(error).__name__) in {
            ("mobile_meme_library", "MemeLibraryError"), ("mobile_framework_stickers", "StickerLibraryError")}:
        code, unknown = error.code, error.outcome_unknown
    if not isinstance(code, str) or re.fullmatch(r"(?:mobile\.(?:memes|framework_stickers)\.)?[a-z][a-z0-9_]{0,79}", code) is None:
        code = None
    failure = {"fixture_import_failed": True, "fixture_library": library, "fixture_step": step,
        "error_code": code, "product_outcome_unknown": unknown if type(unknown) is bool else None}
    if code is None and isinstance(error, Exception):
        failure["exception_type"] = type(error).__name__
        frame = error.__traceback__
        while frame is not None and frame.tb_next is not None:
            frame = frame.tb_next
        failure["python_frame"] = None if frame is None else {
            "file": Path(frame.tb_frame.f_code.co_filename).name,
            "function": frame.tb_frame.f_code.co_name, "line": frame.tb_lineno}
    return json.dumps(failure)


def import_meme_fixtures_json(static_data, animated_data, nonce, round_id, identity_json):
    """Import two sealed local fixtures through the real authorized library bridge once."""
    global _meme_fixtures
    step = "identity"
    try:
        import android_bridge
        _require(_meme_fixtures is None and isinstance(nonce, str) and re.fullmatch(r"[a-f0-9]{32}", nonce))
        expected = _json(identity_json, 1024)
        _require(set(expected) == {"person_id", "device_id"})
        owner = android_bridge._owner
        _require(owner is not None)
        identity = owner.formal_host.identity
        with identity.authenticated_operation() as state:
            _require(state["formal_person_id"] == expected["person_id"] and state["device_id"] == expected["device_id"])
            session, generation = state["auth_session_id"], state["generation"]
            if _guard is not None:
                _require(not _guard.armed and not _guard.rows and _guard.intent["round_id"] == round_id
                    and all(_guard.routes["local"][key] == expected[key] for key in expected))
        def call(operation, arguments):
            return _json(android_bridge.meme_call(operation, json.dumps(arguments), session, generation), MAX_BODY)
        step = "catalog"
        result = call("catalog", {})
        if result.get("ok") is not True:
            return _fixture_import_failure("ai", step, result)
        catalog = result["data"]
        step = "category_create"
        result = call("manage", {"operation": "category.create", "name": "PDI-MEDIA-" + nonce[:12],
            "expected_revision": catalog["revision"]})
        if result.get("ok") is not True:
            return _fixture_import_failure("ai", step, result)
        category = result["data"]
        step = "tag_create"
        result = call("manage", {"operation": "tag.create", "name": "pdi-media-" + nonce[:12],
            "expected_revision": category["revision"]})
        if result.get("ok") is not True:
            return _fixture_import_failure("ai", step, result)
        revision, fixtures = result["data"]["revision"], {}
        tag = result["data"]
        for key, data, mime, name in (("static", static_data, "image/png", "joint-meme-static.png"),
                ("animated", animated_data, "image/gif", "joint-meme-animated.gif")):
            step = key + "_import"
            content = data if isinstance(data, bytes) else bytes((int(value) & 255) for value in data)
            _require(0 < len(content) <= 10 * 1024 * 1024)
            imported = _json(android_bridge.meme_import(content, mime, name, category["id"], json.dumps([tag["id"]]),
                revision, session, generation), MAX_BODY)
            if imported.get("ok") is not True:
                return _fixture_import_failure("ai", step, imported)
            _require(imported["data"]["item"]["small_ready"] is True)
            revision, record = imported["data"]["revision"], imported["data"]["item"]
            entry = {"meme_id": record["id"], "source_sha256": hashlib.sha256(content).hexdigest(),
                "source_byte_length": len(content), "category": record["category"], "tags": record["tags"]}
            with identity.authenticated_operation():
                library = android_bridge._ensure_meme_library(android_bridge._meme_scope(session, generation))
                for variant in ("small", "original"):
                    step = key + "_" + variant + "_read"
                    value = library.get_variant(record["id"], variant)
                    _require(hashlib.sha256(value["content"]).hexdigest() == value["sha256"])
                    entry[variant] = {"sha256": value["sha256"], "byte_length": len(value["content"]),
                        **{field: value[field] for field in ("mime_type", "width", "height", "frames")},
                        "animated": value["frames"] > 1, "meme": value["meme"]}
            step = key + "_validate"
            _require(entry["original"]["sha256"] == entry["source_sha256"]
                and entry["original"]["byte_length"] == len(content)
                and entry["original"]["mime_type"] == mime
                and entry["small"]["animated"] is (key == "animated"))
            _require(entry["small"]["frames"] == entry["original"]["frames"] == (3 if key == "animated" else 1))
            fixtures[key] = entry
        _meme_fixtures = {"nonce": nonce, "round_id": round_id, "identity": expected,
            "command_profile": catalog["command_profile"], "fixtures": fixtures}
        return json.dumps(_meme_fixtures)
    except Exception as error:
        return _fixture_import_failure("ai", step, error=error)


def _meme_attachment_matches(attachment, key, variant):
    _require(_meme_fixtures is not None)
    expected = _meme_fixtures["fixtures"][key][variant]
    return (attachment.metadata.get("meme") == expected["meme"] and attachment.size_bytes == expected["byte_length"]
        and attachment.mime_type == expected["mime_type"]
        and all(attachment.metadata.get(field) == expected[field] for field in ("sha256", "width", "height", "animated")))


def _sticker_identity(expected):
    import android_bridge
    owner = android_bridge._owner
    state = android_bridge._require_identity().status()
    _require(state.get("authenticated") is True and state["formal_person_id"] == expected["person_id"]
        and state["device_id"] == expected["device_id"])
    return owner, state


def _ai_library_digest(identity):
    import android_bridge
    library = android_bridge._ensure_meme_library(android_bridge._meme_scope(identity["auth_session_id"], identity["generation"]))
    catalog = library.catalog(refresh=True)
    data, _ = library.store.read("catalog.json")
    return {"exists": data is not None, "revision": catalog["revision"], "byte_length": len(data) if data is not None else 0,
        "sha256": hashlib.sha256(data).hexdigest() if data is not None else None}


def import_framework_sticker_fixtures_json(static_data, animated_data, nonce, identity_json):
    """Human fixtures use only the framework library and its original import bridge."""
    global _sticker_fixtures, _sticker_ai_before
    step = "identity"
    try:
        import android_bridge
        _require(_sticker_fixtures is None and re.fullmatch(r"[a-f0-9]{32}", nonce))
        expected = _json(identity_json, 1024)
        owner, state = _sticker_identity(expected)
        session, generation = state["auth_session_id"], state["generation"]
        step = "ai_library_before"
        with android_bridge._require_identity().authenticated_operation():
            _sticker_ai_before = _ai_library_digest(state)
        step = "catalog"
        catalog = _json(android_bridge.framework_sticker_call("catalog", "{}", session, generation), MAX_BODY)
        if catalog.get("ok") is not True:
            return _fixture_import_failure("human", step, catalog)
        revision, fixtures = catalog["data"]["revision"], {}
        for key, data, mime in (("static", static_data, "image/png"), ("animated", animated_data, "image/gif")):
            step = key + "_import"
            content = data if isinstance(data, bytes) else bytes((int(value) & 255) for value in data)
            tags = [nonce, "meaning-" + key]
            imported = _json(android_bridge.framework_sticker_import(content, mime, json.dumps(tags), revision, session, generation), MAX_BODY)
            if imported.get("ok") is not True:
                return _fixture_import_failure("human", step, imported)
            _require(imported["data"]["item"]["small_ready"] is True)
            revision, record = imported["data"]["revision"], imported["data"]["item"]
            _require(record["tags"] == tags and "name" not in record and "category" not in record)
            entry = {"sticker": {"id": record["id"], "tags": tags}, "source_sha256": hashlib.sha256(content).hexdigest(),
                "source_byte_length": len(content)}
            with android_bridge._require_identity().authenticated_operation():
                library = android_bridge._ensure_framework_stickers(android_bridge._meme_scope(session, generation))
                for variant in ("small", "original"):
                    step = key + "_" + variant + "_read"
                    value = library.image(record["id"], original=variant == "original")
                    digest = hashlib.sha256(value["content"]).hexdigest()
                    _require(digest == value["sha256"] and value["sticker"] == entry["sticker"])
                    entry[variant] = {"sha256": digest, "byte_length": len(value["content"]),
                        **{field: value[field] for field in ("mime_type", "width", "height", "frames")}, "animated": value["frames"] > 1}
            step = key + "_validate"
            _require(entry["original"]["sha256"] == entry["source_sha256"] and entry["original"]["byte_length"] == len(content)
                and entry["original"]["mime_type"] == mime and entry["small"]["animated"] is (key == "animated"))
            _require(entry["small"]["frames"] == entry["original"]["frames"] == (3 if key == "animated" else 1))
            fixtures[key] = entry
        step = "human_author"
        credential = android_bridge._require_identity().workspace_public_credential()
        _require(credential["native_generation"] == generation and credential["person_id"] == expected["person_id"]
            and credential["device_id"] == expected["device_id"])
        _sticker_fixtures = {"nonce": nonce, "identity": expected, "fixtures": fixtures, "ai_library_before": _sticker_ai_before,
            "human_author": {"actor_id": state["native_principal_id"], "actor_kind": "human",
                "source_device_id": credential["device_id"], "source_workspace_id": credential["source_workspace_id"]}}
        return json.dumps(_sticker_fixtures)
    except Exception as error:
        return _fixture_import_failure("human", step, error=error)


def framework_sticker_isolation_json():
    import android_bridge
    _require(_sticker_fixtures is not None and _sticker_ai_before is not None)
    owner, state = _sticker_identity(_sticker_fixtures["identity"])
    with android_bridge._require_identity().authenticated_operation():
        after = _ai_library_digest(state)
    _require(after == _sticker_ai_before)
    return json.dumps({"ai_library_before": _sticker_ai_before, "ai_library_after": after,
        "independent_ai_library_unchanged": True, "comparison": "one_before_and_one_after_human_batch"})


def expect_framework_sticker_ingress_json(key, expected_json):
    expected = _json(expected_json, 16384)
    _require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", key) and key not in _sticker_expectations
        and len(_sticker_expectations) < 8 and expected["origin"] in {"local", "personal", "server"})
    _sticker_identity(expected["local_identity"])
    _require(set(expected["sticker"]) == {"id", "tags"} and expected["nonce"] in expected["sticker"]["tags"]
        and re.fullmatch(r"[a-f0-9]{32}", expected["nonce"]))
    _sticker_expectations[key] = expected
    return json.dumps({"observation_id": key, "original_ingress_observation_armed": True,
        "model_http_authorized": False, "business_receipt_or_reply": False})


def _observe_framework_sticker_run(run_id, request=None, *, expectation_key=None):
    if not _sticker_expectations:
        return
    import android_bridge
    owner = android_bridge._owner
    if owner is None:
        return
    record = owner.app.runtime_state.run_repository.get(run_id)
    root = record.root_event
    if root.payload.kind != "message":
        return
    attachments = [part.attachment for part in root.payload.content if part.kind == "attachment"]
    for key, expected in _sticker_expectations.items():
        if expectation_key is not None and key != expectation_key:
            continue
        candidates = [attachment for attachment in attachments if attachment.metadata.get("sticker") == expected["sticker"]]
        if not candidates:
            continue
        _require(len(candidates) == 1 and len(attachments) == 1)
        attachment = candidates[0]
        owner, state = _sticker_identity(expected["local_identity"])
        with owner.formal_host.identity.authenticated_operation():
            if expected["origin"] == "local":
                from mobile_user_attachments import _validated_sticker
                if root.source.adapter != "native_frontend" or root.session.session_id != expected["conversation_id"]:
                    continue
                _require(_validated_sticker(attachment, owner.root) == expected["sticker"])
                source_proof = {"origin": "local", "session_id": root.session.session_id}
            else:
                from mobile_workspace.inbound_media import _reference_path
                source = owner.workspace_runtime.store.source_for_event(root, inspect_only=True)
                if source is None or source.transport != expected["origin"] or source.incoming["conversation"]["id"] != expected["conversation_id"]:
                    continue
                _require(source is not None and source.run_id == run_id and source.issued is not None)
                source.require_current(state)
                authority = source.authority
                _require(source.transport == expected["origin"] and source.incoming["conversation"]["id"] == expected["conversation_id"]
                    and source.incoming["actor"]["account_id"] == expected["actor_id"]
                    and {"person_id": authority["source_person_id"], "device_id": authority["source_device_id"],
                        "workspace_id": authority["source_workspace_id"]} == expected["source"]
                    and source.issued.delivery.scope.model_dump(mode="json") == expected["scope"])
                if expected["origin"] == "personal":
                    source.require_native_person(owner.formal_host.identity)
                _reference_path(attachment, owner.root, 1024 * 1024)
                source_proof = {"origin": expected["origin"], "source": expected["source"], "scope": expected["scope"],
                    "conversation_id": expected["conversation_id"], "actor_id": expected["actor_id"], "event_id": source.incoming["event_id"]}
            media = expected["media"]
            _require(attachment.media_type.value == "image" and attachment.mime_type == media["mime_type"]
                and attachment.size_bytes == media["byte_length"])
            previous = _sticker_ingress.get(key)
            _require(previous is None or previous["run_id"] == run_id)
            if previous is None:
                path = Path(attachment.locators[0].value)
                with path.open("rb") as stream:
                    actual = hashlib.file_digest(stream, "sha256").hexdigest()
                _require(actual == media["sha256"])
                from PIL import Image
                with Image.open(path) as image:
                    frames = getattr(image, "n_frames", 1)
                    _require(image.size == (media["width"], media["height"]) and (frames > 1) is media["animated"])
                    for index in range(frames):
                        image.seek(index)
                        image.load()
            else:
                actual = previous["observed_sha256"]
                frames = previous["decoded_frames"]
            root_json = root.model_dump(mode="json")
            hints = []
            def collect_hints(value):
                if isinstance(value, dict):
                    if value.get("part_type") in {"text", "system_hint"} and isinstance(value.get("content"), str):
                        hints.append(value["content"])
                    for child in value.values():
                        collect_hints(child)
                elif isinstance(value, list):
                    for child in value:
                        collect_hints(child)
            collect_hints(root_json.get("metadata", {}).get("standard_information", {}))
            text = json.dumps([part for part in root_json["payload"]["content"] if part["kind"] != "attachment"], ensure_ascii=False) + "\n".join(hints)
            _require(all(tag in text for tag in expected["sticker"]["tags"]))
            proof = {"run_id": run_id, "root_event_id": str(root.event_id), "source": source_proof,
                "sticker": expected["sticker"], "observed_sha256": actual, "observed_byte_length": attachment.size_bytes,
                "decoded_width": media["width"], "decoded_height": media["height"], "decoded_animated": media["animated"], "decoded_frames": frames,
                "actual_image_attachment": True, "tags_in_original_root_event": True,
                "original_model_boundary_observed": False, "tags_present_at_original_model_boundary": False,
                "attachment_id": str(attachment.attachment_id), "business_reply_or_model_vision_success": False,
                "provenance": "original_current_authority_root_event_and_owned_image_at_observation", "current_source_claimed": False}
            if "media_ref" in attachment.metadata:
                proof["media_ref"] = attachment.metadata["media_ref"]
            if request is not None:
                prompt = json.dumps([message.model_dump(mode="json") for message in request.input.messages], ensure_ascii=False)
                proof["original_model_boundary_observed"] = True
                proof["tags_present_at_original_model_boundary"] = all(tag in prompt for tag in expected["sticker"]["tags"])
                _require(proof["tags_present_at_original_model_boundary"])
            elif previous is not None:
                proof["original_model_boundary_observed"] = previous.get("original_model_boundary_observed", False)
                proof["tags_present_at_original_model_boundary"] = previous.get("tags_present_at_original_model_boundary", False)
            _sticker_ingress[key] = proof


def framework_sticker_ingress_json(key, run_id=""):
    try:
        return _framework_sticker_ingress_json(key, run_id)
    except Exception as error:
        frames = []
        frame = error.__traceback__
        while frame is not None:
            code = frame.tb_frame.f_code
            frames.append({"file": Path(code.co_filename).name,
                "function": code.co_name, "line": frame.tb_lineno})
            frame = frame.tb_next
        return json.dumps({"observation_id": key, "matched": False, "settled": False,
            "observation_failure": {"exception_type": type(error).__name__, "python_frames": frames[-8:]}})


def _framework_sticker_ingress_json(key, run_id=""):
    _require(key in _sticker_expectations)
    if run_id and key not in _sticker_ingress:
        _require(re.fullmatch(r"run_[0-9a-f]{32}", run_id))
        _observe_framework_sticker_run(run_id, expectation_key=key)
    elif not run_id and key not in _sticker_ingress and _sticker_expectations[key]["origin"] in {"personal", "server"}:
        owner, _ = _sticker_identity(_sticker_expectations[key]["local_identity"])
        run_ids = dict.fromkeys(str(item.response.run_id)
            for item in owner.app.runtime_state.response_outbox.list_terminal(limit=16)
            if item.response is not None and item.response.reply_target.adapter == "yichen_framework")
        for candidate in run_ids:
            _observe_framework_sticker_run(candidate, expectation_key=key)
    proof = _sticker_ingress.get(key)
    result = {"observation_id": key, "matched": proof is not None,
        "evidence": proof, "model_http_authorized": False, "settled": False}
    if proof is not None:
        owner, _ = _sticker_identity(_sticker_expectations[key]["local_identity"])
        with owner.formal_host.identity.authenticated_operation():
            record = owner.app.runtime_state.run_repository.get(proof["run_id"])
            _require(str(record.root_event.event_id) == proof["root_event_id"])
            responses = []
            for item in owner.app.runtime.inspect_run_responses(proof["run_id"]):
                response = item.response
                _require(response is not None and str(response.run_id) == proof["run_id"]
                    and response.inbound_event_id == record.root_event.event_id)
                responses.append({"response_id": str(item.response_id), "kind": response.kind.value,
                    "delivery_status": item.status.value})
            health = _safe_health(owner.workspace_runtime._owner_diagnostics())
        terminal = record.state.status.value in RUN_COUNTS[4:]
        outbox_settled = bool(responses) and all(item["delivery_status"] in {"delivered", "dead_letter"} for item in responses)
        quiet = (health["available"] is True and health["owner_state"] == "running"
            and health["execution_activity_available"] is True and health["execution_activity_count"] == 0
            and all(health["run_counts"][name] == 0 for name in RUN_COUNTS[:4])
            and all(health["outbox_counts"][name] == 0 for name in ("pending", "leased", "publication_uncertain")))
        result.update(run_status=record.state.status.value, run_terminal=terminal, response_deliveries=responses,
            outbox_settled=outbox_settled,
            outbox_all_delivered=bool(responses) and all(item["delivery_status"] == "delivered" for item in responses),
            owner_health=health, owner_quiet=quiet, settled=terminal and outbox_settled and quiet)
    return json.dumps(result)


def _principal(person, device):
    from mobile_workspace.identity_port import _principal as original
    return original(person, device)


def _native_tuple(value):
    _require(type(value) is dict and set(value) == {"person_id", "device_id", "workspace_id"})
    _require(isinstance(value["person_id"], str) and HEX.fullmatch(value["person_id"]))
    _require(isinstance(value["device_id"], str) and re.fullmatch(r"[0-9a-f]{32}", value["device_id"]))
    workspace = value["workspace_id"]
    _require(isinstance(workspace, str) and 0 < len(workspace.encode("utf-8")) <= 512
        and not any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in workspace))


def _server_origin(value, *, native_owner=None):
    _require(type(value) is dict and set(value) == {"version", "kind", "server_id", "workspace_id", "actor_ref",
        "verified_native_owner", "source_ref"} and type(value["version"]) is int and value["version"] == 1
        and value["kind"] == "server" and value["verified_native_owner"] == native_owner and value["source_ref"] is None)
    _require(all(isinstance(value[key], str) and re.fullmatch(r"[0-9a-f]{32}", value[key])
        for key in ("server_id", "workspace_id", "actor_ref")))


def _owner():
    import android_bridge
    owner = android_bridge._owner
    _require(owner is not None and owner.workspace_runtime.owner is owner and owner.workspace_runtime.host is owner.formal_host)
    owner.workspace_runtime._require_owner()
    return owner


def _local(guard, owner):
    identity = owner.formal_host.identity
    state = identity.status()
    public = identity.workspace_public_credential()
    expected = guard.routes["local"]
    _require(state.get("authenticated") is True and public.get("native_generation") == state.get("generation"))
    _require((public.get("person_id"), public.get("device_id"), public.get("source_workspace_id")) ==
        (expected["person_id"], expected["device_id"], expected["workspace_id"]))
    _require(state.get("formal_person_id") == expected["person_id"] and state.get("device_id") == expected["device_id"])
    _require(state.get("native_principal_id") == _principal(expected["person_id"], expected["device_id"]))
    return state


def _read_ready(guard):
    owner = _owner()
    with owner.formal_host.identity.authenticated_operation():
        _local(guard, owner)
        health = owner.workspace_runtime._owner_diagnostics()
        _require(health.get("available") is True and health.get("owner_state") == "running")
        _require(health.get("execution_activity_available") is True)
        counts = [health["execution_activity_count"], *(health["run_counts"][key] for key in RUN_COUNTS),
            *(health["outbox_counts"][key] for key in OUTBOX_COUNTS)]
        _require(all(type(value) is int and 0 <= value <= 1_000_000_000 for value in counts))
        quiet = health["execution_activity_count"] == 0 and all(health["run_counts"][key] == 0 for key in RUN_COUNTS[:4]) \
            and all(health["outbox_counts"][key] == 0 for key in ("pending", "leased", "publication_uncertain"))
        return {"available": True, "quiet": quiet}


def _safe_health(value):
    _require(isinstance(value, dict))
    if value.get("available") is not True:
        return {"available": False, "error_code": "workspace.owner_diagnostics_unavailable"}
    _require(value.get("owner_state") in {"running", "closed"} and type(value.get("observed_at_unix_ms")) is int
        and 0 < value["observed_at_unix_ms"] <= 253_402_300_799_999 and type(value.get("execution_activity_available")) is bool)
    safe = {"available": True, "owner_state": value["owner_state"], "observed_at_unix_ms": value["observed_at_unix_ms"],
        "execution_activity_available": value["execution_activity_available"]}
    for key, names in (("run_counts", RUN_COUNTS), ("outbox_counts", OUTBOX_COUNTS)):
        counts = {name: value[key][name] for name in names}
        _require(all(type(count) is int and 0 <= count <= 1_000_000_000 for count in counts.values()))
        safe[key] = counts
    if safe["execution_activity_available"]:
        count = value.get("execution_activity_count")
        _require(type(count) is int and 0 <= count <= 1_000_000_000)
        safe["execution_activity_count"] = count
    return safe


def _empty_observations():
    return {"source_connected": False, "source_observation_available": False, "source_sessions_present": False,
        "receiving_enabled": False, "receive_observation_available": False,
        "owner_health": {"available": False, "error_code": "workspace.owner_diagnostics_unavailable"}}


def _read_observations(guard):
    import android_bridge
    from mobile_workspace import identity_port, framework_settings
    result = _empty_observations()
    owner = android_bridge._owner
    if owner is None:
        return result
    host, identity = owner.formal_host, owner.formal_host.identity
    with identity_port._LOCK:
        handles = tuple(identity_port._SESSIONS.get(identity, {}))
    result["source_sessions_present"] = bool(handles)
    try:
        with identity.authenticated_operation():
            _local(guard, owner)
            owner.workspace_runtime._require_owner()
            result["owner_health"] = _safe_health(owner.workspace_runtime._owner_diagnostics())
    except Exception:
        pass
    try:
        _require(len(handles) <= 16)
        for handle in handles:
            context = identity_port.authorize_session(identity, handle)
            source, local = guard.routes["source"], guard.routes["local"]
            if ((context.source_person_id, context.source_device_id, context.source_workspace_id, context.peer_id) ==
                    (source["person_id"], source["device_id"], source["workspace_id"], source["device_id"])
                    and (context.local_person_id, context.local_device_id, context.local_workspace_id) ==
                    (local["person_id"], local["device_id"], local["workspace_id"])
                    and context.source_account_id == _principal(source["person_id"], source["device_id"])
                    and context.local_account_id == _principal(local["person_id"], local["device_id"])
                    and context.transport == "personal" and context.same_owner is True
                    and context.client_version == guard.routes["client_version"]):
                result["source_connected"] = True
        result["source_observation_available"] = True
    except Exception:
        result["source_connected"] = False
    try:
        permission = framework_settings.receive_settings(host, {})
        _require(type(permission.get("join_connected_servers")) is bool)
        result["receiving_enabled"] = permission["join_connected_servers"]
        result["receive_observation_available"] = True
    except Exception:
        pass
    return result


def _require_server_source(guard, owner, state, record, source):
    from core.beichen_hub.contracts import ReplyTarget, StandardTargetKind
    from mobile_workspace.contracts import digest
    from mobile_workspace.origin_contracts import ServerOriginV1
    from mobile_workspace.store import AcceptedWorkspaceSource
    creator = guard.origin_profile == SERVER_CREATOR_PROFILE
    origin, remote = guard.routes["origin"], guard.routes["source"]
    input_device = remote["device_id"] if creator else None
    _require(type(source) is AcceptedWorkspaceSource and source._store is owner.workspace_runtime.store
        and source.issued is not None and type(source.issued.event.origin) is ServerOriginV1
        and source.issued.event.origin.model_dump(mode="json") == guard.routes["origin"]
        and source.has_native_person_basis is creator and source.transport == "server" and source.input_device_id == input_device)
    authority, incoming = source.authority, source.incoming
    _require(authority["local_person_id"] == state["formal_person_id"] and authority["local_device_id"] == state["device_id"]
        and authority["local_account_id"] == state["native_principal_id"] and authority["local_workspace_key"] == state["workspace_database_key"])
    _require(authority["transport"] == "personal" and authority["same_owner"] is True
        and (authority["source_person_id"], authority["source_device_id"], authority["source_workspace_id"],
            authority["source_account_id"], authority["peer_id"]) == (remote["person_id"], remote["device_id"],
                remote["workspace_id"], _principal(remote["person_id"], remote["device_id"]), remote["device_id"])
        and authority["host_source_ref"] == {"person_id": remote["person_id"], "device_id": remote["device_id"],
            "source_workspace_id": remote["workspace_id"]}
        and authority["local_source_ref"] == guard.routes["target_source_ref"]
        and authority["recipient_actor_ref"] == source.issued.delivery.recipient_actor_ref == guard.routes["recipient_actor_ref"]
        and authority["target_source_ref"] == source.issued.delivery.target_source_ref.model_dump(mode="json") == guard.routes["target_source_ref"]
        and authority["native_creator"] == (origin["verified_native_owner"] if creator else None))
    _require(authority["business_scope"] == source.issued.delivery.scope.model_dump(mode="json") == {
        "kind": "server", "server_id": origin["server_id"], "workspace_id": origin["workspace_id"]}
        and incoming["actor"]["kind"] == "user"
        and incoming["actor"]["account_id"] == (remote["person_id"] if creator else origin["actor_ref"])
        and incoming["actor"]["account_id"] == guard.routes["sender_actor"]["account_id"])
    root, conversation = record.root_event, incoming["conversation"]
    _require(conversation == source.issued.event.conversation.model_dump(mode="json")
        and incoming["actor"] == source.issued.event.actor.model_dump(mode="json"))
    key = digest([source.binding["source_key"], incoming["event_id"]])
    session = "framework:" + origin["workspace_id"] + ":" + conversation["kind"] + ":" + conversation["id"]
    target = ReplyTarget(adapter="yichen_framework", instance_id=origin["workspace_id"], address={
        "workspace_id": origin["workspace_id"], "transport": "server", "conversation_id": conversation["id"],
        "account_id": incoming["actor"]["account_id"], "session_id": session, "scope": conversation["kind"],
        "actor_id": incoming["actor"]["account_id"], "actor_display_name": incoming["actor"]["display_name"],
        "reply_to_external_message_id": key}, reply_to_external_message_id=key,
        metadata={"connector_id": "yichen.framework.main", "target_kind": (StandardTargetKind.GROUP_SESSION
            if conversation["kind"] == "group" else StandardTargetKind.DIRECT_SESSION).value})
    _require(root.source.adapter == "yichen_framework" and root.source.module_id == "yichen.framework.main"
        and root.source.instance_id == origin["workspace_id"] and root.reply_target == target
        and root.actor.kind.value == "user" and root.actor.external_id == incoming["actor"]["account_id"]
        and root.metadata["standard_information"]["source"]["device_id"] == input_device
        and root.metadata["standard_information"]["source"]["channel"] == "server")
    if creator:
        # The JSON pin is not proof: revalidate the original accepted native basis/session.
        proof = source.require_native_person(owner.formal_host.identity)
        _require(proof.model_dump(mode="json") == origin["verified_native_owner"])


def _read_admission(guard, request):
    owner = _owner()
    host, port = owner.formal_host, owner.workspace_runtime
    with host.identity.authenticated_operation():
        state = _local(guard, owner)
        record = owner.app.runtime_state.run_repository.get(request.trace_id)
        root = record.root_event
        source = port.store.source_for_event(root, inspect_only=True)
        _require(source is not None)
        source.require_current(state)
        _require(source.run_id == request.trace_id == str(record.state.run_id) and record.state.status.value == "running")
        authority = source.authority
        _require(authority["local_person_id"] == state["formal_person_id"] and authority["local_device_id"] == state["device_id"]
            and authority["local_account_id"] == state["native_principal_id"] and authority["local_workspace_key"] == state["workspace_database_key"])
        _require(authority["transport"] == "personal" and authority["same_owner"] is True)
        _require(authority.get("client_version") == CLIENT_VERSION and source.origin_route_version == ROUTE_VERSION
            and source.issued is not None)
        target = root.reply_target
        incoming = source.incoming
        if guard.origin_profile in SERVER_PROFILES:
            _require_server_source(guard, owner, state, record, source)
        else:
            source.require_native_person(host.identity)
            _require(root.source.adapter == "yichen_framework" and root.source.module_id == "yichen.framework.main"
                and target is not None and target.adapter == "yichen_framework" and target.instance_id == authority["source_workspace_id"])
            address = target.address
            _require(address.get("workspace_id") == authority["source_workspace_id"] and address.get("transport") == "personal"
                and address.get("conversation_id") == incoming["conversation"]["id"] and address.get("account_id") == incoming["actor"]["account_id"]
                and address.get("scope") == incoming["conversation"]["kind"])
        _require(root.actor.external_id == incoming["actor"]["account_id"] and incoming["actor"]["kind"] == "user")
        _require(root.payload.kind == "message" and all(part.kind == "text" for part in root.payload.content))
        return {"current": True, "run_id": request.trace_id, "event_id": incoming["event_id"],
            "_accepted_source_authority": _ORIGINAL_ACCEPTED_SOURCE_AUTHORITY,
            "_accepted_input_sha256": hashlib.sha256(source.issued.event.text.encode("utf-8")).hexdigest()
                if guard.origin_profile in SERVER_PROFILES else None,
            "local": dict(guard.routes["local"]), "source": {"person_id": authority["source_person_id"],
                "device_id": authority["source_device_id"], "workspace_id": authority["source_workspace_id"]},
            "peer_id": authority["peer_id"], "actor_id": incoming["actor"]["account_id"], "actor_kind": incoming["actor"]["kind"],
            "client_version": authority["client_version"], "origin_route_version": source.origin_route_version,
            "recipient_actor_ref": source.issued.delivery.recipient_actor_ref,
            "target_source_ref": source.issued.delivery.target_source_ref.model_dump(mode="json"),
            "conversation": dict(incoming["conversation"]), "text": "\n".join(part.text for part in root.payload.content),
            **({"origin": source.issued.event.origin.model_dump(mode="json")} if guard.origin_profile in SERVER_PROFILES else {})}


def _read_result(guard, row):
    owner = _owner()
    host, port = owner.formal_host, owner.workspace_runtime
    with host.identity.authenticated_operation():
        state = _local(guard, owner)
        record = owner.app.runtime_state.run_repository.get(row["run_id"])
        source = port.store.source_for_event(record.root_event, inspect_only=True)
        _require(source is not None and source.run_id == row["run_id"])
        source.require_current(state)
        _require(source.authority.get("client_version") == CLIENT_VERSION and source.origin_route_version == ROUTE_VERSION
            and source.issued is not None and source.issued.delivery.recipient_actor_ref == guard.routes["recipient_actor_ref"]
            and source.issued.delivery.target_source_ref.model_dump(mode="json") == guard.routes["target_source_ref"])
        if guard.origin_profile in SERVER_PROFILES:
            _require_server_source(guard, owner, state, record, source)
            _require(source.incoming["event_id"] == row["event_id"]
                and source.incoming["conversation"] == guard.expected_conversation(row["case_id"])
                and source.incoming["conversation"]["id"] == row["conversation_id"])
        else:
            source.require_native_person(host.identity)
        if record.state.status.value != "completed":
            return None
        deliveries = owner.app.runtime.inspect_run_responses(row["run_id"])
        if not deliveries or any(item.status.value != "delivered" for item in deliveries):
            return None
        matches, originals = [], []
        media = guard.media_case(row["case_id"])
        reply_kind = guard.intent["cases"][row["case_id"]].get("meme_reply")
        for item in deliveries:
            response = item.response
            _require(response is not None and str(response.run_id) == row["run_id"] and response.inbound_event_id == record.root_event.event_id
                and response.reply_target == record.root_event.reply_target)
            if media:
                kinds = [part.kind for part in response.items]
                if reply_kind == "animated_original" and response.kind.value == "progress" and kinds == ["attachment"] \
                        and _meme_attachment_matches(response.items[0].attachment, "animated", "original"):
                    originals.append(guard.public_media_preparation(port, source, response, item.prepared_delivery))
                    continue
                expected = guard.intent["cases"][row["case_id"]]
                if reply_kind == "animated_original":
                    if not (response.kind.value == "final" and kinds == ["text"] and response.items[0].text == expected["expected_reply"]):
                        continue
                elif not (response.kind.value == "final" and kinds == ["text", "attachment", "text"]
                        and response.items[0].text == expected["expected_reply"] + "\n"
                        and response.items[2].text == "END " + expected["nonce"]
                        and _meme_attachment_matches(response.items[1].attachment,
                            "static" if reply_kind == "static_small" else "animated", "small")):
                    continue
            elif (response.kind.value != "final" or not all(part.kind == "text" for part in response.items)
                    or "".join(part.text for part in response.items) != guard.intent["cases"][row["case_id"]]["expected_reply"]):
                continue
            prepared = port._prepared(source, response, item.prepared_delivery)
            authority = source.authority
            source_scope = {key: authority[key] for key in ("local_person_id", "local_device_id", "source_person_id",
                "source_device_id", "source_workspace_id", "recipient_actor_ref", "target_source_ref", "business_scope")}
            matches.append({"run_id": row["run_id"], "response_id": str(response.response_id), "publication_id": prepared["publication_id"],
                "output_sha256": prepared["output_sha256"], "status": "delivered", "reply_matched": True,
                "original_authority": {"auth_generation": authority["auth_generation"],
                    "auth_session_sha256": hashlib.sha256(authority["auth_session_id"].encode("utf-8")).hexdigest(),
                    "source_scope_sha256": hashlib.sha256(json.dumps(source_scope, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest(),
                    "provenance": "original_current_AcceptedWorkspaceSource_and_exact_runtime_delivered_publication"},
                **({"media_publications": [guard.public_media_preparation(port, source, response, item.prepared_delivery)]}
                    if media and reply_kind != "animated_original" else {})})
        _require(len(matches) <= 1 and len(originals) <= 1)
        if media:
            if not matches or len(originals) != (1 if reply_kind == "animated_original" else 0) or not guard.case_http_complete(row):
                return None
            matches[0]["media_publications"] = originals + matches[0].get("media_publications", [])
        return matches[0] if matches else None


def _prepared_claim_proof(guard, result):
    with guard.lock:
        row = dict(guard.rows.get(guard.prepared_hold_case, {}))
    if not row:
        return None
    value = _json(result, MAX_BODY)
    if value.get("ok") is False:
        return None
    matches = [item for item in value["deliveries"] if item.get("event_id") == row["event_id"]
        and item.get("conversation_id") == row["conversation_id"]]
    if not matches:
        return None
    owner = _owner()
    with owner.formal_host.identity.authenticated_operation():
        state = _local(guard, owner)
        record = owner.app.runtime_state.run_repository.get(row["run_id"])
        source = owner.workspace_runtime.store.source_for_event(record.root_event, inspect_only=True)
        _require(source is not None and source.run_id == row["run_id"] == str(record.state.run_id))
        source.require_current(state)
        _require(source.authority.get("client_version") == CLIENT_VERSION and source.origin_route_version == ROUTE_VERSION)
        _require_server_source(guard, owner, state, record, source)
        _require(source.incoming["event_id"] == row["event_id"]
            and source.incoming["conversation"] == guard.expected_conversation(row["case_id"])
            and source.incoming["conversation"]["id"] == row["conversation_id"])
        finals = []
        for item in matches:
            response = owner.app.runtime.inspect_response(item["response_id"]).response
            _require(response is not None and str(response.run_id) == row["run_id"]
                and response.inbound_event_id == record.root_event.event_id and response.reply_target == record.root_event.reply_target)
            if response.kind.value == "final":
                finals.append(item)
        if not finals:
            return None
        _require(len(finals) == 1)
        item = finals[0]
        _require(all(isinstance(item.get(key), str) and IDENTIFIER.fullmatch(item[key]) for key in ("response_id", "publication_id"))
            and isinstance(item.get("output_sha256"), str) and HEX.fullmatch(item["output_sha256"]))
        authority = source.authority
        source_tuple = {"local": dict(guard.routes["local"]), "source": {"person_id": authority["source_person_id"],
            "device_id": authority["source_device_id"], "workspace_id": authority["source_workspace_id"]},
            "origin": source.issued.event.origin.model_dump(mode="json"),
            "recipient_actor_ref": source.issued.delivery.recipient_actor_ref,
            "target_source_ref": source.issued.delivery.target_source_ref.model_dump(mode="json")}
    return {"case_id": row["case_id"], "old_pid": os.getpid(), "run_id": row["run_id"],
        **{key: item[key] for key in ("response_id", "publication_id", "event_id", "conversation_id", "output_sha256")},
        "source": source_tuple, "original_claim_return_observed": True, "returned_to_kotlin": False}


class _Guard:
    def __init__(self, *, admission_reader=None, ready_reader=None, result_reader=None, observation_reader=None):
        self.lock = threading.RLock()
        self.admission_reader = admission_reader or _read_admission
        self.ready_reader = ready_reader or _read_ready
        self.result_reader = result_reader or _read_result
        self.observation_reader = observation_reader or _read_observations
        self.intent = self.routes = None
        self.origin_profile = "personal"
        self.case_ids = ()
        self.binding = None
        self.intent_sha = None
        self.stage = "installed_unconfigured"
        self.armed = self.frozen = False
        self.permits, self.rows = {}, {}
        self.http_count = self.blocked = 0
        self.installed = False
        self.deferred_direct_bindings = {}
        self.terminal_receipts = {}
        self.terminal_candidates = {}
        self.deadline_binding = None
        self.response_gate = None
        self.prepared_hold_case = self.prepared_hold_proof = None
        self.prepared_hold_event = None
        self._wall_ms = lambda: int(time.time() * 1000)
        self._mono_ms = lambda: time.monotonic() * 1000

    def media_case(self, case):
        return self.intent["cases"][case].get("meme_reply") in MEME_REPLIES

    def case_http_complete(self, row):
        kind = self.intent["cases"][row["case_id"]].get("meme_reply")
        if kind == "animated_original":
            return row.get("meme_phase") == "complete" and row["http_count"] in {2, 3}
        return row["http_count"] == 1 and (kind is None or row.get("meme_phase") == "complete")

    @staticmethod
    def public_media_preparation(port, source, response, delivery):
        from mobile_workspace.contracts import digest
        from mobile_workspace.conversation_content import validate_content
        prepared = port._prepared(source, response, delivery)
        _require(set(prepared["output"]) == {"version", "content"} and prepared["output"]["version"] == 1)
        content = validate_content(prepared["output"]["content"])
        return {"response_id": str(response.response_id), "publication_id": prepared["publication_id"],
            "output_sha256": prepared["output_sha256"], "content": content,
            "content_sha256": digest(["yichen.conversation.content.v1", content])}

    def media_reply(self, case):
        _require(_meme_fixtures is not None and _meme_fixtures["round_id"] == self.intent["round_id"])
        profile, fixtures = _meme_fixtures["command_profile"], _meme_fixtures["fixtures"]
        directive = lambda key: profile["prefix"] + " " + profile["id"] + "\uff1a" + fixtures[key]["meme_id"]
        spec = self.intent["cases"][case]
        if spec["meme_reply"] == "animated_original":
            return spec["expected_reply"]
        return spec["expected_reply"] + "\n" + directive("static" if spec["meme_reply"] == "static_small" else "animated") + "\nEND " + spec["nonce"]

    def freeze(self):
        with self.lock:
            self.frozen = True
            self.permits.clear()
            self.stage = "frozen"
            if self.response_gate is not None and self.response_gate["state"] in {"armed", "held"}:
                self.response_gate["state"] = "cancelled"
                self.response_gate["first_failure"] = self.response_gate["first_failure"] or "guard_frozen_before_release"
                self.response_gate["_event"].set()

    def deny(self):
        import httpx
        with self.lock:
            self.blocked += 1
            self.freeze()
        raise httpx.HTTPError("pdi.simulated.request_rejected") from None

    def configure(self, intent_json, routes_json, package_sha, intent_sha, binding_json):
        _require(self.intent is None)
        binding = _json(binding_json, 4096)
        _require(type(binding) is dict and set(binding) == {"round_id", "intent_sha256", "routes_sha256",
            "model_guard_sha256", "release_apk_sha256", "windows_build_id"})
        _require(isinstance(binding["round_id"], str) and ROUND.fullmatch(binding["round_id"]))
        _require(all(isinstance(binding[key], str) and HEX.fullmatch(binding[key]) for key in binding if key != "round_id"))
        _require(intent_sha == binding["intent_sha256"] == hashlib.sha256(intent_json.encode("utf-8")).hexdigest()
            and binding["routes_sha256"] == hashlib.sha256(routes_json.encode("utf-8")).hexdigest()
            and binding["model_guard_sha256"] == hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
        intent, routes = _json(intent_json, 32768), _json(routes_json, 16384)
        server_profile = type(intent.get("schema_version")) is int and intent["schema_version"] in {4, 5}
        creator_profile = server_profile and intent["schema_version"] == 5
        _require(set(intent) == {"schema_version", "round_id", "state", "evidence_class", "real_model_provider_calls_allowed",
            "original_harness_budgets_and_trigger_unchanged", "prefix", "windows_build_id", "android_release_apk_sha256",
            "client_version", "host", "phone", "cases", "boundaries"} | ({"origin_profile"} if server_profile else set()))
        _require(type(intent["schema_version"]) is int and intent["schema_version"] in {2, 3, 4, 5} and intent["state"] == "prepared_not_sent"
            and intent["real_model_provider_calls_allowed"] is False and intent["evidence_class"] == EVIDENCE
            and intent["original_harness_budgets_and_trigger_unchanged"] is True and intent["client_version"] == CLIENT_VERSION)
        _require(package_sha == intent["android_release_apk_sha256"] == binding["release_apk_sha256"]
            and intent["windows_build_id"] == binding["windows_build_id"] and intent["round_id"] == binding["round_id"]
            and set(intent["boundaries"]) == BOUNDARIES and all(value is True for value in intent["boundaries"].values()))
        _require(set(routes) == {"schema_version", "round_id", "client_version", "local", "source", "sender_actor",
            "recipient_actor_ref", "target_source_ref", "conversations"} | ({"origin"} if server_profile else set())
            and type(routes["schema_version"]) is int and routes["schema_version"] == intent["schema_version"]
            and routes["round_id"] == intent["round_id"] and routes["client_version"] == CLIENT_VERSION)
        _require(set(intent["phone"]) == {"device_id", "workspace_id"})
        local = {"person_id": intent["host"]["person_id"], **intent["phone"]}
        _native_tuple(intent["host"])
        _native_tuple(local)
        case_ids = SERVER_CASES if server_profile else CASES if intent["schema_version"] == 2 else ("group",)
        if creator_profile:
            _require(type(intent["cases"]) is dict and intent["cases"] and set(intent["cases"]) <= set(SERVER_CASES))
            case_ids = tuple(case for case in SERVER_CASES if case in intent["cases"])
        _require(routes["local"] == local and routes["source"] == intent["host"] and set(routes["conversations"]) == set(case_ids))
        _require(local["device_id"] != intent["host"]["device_id"]
            and isinstance(routes["recipient_actor_ref"], str) and re.fullmatch(r"[0-9a-f]{32}", routes["recipient_actor_ref"])
            and routes["target_source_ref"] == {"person_id": local["person_id"], "device_id": local["device_id"],
                "source_workspace_id": local["workspace_id"], "software_id": "beichen"})
        if server_profile:
            remote = routes["source"]
            native_owner = {"person_id": remote["person_id"], "device_id": remote["device_id"],
                "source_workspace_id": remote["workspace_id"], "native_principal_id": _principal(remote["person_id"], remote["device_id"])} if creator_profile else None
            _server_origin(routes["origin"], native_owner=native_owner)
            _require(intent["origin_profile"] == (SERVER_CREATOR_PROFILE if creator_profile else SERVER_PROFILE)
                and routes["sender_actor"] == {"kind": "user", "account_id": remote["person_id"] if creator_profile else routes["origin"]["actor_ref"]})
        else:
            _require(routes["sender_actor"] == {"kind": "user", "account_id": routes["source"]["person_id"]})
        prefix = intent["prefix"]
        _require(isinstance(prefix, str) and re.fullmatch(r"R16-ANDROID-SIMULATED-[0-9A-F]{32}", prefix)
            and set(intent["cases"]) == set(case_ids))
        nonces = set()
        for case in case_ids:
            spec = intent["cases"][case]
            _require(set(spec) == {"scene", "nonce", "expected_reply", "input_source", "allowed_reply_sources"}
                | ({"meme_reply"} if "meme_reply" in spec else set()))
            _require("meme_reply" not in spec or spec["meme_reply"] in MEME_REPLIES)
            if creator_profile and "meme_reply" in spec:
                _require(spec["meme_reply"] == CREATOR_MEME_REPLIES[case])
            nonce = spec["nonce"]
            _require(isinstance(nonce, str) and re.fullmatch(re.escape(prefix) + "-" + case.upper().replace("_", "-") + r"-[0-9A-F]{16,32}", nonce)
                and nonce not in nonces and spec["expected_reply"] == "ACK " + nonce
                and spec["scene"] == ("private" if case.endswith("private") else case)
                and spec["input_source"] == ("server_creator_human" if creator_profile else "server_human" if server_profile else "windows_human")
                and spec["allowed_reply_sources"] == ["phone"])
            nonces.add(nonce)
        media_kinds = [spec["meme_reply"] for spec in intent["cases"].values() if "meme_reply" in spec]
        _require(len(media_kinds) == len(set(media_kinds)))
        seen = set()
        for case in case_ids:
            route = routes["conversations"][case]
            if route.get("id") is None:
                _require(server_profile and case == "server_to_phone_private" and set(route) == {"id", "kind", "binding_policy", "input_sha256"}
                    and route["kind"] == "direct" and route["binding_policy"] == DEFERRED_DIRECT_POLICY
                    and isinstance(route["input_sha256"], str) and HEX.fullmatch(route["input_sha256"]))
            else:
                _require(set(route) == {"id", "kind"} and isinstance(route["id"], str) and re.fullmatch(r"[0-9a-f]{32}", route["id"])
                    and route["kind"] == ("direct" if case.endswith("private") else "group") and route["id"] not in seen)
                seen.add(route["id"])
            _require("phone" in intent["cases"][case]["allowed_reply_sources"] and intent["cases"][case]["expected_reply"] == "ACK " + intent["cases"][case]["nonce"])
        self.intent, self.routes, self.binding = intent, routes, binding
        self.origin_profile = SERVER_CREATOR_PROFILE if creator_profile else SERVER_PROFILE if server_profile else "personal"
        self.case_ids = case_ids
        self.intent_sha, self.stage = intent_sha, "installed_disarmed"

    def ready(self):
        if self.intent is None or self.frozen:
            return {"available": False, "quiet": False}
        try:
            value = self.ready_reader(self)
            _require(set(value) == {"available", "quiet"} and type(value["available"]) is bool and type(value["quiet"]) is bool)
            return value
        except Exception:
            return {"available": False, "quiet": False}

    def arm(self, round_id, intent_sha):
        self.check_dispatch_deadline()
        ready = self.ready()
        observations = self.observations()
        with self.lock:
            _require(self.intent is not None and not self.armed and not self.frozen and round_id == self.intent["round_id"] and intent_sha == self.intent_sha)
            _require(not any(self.media_case(case) for case in self.case_ids)
                or _meme_fixtures is not None and _meme_fixtures["round_id"] == round_id)
            self.check_dispatch_deadline()
            if not ready["available"] or not ready["quiet"] or not self.connected_ready(observations):
                return {"armed": False, "ready_to_arm": False, "stage": "not_ready"}
            self.armed, self.stage = True, "armed"
            return {"armed": True, "ready_to_arm": False, "stage": self.stage,
                "round_id": round_id, "intent_sha256": self.intent_sha}

    def active(self):
        self.check_dispatch_deadline()
        _require(self.armed and not self.frozen)

    def bind_recipe_deadline(self, round_id, intent_sha, recipe_sha, absolute_ms, maximum_ms, remaining_ms):
        with self.lock:
            _require(self.deadline_binding is None and self.intent is not None and not self.armed and not self.frozen
                and self.intent["schema_version"] in {2, 3, 4, 5} and round_id == self.intent["round_id"] and intent_sha == self.intent_sha
                and isinstance(recipe_sha, str) and HEX.fullmatch(recipe_sha)
                and all(type(value) is int for value in (absolute_ms, maximum_ms, remaining_ms))
                and 0 < remaining_ms <= maximum_ms <= 5_400_000)
            left = min(remaining_ms, absolute_ms - self._wall_ms())
            _require(0 < left <= 5_400_000)
            self.deadline_binding = {"round_id": round_id, "intent_sha256": intent_sha, "recipe_sha256": recipe_sha,
                "absolute_unix_ms": absolute_ms, "maximum_duration_ms": maximum_ms, "monotonic_deadline_ms": self._mono_ms() + left}
            return {"stage": "original_recipe_dispatch_deadline_bound_once", "absolute_unix_ms": absolute_ms,
                "maximum_remaining_ms": left, "extend_or_rebind_allowed": False}

    def check_dispatch_deadline(self):
        binding = self.deadline_binding
        if binding is not None and (self._wall_ms() >= binding["absolute_unix_ms"] or self._mono_ms() >= binding["monotonic_deadline_ms"]):
            self.freeze()
            _require(False)

    def arm_recipe(self, round_id, intent_sha, recipe_sha):
        _require(self.deadline_binding is not None and recipe_sha == self.deadline_binding["recipe_sha256"]
            and round_id == self.deadline_binding["round_id"] and intent_sha == self.deadline_binding["intent_sha256"])
        return self.arm(round_id, intent_sha)

    def arm_response_gate(self, case, recipe_sha):
        observed = self.observations()
        with self.lock:
            self.active()
            _require(self.origin_profile == SERVER_CREATOR_PROFILE and case == "public"
                and self.deadline_binding is not None and recipe_sha == self.deadline_binding["recipe_sha256"]
                and self.response_gate is None and case not in self.rows and self.connected_ready(observed))
            self.response_gate = {"kind": "accepted_before_off_response_gate_v1", "case_id": case, "state": "armed",
                "maximum_wait_ms": 10000, "first_failure": None, "accepted_run_id": None, "accepted_event_id": None,
                "normal_receiving_off_observed": False, "_event": threading.Event()}
        return self.response_gate_snapshot(case)

    def response_gate_snapshot(self, case):
        with self.lock:
            gate = self.response_gate
            _require(gate is not None and gate["case_id"] == case)
            result = {key: value for key, value in gate.items() if not key.startswith("_")}
            result["remaining_ms"] = max(0, int(gate["_deadline_mono_ms"] - self._mono_ms())) if gate["state"] == "held" else None
            return result

    def release_response_gate(self, case, recipe_sha):
        observed = self.observations()
        with self.lock:
            self.active()
            gate = self.response_gate
            _require(gate is not None and gate["case_id"] == case and gate["state"] == "held"
                and recipe_sha == self.deadline_binding["recipe_sha256"] and self._mono_ms() < gate["_deadline_mono_ms"]
                and observed["receive_observation_available"] and observed["receiving_enabled"] is False)
            gate.update(state="released", normal_receiving_off_observed=True, released_at_unix_ms=self._wall_ms())
            gate["_event"].set()
        return self.response_gate_snapshot(case)

    def wait_response_gate(self, proof):
        with self.lock:
            gate = self.response_gate
            if gate is None or gate["case_id"] != proof["case_id"]:
                return
            self.active()
            _require(gate["state"] == "armed")
            now = self._mono_ms()
            left = min(10000, self.deadline_binding["absolute_unix_ms"] - self._wall_ms(),
                self.deadline_binding["monotonic_deadline_ms"] - now)
            _require(left > 0)
            gate.update(state="held", accepted_run_id=proof["run_id"], accepted_event_id=proof["event_id"],
                held_at_unix_ms=self._wall_ms(), _deadline_mono_ms=now + left)
        # The original admission reader has returned: no identity, product or guard lock is held here.
        gate["_event"].wait(left / 1000)
        with self.lock:
            if gate["state"] == "held":
                gate.update(state="timed_out", first_failure=gate["first_failure"] or "response_gate_timeout")
                self.freeze()
            _require(gate["state"] == "released" and gate["normal_receiving_off_observed"] and not self.frozen)
            self.active()

    def observations(self):
        if self.intent is None:
            return _empty_observations()
        try:
            value = self.observation_reader(self)
            safe = {}
            for key in ("source_connected", "source_observation_available", "source_sessions_present", "receiving_enabled", "receive_observation_available"):
                _require(type(value.get(key)) is bool)
                safe[key] = value[key]
            safe["owner_health"] = _safe_health(value["owner_health"])
            if not safe["source_observation_available"]:
                safe["source_connected"] = False
            if not safe["receive_observation_available"]:
                safe["receiving_enabled"] = False
            return safe
        except Exception:
            return _empty_observations()

    @staticmethod
    def connected_ready(value):
        return value["source_observation_available"] and value["source_connected"] and value["receive_observation_available"] \
            and value["receiving_enabled"] and value["owner_health"]["available"]

    def admit(self, request):
        self.active()
        _require(request.operation.value == "chat" and isinstance(request.trace_id, str) and re.fullmatch(r"run_[0-9a-f]{32}", request.trace_id))
        envelope = request.reply_to.get("beichen_hub") if isinstance(request.reply_to, dict) else None
        _require(isinstance(envelope, dict) and envelope.get("run_id") == request.trace_id)
        value = self.admission_reader(self, request)
        _require(value["current"] is True and value["run_id"] == request.trace_id and value["local"] == self.routes["local"] and value["source"] == self.routes["source"])
        _require(value["peer_id"] == self.routes["source"]["device_id"] and value["actor_kind"] == "user"
            and value["actor_id"] == self.routes["sender_actor"]["account_id"]
            and value["client_version"] == self.routes["client_version"] and value["origin_route_version"] == ROUTE_VERSION
            and value["recipient_actor_ref"] == self.routes["recipient_actor_ref"] and value["target_source_ref"] == self.routes["target_source_ref"])
        if self.origin_profile in SERVER_PROFILES:
            _require(value["origin"] == self.routes["origin"])
        text = value["text"]
        _require(isinstance(text, str) and len(text.encode("utf-8")) <= 16384)
        matches = [case for case in self.case_ids if re.search(r"(?<![A-Za-z0-9_-])" + re.escape(self.intent["cases"][case]["nonce"]) + r"(?![A-Za-z0-9_-])", text)]
        _require(len(matches) == 1 and matches[0] in self.case_ids)
        case = matches[0]
        route = self.routes["conversations"][case]
        deferred = route.get("id") is None
        if deferred:
            # This token is set only after the original sealed AcceptedWorkspaceSource and native basis checks.
            _require(value.get("_accepted_source_authority") is _ORIGINAL_ACCEPTED_SOURCE_AUTHORITY
                and value.get("_accepted_input_sha256") == route["input_sha256"]
                and hashlib.sha256(text.encode("utf-8")).hexdigest() == route["input_sha256"]
                and type(value["conversation"]) is dict and set(value["conversation"]) == {"id", "kind"}
                and value["conversation"]["kind"] == "direct" and isinstance(value["conversation"]["id"], str)
                and re.fullmatch(r"[0-9a-f]{32}", value["conversation"]["id"]))
            with self.lock:
                existing = self.deferred_direct_bindings.get(case)
                _require(existing is None or existing["conversation_id"] == value["conversation"]["id"])
        else:
            _require(value["conversation"] == route)
        _require(isinstance(value["event_id"], str) and IDENTIFIER.fullmatch(value["event_id"]))
        proof = {"case_id": case, "run_id": request.trace_id, "event_id": value["event_id"], "conversation_id": value["conversation"]["id"],
            "nonce": self.intent["cases"][case]["nonce"]}
        if deferred: proof["_deferred_authority"] = _ORIGINAL_ACCEPTED_SOURCE_AUTHORITY
        self.active()
        return proof

    def expected_conversation(self, case):
        route = self.routes["conversations"][case]
        if route.get("id") is not None:
            return route
        with self.lock:
            binding = self.deferred_direct_bindings.get(case)
            _require(binding is not None)
            return {"id": binding["conversation_id"], "kind": "direct"}

    def commit_deferred_direct(self, proof):
        if "_deferred_authority" not in proof:
            return
        _require(proof["_deferred_authority"] is _ORIGINAL_ACCEPTED_SOURCE_AUTHORITY)
        case, conversation = proof["case_id"], proof["conversation_id"]
        _require(self.routes["conversations"][case]["id"] is None
            and all(route.get("id") != conversation for route in self.routes["conversations"].values()))
        previous = self.deferred_direct_bindings.get(case)
        if previous is None:
            self.deferred_direct_bindings[case] = {"case_id": case, "conversation_id": conversation,
                "provenance": "original_sealed_AcceptedWorkspaceSource_issued_event_conversation",
                "policy": DEFERRED_DIRECT_POLICY, "nonce_sha256": hashlib.sha256(proof["nonce"].encode("ascii")).hexdigest(),
                "actor_ref": self.routes["origin"]["actor_ref"], "recipient_actor_ref": self.routes["recipient_actor_ref"],
                "input_sha256": self.routes["conversations"][case]["input_sha256"]}
        else:
            _require(previous["conversation_id"] == conversation)

    def checkpoint_case(self, case):
        """Freeze an already delivered receipt, never a new authorization or pending output."""
        with self.lock:
            _require(case in self.case_ids and case in self.rows and self.case_http_complete(self.rows[case]))
            if case in self.terminal_receipts:
                return {"state": "historical_terminal_receipt_already_checkpointed", "receipt": dict(self.terminal_receipts[case])}
            self.active()
            row = dict(self.rows[case])
        ready = self.ready()
        if not (ready["available"] and ready["quiet"]):
            with self.lock: self.terminal_candidates.pop(case, None)
            return {"state": "not_terminal_or_owner_not_quiet"}
        # Deliberately use the original reader, not the injectable DTO unit-test callback.
        try:
            result = _read_result(self, row)
        except Exception:
            with self.lock: self.terminal_candidates.pop(case, None)
            raise
        if not (result and result["status"] == "delivered" and result["reply_matched"]):
            with self.lock: self.terminal_candidates.pop(case, None)
            return {"state": "not_terminal_or_owner_not_quiet"}
        now = time.monotonic()
        with self.lock:
            self.active()
            _require(self.rows[case] == row and case not in self.terminal_receipts)
            previous = self.terminal_candidates.get(case)
            if previous is None or previous["result"] != result:
                self.terminal_candidates[case] = {"result": result, "at": now}
                return {"state": "awaiting_one_second_stable_original_receipt_and_quiet"}
            if now - previous["at"] < 1.0:
                return {"state": "awaiting_one_second_stable_original_receipt_and_quiet"}
            terminal = {**result, "case_id": case, "event_id": row["event_id"],
                "conversation_id": row["conversation_id"], "historical_terminal_receipt": True, "current_source_claimed": False,
                "nonce_sha256": hashlib.sha256(row["nonce"].encode("ascii")).hexdigest(),
                "provenance": "two_stable_original_current_authority_exact_receipt_and_owner_quiet_observations",
                "in_memory_original_guard_only": True, "authorizes_new_case": False}
            self.terminal_receipts[case] = terminal
            del self.terminal_candidates[case]
            return {"state": "historical_terminal_receipt_checkpointed", "receipt": dict(terminal)}

    @staticmethod
    def offered_tool(payload, name):
        tools = [value["function"] for value in payload.get("tools", [])
            if value.get("type") == "function" and value.get("function", {}).get("name") == name]
        _require(len(tools) <= 1)
        return tools[0] if tools else None

    def media_turn(self, proof, payload, row):
        if self.intent["cases"][proof["case_id"]]["meme_reply"] != "animated_original":
            _require(row is None)
            return "final"
        phase = row.get("meme_phase") if row is not None else (
            "send" if self.offered_tool(payload, "beichen_memes_send") is not None else "describe")
        _require(phase in {"describe", "send", "final"})
        if row is not None:
            _require(row["http_count"] in {1, 2} and row["http_count"] < 3)
            expected = row["meme_last_call"]
            messages = payload.get("messages", [])
            calls = [value for value in messages if value.get("role") == "assistant" and value.get("tool_calls")]
            _require(calls and len(calls[-1]["tool_calls"]) == 1)
            echoed = calls[-1]["tool_calls"][0]
            _require(echoed.get("id") == expected["id"] and echoed.get("type") == "function"
                and echoed.get("function", {}).get("name") == expected["function"]["name"]
                and _json(echoed["function"]["arguments"], 4096) == _json(expected["function"]["arguments"], 4096)
                and messages[-1].get("role") == "tool" and messages[-1].get("tool_call_id") == expected["id"])
        if phase == "final":
            return phase
        name = "beichen_memes_send" if phase == "send" else "beichen_describe_capability"
        tool = self.offered_tool(payload, name)
        _require(tool is not None)
        schema = tool.get("parameters", {})
        _require(schema.get("type") == "object" and isinstance(schema.get("properties"), dict))
        if phase == "send":
            _require(set(schema["properties"]) == {"meme_id", "variant", "idempotency_key"}
                and set(schema.get("required", [])) == {"meme_id", "idempotency_key"}
                and schema["properties"]["variant"].get("enum") == ["small", "original"])
        else:
            _require("name" in schema["properties"] and "name" in schema.get("required", []))
        return phase

    def media_tool_call(self, proof, phase):
        if phase == "describe":
            name, arguments = "beichen_describe_capability", {"name": "beichen.memes.send", "target_kind": "tool"}
        else:
            _require(phase == "send" and _meme_fixtures is not None)
            name, arguments = "beichen_memes_send", {"meme_id": _meme_fixtures["fixtures"]["animated"]["meme_id"],
                "variant": "original", "idempotency_key": "meme-" + proof["nonce"]}
        return {"id": "pdi_meme_" + hashlib.sha256((proof["nonce"] + phase).encode("ascii")).hexdigest()[:24],
            "type": "function", "function": {"name": name, "arguments": json.dumps(arguments, separators=(",", ":"))}}

    @contextmanager
    def permission(self, adapter, request, stream):
        import httpx
        key = None
        try:
            if _sticker_expectations and getattr(self, "preparation_round", None) is not None:
                _observe_framework_sticker_run(request.trace_id, request)
            with self.lock:
                self.active()
            proof = self.admit(request)
            _require(adapter.api_variant == "openai_chat_completions" and adapter.channel.adapter in {"openai", "volcengine"})
            _require(request.route.channel_id == adapter.channel.channel_id)
            payload = adapter._chat_completions_payload(request, stream=stream)
            from mobile_channels import QueuedHttpTransport
            transport = adapter.transport.transport if isinstance(adapter.transport, QueuedHttpTransport) else adapter.transport
            url = transport.base_url.rstrip("/") + "/chat/completions"
            url_parts = httpx.URL(url)
            _require(url_parts.scheme == "https" and not url_parts.username and not url_parts.password and not url_parts.query and not url_parts.fragment)
            wire = httpx.Request("POST", url, json=payload).content
            _require(len(wire) <= MAX_BODY and proof["nonce"].encode("ascii") in wire)
            sha = hashlib.sha256(wire).hexdigest()
            key = (url, sha)
            with self.lock:
                self.active()
                _require(key not in self.permits)
                row = self.rows.get(proof["case_id"])
                media = self.media_case(proof["case_id"])
                phase = self.media_turn(proof, payload, row) if media else None
                if row is None:
                    self.commit_deferred_direct(proof)
                    row = {**{name: value for name, value in proof.items() if not name.startswith("_deferred_")},
                        "payload_sha256": sha, "http_count": 0, "delivered": False, "reply_matched": False}
                    self.rows[proof["case_id"]] = row
                else:
                    _require(media and all(row[name] == proof[name] for name in ("run_id", "event_id", "conversation_id", "nonce"))
                        and sha not in row.get("meme_payload_sha256", []))
                if media:
                    row.setdefault("meme_payload_sha256", []).append(sha)
                    row["meme_phase"] = phase
                self.permits[key] = (proof, request, phase)
        except Exception:
            self.deny()
        try:
            yield
        except Exception:
            self.freeze()
            raise
        finally:
            with self.lock:
                self.permits.pop(key, None)

    def handle(self, request):
        import httpx
        try:
            _require(request.method == "POST" and len(request.content) <= MAX_BODY)
            key = (str(request.url), hashlib.sha256(request.content).hexdigest())
            with self.lock:
                self.active()
                permit = self.permits.pop(key, None)
                _require(permit is not None)
            proof, original, phase = permit
            _require(self.admit(original) == proof)
            payload = json.loads(request.content)
            reply = self.media_reply(proof["case_id"]) if phase == "final" else self.intent["cases"][proof["case_id"]]["expected_reply"]
            tool = self.media_tool_call(proof, phase) if phase in {"describe", "send"} else None
            with self.lock:
                self.active()
                self.http_count += 1
                row = self.rows[proof["case_id"]]
                row["http_count"] += 1
                if phase is not None:
                    row["meme_phase"] = {"describe": "send", "send": "final", "final": "complete"}[phase]
                    if tool is not None:
                        row["meme_last_call"] = tool
            self.wait_response_gate(proof)
            identity = "simulated_" + key[1][:24]
            finish = "tool_calls" if tool is not None else "stop"
            message = {"role": "assistant", "content": None, "tool_calls": [tool]} if tool is not None \
                else {"role": "assistant", "content": reply}
            if payload.get("stream") is True:
                delta = {"tool_calls": [{"index": 0, **tool}]} if tool is not None else {"content": reply}
                events = [{"id": identity, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                    {"id": identity, "choices": [{"index": 0, "delta": {}, "finish_reason": finish}]}]
                body = "".join("data: " + json.dumps(event) + "\n\n" for event in events) + "data: [DONE]\n\n"
                return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode("utf-8"), request=request)
            return httpx.Response(200, json={"id": identity, "choices": [{"index": 0, "finish_reason": finish,
                "message": message}]}, request=request)
        except Exception:
            self.deny()

    def install(self):
        import httpx
        _require(not self.installed)
        self.installed = True
        sync_init, async_init, sync_send, async_send = httpx.Client.__init__, httpx.AsyncClient.__init__, httpx.Client.send, httpx.AsyncClient.send
        guard = self
        def options(kwargs):
            kwargs.update(transport=httpx.MockTransport(guard.handle), mounts={}, proxy=None, trust_env=False, follow_redirects=False, event_hooks={})
        def init(client, *args, **kwargs):
            options(kwargs); sync_init(client, *args, **kwargs)
            client._pdi_simulated_guard = guard
            client._pdi_simulated_transport = client._transport
        def async_client_init(client, *args, **kwargs):
            options(kwargs); async_init(client, *args, **kwargs)
            client._pdi_simulated_guard = guard
            client._pdi_simulated_transport = client._transport
        def checked(client):
            if getattr(client, "_pdi_simulated_guard", None) is not guard or client._transport is not getattr(client, "_pdi_simulated_transport", None) or not isinstance(client._transport, httpx.MockTransport) or any(client._mounts.values()):
                guard.deny()
        def send(client, *args, **kwargs):
            checked(client)
            return sync_send(client, *args, **kwargs)
        async def async_client_send(client, *args, **kwargs):
            checked(client)
            return await async_send(client, *args, **kwargs)
        httpx.Client.__init__, httpx.AsyncClient.__init__, httpx.Client.send, httpx.AsyncClient.send = init, async_client_init, send, async_client_send
        from core.llm_core.remote_call.providers.openai.adapter import OpenAIAdapter
        from core.llm_core.remote_call.providers.volcengine.adapter import VolcengineAdapter
        execute, stream, volc_execute = OpenAIAdapter.execute, OpenAIAdapter.stream, VolcengineAdapter.execute
        def execute_guard(adapter, request, progress=None, resume_state=None):
            with guard.permission(adapter, request, False):
                return execute(adapter, request, progress, resume_state)
        def stream_guard(adapter, request):
            with guard.permission(adapter, request, True):
                yield from stream(adapter, request)
        def volc_guard(adapter, request, progress=None, resume_state=None):
            if request.operation.value != "chat":
                guard.deny()
            return volc_execute(adapter, request, progress, resume_state)
        OpenAIAdapter.execute, OpenAIAdapter.stream, VolcengineAdapter.execute = execute_guard, stream_guard, volc_guard

    def install_prepared_hold(self, case):
        import android_bridge
        _require(case == "public" and self.origin_profile == SERVER_CREATOR_PROFILE and not self.armed
            and not self.frozen and self.prepared_hold_case is None)
        self.prepared_hold_case, self.prepared_hold_event = case, threading.Event()
        original, guard = android_bridge.workspace_invoke, self
        def workspace_invoke(operation, payload_json):
            result = original(operation, payload_json)
            if operation == "claim_outbound":
                proof = _prepared_claim_proof(guard, result)
                if proof is not None:
                    del result
                    with guard.lock:
                        _require(guard.prepared_hold_proof is None and guard.rows[case]["http_count"] == guard.http_count == 1
                            and guard.blocked == 0 and not guard.frozen)
                        guard.prepared_hold_proof = proof
                        guard.freeze()
                    # Original decorated call and proof validation have released all product locks.
                    guard.prepared_hold_event.wait()
                    raise RuntimeError("pdi.simulated.prepared_hold_not_releasable")
            return result
        android_bridge.workspace_invoke = workspace_invoke

    def prepared_hold_snapshot(self):
        with self.lock:
            proof = None if self.prepared_hold_proof is None else dict(self.prepared_hold_proof)
            http_count, blocked = self.http_count, self.blocked
        if proof is None:
            return None
        try:
            record = _owner().app.runtime_state.run_repository.get(proof["run_id"])
            _require(str(record.state.run_id) == proof["run_id"])
            status = record.state.status.value
        except Exception:
            status = "observation_unavailable"
        return {**proof, "state": "held" if status == "completed" and http_count == 1 and blocked == 0 else "awaiting_completed_original_run",
            "run_status": status, "mock_http_requests": http_count, "blocked_requests": blocked}

    def snapshot(self):
        try: self.check_dispatch_deadline()
        except ValueError: pass  # Readonly history stays readable after new admissions close.
        observations = self.observations()
        ready = self.ready()
        with self.lock:
            rows = [dict(self.rows[case]) for case in self.case_ids if case in self.rows]
            direct_bindings = [dict(value) for value in self.deferred_direct_bindings.values()]
            terminals = {case: dict(value) for case, value in self.terminal_receipts.items()}
        observation_available = True
        try:
            for row in rows:
                result = terminals.get(row["case_id"]) or self.result_reader(self, row)
                if row["case_id"] in terminals:
                    row["historical_terminal_receipt"] = terminals[row["case_id"]]
                    row["current_source_claimed"] = False
                if result is None:
                    continue
                _require(result.get("run_id") == row["run_id"] and result.get("status") == "delivered" and result.get("reply_matched") is True)
                _require(all(isinstance(result.get(key), str) and IDENTIFIER.fullmatch(result[key]) for key in ("response_id", "publication_id")))
                _require(isinstance(result.get("output_sha256"), str) and HEX.fullmatch(result["output_sha256"]))
                row.update({key: result[key] for key in ("response_id", "publication_id", "output_sha256", "status", "reply_matched")})
                if "media_publications" in result:
                    row["media_publications"] = result["media_publications"]
                row["delivered"] = True
        except Exception:
            observation_available = False
        with self.lock:
            stage, armed, frozen, blocked, http_count = self.stage, self.armed, self.frozen, self.blocked, self.http_count
            round_id = self.intent["round_id"] if self.intent else None
            intent_sha = self.intent_sha
        return {"schema_version": 1, "evidence_class": "SIMULATED_MODEL_REAL_AUTHENTICATED_TRANSPORT", "stage": stage,
            "round_id": round_id, "intent_sha256": intent_sha,
            "armed": armed, "frozen": frozen, "preflight_available": ready["available"],
            "ready_to_arm": not armed and not frozen and ready["available"] and ready["quiet"] and self.connected_ready(observations),
            "owner_quiet": ready["available"] and ready["quiet"] and observations["owner_health"]["available"],
            "observation_available": observation_available,
            "complete": observation_available and ready["available"] and ready["quiet"] and observations["owner_health"]["available"]
                and not frozen and blocked == 0 and bool(self.case_ids) and len(rows) == len(self.case_ids)
                and http_count == sum(row["http_count"] for row in rows)
                and all(row["delivered"] and row["reply_matched"] and self.case_http_complete(row) for row in rows),
            "mock_http_requests": http_count, "blocked_requests": blocked,
            "real_provider_http_requests": 0, "cases": rows,
            "deferred_direct_bindings": direct_bindings,
            "accepted_response_gate": None if self.response_gate is None else self.response_gate_snapshot(self.response_gate["case_id"]),
            **({"prepared_outbound_hold": self.prepared_hold_snapshot()} if self.prepared_hold_case is not None else {}),
            "recipe_dispatch_deadline": None if self.deadline_binding is None else {
                "absolute_unix_ms": self.deadline_binding["absolute_unix_ms"],
                "maximum_duration_ms": self.deadline_binding["maximum_duration_ms"],
                "recipe_sha256": self.deadline_binding["recipe_sha256"], "extend_or_rebind_allowed": False}, **observations}


def install_json(intent_json, routes_json, package_sha, intent_sha, binding_json=None, hold_prepared_case=""):
    global _guard
    if _guard is not None:
        _guard.freeze()
        return json.dumps(_guard.snapshot())
    _guard = _Guard()
    _guard.install()
    try:
        _guard.configure(intent_json, routes_json, package_sha, intent_sha, binding_json)
        if hold_prepared_case:
            _guard.install_prepared_hold(hold_prepared_case)
    except Exception:
        _guard.freeze()
    return json.dumps(_guard.snapshot())


def arm_json(round_id, intent_sha):
    if _guard is None:
        return json.dumps({"armed": False, "ready_to_arm": False, "stage": "not_installed"})
    try:
        return json.dumps(_guard.arm(round_id, intent_sha))
    except Exception:
        _guard.freeze()
        return json.dumps({"armed": False, "ready_to_arm": False, "stage": "frozen"})


def snapshot_json():
    return json.dumps(_guard.snapshot() if _guard else {"ready_to_arm": False, "complete": False, "stage": "not_installed"})


def checkpoint_case_json(case):
    _require(_guard is not None)
    return json.dumps(_guard.checkpoint_case(case))


def bind_recipe_deadline_json(round_id, intent_sha, recipe_sha, absolute_ms, maximum_ms, remaining_ms):
    _require(_guard is not None)
    return json.dumps(_guard.bind_recipe_deadline(round_id, intent_sha, recipe_sha, absolute_ms, maximum_ms, remaining_ms))


def arm_recipe_json(round_id, intent_sha, recipe_sha):
    _require(_guard is not None)
    return json.dumps(_guard.arm_recipe(round_id, intent_sha, recipe_sha))


def arm_response_gate_json(case, recipe_sha):
    _require(_guard is not None)
    return json.dumps(_guard.arm_response_gate(case, recipe_sha))


def response_gate_snapshot_json(case):
    _require(_guard is not None)
    return json.dumps(_guard.response_gate_snapshot(case))


def release_response_gate_json(case, recipe_sha):
    _require(_guard is not None)
    return json.dumps(_guard.release_response_gate(case, recipe_sha))


def freeze_json():
    if _guard is not None:
        _guard.freeze()
    return snapshot_json()


def install_preparation_json(round_id, package_sha, expected_package_sha, grant_fault_json="null"):
    """No source placeholders, no model route and no arm operation in this process."""
    global _guard
    _require(_guard is None and isinstance(round_id, str) and ROUND.fullmatch(round_id)
        and isinstance(package_sha, str) and HEX.fullmatch(package_sha)
        and package_sha == expected_package_sha)
    _guard = _Guard()
    _guard.install()
    _guard.freeze()
    _guard.preparation_round = round_id
    fault = _json(grant_fault_json, 2048)
    if fault is not None:
        _require(type(fault) is dict and set(fault) == {"person_id", "device_id", "server_id", "workspace_id", "member_id"}
            and all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{" + ("64" if key == "person_id" else "32") + r"}", value)
                for key, value in fault.items()))
        digest = hashlib.sha256(b"yichen.server.account.credential.v1\0")
        for key in ("person_id", "device_id", "workspace_id", "member_id"):
            field = fault[key].encode("ascii")
            digest.update(len(field).to_bytes(8, "little")); digest.update(field)
        reference = "serveraccount." + digest.hexdigest()
        proof = {"boundary": "real_java_server_account_replace_return", "fired": False,
            "source": dict(fault), "real_success_count": 0, "injected_failure_count": 0,
            "reference_sha256": hashlib.sha256(reference.encode("ascii")).hexdigest(),
            "java_return_code": None, "python_return_code": None, "secret_payload_observed": False}
        _guard.server_grant_return_fault = proof
        import android_bridge
        initialize = android_bridge.identity_initialize
        class GrantReturnStore:
            def __init__(self, delegate):
                self.delegate = delegate
            def __getattr__(self, name):
                return getattr(self.delegate, name)
            def replaceServerAccountGrant(self, selected_reference, secret):
                code = int(self.delegate.replaceServerAccountGrant(selected_reference, secret))
                if selected_reference == reference and code == 0:
                    proof["real_success_count"] += 1
                    if not proof["fired"]:
                        proof.update(fired=True, java_return_code=0, python_return_code=3, injected_failure_count=1)
                        return 3
                return code
        def initialize_with_grant_return_fault(data_dir, secret_store, *args, **kwargs):
            return initialize(data_dir, GrantReturnStore(secret_store), *args, **kwargs)
        android_bridge.identity_initialize = initialize_with_grant_return_fault
    return preparation_snapshot_json()


def preparation_snapshot_json():
    _require(_guard is not None and getattr(_guard, "preparation_round", None)
        and _guard.frozen and not _guard.armed and _guard.intent is None)
    result = {"schema_version": 1, "stage": "preparation_only_all_model_http_blocked",
        "evidence_class": "READ_ONLY_PREPARATION_NOT_AI_TRANSPORT_PASS",
        "round_id": _guard.preparation_round, "armed": False, "frozen": True,
        "mock_http_requests": _guard.http_count, "blocked_requests": _guard.blocked,
        "real_provider_http_requests": 0, "source_or_actor_fabricated": False,
        "public_identity": None, "owner_health": {"available": False}, "source_sessions": []}
    if hasattr(_guard, "server_grant_return_fault"):
        result["server_grant_return_fault"] = dict(_guard.server_grant_return_fault)
    try:
        import android_bridge
        from mobile_workspace import identity_port
        owner = android_bridge._owner
        if owner is not None:
            identity = owner.formal_host.identity
            with identity.authenticated_operation():
                public = identity.workspace_public_credential()
                state = identity.status()
                _require(state.get("authenticated") is True and public.get("native_generation") == state.get("generation"))
                result["public_identity"] = {key: public[key] for key in ("person_id", "device_id", "source_workspace_id", "native_generation")}
                result["owner_health"] = _safe_health(owner.workspace_runtime._owner_diagnostics())
                with identity_port._LOCK:
                    handles = tuple(identity_port._SESSIONS.get(identity, {}))
                _require(len(handles) <= 32)
                # Only public tuples from original currently-authorized sessions are exported.
                # Handles, native principals, grants and captured event bodies stay private.
                for handle in handles:
                    session = identity_port.authorize_session(identity, handle)
                    result["source_sessions"].append({"source": {"person_id": session.source_person_id,
                        "device_id": session.source_device_id, "workspace_id": session.source_workspace_id},
                        "local": {"person_id": session.local_person_id, "device_id": session.local_device_id,
                            "workspace_id": session.local_workspace_id}, "same_owner": session.same_owner,
                        "transport": session.transport, "client_version": session.client_version,
                        "auth_generation": session.auth_generation, "expires_at_unix_ms": session.expires_at_unix_ms,
                        "provenance": "original_identity_port_authorize_session"})
                result["source_session_count"] = len(handles)
    except Exception:
        result["observation_error"] = "pdi.preparation.public_owner_not_ready"
    return json.dumps(result)


_CLEANUP_PROVENANCE = "original_android_bridge_locked_cleanup_lifecycle"


def _cleanup_lock(lock, acquired):
    _require(lock.acquire(False))
    acquired.append(lock)


def _cleanup_count(value):
    _require(type(value) is int and 0 <= value <= 1_000_000_000)
    return value


def _cleanup_driver(driver, references, acquired):
    references.append(driver)
    if driver is None:
        return {"presence": "absent"}
    _cleanup_lock(driver._lock, acquired)
    return {"presence": "present", "active_count": _cleanup_count(driver.active_count())}


def _cleanup_formal(host, references, bindings, acquired):
    references.append(host)
    if host is None:
        return {"presence": "absent"}
    _cleanup_lock(host._formal_activity_lock, acquired)
    _require(type(host._business_cleanup_failed) is bool and type(host._closed) is bool)
    app, manual, automatic = host.app, host._formal_manual, host._formal_automatic
    references.append(app)
    bindings.extend((host, name, ref) for name, ref in (("app", app), ("_formal_manual", manual), ("_formal_automatic", automatic)))
    return {"presence": "present", "formal_execution_active_count": _cleanup_count(host.formal_execution_active_count()),
        "business_cleanup_failed": host._business_cleanup_failed, "business_error_absent": host._business_error is None,
        "closed": host._closed, "app_bound": app is not None,
        "manual_driver": _cleanup_driver(manual, references, acquired),
        "automatic_driver": _cleanup_driver(automatic, references, acquired)}


def cleanup_lifecycle_snapshot_json():
    """Read existing lifecycle facts only; authentication and guard freeze do not prove quiet."""
    _require(_guard is not None)
    result = {"schema_version": 1, "stage": "fixed_cleanup_lifecycle_snapshot", "provenance": _CLEANUP_PROVENANCE,
        "identity_authenticated": None, "owner_health": {"available": False}, "lifecycle": {"available": False},
        "no_runtime_hosts": {"available": False}, "business_admission_allowed": False, "observation_stage": "bridge_lock"}
    acquired = []
    try:
        import android_bridge
        _cleanup_lock(android_bridge._lock, acquired)
        result["observation_stage"] = "bridge_references"
        names = ("_owner", "_formal_host", "_component_host", "_workbench_owner", "_component_workbench")
        owner, formal, component, workbench, component_workbench = captured = tuple(getattr(android_bridge, name) for name in names)
        close_failed, initialization_failure = android_bridge._formal_close_failed, android_bridge._formal_initialization_failure
        _require(type(close_failed) is bool)
        identity = android_bridge._identity
        result["observation_stage"] = "identity_status"
        state = identity.status()
        _require(type(state.get("authenticated")) is bool)
        references = [identity, *captured]
        bindings = [(android_bridge, "_identity", identity)]
        result["observation_stage"] = "formal"
        formal_facts = _cleanup_formal(formal, references, bindings, acquired)
        result["observation_stage"] = "component"
        component_facts = _cleanup_formal(component, references, bindings, acquired)
        result["observation_stage"] = "model_binding"
        consistent = (formal is None or formal.identity is identity) and (component is None or component.identity is identity)
        if owner is None:
            consistent = consistent and (formal is None or formal.app is None)
        else:
            runtime = owner.workspace_runtime
            references.extend((runtime, owner.app, owner.formal_host, runtime.owner, runtime.host,
                owner.formal_manual, owner.formal_automatic))
            bindings.extend((obj, name, getattr(obj, name)) for obj, name in ((owner, "workspace_runtime"),
                (owner, "app"), (owner, "formal_host"), (runtime, "owner"), (runtime, "host"),
                (owner, "formal_manual"), (owner, "formal_automatic")))
            consistent = (consistent and formal is not None and owner.formal_host is formal and owner.app is not None
                and formal.app is owner.app and runtime.owner is owner and runtime.host is formal
                and owner.formal_manual is formal._formal_manual and owner.formal_automatic is formal._formal_automatic)
        consistent = consistent and (component is None or component.app is None)
        workbench_facts = {"presence": "absent"}
        result["observation_stage"] = "workbench"
        if workbench is not None:
            # The original predicate re-enters these RLocks; it must never wait behind a lifecycle worker here.
            _cleanup_lock(workbench._operations, acquired)
            _cleanup_lock(workbench._lock, acquired)
            idle = workbench.identity_change_allowed()
            _require(type(idle) is bool)
            references.append(workbench.formal_host)
            bindings.append((workbench, "formal_host", workbench.formal_host))
            consistent = consistent and component is not None and workbench.formal_host is component
            workbench_facts = {"presence": "present", "identity_change_allowed": idle}
        component_workbench_facts = {"presence": "absent"}
        result["observation_stage"] = "component_workbench"
        if component_workbench is not None:
            _require(type(component_workbench.pending) is set and type(component_workbench.admission_unknown) is bool)
            consistent = consistent and component is not None and component_workbench.scope == component.scope
            component_workbench_facts = {"presence": "present", "pending_count": _cleanup_count(len(component_workbench.pending)),
                "admission_unknown": component_workbench.admission_unknown}
        result["observation_stage"] = "model_diagnostics"
        health = {"available": False} if owner is None else _safe_health(owner.workspace_runtime._owner_diagnostics())
        result["observation_stage"] = "reference_consistency"
        _require(all(getattr(android_bridge, name) is ref for name, ref in zip(names, captured)))
        _require(all(getattr(obj, name) is ref for obj, name, ref in bindings))
        _require(android_bridge._formal_close_failed is close_failed and android_bridge._formal_initialization_failure is initialization_failure)
        lifecycle = {"available": True, "provenance": _CLEANUP_PROVENANCE, "observed_under_bridge_lock": True,
            "bindings_consistent": consistent, "formal_close_failed": close_failed,
            "formal_initialization_failure_absent": initialization_failure is None,
            "reference_token": hashlib.sha256(":".join(str(id(ref)) for ref in references).encode("ascii")).hexdigest(),
            "model": {"presence": "absent" if owner is None else "present"}, "formal": formal_facts, "component": component_facts,
            "workbench": workbench_facts, "component_workbench": component_workbench_facts}
        # Keep only the last sample's references so allocator id reuse cannot merge different layers into two stable samples.
        _guard._cleanup_lifecycle_references = tuple(references)
        result.update(identity_authenticated=state["authenticated"], owner_health=health, lifecycle=lifecycle)
        if (state["authenticated"] is False and all(ref is None for ref in captured)
                and lifecycle["formal_close_failed"] is False and lifecycle["formal_initialization_failure_absent"]):
            result["no_runtime_hosts"] = {"available": True, "authenticated": False,
                "model_owner_absent": True, "formal_host_absent": True, "component_host_absent": True,
                "workbench_owner_absent": True, "formal_close_failed": False,
                "formal_initialization_failure_absent": True, "observed_under_bridge_lock": True,
                "provenance": "original_android_bridge_locked_preauth_no_runtime_hosts"}
        result["observation_stage"] = "complete"
    except Exception:
        result["observation_error"] = "pdi.cleanup.lifecycle_unavailable"
    finally:
        for lock in reversed(acquired):
            lock.release()
    return json.dumps(result)


def failed_cleanup_owner_health_json():
    """Compatibility entry: failed cleanup keeps its original frozen-guard precondition."""
    _require(_guard is not None and _guard.frozen)
    result = json.loads(cleanup_lifecycle_snapshot_json())
    result["stage"] = "fixed_failed_cleanup_owner_health"
    if "observation_error" in result:
        result["observation_error"] = "pdi.failed_cleanup.owner_health_unavailable"
    return json.dumps(result)
