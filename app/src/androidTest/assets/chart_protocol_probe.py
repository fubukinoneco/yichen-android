"""Test-only original executor/Sequence chain. No model or real user identity."""
from contextlib import contextmanager
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace as NS
from uuid import uuid4

from core.beichen_hub.application import _sequence_tool_arguments
from core.beichen_hub.authz import BeichenAuthorizationCapabilityPolicy
from core.beichen_hub.capabilities import CapabilityExecutor, CapabilityRegistry, FoundationCapabilityProvider
from core.beichen_hub.capabilities.provider import ToolExecutionContext
from core.beichen_hub.contracts import (ActorReference, ControlMode, ExecutionContext, InboundEvent, MessagePayload,
    ReplyTarget, SourceContext, SessionContext, TextContentPart, ToolCallItem, new_run_id, utc_now)
from core.beichen_hub.prompting.persona_store import JsonPersonaStateStore
from core.beichen_hub.sequence_protocol import (AbilityProtocolRegistry, CapabilityExecutorNodePort,
    ProtocolNodeDispatcher, ProtocolRuntime, RuntimeAbilityProtocolProvider)
from core.beichen_hub.contracts import ProtocolNodeType
from core.beichen_hub.state_store import RuntimeStateConfig, RuntimeStateService
from mobile_data_chart import (MobileDataChartProvider, PROTOCOL_ID, chart_form,
    data_chart_protocol, install_data_chart_metadata)
from mobile_media_payload_cache import MobileMediaPayloadCache


def registration(chart_id="bars", chart_type="bar"):
    branch = chart_type + ".general.v2"
    return {"id": chart_id, "type": chart_type, "title": "Synthetic comparison", "note_id": "chart-fixture",
        "note_version": 1, "audience": "Synthetic fixture", "question": "Compare two fixture values",
        "prototype": "Synthetic A has value 2 and B has value 5. The chart compares one shared unit.",
        "object": "Synthetic A and B", "angle": "Comparable fixture values", "purpose": "Compare magnitude",
        "source": "Synthetic test data, not user facts", "limits": "No causal or population claim",
        "semantics": {key: "Synthetic common units and explicit fixture ordering" for key in chart_form(branch)["semanticFields"]},
        "data": {"source": "Synthetic fixture", "unit": "units", "xLabel": "Fixture", "yLabel": "Value",
            "values": [{"x": "A", "y": 2}, {"x": "B", "y": 5}]}}


def navigate(session="three_stage"):
    return {"action": "navigate", "session": session, "trigger": "explicit_visual_request",
        "need": "Compare fixture values", "trigger_evidence": "Test requests a chart",
        "expected_gain": "Make relative magnitudes visible"}


