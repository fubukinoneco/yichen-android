"""Test-only split transport: original model guard and one confirmed MCP fixture."""
import hmac
import json

from business_chains_probe import BusinessGuard


class RegisteredManagedGuard(BusinessGuard):
    LOCAL_BODY_LIMIT = 8192
    LOCAL_RESPONSE_LIMIT = 196608
    LOCAL_HTTP_LIMIT = 64

    def __init__(self, key, **kwargs):
        self._rpc = None
        self._rpc_http = self._rpc_tools = self._rpc_blocked = 0
        super().__init__(key, **kwargs)

    @property
    def no_live(self):
        return getattr(self, "_frozen", False)

    @no_live.setter
    def no_live(self, value):
        if value or not hasattr(self, "_frozen"):
            self._frozen = bool(value)

    def bind_fixture(self, fixture):
        from registered_managed_sequence_probe import fixture_input
        verified = fixture_input(json.dumps(fixture))
        with self.lock:
            if self.no_live or self._rpc is not None or self.count or hmac.compare_digest(verified["bearer"], self.key):
                self.no_live = True
                raise ValueError("managed_fixture_guard_binding_rejected")
            self._rpc = (verified["endpoint"], verified["bearer"])

    def rpc_snapshot(self):
        with self.lock:
            return {"endpoint_bound": self._rpc is not None, "enabled": self._rpc is not None and not self.no_live,
                "http_request_count": self._rpc_http, "tool_rpc_attempts": self._rpc_tools,
                "blocked_attempts": self._rpc_blocked, "model_request_count_separate": True}

    def reject(self):
        self.no_live = True
        super().reject()

    def observe_transport_failure(self, phase, error):
        self.no_live = True
        super().observe_transport_failure(phase, error)

    def prepare(self, request):
        try:
            if self._rpc is not None and self._rpc[1].encode() in request.content:
                self.reject()
            return super().prepare(request)
        except BaseException:
            self.no_live = True
            raise

    def inspect_response(self, status, body):
        if self._rpc is not None and self._rpc[1].encode() in body:
            self.reject()
        try:
            return super().inspect_response(status, body)
        except BaseException:
            self.no_live = True
            raise

    def _reject_rpc(self):
        self.no_live = True
        with self.lock:
            self._rpc_blocked += 1
            self.blocked += 1
        raise self.httpx.HTTPError("managed_fixture_transport_rejected") from None

    def _prepare_rpc(self, request):
        if self.no_live or self._rpc is None:
            self._reject_rpc()
        endpoint, token = self._rpc
        if str(request.url) != endpoint or request.method not in {"POST", "GET", "DELETE"}:
            self._reject_rpc()
        headers = request.headers.multi_items()
        if (not hmac.compare_digest(request.headers.get("authorization", ""), "Bearer " + token)
                or any(self.key in value for _name, value in headers)
                or self.key.encode() in request.content or token.encode() in request.content
                or len(request.content) > self.LOCAL_BODY_LIMIT):
            self._reject_rpc()
        is_tool = False
        if request.method == "POST":
            try:
                message = json.loads(request.content)
            except (ValueError, UnicodeDecodeError):
                self._reject_rpc()
            if (not isinstance(message, dict) or message.get("jsonrpc") != "2.0"
                    or message.get("method") not in {"initialize", "notifications/initialized", "tools/list", "tools/call"}):
                self._reject_rpc()
            is_tool = message["method"] == "tools/call"
            if is_tool:
                params = message.get("params")
                if (not isinstance(params, dict) or params.get("name") != "public_sum"
                        or params.get("arguments") not in ({"left": 2, "right": 3}, {"left": 2, "right": 7})
                        or any(type(value) is not int for value in params["arguments"].values())):
                    self._reject_rpc()
        elif request.content:
            self._reject_rpc()
        with self.lock:
            rejected = self.no_live or self._rpc_http >= self.LOCAL_HTTP_LIMIT
            if not rejected:
                self._rpc_http += 1
                self._rpc_tools += int(is_tool)
        if rejected:
            self._reject_rpc()

    def _rpc_transport(self, inner):
        guard, httpx = self, self.httpx

        class Stream(httpx.AsyncByteStream):
            def __init__(self, source):
                self.source = source

            async def __aiter__(self):
                total, tail = 0, b""
                async for chunk in self.source:
                    total += len(chunk)
                    secrets = (guard.key.encode(), guard._rpc[1].encode())
                    value = tail + chunk
                    if guard.no_live or total > guard.LOCAL_RESPONSE_LIMIT or any(secret in value for secret in secrets):
                        guard._reject_rpc()
                    tail = value[-max(map(len, secrets)):]
                    yield chunk

            async def aclose(self):
                await self.source.aclose()

        class Transport(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request):
                try:
                    guard._prepare_rpc(request)
                    if guard.no_live:
                        guard._reject_rpc()
                    response = await inner.handle_async_request(request)
                    accepted = 200 <= response.status_code < 300 or (
                        request.method in {"GET", "DELETE"} and response.status_code in {404, 405})
                    if not accepted or any(guard.key in value or guard._rpc[1] in value
                            for _name, value in response.headers.multi_items()):
                        await response.aclose()
                        guard._reject_rpc()
                    response.stream = Stream(response.stream)
                    return response
                except Exception:
                    guard.no_live = True
                    raise

            async def aclose(self):
                await inner.aclose()

        return Transport()

    def install(self):
        # Keep the original model budget/response transport. Only the actual
        # native MCP SDK transport retains its dispatch/cancellation/stream checks.
        super().install()
        model_async_init, guard = self.httpx.AsyncClient.__init__, self

        def async_init(client, *args, **kwargs):
            inner = kwargs.get("transport")
            actual = type(inner)
            if actual.__module__ == "mobile_sequence_managed_nodes" and actual.__qualname__ == "_sdk_call.<locals>.Transport":
                kwargs.update(transport=guard._rpc_transport(inner), mounts={}, proxy=None,
                    trust_env=False, follow_redirects=False, event_hooks={})
                guard.original_async(client, *args, **kwargs)
            else:
                model_async_init(client, *args, **kwargs)

        self.httpx.AsyncClient.__init__ = async_init

    def restore(self):
        self.no_live = True
        super().restore()
        self._rpc = None
