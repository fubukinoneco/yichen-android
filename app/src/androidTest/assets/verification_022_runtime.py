"""Test-APK-only Android runtime probes. No live device controls or providers."""

from contextlib import ExitStack, closing, contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace


class _FailedCheck(Exception):
    pass


def _check(value, code):
    if not value:
        raise _FailedCheck(code)


def _denied(call, error_type, code):
    try:
        call()
    except error_type as error:
        _check(error.code == code, "unexpected_denial")
    else:
        raise _FailedCheck("expected_denial_missing")


def _screen(label, serial):
    jitter = serial % 10
    return {
        "snapshot_ref": f"ui-snapshot-{serial:032x}",
        "window": {"package_name": "test.fixture", "window_id": serial + 1,
                   "display_id": 0, "width": 400, "height": 800, "rotation": 0},
        "nodes": [{"node_ref": f"ui-node-{serial:032x}", "role": "Button", "label": label,
                   "bounds": [jitter, 0, 100 + jitter, 100], "enabled": True,
                   "checked": False, "focused": False, "scrollable": False, "actions": ["click"]}],
        "coverage": "bounded_visible", "truncated": False, "expires_in_ms": 120000,
    }


class _PhoneFixture:
    def __init__(self, counts):
        from mobile_device_read_tools import AndroidDeviceReadPort
        from mobile_phone_progress import PhoneProgress

        self.counts = counts
        self.guard = PhoneProgress()
        self.port = AndroidDeviceReadPort(self._forbidden, control_call=self._control)
        self.prior = None

    @staticmethod
    def _forbidden(*_):
        raise _FailedCheck("unexpected_native_read")

    def _control(self, session, run, operation, payload):
        _check((session, run, operation, json.loads(payload)) == self.expected, "adapter_request_changed")
        self.counts["adapter_calls"] = self.counts.get("adapter_calls", 0) + 1
        return json.dumps({"status": "succeeded", "output": self.output})

    def screen(self, label, serial, operation="ui_observe"):
        value = _screen(label, serial)
        args = {}
        if operation == "ui_action":
            prior = self.prior or value
            args = {"action": "click", "snapshot_ref": prior["snapshot_ref"],
                    "node_ref": prior["nodes"][0]["node_ref"], "operation_description": "Fixture click"}
            action = {"operation": operation, "action": "click", "system_accepted": True,
                      "field_content_verified": False, "focus_requested": False,
                      "implicit_submission": False, "clipboard_used": False}
        elif operation == "back":
            args = {"operation_description": "Fixture back", "observe_after": True}
            action = {"operation": operation, "system_completed": True}
        self.output = value if operation == "ui_observe" else {
            "operation": operation, "action_result": {"status": "succeeded", "output": action},
            "observation": {"status": "succeeded", "output": value}, "retry_allowed": False,
        }
        self.expected = ("fixture-session", "fixture-run", operation, args)
        original = self.port.invoke(operation, args, auth_session_id="fixture-session", run_id="fixture-run")
        feedback = self.guard.record(operation, args, original)
        _check(original == self.output, "receipt_changed")
        self.prior = value
        return feedback

    def frame(self, serial):
        self.counts["synthetic_frames"] = self.counts.get("synthetic_frames", 0) + 1
        return self.guard.record("screenshot", {}, {"sha256": f"{serial:064x}", "width": 640, "height": 320})


def _c1(_root, counts):
    from mobile_phone_progress import MAX_EVIDENCE_STATES

    walkthrough = _PhoneFixture(counts)
    for index in range(60):
        _check(walkthrough.frame(index) is None, "novel_frame_warned")
        _check(walkthrough.screen(f"Fixture step {index}", index, "ui_action") is None, "novel_step_warned")
        counts["novel_steps"] = index + 1
    guard = walkthrough.guard
    counts["cached_evidence_states"] = len(guard.seen)
    _check(not guard.stopped and len(guard.seen) == MAX_EVIDENCE_STATES
           and guard.actions_without_new_information == 0, "novel_walkthrough_stalled")

    review = _PhoneFixture(counts)
    review.screen("Fixture item list", 0)
    for index in range(32):
        review.screen(f"Fixture item {index % 16}", 2 * index + 1, "ui_action")
        _check(not review.guard.stopped, "detail_visit_stalled")
        review.screen("Fixture item list", 2 * index + 2, "back")
        _check(not review.guard.stopped, "round_trip_stalled")
        counts["round_trips"] = index + 1


