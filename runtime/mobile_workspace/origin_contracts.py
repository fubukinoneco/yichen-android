"""Inert PDI v3 wire data and consistency checks, never native authority.

Parsing a creator-shaped origin does not authenticate its creator. Callers must
obtain native authority separately and reload the original issued delivery.
"""
from __future__ import annotations

import hashlib
from typing import Annotated, Literal

from pydantic import AfterValidator, ConfigDict, Field, StringConstraints, TypeAdapter, field_validator, model_validator

from .contracts import _Envelope, canonical, fail, identifier


PDI_CLIENT_VERSION_V2 = "yichen.pdi.client.v2"
PDI_CLIENT_VERSION_V3 = "yichen.pdi.client.v3"
PDI_CLIENT_CAPABILITIES_V2 = (
    "pdi.client_only.v1", "pdi.conversation.v1", "pdi.directory.v1", "pdi.presence.v1",
    "pdi.profile.v1", "pdi.receipt.v1", "pdi.standard_message.v1",
)
PDI_CLIENT_CAPABILITIES_V3 = (
    "pdi.client_only.v1", "pdi.conversation.v1", "pdi.directory.v1", "pdi.pixel_ai_appearance.v1",
    "pdi.presence.v1", "pdi.profile.v1", "pdi.receipt.v1", "pdi.server_origin.v1", "pdi.standard_message.v1",
)


def validate_pdi_client_contract(client_version, capabilities):
    """Check the exact ordered pair, without negotiating or advertising it."""
    expected = {
        PDI_CLIENT_VERSION_V2: PDI_CLIENT_CAPABILITIES_V2,
        PDI_CLIENT_VERSION_V3: PDI_CLIENT_CAPABILITIES_V3,
    }.get(client_version) if type(client_version) is str else None
    if (expected is None or type(capabilities) not in (list, tuple)
            or any(type(value) is not str for value in capabilities)
            or tuple(capabilities) != expected):
        fail("client_contract_invalid")
    return expected


def _unicode(value):
    if any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ValueError("unpaired Unicode surrogate")
    return value


def _canonical_scalars(value):
    if value is None or type(value) is bool:
        return
    if type(value) is str:
        _unicode(value)
    elif type(value) is int:
        if not -(1 << 63) <= value < (1 << 64):
            raise ValueError("integer outside serde_json range")
    elif type(value) in (list, tuple):
        for item in value:
            _canonical_scalars(item)
    elif type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise ValueError("JSON keys must be strings")
            _unicode(key)
            _canonical_scalars(item)
    elif not isinstance(value, _WireEnvelope):
        raise ValueError("expected integer JSON scalars")


def _source_identifier(value):
    return identifier(_unicode(value))


Hex32 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$", min_length=32, max_length=32)]
Hex64 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64)]
SourceWorkspaceId = Annotated[str, AfterValidator(_source_identifier)]
DisplayName = Annotated[str, Field(min_length=1, max_length=256), AfterValidator(_source_identifier)]


class _WireEnvelope(_Envelope):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, revalidate_instances="always")

    @model_validator(mode="before")
    @classmethod
    def canonical_scalars(cls, value):
        _canonical_scalars(value)
        return value

    @field_validator("version", mode="before", check_fields=False)
    @classmethod
    def integer_version(cls, value):
        if type(value) is not int:
            raise ValueError("version must be an integer")
        return value


class SoftwareSourceRefV1(_WireEnvelope):
    person_id: Hex64
    device_id: Hex32
    source_workspace_id: SourceWorkspaceId
    software_id: Literal["beichen"]


class NativePrincipalBindingV1(_WireEnvelope):
    person_id: Hex64
    device_id: Hex32
    source_workspace_id: SourceWorkspaceId
    native_principal_id: Hex64

    @model_validator(mode="after")
    def principal_formula(self):
        expected = hashlib.sha256(b"yichen.native-device-principal.v1\0"
            + self.person_id.encode("utf-8") + b"\0" + self.device_id.encode("utf-8")).hexdigest()
        if self.native_principal_id != expected:
            raise ValueError("native principal formula mismatch")
        return self


