"""Beichen-owned fixed Skill and approved MCP material, never a WB registry."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import hashlib
import json
import sqlite3
import threading

from pydantic import BaseModel, ConfigDict, Field


def canonical_sha256(value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                         separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class _Material(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ManagedMCPToolDeclaration(_Material):
    managed_tool_ref: str
    display_name: str
    description: str
    input_schema: dict
    output_schema: dict
    timeout_ms: int = Field(default=30000, ge=100, le=180000)


class ManagedMCPEntry(_Material):
    entry_kind: str = "mcp"
    entry_ref: str
    desired_enabled: bool = False
    server_ref: str
    managed_connection_ref: str
    credential_ref: str | None = None
    configuration_ref: str
    configuration_sha256: str
    tools: tuple[ManagedMCPToolDeclaration, ...]


class ManagedSkillEntry(_Material):
    entry_kind: str = "skill"
    entry_ref: str
    desired_enabled: bool = False
    skill_ref: str
    display_name: str
    description: str
    content_sha256: str


class PutMCPMutation(_Material):
    entry: ManagedMCPEntry


class PutSkillMutation(_Material):
    entry_ref: str
    desired_enabled: bool = False
    skill_ref: str
    display_name: str
    description: str
    content_utf8: str


class RemoveCatalogEntryMutation(_Material):
    entry_ref: str


class SetCatalogEntryEnabledMutation(_Material):
    entry_ref: str
    desired_enabled: bool


class ManagedCatalogSnapshot(_Material):
    catalog_revision: int
    entries: tuple[ManagedMCPEntry | ManagedSkillEntry, ...]


class ManagedSkillAsset(_Material):
    entry_ref: str
    skill_ref: str
    content_sha256: str
    content_utf8: str


class _Receipt(_Material):
    command_ref: str


def catalog_mutation_request_sha256(*, expected_revision, mutation):
    return canonical_sha256({"revision": expected_revision,
        "mutation_kind": type(mutation).__name__, "mutation": mutation.model_dump(mode="json")})


class ManagedCatalogAuthority:
    """CAS/idempotency authority for one local Beichen directory.

    Old Workbench catalogs are not opened, copied or converted here. Endpoint
    approval and current execution authority remain the caller's responsibility.
    """
    def __init__(self, data_root):
        self.root = Path(data_root)
        self.path = self.root / "beichen_managed_catalog.sqlite3"
        self._lock = threading.RLock()

    def initialize(self):
        self.root.mkdir(parents=True, exist_ok=True)
        with self._lock, closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS state (singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO state VALUES (1,1)")
            db.execute("CREATE TABLE IF NOT EXISTS entries (entry_ref TEXT PRIMARY KEY, entry_json TEXT NOT NULL, content_utf8 TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS commands (command_ref TEXT PRIMARY KEY, request_sha256 TEXT NOT NULL)")
            db.commit()

    @staticmethod
    def _snapshot(db):
        entries = []
        for (payload,) in db.execute("SELECT entry_json FROM entries ORDER BY entry_ref"):
            value = json.loads(payload)
            kind = value.get("entry_kind")
            model = ManagedMCPEntry if kind == "mcp" else ManagedSkillEntry if kind == "skill" else None
            if model is None:
                raise ValueError("mobile.sequence.managed.catalog_kind_invalid")
            entries.append(model.model_validate(value))
        return ManagedCatalogSnapshot(catalog_revision=db.execute("SELECT revision FROM state WHERE singleton=1").fetchone()[0],
                                      entries=tuple(entries))

    def load_snapshot(self):
        with self._lock, closing(sqlite3.connect(self.path)) as db:
            return self._snapshot(db)

    def skill_assets(self):
        with self._lock, closing(sqlite3.connect(self.path)) as db:
            assets = []
            for payload, content in db.execute("SELECT entry_json,content_utf8 FROM entries ORDER BY entry_ref"):
                value = json.loads(payload)
                if value.get("entry_kind") != "skill" or not value.get("desired_enabled"):
                    continue
                entry = ManagedSkillEntry.model_validate(value)
                if not isinstance(content, str) or hashlib.sha256(content.encode("utf-8")).hexdigest() != entry.content_sha256:
                    raise ValueError("mobile.sequence.managed.skill_material_changed")
                assets.append(ManagedSkillAsset(entry_ref=entry.entry_ref, skill_ref=entry.skill_ref,
                    content_sha256=entry.content_sha256, content_utf8=content))
            return tuple(assets)

    @staticmethod
    def _preflight(db, mutation, expected_revision, command_ref, request_sha256):
        prior = db.execute("SELECT request_sha256 FROM commands WHERE command_ref=?", (command_ref,)).fetchone()
        if prior is not None:
            if prior[0] != request_sha256:
                raise ValueError("mobile.sequence.managed.command_reused")
            return True
        if db.execute("SELECT revision FROM state WHERE singleton=1").fetchone()[0] != expected_revision:
            raise ValueError("mobile.sequence.managed.catalog_revision_conflict")
        if not isinstance(mutation, (PutMCPMutation, PutSkillMutation, RemoveCatalogEntryMutation, SetCatalogEntryEnabledMutation)):
            raise ValueError("mobile.sequence.managed.mutation_invalid")
        if isinstance(mutation, PutSkillMutation) and not 1 <= len(mutation.content_utf8.encode("utf-8")) <= 32768:
            raise ValueError("mobile.sequence.managed.skill_material_invalid")
        if isinstance(mutation, (RemoveCatalogEntryMutation, SetCatalogEntryEnabledMutation)) and db.execute(
                "SELECT 1 FROM entries WHERE entry_ref=?", (mutation.entry_ref,)).fetchone() is None:
            raise ValueError("mobile.sequence.managed.entry_missing")
        return False

    def preflight_mutation(self, mutation, *, expected_revision, command_ref, request_sha256):
        with self._lock, closing(sqlite3.connect(self.path)) as db:
            return self._preflight(db, mutation, expected_revision, command_ref, request_sha256)

    def apply_mutation(self, mutation, *, expected_revision, command_ref, request_sha256, applied_at_unix_ms):
        with self._lock, closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN IMMEDIATE")
            replay = self._preflight(db, mutation, expected_revision, command_ref, request_sha256)
            if not replay:
                if isinstance(mutation, PutMCPMutation):
                    entry, content = mutation.entry, None
                elif isinstance(mutation, PutSkillMutation):
                    content = mutation.content_utf8
                    entry = ManagedSkillEntry(entry_ref=mutation.entry_ref, desired_enabled=mutation.desired_enabled,
                        skill_ref=mutation.skill_ref, display_name=mutation.display_name, description=mutation.description,
                        content_sha256=hashlib.sha256(content.encode("utf-8")).hexdigest())
                elif isinstance(mutation, SetCatalogEntryEnabledMutation):
                    payload, content = db.execute("SELECT entry_json,content_utf8 FROM entries WHERE entry_ref=?",
                                                   (mutation.entry_ref,)).fetchone()
                    value = json.loads(payload)
                    value["desired_enabled"] = mutation.desired_enabled
                    entry = (ManagedMCPEntry if value["entry_kind"] == "mcp" else ManagedSkillEntry).model_validate(value)
                else:
                    entry, content = None, None
                    db.execute("DELETE FROM entries WHERE entry_ref=?", (mutation.entry_ref,))
                if entry is not None:
                    db.execute("INSERT OR REPLACE INTO entries VALUES (?,?,?)",
                               (entry.entry_ref, entry.model_dump_json(), content))
                db.execute("INSERT INTO commands VALUES (?,?)", (command_ref, request_sha256))
                db.execute("UPDATE state SET revision=revision+1 WHERE singleton=1")
            result = self._snapshot(db)
            db.commit()
            return result, _Receipt(command_ref=command_ref), replay
