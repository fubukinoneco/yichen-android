"""Authenticated projections and narrowly scoped Sequence lifecycle management.

Definition construction remains a model-owned governed action. Native lifecycle
writes require the real human core password receipt, never read authority.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from core.beichen_hub.contracts import ProtocolInterfaceCard, ProtocolInterfaceKind, ProtocolNodeType, canonical_json_hash
from core.beichen_hub.errors import HubRuntimeError, HUB_CAPABILITY_EXECUTION_UNCERTAIN
from core.beichen_hub.governance.contracts import HardPermission, CORE_ADMIN_GROUP_ID
from core.beichen_hub.sequence_protocol import NodeReferenceChecker, SQLiteProtocolInvocationJournal
from core.beichen_hub.sequence_protocol.dispatcher import ProtocolNodeDispatchRequest
from core.beichen_hub.sequence_protocol.package import _load_candidate, _validate_published_package
from mobile_identity import MobileIdentityError
from mobile_persona_commands import MobilePersonaCommandError, _binding, _password
from mobile_sequence import sequence_snapshot
from xingshi_contracts import XingshiAccessDenied


_OPERATIONS = frozenset({"management.snapshot", "management.interfaces", "management.interface",
    "management.protocol", "management.journal", "management.invocation", "management.candidates",
    "management.candidate", "management.prompt", "management.lifecycle", "management.set_enabled", "management.remove"})
_WRITE_OPERATIONS = frozenset({"management.set_enabled", "management.remove"})
_IDENTIFIER = re.compile(r"^[A-Za-z0-9_.:-]{1,256}$")
_PACKAGE_ID = re.compile(r"^[A-Za-z0-9_.()-]{1,256}$")
_MAX_OUTPUT_BYTES = 512 * 1024
_MAX_MATERIAL_BYTES = 2 * 1024 * 1024
_DESKTOP_OWNER_TYPES = frozenset({ProtocolNodeType.TOOL, ProtocolNodeType.SCRIPT, ProtocolNodeType.POLICY})


class MobileSequenceManagementError(RuntimeError):
    retryable = False
    outcome_unknown = False

    def __init__(self, suffix, *, outcome_unknown=False):
        self.code = "mobile.sequence." + suffix
        self.outcome_unknown = outcome_unknown
        super().__init__(self.code)


def _reject(suffix="management_request_invalid"):
    raise MobileSequenceManagementError(suffix)


def _keys(payload, required=(), optional=()):
    if not set(required) <= payload.keys() or payload.keys() - set(required) - set(optional):
        _reject()


def _json(value, *, limit=_MAX_OUTPUT_BYTES):
    encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > limit:
        _reject("management_projection_too_large")
    return json.loads(encoded)


def _identifier(value):
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        _reject()
    return value


def _interface_ref(value):
    # SCRIPT/MCP references are opaque owner identifiers, not paths to read.
    if (not isinstance(value, str) or not 1 <= len(value) <= 512
            or value != value.strip() or any(ord(char) < 32 for char in value)):
        _reject()
    return value


def _page(payload, *, default=24):
    limit, offset = payload.get("limit", default), payload.get("offset", 0)
    if type(limit) is not int or not 1 <= limit <= 64 or type(offset) is not int or not 0 <= offset <= 1000000:
        _reject()
    return limit, offset


def _generation(payload, expected):
    value = payload.get("expected_generation")
    if type(value) is not int or value < 1:
        _reject()
    if value != expected:
        _reject("management_generation_changed")


def _interface_catalog(app):
    mode = app.persona_store.resolve_work_mode("native-sequence")
    from core.beichen_hub.contracts import ControlMode
    tools = app.capability_registry.snapshot(mode, ControlMode.PROJECT)
    # These are disclosure projections, not registrations in the interface owner.
    cards = tuple(ProtocolInterfaceCard.from_capability(item) for item in tools.capabilities)
    from mobile_sequence_extra_nodes import memory_interface_cards
    cards = (*cards, *memory_interface_cards(app))
    return app.sequence_interfaces.snapshot(include_on_request=True, extra_interfaces=cards)


def _projection_delegate(port):
    from mobile_sequence_activation import MobileSequenceActivationPort
    return port.snapshot_binding_status()["delegate"] if isinstance(port, MobileSequenceActivationPort) else port


def _node_owners(app):
    ports = app.sequence_runtime.node_dispatcher._owner_ports
    result = []
    for kind in ProtocolNodeType:
        internal = kind in {ProtocolNodeType.CONDITION, ProtocolNodeType.OUTPUT}
        port = _projection_delegate(ports.get(kind))
        bindings = getattr(port, "bindings", None)
        count = len(bindings) if bindings is not None else None
        if kind == ProtocolNodeType.POLICY and port is not None:
            count = len(port._allowed_nodes)
        state = ("runtime_internal" if internal else "owner_unavailable" if port is None
                 else "frozen_no_authority_marker" if kind == ProtocolNodeType.POLICY
                 else "installed_without_bindings" if count == 0 else "owner_installed")
        result.append({"node_type": kind.value, "state": state,
            "desktop_formal_owner": internal or kind in _DESKTOP_OWNER_TYPES,
            "binding_count": count, "health": dict(port.health())
                if callable(getattr(port, "health", None)) else None})
    return result


def _protocol_projection(app, protocol, catalog):
    from mobile_sequence_activation import MobileSequenceActivationPort
    ports = app.sequence_runtime.node_dispatcher._owner_ports
    nodes = []
    for node in protocol.nodes:
        kind, port = node.node_type, ports.get(node.node_type)
        active = True
        if isinstance(port, MobileSequenceActivationPort):
            with port.store.lock:
                active = any(item == protocol for item in port.store.protocols.values())
                port = port.delegate
        if kind in {ProtocolNodeType.CONDITION, ProtocolNodeType.OUTPUT}:
            state = "runtime_internal"
        elif port is None:
            state = "owner_unavailable"
        elif not active:
            state = "activation_version_not_owned"
        elif kind == ProtocolNodeType.TOOL:
            state = ("requires_runtime_authorization" if node.interface_ref is not None
                     and catalog.contains(node.interface_ref) else "interface_unavailable")
        elif kind == ProtocolNodeType.POLICY:
            state = ("frozen_no_authority_marker" if (protocol.protocol_id, protocol.version, node.node_id)
                     in port._allowed_nodes else "not_frozen")
        elif hasattr(port, "bindings"):
            request = ProtocolNodeDispatchRequest(protocol=protocol, node=node, context={},
                protocol_invocation_id="management_read_only", owner_context=None)
            binding = next((item for item in port.bindings if
                (item.spec.pin if hasattr(item, "spec") else item.pin).matches(request)), None)
            state = "trusted_binding" if binding is not None else "binding_unavailable"
        else:
            state = "requires_runtime_authorization"
        nodes.append({"node_id": node.node_id, "node_type": kind.value, "state": state})
    return {"definition": protocol.model_dump(mode="json"),
        "reference_check": NodeReferenceChecker().check_protocol(protocol, catalog).model_dump(mode="json"),
        "node_owners": nodes, "protocol_generation": app.sequence_protocols.generation}


def _journal(app):
    journal = app.sequence_runtime.invocation_journal
    from mobile_sequence_activation import _ActivationInvocationJournal
    if type(journal) is _ActivationInvocationJournal:
        journal = journal.delegate
    expected = app.project_root / "runtime_state" / "beichen_hub" / "sequence_protocol_invocations.sqlite3"
    if not isinstance(journal, SQLiteProtocolInvocationJournal) or journal.path.resolve() != expected.resolve():
        _reject("management_journal_unavailable")
    return journal


def _journal_page(app, payload):
    _keys(payload, optional=("limit", "offset", "anchor", "protocol_id"))
    limit, offset = _page(payload)
    anchor = payload.get("anchor")
    if anchor is not None and (type(anchor) is not int or anchor < 0):
        _reject()
    protocol_id = _identifier(payload["protocol_id"]) if "protocol_id" in payload else None
    journal = _journal(app)
    if not journal.path.is_file():
        return {"items": [], "total": 0, "offset": offset, "next_offset": None, "anchor": anchor or 0}
    with journal._lock, sqlite3.connect(journal.path.resolve().as_uri() + "?mode=ro", uri=True) as connection:
        connection.row_factory = sqlite3.Row
        if anchor is None:
            anchor = int(connection.execute("SELECT COALESCE(MAX(rowid), 0) FROM protocol_invocations").fetchone()[0])
        where = "rowid <= ?" + (" AND protocol_id = ?" if protocol_id is not None else "")
        parameters = (anchor,) if protocol_id is None else (anchor, protocol_id)
        total = int(connection.execute("SELECT COUNT(*) FROM protocol_invocations WHERE " + where, parameters).fetchone()[0])
        rows = connection.execute("SELECT invocation_id, protocol_id, protocol_version, registry_generation, "
            "status, current_node_id, started_at, finished_at, parent_operation_id "
            "FROM protocol_invocations WHERE " + where + " ORDER BY rowid DESC LIMIT ? OFFSET ?",
            (*parameters, limit, offset)).fetchall()
    items = [dict(row) for row in rows]
    return {"items": items, "total": total, "offset": offset, "anchor": anchor,
        "next_offset": offset + len(items) if offset + len(items) < total else None}


def _invocation(app, payload):
    _keys(payload, ("invocation_id",), ("limit", "offset"))
    invocation_id = _identifier(payload["invocation_id"])
    limit, offset = _page(payload, default=16)
    journal = _journal(app)
    if not journal.path.is_file():
        _reject("management_invocation_unavailable")
    # Never call journal.start(): opening the UI must not settle a running invocation.
    with journal._lock, sqlite3.connect(journal.path.resolve().as_uri() + "?mode=ro", uri=True) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute("SELECT * FROM protocol_invocations WHERE invocation_id = ?", (invocation_id,)).fetchone()
    if row is None:
        _reject("management_invocation_unavailable")
    record = dict(row)
    raw_nodes, raw_caller = record.pop("node_receipts_json"), record.pop("caller_binding_json")
    if len(str(raw_nodes).encode("utf-8")) > _MAX_MATERIAL_BYTES or len(str(raw_caller).encode("utf-8")) > _MAX_OUTPUT_BYTES:
        _reject("management_projection_too_large")
    nodes, caller = json.loads(raw_nodes), json.loads(raw_caller)
    if not isinstance(nodes, list) or not isinstance(caller, dict):
        _reject("management_journal_invalid")
    record.pop("protocol_hash", None)
    record.update(caller_binding=caller, nodes=nodes[offset:offset + limit], total_nodes=len(nodes),
        offset=offset, next_offset=offset + limit if offset + limit < len(nodes) else None)
    return record


def _package_root(app):
    expected = app.project_root / "runtime_state" / "beichen_hub" / "sequence_protocol_packages"
    root = Path(app.sequence_package_store.root)
    if root.resolve() != expected.resolve():
        _reject("management_package_owner_unavailable")
    return root


def _candidate_directory(app, candidate_id):
    if not isinstance(candidate_id, str) or candidate_id in {".", ".."} or not _PACKAGE_ID.fullmatch(candidate_id):
        _reject()
    root = _package_root(app)
    directory = root / candidate_id
    if (directory.is_symlink() or not directory.is_dir()
            or directory.resolve().parent != root.resolve()):
        _reject("management_candidate_unavailable")
    return directory


def _candidate_page(app, payload):
    _keys(payload, optional=("limit", "offset"))
    limit, offset = _page(payload, default=16)
    root, names, bounded = _package_root(app), [], False
    if root.is_dir():
        with os.scandir(root) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False) and _PACKAGE_ID.fullmatch(entry.name):
                    if len(names) == 256:
                        bounded = True
                        break
                    names.append(entry.name)
    names.sort()
    items = []
    for name in names[offset:offset + limit]:
        directory = _candidate_directory(app, name)
        candidate = directory / "candidate_manifest.json"
        if not candidate.is_file():
            items.append({"candidate_id": name, "state": "material_unavailable"})
            continue
        if candidate.is_symlink() or candidate.stat().st_size > 16384:
            items.append({"candidate_id": name, "state": "material_invalid"})
            continue
        try:
            value = json.loads(candidate.read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                raise ValueError("manifest is not an object")
            items.append({"candidate_id": name, "protocol_id": value.get("protocol_id"),
                "package_id": value.get("package_id"), "state": "published_unverified"
                    if (directory / "published_manifest.json").is_file() else "candidate_unverified"})
        except (ValueError, UnicodeError):
            items.append({"candidate_id": name, "state": "material_invalid"})
    return {"items": items, "offset": offset, "total": len(names), "bounded": bounded,
        "next_offset": offset + len(items) if offset + len(items) < len(names) else None}


def _candidate(app, payload):
    _keys(payload, ("candidate_id",))
    directory = _candidate_directory(app, payload["candidate_id"])
    required = ("protocol.json", "package.json", "candidate_manifest.json")
    total = 0

    def bounded_file(name):
        nonlocal total
        path = directory / name
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(directory.resolve()):
            _reject("management_candidate_invalid")
        total += path.stat().st_size
        if total > _MAX_MATERIAL_BYTES:
            _reject("management_projection_too_large")
        return path

    for name in required:
        bounded_file(name)
    from core.beichen_hub.contracts import ProtocolPackageDraft
    draft = ProtocolPackageDraft.model_validate_json((directory / "package.json").read_text(encoding="utf-8"))
    for item in draft.files:
        bounded_file(item.path)
    if (directory / "published_manifest.json").exists():
        bounded_file("published_manifest.json")
    # Integrity checks are on-demand package ownership checks, not per-poll hashes.
    protocol, package, candidate = _load_candidate(directory)
    publication = None
    if (directory / "published_manifest.json").is_file():
        _validate_published_package(directory, protocol)
        publication = json.loads((directory / "published_manifest.json").read_text(encoding="utf-8"))
    registered = any(item == protocol for item in app.sequence_protocols.list_protocols())
    return {"candidate_id": payload["candidate_id"], "definition": protocol.model_dump(mode="json"),
        "package": {"package_id": package.package_id, "protocol_id": package.protocol_id,
                    "version": protocol.version, "material_paths": [item.path for item in package.files]},
        "publication_state": "published_manifest_verified" if publication is not None else "candidate",
        "registered": registered, "publication_authority_verified": False,
        "reference_check": NodeReferenceChecker().check_protocol(protocol, _interface_catalog(app)).model_dump(mode="json"),
        "publication": publication, "candidate": candidate}


def _invoke(app, operation, payload):
    if operation == "management.lifecycle":
        _keys(payload, optional=("protocol_id", "limit", "offset"))
        if "protocol_id" in payload:
            _identifier(payload["protocol_id"])
        return app.sequence_activation_owner.lifecycle(**payload)
    if operation == "management.snapshot":
        _keys(payload)
        catalog = _interface_catalog(app)
        state = sequence_snapshot(app)
        state["management"] = {"protocol_generation": app.sequence_protocols.generation,
            "interface_generation": catalog.generation, "interface_count": len(catalog.interfaces),
            "interface_kinds": [kind.value for kind in ProtocolInterfaceKind], "node_owners": _node_owners(app),
            "journal": dict(app.sequence_runtime.invocation_journal.health()),
            "registry_owners": ["beichen.tools", "beichen.ability_protocols", "yichen.framework"],
            "search_paths": {"owner": "application_private", "external_paths": [], "external_path_owner_available": False},
            "human_upload_entry": False, "definition_maintenance": "governed_model_owner",
            "lifecycle": app.sequence_activation_owner.lifecycle(),
            "lifecycle_write_authority": "authenticated_human_core_password"}
        return state
    if operation in {"management.interfaces", "management.interface"}:
        catalog = _interface_catalog(app)
        if operation == "management.interface":
            _keys(payload, ("kind", "ref_id", "expected_generation"), ("expected_tool_generation",))
            _generation(payload, catalog.generation)
            kind, ref_id = ProtocolInterfaceKind(payload["kind"]), _interface_ref(payload["ref_id"])
            if kind == ProtocolInterfaceKind.TOOL:
                _generation({"expected_generation": payload.get("expected_tool_generation")}, app.capability_registry.generation)
            elif "expected_tool_generation" in payload:
                _reject()
            card = next((item for item in catalog.interfaces if item.kind == kind and item.ref_id == ref_id), None)
            if card is None:
                _reject("management_interface_unavailable")
            return {"interface_generation": catalog.generation, "definition": card.model_dump(mode="json"),
                "projection_only": kind == ProtocolInterfaceKind.TOOL}
        _keys(payload, optional=("kind", "limit", "offset"))
        limit, offset = _page(payload)
        kind = ProtocolInterfaceKind(payload["kind"]) if "kind" in payload else None
        cards = [card for card in catalog.interfaces if kind is None or card.kind == kind]
        cards.sort(key=lambda card: (card.kind.value, card.ref_id))
        items = [{key: card.model_dump(mode="json")[key] for key in
            ("kind", "ref_id", "display_name", "version", "source", "description", "permission_scope")}
                 for card in cards[offset:offset + limit]]
        return {"items": items, "interface_generation": catalog.generation,
            "tool_generation": app.capability_registry.generation, "total": len(cards), "offset": offset,
            "next_offset": offset + len(items) if offset + len(items) < len(cards) else None}
    if operation == "management.protocol":
        _keys(payload, ("protocol_id", "expected_generation"))
        _generation(payload, app.sequence_protocols.generation)
        protocol_id = _identifier(payload["protocol_id"])
        activation = app.sequence_activation_owner
        with activation.store.lock:
            head = activation.store.heads.get(protocol_id)
            protocol = activation.store.protocols.get(activation._head_key(head)) if head is not None else app.sequence_protocols.get(protocol_id)
            if protocol is None:
                _reject("management_protocol_unavailable")
            result = _protocol_projection(app, protocol, _interface_catalog(app))
            result["lifecycle"] = dict(head) if head is not None else None
            return result
    if operation == "management.journal":
        return _journal_page(app, payload)
    if operation == "management.invocation":
        return _invocation(app, payload)
    if operation == "management.candidates":
        return _candidate_page(app, payload)
    if operation == "management.candidate":
        return _candidate(app, payload)
    _keys(payload, optional=("source", "work_mode_id"))
    source, mode = payload.get("source", "configuration"), payload.get("work_mode_id", 1)
    if source not in {"configuration", "latest"} or type(mode) is not int or mode < 1:
        _reject()
    from core.beichen_hub.settings_projection import read_prompt_projection
    return read_prompt_projection(app, section="tool_navigation", source=source, work_mode_id=mode)


def _native_lifecycle(host, app, operation, payload):
    required = ("protocol_id", "expected_revision", "password") + (("enabled",) if operation == "management.set_enabled" else ())
    _keys(payload, required)
    _identifier(payload["protocol_id"])
    password = _password(payload["password"])
    arguments = {key: value for key, value in payload.items() if key != "password"}
    name, activation = operation.removeprefix("management."), app.sequence_activation_owner
    activation.check_lifecycle_change(name, **arguments)
    initial = host.governance.status()
    scope, identity = host.scope, host.identity.status()

    def assert_authority():
        host.governance.authorize(scope, action="mobile.sequence.lifecycle.write")
        state = host.governance.status()
        grant = host.governance.authorize_current(state["person_id"], HardPermission.SYSTEM_SETTINGS)
        projection = host.governance.project(CORE_ADMIN_GROUP_ID, state["person_id"])
        current = host.identity.status()
        if (host.scope != scope or state != initial or grant.get("allowed") is not True
                or grant.get("permission_group_id") != CORE_ADMIN_GROUP_ID
                or projection.get("status") != "resolved" or projection.get("administrative_identity") is not True
                or projection.get("governance_revision") != state["governance_revision"]
                or current.get("native_principal_id") != identity.get("native_principal_id")
                or current.get("auth_session_id") != identity.get("auth_session_id")
                or current.get("generation") != identity.get("generation")):
            _reject("management_core_administrator_required")

    assert_authority()
    digest = canonical_json_hash({"operation": operation, "arguments": arguments,
        "workspace_id": scope.workspace_id, "person_id": scope.person_id,
        "auth_session_id": scope.auth_session_id, "auth_generation": scope.auth_generation})
    receipt_args = {"voter_person_id": initial["person_id"], "proposal_id": "sequence-lifecycle-" + uuid4().hex,
        "proposal_hash": digest, "purpose": "override_content_adopt", "decision": "yes"}
    receipt = host.identity.issue_receipt(password, **receipt_args)
    host.identity.verify_receipt(receipt, **receipt_args)
    assert_authority()
    return activation.change_lifecycle(name, **arguments, assert_authority=assert_authority,
        authority={"authority": "authenticated_native_core_management", "governance_revision": initial["governance_revision"],
            "native_principal_id": identity["native_principal_id"], "arguments_hash": digest,
            "credential_receipt": receipt})


def invoke_sequence_management(owner, operation, payload):
    """Reads are inert; native writes require genuine current core credentials."""
    if operation not in _OPERATIONS:
        _reject("management_operation_unsupported")
    if not isinstance(payload, dict):
        _reject()
    committed = False
    try:
        payload = _json(payload, limit=16384)
        host, repository, content = _binding(owner)
        with host.identity.authenticated_operation(repository._scope):
            content._mobile_barrier._validate()
            host.governance.authorize(host.scope, action="system.settings")
            state = host.governance.status()
            if host.governance.authorize_current(state["person_id"], HardPermission.SYSTEM_SETTINGS).get("allowed") is not True:
                _reject("management_permission_denied")
            owners = (owner.app.capability_registry.generation, owner.app.sequence_protocols.generation,
                      owner.app.sequence_interfaces.generation)
            result = (_native_lifecycle(host, owner.app, operation, payload) if operation in _WRITE_OPERATIONS
                else _invoke(owner.app, operation, payload))
            committed = operation in _WRITE_OPERATIONS
            result = _json(result)
            if operation not in _WRITE_OPERATIONS and owners != (owner.app.capability_registry.generation, owner.app.sequence_protocols.generation,
                          owner.app.sequence_interfaces.generation):
                _reject("management_generation_changed")
            content._mobile_barrier._validate()
            host.governance.authorize(host.scope, action="system.settings")
            if host.governance.authorize_current(state["person_id"], HardPermission.SYSTEM_SETTINGS).get("allowed") is not True:
                _reject("management_permission_denied")
            host.identity.authorize(host.scope, action="mobile.sequence.management.write" if operation in _WRITE_OPERATIONS else "mobile.sequence.management.read")
            return result
    except MobileSequenceManagementError:
        if committed:
            raise MobileSequenceManagementError("management_commit_uncertain", outcome_unknown=True) from None
        raise
    except HubRuntimeError as error:
        if committed or error.code == HUB_CAPABILITY_EXECUTION_UNCERTAIN:
            raise MobileSequenceManagementError("management_commit_uncertain", outcome_unknown=True) from error
        raise MobileSequenceManagementError(error.code.removeprefix("mobile.sequence.")) from error
    except (MobileIdentityError, XingshiAccessDenied, MobilePersonaCommandError) as error:
        if committed:
            raise MobileSequenceManagementError("management_commit_uncertain", outcome_unknown=True) from error
        raise MobileSequenceManagementError("management_authorization_failed") from error
    except (TypeError, ValueError, KeyError, UnicodeError) as error:
        if committed:
            raise MobileSequenceManagementError("management_commit_uncertain", outcome_unknown=True) from error
        raise MobileSequenceManagementError("management_request_invalid") from error
    except Exception as error:
        if committed:
            raise MobileSequenceManagementError("management_commit_uncertain", outcome_unknown=True) from error
        raise MobileSequenceManagementError("management_read_failed") from error
    finally:
        if isinstance(payload, dict):
            payload.pop("password", None)
