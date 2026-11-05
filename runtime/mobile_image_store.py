"""Fixed-name, identity-private image bytes shared by independent image catalogs."""
from __future__ import annotations

import base64
from contextlib import contextmanager, nullcontext
from functools import wraps
import json
import threading
from uuid import uuid4


def image_library_mutation(method):
    """Keep the catalog mutation and its owned-file journal in the same library lock."""
    @wraps(method)
    def invoke(self, *args, **kwargs):
        with self._lock:
            transaction = getattr(self.store, "transaction", None)
            with transaction() if callable(transaction) else nullcontext({}) as receipt:
                result = method(self, *args, **kwargs)
                receipt["result"] = result
                return result
    return invoke


class NativeImageStore:
    def __init__(self, port, session, generation, *, method, prefix, error_type):
        self.port, self.session, self.generation = port, session, generation
        self.method, self.prefix, self.error_type = method, prefix, error_type
        self.binding_id = None
        self._active_transaction = threading.local()
        self._pending_finishes = set()
        self._bookkeeping = threading.RLock()

    def _call(self, operation, arguments):
        method = getattr(self.port, self.method, None)
        if not callable(method):
            raise self.error_type("storage_unavailable")
        result = json.loads(str(method(self.session, self.generation, self.prefix + operation,
            json.dumps(arguments, ensure_ascii=False, separators=(",", ":")))))
        if result.get("ok") is not True:
            raise self.error_type(str(result.get("error_code", "storage_unavailable")).rsplit(".", 1)[-1],
                outcome_unknown=result.get("outcome_unknown") is True)
        return result["data"]

    def status(self):
        self._retry_finishes()
        result = self._call("status", {})
        self.binding_id = result.get("binding_id")
        if result.get("storage") == "internal" and result.get("transactional") is not True:
            raise self.error_type("storage_invalid")
        with self._bookkeeping:
            if self._pending_finishes:
                result["cleanup_pending"] = True
        return result

    def _retry_finishes(self):
        with self._bookkeeping:
            pending = tuple(self._pending_finishes)
        cleanup_pending = False
        for binding, operation in pending:
            try:
                result = self._call("finish", {"binding_id": binding, "operation_id": operation})
            except Exception:
                cleanup_pending = True
                continue
            cleanup_pending = cleanup_pending or result.get("cleanup_pending") is True
            with self._bookkeeping:
                self._pending_finishes.discard((binding, operation))
        return cleanup_pending

    @contextmanager
    def transaction(self):
        receipt = {}
        if getattr(self._active_transaction, "identifier", None) is not None:
            yield receipt
            return
        status = self.status()
        if status.get("transactional") is not True:
            # Compatibility for explicit legacy/host fixture stores, never the private production store.
            yield receipt
            return
        operation = uuid4().hex
        binding = self._binding()
        arguments = {"binding_id": binding, "operation_id": operation}
        try:
            try:
                self._call("begin", arguments)
            except Exception:
                # Only this idempotent metadata reservation is retried, not the catalog mutation.
                self._call("begin", arguments)
            self._active_transaction.identifier = operation
            yield receipt
        finally:
            self._active_transaction.identifier = None
            with self._bookkeeping:
                self._pending_finishes.add((binding, operation))
            cleanup_pending = self._retry_finishes()
            with self._bookkeeping:
                pending = (binding, operation) in self._pending_finishes
            if (pending or cleanup_pending) and isinstance(receipt.get("result"), dict):
                receipt["result"]["file_cleanup_pending"] = True

    def _binding(self):
        if self.binding_id is None:
            status = self.status()
            if status.get("state") not in {"ready", "write_authorization_required"}:
                raise self.error_type(status.get("state", "authorization_required"))
        return self.binding_id

    def read(self, path):
        value = self._call("read", {"binding_id": self._binding(), "path": path})
        return (base64.b64decode(value["content_base64"], validate=True), value.get("sha256")) if value.get("exists") else (None, None)

    def write(self, path, data, expected_sha256=None):
        request = {"binding_id": self._binding(), "path": path,
            "content_base64": base64.b64encode(data).decode("ascii"), "expected_sha256": expected_sha256}
        transaction = getattr(self._active_transaction, "identifier", None)
        if transaction is not None:
            request["transaction_id"] = transaction
        return self._call("write", request)

    def delete(self, path):
        request = {"binding_id": self._binding(), "path": path}
        transaction = getattr(self._active_transaction, "identifier", None)
        if transaction is not None:
            request["transaction_id"] = transaction
        return self._call("delete", request)

    def list(self):
        return self._call("list", {"binding_id": self._binding()})["paths"]
