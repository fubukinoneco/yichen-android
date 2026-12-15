"""Owner-local search settings. External callers cannot select a provider."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import re
from uuid import uuid4

from mobile_channel_catalog import MobileChannelError


class MobileSearchSettings:
    def __init__(self, catalog):
        if catalog.owner not in {"beichen", "workbench"}:
            raise MobileChannelError("mobile.search.owner_invalid")
        self.catalog = catalog
        # Preserve installed workbench aliases; new Beichen aliases cannot read them.
        scope = catalog.scope.person_id + "\0" + catalog.scope.workspace_id
        if catalog.owner != "workbench":
            scope += "\0" + catalog.owner
        self._prefix = "search." + hashlib.sha256(scope.encode()).hexdigest()[:32] + "."
        with catalog._authorized(), catalog.database.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS mobile_search_settings (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL,
                provider TEXT NOT NULL, vault_ref TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS mobile_search_cleanup (
                vault_ref TEXT PRIMARY KEY)""")
            db.execute("INSERT OR IGNORE INTO mobile_search_settings VALUES(1,1,'so360_html',NULL)")
        self._cleanup()

    def _reference(self, value):
        if value is not None and (not isinstance(value, str) or not value.startswith(self._prefix)
                or re.fullmatch(r"[0-9a-f]{32}", value[len(self._prefix):]) is None):
            raise MobileChannelError("mobile.search.storage_integrity")
        return value

    def _row(self, db):
        row = db.execute("SELECT * FROM mobile_search_settings WHERE singleton=1").fetchone()
        if row is None or row["provider"] not in {"so360_html", "deepseek_search"} or row["revision"] < 1:
            raise MobileChannelError("mobile.search.storage_integrity")
        self._reference(row["vault_ref"])
        return row

    def _cleanup(self):
        catalog = self.catalog
        with catalog._authorized():
            if catalog._vault is None:
                return
            with catalog.database.transaction(write=False) as db:
                active = self._row(db)["vault_ref"]
                refs = [self._reference(row[0]) for row in db.execute("SELECT vault_ref FROM mobile_search_cleanup LIMIT 32")]
            for reference in refs:
                if reference == active:
                    raise MobileChannelError("mobile.search.storage_integrity")
                try:
                    catalog._vault.delete(reference)
                except Exception as error:
                    if getattr(error, "code", None) != 1:
                        continue
                with catalog.database.transaction() as db:
                    db.execute("DELETE FROM mobile_search_cleanup WHERE vault_ref=?", (reference,))

    def _public(self, row):
        return {"owner": self.catalog.owner, "revision": row["revision"], "provider": row["provider"],
                "credential_configured": row["vault_ref"] is not None, "automatic_fallback": False}

    def snapshot(self):
        with self.catalog._authorized(), self.catalog.database.transaction(write=False) as db:
            return self._public(self._row(db))

    def apply(self, payload):
        if (not isinstance(payload, dict) or set(payload) - {"expected_revision", "provider", "credential_action", "api_key"}
                or type(payload.get("expected_revision")) is not int
                or payload.get("provider") not in {"so360_html", "deepseek_search"}
                or payload.get("credential_action", "keep") not in {"keep", "set", "clear"}):
            raise MobileChannelError("mobile.search.arguments_invalid")
        action = payload.get("credential_action", "keep")
        key = payload.get("api_key")
        if action == "set":
            if not isinstance(key, str) or not 1 <= len(key) <= 4096 or any(not 33 <= ord(c) <= 126 for c in key):
                raise MobileChannelError("mobile.search.credential_invalid")
        elif "api_key" in payload:
            raise MobileChannelError("mobile.search.arguments_invalid")
        catalog = self.catalog
        with catalog._authorized():
            self._cleanup()
            with catalog.database.transaction(write=False) as db:
                previous = self._row(db)
                if previous["revision"] != payload["expected_revision"]:
                    raise MobileChannelError("mobile.search.revision_conflict")
                pending = db.execute("SELECT COUNT(*) FROM mobile_search_cleanup").fetchone()[0]
            reference = previous["vault_ref"] if action == "keep" else None
            if action == "set":
                if catalog._vault is None:
                    raise MobileChannelError("mobile.search.credential_vault_unavailable")
                if pending >= 32:
                    raise MobileChannelError("mobile.search.credential_cleanup_pending")
                reference = self._prefix + uuid4().hex
                # Persist cleanup intent before writing the protected secret.
                with catalog.database.transaction() as db:
                    db.execute("INSERT INTO mobile_search_cleanup VALUES(?)", (reference,))
                material = bytearray(key.encode("ascii"))
                try:
                    catalog._vault.store_new(reference, material)
                except Exception:
                    raise MobileChannelError("mobile.search.credential_store_failed") from None
                finally:
                    material[:] = b"\0" * len(material)
            try:
                with catalog.database.transaction() as db:
                    current = self._row(db)
                    if current["revision"] != payload["expected_revision"]:
                        raise MobileChannelError("mobile.search.revision_conflict")
                    if payload["provider"] == "deepseek_search" and reference is None:
                        raise MobileChannelError("mobile.search.credential_required")
                    if current["vault_ref"] is not None and current["vault_ref"] != reference:
                        db.execute("INSERT OR IGNORE INTO mobile_search_cleanup VALUES(?)", (current["vault_ref"],))
                    db.execute("UPDATE mobile_search_settings SET revision=revision+1,provider=?,vault_ref=? WHERE singleton=1",
                               (payload["provider"], reference))
                    if reference is not None:
                        db.execute("DELETE FROM mobile_search_cleanup WHERE vault_ref=?", (reference,))
                    result = self._public(self._row(db))
            finally:
                self._cleanup()
            return {**result, "saved": True}

    @contextmanager
    def _runtime_authorized(self):
        catalog = self.catalog
        with catalog.formal_host.identity.authenticated_operation(), catalog._lock:
            if catalog._closed:
                raise MobileChannelError("mobile.search.owner_closed")
            catalog.formal_host.governance.authorize(catalog.scope, action="workbench.call")
            yield

    def search(self, query, *, limit=5, cancelled=lambda: False, transport=None):
        from core.yichen_llm_workbench.search import WebSearchError
        with self._runtime_authorized(), self.catalog.database.transaction(write=False) as db:
            row = self._row(db)
            revision, provider, reference = row["revision"], row["provider"], row["vault_ref"]
            key = None
            if provider == "deepseek_search":
                material = None
                try:
                    if reference is None or self.catalog._vault is None:
                        raise ValueError("credential unavailable")
                    material = self.catalog._vault.load(reference)
                    if type(material) is not bytearray or not 1 <= len(material) <= 4096:
                        raise ValueError("credential invalid")
                    key = material.decode("ascii")
                except Exception:
                    raise WebSearchError("llm.web_search.credential_unavailable") from None
                finally:
                    if type(material) is bytearray:
                        material[:] = b"\0" * len(material)

        def revoked():
            if cancelled():
                return True
            with self._runtime_authorized(), self.catalog.database.transaction(write=False) as db:
                return self._row(db)["revision"] != revision

        if revoked():
            raise WebSearchError("llm.web_search.cancelled")
        try:
            if provider == "deepseek_search":
                from mobile_deepseek_search import search
                rows = search(query, limit=limit, key=key, cancelled=revoked, transport=transport)
            else:
                from mobile_network_search import AndroidSearchTransport
                with AndroidSearchTransport(cancelled=revoked, transport=transport) as searcher:
                    rows = searcher.text(query, max_results=limit)
            if revoked():
                raise WebSearchError("llm.web_search.cancelled")
            return {"provider": provider, "results": rows}
        finally:
            key = None

    def read_webpage(self, url, *, max_chars=16000, cancelled=lambda: False, inspect_public=False):
        from mobile_web_reader import read_webpage
        def scoped_cancelled():
            with self._runtime_authorized():
                return cancelled()
        with self._runtime_authorized():
            pass
        check = {"inspect_public": True} if inspect_public is True and self.catalog.owner == "beichen" else {}
        result = read_webpage(url, max_chars=max_chars, cancelled=scoped_cancelled, **check)
        with self._runtime_authorized():
            if cancelled():
                from core.yichen_llm_workbench.search import WebSearchError
                raise WebSearchError("llm.web_search.cancelled")
        return result
