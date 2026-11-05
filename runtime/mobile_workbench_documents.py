"""App-private document actions adapted to the original Workbench package host."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import threading
import time

from workbench_bootstrap import bootstrap_workbench

bootstrap_workbench()

from core.yichen_llm_workbench.tool_package import ToolPackageManifest, ToolPackageTool, tool_package_digest
from core.yichen_llm_workbench.v2.budget import BudgetLimitVector, ToolAttemptReservationProfile
from core.yichen_llm_workbench.v2.contracts import ErrorEnvelope, _thaw_json_containers, canonical_json_bytes, canonical_sha256
from core.yichen_llm_workbench.v2.generated_digests import create_with_digests
from core.yichen_llm_workbench.v2.managed_runtime import ToolPackageRuntimeBinding, ToolPackageRuntimeHandlerBinding
from core.yichen_llm_workbench.v2.measurements import BudgetMeasurement, MeasuredBudgetVector, MeasurementProvenance, MeasurementSourceKind
from core.yichen_llm_workbench.v2.production_config import ManagedNonWebToolBundle
from core.yichen_llm_workbench.v2.task_runtime_state import RuntimeTaskStatus
from core.yichen_llm_workbench.v2.tool_artifacts import GenericPackageArtifactAckReceipt, GenericPackageHostError
from core.yichen_llm_workbench.v2.tools.generic_package_host import (
    ControllerCanonicalToolArtifactIngestor, GenericPackageBinaryAttachment,
    GenericPackageTransportResponse, GenericToolPackageHost,
)
from core.yichen_llm_workbench.v2.tools.package_adapter import ToolPackageDescriptorAdapter, ToolPackageExecutionBackend, ToolPackageV2HostResult
from mobile_document_files import (
    DocumentFiles, DocumentFileError, MAX_TEXT_BYTES, MAX_ARCHIVE_BYTES,
    MAX_ARCHIVE_ENTRY_BYTES, MAX_ARCHIVE_EXPANDED_BYTES, MAX_ARCHIVE_ENTRIES,
    MAX_ARCHIVE_NODES, MAX_ARCHIVE_DIRECTORY_BYTES, MAX_ARCHIVE_RATIO, ARCHIVE_BUFFER_BYTES,
)


PACKAGE_ID = "yichen.android.workbench.documents"
HOST_OPERATION = "yichen.android.workbench.documents.call"
HOST_AUTHORITY = "host:yichen.android.workbench.documents.v1"
RESULT_LIMITS = {"list": 16_384, "read_text": 524_288, "create_text": 8_192, "create_directory": 4_096,
    "archive_list": 65_536, "archive_extract": 4_096}
DESCRIPTIONS = {
    "list": "List one ordinary-document folder, at most 50 entries. Empty path lists the selected work folder plus a separate legacy_private list. Preserve returned workfolder: references exactly.",
    "read_text": "Read UTF-8 text, at most 64 KiB, using the exact returned workfolder: reference or an old private relative reference; return canonical text evidence.",
    "create_text": "Create new UTF-8 text, at most 64 KiB, in the selected Beichen work folder, then read it back and return its canonical product. Use the returned workfolder: path for later operations. Never replace, append or delete existing files; no private write fallback.",
    "create_directory": "Create one NEW folder in the selected Beichen work folder and preserve the returned workfolder: reference. Never rename, move or delete existing items.",
    "archive_list": "Inspect a locally uploaded ZIP in documents/uploads; return paged names, types and sizes only, never contents. ZIP <=16 MiB, <=256 entries, <=16 MiB/member, <=64 MiB expanded total, ratio <=100 above 1 MiB. Stored/Deflate only; reject encrypted, unsafe or link entries. No direct model file upload.",
    "archive_extract": "Extract a local ZIP in documents/uploads into exactly one NEW directory in the selected Beichen work folder. Same bounded safe ZIP rules; never replace, append or delete user documents. Return exact workfolder: target_directory and counts; explicitly call android_documents_read_text afterward to read UTF-8 <=64 KiB. No automatic script execution or model file upload.",
}
TOOL_TIMEOUTS = {name: 30_000 if name == "archive_extract" else 5_000 for name in DESCRIPTIONS}
_MAX_ATTEMPTS = 64
_MAX_CACHED_BYTES = 8 * 1024 * 1024
_ARGUMENT_BYTES_LIMIT = 6 * (MAX_TEXT_BYTES + 512) + 4096
_NO_WRITE_ERRORS = frozenset({"path_invalid", "arguments_invalid", "text_too_large", "already_exists", "cancelled", "platform_unavailable"})


@dataclass
class _Attempt:
    request: object
    key: tuple
    arguments_sha256: str
    reservation_bytes: int
    response: object = None
    transport_digests: set = field(default_factory=set)
    acknowledgements: dict = field(default_factory=dict)
    ack_commits: tuple | None = None

    def observe_transport(self, request):
        # An original observation can have a new transport digest. Keep the
        # last acknowledged one, not an unbounded history of timeouts.
        acknowledged = {key[1] for key in self.acknowledgements}
        self.transport_digests = {self.request.request_sha256, request.request_sha256, *acknowledged}


class WorkbenchDocumentAuthority:
    """Resolve transport control back to the actual issued Workbench Attempt."""

    def __init__(self, owner):
        self.owner = owner

    @contextmanager
    def authorize(self, request, control, *, settlement):
        owner = self.owner
        with owner.formal_host.identity.authenticated_operation():
            if owner.scope != owner.formal_host.scope or not settlement and not owner._active:
                raise PermissionError("mobile.workbench.document_identity_closed")
            owner.formal_host.governance.authorize(owner.scope, action="workbench.call")
            kernel = owner.host._kernel
            runtime = None if kernel is None else kernel._current_tool_runtime
            if runtime is None or kernel.coordinator is None:
                raise PermissionError("mobile.workbench.document_runtime_missing")
            with runtime._lock:
                active = runtime._active.get((request.execution_id, request.attempt_ref))
                if active is None:
                    raise PermissionError("mobile.workbench.document_attempt_not_current")
                backend, current, context = active
                descriptor = next((item for item in owner.documents.bundle.descriptors
                    if item.descriptor_ref == current.descriptor_ref), None)
                if (descriptor is None or owner.documents.bundle.backends.get(current.descriptor_ref) is not backend
                        or descriptor.origin.package_handler_ref != request.handler_ref
                        or descriptor.origin.package_host_operation != request.host_operation
                        or not runtime.authorizes_context(backend, current, context)
                        or not runtime.authorizes_control(control, context, allow_observation=settlement)
                        or request.operation == "reconcile" and (request.execution_id, request.attempt_ref) not in runtime._observing
                        or request.controller_request_sha256 != current.request_sha256
                        or request.current_owner_epoch != current.owner_epoch
                        or request.generation != current.generation or request.step_id != current.step_id
                        or request.idempotency_key != current.idempotency_key
                        or request.operation == "execute" and canonical_sha256(request.arguments) != canonical_sha256(current.arguments)):
                    raise PermissionError("mobile.workbench.document_attempt_binding_differs")
            session = kernel.coordinator.get(request.execution_id)
            caller = next((name for name, origin in owner._origins.items()
                if session is not None and session.spec.caller.origin == origin), None)
            if (session is None or caller is None
                    or session.spec.request.task_port_ref != owner.PORTS[caller]
                    or session.spec.request.task_port_ref not in owner.document_task_ports
                    or kernel._current_tasks.get(request.execution_id) is not session.owner):
                raise PermissionError("mobile.workbench.document_caller_scope_differs")
            snapshot = session.owner.snapshot()
            if (snapshot.version.owner_epoch != request.current_owner_epoch
                    or not settlement and (snapshot.status is not RuntimeTaskStatus.ACTIVE or snapshot.cancel_ref is not None)):
                raise PermissionError("mobile.workbench.document_owner_not_active")
            yield

    def can_release(self, execution_id):
        kernel = self.owner.host._kernel
        if kernel is None or kernel.coordinator is None:
            return False
        session = kernel.coordinator.get(execution_id)
        if session is None:
            return True  # The original retained-task owner already removed it.
        snapshot = session.owner.snapshot()
        return (session.done.is_set() and snapshot.status is RuntimeTaskStatus.RETIRED
            and snapshot.open_attempt_count == 0 and snapshot.unknown_attempt_count == 0 and snapshot.pending_child_count == 0)


class _BackendAuthority:
    authority_ref = HOST_AUTHORITY

    def __init__(self, descriptors, backends):
        self.descriptors = {item.descriptor_ref: item for item in descriptors}
        self.backends = backends

    def verify_backend_identity(self, *, descriptor, backend):
        return (self.descriptors.get(descriptor.descriptor_ref) == descriptor
            and self.backends.get(descriptor.descriptor_ref) is backend)


class MobileWorkbenchDocuments:
    def __init__(self, *, root, library_path, authorize, can_release, files=None):
        if not callable(authorize) or not callable(can_release):
            raise TypeError("Workbench documents require actual owner authorities")
        self.files = files if files is not None else DocumentFiles(root, library_path)
        self._authorize, self._can_release = authorize, can_release
        self._lock = threading.RLock()
        self._attempts = {}
        self._cached_bytes = 0
        self._closed = False
        self._unreleased_at_retirement = None
        self.bundle = self._bundle() if self.files.supported() else ManagedNonWebToolBundle.empty()
        self.descriptor_refs = tuple(item.descriptor_ref for item in self.bundle.descriptors)

    @staticmethod
    def _key(request):
        return (request.package_id, request.package_version, request.package_digest,
            request.handler_ref, request.host_operation, request.execution_id, request.current_owner_epoch,
            request.generation, request.step_id, request.attempt_ref, request.idempotency_key,
            request.controller_request_sha256)

    def _name(self, request):
        if (request.package_id != PACKAGE_ID or request.package_version != self.manifest.package_version
                or request.package_digest != self.manifest.package_digest or request.host_operation != HOST_OPERATION
                or request.handler_ref not in self._handlers):
            raise GenericPackageHostError("Workbench document package binding differs")
        return self._handlers[request.handler_ref]

    def invoke(self, request, *, control):
        with self._authorize(request, control, settlement=request.operation != "execute"), self._lock:
            if self._closed:
                raise GenericPackageHostError("Workbench document owner is closed")
            name, key = self._name(request), self._key(request)
            prior = self._attempts.get(request.attempt_ref)
            if prior is not None:
                if prior.key != key or request.operation == "execute" and prior.arguments_sha256 != canonical_sha256(request.arguments):
                    raise GenericPackageHostError("Workbench document Attempt binding differs")
                prior.observe_transport(request)
                if prior.response is None:
                    raise GenericPackageHostError("Workbench document outcome requires reconciliation")
                return prior.response
            if request.operation == "reconcile":
                # Every filesystem invocation is strictly after admission.
                # The original observer may therefore settle a failure that
                # happened before entry, but never an existing unknown entry.
                return self._response(request, name, result={"error_code": "mobile.documents.not_admitted"},
                    status="failed", disposition="not_executed", executed=False, effect=False, known=True,
                    error_code="mobile.documents.not_admitted", wall_ms=0, active_ms=0)
            if request.operation != "execute":
                return None
            control.checkpoint_deadline()
            control.raise_if_cancelled()
            self._prune()
            reserve = RESULT_LIMITS[name] + (MAX_TEXT_BYTES if name in {"read_text", "create_text"} else 0)
            if len(self._attempts) >= _MAX_ATTEMPTS or self._cached_bytes + reserve > _MAX_CACHED_BYTES:
                return self._response(request, name, result={"error_code": "mobile.documents.receipt_capacity"},
                    status="failed", disposition="not_executed", executed=False, effect=False, known=True,
                    error_code="mobile.documents.receipt_capacity", wall_ms=0, active_ms=0)
            entry = _Attempt(request, key, canonical_sha256(request.arguments), reserve)
            entry.transport_digests.add(request.request_sha256)
            self._attempts[request.attempt_ref] = entry
            self._cached_bytes += reserve
            # Remember admission before any publication. An uncertain outcome is
            # never turned into a second create by execute/query/reconcile replay.
            started, cpu = time.monotonic_ns(), time.thread_time_ns()
            try:
                # Keep the validated request frozen; project only for the physical port.
                arguments = _thaw_json_containers(request.arguments)
                result = self.files.invoke(name, arguments, cancelled=control.is_cancelled)
                data = None
                if name == "create_text":
                    readback = self.files.invoke("read_text", {"path": result["path"]})
                    data = readback["text"].encode("utf-8")
                    expected = request.arguments["text"].encode("utf-8")
                    if data != expected or readback["size_bytes"] != len(expected):
                        raise DocumentFileError("readback_unknown")
                elif name == "read_text":
                    data = result["text"].encode("utf-8")
                attachments = () if not data else (GenericPackageBinaryAttachment(
                    attachment_ref="document:" + request.attempt_ref, media_type="text/plain",
                    sha256=hashlib.sha256(data).hexdigest(), data=data),)
                if len(canonical_json_bytes(result)) + (4096 if attachments else 0) > RESULT_LIMITS[name]:
                    raise DocumentFileError("result_too_large")
                entry.response = self._response(request, name, result=result,
                    status="succeeded", disposition="applied", executed=True,
                    effect=name in {"create_text", "create_directory", "archive_extract"}, known=True,
                    attachments=attachments, wall_ms=(time.monotonic_ns() - started) // 1_000_000,
                    active_ms=(time.thread_time_ns() - cpu) // 1_000_000)
            except Exception as error:
                code = error.code if isinstance(error, DocumentFileError) else "mobile.documents.outcome_unknown"
                suffix = code.removeprefix("mobile.documents.")
                known = name in {"list", "read_text", "archive_list"} or suffix in _NO_WRITE_ERRORS or (
                    isinstance(error, DocumentFileError) and error.known_no_effect)
                entry.response = self._response(request, name, result={"error_code": code},
                    status="cancelled" if suffix == "cancelled" else "failed" if known else "outcome_unknown",
                    disposition="validation_failed" if known else "outcome_unknown", executed=True if known else None,
                    effect=False if known else None, known=known, error_code=code,
                    wall_ms=(time.monotonic_ns() - started) // 1_000_000,
                    active_ms=(time.thread_time_ns() - cpu) // 1_000_000)
            return entry.response

    @staticmethod
    def _response(request, name, *, result, status, disposition, executed, effect, known,
                  wall_ms, active_ms, attachments=(), error_code=None):
        now = time.time_ns() // 1_000_000
        receipt = "document-result:" + request.attempt_ref
        provenance = create_with_digests(MeasurementProvenance, digest_fields=("provenance_sha256",),
            authority_ref=HOST_AUTHORITY, source_kind=MeasurementSourceKind.PACKAGE_HOST_RECEIPT,
            source_receipt_ref=receipt, source_receipt_sha256=canonical_sha256([request.controller_request_sha256, result, status]),
            attempt_ref=request.attempt_ref, generation=request.generation, method_ref="bounded-private-documents.v1",
            measured_at_unix_ms=now)
        # These are logical package material bytes, not a process-RSS claim.
        # Canonical ingress and model/UI/journal projections measure their own
        # additional material in the original controller, after this receipt.
        attachment_bytes = sum(len(item.data) for item in attachments)
        usage = MeasuredBudgetVector.from_framework_usage(wall_time_ms=wall_ms, active_time_ms=active_ms,
            tool_cost_units=0 if executed is False else 1, artifact_bytes=attachment_bytes,
            step_working_set_bytes=len(canonical_json_bytes(request.arguments)) + len(canonical_json_bytes(result)) + attachment_bytes)
        if not known:
            # Unobserved I/O buffers retain a measurement responsibility along
            # with the uncertain publication; never manufacture a zero refund.
            usage = usage.model_copy(update={"step_working_set_bytes": BudgetMeasurement.unknown()})
        host_result = ToolPackageV2HostResult(attempt_ref=request.attempt_ref,
            result_ref="document-result:" + request.attempt_ref, status=status, disposition=disposition,
            executed=executed, effect=effect, outcome_known=known, receipt_ref=receipt,
            responsibility_receipt_ref=None if known else receipt,
            measurement_responsibility_receipt_ref=None if known else receipt,
            retryable=False, result=result, cumulative_usage=usage, measurement_provenance=(provenance,),
            error=None if error_code is None else ErrorEnvelope(code=error_code,
                message="Private document action did not produce a confirmed success.", retryable=False, details={}),
            completed_at_unix_ms=now)
        return GenericPackageTransportResponse(result=host_result, attachments=attachments)

    def acknowledge_artifacts(self, ack, *, control):
        with self._lock:
            entry = self._attempts.get(ack.attempt_ref)
            if entry is None:
                raise GenericPackageHostError("Workbench document ACK has no admitted Attempt")
            request = entry.request
        with self._authorize(request, control, settlement=True), self._lock:
            if (self._closed or ack.package_id != request.package_id or ack.package_version != request.package_version
                    or ack.package_digest != request.package_digest or ack.handler_ref != request.handler_ref
                    or ack.idempotency_key != request.idempotency_key
                    or ack.transport_request_sha256 not in entry.transport_digests or entry.response is None):
                raise GenericPackageHostError("Workbench document ACK binding differs")
            attachments = {item.attachment_ref: item for item in entry.response.attachments}
            if not attachments or set(attachments) != {item.attachment_ref for item in ack.commits}:
                raise GenericPackageHostError("Workbench document ACK attachments differ")
            for commit in ack.commits:
                attachment = attachments[commit.attachment_ref]
                if (commit.source_sha256 != attachment.sha256 or commit.source_size_bytes != len(attachment.data)
                        or commit.source_media_type != attachment.media_type or not commit.committed or not commit.read_back_verified):
                    raise GenericPackageHostError("Workbench document ACK lacks exact commit/readback")
            key = (ack.ack_sha256, ack.transport_request_sha256)
            if entry.ack_commits is not None and ack.commits != entry.ack_commits:
                raise GenericPackageHostError("Workbench document ACK changed its canonical commits")
            receipt = entry.acknowledgements.get(key)
            if receipt is None:
                receipt = GenericPackageArtifactAckReceipt.create(ack_sha256=ack.ack_sha256,
                    attempt_ref=ack.attempt_ref, receipt_ref="document-ack:" + ack.attempt_ref, acknowledged=True)
                entry.acknowledgements = {key: receipt}
                entry.ack_commits = ack.commits
            return receipt

    def _prune(self):
        for attempt_ref, entry in tuple(self._attempts.items()):
            response = entry.response
            if (response is not None and response.result.outcome_known
                    and (not response.attachments or entry.acknowledgements)
                    and self._can_release(entry.request.execution_id)):
                self._cached_bytes -= entry.reservation_bytes
                del self._attempts[attempt_ref]

    def prune(self):
        with self._lock:
            if not self._closed:
                self._prune()

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._unreleased_at_retirement = sum(entry.response is None or not entry.response.result.outcome_known
                or not self._can_release(entry.request.execution_id) for entry in self._attempts.values())
            self._closed = True
            self._attempts.clear()
            self._cached_bytes = 0

    def status(self):
        with self._lock:
            return {"available": bool(self.descriptor_refs) and not self._closed, "scope": "identity_ordinary_documents",
                "operations": list(DESCRIPTIONS) if self.descriptor_refs else [],
                "unavailable_reason": "owner_closed" if self._closed else None if self.descriptor_refs else "platform_unavailable",
                "max_text_bytes": MAX_TEXT_BYTES, "receipt_slots": len(self._attempts),
                "archive_limits": {"formats": ["zip_stored", "zip_deflate"], "max_source_bytes": MAX_ARCHIVE_BYTES,
                    "max_entry_bytes": MAX_ARCHIVE_ENTRY_BYTES, "max_expanded_bytes": MAX_ARCHIVE_EXPANDED_BYTES,
                    "max_entries": MAX_ARCHIVE_ENTRIES, "max_nodes": MAX_ARCHIVE_NODES,
                    "max_central_directory_bytes": MAX_ARCHIVE_DIRECTORY_BYTES,
                    "max_compression_ratio_above_1mib": MAX_ARCHIVE_RATIO, "buffer_bytes": ARCHIVE_BUFFER_BYTES},
                "unknown_outcomes": sum(item.response is None or not item.response.result.outcome_known for item in self._attempts.values()),
                "unreleased_receipts_at_owner_retirement": self._unreleased_at_retirement,
                "cached_material_reservation_bytes": self._cached_bytes}

    def _bundle(self):
        tools = []
        for name, description in DESCRIPTIONS.items():
            properties = {"path": {"type": "string", "maxLength": 512}}
            if name == "list":
                properties.update({"after_name": {"type": ["string", "null"], "maxLength": 120},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50}})
            elif name == "archive_list":
                properties.update({"after_path": {"type": ["string", "null"], "maxLength": 512},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50}})
            elif name == "archive_extract":
                properties["target_directory"] = {"type": "string", "minLength": 1, "maxLength": 512}
            elif name == "create_text":
                properties["text"] = {"type": "string", "maxLength": MAX_TEXT_BYTES}
            tools.append(ToolPackageTool(name="android_documents_" + name, version="1.0", description=description,
                argument_schema={"type": "object", "properties": properties,
                    "required": ["path", "text"] if name == "create_text" else ["path", "target_directory"]
                        if name == "archive_extract" else ["path"], "additionalProperties": False},
                handler_ref="android.workbench.documents." + name, host_operation=HOST_OPERATION,
                max_calls_per_step=1, timeout_ms=TOOL_TIMEOUTS[name], max_result_bytes=RESULT_LIMITS[name], required_capabilities=[],
                exposure_planning_hint="Use the original Beichen Workbench task port for local uploaded ZIP inspection/extraction; read_text is a separate explicit action." if name.startswith("archive_") else None,
                activation_instruction="The local path is relative to documents. ZIP results contain metadata only; no file contents are uploaded by these archive tools." if name.startswith("archive_") else None))
        unsigned = ToolPackageManifest.model_construct(schema_id="yichen.llm_workbench.tool_package.v1", schema_version=1,
            package_id=PACKAGE_ID, package_version=2, package_digest="0" * 64,
            owner_module="yichen.android.workbench", tools=tools)
        self.manifest = ToolPackageManifest.model_validate({**unsigned.model_dump(mode="python"),
            "package_digest": tool_package_digest(unsigned)})
        self._handlers = {item.handler_ref: name for name, item in zip(DESCRIPTIONS, tools)}
        binding = ToolPackageRuntimeBinding.create(binding_ref="android.workbench.documents.binding.v2",
            package_id=PACKAGE_ID, package_version=2, package_digest=self.manifest.package_digest,
            host_authority_ref=HOST_AUTHORITY, permission_authority_ref="permission:android.workbench.actual-identity",
            permission_refs=(), authorization_policy_ref="policy:android.workbench.actual-task-attempt",
            sandbox_policy_ref="sandbox:android.identity-ordinary-document-fd", network_policy_ref="network:deny",
            managed_asset_refs=(), handler_bindings=tuple(ToolPackageRuntimeHandlerBinding(
                handler_ref=item.handler_ref, host_operation=HOST_OPERATION) for item in sorted(tools, key=lambda item: item.handler_ref)),
            v2_attempt_protocol=True, request_bound_control=True, stable_idempotency=True,
            measured_usage=True, measurement_provenance=True, canonical_binary_ingest=True,
            artifact_commit_ack=True, caller_identity_binding=True, checked_at_unix_ms=time.time_ns() // 1_000_000)
        descriptors = ToolPackageDescriptorAdapter().adapt(self.manifest, binding.descriptor_binding())
        host = GenericToolPackageHost(manifest=self.manifest, binding=binding, transport=self,
            artifact_ingestor=ControllerCanonicalToolArtifactIngestor())
        profiles, backends = [], {}
        for descriptor in descriptors:
            backend = ToolPackageExecutionBackend(descriptor=descriptor, host=host)
            backends[descriptor.descriptor_ref] = backend
            maximum = next(item.max_result_bytes for item in tools if item.handler_ref == descriptor.origin.package_handler_ref)
            profiles.append(ToolAttemptReservationProfile.create(profile_ref="budget:" + descriptor.origin.package_handler_ref,
                descriptor_ref=descriptor.descriptor_ref, descriptor_sha256=descriptor.descriptor_sha256,
                cost_class_ref=descriptor.cost_class_ref, rate_scope_ref=descriptor.rate_scope_ref,
                retry_policy_ref=descriptor.retry_policy_ref, timeout_ms=descriptor.timeout_ms,
                reservation=BudgetLimitVector.from_overrides(wall_time_ms=descriptor.timeout_ms, active_time_ms=descriptor.timeout_ms,
                    tool_cost_units=1, artifact_bytes=2 * maximum + 2 * MAX_TEXT_BYTES,
                    model_projection_bytes=maximum, ui_projection_bytes=maximum,
                    database_write_bytes=maximum, step_working_set_bytes=maximum + MAX_TEXT_BYTES + _ARGUMENT_BYTES_LIMIT
                        + (2 * MAX_ARCHIVE_DIRECTORY_BYTES + MAX_ARCHIVE_NODES * 512 + ARCHIVE_BUFFER_BYTES
                            if self._handlers[descriptor.origin.package_handler_ref].startswith("archive_") else 0))))
        return ManagedNonWebToolBundle(descriptors=descriptors, attempt_reservation_profiles=tuple(profiles),
            backends=backends, backend_identity_authorities={HOST_AUTHORITY: _BackendAuthority(descriptors, backends)})
