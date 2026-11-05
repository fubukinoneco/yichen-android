"""Test APK only: one bounded, exact-provider physical transport budget."""
from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time

from business_chains_probe import BusinessGuard


MAX_REQUESTS = 12
MAX_SECONDS = 1200
MAX_OUTPUT = 2048


class AndroidSimplificationGuard(BusinessGuard):
    def __init__(self, key, *, marker=None, clock=time.monotonic, before_send=None):
        super().__init__(key, marker=marker, max_requests=MAX_REQUESTS, output_token_limit=MAX_OUTPUT)
        self._clock = clock
        self.deadline = clock() + MAX_SECONDS
        self._fingerprints = set()
        self._reservation = threading.RLock()
        self._before_send = before_send
        self.bearer_verified_requests = 0
        self.catalog_verified_requests = 0
        self.catalog_validation_failed = False

    def prepare(self, request):
        # Run at the actual HTTP transport boundary, after Workbench has removed
        # inherited model caps. No model response or business result is scripted.
        with self._reservation:
            if self.no_live or self._clock() >= self.deadline:
                self.no_live = True
                self.reject()
            if not hmac.compare_digest(request.headers.get("authorization", "").encode(), ("Bearer " + self.key).encode()):
                self._remember_prepare_rejection("authorization_mismatch", request)
                self.reject()
            if self._before_send is not None:
                try:
                    if self._before_send() is not True:
                        raise ValueError("catalog_pin_not_verified")
                except BaseException:
                    self.catalog_validation_failed = True
                    self.reject()
            digest = hashlib.sha256(request.content).hexdigest()
            if digest in self._fingerprints:
                self.no_live = True
                self.reject()
            outbound = super().prepare(request)
            self._fingerprints.add(digest)
            remaining = self.deadline - self._clock()
            if remaining <= 0:
                self.no_live = True
                self.reject()
            outbound.extensions["timeout"] = {name: min(limit, remaining) for name, limit in
                {"connect": 15.0, "read": 75.0, "write": 15.0, "pool": 5.0}.items()}
            payload = json.loads(outbound.content)
            if payload.get("max_tokens") != MAX_OUTPUT or "max_completion_tokens" in payload:
                self.no_live = True
                self.reject()
            self.bearer_verified_requests += 1
            if self._before_send is not None:
                self.catalog_verified_requests += 1
            return outbound

    def reject(self):
        self.no_live = True
        return super().reject()

    def reject_budget(self):
        self.no_live = True
        return super().reject_budget()

    def observe_transport_failure(self, phase, error):
        self.no_live = True
        return super().observe_transport_failure(phase, error)

    def inspect_response(self, status, body):
        if self._clock() >= self.deadline:
            self.no_live = True
            self.reject()
        try:
            super().inspect_response(status, body)
            if json.loads(body)["choices"][0].get("finish_reason") not in {"stop", "tool_calls"}:
                self.reject()
        except BaseException:
            self.no_live = True
            raise

    def snapshot(self):
        with self.lock:
            return {"request_count": self.count, "max_requests": MAX_REQUESTS,
                "max_output_tokens": MAX_OUTPUT, "max_seconds": MAX_SECONDS,
                "blocked_attempts": self.blocked, "transport_fail_closed": self.no_live,
                "remaining_seconds": max(0, round(self.deadline - self._clock(), 3)),
                "http_retries": 0, "duplicate_request_replay_allowed": False,
                "bearer_verified_requests": self.bearer_verified_requests,
                "catalog_verified_requests": self.catalog_verified_requests,
                "catalog_validation_failed": self.catalog_validation_failed,
                "automatic_fallback": False, "limits_applied_at_physical_transport": True,
                "model_transport_diagnostics": self._transport_snapshot()}