class PersonalOriginV1(_WireEnvelope):
    version: Literal[1]
    kind: Literal["personal"]
    workspace_id: SourceWorkspaceId
    actor_ref: Hex32
    native_author: NativePrincipalBindingV1 | None
    source_ref: SoftwareSourceRefV1 | None

    @model_validator(mode="after")
    def author_branch(self):
        if (self.native_author is None) == (self.source_ref is None):
            raise ValueError("Personal origin requires exactly one native or software author")
        return self


class ServerOriginV1(_WireEnvelope):
    version: Literal[1]
    kind: Literal["server"]
    server_id: Hex32
    workspace_id: Hex32
    actor_ref: Hex32
    verified_native_owner: NativePrincipalBindingV1 | None
    source_ref: SoftwareSourceRefV1 | None

    @model_validator(mode="after")
    def author_branch(self):
        if self.verified_native_owner is not None and self.source_ref is not None:
            raise ValueError("Server origin cannot combine human proof and software author")
        return self


PdiOriginV1 = Annotated[PersonalOriginV1 | ServerOriginV1, Field(discriminator="kind")]
_ORIGIN = TypeAdapter(PdiOriginV1)


class PersonalRelayScopeV1(_WireEnvelope):
    kind: Literal["personal"]
    workspace_id: SourceWorkspaceId


class ServerRelayScopeV1(_WireEnvelope):
    kind: Literal["server"]
    server_id: Hex32
    workspace_id: Hex32


PdiRelayScopeV1 = Annotated[PersonalRelayScopeV1 | ServerRelayScopeV1, Field(discriminator="kind")]


class PdiRelayActorV3(_WireEnvelope):
    kind: Literal["user", "bot"]
    account_id: Hex32 | Hex64
    display_name: DisplayName


class PdiRelayConversationV3(_WireEnvelope):
    id: Hex32
    kind: Literal["direct", "group"]


def _validate_actor_origin(kind, account_id, origin):
    native = origin.native_author if isinstance(origin, PersonalOriginV1) else origin.verified_native_owner
    if kind == "bot":
        if native is not None or origin.source_ref is None or len(account_id) != 32:
            raise ValueError("BOT requires a software source and account32, never a human proof")
    elif origin.source_ref is not None:
        raise ValueError("USER cannot carry a software source")
    elif native is not None:
        if account_id != native.person_id:
            raise ValueError("v3 USER account does not match its verified formal person")
    elif isinstance(origin, PersonalOriginV1) or account_id != origin.actor_ref:
        raise ValueError("USER requires its original native or Server member account")


class PdiRelayEventV3(_WireEnvelope):
    event_id: Hex32
    actor: PdiRelayActorV3
    conversation: PdiRelayConversationV3
    text: str = Field(min_length=1)
    timestamp_ms: int = Field(gt=0, lt=253402300800000)
    origin: PdiOriginV1

    @field_validator("text")
    @classmethod
    def bounded_text(cls, value):
        if (not value.strip() or len(value.encode("utf-16-le")) // 2 > 4000
                or len(value.encode("utf-8")) > 16000):
            raise ValueError("event text exceeds original bounds")
        return value

    @model_validator(mode="after")
    def origin_account_consistency(self):
        _validate_actor_origin(self.actor.kind, self.actor.account_id, self.origin)
        # Native records, not actor/workspace equality, prove the Server creator.
        return self


def canonical_event_json(event: PdiRelayEventV3) -> str:
    event = PdiRelayEventV3.model_validate(event)
    return canonical(event.model_dump(mode="json"))


def event_sha256(event: PdiRelayEventV3) -> str:
    return hashlib.sha256(canonical_event_json(event).encode("utf-8")).hexdigest()


def origin_sha256(origin: PdiOriginV1) -> str:
    origin = _ORIGIN.validate_python(origin)
    return hashlib.sha256(canonical(origin.model_dump(mode="json")).encode("utf-8")).hexdigest()


def scope_from_origin(origin: PdiOriginV1) -> PdiRelayScopeV1:
    origin = _ORIGIN.validate_python(origin)
    if isinstance(origin, ServerOriginV1):
        return ServerRelayScopeV1(kind="server", server_id=origin.server_id, workspace_id=origin.workspace_id)
    return PersonalRelayScopeV1(kind="personal", workspace_id=origin.workspace_id)