def _stop_feedback(feedback, repeated):
    from mobile_phone_progress import PHONE_PROGRESS_STOP_CODE

    _check(feedback is not None and feedback["stopped"] is True
           and feedback["stop_code"] == PHONE_PROGRESS_STOP_CODE
           and feedback["repeated_observations"] == repeated
           and feedback["action_replay_allowed"] is False
           and feedback["goal_verified"] is False, "stall_stop_contract")


def _c2(_root, counts):
    loop = _PhoneFixture(counts)
    for index, label in enumerate("ABCDEABCDEABCD"):
        feedback = loop.screen(label, index)
        counts["cycle_observations"] = index + 1
        _check(loop.guard.stopped == (index == 13), "five_page_cycle_stop_position")
    _stop_feedback(feedback, 9)
    counts["cycle_repeated_observations"] = feedback["repeated_observations"]

    animation = _PhoneFixture(counts)
    animation.screen("Fixture same semantic page", 0)
    for index in range(60):
        _check(animation.frame(index) is None, "visual_only_update_warned")
    for repeated in range(1, 9):
        animation.frame(60 + repeated)
        _check(not animation.guard.stopped, "animation_stopped_without_semantic_evidence")
        feedback = animation.screen("Fixture same semantic page", repeated)
        _check(animation.guard.stopped == (repeated == 8), "animation_semantic_stop_position")
    _stop_feedback(feedback, 8)
    counts["animation_repeated_observations"] = feedback["repeated_observations"]
    animation.screen("Fixture later information", 9)
    _check(animation.guard.stopped, "stopped_guard_reopened")


class _FixtureAuthority:
    def __init__(self, scope):
        self.scope = scope

    def authorize(self, scope, *, action):
        if scope != self.scope:
            raise PermissionError("fixture_scope_mismatch")

    @contextmanager
    def authenticated_operation(self):
        yield {}


def _catalog_put(source, key, *, secondary=True, action="keep"):
    models = [{"model_id": name, "provider_model": name + "-wire", "operations": ["chat"],
               "capabilities": ["tool_calling"]} for name in (("primary", "secondary") if secondary else ("primary",))]
    mutation = {"mutation_kind": "put_channel", "channel": {"channel_id": "verify-channel",
        "provider_id": "openai", "adapter": "openai", "channel_role": "chat",
        "base_url": "https://runtime-fixture.invalid/v1", "enabled": True, "auth_kind": "bearer",
        "models": models}, "credential_action": action}
    if action == "set":
        mutation.update(expected_credential_generation=0, credential_value="test-only-not-a-credential")
    source.apply({"schema_version": "2.0", "operation": "llm.management.providers.apply",
                  "caller_idempotency_key": key, "expected_revision": source.snapshot()["catalog_revision"],
                  "mutation": mutation}, remember_credential=False)


