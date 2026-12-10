"""Bind genuine protocol D2 receipts to the exact definition actually read.

The original repository remains the only receipt/TTL/scope authority. These
process-local pins are not grants and are not resumed after a cold start.
"""
from collections import OrderedDict
from contextlib import contextmanager
from copy import copy
from dataclasses import dataclass, replace
import threading

from core.beichen_hub.contracts import CapabilityTargetKind, sequence_canonical_hash, utc_now
from core.beichen_hub.errors import HubRuntimeError
from mobile_skill_contract import INVOKE_ID, MATERIAL_PREFIX, protocol_id_for_skill, public_graph, skill_id_for_protocol
from mobile_tool_result_budget import (
    COMPLETE_DEFINITION_MAX_BYTES, DESCRIBE_PROTOCOL_IDS, GUIDANCE_READER_ID,
    GUIDANCE_RESULT_MAX_BYTES, serialized_output_bytes,
)


INVOKE_IDS = frozenset({"beichen.sequence.run_protocol", "beichen.protocol_registry.invoke"})
MAX_PINS = 2048


def _reject(suffix):
    raise HubRuntimeError("mobile.sequence.disclosure." + suffix,
        "Read this Skill's complete current definition again before invoking it; "
        "the previous disclosure is unavailable or no longer pins this exact graph.")


def _check_complete_output(value, *, guide_id=None):
    limit = GUIDANCE_RESULT_MAX_BYTES if guide_id is not None else COMPLETE_DEFINITION_MAX_BYTES
    if serialized_output_bytes(value) <= limit:
        return limit
    if guide_id is not None:
        raise HubRuntimeError("mobile.sequence.disclosure.guide_result_too_large",
            "The complete release-owned guide definition exceeds the model output budget. "
            "Use the tool beichen_skill_read_guide directly, not beichen_skill_invoke. "
            "If absent from current tools, use beichen_describe_capability with "
            "target_kind=tool and name=" + GUIDANCE_READER_ID + ". "
            "Call the reader with guide_id=" + skill_id_for_protocol(guide_id)
            + " and an exact purpose (omit purpose for its directory). "
            "No definition receipt or execution permission was issued.", retryable=False)
    raise HubRuntimeError("mobile.sequence.disclosure.definition_too_large",
        "The complete definition exceeds the model output budget. "
        "No new definition receipt or execution permission was issued.", retryable=False)


class _PendingReceipts:
    def __init__(self, repository):
        self.repository, self.calls = repository, []

    def issue_definition_receipt(self, **arguments):
        self.calls.append(("issue_definition_receipt", arguments))

    def issue_protocol_receipt(self, **arguments):
        self.calls.append(("issue_protocol_receipt", arguments))

    def commit(self):
        for method, arguments in self.calls:
            getattr(self.repository, method)(**arguments)


def _deferred_describe(delegate, repository, arguments, context):
    from core.beichen_hub.capabilities.builtins import _DescribeCapabilityHandler
    from mobile_tool_navigation import _DescribeOperationGuide
    wrapper = None
    if type(delegate) is _DescribeOperationGuide:
        wrapper, delegate = copy(delegate), delegate.delegate
    if type(delegate) is not _DescribeCapabilityHandler or delegate._disclosure_repository is not repository:
        raise HubRuntimeError("mobile.sequence.disclosure.handler_incompatible",
            "The describe handler cannot safely defer definition disclosure.", retryable=False)
    pending = _PendingReceipts(repository)
    isolated = copy(delegate)
    isolated._disclosure_repository = pending
    if wrapper is not None:
        wrapper.delegate = isolated
        isolated = wrapper
    return isolated.execute(arguments, context), pending


def _key(protocol):
    return (protocol.protocol_id, protocol.version,
        sequence_canonical_hash(protocol.model_dump(mode="json")))


def _protocol_pin(key, package_hash):
    return {"protocol_id": key[0], "version": key[1], "definition_hash": key[2],
        "package_hash": package_hash}


