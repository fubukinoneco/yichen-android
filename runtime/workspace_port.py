"""Outbound-only integration boundary; no unauthenticated wire-to-agent shortcut."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol


class VerifiedWorkspaceSession(Protocol):
    """Implementations own existing TLS, identity, session and wire validation."""

    @property
    def workspace_id(self) -> str: ...

    def request(self, wire_request: Mapping[str, Any]) -> Mapping[str, Any]: ...

    def close(self) -> None: ...


class WorkspaceJoinPort(Protocol):
    def join(self, invitation: str) -> VerifiedWorkspaceSession: ...


class UnavailableWorkspaceJoinPort:
    def join(self, invitation: str) -> VerifiedWorkspaceSession:
        del invitation
        raise NotImplementedError("Workspace identity/TLS integration is not implemented in this prototype.")