def _e1(root, counts):
    from mobile_channel_catalog import MobileChannelCatalog, MobileChannelError
    from mobile_workbench_model_catalog import MobileWorkbenchModelCatalog
    from mobile_workbench_owner import MobileWorkbenchOwner, MobileWorkbenchOwnerError
    from xingshi_contracts import AuthenticatedXingshiScope

    scope = AuthenticatedXingshiScope("fixture-workspace", "fixture-person", "m01", "fixture-session", 1)
    authority = _FixtureAuthority(scope)
    formal = SimpleNamespace(scope=scope, identity=authority, governance=authority)
    unselected = "mobile.channels.workbench_parent_binding_required"
    invalid = "mobile.channels.workbench_selected_route_unavailable"

    def no_runtime(*_args, **_kwargs):
        counts["runtime_factories_called"] += 1
        raise _FailedCheck("unexpected_runtime_construction")

    counts["runtime_factories_called"] = 0
    with ExitStack() as stack:
        source = stack.enter_context(closing(MobileChannelCatalog(root, formal_host=formal)))
        _catalog_put(source, "verify-initial", action="set")
        binding = {"channel_id": "verify-channel", "model_id": "primary"}
        source.bind_model(owner="beichen", role="primary_chat",
                          expected_revision=source.snapshot()["catalog_revision"], **binding)
        # Simulate an old shared-catalog binding without touching an existing installation.
        with source.database.transaction() as db:
            db.execute("INSERT INTO mobile_channel_bindings VALUES ('workbench','parent','verify-channel','primary')")
        catalog = stack.enter_context(closing(MobileWorkbenchModelCatalog(
            root, formal_host=formal, beichen_catalog=source)))
        _check(source.database.path == root / "shared-channels" / "catalog.sqlite3"
               and catalog.database.path == root / "workbench-channels" / "catalog.sqlite3"
               and source.database.path.is_file() and catalog.database.path.is_file(), "catalog_paths_not_separate")
        counts["catalog_databases"] = 2
        state = catalog.workbench_model_snapshot()
        _check(state["selection_state"] == "unselected" and state["model_option_ref"] is None
               and len(state["model_options"]) == 2
               and source.runtime_projection().workbench_model_ref is None, "legacy_binding_became_selection")
        _denied(catalog.runtime_projection, MobileChannelError, unselected)

        ref = next(option["model_option_ref"] for option in state["model_options"]
                   if option["model_display_name"] == "secondary-wire")
        original = source.snapshot()
        selected = catalog.select_workbench_model(
            model_option_ref=ref, expected_catalog_revision=state["catalog_revision"])
        projection = catalog.runtime_projection()
        _check(selected["selection_state"] == "available" and projection.workbench_model_ref == ref
               and projection.bindings["workbench"]["parent"] == {**binding, "model_id": "secondary"}
               and source.snapshot() == original, "selection_changed_source_or_used_default")
        counts["explicit_selections"] = 1

        _catalog_put(source, "verify-remove-secondary", secondary=False)
        removed = catalog.workbench_model_snapshot()
        _check(removed["selection_state"] == "invalid" and removed["model_option_ref"] == ref
               and len(removed["model_options"]) == 1, "removed_selection_not_invalid")
        _denied(catalog.runtime_projection, MobileChannelError, invalid)
        counts["invalid_route_denials"] = 1

        _catalog_put(source, "verify-recreate-secondary")
        reopened = stack.enter_context(closing(MobileWorkbenchModelCatalog(
            root, formal_host=formal, beichen_catalog=source)))
        restored = reopened.workbench_model_snapshot()
        _check(restored["selection_state"] == "invalid" and restored["model_option_ref"] == ref
               and ref in {option["model_option_ref"] for option in restored["model_options"]}
               and source.runtime_projection().beichen_binding == binding, "recreated_route_auto_reselected")
        projection = reopened.runtime_projection(allow_unconfigured=True)
        _check(projection.workbench_model_ref is None and projection.workbench_channels.channels == []
               and projection.route_errors["workbench"] == invalid, "invalid_route_projected_fallback")
        owner = MobileWorkbenchOwner(root, formal_host=formal, catalog=reopened, runtime_factory=no_runtime)
        stack.callback(owner.close)
        for worker in (owner._worker, owner._catalog_worker):
            if worker is not None:
                worker.join(5)
                _check(not worker.is_alive(), "fixture_catalog_worker_timeout")
        state = owner.snapshot()
        _check(not state["accepting_new_tasks"] and state["automatic_fallback"] is False
               and counts["runtime_factories_called"] == 0, "invalid_owner_started")
        _denied(lambda: owner.require_runtime(new_task=True), MobileWorkbenchOwnerError, invalid)
        counts["invalid_route_denials"] += 1

        selected_again = reopened.select_workbench_model(
            model_option_ref=ref, expected_catalog_revision=restored["catalog_revision"])
        _check(selected_again["selection_state"] == "available"
               and reopened.runtime_projection().workbench_model_ref == ref, "explicit_reselection_failed")
        counts["explicit_selections"] += 1