def _guide_chart_dependency(protocol, context):
    from mobile_data_chart import PROTOCOL_ID, data_chart_protocol
    if protocol.protocol_id != PROTOCOL_ID:
        return
    from mobile_data_chart_history import historical_data_chart_protocols
    if protocol not in (data_chart_protocol(), *historical_data_chart_protocols()):
        return
    dependency = "beichen.data_chart.design_stage"
    if dependency not in context.catalog_snapshot.provider_capability_ids:
        raise HubRuntimeError("mobile.data_chart.dependency_definition_required",
            "This chart ability requires its tool definition in the current invocation. "
            'Call beichen_describe_capability with {"name":"beichen.data_chart.design_stage",'
            '"target_kind":"tool"}, then invoke the ability with the same input. '
            "No chart stage was started. Reading an ability does not grant its child tools.",
            retryable=False)


def _guide_multimedia_dependency(protocol, context):
    from mobile_multimedia import PREFIX, PROTOCOL_ID, multimedia_protocol
    if protocol.protocol_id != PROTOCOL_ID:
        return
    from mobile_multimedia_history import historical_multimedia_protocols
    if protocol not in (multimedia_protocol(), *historical_multimedia_protocols()):
        return
    if PREFIX + "inspect" not in context.catalog_snapshot.provider_capability_ids:
        raise HubRuntimeError("mobile.multimedia.dependency_definition_required",
            "Read the media navigation tool once with beichen_describe_capability "
            '{"name":"beichen.multimedia.inspect","target_kind":"tool"}, then invoke '
            'this ability with input={"request":{"action":"navigate","branch":"audio_detailed"}} '
            "(choose the actual branch). Navigation does not accept path/url/source_ref; "
            "inspect the source after navigation. No media operation was started. "
            "Reading an ability does not grant its child tools.", retryable=False)


def _guide_multimedia_input(protocol, input_data):
    from jsonschema import Draft202012Validator
    from mobile_multimedia import multimedia_protocol

    if protocol != multimedia_protocol():
        return
    if not Draft202012Validator(protocol.metadata["input_schema"]).is_valid(input_data):
        raise HubRuntimeError("mobile.multimedia.navigation_input_invalid",
            'This ability only navigates: input={"request":{"action":"navigate",'
            '"branch":"audio_detailed"}} (choose the actual branch; branch is optional). '
            "Do not pass action=inspect or path/url/source_ref here. After navigation, "
            "call beichen_multimedia_inspect separately with action=inspect and exactly one source. "
            "No child tool ran and no source was opened; correct the input rather than retrying it unchanged.",
            retryable=False)


def _with_entry_prerequisites(result, protocol, context, *, max_bytes):
    """Optional advice for exact owned entries; never disclose their tools."""
    if protocol.protocol_id not in {"beichen.data_chart.design", "beichen.multimedia.read"}:
        return result
    from mobile_data_chart import data_chart_protocol
    from mobile_multimedia import multimedia_protocol

    dependency = None
    if protocol == data_chart_protocol():
        dependency = "beichen.data_chart.design_stage"
    elif protocol == multimedia_protocol():
        dependency = "beichen.multimedia.inspect"
    if dependency is None:
        return result
    candidate = {**result, "entry_prerequisites": [{
        "node_id": protocol.entry_node, "capability_id": dependency,
        "describe_arguments": {"name": dependency, "target_kind": "tool"},
        "current_request_has_tool": dependency in context.catalog_snapshot.provider_capability_ids,
        "schema_definition_included": False,
    }], "prerequisite_observed_invocation_id": str(context.invocation_id),
        "prerequisite_note": "执行入口前核对所列依赖是否在当前tools；未披露时只补读指名工具，"
        "互不依赖的定义可在现有同批中读取。历史读过不等于本次可调用，"
        "已有有效回执但未进入本次tools时原因未知，不从头查目录或先invoke试错。"
        "本提示不是工具定义或授权，也不保证下一请求已绑定依赖。"}
    return candidate if serialized_output_bytes(candidate) <= max_bytes else result


def _is_owned_navigable_guide(protocol):
    from mobile_guidance_reader import NAVIGABLE_GUIDE_IDS
    from mobile_operating_guidance import operating_guidance_protocols

    # Only exact release-owned navigable manuals use the section reader.
    # User protocols and all historical definitions retain their D2 contract.
    return protocol.protocol_id in NAVIGABLE_GUIDE_IDS and protocol in operating_guidance_protocols()


@dataclass(frozen=True)
class _Pin:
    receipt_id: str
    key: tuple
    package_hash: str | None
    expires_at: object


