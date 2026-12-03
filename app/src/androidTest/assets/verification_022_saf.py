"""Isolated, on-device SAF evidence. Synthetic contents and identifiers are not reported."""

import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

from mobile_document_files import DocumentFileError
from mobile_workspace_documents import WorkspaceDocumentFiles


_SESSION = "verification-022-saf"
_TEXT = "Yichen 0.2.2 SAF fixture\n"
_CODE = re.compile(r"mobile\.documents\.[a-z_]{1,80}\Z")
_PROFILE_METRICS = ("python_fstat", "python_sha256_create", "python_sha256_update", "python_sha256_finalize")
_NATIVE_METRICS = (
    "status_bridge", "create_text_bridge", "describe_bridge", "describe_saf",
    "open_bridge", "open_reproof_saf", "open_resolver",
)


def _ms(nanoseconds):
    return nanoseconds / 1_000_000


def _error(error):
    if isinstance(error, DocumentFileError) and _CODE.fullmatch(error.code):
        return error.code
    return None


class _DeliveryProfile:
    """Observe C-level checks on this Python thread without modifying imported modules."""

    def __init__(self):
        self.entries = {}
        self.totals = {}

    def __call__(self, frame, event, operation):
        if event not in {"c_call", "c_return", "c_exception"}:
            return
        module = frame.f_globals.get("__name__")
        if module not in {"mobile_workspace_documents", "mobile_document_files"}:
            return
        function = frame.f_code.co_name
        if operation is os.fstat and function in {"_source", "unchanged", "deliver_stream"}:
            key = "python_fstat"
        elif function == "deliver_stream" and operation is hashlib.sha256:
            key = "python_sha256_create"
        elif function == "deliver_stream":
            obj = getattr(operation, "__self__", None)
            if type(obj).__module__ not in {"_hashlib", "_sha2", "_sha256"}:
                return
            method = getattr(operation, "__name__", "")
            if method not in {"update", "hexdigest", "digest"}:
                return
            key = "python_sha256_update" if method == "update" else "python_sha256_finalize"
        else:
            return
        tracked = (id(frame), key)
        stamp = time.monotonic_ns()
        if event == "c_call":
            self.entries[tracked] = stamp
        else:
            started = self.entries.pop(tracked, None)
            if started is not None:
                count, duration = self.totals.get(key, (0, 0))
                self.totals[key] = count + 1, duration + stamp - started


def _metrics(native):
    return json.loads(str(native.metricsJson()))


def _report_counts(before, after, profile=None):
    counts = {}
    segments = {}
    for key in _NATIVE_METRICS:
        last = before.get(key, {})
        now = after.get(key, {})
        counts[key] = now.get("calls", 0) - last.get("calls", 0)
        segments[key] = now.get("elapsed_ms", 0) - last.get("elapsed_ms", 0) if counts[key] else None
    counts["provider_active_check_calls"] = after["provider_active_check_calls"] - before["provider_active_check_calls"]
    for key in _PROFILE_METRICS:
        observed = profile.totals.get(key) if profile else None
        counts[key] = observed[0] if observed else None
        segments[key] = _ms(observed[1]) if observed else None
    counts["supplier_internal_checks"] = None
    segments["supplier_internal_checks"] = None
    return {"counts": counts, "segments_ms": segments, "segments_can_overlap": True}


def _create(files, name):
    result = files.invoke("create_text", {"path": name, "text": _TEXT})
    expected_path = f"workfolder:{_SESSION}/{name}"
    if not (result.get("created") is True and result.get("path") == expected_path
            and result.get("size_bytes") == len(_TEXT.encode("utf-8"))):
        raise AssertionError("fixture_create_contract")
    return expected_path


def _deliver(files, path, **kwargs):
    return files.invoke("deliver_file", {"path": path, "media_type": "file"}, **kwargs)


def _valid_snapshot(root, result, name):
    expected = _TEXT.encode("utf-8")
    attachments = result.get("_response_attachments", [])
    if (result.get("status") != "queued_for_delivery" or result.get("filename") != name
            or result.get("size_bytes") != len(expected) or result.get("sha256") != hashlib.sha256(expected).hexdigest()
            or len(attachments) != 1):
        return False
    attachment = attachments[0]
    attachment_id = attachment.get("attachment_id", "")
    if re.fullmatch(r"att_[a-f0-9]{32}", attachment_id) is None:
        return False
    local = root / "deliveries" / (attachment_id + ".bin")
    locators = attachment.get("locators", [])
    return (attachment.get("filename") == name and len(locators) == 1
            and locators[0].get("kind") == "local_path" and locators[0].get("temporary") is True
            and locators[0].get("value") == str(local) and local.read_bytes() == expected)