class PdiDeliveryRefV1(_WireEnvelope):
    scope: PdiRelayScopeV1
    recipient_actor_ref: Hex32
    target_source_ref: SoftwareSourceRefV1
    event_id: Hex32
    event_sha256: Hex64
    origin_sha256: Hex64


def _validate_event_delivery(event, delivery):
    if delivery.scope != scope_from_origin(event.origin):
        raise ValueError("delivery scope differs from event origin")
    if delivery.event_id != event.event_id:
        raise ValueError("delivery event differs from event")
    if delivery.event_sha256 != event_sha256(event) or delivery.origin_sha256 != origin_sha256(event.origin):
        raise ValueError("delivery digest differs from the frozen event or origin")


class PdiIssuedEventSourceV3(_WireEnvelope):
    event: PdiRelayEventV3
    delivery: PdiDeliveryRefV1
    directory_revision: str

    @model_validator(mode="after")
    def issued_consistency(self):
        _validate_event_delivery(self.event, self.delivery)
        return self


def validate_issued_event_source(source: PdiIssuedEventSourceV3, *, expected_scope: PdiRelayScopeV1,
        expected_recipient_actor_ref: str, expected_target_source_ref: SoftwareSourceRefV1,
        expected_directory_revision: str) -> None:
    """Compare supplied expectations, not authenticate them or authorize a scope."""
    source = PdiIssuedEventSourceV3.model_validate(source)
    if source.delivery.scope != expected_scope:
        fail("delivery_scope_mismatch")
    if source.delivery.recipient_actor_ref != expected_recipient_actor_ref:
        fail("delivery_recipient_mismatch")
    if source.delivery.target_source_ref != expected_target_source_ref:
        fail("delivery_target_mismatch")
    if source.directory_revision != expected_directory_revision:
        fail("directory_revision_mismatch")


def validate_delivery_reference(delivery: PdiDeliveryRefV1, *, issued: PdiIssuedEventSourceV3,
        expected_scope: PdiRelayScopeV1, expected_recipient_actor_ref: str,
        expected_target_source_ref: SoftwareSourceRefV1, expected_directory_revision: str) -> None:
    """Compare a reference to the caller-reloaded original issued snapshot."""
    issued = PdiIssuedEventSourceV3.model_validate(issued)
    validate_issued_event_source(issued, expected_scope=expected_scope,
        expected_recipient_actor_ref=expected_recipient_actor_ref,
        expected_target_source_ref=expected_target_source_ref, expected_directory_revision=expected_directory_revision)
    if PdiDeliveryRefV1.model_validate(delivery) != issued.delivery:
        fail("delivery_reference_mismatch")


class PdiRelayCursorV1(_WireEnvelope):
    version: Literal[1]
    scope: PdiRelayScopeV1
    after_sequence: Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]*)$")]


class PdiPullRequestV3(_WireEnvelope):
    scope: PdiRelayScopeV1
    cursor: PdiRelayCursorV1 | None
    limit: int = Field(ge=1, le=40)

    @model_validator(mode="after")
    def cursor_scope(self):
        if self.cursor is not None and self.cursor.scope != self.scope:
            raise ValueError("cursor scope differs from pull scope")
        return self


def _wire_array(value):
    if type(value) not in (list, tuple):
        raise ValueError("expected a JSON array")
    return tuple(value)


def _unique_deliveries(deliveries):
    keys = [(item.scope, item.recipient_actor_ref, item.event_id) for item in deliveries]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate original delivery key")
    return deliveries


class PdiPullResponseV3(_WireEnvelope):
    events: Annotated[tuple[PdiIssuedEventSourceV3, ...], Field(max_length=40)]
    next_cursor: PdiRelayCursorV1 | None

    _freeze_events = field_validator("events", mode="before")(_wire_array)

    @model_validator(mode="after")
    def single_scoped_batch(self):
        deliveries = tuple(item.delivery for item in self.events)
        _unique_deliveries(deliveries)
        scopes = {item.scope for item in deliveries}
        if len(scopes) > 1 or (self.next_cursor is not None and scopes and self.next_cursor.scope not in scopes):
            raise ValueError("pull response mixes scopes or cursor scope")
        return self


