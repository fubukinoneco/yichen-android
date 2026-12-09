"""Small identity-owned page materials store, not an executor or plugin manager.

Authorization callbacks are supplied by the native composition for each call.
Published bytes are immutable; publication never restarts a task owner. Loading
materials does not grant a Workbench port: that remains a separate host decision.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import threading


MAX_FILES = 16
MAX_FILE_BYTES = 256 * 1024
MAX_MATERIAL_BYTES = 1024 * 1024
MAX_COMPONENTS = 64
WORKBENCH_APIS = frozenset({"workbench.task.submit", "workbench.task.get", "workbench.task.cancel",
    "workbench.terminal_report.pull", "workbench.terminal_report.ack"})
JOURNAL_APIS = frozenset({"journal.storage.status", "journal.storage.choose", "journal.entries.list",
    "journal.entries.open", "journal.entries.save", "journal.entries.delete", "journal.entries.recover",
    "journal.entries.read_page", "journal.sources.pick", "journal.sources.discard", "journal.sources.order",
    "journal.sources.image", "journal.entries.organize", "journal.reader.fullscreen"})
COMPONENT_ICONS = frozenset({"file", "notebook", "lightbulb", "calendar", "check", "layers"})
_ID = re.compile(r"user\.[a-z][a-z0-9_]{0,47}(?:\.[a-z][a-z0-9_]{0,47}){0,3}\Z")
_PATH = re.compile(r"[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*\.(?:html|css|js)\Z")
_REQUEST = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_PUBLICATION = re.compile(r"page:[0-9a-f]{64}\Z")


class ComponentPageError(ValueError):
    def __init__(self, code):
        self.code = "component.page." + code
        self.outcome_unknown = code == "commit_unknown"
        super().__init__(self.code)


def _fail(code):
    raise ComponentPageError(code)


def _encoded(value):
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError, UnicodeError):
        _fail("invalid_json")


def _publication_ref(encoded):
    return "page:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _id(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        _fail("component_id_invalid")
    return value


def validate_materials(manifest, files):
    """Validate a bounded passive source set; JavaScript is never evaluated here."""
    required = {"schema_version", "component_id", "title", "entry", "apis"}
    if not isinstance(manifest, dict) or not required <= set(manifest) or set(manifest) - required - {"icon"}:
        _fail("manifest_invalid")
    if "icon" in manifest and (not isinstance(manifest["icon"], str) or manifest["icon"] not in COMPONENT_ICONS):
        _fail("icon_invalid")
    if type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1:
        _fail("manifest_invalid")
    _id(manifest["component_id"])
    title, entry, apis = manifest["title"], manifest["entry"], manifest["apis"]
    if (not isinstance(title, str) or not 1 <= len(title) <= 64 or title != title.strip()
            or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in title)):
        _fail("title_invalid")
    if not isinstance(files, dict) or not 1 <= len(files) <= MAX_FILES:
        _fail("files_invalid")
    allowed_apis = WORKBENCH_APIS | (JOURNAL_APIS if manifest["component_id"] == "user.journal" else frozenset())
    if (not isinstance(apis, list) or any(not isinstance(api, str) or api not in allowed_apis for api in apis)
            or len(set(apis)) != len(apis)):
        _fail("api_not_allowed")
    size, folded = 0, set()
    for name, content in files.items():
        if (not isinstance(name, str) or len(name) > 160 or not _PATH.fullmatch(name)
                or name.lower() in folded):
            _fail("resource_path_invalid")
        folded.add(name.lower())
        if not isinstance(content, str) or "\0" in content:
            _fail("resource_content_invalid")
        try:
            length = len(content.encode("utf-8"))
        except UnicodeError:
            _fail("resource_content_invalid")
        if length > MAX_FILE_BYTES:
            _fail("resource_too_large")
        size += length
    if size > MAX_MATERIAL_BYTES:
        _fail("materials_too_large")
    if not isinstance(entry, str) or not entry.endswith(".html") or entry not in files:
        _fail("entry_invalid")
    encoded = _encoded({"manifest": manifest, "files": files})
    try:
        encoded.encode("utf-8")
    except UnicodeError:
        _fail("invalid_json")
    return json.loads(encoded)


class MobileComponentPages:
    """One store per authenticated identity; never accepts a caller chosen root.

    ``authorize(action)`` must check the current native identity and, for save or
    publish, the real authoring Run/human authority. It is called inside the
    transaction before committing and again before exposing read results.
    """
    def __init__(self, path, scope):
        self.scope = scope
        self._key = (scope.person_id, scope.workspace_id)
        self._lock = threading.RLock()
        self._closed = False
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.executescript("""
            CREATE TABLE IF NOT EXISTS component_pages (
                person_id TEXT NOT NULL, workspace_id TEXT NOT NULL, component_id TEXT NOT NULL,
                revision INTEGER NOT NULL, draft_json TEXT NOT NULL, publication_ref TEXT,
                PRIMARY KEY(person_id,workspace_id,component_id));
            CREATE TABLE IF NOT EXISTS component_page_publications (
                person_id TEXT NOT NULL, workspace_id TEXT NOT NULL, publication_ref TEXT NOT NULL,
                component_id TEXT NOT NULL, materials_json TEXT NOT NULL,
                PRIMARY KEY(person_id,workspace_id,publication_ref));
            CREATE TABLE IF NOT EXISTS component_page_receipts (
                person_id TEXT NOT NULL, workspace_id TEXT NOT NULL, request_id TEXT NOT NULL,
                request_json TEXT NOT NULL, result_json TEXT NOT NULL,
                PRIMARY KEY(person_id,workspace_id,request_id));
        """)

    def _check(self, authorize, action):
        if self._closed:
            _fail("closed")
        if not callable(authorize):
            _fail("authority_required")
        authorize(action)

    @contextmanager
    def _transaction(self, authorize, action, *, write=False):
        with self._lock:
            self._check(authorize, action)
            self._db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            committing = False
            try:
                yield self._db
                self._check(authorize, action)
                committing = write
                self._db.execute("COMMIT")
            except BaseException as error:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                if committing and isinstance(error, sqlite3.Error):
                    _fail("commit_unknown")
                raise

    def _row(self, db, component_id):
        return db.execute("SELECT * FROM component_pages WHERE person_id=? AND workspace_id=? AND component_id=?",
            (*self._key, component_id)).fetchone()

    @staticmethod
    def _projection(row, *, source=False):
        materials = json.loads(row["draft_json"])
        result = {"component_id": row["component_id"], "revision": row["revision"],
            "manifest": materials["manifest"], "publication_ref": row["publication_ref"]}
        if source:
            result["files"] = materials["files"]
        return result

    def list(self, *, authorize):
        with self._transaction(authorize, "read") as db:
            result = []
            for row in db.execute("SELECT * FROM component_pages WHERE person_id=? AND workspace_id=? ORDER BY component_id", self._key):
                item = self._projection(row)
                item["published_manifest"] = (self._published(db, row["component_id"], row["publication_ref"])["manifest"]
                    if row["publication_ref"] else None)
                result.append(item)
            return {"components": result}

    def install_bundled(self, materials, *, authorize, journal_predecessors=()):
        """Seed a missing page, or move an exact APK-known journal publication forward."""
        materials = validate_materials(**materials)
        component_id = materials["manifest"]["component_id"]
        encoded = _encoded(materials)
        publication = _publication_ref(encoded)
        with self._transaction(authorize, "install_bundled", write=True) as db:
            row = self._row(db, component_id)
            if row is not None:
                active = row["publication_ref"]
                if component_id != "user.journal" or active == publication or active not in journal_predecessors:
                    return False
                try:
                    self._published(db, component_id, active)
                except ValueError:
                    # A matching pointer is not proof of intact published bytes.
                    return False
                self._activate_journal_publication(db, encoded, publication)
                return True
            count = db.execute("SELECT COUNT(*) FROM component_pages WHERE person_id=? AND workspace_id=?", self._key).fetchone()[0]
            if count >= MAX_COMPONENTS:
                return False
            db.execute("INSERT OR IGNORE INTO component_page_publications VALUES (?,?,?,?,?)",
                (*self._key, publication, component_id, encoded))
            db.execute("INSERT INTO component_pages VALUES (?,?,?,?,?,?)",
                (*self._key, component_id, 1, encoded, publication))
            return True

    def receipt(self, request_id, *, authorize):
        if not isinstance(request_id, str) or not _REQUEST.fullmatch(request_id):
            _fail("request_id_invalid")
        with self._transaction(authorize, "read") as db:
            row = db.execute("SELECT result_json FROM component_page_receipts WHERE person_id=? AND workspace_id=? AND request_id=?",
                (*self._key, request_id)).fetchone()
            return {"request_id": request_id, "found": row is not None,
                "result": json.loads(row["result_json"]) if row else None}

    def upgrade_journal(self, materials, expected_revision, *, authorize):
        """Explicit native-human action. Keep customized drafts and all old publications intact."""
        materials = validate_materials(**materials)
        if materials["manifest"]["component_id"] != "user.journal" or type(expected_revision) is not int:
            _fail("operation_not_allowed")
        with self._transaction(authorize, "upgrade_journal", write=True) as db:
            row = self._row(db, "user.journal")
            if row is None or row["revision"] != expected_revision:
                _fail("revision_conflict")
            encoded = _encoded(materials)
            publication = _publication_ref(encoded)
            if row["publication_ref"] != publication:
                self._activate_journal_publication(db, encoded, publication)
            return self._projection(self._row(db, "user.journal"))

    def _activate_journal_publication(self, db, encoded, publication):
        inserted = db.execute("INSERT OR IGNORE INTO component_page_publications VALUES (?,?,?,?,?)",
            (*self._key, publication, "user.journal", encoded)).rowcount
        if not inserted:
            self._published(db, "user.journal", publication)
        db.execute("UPDATE component_pages SET revision=revision+1,publication_ref=? WHERE person_id=? AND workspace_id=? AND component_id=?",
            (publication, *self._key, "user.journal"))

    def read(self, component_id, *, authorize):
        _id(component_id)
        with self._transaction(authorize, "read") as db:
            row = self._row(db, component_id)
            if row is None:
                _fail("not_found")
            return self._projection(row, source=True)

    def _mutation(self, operation, arguments, request_id, authorize, change):
        if not isinstance(request_id, str) or not _REQUEST.fullmatch(request_id):
            _fail("request_id_invalid")
        request = _encoded({"operation": operation, **arguments})
        with self._transaction(authorize, operation, write=True) as db:
            old = db.execute("SELECT * FROM component_page_receipts WHERE person_id=? AND workspace_id=? AND request_id=?",
                (*self._key, request_id)).fetchone()
            if old:
                if old["request_json"] != request:
                    _fail("request_id_conflict")
                return json.loads(old["result_json"])
            result = change(db)
            db.execute("INSERT INTO component_page_receipts VALUES (?,?,?,?,?)", (*self._key, request_id, request, _encoded(result)))
            return result

    def save(self, manifest, files, expected_revision, request_id, *, authorize):
        materials = validate_materials(manifest, files)
        if type(expected_revision) is not int or not 0 <= expected_revision < 9_007_199_254_740_991:
            _fail("revision_invalid")
        component_id = manifest["component_id"]
        def change(db):
            row = self._row(db, component_id)
            if (row["revision"] if row else 0) != expected_revision:
                _fail("revision_conflict")
            if row is None:
                count = db.execute("SELECT COUNT(*) FROM component_pages WHERE person_id=? AND workspace_id=?", self._key).fetchone()[0]
                if count >= MAX_COMPONENTS:
                    _fail("catalog_full")
                db.execute("INSERT INTO component_pages VALUES (?,?,?,?,?,NULL)",
                    (*self._key, component_id, 1, _encoded(materials)))
            else:
                db.execute("UPDATE component_pages SET revision=revision+1,draft_json=? WHERE person_id=? AND workspace_id=? AND component_id=?",
                    (_encoded(materials), *self._key, component_id))
            return self._projection(self._row(db, component_id))
        return self._mutation("save", {**materials, "expected_revision": expected_revision}, request_id, authorize, change)

    def publish(self, component_id, expected_revision, request_id, *, authorize):
        _id(component_id)
        if type(expected_revision) is not int or not 1 <= expected_revision < 9_007_199_254_740_991:
            _fail("revision_invalid")
        def change(db):
            row = self._row(db, component_id)
            if row is None:
                _fail("not_found")
            if row["revision"] != expected_revision:
                _fail("revision_conflict")
            materials = validate_materials(**json.loads(row["draft_json"]))
            encoded = _encoded(materials)
            publication = _publication_ref(encoded)
            db.execute("INSERT OR IGNORE INTO component_page_publications VALUES (?,?,?,?,?)",
                (*self._key, publication, component_id, encoded))
            db.execute("UPDATE component_pages SET revision=revision+1,publication_ref=? WHERE person_id=? AND workspace_id=? AND component_id=?",
                (publication, *self._key, component_id))
            return self._projection(self._row(db, component_id))
        return self._mutation("publish", {"component_id": component_id, "expected_revision": expected_revision}, request_id, authorize, change)

    def _published(self, db, component_id, publication_ref):
        if not isinstance(publication_ref, str) or not _PUBLICATION.fullmatch(publication_ref):
            _fail("publication_invalid")
        row = db.execute("SELECT * FROM component_page_publications WHERE person_id=? AND workspace_id=? AND publication_ref=? AND component_id=?",
            (*self._key, publication_ref, component_id)).fetchone()
        if row is None:
            _fail("publication_not_found")
        materials = json.loads(row["materials_json"])
        if _publication_ref(_encoded(materials)) != publication_ref:
            _fail("publication_corrupt")
        return materials

    def load_page(self, component_id, *, authorize):
        _id(component_id)
        with self._transaction(authorize, "read") as db:
            row = self._row(db, component_id)
            if row is None or row["publication_ref"] is None:
                _fail("not_published")
            materials = self._published(db, component_id, row["publication_ref"])
            return {"component_id": component_id, "publication_ref": row["publication_ref"], **materials}

    def authorize_page_call(self, component_id, publication_ref, operation, *, authorize, approved_journal=None):
        """Check a host-bound publication, never a page-supplied identity.

        This is only the material/API gate. The original task-port authority must
        additionally validate ownership for submit/get/cancel/pull/ACK.
        """
        _id(component_id)
        with self._transaction(authorize, "call") as db:
            materials = self._published(db, component_id, publication_ref)
            if operation not in materials["manifest"]["apis"]:
                _fail("api_not_declared")
            if operation in JOURNAL_APIS:
                if (component_id != "user.journal" or approved_journal is None
                        or materials != validate_materials(**approved_journal)):
                    _fail("journal_publication_not_approved")
                if self._row(db, component_id)["publication_ref"] != publication_ref:
                    _fail("publication_superseded")
            if operation == "workbench.task.submit" and self._row(db, component_id)["publication_ref"] != publication_ref:
                _fail("publication_superseded")
            return {"component_id": component_id, "publication_ref": publication_ref, "operation": operation}

    def close(self):
        with self._lock:
            if not self._closed:
                self._closed = True
                self._db.close()