def _first(root, files, native):
    before = _metrics(native)
    profile = _DeliveryProfile()
    started = time.monotonic_ns()
    create_ms, deliver_ms, path = None, None, None
    stage = "create_text"
    case = {"passed": False, "delivery_ack_observed": False}
    try:
        path = _create(files, "first.txt")
        create_ms = _ms(time.monotonic_ns() - started)
        stage = "deliver_file"
        deliver_start = time.monotonic_ns()
        previous = sys.getprofile()
        sys.setprofile(profile)
        try:
            result = _deliver(files, path)
        finally:
            sys.setprofile(previous)
            deliver_ms = _ms(time.monotonic_ns() - deliver_start)
        stage = "verify_private_snapshot"
        if not _valid_snapshot(root, result, "first.txt"):
            raise AssertionError("invalid_private_snapshot")
        case["passed"] = True
    except Exception as error:
        case.update(reason=stage, error_code=_error(error))
    case.update(_report_counts(before, _metrics(native), profile))
    case.update(elapsed_ms=_ms(time.monotonic_ns() - started), create_ms=create_ms, deliver_ms=deliver_ms)
    return case, path


def _cancel(root, files, native, first_path):
    if first_path is None:
        return {"passed": False, "elapsed_ms": None, "reason": "synthetic_source_unavailable", "counts": {}}
    started = time.monotonic_ns()
    before = _metrics(native)
    case = {"passed": False, "controlled_native_boundary": True, "real_slow_provider": False}
    snapshots = root / "deliveries"
    stage = "cancel_controlled_open"
    try:
        before_publications = set(snapshots.iterdir()) if snapshots.is_dir() else set()
        native.armSlowOpen()
        held_on_return = False
        cancelled = False
        try:
            _deliver(files, first_path, cancelled=native.shouldCancelSlowOpen)
        except DocumentFileError as error:
            held_on_return = bool(native.slowOpenStillHeld())
            cancelled = error.code == "mobile.documents.cancelled" and error.known_no_effect is True
            case["cancel_code"] = _error(error)
        finally:
            case["cancel_attempt_ms"] = _ms(time.monotonic_ns() - started)
            drained = bool(native.finishSlowOpen())
        timing = json.loads(str(native.slowOpenJson()))
        after_cancel = _metrics(native)
        cancelled_counts = _report_counts(before, after_cancel)["counts"]
        no_publication = before_publications == (set(snapshots.iterdir()) if snapshots.is_dir() else set())
        case.update(signal=timing, cancel_returned_while_boundary_held=held_on_return, native_drained=drained,
                    cancelled_attempt_saf_open_calls=cancelled_counts["open_resolver"],
                    cancelled_attempt_published_nothing=no_publication)
        cancel_passed = (cancelled and held_on_return and drained and no_publication
                         and timing["cancel_signal_received"] and cancelled_counts["open_resolver"] == 0)
        stage = "next_write_and_delivery"
        recovery_started = time.monotonic_ns()
        path = _create(files, "recovery.txt")
        result = _deliver(files, path)
        recovered = _valid_snapshot(root, result, "recovery.txt")
        case.update(recovery_ms=_ms(time.monotonic_ns() - recovery_started), next_write_and_read_back=recovered)
        case["passed"] = cancel_passed and recovered
        if not case["passed"]:
            case["reason"] = "cancel_contract" if not cancel_passed else stage
    except Exception as error:
        case.update(reason=stage, error_code=_error(error))
    case.update(_report_counts(before, _metrics(native)))
    case["elapsed_ms"] = _ms(time.monotonic_ns() - started)
    return case


def run(root, library, native):
    root = Path(str(root))
    files = WorkspaceDocumentFiles(root, str(library), native, _SESSION, 1)
    first, path = _first(root, files, native)
    return json.dumps({"B1": first, "B2": _cancel(root, files, native, path)}, separators=(",", ":"))