def validate_pull_response(response: PdiPullResponseV3, *, request: PdiPullRequestV3,
        expected_recipient_actor_ref: str, expected_target_source_ref: SoftwareSourceRefV1) -> None:
    """Check request/source fences; an advisory cursor never proves an ACK."""
    request = PdiPullRequestV3.model_validate(request)
    response = PdiPullResponseV3.model_validate(response)
    if len(response.events) > request.limit:
        fail("pull_limit_mismatch")
    if response.next_cursor is not None and response.next_cursor.scope != request.scope:
        fail("delivery_scope_mismatch")
    for source in response.events:
        if source.delivery.scope != request.scope:
            fail("delivery_scope_mismatch")
        if source.delivery.recipient_actor_ref != expected_recipient_actor_ref:
            fail("delivery_recipient_mismatch")
        if source.delivery.target_source_ref != expected_target_source_ref:
            fail("delivery_target_mismatch")


class PdiEventSourceRequestV3(_WireEnvelope):
    delivery: PdiDeliveryRefV1


class PdiAckRequestV3(_WireEnvelope):
    deliveries: Annotated[tuple[PdiDeliveryRefV1, ...], Field(min_length=1, max_length=40)]

    _freeze_deliveries = field_validator("deliveries", mode="before")(_wire_array)
    _distinct_deliveries = field_validator("deliveries")(_unique_deliveries)


class PdiAckResponseV3(_WireEnvelope):
    acknowledged_deliveries: Annotated[tuple[PdiDeliveryRefV1, ...], Field(max_length=40)]

    _freeze_deliveries = field_validator("acknowledged_deliveries", mode="before")(_wire_array)
    _distinct_deliveries = field_validator("acknowledged_deliveries")(_unique_deliveries)


def validate_acknowledged_subset(request: PdiAckRequestV3, response: PdiAckResponseV3) -> None:
    """Subset consistency alone does not prove durable native source admission."""
    request = PdiAckRequestV3.model_validate(request)
    response = PdiAckResponseV3.model_validate(response)
    if not set(response.acknowledged_deliveries) <= set(request.deliveries):
        fail("acknowledged_delivery_mismatch")


class HostSourceRefV1(_WireEnvelope):
    person_id: Hex64
    device_id: Hex32
    source_workspace_id: SourceWorkspaceId


def _framework_namespace(workspace_id, host_source_ref, origin):
    if workspace_id != origin.workspace_id:
        raise ValueError("Framework workspace differs from origin namespace")
    if isinstance(origin, PersonalOriginV1) and workspace_id != host_source_ref.source_workspace_id:
        raise ValueError("Personal wire workspace differs from its carrying Host")


class FrameworkPdiMessageV2(_WireEnvelope):
    route_version: Literal["pdi.desktop.v2"]
    workspace_id: SourceWorkspaceId
    host_source_ref: HostSourceRefV1
    account_id: Hex32 | Hex64
    account_name: DisplayName
    actor_kind: Literal["user", "bot"]
    conversation_id: Hex32
    conversation_kind: Literal["direct", "group"]
    event_id: Hex32
    text: str = Field(min_length=1)
    timestamp_ms: int = Field(gt=0, lt=253402300800000)
    origin: PdiOriginV1
    delivery: PdiDeliveryRefV1

    def event_data(self) -> PdiRelayEventV3:
        """Copy this frozen envelope's event data, not create issued authority."""
        return PdiRelayEventV3(event_id=self.event_id,
            actor={"kind": self.actor_kind, "account_id": self.account_id, "display_name": self.account_name},
            conversation={"id": self.conversation_id, "kind": self.conversation_kind},
            text=self.text, timestamp_ms=self.timestamp_ms, origin=self.origin)

    @model_validator(mode="after")
    def original_event_consistency(self):
        _framework_namespace(self.workspace_id, self.host_source_ref, self.origin)
        _validate_event_delivery(self.event_data(), self.delivery)
        return self