def _sequence_limit(root, counts):
    import sqlite3

    from core.beichen_hub.capabilities import CapabilityExecutor, CapabilityRegistry
    from core.beichen_hub.capabilities.builtins import FoundationCapabilityProvider
    from core.beichen_hub.capabilities.config import CapabilitiesConfig
    from core.beichen_hub.capabilities.provider import ToolExecutionContext
    from core.beichen_hub.contracts import (
        ActorReference, ControlMode, SessionContext, SourceContext, new_event_id,
        new_execution_id, new_invocation_id, new_run_id,
    )
    from core.beichen_hub.prompting.persona_store import JsonPersonaStateStore
    from core.beichen_hub.state_store.config import RuntimeStateConfig
    from core.beichen_hub.state_store.service import RuntimeStateService
    from mobile_sequence_llm import MobileBeichenSequenceLlmOwner
    from mobile_sequence_nodes import SequenceOwnerExecutionError, _json

    # Include multibyte characters so a character-count check cannot pass.
    limit = 128 * 1024
    text = "\u754c" * ((limit - 3) // 3)
    text += "x" * (limit - 2 - len(text.encode("utf-8")))
    for value, size in ((text[:-1], limit - 1), (text, limit)):
        _check(len(_json(value).encode("utf-8")) == size, "json_byte_boundary_changed")
        counts["accepted_boundary_sizes"] = counts.get("accepted_boundary_sizes", 0) + 1
    try:
        _json(text + "x")
    except ValueError:
        counts["rejected_boundary_sizes"] = 1
    else:
        raise _FailedCheck("json_boundary_plus_one_accepted")
    counts["context_limit_bytes"] = limit

    persona = JsonPersonaStateStore(root / "persona.json")
    work = persona.resolve_work_mode("verification-022")
    registry = CapabilityRegistry(providers=(FoundationCapabilityProvider(persona),),
                                  persona_store=persona, config=CapabilitiesConfig(worker_threads=1))
    runtime_state = RuntimeStateService(config=RuntimeStateConfig(data_directory=str(root / "state")))
    recorded, calls = [], []
    recorder = SimpleNamespace(record_tool_execution_request=lambda *_args, **_kwargs: None,
        record_tool_execution_result=lambda value, **_kwargs: recorded.append(value),
        record_tool_late_result=lambda *_args, **_kwargs: None)
    executor = CapabilityExecutor(registry=registry, recorder=recorder, repository=runtime_state.tool_executions)

    def model_turn(request, *, run_id, invocation_id):
        index = len(calls)
        counts["fixture_model_dispatches"] = index + 1
        _check(index < 2 and run_id == context.run_id and request.metadata["sequence_operation_key"],
               "oversize_or_replayed_context_dispatched")
        _check(sum(message.role == "tool" for message in request.input.messages) == index,
               "wrong_tool_continuation")
        provider_call = f"fixture-context-{index}"
        calls.append(provider_call)
        data = {"text": "x" * (66 * 1024), "tool_calls": [{
            "call_id": provider_call, "name": "beichen_list_capabilities", "arguments": {"limit": 1},
        }]}
        response = SimpleNamespace(outcome=SimpleNamespace(value="completed"),
                                   terminal_event=SimpleNamespace(data=data))
        return SimpleNamespace(done=True, llm_task_id=None, wait=lambda _timeout: response)

    with ExitStack() as stack:
        runtime_state.start()
        stack.callback(runtime_state.stop)
        registry.start()
        stack.callback(registry.stop)
        executor.start()
        stack.callback(executor.stop)
        control = ControlMode.WORKSPACE
        event = object()
        context = ToolExecutionContext(run_id=new_run_id(), invocation_id=new_invocation_id(),
            event_id=new_event_id(), source=SourceContext(adapter="test_only", instance_id="verification-022"),
            actor=ActorReference(kind="user", external_id="test_only"),
            session=SessionContext(session_id="fixture-session", scope="direct"), control_mode=control,
            work_mode=work, work_mode_scope_key=work.scope_key, catalog_snapshot=registry.snapshot(work, control),
            reply_target=None, cancellation_check=lambda: False, root_event=event, current_execution_id=new_execution_id())
        route = {"channel_id": "fixture-channel", "model_id": "fixture-model", "enabled": True}
        gateway = SimpleNamespace(submit=model_turn, generation=1,
                                  _core=SimpleNamespace(_generation=1, _task_cancellations={}))
        app = SimpleNamespace(capability_registry=registry, capability_executor=executor, runtime_state=runtime_state,
                              _primary_personality_route=lambda: route, llm_gateway=gateway)
        scope = object()
        host = SimpleNamespace(scope=scope, governance=_FixtureAuthority(scope), app=app,
            database=SimpleNamespace(path=root / "formal.sqlite3"),
            trusted_run=lambda _run: SimpleNamespace(root_event=event, state=SimpleNamespace(status=SimpleNamespace(value="running"))))
        owner = stack.enter_context(closing(MobileBeichenSequenceLlmOwner(host)))
        operation = dict(instruction="Offline sequence context limit fixture", arguments={}, owner_context=context,
            operation_id="context-limit", cancellation_check=lambda: False, timeout_seconds=10,
            capability_ids=("beichen.list_capabilities",))
        code = "mobile.sequence.llm.next_context_too_large"
        for _ in range(2):
            try:
                owner.execute(**operation)
            except SequenceOwnerExecutionError as error:
                _check((error.status, error.code) == ("failed", code), "sequence_failure_classification")
            else:
                raise _FailedCheck("oversize_sequence_not_rejected")
        _check(len(calls) == len(recorded) == 2 and [row.provider_call_id for row in recorded] == calls
               and all(row.status.value == "succeeded" for row in recorded), "successful_tools_missing_or_replayed")
        db = runtime_state.tool_executions._database
        rows = db.read_all("SELECT tool_call_id FROM tool_executions WHERE run_id=?", (context.run_id,))
        durable = [executor.lookup_existing(context.run_id, row["tool_call_id"]) for row in rows]
        _check(len(durable) == 2 and all(row is not None and row.status.value == "succeeded" for row in durable)
               and {row.execution_id for row in durable} == {row.execution_id for row in recorded},
               "tool_settlement_missing")
        with closing(sqlite3.connect(owner.path)) as operation_db:
            row, = operation_db.execute("SELECT result_json FROM model_operations").fetchall()
        result = json.loads(row[0])
        _check((result["status"], result["code"]) == ("failed", code)
               and result["receipt"]["tool_execution_ids"] == [str(recorded[-1].execution_id)]
               and not owner.has_unresolved(), "sequence_terminal_settlement_missing")
        counts["settled_tools"] = len(durable)
        counts["cached_failure_replays"] = 1


def _elapsed(start):
    return round((time.monotonic() - start) * 1000)


def run(root):
    """Run against packaged Python with synthetic inputs and private temporary databases."""
    start = time.monotonic()
    cases = {}
    with TemporaryDirectory(prefix="runtime-022-", dir=Path(root).resolve(strict=True)) as directory:
        for name, probe in (("C1", _c1), ("C2", _c2), ("E1", _e1), ("sequence_128k", _sequence_limit)):
            case_start, counts = time.monotonic(), {}
            passed = False
            details = {}
            try:
                case_root = Path(directory).resolve() / name
                case_root.mkdir()
                probe(case_root, counts)
                passed = True
            except _FailedCheck as error:
                details["failure"] = str(error)
            except Exception as error:
                # Never disclose exception text, paths, route material or tool results.
                details["failure"] = "unexpected_" + type(error).__name__
                frame = error.__traceback__
                while frame:
                    if frame.tb_frame.f_code is probe.__code__:
                        details["probe_line"] = frame.tb_lineno
                        break
                    frame = frame.tb_next
            cases[name] = {"passed": passed, "elapsed_ms": _elapsed(case_start), "counts": counts, **details}
    return json.dumps({"scope": "isolated_runtime_fixtures", "passed": all(case["passed"] for case in cases.values()),
                       "elapsed_ms": _elapsed(start), "cases": cases}, sort_keys=True, separators=(",", ":"))
