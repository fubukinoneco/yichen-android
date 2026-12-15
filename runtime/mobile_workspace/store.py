"""Correlate native-authorized PDI inputs with the original durable run/outbox."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import json
from pathlib import Path
import sqlite3
import time

from core.beichen_hub.contracts import InboundEvent
from core.beichen_hub.errors import HubRuntimeError, HUB_RUN_NOT_FOUND
from mobile_identity import MobileIdentityError

from .contracts import canonical, digest, fail
from .origin_contracts import (
    FrameworkPdiFrozenRouteV2, FrameworkPdiMessageV2, HostSourceRefV1,
    PDI_CLIENT_VERSION_V3, PdiIssuedEventSourceV3, PersonalOriginV1,
    NativePrincipalBindingV1, PdiAckRequestV3, ServerOriginV1, SoftwareSourceRefV1,
    canonical_framework_message_json, canonical_framework_route_json,
    framework_message_from_issued, freeze_framework_route, validate_framework_message,
    validate_framework_route,
)


_SEAL = object()
MAX_PENDING_ADMISSIONS = 128
MAX_ASSOCIATIONS = 4096
MAX_RESPONSE_CLAIMS = 128


class _AcceptedRunReadPort:
    """Read-only SQL port for the original Core repository/codec, without start."""

    def __init__(self, connection):
        self.connection = connection

    def read_one(self, sql, parameters=()):
        return self.connection.execute(sql, parameters).fetchone()


@dataclass(frozen=True)
class AcceptedWorkspaceSource:
    authority: dict
    incoming: dict
    binding: dict
    run_id: str | None
    public_output_version: int = 1
    origin_route_version: str | None = None
    issued: PdiIssuedEventSourceV3 | None = None
    framework_message: FrameworkPdiMessageV2 | None = None
    framework_route: FrameworkPdiFrozenRouteV2 | None = None
    _native_person_basis_json: str | None = field(default=None, repr=False, compare=False)
    _execution_basis_json: str | None = field(default=None, repr=False, compare=False)
    _selector_source_json: str | None = field(default=None, repr=False, compare=False)
    _store: object = field(default=None, repr=False, compare=False)
    _seal: object = field(default=None, repr=False, compare=False)

    @property
    def has_native_person_basis(self):
        return self._native_person_basis_json is not None

    @property
    def has_reproved_execution_basis(self):
        return self._execution_basis_json is not None

    def require_native_person(self, identity):
        if self._seal is not _SEAL or self._store is None:
            fail("native_person_basis_required")
        return self._store.native_person_for_source(self, identity)

    @property
    def workspace_id(self):
        return self.issued.event.origin.workspace_id if self.issued is not None else self.authority["source_workspace_id"]

    @property
    def transport(self):
        return self.issued.event.origin.kind if self.issued is not None else self.authority["transport"]

    @property
    def input_device_id(self):
        if self.issued is None:
            return self.authority["source_device_id"]
        origin = self.issued.event.origin
        native = origin.native_author if isinstance(origin, PersonalOriginV1) else origin.verified_native_owner
        return native.device_id if native is not None else origin.source_ref.device_id if origin.source_ref is not None else None

    def require_local_owner(self, snapshot):
        if (self._seal is not _SEAL
                or snapshot.get("authenticated") is not True
                or snapshot.get("formal_person_id") != self.authority["local_person_id"]
                or snapshot.get("native_principal_id") != self.authority["local_account_id"]
                or snapshot.get("workspace_database_key") != self.authority["local_workspace_key"]):
            fail("admission_scope_changed")

    def require_current(self, snapshot):
        self.require_local_owner(snapshot)
        if (snapshot.get("generation") != self.authority["auth_generation"]
                or snapshot.get("auth_session_id") != self.authority["auth_session_id"]):
            fail("admission_scope_changed")

    def require_recipient(self, snapshot, authority):
        if (self._seal is not _SEAL or snapshot.get("authenticated") is not True
                or snapshot.get("formal_person_id") != self.authority["local_person_id"]
                or snapshot.get("native_principal_id") != self.authority["local_account_id"]
                or snapshot.get("workspace_database_key") != self.authority["local_workspace_key"]
                or WorkspaceStore.recipient_key(authority) != WorkspaceStore.recipient_key(self.authority)):
            fail("delivery_source_changed")


class WorkspaceStore:
    def __init__(self, host):
        self.host, self.database = host, host.database
        self.database.initialize_schema("android_workspace_standard_ingress", 1, (
            """CREATE TABLE mobile_workspace_admissions (
                source_key TEXT NOT NULL, event_id TEXT NOT NULL, input_sha256 TEXT NOT NULL,
                incoming_json TEXT NOT NULL, authority_json TEXT NOT NULL, binding_json TEXT NOT NULL,
                event_json TEXT, event_sha256 TEXT,
                run_id TEXT UNIQUE, outbox_complete INTEGER NOT NULL DEFAULT 0 CHECK(outbox_complete IN (0,1)),
                PRIMARY KEY(source_key,event_id))""",
            """CREATE TABLE mobile_workspace_response_claims (
                response_id TEXT PRIMARY KEY, source_key TEXT NOT NULL, event_id TEXT NOT NULL,
                authority_json TEXT NOT NULL, delivery_json TEXT NOT NULL,
                publication_id TEXT NOT NULL UNIQUE, output_sha256 TEXT NOT NULL)""",
        ))
        self.database.initialize_schema("android_workspace_public_output", 1, (
            "ALTER TABLE mobile_workspace_admissions ADD COLUMN public_output_version INTEGER NOT NULL DEFAULT 1 CHECK(public_output_version IN (1,2))",
        ))
        # Public-output normalization remains 1/2. The independent origin route
        # gets additive storage, so old CHECK constraints and bytes are untouched.
        self.database.initialize_schema("android_workspace_server_origin", 1, (
            "ALTER TABLE mobile_workspace_admissions ADD COLUMN origin_route_version TEXT CHECK(origin_route_version IS NULL OR origin_route_version='pdi.desktop.v2')",
            "ALTER TABLE mobile_workspace_admissions ADD COLUMN issued_source_json TEXT",
            "ALTER TABLE mobile_workspace_admissions ADD COLUMN framework_message_json TEXT",
            "ALTER TABLE mobile_workspace_admissions ADD COLUMN framework_route_json TEXT",
        ))
        self.database.initialize_schema("android_workspace_delivery_ack", 1, (
            "ALTER TABLE mobile_workspace_admissions ADD COLUMN delivery_acknowledged INTEGER NOT NULL DEFAULT 0 CHECK(delivery_acknowledged IN (0,1))",
        ))
        self.database.initialize_schema("android_workspace_native_person_basis", 1, (
            "ALTER TABLE mobile_workspace_admissions ADD COLUMN native_person_basis_json TEXT",
        ))
        self.database.initialize_schema("android_workspace_accepted_reproof", 1, (
            "ALTER TABLE mobile_workspace_admissions ADD COLUMN execution_basis_json TEXT",
        ))
        self.database.initialize_schema("android_workspace_source_pause", 1, (
            "CREATE TABLE mobile_workspace_source_pauses (source_key TEXT PRIMARY KEY,source_json TEXT NOT NULL)",
        ))
        self.database.initialize_schema("android_workspace_selector_source", 1, (
            "ALTER TABLE mobile_workspace_admissions ADD COLUMN selector_source_json TEXT",
        ))

    @staticmethod
    def admission_source(authority):
        return {name: authority[name] for name in (
            "local_workspace_key", "local_person_id", "local_device_id", "local_account_id",
            "source_workspace_id", "source_device_id", "source_person_id", "source_account_id",
            "peer_id", "transport", "same_owner")}

    def admission_paused(self, session):
        source = self.admission_source(self.authority(session))
        with self.database.transaction(write=False) as db:
            return self._admission_paused(db, source)

    @staticmethod
    def _admission_paused(db, source):
        row = db.execute("SELECT source_json FROM mobile_workspace_source_pauses WHERE source_key=?",
            (digest(source),)).fetchone()
        if row is not None and row["source_json"] != canonical(source):
            fail("activation_source_changed")
        return row is not None

    def pause_admission(self, session):
        from .origin_contracts import PDI_CLIENT_VERSION_V2
        if session.client_version != PDI_CLIENT_VERSION_V2:
            fail("incompatible")
        source = self.admission_source(self.authority(session))
        with self.database.transaction() as db:
            if not self._admission_paused(db, source):
                if db.execute("SELECT COUNT(*) FROM mobile_workspace_source_pauses").fetchone()[0] >= MAX_ASSOCIATIONS:
                    fail("activation_capacity_exhausted")
                db.execute("INSERT INTO mobile_workspace_source_pauses(source_key,source_json) VALUES (?,?)",
                    (digest(source), canonical(source)))
        return digest(source)

    def resume_admission(self, session):
        source = self.admission_source(self.authority(session))
        with self.database.transaction() as db:
            self._admission_paused(db, source)
            db.execute("DELETE FROM mobile_workspace_source_pauses WHERE source_key=?", (digest(source),))

    def require_admission(self, session):
        from .origin_contracts import PDI_CLIENT_VERSION_V2
        if session.client_version == PDI_CLIENT_VERSION_V2 and self.admission_paused(session):
            fail("source_admission_paused")

    @contextmanager
    def accepted_run_repository(self):
        if self.host.app is not None and self.host.app.runtime_state._database.started:
            yield self.host.app.runtime_state.run_repository
            return
        from core.beichen_hub.errors import HUB_STATE_DATABASE_FAILED
        from core.beichen_hub.state_store.config import RuntimeStateConfigStore
        from core.beichen_hub.state_store.run_repository import SQLiteRunRepository
        from core.beichen_hub.xingshi_graph.codec import PayloadCodec
        config = RuntimeStateConfigStore().load()
        if not Path(config.data_directory).is_absolute():
            config = config.model_copy(update={"data_directory": str(self.database.path.parent / config.data_directory)})
        path = RuntimeStateConfigStore.database_path(config)
        if not path.is_file():
            fail("reproof_unavailable")
        if str(path).startswith("\\\\?\\"):
            path = Path(str(path)[4:])
        connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True,
            timeout=config.busy_timeout_ms / 1000, isolation_level=None)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            codec = PayloadCodec(config.compression_threshold_bytes,
                corrupted_code=HUB_STATE_DATABASE_FAILED, corrupted_message="Stored Beichen runtime state is corrupted.")
            yield SQLiteRunRepository(_AcceptedRunReadPort(connection), codec)
        finally:
            connection.close()

    def authority(self, session, issued_authority=None):
        result = {"local_workspace_key": self.host.scope.workspace_id,
            **{name: getattr(session, name) for name in (
                "local_person_id", "local_device_id", "local_account_id", "auth_generation", "auth_session_id",
                "source_workspace_id", "source_device_id", "source_person_id", "source_account_id",
                "peer_id", "transport", "same_owner")}}
        if getattr(session, "client_version", None) == PDI_CLIENT_VERSION_V3:
            result.update(client_version=PDI_CLIENT_VERSION_V3,
                host_source_ref=HostSourceRefV1(person_id=session.source_person_id,
                    device_id=session.source_device_id, source_workspace_id=session.source_workspace_id).model_dump(mode="json"),
                local_source_ref=SoftwareSourceRefV1(person_id=session.local_person_id,
                    device_id=session.local_device_id, source_workspace_id=session.local_workspace_id,
                    software_id="beichen").model_dump(mode="json"))
            if issued_authority is not None:
                issued = issued_authority.issued
                result.update(business_scope=issued.delivery.scope.model_dump(mode="json"),
                    recipient_actor_ref=issued.delivery.recipient_actor_ref,
                    target_source_ref=issued.delivery.target_source_ref.model_dump(mode="json"),
                    native_creator=(issued.event.origin.verified_native_owner.model_dump(mode="json")
                        if issued_authority.verified_native_creator else None))
                result["session_source_key"] = self.recipient_key(result)
        return result

    @staticmethod
    def recipient_key(authority):
        if authority.get("client_version") != PDI_CLIENT_VERSION_V3:
            return WorkspaceStore.source_key(authority)
        return digest({key: value for key, value in authority.items() if key not in {
            "auth_generation", "auth_session_id", "business_scope", "recipient_actor_ref",
            "target_source_ref", "native_creator", "session_source_key", "native_person_basis_sha256",
            "selector_source_sha256"}})

    @staticmethod
    def source_key(authority):
        if authority.get("client_version") == PDI_CLIENT_VERSION_V3:
            return digest({"route_version": "pdi.desktop.v2", "host_key": WorkspaceStore.recipient_key(authority),
                **{key: authority.get(key) for key in ("business_scope", "recipient_actor_ref", "target_source_ref")}})
        return digest({key: value for key, value in authority.items()
            if key not in {"auth_generation", "auth_session_id"}})

    def prepare(self, session, incoming, *, issued_authority=None):
        message = route = issued = native_basis = selector = None
        self.require_admission(session)
        if getattr(session, "client_version", None) == PDI_CLIENT_VERSION_V3:
            from .identity_port import require_issued_source, selector_source
            require_issued_source(self.host.identity, session, issued_authority)
            issued = issued_authority.issued
            if incoming != issued.event:
                fail("source_binding_invalid")
            message = framework_message_from_issued(issued, host_source_ref=issued_authority.host_source_ref)
            route = freeze_framework_route(message)
            selector = selector_source(self.host.identity, session.peer_handle, store=self)
            if issued_authority.verified_same_person:
                from .identity_port import require_same_person_issued_source
                require_same_person_issued_source(self.host.identity, session, issued_authority)
                native_basis = {"schema": "android.workspace.native_person_basis.v1",
                    "kind": "server_native_creator" if isinstance(issued.event.origin, ServerOriginV1) else "personal_host_issued_author",
                    "session_handle": session.session_handle, "peer_handle": session.peer_handle,
                    "credential_binding": session.credential_binding,
                    "native_person": issued_authority.verified_native_person.model_dump(mode="json"),
                    "issued_sha256": digest(issued.model_dump(mode="json")),
                    "framework_sha256": route.event_sha256,
                    "origin_sha256": issued.delivery.origin_sha256}
        elif issued_authority is not None:
            fail("source_binding_invalid")
        authority = self.authority(session, issued_authority)
        if native_basis is not None:
            authority["native_person_basis_sha256"] = digest(native_basis)
        if selector is not None:
            authority["selector_source_sha256"] = digest(selector)
        payload = incoming.model_dump(mode="json")
        source_key, input_hash = self.source_key(authority), digest(issued.model_dump(mode="json") if issued is not None else payload)
        binding = {"source_key": source_key, "event_id": incoming.event_id,
            "input_sha256": input_hash, "authority_sha256": digest(authority)}
        with self.database.transaction(write=False) as db:
            row = db.execute("SELECT * FROM mobile_workspace_admissions WHERE source_key=? AND event_id=?",
                (source_key, incoming.event_id)).fetchone()
            count = db.execute("SELECT COUNT(*) FROM mobile_workspace_admissions").fetchone()[0]
        if row is not None:
            if row["input_sha256"] != input_hash:
                fail("event_conflict")
            if row["run_id"] is not None:
                return json.loads(row["binding_json"])
            # Read the original owner outside the formal-store transaction.
            # This recovers only an already committed run, never schedules it.
            key = digest([source_key, incoming.event_id])
            record = self.host.app.runtime_state.run_repository.find_by_deduplication_key("yichen.framework.main:" + key)
            if record is not None:
                if row["event_sha256"] != digest(record.root_event.model_dump(mode="json")):
                    fail("admission_conflict")
                if issued_authority is not None and issued_authority.verified_native_creator:
                    # An interrupted/failed creator acceptance hook is not
                    # durable acceptance, even when Core retains its run row.
                    fail("admission_not_accepted")
                original_binding = json.loads(row["binding_json"])
                self.accepted(original_binding, str(record.state.run_id))
                return original_binding
        elif count >= MAX_ASSOCIATIONS:
            self.prune_deleted_runs()
        with self.database.transaction() as db:
            if issued is None and self._admission_paused(db, self.admission_source(authority)):
                fail("source_admission_paused")
            row = db.execute("SELECT * FROM mobile_workspace_admissions WHERE source_key=? AND event_id=?",
                (source_key, incoming.event_id)).fetchone()
            if row is not None:
                if row["input_sha256"] != input_hash:
                    fail("event_conflict")
                if row["authority_json"] != canonical(authority):
                    if row["run_id"] is not None:
                        fail("admission_conflict")
                    db.execute("UPDATE mobile_workspace_admissions SET authority_json=?,binding_json=?,native_person_basis_json=?,selector_source_json=?,event_json=NULL,event_sha256=NULL WHERE source_key=? AND event_id=?",
                        (canonical(authority), canonical(binding), canonical(native_basis) if native_basis is not None else None,
                         canonical(selector) if selector is not None else None,
                         source_key, incoming.event_id))
            else:
                counts = db.execute("SELECT COUNT(*),COALESCE(SUM(run_id IS NULL),0) FROM mobile_workspace_admissions").fetchone()
                if counts[0] >= MAX_ASSOCIATIONS or counts[1] >= MAX_PENDING_ADMISSIONS:
                    fail("admission_capacity_exhausted")
                db.execute("INSERT INTO mobile_workspace_admissions(source_key,event_id,input_sha256,incoming_json,authority_json,binding_json,public_output_version,origin_route_version,issued_source_json,framework_message_json,framework_route_json,native_person_basis_json,selector_source_json) VALUES (?,?,?,?,?,?,2,?,?,?,?,?,?)",
                    (source_key, incoming.event_id, input_hash, canonical(payload), canonical(authority), canonical(binding),
                     "pdi.desktop.v2" if issued is not None else None,
                     canonical(issued.model_dump(mode="json")) if issued is not None else None,
                     canonical_framework_message_json(message) if message is not None else None,
                     canonical_framework_route_json(route) if route is not None else None,
                     canonical(native_basis) if native_basis is not None else None,
                     canonical(selector) if selector is not None else None))
        return binding

    def bind_event(self, binding, event):
        with self.database.transaction() as db:
            row = db.execute("SELECT event_json,binding_json FROM mobile_workspace_admissions WHERE source_key=? AND event_id=?",
                (binding["source_key"], binding["event_id"])).fetchone()
            if row is None or row["binding_json"] != canonical(binding):
                fail("admission_conflict")
            if row["event_json"] is not None:
                return InboundEvent.model_validate_json(row["event_json"])
            db.execute("UPDATE mobile_workspace_admissions SET event_json=?,event_sha256=? WHERE source_key=? AND event_id=?",
                (canonical(event.model_dump(mode="json")), digest(event.model_dump(mode="json")), binding["source_key"], binding["event_id"]))
        return event

    def existing(self, binding, session):
        with self.database.transaction(write=False) as db:
            row = db.execute("SELECT run_id FROM mobile_workspace_admissions WHERE source_key=? AND event_id=?",
                (binding["source_key"], binding["event_id"])).fetchone()
        if row is None or row["run_id"] is None:
            return None
        return self.source_for_run(row["run_id"], recipient=session)

    def accepted(self, binding, run_id):
        with self.database.transaction() as db:
            row = db.execute("SELECT * FROM mobile_workspace_admissions WHERE source_key=? AND event_id=?",
                (binding["source_key"], binding["event_id"])).fetchone()
            if row is None or row["binding_json"] != canonical(binding) or row["run_id"] not in (None, run_id):
                fail("admission_conflict")
            if row["origin_route_version"] is None and self._admission_paused(db, self.admission_source(json.loads(row["authority_json"]))):
                fail("source_admission_paused")
            incoming = json.loads(row["incoming_json"])
            metadata = incoming if row["origin_route_version"] is not None else {name: incoming[name] for name in ("event_id", "actor", "conversation")}
            db.execute("UPDATE mobile_workspace_admissions SET run_id=?,incoming_json=?,event_json=NULL WHERE source_key=? AND event_id=?",
                (run_id, canonical(metadata), binding["source_key"], binding["event_id"]))

    def source_for_event(self, event, *, recipient=None, inspect_only=False):
        marker = event.source.metadata.get("mobile_workspace")
        if marker is None:
            return None
        if not isinstance(marker, dict) or set(marker) != {"source_key", "event_id", "input_sha256", "authority_sha256"}:
            fail("source_binding_invalid")
        with self.database.transaction(write=False) as db:
            row = db.execute("SELECT * FROM mobile_workspace_admissions WHERE source_key=? AND event_id=?",
                (marker["source_key"], marker["event_id"])).fetchone()
        if (row is None or row["binding_json"] != canonical(marker)
                or row["event_sha256"] != digest(event.model_dump(mode="json"))):
            fail("source_binding_invalid")
        source = self._source(row, marker)
        if (digest(source.authority) != marker["authority_sha256"]
                or self.source_key(source.authority) != marker["source_key"]):
            fail("source_binding_invalid")
        if inspect_only:
            # UI ownership classification is not execution or delivery authority.
            # It must still recognize old-generation waiting/terminal records.
            source.require_local_owner(self.host.identity.status())
        elif recipient is None:
            if source.has_reproved_execution_basis:
                source.require_local_owner(self.host.identity.status())
            else:
                source.require_current(self.host.identity.status())
        else:
            source.require_recipient(self.host.identity.status(), self.authority(recipient))
        incoming, authority = source.incoming, source.authority
        standard = event.metadata.get("standard_information", {})
        key = digest([marker["source_key"], incoming["event_id"]])
        expected_scope = {"owner_id": authority["local_person_id"], "principal_id": authority["local_account_id"],
            "workspace_id": authority["local_workspace_key"], "desktop_session_id": event.session.session_id,
            "desktop_worker_generation": authority["auth_generation"]}
        if (event.source.adapter != "yichen_framework" or event.source.module_id != "yichen.framework.main"
                or event.source.instance_id != source.workspace_id
                or event.event_id != "evt_" + key[:32] or standard.get("information_id") != "sinfo_" + key
                or event.source.metadata.get("beichen_trusted_host_scope") != expected_scope
                or standard.get("actor", {}).get("kind") != incoming["actor"]["kind"]
                or standard.get("actor", {}).get("external_id") != incoming["actor"]["account_id"]
                or event.actor.external_id != incoming["actor"]["account_id"]
                or event.session.session_id != "framework:" + source.workspace_id + ":"
                    + incoming["conversation"]["kind"] + ":" + incoming["conversation"]["id"]
                or standard.get("target", {}).get("target_id") != incoming["conversation"]["id"]
                or standard.get("source", {}).get("device_id") != source.input_device_id
                or standard.get("source", {}).get("external_event_id") != key):
            fail("source_binding_invalid")
        if source.origin_route_version is not None:
            if (event.source.metadata.get("mobile_workspace_route") != source.framework_route.model_dump(mode="json")
                    or standard.get("source", {}).get("channel") != source.transport
                    or standard.get("target", {}).get("address", {}).get("workspace_id") != source.workspace_id
                    or standard.get("target", {}).get("address", {}).get("transport") != source.transport):
                fail("source_binding_invalid")
        if recipient is None and not inspect_only and source.has_reproved_execution_basis:
            self._native_person_session(source, self.host.identity.status())
        return source

    def _source(self, row, binding, *, run_id=None):
        source = AcceptedWorkspaceSource(json.loads(row["authority_json"]), json.loads(row["incoming_json"]),
            binding, row["run_id"] if run_id is None else run_id, public_output_version=row["public_output_version"],
            origin_route_version=row["origin_route_version"],
            issued=PdiIssuedEventSourceV3.model_validate_json(row["issued_source_json"]) if row["issued_source_json"] is not None else None,
            framework_message=FrameworkPdiMessageV2.model_validate_json(row["framework_message_json"]) if row["framework_message_json"] is not None else None,
            framework_route=FrameworkPdiFrozenRouteV2.model_validate_json(row["framework_route_json"]) if row["framework_route_json"] is not None else None,
            _native_person_basis_json=row["native_person_basis_json"],
            _execution_basis_json=row["execution_basis_json"], _selector_source_json=row["selector_source_json"], _store=self,
            _seal=_SEAL)
        if (digest(source.authority) != binding["authority_sha256"]
                or self.source_key(source.authority) != binding["source_key"]):
            fail("source_binding_invalid")
        if source.origin_route_version is not None:
            if (source.origin_route_version != "pdi.desktop.v2" or source.issued is None
                    or source.framework_message is None or source.framework_route is None):
                fail("source_binding_invalid")
            if (digest(source.issued.model_dump(mode="json")) != binding["input_sha256"]
                    or source.incoming != source.issued.event.model_dump(mode="json")
                    or source.authority.get("client_version") != PDI_CLIENT_VERSION_V3):
                fail("source_binding_invalid")
            validate_framework_message(source.framework_message, issued=source.issued,
                expected_host_source_ref=HostSourceRefV1.model_validate(source.authority["host_source_ref"]),
                expected_scope=source.issued.delivery.scope,
                expected_recipient_actor_ref=source.authority["recipient_actor_ref"],
                expected_target_source_ref=source.issued.delivery.target_source_ref,
                expected_directory_revision=source.issued.directory_revision)
            if (source.issued.delivery.scope.model_dump(mode="json") != source.authority["business_scope"]
                    or source.issued.delivery.target_source_ref.model_dump(mode="json") != source.authority["target_source_ref"]
                    or source.authority["target_source_ref"] != source.authority["local_source_ref"]):
                fail("source_binding_invalid")
            validate_framework_route(source.framework_route, message=source.framework_message)
            if source._selector_source_json is not None:
                selector = json.loads(source._selector_source_json)
                names = {"schema", "host_source_ref", "host_device_public_key", "host_tls_certificate_sha256",
                    "target_source_ref", "local_workspace_key", "local_account_id", "local_root_person_id"}
                if (type(selector) is not dict or set(selector) != names
                        or selector["schema"] != "android.workspace.selector_source.v1"
                        or selector["host_source_ref"] != source.authority["host_source_ref"]
                        or selector["target_source_ref"] != source.authority["local_source_ref"]
                        or selector["local_workspace_key"] != source.authority["local_workspace_key"]
                        or selector["local_account_id"] != source.authority["local_account_id"]
                        or type(selector["local_root_person_id"]) is not str or not selector["local_root_person_id"]
                        or any(type(selector[name]) is not str or len(selector[name]) != 64
                            or any(char not in "0123456789abcdef" for char in selector[name])
                            for name in ("host_device_public_key", "host_tls_certificate_sha256"))
                        or digest(selector) != source.authority.get("selector_source_sha256")):
                    fail("selector_source_invalid")
            elif source.authority.get("selector_source_sha256") is not None:
                fail("selector_source_invalid")
            if source.has_native_person_basis:
                basis = json.loads(source._native_person_basis_json)
                expected = {"schema", "kind", "session_handle", "peer_handle", "credential_binding", "native_person",
                    "issued_sha256", "framework_sha256", "origin_sha256"}
                native = source.issued.event.origin.native_author if isinstance(source.issued.event.origin, PersonalOriginV1) else source.issued.event.origin.verified_native_owner
                if (type(basis) is not dict or set(basis) != expected or basis["schema"] != "android.workspace.native_person_basis.v1"
                        or basis["kind"] != ("personal_host_issued_author" if source.transport == "personal" else "server_native_creator")
                        or native is None or basis["native_person"] != native.model_dump(mode="json")
                        or source.incoming["actor"]["kind"] != "user" or source.incoming["actor"]["account_id"] != native.person_id
                        or basis["issued_sha256"] != binding["input_sha256"]
                        or basis["framework_sha256"] != source.framework_route.event_sha256
                        or basis["origin_sha256"] != source.issued.delivery.origin_sha256
                        or digest(basis) != source.authority.get("native_person_basis_sha256")
                        or any(type(basis[name]) is not str or not basis[name] for name in (
                            "session_handle", "peer_handle", "credential_binding"))):
                    fail("native_person_basis_invalid")
            elif source.authority.get("native_person_basis_sha256") is not None:
                fail("native_person_basis_invalid")
        elif any(item is not None for item in (source.issued, source.framework_message, source.framework_route)):
            fail("source_binding_invalid")
        elif source.has_native_person_basis:
            fail("native_person_basis_invalid")
        if source.origin_route_version is None and source._selector_source_json is not None:
            fail("selector_source_invalid")
        if source.has_reproved_execution_basis:
            execution = json.loads(source._execution_basis_json)
            expected = {"schema", "run_id", "binding_sha256", "event_sha256", "session_handle", "peer_handle",
                "credential_binding", "auth_generation", "auth_session_id", "native_person", "issued_sha256",
                "framework_sha256", "origin_sha256"}
            if (not source.has_native_person_basis
                    or source.run_id is None or type(execution) is not dict or set(execution) != expected
                    or execution["schema"] != "android.workspace.accepted_reproof.v1"
                    or execution["run_id"] != source.run_id or execution["binding_sha256"] != digest(binding)
                    or execution["event_sha256"] != row["event_sha256"]
                    or execution["native_person"] != json.loads(source._native_person_basis_json)["native_person"]
                    or execution["issued_sha256"] != binding["input_sha256"]
                    or execution["framework_sha256"] != source.framework_route.event_sha256
                    or execution["origin_sha256"] != source.issued.delivery.origin_sha256
                    or type(execution["auth_generation"]) is not int or execution["auth_generation"] < 1
                    or any(type(execution[name]) is not str or not execution[name] for name in (
                        "session_handle", "peer_handle", "credential_binding", "auth_session_id"))):
                fail("reproof_mismatch")
        return source

    def accepted_selector_evidence(self, session):
        """Original v3 provenance permits reauthentication, never execution."""
        from .identity_port import selector_source
        binding = selector_source(self.host.identity, session.peer_handle, store=self)
        authority = self.authority(session)
        authority.update(client_version=PDI_CLIENT_VERSION_V3,
            host_source_ref=binding["host_source_ref"], local_source_ref=binding["target_source_ref"])
        with self.database.transaction(write=False) as db:
            rows = db.execute("SELECT * FROM mobile_workspace_admissions WHERE origin_route_version='pdi.desktop.v2' "
                "AND run_id IS NOT NULL AND json_extract(authority_json,'$.session_source_key')=? ORDER BY rowid LIMIT ?",
                (self.recipient_key(authority), MAX_ASSOCIATIONS + 1)).fetchall()
        if len(rows) > MAX_ASSOCIATIONS:
            fail("activation_inventory_unavailable")
        for row in rows:
            if row["selector_source_json"] is None:
                continue
            source = self._source(row, json.loads(row["binding_json"]))
            self.require_selector_evidence(source, binding)
            return source
        if rows:
            fail("activation_evidence_missing")
        return None

    def require_selector_evidence(self, source, binding):
        if (type(source) is not AcceptedWorkspaceSource or source._seal is not _SEAL or source.run_id is None
                or source.origin_route_version != "pdi.desktop.v2" or source._selector_source_json is None
                or source._store is None or source._store.host.identity is not self.host.identity
                or source._store.database.path.resolve() != self.database.path.resolve()):
            fail("activation_evidence_invalid")
        with self.host.identity.authenticated_operation() as snapshot, self.database.lock:
            source.require_local_owner(snapshot)
            if json.loads(source._selector_source_json) != binding:
                fail("activation_source_changed")
            with self.accepted_run_repository() as repository:
                record = repository.get(source.run_id)
            fresh = self.source_for_event(record.root_event, inspect_only=True)
            if (fresh is None or fresh.run_id != source.run_id or str(record.state.run_id) != source.run_id
                    or fresh.binding != source.binding or fresh.authority != source.authority
                    or fresh.incoming != source.incoming or fresh.issued != source.issued
                    or fresh.framework_message != source.framework_message or fresh.framework_route != source.framework_route
                    or fresh._native_person_basis_json != source._native_person_basis_json
                    or fresh._selector_source_json != source._selector_source_json):
                fail("activation_evidence_invalid")
            self.host.governance.status()
            if fresh.has_native_person_basis:
                proof = NativePrincipalBindingV1.model_validate(json.loads(fresh._native_person_basis_json)["native_person"])
                self.host.governance._workspace_native_person_root(fresh, proof, snapshot)

    def _native_person_session(self, source, snapshot):
        from .identity_port import authorize_session
        basis = json.loads(source._native_person_basis_json)
        proof = NativePrincipalBindingV1.model_validate(basis["native_person"])
        if source.has_reproved_execution_basis:
            source.require_local_owner(snapshot)
            current = json.loads(source._execution_basis_json)
        else:
            source.require_current(snapshot)
            current = {**basis, "auth_generation": source.authority["auth_generation"],
                "auth_session_id": source.authority["auth_session_id"]}
        session = authorize_session(self.host.identity, current["session_handle"])
        if (session.client_version != PDI_CLIENT_VERSION_V3 or session.peer_handle != current["peer_handle"]
                or session.credential_binding != current["credential_binding"]
                or session.auth_generation != current["auth_generation"]
                or session.auth_session_id != current["auth_session_id"]
                or session.auth_generation != snapshot["generation"] or session.auth_session_id != snapshot["auth_session_id"]
                or self.recipient_key(self.authority(session)) != self.recipient_key(source.authority)
                or session.same_owner is not True or session.source_person_id != session.local_person_id
                or proof.person_id != snapshot["formal_person_id"] or proof.person_id != session.local_person_id
                or source.incoming["actor"]["account_id"] != proof.person_id):
            fail("native_person_source_changed")
        if isinstance(source.issued.event.origin, ServerOriginV1):
            host = source.framework_message.host_source_ref
            if (proof.person_id != host.person_id or proof.device_id != host.device_id
                    or proof.source_workspace_id != host.source_workspace_id
                    or proof.native_principal_id != session.source_account_id
                    or proof.model_dump(mode="json") != source.authority.get("native_creator")):
                fail("native_person_source_changed")
        return proof

    def authorize_native_creator_admission(self, binding, session, captured, *, event=None, run_id=None):
        """Read-only preflight; a real accepted callback must repeat it with Core."""
        from .identity_port import require_same_person_issued_source
        captured = require_same_person_issued_source(self.host.identity, session, captured)
        if not captured.verified_native_creator:
            fail("creator_binding_mismatch")
        with self.database.transaction(write=False) as db:
            row = db.execute("SELECT * FROM mobile_workspace_admissions WHERE source_key=? AND event_id=?",
                (binding["source_key"], binding["event_id"])).fetchone()
        if row is None or row["binding_json"] != canonical(binding):
            fail("admission_conflict")
        source = self._source(row, binding)
        proof = captured.verified_native_person
        if (not source.has_native_person_basis or source.issued != captured.issued
                or source.framework_message != framework_message_from_issued(captured.issued, host_source_ref=captured.host_source_ref)
                or source.authority.get("native_creator") != proof.model_dump(mode="json")
                or json.loads(source._native_person_basis_json)["native_person"] != proof.model_dump(mode="json")):
            fail("creator_binding_mismatch")
        snapshot = self.host.identity.status()
        source.require_recipient(snapshot, self.authority(session))
        if source.run_id is None:
            source.require_current(snapshot)
        actual_run = run_id if run_id is not None else source.run_id
        if actual_run is not None:
            if source.run_id not in (None, actual_run):
                fail("run_binding_invalid")
            with self.accepted_run_repository() as repository:
                record = repository.get(actual_run)
            if str(record.state.run_id) != actual_run:
                fail("run_binding_invalid")
            if event is not None and record.root_event != event:
                fail("run_binding_invalid")
            event = record.root_event
        if event is not None:
            checked = self.source_for_event(event, recipient=session)
            if checked is None or checked.binding != source.binding or checked.issued != captured.issued:
                fail("source_binding_invalid")
        self.host.governance._workspace_native_person_root(source, proof, snapshot)

    def native_person_for_source(self, source, identity):
        """Revalidate an original accepted row/run, never manufacture authority from metadata."""
        if (type(source) is not AcceptedWorkspaceSource or source._seal is not _SEAL or source._store is not self
                or identity is not self.host.identity or source.run_id is None or not source.has_native_person_basis):
            fail("native_person_basis_required")
        with identity.authenticated_operation() as snapshot:
            source.require_local_owner(snapshot)
            with self.accepted_run_repository() as repository:
                record = repository.get(source.run_id)
            fresh = self.source_for_event(record.root_event, inspect_only=True)
            if (fresh is None or str(record.state.run_id) != source.run_id or fresh.run_id != source.run_id
                    or fresh.binding != source.binding or fresh.authority != source.authority or fresh.incoming != source.incoming
                    or fresh.issued != source.issued or fresh.framework_message != source.framework_message
                    or fresh.framework_route != source.framework_route or fresh.origin_route_version != source.origin_route_version
                    or fresh.public_output_version != source.public_output_version
                    or fresh._native_person_basis_json != source._native_person_basis_json
                    or fresh._execution_basis_json != source._execution_basis_json):
                fail("native_person_run_mismatch")
            return self._native_person_session(fresh, snapshot)

    def pending_source_reproofs(self, session, limit):
        authority = self.authority(session)
        if session.client_version != PDI_CLIENT_VERSION_V3:
            fail("incompatible")
        snapshot = self.host.identity.status()
        self.host.governance.status()
        with self.database.transaction(write=False) as db:
            rows = db.execute("SELECT * FROM mobile_workspace_admissions WHERE origin_route_version='pdi.desktop.v2' "
                "AND native_person_basis_json IS NOT NULL AND run_id IS NOT NULL "
                "AND json_extract(authority_json,'$.session_source_key')=? ORDER BY rowid",
                (self.recipient_key(authority),)).fetchall()
        pending = []
        if not rows:
            return pending
        with self.accepted_run_repository() as repository:
            for row in rows:
                source = self._source(row, json.loads(row["binding_json"]))
                record = repository.get(source.run_id)
                checked = self.source_for_event(record.root_event, recipient=session)
                if checked is None or checked.run_id != source.run_id or str(record.state.run_id) != source.run_id:
                    fail("reproof_mismatch")
                proof = NativePrincipalBindingV1.model_validate(json.loads(source._native_person_basis_json)["native_person"])
                self.host.governance._workspace_native_person_root(source, proof, snapshot)
                try:
                    self._native_person_session(source, snapshot)
                except MobileIdentityError:
                    pending.append({"run_id": source.run_id, "delivery": source.issued.delivery.model_dump(mode="json"),
                        "origin_route_version": source.origin_route_version})
                    if len(pending) == limit:
                        break
        return pending

    def execution_ready_cached(self, record):
        """Scheduler hint only; the claim guard repeats current authorization."""
        from . import identity_port
        with self.database.transaction(write=False) as db:
            row = db.execute("SELECT * FROM mobile_workspace_admissions WHERE run_id=?",
                (str(record.state.run_id),)).fetchone()
        if row is None or row["event_sha256"] != digest(record.root_event.model_dump(mode="json")):
            return False
        source = self._source(row, json.loads(row["binding_json"]))
        if not source.has_native_person_basis:
            return True
        basis = json.loads(source._execution_basis_json or source._native_person_basis_json)
        with identity_port._LOCK:
            session = identity_port._SESSIONS.get(self.host.identity, {}).get(basis["session_handle"])
            return bool(session is not None and not session._appearance_retiring
                and session.expires_at_unix_ms > time.time_ns() // 1_000_000
                and session.peer_handle == basis["peer_handle"]
                and session.credential_binding == basis["credential_binding"]
                and session.auth_generation == basis.get("auth_generation", source.authority["auth_generation"])
                and session.auth_session_id == basis.get("auth_session_id", source.authority["auth_session_id"]))

    def require_execution(self, run_id):
        """Current source/root authorization, not a cold-start exclusion."""
        record = self.host.trusted_run(str(run_id), read_only=True)
        source = self.source_for_event(record.root_event)
        if source is None or source.run_id != str(run_id):
            fail("run_binding_invalid")
        if source.has_native_person_basis:
            self.host.governance.workspace_native_person(source).require_internal()
        return record

    def reprove_accepted_source(self, session, captured, run_id):
        from .identity_port import require_same_person_issued_source, selector_source
        captured = require_same_person_issued_source(self.host.identity, session, captured)
        with self.database.transaction(write=False) as db:
            row = db.execute("SELECT * FROM mobile_workspace_admissions WHERE run_id=?", (run_id,)).fetchone()
        if row is None or row["native_person_basis_json"] is None:
            fail("reproof_unavailable")
        source = self._source(row, json.loads(row["binding_json"]))
        snapshot = self.host.identity.status()
        source.require_recipient(snapshot, self.authority(session))
        self.require_selector_evidence(source, selector_source(self.host.identity,
            session.peer_handle, store=self, current=snapshot))
        with self.accepted_run_repository() as repository:
            record = repository.get(run_id)
        checked = self.source_for_event(record.root_event, recipient=session)
        if checked is None or checked.run_id != run_id or str(record.state.run_id) != run_id:
            fail("reproof_mismatch")
        proof = captured.verified_native_person
        message = framework_message_from_issued(captured.issued, host_source_ref=captured.host_source_ref)
        route = freeze_framework_route(message)
        if (captured.issued != source.issued or message != source.framework_message or route != source.framework_route
                or proof.model_dump(mode="json") != json.loads(source._native_person_basis_json)["native_person"]
                or digest(record.root_event.model_dump(mode="json")) != row["event_sha256"]
                or checked.binding != source.binding or checked.authority != source.authority
                or checked._execution_basis_json != source._execution_basis_json):
            fail("reproof_mismatch")
        self.host.governance._workspace_native_person_root(source, proof, snapshot)
        execution = {"schema": "android.workspace.accepted_reproof.v1", "run_id": run_id,
            "binding_sha256": digest(source.binding), "event_sha256": row["event_sha256"],
            "session_handle": session.session_handle, "peer_handle": session.peer_handle,
            "credential_binding": session.credential_binding, "auth_generation": session.auth_generation,
            "auth_session_id": session.auth_session_id, "native_person": proof.model_dump(mode="json"),
            "issued_sha256": source.binding["input_sha256"], "framework_sha256": source.framework_route.event_sha256,
            "origin_sha256": source.issued.delivery.origin_sha256}
        encoded = canonical(execution)
        with self.database.transaction() as db:
            current = db.execute("SELECT * FROM mobile_workspace_admissions WHERE run_id=?", (run_id,)).fetchone()
            if current is None or any(current[name] != row[name] for name in row.keys()):
                fail("reproof_source_changed")
            if current["execution_basis_json"] != encoded:
                db.execute("UPDATE mobile_workspace_admissions SET execution_basis_json=? WHERE run_id=?", (encoded, run_id))
        self.host.governance._still_current(snapshot)

    def owns_record(self, record):
        source = self.source_for_event(record.root_event, inspect_only=True)
        if source is None:
            return False
        if source.run_id != str(record.state.run_id):
            fail("run_binding_invalid")
        return True

    def source_for_run(self, run_id, *, recipient=None):
        record = self.host.app.runtime_state.run_repository.get(run_id)
        if record.root_event.source.metadata.get("mobile_workspace") is None:
            return None
        if recipient is None:
            record = self.host.trusted_run(run_id)
        source = self.source_for_event(record.root_event, recipient=recipient)
        if source is not None and source.run_id != run_id:
            fail("run_binding_invalid")
        return source

    def pending_runs(self, session):
        authority = self.authority(session)
        with self.database.transaction(write=False) as db:
            if authority.get("client_version") == PDI_CLIENT_VERSION_V3:
                rows = db.execute("SELECT run_id FROM mobile_workspace_admissions WHERE json_extract(authority_json,'$.session_source_key')=? AND run_id IS NOT NULL AND outbox_complete=0 ORDER BY rowid LIMIT 128",
                    (self.recipient_key(authority),)).fetchall()
            else:
                rows = db.execute("SELECT run_id FROM mobile_workspace_admissions WHERE source_key=? AND run_id IS NOT NULL AND outbox_complete=0 ORDER BY rowid LIMIT 128",
                    (self.source_key(authority),)).fetchall()
        return tuple(row[0] for row in rows)

    def complete(self, run_id):
        with self.database.transaction() as db:
            db.execute("UPDATE mobile_workspace_admissions SET outbox_complete=1 WHERE run_id=?", (run_id,))

    def pending_acknowledgements(self, session, limit):
        authority = self.authority(session)
        if authority.get("client_version") != PDI_CLIENT_VERSION_V3:
            fail("incompatible")
        with self.database.transaction(write=False) as db:
            rows = db.execute("SELECT * FROM mobile_workspace_admissions WHERE origin_route_version='pdi.desktop.v2' "
                "AND json_extract(authority_json,'$.session_source_key')=? AND run_id IS NOT NULL "
                "AND delivery_acknowledged=0 ORDER BY rowid LIMIT ?", (self.recipient_key(authority), limit)).fetchall()
        deliveries = []
        for row in rows:
            source = self._source(row, json.loads(row["binding_json"]))
            source.require_recipient(self.host.identity.status(), authority)
            deliveries.append(source.issued.delivery.model_dump(mode="json"))
        return deliveries

    def settle_acknowledgements(self, session, deliveries):
        request = PdiAckRequestV3.model_validate({"deliveries": deliveries})
        authority = self.authority(session)
        if authority.get("client_version") != PDI_CLIENT_VERSION_V3:
            fail("incompatible")
        with self.database.transaction() as db:
            for delivery in request.deliveries:
                scoped = {**authority, "business_scope": delivery.scope.model_dump(mode="json"),
                    "recipient_actor_ref": delivery.recipient_actor_ref,
                    "target_source_ref": delivery.target_source_ref.model_dump(mode="json")}
                key = self.source_key(scoped)
                row = db.execute("SELECT * FROM mobile_workspace_admissions WHERE source_key=? AND event_id=?",
                    (key, delivery.event_id)).fetchone()
                if row is None or row["run_id"] is None or row["origin_route_version"] != "pdi.desktop.v2":
                    fail("ack_reference_invalid")
                source = self._source(row, json.loads(row["binding_json"]))
                source.require_recipient(self.host.identity.status(), authority)
                if source.issued.delivery != delivery:
                    fail("ack_reference_invalid")
                db.execute("UPDATE mobile_workspace_admissions SET delivery_acknowledged=1 WHERE source_key=? AND event_id=?",
                    (key, delivery.event_id))
        return [delivery.model_dump(mode="json") for delivery in request.deliveries]

    def prune_deleted_runs(self):
        with self.database.transaction(write=False) as db:
            rows = db.execute("SELECT source_key,event_id,run_id FROM mobile_workspace_admissions WHERE run_id IS NOT NULL "
                "AND (origin_route_version IS NULL OR delivery_acknowledged=1)").fetchall()
        missing = []
        for row in rows:
            try:
                self.host.app.runtime_state.run_repository.get(row["run_id"])
            except HubRuntimeError as error:
                if error.code != HUB_RUN_NOT_FOUND:
                    raise
                missing.append((row["source_key"], row["event_id"], row["run_id"]))
        if missing:
            with self.database.transaction() as db:
                for source_key, event_id, run_id in missing:
                    db.execute("DELETE FROM mobile_workspace_response_claims WHERE source_key=? AND event_id=?", (source_key, event_id))
                    db.execute("DELETE FROM mobile_workspace_admissions WHERE source_key=? AND event_id=? AND run_id=?", (source_key, event_id, run_id))

    def save_claim(self, source, delivery, output, publication_id, authority):
        output_hash = digest(output)
        with self.database.transaction() as db:
            # An expired consumer lease is not evidence about a dispatched publication.
            db.execute("DELETE FROM mobile_workspace_response_claims WHERE json_extract(delivery_json,'$.lease_expires_at_millis')<=? "
                "AND json_extract(delivery_json,'$.dispatch_lease_id') IS NULL", (int(time.time() * 1000),))
            existing = db.execute("SELECT * FROM mobile_workspace_response_claims WHERE response_id=?",
                (delivery.response.response_id,)).fetchone()
            if existing is not None and (existing["source_key"] != source.binding["source_key"]
                    or existing["publication_id"] != publication_id or existing["output_sha256"] != output_hash):
                fail("publication_conflict")
            if existing is None and db.execute("SELECT COUNT(*) FROM mobile_workspace_response_claims").fetchone()[0] >= MAX_RESPONSE_CLAIMS:
                fail("response_claim_capacity_exhausted")
            lease = {"run_id": str(delivery.response.run_id), "consumer_id": delivery.consumer_id, "lease_id": delivery.lease_id,
                "lease_expires_at_millis": int(delivery.lease_expires_at.timestamp() * 1000)}
            previous = json.loads(existing["delivery_json"]) if existing is not None else {}
            if "dispatch_lease_id" in previous:
                lease["dispatch_lease_id"] = previous["dispatch_lease_id"]
            db.execute("INSERT INTO mobile_workspace_response_claims VALUES (?,?,?,?,?,?,?) ON CONFLICT(response_id) DO UPDATE SET authority_json=excluded.authority_json,delivery_json=excluded.delivery_json",
                (delivery.response.response_id, source.binding["source_key"], source.incoming["event_id"],
                 canonical(authority), canonical(lease), publication_id, output_hash))
        return output_hash, "dispatch_lease_id" in lease

    def claim(self, response_id, *, required=True):
        with self.database.transaction(write=False) as db:
            row = db.execute("SELECT * FROM mobile_workspace_response_claims WHERE response_id=?", (response_id,)).fetchone()
        if row is None and required:
            fail("response_lease_unknown")
        return None if row is None else dict(row)

    def begin_claim_dispatch(self, row, lease):
        if "dispatch_lease_id" in lease:
            return False
        dispatch = {**lease, "dispatch_lease_id": lease["lease_id"]}
        with self.database.transaction() as db:
            return db.execute("UPDATE mobile_workspace_response_claims SET delivery_json=? "
                "WHERE response_id=? AND authority_json=? AND delivery_json=?",
                (canonical(dispatch), row["response_id"], row["authority_json"], row["delivery_json"])).rowcount == 1

    def release_claim(self, response_id, *, keep_dispatch=False):
        with self.database.transaction() as db:
            if keep_dispatch:
                db.execute("DELETE FROM mobile_workspace_response_claims WHERE response_id=? "
                    "AND json_extract(delivery_json,'$.dispatch_lease_id') IS NULL", (response_id,))
            else:
                db.execute("DELETE FROM mobile_workspace_response_claims WHERE response_id=?", (response_id,))
