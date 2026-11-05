"""Registered full-template test transport; preserve the production request."""
from component_live_probe import ComponentGuard, MAX_OUTPUT, MAX_REQUESTS


class RegisteredInspirationGuard(ComponentGuard):
    def __init__(self, key, *, marker):
        super().__init__(key, marker=marker)
        self.max_requests = MAX_REQUESTS
        self.output_token_limit = MAX_OUTPUT

    def prepare(self, request):
        outbound = super().prepare(request)
        outbound.extensions["timeout"] = {**outbound.extensions["timeout"], "read": 600.0}
        return outbound