class MobileSequenceDisclosureOwner:
    def __init__(self, app):
        self.app = app
        self._pins, self._lock, self._local = OrderedDict(), threading.RLock(), threading.local()

    def _store(self):
        owner = getattr(self.app, "sequence_activation_owner", None)
        if owner is None:
            _reject("owner_unavailable")
        return owner.store

    def phone_entry(self, result, arguments, context, *, capability_id, protocol=None, pending_disclosures=None):
        from mobile_phone_guidance import PHONE_GUIDE_ID
        from mobile_phone_operation import CAPABILITY_ID, LLM_NAME, phone_operation_protocol
        provider = getattr(self.app.sequence_runtime, "android_phone_operations", None)
        if provider is None:
            return result
        current = phone_operation_protocol()
        if protocol is not None:
            if protocol != current:
                return result
        elif capability_id == GUIDANCE_READER_ID:
            if (arguments.get("guide_id") != PHONE_GUIDE_ID or result.get("version") != current.version
                    or result.get("matched") is not True):
                return result
        elif (arguments.get("name") not in {CAPABILITY_ID, LLM_NAME}
                or result.get("target_id") != CAPABILITY_ID):
            return result
        navigation = provider.entry_navigation(arguments, context, capability_id=capability_id)
        enriched = {**result, "navigation": navigation}
        definitions = provider._tool_definitions(context, [LLM_NAME]) if navigation["available"] else []
        embedded = current.metadata["tool_definitions"] if protocol is not None else []
        # A current ability embeds its complete planner definition. The plain
        # reader needs that genuine definition as a sidecar, not a schema card.
        if definitions and definitions[0].model_dump(mode="json") not in embedded and capability_id != "beichen.describe_capability":
            enriched["tool_definitions"] = [item.model_dump(mode="json") for item in definitions]
        elif definitions and protocol is not None and definitions[0].model_dump(mode="json") not in embedded:
            enriched["tool_definitions"] = [item.model_dump(mode="json") for item in definitions]
        # The phone index and planner keep their existing smaller output bound.
        if serialized_output_bytes(enriched) > GUIDANCE_RESULT_MAX_BYTES - 1536:
            raise HubRuntimeError("mobile.phone_operation.navigation_too_large",
                "The complete phone navigation and definitions exceed the original result budget; nothing was truncated.")
        if protocol is not None or capability_id == GUIDANCE_READER_ID:
            if pending_disclosures is None:
                provider._disclose_tools(definitions, context)
            else:
                pending_disclosures.append((provider, definitions))
        return enriched

    def _eligible(self, context):
        return self.app.runtime_state.capability_disclosures.list_eligible_definition_receipts(
            run_id=context.run_id, logical_work_thread=context.logical_work_thread,
            work_mode_id=context.work_mode.definition.mode_id, control_mode=context.control_mode,
            catalog_generation=context.catalog_snapshot.generation,
            catalog_hash=context.catalog_snapshot.catalog_hash)

    def _prune(self):
        now = utc_now()
        for identifier, pin in tuple(self._pins.items()):
            if pin.expires_at <= now:
                self._pins.pop(identifier, None)
        while len(self._pins) >= MAX_PINS:
            self._pins.popitem(last=False)

    def _with_invocation_entry(self, projected, context, limit, *, guide_already_returned=False):
        from core.beichen_hub.capabilities.builtins import _DescribeCapabilityHandler
        from mobile_tool_navigation import _DescribeOperationGuide

        repository = self.app.runtime_state.capability_disclosures
        if not any(item.capability_id == INVOKE_ID for item in context.catalog_snapshot.capabilities):
            return projected, None
        delegate = _DescribeOperationGuide(_DescribeCapabilityHandler(self.app.sequence_protocols, repository))
        entry, pending = _deferred_describe(delegate, repository, {"name": INVOKE_ID, "target_kind": "tool"}, context)
        candidate = {**projected, "invocation_entry": entry,
            "invocation_guide": "使用 beichen_skill_invoke；skill_id 取此 Skill 的 ID，input 遵守其输入契约。"
            "如尚未精读依赖工具，先读取所需定义。"}
        if guide_already_returned:
            candidate["invocation_guide"] = "完整笔记指南已返回。直接按指南精读并调用取材工具；invoke 只会重复指南。"
        if serialized_output_bytes(candidate) <= limit:
            return candidate, pending
        if guide_already_returned:
            return projected, None
        fallback = {**projected, "invocation_guide":
            "本次未披露调用入口；执行前单独精读 beichen.skill.invoke 的完整工具定义。"}
        return (fallback if serialized_output_bytes(fallback) <= limit else projected), None

    def _issue_skill_pin(self, receipt_target, key, package_hash, context):
        receipt = self.app.runtime_state.capability_disclosures.issue_protocol_receipt(
            protocol_id=receipt_target, catalog_generation=context.catalog_snapshot.generation,
            catalog_hash=context.catalog_snapshot.catalog_hash, work_mode=context.work_mode,
            control_mode=context.control_mode, run_id=context.run_id, invocation_id=context.invocation_id,
            logical_work_thread=context.logical_work_thread)
        if not any(item.receipt_id == receipt.receipt_id for item in self._eligible(context)):
            _reject("receipt_unavailable")
        with self._lock:
            self._prune()
            self._pins[receipt.receipt_id] = _Pin(receipt.receipt_id, key, package_hash, receipt.expires_at)

    def describe_skill(self, skill_id, context, *, arguments, capability_id):
        identifier = protocol_id_for_skill(skill_id)
        catalog = self.app.mobile_skill_catalog
        pending_disclosures = []
        if identifier.startswith("android:skill:"):
            detail = catalog.detail(skill_id, include_disabled=False, include_managed_body=False)
            binding = catalog.managed_route(identifier)
            key = (identifier, binding.owner_ref, binding.owner_version)
            if detail["owner_ref"] != binding.owner_ref or detail["version"] != binding.owner_version:
                _reject("definition_changed")
            package_hash = detail["content_sha256"]
            definition = {"skill_id": identifier, "skill_name": detail["display_name"],
                "description": detail["description"], "version": binding.owner_version,
                "input_schema": binding.input_schema, "output_schema": binding.output_schema}
            projected = {"target_kind": "skill", "target_id": identifier, "skill_id": identifier,
                "source": "managed", "definition": definition,
                "skill_pin": {"skill_id": identifier, "owner_ref": binding.owner_ref,
                    "version": binding.owner_version, "content_sha256": package_hash}}
            limit = _check_complete_output(projected)
            projected, pending = self._with_invocation_entry(projected, context, limit)
            self._issue_skill_pin(identifier, key, package_hash, context)
            if pending is not None:
                pending.commit()
            return projected

        store = self._store()
        with store.lock:
            protocol = self.app.sequence_protocols.get(identifier)
            key = _key(protocol)
            if store.protocols.get(key) != protocol:
                _reject("definition_changed")
            detail = catalog.detail(skill_id, include_disabled=False)
            public_id = detail["skill_id"]
            package_hash = store.package_hashes.get(key)
            projected = {"target_kind": "skill", "target_id": public_id, "skill_id": public_id,
                "source": detail["source"], "definition": public_graph(detail["definition"]),
                "skill_pin": {**public_graph(_protocol_pin(key, package_hash)), "skill_id": public_id}}
            if detail["source"] == "official":
                projected["package"] = {key: detail[key] for key in ("name", "metadata", "body", "files", "flow")}
            projected = self.phone_entry(projected, arguments, context,
                capability_id=capability_id, protocol=protocol, pending_disclosures=pending_disclosures)
            limit = _check_complete_output(projected, guide_id=identifier if _is_owned_navigable_guide(protocol) else None)
            from mobile_journal_skill import SKILL_ID, note_organizing_protocol
            projected, pending = self._with_invocation_entry(projected, context, limit,
                guide_already_returned=detail["source"] == "official" and public_id == SKILL_ID
                and bool(projected.get("package", {}).get("body")) and protocol == note_organizing_protocol())
            projected = _with_entry_prerequisites(projected, protocol, context, max_bytes=limit)
            self._issue_skill_pin(identifier, key, package_hash, context)
            if pending is not None:
                pending.commit()
            for provider, definitions in pending_disclosures:
                provider._disclose_tools(definitions, context)
            return projected

    def assert_managed_admission(self, identifier, binding, context):
        pin = self._select(identifier, context)
        if pin.key != (identifier, binding.owner_ref, binding.owner_version):
            _reject("definition_changed")

    def describe(self, delegate, arguments, context, *, canonical):
        identifier = str(arguments["protocol_id"] if canonical else arguments["name"])
        store = self._store()
        with store.lock:
            protocol = self.app.sequence_protocols.get(identifier).model_copy(deep=True)
            key = _key(protocol)
            guide_id = identifier if _is_owned_navigable_guide(protocol) else None
            before = {item.receipt_id for item in self._eligible(context)}
            pending = None
            if canonical:
                result = delegate.execute(arguments, context)
            else:
                result, pending = _deferred_describe(delegate,
                    self.app.runtime_state.capability_disclosures, arguments, context)
            body = result if canonical else result.get("definition") if isinstance(result, dict) else None
            from core.beichen_hub.capabilities.builtins import _protocol_model_dump
            if (body != _protocol_model_dump(protocol) or protocol.protocol_id != identifier
                    or self.app.sequence_protocols.get(identifier) != protocol
                    or store.protocols.get(key) != protocol):
                _reject("definition_changed")
            definition = protocol.model_dump(mode="json")
            pending_disclosures = []
            projected = definition if canonical else self.phone_entry(
                {**result, "definition": definition,
                    "protocol_pin": _protocol_pin(key, store.package_hashes.get(key))},
                arguments, context, capability_id="beichen.describe_capability",
                protocol=protocol, pending_disclosures=pending_disclosures)
            limit = _check_complete_output(projected, guide_id=guide_id)
            invocation_pending = None
            if not canonical:
                invocation_entry, candidate_pending = _deferred_describe(delegate,
                    self.app.runtime_state.capability_disclosures,
                    {"name": INVOKE_ID, "target_kind": "tool"}, context)
                candidate = {**projected, "invocation_entry": invocation_entry,
                    "invocation_guide": "执行本能力使用本次完整披露的 beichen_skill_invoke，"
                    "skill_id 取本能力 ID，input 遵守本能力输入契约；仍须先读依赖工具。"}
                # Preserve a large user definition that fits on its own. No
                # entry receipt is issued when its full sidecar cannot fit.
                if serialized_output_bytes(candidate) <= limit:
                    projected, invocation_pending = candidate, candidate_pending
                else:
                    fallback = {**projected, "invocation_guide":
                        "本次未披露调用入口；执行前单独精读 beichen.skill.invoke 的完整工具定义。"}
                    if serialized_output_bytes(fallback) <= limit:
                        projected = fallback
                # Full definitions and the existing invocation entry take priority.
                try:
                    projected = _with_entry_prerequisites(projected, protocol, context, max_bytes=limit)
                except Exception:
                    pass
            if pending is not None:
                pending.commit()
            if invocation_pending is not None:
                invocation_pending.commit()
            if canonical:
                # The compatibility describe handler did not issue a receipt.
                # Use the same original repository, scope and TTL contract.
                self.app.runtime_state.capability_disclosures.issue_protocol_receipt(
                    protocol_id=identifier, catalog_generation=context.catalog_snapshot.generation,
                    catalog_hash=context.catalog_snapshot.catalog_hash, work_mode=context.work_mode,
                    control_mode=context.control_mode, run_id=context.run_id,
                    invocation_id=context.invocation_id, logical_work_thread=context.logical_work_thread)
            receipts = [item for item in self._eligible(context)
                if item.receipt_id not in before and item.target_kind == CapabilityTargetKind.ABILITY_PROTOCOL
                and item.target_id == identifier and item.origin_invocation_id == context.invocation_id]
            if len(receipts) != 1:
                _reject("receipt_unavailable")
            receipt = receipts[0]
            for provider, definitions in pending_disclosures:
                provider._disclose_tools(definitions, context)
            with self._lock:
                self._prune()
                self._pins[receipt.receipt_id] = _Pin(receipt.receipt_id, key,
                    store.package_hashes.get(key), receipt.expires_at)
            # The original compatibility projection omitted version and node
            # metadata. Return the genuine complete source definition that is
            # bound to this receipt, not a reconstructed model of its preview.
            return projected

    def _select(self, identifier, context):
        receipts = sorted((item for item in self._eligible(context)
            if item.target_kind == CapabilityTargetKind.ABILITY_PROTOCOL and item.target_id == identifier),
            key=lambda item: (item.issued_at, item.receipt_id), reverse=True)
        if not receipts:
            _reject("definition_required")
        with self._lock:
            pin = self._pins.get(receipts[0].receipt_id)
        if pin is None:
            _reject("exact_pin_required")
        return pin

    def _assert_pin(self, pin, protocol, context):
        store = self._store()
        if (pin.key != _key(protocol) or pin.package_hash != store.package_hashes.get(pin.key)
                or store.protocols.get(pin.key) != protocol):
            _reject("definition_changed")
        if not any(item.receipt_id == pin.receipt_id for item in self._eligible(context)):
            _reject("receipt_unavailable")

    @contextmanager
    def admission(self, identifier, context, input_data):
        with self._store().lock:
            pin = self._select(identifier, context)
            protocol = self.app.sequence_protocols.get(identifier)
            self._assert_pin(pin, protocol, context)
            _guide_chart_dependency(protocol, context)
            _guide_multimedia_dependency(protocol, context)
            _guide_multimedia_input(protocol, input_data)
        previous = getattr(self._local, "current", None)
        self._local.current = (pin, context)
        try:
            yield
        finally:
            self._local.current = previous

    def assert_admission(self, protocol, context):
        """Called under the existing root journal admission/activation lock."""
        current = getattr(self._local, "current", None)
        if current is None:
            # Trusted owner/backend calls keep their existing admission contract.
            return
        pin, expected_context = current
        if expected_context is not context:
            _reject("scope_changed")
        self._assert_pin(pin, protocol, context)


