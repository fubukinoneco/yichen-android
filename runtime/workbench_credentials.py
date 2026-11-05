"""Read-only projection of the current shared Android channel credential owner."""

from __future__ import annotations

from collections.abc import Callable

from pydantic import SecretStr

from workbench_bootstrap import bootstrap_workbench

bootstrap_workbench()

from core.yichen_llm_workbench.v2.credential_store import (
    CredentialNotConfigured, CredentialProjection, channel_credential_ref,
)


class SharedChannelCredentialAdapter:
    """A trusted constructor binding; no secret copy, writer or JSON mutation.

    Workbench's canonical ref is a projection of the same shared channel, not
    another credential. The owning host checks its active session and resolves
    the actual source ref on every read. Generation is frozen by that host's
    configuration lifetime; reconfiguration closes and recreates both runtimes.
    """

    def __init__(self, *, channel_id: str, source_ref: str, generation: int,
                 active_check: Callable[[], bool], secret_resolver: Callable[[str], str | SecretStr]):
        if not callable(active_check) or not callable(secret_resolver):
            raise TypeError("Shared credentials require trusted owner callbacks")
        if type(generation) is not int or generation < 1 or not source_ref:
            raise ValueError("Shared credential binding is invalid")
        self.channel_id = channel_id
        self.source_ref = source_ref
        self.generation = generation
        self.credential_ref = channel_credential_ref(channel_id)
        self._active_check = active_check
        self._secret_resolver = secret_resolver

    @property
    def credential_bindings(self):
        return {self.channel_id: (self.credential_ref, self.generation)}

    def _resolve(self, credential_ref, expected_generation):
        if (credential_ref != self.credential_ref or type(expected_generation) is not int
                or expected_generation != self.generation or self._active_check() is not True):
            raise CredentialNotConfigured("Shared channel credential owner is unavailable")
        secret = self._secret_resolver(self.source_ref)
        secret = secret if isinstance(secret, SecretStr) else SecretStr(secret)
        if not secret.get_secret_value() or self._active_check() is not True:
            raise CredentialNotConfigured("Shared channel credential is unavailable")
        return secret

    def describe_ref(self, credential_ref):
        self._resolve(credential_ref, self.generation)
        return CredentialProjection(credential_ref=self.credential_ref,
                                    credential_present=True, generation=self.generation)

    def resolve_for_provider(self, credential_ref, *, expected_generation):
        return self._resolve(credential_ref, expected_generation)