class FrameworkPdiFrozenRouteV2(_WireEnvelope):
    route_version: Literal["pdi.desktop.v2"]
    workspace_id: SourceWorkspaceId
    host_source_ref: HostSourceRefV1
    account_id: Hex32 | Hex64
    actor_kind: Literal["user", "bot"]
    conversation_id: Hex32
    conversation_kind: Literal["direct", "group"]
    event_id: Hex32
    origin: PdiOriginV1
    delivery: PdiDeliveryRefV1
    event_sha256: Hex64

    @model_validator(mode="after")
    def route_identity_consistency(self):
        _framework_namespace(self.workspace_id, self.host_source_ref, self.origin)
        _validate_actor_origin(self.actor_kind, self.account_id, self.origin)
        if self.delivery.scope != scope_from_origin(self.origin) or self.delivery.event_id != self.event_id:
            raise ValueError("route differs from delivery scope or event")
        if self.delivery.origin_sha256 != origin_sha256(self.origin):
            raise ValueError("route origin digest mismatch")
        return self


def framework_message_from_issued(issued: PdiIssuedEventSourceV3, *,
        host_source_ref: HostSourceRefV1) -> FrameworkPdiMessageV2:
    """Project supplied frozen data only; neither argument is native authority."""
    issued = PdiIssuedEventSourceV3.model_validate(issued)
    event = issued.event
    return FrameworkPdiMessageV2(route_version="pdi.desktop.v2", workspace_id=event.origin.workspace_id,
        host_source_ref=HostSourceRefV1.model_validate(host_source_ref), account_id=event.actor.account_id,
        account_name=event.actor.display_name, actor_kind=event.actor.kind,
        conversation_id=event.conversation.id, conversation_kind=event.conversation.kind,
        event_id=event.event_id, text=event.text, timestamp_ms=event.timestamp_ms,
        origin=event.origin, delivery=issued.delivery)


def canonical_framework_message_json(message: FrameworkPdiMessageV2) -> str:
    message = FrameworkPdiMessageV2.model_validate(message)
    return canonical(message.model_dump(mode="json"))


def framework_message_sha256(message: FrameworkPdiMessageV2) -> str:
    return hashlib.sha256(canonical_framework_message_json(message).encode("utf-8")).hexdigest()


def freeze_framework_route(message: FrameworkPdiMessageV2) -> FrameworkPdiFrozenRouteV2:
    message = FrameworkPdiMessageV2.model_validate(message)
    payload = message.model_dump(mode="json")
    route = {key: payload[key] for key in FrameworkPdiFrozenRouteV2.model_fields if key != "event_sha256"}
    route["event_sha256"] = framework_message_sha256(message)
    return FrameworkPdiFrozenRouteV2.model_validate(route)


def canonical_framework_route_json(route: FrameworkPdiFrozenRouteV2) -> str:
    route = FrameworkPdiFrozenRouteV2.model_validate(route)
    return canonical(route.model_dump(mode="json"))


def validate_framework_message(message: FrameworkPdiMessageV2, *, issued: PdiIssuedEventSourceV3,
        expected_host_source_ref: HostSourceRefV1, expected_scope: PdiRelayScopeV1,
        expected_recipient_actor_ref: str, expected_target_source_ref: SoftwareSourceRefV1,
        expected_directory_revision: str) -> None:
    """Compare caller-reloaded source/Host data; native authorization is separate."""
    message = FrameworkPdiMessageV2.model_validate(message)
    issued = PdiIssuedEventSourceV3.model_validate(issued)
    validate_issued_event_source(issued, expected_scope=expected_scope,
        expected_recipient_actor_ref=expected_recipient_actor_ref,
        expected_target_source_ref=expected_target_source_ref, expected_directory_revision=expected_directory_revision)
    if message != framework_message_from_issued(issued, host_source_ref=expected_host_source_ref):
        fail("framework_message_mismatch")


def validate_framework_route(route: FrameworkPdiFrozenRouteV2, *, message: FrameworkPdiMessageV2) -> None:
    """Require the exact frozen message and its complete Framework digest."""
    if FrameworkPdiFrozenRouteV2.model_validate(route) != freeze_framework_route(message):
        fail("framework_route_mismatch")
