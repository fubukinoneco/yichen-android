"""In-process platform adapter for the original formal-task execution kernel.

No desktop process or wire listener is started. Source preparation, task-local
tools, proposal artifacts, terminal validation and durable ACK remain upstream.
The coordinator owns the authoritative run; acceptance binds it before dispatch.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
import threading
from collections import OrderedDict
from dataclasses import fields as dataclass_fields
from pathlib import Path
from types import SimpleNamespace

from core.beichen_hub.sidecar_application import SidecarApplicationRuntime
from core.beichen_hub.sidecar_protocol import SidecarRequest
from core.beichen_hub.contracts import HubResponseKind, ResponseDeliveryStatus, response_id_for_emission
from core.beichen_hub.xingshi_graph.formal_analysis import (
    XingshiFormalArtifactStore, XingshiFormalTaskKind, XingshiFormalStepKind,
    formal_input_sha256, validate_formal_run_record, _sha256_json,
)
from xingshi_contracts import XingshiSourceConflict
from mobile_maintained_source import MaintainedSourceHandlers
from mobile_formal_projection import MobileFormalTaskCapabilityProvider, build_formal_prompt
from mobile_formal_context import FORMAL_CONTEXT_POLICY_VERSION, MobileFormalContextOwner
from mobile_formal_policy import current_policy_record, require_current_policy
from mobile_formal_policy import current_framework_graph
from core.beichen_hub.xingshi_graph.design_store import XINGSHI_FORMAL_DEFAULT_DESIGN_ID


_HANDLERS = {
    "xingshi.formal.binding": "_handle_xingshi_formal_binding",
    "xingshi.formal.prepare": "_handle_xingshi_formal_prepare",
    "xingshi.formal.submit": "_handle_xingshi_formal_submit",
    "xingshi.formal.poll": "_handle_xingshi_formal_poll",
    "xingshi.formal.cancel": "_handle_xingshi_formal_cancel",
    "xingshi.formal.failure_diagnostic": "_handle_xingshi_formal_failure_diagnostic",
    "xingshi.formal.reflection.target": "_handle_xingshi_formal_reflection_target",
    "xingshi.formal.reflection.task_preview": "_handle_xingshi_formal_reflection_task_preview",
    "xingshi.formal.reflection.prepare": "_handle_xingshi_formal_reflection_prepare",
    "xingshi.formal.reflection.submit_draft": "_handle_xingshi_formal_reflection_submit_draft",
    "xingshi.formal.artifact.put_chunk": "_handle_xingshi_formal_artifact_put_chunk",
    "xingshi.formal.artifact.seal": "_handle_xingshi_formal_artifact_seal",
    "xingshi.formal.artifact.read_chunk": "_handle_xingshi_formal_artifact_read_chunk",
}


class MobileFormalKernelError(RuntimeError):
    def __init__(self, code: str, *, retryable: bool = False):
        self.code = code
        self.retryable = retryable
        super().__init__(code)


def validate_cold_start_execution(business, scope, record, *, startup):
    """Read an old accepted binding only to authorize its cold-process stop."""
    from mobile_cold_start import require_cold_start_permit

    require_cold_start_permit(startup, scope, business.database)
    binding = business.get_execution(scope, beichen_run_id=str(record.state.run_id))
    root = record.root_event
    source = root.source.metadata
    if binding is None:
        raise MobileFormalKernelError("xingshi.formal.cold_start_execution_unbound")
    expected = {"formal_run_id": binding["formal_run_id"], "formal_job_id": binding["job_id"],
        "formal_step_id": binding["step_id"], "formal_attempt": binding["attempt"],
        "formal_input_sha256": binding["input_sha256"],
        "formal_source_manifest_sha256": binding["source_manifest_sha256"],
        "formal_reading_view_sha256": binding["reading_view_sha256"]}
    if (root.source.adapter != "xingshi_formal" or root.actor.external_id != scope.person_id
            or source.get("workspace_id") != scope.workspace_id
            or str(root.event_id) != binding["root_event_id"]
            or root.session.session_id != binding["session_id"]
            or any(source.get(key) != value for key, value in expected.items())):
        raise MobileFormalKernelError("xingshi.formal.cold_start_execution_mismatch")
    require_cold_start_permit(startup, scope, business.database)
    return binding


def _copy(value):
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


class _Responder:
    def __init__(self, *, max_output_bytes=4_194_304):
        self.max_output_bytes = max_output_bytes
        self.result = None
        self.error = None
        self.finished = False

    def complete(self, result):
        if self.finished:
            raise MobileFormalKernelError("xingshi.formal.response_already_finished")
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(encoded) > self.max_output_bytes:
            self.fail("xingshi.formal.response_exceeds_budget")
            return
        self.result = json.loads(encoded)
        self.finished = True

    def fail(self, code, *, retryable=False):
        if self.finished:
            raise MobileFormalKernelError("xingshi.formal.response_already_finished")
        safe = code if isinstance(code, str) and re.fullmatch(r"[a-z][a-z0-9_.]{1,160}", code) else "xingshi.formal.kernel_failed"
        self.error = MobileFormalKernelError(safe, retryable=bool(retryable))
        self.finished = True


class _SubmissionRuntime:
    def __init__(self, kernel, runtime_provider):
        self.kernel, self._runtime_provider = kernel, runtime_provider

    @property
    def runtime(self):
        return self._runtime_provider()

    def __getattr__(self, name):
        return getattr(self.runtime, name)

    def ack_response(self, response_id, *, consumer_id, lease_id, output_modality=None):
        return self.runtime.ack_response(response_id, consumer_id=consumer_id,
            lease_id=lease_id, output_modality=output_modality)

    def submit_event_with_acceptance(self, event, on_accepted=None, *, continuation_source_run_id=None):
        kernel = self.kernel
        kernel.authorize()
        metadata = dict(event.source.metadata)
        if (event.source.adapter != "xingshi_formal"
                or metadata.get("tool_policy") != "formal_long_task"
                or metadata.get("workspace_id") != kernel.scope.workspace_id):
            raise MobileFormalKernelError("xingshi.formal.submission_scope_invalid")
        kernel.business.get_run(kernel.scope, metadata["formal_run_id"])
        policy = require_current_policy(kernel.business, kernel.scope, metadata["formal_run_id"])
        metadata["managed_policy_version"] = policy["managed_policy_version"]
        metadata["mobile_formal_context_policy"] = FORMAL_CONTEXT_POLICY_VERSION
        metadata["beichen_trusted_host_scope"] = kernel.host.governance.trusted_host_scope(event.session.session_id)
        event = event.model_copy(update={"source": event.source.model_copy(update={"metadata": metadata})})
        kernel.contexts.attach()

        def accepted(submission):
            kernel.authorize()
            # A duplicate submission has a new caller event id. Persist the
            # accepted repository root instead, preserving its exact binding.
            root = self.runtime.get_run_record(submission.run_id).root_event
            source = root.source.metadata
            kernel.validate_input_root(root)
            kernel.business.bind_execution(kernel.scope, {
                "formal_run_id": source["formal_run_id"],
                "job_id": source["formal_job_id"],
                "step_id": source["formal_step_id"],
                "attempt": source["formal_attempt"],
                "beichen_run_id": str(submission.run_id),
                "input_sha256": source["formal_input_sha256"],
                "source_manifest_sha256": source["formal_source_manifest_sha256"],
                "reading_view_sha256": source["formal_reading_view_sha256"],
                "root_event_id": str(root.event_id),
                "session_id": root.session.session_id,
                "auth_generation": kernel.scope.auth_generation,
            })
            if on_accepted is not None:
                on_accepted(submission)

        from mobile_formal_scheduling import FormalTaskReference, MobileFormalBeichenRuntime
        runtime = self.runtime
        if type(runtime) is not MobileFormalBeichenRuntime:
            raise MobileFormalKernelError("xingshi.formal.scheduling_owner_unavailable")
        return runtime.submit_formal_event(event,
            task=FormalTaskReference(metadata["formal_run_id"], metadata["formal_job_id"]),
            on_accepted=accepted, continuation_source_run_id=continuation_source_run_id)


class _FormalWorkspaceView:
    def __init__(self, workspace):
        self.workspace = workspace

    def __getattr__(self, name):
        return getattr(self.workspace, name)

    def published_graph_for_design(self, design_id):
        if design_id == XINGSHI_FORMAL_DEFAULT_DESIGN_ID:
            return current_framework_graph()
        return self.workspace.published_graph_for_design(design_id)


class _ApplicationView:
    def __init__(self, application, runtime, *, current_stock=False):
        self.application, self.runtime = application, runtime
        self.current_stock = current_stock

    def __getattr__(self, name):
        if name == "xingshi_design_workspace" and self.current_stock:
            return _FormalWorkspaceView(self.application.xingshi_design_workspace)
        return getattr(self.application, name)


class _PollRuntimeView:
    def __init__(self, kernel, runtime):
        self.kernel, self.runtime = kernel, runtime

    def __getattr__(self, name):
        return getattr(self.runtime, name)

    def claim_responses(self, **kwargs):
        self.kernel.authorize()
        deliveries = self.runtime.claim_responses(**kwargs)
        self.kernel.authorize()
        return deliveries

    def ack_response(self, response_id, **kwargs):
        self.kernel.authorize()
        result = self.runtime.ack_response(response_id, **kwargs)
        self.kernel.authorize()
        return result


class _PollArtifactsView:
    def __init__(self, kernel):
        self.kernel = kernel

    def __getattr__(self, name):
        return getattr(self.kernel.artifacts, name)

    def save_outcome(self, job_ref, outcome):
        self.kernel.authorize()
        if outcome.get("state") == "failed" and outcome.get("response_id") is None:
            record = self.kernel._poll_pending_delivery(job_ref)
            if record is not None:
                # The original snapshot claim ACKs only the current FIFO head.
                # Pending delivery is not an immutable, unacknowledged failure.
                return {**job_ref.model_dump(mode="json"), "state": "pending",
                    "output_kind": None, "output": None, "output_ref": None,
                    "output_sha256": None, "error": None,
                    "beichen_status": record.state.status.value}
        return self.kernel.artifacts.save_outcome(job_ref, outcome)


class MobileFormalKernel:
    def __init__(self, root: Path, formal_host, application, business_store):
        if business_store is None:
            raise MobileFormalKernelError("xingshi.formal.business_store_unavailable")
        self.host = formal_host
        self.scope = formal_host.scope
        self.business = business_store
        self.application = application
        from mobile_formal_business_contract import MobileFormalArtifactStore, bind_mobile_formal_handler
        self.artifacts = MobileFormalArtifactStore(Path(root) / "formal_task_artifacts")
        self._handlers = {operation: bind_mobile_formal_handler(getattr(SidecarApplicationRuntime, method))
            for operation, method in _HANDLERS.items()}
        self._view = SimpleNamespace(
            application=_ApplicationView(application, _SubmissionRuntime(self, lambda: application.runtime), current_stock=True),
            xingshi_formal_artifacts=self.artifacts,
            yichen_bridge=None,
        )
        self.provider = MobileFormalTaskCapabilityProvider(lambda: self.artifacts, formal_host)
        self._source_handlers = MaintainedSourceHandlers(business_store, self.scope,
            prompt_builder=build_formal_prompt)
        self._validated_inputs = OrderedDict()
        self._input_lock = threading.RLock()
        self.contexts = MobileFormalContextOwner(self, Path(root) / "formal_context_metadata")
        self.contexts.attach()

    def formal_context_supported(self, beichen_run_id):
        record = self.application.runtime_state.run_repository.get(beichen_run_id)
        self.trusted_execution(beichen_run_id, record)
        return (record.root_event.source.metadata.get("mobile_formal_context_policy") == FORMAL_CONTEXT_POLICY_VERSION
            and current_policy_record(self.business, self.scope,
                record.root_event.source.metadata["formal_run_id"]) is not None)

    def formal_context_evidence(self, beichen_run_id):
        return self.contexts.evidence(beichen_run_id)

    def release_formal_context(self, beichen_run_id):
        return self.contexts.release(beichen_run_id)

    def authorize(self):
        # Never retain the identity lock across coordinator/provider locks or
        # model waiting. Each store write and task tool verifies live scope too.
        if self.host.scope != self.scope:
            raise MobileFormalKernelError("xingshi.formal.auth_scope_changed")
        self.host.governance.authorize(self.scope, action="xingshi.formal.execute")

    def _execution_binding(self, beichen_run_id):
        try:
            return self.business.get_execution(self.scope, beichen_run_id=beichen_run_id)
        except XingshiSourceConflict as error:
            # This storage exception has a shared class code; its exact reason
            # is carried in args. Do not normalize unrelated source conflicts.
            if error.args != ("xingshi.formal.execution_not_registered",):
                raise
            raise MobileFormalKernelError("xingshi.formal.execution_not_bound") from error

    def _poll_pending_delivery(self, job_ref):
        state = self.application.runtime_state
        record = state.run_repository.get(job_ref.beichen_run_id)
        self.trusted_execution(job_ref.beichen_run_id, record)
        validate_formal_run_record(record, job_ref)
        # inspect_run_responses decodes every historical payload. The original
        # SQLite owner permits bounded metadata reads without changing leases.
        database = state._database
        self.authorize()
        pending = database.read_one("""SELECT 1 FROM response_outbox
            WHERE run_id=? AND status IN ('pending','leased') LIMIT 1""",
            (job_ref.beichen_run_id,))
        if pending is not None:
            self.authorize()
            return record
        intent = record.terminal_response_intent
        if intent is not None:
            expected = str(response_id_for_emission(job_ref.beichen_run_id, intent.emission_key))
            row = database.read_one("""SELECT response_id,run_id,emission_key,status
                FROM response_outbox WHERE response_id=? OR (run_id=? AND emission_key=?) LIMIT 1""",
                (expected, job_ref.beichen_run_id, intent.emission_key))
            if row is None:
                # FAILED and its intent commit before the ERROR is enqueued.
                self.authorize()
                return record
            if (str(row["response_id"]) != expected or str(row["run_id"]) != str(job_ref.beichen_run_id)
                    or row["emission_key"] != intent.emission_key
                    or row["status"] not in {status.value for status in ResponseDeliveryStatus}):
                raise ValueError("xingshi.formal.response_delivery_invalid")
            if row["status"] in {"pending", "leased"}:
                self.authorize()
                return record
        self.authorize()
        return None

    def has_pending_delivery(self, beichen_run_id):
        self.authorize()
        binding = self._execution_binding(beichen_run_id)
        if (binding["auth_generation"] != self.scope.auth_generation
                or binding["auth_session_id"] != self.scope.auth_session_id):
            raise MobileFormalKernelError("xingshi.formal.execution_not_bound")
        pending = self.application.runtime_state._database.read_one("""SELECT 1 FROM response_outbox
            WHERE run_id=? AND status IN ('pending','leased') LIMIT 1""", (beichen_run_id,))
        self.authorize()
        return pending is not None

    def _bound_request(self, operation, payload):
        workspace = payload.get("workspace_id")
        if workspace is not None and workspace != self.scope.workspace_id:
            raise MobileFormalKernelError("xingshi.formal.workspace_mismatch")
        formal_run_id = payload.get("run_id")
        if formal_run_id is not None:
            run = self.business.get_run(self.scope, formal_run_id)
            if operation in {"xingshi.formal.prepare", "xingshi.formal.submit"}:
                require_current_policy(self.business, self.scope, formal_run_id)
            if operation == "xingshi.formal.prepare":
                if payload != self.business.prepare_payload(self.scope, formal_run_id):
                    raise MobileFormalKernelError("xingshi.formal.prepare_binding_mismatch")
            if operation == "xingshi.formal.submit":
                self.business.assert_model_step(self.scope, formal_run_id, payload.get("step_id"),
                    payload.get("source_manifest_sha256"), attempt=payload.get("attempt"))
                fields = ("job_id", "workspace_id", "task_kind", "period_key", "timezone_name",
                    "window_start_unix_ms", "window_end_exclusive_unix_ms", "generation",
                    "supersedes_run_id", "supersession_kind", "source_fingerprint_sha256",
                    "graph_hash", "binding_version", "prompt_bundle_hash", "source_manifest_sha256")
                source = self.business.get_source_binding(self.scope, formal_run_id)
                receipt = source["receipt"]
                view = (receipt["manifest"]["reading_view"]
                        if source["source_kind"] == "formal_memory_bundle" else receipt["reading_view"])
                expected = {
                    "actor_id": self.scope.person_id,
                    "channel_id": run["route"]["channel_id"],
                    "model_id": run["route"]["model_id"],
                    "route_generation": run["route"]["generation"],
                    "p0_policy_id": view["projection_policy_id"],
                    "p0_receipt_sha256": view["receipt_sha256"],
                    "source_manifest_ref": receipt["manifest"]["manifest_ref"] if "manifest" in receipt else None,
                    "source_batch_refs": [batch["batch_ref"] for batch in view["batches"]],
                    "target_journal_binding": receipt["bundle"]["target_journal_binding"],
                    "business_source_bundle": None if source["source_kind"] == "formal_memory_bundle" else receipt["bundle"],
                }
                if (any(payload.get(key) != run.get(key) for key in fields)
                        or any(payload.get(key) != value for key, value in expected.items())):
                    raise MobileFormalKernelError("xingshi.formal.submit_binding_mismatch")
        if operation == "xingshi.formal.reflection.task_preview":
            self.business.assert_model_step(self.scope, payload.get("formal_run_id"),
                payload.get("formal_step_id"), payload.get("daily_source_manifest_sha256"))
        beichen_run_id = payload.get("beichen_run_id")
        if beichen_run_id is not None:
            binding = self._execution_binding(beichen_run_id)
            if (binding is None or binding["auth_generation"] != self.scope.auth_generation
                    or binding["auth_session_id"] != self.scope.auth_session_id):
                raise MobileFormalKernelError("xingshi.formal.execution_not_bound")
            for field, stored in (("run_id", "formal_run_id"), ("job_id", "job_id"),
                                  ("step_id", "step_id"), ("attempt", "attempt"),
                                  ("input_sha256", "input_sha256"),
                                  ("source_manifest_sha256", "source_manifest_sha256")):
                if field in payload and payload[field] != binding[stored]:
                    raise MobileFormalKernelError("xingshi.formal.execution_binding_mismatch")
            self.trusted_execution(beichen_run_id,
                self.application.runtime_state.run_repository.get(beichen_run_id))

    def validate_input_root(self, root):
        """Re-use the original input hash with its real repository/artifact data."""
        key = str(root.event_id)
        with self._input_lock:
            saved = self._validated_inputs.get(key)
            if saved is not None and saved == root:
                self._validated_inputs.move_to_end(key)
                return
        try:
            source = root.source.metadata
            view = self.artifacts.load_reading_view(source["formal_reading_view_sha256"])
            if (_sha256_json({key: value for key, value in view.items() if key != "view_sha256"}) != view["view_sha256"]
                    or root.source.metadata.get("workspace_id") != self.scope.workspace_id
                    or root.actor.external_id != self.scope.person_id
                    or root.reply_target is None
                    or root.reply_target.address.get("input_sha256") != source["formal_input_sha256"]
                    or view["source_manifest_sha256"] != source["formal_source_manifest_sha256"]):
                raise ValueError("input binding")
            metadata = root.payload.metadata
            route = root.execution.model_route
            value = SimpleNamespace(
                job_id=source["formal_job_id"], run_id=source["formal_run_id"],
                step_id=source["formal_step_id"], attempt=source["formal_attempt"],
                workspace_id=source["workspace_id"], actor_id=root.actor.external_id,
                task_kind=XingshiFormalTaskKind(source["formal_task_kind"]),
                period_key=source["formal_period_key"], timezone_name=source["formal_timezone_name"],
                window_start_unix_ms=source["formal_window_start_unix_ms"],
                window_end_exclusive_unix_ms=source["formal_window_end_exclusive_unix_ms"],
                step_kind=XingshiFormalStepKind(source["formal_step_kind"]),
                graph_hash=metadata["graph_hash"], binding_version=metadata["binding_version"],
                prompt_bundle_hash=metadata["prompt_bundle_hash"],
                output_contract_version=source["formal_output_contract_version"],
                source_manifest_sha256=source["formal_source_manifest_sha256"],
                p0_policy_id=source["formal_p0_policy_id"],
                p0_receipt_sha256=source["formal_p0_receipt_sha256"],
                channel_id=route.channel_id, model_id=route.model_id,
                route_generation=source["formal_route_generation"],
                source_manifest_ref=source["formal_source_manifest_ref"],
                source_batch_refs=source["formal_source_batch_refs"],
            )
            if formal_input_sha256(value, view) != source["formal_input_sha256"]:
                raise ValueError("input hash")
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise MobileFormalKernelError("xingshi.formal.execution_input_binding_mismatch") from error
        # Per-kernel immutable accepted roots only: exact equality is required,
        # and callers still verify live scope, lease and attempt on every use.
        with self._input_lock:
            self._validated_inputs[key] = root.model_copy(deep=True)
            self._validated_inputs.move_to_end(key)
            while len(self._validated_inputs) > 8:
                self._validated_inputs.popitem(last=False)

    def _wire_payload(self, operation, payload):
        # The original handlers forbid inline frozen bundles even in-process.
        # Use their immutable transfer owner, not a modified materializer.
        fields = {
            "xingshi.formal.prepare": {
                "host_business_bundle": "prepare_host_business_bundle",
                "formal_memory_source_bundle": "prepare_formal_memory_source_bundle",
            },
            "xingshi.formal.submit": {
                "business_source_bundle": "submit_business_source_bundle",
                "reflection_evidence_bundle": "reflection_evidence_bundle",
            },
        }.get(operation, {})
        wire = dict(payload)
        for field, kind in fields.items():
            value = wire.pop(field, None)
            if value is not None:
                if field + "_artifact" in wire:
                    raise MobileFormalKernelError("xingshi.formal.transfer_binding_invalid")
                descriptor = self.artifacts.save_transfer_json(kind, value)
                # Existing content-addressed files are not rewritten by the
                # original owner. Verify the sealed bytes at this boundary.
                path = self.artifacts._transfer_sealed_path(kind, descriptor.artifact_sha256)
                self.artifacts._validate_sealed_transfer(descriptor, path)
                digest, total_bytes = hashlib.sha256(), 0
                with path.open("rb") as handle:
                    while chunk := handle.read(1_048_576):
                        total_bytes += len(chunk)
                        if total_bytes > descriptor.total_bytes:
                            raise MobileFormalKernelError("xingshi.formal.transfer_artifact_invalid")
                        digest.update(chunk)
                if total_bytes != descriptor.total_bytes:
                    raise MobileFormalKernelError("xingshi.formal.transfer_artifact_invalid")
                if digest.hexdigest() != descriptor.artifact_sha256:
                    raise MobileFormalKernelError("xingshi.formal.transfer_hash_mismatch")
                wire[field + "_artifact"] = descriptor.model_dump(mode="json")
        return wire

    def request(self, operation: str, payload: dict):
        if operation not in _HANDLERS or not isinstance(payload, dict):
            raise MobileFormalKernelError("xingshi.formal.kernel_operation_unavailable")
        payload = _copy(payload)
        self.authorize()
        self._bound_request(operation, payload)
        wire = self._wire_payload(operation, payload)
        self.authorize()
        responder = _Responder()
        request = SidecarRequest(request_id="android-formal-" + uuid.uuid4().hex,
            operation=operation, trace={}, payload=wire, max_output_bytes=4_194_304)
        envelope = {field.name: getattr(request, field.name) for field in dataclass_fields(request)}
        raw = json.dumps(envelope, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(raw) > 10_485_760:
            raise MobileFormalKernelError("xingshi.formal.request_exceeds_budget")
        if operation == "xingshi.formal.prepare":
            self._source_handlers.prepare(self._view, request, responder)
        elif operation == "xingshi.formal.submit":
            self._source_handlers.submit(self._view, request, responder)
        elif operation == "xingshi.formal.poll":
            view = SimpleNamespace(application=_ApplicationView(self.application,
                _PollRuntimeView(self, self._view.application.runtime)),
                xingshi_formal_artifacts=_PollArtifactsView(self), yichen_bridge=None)
            self._handlers["xingshi.formal.poll"](view, request, responder)
        else:
            handler = self._handlers[operation]
            handler(self._view, request, responder)
        self.authorize()
        if responder.error is not None:
            raise responder.error
        if not responder.finished:
            raise MobileFormalKernelError("xingshi.formal.response_incomplete")
        return responder.result

    def trusted_execution(self, run_id, record):
        self.authorize()
        binding = self._execution_binding(run_id)
        if (binding is None or binding["auth_generation"] != self.scope.auth_generation
                or binding["auth_session_id"] != self.scope.auth_session_id):
            raise MobileFormalKernelError("xingshi.formal.execution_not_bound")
        if record is None or str(record.state.run_id) != str(run_id):
            raise MobileFormalKernelError("xingshi.formal.execution_binding_mismatch")
        root = record.root_event
        source = root.source.metadata
        expected = {
            "formal_run_id": binding["formal_run_id"], "formal_job_id": binding["job_id"],
            "formal_step_id": binding["step_id"], "formal_attempt": binding["attempt"],
            "formal_input_sha256": binding["input_sha256"],
            "formal_source_manifest_sha256": binding["source_manifest_sha256"],
            "formal_reading_view_sha256": binding["reading_view_sha256"],
        }
        if (root.source.adapter != "xingshi_formal"
                or str(root.event_id) != binding["root_event_id"]
                or root.session.session_id != binding["session_id"]
                or any(source.get(field) != value for field, value in expected.items())):
            raise MobileFormalKernelError("xingshi.formal.execution_binding_mismatch")
        self.validate_input_root(root)
        self.authorize()
        return binding