class _Handler:
    def __init__(self, delegate, owner, kind):
        self.delegate, self.owner, self.kind = delegate, owner, kind

    def execute(self, arguments, context):
        if self.kind == "invoke":
            with self.owner.admission(str(arguments["protocol_id"]), context, arguments.get("input", {})):
                return self.delegate.execute(arguments, context)
        if self.kind == "describe":
            return self.owner.describe(self.delegate, arguments, context, canonical=True)
        if self.kind == "guide":
            result = self.delegate.execute(arguments, context)
            return self.owner.phone_entry(result, arguments, context, capability_id=GUIDANCE_READER_ID)
        if arguments.get("target_kind") == "skill":
            return self.owner.describe_skill(arguments["name"], context,
                arguments=arguments, capability_id="beichen.describe_capability")
        if arguments.get("target_kind") == "mcp":
            from mobile_tool_navigation import capability_navigation_kind, mcp_owner_cards
            direct = next((item for item in mcp_owner_cards(self.owner.app, context.catalog_snapshot)
                if item["owner_ref"] == arguments["name"]), None)
            if direct is not None:
                entry, pending = _deferred_describe(self.delegate,
                    self.owner.app.runtime_state.capability_disclosures,
                    {"name": MATERIAL_PREFIX + "describe", "target_kind": "tool"}, context)
                projected = {**direct, "disclosure_entry": entry}
                _check_complete_output(projected)
                pending.commit()
                return projected
            arguments = {**arguments, "target_kind": "tool"}
            result, pending = _deferred_describe(self.delegate,
                self.owner.app.runtime_state.capability_disclosures, arguments, context)
            if capability_navigation_kind(self.owner.app, result["target_id"]) != "mcp":
                raise HubRuntimeError("HUB-CAPABILITY-UNKNOWN", "The requested capability is not MCP.")
            projected = {**result, "target_kind": "mcp"}
            _check_complete_output(projected)
            pending.commit()
            return projected
        if arguments.get("target_kind", "tool") != CapabilityTargetKind.ABILITY_PROTOCOL.value:
            result, pending = _deferred_describe(self.delegate,
                self.owner.app.runtime_state.capability_disclosures, arguments, context)
            projected = self.owner.phone_entry(result, arguments, context,
                capability_id="beichen.describe_capability")
            _check_complete_output(projected)
            pending.commit()
            return projected
        return self.owner.describe(self.delegate, arguments, context, canonical=False)


def wrap_protocol_disclosure_registration(registration, runtime):
    identifier = registration.definition.capability_id
    kind = ("invoke" if identifier in INVOKE_IDS else "describe" if identifier in DESCRIBE_PROTOCOL_IDS
        else "guide" if identifier == GUIDANCE_READER_ID
        else "generic" if identifier == "beichen.describe_capability" else None)
    if kind is None:
        return registration
    owner = getattr(runtime, "android_disclosure_owner", None)
    if not isinstance(owner, MobileSequenceDisclosureOwner) or owner.app.sequence_runtime is not runtime:
        raise ValueError("Exact protocol disclosure requires the composition-owned runtime")
    return replace(registration, handler=_Handler(registration.handler, owner, kind))
