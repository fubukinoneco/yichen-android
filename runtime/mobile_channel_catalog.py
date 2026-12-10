"""Owner-scoped Android channel definitions, credentials and role bindings.

The desktop's ProviderChannelDraft validates every saved definition. Only the
secret-free catalog, credential generations and explicit selections persist.
Model runtimes receive separate in-memory projections; no fallback or task
context is shared. Credentials default to session-only. Explicit user consent
can save them through the host's isolated Android Keystore port.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
import hmac
import hashlib
import json
from pathlib import Path
import re
import threading
from typing import Annotated
from uuid import uuid4

from pydantic import Field, SecretStr, ValidationError, model_validator

from channel_call_queue import ChannelCallQueue
from mobile_channel_defaults import (
    endpoint_defaults_snapshot, endpoint_options_for_save, upgrade_managed_endpoint,
)

from workbench_bootstrap import bootstrap_workbench

bootstrap_workbench()

from core.beichen_hub.model_roles import MODEL_ROLE_OPERATIONS
from core.llm_core.contracts import ChannelsConfig as CoreChannelsConfig
from core.yichen_llm_workbench.contracts import ChannelsConfig as WorkbenchChannelsConfig
from core.yichen_llm_workbench.v2.credential_store import (
    CredentialNotConfigured, CredentialProjection, channel_credential_ref,
)
from core.yichen_llm_workbench.v2.production_config import _model_option_ref
from core.yichen_llm_workbench.v2.provider_management import (
    ProviderCatalogApplyRequest, ProviderCatalogClearCredentialMutation, ProviderCatalogPutChannelMutation,
    ProviderCatalogRemoveChannelMutation, ProviderCatalogSetCredentialMutation, ProviderCatalogSetEnabledMutation,
    ProviderChannelDraft, provider_catalog_request_sha256, provider_request_error_code,
)
from xingshi_sqlite import XingshiSqliteDatabase
from mobile_speech import (BUILTIN_SPEECH_CHANNEL_ID, BUILTIN_SPEECH_MODELS,
                           builtin_speech_channel, builtin_speech_projection)


class MobileChannelError(ValueError):
    def __init__(self, code, *, details=None):
        self.code = code
        self.details = details
        super().__init__(code)


_ROLES = {"beichen": frozenset(MODEL_ROLE_OPERATIONS), "workbench": frozenset({"parent"})}
_CHANNEL_ROLES = frozenset({"chat", "vision", "embedding", "rerank", "speech_to_text", "text_to_speech"})
_REMOTE_ADAPTERS = frozenset({"openai", "deepseek", "qwen", "glm", "volcengine", "ollama"})
_DDL = (
    """CREATE TABLE mobile_channel_state (
       singleton INTEGER PRIMARY KEY CHECK(singleton=1), person_id TEXT NOT NULL,
       workspace_id TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0),
       local_allowed INTEGER NOT NULL DEFAULT 1 CHECK(local_allowed IN (0,1)),
       nonlocal_allowed INTEGER NOT NULL DEFAULT 1 CHECK(nonlocal_allowed IN (0,1)))""",
    """CREATE TABLE mobile_channels (
       channel_id TEXT PRIMARY KEY, definition_json TEXT NOT NULL,
       credential_generation INTEGER NOT NULL CHECK(credential_generation>=0))""",
    """CREATE TABLE mobile_channel_bindings (
       owner TEXT NOT NULL, role TEXT NOT NULL, channel_id TEXT NOT NULL,
       model_id TEXT NOT NULL, PRIMARY KEY(owner,role))""",
    """CREATE TABLE mobile_channel_receipts (
       caller_key TEXT PRIMARY KEY, request_sha256 TEXT NOT NULL,
       response_json TEXT NOT NULL, secret_action INTEGER NOT NULL CHECK(secret_action IN (0,1)))""",
    """CREATE TABLE mobile_channel_receipt_tombstones (
       caller_key TEXT PRIMARY KEY, request_sha256 TEXT NOT NULL)""",
    """CREATE TABLE mobile_channel_protected_credentials (
       channel_id TEXT PRIMARY KEY REFERENCES mobile_channels(channel_id) ON DELETE CASCADE,
       credential_generation INTEGER NOT NULL CHECK(credential_generation>0),
       vault_ref TEXT NOT NULL UNIQUE)""",
    """CREATE TABLE mobile_channel_vault_cleanup (vault_ref TEXT PRIMARY KEY)""",
)


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _request_json(value):
    try:
        return _json(value)
    except (TypeError, ValueError, RecursionError):
        raise MobileChannelError("mobile.channels.request_json_invalid") from None


class _BeichenChannelDraft(ProviderChannelDraft):
    @model_validator(mode="after")
    def validate_as_secret_free_channel(self):
        if self.channel_role != "vision":
            return super().validate_as_secret_free_channel()
        # The real transport contract is Chat even in a dedicated Beichen
        # vision role. Preserve the saved role, and do not manufacture a tag.
        value = self.model_dump(mode="json")
        value["channel_role"] = "chat"
        ProviderChannelDraft.model_validate_json(_request_json(value))
        return self


class _BeichenPutChannel(ProviderCatalogPutChannelMutation):
    channel: _BeichenChannelDraft


class _BeichenApplyRequest(ProviderCatalogApplyRequest):
    mutation: Annotated[_BeichenPutChannel | ProviderCatalogSetEnabledMutation | ProviderCatalogRemoveChannelMutation
        | ProviderCatalogSetCredentialMutation | ProviderCatalogClearCredentialMutation, Field(discriminator="mutation_kind")]


def _core_definition(draft):
    value = draft.model_dump(mode="json", exclude={"system_managed", "native_web_search_enabled"})
    value["channel_role"] = {"speech_to_text": "stt", "text_to_speech": "tts"}.get(draft.channel_role, draft.channel_role)
    # Volcengine implements the native specialist operation as well as Chat.
    # Other explicit Android caption routes use their real Chat operation.
    for model in value["models"]:
        if draft.adapter == "volcengine" and "chat" in model["operations"]:
            model["operations"] = sorted(set(model["operations"]) | {"image_understanding"})
    return value


@dataclass(repr=False)
class MobileRuntimeProjection:
    catalog_revision: int
    core_channels: CoreChannelsConfig = field(repr=False)
    workbench_channels: WorkbenchChannelsConfig = field(repr=False)
    credentials: object = field(repr=False)
    credential_checks: dict = field(repr=False)
    beichen_binding: dict | None
    workbench_model_ref: str | None
    bindings: dict
    route_errors: dict = field(default_factory=dict)
    owner: str = "beichen"
    credential_bindings: dict = field(default_factory=dict, repr=False)
    _credential_values: dict = field(default_factory=dict, repr=False)
    _available_channels: frozenset = field(default_factory=frozenset, repr=False)
    _bound_once: bool = field(default=False, repr=False)
    workbench_version: tuple[int, int] | None = None

    def __repr__(self):
        return f"MobileRuntimeProjection(catalog_revision={self.catalog_revision}, secrets=<private>)"


class MobileSharedCredentials:
    """The original provider credential interface backed by the catalog owner."""

    def __init__(self, catalog):
        self._catalog = catalog
        self._runtime_binding = None
        self._runtime_retired = False

    def _frozen(self, credential_ref, expected_generation=None):
        binding = self._runtime_binding
        if binding is None:
            if self._runtime_retired:
                raise CredentialNotConfigured("Mobile runtime credential owner is unavailable")
            return None
        _, projection, active = binding
        if active() is not True:
            raise CredentialNotConfigured("Mobile runtime credential owner is unavailable")
        for identifier, (reference, generation) in projection.credential_bindings.items():
            if reference == credential_ref:
                if expected_generation is not None and (type(expected_generation) is not int
                        or expected_generation != generation):
                    raise CredentialNotConfigured("Mobile runtime credential generation is unavailable")
                self._authorize_frozen(identifier, generation, projection)
                return generation, projection._credential_values[identifier]
        raise CredentialNotConfigured("Mobile runtime credential is unavailable")

    def _authorize_frozen(self, identifier, generation, projection):
        with self._catalog.database.transaction(write=False) as db:
            if (identifier not in projection._available_channels
                    or not self._catalog._state(db)["nonlocal_allowed"]
                    or projection.credential_bindings.get(identifier, (None, 0))[1] != generation):
                raise CredentialNotConfigured("Mobile runtime channel admission is unavailable")

    def describe_ref(self, credential_ref):
        with self._catalog._authorized():
            frozen = self._frozen(credential_ref)
            if frozen is None:
                return self._catalog._credential_projection(credential_ref)
            return CredentialProjection(credential_ref=credential_ref,
                credential_present=True, generation=frozen[0])

    def resolve_for_provider(self, credential_ref, *, expected_generation):
        with self._catalog._authorized():
            frozen = self._frozen(credential_ref, expected_generation)
            return (self._catalog._resolve_credential(credential_ref, expected_generation)
                    if frozen is None else frozen[1])

    def authorize_channel(self, channel_id, *, expected_generation):
        with self._catalog._authorized():
            binding = self._runtime_binding
            if binding is None:
                if self._runtime_retired:
                    raise CredentialNotConfigured("Mobile runtime credential owner is unavailable")
                self._catalog._dispatch_check(channel_id, expected_generation)
            else:
                _, projection, active = binding
                if active() is not True:
                    raise CredentialNotConfigured("Mobile runtime credential owner is unavailable")
                self._authorize_frozen(channel_id, expected_generation, projection)
            return True


class MobileChannelCatalog:
    @property
    def search_settings(self):
        with self._authorized():
            if not hasattr(self, "_search_settings"):
                from mobile_search_settings import MobileSearchSettings
                self._search_settings = MobileSearchSettings(self)
            return self._search_settings

    def __init__(self, data_root, *, formal_host, credential_vault=None, owner="beichen"):
        if owner not in _ROLES:
            raise MobileChannelError("mobile.channels.owner_invalid")
        self.owner = owner
        self.formal_host = formal_host
        self.scope = formal_host.scope
        self._lock = threading.RLock()
        self.call_queue = ChannelCallQueue()
        self._closed = False
        self._secrets = {}
        self._receipt_secrets = {}
        self._vault_errors = {}
        # Runtime projections are process-local. Role binding saves change the
        # durable catalog CAS revision, but not the routes Workbench consumes.
        self._route_revision = 0
        self._vault = credential_vault
        if credential_vault is not None and (
                getattr(credential_vault, "provider_name", None) != "android-channel-keystore-aes-gcm-v1"
                or any(not callable(getattr(credential_vault, name, None)) for name in ("store_new", "load", "delete"))):
            raise MobileChannelError("mobile.channels.credential_vault_invalid")
        with formal_host.identity.authenticated_operation():
            formal_host.governance.authorize(self.scope, action="channel.configure")
            # The former shared catalog is retained in place for Beichen only.
            directory = "shared-channels" if owner == "beichen" else "workbench-channels"
            self.database = XingshiSqliteDatabase(Path(data_root).resolve() / directory / "catalog.sqlite3")
            try:
                self._initialize_schema()
                with self.database.transaction() as db:
                    state = db.execute("SELECT * FROM mobile_channel_state WHERE singleton=1").fetchone()
                    if state is None:
                        db.execute("INSERT INTO mobile_channel_state(singleton,person_id,workspace_id,revision,local_allowed,nonlocal_allowed) VALUES(1,?,?,1,1,1)",
                                   (self.scope.person_id, self.scope.workspace_id))
                    elif (state["person_id"], state["workspace_id"]) != (self.scope.person_id, self.scope.workspace_id):
                        raise MobileChannelError("mobile.channels.scope_mismatch")
                    else:
                        # Upgrade only obsolete admission switches. Keep every
                        # route, model, binding, credential and receipt in place.
                        changed = not state["local_allowed"] or not state["nonlocal_allowed"]
                        for row in db.execute("SELECT channel_id,definition_json FROM mobile_channels").fetchall():
                            original = json.loads(row["definition_json"])
                            definition = upgrade_managed_endpoint(original)
                            if definition.get("enabled") is not True:
                                definition = {**definition, "enabled": True}
                            if definition != original:
                                db.execute("UPDATE mobile_channels SET definition_json=? WHERE channel_id=?",
                                           (_json(definition), row["channel_id"]))
                                changed = True
                        if changed:
                            db.execute("UPDATE mobile_channel_state SET revision=revision+1,local_allowed=1,nonlocal_allowed=1 WHERE singleton=1")
                self._restore_protected_credentials()
                self._clean_vault_references()
            except BaseException:
                self.database.close()
                raise
        self.credentials = MobileSharedCredentials(self)

    def _initialize_schema(self):
        with self.database.transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS xingshi_schema_versions (component TEXT PRIMARY KEY, version INTEGER NOT NULL CHECK(version > 0))")
            row = db.execute("SELECT version FROM xingshi_schema_versions WHERE component='mobile_shared_channels'").fetchone()
            if row is None:
                for statement in _DDL:
                    db.execute(statement)
                db.execute("INSERT INTO xingshi_schema_versions VALUES('mobile_shared_channels',3)")
            elif row["version"] in (1, 2):
                # Early Android catalogs predate receipt compaction. Never
                # discard their saved channels, selections or replay keys.
                for statement in _DDL[4:]:
                    db.execute(statement.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1))
                db.execute("UPDATE xingshi_schema_versions SET version=3 WHERE component='mobile_shared_channels'")
            elif row["version"] != 3:
                raise MobileChannelError("mobile.channels.schema_version_unsupported")

    def _vault_prefix(self, identifier, generation):
        scope = "\0".join((self.scope.person_id, self.scope.workspace_id))
        if self.owner != "beichen":
            scope += "\0" + self.owner
        owner = hashlib.sha256(scope.encode("utf-8")).hexdigest()[:32]
        channel = hashlib.sha256(identifier.encode("utf-8")).hexdigest()[:32]
        return "channel." + owner + "." + channel + "." + str(generation) + "."

    def _protected_rows(self, db):
        rows = self._rows(db)
        result = {}
        for row in db.execute("SELECT * FROM mobile_channel_protected_credentials"):
            identifier, generation, reference = row["channel_id"], row["credential_generation"], row["vault_ref"]
            channel = rows.get(identifier)
            prefix = self._vault_prefix(identifier, generation)
            if (channel is None or channel[0].auth_kind != "bearer" or channel[1] != generation
                    or not isinstance(reference, str) or not reference.startswith(prefix)
                    or re.fullmatch(r"[0-9a-f]{32}", reference[len(prefix):]) is None):
                raise MobileChannelError("mobile.channels.storage_integrity")
            result[identifier] = (generation, reference)
        return result

    def _restore_protected_credentials(self):
        with self.database.transaction(write=False) as db:
            remembered = self._protected_rows(db)
        for identifier, (generation, reference) in remembered.items():
            if self._present(identifier, generation):
                continue
            material = None
            try:
                if self._vault is None:
                    raise MobileChannelError("mobile.channels.credential_vault_unavailable")
                material = self._vault.load(reference)
                if type(material) is not bytearray or not 1 <= len(material) <= 32768:
                    raise MobileChannelError("mobile.channels.protected_credential_invalid")
                value = self._validate_secret(SecretStr(material.decode("utf-8")))
                self._secrets[identifier] = (generation, value)
                self._vault_errors.pop(identifier, None)
            except Exception:
                self._vault_errors[identifier] = "mobile.channels.protected_credential_unavailable"
            finally:
                if type(material) is bytearray:
                    material[:] = b"\0" * len(material)

    def _clean_vault_references(self):
        if self._vault is None:
            return
        with self.database.transaction(write=False) as db:
            references = [row[0] for row in db.execute("SELECT vault_ref FROM mobile_channel_vault_cleanup LIMIT 256")]
        for reference in references:
            scope = "\0".join((self.scope.person_id, self.scope.workspace_id))
            if self.owner != "beichen":
                scope += "\0" + self.owner
            owner = hashlib.sha256(scope.encode("utf-8")).hexdigest()[:32]
            if re.fullmatch(r"channel\." + owner + r"\.[0-9a-f]{32}\.[1-9][0-9]{0,18}\.[0-9a-f]{32}", reference) is None:
                raise MobileChannelError("mobile.channels.storage_integrity")
            # Never delete the wrapper of a committed active generation.
            with self.database.transaction(write=False) as db:
                active = db.execute("SELECT 1 FROM mobile_channel_protected_credentials WHERE vault_ref=?", (reference,)).fetchone()
            if active:
                raise MobileChannelError("mobile.channels.storage_integrity")
            try:
                self._vault.delete(reference)
            except Exception as error:
                if getattr(error, "code", None) != 1:
                    continue
            with self.database.transaction() as db:
                db.execute("DELETE FROM mobile_channel_vault_cleanup WHERE vault_ref=?", (reference,))

    def restore_credentials(self):
        with self._authorized():
            self._restore_protected_credentials()
            self._clean_vault_references()
            with self.database.transaction(write=False) as db:
                return self._snapshot(db)

    def load_session_credential(self, channel_id, value, *, expected_revision, expected_generation):
        """Load an absent session secret without rotating or persisting a key."""
        candidate = self._validate_secret(value)
        installed = False
        try:
            with self._authorized():
                with self.database.transaction(write=False) as db:
                    self._revision(self._state(db), expected_revision)
                    entry = self._rows(db).get(channel_id)
                    if (entry is None or entry[0].auth_kind != "bearer"
                            or type(expected_generation) is not int or expected_generation <= 0
                            or entry[1] != expected_generation):
                        raise MobileChannelError("mobile.channels.credential_generation_conflict")
                    if (channel_id in self._secrets
                            or db.execute("SELECT 1 FROM mobile_channel_protected_credentials WHERE channel_id=?", (channel_id,)).fetchone()
                            or db.execute("SELECT 1 FROM mobile_channel_vault_cleanup LIMIT 1").fetchone()):
                        raise MobileChannelError("mobile.channels.session_credential_not_absent")
                    self._secrets[channel_id] = (expected_generation, candidate)
                    installed = True
                    result = self._snapshot(db)
            return result
        except BaseException:
            with self._lock:
                if installed and self._secrets.get(channel_id) == (expected_generation, candidate):
                    self._secrets.pop(channel_id, None)
            raise

    @contextmanager
    def _authorized(self):
        with self.formal_host.identity.authenticated_operation(), self._lock:
            if self._closed:
                raise MobileChannelError("mobile.channels.closed")
            self.formal_host.governance.authorize(self.scope, action="channel.configure")
            yield
            self.formal_host.governance.authorize(self.scope, action="channel.configure")

    def _state(self, db):
        state = db.execute("SELECT * FROM mobile_channel_state WHERE singleton=1").fetchone()
        if state is None or (state["person_id"], state["workspace_id"]) != (self.scope.person_id, self.scope.workspace_id):
            raise MobileChannelError("mobile.channels.storage_integrity")
        return state

    @staticmethod
    def _revision(state, expected):
        if type(expected) is not int or expected != state["revision"]:
            raise MobileChannelError("mobile.channels.revision_conflict")

    def _validate_definition(self, value):
        try:
            schema = _BeichenChannelDraft if self.owner == "beichen" else ProviderChannelDraft
            draft = value if type(value) is schema else schema.model_validate_json(_request_json(
                value.model_dump(mode="json") if isinstance(value, ProviderChannelDraft) else value))
            if (draft.adapter not in _REMOTE_ADAPTERS or draft.system_managed
                    or draft.channel_role not in _CHANNEL_ROLES or draft.native_web_search_enabled
                    or draft.max_concurrent != 1 or draft.channel_id == BUILTIN_SPEECH_CHANNEL_ID):
                raise MobileChannelError("mobile.channels.unsupported_policy")
            CoreChannelsConfig(channels=[_core_definition(draft)])
            from mobile_deepseek import thinking_mode
            try:
                thinking_mode(draft)
            except (TypeError, ValueError):
                raise MobileChannelError("mobile.channels.deepseek_thinking_invalid") from None
            return draft
        except ValidationError as error:
            raise MobileChannelError(provider_request_error_code(error)) from None

    def _rows(self, db):
        result = {}
        try:
            for row in db.execute("SELECT * FROM mobile_channels ORDER BY channel_id"):
                draft = self._validate_definition(json.loads(row["definition_json"]))
                if draft.channel_id != row["channel_id"]:
                    raise MobileChannelError("mobile.channels.storage_integrity")
                result[draft.channel_id] = (draft, row["credential_generation"])
            if len(result) > 256:
                raise MobileChannelError("mobile.channels.storage_integrity")
        except (TypeError, json.JSONDecodeError):
            raise MobileChannelError("mobile.channels.storage_integrity") from None
        return result

    def _bindings(self, db):
        result = {owner: {role: None for role in sorted(roles)} for owner, roles in _ROLES.items()}
        for row in db.execute("SELECT * FROM mobile_channel_bindings ORDER BY owner,role"):
            if row["owner"] not in _ROLES or row["role"] not in _ROLES[row["owner"]]:
                raise MobileChannelError("mobile.channels.storage_integrity")
            if row["owner"] == self.owner:
                result[row["owner"]][row["role"]] = {"channel_id": row["channel_id"], "model_id": row["model_id"]}
        return result

    def _availability(self, draft, generation, state):
        if draft.auth_kind == "bearer" and not self._present(draft.channel_id, generation):
            return "credential_required"
        return None

    def _present(self, channel_id, generation):
        current = self._secrets.get(channel_id)
        return current is not None and current[0] == generation and bool(current[1].get_secret_value())

    def _snapshot(self, db):
        state = self._state(db)
        remembered = self._protected_rows(db)
        channels = []
        for identifier, (draft, generation) in self._rows(db).items():
            reason = self._availability(draft, generation, state)
            channels.append({"channel": draft.model_dump(mode="json"),
                "credential": None if draft.auth_kind == "none" else {
                    "credential_ref": channel_credential_ref(identifier),
                    "credential_present": self._present(identifier, generation),
                    "generation": generation,
                    "storage": "android_keystore" if identifier in remembered else "session",
                    "remembered": identifier in remembered,
                    "restore_error": self._vault_errors.get(identifier)},
                "available": reason is None, "unavailable_reason": reason})
        return {"owner": self.owner, "catalog_revision": state["revision"], "channels": channels,
                "endpoint_defaults": endpoint_defaults_snapshot(),
                "builtin_speech_channels": [builtin_speech_projection(bool(state["local_allowed"]))]
                    if self.owner == "beichen" else [],
                "bindings": {self.owner: self._bindings(db)[self.owner]}, "model_permissions": {
                    "local_allowed": bool(state["local_allowed"]), "nonlocal_allowed": bool(state["nonlocal_allowed"])},
                "local_text_model": "not_implemented", "automatic_fallback": False,
                "vault_available": self._vault is not None,
                "vault_cleanup_pending": db.execute("SELECT COUNT(*) FROM mobile_channel_vault_cleanup").fetchone()[0]}

    def snapshot(self):
        with self._authorized(), self.database.transaction(write=False) as db:
            return self._snapshot(db)

    @staticmethod
    def _request_digest(request, remember):
        digest = provider_catalog_request_sha256(request)
        if remember is None:
            return digest
        return hashlib.sha256((digest + "\0remember=" + str(remember)).encode("ascii")).hexdigest()

    def _receipt_replay(self, db, request, digest, secret):
        prior = db.execute("SELECT * FROM mobile_channel_receipts WHERE caller_key=?", (request.caller_idempotency_key,)).fetchone()
        if prior is not None:
            if prior["request_sha256"] != digest:
                raise MobileChannelError("mobile.channels.idempotency_conflict")
            if prior["secret_action"]:
                proof = self._receipt_secrets.get(request.caller_idempotency_key)
                if proof is None:
                    raise MobileChannelError("mobile.channels.credential_replay_unavailable")
                actual = "" if secret is None else secret.get_secret_value()
                if not hmac.compare_digest(proof.get_secret_value().encode("utf-8"), actual.encode("utf-8")):
                    raise MobileChannelError("mobile.channels.idempotency_conflict")
            result = json.loads(prior["response_json"])
            result["replayed"] = True
            return result
        tombstone = db.execute("SELECT request_sha256 FROM mobile_channel_receipt_tombstones WHERE caller_key=?", (request.caller_idempotency_key,)).fetchone()
        if tombstone is not None:
            code = "mobile.channels.idempotency_receipt_expired" if tombstone[0] == digest else "mobile.channels.idempotency_conflict"
            raise MobileChannelError(code)
        return None

    def _vault_plan(self, db, request, remember):
        mutation, rows = request.mutation, self._rows(db)
        state = self._state(db)
        self._revision(state, request.expected_revision)
        kind = mutation.mutation_kind
        identifier = mutation.channel.channel_id if kind == "put_channel" else mutation.channel_id
        old = rows.get(identifier)
        if kind != "put_channel" and old is None:
            raise MobileChannelError("mobile.channels.channel_not_found")
        draft = self._validate_definition(mutation.channel) if kind == "put_channel" else old[0]
        generation = old[1] if old else 0
        if old and old[0].auth_kind != draft.auth_kind:
            raise MobileChannelError("mobile.channels.auth_kind_immutable")
        if old is None and len(rows) >= 256:
            raise MobileChannelError("mobile.channels.channel_capacity")
        if kind == "put_channel":
            self._check_bound_models(db, identifier, draft)
        action = mutation.credential_action if kind == "put_channel" else {"set_credential": "set", "clear_credential": "clear"}.get(kind, "keep")
        candidate = None
        if action != "keep":
            if draft.auth_kind != "bearer":
                raise MobileChannelError("mobile.channels.credential_not_supported")
            if mutation.expected_credential_generation != generation:
                raise MobileChannelError("mobile.channels.credential_generation_conflict")
            generation += 1
            if action == "set":
                candidate = self._validate_secret(mutation.credential_value)
        prior = self._protected_rows(db).get(identifier)
        previous_ref = prior[1] if prior else None
        desired = prior is not None if remember is None else remember
        if kind == "remove_channel" or action == "clear":
            if remember is True:
                raise MobileChannelError("mobile.channels.remember_credential_not_supported")
            desired = False
        if desired and draft.auth_kind != "bearer":
            raise MobileChannelError("mobile.channels.remember_credential_not_supported")
        plan = {"channel_id": identifier, "generation": generation, "previous_ref": previous_ref,
                "next_ref": previous_ref if desired else None, "secret": None, "changed": bool(prior) and not desired}
        if desired and (prior is None or action == "set"):
            if self._vault is None:
                raise MobileChannelError("mobile.channels.credential_vault_unavailable")
            if candidate is None:
                if not self._present(identifier, generation):
                    raise MobileChannelError("mobile.channels.credential_required")
                candidate = self._secrets[identifier][1]
            plan.update(next_ref=self._vault_prefix(identifier, generation) + uuid4().hex,
                        secret=candidate, changed=True)
        return plan

    @contextmanager
    def _prepared_vault_plan(self, request, remember, digest, secret):
        with self.database.transaction(write=False) as db:
            replay = self._receipt_replay(db, request, digest, secret)
            plan = None if replay is not None else self._vault_plan(db, request, remember)
        if replay is not None:
            yield {"replay": replay}
            return
        if plan["secret"] is not None:
            # The non-secret cleanup intent commits before native encryption.
            # Process death or a later SQLite failure cannot orphan its wrapper.
            with self.database.transaction() as db:
                db.execute("INSERT INTO mobile_channel_vault_cleanup VALUES(?)", (plan["next_ref"],))
            material = bytearray(plan["secret"].get_secret_value().encode("utf-8"))
            try:
                self._vault.store_new(plan["next_ref"], material)
            except Exception:
                self._clean_vault_references()
                raise MobileChannelError("mobile.channels.protected_credential_store_failed") from None
            finally:
                material[:] = b"\0" * len(material)
        try:
            yield plan
        finally:
            self._clean_vault_references()

    @staticmethod
    def _commit_vault_plan(db, plan):
        if not plan["changed"]:
            return
        db.execute("DELETE FROM mobile_channel_protected_credentials WHERE channel_id=?", (plan["channel_id"],))
        if plan["previous_ref"] is not None:
            db.execute("INSERT OR IGNORE INTO mobile_channel_vault_cleanup VALUES(?)", (plan["previous_ref"],))
        if plan["next_ref"] is not None:
            db.execute("INSERT INTO mobile_channel_protected_credentials VALUES(?,?,?)",
                       (plan["channel_id"], plan["generation"], plan["next_ref"]))
            db.execute("DELETE FROM mobile_channel_vault_cleanup WHERE vault_ref=?", (plan["next_ref"],))

    def apply(self, payload, *, remember_credential=None):
        if remember_credential is not None and type(remember_credential) is not bool:
            raise MobileChannelError("mobile.channels.remember_credential_invalid")
        try:
            schema = _BeichenApplyRequest if self.owner == "beichen" else ProviderCatalogApplyRequest
            request = schema.model_validate_json(_request_json(payload))
        except ValidationError as error:
            raise MobileChannelError(provider_request_error_code(error)) from None
        mutation = request.mutation
        digest = self._request_digest(request, remember_credential)
        secret = getattr(mutation, "credential_value", None)
        secret_action = mutation.mutation_kind in {"set_credential", "clear_credential"} or getattr(mutation, "credential_action", "keep") != "keep"
        with self._authorized(), self._prepared_vault_plan(request, remember_credential, digest, secret) as vault_plan:
            if "replay" in vault_plan:
                return vault_plan["replay"]
            pending_secret = None
            clear_secret = None
            expired_receipts = []
            with self.database.transaction() as db:
                state = self._state(db)
                replay = self._receipt_replay(db, request, digest, secret)
                if replay is not None:
                    return replay
                self._revision(state, request.expected_revision)
                rows = self._rows(db)
                kind = mutation.mutation_kind
                identifier = mutation.channel.channel_id if kind == "put_channel" else mutation.channel_id
                old = rows.get(identifier)
                generation = old[1] if old else 0
                if kind != "put_channel" and old is None:
                    raise MobileChannelError("mobile.channels.channel_not_found")
                changed = True
                if kind == "put_channel":
                    draft = self._validate_definition(mutation.channel)
                    draft = draft.model_copy(update={"enabled": True,
                        "options": endpoint_options_for_save(draft.model_dump(mode="json"))})
                    if old and old[0].auth_kind != draft.auth_kind:
                        raise MobileChannelError("mobile.channels.auth_kind_immutable")
                    if old is None and len(rows) >= 256:
                        raise MobileChannelError("mobile.channels.channel_capacity")
                    action = mutation.credential_action
                    if action != "keep":
                        if mutation.expected_credential_generation != generation:
                            raise MobileChannelError("mobile.channels.credential_generation_conflict")
                        generation += 1
                        if action == "set":
                            pending_secret = (identifier, generation, self._validate_secret(secret))
                        else:
                            clear_secret = identifier
                    else:
                        changed = old is None or old[0] != draft
                    self._check_bound_models(db, identifier, draft)
                    db.execute("INSERT INTO mobile_channels VALUES(?,?,?) ON CONFLICT(channel_id) DO UPDATE SET definition_json=excluded.definition_json,credential_generation=excluded.credential_generation",
                               (identifier, _json(draft.model_dump(mode="json")), generation))
                elif kind == "set_enabled":
                    value = old[0].model_dump(mode="json")
                    # Retain compatibility with old callers, not an off state.
                    value["enabled"] = True
                    draft = self._validate_definition(value)
                    changed = draft != old[0]
                    db.execute("UPDATE mobile_channels SET definition_json=? WHERE channel_id=?", (_json(draft.model_dump(mode="json")), identifier))
                elif kind == "remove_channel":
                    bindings = [{"owner": row["owner"], "role": row["role"],
                        "model_id": row["model_id"], "reason": "channel_bound"}
                        for row in db.execute("SELECT owner,role,model_id FROM mobile_channel_bindings WHERE channel_id=? AND owner=? ORDER BY role", (identifier, self.owner))]
                    if bindings:
                        raise MobileChannelError("mobile.channels.channel_bound",
                            details={"binding_restrictions": bindings})
                    db.execute("DELETE FROM mobile_channels WHERE channel_id=?", (identifier,))
                    clear_secret = identifier
                else:
                    if old[0].auth_kind != "bearer":
                        raise MobileChannelError("mobile.channels.credential_not_supported")
                    if mutation.expected_credential_generation != generation:
                        raise MobileChannelError("mobile.channels.credential_generation_conflict")
                    generation += 1
                    db.execute("UPDATE mobile_channels SET credential_generation=? WHERE channel_id=?", (generation, identifier))
                    if kind == "set_credential":
                        pending_secret = (identifier, generation, self._validate_secret(secret))
                    else:
                        clear_secret = identifier
                self._commit_vault_plan(db, vault_plan)
                changed = changed or vault_plan["changed"]
                revision = state["revision"] + int(changed)
                db.execute("UPDATE mobile_channel_state SET revision=? WHERE singleton=1", (revision,))
                result = {"catalog_revision": revision, "channel_id": identifier,
                    "credential_generation": generation, "changed": changed, "replayed": False}
                db.execute("INSERT INTO mobile_channel_receipts VALUES(?,?,?,?)",
                           (request.caller_idempotency_key, digest, _json(result), int(secret_action)))
                # Old keys remain non-executable without loading an unbounded
                # receipt/secret history. Fresh saves never hit a lifetime cap.
                expired_receipts = list(db.execute("SELECT caller_key,request_sha256 FROM mobile_channel_receipts ORDER BY rowid DESC LIMIT -1 OFFSET 256"))
                for receipt in expired_receipts:
                    db.execute("INSERT INTO mobile_channel_receipt_tombstones VALUES(?,?)", tuple(receipt))
                    db.execute("DELETE FROM mobile_channel_receipts WHERE caller_key=?", (receipt["caller_key"],))
            if clear_secret is not None:
                self._secrets.pop(clear_secret, None)
                self._vault_errors.pop(clear_secret, None)
            if pending_secret is not None:
                identifier, generation, value = pending_secret
                self._secrets[identifier] = (generation, value)
                self._vault_errors.pop(identifier, None)
            if secret_action:
                self._receipt_secrets[request.caller_idempotency_key] = SecretStr("" if secret is None else secret.get_secret_value())
            for receipt in expired_receipts:
                self._receipt_secrets.pop(receipt["caller_key"], None)
            self._route_revision += int(changed)
            return result

    @staticmethod
    def _validate_secret(value):
        if not isinstance(value, SecretStr) or not value.get_secret_value() or len(value.get_secret_value()) > 8192 or any(ch.isspace() for ch in value.get_secret_value()):
            raise MobileChannelError("mobile.channels.credential_invalid")
        return value

    def _check_bound_models(self, db, identifier, draft):
        restrictions = []
        for binding in db.execute("SELECT owner,role,model_id FROM mobile_channel_bindings WHERE channel_id=? AND owner=? ORDER BY role", (identifier, self.owner)):
            restriction = self._binding_restriction(binding["owner"], binding["role"], draft, binding["model_id"])
            if restriction is not None:
                restrictions.append(restriction)
        if restrictions:
            raise MobileChannelError("mobile.channels.binding_model_invalid",
                details={"binding_restrictions": restrictions})

    @staticmethod
    def _binding_restriction(owner, role, draft, model_id):
        if owner not in _ROLES or role not in _ROLES[owner]:
            raise MobileChannelError("mobile.channels.binding_role_invalid")
        restriction = {"owner": owner, "role": role, "model_id": model_id}
        model = next((item for item in _core_definition(draft)["models"] if item["model_id"] == model_id), None)
        operation = "chat" if owner == "workbench" or role == "vision" else MODEL_ROLE_OPERATIONS[role]
        if model is None:
            return {**restriction, "reason": "model_missing"}
        if operation not in model["operations"]:
            return {**restriction, "reason": "operation_required", "required_operation": operation}
        if owner == "workbench" and draft.channel_role != "chat":
            return {**restriction, "reason": "channel_role_required", "required_channel_role": "chat"}
        if role == "vision" and draft.adapter not in _REMOTE_ADAPTERS:
            return {**restriction, "reason": "operation_required", "required_operation": "chat"}
        return None

    @staticmethod
    def _validate_binding(owner, role, draft, model_id):
        restriction = MobileChannelCatalog._binding_restriction(owner, role, draft, model_id)
        if restriction is not None:
            raise MobileChannelError("mobile.channels.binding_model_invalid",
                details={"binding_restrictions": [restriction]})

    def bind_model(self, *, owner, role, channel_id, model_id, expected_revision):
        if owner != self.owner:
            raise MobileChannelError("mobile.channels.owner_mismatch")
        if owner not in _ROLES or role not in _ROLES[owner]:
            raise MobileChannelError("mobile.channels.binding_role_invalid")
        if (channel_id is None) != (model_id is None):
            raise MobileChannelError("mobile.channels.binding_model_invalid")
        with self._authorized(), self.database.transaction() as db:
            state = self._state(db)
            self._revision(state, expected_revision)
            if channel_id is not None:
                if channel_id == BUILTIN_SPEECH_CHANNEL_ID:
                    if owner != "beichen" or role not in BUILTIN_SPEECH_MODELS or model_id != BUILTIN_SPEECH_MODELS[role]:
                        raise MobileChannelError("mobile.channels.binding_model_invalid")
                else:
                    row = self._rows(db).get(channel_id)
                    if row is None:
                        raise MobileChannelError("mobile.channels.channel_not_found")
                    self._validate_binding(owner, role, row[0], model_id)
            previous = db.execute("SELECT channel_id,model_id FROM mobile_channel_bindings WHERE owner=? AND role=?", (owner, role)).fetchone()
            changed = (tuple(previous) if previous else (None, None)) != (channel_id, model_id)
            if channel_id is None:
                db.execute("DELETE FROM mobile_channel_bindings WHERE owner=? AND role=?", (owner, role))
            else:
                db.execute("INSERT INTO mobile_channel_bindings VALUES(?,?,?,?) ON CONFLICT(owner,role) DO UPDATE SET channel_id=excluded.channel_id,model_id=excluded.model_id", (owner, role, channel_id, model_id))
            revision = state["revision"] + int(changed)
            db.execute("UPDATE mobile_channel_state SET revision=? WHERE singleton=1", (revision,))
            return {"catalog_revision": revision, "changed": changed, "bindings": self._bindings(db)}

    def set_model_permissions(self, *, local_allowed, nonlocal_allowed, expected_revision):
        if type(local_allowed) is not bool or type(nonlocal_allowed) is not bool:
            raise MobileChannelError("mobile.channels.permission_invalid")
        with self._authorized():
            with self.database.transaction() as db:
                state = self._state(db)
                self._revision(state, expected_revision)
                # The old command remains a CAS-compatible no-op for off requests.
                local_allowed = nonlocal_allowed = True
                changed = not state["local_allowed"] or not state["nonlocal_allowed"]
                revision = state["revision"] + int(changed)
                db.execute("UPDATE mobile_channel_state SET revision=?,local_allowed=?,nonlocal_allowed=? WHERE singleton=1",
                           (revision, int(local_allowed), int(nonlocal_allowed)))
            self._route_revision += int(changed)
            return {"catalog_revision": revision, "changed": changed, "model_permissions": {"local_allowed": local_allowed, "nonlocal_allowed": nonlocal_allowed}}

    def _credential_row(self, db, reference):
        for identifier, (draft, generation) in self._rows(db).items():
            if channel_credential_ref(identifier) == reference and draft.auth_kind == "bearer":
                return identifier, draft, generation
        raise CredentialNotConfigured("Shared mobile credential is unavailable")

    def _credential_projection(self, reference):
        with self._authorized(), self.database.transaction(write=False) as db:
            identifier, _, generation = self._credential_row(db, reference)
            return CredentialProjection(credential_ref=reference, credential_present=self._present(identifier, generation), generation=generation)

    def _resolve_credential(self, reference, expected_generation):
        with self._authorized(), self.database.transaction(write=False) as db:
            identifier, draft, generation = self._credential_row(db, reference)
            if type(expected_generation) is not int or generation != expected_generation or self._availability(draft, generation, self._state(db)) is not None:
                raise CredentialNotConfigured("Shared mobile credential generation is unavailable")
            return self._secrets[identifier][1]

    def _dispatch_check(self, identifier, generation):
        with self._authorized(), self.database.transaction(write=False) as db:
            row = self._rows(db).get(identifier)
            if row is None or row[1] != generation or self._availability(row[0], row[1], self._state(db)) is not None:
                raise CredentialNotConfigured("Shared mobile channel admission is unavailable")

    def _dispatch_builtin_speech(self):
        with self._authorized(), self.database.transaction(write=False) as db:
            if not self._state(db)["local_allowed"]:
                raise MobileChannelError("mobile.channels.local_permission_required")
        return True

    def workbench_version(self):
        # In an independent catalog, the parent binding is part of the route.
        with self._authorized(), self.database.transaction(write=False) as db:
            return self._state(db)["revision"], 0

    def runtime_projection(self, *, allow_unconfigured=False):
        with self._authorized(), self.database.transaction(write=False) as db:
            state, bindings, rows = self._state(db), self._bindings(db), self._rows(db)
            selected = (bindings["beichen"]["primary_chat"], bindings["workbench"]["parent"])
            usable = {}
            errors = {}
            for owner, item in zip(("beichen", "workbench"), selected):
                if item is None:
                    errors[owner] = "mobile.channels." + ("beichen_primary_binding_required" if owner == "beichen" else "workbench_parent_binding_required")
                    usable[owner] = None
                    continue
                row = rows.get(item["channel_id"])
                if row is None or self._availability(row[0], row[1], state) is not None:
                    errors[owner] = "mobile.channels." + owner + "_selected_route_unavailable"
                    usable[owner] = None
                    continue
                self._validate_binding(owner, "primary_chat" if owner == "beichen" else "parent", row[0], item["model_id"])
                usable[owner] = deepcopy(item)
                errors[owner] = None
            if not allow_unconfigured and not any(usable.values()):
                raise MobileChannelError("mobile.channels.primary_binding_required" if all(item is None for item in selected)
                                         else "mobile.channels.selected_route_unavailable")
            core_rows, workbench_rows, checks = [], [], {}
            selected_channels = {binding["channel_id"] for roles in bindings.values()
                                 for binding in roles.values() if binding is not None}
            for identifier, (draft, generation) in rows.items():
                if self._availability(draft, generation, state) is not None:
                    if identifier in selected_channels:
                        # Keep real selected-route metadata, never its authority or secret.
                        core = _core_definition(draft)
                        core.update(enabled=False, api_key="")
                        if self.owner == "beichen":
                            core_rows.append(core)
                            checks[identifier] = lambda name=identifier, version=generation: self.credentials.authorize_channel(name, expected_generation=version)
                    continue
                secret = self._secrets[identifier][1].get_secret_value() if draft.auth_kind == "bearer" else ""
                core = _core_definition(draft)
                core["api_key"] = secret
                # An old durable personality selection must not activate chat
                # when the current catalog has no usable primary selection.
                if usable["beichen"] is None and draft.channel_role in {"chat", "vision"}:
                    core["enabled"] = False
                if self.owner == "beichen":
                    core_rows.append(core)
                    checks[identifier] = lambda name=identifier, version=generation: self.credentials.authorize_channel(name, expected_generation=version)
                if self.owner == "workbench" and draft.channel_role == "chat":
                    workbench = draft.model_dump(mode="json")
                    workbench["models"] = [model for model in workbench["models"] if "chat" in model["operations"]]
                    if workbench["models"]:
                        workbench["api_key"] = secret
                        workbench_rows.append(workbench)
            if self.owner == "beichen":
                core_rows.append(builtin_speech_channel())
                checks[BUILTIN_SPEECH_CHANNEL_ID] = self._dispatch_builtin_speech
            projection = MobileRuntimeProjection(state["revision"], CoreChannelsConfig(channels=core_rows),
                WorkbenchChannelsConfig(channels=workbench_rows), self.credentials, checks,
                usable["beichen"], None if usable["workbench"] is None else
                _model_option_ref(usable["workbench"]["channel_id"], usable["workbench"]["model_id"]),
                deepcopy(bindings), errors, self.owner,
                {identifier: (channel_credential_ref(identifier), generation)
                    for identifier, (draft, generation) in rows.items()
                    if draft.auth_kind == "bearer" and self._availability(draft, generation, state) is None},
                {identifier: self._secrets[identifier][1]
                    for identifier, (draft, generation) in rows.items()
                    if draft.auth_kind == "bearer" and self._availability(draft, generation, state) is None},
                frozenset(identifier for identifier, (draft, generation) in rows.items()
                    if self._availability(draft, generation, state) is None),
                workbench_version=(state["revision"], 0) if self.owner == "workbench" else None)
            for identifier, (_, generation) in rows.items():
                if identifier in checks:
                    checks[identifier] = lambda name=identifier, version=generation, view=projection: self._dispatch_projection(view, name, version)
            if BUILTIN_SPEECH_CHANNEL_ID in checks:
                checks[BUILTIN_SPEECH_CHANNEL_ID] = lambda view=projection: self._dispatch_projection(view, BUILTIN_SPEECH_CHANNEL_ID, 0)
            return projection

    def _dispatch_projection(self, projection, identifier, generation):
        with self._authorized():
            if projection._bound_once:
                binding = self.credentials._runtime_binding
                if binding is None or binding[1] is not projection or binding[2]() is not True:
                    raise CredentialNotConfigured("Mobile runtime projection is no longer current")
                if identifier == BUILTIN_SPEECH_CHANNEL_ID:
                    return self._dispatch_builtin_speech()
                return self.credentials.authorize_channel(identifier, expected_generation=generation)
            if identifier == BUILTIN_SPEECH_CHANNEL_ID:
                return self._dispatch_builtin_speech()
            self._dispatch_check(identifier, generation)
            return True

    @contextmanager
    def bind_runtime_projection(self, projection, *, runtime_owner, active_check):
        """Bind only this owner's current in-memory projection, never key history."""
        with self._authorized(), self.database.transaction(write=False) as db:
            if (type(projection) is not MobileRuntimeProjection or projection.owner != self.owner
                    or projection.credentials is not self.credentials or not callable(active_check)):
                raise MobileChannelError("mobile.channels.runtime_projection_invalid")
            self._revision(self._state(db), projection.catalog_revision)
            previous = self.credentials._runtime_binding
            if previous is not None and previous[0] is not runtime_owner:
                raise MobileChannelError("mobile.channels.runtime_owner_conflict")
            installed = (runtime_owner, projection, active_check)
            self.credentials._runtime_binding = installed
            retired = self.credentials._runtime_retired
            self.credentials._runtime_retired = False
            projection._bound_once = True
        # Provider generation changes may join their original workers. Never
        # hold the native identity or catalog transaction over that operation.
        try:
            yield
        except BaseException:
            with self._lock:
                if self.credentials._runtime_binding is installed:
                    self.credentials._runtime_binding = previous
                    self.credentials._runtime_retired = retired
            raise
        else:
            with self._lock:
                if previous is not None and previous[1] is not projection:
                    previous[1]._credential_values.clear()

    def release_runtime_projection(self, runtime_owner):
        with self._lock:
            binding = self.credentials._runtime_binding
            if binding is not None and binding[0] is runtime_owner:
                binding[1]._credential_values.clear()
                self.credentials._runtime_binding = None
                self.credentials._runtime_retired = True

    def frozen_runtime_snapshot(self, projection):
        """Frozen route truth with the original live identity/outbound permission."""
        with self._authorized(), self.database.transaction(write=False) as db:
            binding = self.credentials._runtime_binding
            if binding is None or binding[1] is not projection or binding[2]() is not True:
                raise MobileChannelError("mobile.channels.runtime_projection_unavailable")
            state = self._state(db)
            return {"bindings": {self.owner: deepcopy(projection.bindings[self.owner])},
                "model_permissions": {"local_allowed": bool(state["local_allowed"]),
                    "nonlocal_allowed": bool(state["nonlocal_allowed"])},
                "channels": [{"channel": channel.model_dump(mode="json", exclude={"api_key"}),
                    "available": channel.enabled and bool(state["nonlocal_allowed"])}
                    for channel in projection.core_channels.channels
                    if channel.channel_id != BUILTIN_SPEECH_CHANNEL_ID]}

    def credential_bindings(self, channels):
        with self._authorized(), self.database.transaction(write=False) as db:
            rows = self._rows(db)
            return {item.channel_id: (channel_credential_ref(item.channel_id), rows[item.channel_id][1])
                    for item in channels.channels if item.auth_kind == "bearer"}

    def import_legacy_configuration(self, config, *, expected_revision):
        """Trusted host migration of the existing approved debug configuration."""
        if self.owner != "beichen":
            raise MobileChannelError("mobile.channels.legacy_import_owner_invalid")
        if not isinstance(config, dict) or config.get("adapter", "openai") != "openai":
            raise MobileChannelError("mobile.channels.legacy_configuration_invalid")
        with self._authorized(), self.database.transaction(write=False) as db:
            self._revision(self._state(db), expected_revision)
            if (self._rows(db) or db.execute("SELECT 1 FROM mobile_channel_bindings").fetchone()
                    or db.execute("SELECT 1 FROM mobile_channel_receipts").fetchone()
                    or db.execute("SELECT 1 FROM mobile_channel_receipt_tombstones").fetchone()):
                raise MobileChannelError("mobile.channels.legacy_import_not_empty")
        models = [{"model_id": "primary", "provider_model": config.get("model_id", ""),
                   "operations": ["chat"], "capabilities": ["tool_calling"]}]
        workbench_model = config.get("workbench_model_id") or config.get("model_id", "")
        selected_workbench = "primary"
        if workbench_model != config.get("model_id"):
            selected_workbench = "workbench_parent"
            models.append({**models[0], "model_id": selected_workbench, "provider_model": workbench_model})
        payload = {"schema_version": "2.0", "operation": "llm.management.providers.apply",
            "caller_idempotency_key": "android-legacy-import", "expected_revision": expected_revision,
            "mutation": {"mutation_kind": "put_channel", "channel": {
                "channel_id": "android_primary", "provider_id": "openai", "adapter": "openai",
                "enabled": True, "base_url": config.get("base_url", ""), "auth_kind": "bearer", "models": models},
                "credential_action": "set", "expected_credential_generation": 0, "credential_value": config.get("api_key", "")}}
        try:
            request = ProviderCatalogApplyRequest.model_validate_json(_request_json(payload))
        except ValidationError as error:
            raise MobileChannelError(provider_request_error_code(error)) from None
        draft = self._validate_definition(request.mutation.channel)
        secret = self._validate_secret(request.mutation.credential_value)
        self._validate_binding("beichen", "primary_chat", draft, "primary")
        with self._authorized():
            with self.database.transaction() as db:
                state = self._state(db)
                self._revision(state, expected_revision)
                if (self._rows(db) or db.execute("SELECT 1 FROM mobile_channel_bindings").fetchone()
                        or db.execute("SELECT 1 FROM mobile_channel_receipts").fetchone()
                        or db.execute("SELECT 1 FROM mobile_channel_receipt_tombstones").fetchone()):
                    raise MobileChannelError("mobile.channels.legacy_import_not_empty")
                # Legacy channels belong to Beichen; no WB copy.
                db.execute("INSERT INTO mobile_channels VALUES(?,?,1)",
                           (draft.channel_id, _json(draft.model_dump(mode="json"))))
                db.execute("INSERT INTO mobile_channel_bindings VALUES(?,?,?,?)",
                           ("beichen", "primary_chat", draft.channel_id, "primary"))
                db.execute("UPDATE mobile_channel_state SET revision=?,local_allowed=1,nonlocal_allowed=1 WHERE singleton=1",
                           (state["revision"] + 3,))
                receipt = {"catalog_revision": state["revision"] + 1, "channel_id": draft.channel_id,
                           "credential_generation": 1, "changed": True, "replayed": False}
                db.execute("INSERT INTO mobile_channel_receipts VALUES(?,?,?,1)", (
                    request.caller_idempotency_key, provider_catalog_request_sha256(request), _json(receipt)))
            self._secrets[draft.channel_id] = (1, secret)
            self._receipt_secrets[request.caller_idempotency_key] = secret
            self._route_revision += 1
            with self.database.transaction(write=False) as db:
                return self._snapshot(db)

    def close(self):
        with self._lock:
            if not self._closed:
                self._closed = True
                self.call_queue.close()
                binding = self.credentials._runtime_binding
                if binding is not None:
                    binding[1]._credential_values.clear()
                    self.credentials._runtime_binding = None
                self._secrets.clear()
                self._receipt_secrets.clear()
                self.database.close()
