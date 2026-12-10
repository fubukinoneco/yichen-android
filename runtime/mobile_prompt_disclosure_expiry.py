"""Recover an Android prompt whose optional D2 expires during D3 binding."""
from contextvars import ContextVar
from datetime import timedelta
from functools import wraps

from core.beichen_hub.capabilities import disclosure_repository as disclosures
from core.beichen_hub.errors import HUB_CAPABILITY_CATALOG_STALE, HubRuntimeError


_INACTIVE_D2 = ("beichen.capability_disclosure_stale", "The D2 receipt is not active.")


class _ExpiredWhileBinding(Exception):
    pass


class _Selection:
    def __init__(self, invocation_id):
        self.invocation_id = invocation_id
        self.query = None
        self.receipts = ()


class _PromptDisclosures:
    """Adapt only this prompt manager; execution still uses the original store."""

    def __init__(self, repository):
        self._repository = repository
        self.selection = ContextVar("android_prompt_d3_selection", default=None)

    def __getattr__(self, name):
        return getattr(self._repository, name)

    def list_eligible_definition_receipts(self, **kwargs):
        receipts = self._repository.list_eligible_definition_receipts(**kwargs)
        selection = self.selection.get()
        if selection is not None:
            selection.query = kwargs
            selection.receipts = receipts
        return receipts

    def issue_invocation_grant(self, *, receipt_id, invocation_id, **kwargs):
        try:
            return self._repository.issue_invocation_grant(
                receipt_id=receipt_id, invocation_id=invocation_id, **kwargs)
        except HubRuntimeError as error:
            selection = self.selection.get()
            if (selection is None or selection.query is None
                    or selection.invocation_id != invocation_id
                    or (error.code, error.message) != _INACTIVE_D2
                    or kwargs.get("invocation_projection") is not None):
                raise
            receipt = next((item for item in selection.receipts if item.receipt_id == receipt_id), None)
            if receipt is None or receipt.expires_at > disclosures.utc_now():
                raise
            # Recheck the exact receipt just before its deadline to distinguish
            # ordinary expiry from concurrent invalidation. This query never
            # authorizes a call; the binder retries with a fresh, current view.
            before_expiry = {**selection.query, "now": receipt.expires_at - timedelta(microseconds=1)}
            if receipt not in self._repository.list_eligible_definition_receipts(**before_expiry):
                raise
            raise _ExpiredWhileBinding from error


def install_prompt_disclosure_expiry(manager):
    original = getattr(manager, "_bind_d3_provider_tools", None)
    repository = getattr(manager, "disclosure_repository", None)
    if (not callable(original) or getattr(original, "android_d2_expiry", False)
            or not isinstance(repository, disclosures.CapabilityDisclosureRepository)):
        return
    adapter = _PromptDisclosures(repository)

    def check_catalog(catalog, work_mode, control_mode):
        current = manager.tool_navigation_provider.snapshot(work_mode, control_mode)
        if (current.generation, current.catalog_hash) != (catalog.generation, catalog.catalog_hash):
            raise HubRuntimeError(HUB_CAPABILITY_CATALOG_STALE,
                "The capability catalog changed during prompt assembly. No model call was submitted.")

    @wraps(original)
    def bind(**kwargs):
        if not kwargs["enabled"] or kwargs["model_binding"] is None:
            return original(**kwargs)
        scope = (kwargs["catalog"], kwargs["work_mode"], kwargs["control_mode"])
        for attempt in range(2):
            token = adapter.selection.set(_Selection(kwargs["invocation_id"]))
            try:
                projected = original(**kwargs)
            except _ExpiredWhileBinding:
                check_catalog(*scope)
            else:
                if attempt:
                    check_catalog(*scope)
                return projected
            finally:
                adapter.selection.reset(token)
        # Two independent expiry crossings are safe without optional tools.
        # Keep the ordinary discovery tools and any prerequisite-bound tools.
        return kwargs["catalog"]

    bind.android_d2_expiry = True
    manager._disclosure_repository = adapter
    manager._bind_d3_provider_tools = bind
