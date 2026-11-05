"""Version-bound integrity adaptation for the original mobile response outbox.

The immutable application has no codec factory. Install only while its complete
application is unpublished and unstarted; keep the original database, delivery
service, readiness port, transactions and delivery state machine.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import zlib

from core.beichen_hub.application import BeichenApplication
from core.beichen_hub.contracts import HubLifecycleStatus, HubResponse
from core.beichen_hub.delivery import ResponseDeliveryService
from core.beichen_hub.errors import HubRuntimeError
from core.beichen_hub.logical_work_thread import LogicalWorkThreadService, RuntimeWorkThreadReleaseReadiness
from core.beichen_hub.runtime import BeichenHubRuntime
from core.beichen_hub.state_store.response_outbox import SQLiteResponseOutboxRepository
from core.beichen_hub.state_store.service import RuntimeStateService
from core.beichen_hub.xingshi_graph.codec import PayloadCodec
from core.beichen_hub.xingshi_graph.sqlite_database import SQLiteDatabase


class VerifiedPayloadCodec(PayloadCodec):
    def decode(self, *, codec: str, payload: bytes, sha256: str,
               uncompressed_bytes: int | None = None):
        try:
            if (type(uncompressed_bytes) is not int or uncompressed_bytes < 0
                    or not isinstance(sha256, str) or len(sha256) != 64
                    or any(character not in "0123456789abcdef" for character in sha256)):
                raise ValueError("invalid stored payload integrity metadata")
            if codec == "json":
                raw = payload
            elif codec == "json+zlib":
                decoder = zlib.decompressobj()
                raw = decoder.decompress(payload, uncompressed_bytes + 1)
                if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
                    raise ValueError("incomplete or trailing stored payload stream")
            else:
                raise ValueError("unsupported stored payload codec")
            if len(raw) != uncompressed_bytes:
                raise ValueError("stored payload length mismatch")
            if not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), sha256):
                raise ValueError("stored payload digest mismatch")
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeError, zlib.error, OverflowError) as error:
            raise HubRuntimeError(self._corrupted_code, self._corrupted_message) from error


class MobileResponseOutboxRepository(SQLiteResponseOutboxRepository):
    def _decode_response(self, row):
        payload = self._codec.decode(
            codec=str(row["payload_codec"]), payload=bytes(row["payload"]),
            sha256=str(row["payload_sha256"]), uncompressed_bytes=row["payload_bytes"],
        )
        return HubResponse.model_validate(payload)


def _require_contract(condition):
    if not condition:
        raise RuntimeError("mobile.response_outbox.owner_contract_changed")


def install_response_outbox_integrity(app):
    """Replace three known dependency slots, never discover or patch classes."""
    _require_contract(type(app) is BeichenApplication)
    state, delivery, runtime = app.runtime_state, app.response_delivery, app.runtime
    _require_contract(type(state) is RuntimeStateService
        and type(delivery) is ResponseDeliveryService and type(runtime) is BeichenHubRuntime)
    # Match the original start lock order and exclude both runtime and state start.
    with runtime._lock, state._lock:
        database, threads = state._database, state.logical_work_threads
        _require_contract(type(database) is SQLiteDatabase and type(threads) is LogicalWorkThreadService)
        with database._lock:
            previous, readiness = state.response_outbox, threads._release_readiness_port
            _require_contract(runtime._lifecycle_status is HubLifecycleStatus.INITIALIZED
                and runtime._generation == 0 and state._started is False and not database.started)
            _require_contract(type(previous) is SQLiteResponseOutboxRepository
                and type(previous._codec) is PayloadCodec
                and type(readiness) is RuntimeWorkThreadReleaseReadiness)
            _require_contract(previous._database is database
                and previous._codec is state.run_repository._codec
                and delivery._repository is previous and readiness._response_outbox is previous
                and runtime._response_delivery is delivery and runtime._logical_work_threads is threads
                and readiness._outbound_intents is state.outbound_intents
                and readiness._tool_executions is state.tool_executions)
            original_codec = previous._codec
            codec = VerifiedPayloadCodec(original_codec._threshold,
                corrupted_code=original_codec._corrupted_code,
                corrupted_message=original_codec._corrupted_message)
            replacement = MobileResponseOutboxRepository(database, codec)
            # All preflight checks and construction precede these plain assignments.
            # Preserve the readiness object and its exact durable/active checkers.
            state.response_outbox = replacement
            delivery._repository = replacement
            readiness._response_outbox = replacement
            return replacement