class ChartProtocolFixture:
    """Synthetic scope/cache backend; original SQLite executor and graph owners."""
    def __init__(self, root, native_port, session, generation, *, files=None, library_path="TEST-only-no-native-publisher"):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.scope = NS(workspace_id="synthetic-chart-workspace", person_id="synthetic-chart-person",
            source_scope_id="synthetic-chart-source", auth_session_id=session, auth_generation=generation)
        self.cache_rows, self.cache_calls, self.records, self.trace = {}, [], {}, []
        self.authenticated, self.cancelled = True, False

        @contextmanager
        def authenticated():
            if not self.authenticated:
                raise PermissionError("Synthetic scope revoked")
            yield {"auth_session_id": session, "generation": generation}

        def command(action, *, command):
            assert action == "media_payload_cache"
            values = dict(command)
            action = values.pop("action")
            self.cache_calls.append((action, values))
            relative = values.get("path")
            if action in {"reserve", "commit"}:
                self.cache_rows[relative] = {"known": True, "available": action == "commit", "expired": False, **values}
                return {}
            if action == "inspect":
                return self.cache_rows.get(relative, {"known": False, "available": False, "expired": False})
            raise AssertionError("Unexpected test cache command: " + action)

        identity = NS(authenticated_operation=authenticated, library_path=library_path,
            _workspace_call=command)
        governance = NS(authorize=lambda *a, **k: None)
        self.state = RuntimeStateService(config=RuntimeStateConfig(data_directory=str(self.root / "state")))
        self.state.start()
        self.app = NS(runtime_state=self.state, runtime=NS(lifecycle_status=NS(value="running"), generation=1))
        host = NS(identity=identity, scope=self.scope, governance=governance, app=self.app,
            trusted_run=lambda run, **kwargs: self.records[run])
        self.owner = NS(root=self.root, formal_host=host, app=self.app, workspace_runtime=None,
            device_read_port=NS(documents_port=native_port), media_payload_cache=MobileMediaPayloadCache(identity, scope=self.scope))
        install_data_chart_metadata()
        self.charts = MobileDataChartProvider(self.owner, files=files)
        self.persona = JsonPersonaStateStore(self.root / "persona.json")
        self.work = self.persona.resolve_work_mode("chart-protocol-fixture")
        published = RuntimeAbilityProtocolProvider("test_chart_protocol")
        published.register(data_chart_protocol())
        self.protocols = AbilityProtocolRegistry(providers=(published,))
        self.protocols.start()
        self.sequence = ProtocolRuntime(registry=self.protocols, artifact_root=self.root / "artifacts",
            node_dispatcher=ProtocolNodeDispatcher())
        foundation = FoundationCapabilityProvider(self.persona, ability_protocol_service=self.protocols,
            ability_protocol_runtime=self.sequence)
        provider = NS(provider_id="test_original_sequence_entry", load=lambda: tuple(item for item in foundation.load()
            if item.definition.capability_id == "beichen.sequence.run_protocol"))
        self.registry = CapabilityRegistry(providers=(provider, self.charts), persona_store=self.persona)
        self.registry.start()
        recorder = NS(record_tool_execution_request=lambda *a, **k: None,
            record_tool_execution_result=lambda result, **k: self.trace.append(result),
            record_tool_late_result=lambda *a, **k: None)
        self.executor = CapabilityExecutor(registry=self.registry, recorder=recorder,
            policy=BeichenAuthorizationCapabilityPolicy(), repository=self.state.tool_executions)
        self.app.capability_executor = self.executor
        self.sequence.install_node_owner_port(ProtocolNodeType.TOOL, CapabilityExecutorNodePort(
            executor=self.executor, context_factory=lambda request: request.owner_context,
            argument_resolver=_sequence_tool_arguments))
        self.sequence.start()
        self.executor.start()
        self.context = self.new_context()

    def new_context(self, conversation="chart-fixture"):
        run_id = new_run_id()
        event = InboundEvent(deduplication_key="chart-fixture:" + uuid4().hex, event_type="message", occurred_at=utc_now(),
            execution=ExecutionContext(control_mode=ControlMode.WORKSPACE), direct_user_interaction=True,
            source=SourceContext(adapter="native_frontend", instance_id="native-default"),
            actor=ActorReference(kind="user", external_id="synthetic-chart-person"),
            session=SessionContext(session_id=conversation, scope="direct"),
            reply_target=ReplyTarget(adapter="native_frontend", instance_id="native-default", address={"session_id": conversation}),
            payload=MessagePayload(content=[TextContentPart(text="Synthetic chart fixture")]))
        self.records[run_id] = NS(root_event=event, state=NS(status=NS(value="running")))
        catalog = self.registry.snapshot(self.work, ControlMode.WORKSPACE)
        return ToolExecutionContext(run_id=run_id, invocation_id="inv_" + uuid4().hex, event_id=event.event_id,
            source=event.source, actor=event.actor, session=event.session, control_mode=ControlMode.WORKSPACE,
            work_mode=self.work, work_mode_scope_key=self.work.scope_key, catalog_snapshot=catalog,
            reply_target=event.reply_target, cancellation_check=lambda: self.cancelled, root_event=event, runtime_generation=1)

    def call(self, name, arguments, *, context=None):
        parent = replace(context or self.context, invocation_id="inv_" + uuid4().hex)
        return self.executor.execute_ordered([ToolCallItem(tool_name=name, arguments=arguments,
            provider_call_id="chart-" + uuid4().hex)], catalog=parent.catalog_snapshot, context=parent).results[0]

    def stage(self, request):
        return self.call("beichen_sequence_run_protocol", {"protocol_id": PROTOCOL_ID, "input": {"request": request}})

    def stage_output(self, result):
        assert result.status.value == "succeeded", result.model_dump(mode="json")
        return result.output["steps"][0]["output"]

    def close(self):
        self.charts.close()
        self.executor.stop()
        self.sequence.stop()
        self.registry.stop()
        self.protocols.stop()
        self.state.stop()


def run_json(root, native_port, session, generation, library_path):
    fixture = ChartProtocolFixture(root, native_port, session, generation, library_path=library_path)
    try:
        first = fixture.stage(navigate())
        assert len(fixture.stage_output(first)["navigation"]) == 17
        second = fixture.stage({"action": "select", "session": "three_stage",
            "selection": [{"id": "bars", "branch": "bar.general.v2"}]})
        assert len(fixture.stage_output(second)["forms"]) == 1
        third = fixture.stage({"action": "submit", "session": "three_stage", "registrations": [registration()]})
        generated = fixture.stage_output(third)
        assert generated["status"] == "completed" and generated["sent"] is False
        assert not any(result.response_attachments for result in (first, second, third))
        assert not fixture.state._database.read_all("SELECT * FROM response_outbox")
        image = generated["images"][0]
        sent = fixture.call("beichen_data_chart_send", {"chart_refs": [image["chart_ref"]], "idempotency_key": "send-fixture"})
        assert sent.status.value == "succeeded" and len(sent.response_attachments) == 1
        attachment = sent.response_attachments[0]
        content = Path(attachment.locators[0].value).read_bytes()
        assert hashlib.sha256(content).hexdigest() == image["sha256"]
        replay = fixture.call("beichen_data_chart_send", {"chart_refs": [image["chart_ref"]], "idempotency_key": "send-fixture"})
        assert replay.status.value == "succeeded" and not replay.response_attachments and replay.output["cached"] is True
        children = [row for row in fixture.state._database.read_all("SELECT * FROM tool_executions")
            if fixture.state.tool_executions._decode_request(row).capability_id == "beichen.data_chart.design_stage"]
        assert len(children) == 3 and all(row["origin_kind"] == "ability_protocol" for row in children)
        assert {fixture.state.tool_executions._decode_binding(row).parent_operation_id for row in children} == {
            first.execution_id, second.execution_id, third.execution_id}
        return json.dumps({"passed": True, "model_calls": 0, "identity": "synthetic_fixture",
            "cache_backend": "test_only_memory_lease_backend", "native_renderer": "actual",
            "sequence": "original_TOOL_to_OUTPUT_and_run_protocol", "generation_attachments": 0,
            "explicit_send_attachments": len(sent.response_attachments), "replay_attachments": 0,
            "png_sha256": image["sha256"], "width": image["width"], "height": image["height"]})
    finally:
        fixture.close()
